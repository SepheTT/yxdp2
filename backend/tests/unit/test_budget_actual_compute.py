"""Cumulative allowances count actual compute: provider cache hits are not new work.

Synthetic payloads, fake transports and a temporary test database only.
"""
from tests.support import test_env  # noqa: F401
import copy
import json
import tempfile
import unittest
import uuid
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.llm.usage import billable_prompt_tokens
from app.services.material_blocks.run_budget import RunBudget, estimate_tokens
from app.services.runtime_limits import apply_budget, derive_budget
from app.services.tool_loop_budget import ToolLoopBudget, ToolLoopBudgetExceeded

# 1000 prompt tokens, 700 of them served from the provider's prefix cache.
CACHED = dict(prompt_tokens=1000, prompt_tokens_details=dict(cached_tokens=700))
TOOLS = [dict(type='function', function=dict(name='read_material', parameters=dict(type='object', properties={})))]


def history(rounds, *, filler='合成资料'):
    messages = [dict(role='system', content='合成任务说明'), dict(role='user', content='合成输入')]
    for n in range(rounds):
        messages += [dict(role='assistant', content=None, tool_calls=[dict(id=f'c{n}', type='function',
                          function=dict(name='read_material', arguments='{}'))]),
                     dict(role='tool', tool_call_id=f'c{n}', content=filler * 200)]
    return messages


class BillableUsageTests(unittest.TestCase):
    def test_cached_tokens_are_subtracted_from_the_audited_field(self):
        self.assertEqual(billable_prompt_tokens(CACHED), 300)
        self.assertEqual(billable_prompt_tokens(dict(prompt_tokens=1000)), 1000)
        self.assertEqual(billable_prompt_tokens(dict(prompt_tokens=1000, prompt_tokens_details={})), 1000)
        self.assertIsNone(billable_prompt_tokens({}))
        self.assertIsNone(billable_prompt_tokens(None))


class LoopCumulativeTests(unittest.TestCase):
    def loop(self):
        return ToolLoopBudget(SimpleNamespace())

    def test_cache_hits_do_not_count_toward_loop_total(self):
        loop = self.loop()
        reserved = loop.reserve_attempt(loop.payload(history(0), TOOLS, {}))
        loop.record_usage(reserved, CACHED)
        self.assertEqual(loop.total_input, 300)
        reserved = loop.reserve_attempt(loop.payload(history(1), TOOLS, {}))
        loop.record_usage(reserved, dict(prompt_tokens=1000))  # No cache field: admitted growth.
        self.assertEqual(loop.total_input, 300 + reserved)

    def test_append_only_history_is_estimated_by_growth(self):
        loop = self.loop()
        first, second = loop.payload(history(1), TOOLS, {}), loop.payload(history(2), TOOLS, {})
        loop.reserve_attempt(first)
        growth = estimate_tokens(second) - estimate_tokens(first)
        self.assertGreater(growth, 0)
        self.assertEqual(loop.admission_tokens(second), growth)
        self.assertEqual(loop.reserve_attempt(second), growth)
        self.assertEqual(loop.total_input, estimate_tokens(second))

    def test_rewritten_history_tool_list_or_repeat_is_estimated_in_full(self):
        loop = self.loop()
        loop.reserve_attempt(loop.payload(history(1), TOOLS, {}))
        rewritten = history(2)
        rewritten[3]['content'] = '已压缩'
        for payload in (loop.payload(rewritten, TOOLS, {}), loop.payload(history(2), [], {}),
                        loop.payload(history(1), TOOLS, {})):
            with self.subTest(messages=len(payload['messages']), tools=bool(payload.get('tools'))):
                self.assertEqual(loop.admission_tokens(payload), estimate_tokens(payload))

    def test_finalize_reserve_covers_uncached_round_and_unexpected_tool_growth(self):
        loop = self.loop()
        loop.max_input, loop.max_total_input = 60000, 100000
        loop.reserve_attempt(loop.payload(history(1), TOOLS, {}))
        loop.total_input = 50000  # Reconciled actual compute so far.
        current = loop.payload(history(2), TOOLS, {})
        growth = loop.admission_tokens(current)
        # Growth alone cannot bound the next tool response or promise a cache hit.
        self.assertGreater(loop.total_input + growth + loop.max_input, loop.max_total_input)
        self.assertEqual(loop.stop_reason(history(2), TOOLS, {}), 'cumulative_input_cap')
        loop.total_input = loop.max_total_input - estimate_tokens(current) - loop.max_input
        self.assertIsNone(loop.stop_reason(history(2), TOOLS, {}))
        loop.total_input += 1
        self.assertEqual(loop.stop_reason(history(2), TOOLS, {}), 'cumulative_input_cap')

    def test_single_request_input_cap_is_unchanged(self):
        loop = self.loop()
        payload = loop.payload(history(2), TOOLS, {})
        loop.max_input = estimate_tokens(payload) - 1
        self.assertEqual(loop.stop_reason(history(2), TOOLS, {}), 'input_cap')
        with self.assertRaises(ToolLoopBudgetExceeded) as caught:
            loop.admit(payload)
        self.assertEqual(caught.exception.reason, 'input_cap')

    def test_failed_retry_keeps_one_logical_reservation_when_usage_is_missing(self):
        loop = self.loop()
        payload = loop.payload(history(1), TOOLS, {})
        reserved = loop.reserve_attempt(payload)
        loop.reserve_attempt(payload, retry_reserved=reserved)
        loop.record_usage(reserved, None)
        self.assertEqual(loop.total_input, reserved)
        self.assertEqual(loop.attempts, 2)

    def test_cache_unknown_limit_hit_is_marked_estimated(self):
        loop = self.loop()
        payload = loop.payload(history(1), TOOLS, {})
        reserved = loop.reserve_attempt(payload)
        loop.record_usage(reserved, dict(prompt_tokens=10000))
        loop.max_total_input = loop.total_input
        self.assertEqual(loop.stop_reason(history(2), TOOLS, {}), 'cumulative_input_cap')
        self.assertEqual(loop.limit_hits[-1]['measurement'], 'estimated')


