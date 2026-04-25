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


class TestChartQcRouterPreflight(unittest.TestCase):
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

    @patch("app.services.skill_run_router_service.fetch_one")
    def test_chart_qc_misrouted_to_general_is_rejected(self, mock_fetch_one):
        mock_fetch_one.return_value = {
            "skill_id": "sk-chart-qc",
            "skill_scope": "general",
            "capability_type": "chart_qc",
            "execution_profile": "general_flexible",
            "runtime_adapter": "prompt",
            "domain_engine": "general",
        }

        resp = self.client.post(
            "/api/v1/skill-runs",
            json={"skill_id": "sk-chart-qc", "general_input": {"query": "test"}},
        )

        self.assertEqual(resp.status_code, 422)
        body = resp.json()
        self.assertEqual(body["detail"]["error"], "chart_qc_invalid_runner_scope")

    @patch("app.services.skill_run_router_service.write_run_manifest")
    @patch("app.services.skill_run_router_service.upsert_qc_run_overlay")
    @patch("app.services.skill_run_router_service.create_review_queued", new_callable=AsyncMock)
    @patch("app.services.skill_run_router_service.fetch_one")
    def test_chart_qc_case_run_passes_preflight_and_writes_overlay(
        self,
        mock_fetch_one,
        mock_create_review_queued,
        mock_upsert_qc_run_overlay,
        mock_write_run_manifest,
    ):
        mock_fetch_one.side_effect = [
            {
                "skill_id": "sk-chart-qc",
                "skill_scope": "case",
                "capability_type": "chart_qc",
                "execution_profile": "medical_strict",
                "runtime_adapter": "workflow",
                "domain_engine": "clinical",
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
        mock_create_review_queued.return_value = ("run-case-1", "queued")
        mock_upsert_qc_run_overlay.return_value = {"qc_run_id": "run-case-1", "review_run_id": "run-case-1"}

        resp = self.client.post("/api/v1/skill-runs", json={"skill_id": "sk-chart-qc", "case_id": "case-1"})

        self.assertEqual(resp.status_code, 200)
        mock_upsert_qc_run_overlay.assert_called_once_with(
            self.mock_conn,
            review_run_id="run-case-1",
            run_type="full",
            skill_id="sk-chart-qc",
            capability_type="chart_qc",
        )
        mock_write_run_manifest.assert_called_once()


if __name__ == "__main__":
    unittest.main()
