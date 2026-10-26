from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.services.default_agent_constants import DEFAULT_AGENT_RUNTIME_ADAPTER, DEFAULT_AGENT_SKILL_ID
from app.services.tool_runtime.capability_decision_state import CapabilityDecisionState
from app.services.tool_runtime.orchestration_tools import (
    CAPABILITY_DISCOVERY_MAX_CANDIDATES,
    _CAPABILITY_DISCOVERY_FETCH_PAGE_SIZE,
    HOST_PRE_DISPATCH_DECISION_SOURCE,
    HOST_PRE_DISPATCH_SELECTION_TERMINAL_REASON,
    HOST_PRE_DISPATCH_SELECTION_WARNING,
    _SkillResolution,
    build_host_recovery_selection,
    build_orchestration_tool_catalog,
    revalidate_delivered_candidates,
)
from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec, build_runtime_tool_set
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


def _run_ctx(*, files: bool = False, target: dict | None = None) -> RunToolContext:
    audit: dict = {"_source": "default_agent_chat", "execution_request": "do work"}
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


def _run_ctx_with_content_sources(*, selected: dict | None = None) -> RunToolContext:
    audit = {
        "_source": "default_agent_chat",
        "content_work_context": {
            "schema_version": 1,
            "previous_answer": {
                "message_id": "message-1",
                "source_text": "frozen answer",
                "source_text_sha256": "hash",
            },
            "artifact_candidates": [],
            "artifact_candidates_complete": True,
            "unique_artifact_leaf_id": None,
        },
    }
    if selected is not None:
        audit["selected_content_source"] = selected
    return RunToolContext.from_run(
        run_id="parent-1",
        user_id="member-1",
        is_admin=False,
        role="member",
        audit_source_context=audit,
    )


def _dispatch_ctx() -> SandboxDispatchContext:
    host_conn = MagicMock()
    host_conn.execute.return_value.fetchone.return_value = None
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
        host_conn=host_conn,
    )
    ctx.capability_decision_state.enabled = True
    return ctx


def _projection(
    skill_id: str,
    *,
    auto: bool = True,
    route: str = "child_run",
    can_delegate: bool = True,
) -> dict:
    dedicated = route == "entry_shell"
    action = "dedicated" if dedicated else ("inline" if can_delegate else "unavailable")
    effective_can_delegate = can_delegate and not dedicated
    target = (
        {
            "kind": "case_workspace",
            "product_entry": f"/skills/{skill_id}/run?skill_version_id=version-{skill_id}",
        }
        if dedicated
        else ({"kind": "current_task", "transport": "messages"} if can_delegate else None)
    )
    return {
        "skill_id": skill_id,
        "display": {"name": f"Capability {skill_id}", "description": "safe public description"},
        "availability": {
            "can_launch": True,
            "can_auto_select": auto,
            "reason": None,
            "auto_select_reason": None if auto else "not_enabled",
            # Default Agent delegation is gated on the completion contract; a
            # delivered candidate is only a runnable Child when this is true.
            "can_delegate": effective_can_delegate,
            "delegate_reason": None if effective_can_delegate else "completion_contract_missing",
        },
        "completion_contract": {
            "status": "valid_v3" if effective_can_delegate else "missing",
            "kind": "artifact",
            "formats": ["pptx"],
        },
        "resolved_version_id": f"version-{skill_id}",
        "execution_route": route,
        "preferred_entry_shell": "chat" if route == "entry_shell" else None,
        "launch_contract": {},
        "output_object_types": ["file"],
        "capability_action": {
            "action": action,
            "reason": None if action != "unavailable" else "completion_contract_missing",
            "target": target,
            "launch_summary": "在新的专用任务中继续" if dedicated else (
                "在当前对话中执行" if can_delegate else None
            ),
            "warning": "将打开新的专用任务。" if dedicated else None,
        },
    }


def _snapshot(skill_id: str, *, auto: bool = True, route: str = "child_run") -> dict:
    dedicated = route == "entry_shell"
    return {
        "skill_id": skill_id,
        "skill_name": f"Capability {skill_id}",
        "description": "safe public description",
        "can_launch": True,
        "can_auto_select": auto,
        "resolved_version_id": f"version-{skill_id}",
        "execution_route": route,
        "action": "dedicated" if dedicated else "inline",
        "validated_target": (
            {
                "kind": "case_workspace",
                "product_entry": f"/skills/{skill_id}/run?skill_version_id=version-{skill_id}",
            }
            if dedicated
            else {"kind": "current_task", "transport": "messages"}
        ),
    }


