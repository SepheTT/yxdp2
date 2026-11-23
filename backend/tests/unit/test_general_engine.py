"""Tests for General Engine API + Service (PR5).

18 tests: T-G1..T-G18
"""
from __future__ import annotations

import json
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app


_TEST_USER_ID = "test-user"


def _mock_member():
    from app.schemas.auth import CurrentUser
    return CurrentUser(user_id=_TEST_USER_ID, role="member", display_name="Test", auth_method="test")


class _GeneralTestBase(unittest.TestCase):
    """Shared setup: TestClient + mock DB + feature flag on + auth override."""

    def setUp(self):
        self.client = TestClient(app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()
        from app.api.deps import get_db, get_current_user
        app.dependency_overrides[get_db] = lambda: self.mock_conn
        app.dependency_overrides[get_current_user] = _mock_member

    def tearDown(self):
        app.dependency_overrides.clear()


class TestPreLifespanWriteFence(unittest.TestCase):
    """The global app can be exercised before its lifespan is entered."""

    def test_post_does_not_query_uninitialized_write_fence(self):
        from app.api.deps import get_current_user, get_db

        client = TestClient(app, raise_server_exceptions=False)
        mock_conn = MagicMock()
        app.dependency_overrides[get_db] = lambda: mock_conn
        app.dependency_overrides[get_current_user] = _mock_member
        previous_startup_state = getattr(app.state, "startup_complete", False)
        app.state.startup_complete = False
        try:
            with patch("app.main.get_conn", side_effect=AssertionError("write fence queried before startup")):
                response = client.post("/api/v1/reviews", json={})
        finally:
            app.state.startup_complete = previous_startup_state
            app.dependency_overrides.clear()

        # The retired route is gone (404/405); a 500 would mean the write fence was queried before startup.
        self.assertIn(response.status_code, (404, 405))


# ─── API Tests ───────────────────────────────────────────────────────


class TestFeatureFlagOff(_GeneralTestBase):
    """T-G1: All general-tasks endpoints return 404 when feature flag is off."""

    @patch("app.api.v1.general_tasks.get_settings")
    def test_feature_flag_off_returns_404(self, mock_settings):
        mock_settings.return_value.feature_general_engine = False

        resp = self.client.post("/api/v1/general-tasks", json={"skill_id": "sk-1", "input_text": "test"})
        self.assertEqual(resp.status_code, 404)
        self.assertIn("disabled", resp.json()["detail"])

        resp = self.client.get("/api/v1/general-tasks/run-1")
        self.assertEqual(resp.status_code, 404)


class TestCreateTaskValidation(_GeneralTestBase):
    """T-G2..T-G5: Validation chain gates."""

    @patch("app.api.v1.general_tasks.get_settings")
    @patch("app.api.v1.general_tasks.create_general_task")
    def test_create_task_skill_not_found(self, mock_create, mock_settings):
        """T-G2: skill_id not found -> 404."""
        mock_settings.return_value.feature_general_engine = True
        mock_create.side_effect = ValueError("skill not found: sk-bad")

        resp = self.client.post("/api/v1/general-tasks", json={"skill_id": "sk-bad", "input_text": "test"})
        self.assertEqual(resp.status_code, 404)

    @patch("app.api.v1.general_tasks.get_settings")
    @patch("app.api.v1.general_tasks.create_general_task")
    def test_create_task_wrong_profile(self, mock_create, mock_settings):
        """T-G3: skill exists but not general_flexible -> 422."""
        mock_settings.return_value.feature_general_engine = True
        mock_create.side_effect = ValueError("skill is not a general_flexible skill")

        resp = self.client.post("/api/v1/general-tasks", json={"skill_id": "sk-med", "input_text": "test"})
        self.assertEqual(resp.status_code, 422)

    @patch("app.api.v1.general_tasks.get_settings")
    @patch("app.api.v1.general_tasks.create_general_task")
    def test_create_task_not_installed(self, mock_create, mock_settings):
        """T-G4: skill correct but not installed -> 422."""
        mock_settings.return_value.feature_general_engine = True
        mock_create.side_effect = ValueError("skill not installed")

        resp = self.client.post("/api/v1/general-tasks", json={"skill_id": "sk-1", "input_text": "test"})
        self.assertEqual(resp.status_code, 422)

    @patch("app.api.v1.general_tasks.get_settings")
    @patch("app.api.v1.general_tasks.create_general_task")
    def test_create_task_no_published_version(self, mock_create, mock_settings):
        """T-G5: installed but no published version -> 422."""
        mock_settings.return_value.feature_general_engine = True
        mock_create.side_effect = ValueError("skill has no published version")

        resp = self.client.post("/api/v1/general-tasks", json={"skill_id": "sk-1", "input_text": "test"})
        self.assertEqual(resp.status_code, 422)


class TestFileRoleContext(unittest.TestCase):
    @patch("app.services.library_file_service._visibility_where", return_value=("TRUE", []))
    @patch("app.core.database.fetch_all")
    def test_system_owned_data_tables_are_visible_to_authorized_skill_runs(self, mock_fetch_all, _mock_vis):
        from app.services.general_task_service import _build_file_role_context

        mock_fetch_all.side_effect = [[], []]

        _build_file_role_context(MagicMock(), "skill-1", user_id="user-1", is_admin=False)

        data_table_sql = mock_fetch_all.call_args_list[1].args[1]
        self.assertIn("owner_user_id = %s", data_table_sql)
        self.assertIn("owner_user_id = 'system'", data_table_sql)


class TestCreateTaskSuccess(_GeneralTestBase):
    """T-G6: Successful task creation returns 3-field response."""

    @patch("app.api.v1.general_tasks.get_settings")
    @patch("app.api.v1.general_tasks.create_general_task")
    def test_create_task_success(self, mock_create, mock_settings):
        mock_settings.return_value.feature_general_engine = True
        mock_create.return_value = {
            "run_id": "run-1",
            "status": "queued",
            "engine_profile": "general_flexible",
        }

        resp = self.client.post("/api/v1/general-tasks", json={"skill_id": "sk-1", "input_text": "hello"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["deprecation"], "true")
        self.assertEqual(resp.headers["link"], '</api/v1/skill-runs>; rel="successor-version"')
        data = resp.json()
        self.assertTrue(data["success"])
        self.assertEqual(data["data"]["run_id"], "run-1")
        self.assertEqual(data["data"]["status"], "queued")
        self.assertEqual(data["data"]["engine_profile"], "general_flexible")

    @patch("app.api.v1.general_tasks.get_settings")
    @patch("app.api.v1.general_tasks.create_general_task")
    def test_create_task_returns_503_during_maintenance(self, mock_create, mock_settings):
        mock_settings.return_value.feature_general_engine = True
        mock_create.side_effect = ValueError("SERVICE_UNAVAILABLE")

        resp = self.client.post("/api/v1/general-tasks", json={"skill_id": "sk-1", "input_text": "hello"})

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["detail"]["error"], "skill_runs_create_disabled")


class TestGetTask(_GeneralTestBase):
    """T-G7, T-G8: GET endpoint tests."""

    @patch("app.api.v1.general_tasks.get_settings")
    @patch("app.services.object_access_policy.check_object_read_access", return_value="not_found")
    @patch("app.api.v1.general_tasks.get_general_task")
    def test_get_task_not_found(self, mock_get, mock_acl, mock_settings):
        """T-G7: nonexistent run_id -> 404."""
        mock_settings.return_value.feature_general_engine = True
        mock_get.return_value = None

        resp = self.client.get("/api/v1/general-tasks/run-nope")
        self.assertEqual(resp.status_code, 404)

    @patch("app.api.v1.general_tasks.get_settings")
    @patch("app.services.object_access_policy.check_object_read_access", return_value=None)
    @patch("app.api.v1.general_tasks.get_general_task")
    def test_get_task_success(self, mock_get, mock_acl, mock_settings):
        """T-G8: existing run_id -> full detail response."""
        mock_settings.return_value.feature_general_engine = True
        mock_get.return_value = {
            "run_id": "run-1",
            "skill_id": "sk-1",
            "user_id": _TEST_USER_ID,
            "status": "success",
            "engine_profile": "general_flexible",
            "output": "result text",
            "events": [{"payload": {"raw": "synthetic diagnostics"}}],
            "trace": {"steps": []},
            "output_file": {"file_id": "f", "storage_key": "internal/path"},
            "error": None,
            "started_at": "2026-03-01T00:00:00Z",
            "ended_at": "2026-03-01T00:00:01Z",
            "duration_ms": 1000,
            "created_at": "2026-03-01T00:00:00Z",
        }

        resp = self.client.get("/api/v1/general-tasks/run-1")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["deprecation"], "true")
        self.assertEqual(resp.headers["link"], '</api/v1/skill-runs>; rel="successor-version"')
        data = resp.json()["data"]
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["output"], "result text")
        self.assertEqual(data["engine_profile"], "general_flexible")
        self.assertNotIn("events", data)
        self.assertNotIn("trace", data)
        self.assertEqual(data["output_file"], {"file_id": "f"})


