from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


_TEST_USER_ID = "member-1"


def _mock_member():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id=_TEST_USER_ID,
        role="member",
        display_name="Member",
        auth_method="test",
        department="pharmacy",
        is_department_head=False,
    )


class _SkillRunsApiBase(unittest.TestCase):
    def setUp(self):
        from app.api.v1.skill_runs import router as skill_runs_router

        self.app = FastAPI()
        self.app.include_router(skill_runs_router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()
        from app.api.deps import get_current_user, get_db

        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = _mock_member

    def tearDown(self):
        self.app.dependency_overrides.clear()


class TestCreateSkillRuns(_SkillRunsApiBase):
    @patch("app.services.skill_run_router_service.create_general_task")
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_post_skill_runs_routes_general_to_general_task(self, mock_settings, mock_fetch_one, mock_create_general_task):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "skill_id": "sk-general",
            "skill_scope": "general",
            "capability_type": "directory_query",
            "execution_profile": "general_flexible",
        }
        mock_create_general_task.return_value = {
            "run_id": "run-general-1",
            "status": "queued",
            "engine_profile": "general_flexible",
        }

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skill_id": "sk-general",
                "general_input": {"query": "帮我查神经内科护士站电话"},
            },
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["run_id"], "run-general-1")
        self.assertEqual(body["runner_scope"], "general")
        self.assertEqual(body["primary_skill_id"], "sk-general")

        args = mock_create_general_task.call_args.kwargs
        self.assertEqual(args["user_id"], _TEST_USER_ID)
        self.assertFalse(args["is_admin"])
        payload = mock_create_general_task.call_args.args[1]
        self.assertEqual(payload["skill_id"], "sk-general")
        self.assertEqual(payload["input_text"], "帮我查神经内科护士站电话")
        self.assertEqual(payload["options"]["_source"], "skill_runs")
        self.assertEqual(payload["options"]["skill_run_context"]["kb_scope"]["doc_ids"], [])

    @patch("app.services.skill_run_router_service.create_general_task")
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_post_skill_runs_prefers_canonical_runtime_adapter_for_general_routing(
        self,
        mock_settings,
        mock_fetch_one,
        mock_create_general_task,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "skill_id": "sk-general-runtime",
            "skill_scope": "case",
            "capability_type": "directory_query",
            "execution_profile": "medical_strict",
            "domain_engine": "general",
            "runtime_adapter": "workflow",
        }
        mock_create_general_task.return_value = {
            "run_id": "run-general-runtime-1",
            "status": "queued",
            "engine_profile": "general_flexible",
        }

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skill_id": "sk-general-runtime",
                "general_input": {"query": "帮我查询床位管理电话"},
            },
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["runner_scope"], "general")
        self.assertEqual(body["run_id"], "run-general-runtime-1")
        mock_create_general_task.assert_called_once()

    @patch("app.services.skill_run_router_service.create_general_task")
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_post_skill_runs_routes_clinical_event_to_general_task(
        self,
        mock_settings,
        mock_fetch_one,
        mock_create_general_task,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "skill_id": "sk-clinical-event",
            "skill_scope": "case",
            "capability_type": "clinical_event",
            "execution_profile": "medical_strict",
            "domain_engine": "clinical",
            "runtime_adapter": "clinical_event",
        }
        mock_create_general_task.return_value = {
            "run_id": "run-event-1",
            "status": "queued",
            "engine_profile": "general_flexible",
        }

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skill_id": "sk-clinical-event",
                "general_input": {"event_summary": "INR 升高，触发点评"},
            },
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["runner_scope"], "general")
        self.assertEqual(body["run_id"], "run-event-1")
        mock_create_general_task.assert_called_once()

    @patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_post_skill_runs_case_scope_routes_to_review_workflow(
        self,
        mock_fetch_one,
        mock_create_review_queued,
    ):
        mock_fetch_one.side_effect = [
            {
                "skill_id": "sk-case",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
            },
            {
                "case_id": "case-1",
                "case_name": "病例A",
                "patient_id_masked": "P-1",
                "source_type": "inpatient",
                "visit_date": "2026-04-01",
                "patient_context_json": '{"manual_notes":"既往有出血史"}',
                "owner_user_id": _TEST_USER_ID,
            },
        ]
        mock_create_review_queued.return_value = ("run-case-1", "queued")

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={"skill_id": "sk-case", "case_id": "case-1"},
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["run_id"], "run-case-1")
        self.assertEqual(body["runner_scope"], "case")
        self.assertEqual(body["primary_skill_id"], "sk-case")

        payload = mock_create_review_queued.call_args.args[1]
        kwargs = mock_create_review_queued.call_args.kwargs
        self.assertEqual(payload.skill_ids, ["sk-case"])
        self.assertEqual(kwargs["case_id_override"], "case-1")
        self.assertEqual(payload.runtime_options.skill_run_context["source"], "skill_runs")
        self.assertEqual(
            payload.runtime_options.skill_run_context["rule_scope"]["collection_ids"],
            [],
        )

    @patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_post_skill_runs_case_scope_passes_companion_skill_ids(
        self,
        mock_fetch_one,
        mock_create_review_queued,
    ):
        mock_fetch_one.return_value = {
            "skill_id": "sk-case",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "execution_profile": "medical_strict",
        }
        mock_create_review_queued.return_value = ("run-case-1", "queued")

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={"skill_id": "sk-case", "skill_ids": ["sk-med"], "case_id": "case-1"},
        )

        self.assertEqual(resp.status_code, 200)
        payload = mock_create_review_queued.call_args.args[1]
        self.assertEqual(payload.skill_ids, ["sk-case", "sk-med"])

    @patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_post_skill_runs_case_scope_rejects_duplicate_skill_ids(
        self,
        mock_fetch_one,
        mock_create_review_queued,
    ):
        mock_fetch_one.return_value = {
            "skill_id": "sk-case",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "execution_profile": "medical_strict",
        }

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={"skill_id": "sk-case", "skill_ids": ["sk-case", "sk-med"], "case_id": "case-1"},
        )

        self.assertEqual(resp.status_code, 422)
        self.assertIn("duplicates", str(resp.json()["detail"]))
        mock_create_review_queued.assert_not_called()

    @patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_post_skill_runs_case_upload_builds_new_review_payload(
        self,
        mock_fetch_one,
        mock_create_review_queued,
    ):
        mock_fetch_one.return_value = {
            "skill_id": "sk-case",
            "skill_scope": "case",
            "capability_type": "chart_qc",
            "execution_profile": "medical_strict",
        }
        mock_create_review_queued.return_value = ("run-case-upload", "queued")

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skill_id": "sk-case",
                "input_files": ["file-1"],
                "kb_scope": {"doc_ids": ["doc-1"]},
                "rule_scope": {"collection_ids": ["rc-1"], "rule_ids": ["rule-1"]},
                "data_source_scope": {"table_ids": ["table-1"]},
                "runtime_options": {
                    "options": {
                        "case_name": "上传病例",
                        "patient_id_masked": "MASK-1",
                        "manual_notes": "需重点检查病历缺项",
                    }
                },
            },
        )

        self.assertEqual(resp.status_code, 200)
        payload = mock_create_review_queued.call_args.args[1]
        kwargs = mock_create_review_queued.call_args.kwargs
        self.assertEqual(payload.case_name, "上传病例")
        self.assertEqual(payload.file_ids, ["file-1"])
        self.assertEqual(payload.patient_context.manual_notes, "需重点检查病历缺项")
        self.assertIsNone(kwargs["case_id_override"])
        self.assertEqual(
            payload.runtime_options.skill_run_context["kb_scope"]["doc_ids"],
            ["doc-1"],
        )
        self.assertEqual(
            payload.runtime_options.skill_run_context["rule_scope"]["collection_ids"],
            ["rc-1"],
        )
        self.assertEqual(
            payload.runtime_options.skill_run_context["rule_scope"]["rule_ids"],
            ["rule-1"],
        )
        self.assertEqual(
            payload.runtime_options.skill_run_context["data_source_scope"]["table_ids"],
            ["table-1"],
        )

    @patch("app.services.launch_input_validator.get_settings")
    @patch("app.services.launch_input_validator.fetch_all")
    @patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_post_skill_runs_table_batch_rejects_pdf_upload(
        self,
        mock_fetch_one,
        mock_create_review_queued,
        mock_validator_fetch_all,
        mock_validator_settings,
    ):
        mock_fetch_one.return_value = {
            "skill_id": "sk-table",
            "skill_scope": "case",
            "capability_type": "medication_analysis",
            "execution_profile": "medical_strict",
            "runtime_adapter": "clinical_table_batch",
        }
        mock_validator_settings.return_value.feature_launch_input_validator = True
        mock_validator_fetch_all.side_effect = [
            [{"skill_id": "sk-table", "runtime_adapter": "clinical_table_batch"}],
            [{"file_id": "file-1", "original_name": "case.pdf", "file_size_bytes": 100}],
        ]

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={"skill_id": "sk-table", "input_files": ["file-1"]},
        )

        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["detail"]["error"], "invalid_file_type")
        mock_create_review_queued.assert_not_called()

    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_post_skill_runs_general_rejects_case_id(self, mock_settings, mock_fetch_one):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "skill_id": "sk-general",
            "skill_scope": "general",
            "capability_type": "directory_query",
            "execution_profile": "general_flexible",
        }

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skill_id": "sk-general",
                "case_id": "case-1",
                "general_input": {"query": "hello"},
            },
        )

        self.assertEqual(resp.status_code, 422)
        self.assertEqual(resp.json()["detail"]["error"], "case_id_not_allowed")

    @patch("app.services.skill_run_router_service.stream_skill_run")
    @patch("app.services.skill_run_router_service.resolve_public_run_target")
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_post_skill_runs_stream_general_uses_data_stream_response(
        self,
        mock_settings,
        mock_fetch_one,
        mock_resolve_public_target,
        mock_stream_skill_run,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "skill_id": "sk-general",
            "skill_scope": "general",
            "capability_type": "directory_query",
            "execution_profile": "general_flexible",
        }
        mock_resolve_public_target.return_value = {
            "skill": {
                "skill_id": "sk-general",
                "skill_name": "Directory Skill",
                "skill_scope": "general",
                "capability_type": "directory_query",
                "execution_profile": "general_flexible",
            },
            "version": {
                "skill_version_id": "ver-1",
                "input_schema_json": '{"fields":[{"key":"query","required":true}]}',
                "runtime_mode": "default",
            },
            "can_run": True,
        }

        async def _fake_stream():
            yield '0:"护士站电话：12345"\\n'
            yield 'd:{"finishReason":"stop","usage":{"promptTokens":0,"completionTokens":0}}\\n'

        mock_stream_skill_run.return_value = ("run-stream-1", _fake_stream())

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skill_id": "sk-general",
                "input_text": "帮我查神经内科护士站电话",
                "runtime_options": {"stream": True},
            },
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["x-vercel-ai-data-stream"], "v1")
        self.assertEqual(resp.headers["x-run-id"], "run-stream-1")
        self.assertIn('0:"护士站电话：12345"', resp.text)
        call = mock_stream_skill_run.call_args.kwargs
        self.assertEqual(call["inputs"], {"query": "帮我查神经内科护士站电话"})
        self.assertEqual(call["source"], "skill_runs")
        self.assertFalse(call["safe_mode"])

    @patch("app.services.skill_run_router_service.create_general_task")
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_post_skill_runs_general_accepts_runtime_scopes(
        self,
        mock_settings,
        mock_fetch_one,
        mock_create_general_task,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "skill_id": "sk-general",
            "skill_scope": "general",
            "capability_type": "directory_query",
            "execution_profile": "general_flexible",
        }
        mock_create_general_task.return_value = {"run_id": "run-general-2", "status": "queued"}

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skill_id": "sk-general",
                "input_text": "帮我分析这份住院病历",
                "kb_scope": {"collection_ids": ["kb-col-1"], "doc_ids": ["doc-1"]},
                "rule_scope": {"collection_ids": ["rc-1"], "rule_ids": ["rule-1"]},
                "data_source_scope": {"table_ids": ["table-1"]},
            },
        )

        self.assertEqual(resp.status_code, 200)
        payload = mock_create_general_task.call_args.args[1]
        self.assertEqual(payload["options"]["skill_run_context"]["kb_scope"]["collection_ids"], ["kb-col-1"])
        self.assertEqual(payload["options"]["skill_run_context"]["kb_scope"]["doc_ids"], ["doc-1"])
        self.assertEqual(payload["options"]["skill_run_context"]["rule_scope"]["rule_ids"], ["rule-1"])
        self.assertEqual(payload["options"]["skill_run_context"]["data_source_scope"]["table_ids"], ["table-1"])

    @patch("app.services.skill_run_router_service.create_general_task")
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_post_skill_runs_general_accepts_file_only_input(
        self,
        mock_settings,
        mock_fetch_one,
        mock_create_general_task,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "skill_id": "sk-general-file",
            "skill_scope": "general",
            "capability_type": "prescription_review",
            "execution_profile": "general_flexible",
        }
        mock_create_general_task.return_value = {"run_id": "run-general-file-1", "status": "queued"}

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skill_id": "sk-general-file",
                "input_files": ["file-json-1"],
            },
        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["runner_scope"], "general")
        self.assertEqual(body["run_id"], "run-general-file-1")
        payload = mock_create_general_task.call_args.args[1]
        self.assertEqual(payload["input_text"], "")
        self.assertEqual(payload["input_files"], ["file-json-1"])

    @patch("app.services.skill_run_router_service.subscribe")
    @patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_post_skill_runs_stream_case_streams_progress(
        self,
        mock_fetch_one,
        mock_create_review_queued,
        mock_subscribe,
    ):
        mock_fetch_one.side_effect = [
            {
                "skill_id": "sk-case",
                "skill_scope": "case",
                "capability_type": "medication_analysis",
                "execution_profile": "medical_strict",
            },
            {
                "case_id": "case-1",
                "case_name": "病例A",
                "patient_id_masked": "P-1",
                "source_type": "inpatient",
                "visit_date": "2026-04-01",
                "patient_context_json": "{}",
                "owner_user_id": _TEST_USER_ID,
            },
        ]
        mock_create_review_queued.return_value = ("run-case-stream-1", "queued")

        async def _fake_subscribe(_run_id: str):
            yield {"node": "__queued__", "status": "queued", "label": "排队中"}
            yield {"node": "extract_patient_facts", "status": "start", "label": "提取病例事实"}
            yield {"type": "complete", "status": "success", "node": "__complete__"}

        mock_subscribe.side_effect = _fake_subscribe

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={
                "skill_id": "sk-case",
                "case_id": "case-1",
                "runtime_options": {"stream": True},
            },
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["x-vercel-ai-data-stream"], "v1")
        self.assertEqual(resp.headers["x-run-id"], "run-case-stream-1")
        self.assertIn('"type": "run_created"', resp.text)
        self.assertIn('"runnerScope": "case"', resp.text)
        self.assertIn('"type": "run_progress"', resp.text)
        self.assertIn('"finishReason": "stop"', resp.text)

    @patch("app.api.v1.skill_runs.get_settings")
    def test_post_skill_runs_returns_503_when_create_is_disabled(self, mock_settings):
        mock_settings.return_value.skill_runs_create_accept = False

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={"skill_id": "sk-case", "case_id": "case-1"},
        )

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.headers["retry-after"], "1800")
        self.assertEqual(resp.headers["link"], "/status/skill-runs-maintenance")
        self.assertEqual(resp.json()["detail"]["error"], "skill_runs_create_disabled")

    @patch("app.api.v1.skill_runs.get_settings")
    def test_get_skill_runs_maintenance_status_returns_payload(self, mock_settings):
        mock_settings.return_value.skill_runs_create_accept = False

        resp = self.client.get("/api/v1/skill-runs/maintenance-status")

        self.assertEqual(resp.status_code, 200)
        payload = resp.json()["data"]
        self.assertFalse(payload["create_accept"])
        self.assertEqual(payload["retry_after_seconds"], 1800)
        self.assertEqual(payload["status_page_path"], "/status/skill-runs-maintenance")
        self.assertEqual(payload["message"], "技能运行入口正在维护中，请稍后重试。")


