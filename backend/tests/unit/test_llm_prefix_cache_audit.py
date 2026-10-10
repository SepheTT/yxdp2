"""Provider cache measurements survive both audit owners and streaming usage."""
from tests.support import test_env  # noqa: F401
import asyncio
import json
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from app.llm.usage import cached_prompt_tokens


class PrefixCacheAuditTests(unittest.TestCase):
    def test_measurement_preserves_zero_and_unknown(self):
        for usage, expected in [({}, None), (None, None), ({'prompt_tokens_details': None}, None),
                ({'prompt_tokens_details': {'cached_tokens': 0}}, 0),
                ({'prompt_tokens_details': {'cached_tokens': 38272}}, 38272),
                ({'prompt_tokens_details': {'cached_tokens': -1}}, None),
                ({'prompt_tokens_details': {'cached_tokens': True}}, None),
                ({'prompt_tokens_details': {'cached_tokens': '123'}}, None)]:
            with self.subTest(usage=usage):
                self.assertEqual(cached_prompt_tokens(usage), expected)

    def check_owner(self, owner, usage, expected):
        conn = MagicMock()
        @contextmanager
        def connection():
            yield conn
        resolved = SimpleNamespace(task_name='general_task', capability='chat', provider_id='p',
            provider_name='p', api_base_fingerprint='test', model_id='m', model_alias='m', config_version=1)
        with patch('app.llm.' + owner + '.get_conn', connection), patch(
                'app.llm.' + owner + '.record_llm_call_with_policy', return_value='audit') as record:
            if owner == 'client':
                from app.llm.client import LLMClient
                client = object.__new__(LLMClient)
                client.settings = SimpleNamespace(model_registry_enabled='true')
                client._record_attempt_audit(source={'source_kind':'general_run','source_id':'run'},
                    resolved=resolved, task_name='general_task', logical_call_id='call',retry_index=0,
                    request_hash='hash',status_code=200,elapsed_ms=12,usage=usage,error=None,
                    api_base='',model_name='m',generation_controls={})
            else:
                from app.llm.registry_runtime import record_chat_completion_attempt
                target=SimpleNamespace(registry_mode='true',resolved=resolved,
                    source_context={'source_kind':'general_run','source_id':'run'},task_name='general_task',
                    api_base='',model_name='m')
                record_chat_completion_attempt(target,logical_call_id='call',retry_index=0,
                    request_hash_value='hash',status_code=200,elapsed_ms=12,usage=usage)
            self.assertEqual(record.call_args.kwargs['cached_prompt_tokens'], expected)
            conn.commit.assert_called_once()

    def test_client_measurements(self):
        for n in [None, 0, 38272]:
            with self.subTest(n=n):
                self.check_owner('client', {} if n is None else {'prompt_tokens_details':{'cached_tokens':n}}, n)

    def test_registry_measurements(self):
        for n in [None, 0, 38272]:
            with self.subTest(n=n):
                self.check_owner('registry_runtime', {} if n is None else {'prompt_tokens_details':{'cached_tokens':n}}, n)

    def test_native_stream_terminal_usage_reaches_registry(self):
        from app.services.general_task_service import _parse_stream_tool_response
        for n in [None, 0, 2048]:
            with self.subTest(n=n):
                usage={'prompt_tokens':3000,'completion_tokens':1}
                if n is not None: usage['prompt_tokens_details']={'cached_tokens':n}
                chunks=[{'choices':[{'delta':{'content':'OK'},'finish_reason':'stop'}]},
                        {'choices':[],'usage':usage}]
                raw='\n'.join('data: '+json.dumps(c) for c in chunks)+'\ndata: [DONE]\n'
                parsed=_parse_stream_tool_response(raw,strip_think=True)
                self.check_owner('registry_runtime',parsed['usage'],n)

    def test_node_stream_usage_reaches_registry_without_later_empty_overwrite(self):
        from app.llm.chat_stream import stream_chat_completion_to_target
        from tests.unit.test_agent_model_stream import _Client, _Response, _target
        for n in [None,0,2048]:
            with self.subTest(n=n):
                raw={'prompt_tokens':3000,'completion_tokens':1}
                if n is not None:raw['prompt_tokens_details']={'cached_tokens':n}
                chunks=[{'choices':[{'delta':{'content':'OK'},'finish_reason':'stop'}]},
                        {'choices':[],'usage':raw}, {'choices':[],'usage':{}}]
                _Client.response=_Response(['data: '+json.dumps(c) for c in chunks]+['data: [DONE]'])
                async def consume():
                    return [event async for event in stream_chat_completion_to_target(
                        _target(), messages=[], emit_terminal_receipt=True)]
                with patch('app.llm.chat_stream.httpx.AsyncClient',_Client), patch(
                        'app.llm.chat_stream.record_chat_completion_attempt',return_value='audit') as audit:
                    events=asyncio.run(consume())
                usage=audit.call_args.kwargs['usage']
                self.assertEqual(events[-1].data['usage'],usage)
                self.check_owner('registry_runtime',usage,n)

    def test_insert_column_alignment(self):
        from app.services.llm_registry_service import record_llm_call
        with patch('app.services.llm_registry_service.fetch_one',return_value={}), patch(
                'app.services.llm_registry_service.execute') as execute:
            record_llm_call(object(),cached_prompt_tokens=38272,prompt_tokens=39406)
        _,sql,params=execute.call_args.args
        columns=[c.strip() for c in sql.split('(',1)[1].split(')',1)[0].split(',')]
        self.assertEqual(sql.count('%s'),len(params))
        self.assertEqual(params[columns.index('cached_prompt_tokens')],38272)
        self.assertEqual(params[columns.index('prompt_tokens')],39406)

    def test_expand_only_nullable_no_default(self):
        from app.core.database_pg import llm_call_audit
        column=llm_call_audit.c.cached_prompt_tokens
        self.assertTrue(column.nullable)
        self.assertIsNone(column.default)
        self.assertIsNone(column.server_default)
        from pathlib import Path
        source=Path('backend/app/core/database_pg.py').read_text()
        self.assertIn('ALTER TABLE llm_call_audit ADD COLUMN IF NOT EXISTS cached_prompt_tokens INTEGER',source)
