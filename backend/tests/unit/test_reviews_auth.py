"""Tests for reviews endpoint auth (require_admin on list, detail, export)."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient


def _make_client() -> TestClient:
    """Build a TestClient using the real reviews router with mocked DB."""
    from fastapi import FastAPI
    from app.api.v1.reviews import router
    from app.api.deps import get_db

    app = FastAPI()
    app.include_router(router)  # router already has prefix="/reviews"

    # Override get_db so we don't need a real connection
    mock_conn = MagicMock()
    app.dependency_overrides[get_db] = lambda: mock_conn

    return TestClient(app, raise_server_exceptions=False)


class TestReviewsRequireAdmin(unittest.TestCase):
    """Verify that list, detail, and export endpoints reject unauthenticated requests."""

    def setUp(self):
        self.client = _make_client()

    # --- GET /reviews (list) ---

    @patch("app.api.deps.get_settings")
    def test_list_no_token_returns_403(self, mock_settings):
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.get("/reviews")
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.deps.get_settings")
    @patch("app.services.review_service.list_reviews", return_value={"items": [], "total": 0})
    def test_list_with_token_returns_200(self, _mock_svc, mock_settings):
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.get("/reviews", headers={"X-Admin-Token": "secret"})
        self.assertEqual(resp.status_code, 200)

    # --- GET /reviews/{run_id} (detail) ---

    @patch("app.api.deps.get_settings")
    def test_detail_no_token_returns_403(self, mock_settings):
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.get("/reviews/run-123")
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.deps.get_settings")
    @patch("app.api.v1.reviews.get_review_detail", return_value={"run_id": "run-123", "status": "success"})
    def test_detail_with_token_returns_200(self, _mock_svc, mock_settings):
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.get("/reviews/run-123", headers={"X-Admin-Token": "secret"})
        self.assertEqual(resp.status_code, 200)

    # --- GET /reviews/{run_id}/export ---

    @patch("app.api.deps.get_settings")
    def test_export_no_token_returns_403(self, mock_settings):
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.get("/reviews/run-123/export?format=markdown")
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.deps.get_settings")
    @patch("app.api.v1.reviews.export_report", return_value=("# Report", "text/markdown"))
    def test_export_with_token_returns_200(self, _mock_svc, mock_settings):
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.get(
            "/reviews/run-123/export?format=markdown",
            headers={"X-Admin-Token": "secret"},
        )
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
