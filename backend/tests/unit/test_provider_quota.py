"""Offline HTTP responses and isolated circuit tests; never sends model traffic."""
from tests.support import test_env  # noqa: F401
import asyncio
import shutil
import socket
import subprocess
import threading
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch
import httpx
import redis
from pydantic import BaseModel
from app.llm import provider_quota as quota
from app.llm.registry_runtime import ChatCompletionTarget, post_chat_completion_to_target
from app.core.config import get_settings

class QuotaTests(unittest.TestCase):
    def setUp(self):
        quota._local.clear()
        self.addCleanup(quota._local.clear)
        self.enterContext(patch.object(quota, 'circuit', side_effect=lambda settings: quota.QuotaCircuit()))
        self.enterContext(patch('app.llm.chat_stream.circuit', side_effect=lambda settings: quota.QuotaCircuit()))

    def test_explicit_billing_and_disabled_codes_and_documented_messages(self):
        for code in ('Arrearage','insufficient_quota','AccountOverdue','account_deactivated',
                     'AccountDisabled','billing_hard_limit_reached','InsufficientBalance'):
            with self.subTest(code=code):
                self.assertIsNotNone(quota.quota_code({'error':{'code':code,'message':'sensitive content'}}))
                self.assertIsNotNone(quota.quota_code({'code':code}))
                self.assertIsNotNone(quota.quota_code({'error':{'type':code}}))
        for message in quota._MESSAGES:
            self.assertIsNotNone(quota.quota_code({'error':{'message':message}}))

    def test_ordinary_bad_request_rate_quota_and_ambiguous_messages_do_not_trip(self):
        for body in ({'error':{'code':'invalid_request_error','message':'bad request'}},
                     {'error':{'code':'Throttling.RateQuota'}},
                     {'error':{'code':'Throttling.AllocationQuota'}},
                     {'error':{'message':'quota'}}, {'error':'Arrearage'}, None, []):
            self.assertIsNone(quota.quota_code(body))

    def target(self):
        settings=replace(get_settings(), llm_retry_attempts=2)
        return ChatCompletionTarget(settings=settings,task_name='quota_test',source_context={},
            model_name='safe-model',api_base='https://provider.test/v1',api_key='test-only',registry_mode='false')

    def invoke(self, status, body):
        calls=[]
        def transport(request):
            calls.append(request)
            return httpx.Response(status,json=body)
        client=httpx.Client(transport=httpx.MockTransport(transport))
        with patch('app.llm.registry_runtime.httpx.Client',return_value=client), \
             patch('app.llm.registry_runtime.record_chat_completion_attempt') as audit, \
             patch('app.llm.registry_runtime.time.sleep'):
            try:
                result=post_chat_completion_to_target(self.target(),messages=[{'role':'user','content':'synthetic'}])
            except Exception as exc: result=exc
        return result,calls,audit

    def test_quota_400_is_one_attempt_and_second_call_never_hits_transport(self):
        error,calls,audit=self.invoke(400,{'error':{'code':'Arrearage','message':'private echo'}})
        self.assertIsInstance(error,quota.ProviderQuotaExhausted)
        self.assertEqual(len(calls),1)
        self.assertEqual(audit.call_args.kwargs['status_code'],400)
        self.assertEqual(quota.audit_error_kind(audit.call_args.kwargs['error']),quota.CODE)
        self.assertNotIn('private echo',quota.audit_error_text(error))
        error,calls,audit=self.invoke(200,{'choices':[{'message':{'content':'ok'}}]})
        self.assertIsInstance(error,quota.ProviderQuotaExhausted)
        self.assertEqual(len(calls),0)
        self.assertIsNone(audit.call_args.kwargs['status_code'])

    def test_normal_400_and_429_no_account_pause_and_5xx_keep_three_attempts(self):
        for status,code,attempts in ((400,'InvalidParameter',1),(429,'Throttling.RateQuota',1),(503,'server_error',3)):
            with self.subTest(status=status):
                error,calls,audit=self.invoke(status,{'error':{'code':code,'message':'private echo'}})
                self.assertIsInstance(error,httpx.HTTPStatusError)
                self.assertEqual(len(calls),attempts)
                self.assertNotIn('private echo',quota.audit_error_text(error))
                self.assertEqual(quota._local,{})

    def test_insufficient_quota_on_429_and_disabled_on_403_pause(self):
        for status,code in ((429,'insufficient_quota'),(403,'AccountOverdue'),(401,'account_deactivated')):
            quota._local.clear()
            error,calls,_=self.invoke(status,{'error':{'type':code}})
            self.assertIsInstance(error,quota.ProviderQuotaExhausted)
            self.assertEqual(len(calls),1)

    def test_local_circuit_single_probe_provider_isolation_and_stale_success(self):
        now=[100.0]; breaker=quota.QuotaCircuit(clock=lambda:now[0])
        old=breaker.admit('a'); breaker.trip('a'); breaker.success('a',old)
        with self.assertRaises(quota.ProviderQuotaExhausted):breaker.admit('a')
        self.assertIsNone(breaker.admit('b'))
        now[0]+=60
        tokens=[]; rejected=[]
        def admit():
            try:tokens.append(breaker.admit('a'))
            except quota.ProviderQuotaExhausted: rejected.append(True)
        threads=[threading.Thread(target=admit) for _ in range(12)]
        for thread in threads:thread.start()
        for thread in threads:thread.join()
        self.assertEqual(len(tokens),1); self.assertEqual(len(rejected),11)
        breaker.trip('a'); breaker.success('a',tokens[0])
        with self.assertRaises(quota.ProviderQuotaExhausted):breaker.admit('a')
        now[0]+=60; probe=breaker.admit('a'); breaker.success('a',probe)
        self.assertIsNone(breaker.admit('a'))

    def test_probe_failure_or_dead_worker_eventually_releases_probe_slot(self):
        now=[0]; breaker=quota.QuotaCircuit(clock=lambda:now[0]); breaker.trip('a')
        now[0]=60; first=breaker.admit('a')
        with self.assertRaises(quota.ProviderQuotaExhausted):breaker.admit('a')
        now[0]=660; self.assertNotEqual(first,breaker.admit('a'))

    def test_stream_http_quota_is_audited_and_raised_even_with_receipt_consumer(self):
        from app.llm.chat_stream import stream_chat_completion_to_target
        calls=[]
        async def handle(request):
            calls.append(request)
            return httpx.Response(400,json={'error':{'code':'Arrearage','message':'private'}})
        client=httpx.AsyncClient(transport=httpx.MockTransport(handle))
        async def execute():
            return [event async for event in stream_chat_completion_to_target(self.target(),
                messages=[{'role':'user','content':'synthetic'}],emit_terminal_receipt=True)]
        with patch('app.llm.chat_stream.httpx.AsyncClient',return_value=client), \
             patch('app.llm.chat_stream.record_chat_completion_attempt',return_value='audit') as audit:
            with self.assertRaises(quota.ProviderQuotaExhausted):asyncio.run(execute())
        self.assertEqual(len(calls),1)
        self.assertIsInstance(audit.call_args.kwargs['error'],quota.ProviderQuotaExhausted)

    def test_stream_provider_message_is_not_audited_and_context_overflow_survives(self):
        from app.llm.chat_stream import stream_chat_completion_to_target
        import json
        for code,message,expected in [('InvalidParameter','private echo','agent_model_stream_error'),
                                     ('context_length_exceeded','input too long; private echo','agent_context_overflow_v1')]:
            content='data: '+json.dumps({'error':{'code':code,'message':message}})+'\n\n'
            client=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,content=content)))
            async def execute():return [e async for e in stream_chat_completion_to_target(self.target(),messages=[],emit_terminal_receipt=True)]
            with patch('app.llm.chat_stream.httpx.AsyncClient',return_value=client), \
                 patch('app.llm.chat_stream.record_chat_completion_attempt',return_value='audit') as audit:
                events=asyncio.run(execute())
            self.assertEqual(events[-1].data['error_code'],expected)
            self.assertNotIn('private echo',quota.audit_error_text(audit.call_args.kwargs['error']))

    def test_stream_success_closes_half_open_circuit(self):
        from app.llm.chat_stream import stream_chat_completion_to_target
        now=[0]; breaker=quota.QuotaCircuit(clock=lambda:now[0]); target=self.target()
        identity=quota.provider_identity(target.resolved,target.api_base); breaker.trip(identity); now[0]=60
        client=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(200,
            content=b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')))
        async def execute():return [e async for e in stream_chat_completion_to_target(target,messages=[])]
        with patch('app.llm.chat_stream.circuit',return_value=breaker), \
             patch('app.llm.chat_stream.httpx.AsyncClient',return_value=client), \
             patch('app.llm.chat_stream.record_chat_completion_attempt',return_value='audit'):
            asyncio.run(execute())
        self.assertIsNone(breaker.admit(identity))

    def test_tools_transport_quota_does_not_enter_retry_loop(self):
        from app.services import general_task_service as tasks
        target=self.target()
        target=replace(target,settings=replace(target.settings,llm_mock_mode=False,llm_enabled=True,llm_api_key='test-only'))
        calls=[]
        def handle(request):
            calls.append(request)
            return httpx.Response(400,json={'error':{'code':'Arrearage'}})
        client=httpx.Client(transport=httpx.MockTransport(handle))
        with patch.object(tasks,'get_settings',return_value=target.settings), \
             patch('app.llm.registry_runtime.resolve_chat_completion_target',return_value=target), \
             patch.object(tasks.httpx,'Client',return_value=client), \
             patch('app.llm.registry_runtime.record_chat_completion_attempt') as audit:
            with self.assertRaises(quota.ProviderQuotaExhausted):tasks._call_llm_with_tools([],[])
        self.assertEqual(len(calls),1);self.assertEqual(audit.call_count,1)
        self.assertIsInstance(audit.call_args.kwargs['error'],quota.ProviderQuotaExhausted)

    def test_registry_audit_writes_only_classification_code_not_response_or_request(self):
        from app.llm.registry_runtime import record_chat_completion_attempt
        target=replace(self.target(),registry_mode='true',resolved=SimpleNamespace(
            capability='chat',provider_id='test',provider_name='test',api_base_fingerprint='test',
            model_id='test',model_alias='test',config_version=1))
        @contextmanager
        def connection():yield Mock()
        with patch('app.llm.registry_runtime.get_conn',connection), \
             patch('app.llm.registry_runtime.record_llm_call_with_policy',return_value='audit') as record:
            record_chat_completion_attempt(target,logical_call_id='logical',retry_index=0,
                request_hash_value='hash',status_code=400,elapsed_ms=1,
                error=quota.ProviderQuotaExhausted('Arrearage',400))
        fields=record.call_args.kwargs
        self.assertEqual(fields['error_kind'],quota.CODE)
        self.assertEqual(fields['error_text'],'provider_quota_exhausted; provider_code=Arrearage; http_status=400')
        self.assertNotIn('response_body',fields['error_text'])

    def test_structured_exact_call_propagates_quota_without_fallback(self):
        from app.llm.client import LLMClient
        class Output(BaseModel): value:str
        target=SimpleNamespace(provider_id='structured',model_name='safe-model',api_base='https://provider.test',api_key='test-only',task_name='patient_record_fact_admin_v1',capability='chat',
            model_id='safe-id',model_alias='safe-model',provider_name='synthetic',config_version=1)
        client=LLMClient()
        client.settings=self.target().settings
        self.addCleanup(client._http.close)
        client._http=httpx.Client(transport=httpx.MockTransport(lambda request:httpx.Response(400,json={'error':{'code':'Arrearage'}})))
        self.addCleanup(client._http.close)
        with patch.object(client,'_record_attempt_audit') as audit:
            with self.assertRaises(quota.ProviderQuotaExhausted):
                client.call_structured_exact(task_name='patient_record_fact_admin_v1',context={},output_model=Output,
                    resolved=target,source_context={'source_kind':'patient_record','source_id':'synthetic'})
        self.assertEqual(audit.call_count,1)

class SharedRedisCircuitTests(unittest.TestCase):
    def test_independent_workers_share_one_probe_and_recovery(self):
        executable=shutil.which('redis-server')
        if not executable:self.skipTest('redis-server unavailable')
        # Ephemeral test server, never the live application Redis port/database.
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        process=subprocess.Popen([executable,'--bind','127.0.0.1','--port',str(port),
            '--save','','--appendonly','no'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        self.addCleanup(lambda:process.wait(timeout=5))
        self.addCleanup(process.terminate)
        client=redis.Redis(host='127.0.0.1',port=port,db=15)
        self.addCleanup(client.close)
        for _ in range(100):
            try:client.ping();break
            except redis.ConnectionError:time.sleep(.01)
        a=quota.QuotaCircuit(client); b=quota.QuotaCircuit(client)
        # Separate local caches simulate separate worker processes.
        a.local={}; b.local={}
        a.trip('shared')
        with self.assertRaises(quota.ProviderQuotaExhausted):b.admit('shared')
        client.delete(a.keys('shared')[1]);a.local.clear()
        probe=b.admit('shared')
        with self.assertRaises(quota.ProviderQuotaExhausted):a.admit('shared')
        b.success('shared',probe)
        a.local.clear();self.assertIsNone(a.admit('shared'))
        # Unrelated provider remains callable throughout an open interval.
        a.trip('shared');self.assertIsNone(b.admit('other'))


class ProviderErrorCodeAuditTests(unittest.TestCase):
    def test_http_error_audit_keeps_code_but_never_message(self):
        from app.llm.provider_quota import audit_error_text
        request = httpx.Request("POST", "https://gateway.invalid/v1/chat/completions")
        cases = [
            ('{"error":{"code":"InvalidParameter","type":"invalid_request_error","message":"patient text"}}',
             'provider_http_error; http_status=400; provider_code=InvalidParameter; provider_type=invalid_request_error'),
            ('not json', 'provider_http_error; http_status=400'),
            ('{"error":{"code":"code with spaces and text"}}', 'provider_http_error; http_status=400'),
        ]
        for body, expected in cases:
            response = httpx.Response(400, request=request, content=body.encode())
            text = audit_error_text(httpx.HTTPStatusError("x", request=request, response=response))
            self.assertEqual(text, expected)
            self.assertNotIn('patient text', text)
