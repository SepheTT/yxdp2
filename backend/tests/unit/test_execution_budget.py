from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.services.execution_budget import (
    TOOL_RUNTIME_DEFAULT_MAX_STEPS,
    build_execution_budget_shadow_snapshot,
    resolve_execution_budget_shadow,
)
from app.services.deep_agent_tool_runtime_service import _attach_runtime_snapshots_to_error
from app.services.general_agent_runtime_service import DeepAgentError
from app.services.tool_runtime.registry import BudgetClass, Realm, ToolSpec, derive_budget_class
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class TestExecutionBudgetShadow(unittest.TestCase):
    def test_tool_runtime_legacy_resolution_is_observe_only(self):
        resolution = resolve_execution_budget_shadow(
            {"max_steps": 24, "max_child_skill_runs_per_parent": 2},
            runtime_mode="deep_agent",
            execution_protocol="tool_runtime_v1",
        )

        self.assertTrue(resolution.applicable)
        self.assertEqual(resolution.source, "legacy_max_steps")
        self.assertEqual(resolution.enforcement_mode, "legacy_aggregate_shadow")
        self.assertEqual(resolution.legacy_steps_hard, 24)
        self.assertEqual(resolution.llm_rounds_hard, 30)
        self.assertEqual(resolution.child_skill_runs_hard, 2)

    def test_missing_and_profile_policy_remain_shadow_only(self):
        missing = resolve_execution_budget_shadow(
            None,
            runtime_mode="deep_agent",
            execution_protocol="tool_runtime_v1",
        )
        profile = resolve_execution_budget_shadow(
            {"execution_budget_profile": "standard", "max_steps": 300},
            runtime_mode="deep_agent",
            execution_protocol="tool_runtime_v1",
        )

        self.assertEqual(missing.legacy_steps_hard, TOOL_RUNTIME_DEFAULT_MAX_STEPS)
        self.assertIn("legacy_policy_missing", missing.warnings)
        self.assertEqual(profile.source, "explicit_profile_pending_calibration")
        self.assertIn("execution_budget_profile_shadow_only", profile.warnings)
        self.assertEqual(profile.enforcement_mode, "legacy_aggregate_shadow")

    def test_missing_code_block_policy_keeps_legacy_default(self):
        missing = resolve_execution_budget_shadow(
            None,
            runtime_mode="deep_agent",
            execution_protocol="code_block_v1",
        )

        self.assertEqual(missing.legacy_steps_hard, 60)

    def test_code_block_shadow_projects_safety_cap_without_enforcing(self):
        resolution = resolve_execution_budget_shadow(
            {"max_steps": 300},
            runtime_mode="deep_agent",
            execution_protocol="code_block_v1",
        )

        self.assertEqual(resolution.legacy_steps_hard, 300)
        self.assertEqual(resolution.llm_rounds_hard, 610)
        self.assertEqual(resolution.code_executions_shadow_hard, 40)
        self.assertIn("legacy_code_execution_would_clamp", resolution.warnings)

    def test_non_deep_agent_is_not_applicable(self):
        resolution = resolve_execution_budget_shadow(
            {"max_steps": 300},
            runtime_mode="default",
            execution_protocol="code_block_v1",
        )

        self.assertFalse(resolution.applicable)
        self.assertEqual(resolution.source, "not_applicable")

    def test_snapshot_separates_model_calls_from_internal_trace_steps(self):
        counters = SimpleNamespace(
            tool_calls_executed=3,
            shadow_llm_rounds=2,
            shadow_frame_total_tool_calls=2,
            shadow_work_tool_calls=0,
            shadow_task_ops=2,
            shadow_discovery_ops=0,
            shadow_child_skill_calls=0,
            shadow_unknown_tool_calls=0,
            shadow_model_tool_steps_traced=2,
            shadow_tool_results_succeeded=2,
            shadow_tool_results_failed=0,
            shadow_novel_work_results=0,
            shadow_repeated_work_results=0,
        )
        snapshot = build_execution_budget_shadow_snapshot(
            {"source": "legacy_max_steps"},
            counters,
            [{"tool": "task_create"}, {"tool": "task_update"}, {"tool": "finalize"}],
        )

        self.assertFalse(snapshot["enforcement_changed"])
        self.assertEqual(snapshot["usage"]["legacy_tool_calls_executed"], 3)
        self.assertEqual(snapshot["usage"]["frame_total_tool_calls"], 2)
        self.assertEqual(snapshot["usage"]["task_ops"], 2)
        self.assertEqual(snapshot["usage"]["runtime_internal_ops_observed"], 1)

    def test_existing_error_trace_receives_shadow_snapshot(self):
        trace_steps = [{"tool": "custom_finalize"}]
        dispatch_ctx = SandboxDispatchContext(
            session=None,
            warnings=[],
            trace_steps=trace_steps,
            emit=lambda *args, **kwargs: None,
            strategy={},
            version_meta={},
            budget_shadow_enabled=True,
            budget_shadow_resolution={"source": "legacy_max_steps"},
        )
        dispatch_ctx.counters.shadow_llm_rounds = 1
        exc = DeepAgentError("failed", partial_trace={"steps": trace_steps, "fatal_errors": ["x"]})

        _attach_runtime_snapshots_to_error(exc, dispatch_ctx, trace_steps)

        self.assertEqual(exc.partial_trace["fatal_errors"], ["x"])
        self.assertEqual(exc.partial_trace["execution_budget_shadow"]["usage"]["llm_rounds"], 1)

    def test_flag_off_error_without_tasks_keeps_partial_trace_absent(self):
        trace_steps = [{"tool": "custom_finalize"}]
        dispatch_ctx = SandboxDispatchContext(
            session=None,
            warnings=[],
            trace_steps=trace_steps,
            emit=lambda *args, **kwargs: None,
            strategy={},
            version_meta={},
            budget_shadow_enabled=False,
        )
        exc = DeepAgentError("failed")

        _attach_runtime_snapshots_to_error(exc, dispatch_ctx, trace_steps)

        self.assertIsNone(exc.partial_trace)


class TestBudgetClassDerivation(unittest.TestCase):
    def test_realm_mapping_and_override(self):
        self.assertEqual(
            derive_budget_class(ToolSpec("task_create", Realm.RUN_STATE, "write", True, False)),
            BudgetClass.TASK,
        )
        self.assertEqual(
            derive_budget_class(ToolSpec("list_skills", Realm.HOST_ORCHESTRATION, "read", False, False)),
            BudgetClass.DISCOVERY,
        )
        self.assertEqual(
            derive_budget_class(ToolSpec("run_skill", Realm.HOST_ORCHESTRATION, "write", True, False)),
            BudgetClass.CHILD_SKILL,
        )
        self.assertEqual(
            derive_budget_class(ToolSpec("read_file", Realm.SANDBOX, "read", False, False)),
            BudgetClass.WORK,
        )
        self.assertEqual(
            derive_budget_class(
                ToolSpec(
                    "special",
                    Realm.SANDBOX,
                    "read",
                    False,
                    False,
                    budget_class_override=BudgetClass.DISCOVERY,
                )
            ),
            BudgetClass.DISCOVERY,
        )


if __name__ == "__main__":
    unittest.main()
