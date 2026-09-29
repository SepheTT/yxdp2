"""Offline regression for workset review capacity and per-step audit."""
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
        target = SimpleNamespace(model_name='qwen3.8-27b', qwen36_thinking_mode='disabled',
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

    async def test_over_capacity_publishes_with_notice_and_failed_review_steps(self):
        runtime = self.runtime()
        sources = {'S1': unit('S1', '引用原文'), 'S2': unit('S2', '未引用但已读'*100)}
        answer = {'body':'引用原文[S1]','source_ids':['S1']}
        captured = {}
        async def capture(role, task, messages, deadline):
            captured['messages'] = messages
            raise RuntimeError('captured')
        with patch.object(runtime, 'call', side_effect=capture), self.assertRaisesRegex(RuntimeError, 'captured'):
            await runtime.assess(answer, sources, time.monotonic()+10, 'semantic_review')
        cited_only = json.loads(captured['messages'][1]['content'])
        cited_only['evidence'] = cited_only['evidence'][:1]
        reduced_messages = [captured['messages'][0], {'role':'user','content':json.dumps(cited_only,ensure_ascii=False)}]
        runtime.frozen['max_input_bytes'] = len(json.dumps(reduced_messages,ensure_ascii=False).encode())
        self.assertGreater(len(json.dumps(captured['messages'],ensure_ascii=False).encode()),
                           runtime.frozen['max_input_bytes'])
        with patch('app.llm.chat_stream.stream_chat_completion_to_target') as stream:
            result = await runtime.finalize({'body':'引用原文[S1]','source_ids':['S1']},
                                            sources, time.monotonic()+10)
        stream.assert_not_called()
        self.assertEqual(result['body'], '引用原文[S1]')
        self.assertEqual(runtime.receipt['semantic_review'], 'error')
        self.assertEqual(runtime.receipt['publication_outcome'], 'unverified_with_notice')
        self.assertEqual(len(runtime.receipt['review_failures']), 2)
        self.assertIn('source_qa_input_capacity_exceeded', runtime.receipt['review_failures'][0]['reason'])
        step = runtime.receipt['steps'][0]
        self.assertEqual((step['role'],step['status']), ('semantic_review','failed'))
        self.assertEqual((step['model'],step['thinking'],step['thinking_source']),
                         ('qwen3.8-27b','disabled',CONFIG_SOURCE))
        self.assertGreaterEqual(step['elapsed_seconds'],0)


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
