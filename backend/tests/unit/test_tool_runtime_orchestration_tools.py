from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.default_agent_constants import (
    DEFAULT_AGENT_RUNTIME_ADAPTER,
    DEFAULT_AGENT_SKILL_ID,
)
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
                    "_source": "default_agent_chat",
                    "chat_session_id": "sess-safe",
                    "runtime_file_ids": ["file-safe"],
                }
            ),
            dispatch_ctx or _dispatch_ctx(host_conn=object()),
        )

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
    @patch("app.services.chat_inline_artifact_service.build_skill_tool_result", return_value={"output": "child ok"})
    @patch("app.services.general_task_service.run_skill_sync", return_value={"run_id": "child-run", "output": "child ok", "artifacts": [], "warnings": []})
    @patch("app.services.tool_runtime.orchestration_tools.get_conn")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_uses_fresh_child_and_bridge_connections_with_parent_context(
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
        result = self._executor(dispatch_ctx=dispatch_ctx)(
            {
                "skill_id": "sk-child",
                "input_text": "do child work",
                "chat_session_id": "evil-session",
                "runtime_file_ids": ["evil-file"],
            }
        )

        self.assertTrue(result.payload["ok"])
        call_kwargs = mock_run_skill_sync.call_args.kwargs
        self.assertIs(mock_run_skill_sync.call_args.args[0], child_conn)
        self.assertEqual(call_kwargs["parent_run_id"], "parent-run")
        self.assertEqual(call_kwargs["run_purpose"], "agent_child_skill")
        self.assertEqual(call_kwargs["runtime_file_ids"], ["file-safe"])
        self.assertEqual(call_kwargs["options_override"]["chat_session_id"], "sess-safe")
        self.assertEqual(call_kwargs["options_override"]["parent_agent_run_id"], "parent-run")
        mock_bridge.assert_called_once()
        self.assertIs(mock_bridge.call_args.args[0], bridge_conn)
        self.assertNotEqual(child_conn, host_conn)
        self.assertEqual(dispatch_ctx.emit.call_count, 2)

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
            audit_source_context={"_source": "default_agent_chat", "chat_session_id": "sess-safe"},
        )

        result = self._executor(run_ctx=run_ctx, dispatch_ctx=_dispatch_ctx(host_conn=object()))(
            {"skill_id": "sk-child", "input_text": "do child work"}
        )

        self.assertTrue(result.payload["ok"])
        self.assertEqual(mock_run_skill_sync.call_args.kwargs["model_override"], "qwen3.6-27b")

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

    @patch("app.services.skill_service.list_skills")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_all")
    def test_list_skills_excludes_default_agent_substrate(self, mock_fetch_all, mock_list_skills) -> None:
        mock_list_skills.return_value = [
            {"skill_id": DEFAULT_AGENT_SKILL_ID, "skill_name": "Default Agent Chat"},
            {"skill_id": "sk-child", "skill_name": "Child Skill", "skill_code": "child"},
        ]
        mock_fetch_all.return_value = [
            {
                "skill_id": "sk-child",
                "runtime_mode": "default",
                "runtime_status": None,
                "clinical_intent": "Useful child skill",
            }
        ]
        catalog = build_orchestration_tool_catalog()
        executor = catalog["list_skills"].build_executor(_run_ctx(), _dispatch_ctx(host_conn=object()))

        result = executor({"limit": 20}).payload

        self.assertTrue(result["ok"])
        self.assertEqual([item["skill_id"] for item in result["skills"]], ["sk-child"])

    @patch("app.services.skill_service.list_skills")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_all")
    def test_list_skills_marks_only_resolvable_default_agent_targets_runnable(
        self,
        mock_fetch_all,
        mock_list_skills,
    ) -> None:
        mock_list_skills.return_value = [
            {
                "skill_id": "sk-general",
                "skill_name": "General helper",
                "skill_code": "general",
                "execution_profile": "general_flexible",
            },
            {
                "skill_id": "sk-ppi-table",
                "skill_name": "PPI 表格批量点评",
                "skill_code": "ppi-table",
                "execution_profile": "medical_strict",
            },
        ]
        mock_fetch_all.return_value = [
            {
                "skill_id": "sk-general",
                "runtime_mode": "default",
                "runtime_status": None,
                "clinical_intent": "General child skill",
            }
        ]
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

    @patch("app.services.skill_service.list_skills")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_all")
    def test_list_skills_uses_pinned_effective_version_for_runnable(
        self,
        mock_fetch_all,
        mock_list_skills,
    ) -> None:
        mock_list_skills.return_value = [
            {
                "skill_id": "sk-pinned-failed",
                "skill_name": "Pinned failed",
                "skill_code": "pin-failed",
            },
            {
                "skill_id": "sk-pinned-ready",
                "skill_name": "Pinned ready",
                "skill_code": "pin-ready",
            },
        ]

        def fake_fetch_all(_conn, query, _params=None):
            if "JOIN skill_versions sv" in query:
                self.assertIn("WHEN si.pin_version", query)
                self.assertIn("THEN si.installed_version_id", query)
                self.assertIn("NOT EXISTS", query)
                self.assertIn("sv_pin.is_published = 1", query)
                self.assertIn("sv_pin.runtime_status = 'ready'", query)
                self.assertIn("AND sv.is_published = 1", query)
                return [
                    {
                        "skill_id": "sk-pinned-failed",
                        "skill_version_id": "sv-failed",
                        "runtime_mode": "deep_agent",
                        "runtime_status": "failed",
                    },
                    {
                        "skill_id": "sk-pinned-ready",
                        "skill_version_id": "sv-ready",
                        "runtime_mode": "deep_agent",
                        "runtime_status": "ready",
                    },
                ]
            return []

        mock_fetch_all.side_effect = fake_fetch_all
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

    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_reports_not_callable_for_visible_medical_strict_skill(self, mock_fetch_one) -> None:
        def fake_fetch_one(_conn, query, params=None):
            if "FROM skills s" in query and "s.skill_id = %s" in query and "execution_profile = 'general_flexible'" in query:
                return None
            if "SELECT s.skill_id, s.skill_name, s.status, s.archived_at, s.execution_profile" in query:
                return {
                    "skill_id": "sk-ppi-table",
                    "skill_name": "PPI 表格批量点评",
                    "status": "published",
                    "archived_at": None,
                    "execution_profile": "medical_strict",
                }
            if "SELECT 1 FROM skills s" in query:
                return {"visible": 1}
            if "FROM skill_installs" in query:
                return None
            if "FROM skill_versions" in query:
                return {
                    "skill_id": "sk-ppi-table",
                    "skill_version_id": "sv-ppi-table",
                    "runtime_mode": "default",
                    "runtime_adapter": "clinical_table_batch",
                    "runtime_status": "ready",
                }
            return None

        mock_fetch_one.side_effect = fake_fetch_one

        result = self._executor(run_ctx=_run_ctx(user_id="default", is_admin=False))(
            {"skill_id": "sk-ppi-table", "input_text": "run table review"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "skill_not_callable")
        self.assertEqual(result.payload["target"], "sk-ppi-table")

    @patch("app.services.tool_runtime.orchestration_tools.fetch_one")
    def test_run_skill_not_visible_does_not_leak_hidden_skill_name(self, mock_fetch_one) -> None:
        def fake_fetch_one(_conn, query, _params=None):
            if "FROM skills s" in query and "s.skill_id = %s" in query and "execution_profile = 'general_flexible'" in query:
                return None
            if "SELECT s.skill_id, s.skill_name, s.status, s.archived_at, s.execution_profile" in query:
                return {
                    "skill_id": "sk-hidden",
                    "skill_name": "Hidden Oncology Skill",
                    "status": "draft",
                    "archived_at": None,
                    "execution_profile": "general_flexible",
                }
            if "SELECT 1 FROM skills s" in query:
                return None
            return None

        mock_fetch_one.side_effect = fake_fetch_one

        result = self._executor(run_ctx=_run_ctx(user_id="default", is_admin=False))(
            {"skill_id": "sk-hidden", "input_text": "run hidden"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "skill_not_visible")
        self.assertNotIn("Hidden Oncology Skill", result.payload["error"])
        self.assertNotIn("draft", result.payload["error"])

    @patch("app.services.tool_runtime.orchestration_tools.fetch_all")
    def test_run_skill_requires_skill_id_for_duplicate_exact_names(self, mock_fetch_all) -> None:
        mock_fetch_all.return_value = [
            {"skill_id": "sk-a", "skill_name": "Duplicate Skill"},
            {"skill_id": "sk-b", "skill_name": "Duplicate Skill"},
        ]

        result = self._executor()(
            {"skill_name": "Duplicate Skill", "input_text": "run duplicate"}
        )

        self.assertFalse(result.payload["ok"])
        self.assertEqual(result.payload["code"], "skill_name_ambiguous")
        self.assertEqual(
            [candidate["skill_id"] for candidate in result.payload["candidates"]],
            ["sk-a", "sk-b"],
        )

    @patch("app.services.skill_service.list_skills")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_all")
    def test_list_skills_repeat_guard_short_circuits_before_db_query(self, mock_fetch_all, mock_list_skills) -> None:
        mock_list_skills.return_value = [
            {"skill_id": "sk-child", "skill_name": "Child Skill", "skill_code": "child"},
        ]
        mock_fetch_all.return_value = [
            {
                "skill_id": "sk-child",
                "runtime_mode": "default",
                "runtime_status": None,
                "clinical_intent": "Useful child skill",
            }
        ]
        catalog = build_orchestration_tool_catalog()
        dispatch_ctx = _dispatch_ctx(host_conn=object())
        executor = catalog["list_skills"].build_executor(_run_ctx(), dispatch_ctx)

        first = executor({"limit": 20}).payload
        fetch_all_calls_after_first = mock_fetch_all.call_count
        second = executor({"limit": 20}).payload

        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertEqual(second["code"], "list_skills_repeat_limit")
        self.assertEqual(mock_list_skills.call_count, 1)
        self.assertEqual(mock_fetch_all.call_count, fetch_all_calls_after_first)
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 0)

    @patch("app.services.skill_service.list_skills")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_all")
    def test_list_skills_repeat_guard_allows_one_narrowed_keyword_retry(self, mock_fetch_all, mock_list_skills) -> None:
        mock_list_skills.return_value = [
            {"skill_id": "sk-child", "skill_name": "Child Skill", "skill_code": "child"},
        ]
        mock_fetch_all.return_value = [
            {
                "skill_id": "sk-child",
                "runtime_mode": "default",
                "runtime_status": None,
                "clinical_intent": "Useful child skill",
            }
        ]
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
        self.assertEqual(mock_list_skills.call_count, 2)
        self.assertEqual(dispatch_ctx.orchestration_state.child_runs_started, 0)

    @patch("app.services.skill_service.list_skills")
    @patch("app.services.tool_runtime.orchestration_tools.fetch_all")
    def test_list_skills_repeat_guard_is_per_parent_run(self, mock_fetch_all, mock_list_skills) -> None:
        mock_list_skills.return_value = [
            {"skill_id": "sk-child", "skill_name": "Child Skill", "skill_code": "child"},
        ]
        mock_fetch_all.return_value = [
            {
                "skill_id": "sk-child",
                "runtime_mode": "default",
                "runtime_status": None,
                "clinical_intent": "Useful child skill",
            }
        ]
        catalog = build_orchestration_tool_catalog()
        first_ctx = _dispatch_ctx(host_conn=object())
        second_ctx = _dispatch_ctx(host_conn=object())
        first_executor = catalog["list_skills"].build_executor(_run_ctx(run_id="parent-1"), first_ctx)
        second_executor = catalog["list_skills"].build_executor(_run_ctx(run_id="parent-2"), second_ctx)

        self.assertTrue(first_executor({"limit": 20}).payload["ok"])
        self.assertFalse(first_executor({"limit": 20}).payload["ok"])
        self.assertTrue(second_executor({"limit": 20}).payload["ok"])

        self.assertEqual(mock_list_skills.call_count, 2)
        self.assertEqual(first_ctx.orchestration_state.list_skills_calls, 1)
        self.assertEqual(second_ctx.orchestration_state.list_skills_calls, 1)


class TestToolRuntimeOrchestrationContext(unittest.TestCase):
    def test_audit_source_context_uses_runtime_options_and_resolved_files_only(self) -> None:
        from app.services.general_task_service import _build_tool_runtime_audit_source_context

        context = _build_tool_runtime_audit_source_context(
            {
                "_source": "default_agent_chat",
                "chat_session_id": "sess-safe",
                "current_user_message": "当前问题",
                "runtime_file_ids": ["evil-file"],
            },
            [{"file_id": "file-safe"}, {"file_id": "file-safe"}],
        )

        self.assertEqual(
            context,
            {
                "_source": "default_agent_chat",
                "chat_session_id": "sess-safe",
                "current_user_message": "当前问题",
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