# ─── Service Tests ───────────────────────────────────────────────────


class TestBuildSystemPrompt(unittest.TestCase):
    """T-G9, T-G10: _build_system_prompt logic."""

    @patch("app.services.general_task_service._read_skill_md_file_safe")
    def test_build_system_prompt_prefers_skill_md_file_id(self, mock_read):
        """Storage-backed markdown should beat clinical_intent fallback."""
        from app.services.general_task_service import _build_system_prompt

        mock_read.return_value = "# Prompt from file"
        version = {
            "clinical_intent": "You are a pharmacy assistant.",
            "skill_md_file_id": "file-skill-md-1",
            "skill_md_path": "/tmp/legacy.md",
        }
        result = _build_system_prompt(version, conn=MagicMock())
        self.assertEqual(result.split("\n\n【平台资料判断边界】", 1)[0], "# Prompt from file")
        mock_read.assert_called_once()

    def test_build_system_prompt_from_clinical_intent(self):
        """T-G9: version has clinical_intent -> uses it."""
        from app.services.general_task_service import _build_system_prompt

        version = {"clinical_intent": "You are a pharmacy assistant.", "skill_md_path": None}
        result = _build_system_prompt(version)
        self.assertEqual(result.split("\n\n【平台资料判断边界】", 1)[0], "You are a pharmacy assistant.")

    def test_build_system_prompt_fallback(self):
        """T-G10: no clinical_intent, no skill_md_path -> fallback."""
        from app.services.general_task_service import _build_system_prompt

        version = {"clinical_intent": None, "skill_md_path": None}
        result = _build_system_prompt(version)
        self.assertEqual(result.split("\n\n【平台资料判断边界】", 1)[0], "You are a helpful assistant.")


class TestCallLlmRaw(unittest.TestCase):
    """T-G11: _call_llm_raw mock mode."""

    @patch("app.services.general_task_service.get_settings")
    def test_call_llm_raw_mock_mode(self, mock_settings):
        """T-G11: mock mode returns deterministic response."""
        from app.services.general_task_service import _call_llm_raw

        mock_settings.return_value.llm_enabled = True
        mock_settings.return_value.llm_mock_mode = True
        mock_settings.return_value.llm_api_key = "key"

        result = _call_llm_raw("system prompt", "user question")
        self.assertIn("[mock]", result)
        self.assertIn("user question", result)

    def test_strip_internal_tool_markup_removes_fullwidth_dsml_blocks(self):
        from app.llm.output_sanitizer import strip_internal_tool_markup

        complete = (
            "真实前文\n"
            '<｜｜DSML｜｜tool_calls>\n'
            '<｜｜DSML｜｜invoke name="execute_command">\n'
            '<｜｜DSML｜｜parameter name="command" string="true">python3 -c "print(1)"</｜｜DSML｜｜parameter>\n'
            '</｜｜DSML｜｜invoke>\n'
            '</｜｜DSML｜｜tool_calls>\n'
            "真实后文"
        )
        incomplete = (
            "保留这段\n"
            '<｜｜DSML｜｜tool_calls>\n'
            '<｜｜DSML｜｜invoke name="execute_command">\n'
            '<｜｜DSML｜｜parameter name="command">rm -rf /never-run'
        )

        self.assertEqual(strip_internal_tool_markup(complete), "真实前文\n\n真实后文")
        self.assertEqual(strip_internal_tool_markup(incomplete), "保留这段\n")

    def test_strip_internal_tool_markup_removes_dsml_calls_wrapper_variants(self):
        from app.llm.output_sanitizer import strip_internal_tool_markup
        from app.services.general_agent_runtime_service import _extract_code_block

        dsml = (
            '<｜｜DSML｜｜ calls>\n'
            '<｜｜DSML｜｜ invoke name="bash">\n'
            '<｜｜DSML｜｜ parameter name="command" string="true">cat /skill/references/a.md</｜｜DSML｜｜ parameter>\n'
            '</｜｜DSML｜｜ invoke>\n'
            '</｜｜DSML｜｜ calls>'
        )
        self.assertEqual(strip_internal_tool_markup(dsml).strip(), "")
        self.assertEqual(strip_internal_tool_markup(dsml.replace(" calls", "function_calls")).strip(), "")
        mixed = '```python\nprint(1)\n```\n' + dsml
        cleaned = strip_internal_tool_markup(mixed)
        self.assertNotIn("DSML", cleaned)
        self.assertIsNotNone(_extract_code_block(cleaned))

    def test_strip_internal_tool_markup_preserves_ordinary_chinese_and_code(self):
        from app.llm.output_sanitizer import strip_internal_tool_markup

        text = '普通中文｜分隔符\n```python\nprint("合法代码")\n```\nDSML 是一个普通缩写。'
        self.assertEqual(strip_internal_tool_markup(text), text)


