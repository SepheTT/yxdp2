"""Conditional B2 contracts; synthetic owner checks do not prove R9 capacity.

These tests intentionally stay red until the parent has proved that original
closing-input reserve is the sole remaining blocker in final-payload replay.
"""
from tests.support import test_env  # noqa: F401

import ast
from copy import deepcopy
import inspect
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.services import deep_agent_tool_runtime_service as runtime
from app.services.material_blocks import record_writing as writing
from app.services.material_blocks.run_budget import estimate_tokens
from app.services.tool_loop_budget import (
    ACTIVE_TOOL_LOOP_BUDGET, ToolLoopBudget, ToolLoopBudgetExceeded,
)


def budget(clock=lambda: 0):
    owner = ToolLoopBudget(SimpleNamespace(skill_tool_loop_max_input_tokens=111616,
        skill_tool_loop_max_seconds=900, skill_tool_loop_finalize_reserve_seconds=120),
        clock=clock, started=0)
    owner.max_total_input, owner.max_output, owner.max_attempts = 360000, 16384, 40
    owner.frozen_limits = dict(S=111616, O=16384, C=360000, T=900)
    return owner


def payload(owner, text='完整合成请求。'):
    return owner.payload([dict(role='user', content=text)], [],
        dict(model='offline-synthetic', max_tokens=128, temperature=0))


