from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser


def _external_row() -> dict:
    return {
        "external_run_id": "ext-run-1",
        "tenant_id": "tenant-1",
        "tenant_name": "承德医院",
        "exposure_id": "exp-1",
        "external_skill_id": "chart_qc_0603.v1",
        "adapter_kind": "case_review_pdf",
        "skill_id": "skill-1",
        "skill_code": "chart_qc_0603",
        "skill_name": "病历质控0603",
        "skill_version_id": "version-1",
        "version_label": "v1",
        "mode": "production",
        "status": "failed",
        "idempotency_key": "external-smoke:profile:chart_qc_0603.v1:1",
        "request_json": json.dumps({"options": {"client_reference_id": "external-smoke:case"}}),
        "error_json": json.dumps({"code": "INTERNAL_RUN_FAILED", "message": "患者张三 ZY0010000012345 失败"}),
        "worker_id": "worker-1",
        "worker_attempts": 1,
        "created_at": "2026-06-13T10:00:00Z",
        "started_at": "2026-06-13T10:01:00Z",
        "completed_at": "2026-06-13T10:02:00Z",
    }


def _general_row() -> dict:
    return {
        "run_id": "gen-run-1",
        "external_run_id": "ext-run-1",
        "runtime_origin": "external",
        "skill_id": "skill-1",
        "skill_code": "chart_qc_0603",
        "skill_name": "病历质控0603",
        "skill_version_id": "version-1",
        "version_label": "v1",
        "status": "completed",
        "error_text": "",
        "error_stage": "",
        "runtime_mode": "default",
        "execution_protocol": "code_block_v1",
        "output_artifacts_json": json.dumps([{"path": "/output/result.json", "status": "present"}]),
        "created_at": "2026-06-13T10:01:00Z",
    }


def _review_row() -> dict:
    return {
        "run_id": "review-run-1",
        "external_run_id": "ext-run-1",
        "runtime_origin": "external",
        "skill_id": "skill-1",
        "skill_code": "chart_qc_0603",
        "skill_name": "病历质控0603",
        "status": "failed",
        "final_outcome": "blocked",
        "result_schema_version": "case_review_report/v1",
        "derived_views_status": "skipped",
        "overall_risk_level": "unknown",
        "error_text": "患者张三 ZY0010000012345 OCR失败",
        "created_at": "2026-06-13T10:01:00Z",
    }


def _qc_row() -> dict:
    return {
        "qc_run_id": "qc-active",
        "review_run_id": "review-run-1",
        "run_type": "full",
        "parser_version": "v1",
        "rulebase_version": "rules",
        "prompt_version": "prompt",
        "model_name": "MiniMax-M2.7",
        "skill_id": "skill-1",
        "status": "failed",
        "attempt_no": 2,
        "is_active": True,
        "superseded_by": None,
        "execution_path": "v1",
        "error_text": "姓名:张三 住院号:ZY0010000012345",
    }


