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


class _RunId(str):
    @property
    def hex(self):
        return "0" * 32


class TestBatchReadiness(unittest.TestCase):
    def test_readiness_requires_matching_child_fingerprint_and_reports_shared_focus(self):
        from app.api.v1.skill_runs import batch_check_readiness
        from app.services import batch_check_service as batch
        from app.services.encounter_batch_workflow import fixed_batch_definition

        child = dict(skill_id='single', skill_version_id='child-version', input_schema={'fields': [
            {'key': 'record', 'type': 'encounter'}, {'key': 'focus_scope', 'type': 'textarea'},
        ]})
        wrapper = dict(skill_id='wrapper', skill_version_id='batch-version',
                       compiled_dsl_json=json.dumps(fixed_batch_definition(child)))
        pin = {**child, 'content_hash': 'frozen'}
        with patch('app.core.database.fetch_all', return_value=[wrapper]), \
             patch('app.services.patient_record_run_context.load_user', return_value=_mock_member()), \
             patch.object(batch.launch, 'eligible_child', return_value=child), \
             patch.object(batch, 'fetch_one', return_value={}), \
             patch.object(batch, 'fixed_batch_child', return_value=pin), \
             patch('app.services.patient_record_publish_service.version_fingerprint', return_value='changed') as digest, \
             patch('app.services.skill_runtime_policy.resolve_runtime_policy', return_value={'can_run': True}) as policy:
            def read():
                result = batch_check_readiness('single', 'child-version', conn=MagicMock(), current_user=_mock_member())
                self.assertEqual(result.status_code, 200)
                return json.loads(result.body)['data']

            rejected = read()
            self.assertFalse(rejected['ready'])
            self.assertNotIn('wrapper_version_id', rejected)
            policy.assert_not_called()
            digest.return_value = 'frozen'
            self.assertEqual(read(), {'ready': True, 'wrapper_version_id': 'batch-version', 'focus_field_key': 'focus_scope'})
            policy.return_value = {'can_run': False}
            self.assertFalse(read()['ready'])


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

    def test_archived_private_install_keeps_exact_notice_without_run_material(self):
        skill = dict(skill_id='sk-private', skill_name='Archived', owner_user_id='another',
            visibility_scope='user', status='archived', archived_reason='已停止提供，旧结果仍可查看。')
        with patch('app.services.skill_run_service.resolve_runtime_policy',
                   return_value=dict(skill=skill, reason='archived')), \
             patch('app.services.skill_access_policy.installed_published_version_id', return_value='pinned') as installed, \
             patch('app.services.skill_run_service.fetch_one', return_value={'skill_version_id':'pinned'}) as query:
            config = get_run_config_v2(MagicMock(), 'sk-private', user_id=_TEST_USER_ID, version_id='pinned')
            self.assertEqual(config['selected_version_id'], 'pinned')
            self.assertFalse(config['can_run'])
            self.assertEqual(config['block_message'], skill['archived_reason'])
            self.assertEqual(config['skill_config_json'], {})
            self.assertEqual(query.call_args.args[-1], ('sk-private', 'pinned', 'pinned'))
            self.assertIsNone(get_run_config_v2(MagicMock(), 'sk-private', user_id=_TEST_USER_ID, version_id='other'))
            installed.return_value = None
            self.assertIsNone(get_run_config_v2(MagicMock(), 'sk-private', user_id=_TEST_USER_ID, version_id='pinned'))

    def test_table_wrapper_reveals_only_its_frozen_author_column_labels(self):
        from app.services.skill_run_service import _table_declared_columns
        version = {'skill_id': 'wrapper', 'skill_version_id': 'wrapped'}
        schema = {'input_schema_json': json.dumps({'table_columns': [
            {'label': '编号', 'required': True, 'internal': 'hidden'},
            {'label': '附注', 'required': False},
        ]})}
        with patch('app.services.platform_batch_wrapper.platform_batch_wrapper_child',
                   return_value=('author', 'sealed')), \
             patch('app.services.skill_run_service.fetch_one', return_value=schema) as fetch:
            self.assertEqual(_table_declared_columns(None, version, 'profile', None), [
                {'label': '编号', 'required': True}, {'label': '附注', 'required': False}])
            self.assertEqual(fetch.call_args.args[-1], ('author', 'sealed'))

    def test_table_columns_round_trip_through_author_form_and_compiled_schema(self):
        from app.schemas.authoring_form import AuthoringFormInput
        from app.schemas.general_authoring import AuthoringInputSchema
        from app.services.authoring_form_assembler import form_input_schema
        from app.services.general_authoring_service import _input_schema

        columns = [{'label': '单号', 'required': True}, {'label': '附注', 'required': False}]
        saved = AuthoringFormInput(name='合成表格', processing='table', table_columns=columns).model_dump()
        self.assertEqual(saved['table_columns'], columns)
        schema = form_input_schema(AuthoringFormInput.model_validate(saved))
        validated = AuthoringInputSchema.model_validate(schema).model_dump()
        self.assertEqual(_input_schema(validated)['table_columns'], columns)
        self.assertNotIn('table_columns', _input_schema({'fields': []}))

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
            side_effect=[skill, {"version_label": "v1"}, version],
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
            side_effect=[skill, {"version_label": "v1"}, version],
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
            side_effect=[skill, {"version_label": "v1"}],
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

        with patch("app.services.skill_run_service.fetch_one", side_effect=[skill, {"version_label": "v1"}, version, version]):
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
        self.assertEqual(result["block_reason"], "unsupported_execution_profile")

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
            side_effect=[skill, {"version_label": "v3"}, version, package],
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
        self.assertFalse(result["table_object_skill"])

        # A skill authored to review one table object says so to its run page.
        version["authoring_meta_json"] = '{"table_batch_intent":{"draft_id":"d_table"}}'
        with patch("app.services.skill_run_service.fetch_all", return_value=[]), patch(
            "app.services.skill_run_service.fetch_one",
            side_effect=[skill, {"version_label": "v3"}, version, package],
        ):
            result = get_run_config_v2(conn, "sk-general", user_id=_TEST_USER_ID, is_admin=False)
        assert result is not None
        self.assertTrue(result["table_object_skill"])
        self.assertIsNone(result["preferred_entry_shell"], "manual launch uses the run page")


