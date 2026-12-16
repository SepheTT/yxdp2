"""Opt-in resend of explicit 429 rejections inside one tool-call attempt (PLAN-429 v3).

Offline only: httpx.MockTransport, a controllable clock and an in-process circuit.
"""
from tests.support import test_env  # noqa: F401

import json
import os
import threading
import time as real_time
import unittest
from dataclasses import replace
from unittest.mock import patch

import httpx

from app.core.config import get_settings
from app.core.execution_settings import rejection_requeue_codes
from app.llm import provider_quota as quota
from app.llm.registry_runtime import ChatCompletionTarget
from app.services import general_task_service as tasks
from app.services.tool_loop_budget import ToolLoopBudget

TOOLS = [{'type': 'function', 'function': {'name': 'lookup', 'parameters': {'type': 'object', 'properties': {}}}}]
USAGE = {'prompt_tokens': 40, 'completion_tokens': 5}
BOTH = 'insufficient_quota,limit_burst_rate'
# Three object kinds (R16/R42): the transport contract must not depend on the content.
INPUTS = {
    'medication': [{'role': 'user', 'content': '核对医嘱：合成药品A 每日两次'}],
    'billing': [{'role': 'user', 'content': '核对收费：合成项目B 计费 2 次'}],
    'lab': [{'role': 'user', 'content': '核对检验：合成指标C 结果偏高'}],
}


def rejected(code, status=429, headers=None, **extra):
    return httpx.Response(status, headers=headers, json={'error': {'code': code, 'message': 'synthetic'}, **extra})


def ok(request, content='已核对'):
    payload = json.loads(request.content)
    if not payload.get('stream'):
        return httpx.Response(200, json={'id': 'r1', 'usage': USAGE,
                                         'choices': [{'message': {'content': content}, 'finish_reason': 'stop'}]})
    chunks = [{'choices': [{'delta': {'content': content}, 'finish_reason': 'stop'}]}, {'choices': [], 'usage': USAGE}]
    body = ''.join(f'data: {json.dumps(chunk, ensure_ascii=False)}\n\n' for chunk in chunks) + 'data: [DONE]\n\n'
    return httpx.Response(200, content=body.encode())


def target():
    settings = replace(get_settings(), llm_retry_attempts=2, llm_mock_mode=False, llm_enabled=True,
                       llm_api_key='test-only', llm_timeout_seconds=360)
    return ChatCompletionTarget(settings=settings, task_name='quota_test', source_context={},
        model_name='safe-model', api_base='https://provider.test/v1', api_key='test-only', registry_mode='false')


class RequeueHarness(unittest.TestCase):
    def setUp(self):
        quota._local.clear()
        self.addCleanup(quota._local.clear)
        self.now = [1000.0]
        self.sleeps = []
        self.breaker = quota.QuotaCircuit(clock=lambda: self.now[0])
        self.enterContext(patch.object(quota, 'circuit', return_value=self.breaker))
        self.enterContext(patch.object(quota.time, 'monotonic', side_effect=lambda: self.now[0]))
        self.enterContext(patch.object(quota.time, 'sleep', side_effect=self.sleep))
        self.enterContext(patch.object(quota.random, 'uniform', return_value=.5))
        self.target = target()
        self.enterContext(patch.object(tasks, 'get_settings', return_value=self.target.settings))
        self.enterContext(patch('app.llm.registry_runtime.resolve_chat_completion_target', return_value=self.target))
        self.provider = quota.provider_identity(None, self.target.api_base)
        self.codes(BOTH)

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now[0] += seconds

    def codes(self, value):
        self.enterContext(patch.dict(os.environ, {'LLM_REJECTION_REQUEUE_CODES': value}))

    def call(self, replies, *, messages=None, tools=TOOLS, audit_id='audit', **kwargs):
        """Run one logical call; return (result or exception, requests, audit calls)."""
        replies = list(replies)
        requests = []
        real_client = httpx.Client

        def handle(request):
            requests.append(request)
            reply = replies.pop(0) if replies else ok
            return reply(request) if callable(reply) else reply

        with patch.object(tasks.httpx, 'Client', side_effect=lambda **kw: real_client(
                transport=httpx.MockTransport(handle), **kw)), \
             patch('app.llm.registry_runtime.record_chat_completion_attempt', return_value=audit_id) as audit:
            try:
                result = tasks._call_llm_with_tools(messages or INPUTS['medication'], tools, **kwargs)
            except Exception as exc:  # noqa: BLE001 - the outcome is asserted by each test
                result = exc
        return result, requests, audit.call_args_list


