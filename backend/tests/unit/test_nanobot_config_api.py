"""Tests for nanobot config API endpoints.

Uses standalone FastAPI app (bypasses main.py feature_mcp gate).
"""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

# Shared mock settings with admin_token configured
_MOCK_SETTINGS = MagicMock(admin_token="test-token")
_ADMIN_HEADERS = {"X-Admin-Token": "test-token"}


def _make_app() -> FastAPI:
    from app.api.v1.nanobot_config import router as config_router
    app = FastAPI()
    app.include_router(config_router, prefix="/api/v1")
    return app


class TestNanobotConfigAPI(unittest.TestCase):
    def setUp(self):
        self.app = _make_app()
        self.client = TestClient(self.app, raise_server_exceptions=False)

    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_get_config_no_token_returns_403(self, _mock):
        resp = self.client.get("/api/v1/nanobot/config")
        self.assertEqual(resp.status_code, 403)

    @patch("app.services.nanobot_config_service.get_settings")
    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_get_config_dir_not_set_returns_501(self, _mock_deps, mock_svc):
        mock_svc.return_value.nanobot_config_dir = ""
        resp = self.client.get("/api/v1/nanobot/config", headers=_ADMIN_HEADERS)
        self.assertEqual(resp.status_code, 501)
        body = resp.json()
        self.assertFalse(body["success"])
        self.assertEqual(body["error"]["code"], "CONFIG_DIR_NOT_SET")

    @patch("app.services.nanobot_config_service.get_settings")
    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_get_config_success(self, _mock_deps, mock_svc):
        tmpdir = tempfile.mkdtemp()
        mock_svc.return_value.nanobot_config_dir = tmpdir
        agents_dir = Path(tmpdir) / "agents"
        agents_dir.mkdir()
        (agents_dir / "main.md").write_text("# Test", encoding="utf-8")
        (Path(tmpdir) / ".env").write_text("LOG=DEBUG\n", encoding="utf-8")

        resp = self.client.get("/api/v1/nanobot/config", headers=_ADMIN_HEADERS)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["agent_md"], "# Test")

        shutil.rmtree(tmpdir, ignore_errors=True)

    @patch("app.services.nanobot_config_service.get_settings")
    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_put_env_valid_returns_ok(self, _mock_deps, mock_svc):
        tmpdir = tempfile.mkdtemp()
        mock_svc.return_value.nanobot_config_dir = tmpdir
        (Path(tmpdir) / ".env").write_text("LOG_LEVEL=INFO\n", encoding="utf-8")

        resp = self.client.put(
            "/api/v1/nanobot/config/env",
            json={"key": "LOG_LEVEL", "value": "DEBUG"},
            headers=_ADMIN_HEADERS,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["key"], "LOG_LEVEL")

        shutil.rmtree(tmpdir, ignore_errors=True)

    @patch("app.services.nanobot_config_service.get_settings")
    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_put_env_invalid_key_returns_400(self, _mock_deps, mock_svc):
        tmpdir = tempfile.mkdtemp()
        mock_svc.return_value.nanobot_config_dir = tmpdir

        resp = self.client.put(
            "/api/v1/nanobot/config/env",
            json={"key": "invalid key", "value": "val"},
            headers=_ADMIN_HEADERS,
        )
        self.assertEqual(resp.status_code, 400)
        body = resp.json()
        self.assertFalse(body["success"])
        self.assertEqual(body["error"]["code"], "INVALID_ENV_KEY")

        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