class TestStreamSkillRun(unittest.TestCase):
    @patch(
        "app.services.tool_runtime.search_skill_kb_tool._resolve_bound_doc_ids",
        return_value=["doc-1", "doc-2"],
    )
    @patch("app.services.general_task_service._build_file_role_context", return_value={})
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value=_RunId("run-stream-scope"))
    def test_stream_skill_run_freezes_kb_scope_for_gateway_authorization(
        self,
        _mock_uuid,
        mock_execute,
        _mock_file_role_context,
        _mock_resolve_bound_doc_ids,
    ):
        conn = MagicMock()
        skill = {"skill_id": "sk-kb", "skill_name": "KB Skill"}
        version = {"skill_version_id": "v-kb", "runtime_mode": "default"}

        async def _create_stream():
            return await stream_skill_run(
                conn,
                skill,
                version,
                user_id="system",
                is_admin=True,
                inputs={"query": "hello", "_workspace_material_binding": {"forged": True},
                        "_table_object_binding": {"forged": True}},
                runtime_options={"_workspace_material_binding": {"forged": True},
                                 "options": {"_table_object_binding": {"forged": True}}},
                source="skill_runs",
            )

        run_id, _stream = asyncio.run(_create_stream())

        self.assertEqual(run_id, "run-stream-scope")
        insert_params = mock_execute.call_args.args[2]
        options = json.loads(insert_params[6])
        inputs_snapshot = json.loads(insert_params[9])
        self.assertEqual(options["kb_scope"], {
            "doc_ids": ["doc-1", "doc-2"],
            "collection_ids": [],
        })
        self.assertEqual(inputs_snapshot["options"]["kb_scope"], options["kb_scope"])
        self.assertEqual(inputs_snapshot["general_input"], {"query": "hello"})
        for key in ("_workspace_material_binding", "_table_object_binding"):
            self.assertNotIn(key, insert_params[6])
            self.assertNotIn(key, insert_params[9])

    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value=_RunId("run-should-not-exist"))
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
    @patch("app.services.skill_run_service.uuid.uuid4", return_value=_RunId("run-stream-1"))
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
    @patch("app.services.skill_run_service.uuid.uuid4", return_value=_RunId("run-stream-1"))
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