class AdmissionTests(RequeueHarness):
    def test_rejection_kind_whitelist(self):
        self.assertEqual(quota.rejection_kind(rejected('insufficient_quota')), 'insufficient_quota')
        self.assertEqual(quota.rejection_kind(rejected('limit_burst_rate')), 'limit_burst_rate')
        self.assertEqual(quota.rejection_kind(httpx.Response(429, json={'error': {'type': 'insufficient_quota'}})),
                         'insufficient_quota')
        refused = [httpx.Response(429, content=b'busy'), rejected('insufficient_quota', 500),
                   rejected('limit_burst_rate', 503), rejected('rate_limit_exceeded'),
                   httpx.Response(429, json={'error': 'insufficient_quota'}),
                   httpx.Response(429, json={'error': {'code': 'insufficient_quota', 'type': 'Arrearage'}})]
        refused += [rejected('insufficient_quota', **{key: value}) for key, value in
                    (('usage', {}), ('choices', []), ('id', 'x'), ('output', []))]
        refused += [httpx.Response(429, json={'error': {'code': 'limit_burst_rate', key: 1}})
                    for key in ('usage', 'choices', 'id', 'output')]
        refused += [rejected(code) for code in quota._CODES.values() if code != 'insufficient_quota']
        for response in refused:
            with self.subTest(body=response.content):
                self.assertIsNone(quota.rejection_kind(response))

    def test_ineligible_rejections_add_no_send(self):
        sse_error = lambda request: httpx.Response(200, content=b'data: {"error":{"code":"limit_burst_rate"}}\n\n')
        cases = {'non_json_429': httpx.Response(429, content=b'busy'), '500': rejected('limit_burst_rate', 500),
                 '503': rejected('insufficient_quota', 503), 'unknown_429': rejected('rate_limit_exceeded'),
                 'usage': rejected('insufficient_quota', usage=USAGE), 'choices': rejected('limit_burst_rate', choices=[]),
                 'id': rejected('insufficient_quota', id='x'), 'sse_after_200': sse_error}
        cases.update({code: rejected(code) for code in quota._CODES.values() if code != 'insufficient_quota'})
        for name, reply in cases.items():
            with self.subTest(case=name):
                outcomes = {}
                for value in ('', BOTH):
                    quota._local.clear()
                    with patch.dict(os.environ, {'LLM_REJECTION_REQUEUE_CODES': value}):
                        result, requests, audit = self.call([reply] * 5)
                    outcomes[value] = (type(result), len(requests), len(audit))
                self.assertEqual(outcomes[BOTH], outcomes[''])

    def test_switch_off_keeps_429_terminal_and_codes_are_independent(self):
        self.codes('')
        result, requests, audit = self.call([rejected('insufficient_quota'), ok])
        self.assertIsInstance(result, quota.ProviderQuotaExhausted)
        self.assertEqual((len(requests), len(audit), str(result)), (1, 1, quota.MESSAGE))
        self.assertEqual(self.sleeps, [])
        for enabled, refused in (('insufficient_quota', 'limit_burst_rate'),
                                 ('limit_burst_rate', 'insufficient_quota')):
            with self.subTest(enabled=enabled):
                quota._local.clear()
                with patch.dict(os.environ, {'LLM_REJECTION_REQUEUE_CODES': enabled}):
                    result, requests, _ = self.call([rejected(refused), ok])
                    self.assertIsInstance(result, Exception)
                    self.assertEqual(len(requests), 1)
                    quota._local.clear()
                    result, requests, _ = self.call([rejected(enabled), ok])
                    self.assertEqual((result['content'], len(requests)), ('已核对', 2))

    def test_invalid_switch_value_is_rejected(self):
        for value in ('Arrearage', 'insufficient_quota,503', 'all'):
            with self.subTest(value=value), patch.dict(os.environ, {'LLM_REJECTION_REQUEUE_CODES': value}):
                with self.assertRaises(ValueError):
                    rejection_requeue_codes()
        with patch.dict(os.environ, {'LLM_REJECTION_REQUEUE_CODES': ' insufficient_quota , '}):
            self.assertEqual(rejection_requeue_codes(), {'insufficient_quota'})
        with patch.dict(os.environ, {'LLM_REJECTION_REQUEUE_CODES': ''}):
            self.assertEqual(rejection_requeue_codes(), frozenset())

    def test_single_attempt_and_before_dispatch_calls_never_resend(self):
        for kwargs in ({'single_attempt': True}, {'before_dispatch': lambda: None}):
            with self.subTest(kwargs=sorted(kwargs)):
                quota._local.clear()
                result, requests, _ = self.call([rejected('insufficient_quota'), ok], **kwargs)
                self.assertIsInstance(result, quota.ProviderQuotaExhausted)
                self.assertEqual(len(requests), 1)