class LogicalClock:
    """Only the tested module sees this clock; HTTP and retry waits advance it."""
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class TransportUsageTests(unittest.TestCase):
    def test_transport_three_cache_measurements_keep_the_same_raw_usage(self):
        for cached, charged in ((700, 300), (0, 1000), (None, None)):
            with self.subTest(cached=cached):
                usage = dict(prompt_tokens=1000)
                if cached is not None:
                    usage['prompt_tokens_details'] = dict(cached_tokens=cached)
                budget = ToolLoopBudget(self.cfg)
                response = self.response(json=dict(choices=[dict(message=dict(content='完成'), finish_reason='stop')], usage=usage))
                with patch.object(self.svc, 'guarded_post', return_value=response), budget.activate():
                    result = self.svc._call_llm_with_tools(history(1), [])
                self.assertEqual(result['usage'], usage)
                self.assertEqual(budget.total_input, charged if charged is not None else budget.last_request[1])

    def setUp(self):
        from app.services import general_task_service as svc
        self.svc = svc
        self.cfg = SimpleNamespace(skill_tool_loop_max_input_tokens=60000, skill_tool_loop_max_seconds=900,
            skill_tool_loop_finalize_reserve_seconds=120, llm_enabled=True, llm_mock_mode=False, llm_api_key='test',
            model_registry_enabled='false', llm_temperature=0, llm_top_p=1, llm_max_tokens=8192,
            llm_reasoning_split=True, llm_retry_attempts=0, llm_retry_backoff_seconds=0, llm_timeout_seconds=120)
        self.target = SimpleNamespace(model_name='unit-model', qwen36_thinking_mode='provider_default',
            qwen36_thinking_source='test', url='http://127.0.0.1:1/v1/chat/completions', api_key='test',
            resolved=None, api_base='http://127.0.0.1:1')
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(svc, 'get_settings', return_value=self.cfg))
        self.stack.enter_context(patch('app.llm.registry_runtime.resolve_chat_completion_target', return_value=self.target))
        self.stack.enter_context(patch('app.llm.registry_runtime.record_chat_completion_attempt'))

    def response(self, **kwargs):
        import httpx
        return httpx.Response(200, request=httpx.Request('POST', self.target.url), **kwargs)

    def test_a_bounded_call_stops_replaying_at_cancel_or_deadline(self):
        import httpx
        self.cfg.llm_retry_attempts = 2  # three transport attempts when nothing stops them

        def timed_out(*args, **kwargs):
            sent.append(kwargs['timeout'])
            clock.sleep(delay)
            raise httpx.ReadTimeout('slow')
        for case in ('cancel', 'deadline'):
            clock = LogicalClock()
            sent, asks, delay = [], [], (0 if case == 'cancel' else .6)
            stop = (lambda: asks.append(1) or len(asks) > 1) if case == 'cancel' else (lambda: False)
            with self.subTest(case=case), patch.object(self.svc, 'time', clock), \
                    patch.object(self.svc, 'guarded_post', side_effect=timed_out):
                with self.assertRaises(RuntimeError if case == 'cancel' else TimeoutError):
                    self.svc._call_llm_with_tools(history(1), [], deadline=clock.monotonic() + 2, should_stop=stop)
                # Cancel: the replay after the first timeout is never sent. Deadline: the third would start
                # with under a second left, so it is not sent; each sent one waits only for the time left.
                self.assertEqual(len(sent), 1 if case == 'cancel' else 2)
                self.assertLessEqual(sent[-1].read, 2 if case == 'cancel' else 1.4)
                self.assertEqual([round(t.read, 3) for t in sent], [2] if case == 'cancel' else [2, 1.2])

    def test_a_request_admitted_too_late_for_the_deadline_is_not_sent(self):
        clock = LogicalClock()
        slow_admission = lambda *args, **kwargs: clock.sleep(.6)
        with patch.object(self.svc, 'time', clock), \
                patch('app.services.runtime_limits.reserve_pool', side_effect=slow_admission), \
                patch.object(self.svc, 'guarded_post') as post:
            with self.assertRaises(TimeoutError):
                self.svc._call_llm_with_tools(history(1), [], deadline=clock.monotonic() + 1.5)
        post.assert_not_called()

    def test_loop_total_reconciles_to_billable_usage(self):
        budget = ToolLoopBudget(self.cfg)
        response = self.response(json=dict(choices=[dict(message=dict(content='完成'), finish_reason='stop')], usage=CACHED))
        with patch.object(self.svc, 'guarded_post', return_value=response), budget.activate():
            self.svc._call_llm_with_tools(history(1), [])
        self.assertEqual(budget.total_input, 300)

    def test_truncated_submission_usage_is_reconciled_and_named(self):
        from app.services.tool_call_protocol import ToolCallProtocolError
        budget = ToolLoopBudget(self.cfg)
        chunks = [dict(choices=[dict(delta=dict(tool_calls=[dict(index=0, id='c1', type='function',
                      function=dict(name='append_table_rows', arguments='{"rows":['))]))]),
                  dict(choices=[dict(delta={}, finish_reason='length')], usage=CACHED)]
        text = ''.join(f'data: {json.dumps(c)}\n\n' for c in chunks) + 'data: [DONE]\n\n'
        tools = [dict(type='function', function=dict(name='append_table_rows', parameters=dict(type='object', properties={})))]
        with patch.object(self.svc, 'guarded_post', return_value=self.response(text=text)), budget.activate():
            with self.assertRaises(ToolCallProtocolError) as caught:
                self.svc._call_llm_with_tools(history(1), tools)
        self.assertEqual(caught.exception.reason_code, 'tool_call_incomplete_finish_reason')
        self.assertEqual(caught.exception.tool_name, 'append_table_rows')
        self.assertEqual(budget.total_input, 300)


