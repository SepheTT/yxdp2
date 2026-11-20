"""Offline HTTP responses and isolated circuit tests; never sends model traffic."""
from tests.support import test_env  # noqa: F401
import asyncio
import shutil
import socket
import subprocess
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import Context
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
import httpx
import redis
from pydantic import BaseModel
from psycopg.pq import TransactionStatus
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

    def test_guarded_probe_releases_gate_on_non_quota_failures(self):
        for outcome in (400, 503, httpx.ReadTimeout, httpx.ConnectError, asyncio.CancelledError):
            with self.subTest(outcome=outcome):
                now = [0.0]
                breaker = quota.QuotaCircuit(clock=lambda: now[0])
                provider = quota.provider_identity(None, 'https://probe.test')
                breaker.trip(provider, 'insufficient_quota')
                now[0] = 60

                def handle(request):
                    if isinstance(outcome, int):
                        return httpx.Response(outcome, json={'error': {'code': 'ordinary_error'}})
                    raise outcome('synthetic probe failure')

                with httpx.Client(transport=httpx.MockTransport(handle)) as client, \
                     patch.object(quota, 'circuit', return_value=breaker):
                    def send():
                        return quota.guarded_post(client, 'https://probe.test', settings=None,
                                                  api_base='https://probe.test')
                    if isinstance(outcome, int):
                        self.assertEqual(send().status_code, outcome)
                    else:
                        with self.assertRaises(outcome):
                            send()
                next_probe = breaker.admit(provider)
                self.assertIsNotNone(next_probe)
                with self.assertRaises(quota.ProviderQuotaExhausted) as blocked:
                    breaker.admit(provider)
                self.assertTrue(blocked.exception.waitable)

    def test_guarded_waits_through_cooldown_and_another_probe_then_staggers(self):
        now = [0.0]
        probe = None
        breaker = quota.QuotaCircuit(clock=lambda: now[0])
        provider = quota.provider_identity(None, 'https://wait.test')
        breaker.trip(provider, 'insufficient_quota')

        def sleep(seconds):
            nonlocal probe
            now[0] += seconds
            if now[0] == 60:
                probe = breaker.admit(provider)
                self.assertIsNotNone(probe)
            if now[0] == 62:
                breaker.success(provider, probe)

        def handle(request):
            self.assertEqual(now[0], 64)
            self.assertEqual(request.extensions['timeout']['read'], 16)
            return httpx.Response(200)

        with httpx.Client(transport=httpx.MockTransport(handle)) as client, \
             patch.object(quota, 'circuit', return_value=breaker), \
             patch.object(quota.time, 'monotonic', side_effect=lambda: now[0]), \
             patch.object(quota.time, 'sleep', side_effect=sleep), \
             patch.object(quota.random, 'uniform', return_value=2) as jitter:
            response = quota.guarded_post(client, 'https://wait.test', settings=None, api_base='https://wait.test',
                                          deadline=80, timeout=90)
        self.assertEqual(response.status_code, 200)
        jitter.assert_called_once_with(0, 3)

    def test_fresh_trip_during_stagger_requires_another_stagger(self):
        blocked = quota.ProviderQuotaExhausted(waitable=True)
        admissions = [blocked, None, blocked, None, None]
        breaker = quota.QuotaCircuit()
        with patch.object(quota.random, 'uniform', side_effect=[.25, .5]) as jitter, \
             patch.object(quota.time, 'sleep') as sleep, \
             patch.object(breaker, 'admit', side_effect=admissions) as admit:
            self.assertEqual(quota._wait_or_admit(breaker, 'provider', 10), (None, True))
        self.assertEqual(admit.call_count, 5)
        self.assertEqual(jitter.call_count, 2)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [1, .25, 1, .5])

        with patch.object(quota.random, 'uniform', side_effect=[.25, .5]) as jitter, \
             patch.object(quota.asyncio, 'sleep', new_callable=AsyncMock) as sleep, \
             patch.object(breaker, '_admit_async', new=AsyncMock(side_effect=admissions)) as admit:
            self.assertIsNone(asyncio.run(breaker.wait_or_admit_async('provider', 10)))
        self.assertEqual(admit.await_count, 5)
        self.assertEqual(jitter.call_count, 2)
        self.assertEqual([call.args[0] for call in sleep.await_args_list], [1, .25, 1, .5])

    def test_guarded_billing_codes_and_legacy_marker_never_wait(self):
        breaker = quota.QuotaCircuit()
        provider = quota.provider_identity(None, 'https://billing.test')
        client = Mock()
        with patch.object(quota, 'circuit', return_value=breaker), patch.object(quota.time, 'sleep') as sleep:
            for code in (*quota._CODES.values(), quota.CODE):
                if code == 'insufficient_quota':
                    continue
                breaker.trip(provider, code)
                with self.assertRaises(quota.ProviderQuotaExhausted):
                    quota.guarded_post(client, 'https://billing.test', settings=None, api_base='https://billing.test')
        sleep.assert_not_called()
        client.post.assert_not_called()

    def test_guarded_wait_timeout_uses_caller_deadline_and_preserves_exception(self):
        now = [0.0]
        breaker = quota.QuotaCircuit(clock=lambda: now[0])
        provider = quota.provider_identity(None, 'https://deadline.test')
        breaker.trip(provider, 'insufficient_quota')
        client = Mock()

        def sleep(seconds):
            now[0] += seconds

        with patch.object(quota, 'circuit', return_value=breaker), \
             patch.object(quota.time, 'monotonic', side_effect=lambda: now[0]), \
             patch.object(quota.time, 'sleep', side_effect=sleep) as wait:
            with self.assertRaises(quota.ProviderQuotaExhausted) as blocked:
                quota.guarded_post(client, 'https://deadline.test', settings=None, api_base='https://deadline.test', deadline=2.5)
        self.assertEqual([call.args[0] for call in wait.call_args_list], [1, 1, .5])
        error = blocked.exception
        self.assertEqual((str(error), error.provider_code, error.status_code, error.request_sent, error.retryable),
                         (quota.MESSAGE, 'circuit_open', None, False, False))
        client.post.assert_not_called()

    def test_guarded_wait_stops_at_150_seconds_during_probe(self):
        now = [0.0]
        breaker = quota.QuotaCircuit(clock=lambda: now[0])
        provider = quota.provider_identity(None, '')
        breaker.trip(provider, 'insufficient_quota')
        now[0] = 60
        probe = breaker.admit(provider)
        client = Mock()

        def sleep(seconds):
            now[0] += seconds

        with patch.object(quota, 'circuit', return_value=breaker), \
             patch.object(quota.time, 'monotonic', side_effect=lambda: now[0]), \
             patch.object(quota.time, 'sleep', side_effect=sleep) as wait:
            with self.assertRaises(quota.ProviderQuotaExhausted):
                quota.guarded_post(client, 'https://blocked.test', settings=None)
        self.assertEqual((now[0], wait.call_count), (210, 150))
        client.post.assert_not_called()
        breaker.success(provider, probe)

    def test_guarded_wait_is_disabled_while_holding_an_open_transaction(self):
        from app.core import database
        from app.core.request_transaction import REQUEST_DB_CONNECTIONS, RequestTransactionMiddleware
        breaker = quota.QuotaCircuit()
        provider = quota.provider_identity(None, 'https://held.test')
        breaker.trip(provider, 'insufficient_quota')
        client = Mock()
        outer = Mock(info=SimpleNamespace(transaction_status=TransactionStatus.INTRANS))
        idle = Mock(info=SimpleNamespace(transaction_status=TransactionStatus.IDLE))

        def send():
            with self.assertRaises(quota.ProviderQuotaExhausted):
                quota.guarded_post(client, 'https://held.test', settings=None, api_base='https://held.test')

        async def request(scope, receive, respond):
            connections = scope[REQUEST_DB_CONNECTIONS]
            connections.append(idle)
            self.assertFalse(database.holds_open_transaction())
            connections.append(outer)
            await asyncio.to_thread(send)

        @contextmanager
        def connection(conn):
            yield conn

        pool = Mock()
        pool.connection.side_effect = [connection(outer), connection(idle)]
        with patch.object(quota, 'circuit', return_value=breaker), \
             patch.object(quota.time, 'sleep') as sleep, patch.object(database, 'get_pool', return_value=pool):
            with database.get_conn(), database.get_conn():
                for transaction_status in TransactionStatus:
                    outer.info.transaction_status = transaction_status
                    self.assertEqual(database.holds_open_transaction(), transaction_status != TransactionStatus.IDLE)
                outer.info.transaction_status = TransactionStatus.INTRANS
                send()
            asyncio.run(RequestTransactionMiddleware(request)({'type': 'http'}, None, None))
        self.assertFalse(database.holds_open_transaction())
        outer.execute.assert_not_called()
        idle.execute.assert_not_called()
        sleep.assert_not_called()
        client.post.assert_not_called()

    def test_transaction_lease_ends_when_exited_in_a_different_context(self):
        from app.core import database

        @contextmanager
        def connection(**kwargs):
            yield Mock(info=SimpleNamespace(transaction_status=TransactionStatus.INTRANS))

        pool = Mock()
        pool.connection.side_effect = connection
        entered = Context()
        with patch.object(database, 'get_pool', return_value=pool):
            scope = database.get_conn()
            entered.run(scope.__enter__)
            try:
                self.assertTrue(entered.run(database.holds_open_transaction))
            finally:
                Context().run(scope.__exit__, None, None, None)
        self.assertFalse(entered.run(database.holds_open_transaction))

    def test_context_executor_ignores_parent_thread_lease_and_wait_lock(self):
        from app.core import database
        from app.services.workflow_item_dispatch import _ContextExecutor

        owner = threading.get_ident()
        test = self

        class ParentConnectionInfo:
            @property
            def transaction_status(self):
                test.assertEqual(threading.get_ident(), owner)
                return TransactionStatus.INTRANS

        @contextmanager
        def connection(**kwargs):
            yield Mock(info=ParentConnectionInfo())

        pool = Mock()
        pool.connection.side_effect = connection
        with patch.object(database, 'get_pool', return_value=pool), database.get_conn(), \
             quota.disable_wait(), _ContextExecutor(max_workers=1) as workers:
            self.assertTrue(database.holds_open_transaction())
            self.assertTrue(quota.wait_blocked())
            self.assertFalse(workers.submit(database.holds_open_transaction).result(timeout=3))
            self.assertFalse(workers.submit(quota.wait_blocked).result(timeout=3))

    def test_wait_check_commits_only_its_new_read_transaction(self):
        from app.core import database

        breaker = Mock()
        breaker.admit.side_effect = [quota.ProviderQuotaExhausted(waitable=True)] * 2
        checks = []
        with database.get_conn() as conn:
            def check():
                conn.execute('SELECT 1').fetchone()
                self.assertEqual(conn.info.transaction_status, TransactionStatus.INTRANS)
                checks.append(True)
                if len(checks) == 2:
                    raise InterruptedError('cancelled')

            def sleep(_):
                self.assertEqual(conn.info.transaction_status, TransactionStatus.IDLE)

            with patch.object(quota.time, 'sleep', side_effect=sleep) as wait, \
                 self.assertRaisesRegex(InterruptedError, 'cancelled'):
                quota._wait_or_admit(breaker, 'provider', 10, check_wait=check)
            self.assertEqual(wait.call_count, 2)
            self.assertEqual(conn.info.transaction_status, TransactionStatus.IDLE)

            conn.execute('SELECT 1').fetchone()
            database.run_read_only_wait_check(lambda: conn.execute('SELECT 1').fetchone())
            self.assertEqual(conn.info.transaction_status, TransactionStatus.INTRANS)

    def test_session_lock_scope_disables_wait_even_without_an_open_transaction(self):
        from app.services.packet_capacity import transport_slot
        from app.services.workflow_v2_iteration_store import executor_lock
        breaker = quota.QuotaCircuit()
        provider = quota.provider_identity(None, 'https://locked.test')
        breaker.trip(provider, 'insufficient_quota')
        conn = Mock(info=SimpleNamespace(transaction_status=TransactionStatus.IDLE))
        conn.execute.return_value.fetchone.return_value = {'acquired': True}
        client = Mock()
        with patch.object(quota, 'circuit', return_value=breaker), patch.object(quota.time, 'sleep') as sleep:
            for scope in (transport_slot(conn), executor_lock(conn, 'run-id')):
                with scope, self.assertRaises(quota.ProviderQuotaExhausted):
                    quota.guarded_post(client, 'https://locked.test', settings=None, api_base='https://locked.test')
                self.assertFalse(quota.wait_blocked())
        sleep.assert_not_called()
        client.post.assert_not_called()

    def test_table_model_call_passes_the_item_deadline_to_quota_wait(self):
        from app.services.general_workflow_v2_runtime import _make_llm_invoke
        now = [0.0]
        breaker = quota.QuotaCircuit(clock=lambda: now[0])
        target = self.target()
        breaker.trip(quota.provider_identity(target.resolved, target.api_base), 'insufficient_quota')
        item = SimpleNamespace(table_item_deadline=2.5, check_budget=Mock(),
            user_table_item={'item_key': 'synthetic', 'item_index': 0, 'attempt': 1})
        invoke = _make_llm_invoke(target, 'synthetic-run', user_table_ctx=item)

        def sleep(seconds):
            now[0] += seconds

        with patch.object(quota, 'circuit', return_value=breaker), \
             patch.object(quota.time, 'monotonic', side_effect=lambda: now[0]), \
             patch.object(quota.time, 'sleep', side_effect=sleep), \
             patch('app.services.runtime_limits.reserve_pool', return_value=None), \
             patch('app.llm.registry_runtime.record_chat_completion_attempt') as audit, \
             patch('app.llm.registry_runtime.httpx.Client') as client:
            with self.assertRaises(quota.ProviderQuotaExhausted):
                invoke(system_prompt='synthetic', user_message='synthetic')
        self.assertEqual(now[0], 2.5)
        self.assertEqual(item.check_budget.call_count, 2)
        client.return_value.__enter__.return_value.post.assert_not_called()
        self.assertFalse(audit.call_args.kwargs['error'].request_sent)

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

    def test_stream_material_budget_expiring_during_wait_uses_transport_deadline(self):
        from app.llm import chat_stream
        from app.services.material_blocks.run_budget import RunBudget, budget_scope

        target = self.target()
        now = [0.0]
        breaker = quota.QuotaCircuit(clock=lambda: now[0])
        identity = quota.provider_identity(target.resolved, target.api_base)
        breaker.trip(identity, 'insufficient_quota')
        budget = RunBudget({'max_run_seconds': quota.COOLDOWN_SECONDS}, clock=lambda: now[0])

        async def wait_then_admit(provider, wait_budget):
            self.assertEqual(wait_budget, 15)
            now[0] = quota.COOLDOWN_SECONDS
            return breaker.admit(provider)

        async def execute():
            return [event async for event in chat_stream.stream_chat_completion_to_target(target, messages=[])]

        with budget_scope(budget), patch.object(chat_stream, 'circuit', return_value=breaker), \
             patch.object(breaker, 'wait_or_admit_async', side_effect=wait_then_admit), \
             patch.object(chat_stream.httpx, 'AsyncClient') as transport, \
             patch.object(chat_stream, 'record_chat_completion_attempt', return_value='audit') as audit:
            with self.assertRaisesRegex(httpx.ReadTimeout, 'llm_call_deadline'):
                asyncio.run(execute())
        transport.assert_not_called()
        self.assertIsInstance(audit.call_args.kwargs['error'], httpx.ReadTimeout)
        self.assertEqual(budget.reason, 'time_cap')
        self.assertIsNotNone(breaker.admit(identity))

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

    def test_stream_response_headers_close_probe_before_body_finishes(self):
        from app.llm.chat_stream import stream_chat_completion_to_target
        now = [0.0]
        breaker = quota.QuotaCircuit(clock=lambda: now[0])
        target = self.target()
        provider = quota.provider_identity(target.resolved, target.api_base)
        breaker.trip(provider, 'insufficient_quota')
        now[0] = 60

        async def execute():
            reading = asyncio.Event()
            finish = asyncio.Event()

            class Body(httpx.AsyncByteStream):
                async def __aiter__(self):
                    reading.set()
                    await finish.wait()
                    yield b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n'

            client = httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, stream=Body())))

            async def consume():
                return [event async for event in stream_chat_completion_to_target(target, messages=[])]

            with patch('app.llm.chat_stream.httpx.AsyncClient', return_value=client):
                task = asyncio.create_task(consume())
                try:
                    await asyncio.wait_for(reading.wait(), timeout=1)
                    self.assertFalse(task.done())
                    self.assertIsNone(breaker.admit(provider))
                finally:
                    finish.set()
                    await task

        with patch('app.llm.chat_stream.circuit', return_value=breaker), \
             patch('app.llm.chat_stream.record_chat_completion_attempt', return_value='audit'):
            asyncio.run(execute())

    def test_stream_insufficient_quota_waits_without_blocking_and_times_out(self):
        from app.llm import chat_stream
        breaker = quota.QuotaCircuit()
        target = self.target()
        provider = quota.provider_identity(target.resolved, target.api_base)
        breaker.trip(provider, 'insufficient_quota')
        self.assertEqual(chat_stream.CHAT_WAIT_SECONDS, 15)

        async def execute():
            async def consume():
                return [event async for event in chat_stream.stream_chat_completion_to_target(target, messages=[])]

            task = asyncio.create_task(consume())
            await asyncio.sleep(.01)
            self.assertFalse(task.done())
            with self.assertRaises(quota.ProviderQuotaExhausted) as blocked:
                await asyncio.wait_for(task, timeout=.5)
            self.assertFalse(blocked.exception.request_sent)

        with patch.object(chat_stream, 'circuit', return_value=breaker), \
             patch.object(chat_stream, 'CHAT_WAIT_SECONDS', .04), \
             patch.object(chat_stream, 'record_chat_completion_attempt', return_value='audit'), \
             patch.object(chat_stream.httpx, 'AsyncClient') as client, \
             patch.object(quota.time, 'sleep', side_effect=AssertionError('blocking sleep')):
            asyncio.run(execute())
        client.assert_not_called()

    def test_stream_failed_or_cancelled_probe_releases_gate(self):
        from app.llm import chat_stream
        target = self.target()
        provider = quota.provider_identity(target.resolved, target.api_base)

        async def execute(outcome):
            now = [0.0]
            breaker = quota.QuotaCircuit(clock=lambda: now[0])
            breaker.trip(provider, 'insufficient_quota')
            now[0] = 60
            sending = asyncio.Event()

            async def handle(request):
                sending.set()
                if outcome == 'cancel':
                    await asyncio.Event().wait()
                if outcome == 'timeout':
                    raise httpx.ReadTimeout('synthetic timeout')
                return httpx.Response(outcome, json={'error': {'code': 'ordinary_error'}})

            async def consume():
                return [event async for event in chat_stream.stream_chat_completion_to_target(target, messages=[])]

            client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
            with patch.object(chat_stream, 'circuit', return_value=breaker), \
                 patch.object(chat_stream.httpx, 'AsyncClient', return_value=client), \
                 patch.object(chat_stream, 'record_chat_completion_attempt', return_value='audit'):
                task = asyncio.create_task(consume())
                await asyncio.wait_for(sending.wait(), timeout=1)
                if outcome == 'cancel':
                    task.cancel()
                expected = {'timeout': httpx.ReadTimeout, 'cancel': asyncio.CancelledError}.get(outcome, httpx.HTTPStatusError)
                with self.assertRaises(expected):
                    await task
                self.assertIsNotNone(breaker.admit(provider))

        for outcome in (400, 503, 'timeout', 'cancel'):
            with self.subTest(outcome=outcome):
                asyncio.run(execute(outcome))

    def test_cancel_during_async_admit_releases_probe_even_if_worker_returns_late(self):
        now = [0.0]
        breaker = quota.QuotaCircuit(clock=lambda: now[0])
        breaker.trip('provider', 'insufficient_quota')
        now[0] = 60
        admit = breaker.admit
        release_probe = breaker.release_probe

        async def execute():
            loop = asyncio.get_running_loop()
            acquired, released = asyncio.Event(), asyncio.Event()
            allow_return = threading.Event()

            def admit_slowly(provider):
                token = admit(provider)
                loop.call_soon_threadsafe(acquired.set)
                self.assertTrue(allow_return.wait(timeout=1))
                return token

            def release(provider, token):
                release_probe(provider, token)
                loop.call_soon_threadsafe(released.set)

            with patch.object(breaker, 'admit', side_effect=admit_slowly), \
                 patch.object(breaker, 'release_probe', side_effect=release):
                task = asyncio.create_task(breaker.wait_or_admit_async('provider', quota.CHAT_WAIT_SECONDS))
                try:
                    await asyncio.wait_for(acquired.wait(), timeout=1)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                finally:
                    allow_return.set()
                await asyncio.wait_for(released.wait(), timeout=1)

        asyncio.run(execute())
        self.assertIsNotNone(breaker.admit('provider'))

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
        open_key, gate_key = a.keys('shared')
        a.trip('shared')
        with self.assertRaises(quota.ProviderQuotaExhausted) as legacy:
            b.admit('shared')
        self.assertEqual(client.get(open_key), quota.CODE.encode())
        self.assertFalse(legacy.exception.waitable)
        a.trip('shared', 'insufficient_quota')
        client.delete(gate_key)  # advance directly to the end of the cooldown
        start = threading.Barrier(2, timeout=3)

        def compete(worker):
            start.wait()
            try:
                return worker, worker.admit('shared')
            except quota.ProviderQuotaExhausted as blocked:
                self.assertTrue(blocked.waitable)
                return worker, None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(compete, (a, b)))
        [(winner, probe)] = [(worker, token) for worker, token in results if token is not None]
        [(loser, _)] = [(worker, token) for worker, token in results if token is None]
        winner.release_probe('shared', probe)
        self.assertEqual(client.get(open_key), b'insufficient_quota')
        next_probe = loser.admit('shared')
        self.assertIsNotNone(next_probe)
        self.assertNotEqual(next_probe, probe)
        winner.release_probe('shared', probe)
        self.assertEqual(client.get(gate_key), next_probe.encode())
        loser.success('shared', next_probe)
        self.assertIsNone(winner.admit('shared'))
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