class RecoveryTests(RequeueHarness):
    def test_same_logical_call_recovers_for_three_object_kinds(self):
        for kind, messages in INPUTS.items():
            with self.subTest(kind=kind):
                quota._local.clear()
                control, control_requests, _ = self.call([ok], messages=messages)
                quota._local.clear()
                self.sleeps.clear()
                result, requests, audit = self.call([rejected('insufficient_quota'), ok], messages=messages)
                self.assertEqual(result, control)
                self.assertEqual([r.content for r in requests], [control_requests[0].content] * 2)
                rows = [call.kwargs for call in audit]
                self.assertEqual([row['retry_index'] for row in rows], [0, 1])
                self.assertEqual(len({row['logical_call_id'] for row in rows}), 1)
                self.assertEqual(len({row['request_hash_value'] for row in rows}), 1)
                self.assertEqual([row['status_code'] for row in rows], [429, 200])
                self.assertIsInstance(rows[0]['error'], quota.ProviderQuotaExhausted)
                self.assertIsNone(rows[1]['error'])
                self.assertGreaterEqual(sum(self.sleeps), quota.COOLDOWN_SECONDS)

    def test_limit_burst_rate_backs_off_then_stops_after_two_resends(self):
        result, requests, audit = self.call([rejected('limit_burst_rate', headers={'Retry-After': '3'}), ok])
        self.assertEqual((result['content'], len(requests), self.sleeps), ('已核对', 2, [3.0]))
        self.sleeps.clear()
        result, requests, audit = self.call([rejected('limit_burst_rate')] * 5)
        self.assertIsInstance(result, httpx.HTTPStatusError)
        self.assertEqual(len(requests), 3)
        self.assertEqual(self.sleeps, [2.5, 4.5])
        self.assertEqual([call.kwargs['retry_index'] for call in audit], [0, 1, 2])

    def test_rejected_again_after_recovery_then_succeeds(self):
        result, requests, audit = self.call([rejected('insufficient_quota'), rejected('insufficient_quota'), ok])
        self.assertEqual((result['content'], len(requests)), ('已核对', 3))
        self.assertEqual([call.kwargs['status_code'] for call in audit], [429, 429, 200])

    def test_budgets_reserve_once_and_settle_once(self):
        def budgeted(replies, total_token_budget):
            quota._local.clear()
            budget = ToolLoopBudget(self.target.settings, clock=lambda: self.now[0])
            budget.max_attempts = 2  # room for exactly one more request
            budget.total_token_budget = total_token_budget
            budget.max_total_input = 10 ** 7 if total_token_budget else None
            with budget.activate():
                return budget, self.call(replies)

        for total_token_budget in (False, True):
            with self.subTest(total_token_budget=total_token_budget):
                control, _ = budgeted([ok], total_token_budget)
                pool = {'run_id': 'parent', 'estimated': 1}
                with patch('app.services.runtime_limits.reserve_pool', return_value=pool) as reserve_pool, \
                     patch('app.services.runtime_limits.record_pool_usage') as pool_usage, \
                     patch('app.services.runtime_limits.reserve_workspace_trial_attempt',
                           return_value=('parent', 'a')) as reserve_trial, \
                     patch('app.services.runtime_limits.settle_workspace_trial_attempt') as settle_trial:
                    budget, (result, requests, _) = budgeted([rejected('insufficient_quota'), ok], total_token_budget)
                self.assertEqual((result['content'], len(requests)), ('已核对', 2))
                self.assertEqual(budget.attempts, 1)
                self.assertEqual(budget.total_input, control.total_input)
                if total_token_budget:
                    self.assertEqual(budget.total_input, 45)  # measured usage, charged once
                self.assertEqual((reserve_pool.call_count, reserve_trial.call_count), (1, 1))
                self.assertEqual(pool_usage.call_args_list, [((pool, USAGE),)])
                self.assertEqual(settle_trial.call_args_list, [((('parent', 'a'), USAGE),)])
                self.assertTrue(reserve_trial.call_args.args[2].endswith(':0'))

    def test_final_chance_is_not_spent_by_a_rejection(self):
        budget = ToolLoopBudget(self.target.settings, clock=lambda: self.now[0])
        budget.max_attempts = 1
        budget.finalizing = True
        with budget.activate():
            result, requests, _ = self.call([rejected('insufficient_quota'), ok], tools=[])
        self.assertEqual((result['content'], len(requests), budget.attempts), ('已核对', 2, 1))

    def test_audit_write_failure_stops_resend_without_duplicate_row(self):
        result, requests, audit = self.call([rejected('insufficient_quota'), ok], audit_id=None)
        self.assertIsInstance(result, quota.ProviderQuotaExhausted)
        self.assertEqual((len(requests), len(audit)), (1, 1))
        self.assertEqual(str(result), quota.MESSAGE)


