"""Tests for public skill run visibility and summary resolution."""
from __future__ import annotations

import asyncio
import json
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.skill_run import router as skill_run_router
from app.services.skill_run_service import batch_run_summary, get_run_config_v2, resolve_public_run_target, stream_skill_run


_TEST_USER_ID = "member-1"


def _mock_member():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id=_TEST_USER_ID,
        role="member",
        display_name="Member",
        auth_method="test",
    )


class TestResolvePublicRunTarget(unittest.TestCase):
    def test_private_skill_hidden_from_non_owner(self):
        conn = MagicMock()
        skill = {
            "skill_id": "sk-private",
            "skill_name": "Private Skill",
            "skill_code": "private_skill",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "user",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        with patch("app.services.skill_run_service.fetch_one", return_value=skill):
            result = resolve_public_run_target(conn, "sk-private", user_id=_TEST_USER_ID, is_admin=False)

        self.assertIsNone(result["skill"])
        self.assertFalse(result["can_run"])

    def test_system_skill_can_run_without_install(self):
        conn = MagicMock()
        skill = {
            "skill_id": "sk-system",
            "skill_name": "System Skill",
            "skill_code": "system_skill",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "updated_by": "system",
        }
        version = {
            "skill_version_id": "v-system",
            "runtime_mode": "default",
            "runtime_status": "ready",
        }

        with patch("app.services.skill_run_service.fetch_all", return_value=[]), patch(
            "app.services.skill_run_service.fetch_one",
            side_effect=[skill, version],
        ):
            result = resolve_public_run_target(conn, "sk-system", user_id=_TEST_USER_ID, is_admin=False)

        self.assertTrue(result["can_run"])
        self.assertFalse(result["is_installed"])
        self.assertEqual(result["effective_install_source"], "system_distribution")

    def test_medical_strict_clinical_event_can_run_via_public_target(self):
        conn = MagicMock()
        skill = {
            "skill_id": "sk-event",
            "skill_name": "Clinical Event Skill",
            "skill_code": "clinical_event_skill",
            "execution_profile": "medical_strict",
            "status": "published",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "updated_by": "system",
        }
        version = {
            "skill_version_id": "v-event",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "runtime_adapter": "clinical_event",
        }

        with patch("app.services.skill_run_service.fetch_all", return_value=[]), patch(
            "app.services.skill_run_service.fetch_one",
            side_effect=[skill, version],
        ):
            result = resolve_public_run_target(conn, "sk-event", user_id=_TEST_USER_ID, is_admin=False)

        self.assertTrue(result["can_run"])
        self.assertEqual(result["version"]["skill_version_id"], "v-event")

    def test_drift_skill_blocks_public_run_target(self):
        conn = MagicMock()
        skill = {
            "skill_id": "sk-drift",
            "skill_name": "Drift Skill",
            "skill_code": "drift_skill",
            "execution_profile": "general_flexible",
            "status": "published",
            "archived_at": "2026-04-27T10:00:00Z",
            "visibility_scope": "system",
            "owner_user_id": "system",
            "updated_by": "system",
        }

        with patch(
            "app.services.skill_run_service.fetch_one",
            side_effect=[skill, {"runtime_adapter": None}],
        ):
            result = resolve_public_run_target(conn, "sk-drift", user_id=_TEST_USER_ID, is_admin=False)

        self.assertFalse(result["can_run"])
        self.assertEqual(result["block_reason"], "drift_repair_required")


class TestRunConfigV2(unittest.TestCase):
    def test_run_config_v2_returns_normalized_case_config(self):
        conn = MagicMock()
        skill = {
            "skill_id": "sk-case",
            "skill_name": "Case Skill",
            "skill_code": "case_skill",
            "skill_category": "drug",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "execution_profile": "medical_strict",
            "status": "published",
            "visibility_scope": "system",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }
        version = {
            "skill_version_id": "v-case",
            "version_label": "v1",
            "is_published": 1,
            "clinical_intent": "检查病例质控问题",
            "input_schema_json": '{"source":"case","fields":[{"key":"case_id","required":false}]}',
            "skill_config_json": (
                '{"required_case_views":["patient_facts","clinical_typing"],'
                '"run_contract":{"needs_case":true,"supports_case_upload":true},'
                '"derived_views":{"enabled":true,"optional_views":["clinical_phase_draft"]}}'
            ),
            "output_schema_json": '{"type":"object"}',
        }

        with patch("app.services.skill_run_service.fetch_one", side_effect=[skill, version, version]):
            result = get_run_config_v2(conn, "sk-case", user_id=_TEST_USER_ID, is_admin=False)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["skill_scope"], "case")
        self.assertEqual(result["capability_type"], "chart_qc")
        self.assertEqual(result["selected_version_id"], "v-case")
        self.assertEqual(result["clinical_intent"], "检查病例质控问题")
        self.assertEqual(result["input_schema"]["source"], "case")
        self.assertEqual(result["input_schema"]["fields"][0]["key"], "case_id")
        self.assertEqual(
            result["skill_config_json"]["required_case_views"],
            ["patient_facts", "clinical_typing"],
        )
        self.assertTrue(result["skill_config_json"]["derived_views"]["enabled"])
        self.assertEqual(result["output_schema_json"]["type"], "object")
        self.assertEqual(result["preferred_entry_shell"], "case_workspace")
        self.assertFalse(result["can_run"])
        self.assertEqual(result["block_reason"], "medical_strict")

    def test_run_config_v2_includes_package_summary(self):
        conn = MagicMock()
        skill = {
            "skill_id": "sk-general",
            "skill_name": "General Skill",
            "skill_code": "general_skill",
            "skill_category": "general",
            "skill_scope": "general",
            "capability_type": "directory_query",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "system",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }
        version = {
            "skill_version_id": "v-general",
            "version_label": "v3",
            "is_published": 1,
            "package_id": "pkg-123",
            "input_schema_json": '{"fields":[{"key":"query","required":true}]}',
            "skill_config_json": '{"run_contract":{"needs_data_source":true}}',
            "output_schema_json": '{"fields":[{"key":"answer"}]}',
        }
        package = {
            "package_id": "pkg-123",
            "source_type": "github",
            "source_ref": "https://github.com/acme/skills/tree/main/skill.md",
            "source_repo": "acme/skills",
            "source_path": "skills/skill.md",
            "source_branch": "main",
            "import_status": "ready",
            "pack_format": "skill_md",
        }

        with patch("app.services.skill_run_service.fetch_all", return_value=[]), patch(
            "app.services.skill_run_service.fetch_one",
            side_effect=[skill, version, package],
        ):
            result = get_run_config_v2(conn, "sk-general", user_id=_TEST_USER_ID, is_admin=False)

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["package_id"], "pkg-123")
        self.assertEqual(result["package_source_type"], "github")
        self.assertEqual(result["package_source_repo"], "acme/skills")
        self.assertEqual(result["package_source_path"], "skills/skill.md")
        self.assertEqual(result["package_import_status"], "ready")
        self.assertEqual(result["package_pack_format"], "skill_md")
        self.assertTrue(result["can_run"])


