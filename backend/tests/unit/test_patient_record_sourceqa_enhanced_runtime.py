"""Offline enhanced orchestration tests, authored before production wiring."""
from tests.support.model_targets import exact_target
import json
import time
import unittest
from unittest.mock import patch, MagicMock
from types import SimpleNamespace
from app.services import patient_record_sourceqa_service as patient


def unit(text):
    return dict(candidate_id='opaque-1', doc_id='doc', doc_title='病历',
                page_no=1, paragraph_id='p1', text=text, chunk_id='chunk-1',
                parse_run_id='parse', projection_id='projection', source_type='paragraph')

class EnhancedPaths(unittest.IsolatedAsyncioTestCase):
    async def run_path(self, verdicts, revision_error=False):
        from app.services.patient_record_sourceqa_enhanced import Enhanced
        audit = {}
        def checkpoint(*a, **kw): audit.update(kw)
        runtime = Enhanced(frozen={'question':'血氧是多少','history':[],'version':'source-qa/v2','max_input_bytes':200000},
                           resolve_target=MagicMock(), checkpoint=checkpoint)
        sources={'S1':unit('血氧98%')}
        answer={'kind':'answer','body':'血氧98%[S1]','completeness':'answered','source_ids':['S1']}
        async def call(role, task, messages, deadline):
            if role == 'revision':
                if revision_error: raise ValueError('revision_transport_failed')
                return {'kind':'answer','body':'血氧为98%[S1]','completeness':'answered'}
            data=json.loads(messages[1]['content'])
            verdict=verdicts.pop(0)
            return {'candidate_hash':data['candidate']['candidate_hash'],'evidence_hash':data['evidence_hash'],
                    'support_assessment':'complete' if verdict=='supported' else 'unsupported',
                    'answer_support':'direct','task_completeness':'complete','applicability_boundary':'within_source_scope',
                    'segment_reviews':[{'segment_id':'segment-1','verdict':verdict,'evidence_refs':['S1']}]}
        with patch.object(runtime,'call',side_effect=call):
            result=await runtime.finalize(answer,sources,time.monotonic()+30)
        return result,audit

    async def test_pass(self):
        result,audit=await self.run_path(['supported'])
        self.assertEqual(result['body'],'血氧98%[S1]')
        self.assertEqual(audit['enhanced']['semantic_review'],'passed')

    async def test_rejected_after_revision(self):
        result,audit=await self.run_path(['unsupported','unsupported'])
        self.assertIsNone(result)
        self.assertEqual(audit['enhanced']['semantic_review'],'rejected')
        self.assertTrue(audit['enhanced']['revision_reason'])

    async def test_revised(self):
        result,audit=await self.run_path(['unsupported','supported'])
        self.assertEqual(result['body'],'血氧为98%[S1]')
        self.assertEqual(audit['enhanced']['semantic_review'],'revised')
        self.assertEqual(len(audit['enhanced']['reviews']),2)

    async def test_revision_failure(self):
        result,audit=await self.run_path(['unsupported'],True)
        self.assertIsNone(result)
        self.assertEqual(audit['enhanced']['semantic_review'],'revision_failed')
        self.assertIn('revision_transport_failed',audit['enhanced']['revision_reason'])

    async def test_legacy_never_checks_qualification(self):
        from app.services.patient_record_sourceqa_enhanced import Enhanced
        target=exact_target(model_name='qwen3.8-27b',qwen36_thinking_mode='disabled',
                               qwen36_thinking_source='patient',resolved=object(),source_context={})
        resolver=MagicMock(return_value=target)
        runtime=Enhanced(frozen={'question':'血氧是多少','max_input_bytes':200000},resolve_target=resolver,checkpoint=MagicMock())
        client=MagicMock()
        client.call_structured.return_value=({'resolved_claims':[],'unresolved_claims':[]},{'llm_mode':'remote'})
        with patch('app.llm.client.get_llm_client',return_value=client), patch('app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile',side_effect=AssertionError('qualification')):
            await runtime.before_generate({'S1':{'text':'血氧98%'}},time.monotonic()+30)
        self.assertEqual(resolver.call_args.kwargs['task_name'],'document_rag_answerability')
        self.assertEqual(client.call_structured.call_count,1)
        self.assertEqual(runtime.receipt['answerability_runtime_mode'],'legacy')
        self.assertEqual(runtime.receipt['answerability_runtime_mode_source'],'沿用主系统配置（2026-09-28 核实）')