class TimeLimitTests(RequeueHarness):
    def test_first_admission_wait_counts_toward_the_150_second_window(self):
        self.breaker.trip(self.provider, 'insufficient_quota')
        start = self.now[0]
        result, requests, audit = self.call([rejected('insufficient_quota')] * 5)
        self.assertIsInstance(result, quota.ProviderQuotaExhausted)
        self.assertLessEqual(self.now[0] - start, quota.SYNC_WAIT_SECONDS)
        self.assertEqual(len(requests), 2)
        self.assertEqual(str(result), quota.WAITED_MESSAGE)
        self.assertEqual([call.kwargs['retry_index'] for call in audit], [0, 1])

    def test_repeated_rejection_ends_bounded_with_waited_message(self):
        start = self.now[0]
        result, requests, audit = self.call([rejected('insufficient_quota')] * 9)
        self.assertIsInstance(result, quota.ProviderQuotaExhausted)
        self.assertLessEqual(len(requests), 4)
        self.assertLessEqual(self.now[0] - start, quota.SYNC_WAIT_SECONDS)
        self.assertEqual(str(result), quota.WAITED_MESSAGE)
        self.assertEqual(len(audit), len(requests))

    def test_cancel_transaction_lock_and_short_deadline_do_not_resend(self):
        stops = iter([False, False, True])  # attempt start, first pre-send check, then cancelled
        variants = {
            'cancelled': dict(should_stop=lambda: next(stops, True)),
            'short_deadline': dict(deadline=self.now[0] + 30),
        }
        for name, kwargs in variants.items():
            with self.subTest(name):
                quota._local.clear()
                result, requests, _ = self.call([rejected('insufficient_quota'), ok], **kwargs)
                self.assertIsInstance(result, quota.ProviderQuotaExhausted)
                self.assertEqual((len(requests), str(result)), (1, quota.MESSAGE))
        for name in ('session_lock', 'open_transaction'):
            with self.subTest(name):
                quota._local.clear()
                scope = quota.disable_wait() if name == 'session_lock' else \
                    patch('app.core.database.holds_open_transaction', return_value=True)
                with scope:
                    result, requests, _ = self.call([rejected('insufficient_quota'), ok])
                self.assertIsInstance(result, quota.ProviderQuotaExhausted)
                self.assertEqual((len(requests), str(result)), (1, quota.MESSAGE))

    def test_half_second_left_after_admission_wait_sends_nothing_and_frees_probe(self):
        self.breaker.trip(self.provider, 'insufficient_quota')
        result, requests, audit = self.call([ok], deadline=self.now[0] + quota.COOLDOWN_SECONDS + .5)
        self.assertIsInstance(result, TimeoutError)
        self.assertEqual(str(result), 'llm_call_deadline')
        self.assertEqual((len(requests), len(audit)), (0, 0))
        self.assertIsNotNone(self.breaker.admit(self.provider))  # the probe slot was released

    def test_backoff_tightens_the_request_timeout_to_what_is_left(self):
        deadline = self.now[0] + 20
        result, requests, _ = self.call([rejected('limit_burst_rate', headers={'Retry-After': '5'}), ok],
                                        deadline=deadline)
        self.assertEqual(result['content'], '已核对')
        timeouts = [request.extensions['timeout'] for request in requests]
        self.assertGreater(timeouts[0]['read'], 15)
        self.assertTrue(all(value is not None and value <= 15 for value in timeouts[1].values()), timeouts[1])