class RunBudgetActualComputeTests(unittest.TestCase):
    def test_cache_missing_keeps_reservation_but_zero_cache_is_measured(self):
        for usage, expected in ((CACHED, 300),
                (dict(prompt_tokens=1000, prompt_tokens_details=dict(cached_tokens=0)), 1000),
                (dict(prompt_tokens=1000), 50), ({}, 50), (None, 50)):
            with self.subTest(usage=usage):
                loop = ToolLoopBudget(SimpleNamespace())
                loop.total_input = 50
                loop.record_usage(50, usage)
                self.assertEqual(loop.total_input, expected)
                budget = RunBudget()
                reserved = budget.reserve(dict(messages=[]), tokens=50)
                budget.reconcile(reserved, usage)
                self.assertEqual(budget.total_tokens, expected)

    def test_missing_cache_does_not_disable_full_context_check(self):
        budget = RunBudget(dict(max_prompt_tokens=900))
        reserved = budget.reserve(dict(messages=[]), tokens=50)
        budget.reconcile(reserved, dict(prompt_tokens=1000))
        self.assertEqual(budget.total_tokens, 50)
        self.assertEqual(budget.reason, 'provider_input_cap')

    def test_record_run_total_counts_billable_and_loop_growth(self):
        budget = RunBudget()
        payload = dict(messages=history(1))
        reserved = budget.reserve(payload, outer=True, tokens=50)
        self.assertEqual((reserved, budget.total_tokens), (50, 50))
        budget.reconcile(reserved, CACHED)
        self.assertEqual(budget.total_tokens, 300)
        self.assertIsNone(budget.reason)

    def test_single_request_check_still_uses_the_whole_prompt(self):
        budget = RunBudget(dict(max_prompt_tokens=900))
        reserved = budget.reserve(dict(messages=[]), outer=True)
        budget.reconcile(reserved, CACHED)
        self.assertEqual(budget.total_tokens, 300)
        self.assertEqual(budget.reason, 'provider_input_cap')

    def test_cumulative_admission_uses_the_given_growth(self):
        from app.services.material_blocks.run_budget import BudgetExceeded
        payload = dict(messages=history(1))
        budget = RunBudget(dict(max_total_prompt_tokens=estimate_tokens(payload) + 10))
        budget.total_tokens = 20
        with self.assertRaises(BudgetExceeded):
            budget.admit(payload, outer=True)
        self.assertEqual(budget.admit(payload, outer=True, tokens=5), 5)


