from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _mock_member():
    from app.schemas.auth import CurrentUser

    return CurrentUser(
        user_id="member-1",
        role="member",
        display_name="Member",
        auth_method="test",
        department="pharmacy",
        is_department_head=False,
    )


class TestReviewsApiCompat(unittest.TestCase):
    def setUp(self):
        from app.api.v1.reviews import router as reviews_router

        self.app = FastAPI()
        self.app.include_router(reviews_router, prefix="/api/v1")
        self.client = TestClient(self.app, raise_server_exceptions=False)
        self.mock_conn = MagicMock()

        from app.api.deps import get_current_user, get_db

        self.app.dependency_overrides[get_db] = lambda: self.mock_conn
        self.app.dependency_overrides[get_current_user] = _mock_member

    def tearDown(self):
        self.app.dependency_overrides.clear()

    @patch("app.api.v1.reviews.list_skill_runs")
    def test_get_reviews_delegates_to_skill_runs_list(self, mock_list_skill_runs):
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

        resp = self.client.get("/api/v1/reviews", params={"keyword": "病例A"})

        self.assertEqual(resp.status_code, 200)
        body = resp.json()["data"]
        self.assertEqual(body["items"][0]["run_id"], "run-1")
        self.assertEqual(mock_list_skill_runs.call_args.kwargs["keyword"], "病例A")

    @patch("app.api.v1.reviews.get_case_skill_run_review_detail")
    def test_get_review_detail_delegates_to_case_skill_run_detail(self, mock_get_detail):
        mock_get_detail.return_value = {
            "run_id": "run-case-1",
            "status": "success",
            "final_outcome": "normal",
            "findings": [],
            "model_info": "test",
            "skill_versions_used": [],
        }

        resp = self.client.get("/api/v1/reviews/run-case-1")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["run_id"], "run-case-1")
        self.assertEqual(mock_get_detail.call_args.kwargs["user_id"], "member-1")

    @patch("app.api.v1.reviews.approve_case_skill_run")
    def test_approve_review_delegates_to_skill_run_wrapper(self, mock_approve):
        mock_approve.return_value = {
            "run_id": "run-case-1",
            "approval_status": "approved",
            "runner_scope": "case",
        }

        resp = self.client.post("/api/v1/reviews/run-case-1/approve")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["approval_status"], "approved")
        self.assertEqual(mock_approve.call_args.kwargs["user_id"], "member-1")

    @patch("app.api.v1.reviews.set_case_skill_run_visibility")
    def test_set_review_visibility_delegates_to_skill_run_wrapper(self, mock_set_visibility):
        mock_set_visibility.return_value = {
            "run_id": "run-case-1",
            "visibility_scope": "shared",
            "runner_scope": "case",
        }

        resp = self.client.patch(
            "/api/v1/reviews/run-case-1/visibility",
            json={"visibility_scope": "shared"},
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["data"]["visibility_scope"], "shared")
        self.assertEqual(mock_set_visibility.call_args.kwargs["visibility_scope"], "shared")

    def test_post_reviews_retry_returns_410_with_skill_runs_link(self):
        resp = self.client.post(
            "/api/v1/reviews/run-case-1/retry",
            json={"reason": "manual_retry"},
        )

        self.assertEqual(resp.status_code, 410)
        self.assertEqual(resp.json()["detail"]["error"], "reviews_retry_deprecated")
        self.assertEqual(resp.headers["link"], '</api/v1/skill-runs>; rel="successor-version"')

    def test_get_reviews_progress_returns_410_with_skill_runs_link(self):
        resp = self.client.get("/api/v1/reviews/run-case-1/progress")

        self.assertEqual(resp.status_code, 410)
        self.assertEqual(resp.json()["detail"]["error"], "reviews_progress_deprecated")
        self.assertEqual(resp.headers["link"], '</api/v1/skill-runs>; rel="successor-version"')