class TestAuthoringResultContractInStream(unittest.TestCase):
    """The streaming runner must enforce the same authoring result contract.

    `/preview-stream` goes through `stream_skill_run`, which never called
    `run_skill_sync` for default/deep_agent, so a version declaring
    `general_authoring_apply_v1` used to return contract-violating output and
    still record `general_runs.status = success`.
    """

    @staticmethod
    def _authoring_version(runtime_mode: str = "default") -> dict:
        return {
            "skill_version_id": "v-auth",
            "runtime_mode": runtime_mode,
            "authoring_meta_json": json.dumps({"schema_version": "general_authoring_apply_v1"}),
            "output_schema_json": json.dumps({
                "result_contract": {
                    "kind": "json",
                    "description": "结构化会议纪要",
                    "required_keys": ["summary", "decisions", "action_items"],
                }
            }),
        }

    def _run(self, version: dict) -> tuple[str, list[str]]:
        conn = MagicMock()
        skill = {"skill_id": "sk-auth", "skill_name": "Authoring Skill"}

        async def _collect():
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

        return asyncio.run(_collect())

    def test_requires_contract_only_for_authoring_non_workflow_versions(self):
        from app.services.skill_run_service import _requires_authoring_result_contract

        self.assertTrue(_requires_authoring_result_contract(self._authoring_version()))
        self.assertTrue(_requires_authoring_result_contract(self._authoring_version("deep_agent")))
        # Workflow keeps its single owner in run_skill_sync.
        self.assertFalse(_requires_authoring_result_contract(self._authoring_version("workflow")))
        self.assertFalse(_requires_authoring_result_contract({"runtime_mode": "default"}))

    @patch("app.services.skill_run_service._update_run_failed")
    @patch("app.services.skill_run_service._update_run_success")
    @patch("app.services.skill_run_service.get_conn")
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.utc_now_iso", return_value="2026-04-01T00:00:00Z")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value=_RunId("run-auth-1"))
    @patch("app.services.general_task_service._build_skill_runtime_tools", return_value=([], {}, []))
    @patch("app.services.general_task_service._build_file_role_context", return_value={})
    def test_no_tools_invalid_output_fails_and_streams_nothing(
        self,
        _mock_frc,
        _mock_tools,
        _mock_uuid,
        _mock_now,
        _mock_execute,
        mock_get_conn,
        mock_update_success,
        mock_update_failed,
    ):
        mock_get_conn.return_value = nullcontext(MagicMock())

        async def _fake_stream(**_kwargs):
            # Chinese keys: exactly the shape Codex observed in the real preview.
            yield SimpleNamespace(type="text", data='{"摘要": "x", ')
            yield SimpleNamespace(type="text", data='"决议": []}')

        with patch("app.services.general_task_service._call_llm_raw", return_value='{"摘要": "x", "决议": []}'):
            run_id, chunks = self._run(self._authoring_version())

        self.assertEqual(run_id, "run-auth-1")
        # No invalid text may reach the client before validation.
        self.assertFalse(any(chunk.startswith("0:") for chunk in chunks))
        self.assertTrue(any('"finishReason": "error"' in chunk for chunk in chunks))
        mock_update_success.assert_not_called()
        mock_update_failed.assert_called_once()
        kwargs = mock_update_failed.call_args.kwargs
        self.assertEqual(kwargs["error_stage"], "execution")
        self.assertTrue(kwargs["error_text"].startswith("authoring_result_json_missing_keys"))

    @patch("app.services.skill_run_service._update_run_failed")
    @patch("app.services.skill_run_service._update_run_success")
    @patch("app.services.skill_run_service.get_conn")
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.utc_now_iso", return_value="2026-04-01T00:00:00Z")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value=_RunId("run-auth-2"))
    @patch("app.services.general_task_service._build_skill_runtime_tools", return_value=([], {}, []))
    @patch("app.services.general_task_service._build_file_role_context", return_value={})
    def test_no_tools_valid_output_streams_after_validation(
        self,
        _mock_frc,
        _mock_tools,
        _mock_uuid,
        _mock_now,
        _mock_execute,
        mock_get_conn,
        mock_update_success,
        mock_update_failed,
    ):
        mock_get_conn.return_value = nullcontext(MagicMock())
        valid = '{"summary": "s", "decisions": [], "action_items": []}'

        async def _fake_stream(**_kwargs):
            yield SimpleNamespace(type="text", data=valid[:20])
            yield SimpleNamespace(type="text", data=valid[20:])

        with patch("app.services.general_task_service._call_llm_raw", return_value=valid):
            run_id, chunks = self._run(self._authoring_version())

        streamed = "".join(chunks)
        self.assertIn("summary", streamed)
        self.assertIn("action_items", streamed)
        self.assertTrue(any('"finishReason": "stop"' in chunk for chunk in chunks))
        mock_update_success.assert_called_once()
        self.assertEqual(mock_update_success.call_args.args[1]["output"], valid)
        mock_update_failed.assert_not_called()

    @patch("app.services.skill_run_service._update_run_failed")
    @patch("app.services.skill_run_service._update_run_success")
    @patch("app.services.skill_run_service.get_conn")
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.utc_now_iso", return_value="2026-04-01T00:00:00Z")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value=_RunId("run-auth-3"))
    @patch("app.services.general_task_service._execute_default")
    @patch("app.services.general_task_service._build_skill_runtime_tools")
    @patch("app.services.general_task_service._build_file_role_context", return_value={})
    def test_with_tools_invalid_output_fails(
        self,
        _mock_frc,
        mock_tools,
        mock_execute_default,
        _mock_uuid,
        _mock_now,
        _mock_execute,
        mock_get_conn,
        mock_update_success,
        mock_update_failed,
    ):
        mock_get_conn.return_value = nullcontext(MagicMock())
        mock_tools.return_value = ([{"name": "search_skill_kb"}], {}, [])
        mock_execute_default.return_value = {"output": '{"摘要": "x"}'}

        run_id, chunks = self._run(self._authoring_version())

        self.assertEqual(run_id, "run-auth-3")
        self.assertFalse(any(chunk.startswith("0:") for chunk in chunks))
        self.assertTrue(any('"finishReason": "error"' in chunk for chunk in chunks))
        mock_update_success.assert_not_called()
        self.assertEqual(mock_update_failed.call_args.kwargs["error_stage"], "execution")

    @patch("app.services.skill_run_service._update_run_failed")
    @patch("app.services.skill_run_service._update_run_success")
    @patch("app.services.skill_run_service.get_conn")
    @patch("app.services.skill_run_service.execute")
    @patch("app.services.skill_run_service.utc_now_iso", return_value="2026-04-01T00:00:00Z")
    @patch("app.services.skill_run_service.uuid.uuid4", return_value=_RunId("run-auth-4"))
    @patch("app.services.skill_run_service._has_deep_agent_resources", return_value=True)
    @patch("app.services.general_agent_runtime_service.freeze_bound_files_snapshot", return_value={})
    @patch("app.services.general_agent_runtime_service.resolve_bound_files", return_value=[{"file_id": "f1"}])
    @patch("app.services.general_task_service._execute_deep_agent")
    @patch("app.services.general_task_service._build_file_role_context", return_value={})
    def test_deep_agent_invalid_output_fails(
        self,
        _mock_frc,
        mock_deep_agent,
        _mock_resolve_files,
        _mock_freeze,
        _mock_resources,
        _mock_uuid,
        _mock_now,
        _mock_execute,
        mock_get_conn,
        mock_update_success,
        mock_update_failed,
    ):
        mock_get_conn.return_value = nullcontext(MagicMock())
        mock_deep_agent.return_value = {"output": '{"摘要": "x"}'}
        version = self._authoring_version("deep_agent")
        version["runtime_status"] = "ready"

        run_id, chunks = self._run(version)

        self.assertEqual(run_id, "run-auth-4")
        self.assertFalse(any(chunk.startswith("0:") for chunk in chunks))
        self.assertTrue(any('"finishReason": "error"' in chunk for chunk in chunks))
        mock_update_success.assert_not_called()
        self.assertEqual(mock_update_failed.call_args.kwargs["error_stage"], "execution")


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
            {"version_label": "v2"},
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
        self.assertIsNone(data["preferred_entry_shell"])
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
            {"version_label": "v3"},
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
        self.assertIsNone(data["preferred_entry_shell"])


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