class CapabilityDecisionStateTests(unittest.TestCase):
    def test_terminal_ok_false_is_a_parent_failure_projection(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _terminal_result_failure_projection

        known = _terminal_result_failure_projection({
            "ok": False,
            "code": "capability_execution_unavailable",
            "display_summary": "当前没有可由助手自动执行的版本",
        })
        self.assertEqual(known, ("当前没有可由助手自动执行的版本", "capability_execution_unavailable"))

        unknown = _terminal_result_failure_projection({"ok": False, "code": "unknown_terminal"})
        self.assertEqual(unknown, ("本轮执行未完成，终止结果未通过。", "unknown_terminal"))
        self.assertIsNone(_terminal_result_failure_projection({"ok": True, "code": "selection_required"}))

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

def _echo_catalog(*names: str, called: list[str]) -> dict[str, ToolBuilder]:
    return {
        name: ToolBuilder(
            schema={"type": "function", "function": {"name": name}},
            build_executor=lambda _run, _dispatch, tool_name=name: lambda _args: (
                called.append(tool_name) or ToolDispatchResult({"ok": True})
            ),
        )
        for name in names
    }


_STAGE_GUARDED_SPECS = [
    ToolSpec("write_file", Realm.SANDBOX, "write", True, False),
    ToolSpec("list_files", Realm.SANDBOX, "read", False, False),
    ToolSpec("read_file", Realm.SANDBOX, "read", False, False),
    ToolSpec("task_create", Realm.RUN_STATE, "write", True, False),
    ToolSpec("task_update", Realm.RUN_STATE, "write", True, False),
    ToolSpec("task_list", Realm.RUN_STATE, "read", False, False),
    ToolSpec("task_get", Realm.RUN_STATE, "read", False, False),
]

_PATH_DEPENDENT_TOOLS = ("list_files", "read_file", "task_create", "task_update")


class CapabilityDecisionRegistryTests(unittest.TestCase):
    def test_run_state_writes_and_all_sandbox_tools_wait_for_a_resolved_path(self) -> None:
        called: list[str] = []
        names = tuple(spec.name for spec in _STAGE_GUARDED_SPECS)
        ctx = _dispatch_ctx()
        tool_set = build_runtime_tool_set(
            list(_STAGE_GUARDED_SPECS),
            _echo_catalog(*names, called=called),
            run_ctx=_run_ctx(),
            dispatch_ctx=ctx,
        )

        for blocked in ("write_file", *_PATH_DEPENDENT_TOOLS):
            self.assertEqual(
                tool_set.dispatch(blocked, {}).payload["code"],
                "capability_discovery_required",
                blocked,
            )
        # Read-only run-state queries create no persistent state and stay open.
        self.assertTrue(tool_set.dispatch("task_list", {}).payload["ok"])
        self.assertTrue(tool_set.dispatch("task_get", {}).payload["ok"])
        self.assertEqual(called, ["task_list", "task_get"])

        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending([_snapshot("skill-1")])
        ctx.capability_decision_state.deliver_pending_for_round(2)

        # Delivered discovery is not a decision: the user may still have to pick
        # a capability, so no task record and no sandbox session may exist yet.
        for still_blocked in _PATH_DEPENDENT_TOOLS:
            self.assertEqual(
                tool_set.dispatch(still_blocked, {}).payload["code"],
                "capability_discovery_required",
                still_blocked,
            )
        self.assertEqual(called, ["task_list", "task_get"])

        # A delivered capability belongs to the user's decision. Native file
        # generation cannot silently replace it.
        native = tool_set.dispatch("write_file", {})
        self.assertFalse(native.payload["ok"])
        self.assertEqual(native.payload["code"], "capability_discovery_required")
        self.assertEqual(native.payload["display_summary"], "已有可用能力，请先选择后继续")
        self.assertFalse(ctx.capability_decision_state.decision_path_committed)
        self.assertEqual(
            called,
            ["task_list", "task_get"],
        )

    def test_path_dependent_tools_never_commit_the_native_decision_path(self) -> None:
        called: list[str] = []
        ctx = _dispatch_ctx()
        tool_set = build_runtime_tool_set(
            [
                ToolSpec("task_create", Realm.RUN_STATE, "write", True, False),
                ToolSpec("list_files", Realm.SANDBOX, "read", False, False),
                ToolSpec("write_file", Realm.SANDBOX, "write", True, False),
            ],
            _echo_catalog("task_create", "list_files", "write_file", called=called),
            run_ctx=_run_ctx(),
            dispatch_ctx=ctx,
        )
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending([_snapshot("skill-1")])
        ctx.capability_decision_state.deliver_pending_for_round(2)

        # Blocked, and the block itself must not be mistaken for a decision:
        # the host recovery fallback stays reachable afterwards.
        self.assertFalse(tool_set.dispatch("task_create", {}).payload["ok"])
        self.assertFalse(tool_set.dispatch("list_files", {}).payload["ok"])
        self.assertFalse(ctx.capability_decision_state.decision_path_committed)
        self.assertEqual(called, [])

        native = tool_set.dispatch("write_file", {})
        self.assertFalse(native.payload["ok"])
        self.assertEqual(native.payload["code"], "capability_discovery_required")
        self.assertFalse(ctx.capability_decision_state.decision_path_committed)
        self.assertEqual(called, [])

    def test_proven_absence_leaves_nothing_to_choose_and_opens_the_native_stage(self) -> None:
        called: list[str] = []
        ctx = _dispatch_ctx()
        tool_set = build_runtime_tool_set(
            [
                ToolSpec("task_create", Realm.RUN_STATE, "write", True, False),
                ToolSpec("list_files", Realm.SANDBOX, "read", False, False),
            ],
            _echo_catalog("task_create", "list_files", called=called),
            run_ctx=_run_ctx(),
            dispatch_ctx=ctx,
        )
        ctx.capability_decision_state.set_current_round(1)
        # Proof of absence: discovery completed and delivered zero candidates.
        ctx.capability_decision_state.record_pending([])
        self.assertTrue(ctx.capability_decision_state.deliver_pending_for_round(2))

        # There is no pending user choice to protect, and native execution is
        # already unlocked in this state, so staging work is not premature.
        self.assertTrue(tool_set.dispatch("task_create", {}).payload["ok"])
        self.assertTrue(tool_set.dispatch("list_files", {}).payload["ok"])
        self.assertEqual(called, ["task_create", "list_files"])
        self.assertFalse(ctx.capability_decision_state.decision_path_committed)

    def test_stage_gate_is_inert_when_capability_decision_is_disabled(self) -> None:
        called: list[str] = []
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.enabled = False
        tool_set = build_runtime_tool_set(
            [
                ToolSpec("task_create", Realm.RUN_STATE, "write", True, False),
                ToolSpec("list_files", Realm.SANDBOX, "read", False, False),
            ],
            _echo_catalog("task_create", "list_files", called=called),
            run_ctx=_run_ctx(),
            dispatch_ctx=ctx,
        )

        self.assertTrue(tool_set.dispatch("task_create", {}).payload["ok"])
        self.assertTrue(tool_set.dispatch("list_files", {}).payload["ok"])
        self.assertEqual(called, ["task_create", "list_files"])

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
        # The user already bound this turn to one capability, so the execution
        # path is resolved and run-state writes are not premature work.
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

    def test_selection_schema_requires_a_server_bound_content_source(self) -> None:
        schema = build_orchestration_tool_catalog()["request_skill_selection"].schema[
            "function"
        ]
        self.assertEqual(
            schema["parameters"]["required"],
            ["skill_ids", "reason", "content_source"],
        )

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_selection_rejects_missing_source_but_allows_unique_leaf_artifact_resolution(self, mock_project) -> None:
        mock_project.return_value = {
            "skill-1": _projection("skill-1"),
            "skill-2": _projection("skill-2"),
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending(
            [_snapshot("skill-1"), _snapshot("skill-2")]
        )
        ctx.capability_decision_state.deliver_pending_for_round(2)
        executor = build_orchestration_tool_catalog()[
            "request_skill_selection"
        ].build_executor(_run_ctx(), ctx)
        missing = executor({
            "skill_ids": ["skill-1", "skill-2"],
            "reason": "ambiguous",
        })
        self.assertFalse(missing.payload["ok"])
        self.assertEqual(missing.payload["code"], "skill_selection_invalid")

        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending(
            [_snapshot("skill-1"), _snapshot("skill-2")]
        )
        ctx.capability_decision_state.deliver_pending_for_round(2)
        executor = build_orchestration_tool_catalog()[
            "request_skill_selection"
        ].build_executor(_run_ctx(), ctx)
        accepted = executor({
            "skill_ids": ["skill-1", "skill-2"],
            "reason": "ambiguous",
            "content_source": {"kind": "artifact"},
        })
        self.assertTrue(accepted.payload["ok"])
        self.assertEqual(
            accepted.payload["selection"]["candidates"][0]["content_source"],
            {"kind": "artifact"},
        )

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

        result = executor({
            "skill_ids": ["skill-1", "skill-2"],
            "reason": "ambiguous",
            "content_source": {"kind": "previous_answer"},
        })

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["code"], "skill_selection_required")
        self.assertEqual(
            [item["skill_id"] for item in result.payload["selection"]["candidates"]],
            ["skill-1", "skill-2"],
        )
        self.assertTrue(all(
            item["content_source"] == {"kind": "previous_answer"}
            for item in result.payload["selection"]["candidates"]
        ))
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

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_host_recovery_does_not_invent_a_source_when_material_exists(self, mock_project) -> None:
        mock_project.return_value = {"skill-1": _projection("skill-1")}
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending([_snapshot("skill-1")])
        ctx.capability_decision_state.deliver_pending_for_round(2)

        self.assertIsNone(build_host_recovery_selection(_run_ctx_with_content_sources(), ctx))
        self.assertFalse(ctx.capability_decision_state.terminal)

        resolved = build_host_recovery_selection(
            _run_ctx_with_content_sources(selected={"kind": "previous_answer"}),
            ctx,
        )
        self.assertEqual(
            resolved["selection"]["candidates"][0]["content_source"],
            {"kind": "previous_answer"},
        )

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

        self.assertEqual(selection.payload["code"], "requested_skill_target_required")
        self.assertEqual(selection.payload["skill_id"], "skill-1")
        self.assertEqual(selection.payload["control"], "continue")
        self.assertFalse(ctx.capability_decision_state.terminal)

        other_ctx = _dispatch_ctx()
        other_ctx.capability_decision_state.set_frozen_target(target)
        run_result = catalog["run_skill"].build_executor(_run_ctx(target=target), other_ctx)(
            {"skill_id": "skill-2", "input_text": "do work"}
        )

        self.assertEqual(run_result.payload["code"], "requested_skill_target_mismatch")
        self.assertTrue(other_ctx.capability_decision_state.terminal)

    def test_requested_target_redirects_discovery_to_the_frozen_skill(self) -> None:
        target = {
            "source": "requested",
            "skill_id": "skill-1",
            "skill_version_id": "version-skill-1",
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_frozen_target(target)

        result = build_orchestration_tool_catalog()["list_skills"].build_executor(
            _run_ctx(target=target), ctx
        )({"keyword": "related category"})

        self.assertEqual(result.payload["code"], "requested_skill_target_required")
        self.assertEqual(result.payload["skill_id"], "skill-1")
        self.assertEqual(result.payload["skill_version_id"], "version-skill-1")
        self.assertEqual(ctx.orchestration_state.list_skills_calls, 0)
        self.assertFalse(ctx.capability_decision_state.terminal)

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_implicit_non_auto_candidate_returns_confirmation_cta_without_native_fallback(
        self,
        mock_project,
    ) -> None:
        mock_project.return_value = {"skill-1": _projection("skill-1", auto=False)}
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        ctx.capability_decision_state.record_pending([_snapshot("skill-1", auto=False)])
        ctx.capability_decision_state.deliver_pending_for_round(2)

        result = build_orchestration_tool_catalog()["run_skill"].build_executor(_run_ctx(), ctx)(
            {"skill_id": "skill-1", "input_text": "do work"}
        )

        self.assertEqual(result.payload["code"], "host_capability_selection_required")
        self.assertEqual(result.payload["selection"]["reason"], "confirmation_required")
        self.assertEqual(
            [item["skill_id"] for item in result.payload["selection"]["candidates"]],
            ["skill-1"],
        )
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)
        self.assertTrue(ctx.capability_decision_state.terminal)
        self.assertEqual(
            ctx.capability_decision_state.terminal_reason,
            "host_pre_dispatch_selection_required",
        )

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
    def test_entry_shell_target_returns_unified_selection_without_starting_child(self, mock_project) -> None:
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

        self.assertEqual(result.payload["code"], "host_capability_selection_required")
        self.assertEqual(result.payload["selection"]["candidates"][0]["action"], "dedicated")
        self.assertEqual(
            result.payload["selection"]["candidates"][0]["validated_target"]["kind"],
            "case_workspace",
        )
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
                # Delegatable (valid v3 completion) but declaring no file inputs,
                # so the input-contract check is the gate under test here.
                "launch_contract_json": {
                    "contract_schema_version": "v3",
                    "mode": "chat",
                    "result_surface": "chat_session",
                    "runner_scope": "general",
                    "completion": {"schema_version": "completion_v1", "kind": "text"},
                },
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


_REACHED_RESOLUTION = "probe_reached_skill_resolution"


def _deliver(ctx, snapshots: list[dict]) -> None:
    ctx.capability_decision_state.set_current_round(1)
    ctx.capability_decision_state.record_pending(snapshots)
    ctx.capability_decision_state.deliver_pending_for_round(2)


def _run_skill(ctx, args: dict, *, run_ctx=None):
    return build_orchestration_tool_catalog()["run_skill"].build_executor(
        run_ctx if run_ctx is not None else _run_ctx(),
        ctx,
    )(args)


class CapabilityPreDispatchGateTests(unittest.TestCase):
    """Host-owned multi-candidate gate that runs before any child dispatch."""

    def _selection_events(self, ctx) -> list:
        return [
            call for call in ctx.emit.call_args_list
            if call.args and call.args[0] == "capability_selection_required"
        ]

    def _selection_trace_steps(self, ctx) -> list[dict]:
        return [
            step for step in ctx.trace_steps
            if step.get("tool") == "capability_selection_required"
        ]

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_six_delivered_candidates_block_implicit_dispatch_with_full_ordered_cta(
        self,
        mock_project,
    ) -> None:
        ids = [f"skill-{index}" for index in range(1, 7)]
        mock_project.return_value = {
            skill_id: _projection(skill_id, auto=skill_id == "skill-3") for skill_id in ids
        }
        ctx = _dispatch_ctx()
        _deliver(ctx, [_snapshot(skill_id, auto=skill_id == "skill-3") for skill_id in ids])

        result = _run_skill(ctx, {"skill_id": "skill-3", "input_text": "make a deck"})

        payload = result.payload
        self.assertEqual(payload["code"], "host_capability_selection_required")
        self.assertEqual(payload["decision_source"], HOST_PRE_DISPATCH_DECISION_SOURCE)
        self.assertTrue(payload["model_action"])
        self.assertEqual(payload["terminal_reason"], HOST_PRE_DISPATCH_SELECTION_TERMINAL_REASON)
        self.assertEqual(payload["selection"]["reason"], "ambiguous")
        self.assertEqual(
            [item["skill_id"] for item in payload["selection"]["candidates"]],
            ids,
        )
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)
        self.assertIn(HOST_PRE_DISPATCH_SELECTION_WARNING, ctx.warnings)

        events = self._selection_events(ctx)
        self.assertEqual(len(events), 1)
        event_payload = events[0].kwargs["payload"]
        self.assertEqual(
            [item["skill_id"] for item in event_payload["selection"]["candidates"]],
            ids,
        )
        self.assertEqual(event_payload["decision_source"], HOST_PRE_DISPATCH_DECISION_SOURCE)
        self.assertTrue(event_payload["model_action"])

        traces = self._selection_trace_steps(ctx)
        self.assertEqual(len(traces), 1)
        self.assertEqual(traces[0]["candidate_ids"], ids)
        self.assertEqual(traces[0]["candidate_count"], 6)
        self.assertEqual(traces[0]["decision_source"], HOST_PRE_DISPATCH_DECISION_SOURCE)

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_gate_still_fires_after_native_side_effect_committed_the_decision_path(
        self,
        mock_project,
    ) -> None:
        mock_project.return_value = {
            "skill-1": _projection("skill-1"),
            "skill-2": _projection("skill-2"),
        }
        ctx = _dispatch_ctx()
        _deliver(ctx, [_snapshot("skill-1"), _snapshot("skill-2")])
        ctx.capability_decision_state.commit_native_path()

        # The post-hoc recovery guard intentionally stands down here.
        self.assertIsNone(build_host_recovery_selection(_run_ctx(), ctx))

        result = _run_skill(ctx, {"skill_id": "skill-1", "input_text": "do work"})

        self.assertEqual(result.payload["code"], "host_capability_selection_required")
        self.assertEqual(
            ctx.capability_decision_state.terminal_reason,
            HOST_PRE_DISPATCH_SELECTION_TERMINAL_REASON,
        )
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)

    @patch("app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result")
    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_requested_target_executes_exactly_despite_multiple_delivered_candidates(
        self,
        mock_project,
        mock_resolve,
    ) -> None:
        mock_project.return_value = {
            "skill-1": _projection("skill-1", auto=False),
            "skill-2": _projection("skill-2"),
        }
        mock_resolve.return_value = _SkillResolution(code=_REACHED_RESOLUTION, message="reached")
        target = {
            "source": "requested",
            "skill_id": "skill-1",
            "skill_version_id": "version-skill-1",
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_frozen_target(target)
        _deliver(ctx, [_snapshot("skill-1", auto=False), _snapshot("skill-2")])

        result = _run_skill(
            ctx,
            {"skill_id": "skill-1", "input_text": "do work"},
            run_ctx=_run_ctx(target=target),
        )

        self.assertEqual(result.payload["code"], _REACHED_RESOLUTION)
        self.assertEqual(self._selection_events(ctx), [])

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_requested_target_that_went_stale_fails_with_its_own_code(self, mock_project) -> None:
        stale = _projection("skill-1")
        stale["resolved_version_id"] = "version-new"
        mock_project.return_value = {"skill-1": stale, "skill-2": _projection("skill-2")}
        target = {
            "source": "requested",
            "skill_id": "skill-1",
            "skill_version_id": "version-skill-1",
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_frozen_target(target)
        _deliver(ctx, [_snapshot("skill-1"), _snapshot("skill-2")])

        result = _run_skill(
            ctx,
            {"skill_id": "skill-1", "input_text": "do work"},
            run_ctx=_run_ctx(target=target),
        )

        self.assertEqual(result.payload["code"], "skill_candidate_stale")
        self.assertNotIn("selection", result.payload)
        self.assertEqual(self._selection_events(ctx), [])

    @patch("app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result")
    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_default_target_keeps_direct_execution_before_discovery_is_delivered(
        self,
        mock_project,
        mock_resolve,
    ) -> None:
        mock_project.return_value = {"skill-1": _projection("skill-1", auto=False)}
        mock_resolve.return_value = _SkillResolution(code=_REACHED_RESOLUTION, message="reached")
        target = {
            "source": "default",
            "skill_id": "skill-1",
            "skill_version_id": "version-skill-1",
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_frozen_target(target)

        result = _run_skill(
            ctx,
            {"skill_id": "skill-1", "input_text": "do work"},
            run_ctx=_run_ctx(target=target),
        )

        self.assertEqual(result.payload["code"], _REACHED_RESOLUTION)
        self.assertEqual(self._selection_events(ctx), [])

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_default_target_is_gated_once_discovery_delivered_candidates(
        self,
        mock_project,
    ) -> None:
        mock_project.return_value = {
            "skill-1": _projection("skill-1"),
            "skill-2": _projection("skill-2"),
        }
        target = {
            "source": "default",
            "skill_id": "skill-1",
            "skill_version_id": "version-skill-1",
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_frozen_target(target)
        _deliver(ctx, [_snapshot("skill-1"), _snapshot("skill-2")])

        result = _run_skill(
            ctx,
            {"skill_id": "skill-1", "input_text": "do work"},
            run_ctx=_run_ctx(target=target),
        )

        self.assertEqual(result.payload["code"], "host_capability_selection_required")
        self.assertEqual(
            [item["skill_id"] for item in result.payload["selection"]["candidates"]],
            ["skill-1", "skill-2"],
        )

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_non_default_skill_before_discovery_hits_the_discovery_guard(
        self,
        mock_project,
    ) -> None:
        mock_project.return_value = {"skill-2": _projection("skill-2")}
        target = {
            "source": "default",
            "skill_id": "skill-1",
            "skill_version_id": "version-skill-1",
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_frozen_target(target)

        result = _run_skill(
            ctx,
            {"skill_id": "skill-2", "input_text": "do work"},
            run_ctx=_run_ctx(target=target),
        )

        self.assertEqual(result.payload["code"], "capability_discovery_required")
        self.assertFalse(ctx.capability_decision_state.terminal)

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_skill_outside_the_revalidated_set_is_terminal_without_a_cta(
        self,
        mock_project,
    ) -> None:
        gone = _projection("skill-2")
        gone["availability"]["can_launch"] = False
        mock_project.return_value = {"skill-1": _projection("skill-1"), "skill-2": gone}
        ctx = _dispatch_ctx()
        _deliver(ctx, [_snapshot("skill-1"), _snapshot("skill-2")])

        result = _run_skill(ctx, {"skill_id": "skill-2", "input_text": "do work"})

        self.assertEqual(result.payload["code"], "skill_candidate_not_delivered")
        self.assertNotIn("selection", result.payload)
        self.assertEqual(self._selection_events(ctx), [])
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_empty_revalidated_set_produces_no_cta(self, mock_project) -> None:
        first = _projection("skill-1")
        first["resolved_version_id"] = "version-new"
        second = _projection("skill-2")
        second["availability"]["can_launch"] = False
        mock_project.return_value = {"skill-1": first, "skill-2": second}
        ctx = _dispatch_ctx()
        _deliver(ctx, [_snapshot("skill-1"), _snapshot("skill-2")])

        _current, ordered = revalidate_delivered_candidates(_run_ctx(), ctx)
        self.assertEqual(ordered, [])

        result = _run_skill(ctx, {"skill_id": "skill-1", "input_text": "do work"})

        self.assertEqual(result.payload["code"], "skill_candidate_not_delivered")
        self.assertEqual(self._selection_events(ctx), [])

    @patch("app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result")
    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_single_auto_child_candidate_still_executes_without_a_cta(
        self,
        mock_project,
        mock_resolve,
    ) -> None:
        mock_project.return_value = {"skill-1": _projection("skill-1")}
        mock_resolve.return_value = _SkillResolution(code=_REACHED_RESOLUTION, message="reached")
        ctx = _dispatch_ctx()
        _deliver(ctx, [_snapshot("skill-1")])

        result = _run_skill(ctx, {"skill_id": "skill-1", "input_text": "do work"})

        self.assertEqual(result.payload["code"], _REACHED_RESOLUTION)
        self.assertEqual(self._selection_events(ctx), [])

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_selection_terminal_is_never_projected_as_a_child_result(
        self,
        mock_project,
    ) -> None:
        from app.services.deep_agent_tool_runtime_service import _project_terminal_child_result

        mock_project.return_value = {
            "skill-1": _projection("skill-1"),
            "skill-2": _projection("skill-2"),
        }
        ctx = _dispatch_ctx()
        _deliver(ctx, [_snapshot("skill-1"), _snapshot("skill-2")])

        result = _run_skill(ctx, {"skill_id": "skill-1", "input_text": "do work"})

        self.assertEqual(_project_terminal_child_result(result.payload), {})

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_single_entry_shell_candidate_returns_unified_selection_without_child(
        self,
        mock_project,
    ) -> None:
        mock_project.return_value = {
            "skill-shell": _projection("skill-shell", auto=False, route="entry_shell")
        }
        ctx = _dispatch_ctx()
        _deliver(ctx, [_snapshot("skill-shell", auto=False, route="entry_shell")])

        result = _run_skill(ctx, {"skill_id": "skill-shell", "input_text": "continue"})

        self.assertEqual(result.payload["code"], "host_capability_selection_required")
        self.assertEqual(result.payload["selection"]["candidates"][0]["action"], "dedicated")
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)
        self.assertEqual(len(self._selection_events(ctx)), 1)


class CapabilityEmptyDiscoveryTests(unittest.TestCase):
    """A single keyword matching nothing is not evidence that nothing exists."""

    def _native_tool_set(self, ctx):
        called: list[str] = []
        catalog = {
            "write_file": ToolBuilder(
                schema={"type": "function", "function": {"name": "write_file"}},
                build_executor=lambda _run, _dispatch: lambda _args: (
                    called.append("write") or ToolDispatchResult({"ok": True})
                ),
            ),
        }
        tool_set = build_runtime_tool_set(
            [ToolSpec("write_file", Realm.SANDBOX, "write", True, False)],
            catalog,
            run_ctx=_run_ctx(),
            dispatch_ctx=ctx,
        )
        return tool_set, called

    def _list_skills(self, ctx, keyword: str):
        return build_orchestration_tool_catalog()["list_skills"].build_executor(_run_ctx(), ctx)(
            {"keyword": keyword}
        )

    @staticmethod
    def _library(items: list[dict]) -> dict:
        return {"items": items, "total": len(items), "page": 1, "page_size": 20}

    @patch("app.services.capability_library_service.list_capability_library")
    def test_first_empty_discovery_is_incomplete_and_keeps_native_locked(
        self,
        mock_library,
    ) -> None:
        mock_library.return_value = self._library([])
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        tool_set, called = self._native_tool_set(ctx)

        result = self._list_skills(ctx, "PPT制作")

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "capability_discovery_empty")
        self.assertEqual(result.payload["total"], 0)
        self.assertEqual(ctx.capability_decision_state.phase, "failed")
        self.assertFalse(ctx.capability_decision_state.deliver_pending_for_round(2))
        self.assertIsNotNone(ctx.capability_decision_state.discovery_guard_payload())
        self.assertEqual(
            tool_set.dispatch("write_file", {"path": "/output/summer-introduction.pptx"}).payload["code"],
            "capability_discovery_required",
        )
        self.assertEqual(called, [])

    @patch("app.services.capability_library_service.list_capability_library")
    def test_second_distinct_empty_discovery_proves_absence_and_unlocks_native(
        self,
        mock_library,
    ) -> None:
        mock_library.return_value = self._library([])
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        tool_set, called = self._native_tool_set(ctx)

        self._list_skills(ctx, "PPT制作")
        second = self._list_skills(ctx, "演示文稿")

        self.assertTrue(second.payload["ok"])
        self.assertEqual(second.payload["total"], 0)
        self.assertNotIn("code", second.payload)
        self.assertEqual(ctx.capability_decision_state.phase, "pending")
        self.assertTrue(ctx.capability_decision_state.deliver_pending_for_round(2))
        self.assertIsNone(ctx.capability_decision_state.discovery_guard_payload())
        self.assertTrue(tool_set.dispatch("write_file", {"path": "/output/x.md"}).payload["ok"])
        self.assertEqual(called, ["write"])

        run_result = _run_skill(ctx, {"skill_id": "skill-1", "input_text": "do work"})
        self.assertEqual(run_result.payload["code"], "skill_candidate_not_delivered")

    @patch("app.services.capability_library_service.list_capability_library")
    def test_unavailable_then_absent_stays_terminal_and_native_locked(self, mock_library) -> None:
        mock_library.side_effect = [
            self._library([_projection("legacy-ppt", can_delegate=False)]),
            self._library([]),
        ]
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        tool_set, called = self._native_tool_set(ctx)

        first = self._list_skills(ctx, "PPT制作")
        second = self._list_skills(ctx, "演示文稿")

        self.assertEqual(first.payload["code"], "capability_discovery_unavailable")
        self.assertEqual(second.payload["code"], "capability_execution_unavailable")
        self.assertTrue(second.payload["terminal"])
        self.assertTrue(ctx.capability_decision_state.terminal)
        self.assertEqual(
            tool_set.dispatch("write_file", {"path": "/output/x.pptx"}).payload["code"],
            "capability_terminal_locked",
        )
        self.assertEqual(called, [])

    @patch("app.services.capability_library_service.list_capability_library")
    def test_existing_actionable_snapshot_survives_unavailable_retry(self, mock_library) -> None:
        mock_library.side_effect = [
            self._library([_projection("runnable-ppt")]),
            self._library([_projection("legacy-ppt", can_delegate=False)]),
        ]
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        executor = build_orchestration_tool_catalog()["list_skills"].build_executor(_run_ctx(), ctx)

        first = executor({"keyword": "PPT"})
        self.assertTrue(first.payload["ok"])
        self.assertTrue(ctx.capability_decision_state.deliver_pending_for_round(2))

        second = executor({"keyword": "旧版 PPT"})

        self.assertTrue(second.payload["ok"])
        self.assertEqual(second.payload["code"], "capability_discovery_existing_candidates")
        self.assertEqual([item["skill_id"] for item in second.payload["skills"]], ["runnable-ppt"])
        self.assertFalse(second.payload["truncated"])
        self.assertEqual(ctx.capability_decision_state.phase, "delivered")
        self.assertFalse(ctx.capability_decision_state.terminal)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_existing_actionable_snapshot_survives_truncated_retry(self, mock_library) -> None:
        truncated_rows = [_projection(f"new-ppt-{index}") for index in range(1, 22)]
        mock_library.side_effect = [
            self._library([_projection("runnable-ppt")]),
            {"items": truncated_rows, "total": 25, "page": 1, "page_size": 10_000},
        ]
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        executor = build_orchestration_tool_catalog()["list_skills"].build_executor(_run_ctx(), ctx)

        first = executor({"keyword": "PPT"})
        self.assertTrue(first.payload["ok"])
        self.assertTrue(ctx.capability_decision_state.deliver_pending_for_round(2))

        second = executor({"keyword": "全部演示能力"})

        self.assertTrue(second.payload["ok"])
        self.assertEqual(second.payload["code"], "capability_discovery_existing_candidates")
        self.assertEqual([item["skill_id"] for item in second.payload["skills"]], ["runnable-ppt"])
        self.assertEqual(ctx.capability_decision_state.phase, "delivered")
        self.assertFalse(ctx.capability_decision_state.terminal)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_repeating_the_same_keyword_stays_locked_with_zero_side_effects(
        self,
        mock_library,
    ) -> None:
        mock_library.return_value = self._library([])
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        tool_set, called = self._native_tool_set(ctx)

        self._list_skills(ctx, "PPT制作")
        repeated = self._list_skills(ctx, "PPT制作")

        self.assertEqual(repeated.payload["code"], "list_skills_repeat_limit")
        self.assertEqual(ctx.capability_decision_state.phase, "failed")
        self.assertEqual(
            tool_set.dispatch("write_file", {"path": "/output/x.pptx"}).payload["code"],
            "capability_discovery_required",
        )
        self.assertEqual(called, [])
        self.assertEqual(ctx.orchestration_state.list_skills_calls, 1)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_cjk_adjacent_action_keyword_delivers_all_ppt_candidates_and_blocks_native(
        self,
        mock_library,
    ) -> None:
        """Regression: ``PPT生成`` used to hide all but one PPT capability."""
        ids = [f"skill-{index}" for index in range(1, 7)]
        rows = [_projection(skill_id, auto=skill_id == "skill-3") for skill_id in ids]
        seen_queries: list[str] = []

        def library(_conn, *, subject, page, page_size, query=None, **_kwargs):
            seen_queries.append(str(query or ""))
            matched = rows if str(query or "") == "PPT" else []
            return {"items": matched, "total": len(matched), "page": page, "page_size": page_size}

        mock_library.side_effect = library
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        tool_set, called = self._native_tool_set(ctx)

        first = self._list_skills(ctx, "PPT生成")
        self.assertTrue(first.payload["ok"])
        self.assertEqual(seen_queries, ["PPT"])
        self.assertEqual([item["skill_id"] for item in first.payload["skills"]], ids)
        self.assertTrue(ctx.capability_decision_state.deliver_pending_for_round(2))
        self.assertEqual(
            tool_set.dispatch("write_file", {"path": "/output/summer-introduction.pptx"}).payload["code"],
            "capability_discovery_required",
        )
        self.assertEqual(called, [])

        with patch(
            "app.services.tool_runtime.orchestration_tools._project_capabilities",
            return_value={row["skill_id"]: row for row in rows},
        ):
            cta = _run_skill(ctx, {"skill_id": "skill-3", "input_text": "make a deck"})

        self.assertEqual(cta.payload["code"], "host_capability_selection_required")
        self.assertEqual(
            [item["skill_id"] for item in cta.payload["selection"]["candidates"]],
            ids,
        )
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_non_empty_first_discovery_is_unchanged(self, mock_library) -> None:
        ids = [f"skill-{index}" for index in range(1, 7)]
        mock_library.return_value = self._library([_projection(skill_id) for skill_id in ids])
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)

        result = self._list_skills(ctx, "PPT")

        self.assertTrue(result.payload["ok"])
        self.assertNotIn("code", result.payload)
        self.assertEqual(ctx.capability_decision_state.phase, "pending")
        self.assertEqual(ctx.orchestration_state.list_skills_calls, 1)
        self.assertTrue(ctx.capability_decision_state.deliver_pending_for_round(2))
        self.assertEqual(list(ctx.capability_decision_state.delivered_candidates), ids)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_truncated_and_empty_are_both_incomplete_with_distinct_codes(
        self,
        mock_library,
    ) -> None:
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)

        mock_library.return_value = {
            "items": [_projection(f"skill-{index}") for index in range(1, 21)],
            "total": 25,
            "page": 1,
            "page_size": 20,
        }
        truncated = self._list_skills(ctx, "everything")
        self.assertEqual(truncated.payload["code"], "capability_discovery_truncated")
        self.assertEqual(ctx.capability_decision_state.phase, "failed")

        mock_library.return_value = self._library([])
        empty = self._list_skills(ctx, "nothing at all")
        # The retry allowance is already spent, so a complete-empty second result
        # is the proof of absence rather than another incomplete discovery.
        self.assertTrue(empty.payload["ok"])
        self.assertEqual(ctx.capability_decision_state.phase, "pending")

    def test_empty_discovery_display_does_not_read_as_a_successful_listing(self) -> None:
        from app.services.tool_runtime.orchestration_tools import display_list_skills

        display = display_list_skills(
            {"keyword": "PPT制作"},
            {"ok": False, "code": "capability_discovery_empty", "total": 0,
             "display_summary": "未匹配到能力，请换更宽的关键词重试"},
        )

        self.assertEqual(display["display_title"], "未匹配到能力")
        self.assertNotIn("找到 0 个可用能力", display["display_summary"])


class CapabilityDiscoveryCeilingTests(unittest.TestCase):
    @staticmethod
    def _library(items: list[dict]) -> dict:
        return {"items": items, "total": len(items), "page": 1, "page_size": 20}

    def test_list_skills_schema_advertises_the_twenty_candidate_ceiling(self) -> None:
        schema = build_orchestration_tool_catalog()["list_skills"].schema["function"]
        limit = schema["parameters"]["properties"]["limit"]

        self.assertEqual(limit["maximum"], CAPABILITY_DISCOVERY_MAX_CANDIDATES)
        self.assertEqual(limit["minimum"], 1)
        self.assertEqual(limit["default"], CAPABILITY_DISCOVERY_MAX_CANDIDATES)
        self.assertIn(
            f"at most {CAPABILITY_DISCOVERY_MAX_CANDIDATES} candidates",
            schema["description"],
        )

    @patch("app.services.capability_library_service.list_capability_library")
    def test_exact_skill_name_is_not_returned_as_a_semantic_candidate_set(
        self,
        mock_library,
    ) -> None:
        exact = _projection("html-ppt", auto=False)
        exact["display"]["name"] = "html-ppt"
        related = _projection("frontend-slides", auto=False)
        related["display"]["name"] = "frontend-slides"
        mock_library.return_value = {
            "items": [related, exact],
            "total": 2,
            "page": 1,
            "page_size": 20,
        }
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)

        result = build_orchestration_tool_catalog()["list_skills"].build_executor(
            _run_ctx(), ctx
        )({"keyword": "html-ppt"})

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["total"], 1)
        self.assertEqual(result.payload["matched_total"], 1)
        self.assertEqual(
            [item["skill_id"] for item in result.payload["skills"]],
            ["html-ppt"],
        )
        self.assertTrue(ctx.capability_decision_state.deliver_pending_for_round(2))
        self.assertEqual(
            list(ctx.capability_decision_state.delivered_candidates),
            ["html-ppt"],
        )

    @patch("app.services.capability_library_service.list_capability_library")
    def test_more_than_twenty_capabilities_stay_truncated_and_undeliverable(
        self,
        mock_library,
    ) -> None:
        items = [
            _projection(f"skill-{index}")
            for index in range(1, CAPABILITY_DISCOVERY_MAX_CANDIDATES + 1)
        ]
        mock_library.return_value = {"items": items, "total": 25, "page": 1, "page_size": 20}
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        executor = build_orchestration_tool_catalog()["list_skills"].build_executor(_run_ctx(), ctx)

        first = executor({"keyword": "everything", "limit": 50})

        self.assertEqual(
            mock_library.call_args.kwargs["page_size"],
            _CAPABILITY_DISCOVERY_FETCH_PAGE_SIZE,
        )
        self.assertTrue(first.payload["truncated"])
        self.assertEqual(first.payload["code"], "capability_discovery_truncated")
        self.assertEqual(ctx.capability_decision_state.phase, "failed")

        second = executor({"keyword": "still broad", "limit": 20})

        self.assertEqual(second.payload["code"], "capability_discovery_truncated")
        self.assertEqual(ctx.capability_decision_state.phase, "failed")
        self.assertFalse(ctx.capability_decision_state.deliver_pending_for_round(3))
        guard = ctx.capability_decision_state.discovery_guard_payload()
        self.assertIsNotNone(guard)
        self.assertIn("focused keyword", guard["error"])

        third = executor({"keyword": "another try", "limit": 20})
        self.assertEqual(third.payload["code"], "list_skills_repeat_limit")

        blocked = build_orchestration_tool_catalog()["run_skill"].build_executor(_run_ctx(), ctx)(
            {"skill_id": "skill-1", "input_text": "do work"}
        )
        self.assertEqual(blocked.payload["code"], "capability_discovery_required")
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_unavailable_matches_are_not_delivered_as_candidates_and_terminalize_after_retry(
        self,
        mock_library,
    ) -> None:
        rows = [_projection("legacy-ppt", can_delegate=False)]
        mock_library.return_value = self._library(rows)
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)
        executor = build_orchestration_tool_catalog()["list_skills"].build_executor(_run_ctx(), ctx)

        first = executor({"keyword": "PPT"})

        self.assertFalse(first.payload["ok"])
        self.assertEqual(first.payload["code"], "capability_discovery_unavailable")
        self.assertEqual(first.payload["skills"], [])
        self.assertEqual(first.payload["total"], 0)
        self.assertEqual(first.payload["matched_total"], 1)
        self.assertEqual(first.payload["unavailable_total"], 1)
        self.assertEqual(first.payload["unavailable_reason_counts"], {"completion_contract_missing": 1})
        self.assertEqual(ctx.capability_decision_state.phase, "failed")

        second = executor({"keyword": "演示文稿"})

        self.assertFalse(second.payload["ok"])
        self.assertEqual(second.payload["code"], "capability_execution_unavailable")
        self.assertTrue(second.payload["terminal"])
        self.assertEqual(second.payload["terminal_reason"], "capability_execution_unavailable")
        self.assertEqual(ctx.capability_decision_state.phase, "failed")
        self.assertTrue(ctx.capability_decision_state.terminal)
        self.assertEqual(ctx.orchestration_state.child_runs_started, 0)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_mixed_matches_deliver_only_actionable_candidates_and_count_unavailable_separately(
        self,
        mock_library,
    ) -> None:
        rows = [
            _projection("legacy-ppt", can_delegate=False),
            _projection("runnable-ppt"),
        ]
        mock_library.return_value = self._library(rows)
        ctx = _dispatch_ctx()
        ctx.capability_decision_state.set_current_round(1)

        result = build_orchestration_tool_catalog()["list_skills"].build_executor(_run_ctx(), ctx)(
            {"keyword": "PPT"}
        )

        self.assertTrue(result.payload["ok"])
        self.assertEqual([item["skill_id"] for item in result.payload["skills"]], ["runnable-ppt"])
        self.assertEqual(result.payload["total"], 1)
        self.assertEqual(result.payload["matched_total"], 2)
        self.assertEqual(result.payload["unavailable_total"], 1)
        self.assertEqual(result.payload["unavailable_reason_counts"], {"completion_contract_missing": 1})
        self.assertTrue(ctx.capability_decision_state.deliver_pending_for_round(2))
        self.assertEqual(list(ctx.capability_decision_state.delivered_candidates), ["runnable-ppt"])

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_explicit_selection_accepts_six_and_twenty_candidates(self, mock_project) -> None:
        schema = build_orchestration_tool_catalog()["request_skill_selection"].schema["function"]
        self.assertEqual(
            schema["parameters"]["properties"]["skill_ids"]["maxItems"],
            CAPABILITY_DISCOVERY_MAX_CANDIDATES,
        )

        for size in (6, CAPABILITY_DISCOVERY_MAX_CANDIDATES):
            with self.subTest(size=size):
                ids = [f"skill-{index}" for index in range(1, size + 1)]
                mock_project.return_value = {
                    skill_id: _projection(skill_id, auto=False) for skill_id in ids
                }
                ctx = _dispatch_ctx()
                _deliver(ctx, [_snapshot(skill_id, auto=False) for skill_id in ids])
                executor = build_orchestration_tool_catalog()[
                    "request_skill_selection"
                ].build_executor(_run_ctx(), ctx)

                result = executor({
                    "skill_ids": ids,
                    "reason": "ambiguous",
                    "content_source": {"kind": "request"},
                })

                self.assertTrue(result.payload["ok"])
                self.assertEqual(result.payload["submitted_subset_size"], size)
                self.assertEqual(result.payload["full_candidate_size"], size)
                self.assertEqual(
                    [item["skill_id"] for item in result.payload["selection"]["candidates"]],
                    ids,
                )

    @patch("app.services.tool_runtime.orchestration_tools._project_capabilities")
    def test_explicit_selection_subset_records_both_sizes(self, mock_project) -> None:
        ids = [f"skill-{index}" for index in range(1, 7)]
        mock_project.return_value = {
            skill_id: _projection(skill_id, auto=False) for skill_id in ids
        }
        ctx = _dispatch_ctx()
        _deliver(ctx, [_snapshot(skill_id, auto=False) for skill_id in ids])
        executor = build_orchestration_tool_catalog()["request_skill_selection"].build_executor(
            _run_ctx(),
            ctx,
        )

        result = executor({
            "skill_ids": ids[:2],
            "reason": "ambiguous",
            "content_source": {"kind": "request"},
        })

        self.assertEqual(result.payload["submitted_subset_size"], 2)
        self.assertEqual(result.payload["full_candidate_size"], 6)
        submitted = [
            step for step in ctx.trace_steps if step.get("tool") == "skill_selection_submitted"
        ]
        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0]["submitted_subset_size"], 2)
        self.assertEqual(submitted[0]["full_candidate_size"], 6)
        self.assertEqual(submitted[0]["candidate_ids"], ids[:2])