class TestRuntimeResultStatusConvergence(unittest.TestCase):
    def test_deep_agent_failed_result_is_not_mapped_to_success(self):
        from app.services.general_task_service import _runtime_result_terminal_status

        self.assertEqual(
            _runtime_result_terminal_status({"status": "failed", "error": "child failed"}),
            "failed",
        )
        self.assertEqual(
            _runtime_result_terminal_status({"status": "cancelled"}),
            "cancelled",
        )
        self.assertEqual(
            _runtime_result_terminal_status({"output": "ok"}),
            "success",
        )

    def test_sync_deep_agent_failed_result_persists_failed_not_success(self):
        from app.services import general_task_service as gts

        conn = MagicMock()
        version = {
            "skill_id": "skill-1",
            "skill_version_id": "version-1",
            "runtime_mode": "deep_agent",
            "runtime_status": "ready",
            "bundle_root_path": "/bundle",
        }

        def fake_fetch_one(_conn, query, _params=None):
            if "SELECT 1 FROM skill_data_tables" in query:
                return None
            if "SELECT run_id FROM general_runs" in query:
                return None
            if "SELECT status, cancel_requested_at" in query:
                return {"status": "running", "cancel_requested_at": None}
            if "SET status = 'failed'" in query:
                return {"run_id": "run-failed"}
            return None

        with patch.object(gts, "_ensure_skill_runs_create_accept"), \
             patch.object(gts, "_enrich_version_with_skill_metadata", return_value=version), \
             patch.object(gts, "_validate_launch_contract_runtime_files"), \
             patch("app.services.general_agent_runtime_service.resolve_bound_files", return_value=[]), \
             patch.object(gts, "_build_file_role_context", return_value={"system": "", "data": ""}), \
             patch.object(gts, "_execute_deep_agent", return_value={
                 "status": "failed",
                 "error": "child_skill_failed",
                 "output": "deterministic failure",
                 "artifacts": [],
                 "warnings": [],
                 "trace": {"terminal_result": {"status": "failed"}},
             }), \
             patch.object(gts, "fetch_one", side_effect=fake_fetch_one) as fetch_one, \
             patch.object(gts, "execute"), \
             patch.object(gts, "append_general_run_event"):
            with self.assertRaises(gts._RecordedRunError):
                gts.run_skill_sync(
                    conn,
                    skill_id="skill-1",
                    version=version,
                    input_text="run",
                    lifecycle_enforcement="allow_non_active",
                    run_purpose="eval",
                    run_id_override="run-failed",
                )

        update_queries = [
            call.args[1]
            for call in fetch_one.call_args_list
            if "UPDATE general_runs" in call.args[1]
        ]
        self.assertTrue(any("SET status = 'failed'" in query for query in update_queries))
        self.assertFalse(any("SET status = 'success'" in query for query in update_queries))

    def test_sync_unresolved_execution_error_exception_persists_failed(self):
        from app.services import general_task_service as gts
        from app.services.general_agent_runtime_service import DeepAgentError

        conn = MagicMock()
        version = {
            "skill_id": "skill-1",
            "skill_version_id": "version-1",
            "runtime_mode": "deep_agent",
            "runtime_status": "ready",
            "bundle_root_path": "/bundle",
        }
        runtime_error = DeepAgentError(
            "execution_failed_without_successful_recovery",
            partial_trace={
                "steps": [
                    {
                        "tool": "execute",
                        "exit_code": 7,
                        "stderr_excerpt": "RuntimeError: boom",
                    },
                    {
                        "tool": "execution_error_terminal",
                        "trigger": "plain_text_after_execution_error",
                    },
                ]
            },
        )

        def fake_fetch_one(_conn, query, _params=None):
            if "SELECT 1 FROM skill_data_tables" in query:
                return None
            if "SELECT run_id FROM general_runs" in query:
                return None
            if "SET status = 'failed'" in query:
                return {"run_id": "run-unresolved-error"}
            return None

        with patch.object(gts, "_ensure_skill_runs_create_accept"), \
             patch.object(gts, "_enrich_version_with_skill_metadata", return_value=version), \
             patch.object(gts, "_validate_launch_contract_runtime_files"), \
             patch("app.services.general_agent_runtime_service.resolve_bound_files", return_value=[]), \
             patch.object(gts, "_build_file_role_context", return_value={"system": "", "data": ""}), \
             patch.object(gts, "_execute_deep_agent", side_effect=runtime_error), \
             patch.object(gts, "fetch_one", side_effect=fake_fetch_one) as fetch_one, \
             patch.object(gts, "execute"), \
             patch.object(gts, "append_general_run_event") as append_event:
            with self.assertRaises(DeepAgentError) as ctx:
                gts.run_skill_sync(
                    conn,
                    skill_id="skill-1",
                    version=version,
                    input_text="run",
                    lifecycle_enforcement="allow_non_active",
                    run_purpose="eval",
                    run_id_override="run-unresolved-error",
                )

        self.assertEqual(str(ctx.exception), "execution_failed_without_successful_recovery")
        self.assertEqual(ctx.exception.run_id, "run-unresolved-error")
        update_queries = [
            call.args[1]
            for call in fetch_one.call_args_list
            if "UPDATE general_runs" in call.args[1]
        ]
        self.assertTrue(any("SET status = 'failed'" in query for query in update_queries))
        self.assertFalse(any("SET status = 'success'" in query for query in update_queries))
        self.assertTrue(any(
            call.kwargs.get("event_type") == "failed"
            for call in append_event.call_args_list
        ))


class TestMaintenanceGate(unittest.TestCase):

    @patch("app.services.general_task_service.get_settings")
    def test_create_general_task_rejects_when_maintenance_disabled(self, mock_settings):
        from app.services.general_task_service import create_general_task

        mock_settings.return_value.skill_runs_create_accept = False

        with self.assertRaises(ValueError) as ctx:
            create_general_task(MagicMock(), {"skill_id": "sk-1", "input_text": "hello"})

        self.assertEqual(str(ctx.exception), "SERVICE_UNAVAILABLE")

    @patch("app.services.general_task_service.get_settings")
    def test_run_skill_sync_rejects_when_maintenance_disabled(self, mock_settings):
        from app.services.general_task_service import run_skill_sync

        mock_settings.return_value.skill_runs_create_accept = False

        with self.assertRaises(ValueError) as ctx:
            run_skill_sync(
                MagicMock(),
                skill_id="skill-1",
                version={"skill_version_id": "ver-1", "runtime_mode": "default"},
                input_text="hello",
                lifecycle_enforcement="allow_non_active",
                run_purpose="eval",
                user_id="user-1",
            )

        self.assertEqual(str(ctx.exception), "SERVICE_UNAVAILABLE")