class TestGetSkillRuns(_SkillRunsApiBase):
    @patch("app.api.v1.skill_runs.list_skill_runs")
    def test_list_skill_runs_endpoint(self, mock_list_skill_runs):
        mock_list_skill_runs.return_value = {
            "items": [
                {
                    "run_id": "run-1",
                    "runner_scope": "case",
                    "primary_skill_id": "sk-case",
                    "case_id": "case-1",
                    "case_name": "病例A",
                    "patient_id_masked": "P-1",
                    "review_types": ["chart_qc_case_review"],
                    "status": "success",
                    "result_schema_version": "table_batch_report_v2",
                    "final_outcome": "normal",
                    "created_at": "2026-04-01T00:00:00Z",
                    "duration_ms": 1234,
                    "operator": "member-1",
                }
            ],
            "total": 1,
            "page": 1,
            "page_size": 20,
        }

        resp = self.client.get("/api/v1/skill-runs", params={"status": "success", "keyword": "病例A"})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["run_id"], "run-1")
        self.assertEqual(body["items"][0]["result_schema_version"], "table_batch_report_v2")
        kwargs = mock_list_skill_runs.call_args.kwargs
        self.assertEqual(kwargs["status"], "success")
        self.assertEqual(kwargs["keyword"], "病例A")
        self.assertEqual(kwargs["user_id"], _TEST_USER_ID)

    @patch("app.services.skill_run_router_service.get_general_task")
    @patch("app.services.skill_run_router_service.check_object_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_get_skill_runs_normalizes_general_run(
        self,
        mock_settings,
        mock_fetch_one,
        mock_acl,
        mock_get_general_task,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.side_effect = [
            {"run_id": "run-general-1", "runner_scope": "general", "skill_id": "sk-general", "status": "success"},
            {
                "skill_scope": "general",
                "skill_kind": "workflow",
                "capability_type": "directory_query",
                "execution_profile": "general_flexible",
            },
        ]
        mock_get_general_task.return_value = {
            "run_id": "run-general-1",
            "skill_id": "sk-general",
            "status": "success",
            "output": "护士站电话：12345",
            "artifacts": [],
            "warnings": [],
            "trace": None,
            "workflow_trace": None,
            "events": [],
            "created_at": "2026-04-01T00:00:00Z",
        }

        resp = self.client.get("/api/v1/skill-runs/run-general-1")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["runner_scope"], "general")
        self.assertEqual(data["ability_kind"], "workflow")
        self.assertEqual(data["primary_skill_id"], "sk-general")
        self.assertEqual(data["analysis_result"]["output"], "护士站电话：12345")
        self.assertEqual(data["derived_views_status"], "skipped")
        self.assertEqual(data["warnings"], [])
        self.assertIsNone(data["trace"])
        self.assertIsNone(data["workflow_trace"])

    @patch("app.services.skill_run_router_service.list_review_run_events", return_value=[])
    @patch("app.services.skill_run_router_service.get_progress", return_value=None)
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_get_skill_runs_falls_back_to_case_review_row(self, mock_fetch_one, mock_acl, mock_get_progress, _mock_list_events):
        mock_fetch_one.side_effect = [
            {"run_id": "run-case-1", "runner_scope": "case", "status": "success", "skill_id": "sk-case"},
            {
                "run_id": "run-case-1",
                "runner_scope": "case",
                "status": "success",
                "primary_skill_id": "sk-case",
                "result_schema_version": "case_platform_v1",
                "case_snapshot_version": 3,
                "analysis_result_json": '{"summary":"ok"}',
                "derived_views_json": '{"clinical_phase_draft":{}}',
                "derived_views_status": "ready",
                "error_text": None,
                "warning_text": '[{"type":"required_local_views_unavailable","message":"需要人工复核"}]',
                "created_at": "2026-04-01T00:00:00Z",
                "started_at": None,
                "ended_at": None,
                "duration_ms": None,
                "skill_ids_json": '["sk-case"]',
            },
            {
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
            },
            {
                "run_id": "run-case-1",
                "retrieval_trace_json": '[{"query":"脑卒中 双抗","doc_ids":["doc-1"]}]',
            },
        ]

        resp = self.client.get("/api/v1/skill-runs/run-case-1")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["runner_scope"], "case")
        self.assertEqual(data["primary_skill_id"], "sk-case")
        self.assertEqual(data["analysis_result"]["summary"], "ok")
        self.assertEqual(data["derived_views_status"], "ready")
        self.assertEqual(data["warnings"][0]["type"], "required_local_views_unavailable")
        self.assertEqual(data["trace_version"], "phase1_v2")
        self.assertEqual(data["trace"]["run_type"], "review")
        self.assertEqual(len(data["trace"]["retrieval_trace"]), 1)

    @patch("app.services.skill_run_router_service.list_review_run_events", return_value=[])
    @patch("app.services.skill_run_router_service.get_progress")
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_get_skill_runs_case_detail_derives_running_status_from_progress(
        self,
        mock_fetch_one,
        mock_acl,
        mock_get_progress,
        _mock_list_events,
    ):
        mock_fetch_one.side_effect = [
            {"run_id": "run-case-running", "runner_scope": "case", "status": "queued", "skill_id": "sk-case"},
            {
                "run_id": "run-case-running",
                "runner_scope": "case",
                "status": "queued",
                "primary_skill_id": "sk-case",
                "result_schema_version": None,
                "case_snapshot_version": 1,
                "analysis_result_json": None,
                "derived_views_json": None,
                "derived_views_status": "skipped",
                "error_text": None,
                "warning_text": None,
                "created_at": "2026-04-01T00:00:00Z",
                "started_at": None,
                "ended_at": None,
                "duration_ms": None,
                "skill_ids_json": '["sk-case"]',
            },
            {
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
            },
            None,
        ]
        mock_get_progress.return_value = {
            "events": [
                {"node": "__queued__", "status": "queued", "label": "排队中"},
                {"node": "extract_patient_facts", "status": "done", "label": "提取病例事实"},
            ]
        }

        resp = self.client.get("/api/v1/skill-runs/run-case-running")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["status"], "running")
        self.assertEqual(data["events"], [])
        self.assertIsNone(data["trace"])

    @patch("app.services.skill_run_router_service.list_review_run_events", return_value=[])
    @patch("app.services.skill_run_router_service.get_progress")
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_get_skill_runs_case_detail_derives_terminal_status_from_progress(
        self,
        mock_fetch_one,
        mock_acl,
        mock_get_progress,
        _mock_list_events,
    ):
        mock_fetch_one.side_effect = [
            {"run_id": "run-case-complete", "runner_scope": "case", "status": "queued", "skill_id": "sk-case"},
            {
                "run_id": "run-case-complete",
                "runner_scope": "case",
                "status": "queued",
                "primary_skill_id": "sk-case",
                "result_schema_version": None,
                "case_snapshot_version": 1,
                "analysis_result_json": '{"summary":"done"}',
                "derived_views_json": None,
                "derived_views_status": "skipped",
                "error_text": None,
                "warning_text": None,
                "created_at": "2026-04-01T00:00:00Z",
                "started_at": "2026-04-01T00:00:02Z",
                "ended_at": "2026-04-01T00:00:03Z",
                "duration_ms": 1000,
                "skill_ids_json": '["sk-case"]',
            },
            {
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
            },
            None,
        ]
        mock_get_progress.return_value = {
            "events": [
                {"node": "__queued__", "status": "queued", "label": "排队中"},
                {"type": "complete", "status": "success", "node": "__complete__"},
            ]
        }

        resp = self.client.get("/api/v1/skill-runs/run-case-complete")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["analysis_result"]["summary"], "done")

    def test_case_detail_status_treats_partial_failed_as_terminal(self):
        from app.services.skill_run_router_service import _derive_case_detail_status

        status = _derive_case_detail_status(
            {"status": "partial_failed"},
            {"events": [{"type": "skill_failed", "status": "failed"}]},
        )

        self.assertEqual(status, "partial_failed")

    @patch("app.services.skill_run_router_service.list_review_run_events", return_value=[])
    @patch("app.services.skill_run_router_service.get_progress", return_value=None)
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_get_skill_runs_case_detail_prefers_review_trace_json(
        self,
        mock_fetch_one,
        mock_acl,
        mock_get_progress,
        _mock_list_events,
    ):
        mock_fetch_one.side_effect = [
            {"run_id": "run-case-trace", "runner_scope": "case", "status": "success", "skill_id": "sk-case"},
            {
                "run_id": "run-case-trace",
                "runner_scope": "case",
                "status": "success",
                "primary_skill_id": "sk-case",
                "result_schema_version": "case_platform_v1",
                "case_snapshot_version": 4,
                "analysis_result_json": '{"summary":"ok"}',
                "derived_views_json": None,
                "derived_views_status": "skipped",
                "platform_context_json": None,
                "trace_json": '{"trace_version":"phase1_v2","run_type":"review","llm_events":[{"task":"judge"}],"warnings":[]}',
                "trace_version": "phase1_v2",
                "error_text": None,
                "warning_text": None,
                "created_at": "2026-04-01T00:00:00Z",
                "started_at": None,
                "ended_at": None,
                "duration_ms": None,
                "skill_ids_json": '["sk-case"]',
            },
            {
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
            },
            {
                "run_id": "run-case-trace",
                "retrieval_trace_json": '[{"query":"should-not-be-used"}]',
            },
        ]

        resp = self.client.get("/api/v1/skill-runs/run-case-trace")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["trace_version"], "phase1_v2")
        self.assertEqual(data["trace"]["run_type"], "review")
        self.assertEqual(len(data["trace"]["llm_events"]), 1)
        self.assertNotIn("retrieval_trace", data["trace"])

    @patch("app.services.skill_run_router_service.check_run_technical_access", return_value=True)
    @patch("app.services.skill_run_router_service.list_general_run_events")
    @patch("app.services.skill_run_router_service.check_object_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_get_skill_runs_events_maps_general_run_events(
        self,
        mock_settings,
        mock_fetch_one,
        mock_acl,
        mock_list_general_run_events,
        _mock_technical_access,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {"run_id": "run-general-1", "runner_scope": "general"}
        mock_list_general_run_events.return_value = [
            {
                "event_id": "evt-1",
                "run_id": "run-general-1",
                "seq": 1,
                "event_type": "queued",
                "status": "queued",
                "label": "排队中",
                "detail": "",
                "payload": {},
                "created_at": "2026-04-01T00:00:00Z",
            }
        ]

        resp = self.client.get("/api/v1/skill-runs/run-general-1/events?after_seq=0")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["runner_scope"], "general")
        self.assertEqual(data["items"][0]["event_type"], "queued")
        mock_list_general_run_events.assert_called_once_with(self.mock_conn, "run-general-1", after_seq=0)

    @patch("app.services.skill_run_router_service.check_run_technical_access", return_value=True)
    @patch("app.services.skill_run_router_service.get_progress")
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_get_skill_runs_events_maps_case_progress_snapshot(
        self,
        mock_fetch_one,
        mock_acl,
        mock_get_progress,
        _mock_technical_access,
    ):
        mock_fetch_one.side_effect = [
            {"run_id": "run-case-1", "runner_scope": "case"},
        ]
        mock_get_progress.return_value = {
            "events": [
                {
                    "node": "extract_patient_facts",
                    "status": "done",
                    "label": "提取病例事实",
                    "detail": "",
                },
                {
                    "type": "complete",
                    "status": "success",
                    "node": "__complete__",
                },
            ]
        }

        resp = self.client.get("/api/v1/skill-runs/run-case-1/events?after_seq=1")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["runner_scope"], "case")
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(data["items"][0]["seq"], 2)
        self.assertEqual(data["items"][0]["event_type"], "complete")

    @patch("app.services.skill_run_router_service.check_run_technical_access", return_value=False)
    @patch("app.services.skill_run_router_service.check_object_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_get_skill_runs_events_denies_reader_without_technical_access(
        self,
        mock_settings,
        mock_fetch_one,
        _mock_acl,
        _mock_technical_access,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "run_id": "run-general-shared",
            "runner_scope": "general",
            "skill_id": "skill-by-someone-else",
        }

        resp = self.client.get("/api/v1/skill-runs/run-general-shared/events")

        self.assertEqual(resp.status_code, 403)

    @patch("app.services.skill_run_router_service.check_run_technical_access")
    @patch("app.services.skill_run_router_service.check_object_read_access", return_value="access_denied")
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_get_skill_runs_events_applies_run_acl_before_technical_gate(
        self,
        mock_settings,
        mock_fetch_one,
        _mock_acl,
        mock_technical_access,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "run_id": "run-general-private",
            "runner_scope": "general",
            "skill_id": "skill-owned-by-member",
        }

        resp = self.client.get("/api/v1/skill-runs/run-general-private/events")

        self.assertEqual(resp.status_code, 403)
        mock_technical_access.assert_not_called()

    @patch("app.services.skill_run_router_service.summarize_general_run_events")
    @patch("app.services.skill_run_router_service.list_general_run_events")
    @patch("app.services.skill_run_router_service.check_object_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_get_skill_runs_progress_returns_product_facing_general_events(
        self,
        mock_settings,
        mock_fetch_one,
        _mock_acl,
        mock_list_general_run_events,
        mock_summary,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {"run_id": "run-general-progress", "runner_scope": "general", "status": "success"}
        mock_list_general_run_events.return_value = [
            {
                "event_id": "evt-1",
                "run_id": "run-general-progress",
                "seq": 1,
                "event_type": "tool_call_started",
                "status": "running",
                "label": "execute_command",
                "detail": "python3 /skill/scripts/parse_ppi_prescriptions.py --input /input/source.xlsx",
                "payload": {
                    "tool": "execute_command",
                    "args": {"command": "python3 /skill/scripts/parse_ppi_prescriptions.py --input /input/source.xlsx"},
                    "display_title": "解析 PPI 处方表",
                    "display_summary": "source.xlsx → result.json",
                },
                "created_at": "2026-04-01T00:00:00Z",
            },
            {
                "event_id": "evt-2",
                "run_id": "run-general-progress",
                "seq": 2,
                "event_type": "completed",
                "status": "done",
                "label": "completed",
                "detail": "",
                "payload": {"display_title": "运行完成", "display_summary": "生成 1 个结果文件"},
                "created_at": "2026-04-01T00:00:03Z",
            },
        ]
        mock_summary.return_value = {
            "event_count": 2,
            "current_event": mock_list_general_run_events.return_value[-1],
        }

        resp = self.client.get("/api/v1/skill-runs/run-general-progress/progress?after_seq=0")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["runner_scope"], "general")
        self.assertEqual(data["status"], "success")
        self.assertEqual(data["next_after_seq"], 2)
        self.assertEqual(data["event_count"], 2)
        self.assertEqual(data["current_step"]["title"], "运行完成")
        self.assertEqual(data["events"][0]["title"], "解析 PPI 处方表")
        self.assertEqual(data["events"][0]["summary"], "source.xlsx → result.json")
        self.assertNotIn("payload", data["events"][0])
        self.assertNotIn("detail", data["events"][0])
        self.assertNotIn("/input", str(data["events"][0]))
        self.assertEqual(data["events"][0]["group"], "tool_activity")
        self.assertFalse(data["technical_access"])
        mock_list_general_run_events.assert_called_once_with(self.mock_conn, "run-general-progress", after_seq=0)

    def test_workflow_progress_group_is_opaque_and_stable_per_step_iteration(self):
        from app.services.skill_run_router_service import _normalize_progress_event

        def projected(event_type: str, *, node_id: str, iteration_index=None):
            return _normalize_progress_event({
                "event_id": f"{event_type}-{iteration_index}",
                "run_id": "run-workflow",
                "seq": 1,
                "event_type": event_type,
                "status": "running",
                "label": "生成回答",
                "payload": {
                    "node_id": node_id,
                    "iteration_index": iteration_index,
                    "display_title": "生成回答",
                },
            })

        started = projected("workflow_node_started", node_id="internal-node-secret")
        finished = projected("workflow_node_finished", node_id="internal-node-secret")
        next_iteration = projected("workflow_node_started", node_id="internal-node-secret", iteration_index=1)

        self.assertEqual(started["group"], finished["group"])
        self.assertTrue(started["group"].startswith("workflow_step:"))
        self.assertNotIn("internal-node-secret", started["group"])
        self.assertNotEqual(started["group"], next_iteration["group"])

    @patch("app.services.skill_run_router_service.check_run_technical_access", return_value=False)
    @patch("app.services.skill_run_router_service.summarize_general_run_events")
    @patch("app.services.skill_run_router_service.list_general_run_events")
    @patch("app.services.skill_run_router_service.check_object_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.get_settings")
    def test_get_skill_runs_progress_reads_only_events_after_cursor(
        self,
        mock_settings,
        mock_fetch_one,
        _mock_acl,
        mock_list_general_run_events,
        mock_summary,
        _mock_technical_access,
    ):
        mock_settings.return_value.feature_general_engine = True
        mock_fetch_one.return_value = {
            "run_id": "run-general-incremental",
            "runner_scope": "general",
            "status": "running",
            "skill_id": "skill-1",
        }
        mock_list_general_run_events.return_value = [{
            "event_id": "evt-8",
            "run_id": "run-general-incremental",
            "seq": 8,
            "event_type": "workflow_node_started",
            "status": "running",
            "label": "生成摘要",
            "detail": "must not escape",
            "payload": {
                "display_title": "正在执行生成摘要",
                "display_summary": "工作流正在处理这一步",
                "command": "secret command",
            },
            "created_at": "2026-04-01T00:00:08Z",
        }]
        mock_summary.return_value = {
            # Simulate a row committed between the incremental read and the
            # summary. The cursor must stop at the row actually returned.
            "event_count": 9,
            "current_event": {
                **mock_list_general_run_events.return_value[0],
                "event_id": "evt-9",
                "seq": 9,
                "label": "生成摘要完成",
            },
        }

        resp = self.client.get("/api/v1/skill-runs/run-general-incremental/progress?after_seq=7")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual([item["seq"] for item in data["events"]], [8])
        self.assertEqual(data["next_after_seq"], 8)
        self.assertEqual(data["event_count"], 9)
        self.assertNotIn("command", str(data["events"]))
        mock_list_general_run_events.assert_called_once_with(
            self.mock_conn,
            "run-general-incremental",
            after_seq=7,
        )

    @patch("app.services.skill_run_router_service.check_run_technical_access", return_value=False)
    @patch("app.services.skill_run_router_service.summarize_review_run_events")
    @patch("app.services.skill_run_router_service.list_review_run_events")
    @patch("app.services.skill_run_router_service.get_progress", return_value={"events": []})
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_get_case_skill_runs_progress_clamps_db_cursor_to_returned_events(
        self,
        mock_fetch_one,
        _mock_acl,
        _mock_progress,
        mock_list_review_run_events,
        mock_summary,
        _mock_technical_access,
    ):
        mock_fetch_one.return_value = {
            "run_id": "run-case-incremental",
            "runner_scope": "case",
            "status": "running",
            "skill_id": "skill-case-1",
        }
        mock_list_review_run_events.return_value = [{
            "event_id": "evt-case-8",
            "run_id": "run-case-incremental",
            "seq": 8,
            "event_type": "workflow_node_started",
            "status": "running",
            "label": "核对依据",
            "detail": "internal detail",
            "payload": {"display_title": "正在核对依据"},
            "created_at": "2026-04-01T00:00:08Z",
        }]
        mock_summary.return_value = {
            # A later summary sees seq 9, but this read returned only seq 8.
            "event_count": 9,
            "current_event": {
                **mock_list_review_run_events.return_value[0],
                "event_id": "evt-case-9",
                "seq": 9,
                "label": "核对依据完成",
            },
        }

        resp = self.client.get("/api/v1/skill-runs/run-case-incremental/progress?after_seq=7")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual([item["seq"] for item in data["events"]], [8])
        self.assertEqual(data["next_after_seq"], 8)
        self.assertEqual(data["event_count"], 9)
        mock_list_review_run_events.assert_called_once_with(
            self.mock_conn,
            "run-case-incremental",
            after_seq=7,
        )

    @patch("app.services.skill_run_router_service.get_progress")
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_get_skill_runs_progress_returns_product_facing_case_events(
        self,
        mock_fetch_one,
        _mock_acl,
        mock_get_progress,
    ):
        mock_fetch_one.return_value = {"run_id": "run-case-progress", "runner_scope": "case", "status": "success"}
        mock_get_progress.return_value = {
            "events": [
                {"type": "enqueueing", "status": "enqueueing", "label": "排队中"},
                {"node": "extract_patient_facts", "status": "running", "label": "提取病例事实", "detail": "raw"},
                {"type": "complete", "status": "success", "node": "__complete__", "label": "完成任务"},
            ]
        }

        resp = self.client.get("/api/v1/skill-runs/run-case-progress/progress?after_seq=2")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["runner_scope"], "case")
        self.assertEqual(data["current_step"]["title"], "运行完成")
        self.assertEqual(len(data["events"]), 1)
        self.assertEqual(data["events"][0]["seq"], 3)
        self.assertEqual(data["events"][0]["title"], "运行完成")
        self.assertNotIn("payload", data["events"][0])
        self.assertNotIn("detail", data["events"][0])

        resp_all = self.client.get("/api/v1/skill-runs/run-case-progress/progress?after_seq=0")
        first_event = resp_all.json()["data"]["events"][0]
        self.assertEqual(first_event["title"], "排队中")
        self.assertEqual(first_event["category"], "system")

    @patch("app.services.skill_run_router_service._abort_review_workflow_job", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.record_review_cancelled_broadcast")
    @patch("app.services.skill_run_router_service.push_complete")
    @patch("app.services.skill_run_router_service.append_review_run_event")
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.execute")
    def test_post_skill_runs_cancel_case_queued_marks_cancelled(
        self,
        mock_execute,
        mock_fetch_one,
        _mock_acl,
        mock_append_event,
        mock_push_complete,
        mock_record_broadcast,
        mock_abort_job,
    ):
        mock_fetch_one.side_effect = [
            {
                "run_id": "run-case-cancel",
                "runner_scope": "case",
                "status": "queued",
                "owner_user_id": _TEST_USER_ID,
                "cancel_requested_at": None,
            },
            {
                "run_id": "run-case-cancel",
                "status": "queued",
                "owner_user_id": _TEST_USER_ID,
                "cancel_requested_at": None,
            },
            {
                "run_id": "run-case-cancel",
            },
            {
                "run_id": "run-case-cancel",
                "status": "queued",
                "cancel_requested_at": "2026-04-16T01:00:00Z",
            },
        ]

        resp = self.client.post("/api/v1/skill-runs/run-case-cancel/cancel")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["runner_scope"], "case")
        self.assertEqual(data["status"], "cancelled")
        self.assertTrue(data["cancel_requested"])
        mock_execute.assert_called_once()
        self.mock_conn.commit.assert_called_once()
        mock_append_event.assert_called_once()
        mock_push_complete.assert_called_once_with("run-case-cancel", "cancelled")
        mock_abort_job.assert_awaited_once()
        mock_record_broadcast.assert_called_once()

    @patch("app.services.skill_run_router_service._abort_review_workflow_job", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.record_review_cancelled_broadcast")
    @patch("app.services.skill_run_router_service.push_complete")
    @patch("app.services.skill_run_router_service.append_review_run_event")
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_post_skill_runs_cancel_case_is_idempotent_when_another_request_won(
        self,
        mock_fetch_one,
        _mock_acl,
        mock_append_event,
        mock_push_complete,
        mock_record_broadcast,
        mock_abort_job,
    ):
        mock_fetch_one.side_effect = [
            {
                "run_id": "run-case-cancel",
                "runner_scope": "case",
                "status": "running",
                "owner_user_id": _TEST_USER_ID,
                "cancel_requested_at": None,
            },
            {
                "run_id": "run-case-cancel",
                "status": "running",
                "owner_user_id": _TEST_USER_ID,
                "cancel_requested_at": None,
            },
            None,
            {
                "run_id": "run-case-cancel",
                "status": "running",
                "cancel_requested_at": "2026-04-16T01:00:00Z",
            },
        ]

        resp = self.client.post("/api/v1/skill-runs/run-case-cancel/cancel")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["status"], "cancel_requested")
        self.assertTrue(data["cancel_requested"])
        mock_abort_job.assert_not_awaited()
        self.mock_conn.commit.assert_not_called()
        mock_append_event.assert_not_called()
        mock_push_complete.assert_not_called()
        mock_record_broadcast.assert_not_called()

    @patch("app.services.skill_run_router_service._abort_review_workflow_job", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.push_event")
    @patch("app.services.skill_run_router_service.append_review_run_event")
    @patch("app.services.skill_run_router_service.check_review_read_access", return_value=None)
    @patch("app.services.skill_run_router_service.fetch_one")
    @patch("app.services.skill_run_router_service.execute")
    def test_post_skill_runs_cancel_case_running_sets_cancel_requested(
        self,
        mock_execute,
        mock_fetch_one,
        _mock_acl,
        mock_append_event,
        mock_push_event,
        mock_abort_job,
    ):
        mock_fetch_one.side_effect = [
            {
                "run_id": "run-case-running",
                "runner_scope": "case",
                "status": "running",
                "owner_user_id": _TEST_USER_ID,
                "cancel_requested_at": None,
            },
            {
                "run_id": "run-case-running",
                "status": "running",
                "owner_user_id": _TEST_USER_ID,
                "cancel_requested_at": None,
            },
            {
                "run_id": "run-case-running",
            },
            {
                "run_id": "run-case-running",
                "status": "running",
                "cancel_requested_at": "2026-04-16T01:00:00Z",
            },
        ]

        resp = self.client.post("/api/v1/skill-runs/run-case-running/cancel")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["status"], "running")
        self.assertTrue(data["cancel_requested"])
        mock_execute.assert_not_called()
        self.mock_conn.commit.assert_called_once()
        mock_append_event.assert_called_once()
        mock_abort_job.assert_awaited_once()
        mock_push_event.assert_called_once()

    @patch("app.api.v1.skill_runs.get_case_skill_run_review_detail")
    def test_get_skill_runs_case_detail_endpoint(self, mock_get_case_detail):
        mock_get_case_detail.return_value = {
            "run_id": "run-case-1",
            "status": "success",
            "case_name": "病例A",
            "findings": [],
        }

        resp = self.client.get("/api/v1/skill-runs/run-case-1/case-detail")

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["run_id"], "run-case-1")
        self.assertEqual(data["case_name"], "病例A")
        mock_get_case_detail.assert_called_once()

    @patch("app.api.v1.skill_runs.retry_case_skill_run", new_callable=AsyncMock)
    def test_post_skill_runs_retry_case_endpoint(self, mock_retry_case_skill_run):
        mock_retry_case_skill_run.return_value = {
            "run_id": "run-case-retry-1",
            "status": "queued",
            "runner_scope": "case",
        }

        resp = self.client.post(
            "/api/v1/skill-runs/run-case-1/retry",
            json={"reason": "manual_retry"},
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["run_id"], "run-case-retry-1")
        self.assertEqual(data["runner_scope"], "case")
        mock_retry_case_skill_run.assert_called_once()

    @patch("app.api.v1.skill_runs.retry_case_skill_run_attempt", new_callable=AsyncMock)
    def test_post_case_skill_run_retry_endpoint(self, mock_retry_case_skill_run_attempt):
        mock_retry_case_skill_run_attempt.return_value = {
            "run_id": "run-case-1",
            "status": "queued",
            "runner_scope": "case",
            "case_skill_run": {
                "case_skill_run_id": "csr-2",
                "skill_id": "skill-a",
                "capability_type": "chart_qc",
                "status": "pending",
                "sequence_no": 0,
                "attempt_no": 2,
                "is_active": True,
            },
        }

        resp = self.client.post(
            "/api/v1/skill-runs/run-case-1/case-skill-runs/csr-1/retry",
            json={"reason": "retry_failed_skill"},
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["run_id"], "run-case-1")
        self.assertEqual(data["case_skill_run"]["case_skill_run_id"], "csr-2")
        mock_retry_case_skill_run_attempt.assert_called_once()

    @patch("app.api.v1.skill_runs.get_settings")
    def test_post_skill_runs_retry_returns_503_when_create_is_disabled(self, mock_settings):
        mock_settings.return_value.skill_runs_create_accept = False

        resp = self.client.post(
            "/api/v1/skill-runs/run-case-1/retry",
            json={"reason": "manual_retry"},
        )

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.headers["retry-after"], "1800")
        self.assertEqual(resp.json()["detail"]["error"], "skill_runs_create_disabled")

    @patch("app.api.v1.skill_runs.set_case_skill_run_visibility")
    def test_patch_skill_runs_visibility_case_endpoint(self, mock_set_visibility):
        mock_set_visibility.return_value = {
            "run_id": "run-case-1",
            "visibility_scope": "shared",
            "runner_scope": "case",
        }

        resp = self.client.patch(
            "/api/v1/skill-runs/run-case-1/visibility",
            json={"visibility_scope": "shared"},
        )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()["data"]
        self.assertEqual(data["visibility_scope"], "shared")
        self.assertEqual(data["runner_scope"], "case")
        mock_set_visibility.assert_called_once()


