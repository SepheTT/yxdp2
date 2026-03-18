"""Tests for skills import endpoint auth (PR2: require_role)."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser


def _mock_admin():
    return CurrentUser(user_id="admin", role="admin", display_name="Admin", auth_method="test")


def _mock_viewer():
    return CurrentUser(user_id="viewer", role="viewer", display_name="Viewer", auth_method="test")


def _make_client(role: str = "admin") -> TestClient:
    from fastapi import FastAPI
    from app.api.v1.skills import router

    app = FastAPI()
    app.include_router(router)

    mock_conn = MagicMock()
    app.dependency_overrides[get_db] = lambda: mock_conn
    if role == "admin":
        app.dependency_overrides[get_current_user] = _mock_admin
    else:
        app.dependency_overrides[get_current_user] = _mock_viewer

    return TestClient(app, raise_server_exceptions=False)


class TestSkillsImportRequireRole(unittest.TestCase):
    def test_import_markdown_viewer_returns_403(self) -> None:
        client = _make_client(role="viewer")
        resp = client.post(
            "/skills/import-markdown",
            files={"file": ("demo.md", b"---\nname: Demo\ndescription: Demo\n---\nbody", "text/markdown")},
        )
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.v1.skills.create_skill_from_markdown", return_value={"skill_id": "sk-1", "version_id": "v-1"})
    def test_import_markdown_admin_returns_200(self, _mock_import) -> None:
        client = _make_client(role="admin")
        resp = client.post(
            "/skills/import-markdown",
            files={"file": ("demo.md", b"---\nname: Demo\ndescription: Demo\n---\nbody", "text/markdown")},
        )
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