class TestStreamSkillRun(unittest.TestCase):
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value="run-should-not-exist")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.launch_input_validator.get_settings")
    def test_stream_skill_run_validates_launch_contract_before_audit(
        self,
        mock_launch_settings,
        mock_run_skill_sync,
        mock_uuid,
        mock_execute,
    ):
        from app.services.launch_input_validator import LaunchInputValidationError

        mock_launch_settings.return_value = SimpleNamespace(feature_launch_input_validator=True)

        conn = MagicMock()
        skill = {"skill_id": "sk-file", "skill_name": "File Skill"}
        version = {
            "skill_version_id": "v-file",
            "runtime_mode": "deep_agent",
            "launch_contract_json": json.dumps(
                {
                    "mode": "job",
                    "result_surface": "artifact_preview",
                    "requires_upload": True,
                    "accepts_file_types": [".xlsx"],
                    "max_files_per_run": 1,
                    "max_file_size_mb": 10,
                }
            ),
        }

        async def _call_stream():
            await stream_skill_run(
                conn,
                skill,
                version,
                user_id=_TEST_USER_ID,
                is_admin=False,
                inputs={"query": "run"},
                input_files=[],
                source="skill_runs",
            )

        with self.assertRaises(LaunchInputValidationError) as ctx:
            asyncio.run(_call_stream())

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(ctx.exception.detail["error"], "files_required")
        mock_execute.assert_not_called()
        mock_uuid.assert_not_called()
        mock_run_skill_sync.assert_not_called()

    @patch("app.services.skill_run_service._update_run_failed")
    @patch("app.services.skill_run_service._update_run_success")
    @patch("app.services.skill_run_service.get_conn")
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.utc_now_iso", return_value="2026-04-01T00:00:00Z")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value="run-stream-1")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service._build_file_role_context", return_value={})
    def test_stream_skill_run_workflow_marks_run_success(
        self,
        _mock_file_role_context,
        mock_run_skill_sync,
        _mock_uuid,
        _mock_now,
        _mock_execute,
        mock_get_conn,
        mock_update_success,
        mock_update_failed,
    ):
        mock_run_skill_sync.return_value = {"output": "workflow output"}
        mock_get_conn.return_value = nullcontext(MagicMock())
        conn = MagicMock()
        skill = {"skill_id": "sk-workflow", "skill_name": "Workflow Skill"}
        version = {"skill_version_id": "v-1", "runtime_mode": "workflow"}

        async def _collect_stream():
            run_id, stream = await stream_skill_run(
                conn,
                skill,
                version,
                user_id=_TEST_USER_ID,
                is_admin=False,
                inputs={"query": "hello"},
                source="skill_runs",
            )
            chunks = []
            async for item in stream:
                chunks.append(item)
            return run_id, chunks

        run_id, chunks = asyncio.run(_collect_stream())

        self.assertEqual(run_id, "run-stream-1")
        self.assertTrue(any('0:"workflow output"' in chunk for chunk in chunks))
        self.assertTrue(any(chunk.startswith("d:") for chunk in chunks))
        mock_update_success.assert_called_once_with("run-stream-1")
        mock_update_failed.assert_not_called()

    @patch("app.services.skill_run_service._update_run_failed")
    @patch("app.services.skill_run_service._update_run_success")
    @patch("app.services.skill_run_service.get_conn")
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.utc_now_iso", return_value="2026-04-01T00:00:00Z")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value="run-stream-1")
    @patch("app.services.general_task_service.run_skill_sync")
    @patch("app.services.general_task_service._build_file_role_context", return_value={})
    def test_stream_skill_run_workflow_preserves_lifecycle_error(
        self,
        _mock_file_role_context,
        mock_run_skill_sync,
        _mock_uuid,
        _mock_now,
        _mock_execute,
        mock_get_conn,
        mock_update_success,
        mock_update_failed,
    ):
        mock_run_skill_sync.side_effect = ValueError("skill_drift_repair_required")
        mock_get_conn.return_value = nullcontext(MagicMock())
        conn = MagicMock()
        skill = {"skill_id": "sk-workflow", "skill_name": "Workflow Skill"}
        version = {"skill_version_id": "v-1", "runtime_mode": "workflow"}

        async def _collect_stream():
            run_id, stream = await stream_skill_run(
                conn,
                skill,
                version,
                user_id=_TEST_USER_ID,
                is_admin=False,
                inputs={"query": "hello"},
                source="skill_runs",
            )
            chunks = []
            async for item in stream:
                chunks.append(item)
            return run_id, chunks

        run_id, chunks = asyncio.run(_collect_stream())

        self.assertEqual(run_id, "run-stream-1")
        self.assertTrue(any('"finishReason": "error"' in chunk for chunk in chunks))
        mock_update_success.assert_not_called()
        mock_update_failed.assert_called_once_with(
            "run-stream-1",
            error_text="skill_drift_repair_required",
            error_stage="lifecycle",
        )