class TestRuntimeFileLaunchContractGate(unittest.TestCase):
    def _launch_error(self):
        from app.services.launch_input_validator import LaunchInputValidationError

        return LaunchInputValidationError(
            422,
            {
                "error": "files_required",
                "message": "This skill requires uploaded input files before it can run.",
            },
        )

    @patch("app.services.general_task_service.get_settings")
    def test_create_general_task_validates_launch_contract_before_queueing(self, mock_settings):
        from app.services import general_task_service as gts
        from app.services.launch_input_validator import LaunchInputValidationError

        mock_settings.return_value = SimpleNamespace(skill_runs_create_accept=True)
        skill = {
            "skill_id": "skill-1",
            "status": "published",
            "archived_at": None,
            "execution_profile": "general_flexible",
            "owner_user_id": "user-1",
            "updated_by": "user-1",
            "visibility_scope": "user",
        }
        version = {
            "skill_version_id": "ver-1",
            "runtime_mode": "default",
            "launch_contract_json": '{"mode":"job","result_surface":"artifact_preview","runner_scope":"general","requires_upload":true,"accepts_file_types":["xlsx"],"max_files_per_run":1,"max_file_size_mb":50}',
        }
        with patch.object(gts, "fetch_all", return_value=[]), \
                patch.object(gts, "fetch_one", side_effect=[skill, version]), \
                patch.object(gts, "_validate_launch_contract_runtime_files", side_effect=self._launch_error()) as mock_validate, \
                patch.object(gts, "execute") as mock_execute:
            with self.assertRaises(LaunchInputValidationError):
                gts.create_general_task(
                    MagicMock(),
                    {"skill_id": "skill-1", "input_text": "run", "input_files": []},
                    user_id="user-1",
                )

        mock_validate.assert_called_once()
        mock_execute.assert_not_called()

    @patch("app.services.general_task_service.get_settings")
    def test_run_skill_sync_validates_launch_contract_before_execution(self, mock_settings):
        from app.services import general_task_service as gts
        from app.services.launch_input_validator import LaunchInputValidationError

        mock_settings.return_value = SimpleNamespace(skill_runs_create_accept=True)
        version = {
            "skill_version_id": "ver-1",
            "skill_id": "skill-1",
            "runtime_mode": "default",
            "launch_contract_json": '{"mode":"job","result_surface":"artifact_preview","runner_scope":"general","requires_upload":true,"accepts_file_types":["xlsx"],"max_files_per_run":1,"max_file_size_mb":50}',
        }
        with patch.object(gts, "_enrich_version_with_skill_metadata", side_effect=lambda conn, version, **kw: version), \
                patch.object(gts, "_validate_launch_contract_runtime_files", side_effect=self._launch_error()) as mock_validate, \
                patch.object(gts, "execute") as mock_execute:
            with self.assertRaises(LaunchInputValidationError):
                gts.run_skill_sync(
                    MagicMock(),
                    skill_id="skill-1",
                    version=version,
                    input_text="run",
                    lifecycle_enforcement="allow_non_active",
                    run_purpose="eval",
                    user_id="user-1",
                )

        mock_validate.assert_called_once()
        mock_execute.assert_not_called()


