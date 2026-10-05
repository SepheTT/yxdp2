"""F: constructed provider fields, not historical provider response evidence."""
import asyncio
import json
import unittest
from unittest.mock import patch
from app.llm.chat_stream import stream_chat_completion_to_target
from app.llm.registry_runtime import request_hash
from backend.tests.unit.test_agent_model_stream import _Client, _Response, _target


class ResponseObservationTests(unittest.IsolatedAsyncioTestCase):
    async def run_stream(self,choice,usage=None):
        _Client.response=_Response(['data: '+json.dumps({'choices':[choice],'usage':usage}), 'data: [DONE]'])
        observation={}
        with patch('app.llm.chat_stream.httpx.AsyncClient',_Client), patch('app.llm.chat_stream.record_chat_completion_attempt',return_value='audit-F'):
            events=[e async for e in stream_chat_completion_to_target(_target(),messages=[{'role':'user','content':'资料'}],
                tools=[{'type':'function','function':{'name':'check','parameters':{'type':'object'}}}],
                emit_terminal_receipt=True,capture_response_shape=True,transport_observation=observation)]
        return events,observation

    async def test_exact_final_payload_parameters_hash_and_unknown_reasoning_usage(self):
        events,obs=await self.run_stream({'delta':{'reasoning_content':'不能保存的推理'},'finish_reason':'length'})
        self.assertEqual(request_hash(_Client.last_stream_kwargs['json']),obs['request']['payload_hash'])
        self.assertEqual('auto',obs['request']['parameters']['tool_choice'])
        self.assertNotIn('stub-key',json.dumps(obs))
        self.assertNotIn('不能保存',json.dumps(obs,ensure_ascii=False))
        self.assertIsNone(obs['response_shape']['reasoning_usage_tokens'])
        self.assertTrue(obs['response_shape']['observation_complete'])
        self.assertEqual(['terminal_receipt'],[e.type for e in events])

    async def test_nonstandard_message_and_unknown_fields_observed_but_never_executed(self):
        events,obs=await self.run_stream({'message':{'tool_calls':[{'id':'x','function':{'name':'check','arguments':'{}'}}]},
            'delta':{'unfamiliar_field':'not an instruction'},'finish_reason':'length'})
        self.assertEqual(['terminal_receipt'],[e.type for e in events])
        self.assertIn('message.tool_calls',obs['response_shape']['fields'])
        self.assertIn('delta.unfamiliar_field',obs['response_shape']['fields'])
        self.assertEqual([],obs['response_shape']['standard_tool_calls'])

    async def test_sanitizer_lengths_and_reported_reasoning_usage(self):
        content='<｜｜DSML｜｜tool_calls><｜｜DSML｜｜invoke name="x">do not execute</｜｜DSML｜｜invoke></｜｜DSML｜｜tool_calls>'
        events,obs=await self.run_stream({'delta':{'content':content},'finish_reason':'length'},
            {'completion_tokens':16,'completion_tokens_details':{'reasoning_tokens':12}})
        self.assertEqual(len(content.encode()),obs['response_shape']['content_before_sanitizer_utf8_bytes'])
        self.assertEqual(0,obs['response_shape']['content_after_sanitizer_utf8_bytes'])
        self.assertEqual(12,obs['response_shape']['reasoning_usage_tokens'])
        self.assertEqual(['terminal_receipt'],[e.type for e in events])

    async def test_complete_and_truncated_standard_arguments_distinguished_without_repair(self):
        for arguments,status in [('{"action":"stop"}','object'),('{"action":','invalid_or_incomplete')]:
            events,obs=await self.run_stream({'delta':{'tool_calls':[{'index':0,'id':'c1','function':{'name':'check','arguments':arguments}}]},'finish_reason':'tool_calls' if status=='object' else 'length'})
            self.assertEqual(status,obs['response_shape']['standard_tool_calls'][0]['json_status'])
            self.assertEqual(arguments,obs['response_shape']['standard_tool_calls'][0]['arguments'])
            self.assertEqual(status=='object',any(e.type=='tool_call_done' for e in events))

    async def test_cancellation_is_partial_observation_not_a_fabricated_terminal(self):
        class Waiting(_Response):
            async def aiter_lines(self):
                yield 'data: {"choices":[{"delta":{"content":"已开始"}}]}'
                await asyncio.Future()
        _Client.response=Waiting([]);obs={}
        with patch('app.llm.chat_stream.httpx.AsyncClient',_Client), patch('app.llm.chat_stream.record_chat_completion_attempt',return_value='audit-F'):
            stream=stream_chat_completion_to_target(_target(),messages=[],emit_terminal_receipt=True,
                capture_response_shape=True,transport_observation=obs)
            self.assertEqual('text',(await anext(stream)).type)
            pending=asyncio.create_task(anext(stream));await asyncio.sleep(0);pending.cancel()
            with self.assertRaises(asyncio.CancelledError):await pending
        self.assertFalse(obs['response_shape']['observation_complete'])
        self.assertEqual('CancelledError',obs['response_shape']['exit_kind'])


if __name__=='__main__':unittest.main()