class TestSkillRunApiVisibility(unittest.TestCase):
    def setUp(self):
        from app.api.deps import get_current_user, get_db

        self.app = FastAPI()
        self.app.include_router(skill_run_router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()

        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = _mock_member

    def tearDown(self):
        self.app.dependency_overrides.clear()

    @patch("app.api.v1.skill_run.get_settings")
    @patch("app.services.skill_run_service.fetch_one")
    def test_run_config_private_skill_returns_404(self, mock_fetch_one, mock_settings):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "skill_id": "sk-private",
            "skill_name": "Private Skill",
            "skill_code": "private_skill",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "user",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        resp = self.client.get("/api/v1/skills/sk-private/run-config")
        self.assertEqual(resp.status_code, 404)

    @patch("app.services.skill_run_service.fetch_one")
    def test_run_config_v2_private_skill_returns_404(self, mock_fetch_one):
        mock_fetch_one.return_value = {
            "skill_id": "sk-private",
            "skill_name": "Private Skill",
            "skill_code": "private_skill",
            "skill_scope": "general",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "user",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        resp = self.client.get("/api/v1/skills/sk-private/run-config-v2")
        self.assertEqual(resp.status_code, 404)

    @patch("app.services.skill_run_service.fetch_one")
    def test_run_config_v2_returns_selected_version_config(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            {
                "skill_id": "sk-general",
                "skill_name": "Directory Skill",
                "skill_code": "directory_skill",
                "skill_category": "general",
                "skill_scope": "general",
                "capability_type": "directory_query",
                "execution_profile": "general_flexible",
                "status": "published",
                "visibility_scope": "system",
                "owner_user_id": "owner-1",
                "updated_by": "owner-1",
            },
            {
                "skill_version_id": "v-general",
                "version_label": "v2",
                "is_published": 1,
                "clinical_intent": "查询医院通讯录",
                "input_schema_json": '{"fields":[{"key":"query","required":true,"label":"问题"}]}',
                "skill_config_json": '{"run_contract":{"needs_data_source":true},"required_assets":["data_source"]}',
                "output_schema_json": '{"fields":[{"key":"answer"}]}',
            },
            None,
            {
                "skill_version_id": "v-general",
                "version_label": "v2",
                "is_published": 1,
                "clinical_intent": "查询医院通讯录",
                "input_schema_json": '{"fields":[{"key":"query","required":true,"label":"问题"}]}',
                "skill_config_json": '{"run_contract":{"needs_data_source":true},"required_assets":["data_source"]}',
                "output_schema_json": '{"fields":[{"key":"answer"}]}',
            },
        ]

        resp = self.client.get("/api/v1/skills/sk-general/run-config-v2")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["skill_scope"], "general")
        self.assertEqual(data["capability_type"], "directory_query")
        self.assertEqual(data["selected_version_id"], "v-general")
        self.assertEqual(data["clinical_intent"], "查询医院通讯录")
        self.assertEqual(data["input_schema"]["fields"][0]["key"], "query")
        self.assertTrue(data["skill_config_json"]["run_contract"]["needs_data_source"])
        self.assertEqual(data["output_schema_json"]["fields"][0]["key"], "answer")
        self.assertEqual(data["preferred_entry_shell"], "chat")
        self.assertTrue(data["can_run"])

    @patch("app.services.skill_run_service.fetch_one")
    def test_run_config_v2_prefers_explicit_entry_shell_policy_over_legacy_launch_mode(self, mock_fetch_one):
        mock_fetch_one.side_effect = [
            {
                "skill_id": "sk-general-chat",
                "skill_name": "Workspace Skill",
                "skill_code": "workspace_skill",
                "skill_category": "general",
                "skill_scope": "general",
                "capability_type": "directory_query",
                "execution_profile": "general_flexible",
                "status": "published",
                "visibility_scope": "system",
                "owner_user_id": "owner-1",
                "updated_by": "owner-1",
            },
            {
                "skill_version_id": "v-general-chat",
                "version_label": "v3",
                "is_published": 1,
                "clinical_intent": "查询医院通讯录",
                "entry_shell_policy": "chat",
                "launch_contract_json": '{"mode":"workspace"}',
                "input_schema_json": '{"fields":[{"key":"query","required":true,"label":"问题"}]}',
                "skill_config_json": '{"run_contract":{"needs_data_source":true},"required_assets":["data_source"]}',
                "output_schema_json": '{"fields":[{"key":"answer"}]}',
            },
            None,
            {
                "skill_version_id": "v-general-chat",
                "version_label": "v3",
                "is_published": 1,
                "clinical_intent": "查询医院通讯录",
                "entry_shell_policy": "chat",
                "launch_contract_json": '{"mode":"workspace"}',
                "input_schema_json": '{"fields":[{"key":"query","required":true,"label":"问题"}]}',
                "skill_config_json": '{"run_contract":{"needs_data_source":true},"required_assets":["data_source"]}',
                "output_schema_json": '{"fields":[{"key":"answer"}]}',
            },
        ]

        resp = self.client.get("/api/v1/skills/sk-general-chat/run-config-v2")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["preferred_entry_shell"], "chat")