class TestDefaultToolLoop(unittest.TestCase):
    def test_build_skill_runtime_tools_exposes_sql_and_kb_tools(self):
        from app.services.general_task_service import _build_skill_runtime_tools

        conn = MagicMock()
        with patch(
            "app.services.data_table_service.list_skill_data_tables",
            return_value=[
                {
                    "pg_table_name": "sdt_demo",
                    "original_name": "demo.csv",
                    "column_names": ["name"],
                    "row_count": 3,
                }
            ],
        ), patch(
            "app.services.kb_service.list_bound_doc_ids_for_skills",
            return_value=["doc-1"],
        ), patch(
            "app.services.library_access_service.resolve_readable_doc_ids_for_skill",
            return_value=["doc-1"],
        ):
            tools, executors, lr_trace = _build_skill_runtime_tools(conn, "skill-1")

        tool_names = {tool["function"]["name"] for tool in tools}
        self.assertEqual(tool_names, {"query_data_table", "search_skill_kb"})
        self.assertIn("query_data_table", executors)
        self.assertIn("search_skill_kb", executors)
        self.assertEqual(lr_trace, [])

    @patch("app.services.general_task_service.require_local_path", return_value=Path("/resolved/case.pdf"))
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.data_table_service.list_skill_data_tables", return_value=[])
    @patch("app.services.kb_service.list_bound_doc_ids_for_skills", return_value=[])
    def test_read_uploaded_file_treats_storage_key_pdf_as_pdf(
        self,
        _mock_bound,
        _mock_tables,
        mock_fetch_one,
        mock_require_local_path,
    ):
        from app.services.general_task_service import _build_skill_runtime_tools

        conn = MagicMock()
        mock_fetch_one.side_effect = [
            None,
            {"inline_context": "cached pdf text"},
        ]

        with patch("app.services.ingest_service.extract_inline_context") as mock_extract:
            _, executors, _ = _build_skill_runtime_tools(
                conn,
                "skill-1",
                runtime_files=[{
                    "file_id": "f1",
                    "original_name": None,
                    "storage_backend": "local",
                    "storage_key": "uploads/case.pdf",
                    "stored_path": None,
                }],
            )
            result = json.loads(executors["read_uploaded_file"]({"file_id": "f1"}))

        self.assertEqual(result["source"], "inline_stored")
        self.assertEqual(result["content"], "cached pdf text")
        mock_require_local_path.assert_not_called()
        mock_extract.assert_not_called()

    @patch("app.services.general_task_service.require_local_path")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.data_table_service.list_skill_data_tables", return_value=[])
    @patch("app.services.kb_service.list_bound_doc_ids_for_skills", return_value=[])
    def test_read_uploaded_file_degraded_never_falls_back_to_raw_pdf(
        self,
        _mock_bound,
        _mock_tables,
        mock_fetch_one,
        mock_require_local_path,
    ):
        from app.services.general_task_service import _build_skill_runtime_tools

        mock_fetch_one.return_value = {"doc_id": "doc-1", "is_searchable": True}
        with patch(
            "app.services.document_table_page_safety_service.read_degraded_safe_text",
            return_value={
                "state": "degraded",
                "content": "SAFE_ALPHA",
                "warnings": [{"code": "table_pages_excluded", "excluded_page_numbers": [2]}],
            },
        ):
            _, executors, _ = _build_skill_runtime_tools(
                MagicMock(),
                "skill-1",
                runtime_files=[{
                    "file_id": "f1",
                    "original_name": "case.pdf",
                    "storage_backend": "local",
                    "storage_key": "uploads/case.pdf",
                }],
            )
            result = json.loads(executors["read_uploaded_file"]({"file_id": "f1"}))

        self.assertEqual(result["content"], "SAFE_ALPHA")
        self.assertEqual(result["warnings"][0]["excluded_page_numbers"], [2])
        mock_require_local_path.assert_not_called()

    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.data_table_service.list_skill_data_tables", return_value=[])
    @patch("app.services.kb_service.list_bound_doc_ids_for_skills", return_value=[])
    def test_read_uploaded_file_returns_structured_error_when_non_pdf_is_strict_incompatible(
        self,
        _mock_bound,
        _mock_tables,
        mock_fetch_one,
    ):
        from app.core.storage import FileResolverError
        from app.services.general_task_service import _build_skill_runtime_tools

        conn = MagicMock()
        mock_fetch_one.return_value = None

        with patch(
            "app.services.general_task_service.require_local_path",
            side_effect=FileResolverError("STRICT_MODE_REQUIRES_STORAGE_KEY"),
        ):
            _, executors, _ = _build_skill_runtime_tools(
                conn,
                "skill-1",
                runtime_files=[{
                    "file_id": "f2",
                    "original_name": "notes.txt",
                    "storage_backend": "local",
                    "storage_key": None,
                    "stored_path": "/old/storage/uploads/notes.txt",
                }],
            )
            result = json.loads(executors["read_uploaded_file"]({"file_id": "f2"}))

        self.assertEqual(result["error"], "文件不可读")
        self.assertEqual(result["code"], "STRICT_MODE_REQUIRES_STORAGE_KEY")
        self.assertEqual(result["file_id"], "f2")

    def test_execute_default_tool_loop_preserves_tool_results_for_final_answer(self):
        from app.services.general_task_service import _execute_default

        calls: list[tuple[list[dict], list[dict]]] = []

        def _mock_llm(messages, tools, **_kwargs):
            calls.append((messages, tools))
            if len(calls) == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "function": {
                                "name": "query_data_table",
                                "arguments": json.dumps({"sql": "SELECT * FROM sdt_demo"}, ensure_ascii=False),
                            },
                        }
                    ],
                }
            return {"content": "最终答案", "tool_calls": None}

        with patch("app.services.general_task_service._call_llm_with_tools", side_effect=_mock_llm):
            result = _execute_default(
                {"logic_notes": "你是助手", "skill_md_path": None},
                "查询数据",
                tools=[{"type": "function", "function": {"name": "query_data_table"}}],
                tool_executors={
                    "query_data_table": lambda args, _run_id=None: json.dumps(
                        {"success": True, "rows": [{"name": "张三"}], "row_count": 1},
                        ensure_ascii=False,
                    )
                },
                run_id="run-1",
            )

        self.assertEqual(result["output"], "最终答案")
        self.assertEqual(len(calls), 2)
        second_messages = calls[1][0]
        self.assertTrue(
            any(
                msg.get("role") == "tool" and "张三" in msg.get("content", "")
                for msg in second_messages
            )
        )

    def test_execute_default_recovers_without_replaying_bad_tool_json(self):
        from app.services.general_task_service import _execute_default

        calls: list[list[dict]] = []
        executed_args: list[dict] = []

        def _mock_llm(messages, tools, **_kwargs):
            calls.append(deepcopy(messages))
            if len(calls) == 1:
                return {
                    "content": "正在准备查询",
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "function": {
                                "name": "query_data_table",
                                "arguments": "{bad json",
                            },
                        }
                    ],
                }
            if len(calls) == 2:
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-2",
                            "function": {
                                "name": "query_data_table",
                                "arguments": json.dumps({"sql": "SELECT 1"}),
                            },
                        }
                    ],
                }
            return {"content": "done", "tool_calls": None}

        with patch("app.services.general_task_service._call_llm_with_tools", side_effect=_mock_llm):
            result = _execute_default(
                {"logic_notes": "你是助手", "skill_md_path": None},
                "查询数据",
                tools=[{"type": "function", "function": {"name": "query_data_table"}}],
                tool_executors={
                    "query_data_table": lambda args, _run_id=None: (
                        executed_args.append(args) or json.dumps({"ok": True})
                    )
                },
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual(executed_args, [{"sql": "SELECT 1"}])
        self.assertEqual(len(calls), 3)
        self.assertFalse(any(msg.get("tool_calls") for msg in calls[1]))
        self.assertFalse(any(msg.get("role") == "tool" for msg in calls[1]))
        self.assertTrue(
            any(msg.get("role") == "assistant" and msg.get("content") == "正在准备查询" for msg in calls[1])
        )
        self.assertTrue(
            any(msg.get("role") == "user" and "不要重复上一轮的损坏参数" in msg.get("content", "") for msg in calls[1])
        )
        self.assertIn("tool_call_protocol_recovered", result["warnings"])
        self.assertEqual(
            [event["event"] for event in result["trace"]["tool_call_protocol"]],
            [
                "tool_call_protocol_error",
                "tool_call_protocol_retry",
                "tool_call_protocol_recovered",
            ],
        )

    def test_execute_default_rejects_entire_batch_when_one_call_is_invalid(self):
        from app.services.general_task_service import _execute_default

        executor = MagicMock(return_value=json.dumps({"ok": True}))
        responses = [
            {
                "content": "",
                "tool_calls": [
                    {"id": "good", "function": {"name": "task_list", "arguments": "{}"}},
                    {"id": "bad", "function": {"name": "task_list", "arguments": "{bad"}},
                ],
            },
            {"content": "done", "tool_calls": None},
        ]

        with patch("app.services.general_task_service._call_llm_with_tools", side_effect=responses):
            result = _execute_default(
                {"logic_notes": "你是助手", "skill_md_path": None},
                "list",
                tools=[{"type": "function", "function": {"name": "task_list"}}],
                tool_executors={"task_list": executor},
            )

        self.assertEqual(result["output"], "done")
        executor.assert_not_called()
        self.assertIn("tool_call_protocol_recovered", result["warnings"])

    def test_execute_default_canonicalizes_empty_zero_arg_call_in_history(self):
        from app.services.general_task_service import _execute_default

        calls: list[list[dict]] = []
        executed_args: list[dict] = []

        def _mock_llm(messages, tools, **_kwargs):
            calls.append(deepcopy(messages))
            if len(calls) == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "call-list", "function": {"name": "task_list", "arguments": ""}}
                    ],
                }
            return {"content": "done", "tool_calls": None}

        with patch("app.services.general_task_service._call_llm_with_tools", side_effect=_mock_llm):
            result = _execute_default(
                {"logic_notes": "你是助手", "skill_md_path": None},
                "list",
                tools=[{"type": "function", "function": {"name": "task_list"}}],
                tool_executors={
                    "task_list": lambda args, _run_id=None: (
                        executed_args.append(args) or json.dumps({"ok": True})
                    )
                },
            )

        self.assertEqual(result["output"], "done")
        self.assertEqual(executed_args, [{}])
        assistant_call = next(msg for msg in calls[1] if msg.get("tool_calls"))
        self.assertEqual(assistant_call["tool_calls"][0]["function"]["arguments"], "{}")

    def test_execute_default_protocol_exhaustion_is_typed_and_has_no_tool_side_effect(self):
        from app.services.general_task_service import _execute_default
        from app.services.tool_call_protocol import ToolCallProtocolExhaustedError

        executor = MagicMock()
        calls: list[list[dict]] = []

        def _mock_llm(messages, tools, **_kwargs):
            calls.append(deepcopy(messages))
            return {
                "content": "",
                "tool_calls": [
                    {"id": f"bad-{len(calls)}", "function": {"name": "task_list", "arguments": "{bad"}}
                ],
            }

        with patch("app.services.general_task_service._call_llm_with_tools", side_effect=_mock_llm):
            with self.assertRaises(ToolCallProtocolExhaustedError) as ctx:
                _execute_default(
                    {"logic_notes": "你是助手", "skill_md_path": None},
                    "list",
                    tools=[{"type": "function", "function": {"name": "task_list"}}],
                    tool_executors={"task_list": executor},
                )

        self.assertEqual(len(calls), 3)
        executor.assert_not_called()
        self.assertEqual(ctx.exception.code, "tool_call_protocol_exhausted")
        self.assertEqual(ctx.exception.error_stage, "execution")
        self.assertIn("protocol_events", ctx.exception.partial_trace)
        for retry_messages in calls[1:]:
            self.assertFalse(any(msg.get("tool_calls") for msg in retry_messages))
            self.assertFalse(any(msg.get("role") == "tool" for msg in retry_messages))