class Resolver(unittest.TestCase):
    def test_all_roles_exact_and_original_task(self):
        row=dict(model_name='qwen3.8-27b',capabilities=['chat'],api_base='http://model')
        resolved=exact_target(model_name='qwen3.8-27b',api_base='http://model',api_key='fixture')
        for task in ['default_agent_turn_v1','document_rag_answerability']:
            with self.subTest(task=task),patch.object(patient,'get_conn',return_value=MagicMock()),patch.object(patient,'fetch_all',return_value=[row]),patch('app.core.config.get_settings',return_value=SimpleNamespace(llm_mock_mode=False,llm_enabled=True)),patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route',return_value=resolved) as resolve,patch('app.services.llm_registry_service.get_config_version',return_value=1),patch('app.services.llm_registry_service.upsert_task_route',side_effect=AssertionError('global route')):
                target=patient.model_target(task_name=task,source_context={},policy={'model':{'configured':True,'endpoint':'http://model','mode':'local_trusted'}})
            self.assertEqual(target.model_name,'qwen3.8-27b')
            self.assertEqual(target.task_name,'default_agent_turn_v1')
            self.assertEqual(resolve.call_args.kwargs['task_name'],'default_agent_turn_v1')
            self.assertEqual(target.qwen36_thinking_mode,'disabled')
            self.assertEqual(target.qwen36_thinking_source,'病历单次调用显式 disabled（不读取全局设置）')

class Transport(unittest.IsolatedAsyncioTestCase):
    async def test_every_role_has_disabled_thinking_audit_and_uses_injected_resolver(self):
        from app.services.patient_record_sourceqa_enhanced import Enhanced, CONFIG_SOURCE
        target=exact_target(model_name='qwen3.8-27b',qwen36_thinking_mode='disabled',qwen36_thinking_source=CONFIG_SOURCE)
        resolver=MagicMock(return_value=target)
        runtime=Enhanced(frozen={'max_input_bytes':10000},resolve_target=resolver,checkpoint=MagicMock())
        async def stream(actual,**kw):
            self.assertIs(actual,target)
            yield SimpleNamespace(type='text',data='{}')
            yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'stop'})
        with patch('app.llm.chat_stream.stream_chat_completion_to_target',stream),patch('app.llm.registry_runtime.resolve_chat_completion_target',side_effect=AssertionError('global resolver')):
            for role in ['semantic_review','revision','semantic_recheck']:
                task='default_agent_turn_v1'
                await runtime.call(role,task,[],time.monotonic()+5)
                self.assertEqual(resolver.call_args.kwargs['task_name'],task)
        self.assertEqual(len(runtime.receipt['steps']),3)
        for step in runtime.receipt['steps']:
            self.assertEqual((step['model'],step['thinking'],step['thinking_source']),('qwen3.8-27b','disabled',CONFIG_SOURCE))
            self.assertGreaterEqual(step['elapsed_seconds'],0)
            self.assertEqual(step['status'],'completed')

    async def test_incomplete_transport_fails_and_records_attempt(self):
        from app.services.patient_record_sourceqa_enhanced import Enhanced, CONFIG_SOURCE
        target=exact_target(model_name='qwen3.8-27b',qwen36_thinking_mode='disabled',qwen36_thinking_source=CONFIG_SOURCE)
        runtime=Enhanced(frozen={'max_input_bytes':10000},resolve_target=MagicMock(return_value=target),checkpoint=MagicMock())
        async def stream(*a,**kw):
            yield SimpleNamespace(type='text',data='{}')
            yield SimpleNamespace(type='terminal_receipt',data={'stop_reason':'length'})
        with patch('app.llm.chat_stream.stream_chat_completion_to_target',stream),self.assertRaisesRegex(ValueError,'transport_incomplete'):
            await runtime.call('revision','default_agent_turn_v1',[],time.monotonic()+5)
        self.assertEqual(runtime.receipt['steps'][0]['status'],'failed')

    async def test_expired_total_deadline_does_not_resolve_or_send(self):
        from app.services.patient_record_sourceqa_enhanced import Enhanced
        resolver=MagicMock()
        runtime=Enhanced(frozen={},resolve_target=resolver,checkpoint=MagicMock())
        with self.assertRaises(TimeoutError):
            await runtime.call('semantic_recheck','default_agent_turn_v1',[],time.monotonic()-1)
        resolver.assert_not_called()

    async def test_wrong_model_or_thinking_never_sent(self):
        from app.services.patient_record_sourceqa_enhanced import Enhanced
        for model,thinking in [('qwen3.8-27b','enabled')]:
            runtime=Enhanced(frozen={'max_input_bytes':10000},resolve_target=MagicMock(return_value=exact_target(model_name=model,qwen36_thinking_mode=thinking)),checkpoint=MagicMock())
            with self.assertRaisesRegex(ValueError,'model_route_mismatch'):
                await runtime.call('answerability','document_rag_answerability',[],time.monotonic()+5)

