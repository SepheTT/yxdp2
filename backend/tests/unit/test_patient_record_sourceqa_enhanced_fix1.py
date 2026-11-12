"""Offline regression for patient-only structured answerability and JSON parsing."""
from tests.support.model_targets import exact_target
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from app.services.patient_record_sourceqa_enhanced import Enhanced


class Answerability(unittest.IsolatedAsyncioTestCase):
    async def test_mainline_arguments_exact_route_and_retry(self):
        target = exact_target(model_name='qwen3.8-27b', qwen36_thinking_mode='disabled',
                                 qwen36_thinking_source='patient', resolved=object(),
                                 source_context={'source_kind':'patient_record','source_id':'v'})
        resolver = MagicMock(return_value=target)
        checkpoint = MagicMock()
        runtime = Enhanced(frozen={'question': '血氧是多少', 'max_input_bytes': 100000},
                           resolve_target=resolver, checkpoint=checkpoint)
        client = MagicMock()
        client.call_structured.side_effect = [ValueError('first failed'),
                                              ({'resolved_claims': [], 'unresolved_claims': []}, {'llm_mode': 'remote'})]
        with patch('app.llm.client.get_llm_client', return_value=client):
            await runtime.before_generate({'S1': {'text': '血氧98%'}}, time.monotonic() + 30)
        from app.services.document_dual_layer_rag_service import DocumentRagAnswerabilityResult, ANSWERABILITY_TASK
        self.assertEqual(client.call_structured.call_count, 2)
        first, retry = [call.kwargs for call in client.call_structured.call_args_list]
        for kwargs in (first, retry):
            self.assertEqual(kwargs['task_name'], ANSWERABILITY_TASK)
            self.assertIs(kwargs['output_model'], DocumentRagAnswerabilityResult)
            self.assertEqual(kwargs['model_override'], 'qwen3.8-27b')
            self.assertIs(kwargs['exact_resolved'], target.resolved)
            self.assertEqual(kwargs['thinking_mode_override'], 'disabled')
            self.assertIs(kwargs['deterministic'], True)
        self.assertEqual(first['response_json_schema'], DocumentRagAnswerabilityResult.model_json_schema())
        self.assertIsNone(retry['response_json_schema'])
        self.assertEqual(resolver.call_count, 2)
        self.assertGreaterEqual(checkpoint.call_count, 2)

    async def test_structured_parse_failure_keeps_raw_only_in_patient_step(self):
        target = exact_target(model_name='qwen3.8-27b', qwen36_thinking_mode='disabled',
                                 qwen36_thinking_source='patient', resolved=object(),
                                 source_context={'source_kind':'patient_record','source_id':'v'})
        runtime = Enhanced(frozen={'question':'q','max_input_bytes':100000},
                           resolve_target=MagicMock(return_value=target), checkpoint=MagicMock())
        error = ValueError('structured_output_invalid')
        error.raw_excerpt = '不是JSON' * 500
        client = MagicMock()
        client.call_structured.side_effect = error
        from app.services.document_dual_layer_rag_service import DocumentRagGenerationError
        with patch('app.llm.client.get_llm_client', return_value=client):
            self.assertIsNone(await runtime.before_generate({'S1': {'text':'source'}}, time.monotonic()+30))
        self.assertEqual(runtime.receipt['answerability']['status'], 'skipped')
        self.assertEqual(len(runtime.receipt['steps']), 2)
        self.assertTrue(all(step['raw_excerpt'] == error.raw_excerpt[:2000]
                            for step in runtime.receipt['steps']))