class TestBatchRunSummary(unittest.TestCase):
    def test_system_visible_skill_is_runnable_without_install(self):
        conn = MagicMock()
        skill_rows = [{
            "skill_id": "sk-system",
            "status": "published",
            "execution_profile": "general_flexible",
            "owner_user_id": "system",
            "updated_by": "system",
            "visibility_scope": "system",
        }]
        latest_pub_rows = [{
            "skill_id": "sk-system",
            "skill_version_id": "v-system",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "bundle_root_path": None,
        }]

        with patch("app.services.skill_run_service.fetch_one", return_value=latest_pub_rows[0]), patch(
            "app.services.skill_run_service.fetch_all",
            side_effect=[skill_rows, []],
        ):
            result = batch_run_summary(conn, ["sk-system"], user_id=_TEST_USER_ID)

        self.assertTrue(result["sk-system"]["can_run"])
        self.assertIsNone(result["sk-system"]["run_block_reason"])
        self.assertEqual(result["sk-system"]["effective_install_source"], "system_distribution")

    def test_pinned_system_install_uses_pinned_version(self):
        conn = MagicMock()
        skill_rows = [{
            "skill_id": "sk-1",
            "status": "published",
            "execution_profile": "general_flexible",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
            "visibility_scope": "system",
        }]
        install_rows = [{
            "installed_skill_id": "sk-1",
            "install_user_id": "system",
            "pin_version": True,
            "installed_version_id": "v-pinned",
        }]
        latest_pub_rows = [{
            "skill_id": "sk-1",
            "skill_version_id": "v-latest",
            "runtime_mode": "deep_agent",
            "runtime_status": "building",
            "bundle_root_path": None,
        }]
        pinned_rows = [{
            "skill_id": "sk-1",
            "skill_version_id": "v-pinned",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "bundle_root_path": None,
        }]

        with patch("app.services.skill_run_service.fetch_one", return_value=pinned_rows[0]), patch(
            "app.services.skill_run_service.fetch_all",
            side_effect=[skill_rows, install_rows],
        ):
            result = batch_run_summary(conn, ["sk-1"], user_id=_TEST_USER_ID)

        self.assertTrue(result["sk-1"]["can_run"])
        self.assertIsNone(result["sk-1"]["run_block_reason"])
        self.assertEqual(result["sk-1"]["effective_install_source"], "system")

    def test_missing_pinned_version_blocks_even_if_newer_release_exists(self):
        conn = MagicMock()
        skill_rows = [{
            "skill_id": "sk-1",
            "status": "published",
            "execution_profile": "general_flexible",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
            "visibility_scope": "system",
        }]
        install_rows = [{
            "installed_skill_id": "sk-1",
            "install_user_id": "default",
            "pin_version": True,
            "installed_version_id": "v-pinned",
        }]
        latest_pub_rows = [{
            "skill_id": "sk-1",
            "skill_version_id": "v-latest",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "bundle_root_path": None,
        }]

        with patch("app.services.skill_run_service.fetch_one", return_value=None), patch(
            "app.services.skill_run_service.fetch_all",
            side_effect=[skill_rows, install_rows],
        ):
            result = batch_run_summary(conn, ["sk-1"], user_id=_TEST_USER_ID)

        self.assertFalse(result["sk-1"]["can_run"])
        self.assertEqual(result["sk-1"]["run_block_reason"], "no_published_version")
        self.assertEqual(result["sk-1"]["effective_install_source"], "default")

    def test_batch_run_summary_marks_clinical_event_as_runnable(self):
        conn = MagicMock()
        skill_rows = [{
            "skill_id": "sk-event",
            "status": "published",
            "execution_profile": "medical_strict",
            "owner_user_id": "system",
            "updated_by": "system",
            "visibility_scope": "system",
        }]
        latest_pub_rows = [{
            "skill_id": "sk-event",
            "skill_version_id": "v-event",
            "runtime_mode": "default",
            "runtime_status": "ready",
            "bundle_root_path": None,
            "runtime_adapter": "clinical_event",
        }]

        with patch("app.services.skill_run_service.fetch_one", return_value=latest_pub_rows[0]), patch(
            "app.services.skill_run_service.fetch_all",
            side_effect=[skill_rows, []],
        ):
            result = batch_run_summary(conn, ["sk-event"], user_id=_TEST_USER_ID)

        self.assertTrue(result["sk-event"]["can_run"])
        self.assertIsNone(result["sk-event"]["run_block_reason"])
        self.assertEqual(result["sk-event"]["effective_install_source"], "system_distribution")

    def test_batch_run_summary_marks_drift_skill_not_runnable(self):
        conn = MagicMock()
        skill_rows = [{
            "skill_id": "sk-drift",
            "status": "published",
            "archived_at": "2026-04-27T10:00:00Z",
            "execution_profile": "general_flexible",
            "owner_user_id": "system",
            "updated_by": "system",
            "visibility_scope": "system",
        }]

        with patch(
            "app.services.skill_run_service.fetch_all",
            side_effect=[skill_rows],
        ):
            result = batch_run_summary(conn, ["sk-drift"], user_id=_TEST_USER_ID)

        self.assertFalse(result["sk-drift"]["can_run"])
        self.assertEqual(result["sk-drift"]["run_block_reason"], "drift_repair_required")


if __name__ == "__main__":
    unittest.main()