class SharedPoolActualComputeTests(unittest.TestCase):
    def test_pool_missing_cache_records_reservation_between_measured_rounds(self):
        from app.services.runtime_limits import record_pool_usage
        from contextlib import nullcontext
        with patch('app.core.database.get_conn', return_value=nullcontext(unittest.mock.Mock())), \
                patch('app.services.runtime_limits.execute') as execute:
            for usage, expected in ((CACHED, 300),
                    (dict(prompt_tokens=1000, prompt_tokens_details=dict(cached_tokens=0)), 1000),
                    (dict(prompt_tokens=1000), 50), ({}, 50), (None, 50)):
                with self.subTest(usage=usage):
                    record_pool_usage(dict(run_id='synthetic', estimated=50), usage)
                    self.assertEqual(execute.call_args.args[2][0], expected)

    def test_pool_estimates_growth_and_records_billable_usage(self):
        from app.core.database import get_conn, loads_json
        from app.services.runtime_limits import freeze_pool, reserve_pool, record_pool_usage
        identity = 'budget-actual-' + uuid.uuid4().hex
        with get_conn() as conn:
            conn.execute("INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,status,created_at,updated_at) VALUES(%s,'offline',%s,'general','general','draft','test','test')", (identity, identity))
            for name, parent in ((identity, None), (identity + '-a', identity)):
                conn.execute("INSERT INTO general_runs(run_id,skill_id,input_text,status,created_at,parent_run_id) VALUES(%s,%s,'','running','test',%s)", (name, identity, parent))
            freeze_pool(conn, identity, dict(C=1000, S=60000, O=None, T=1000))
            conn.commit()
        try:
            target = SimpleNamespace(source_context=dict(general_run_id=identity + '-a'))
            payload = dict(messages=history(2))
            self.assertGreater(estimate_tokens(payload), 1000)
            outcomes = []
            for _ in range(4):
                try:
                    reservation = reserve_pool(target, payload, tokens=300)
                    record_pool_usage(reservation, CACHED)
                    outcomes.append('admitted')
                except ToolLoopBudgetExceeded as exc:
                    outcomes.append(exc.reason)
            # Counting cached tokens would have refused the second request.
            self.assertEqual(outcomes, ['admitted'] * 3 + ['cumulative_input_cap'])
            with get_conn() as conn:
                row = conn.execute('SELECT options_json FROM general_runs WHERE run_id=%s', (identity,)).fetchone()
            pool = loads_json(row['options_json'], {})['_runtime_input_pool']
            self.assertEqual((pool['estimated'], pool['actual']), (900, 900))
        finally:
            with get_conn() as conn:
                conn.execute('DELETE FROM general_runs WHERE skill_id=%s', (identity,))
                conn.execute('DELETE FROM skills WHERE skill_id=%s', (identity,))
                conn.commit()


