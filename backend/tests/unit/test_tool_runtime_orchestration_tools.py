from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
)
from app.services.default_agent_capability_service import derive_default_agent_capability_action
from app.services.tool_runtime.orchestration_tools import build_orchestration_tool_catalog
from app.services.tool_runtime.registry import (
    Realm,
    ToolBuilder,
    ToolDispatchResult,
    ToolSpec,
    build_runtime_tool_set,
)
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext


class _ConnCM:
    def __init__(self, conn: object) -> None:
        self.conn = conn

    def __enter__(self) -> object:
        return self.conn

    def __exit__(self, _exc_type, _exc, _tb) -> bool:
        return False


def _dispatch_ctx(
    *,
    version_meta: dict | None = None,
    host_conn: object | None = None,
) -> SandboxDispatchContext:
    return SandboxDispatchContext(
        session=object(),
        warnings=[],
        trace_steps=[],
        emit=MagicMock(),
        strategy={},
        version_meta=version_meta or {},
        host_conn=host_conn,
    )


def _run_ctx(**overrides) -> RunToolContext:
    payload = {
        "run_id": "parent-run",
        "user_id": "user-1",
        "is_admin": False,
        "department_id": "dept-1",
    }
    payload.update(overrides)
    return RunToolContext.from_run(**payload)


def _capability_projection(*items: dict) -> dict:
    return {
        "items": list(items),
        "total": len(items),
        "page": 1,
        "page_size": 20,
    }


V3_TEXT_LAUNCH_CONTRACT = {
    "contract_schema_version": "v3",
    "mode": "chat",
    "result_surface": "chat_session",
    "runner_scope": "general",
    "completion": {"schema_version": "completion_v1", "kind": "text"},
}

V3_PPTX_LAUNCH_CONTRACT = {
    "contract_schema_version": "v3",
    "mode": "job",
    "result_surface": "artifact_preview",
    "runner_scope": "general",
    "export_formats": ["pptx"],
    "completion": {
        "schema_version": "completion_v1",
        "kind": "artifact",
        "min_count": 1,
        "formats": ["pptx"],
        "validator_ids": ["artifact_file_v1"],
    },
}


def _capability_item(
    skill_id: str,
    *,
    can_launch: bool = True,
    can_auto_select: bool = False,
    execution_route: str = "child_run",
    can_delegate: bool | None = None,
    completion_status: str = "valid_v3",
) -> dict:
    delegatable = can_launch if can_delegate is None else can_delegate
    item = {
        "skill_id": skill_id,
        "display": {
            "name": f"Capability {skill_id}",
            "description": f"Description for {skill_id}",
            "category": "general",
            "tags": [],
        },
        "availability": {
            "can_launch": can_launch,
            "can_auto_select": can_auto_select,
            "reason": None if can_launch else "launch_unavailable",
            "auto_select_reason": None if can_auto_select else "not_enabled",
            "can_delegate": delegatable,
            "delegate_reason": None if delegatable else "completion_contract_missing",
        },
        "completion_contract": {
            "status": completion_status,
            "kind": "text",
            "formats": [],
        },
        "resolved_version_id": f"version-{skill_id}",
        "execution_route": execution_route,
        "preferred_entry_shell": "chat" if execution_route == "entry_shell" else None,
        "launch_contract": {},
        "output_object_types": ["text"],
    }
    item["capability_action"] = derive_default_agent_capability_action(item)
    return item


def _dummy_catalog() -> dict[str, ToolBuilder]:
    return {
        "list_skills": ToolBuilder(
            schema={"type": "function", "function": {"name": "list_skills"}},
            build_executor=lambda _run_ctx, _dispatch_ctx: (
                lambda _args: ToolDispatchResult({"ok": True})
            ),
        )
    }


