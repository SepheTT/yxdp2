"""Tests for reviews endpoint auth (require_role on list, detail, export)."""
from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser

_ADMIN_USER = CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test")
_VIEWER_USER = CurrentUser(user_id="viewer-1", role="viewer", display_name="Viewer", auth_method="test")


def _make_client(*, user: CurrentUser | None = None) -> TestClient:
    """Build a TestClient using the real reviews router with mocked DB.

    If user is None, no get_current_user override is set (simulates unauthenticated).
    """
    from fastapi import FastAPI
    from app.api.v1.reviews import router

    app = FastAPI()
    app.include_router(router)  # router already has prefix="/reviews"

    # Override get_db so we don't need a real connection
    mock_conn = MagicMock()
    app.dependency_overrides[get_db] = lambda: mock_conn

    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user

    return TestClient(app, raise_server_exceptions=False)


class TestReviewsRequireRole(unittest.TestCase):
    """Verify that list, detail, and export endpoints reject unauthenticated / low-role requests."""

    def setUp(self):
        from app.core.config import get_settings

        self._auth_debug_patch = patch.dict(os.environ, {"AUTH_DEBUG_MODE": "false"}, clear=False)
        self._auth_debug_patch.start()
        get_settings.cache_clear()

    def tearDown(self):
        from app.core.config import get_settings

        self._auth_debug_patch.stop()
        get_settings.cache_clear()

    # --- GET /reviews (list) ---

    def test_list_no_auth_returns_401(self):
        client = _make_client()  # no user override → get_current_user raises 401
        resp = client.get("/reviews")
        self.assertEqual(resp.status_code, 401)

    @patch("app.services.review_service.list_reviews", return_value={"items": [], "total": 0})
    def test_list_viewer_returns_200(self, _mock_svc):
        client = _make_client(user=_VIEWER_USER)
        resp = client.get("/reviews")
        self.assertEqual(resp.status_code, 200)

    @patch("app.services.review_service.list_reviews", return_value={"items": [], "total": 0})
    def test_list_with_admin_returns_200(self, _mock_svc):
        client = _make_client(user=_ADMIN_USER)
        resp = client.get("/reviews")
        self.assertEqual(resp.status_code, 200)

    # --- GET /reviews/{run_id} (detail) ---

    def test_detail_no_auth_returns_401(self):
        client = _make_client()
        resp = client.get("/reviews/run-123")
        self.assertEqual(resp.status_code, 401)

    @patch("app.api.v1.reviews.get_review_detail", return_value={"run_id": "run-123", "status": "success"})
    def test_detail_with_admin_returns_200(self, _mock_svc):
        client = _make_client(user=_ADMIN_USER)
        resp = client.get("/reviews/run-123")
        self.assertEqual(resp.status_code, 200)

    # --- GET /reviews/{run_id}/export ---

    def test_export_no_auth_returns_401(self):
        client = _make_client()
        resp = client.get("/reviews/run-123/export?format=markdown")
        self.assertEqual(resp.status_code, 401)

    @patch("app.api.v1.reviews.export_report", return_value=("# Report", "text/markdown"))
    @patch("app.api.v1.reviews.fetch_one", return_value={"status": "success", "approval_status": "none"})
    @patch("app.services.review_access_policy.check_review_read_access", return_value=None)
    def test_export_with_admin_returns_200(self, _mock_acl, _mock_run, _mock_export):
        client = _make_client(user=_ADMIN_USER)
        resp = client.get(
            "/reviews/run-123/export?format=markdown",
        )
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