if __name__ == "__main__":
    unittest.main()


class TestEncounterRequestTransport(_SkillRunsApiBase):
    def test_ordinary_empty_input_still_rejected_before_queuing(self):
        from app.services import skill_run_router_service as routing
        skill = {'skill_id': 'sk-text', 'skill_scope': 'general', 'execution_profile': 'general_flexible'}
        with patch.object(routing, '_ensure_general_engine_enabled'), patch.object(
                routing, '_load_skill_route_meta', return_value=skill), patch.object(routing, 'create_general_task') as create:
            response = self.client.post('/api/v1/skill-runs', json={'skill_id': 'sk-text', 'general_input': {'query': ''}})
            self.assertEqual(response.status_code, 422, response.text)
            create.assert_not_called()

    def test_queued_and_streaming_preserve_raw_resource_for_launch_validation(self):
        from app.services import skill_run_router_service as routing
        resource = {'encounter_id': 'encounter-1', 'version_id': 'version-1'}
        skill = {'skill_id': 'sk-record', 'skill_scope': 'general', 'execution_profile': 'general_flexible'}
        version = {'runtime_mode': 'deep_agent', 'runtime_adapter': 'deep_agent',
                   'execution_protocol': 'tool_runtime_v1', 'input_schema_json':
                   '{"fields":[{"key":"record","type":"encounter","required":true}]}'}
        async def finished():
            yield 'd:{"finishReason":"stop","usage":{"promptTokens":0,"completionTokens":0}}\n'
        with patch.object(routing, '_ensure_general_engine_enabled'), patch.object(
                routing, '_load_skill_route_meta', return_value=skill), patch.object(
                routing, 'create_general_task', return_value={'run_id': 'queued', 'status': 'queued'}) as queued:
            response = self.client.post('/api/v1/skill-runs', json={
                'skill_id': 'sk-record', 'general_input': {'record': resource}})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(queued.call_args.args[1]['general_input'], {'record': resource})
            self.assertEqual(queued.call_args.args[1]['input_text'], '')
        with patch.object(routing, '_ensure_general_engine_enabled'), patch.object(
                routing, '_load_skill_route_meta', return_value=skill), patch.object(
                routing, 'resolve_public_run_target', return_value={'skill': skill, 'version': version, 'can_run': True}), patch.object(
                routing, 'stream_skill_run', return_value=('stream', finished())) as stream:
            response = self.client.post('/api/v1/skill-runs', json={
                'skill_id': 'sk-record', 'general_input': {'record': resource}, 'runtime_options': {'stream': True}})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(stream.call_args.kwargs['inputs'], {'record': resource})
        for stream in (False, True):
            with patch.object(routing, '_ensure_general_engine_enabled'), patch.object(
                    routing, '_load_skill_route_meta', return_value=skill), patch.object(
                    routing, 'resolve_public_run_target', return_value={'skill': skill, 'version': version, 'can_run': True}):
                response = self.client.post('/api/v1/skill-runs', json={
                    'skill_id': 'sk-record', 'general_input': {'record': resource}, 'case_id': 'old-case',
                    'runtime_options': {'stream': stream}})
                self.assertEqual(response.status_code, 422, response.text)
