"""Nanobot admin API tests — auth + error code mapping + main.py integration.

Part 1 (TestNanobotAdminAPI): Construct a standalone FastAPI app with the
nanobot router mounted directly, bypassing main.py's module-level
`if settings.feature_mcp:` gate. Tests auth + error-code mapping in isolation.

Part 2 (TestMainAppRouteRegistration): Reload app.main with different
FEATURE_MCP values to verify conditional route registration at main.py:95.

Mock path for auth: patch app.api.deps.get_settings (where require_admin
reads admin_token at deps.py:10,22), NOT app.core.config.get_settings.
"""
import importlib
import os
import unittest
from unittest.mock import patch, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

# Shared mock settings: admin_token configured
_MOCK_SETTINGS = MagicMock(admin_token="test-token")


def _make_app() -> FastAPI:
    """Build a minimal FastAPI app with nanobot_admin router mounted."""
    from app.api.v1.nanobot_admin import router as nanobot_router
    app = FastAPI()
    app.include_router(nanobot_router, prefix="/api/v1")
    return app


class TestNanobotAdminAPI(unittest.TestCase):

    def setUp(self):
        self.app = _make_app()
        self.client = TestClient(self.app, raise_server_exceptions=False)

    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_no_token_returns_403(self, _mock_settings):
        """Missing X-Admin-Token → 403."""
        resp = self.client.get("/api/v1/nanobot/status")
        self.assertEqual(resp.status_code, 403)

    @patch("app.services.nanobot_admin_service.restart_nanobot",
           side_effect=ValueError("CONTAINER_NOT_FOUND"))
    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_restart_not_found_returns_404(self, _mock_settings, _mock_restart):
        """CONTAINER_NOT_FOUND → 404 + error_code."""
        resp = self.client.post(
            "/api/v1/nanobot/restart",
            headers={"X-Admin-Token": "test-token"},
        )
        self.assertEqual(resp.status_code, 404)
        body = resp.json()
        self.assertFalse(body["success"])
        self.assertEqual(body["error"]["code"], "CONTAINER_NOT_FOUND")

    @patch("app.services.nanobot_admin_service.restart_nanobot",
           side_effect=ValueError("RESTART_FAILED"))
    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_restart_failed_returns_502(self, _mock_settings, _mock_restart):
        """RESTART_FAILED → 502 + error_code."""
        resp = self.client.post(
            "/api/v1/nanobot/restart",
            headers={"X-Admin-Token": "test-token"},
        )
        self.assertEqual(resp.status_code, 502)
        body = resp.json()
        self.assertFalse(body["success"])
        self.assertEqual(body["error"]["code"], "RESTART_FAILED")


class TestMainAppRouteRegistration(unittest.TestCase):
    """Integration: verify main.py conditional registration of nanobot routes.

    Reloads app.main with FEATURE_MCP patched to test both branches of
    the module-level `if settings.feature_mcp:` gate (main.py:95).
    """

    def setUp(self):
        from app.core.config import get_settings
        get_settings.cache_clear()

    def tearDown(self):
        from app.core.config import get_settings
        get_settings.cache_clear()

    def _reload_main_app(self, feature_mcp: str):
        """Reimport app.main with given FEATURE_MCP value, return app."""
        with patch.dict(os.environ, {"FEATURE_MCP": feature_mcp}):
            from app.core.config import get_settings
            get_settings.cache_clear()
            import app.main as main_mod
            importlib.reload(main_mod)
            return main_mod.app

    def test_feature_mcp_true_registers_nanobot_routes(self):
        """FEATURE_MCP=true → /api/v1/nanobot/* routes present."""
        app = self._reload_main_app("true")
        paths = {r.path for r in app.routes}
        self.assertIn("/api/v1/nanobot/status", paths)
        self.assertIn("/api/v1/nanobot/restart", paths)
        self.assertIn("/api/v1/nanobot/config", paths)

    def test_feature_mcp_false_excludes_nanobot_routes(self):
        """FEATURE_MCP=false → /api/v1/nanobot/* routes absent."""
        app = self._reload_main_app("false")
        paths = {r.path for r in app.routes}
        self.assertNotIn("/api/v1/nanobot/status", paths)
        self.assertNotIn("/api/v1/nanobot/restart", paths)
        self.assertNotIn("/api/v1/nanobot/config", paths)


if __name__ == "__main__":
    unittest.main()