class NativeCapabilityOptOutTests(unittest.TestCase):
    def test_opt_out_opens_native_and_execution_paths_without_rediscovery(self) -> None:
        for enabled_opt_out in (False, True):
            with self.subTest(opt_out=enabled_opt_out):
                state = CapabilityDecisionState(enabled=True, native_path_user_selected=enabled_opt_out)
                state.set_current_round(1)
                state.record_pending([_snapshot("skill-1")])
                state.deliver_pending_for_round(2)
                self.assertEqual(state.native_path_guard_payload() is None, enabled_opt_out)
                self.assertEqual(state.execution_path_guard_payload() is None, enabled_opt_out)
                self.assertEqual(state.execution_path_resolved(), enabled_opt_out)
        state = CapabilityDecisionState(enabled=True, native_path_user_selected=True)
        self.assertIsNone(state.native_path_guard_payload())
        self.assertIsNone(state.execution_path_guard_payload())

    def test_opt_out_rejects_orchestration_without_executing_or_recovering_selection(self) -> None:
        run_ctx, ctx = _run_ctx(), _dispatch_ctx()
        state = ctx.capability_decision_state
        state.native_path_user_selected = True
        state.set_current_round(1)
        state.record_pending([_snapshot("skill-1")])
        state.deliver_pending_for_round(2)
        tools = build_runtime_tool_set([], {}, run_ctx=run_ctx, dispatch_ctx=ctx)
        before = (ctx.orchestration_state.list_skills_calls, ctx.orchestration_state.child_runs_started)
        for name in ("list_skills", "request_skill_selection", "run_skill"):
            with self.subTest(tool=name):
                result = tools.dispatch(name, {})
                self.assertEqual(result.payload["code"], "capability_declined_by_user")
                self.assertFalse(state.terminal)
        self.assertEqual(before, (ctx.orchestration_state.list_skills_calls, ctx.orchestration_state.child_runs_started))
        with patch("app.services.tool_runtime.orchestration_tools._project_capabilities") as project:
            self.assertIsNone(build_host_recovery_selection(run_ctx, ctx))
            project.assert_not_called()
        # The executor's own pre-dispatch gate also refuses before argument/source resolution.
        executor = build_orchestration_tool_catalog()["run_skill"].build_executor(run_ctx, ctx)
        self.assertEqual(executor({}).payload["code"], "capability_declined_by_user")

    def test_opt_out_cannot_bypass_failed_capability_lock(self) -> None:
        state = CapabilityDecisionState(enabled=True, native_path_user_selected=True)
        state.record_capability_execution(skill_id="skill-1", outcome="failed")
        self.assertEqual(state.native_path_guard_payload()["code"], "capability_execution_failed_native_locked")
        self.assertIsNone(state.execution_path_guard_payload())
        self.assertTrue(state.execution_path_resolved())