class TestToolCallProtocolFailurePropagation(unittest.TestCase):
    def test_sync_protocol_exhaustion_persists_failed_terminal_state(self):
        from app.services.general_task_service import run_skill_sync
        from app.services.tool_call_protocol import ToolCallProtocolExhaustedError

        failure = ToolCallProtocolExhaustedError(
            "tool_call_protocol_exhausted",
            partial_trace={"protocol_events": [{"event": "tool_call_protocol_exhausted"}]},
        )
        conn = MagicMock()
        version = {
            "skill_id": "skill-1",
            "skill_version_id": "version-1",
            "runtime_mode": "default",
            "logic_notes": "prompt",
            "skill_md_path": None,
        }

        with patch("app.services.general_task_service._ensure_skill_runs_create_accept"), \
             patch("app.services.general_task_service._enrich_version_with_skill_metadata", return_value=version), \
             patch("app.services.general_task_service._validate_launch_contract_runtime_files"), \
             patch("app.services.general_task_service._build_file_role_context", return_value={"system": "", "data": ""}), \
             patch("app.services.general_task_service._build_skill_runtime_tools", return_value=([], {}, [])), \
             patch("app.services.general_task_service._execute_default", side_effect=failure), \
             patch("app.services.general_task_service.fetch_one", side_effect=[None, {"run_id": "run-protocol"}]) as fetch_one, \
             patch("app.services.general_task_service.execute"), \
             patch("app.services.general_task_service.append_general_run_event") as append_event, \
             patch("app.services.general_task_service.build_general_run_trace_payload", return_value={"error_stage": "execution"}):
            with self.assertRaises(ToolCallProtocolExhaustedError):
                run_skill_sync(
                    conn,
                    skill_id="skill-1",
                    version=version,
                    input_text="test",
                    lifecycle_enforcement="allow_non_active",
                    run_purpose="eval",
                    run_id_override="run-protocol",
                )

        failed_updates = [call for call in fetch_one.call_args_list if "SET status = 'failed'" in call.args[1]]
        self.assertEqual(len(failed_updates), 1)
        self.assertEqual(failed_updates[0].args[2][3], "execution")
        failed_events = [
            call for call in append_event.call_args_list
            if call.kwargs.get("event_type") == "failed"
        ]
        self.assertEqual(len(failed_events), 1)

    def test_async_protocol_exhaustion_persists_failed_terminal_state(self):
        from app.services.general_task_service import _run_task
        from app.services.tool_call_protocol import ToolCallProtocolExhaustedError

        failure = ToolCallProtocolExhaustedError(
            "tool_call_protocol_exhausted",
            partial_trace={"protocol_events": [{"event": "tool_call_protocol_exhausted"}]},
        )
        conn = MagicMock()
        conn_context = MagicMock()
        conn_context.__enter__.return_value = conn
        conn_context.__exit__.return_value = False
        run_row = {
            "bound_files_snapshot_json": None,
            "input_files_json": None,
            "user_id": "user-1",
            "caller_is_admin": 0,
            "department_id": None,
            "file_role_context_snapshot": json.dumps({"system": "", "data": ""}),
            "run_purpose": "eval",
            "external_run_id": None,
            "runtime_origin": "internal",
            "skill_status": "draft",
            "skill_archived_at": None,
        }
        version = {
            "skill_id": "skill-1",
            "skill_version_id": "version-1",
            "runtime_mode": "default",
        }

        with patch("app.services.general_task_service.get_conn", return_value=conn_context), \
             patch("app.services.general_task_service._enrich_version_with_skill_metadata", return_value=version), \
             patch("app.services.general_task_service._build_skill_runtime_tools", return_value=([], {}, [])), \
             patch("app.services.general_task_service._execute_default", side_effect=failure), \
             patch(
                 "app.services.general_task_service.fetch_one",
                 side_effect=[{"run_id": "run-protocol"}, run_row, {"run_id": "run-protocol"}],
             ) as fetch_one, \
             patch("app.services.general_task_service.append_general_run_event") as append_event, \
             patch("app.services.general_task_service.build_general_run_trace_payload", return_value={"error_stage": "execution"}):
            _run_task("run-protocol", {"input_text": "test", "options": {}}, version)

        failed_updates = [call for call in fetch_one.call_args_list if "SET status = 'failed'" in call.args[1]]
        self.assertEqual(len(failed_updates), 1)
        self.assertEqual(failed_updates[0].args[2][2], "execution")
        failed_events = [
            call for call in append_event.call_args_list
            if call.kwargs.get("event_type") == "failed"
        ]
        self.assertEqual(len(failed_events), 1)

    def test_async_runtime_failed_result_persists_failed_not_success(self):
        from app.services.general_task_service import _run_task

        conn = MagicMock()
        conn_context = MagicMock()
        conn_context.__enter__.return_value = conn
        conn_context.__exit__.return_value = False
        run_row = {
            "bound_files_snapshot_json": None,
            "input_files_json": None,
            "user_id": "user-1",
            "caller_is_admin": 0,
            "department_id": None,
            "file_role_context_snapshot": json.dumps({"system": "", "data": ""}),
            "run_purpose": "eval",
            "external_run_id": None,
            "runtime_origin": "internal",
            "skill_status": "draft",
            "skill_archived_at": None,
        }
        version = {
            "skill_id": "skill-1",
            "skill_version_id": "version-1",
            "runtime_mode": "default",
        }
        result = {
            "status": "failed",
            "error": "runtime failed",
            "output": "deterministic failure",
            "artifacts": [],
            "warnings": [],
            "trace": {"terminal_result": {"status": "failed"}},
        }

        with patch("app.services.general_task_service.get_conn", return_value=conn_context), \
             patch("app.services.general_task_service._enrich_version_with_skill_metadata", return_value=version), \
             patch("app.services.general_task_service._build_skill_runtime_tools", return_value=([], {}, [])), \
             patch("app.services.general_task_service._execute_default", return_value=result), \
             patch(
                 "app.services.general_task_service.fetch_one",
                 side_effect=[{"run_id": "run-failed"}, run_row, {"cancel_requested_at": None}, {"run_id": "run-failed"}],
             ) as fetch_one, \
             patch("app.services.general_task_service.append_general_run_event") as append_event:
            _run_task("run-failed", {"input_text": "test", "options": {}}, version)

        terminal_update = next(
            call for call in fetch_one.call_args_list
            if "SET status = %s" in call.args[1]
        )
        self.assertEqual(terminal_update.args[2][0], "failed")
        failed_events = [
            call for call in append_event.call_args_list
            if call.kwargs.get("event_type") == "failed"
        ]
        completed_events = [
            call for call in append_event.call_args_list
            if call.kwargs.get("event_type") == "completed"
        ]
        self.assertEqual(len(failed_events), 1)
        self.assertEqual(completed_events, [])


# ─── Regression Tests ────────────────────────────────────────────────