class TestToolRuntimeOrchestrationRegistry(unittest.TestCase):
    def test_registry_denies_orchestration_tools_for_ordinary_skill(self) -> None:
        with self.assertRaises(ValueError):
            build_runtime_tool_set(
                [ToolSpec("list_skills", Realm.HOST_ORCHESTRATION, "read", False, False)],
                _dummy_catalog(),
                run_ctx=_run_ctx(),
                dispatch_ctx=_dispatch_ctx(
                    version_meta={"skill_id": "ordinary", "runtime_adapter": "deep_agent"},
                    host_conn=object(),
                ),
            )

    def test_registry_allows_orchestration_tools_only_for_default_agent_identity(self) -> None:
        tool_set = build_runtime_tool_set(
            [ToolSpec("list_skills", Realm.HOST_ORCHESTRATION, "read", False, False)],
            _dummy_catalog(),
            run_ctx=_run_ctx(),
            dispatch_ctx=_dispatch_ctx(
                version_meta={
                    "skill_id": DEFAULT_AGENT_SKILL_ID,
                    "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
                },
                host_conn=object(),
            ),
        )

        self.assertEqual(tool_set.dispatch("list_skills", {}).payload, {"ok": True})

    def test_orchestration_policy_gate_still_denies_ordinary_skill(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _resolve_orchestration_tools_enabled

        warnings: list[str] = []
        enabled = _resolve_orchestration_tools_enabled(
            agent_policy={"orchestration_tools_enabled": True},
            version_meta={"skill_id": "ordinary", "runtime_adapter": "deep_agent"},
            host_conn=object(),
            warnings=warnings,
        )

        self.assertFalse(enabled)
        self.assertIn("tool_runtime_orchestration_tools_disabled:not_default_agent", warnings)

    def test_orchestration_policy_gate_allows_default_agent_with_host_conn(self) -> None:
        from app.services.deep_agent_tool_runtime_service import _resolve_orchestration_tools_enabled

        warnings: list[str] = []
        enabled = _resolve_orchestration_tools_enabled(
            agent_policy={"orchestration_tools_enabled": True},
            version_meta={
                "skill_id": DEFAULT_AGENT_SKILL_ID,
                "runtime_adapter": DEFAULT_AGENT_RUNTIME_ADAPTER,
            },
            host_conn=object(),
            warnings=warnings,
        )

        self.assertTrue(enabled)
        self.assertEqual(warnings, [])


class TestToolRuntimeOrchestrationTools(unittest.TestCase):
    def setUp(self) -> None:
        self._runtime_policy_patcher = patch("app.services.skill_runtime_policy.resolve_runtime_policy")
        self.mock_runtime_policy = self._runtime_policy_patcher.start()
        self.mock_runtime_policy.return_value = {
            "can_run": True,
            "reason": None,
            "version": {
                "skill_id": "sk-child",
                "skill_version_id": "sv-child",
                "runtime_mode": "default",
                "runtime_status": None,
                # Delegation now requires a host-verified v3 completion contract.
                "launch_contract_json": dict(V3_TEXT_LAUNCH_CONTRACT),
            },
            "version_id": "sv-child",
        }

    def tearDown(self) -> None:
        self._runtime_policy_patcher.stop()

    def _executor(self, *, run_ctx: RunToolContext | None = None, dispatch_ctx: SandboxDispatchContext | None = None):
        catalog = build_orchestration_tool_catalog()
        return catalog["run_skill"].build_executor(
            run_ctx or _run_ctx(
                audit_source_context={
                    "_source": "default_agent_chat", "execution_request": "do child work",
                    "chat_session_id": "sess-safe",
                    "runtime_file_ids": ["file-safe"],
                }
            ),
            dispatch_ctx or _dispatch_ctx(host_conn=object()),
        )

    def test_redundant_selection_after_user_confirmation_is_recoverable(self) -> None:
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        dispatch_ctx.capability_decision_state.enabled = True
        dispatch_ctx.capability_decision_state.set_frozen_target(
            {
                "source": "requested",
                "skill_id": "sk-child",
                "skill_version_id": "sv-child",
            }
        )
        executor = build_orchestration_tool_catalog()[
            "request_skill_selection"
        ].build_executor(_run_ctx(), dispatch_ctx)

        result = executor(
            {
                "reason": "confirmation_required",
                "skill_ids": ["sk-child"],
                "content_source": {"kind": "request"},
            }
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual("requested_skill_target_required", result.payload["code"])
        self.assertEqual("sk-child", result.payload["skill_id"])
        self.assertEqual("continue", result.payload["control"])
        self.assertNotIn("terminal", result.payload)
        self.assertFalse(dispatch_ctx.capability_decision_state.terminal)

    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_requires_explicit_target_and_does_not_auto_match(self, mock_fetch_one) -> None:
        result = self._executor()({"input_text": "please run something"})

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "skill_target_required")
        mock_fetch_one.assert_not_called()

    def test_run_skill_rejects_default_agent_self_call(self) -> None:
        result = self._executor()(
            {"skill_id": DEFAULT_AGENT_SKILL_ID, "input_text": "call yourself"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "default_agent_self_call_forbidden")

    @patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session", return_value=[])
    @patch(
        "app.services.chat_inline_artifact_service.build_skill_tool_result",
        return_value={
            "output": "child ok",
            "artifacts": [{"name": "raw.pptx", "path": "raw.pptx"}],
        },
    )
    @patch(
        "app.services.general_task_service.run_skill_sync",
        return_value={
            "run_id": "child-run",
            "output": "child ok",
            "artifacts": [{"name": "raw.pptx", "path": "raw.pptx"}],
            "warnings": [],
        },
    )
    @patch("app.services.tool_runtime.orchestration_tools.get_conn")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_uses_fresh_child_and_empty_bridge_preserves_unregistered_artifact_facts(
        self,
        mock_fetch_one,
        mock_get_conn,
        mock_run_skill_sync,
        _mock_build_result,
        mock_bridge,
    ) -> None:
        host_conn = object()
        child_conn = MagicMock(name="child_conn")
        bridge_conn = MagicMock(name="bridge_conn")
        mock_get_conn.side_effect = [_ConnCM(child_conn), _ConnCM(bridge_conn)]

        def fake_fetch_one(conn, query, _params=None):
            if "FROM skills s" in query:
                self.assertIs(conn, host_conn)
                return {"skill_id": "sk-child", "skill_name": "Child Skill"}
            if "FROM skill_installs" in query:
                self.assertIs(conn, host_conn)
                return None
            if "FROM skill_versions" in query:
                self.assertIs(conn, host_conn)
                return {
                    "skill_id": "sk-child",
                    "skill_version_id": "sv-child",
                    "runtime_mode": "default",
                }
            if "SELECT status FROM general_runs" in query:
                self.assertIs(conn, child_conn)
                return {"status": "success"}
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        dispatch_ctx = _dispatch_ctx(host_conn=host_conn)
        result = self._executor(
            dispatch_ctx=dispatch_ctx,
            run_ctx=_run_ctx(
                audit_source_context={
                    "_source": "default_agent_chat",
                    "chat_session_id": "sess-safe",
                    "runtime_file_ids": ["file-safe"],
                    "current_user_message": "original request",
                    "execution_request": "original request",
                },
                kb_scope={
                    "doc_ids": ["doc-safe", "doc-safe"],
                    "collection_ids": ["collection-safe"],
                },
            ),
        )(
            {
                "skill_id": "sk-child",
                "input_text": "do child work",
                "chat_session_id": "evil-session",
                "runtime_file_ids": ["evil-file"],
            }
        )

        self.assertTrue(result.payload["ok"])
        self.mock_runtime_policy.assert_called_once()
        call_kwargs = mock_run_skill_sync.call_args.kwargs
        self.assertIs(mock_run_skill_sync.call_args.args[0], child_conn)
        self.assertEqual(call_kwargs["parent_run_id"], "parent-run")
        self.assertEqual(call_kwargs["run_purpose"], "agent_child_skill")
        self.assertEqual(call_kwargs["runtime_file_ids"], ["file-safe"])
        self.assertEqual(call_kwargs["options_override"]["chat_session_id"], "sess-safe")
        self.assertEqual(call_kwargs["options_override"]["parent_agent_run_id"], "parent-run")
        self.assertEqual(call_kwargs["options_override"]["original_user_request"], "original request")
        self.assertEqual(call_kwargs["options_override"]["kb_scope"], {
            "doc_ids": ["doc-safe"],
            "collection_ids": ["collection-safe"],
        })
        self.assertEqual(
            set(call_kwargs["options_override"]),
            {
                "_source",
                "_caller_role",
                "parent_agent_run_id",
                "parent_agent_source",
                "child_run_ordinal",
                "original_user_request",
                "content_work_context",
                "kb_scope",
                "chat_session_id",
            },
        )
        mock_bridge.assert_called_once()
        self.assertIs(mock_bridge.call_args.args[0], bridge_conn)
        self.assertNotEqual(child_conn, host_conn)
        self.assertEqual(dispatch_ctx.emit.call_count, 2)
        self.assertNotIn("artifact_metas", result.payload)
        # Child success is an observation, not a terminal result.
        self.assertNotIn("terminal", result.payload)
        self.assertEqual(result.payload["capability_outcome"], "success")

        from app.services.deep_agent_tool_runtime_service import _child_run_trace_snapshot

        snapshot = _child_run_trace_snapshot(result.payload)
        self.assertEqual([a["name"] for a in snapshot["artifacts"]], ["raw.pptx"])
        self.assertNotIn("artifact_metas", snapshot)

    @patch(
        "app.services.chat_inline_artifact_service.verify_artifact_delivery",
        return_value={"ok": False, "artifact_metas": []},
    )
    @patch(
        "app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session",
        return_value=[],
    )
    @patch(
        "app.services.chat_inline_artifact_service.build_skill_tool_result",
        return_value={
            "output": "child ok",
            "artifacts": [{"name": "deck.pptx", "path": "deck.pptx"}],
        },
    )
    @patch(
        "app.services.general_task_service.run_skill_sync",
        return_value={
            "run_id": "child-run",
            "output": "child ok",
            "artifacts": [{"name": "deck.pptx", "path": "deck.pptx"}],
            "warnings": [],
        },
    )
    @patch("app.services.tool_runtime.orchestration_tools.get_conn")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_v3_artifact_child_fails_honestly_when_session_delivery_is_missing(
        self,
        mock_fetch_one,
        mock_get_conn,
        _mock_run_skill_sync,
        _mock_build_result,
        _mock_bridge,
        mock_verify_delivery,
    ) -> None:
        self.mock_runtime_policy.return_value = {
            "can_run": True,
            "reason": None,
            "skill": {"skill_id": "sk-child", "skill_name": "PPT Skill"},
            "version": {
                "skill_id": "sk-child",
                "skill_version_id": "sv-child",
                "runtime_mode": "default",
                "launch_contract_json": dict(V3_PPTX_LAUNCH_CONTRACT),
                "output_object_types_json": ["artifact"],
            },
            "version_id": "sv-child",
        }
        child_conn = MagicMock(name="child_conn")
        bridge_conn = MagicMock(name="bridge_conn")
        mock_get_conn.side_effect = [_ConnCM(child_conn), _ConnCM(bridge_conn)]
        mock_fetch_one.side_effect = lambda conn, query, _params=None: (
            {"status": "success"} if "SELECT status, error_text, trace_json" in query else None
        )

        result = self._executor(dispatch_ctx=_dispatch_ctx(host_conn=object()))(
            {"skill_id": "sk-child", "input_text": "make the deck"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertIn("status", result.payload, result.payload)
        self.assertEqual(result.payload["status"], "delivery_failed")
        self.assertEqual(result.payload["child_execution_status"], "success")
        self.assertEqual(result.payload["code"], "child_artifact_delivery_failed")
        self.assertTrue(result.payload["delivery_retryable"])
        self.assertFalse(result.payload["retryable"])
        self.assertEqual(result.payload["capability_outcome"], "failed")
        mock_verify_delivery.assert_called_once()

    @patch(
        "app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session",
        side_effect=RuntimeError("artifact persistence failed"),
    )
    @patch(
        "app.services.chat_inline_artifact_service.build_skill_tool_result",
        return_value={
            "output": "child ok",
            "artifacts": [{"name": "raw-failed-bridge.pptx", "path": "raw-failed-bridge.pptx"}],
        },
    )
    @patch(
        "app.services.general_task_service.run_skill_sync",
        return_value={
            "run_id": "child-run",
            "status": "success",
            "output": "child ok",
            "artifacts": [{"name": "raw-failed-bridge.pptx", "path": "raw-failed-bridge.pptx"}],
            "warnings": [],
        },
    )
    @patch("app.services.tool_runtime.orchestration_tools.get_conn")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_bridge_exception_does_not_claim_artifact_registration(
        self,
        mock_fetch_one,
        mock_get_conn,
        _mock_run_skill_sync,
        _mock_build_result,
        mock_bridge,
    ) -> None:
        child_conn = MagicMock(name="child_conn")
        bridge_conn = MagicMock(name="bridge_conn")
        mock_get_conn.side_effect = [_ConnCM(child_conn), _ConnCM(bridge_conn)]

        def fake_fetch_one(_conn, query, _params=None):
            if "FROM skills s" in query:
                return {"skill_id": "sk-child", "skill_name": "Child Skill"}
            if "FROM skill_installs" in query:
                return None
            if "FROM skill_versions" in query:
                return {
                    "skill_id": "sk-child",
                    "skill_version_id": "sv-child",
                    "runtime_mode": "default",
                }
            if "FROM general_runs" in query:
                return {"status": "success", "error_text": None}
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        result = self._executor(dispatch_ctx=_dispatch_ctx(host_conn=object()))(
            {"skill_id": "sk-child", "input_text": "do child work"}
        )

        self.assertTrue(result.payload["ok"])
        self.assertIn("child_artifact_bridge_failed", result.payload["warnings"])
        self.assertNotIn("artifact_metas", result.payload)
        mock_bridge.assert_called_once()

        from app.services.deep_agent_tool_runtime_service import _child_run_trace_snapshot

        snapshot = _child_run_trace_snapshot(result.payload)
        self.assertEqual(
            [a["name"] for a in snapshot["artifacts"]], ["raw-failed-bridge.pptx"]
        )
        # A failed bridge must never look like a registered artifact.
        self.assertNotIn("artifact_metas", snapshot)

    @patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session", return_value=[])
    @patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value={"output": "child ok"})
    @patch("app.services.general_task_service.run_skill_sync", return_value={"run_id": "child-run", "output": "child ok", "artifacts": [], "warnings": []})
    @patch("app.services.tool_runtime.orchestration_tools.get_conn")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_inherits_parent_model_override(
        self,
        mock_fetch_one,
        mock_get_conn,
        mock_run_skill_sync,
        _mock_build_result,
        _mock_bridge,
    ) -> None:
        child_conn = MagicMock(name="child_conn")
        bridge_conn = MagicMock(name="bridge_conn")
        mock_get_conn.side_effect = [_ConnCM(child_conn), _ConnCM(bridge_conn)]

        def fake_fetch_one(_conn, query, _params=None):
            if "FROM skills s" in query:
                return {"skill_id": "sk-child", "skill_name": "Child Skill"}
            if "FROM skill_installs" in query:
                return None
            if "FROM skill_versions" in query:
                return {
                    "skill_id": "sk-child",
                    "skill_version_id": "sv-child",
                    "runtime_mode": "default",
                }
            if "SELECT status FROM general_runs" in query:
                return {"status": "success"}
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        run_ctx = _run_ctx(
            model_override="qwen3.6-27b",
            audit_source_context={"_source": "default_agent_chat", "execution_request": "do child work", "chat_session_id": "sess-safe"},
        )

        result = self._executor(run_ctx=run_ctx, dispatch_ctx=_dispatch_ctx(host_conn=object()))(
            {"skill_id": "sk-child", "input_text": "do child work"}
        )

        self.assertTrue(result.payload["ok"])
        self.assertEqual(mock_run_skill_sync.call_args.kwargs["model_override"], "qwen3.6-27b")

    @patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session")
    @patch("app.services.general_task_service.run_skill_sync", side_effect=RuntimeError("LLM returned empty response"))
    @patch("app.services.tool_runtime.orchestration_tools.get_conn")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_failure_returns_observation_and_keeps_child_facts(
        self,
        mock_fetch_one,
        mock_get_conn,
        _mock_run_skill_sync,
        mock_bridge,
    ) -> None:
        child_conn = MagicMock(name="child_conn")
        failure_conn = MagicMock(name="failure_conn")
        mock_get_conn.side_effect = [_ConnCM(child_conn), _ConnCM(failure_conn)]

        def fake_fetch_one(conn, query, _params=None):
            if "FROM skills s" in query:
                return {"skill_id": "sk-child", "skill_name": "Child Skill"}
            if "FROM skill_installs" in query:
                return None
            if "FROM skill_versions" in query:
                return {
                    "skill_id": "sk-child",
                    "skill_version_id": "sv-child",
                    "runtime_mode": "deep_agent",
                    "runtime_status": "ready",
                }
            if "FROM general_runs" in query and "error_text" in query:
                self.assertIs(conn, failure_conn)
                return {
                    "status": "failed",
                    "error_text": "LLM returned empty response",
                    "output_artifacts_json": (
                        '[{"name":"partial.pptx","path":"partial.pptx",'
                        '"stored_path":"/internal/partial.pptx"}]'
                    ),
                }
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        result = self._executor(dispatch_ctx=dispatch_ctx)(
            {"skill_id": "sk-child", "input_text": "do child work"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["status"], "failed")
        self.assertTrue(result.payload["child_run_id"])
        # A failed child no longer ends the parent turn; it comes back as an
        # observation the parent must report honestly.
        self.assertNotIn("terminal", result.payload)
        self.assertNotIn("terminal_reason", result.payload)
        self.assertEqual(result.payload["capability_outcome"], "failed")
        self.assertEqual(result.payload["error_summary"], "LLM returned empty response")
        self.assertNotIn("artifacts", result.payload)
        self.assertNotIn("artifact_metas", result.payload)
        self.assertLessEqual(len(result.payload["error_summary"]), 500)
        mock_bridge.assert_not_called()

    @patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session")
    @patch(
        "app.services.general_task_service.run_skill_sync",
        return_value={
            "status": "cancelled",
            "error": "user_stop",
            "output": "partial output",
            "runtime_mode": "deep_agent",
            "artifacts": [{"name": "partial.pptx", "stored_path": "/internal/partial.pptx"}],
            "warnings": ["cancelled"],
            "run_id": "child-cancelled",
        },
    )
    @patch("app.services.tool_runtime.orchestration_tools.get_conn")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_cancelled_payload_omits_partial_artifacts(
        self,
        mock_fetch_one,
        mock_get_conn,
        _mock_run_skill_sync,
        mock_bridge,
    ) -> None:
        child_conn = MagicMock(name="child_conn")
        mock_get_conn.return_value = _ConnCM(child_conn)

        def fake_fetch_one(_conn, query, _params=None):
            if "FROM skills s" in query:
                return {"skill_id": "sk-child", "skill_name": "Child Skill"}
            if "FROM skill_installs" in query:
                return None
            if "FROM skill_versions" in query:
                return {
                    "skill_id": "sk-child",
                    "skill_version_id": "sv-child",
                    "runtime_mode": "deep_agent",
                    "runtime_status": "ready",
                }
            if "FROM general_runs" in query and "error_text" in query:
                return {"status": "cancelled", "error_text": "user_stop"}
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        result = self._executor(dispatch_ctx=_dispatch_ctx(host_conn=object()))(
            {"skill_id": "sk-child", "input_text": "do child work"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["status"], "cancelled")
        self.assertEqual(result.payload["terminal_reason"], "child_skill_failed")
        self.assertEqual(result.payload["error_summary"], "user_stop")
        self.assertNotIn("artifacts", result.payload)
        self.assertNotIn("artifact_metas", result.payload)
        mock_bridge.assert_not_called()

    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_budget_blocks_after_limit(self, mock_fetch_one) -> None:
        def fake_fetch_one(_conn, query, _params=None):
            if "FROM skills s" in query:
                return {"skill_id": "sk-child", "skill_name": "Child Skill"}
            if "FROM skill_installs" in query:
                return None
            if "FROM skill_versions" in query:
                return {
                    "skill_id": "sk-child",
                    "skill_version_id": "sv-child",
                    "runtime_mode": "default",
                }
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        dispatch_ctx.orchestration_state.max_child_runs = 1
        dispatch_ctx.orchestration_state.child_runs_started = 1

        result = self._executor(dispatch_ctx=dispatch_ctx)(
            {"skill_id": "sk-child", "input_text": "do child work"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "child_run_budget_exceeded")
        # No child has run yet, so ending the turn here loses nothing.
        self.assertTrue(result.payload["terminal"])

    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_child_budget_after_an_executed_capability_does_not_end_the_turn(
        self, mock_fetch_one
    ) -> None:
        def fake_fetch_one(_conn, query, _params=None):
            if "FROM skills s" in query:
                return {"skill_id": "sk-child", "skill_name": "Child Skill"}
            if "FROM skill_installs" in query:
                return None
            if "FROM skill_versions" in query:
                return {
                    "skill_id": "sk-child",
                    "skill_version_id": "sv-child",
                    "runtime_mode": "default",
                }
            return None

        mock_fetch_one.side_effect = fake_fetch_one
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        dispatch_ctx.capability_decision_state.capability_executed = True
        dispatch_ctx.orchestration_state.max_child_runs = 2
        dispatch_ctx.orchestration_state.child_runs_started = 2

        result = self._executor(dispatch_ctx=dispatch_ctx)(
            {"skill_id": "sk-child", "input_text": "do child work"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "child_run_budget_exceeded")
        # A child observation already exists; the parent must still answer.
        self.assertNotIn("terminal", result.payload)

    def test_switching_capability_after_one_executed_child_is_refused_without_ending_turn(
        self,
    ) -> None:
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        state = dispatch_ctx.capability_decision_state
        state.enabled = True
        state.record_capability_execution(skill_id="sk-first", outcome="success")

        with patch("app.services.tool_runtime.orchestration_tools.fetch_one") as mock_fetch_one:
            result = self._executor(dispatch_ctx=dispatch_ctx)(
                {"skill_id": "sk-other", "input_text": "run a different capability"}
            )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "capability_change_requires_user_selection")
        self.assertNotIn("terminal", result.payload)
        self.assertFalse(state.terminal)
        # Refused before any resolution or child reservation.
        mock_fetch_one.assert_not_called()
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 0)

    def test_rerunning_a_succeeded_capability_is_refused_before_any_child_work(self) -> None:
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        state = dispatch_ctx.capability_decision_state
        state.enabled = True
        state.record_capability_execution(skill_id="sk-child", outcome="success")

        with patch(
            "app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result"
        ) as mock_resolve, patch(
            "app.services.tool_runtime.orchestration_tools.revalidate_delivered_candidates"
        ) as mock_revalidate, patch(
            "app.services.general_task_service.run_skill_sync"
        ) as mock_run_skill_sync, patch(
            "app.services.tool_runtime.orchestration_tools.fetch_one"
        ) as mock_fetch_one:
            result = self._executor(dispatch_ctx=dispatch_ctx)(
                {"skill_id": "sk-child", "input_text": "run it again"}
            )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "capability_already_executed_successfully")
        # Non-terminal: the parent still has to finish and answer.
        self.assertNotIn("terminal", result.payload)
        self.assertFalse(state.terminal)
        # No resolution, no revalidation, no child reservation, no execution.
        mock_resolve.assert_not_called()
        mock_revalidate.assert_not_called()
        mock_run_skill_sync.assert_not_called()
        mock_fetch_one.assert_not_called()
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 0)
        self.assertEqual(state.capability_outcome, "success")

    @patch("app.services.chat_inline_artifact_service.bridge_run_artifacts_to_session", return_value=[])
    @patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value={"output": "retry ok"})
    @patch("app.services.tool_runtime.orchestration_tools.validate_launch_input_files")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.tool_runtime.orchestration_tools.get_conn")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_same_capability_retry_after_failure_still_executes(
        self,
        mock_fetch_one,
        mock_get_conn,
        mock_run_skill_sync,
        _mock_validate,
        _mock_build_result,
        _mock_bridge,
    ) -> None:
        child_conn = MagicMock(name="child_conn")
        mock_get_conn.return_value = _ConnCM(child_conn)
        mock_fetch_one.return_value = {"status": "success", "error_text": None}
        mock_run_skill_sync.return_value = {
            "run_id": "child-retry",
            "status": "success",
            "output": "retry ok",
            "artifacts": [],
            "warnings": [],
        }

        dispatch_ctx = _dispatch_ctx(host_conn=object())
        # The first child run already happened and failed, so it consumed the
        # first of the two declared slots.
        dispatch_ctx.orchestration_state.max_child_runs = 2
        dispatch_ctx.orchestration_state.child_runs_started = 1
        state = dispatch_ctx.capability_decision_state
        state.enabled = True
        state.set_current_round(1)
        state.record_pending([
            {
                "skill_id": "sk-child",
                "skill_name": "Child Skill",
                "resolved_version_id": "version-sk-child",
                "can_auto_select": True,
                "execution_route": "child_run",
            }
        ])
        state.deliver_pending_for_round(2)
        state.record_capability_execution(skill_id="sk-child", outcome="failed")

        projection = {"sk-child": _capability_item("sk-child", can_auto_select=True)}
        with patch(
            "app.services.tool_runtime.orchestration_tools.revalidate_delivered_candidates",
            return_value=(projection, [projection["sk-child"]]),
        ), patch(
            "app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result",
            return_value=MagicMock(
                row={
                    "skill_id": "sk-child",
                    "skill_name": "Child Skill",
                    "version": {
                        "skill_id": "sk-child",
                        "skill_version_id": "version-sk-child",
                        "runtime_mode": "default",
                        "launch_contract_json": dict(V3_TEXT_LAUNCH_CONTRACT),
                    },
                }
            ),
        ):
            result = self._executor(dispatch_ctx=dispatch_ctx)(
                {"skill_id": "sk-child", "input_text": "retry the same capability"}
            )

        self.assertTrue(result.payload["ok"])
        self.assertEqual(result.payload["capability_outcome"], "success")
        self.assertNotIn("terminal", result.payload)
        mock_run_skill_sync.assert_called_once()
        # The retry consumed the *second* slot, not the first one again.
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 2)
        self.assertEqual(
            dispatch_ctx.orchestration_state.snapshot()["remaining_child_runs"], 0
        )
        # A successful retry flips the outcome and reopens native finalization.
        self.assertEqual(state.capability_outcome, "success")
        self.assertIsNone(state.native_path_guard_payload())

    @patch("app.services.capability_library_service.list_capability_library")
    def test_list_skills_excludes_default_agent_substrate(self, mock_library) -> None:
        mock_library.return_value = _capability_projection(
            _capability_item(DEFAULT_AGENT_SKILL_ID),
            _capability_item("sk-child"),
        )
        catalog = build_orchestration_tool_catalog()
        executor = catalog["list_skills"].build_executor(_run_ctx(), _dispatch_ctx(host_conn=object()))

        result = executor({"limit": 20}).payload

        self.assertTrue(result["ok"])
        self.assertEqual([item["skill_id"] for item in result["skills"]], ["sk-child"])

    @patch("app.services.capability_library_service.list_capability_library")
    def test_list_skills_marks_only_resolvable_default_agent_targets_runnable(
        self,
        mock_library,
    ) -> None:
        mock_library.return_value = _capability_projection(
            _capability_item("sk-general"),
            _capability_item("sk-ppi-table", can_launch=False),
        )
        catalog = build_orchestration_tool_catalog()
        executor = catalog["list_skills"].build_executor(
            _run_ctx(user_id="default", is_admin=False),
            _dispatch_ctx(host_conn=object()),
        )

        result = executor({"limit": 20}).payload

        self.assertTrue(result["ok"])
        by_id = {item["skill_id"]: item for item in result["skills"]}
        self.assertTrue(by_id["sk-general"]["runnable"])
        self.assertFalse(by_id["sk-ppi-table"]["runnable"])
        self.assertTrue(by_id["sk-general"]["can_launch"])
        mock_library.assert_called_once_with(
            ANY,
            subject={"user_id": "default", "role": "member"},
            query="",
            page=1,
            page_size=20,
        )

    @patch("app.services.capability_library_service.list_capability_library")
    def test_list_skills_uses_pinned_effective_version_for_runnable(
        self,
        mock_library,
    ) -> None:
        mock_library.return_value = _capability_projection(
            _capability_item("sk-pinned-failed", can_launch=False),
            _capability_item("sk-pinned-ready"),
        )
        catalog = build_orchestration_tool_catalog()
        executor = catalog["list_skills"].build_executor(
            _run_ctx(user_id="default", is_admin=False),
            _dispatch_ctx(host_conn=object()),
        )

        result = executor({"limit": 20}).payload

        self.assertTrue(result["ok"])
        by_id = {item["skill_id"]: item for item in result["skills"]}
        self.assertFalse(by_id["sk-pinned-failed"]["runnable"])
        self.assertTrue(by_id["sk-pinned-ready"]["runnable"])

    def test_run_skill_reports_not_callable_for_visible_medical_strict_skill(self) -> None:
        self.mock_runtime_policy.return_value = {
            "can_run": False,
            "reason": "not_general_flexible",
            "skill": {"skill_id": "sk-ppi-table", "skill_name": "PPI 表格批量点评"},
            "version": {},
        }

        result = self._executor(run_ctx=_run_ctx(user_id="default", is_admin=False))(
            {"skill_id": "sk-ppi-table", "input_text": "run table review"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "not_general_flexible")
        self.assertEqual(result.payload["target"], "sk-ppi-table")

    def test_run_skill_not_visible_does_not_leak_hidden_skill_name(self) -> None:
        self.mock_runtime_policy.return_value = {
            "can_run": False,
            "reason": "install_required",
            "skill": {"skill_id": "sk-hidden", "skill_name": "Hidden Oncology Skill"},
            "version": {},
        }

        result = self._executor(run_ctx=_run_ctx(user_id="default", is_admin=False))(
            {"skill_id": "sk-hidden", "input_text": "run hidden"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "install_required")
        self.assertNotIn("Hidden Oncology Skill", result.payload["error"])
        self.assertNotIn("draft", result.payload["error"])

    def test_run_skill_rejects_names_instead_of_resolving_duplicates_or_substrings(self) -> None:
        result = self._executor()(
            {"skill_name": "Duplicate Skill", "input_text": "run duplicate"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "skill_target_required")
        self.mock_runtime_policy.assert_not_called()

    @patch("app.services.capability_library_service.list_capability_library")
    def test_list_skills_repeat_guard_short_circuits_before_db_query(self, mock_library) -> None:
        mock_library.return_value = _capability_projection(_capability_item("sk-child"))
        catalog = build_orchestration_tool_catalog()
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        executor = catalog["list_skills"].build_executor(_run_ctx(), dispatch_ctx)

        first = executor({"limit": 20}).payload
        second = executor({"limit": 20}).payload

        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertEqual(second["code"], "list_skills_repeat_limit")
        self.assertEqual(mock_library.call_count, 1)
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 0)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_list_skills_repeat_guard_allows_one_narrowed_keyword_retry(self, mock_library) -> None:
        mock_library.return_value = _capability_projection(_capability_item("sk-child"))
        catalog = build_orchestration_tool_catalog()
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        executor = catalog["list_skills"].build_executor(_run_ctx(), dispatch_ctx)

        first = executor({"limit": 20}).payload
        second = executor({"keyword": "BMI", "limit": 20}).payload
        third = executor({"keyword": "PPI", "limit": 20}).payload

        self.assertTrue(first["ok"])
        self.assertTrue(second["ok"])
        self.assertFalse(third["ok"])
        self.assertEqual(third["code"], "list_skills_repeat_limit")
        self.assertEqual(mock_library.call_count, 2)
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 0)

    @patch("app.services.capability_library_service.list_capability_library")
    def test_list_skills_repeat_guard_is_per_parent_run(self, mock_library) -> None:
        mock_library.return_value = _capability_projection(_capability_item("sk-child"))
        catalog = build_orchestration_tool_catalog()
        first_ctx = _dispatch_ctx(host_conn=object())
        second_ctx = _dispatch_ctx(host_conn=object())
        first_executor = catalog["list_skills"].build_executor(_run_ctx(run_id="parent-1"), first_ctx)
        second_executor = catalog["list_skills"].build_executor(_run_ctx(run_id="parent-2"), second_ctx)

        self.assertTrue(first_executor({"limit": 20}).payload["ok"])
        self.assertFalse(first_executor({"limit": 20}).payload["ok"])
        self.assertTrue(second_executor({"limit": 20}).payload["ok"])

        self.assertEqual(mock_library.call_count, 2)
        self.assertEqual(first_ctx.orchestration_state.list_skills_calls, 1)
        self.assertEqual(second_ctx.orchestration_state.list_skills_calls, 1)


class TestDefaultAgentDelegationCompletionGate(unittest.TestCase):
    """A Child may only be delegated once the host can verify how it completes."""

    def setUp(self) -> None:
        self._runtime_policy_patcher = patch("app.services.skill_runtime_policy.resolve_runtime_policy")
        self.mock_runtime_policy = self._runtime_policy_patcher.start()
        self.mock_runtime_policy.return_value = {
            "can_run": True,
            "reason": None,
            "version": {
                "skill_id": "sk-child",
                "skill_version_id": "sv-child",
                "runtime_mode": "default",
                "runtime_status": None,
            },
            "version_id": "sv-child",
        }

    def tearDown(self) -> None:
        self._runtime_policy_patcher.stop()

    def _executor(self, dispatch_ctx):
        catalog = build_orchestration_tool_catalog()
        return catalog["run_skill"].build_executor(
            _run_ctx(audit_source_context={"_source": "default_agent_chat"}),
            dispatch_ctx,
        )

    def _fetch_one(self, _conn, query, _params=None):
        if "FROM skills s" in query:
            return {"skill_id": "sk-child", "skill_name": "Child Skill"}
        if "FROM skill_installs" in query:
            return None
        if "FROM skill_versions" in query:
            return {"skill_id": "sk-child", "skill_version_id": "sv-child", "runtime_mode": "default"}
        return None

    def _set_contract(self, contract) -> None:
        version = dict(self.mock_runtime_policy.return_value["version"])
        if contract is None:
            version.pop("launch_contract_json", None)
        else:
            version["launch_contract_json"] = contract
        self.mock_runtime_policy.return_value = {
            **self.mock_runtime_policy.return_value,
            "version": version,
        }

    def _dispatch(self, *, decision_enabled: bool):
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        dispatch_ctx.capability_decision_state.enabled = decision_enabled
        with patch(
            "app.services.tool_runtime.orchestration_tools.fetch_one",
            side_effect=self._fetch_one,
        ), patch("app.services.general_task_service.run_skill_sync") as mock_run, patch(
            "app.services.tool_runtime.orchestration_tools.revalidate_delivered_candidates",
            return_value=({}, []),
        ):
            result = self._executor(dispatch_ctx)(
                {"skill_id": "sk-child", "input_text": "do child work"}
            )
        return result, dispatch_ctx, mock_run

    def test_missing_contract_blocks_delegation_before_any_child_is_reserved(self) -> None:
        self._set_contract(None)
        result, dispatch_ctx, mock_run = self._dispatch(decision_enabled=False)

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "completion_contract_missing")
        self.assertEqual(result.payload["failure_class"], "config")
        self.assertFalse(result.payload["retryable"])
        # Config refusal must not spend a child slot or start a run.
        mock_run.assert_not_called()
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 0)

    def test_legacy_v2_contract_blocks_delegation_but_keeps_the_manual_entry(self) -> None:
        self._set_contract(
            {"contract_schema_version": "v2", "mode": "chat", "result_surface": "chat_session"}
        )
        result, dispatch_ctx, mock_run = self._dispatch(decision_enabled=False)

        self.assertEqual(result.payload["code"], "completion_contract_legacy")
        self.assertFalse(result.payload["retryable"])
        mock_run.assert_not_called()
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 0)

    def test_broken_v3_contract_blocks_delegation(self) -> None:
        self._set_contract(
            {
                "contract_schema_version": "v3",
                "mode": "job",
                "result_surface": "artifact_preview",
                "runner_scope": "general",
                "export_formats": ["pptx"],
                "completion": {
                    "schema_version": "completion_v1",
                    "kind": "artifact",
                    "min_count": 0,
                    "formats": ["pptx"],
                    "validator_ids": ["artifact_file_v1"],
                },
            }
        )
        result, _ctx, mock_run = self._dispatch(decision_enabled=False)

        self.assertEqual(result.payload["code"], "completion_contract_invalid")
        mock_run.assert_not_called()

    def test_validator_without_host_owner_blocks_delegation(self) -> None:
        self._set_contract(
            {
                "contract_schema_version": "v3",
                "mode": "job",
                "result_surface": "artifact_preview",
                "runner_scope": "general",
                "export_formats": ["json"],
                "completion": {
                    "schema_version": "completion_v1",
                    "kind": "artifact",
                    "min_count": 1,
                    "formats": ["json"],
                    "validator_ids": ["artifact_file_v1"],
                },
            }
        )
        result, _ctx, mock_run = self._dispatch(decision_enabled=False)

        self.assertEqual(result.payload["code"], "completion_validator_unavailable")
        mock_run.assert_not_called()

    def test_gate_also_applies_when_the_decision_protocol_is_enabled(self) -> None:
        self._set_contract(None)
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        state = dispatch_ctx.capability_decision_state
        state.enabled = True
        state.set_current_round(1)
        state.record_pending([
            {
                "skill_id": "sk-child",
                "skill_name": "Child Skill",
                "resolved_version_id": "version-sk-child",
                "can_auto_select": True,
                "execution_route": "child_run",
            }
        ])
        state.deliver_pending_for_round(2)
        # The projection already knows this capability is not delegatable.
        projection = {
            "sk-child": _capability_item(
                "sk-child", can_auto_select=True, can_delegate=False, completion_status="missing"
            )
        }

        with patch(
            "app.services.tool_runtime.orchestration_tools.revalidate_delivered_candidates",
            return_value=(projection, []),
        ), patch("app.services.general_task_service.run_skill_sync") as mock_run, patch(
            "app.services.tool_runtime.orchestration_tools.fetch_one",
            side_effect=self._fetch_one,
        ):
            result = self._executor(dispatch_ctx)(
                {"skill_id": "sk-child", "input_text": "do child work"}
            )

        self.assertFalse(result.payload["ok"])
        mock_run.assert_not_called()
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 0)

    def test_list_skills_marks_a_non_delegatable_capability_not_runnable(self) -> None:
        with patch("app.services.capability_library_service.list_capability_library") as mock_library:
            mock_library.return_value = _capability_projection(
                _capability_item("sk-ready"),
                _capability_item("sk-legacy", can_delegate=False, completion_status="legacy_v2"),
            )
            catalog = build_orchestration_tool_catalog()
            executor = catalog["list_skills"].build_executor(_run_ctx(), _dispatch_ctx(host_conn=object()))
            payload = executor({"limit": 20}).payload

        by_id = {item["skill_id"]: item for item in payload["skills"]}
        self.assertTrue(by_id["sk-ready"]["runnable"])
        self.assertFalse(by_id["sk-legacy"]["runnable"])
        # Still browsable and still launchable through its own entry.
        self.assertTrue(by_id["sk-legacy"]["can_launch"])
        self.assertFalse(by_id["sk-legacy"]["can_delegate"])
        self.assertEqual(by_id["sk-legacy"]["delegate_reason"], "completion_contract_missing")


