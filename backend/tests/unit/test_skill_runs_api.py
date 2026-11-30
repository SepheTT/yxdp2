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
    def setUp(self):
        super().setUp()
        self.mock_conn.execute.return_value.fetchone.return_value = {
            "visibility_scope": "shared", "status": "published", "execution_profile": "general_flexible",
            "version_label": "v1",
        }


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


class TestSkillRunsExport(_SkillRunsApiBase):
    @patch("app.services.skill_run_router_service.fetch_all")
    def test_export_with_runs_but_no_author_shaped_results_returns_business_404(self, fetch_all):
        fetch_all.side_effect = [[dict(run_id="synthetic")], []]
        response = self.client.get("/api/v1/skill-runs/export", params={"skill_id": "synthetic-skill"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "no_author_results_to_export"})
        self.assertEqual(fetch_all.call_count, 2)
        self.assertIn("gr.author_result_json IS NOT NULL", fetch_all.call_args_list[1].args[1])

    @patch("app.services.skill_run_router_service.fetch_all", return_value=[])
    def test_export_no_runs_keeps_existing_404(self, fetch_all):
        response = self.client.get("/api/v1/skill-runs/export", params={"skill_id": "synthetic-skill"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json(), {"detail": "no_runs_to_export"})
        fetch_all.assert_called_once()

    @patch("app.services.skill_run_router_service.fetch_all")
    def test_export_author_shaped_result_keeps_workbook(self, fetch_all):
        from io import BytesIO
        import json
        from openpyxl import load_workbook

        author = dict(shape=dict(kind="row", fields=[dict(key="reason", label="核对理由", type="text")]),
                      state="done", values=dict(reason="合成结果正文"))
        run = dict(run_id="synthetic", parent_run_id=None, created_at="2026-11-24T01:02:03Z",
                   skill_version_id="v1", version_label="初版", status="success",
                   author_result_json=json.dumps(author))
        fetch_all.side_effect = [[dict(run_id=run["run_id"])], [run], []]
        response = self.client.get("/api/v1/skill-runs/export", params={"skill_id": "synthetic-skill"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertEqual(response.headers["cache-control"], "private, no-store")
        book = load_workbook(BytesIO(response.content))
        self.assertEqual(book.sheetnames, ["版本 初版"])
        self.assertEqual(list(book.active.values), [
            ("对象", "状态", "核对理由", "说明", "出处", "人工修改"),
            ("2026-11-24 01:02", "完成", "合成结果正文", None, None, None),
        ])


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
        filtered = self.client.get("/api/v1/skill-runs", params={"result_status":"attention", "only_mine":"true",
                                                                  "include_filter_choices":"false"})
        self.assertEqual(filtered.status_code, 200)
        kwargs = mock_list_skill_runs.call_args.kwargs
        self.assertEqual(kwargs["result_status"], "attention")
        self.assertTrue(kwargs["only_mine"])
        self.assertFalse(kwargs["include_filter_choices"])
        self.assertEqual(self.client.get("/api/v1/skill-runs", params={"result_status":"invalid"}).status_code, 422)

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
            {"skill_id": "sk-general", "skill_version_id": "actual-v1", "skill_name": "合成能力", "version_label": "v1", "operator_display_name": "运行成员"},
            None,  # no encounter binding
            {"user_id": "user-1", "author_result_json": None},
            {"calls": 0, "tokens": 0},  # model usage audit: none recorded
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
        self.assertEqual(data["capability_name"], "合成能力")
        self.assertEqual(data["capability_version_id"], "actual-v1")
        self.assertEqual(data["operator_display_name"], "运行成员")
        self.assertEqual(data["runner_scope"], "general")
        self.assertEqual(data["ability_kind"], "workflow")
        self.assertEqual(data["primary_skill_id"], "sk-general")
        self.assertEqual(data["analysis_result"]["output"], "护士站电话：12345")
        self.assertEqual(data["derived_views_status"], "skipped")
        self.assertEqual(data["warnings"], [])
        self.assertNotIn("trace", data)
        self.assertIsNone(data["workflow_trace"])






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
        self.assertEqual([event['title'] for event in data['events']], ['运行完成'])
        self.assertNotIn('source.xlsx', str(data))
        self.assertNotIn('execute_command', str(data))
        self.assertIsNone(data["events"][0]["summary"])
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












if __name__ == "__main__":
    unittest.main()


class TestEncounterRequestTransport(_SkillRunsApiBase):
    def setUp(self):
        super().setUp()
        self.mock_conn.execute.return_value.fetchone.return_value = {
            "visibility_scope": "shared", "status": "published", "execution_profile": "general_flexible",
            "version_label": "v1",
        }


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
