"""Tests for nanobot config API endpoints.

Uses standalone FastAPI app (bypasses main.py feature_mcp gate).
Auth: override get_current_user to inject CurrentUser (admin role).
"""
from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from typing import Optional
from unittest.mock import patch, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.schemas.auth import CurrentUser

_ADMIN_USER = CurrentUser(user_id="admin-1", role="admin", display_name="Admin", auth_method="test")


def _make_app(*, user: Optional[CurrentUser] = None) -> FastAPI:
    from app.api.v1.nanobot_config import router as config_router
    app = FastAPI()
    app.include_router(config_router, prefix="/api/v1")
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    return app


class TestNanobotConfigAPI(unittest.TestCase):
    def setUp(self):
        from app.core.config import get_settings

        self._auth_debug_patch = patch.dict(os.environ, {"AUTH_DEBUG_MODE": "false"}, clear=False)
        self._auth_debug_patch.start()
        get_settings.cache_clear()

    def tearDown(self):
        from app.core.config import get_settings

        self._auth_debug_patch.stop()
        get_settings.cache_clear()

    def test_get_config_no_auth_returns_401(self):
        app = _make_app()  # no user override → 401
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.get("/api/v1/nanobot/config")
        self.assertEqual(resp.status_code, 401)

    @patch("app.services.nanobot_config_service.get_settings")
    def test_get_config_dir_not_set_returns_501(self, mock_svc):
        mock_svc.return_value.nanobot_config_dir = ""
        app = _make_app(user=_ADMIN_USER)
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.get("/api/v1/nanobot/config")
        self.assertEqual(resp.status_code, 501)
        body = resp.json()
        self.assertFalse(body["success"])
        self.assertEqual(body["error"]["code"], "CONFIG_DIR_NOT_SET")

    @patch("app.services.nanobot_config_service.get_settings")
    def test_get_config_success(self, mock_svc):
        tmpdir = tempfile.mkdtemp()
        mock_svc.return_value.nanobot_config_dir = tmpdir
        agents_dir = Path(tmpdir) / "agents"
        agents_dir.mkdir()
        (agents_dir / "main.md").write_text("# Test", encoding="utf-8")
        (Path(tmpdir) / ".env").write_text("LOG=DEBUG\n", encoding="utf-8")

        app = _make_app(user=_ADMIN_USER)
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.get("/api/v1/nanobot/config")
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["agent_md"], "# Test")

        shutil.rmtree(tmpdir, ignore_errors=True)

    @patch("app.services.nanobot_config_service.get_settings")
    def test_put_env_valid_returns_ok(self, mock_svc):
        tmpdir = tempfile.mkdtemp()
        mock_svc.return_value.nanobot_config_dir = tmpdir
        (Path(tmpdir) / ".env").write_text("LOG_LEVEL=INFO\n", encoding="utf-8")

        app = _make_app(user=_ADMIN_USER)
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.put(
            "/api/v1/nanobot/config/env",
            json={"key": "LOG_LEVEL", "value": "DEBUG"},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertTrue(body["success"])
        self.assertEqual(body["data"]["key"], "LOG_LEVEL")

        shutil.rmtree(tmpdir, ignore_errors=True)

    @patch("app.services.nanobot_config_service.get_settings")
    def test_put_env_invalid_key_returns_400(self, mock_svc):
        tmpdir = tempfile.mkdtemp()
        mock_svc.return_value.nanobot_config_dir = tmpdir

        app = _make_app(user=_ADMIN_USER)
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.put(
            "/api/v1/nanobot/config/env",
            json={"key": "invalid key", "value": "val"},
        )
        self.assertEqual(resp.status_code, 400)
        body = resp.json()
        self.assertFalse(body["success"])
        self.assertEqual(body["error"]["code"], "INVALID_ENV_KEY")

        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
