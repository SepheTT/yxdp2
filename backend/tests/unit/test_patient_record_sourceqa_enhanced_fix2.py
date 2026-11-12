"""Offline regression for workset review capacity and per-step audit."""
from tests.support.model_targets import exact_target
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.patient_record_sourceqa_enhanced import Enhanced, CONFIG_SOURCE
from app.services.patient_record_sourceqa_service import generation_steps
from app.services.source_qa_contract import VERSION


def unit(ref, text):
    return dict(candidate_id='opaque-'+ref, doc_id='doc', doc_title='病历',
                page_no=1, paragraph_id=ref, text=text, chunk_id=ref,
                parse_run_id='parse', projection_id='projection', source_type='paragraph')


class ReviewWorkset(unittest.IsolatedAsyncioTestCase):
    def runtime(self, limit=100000):
        target = exact_target(model_name='qwen3.8-27b', qwen36_thinking_mode='disabled',
                                 qwen36_thinking_source=CONFIG_SOURCE)
        return Enhanced(frozen={'question':'q', 'version':VERSION, 'max_input_bytes':limit},
                        resolve_target=MagicMock(return_value=target), checkpoint=MagicMock())

    async def test_review_gets_all_delivered_units_and_keeps_full_text(self):
        runtime = self.runtime()
        sources = {'S1': unit('S1', '引用原文'), 'S2': unit('S2', '未引用但已读的冲突原文')}
        async def call(role, task, messages, deadline):
            payload = json.loads(messages[1]['content'])
            self.assertEqual([u['citation'] for u in payload['evidence']], ['S1', 'S2'])
            self.assertEqual(payload['evidence'][1]['text'], sources['S2']['text'])
            self.assertEqual([u['usage'] for u in payload['evidence']],
                             ['candidate_cited','read_context'])
            return {'candidate_hash':payload['candidate']['candidate_hash'],
                    'evidence_hash':payload['evidence_hash'], 'support_assessment':'complete',
                    'answer_support':'direct', 'task_completeness':'complete',
                    'applicability_boundary':'within_source_scope',
                    'segment_reviews':[{'segment_id':'segment-1','verdict':'supported','evidence_refs':['S1']}]}
        with patch.object(runtime, 'call', side_effect=call):
            self.assertTrue(await runtime.assess({'body':'引用原文[S1]','source_ids':['S1']},
                                                 sources, time.monotonic()+10, 'semantic_review'))

    async def test_over_capacity_uncited_workset_is_cropped_before_real_transport(self):
        runtime = self.runtime(limit=10000)
        sources = {'S1': unit('S1', '引用原文'), 'S2': unit('S2', '未引用但已读'*1000)}
        async def stream(target, **kwargs):
            payload = json.loads(kwargs['messages'][1]['content'])
            self.assertEqual([u['citation'] for u in payload['evidence']], ['S1'])
            self.assertEqual(payload['evidence'][0]['text'], sources['S1']['text'])
            self.assertLessEqual(len(json.dumps(kwargs['messages'],ensure_ascii=False).encode()),10000)
            yield SimpleNamespace(type='tool_call_done', data={
                'name':'submit_patient_sourceqa_semantic_review', 'args': {
                    'support_assessment':'complete', 'answer_support':'direct', 'task_completeness':'complete',
                    'applicability_boundary':'within_source_scope',
                    'segment_reviews':[{'segment_id':'segment-1','verdict':'supported','evidence_refs':['S1']}]}})
            yield SimpleNamespace(type='terminal_receipt', data={'stop_reason':'toolUse'})
        with patch('app.llm.chat_stream.stream_chat_completion_to_target',stream):
            result = await runtime.finalize({'body':'引用原文[S1]','source_ids':['S1']},sources,time.monotonic()+10)
        self.assertEqual(result['body'],'引用原文[S1]')
        self.assertEqual(runtime.receipt['publication_outcome'],'verified')
        self.assertEqual(len(runtime.receipt['review_batches']),1)
        step = runtime.receipt['steps'][0]
        self.assertEqual((step['role'],step['status']),('semantic_review','completed'))
        self.assertEqual((step['model'],step['thinking'],step['thinking_source']),
                         ('qwen3.8-27b','disabled',CONFIG_SOURCE))


class GenerationAudit(unittest.TestCase):
    def test_completed_and_failed_attempts_keep_full_fields(self):
        route = {'task':'default_agent_turn_v1','model':'qwen3.8-27b',
                 'thinking':'disabled','thinking_source':CONFIG_SOURCE}
        attempts = [{'started_epoch':1,'elapsed_seconds':2.5,'status':'completed',
                     'terminal':{'stop_reason':'stop'}},
                    {'started_epoch':2,'elapsed_seconds':1.25,'status':'failed',
                     'terminal':{'stop_reason':'length'}}]
        steps = generation_steps(route, attempts)
        self.assertEqual([step['status'] for step in steps], ['completed','failed'])
        for step in steps:
            self.assertEqual((step['model'],step['thinking'],step['thinking_source']),
                             ('qwen3.8-27b','disabled',CONFIG_SOURCE))
            self.assertGreaterEqual(step['elapsed_seconds'],0)