class TestChildRetryFailureClass(unittest.TestCase):
    """Only an execution failure earns the one same-Skill retry."""

    def _executor(self, dispatch_ctx):
        catalog = build_orchestration_tool_catalog()
        return catalog["run_skill"].build_executor(
            _run_ctx(audit_source_context={"_source": "default_agent_chat"}),
            dispatch_ctx,
        )

    def _state(self, *, retryable: bool, failure_code: str):
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        dispatch_ctx.orchestration_state.max_child_runs = 2
        dispatch_ctx.orchestration_state.child_runs_started = 1
        state = dispatch_ctx.capability_decision_state
        state.enabled = True
        state.record_capability_execution(
            skill_id="sk-child",
            outcome="failed",
            retryable=retryable,
            failure_code=failure_code,
        )
        return dispatch_ctx

    def test_config_class_failure_refuses_the_second_child_before_reservation(self) -> None:
        dispatch_ctx = self._state(retryable=False, failure_code="completion_contract_invalid")

        with patch(
            "app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result"
        ) as mock_resolve, patch(
            "app.services.general_task_service.run_skill_sync"
        ) as mock_run, patch(
            "app.services.tool_runtime.orchestration_tools.fetch_one"
        ) as mock_fetch_one:
            result = self._executor(dispatch_ctx)(
                {"skill_id": "sk-child", "input_text": "retry the same capability"}
            )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(
            result.payload["code"], "capability_retry_not_allowed_config_failure"
        )
        self.assertEqual(result.payload["failure_class"], "config")
        self.assertFalse(result.payload["retryable"])
        self.assertEqual(result.payload["child_error_code"], "completion_contract_invalid")
        # Refused before resolution, before reservation, before execution.
        mock_resolve.assert_not_called()
        mock_run.assert_not_called()
        mock_fetch_one.assert_not_called()
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 1)
        # The turn is not over: the parent still owes an honest answer.
        self.assertNotIn("terminal", result.payload)

    def test_execution_class_failure_keeps_the_one_retry(self) -> None:
        dispatch_ctx = self._state(retryable=True, failure_code="required_artifact_missing")
        state = dispatch_ctx.capability_decision_state
        state.set_current_round(1)
        state.record_pending([
            {
                "skill_id": "sk-child",
                "skill_name": "Child Skill",
                "resolved_version_id": "version-sk-child",
                "can_auto_select": True,
                "execution_route": "child_run",
            }
        ])
        state.deliver_pending_for_round(2)

        self.assertTrue(state.capability_retryable)
        self.assertEqual(state.capability_failure_code, "required_artifact_missing")

        projection = {"sk-child": _capability_item("sk-child", can_auto_select=True)}
        with patch(
            "app.services.tool_runtime.orchestration_tools.revalidate_delivered_candidates",
            return_value=(projection, [projection["sk-child"]]),
        ), patch(
            "app.services.tool_runtime.orchestration_tools._resolve_skill_by_id_result",
            return_value=MagicMock(
                row=None, message="stop here", code="skill_not_found", candidates=None
            ),
        ) as mock_resolve:
            result = self._executor(dispatch_ctx)(
                {"skill_id": "sk-child", "input_text": "retry the same capability"}
            )

        # Not blocked by the retry gate: dispatch proceeded as far as resolution.
        mock_resolve.assert_called_once()
        self.assertNotEqual(
            result.payload.get("code"), "capability_retry_not_allowed_config_failure"
        )

    def test_runtime_failure_metadata_is_read_off_the_child_run_trace(self) -> None:
        from app.core.database import dumps_json
        from app.services.tool_runtime.orchestration_tools import (
            _child_completion_failure_metadata,
        )

        snapshot = {
            "status": "failed",
            "error_text": "required_artifact_missing: ...",
            "trace_json": dumps_json(
                {
                    "agent_trace": {
                        "completion_contract": {
                            "status": "valid_v3",
                            "error_code": "required_artifact_missing",
                            "failure_class": "execution",
                            "retryable": True,
                        }
                    }
                }
            ),
        }
        self.assertEqual(
            _child_completion_failure_metadata(snapshot),
            {
                "error_code": "required_artifact_missing",
                "failure_class": "execution",
                "retryable": True,
                "completion_contract_status": "valid_v3",
            },
        )

        config_snapshot = {
            "trace_json": dumps_json(
                {
                    "agent_trace": {
                        "completion_contract": {
                            "status": "invalid",
                            "error_code": "completion_contract_invalid",
                            "failure_class": "config",
                            "retryable": False,
                        }
                    }
                }
            )
        }
        self.assertFalse(_child_completion_failure_metadata(config_snapshot)["retryable"])

        # No metadata must not silently forfeit the existing retry behaviour.
        self.assertEqual(_child_completion_failure_metadata({"status": "failed"}), {})

    def test_absent_metadata_leaves_the_retry_slot_open(self) -> None:
        from app.services.tool_runtime.capability_decision_state import CapabilityDecisionState

        state = CapabilityDecisionState(enabled=True)
        state.record_capability_execution(skill_id="sk-child", outcome="failed")
        self.assertTrue(state.capability_retryable)


