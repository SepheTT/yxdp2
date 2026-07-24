from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
from app.services.tool_runtime.capability_decision_state import CapabilityDecisionState
from app.services.tool_runtime.orchestration_tools import (
    build_host_recovery_selection,
    build_orchestration_tool_catalog,
)
from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec, build_runtime_tool_set
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


def _run_ctx(*, files: bool = False, target: dict | None = None) -> RunToolContext:
    audit: dict = {"_source": "default_agent_chat"}
    if files:
        audit["runtime_file_ids"] = ["file-1"]
    if target:
        audit["structured_skill_target"] = target
    return RunToolContext.from_run(
        run_id="parent-1",
        user_id="member-1",
        is_admin=False,
        role="member",
        audit_source_context=audit,
    )


def _dispatch_ctx() -> SandboxDispatchContext:
    ctx = SandboxDispatchContext(
        session=None,
        warnings=[],
        trace_steps=[],
        emit=MagicMock(),
        strategy={},
        version_meta={
            "skill_id": DEFAULT_AGENT_SKILL_ID,
            "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
        },
        host_conn=object(),
    )
    ctx.capability_decision_state.enabled = True
    return ctx


def _projection(skill_id: str, *, auto: bool = True, route: str = "child_run") -> dict:
    return {
        "skill_id": skill_id,
        "display": {"name": f"Capability {skill_id}", "description": "safe public description"},
        "availability": {
            "can_launch": True,
            "can_auto_select": auto,
            "reason": None,
            "auto_select_reason": None if auto else "not_enabled",
        },
        "resolved_version_id": f"version-{skill_id}",
        "execution_route": route,
        "preferred_entry_shell": "chat" if route == "entry_shell" else None,
        "launch_contract": {},
        "output_object_types": ["file"],
    }


def _snapshot(skill_id: str, *, auto: bool = True) -> dict:
    return {
        "skill_id": skill_id,
        "skill_name": f"Capability {skill_id}",
        "description": "safe public description",
        "can_launch": True,
        "can_auto_select": auto,
        "resolved_version_id": f"version-{skill_id}",
        "execution_route": "child_run",
    }