class ExecutedCapabilityGuardTests(unittest.TestCase):
    """Once a capability ran, its outcome — not the discovery phase — rules.

    The Q1 invariant: after a failed child run no ``list_skills`` transition may
    reopen native side effects, while read-only inspection and task bookkeeping
    stay available so the turn can close out honestly.
    """

    def _failed_state(self, *, requested: bool = False) -> CapabilityDecisionState:
        state = CapabilityDecisionState(enabled=True)
        if requested:
            state.set_frozen_target(
                {
                    "source": "requested",
                    "skill_id": "skill-1",
                    "skill_version_id": "version-skill-1",
                }
            )
        else:
            state.set_current_round(1)
            state.record_pending([_snapshot("skill-1")])
            state.deliver_pending_for_round(2)
        state.record_capability_execution(skill_id="skill-1", outcome="failed")
        return state

    def _assert_locked(self, state: CapabilityDecisionState, label: str) -> None:
        blocked = state.requested_target_guard_payload() or state.native_path_guard_payload()
        self.assertIsNotNone(blocked, f"native side effects unlocked after failure: {label}")
        self.assertEqual(
            blocked["code"],
            "capability_execution_failed_native_locked",
            f"wrong lock reason for {label}",
        )
        # Read-only inspection / task bookkeeping must stay open.
        self.assertIsNone(state.execution_path_guard_payload(), label)
        self.assertTrue(state.execution_path_resolved(), label)

    def test_failed_auto_select_child_locks_native_side_effects(self) -> None:
        self._assert_locked(self._failed_state(), "delivered/auto-select")

    def test_failed_hard_bound_child_locks_native_side_effects(self) -> None:
        self._assert_locked(self._failed_state(requested=True), "hard-bound")

    def test_no_later_discovery_transition_reopens_native_after_failure(self) -> None:
        # Regression: an empty second discovery lands in `delivered` with an empty
        # candidate set, which used to satisfy the plain phase check and silently
        # unlock native execution after a failed child.
        for label, mutate in (
            ("pending", lambda s: s.record_pending([_snapshot("skill-2")])),
            ("failed", lambda s: s.record_discovery_failure()),
            (
                "delivered-empty",
                lambda s: (s.record_pending([]), s.deliver_pending_for_round(s.current_round + 1)),
            ),
            (
                "delivered-non-empty",
                lambda s: (
                    s.record_pending([_snapshot("skill-2")]),
                    s.deliver_pending_for_round(s.current_round + 1),
                ),
            ),
        ):
            with self.subTest(phase=label):
                state = self._failed_state()
                state.set_current_round(state.current_round + 1)
                mutate(state)
                self._assert_locked(state, label)

    def test_successful_child_reopens_native_side_effects(self) -> None:
        for requested in (False, True):
            with self.subTest(requested=requested):
                state = self._failed_state(requested=requested)
                # A same-capability retry that succeeds flips the outcome.
                state.record_capability_execution(skill_id="skill-1", outcome="success")
                self.assertIsNone(state.requested_target_guard_payload())
                self.assertIsNone(state.native_path_guard_payload())
                self.assertIsNone(state.execution_path_guard_payload())

    def test_execution_recording_is_inert_when_protocol_disabled(self) -> None:
        state = CapabilityDecisionState(enabled=False)
        state.record_capability_execution(skill_id="skill-1", outcome="failed")
        self.assertFalse(state.capability_executed)
        self.assertIsNone(state.native_path_guard_payload())

    def test_first_child_skill_id_is_recorded_once(self) -> None:
        state = CapabilityDecisionState(enabled=True)
        state.record_capability_execution(skill_id="skill-1", outcome="failed")
        state.record_capability_execution(skill_id="skill-2", outcome="success")
        self.assertEqual(state.first_child_skill_id, "skill-1")
        self.assertEqual(state.capability_outcome, "success")


if __name__ == "__main__":
    unittest.main()