class ReviewBinding(unittest.IsolatedAsyncioTestCase):
    async def test_stale_model_echo_is_replaced_by_server_evidence_hash(self):
        from app.services.patient_record_sourceqa_enhanced import Enhanced
        runtime=Enhanced(frozen={'question':'q','version':'source-qa/v2','max_input_bytes':100000},resolve_target=MagicMock(),checkpoint=MagicMock())
        sent={}
        async def call(role,task,messages,deadline):
            payload=json.loads(messages[1]['content'])
            sent['evidence_hash']=payload['evidence_hash']
            return dict(candidate_hash=payload['candidate']['candidate_hash'],evidence_hash='sha256:stale',
                support_assessment='complete',answer_support='direct',task_completeness='complete',
                applicability_boundary='within_source_scope',segment_reviews=[dict(segment_id='segment-1',verdict='supported',evidence_refs=['S1'])])
        with patch.object(runtime,'call',side_effect=call):
            result=await runtime.finalize({'body':'事实[S1]','source_ids':['S1']},{'S1':unit('事实')},time.monotonic()+10)
        self.assertIsNotNone(result)
        self.assertEqual(runtime.receipt['semantic_review'],'passed')
        self.assertEqual(runtime.receipt['reviews'][-1]['evidence_hash'], sent['evidence_hash'])

    async def test_verified_partial_answer_preserves_original_result(self):
        from app.services.patient_record_sourceqa_enhanced import Enhanced
        runtime=Enhanced(frozen={'question':'q','version':'source-qa/v2','max_input_bytes':100000},resolve_target=MagicMock(),checkpoint=MagicMock())
        async def call(role,task,messages,deadline):
            if role == 'revision':
                return {'kind':'answer','body':'事实[S1]，其余未知','completeness':'partial'}
            payload=json.loads(messages[1]['content'])
            return dict(candidate_hash=payload['candidate']['candidate_hash'],evidence_hash=payload['evidence_hash'],
                support_assessment='complete',answer_support='partial',task_completeness='partial',
                applicability_boundary='within_source_scope',segment_reviews=[dict(segment_id='segment-1',verdict='supported',evidence_refs=['S1'])])
        with patch.object(runtime,'call',side_effect=call):
            result=await runtime.finalize({'body':'事实[S1]，其余未知','source_ids':['S1'],'completeness':'answered'},
                                        {'S1':unit('事实')},time.monotonic()+10)
        self.assertEqual(result, {'body':'事实[S1]，其余未知','source_ids':['S1'],'completeness':'answered'})
        self.assertEqual(runtime.receipt['semantic_review'],'passed')
        self.assertEqual(runtime.receipt['publication_outcome'],'verified')
        self.assertEqual(runtime.receipt['publication_issues'], [])
        self.assertEqual(len(runtime.receipt['reviews']), 1)