class JsonVariants(unittest.IsolatedAsyncioTestCase):
    async def test_review_and_revision_variants(self):
        valid = '{"kind":"answer","body":"血氧98%[S1]","completeness":"answered"}'
        variants = [f'```json\n{valid}\n```', f'<think>reason</think>\n{valid}',
                    f'结果如下：{valid}\n以上。', valid]
        target = exact_target(model_name='qwen3.8-27b', qwen36_thinking_mode='disabled',
                                 qwen36_thinking_source='patient')
        for role in ('semantic_review', 'semantic_recheck', 'revision'):
            for raw in variants:
                with self.subTest(role=role, raw=raw[:20]):
                    runtime = Enhanced(frozen={'max_input_bytes': 10000},
                                       resolve_target=MagicMock(return_value=target), checkpoint=MagicMock())
                    async def stream(*args, **kwargs):
                        self.assertEqual(kwargs['tools'][0]['function']['name'], f'submit_patient_sourceqa_{role}')
                        self.assertEqual(kwargs['tools'][0]['function']['parameters']['type'], 'object')
                        yield SimpleNamespace(type='text', data=raw)
                        yield SimpleNamespace(type='terminal_receipt', data={'stop_reason': 'stop'})
                    with patch('app.llm.chat_stream.stream_chat_completion_to_target', stream):
                        self.assertEqual((await runtime.call(role, 'default_agent_turn_v1', [],
                                                             time.monotonic()+5))['kind'], 'answer')
                    self.assertEqual(runtime.receipt['steps'][0]['status'], 'completed')

    async def test_non_json_fails_and_saves_excerpt(self):
        raw = '这不是 JSON。' * 400
        target = exact_target(model_name='qwen3.8-27b', qwen36_thinking_mode='disabled',
                                 qwen36_thinking_source='patient')
        runtime = Enhanced(frozen={'max_input_bytes': 10000},
                           resolve_target=MagicMock(return_value=target), checkpoint=MagicMock())
        async def stream(*args, **kwargs):
            yield SimpleNamespace(type='text', data=raw)
            yield SimpleNamespace(type='terminal_receipt', data={'stop_reason': 'stop'})
        with patch('app.llm.chat_stream.stream_chat_completion_to_target', stream), self.assertRaises(ValueError):
            await runtime.call('semantic_review', 'default_agent_turn_v1', [], time.monotonic()+5)
        self.assertEqual(runtime.receipt['steps'][0]['raw_excerpt'], raw[:2000])
        self.assertEqual(runtime.receipt['steps'][0]['status'], 'failed')

    async def test_review_accepts_schema_tool_result(self):
        target = exact_target(model_name='qwen3.8-27b', qwen36_thinking_mode='disabled',
                                 qwen36_thinking_source='patient')
        runtime = Enhanced(frozen={'max_input_bytes':10000},
                           resolve_target=MagicMock(return_value=target), checkpoint=MagicMock())
        async def stream(*args, **kwargs):
            self.assertEqual(kwargs['tool_choice']['function']['name'], 'submit_patient_sourceqa_semantic_review')
            yield SimpleNamespace(type='tool_call_done', data={
                'name':'submit_patient_sourceqa_semantic_review', 'args': {'candidate_hash':'sha256:fixture'}})
            yield SimpleNamespace(type='terminal_receipt', data={'stop_reason':'toolUse'})
        with patch('app.llm.chat_stream.stream_chat_completion_to_target', stream):
            self.assertEqual((await runtime.call('semantic_review','default_agent_turn_v1',[],
                                                 time.monotonic()+5))['candidate_hash'],'sha256:fixture')


class StructuredTransport(unittest.TestCase):
    def test_exact_payload_disables_thinking_without_reading_global_mode(self):
        from app.llm.client import LLMClient
        from app.services.document_dual_layer_rag_service import DocumentRagAnswerabilityResult
        from app.services.llm_registry_service import ResolvedProvider
        resolved = ResolvedProvider(provider_id='p', provider_name='fixture', api_base='http://fixture',
                                    api_key='fixture', api_base_fingerprint='fixture', model_id='m',
                                    model_alias='qwen', model_name='qwen3.8-27b', capability='chat',
                                    task_name='document_rag_answerability', config_version=1)
        client = object.__new__(LLMClient)
        client.settings = SimpleNamespace(model_registry_enabled='true', llm_max_tokens=2000,
                                          llm_reasoning_split=False, llm_retry_attempts=0,
                                          llm_enable_thinking=False, default_model_version='fixture')
        payloads = []
        response = MagicMock(status_code=200)
        response.json.return_value = {'choices': [{'finish_reason': 'stop', 'message': {
            'content': json.dumps({'resolved_claims': [], 'unresolved_claims': []})}}], 'usage': {}}
        response.raise_for_status.return_value = None
        client._http = MagicMock()
        client._http.post.side_effect = lambda url, json, headers: (payloads.append(json), response)[1]
        with patch('app.llm.client.load_prompt', return_value='prompt'), \
             patch('app.llm.client.get_effective_qwen36_thinking_mode', side_effect=AssertionError('global thinking')), \
             patch('app.llm.client.resolve_provider_for_task', side_effect=AssertionError('global route')), \
             patch.object(client, '_record_attempt_audit'):
            for schema in (DocumentRagAnswerabilityResult.model_json_schema(), None):
                result, meta = client.call_structured(
                    task_name='document_rag_answerability', context={'question': 'q'},
                    output_model=DocumentRagAnswerabilityResult, model_override='qwen3.8-27b',
                    deterministic=True, response_json_schema=schema, exact_resolved=resolved,
                    thinking_mode_override='disabled',
                    source_context_override={'source_kind':'patient_record','source_id':'v'})
                self.assertEqual(meta['llm_mode'], 'remote')
                self.assertEqual(result['resolved_claims'], [])
            response.json.return_value = {'choices': [{'finish_reason': 'stop',
                'message': {'content': '模型说明，不含结构化内容'}}], 'usage': {}}
            with self.assertRaisesRegex(ValueError, 'structured_output_invalid') as failed:
                client.call_structured(
                    task_name='document_rag_answerability', context={'question': 'q'},
                    output_model=DocumentRagAnswerabilityResult, model_override='qwen3.8-27b',
                    deterministic=True, response_json_schema=None, exact_resolved=resolved,
                    thinking_mode_override='disabled',
                    source_context_override={'source_kind':'patient_record','source_id':'v'})
            self.assertEqual(failed.exception.raw_excerpt, '模型说明，不含结构化内容')
        self.assertIn('tools', payloads[0])
        self.assertNotIn('tools', payloads[1])
        for payload in payloads:
            self.assertEqual(payload['model'], 'qwen3.8-27b')
            self.assertIs(payload['enable_thinking'], False)


if __name__ == '__main__':
    unittest.main()