class RegistryUsageTests(unittest.TestCase):
    def test_registry_transport_reuses_loop_accounting_for_all_cache_cases(self):
        import httpx
        from app.llm.registry_runtime import post_chat_completion_to_target
        cfg = SimpleNamespace(llm_temperature=0, llm_retry_attempts=0, llm_timeout_seconds=5)
        target = SimpleNamespace(settings=cfg, model_name='unit-model',
            qwen36_thinking_mode='provider_default', qwen36_thinking_source='test',
            url='http://127.0.0.1:1/v1/chat/completions', api_key='', resolved=None,
            api_base='http://127.0.0.1:1', task_name='synthetic')
        for cached, expected in ((700, 300), (0, 1000), (None, None)):
            usage = dict(prompt_tokens=1000)
            if cached is not None:
                usage['prompt_tokens_details'] = dict(cached_tokens=cached)
            response = httpx.Response(200, request=httpx.Request('POST', target.url),
                json=dict(choices=[dict(message=dict(content='完成'), finish_reason='stop')], usage=usage))
            loop = ToolLoopBudget(SimpleNamespace())
            with self.subTest(cached=cached), loop.activate(), \
                    patch('app.services.runtime_limits.admit_target_payload', return_value={}), \
                    patch('app.services.runtime_limits.reserve_pool', return_value=None), \
                    patch('app.llm.registry_runtime.record_chat_completion_attempt') as audit, \
                    patch('app.llm.registry_runtime.guarded_post', return_value=response):
                post_chat_completion_to_target(target, messages=history(1), apply_request_options=False)
                self.assertEqual(loop.total_input, expected if expected is not None else loop.last_request[1])
                self.assertEqual(audit.call_args.kwargs['usage'], usage)

    def test_audit_preserves_raw_prompt_and_marks_missing_cache(self):
        from contextlib import nullcontext
        from app.llm.registry_runtime import ChatCompletionTarget, record_chat_completion_attempt
        target = ChatCompletionTarget(settings=SimpleNamespace(), task_name='synthetic',
            source_context=dict(source_kind='synthetic', run_id='synthetic'), model_name='unit-model',
            api_base='http://127.0.0.1:1', api_key='', registry_mode='true',
            resolved=SimpleNamespace(capability='chat', provider_id='p', provider_name='p',
                api_base_fingerprint='fp', model_id='m', model_alias='m', config_version=1))
        for cached in (700, 0, None):
            usage = dict(prompt_tokens=1000)
            if cached is not None:
                usage['prompt_tokens_details'] = dict(cached_tokens=cached)
            with self.subTest(cached=cached), \
                    patch('app.llm.registry_runtime.get_conn', return_value=nullcontext(unittest.mock.Mock())), \
                    patch('app.llm.registry_runtime.record_llm_call_with_policy') as record:
                record_chat_completion_attempt(target, logical_call_id='synthetic', retry_index=0,
                    request_hash_value='h', status_code=200, elapsed_ms=1, usage=usage)
                saved = record.call_args.kwargs
                self.assertEqual(saved['prompt_tokens'], 1000)
                self.assertEqual(saved['cached_prompt_tokens'], cached)
                self.assertEqual(saved['generation_params']['prompt_cache_reported'], cached is not None)
                self.assertEqual(saved['generation_params']['cumulative_input_measurement'],
                    'actual' if cached is not None else 'estimated')