class MessageTests(unittest.TestCase):
    def test_public_messages_by_code_and_waited_fact(self):
        self.assertEqual(str(quota.ProviderQuotaExhausted()), quota.MESSAGE)
        self.assertEqual(str(quota.ProviderQuotaExhausted('insufficient_quota', 429)), quota.MESSAGE)
        waited = quota.ProviderQuotaExhausted('insufficient_quota', 429)
        waited.mark_waited()
        self.assertEqual((str(waited), waited.public_message), (quota.WAITED_MESSAGE, quota.WAITED_MESSAGE))
        for code in ('Arrearage', 'AccountOverdue', 'InsufficientBalance', 'billing_hard_limit_reached'):
            self.assertEqual(str(quota.ProviderQuotaExhausted(code, 400, waited=True)), quota.ARREARS_MESSAGE)
        for code in ('account_deactivated', 'AccountDisabled'):
            self.assertEqual(str(quota.ProviderQuotaExhausted(code, 403)), quota.DISABLED_MESSAGE)
        self.assertTrue(all('充值' not in text for text in quota.PUBLIC_MESSAGES))

    def test_saved_failure_readback_shows_only_public_texts(self):
        from app.services.run_answer_projection import reader_failure_message
        stage = 'provider_quota_exhausted'
        for text in quota.PUBLIC_MESSAGES:
            self.assertEqual(reader_failure_message(text, stage), text)
        for text in ('模型账号额度不足，已暂停，充值后可继续', 'HTTP 429: quota exhausted', '', None):
            self.assertEqual(reader_failure_message(text, stage), quota.MESSAGE)


class StreamIdleTests(unittest.TestCase):
    """Real clock: idle time is measured from response headers (B)."""

    def setUp(self):
        quota._local.clear()
        self.addCleanup(quota._local.clear)
        self.target = target()
        self.enterContext(patch.object(quota, 'circuit', side_effect=lambda settings: quota.QuotaCircuit()))
        self.enterContext(patch.object(tasks, 'get_settings', return_value=self.target.settings))
        self.enterContext(patch('app.llm.registry_runtime.resolve_chat_completion_target', return_value=self.target))
        self.enterContext(patch.dict(os.environ, {'LLM_STREAM_CONTENT_IDLE_SECONDS': '.3',
                                                  'LLM_STREAM_TOOL_ARGS_IDLE_SECONDS': '.3'}))

    def run_call(self, handle):
        real_client = httpx.Client
        with patch.object(tasks.httpx, 'Client', side_effect=lambda **kw: real_client(
                transport=httpx.MockTransport(handle), **kw)), \
             patch('app.llm.registry_runtime.record_chat_completion_attempt', return_value='audit') as audit:
            try:
                return tasks._call_llm_with_tools(INPUTS['lab'], TOOLS, single_attempt=True), audit
            except Exception as exc:  # noqa: BLE001
                return exc, audit

    def test_wait_before_headers_is_not_counted_as_stream_idle(self):
        def slow_headers(request):
            real_time.sleep(.5)  # stands in for an admission wait before the response headers
            return ok(request)
        result, audit = self.run_call(slow_headers)
        self.assertEqual(result['content'], '已核对')
        self.assertIsNone(audit.call_args.kwargs['error'])

    def test_silence_after_headers_still_times_out(self):
        class Silent(httpx.SyncByteStream):
            def __iter__(self):
                real_time.sleep(.8)
                yield b'data: [DONE]\n\n'
        result, _ = self.run_call(lambda request: httpx.Response(200, stream=Silent()))
        from app.llm.content_stream import ContentIdleTimeout
        self.assertIsInstance(result, ContentIdleTimeout)


if __name__ == '__main__':
    unittest.main()