class TestMedicalReviewRetired(_GeneralTestBase):
    """T-G12: the retired POST /reviews create and batch routes are no longer registered."""

    def test_medical_review_create_and_batch_are_gone(self):
        for path, body in (("/api/v1/reviews", {}), ("/api/v1/reviews/batch", {"file_ids": [], "skill_ids": []})):
            with self.subTest(path=path):
                self.assertIn(self.client.post(path, json=body).status_code, (404, 405))




class TestCommitBeforeThread(unittest.TestCase):
    """T-G14: Verify persisted queued state is committed before thread submission."""

    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.uuid.uuid4", return_value="run-test")
    @patch("app.services.general_task_service.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.general_task_service.execute")
    def test_commit_before_thread(self, mock_execute, mock_fetch_one, mock_now, mock_uuid, mock_executor):
        """T-G14: run row + queued event commit together before _EXECUTOR.submit()."""
        from app.services.general_task_service import create_general_task

        skill = {"skill_id": "sk-1", "execution_profile": "general_flexible", "status": "published", "skill_name": "Test"}
        install = {"install_id": "inst-1"}
        version = {"skill_version_id": "v-1", "clinical_intent": "test", "skill_md_path": None, "created_at": "2026-03-01"}
        mock_fetch_one.side_effect = [skill, install, version]

        conn = MagicMock()
        call_order = []

        def record_run_write(_conn, sql, *args):
            if "INSERT INTO general_runs" in sql:
                call_order.append("run")

        def record_event_write(sql, *args):
            if "INSERT INTO general_run_events" in sql:
                self.assertEqual(args[0][2:4], ("queued", "queued"))
                call_order.append("queued_event")
            return MagicMock()

        mock_execute.side_effect = record_run_write
        conn.execute.side_effect = record_event_write
        conn.commit.side_effect = lambda: call_order.append("commit")
        mock_executor.submit.side_effect = lambda *a, **k: call_order.append("submit")

        create_general_task(conn, {"skill_id": "sk-1", "input_text": "hello"})

        # Composer plan §3.4 keeps launch persistence atomic, with no early commit.
        self.assertEqual(call_order, ["run", "queued_event", "commit", "submit"])

    @patch("app.services.general_task_service._build_file_role_context", return_value={"system": [], "data": [], "has_visible_samples": False})
    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.uuid.uuid4", return_value="run-event")
    @patch("app.services.general_task_service.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.general_task_service.execute")
    def test_clinical_event_runtime_adapter_is_accepted_by_general_engine(
        self,
        mock_execute,
        mock_fetch_one,
        _mock_now,
        _mock_uuid,
        mock_executor,
        _mock_context,
    ):
        from app.services.general_task_service import create_general_task

        skill = {
            "skill_id": "sk-event",
            "execution_profile": "medical_strict",
            "status": "published",
            "skill_name": "Clinical Event",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "updated_by": "system",
        }
        version = {
            "skill_version_id": "v-event",
            "clinical_intent": "event intent",
            "skill_md_path": None,
            "created_at": "2026-03-01",
            "runtime_mode": "default",
            "runtime_adapter": "clinical_event",
        }
        mock_fetch_one.side_effect = [skill, version]

        conn = MagicMock()
        with patch("app.services.general_task_service.fetch_all", return_value=[]):
            result = create_general_task(conn, {"skill_id": "sk-event", "input_text": "INR 升高"}, user_id="system")

        self.assertEqual(result["run_id"], "run-event")
        self.assertEqual(result["status"], "queued")
        insert_args = mock_execute.call_args_list[0].args[2]
        self.assertIn('"skill_version_id": "v-event"', insert_args[7])
        mock_executor.submit.assert_called_once()


class TestCallLlmRawUrlConstruction(unittest.TestCase):
    """T-G15: Local URL construction logic."""

    @patch("app.llm.registry_runtime.post_chat_completion")
    @patch("app.services.general_task_service.get_settings")
    def test_call_llm_raw_url_construction(self, mock_settings, mock_post_chat):
        """T-G15: URL normalization + current registry-runtime delegation."""
        from app.services.general_task_service import _call_llm_raw, _normalize_chat_url

        self.assertEqual(_normalize_chat_url("http://localhost:8000"), "http://localhost:8000/v1/chat/completions")
        self.assertEqual(_normalize_chat_url("http://localhost:8000/v1"), "http://localhost:8000/v1/chat/completions")
        self.assertEqual(_normalize_chat_url("http://localhost:8000/v1/chat/completions"), "http://localhost:8000/v1/chat/completions")
        self.assertEqual(_normalize_chat_url("http://localhost:8000/"), "http://localhost:8000/v1/chat/completions")

        # HTTP retries and provider payload transport are owned by registry_runtime;
        # this wrapper must delegate the current settings without rebuilding them.
        mock_settings.return_value.llm_enabled = True
        mock_settings.return_value.llm_mock_mode = False
        mock_settings.return_value.llm_api_key = "test-key"
        mock_settings.return_value.llm_temperature = 0.1
        mock_settings.return_value.llm_top_p = 0.8
        mock_settings.return_value.llm_max_tokens = 321
        mock_settings.return_value.llm_reasoning_split = True
        mock_post_chat.return_value = {"choices": [{"message": {"content": "ok"}}]}

        result = _call_llm_raw("system", "user")
        self.assertEqual(result, "ok")
        mock_post_chat.assert_called_once()
        call_kwargs = mock_post_chat.call_args.kwargs
        self.assertEqual(call_kwargs["task_name"], "general_task")
        self.assertEqual(call_kwargs["temperature"], 0.1)
        self.assertEqual(call_kwargs["max_tokens"], 321)
        self.assertEqual(call_kwargs["extra_payload"], {"top_p": 0.8})


class TestSkillMdPathTraversal(unittest.TestCase):
    """T-G16: Path traversal protection."""

    @patch("app.services.general_task_service.httpx.Client")
    @patch("app.services.general_task_service.get_settings")
    def test_call_llm_raw_messages_strips_internal_tool_markup_even_without_reasoning_split(
        self,
        mock_settings,
        mock_client_cls,
    ):
        from app.services.general_task_service import _call_llm_raw_messages

        mock_settings.return_value.llm_enabled = True
        mock_settings.return_value.llm_mock_mode = False
        mock_settings.return_value.llm_api_key = "test-key"
        mock_settings.return_value.llm_api_base = "http://localhost:8000"
        mock_settings.return_value.llm_model_name = "test-model"
        mock_settings.return_value.llm_temperature = 0.1
        mock_settings.return_value.llm_top_p = 0.8
        mock_settings.return_value.llm_max_tokens = 321
        mock_settings.return_value.llm_timeout_seconds = 5
        mock_settings.return_value.llm_retry_attempts = 0
        mock_settings.return_value.llm_retry_backoff_seconds = 0.2
        mock_settings.return_value.llm_enable_thinking = False
        mock_settings.return_value.llm_reasoning_split = False

        mock_client = MagicMock()
        mock_client_cls.return_value.__enter__.return_value = mock_client

        ok_resp = MagicMock()
        ok_resp.raise_for_status.return_value = None
        ok_resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": (
                            "准备读取\n"
                            "<|tool_calls_section_begin|><|tool_call_begin|>functions.ReadFile:2"
                            '<|tool_call_argument_begin|>{"file_path":"/skill/references/pitfalls.md"}'
                            "<|tool_call_end|><|tool_calls_section_end|>\n"
                            "完成"
                        )
                    }
                }
            ]
        }
        mock_client.post.return_value = ok_resp

        result = _call_llm_raw_messages([{"role": "user", "content": "test"}])
        self.assertEqual(result, "准备读取\n\n完成")
        self.assertNotIn("functions.ReadFile", result)

    @patch("app.services.general_task_service.get_settings")
    def test_skill_md_path_traversal_blocked(self, mock_settings):
        """T-G16: ../../etc/passwd -> blocked, returns None."""
        from app.services.general_task_service import _read_skill_md_safe

        mock_settings.return_value.storage_root = Path("/tmp/test-storage")

        result = _read_skill_md_safe("../../etc/passwd")
        self.assertIsNone(result)

        result = _read_skill_md_safe("/etc/passwd")
        self.assertIsNone(result)