class TestToolRuntimeOrchestrationContext(unittest.TestCase):
    def test_artifact_source_may_defer_id_to_the_unique_host_leaf(self) -> None:
        from app.services.tool_runtime.orchestration_tools import _selection_content_source

        self.assertEqual(_selection_content_source({"kind": "artifact"}), {"kind": "artifact"})
        self.assertEqual(
            _selection_content_source({"kind": "artifact", "artifact_id": "artifact-1"}),
            {"kind": "artifact", "artifact_id": "artifact-1"},
        )

    def test_confirmation_source_accepts_only_bounded_unique_host_evidence_refs(self) -> None:
        from app.services.tool_runtime.orchestration_tools import _selection_content_source

        self.assertEqual(
            _selection_content_source(
                {
                    "kind": "current_evidence",
                    "result_refs": ["evidence_result_1", "evidence_result_2"],
                }
            ),
            {
                "kind": "current_evidence",
                "result_refs": ["evidence_result_1", "evidence_result_2"],
            },
        )
        self.assertIsNone(
            _selection_content_source(
                {
                    "kind": "current_evidence",
                    "result_refs": ["evidence_result_1", "evidence_result_1"],
                }
            )
        )
        self.assertIsNone(
            _selection_content_source(
                {"kind": "current_evidence", "result_refs": []}
            )
        )

    def test_confirmed_evidence_source_survives_omitted_run_skill_argument(self) -> None:
        from app.services.tool_runtime.orchestration_tools import (
            _effective_run_skill_content_source,
        )

        run_ctx = _run_ctx(
            audit_source_context={
                "selected_content_source": {
                    "kind": "current_evidence",
                    "result_refs": ["evidence_result_1", "evidence_result_2"],
                }
            }
        )
        self.assertEqual(
            {
                "kind": "current_evidence",
                "result_refs": ["evidence_result_1", "evidence_result_2"],
            },
            _effective_run_skill_content_source(
                {"skill_id": "sk-child", "input_text": "make it"}, run_ctx
            ),
        )
        self.assertEqual(
            {
                "kind": "current_evidence",
                "result_refs": ["evidence_result_1", "evidence_result_2"],
            },
            _effective_run_skill_content_source(
                {"content_source": {"kind": "previous_answer"}}, run_ctx
            ),
        )

    def test_run_skill_schema_has_one_current_evidence_branch(self) -> None:
        from app.services.tool_runtime.orchestration_tools import _run_skill_schema

        variants = _run_skill_schema()["function"]["parameters"]["properties"][
            "content_source"
        ]["oneOf"]
        current_evidence_variants = [
            item
            for item in variants
            if item.get("properties", {}).get("kind", {}).get("const")
            == "current_evidence"
        ]
        self.assertEqual(1, len(current_evidence_variants))

    def test_audit_source_context_uses_runtime_options_and_resolved_files_only(self) -> None:
        from app.services.general_task_service import _build_tool_runtime_audit_source_context

        context = _build_tool_runtime_audit_source_context(
            {
                "_source": "default_agent_chat",
                "chat_session_id": "sess-safe",
                "current_user_message": "当前问题",
                "runtime_file_ids": ["evil-file"],
                "structured_skill_target": {
                    "source": "requested",
                    "skill_id": "skill-exact",
                    "skill_version_id": "version-exact",
                    "skill_name": "Exact Capability",
                    "description": "Public capability description",
                    "ignored": "not-allowlisted",
                },
            },
            [{"file_id": "file-safe"}, {"file_id": "file-safe"}],
        )

        self.assertEqual(
            context,
            {
                "_source": "default_agent_chat",
                "chat_session_id": "sess-safe",
                "current_user_message": "当前问题",
                "structured_skill_target": {
                    "source": "requested",
                    "skill_id": "skill-exact",
                    "skill_version_id": "version-exact",
                    "skill_name": "Exact Capability",
                    "description": "Public capability description",
                },
                "runtime_file_ids": ["file-safe"],
            },
        )

    def test_agent_child_skill_run_purpose_is_known(self) -> None:
        from app.services.general_task_service import _derive_lifecycle_enforcement

        with patch("app.services.general_task_service.logger.warning") as mock_warning:
            self.assertEqual(_derive_lifecycle_enforcement("agent_child_skill"), "active_published")
        mock_warning.assert_not_called()


if __name__ == "__main__":
    unittest.main()