class ReviewClosureTests(RequeueHarness):
    """astra code review P1-1..P1-3: each reproduces the reviewed failure."""

    def test_p1_1_billing_or_conflicting_classification_is_never_resent(self):
        cases = {
            'overdue_message': httpx.Response(429, json={'error': {
                'code': 'limit_burst_rate', 'message': 'Service suspended due to unpaid fees'}}),
            'code_type_conflict': httpx.Response(429, json={'error': {
                'code': 'limit_burst_rate', 'type': 'insufficient_quota'}}),
        }
        self.assertIsNone(quota.rejection_kind(cases['overdue_message']))
        self.assertIsNone(quota.rejection_kind(cases['code_type_conflict']))
        for name, reply in cases.items():
            with self.subTest(name):
                quota._local.clear()
                result, requests, audit = self.call([reply, ok])
                self.assertIsInstance(result, quota.ProviderQuotaExhausted)
                self.assertEqual((len(requests), len(audit)), (1, 1))
        quota._local.clear()
        result, _, _ = self.call([cases['overdue_message'], ok])
        self.assertEqual((result.provider_code, str(result)), ('AccountOverdue', quota.ARREARS_MESSAGE))

    def test_p1_2_unsent_circuit_open_after_a_rejection_writes_no_send_row(self):
        admissions = []
        def admit(provider):
            admissions.append(provider)
            if len(admissions) == 1:
                return None
            # Another caller owns the recovery probe for the rest of this call's window.
            raise quota.ProviderQuotaExhausted(waitable=True)
        with patch.object(self.breaker, 'admit', side_effect=admit):
            result, requests, audit = self.call([rejected('insufficient_quota'), ok])
        self.assertIsInstance(result, quota.ProviderQuotaExhausted)
        self.assertFalse(result.request_sent)
        self.assertEqual((len(requests), len(audit)), (1, 1))
        self.assertEqual((audit[0].kwargs['retry_index'], audit[0].kwargs['status_code']), (0, 429))

    def test_p1_2_transport_failure_after_a_rejection_is_audited_without_status(self):
        def refuse(request):
            raise httpx.ConnectError('synthetic connect failure', request=request)
        result, requests, audit = self.call([rejected('limit_burst_rate', headers={'Retry-After': '1'}), refuse, ok])
        self.assertEqual(result['content'], '已核对')
        self.assertEqual([(c.kwargs['retry_index'], c.kwargs['status_code']) for c in audit],
                         [(0, 429), (1, None), (2, 200)])

    def test_p1_3_shared_window_is_checked_at_the_send_point(self):
        # A: the admission wait ends with 0.5 s left in the 150 s window; the caller has 300 s.
        start = self.now[0]
        self.breaker.trip(self.provider, 'insufficient_quota')
        self.now[0] -= 0  # the gate opens at start + 60
        with patch.object(quota, 'SYNC_WAIT_SECONDS', quota.COOLDOWN_SECONDS + .5):
            result, requests, audit = self.call([ok], deadline=start + 300)
        self.assertIsInstance(result, TimeoutError)
        self.assertEqual((len(requests), len(audit)), (0, 0))
        self.assertIsNotNone(self.breaker.admit(self.provider))  # probe released
        # C: the backoff overruns the window (scheduling delay); the resend must not go out.
        quota._local.clear()
        self.sleeps.clear()
        late = lambda seconds: self.sleep(seconds + 200)
        with patch.object(quota.time, 'sleep', side_effect=late):
            result, requests, audit = self.call([rejected('limit_burst_rate', headers={'Retry-After': '2'}), ok],
                                                deadline=self.now[0] + 600)
        self.assertIsInstance(result, Exception)
        self.assertNotIsInstance(result, dict)
        self.assertEqual((len(requests), len(audit)), (1, 1))


class ReviewClosure2Tests(RequeueHarness):
    def test_p1_3_resend_admitted_at_once_still_checks_the_shared_window(self):
        start = self.now[0]
        calls = []

        def should_stop():
            calls.append(self.now[0])
            if len(calls) == 4:  # the resend's pre-send check: cancellation lookup is slow
                self.now[0] = start + 9.5
            return False

        with patch.object(quota, 'SYNC_WAIT_SECONDS', 10):
            result, requests, audit = self.call(
                [rejected('limit_burst_rate', headers={'Retry-After': '2'}), ok],
                deadline=start + 600, should_stop=should_stop)
        self.assertEqual(len(calls), 4)
        self.assertIsInstance(result, TimeoutError)
        self.assertEqual((len(requests), len(audit)), (1, 1))