class RuntimeDiagnosticServiceTests(unittest.TestCase):
    def test_not_found_returns_report_not_exception(self):
        from app.services.runtime_diagnostic_service import build_runtime_diagnostic

        with patch("app.services.runtime_diagnostic_service.fetch_one", return_value=None), \
             patch("app.services.runtime_diagnostic_service.fetch_all", return_value=[]):
            report = build_runtime_diagnostic(MagicMock(), "missing-run")

        self.assertFalse(report["ok"])
        self.assertEqual(report["run_family"], "not_found")
        self.assertIn("run not found", report["blockers"])

    def test_external_run_ambiguous_and_redacts_phi_sources(self):
        from app.services.runtime_diagnostic_service import build_runtime_diagnostic

        def fake_fetch_one(_conn, query, _params=()):
            if "FROM external_skill_runs" in query:
                return _external_row()
            if "FROM general_runs" in query and "gr.external_run_id" in query:
                return _general_row()
            if "FROM review_runs" in query and "rr.external_run_id" in query:
                return _review_row()
            if "FROM qc_run" in query:
                return _qc_row()
            return None

        def fake_fetch_all(_conn, query, _params=()):
            if "FROM external_run_artifacts" in query:
                return [
                    {
                        "artifact_id": "art-1",
                        "client_file_id": "client-1",
                        "content_type": "application/pdf",
                        "sha256": "abc",
                        "size_bytes": 123,
                        "imported_file_id": "file-1",
                        "original_name": "ZY0010000012345-张三.pdf",
                        "created_at": "2026-06-13T10:00:00Z",
                    }
                ]
            if "FROM general_run_events" in query:
                return [
                    {
                        "seq": 2,
                        "event_type": "finalize",
                        "status": "failed",
                        "label": "finalize",
                        "detail": "患者张三 ZY0010000012345",
                        "payload_json": json.dumps({"patient": "张三"}),
                        "created_at": "t2",
                    },
                    {
                        "seq": 1,
                        "event_type": "submitted",
                        "status": "ok",
                        "label": "submitted",
                        "detail": "",
                        "payload_json": "",
                        "created_at": "t1",
                    },
                ]
            if "FROM review_run_events" in query:
                return [
                    {
                        "seq": 1,
                        "event_type": "parse",
                        "status": "failed",
                        "label": "parse",
                        "detail": "姓名:张三",
                        "payload_json": json.dumps({"住院号": "ZY0010000012345"}),
                        "created_at": "t3",
                    }
                ]
            return []

        with patch("app.services.runtime_diagnostic_service.fetch_one", side_effect=fake_fetch_one), \
             patch("app.services.runtime_diagnostic_service.fetch_all", side_effect=fake_fetch_all):
            report = build_runtime_diagnostic(MagicMock(), "ext-run-1")

        rendered = json.dumps(report, ensure_ascii=False)
        self.assertEqual(report["run_family"], "ambiguous")
        self.assertEqual(report["internal_runs"]["review"]["current_qc_run"]["qc_run_id"], "qc-active")
        self.assertEqual([item["seq"] for item in report["timeline"] if item["run_kind"] == "general"], [1, 2])
        self.assertNotIn("张三", rendered)
        self.assertNotIn("ZY0010000012345", rendered)
        self.assertNotIn("ZY0010000012345-张三.pdf", rendered)
        self.assertNotIn("payload_json", rendered)
        self.assertNotIn("detail\":\"患者", rendered)
        self.assertNotIn("safety", report)

    def test_external_clinical_adapter_without_internal_run_is_review_family(self):
        from app.services.runtime_diagnostic_service import build_runtime_diagnostic

        external = {**_external_row(), "adapter_kind": "clinical_table_batch", "status": "accepted"}

        def fake_fetch_one(_conn, query, _params=()):
            if "FROM external_skill_runs" in query:
                return external
            if "FROM general_runs" in query or "FROM review_runs" in query:
                return None
            return None

        with patch("app.services.runtime_diagnostic_service.fetch_one", side_effect=fake_fetch_one), \
             patch("app.services.runtime_diagnostic_service.fetch_all", return_value=[]):
            report = build_runtime_diagnostic(MagicMock(), "ext-run-1")

        self.assertEqual(report["run_family"], "external_review_run")
        self.assertTrue(report["ok"])

    def test_internal_general_run_path_resolves_without_external(self):
        from app.services.runtime_diagnostic_service import build_runtime_diagnostic

        def fake_fetch_one(_conn, query, _params=()):
            if "FROM external_skill_runs" in query:
                return None
            if "FROM general_runs" in query and "gr.run_id" in query:
                return {**_general_row(), "external_run_id": None}
            if "FROM review_runs" in query:
                return None
            return None

        with patch("app.services.runtime_diagnostic_service.fetch_one", side_effect=fake_fetch_one), \
             patch("app.services.runtime_diagnostic_service.fetch_all", return_value=[]):
            report = build_runtime_diagnostic(MagicMock(), "gen-run-1")

        self.assertEqual(report["run_family"], "internal_general_run")
        self.assertEqual(report["resolved_identity"]["internal_run_id"], "gen-run-1")


class RuntimeDiagnosticsApiTests(unittest.TestCase):
    def test_runtime_diagnostics_requires_admin(self):
        from app.api.v1.runtime_diagnostics import router

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_db] = lambda: MagicMock()
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="member-1",
            role="member",
            display_name="Member",
            auth_method="test",
        )

        resp = TestClient(app, raise_server_exceptions=False).get("/platform/runtime-diagnostics/run-1")

        self.assertEqual(resp.status_code, 403)


class EffectiveConfigReportTests(unittest.TestCase):
    @staticmethod
    def _load_script():
        path = Path(__file__).resolve().parents[3] / "scripts" / "report_effective_offline_config.py"
        spec = importlib.util.spec_from_file_location("report_effective_offline_config", path)
        module = importlib.util.module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(module)
        return module

    def test_effective_config_report_is_v2_with_status_fields(self):
        module = self._load_script()
        with patch.dict(
            "os.environ",
            {
                "MODEL_REGISTRY_ENABLED": "false",
                "VLM_OCR_MAX_PAGES": "100",
                "VLLM_MAX_PAGES": "100",
                "EMBEDDING_API_BASE": "http://embedding.local",
            },
            clear=False,
        ):
            report = module.build_report()

        self.assertEqual(report["schema_version"], "effective-offline-config-summary/v2")
        self.assertIs(report["ok"], True)
        self.assertEqual(report["llm"]["effective_mode"], "legacy")
        self.assertEqual(report["ocr"]["status"], "consistent")
        self.assertEqual(report["embedding"]["provider"], "configured")
        self.assertIn("blockers", report)
        self.assertIn("next_actions", report)
        markdown = module.render_markdown(report)
        self.assertIn("Effective Offline Config Summary", markdown)
        self.assertIn("MODEL_REGISTRY_ENABLED", markdown)


if __name__ == "__main__":
    unittest.main()