class CapabilityDecisionStateTests(unittest.TestCase):
    def test_pending_discovery_cannot_be_used_until_next_llm_round(self) -> None:
        state = CapabilityDecisionState(enabled=True)
        state.set_current_round(1)
        state.record_pending([_snapshot("skill-1")])

        self.assertIsNotNone(state.discovery_guard_payload())
        self.assertFalse(state.deliver_pending_for_round(1))
        self.assertIsNone(state.delivered_candidate("skill-1"))
        self.assertTrue(state.deliver_pending_for_round(2))
        self.assertIsNone(state.discovery_guard_payload())
        self.assertEqual(state.delivered_candidate("skill-1")["resolved_version_id"], "version-skill-1")

    def test_state_is_per_parent_context(self) -> None:
        first = _dispatch_ctx()
        second = _dispatch_ctx()
        first.capability_decision_state.set_current_round(1)
        first.capability_decision_state.record_pending([_snapshot("skill-1")])
        first.capability_decision_state.deliver_pending_for_round(2)

        self.assertEqual(first.capability_decision_state.phase, "delivered")
        self.assertEqual(second.capability_decision_state.phase, "none")

    def test_same_round_discovery_snapshots_are_delivered_as_a_union(self) -> None:
        state = CapabilityDecisionState(enabled=True)
        state.set_current_round(1)
        state.record_pending([_snapshot("skill-1")])
        state.record_pending([_snapshot("skill-2")])

        self.assertTrue(state.deliver_pending_for_round(2))
        self.assertEqual(set(state.delivered_candidates), {"skill-1", "skill-2"})

    def test_child_terminal_failure_projection_is_deterministic(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _project_terminal_child_result

        projected = _project_terminal_child_result(
            {
                "ok": False,
                "terminal": True,
                "terminal_reason": "child_skill_failed",
                "child_run_id": "child-1",
                "skill_name": "PPT Skill",
                "status": "failed",
                "error_summary": "LLM returned empty response",
            }
        )

        self.assertEqual(projected["status"], "failed")
        self.assertIn("PPT Skill", projected["output"])
        self.assertIn("child-1", projected["output"])
        self.assertIn("LLM returned empty response", projected["output"])
        self.assertNotIn("Python", projected["output"])
        self.assertNotIn("sandbox", projected["output"].lower())

    def test_child_terminal_success_projection_uses_registered_artifact_facts(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _project_terminal_child_result

        projected = _project_terminal_child_result(
            {
                "ok": True,
                "terminal": True,
                "terminal_reason": "child_skill_success",
                "child_run_id": "child-success",
                "skill_name": "PPT Skill",
                "status": "success",
                "output": "现在我将通过 create_rich_artifact 发布。",
                "artifacts": [
                    {
                        "name": "summer-intro.pptx",
                        "path": "summer-intro.pptx",
                        "size_bytes": 40263,
                    }
                ],
                "artifact_metas": [
                    {
                        "artifact_id": "artifact-1",
                        "title": "summer-intro.pptx",
                    }
                ],
            }
        )

        self.assertEqual(projected["status"], "success")
        self.assertEqual(projected["error"], "")
        self.assertIn("PPT Skill", projected["output"])
        self.assertIn("summer-intro.pptx", projected["output"])
        self.assertIn("已生成并登记", projected["output"])
        self.assertNotIn("create_rich_artifact", projected["output"])

    def test_child_terminal_success_projection_does_not_claim_registration_from_raw_artifact(
        self,
    ) -> None:
        from app.services.deep_agent_tool_runtime_service import _project_terminal_child_result

        projected = _project_terminal_child_result(
            {
                "ok": True,
                "terminal": True,
                "terminal_reason": "child_skill_success",
                "child_run_id": "child-unregistered",
                "skill_name": "PPT Skill",
                "status": "success",
                "output": "现在我将通过 create_rich_artifact 发布。",
                "artifacts": [
                    {
                        "name": "summer-unregistered.pptx",
                        "path": "summer-unregistered.pptx",
                        "size_bytes": 1024,
                    }
                ],
                "artifact_metas": [],
            }
        )

        self.assertEqual(projected["status"], "success")
        self.assertIn("summer-unregistered.pptx", projected["output"])
        self.assertIn("已生成", projected["output"])
        self.assertNotIn("已生成并登记", projected["output"])
        self.assertNotIn("create_rich_artifact", projected["output"])

    def test_child_terminal_success_projection_keeps_text_only_result(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _project_terminal_child_result

        projected = _project_terminal_child_result(
            {
                "ok": True,
                "terminal": True,
                "terminal_reason": "child_skill_success",
                "child_run_id": "child-text",
                "skill_name": "Text Skill",
                "status": "success",
                "output": "这是子技能的真实文本结果。",
            }
        )

        self.assertEqual(projected["status"], "success")
        self.assertEqual(projected["output"], "这是子技能的真实文本结果。")

    def test_child_terminal_success_projection_does_not_treat_text_artifact_as_file(
        self,
    ) -> None:
        from app.services.deep_agent_tool_runtime_service import _project_terminal_child_result

        output = "请补充 PPT 的主题、受众、页数和风格。"
        projected = _project_terminal_child_result(
            {
                "ok": True,
                "terminal": True,
                "terminal_reason": "child_skill_success",
                "child_run_id": "child-clarification",
                "skill_name": "PPT Skill",
                "status": "success",
                "output": output,
                "artifacts": [],
                "artifact_metas": [
                    {
                        "artifact_id": "artifact-output",
                        "title": "PPT Skill 输出",
                        "content_type": "markdown",
                    }
                ],
            }
        )

        self.assertEqual(projected["status"], "success")
        self.assertEqual(projected["output"], output)
        self.assertNotIn("文件已生成", projected["output"])

    def test_child_terminal_success_projection_keeps_inline_file_evidence(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _project_terminal_child_result

        projected = _project_terminal_child_result(
            {
                "ok": True,
                "terminal": True,
                "terminal_reason": "child_skill_success",
                "child_run_id": "child-inline",
                "skill_name": "HTML Skill",
                "status": "success",
                "output": "HTML 已展示。",
                "inline_artifact": {
                    "kind": "stored_html",
                    "source": "stdout_html",
                    "filename": "_chat_output.html",
                },
                "artifact_metas": [
                    {
                        "artifact_id": "artifact-html",
                        "title": "HTML Skill 输出",
                        "content_type": "html",
                    }
                ],
            }
        )

        self.assertEqual(projected["status"], "success")
        self.assertIn("_chat_output.html", projected["output"])
        self.assertIn("已生成并登记", projected["output"])

    def test_child_terminal_failure_trace_omits_partial_artifacts(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _terminal_trace_snapshot

        snapshot = _terminal_trace_snapshot(
            {
                "ok": False,
                "terminal": True,
                "terminal_reason": "child_skill_failed",
                "child_run_id": "child-failed",
                "skill_name": "PPT Skill",
                "status": "failed",
                "error_summary": "execution failed",
                "artifacts": [{"name": "partial.pptx"}],
                "artifact_metas": [{"artifact_id": "partial-artifact"}],
            }
        )

        self.assertNotIn("artifacts", snapshot)
        self.assertNotIn("artifact_metas", snapshot)

class CapabilityDecisionRegistryTests(unittest.TestCase):
    def test_protected_side_effect_is_guarded_but_run_state_is_exempt(self) -> None:
        called: list[str] = []
        catalog = {
            "write_file": ToolBuilder(
                schema={"type": "function", "function": {"name": "write_file"}},
                build_executor=lambda _run, _dispatch: lambda _args: (
                    called.append("write") or ToolDispatchResult({"ok": True})
                ),
            ),
            "task_create": ToolBuilder(
                schema={"type": "function", "function": {"name": "task_create"}},
                build_executor=lambda _run, _dispatch: lambda _args: (
                    called.append("task") or ToolDispatchResult({"ok": True})
                ),
            ),
        }
        ctx = _dispatch_ctx()
        tool_set = build_runtime_tool_set(
            [
                ToolSpec("write_file", Realm.SANDBOX, "write", True, False),
                ToolSpec("task_create", Realm.RUN_STATE, "write", True, False),
            ],
            catalog,
            run_ctx=_run_ctx(),
            dispatch_ctx=ctx,
        )

        self.assertEqual(tool_set.dispatch("write_file", {}).payload["code"], "capability_discovery_required")
        self.assertTrue(tool_set.dispatch("task_create", {}).payload["ok"])
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending([_snapshot("skill-1")])
        ctx.capability_decision_state.deliver_pending_for_round(2)
        self.assertTrue(tool_set.dispatch("write_file", {}).payload["ok"])
        self.assertEqual(called, ["task", "write"])

    def test_requested_target_keeps_native_side_effects_locked_after_discovery(self) -> None:
        called: list[str] = []
        catalog = {
            "write_file": ToolBuilder(
                schema={"type": "function", "function": {"name": "write_file"}},
                build_executor=lambda _run, _dispatch: lambda _args: (
                    called.append("write") or ToolDispatchResult({"ok": True})
                ),
            ),
            "task_create": ToolBuilder(
                schema={"type": "function", "function": {"name": "task_create"}},
                build_executor=lambda _run, _dispatch: lambda _args: (
                    called.append("task") or ToolDispatchResult({"ok": True})
                ),
            ),
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_frozen_target({
            "source": "requested",
            "skill_id": "skill-1",
            "skill_version_id": "version-skill-1",
        })
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending([_snapshot("skill-2")])
        ctx.capability_decision_state.deliver_pending_for_round(2)
        tool_set = build_runtime_tool_set(
            [
                ToolSpec("write_file", Realm.SANDBOX, "write", True, False),
                ToolSpec("task_create", Realm.RUN_STATE, "write", True, False),
            ],
            catalog,
            run_ctx=_run_ctx(),
            dispatch_ctx=ctx,
        )

        self.assertEqual(tool_set.dispatch("write_file", {}).payload["code"], "requested_skill_target_required")
        self.assertTrue(tool_set.dispatch("task_create", {}).payload["ok"])
        self.assertEqual(called, ["task"])

    def test_terminal_gate_precedes_unknown_tool_lookup(self) -> None:
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.terminalize("selection_required")
        tool_set = build_runtime_tool_set([], {}, run_ctx=_run_ctx(), dispatch_ctx=ctx)

        result = tool_set.dispatch("made_up_tool", {})

        self.assertEqual(result.payload["code"], "capability_terminal_locked")
        self.assertEqual(result.payload["terminal_reason"], "selection_required")


class CapabilityDecisionOrchestrationTests(unittest.TestCase):
    def test_list_skills_schema_requires_a_focused_keyword(self) -> None:
        schema = build_orchestration_tool_catalog()["list_skills"].schema["function"]
        self.assertEqual(schema["parameters"]["required"], ["keyword"])
        self.assertIn("focused semantic keyword", schema["description"])

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_selection_accepts_only_delivered_subset_and_becomes_terminal(self, mock_project) -> None:
        mock_project.return_value = {
            "skill-1": _projection("skill-1"),
            "skill-2": _projection("skill-2"),
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending([_snapshot("skill-1"), _snapshot("skill-2")])
        ctx.capability_decision_state.deliver_pending_for_round(2)
        executor = build_orchestration_tool_catalog()["request_skill_selection"].build_executor(_run_ctx(), ctx)

        result = executor({"skill_ids": ["skill-1", "skill-2"], "reason": "ambiguous"})

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["code"], "skill_selection_required")
        self.assertEqual(
            [item["skill_id"] for item in result.payload["selection"]["candidates"]],
            ["skill-1", "skill-2"],
        )
        self.assertTrue(ctx.capability_decision_state.terminal)

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_host_recovery_revalidates_delivered_candidates_without_selecting_one(
        self,
        mock_project,
    ) -> None:
        mock_project.return_value = {
            f"skill-{index}": _projection(f"skill-{index}")
            for index in range(1, 7)
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending(
            [_snapshot(f"skill-{index}") for index in range(1, 7)]
        )
        ctx.capability_decision_state.deliver_pending_for_round(2)

        result = build_host_recovery_selection(_run_ctx(), ctx)

        self.assertIsNotNone(result)
        self.assertEqual(result["code"], "host_capability_selection_required")
        self.assertEqual(
            result["decision_source"],
            "host_recovery_after_capability_non_decision",
        )
        self.assertFalse(result["model_action"])
        self.assertEqual(result["selection"]["reason"], "ambiguous")
        self.assertEqual(
            [item["skill_id"] for item in result["selection"]["candidates"]],
            [f"skill-{index}" for index in range(1, 7)],
        )
        self.assertTrue(ctx.capability_decision_state.terminal)
        self.assertFalse(ctx.capability_decision_state.decision_path_committed)

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_host_recovery_refuses_stale_or_unavailable_snapshot(self, mock_project) -> None:
        stale = _projection("skill-1")
        stale["resolved_version_id"] = "version-new"
        unavailable = _projection("skill-2")
        unavailable["availability"]["can_launch"] = False
        mock_project.return_value = {
            "skill-1": stale,
            "skill-2": unavailable,
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending(
            [_snapshot("skill-1"), _snapshot("skill-2")]
        )
        ctx.capability_decision_state.deliver_pending_for_round(2)

        result = build_host_recovery_selection(_run_ctx(), ctx)

        self.assertIsNone(result)
        self.assertFalse(ctx.capability_decision_state.terminal)

    def test_requested_target_rejects_selection_and_different_skill(self) -> None:
        target = {
            "source": "requested",
            "skill_id": "skill-1",
            "skill_version_id": "version-skill-1",
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_frozen_target(target)
        catalog = build_orchestration_tool_catalog()

        selection = catalog["request_skill_selection"].build_executor(_run_ctx(target=target), ctx)(
            {"skill_ids": ["skill-2"], "reason": "confirmation_required"}
        )

        self.assertEqual(selection.payload["code"], "requested_skill_target_mismatch")
        self.assertTrue(ctx.capability_decision_state.terminal)

        other_ctx = _dispatch_ctx()
        other_ctx.capability_decision_state.set_frozen_target(target)
        run_result = catalog["run_skill"].build_executor(_run_ctx(target=target), other_ctx)(
            {"skill_id": "skill-2", "input_text": "do work"}
        )

        self.assertEqual(run_result.payload["code"], "requested_skill_target_mismatch")
        self.assertTrue(other_ctx.capability_decision_state.terminal)

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_implicit_non_auto_candidate_fails_terminal_without_native_fallback(self, mock_project) -> None:
        mock_project.return_value = {"skill-1": _projection("skill-1", auto=False)}
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending([_snapshot("skill-1", auto=False)])
        ctx.capability_decision_state.deliver_pending_for_round(2)

        result = build_orchestration_tool_catalog()["run_skill"].build_executor(_run_ctx(), ctx)(
            {"skill_id": "skill-1", "input_text": "do work"}
        )

        self.assertEqual(result.payload["code"], "skill_auto_select_not_allowed")
        self.assertTrue(ctx.capability_decision_state.terminal)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_truncated_discovery_never_becomes_deliverable(self, mock_library) -> None:
        mock_library.return_value = {
            "items": [_projection("skill-1")],
            "total": 2,
            "page": 1,
            "page_size": 1,
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)

        result = build_orchestration_tool_catalog()["list_skills"].build_executor(_run_ctx(), ctx)(
            {"limit": 1}
        )

        self.assertTrue(result.payload["truncated"])
        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "capability_discovery_truncated")
        self.assertEqual(ctx.capability_decision_state.phase, "failed")
        self.assertFalse(ctx.capability_decision_state.deliver_pending_for_round(2))
        guard = ctx.capability_decision_state.discovery_guard_payload()
        self.assertIsNotNone(guard)
        self.assertIn("focused keyword", guard["error"])

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_entry_shell_target_returns_cta_without_starting_child(self, mock_project) -> None:
        mock_project.return_value = {"skill-shell": _projection("skill-shell", auto=False, route="entry_shell")}
        target = {
            "source": "requested",
            "skill_id": "skill-shell",
            "skill_version_id": "version-skill-shell",
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_frozen_target(target)
        executor = build_orchestration_tool_catalog()["run_skill"].build_executor(_run_ctx(target=target), ctx)

        result = executor({"skill_id": "skill-shell", "input_text": "continue"})

        self.assertEqual(result.payload["code"], "entry_shell_required")
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)
        self.assertTrue(ctx.capability_decision_state.terminal)

    @patch("app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result")
    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_implicit_files_require_raw_version_contract_before_child_reservation(
        self,
        mock_project,
        mock_resolve,
    ) -> None:
        mock_project.return_value = {"skill-1": _projection("skill-1")}
        mock_resolve.return_value.row = {
            "skill_id": "skill-1",
            "skill_name": "Capability skill-1",
            "version": {
                "skill_version_id": "version-skill-1",
                "runtime_mode": "default",
                "launch_contract_json": {},
            },
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending([_snapshot("skill-1")])
        ctx.capability_decision_state.deliver_pending_for_round(2)
        executor = build_orchestration_tool_catalog()["run_skill"].build_executor(_run_ctx(files=True), ctx)

        result = executor({"skill_id": "skill-1", "input_text": "create output"})

        self.assertEqual(result.payload["code"], "skill_input_contract_mismatch")
        self.assertEqual(result.payload["validation"]["error"], "explicit_file_contract_required")
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)


if __name__ == "__main__":
    unittest.main()