class TestMultiplePublishedVersions(unittest.TestCase):
    """T-G17: Version selection with tie-breaker."""

    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.uuid.uuid4", return_value="run-test")
    @patch("app.services.general_task_service.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.general_task_service.execute")
    def test_multiple_published_versions_takes_latest(self, mock_execute, mock_fetch_one, mock_now, mock_uuid, mock_executor):
        """T-G17: Version query includes ORDER BY created_at DESC, skill_version_id DESC."""
        from app.services.general_task_service import create_general_task

        skill = {
            "skill_id": "sk-1",
            "execution_profile": "general_flexible",
            "status": "published",
            "skill_name": "Test",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "updated_by": "system",
        }
        version = {"skill_version_id": "v-2", "clinical_intent": "latest", "skill_md_path": None, "created_at": "2026-03-01"}
        mock_fetch_one.side_effect = [skill, version]

        conn = MagicMock()
        with patch("app.services.general_task_service.fetch_all", return_value=[]):
            create_general_task(conn, {"skill_id": "sk-1", "input_text": "hello"})

        # Verify the version query includes proper ordering with tie-breaker
        version_query_call = next(
            call for call in mock_fetch_one.call_args_list
            if "FROM skill_versions" in call.args[1]
        )
        query = version_query_call[0][1]
        self.assertIn("ORDER BY created_at DESC, skill_version_id DESC LIMIT 1", query)


class TestSystemVisibleSkillWithoutInstall(unittest.TestCase):
    """System-visible general skills should still create queued runs without install rows."""

    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.uuid.uuid4", return_value="run-system")
    @patch("app.services.general_task_service.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.general_task_service.execute")
    def test_system_visible_skill_without_install_uses_latest_published_version(
        self,
        mock_execute,
        mock_fetch_one,
        mock_now,
        mock_uuid,
        mock_executor,
    ):
        from app.services.general_task_service import create_general_task

        skill = {
            "skill_id": "sk-system",
            "skill_name": "系统技能",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "updated_by": "system",
        }
        version = {
            "skill_version_id": "v-system",
            "skill_id": "sk-system",
            "clinical_intent": "test",
            "skill_md_path": None,
            "created_at": "2026-03-01",
            "runtime_mode": "default",
        }
        mock_fetch_one.side_effect = [skill, version]

        conn = MagicMock()
        with patch("app.services.general_task_service.fetch_all", return_value=[]):
            result = create_general_task(conn, {"skill_id": "sk-system", "input_text": "hello"})

        self.assertEqual(result["run_id"], "run-system")
        self.assertEqual(result["status"], "queued")
        version_query_call = next(
            call for call in mock_fetch_one.call_args_list
            if "FROM skill_versions" in call.args[1]
        )
        self.assertEqual(version_query_call[0][2], ("sk-system",))
        # Run and queued event share the launch commit (composer plan §3.4).
        self.assertEqual(conn.commit.call_count, 1)
        mock_executor.submit.assert_called_once()


class TestSubmitFailureReturnsQueued(unittest.TestCase):
    """T-G18: Submit failure contract — POST still returns queued, DB shows failed."""

    @patch("app.services.general_task_service._EXECUTOR")
    @patch("app.services.general_task_service.uuid.uuid4", return_value="run-fail")
    @patch("app.services.general_task_service.utc_now_iso", return_value="2026-03-01T00:00:00Z")
    @patch("app.services.general_task_service.fetch_one")
    @patch("app.services.general_task_service.execute")
    def test_submit_failure_returns_queued_then_failed(self, mock_execute, mock_fetch_one, mock_now, mock_uuid, mock_executor):
        """T-G18: _EXECUTOR.submit() raises -> POST returns queued, DB updated to failed."""
        from app.services.general_task_service import create_general_task

        skill = {"skill_id": "sk-1", "execution_profile": "general_flexible", "status": "published", "skill_name": "Test"}
        install = {"install_id": "inst-1"}
        version = {"skill_version_id": "v-1", "clinical_intent": "test", "skill_md_path": None, "created_at": "2026-03-01"}
        mock_fetch_one.side_effect = [skill, install, version]

        mock_executor.submit.side_effect = RuntimeError("executor shut down")

        conn = MagicMock()
        result = create_general_task(conn, {"skill_id": "sk-1", "input_text": "hello"})

        # POST always returns queued (Plan B)
        self.assertEqual(result["status"], "queued")
        self.assertEqual(result["run_id"], "run-fail")
        self.assertEqual(result["engine_profile"], "general_flexible")

        # Verify DB was updated to failed
        failed_call = [c for c in mock_execute.call_args_list if "failed" in str(c)]
        self.assertTrue(len(failed_call) > 0, "Expected UPDATE to failed status")

        # Atomic run + queued event commit, then the submission-failure update.
        self.assertEqual(conn.commit.call_count, 2)


class TestFileRoleSafety(unittest.TestCase):
    def test_degraded_sample_uses_safe_projection_and_persists_warning(self):
        from app.services.general_task_service import _build_file_role_context

        sample = {
            "binding_role": "sample",
            "doc_id": "doc-1",
            "file_id": "file-1",
            "display_name": "sample.pdf",
            "storage_backend": "local",
            "storage_key": "kb/sample.pdf",
            "folder_id": None,
        }
        with patch(
            "app.services.library_file_service._visibility_where",
            return_value=("TRUE", []),
        ), patch(
            "app.core.database.fetch_all",
            side_effect=[[sample], []],
        ), patch(
            "app.services.document_table_page_safety_service.read_degraded_safe_text",
            return_value={
                "state": "degraded",
                "content": "SAFE_ALPHA",
                "warnings": [{"code": "table_pages_excluded", "excluded_page_numbers": [2]}],
            },
        ), patch("app.services.ingest_service.extract_inline_context") as raw_read:
            result = _build_file_role_context(MagicMock(), "skill-1")

        self.assertIn("SAFE_ALPHA", result["data"])
        self.assertEqual(result["warnings"][0]["excluded_page_numbers"], [2])
        self.assertIn("已按文档安全规则过滤", result["system"])
        raw_read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
