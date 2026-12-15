"""Provider-bound messages must work with strict single-system chat templates."""
from tests.support import test_env  # noqa: F401
import asyncio
import copy
import json
import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from app.core.config import get_settings
from app.llm.registry_runtime import ChatCompletionTarget, request_hash
from app.services.material_blocks.run_budget import LEGACY_ESTIMATE, estimate_tokens


PREFIX = '【系统提示】\n'
OBJECTS = ('用药', '医保/收费', '检查检验')


class ChatMessageOrderTests(unittest.TestCase):
    def setUp(self):
        self.settings = replace(get_settings(), llm_enabled=True, llm_mock_mode=False,
            llm_api_key='test-only', llm_retry_attempts=0, model_registry_enabled='false')
        self.target = ChatCompletionTarget(settings=self.settings, task_name='general_task',
            source_context={}, model_name='safe-model', api_base='https://provider.test/v1',
            api_key='test-only', registry_mode='false')
        self.enterContext(patch('app.services.runtime_limits.reserve_pool', return_value=None))
        self.enterContext(patch('app.services.runtime_limits.record_pool_usage'))
        from app.llm.provider_quota import QuotaCircuit
        self.enterContext(patch('app.llm.provider_quota.circuit', side_effect=lambda _: QuotaCircuit()))
        self.enterContext(patch('app.llm.chat_stream.circuit', side_effect=lambda _: QuotaCircuit()))

    def messages(self, obj):
        return [dict(role='system', content='固定规则'), dict(role='user', content=obj),
            dict(role='assistant', content=None, tool_calls=[dict(id='call-1', type='function',
                function=dict(name='read', arguments='{}'))]),
            dict(role='tool', tool_call_id='call-1', content='合成原文'),
            dict(role='system', content='续读/修复提醒\n保留原文')]

    def assert_sent(self, before, sent):
        expected = copy.deepcopy(before)
        for message in expected[1:]:
            if message['role'] == 'system':
                message.update(role='user', content=PREFIX + message['content'])
        self.assertEqual(sent, expected)

    def assert_sent_capacity(self, audit, payload):
        capacity = audit.call_args.kwargs['generation_params']['runtime_capacity']
        self.assertEqual(capacity['capacity_source'], 'unknown')
        estimate = capacity['input_estimate']
        self.assertEqual(estimate['formula_version'], LEGACY_ESTIMATE)
        self.assertEqual(estimate['estimated_prompt_tokens'], estimate_tokens(payload))

    def test_registry_boundary_normalizes_even_when_request_options_disabled(self):
        from app.llm.registry_runtime import post_chat_completion_to_target
        for obj in OBJECTS:
            for options in (True, False):
                with self.subTest(obj=obj, options=options):
                    messages = self.messages(obj)
                    original = copy.deepcopy(messages)
                    sent = []
                    def handle(request):
                        sent.append(json.loads(request.content))
                        return httpx.Response(200, json={'choices':[{'message':{'content':'ok'}, 'finish_reason':'stop'}]})
                    client = httpx.Client(transport=httpx.MockTransport(handle))
                    with patch('app.llm.registry_runtime.httpx.Client', return_value=client), \
                            patch('app.llm.registry_runtime.record_chat_completion_attempt') as audit:
                        post_chat_completion_to_target(self.target, messages=messages,
                            extra_payload={'messages':messages}, apply_request_options=options)
                    self.assert_sent(original, sent[0]['messages'])
                    self.assertEqual(messages, original)
                    self.assertEqual(audit.call_args.kwargs['request_hash_value'], request_hash(sent[0]))
                    self.assert_sent_capacity(audit, sent[0])

    def test_actual_table_first_turn_reminder_at_general_task_boundary(self):
        from app.services.structured_table_result_service import TableRowAccumulator
        from app.services.tool_loop_budget import ToolLoopBudget
        from app.services.general_task_service import _call_llm_with_tools
        for obj in OBJECTS:
            with self.subTest(obj=obj):
                acc = TableRowAccumulator(item_contract={'object_collection':'table_objects'})
                acc.loop_budget = ToolLoopBudget(SimpleNamespace())
                acc.item_snapshot = {'object_ids':[obj], 'check_ids':['c']}
                acc.steps = []
                messages = [dict(role='system',content='固定规则'), dict(role='user',content=obj),
                    dict(role='user',content='冻结输入')]
                acc.compact_history(messages, [{}], {})
                self.assertEqual([m['role'] for m in messages], ['system','user','user','system'])
                original = copy.deepcopy(messages)
                sent = []
                def handle(request):
                    sent.append(json.loads(request.content))
                    return httpx.Response(200,json={'choices':[{'message':{'content':'ok'},'finish_reason':'stop'}]})
                client = httpx.Client(transport=httpx.MockTransport(handle))
                with patch('app.services.general_task_service.get_settings',return_value=self.settings), \
                        patch('app.llm.registry_runtime.resolve_chat_completion_target',return_value=self.target), \
                        patch('app.services.general_task_service.httpx.Client',return_value=client), \
                        patch('app.llm.registry_runtime.record_chat_completion_attempt') as audit:
                    _call_llm_with_tools(messages, [])
                self.assert_sent(original, sent[0]['messages'])
                self.assertEqual(messages, original)
                self.assertEqual(audit.call_args.kwargs['request_hash_value'],request_hash(sent[0]))
                self.assert_sent_capacity(audit, sent[0])

    def test_agent_gateway_async_stream_boundary_and_hash(self):
        from app.llm.chat_stream import stream_chat_completion_to_target
        for obj in OBJECTS:
            with self.subTest(obj=obj):
                messages = self.messages(obj)
                original = copy.deepcopy(messages)
                sent = []
                def handle(request):
                    sent.append(json.loads(request.content))
                    return httpx.Response(200, text='data: '+json.dumps({'choices':[{'delta':{'content':'ok'},'finish_reason':'stop'}]})+'\n\ndata: [DONE]\n\n')
                client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
                async def call():
                    return [e async for e in stream_chat_completion_to_target(self.target,
                        messages=messages, emit_terminal_receipt=True)]
                with patch('app.llm.chat_stream.httpx.AsyncClient',return_value=client), \
                        patch('app.llm.chat_stream.record_chat_completion_attempt',return_value='audit') as audit:
                    asyncio.run(call())
                self.assert_sent(original, sent[0]['messages'])
                self.assertEqual(messages, original)
                self.assertEqual(audit.call_args.kwargs['request_hash_value'],request_hash(sent[0]))
                self.assert_sent_capacity(audit, sent[0])

    def test_client_exact_tools_boundary_and_hash(self):
        from app.llm.client import LLMClient
        from app.services.llm_registry_service import ResolvedProvider
        resolved = ResolvedProvider(provider_id='p',provider_name='p',api_base=self.target.api_base,
            api_key='test-only',api_base_fingerprint='fp',model_id='m',model_alias='safe-model',
            model_name='safe-model',capability='chat',task_name='general_task',config_version=1)
        for obj in OBJECTS:
            with self.subTest(obj=obj):
                messages = self.messages(obj)
                original = copy.deepcopy(messages)
                sent = []
                def handle(request):
                    sent.append(json.loads(request.content))
                    return httpx.Response(200,json={'choices':[{'message':{'content':'ok'},'finish_reason':'stop'}]})
                client = LLMClient.__new__(LLMClient)
                client.settings = self.settings
                client._http = httpx.Client(transport=httpx.MockTransport(handle))
                with client._http, patch.object(client,'_record_attempt_audit') as audit:
                    client.chat_tools_exact(task_name='general_task',resolved=resolved,
                        messages=messages,tools=[])
                self.assert_sent(original,sent[0]['messages'])
                self.assertEqual(messages,original)
                self.assertEqual(audit.call_args.kwargs['request_hash'],request_hash(sent[0]))

    def test_structured_multimodal_boundary_keeps_image_blocks(self):
        from app.llm.client import LLMClient
        image = [dict(type='text',text='合成图像'),dict(type='image_url',image_url={'url':'data:image/png;base64,AA=='})]
        before = copy.deepcopy(image)
        sent = []
        def handle(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'message':{'content':'{"ok":true}'},'finish_reason':'stop'}]})
        client = LLMClient.__new__(LLMClient)
        client.settings = self.settings
        client._http = httpx.Client(transport=httpx.MockTransport(handle))
        with client._http, patch.object(client,'_record_attempt_audit') as audit:
            client._remote_response(task_name='synthetic',context={},system_prompt='固定规则',
                task_prompt='',template_prompt='',allowed_tools=[],user_content_override=image)
        self.assertEqual(sent[0]['messages'],[dict(role='system',content='固定规则'),dict(role='user',content=image)])
        self.assertEqual(image,before)
        self.assertEqual(audit.call_args.kwargs['request_hash'],request_hash(sent[0]))

    def test_general_task_hash_and_generation_params_follow_final_output_limit(self):
        from app.services.general_task_service import _call_llm_with_tools
        from app.services.tool_loop_budget import ToolLoopBudget
        budget = ToolLoopBudget(SimpleNamespace())
        budget.max_output = 123
        sent = []
        def handle(request):
            sent.append(json.loads(request.content))
            return httpx.Response(200,json={'choices':[{'message':{'content':'ok'},'finish_reason':'stop'}]})
        client = httpx.Client(transport=httpx.MockTransport(handle))
        with budget.activate(), patch('app.services.general_task_service.get_settings',return_value=self.settings), \
                patch('app.llm.registry_runtime.resolve_chat_completion_target',return_value=self.target), \
                patch('app.services.general_task_service.httpx.Client',return_value=client), \
                patch('app.llm.registry_runtime.record_chat_completion_attempt') as audit:
            _call_llm_with_tools(self.messages('合成'),[],max_tokens=512)
        self.assertEqual(sent[0]['max_tokens'],123)
        self.assertEqual(audit.call_args.kwargs['request_hash_value'],request_hash(sent[0]))
        self.assertEqual(audit.call_args.kwargs['generation_params']['max_tokens'],123)

    def test_packet_count_receipt_matches_normalized_payload(self):
        from tests.support.packet_v2 import frozen
        from app.services.packet_v2_capacity import count_request, payload_for, validate_count
        from app.services.per_check_packet_contract import digest
        for obj in OBJECTS:
            with self.subTest(obj=obj):
                f = frozen()
                messages = self.messages(obj)
                original = copy.deepcopy(messages)
                payload = payload_for(f,messages)
                receipt = count_request(f,messages)
                self.assert_sent(original,payload['messages'])
                self.assertEqual(receipt['messages_hash'],digest(payload['messages']))
                self.assertEqual(receipt,count_request(f,payload['messages']))
                validate_count(f,messages,receipt)
                self.assertEqual(messages,original)

    def test_real_packet_and_scope_repair_messages(self):
        from app.services.per_object_scope_service import messages as scope_messages
        from app.services.per_check_packet_service import messages as packet_messages
        from app.llm.chat_messages import normalize_chat_messages
        for obj in OBJECTS:
            resource = dict(check=dict(check_id='c',instruction='核对'+obj),object=dict(object_id='o'),
                input=dict(originals=[],fields={},gaps=[]))
            for messages in (scope_messages({'text':obj},[],error='format'),packet_messages(resource,feedback=['format'])):
                self.assertEqual([m['role'] for m in messages],['system','user','system'])
                self.assert_sent(messages,normalize_chat_messages(messages))

    def test_prefix_multimodal_tool_pairs_and_idempotence(self):
        from app.llm.chat_messages import normalize_chat_messages
        for initial in ([],[dict(role='user',content='先有用户')], [dict(role='system',content='首条')]):
            messages = initial + [dict(role='system',content='\n'),dict(role='system',content=''),
                *self.messages('synthetic')[2:4],dict(role='system',name='host',content=[
                    dict(type='text',text='原文'),dict(type='image_url',image_url={'url':'synthetic'})])]
            before = copy.deepcopy(messages)
            first = normalize_chat_messages(messages)
            second = normalize_chat_messages(first)
            self.assertEqual(first,second)
            self.assertEqual(first[0],before[0])
            self.assertEqual(messages,before)
            self.assertTrue(all(m['role'] != 'system' for m in first[1:]))
            self.assertEqual(first[-1]['content'],[dict(type='text',text=PREFIX),*before[-1]['content']])
            self.assertEqual(first[-1]['name'],'host')
            # Growing a conversation does not rewrite the already-sent prefix.
            later = normalize_chat_messages(messages + [dict(role='system',content='下一轮')])
            self.assertEqual(later[:len(first)],first)


if __name__ == '__main__':
    unittest.main()
