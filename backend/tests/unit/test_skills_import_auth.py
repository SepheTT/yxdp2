"""Tests for skills import endpoint auth."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient


def _make_client() -> TestClient:
    from fastapi import FastAPI
    from app.api.v1.skills import router
    from app.api.deps import get_db

    app = FastAPI()
    app.include_router(router)

    mock_conn = MagicMock()
    app.dependency_overrides[get_db] = lambda: mock_conn

    return TestClient(app, raise_server_exceptions=False)


class TestSkillsImportRequireAdmin(unittest.TestCase):
    def setUp(self) -> None:
        self.client = _make_client()

    @patch("app.api.deps.get_settings")
    def test_import_markdown_without_token_returns_403(self, mock_settings) -> None:
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.post(
            "/skills/import-markdown",
            files={"file": ("demo.md", b"---\nname: Demo\ndescription: Demo\n---\nbody", "text/markdown")},
        )
        self.assertEqual(resp.status_code, 403)

    @patch("app.api.deps.get_settings")
    @patch("app.api.v1.skills.create_skill_from_markdown", return_value={"skill_id": "sk-1", "version_id": "v-1"})
    def test_import_markdown_with_token_returns_200(self, _mock_import, mock_settings) -> None:
        mock_settings.return_value.admin_token = "secret"
        resp = self.client.post(
            "/skills/import-markdown",
            headers={"X-Admin-Token": "secret"},
            files={"file": ("demo.md", b"---\nname: Demo\ndescription: Demo\n---\nbody", "text/markdown")},
        )
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()
