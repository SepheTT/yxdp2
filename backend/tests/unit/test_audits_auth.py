"""Tests for audits endpoint auth and document access audit route."""
from __future__ import annotations

import os
import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser

_ADMIN_USER = CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test")
_MEMBER_USER = CurrentUser(user_id="member-1", role="member", display_name="Member", auth_method="test")
_VIEWER_USER = CurrentUser(user_id="viewer-1", role="viewer", display_name="Viewer", auth_method="test")


def _make_client(*, user: CurrentUser | None = None) -> TestClient:
    from fastapi import FastAPI
    from app.api.v1.audits import router

    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[get_db] = lambda: MagicMock()
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app, raise_server_exceptions=False)


class TestAuditsRequireAdmin(unittest.TestCase):
    def setUp(self):
        from app.core.config import get_settings

        self._auth_debug_patch = patch.dict(os.environ, {"AUTH_DEBUG_MODE": "false"}, clear=False)
        self._auth_debug_patch.start()
        get_settings.cache_clear()

    def tearDown(self):
        from app.core.config import get_settings

        self._auth_debug_patch.stop()
        get_settings.cache_clear()

    def test_review_audits_no_auth_returns_401(self):
        client = _make_client()
        resp = client.get("/audits")
        self.assertEqual(resp.status_code, 401)

    def test_review_audits_viewer_returns_403(self):
        client = _make_client(user=_VIEWER_USER)
        resp = client.get("/audits")
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.v1.audits.list_general_task_audits", return_value={"items": [], "total": 0, "page": 1, "page_size": 50})
    def test_current_audit_only_calls_service_for_admin(self, mock_service):
        for user, expected_status in ((None, 401), (_VIEWER_USER, 403), (_MEMBER_USER, 403)):
            with self.subTest(user=user):
                with _make_client(user=user) as client:
                    self.assertEqual(client.get("/audits/general-tasks?result_status=manual").status_code, expected_status)
        mock_service.assert_not_called()
        with _make_client(user=_ADMIN_USER) as client:
            self.assertEqual(client.get("/audits/general-tasks?result_status=manual").status_code, 200)
            self.assertEqual(client.get("/audits/general-tasks?result_status=invalid").status_code, 422)
        mock_service.assert_called_once()
        self.assertEqual(mock_service.call_args.kwargs["result_status"], "manual")

    @patch("app.api.v1.audits.list_review_document_access_audits", return_value={"items": [], "total": 0, "page": 1, "page_size": 50})
    def test_document_access_audits_admin_returns_200(self, _mock_svc):
        client = _make_client(user=_ADMIN_USER)
        resp = client.get("/audits/document-access?source_kind=kb&access_type=download")
        self.assertEqual(resp.status_code, 200)

    @patch("app.api.v1.audits.list_review_document_access_audits", return_value={"items": [], "total": 0, "page": 1, "page_size": 50})
    def test_document_access_audits_viewer_returns_403(self, _mock_svc):
        client = _make_client(user=_VIEWER_USER)
        resp = client.get("/audits/document-access")
        self.assertEqual(resp.status_code, 403)
        _mock_svc.assert_not_called()


if __name__ == "__main__":
    unittest.main()