class FairShareTests(unittest.TestCase):
    def test_one_object_of_a_batch_still_gets_an_equal_share(self):
        checks = [dict(check_id=f'c{i}', label=f'合成检查{i}') for i in range(8)]
        frozen = derive_budget(dict(S=100000, O=8192, capacity_source='fixture'), route='user_table',
                               checks=checks, objects=7, concurrency=3)
        loop = ToolLoopBudget(SimpleNamespace())
        self.assertTrue(apply_budget(loop, frozen))
        self.assertEqual(loop.max_total_input, -(-frozen['C'] // 7))


class TruncationRetryTests(unittest.TestCase):
    def truncated(self, name):
        from app.services.tool_call_protocol import ToolCallProtocolError, validate_tool_call_response
        with self.assertRaises(ToolCallProtocolError) as caught:
            validate_tool_call_response(dict(content='', finish_reason='length', tool_calls=[
                dict(id='c1', type='function', function=dict(name=name, arguments='{}'))]))
        return caught.exception

    def test_truncated_submission_retry_asks_for_small_batches(self):
        from app.services.tool_call_protocol import build_tool_call_protocol_nudge
        nudge = build_tool_call_protocol_nudge(self.truncated('append_table_rows'))
        self.assertIn('每批只提交1至2项', nudge)
        self.assertIn('理由精简', nudge)
        self.assertNotIn('每批只提交1至2项', build_tool_call_protocol_nudge(self.truncated('task_list')))

    def run_deep(self, version, *, model_output_capacity=None):
        from app.services import general_task_service as svc
        from app.services.deep_agent_tool_runtime_service import run_tool_runtime_agent
        from backend.tests.unit.test_deep_agent_runtime import _FakeToolRuntimeSession
        seen = []
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            root = Path(temp)
            (root / 'input').mkdir()
            cfg = SimpleNamespace(skill_tool_loop_max_input_tokens=60000, skill_tool_loop_max_seconds=900,
                skill_tool_loop_finalize_reserve_seconds=120, sandbox_image='test', sandbox_timeout_seconds=120,
                storage_root=str(root), sandbox_staged_dir=root)
            prefix = 'app.services.deep_agent_tool_runtime_service'
            stack.enter_context(patch(prefix + '.get_settings', return_value=cfg))
            stack.enter_context(patch(prefix + '.stage_input_files', return_value=root / 'input'))
            stack.enter_context(patch(prefix + '.cleanup_staged_dir'))
            stack.enter_context(patch(prefix + '._persist_artifacts', side_effect=lambda _, __, artifacts: artifacts))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.create_sandbox_session',
                                      return_value=_FakeToolRuntimeSession()))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='docker'))
            if model_output_capacity:
                # Only the frozen output capacity O matters here, not a database pool.
                stack.enter_context(patch('app.services.runtime_limits.apply_budget',
                    side_effect=lambda loop, frozen, **_: setattr(loop, 'max_output', model_output_capacity)))

            def call(messages, tools, **kwargs):
                seen.append(kwargs.get('max_tokens'))
                return dict(content='{"columns":["合成列"],"rows":[]}')

            stack.enter_context(patch.object(svc, '_call_llm_with_tools', side_effect=call))
            try:
                run_tool_runtime_agent(run_id='budget-output-test', system_prompt='system', user_input='合成输入',
                    bound_files=[], agent_policy={'max_steps': 2}, version_meta={'bundle_root_path': '/bundle', **version})
            except Exception:  # noqa: BLE001 - only the first request's output cap is under test here.
                pass
        return seen

    def test_item_submission_runs_send_8000_output_tokens_within_model_capacity(self):
        table = dict(output_schema=dict(result_contract=dict(kind='json', export_formats=['xlsx'])))
        self.assertEqual(self.run_deep(table)[0], 8000)
        self.assertEqual(self.run_deep({})[0], 4000)
        self.assertEqual(self.run_deep(table, model_output_capacity=6000)[0], 6000)


class RecordAttemptCapTests(unittest.TestCase):
    from tests.unit import test_record_skill_input as helpers
    setUp = helpers.RecordSkillInputTests.setUp
    add_rows = helpers.RecordSkillInputTests.add_rows
    dispatch = helpers.RecordSkillInputTests.dispatch
    make = helpers.RecordSkillInputTests.make

    def test_record_run_without_entry_ledger_gets_the_generic_attempt_cap(self):
        reader = self.make()
        self.assertEqual(reader.plan['ledger_mode'], 'not_applicable')
        self.assertEqual(reader.loop_budget.max_attempts, 60)
        self.assertEqual((reader.budget.limits['max_outer_model_attempts'],
                          reader.budget.limits['max_model_attempts_total']), (60, 60))

    def test_per_entry_record_run_keeps_its_calibrated_cap(self):
        from tests.unit.test_patient_record_material_blocks import plan
        reader = self.make(plan())
        self.assertEqual(reader.plan['ledger_mode'], 'medication_entries')
        self.assertEqual(reader.loop_budget.max_attempts, 8)

    def test_explicitly_lowered_attempt_limits_are_kept(self):
        from tests.unit.test_patient_record_material_blocks import plan, declaration
        reader = self.make(plan([declaration('record.diagnoses')], limits=dict(max_model_attempts_total=6)))
        self.assertEqual(reader.loop_budget.max_attempts, 6)


if __name__ == '__main__':
    unittest.main()