class TestSavedVersionPreviewProjection(unittest.TestCase):
    """`GET /skill-editor/previews/{run_id}` is the only reader for studio_eval.

    `/general-tasks/{run_id}` reads production_skill_runs_view, whose definition
    filters `run_purpose = 'production_review'`, so preview runs 404 there and
    TestRunner could never read status/error/knowledge_grounding.
    """

    def _row(self, **overrides):
        row = {
            "run_id": "run-preview-1",
            "skill_id": "sk-1",
            "skill_version_id": "v-1",
            "user_id": _TEST_USER_ID,
            "status": "failed",
            "runtime_mode": "deep_agent",
            "execution_protocol": "code_block_v1",
            "run_purpose": "studio_eval",
            "output": "raw output",
            "error_text": "authoring_result_json_missing_keys:summary",
            "error_stage": "execution",
            "output_artifacts_json": json.dumps([{"name": "a.md"}]),
            "warnings_json": json.dumps(["w1"]),
            "workflow_trace_json": None,
            "agent_trace_json": None,
            "trace_json": json.dumps({
                "trace_version": "phase1",
                "agent_trace": {"steps": []},
                "knowledge_grounding": {
                    "status": "used",
                    "scope": "skill_kb",
                    "sources": [{
                        "source_ref": "s1",
                        "source_kind": "kb",
                        "document_id": "d1",
                        "document_name": "指南",
                        "chunk_id": "c1",
                        "page_no": 3,
                        "locator_kind": "chunk",
                        "excerpt": "片段",
                        "usage": "citation",
                        "runtime_owner": "general_prompt",
                        "origin_run_id": "run-preview-1",
                    }],
                },
            }),
            "trace_version": "phase1",
            "started_at": "2026-04-01T00:00:00Z",
            "ended_at": "2026-04-01T00:00:05Z",
            "duration_ms": 5000,
            "created_at": "2026-04-01T00:00:00Z",
            "cancel_requested_at": None,
        }
        row.update(overrides)
        return row

    def _project(self, row, *, user_id=_TEST_USER_ID, is_admin=False):
        from app.api.v1 import skill_test

        with patch.object(skill_test, "fetch_one", return_value=row), \
                patch('app.services.skill_run_router_service.check_object_read_access', return_value=None), \
                patch('app.services.skill_run_router_service.read_business_progress', return_value=[]):
            return skill_test._project_saved_version_preview(
                MagicMock(), "run-preview-1", user_id=user_id, is_admin=is_admin
            )

    def test_projects_fields_test_runner_needs(self):
        payload = self._project(self._row())
        self.assertEqual(payload["status"], "failed")
        self.assertEqual(payload["run_purpose"], "studio_eval")
        self.assertEqual(payload["error_text"], "答复缺少必填内容：summary。")
        self.assertNotIn("error_stage", payload)
        self.assertNotIn("reader_error_text", payload)
        self.assertNotIn("authoring_result_json_missing_keys", json.dumps(payload))
        admin = self._project(self._row(), is_admin=True)
        self.assertEqual(admin["error_text"], "authoring_result_json_missing_keys:summary")
        self.assertEqual(admin["reader_error_text"], payload["error_text"])
        self.assertEqual(admin["error_stage"], "execution")
        self.assertIn("authoring_result_json_missing_keys:summary", admin["answer_diagnostics"])
        self.assertNotIn("w1", payload["warnings"])
        self.assertEqual(payload["artifacts"], [{"name": "a.md"}])
        self.assertNotIn("trace", payload)
        self.assertEqual(payload["duration_ms"], 5000)
        self.assertIn("knowledge_grounding", payload)
        self.assertEqual(payload["knowledge_grounding"]["sources"][0]["document_id"], "d1")

    def test_rejects_production_review_runs(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            self._project(self._row(run_purpose="production_review"))
        self.assertEqual(ctx.exception.status_code, 404)

    def test_patient_report_keeps_admin_original_separate_from_reader_view(self):
        report = {
            'encounter_ref': {'encounter_id': 'e', 'version_id': 'v'},
            'facts': [
                {'fact_id': 'identity', 'assertion': '年龄：70岁', 'record_refs': []},
                {'fact_id': 'clinical', 'assertion': '合成检查条件', 'record_refs': []},
            ],
            'issues': [],
            'gaps': [],
        }
        row = self._row(status='success', error_text=None, output_object_json=json.dumps(report, ensure_ascii=False))
        admin = self._project(row, is_admin=True)
        self.assertEqual(json.dumps(admin['output_object'], ensure_ascii=False, indent=2),
                         json.dumps(report, ensure_ascii=False, indent=2))
        self.assertEqual([fact['fact_id'] for fact in admin['patient_record_report_view']['facts']], ['clinical'])
        member = self._project(row)
        self.assertEqual(member['output_object'], member['patient_record_report_view'])
        self.assertEqual([fact['fact_id'] for fact in member['output_object']['facts']], ['clinical'])
        self.assertIsNone(member['output'])

    def test_rejects_other_users_but_allows_admin(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException) as ctx:
            self._project(self._row(), user_id="someone-else")
        self.assertEqual(ctx.exception.status_code, 404)
        payload = self._project(self._row(), user_id="someone-else", is_admin=True)
        self.assertEqual(payload["run_id"], "run-preview-1")
        self.assertEqual(payload["warnings"], ["w1"])
        self.assertEqual(payload["trace"], {"steps": []})

    def test_missing_run_is_404(self):
        from fastapi import HTTPException

        with self.assertRaises(HTTPException):
            self._project(None)

    def test_unverified_grounding_is_dropped_and_internals_are_not_leaked(self):
        row = self._row(trace_json=json.dumps({
            "agent_trace": None,
            "knowledge_grounding": {"sources": [{"document_id": "d1"}]},
        }))
        payload = self._project(row)
        # The existing validator rejects an incomplete source rather than
        # presenting it as a real citation.
        self.assertNotIn("knowledge_grounding", payload)
        for leaked in ("user_id", "skill_snapshot_json", "bound_files_snapshot_json", "inputs_json"):
            self.assertNotIn(leaked, payload)


class TestSavedVersionDeepAgentPreviewHostWiring(unittest.TestCase):
    """A saved-Version deep-agent preview has to reach Tool Runtime as a host run.

    M6 found this on the real chain: the preview branch called
    ``_execute_deep_agent`` with no connection and no caller identity, and Tool
    Runtime only assembles an exact Version's managed external-operation tools
    when it is handed a host connection. So a ``tool_runtime_v1`` Version with a
    valid write binding produced zero external requests, invented a ticket
    number, and could never earn the ``studio_eval`` proof its own publish gate
    demands. The same INSERT also omitted ``execution_protocol``, so the run was
    audited under PostgreSQL's ``code_block_v1`` default.
    """

    def _stream(self, version: dict, *, inputs: dict | None = None):
        captured: dict[str, Any] = {}

        def fake_execute_deep_agent(*args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs
            return {"output": "deep agent output"}

        agent_conn = MagicMock(name="independent-host-conn")
        request_conn = MagicMock(name="request-conn")

        with patch("app.services.skill_run_service.execute") as mock_execute, patch(
            "app.services.skill_run_service.get_conn", return_value=nullcontext(agent_conn)
        ), patch("app.services.skill_run_service.utc_now_iso", return_value="2026-08-08T00:00:00Z"), patch(
            "app.services.skill_run_service.uuid.uuid4", return_value="run-preview-1"
        ), patch("app.services.skill_run_service._update_run_success"), patch(
            "app.services.skill_run_service._update_run_failed"
        ), patch("app.services.general_task_service._execute_deep_agent", fake_execute_deep_agent), patch(
            "app.services.general_task_service._build_file_role_context", return_value={}
        ), patch("app.services.general_agent_runtime_service.resolve_bound_files", return_value=[]), patch(
            "app.services.skill_run_service.fetch_one", return_value=None
        ):

            async def _collect():
                _run_id, stream = await stream_skill_run(
                    request_conn,
                    {"skill_id": "sk-preview", "skill_name": "预览"},
                    version,
                    user_id=_TEST_USER_ID,
                    is_admin=True,
                    inputs=inputs or {"patient_no": "P-0001"},
                    source="skill_studio_preview",
                    run_purpose="studio_eval",
                )
                async for _chunk in stream:
                    pass

            asyncio.run(_collect())
        return captured, mock_execute, agent_conn, request_conn

    @staticmethod
    def _insert_call(mock_execute):
        for call in mock_execute.call_args_list:
            if "INSERT INTO general_runs" in str(call.args[1]):
                return call
        raise AssertionError("the run entry never inserted its audit row")

    def test_the_preview_persists_the_protocol_the_version_really_runs_under(self) -> None:
        version = {
            "skill_version_id": "v-tool-runtime",
            "skill_id": "sk-preview",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "bundle_root_path": "/tmp/m6-bundle",
        }
        _captured, mock_execute, _agent_conn, _request_conn = self._stream(version)
        call = self._insert_call(mock_execute)
        self.assertIn("execution_protocol", call.args[1])
        self.assertIn("tool_runtime_v1", call.args[2])

    def test_tool_runtime_reaches_the_agent_with_a_host_connection_and_the_caller(self) -> None:
        version = {
            "skill_version_id": "v-tool-runtime",
            "skill_id": "sk-preview",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "bundle_root_path": "/tmp/m6-bundle",
        }
        captured, _mock_execute, agent_conn, request_conn = self._stream(version)
        kwargs = captured["kwargs"]
        # The connection is the one opened for this thread, never the request's.
        self.assertIs(kwargs["conn"], agent_conn)
        self.assertIsNot(kwargs["conn"], request_conn)
        self.assertEqual(kwargs["run_user_id"], _TEST_USER_ID)
        self.assertTrue(kwargs["run_is_admin"])
        self.assertIn("run_department_id", kwargs)
        self.assertEqual(kwargs["run_purpose"], "studio_eval")

    def test_a_code_block_version_is_audited_as_code_block_and_still_gets_the_host_wiring(self) -> None:
        version = {
            "skill_version_id": "v-code-block",
            "skill_id": "sk-preview",
            "runtime_mode": "deep_agent",
            "execution_protocol": "code_block_v1",
            "bundle_root_path": "/tmp/m6-bundle",
        }
        captured, mock_execute, agent_conn, _request_conn = self._stream(version)
        self.assertIn("code_block_v1", self._insert_call(mock_execute).args[2])
        self.assertNotIn("tool_runtime_v1", self._insert_call(mock_execute).args[2])
        # Identity/connection are not protocol-specific: the code-block path is
        # handed exactly the same host context, which is what keeps this fix
        # from being a special case.
        self.assertIs(captured["kwargs"]["conn"], agent_conn)

    def test_a_non_deep_agent_version_is_audited_as_code_block_and_never_calls_the_agent(self) -> None:
        version = {
            "skill_version_id": "v-default",
            "skill_id": "sk-preview",
            "runtime_mode": "default",
            "execution_protocol": "tool_runtime_v1",
        }
        captured, mock_execute, _agent_conn, _request_conn = self._stream(version)
        self.assertIn("code_block_v1", self._insert_call(mock_execute).args[2])
        self.assertNotIn("kwargs", captured, "a default-mode run must not enter the deep-agent branch")

    def test_an_unbound_version_gets_the_wiring_but_no_external_tools(self) -> None:
        # The fix hands Tool Runtime a connection; eligibility still decides
        # whether any managed operation tool exists. An unbound Version must
        # come back with nothing, which is what keeps "always pass a conn" from
        # becoming "always grant tools".
        from app.services.external_operation_skill_tools import resolve_eligible_version_bindings

        unbound = {
            "skill_version_id": "v-unbound",
            "skill_id": "sk-preview",
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "bundle_root_path": "/tmp/m6-bundle",
            "skill_config_json": "{}",
        }
        self.assertEqual(resolve_eligible_version_bindings(MagicMock(), unbound), [])
        captured, _mock_execute, agent_conn, _request_conn = self._stream(unbound)
        self.assertIs(captured["kwargs"]["conn"], agent_conn)