class HostDirectCloseBudgetTests(unittest.TestCase):
    def test_default_and_other_budget_instances_keep_S_input_reserve(self):
        selected, ordinary = budget(), budget()
        self.assertEqual(selected._closing_reserve(), selected.max_input)
        selected.use_host_direct_close_input_reserve()
        self.assertEqual(selected._closing_reserve(), 0)
        self.assertEqual(ordinary._closing_reserve(), ordinary.max_input)
        self.assertFalse(selected.finalizing)
        self.assertFalse(ordinary.finalizing)

    def test_only_input_reserve_changes_and_original_owner_keeps_its_accounts(self):
        owner = budget()
        owner.total_input, owner.attempts = 250000, 5
        owner.last_request = (('historical-shape',), 20000)
        before = deepcopy({name: getattr(owner, name) for name in (
            'started', 'max_input', 'max_output', 'max_total_input', 'max_seconds',
            'reserve_seconds', 'max_attempts', 'attempts', 'total_input', 'last_request', 'frozen_limits')})
        request = payload(owner)
        with self.assertRaisesRegex(ToolLoopBudgetExceeded, 'cumulative_input_cap'):
            owner.admit(request)
        owner.use_host_direct_close_input_reserve()
        owner.admit(request)
        self.assertEqual({name: getattr(owner, name) for name in before}, before)
        self.assertFalse(owner.finalizing)
        self.assertEqual(owner.output_limit(20000), 16384)
        with owner.activate():
            self.assertIs(ACTIVE_TOOL_LOOP_BUDGET.get(), owner)

    def test_direct_close_still_enforces_S_C_time_and_attempt_reserves(self):
        for fault in ('S', 'C', 'time', 'attempts'):
            with self.subTest(fault=fault):
                now = [0]
                owner = budget(clock=lambda: now[0])
                owner.use_host_direct_close_input_reserve()
                request = payload(owner)
                if fault == 'S':
                    request = payload(owner, '中' * (owner.max_input * 2))
                elif fault == 'C':
                    owner.total_input = owner.max_total_input - estimate_tokens(request) + 1
                elif fault == 'time':
                    now[0] = owner.max_seconds - owner.reserve_seconds
                else:
                    owner.attempts = owner.max_attempts - 1
                reason = dict(S='input_cap', C='cumulative_input_cap',
                    time='time_cap', attempts='model_attempt_cap')[fault]
                with self.assertRaisesRegex(ToolLoopBudgetExceeded, reason):
                    owner.reserve_attempt(request)
                self.assertFalse(owner.finalizing)
                if fault == 'time':
                    self.assertEqual(owner.reserve_seconds, 120)
                if fault == 'attempts':
                    self.assertEqual(owner.attempts, owner.max_attempts - 1)

    def test_retry_keeps_one_reservation_and_missing_usage_estimate_then_reconciles_zero_cache(self):
        owner = budget()
        owner.use_host_direct_close_input_reserve()
        request = payload(owner)
        reserved = owner.reserve_attempt(request)
        total = owner.total_input
        self.assertGreater(total, 0)
        self.assertEqual(owner.reserve_attempt(request, retry_reserved=reserved), reserved)
        self.assertEqual(owner.attempts, 2)
        self.assertEqual(owner.total_input, total)
        owner.record_usage(reserved, dict(prompt_tokens=reserved + 7))
        self.assertEqual(owner.total_input, total)
        owner.record_usage(reserved, dict(prompt_tokens=reserved + 7,
            prompt_tokens_details=dict(cached_tokens=0)))
        self.assertEqual(owner.total_input, total + 7)
        self.assertFalse(owner.finalizing)

    def test_actual_exclusive_writing_branch_selects_before_constructor_and_returns_without_model_close(self):
        # Execute the unchanged source body of the real dispatch branch. Staging,
        # connections and unrelated dispatch setup are outside this narrow check.
        tree = ast.parse(inspect.getsource(runtime.run_tool_runtime_agent))
        branches = [node for node in ast.walk(tree) if isinstance(node, ast.If)
            and isinstance(node.test, ast.Name) and node.test.id == 'record_writing_active']
        self.assertEqual(len(branches), 1)
        branch = branches[0]
        self.assertIsInstance(branch.body[-1], ast.Return)
        calls = [node.func.attr for node in ast.walk(branch) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)]
        self.assertNotIn('finalize', calls)
        all_selectors = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'use_host_direct_close_input_reserve']
        self.assertEqual(len(all_selectors), 1)
        self.assertIn(all_selectors[0], list(ast.walk(branch)))
        fn = ast.FunctionDef(name='exclusive_writing_branch', args=ast.arguments(
            posonlyargs=[], args=[], vararg=None, kwonlyargs=[], kw_defaults=[], kwarg=None, defaults=[]),
            body=deepcopy(branch.body), decorator_list=[])
        compiled = compile(ast.fix_missing_locations(ast.Module(body=[fn], type_ignores=[])),
            '<actual-writing-dispatch-branch>', 'exec')
        owner = budget()
        frozen = deepcopy(owner.frozen_limits)
        no_model = Mock(side_effect=AssertionError('unexpected organizer or final model call'))
        context = SimpleNamespace(encounter_context={})
        env = dict(host_conn=Mock(), run_id='synthetic-run', loop_budget=owner,
            run_tool_context=context, version_meta={}, runtime_tool_set=SimpleNamespace(),
            dispatch_ctx=SimpleNamespace(knowledge_receipt_registry=SimpleNamespace()),
            system_prompt='合成作者要求', user_input='合成输入', _call_llm_with_tools=no_model,
            llm_kwargs={}, _general_run_cancel_requested=lambda *args: False,
            max_steps=30, emit=Mock(), trace_steps=[], warnings=[], original_input_records={})
        host = SimpleNamespace(steps=[], run=Mock(return_value=dict(trace=dict(steps=[]),
            output_object={}, warnings=[])))
        def construct(**kwargs):
            self.assertIs(kwargs['budget'], owner)
            self.assertEqual(owner._closing_reserve(), 0)
            self.assertEqual(owner.attempts, 0)
            self.assertEqual(owner.total_input, 0)
            self.assertFalse(owner.finalizing)
            return host
        exec(compiled, env)
        with patch.object(writing, 'RecordWriting', side_effect=construct) as create, \
                patch('app.services.runtime_limits.freeze_pool') as freeze, \
                patch('app.services.common_result_exit_service.submit_result', side_effect=lambda result, **kw: result), \
                patch('app.services.common_result_exit_service.seal_submission', side_effect=lambda result, **kw: result), \
                patch('app.services.author_result_service.project_record_writing', return_value=None):
            result = env['exclusive_writing_branch']()
        create.assert_called_once()
        host.run.assert_called_once()
        freeze.assert_called_once_with(env['host_conn'], 'synthetic-run', frozen)
        self.assertEqual(result['trace']['steps'], [])
        self.assertEqual(owner.frozen_limits, frozen)
        no_model.assert_not_called()


if __name__ == '__main__':
    unittest.main()
