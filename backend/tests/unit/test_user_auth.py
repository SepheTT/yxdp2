"""Tests for get_user_id auth hardening: Bearer token, DEBUG mode, cross-user isolation.

Updated for PR1-RBAC: get_user_id now delegates to get_current_user which needs
a DB connection. Tests mock get_db and auth_service functions to test the legacy
AUTH_USER_TOKENS fallback path.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch, MagicMock

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_user_id, get_db, _parse_token_map


def _mock_db():
    """Provide a mock DB connection for testing."""
    yield MagicMock()


def _make_app() -> FastAPI:
    """Create a minimal FastAPI app with a protected endpoint."""
    app = FastAPI()
    app.dependency_overrides[get_db] = _mock_db

    @app.get("/whoami")
    def whoami(user_id: str = Depends(get_user_id)):
        return {"user_id": user_id}

    return app


class TestParseTokenMap(unittest.TestCase):
    """Unit tests for _parse_token_map helper."""

    def test_single_pair(self):
        result = _parse_token_map("alice:tok123")
        self.assertEqual(result, {"tok123": "alice"})

    def test_multiple_pairs(self):
        result = _parse_token_map("alice:tok1,bob:tok2")
        self.assertEqual(result, {"tok1": "alice", "tok2": "bob"})

    def test_whitespace_handling(self):
        result = _parse_token_map(" alice : tok1 , bob : tok2 ")
        self.assertEqual(result, {"tok1": "alice", "tok2": "bob"})

    def test_empty_string(self):
        result = _parse_token_map("")
        self.assertEqual(result, {})

    def test_malformed_entries_skipped(self):
        result = _parse_token_map("alice:tok1,badentry,bob:tok2,:empty,notoken:")
        self.assertEqual(result, {"tok1": "alice", "tok2": "bob"})


class TestGetUserIdProduction(unittest.TestCase):
    """Tests with AUTH_DEBUG_MODE=false (production mode).

    Uses legacy AUTH_USER_TOKENS fallback path. JWT and API Key lookups
    are mocked to return None so the fallback is reached.
    """

    def setUp(self):
        self.app = _make_app()
        self.client = TestClient(self.app, raise_server_exceptions=False)

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.decode_jwt", return_value=None)
    @patch("app.services.auth_service.lookup_api_key", return_value=None)
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_no_auth_header_returns_401(self, _gubi, _lak, _dj, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami")
        self.assertEqual(resp.status_code, 401)

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.decode_jwt", return_value=None)
    @patch("app.services.auth_service.lookup_api_key", return_value=None)
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_wrong_token_returns_401(self, _gubi, _lak, _dj, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer wrongtoken"})
        self.assertEqual(resp.status_code, 401)

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.decode_jwt", return_value=None)
    @patch("app.services.auth_service.lookup_api_key", return_value=None)
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_correct_token_returns_user_id(self, _gubi, _lak, _dj, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1,bob:secret2"
        mock_settings.return_value.auth_debug_mode = False
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer secret1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "alice")

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.decode_jwt", return_value=None)
    @patch("app.services.auth_service.lookup_api_key", return_value=None)
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_correct_token_second_user(self, _gubi, _lak, _dj, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1,bob:secret2"
        mock_settings.return_value.auth_debug_mode = False
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer secret2"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "bob")

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.decode_jwt", return_value=None)
    @patch("app.services.auth_service.lookup_api_key", return_value=None)
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_x_user_id_only_returns_401(self, _gubi, _lak, _dj, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"X-User-Id": "alice"})
        self.assertEqual(resp.status_code, 401)

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.decode_jwt", return_value=None)
    @patch("app.services.auth_service.lookup_api_key", return_value=None)
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_no_tokens_configured_returns_401(self, _gubi, _lak, _dj, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = False
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer anything"})
        self.assertEqual(resp.status_code, 401)

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.decode_jwt", return_value=None)
    @patch("app.services.auth_service.lookup_api_key", return_value=None)
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_bearer_case_insensitive(self, _gubi, _lak, _dj, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"Authorization": "bearer secret1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "alice")

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.decode_jwt", return_value=None)
    @patch("app.services.auth_service.lookup_api_key", return_value=None)
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_empty_bearer_token_returns_401(self, _gubi, _lak, _dj, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer "})
        self.assertEqual(resp.status_code, 401)


class TestGetUserIdDebugMode(unittest.TestCase):
    """Tests with AUTH_DEBUG_MODE=true (local dev mode)."""

    def setUp(self):
        self.app = _make_app()
        self.client = TestClient(self.app, raise_server_exceptions=False)

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_debug_mode_trusts_x_user_id(self, _gubi, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = True
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"X-User-Id": "testuser"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "testuser")

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_debug_mode_no_header_returns_default(self, _gubi, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = True
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "default")

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.decode_jwt", return_value=None)
    @patch("app.services.auth_service.lookup_api_key", return_value=None)
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_debug_mode_bearer_takes_priority(self, _gubi, _lak, _dj, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = True
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={
            "Authorization": "Bearer secret1",
            "X-User-Id": "imposter",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "alice")


class TestAuthConfig(unittest.TestCase):
    """Test auth config fields in Settings."""

    @patch.dict("os.environ", {
        "AUTH_USER_TOKENS": "alice:tok1,bob:tok2",
        "AUTH_DEBUG_MODE": "true",
        "JWT_SECRET": "test-jwt-secret-32bytes-minimum!",
        "JWT_EXPIRE_HOURS": "12",
    }, clear=False)
    def test_auth_config_loaded(self):
        from app.core.config import get_settings
        get_settings.cache_clear()
        try:
            s = get_settings()
            self.assertEqual(s.auth_user_tokens, "alice:tok1,bob:tok2")
            self.assertTrue(s.auth_debug_mode)
            self.assertEqual(s.jwt_secret, "test-jwt-secret-32bytes-minimum!")
            self.assertEqual(s.jwt_expire_hours, 12)
        finally:
            get_settings.cache_clear()

    @patch.dict("os.environ", {"AUTH_DEBUG_MODE": "false"}, clear=False)
    def test_auth_debug_mode_default_false(self):
        from app.core.config import get_settings
        get_settings.cache_clear()
        try:
            s = get_settings()
            self.assertFalse(s.auth_debug_mode)
        finally:
            get_settings.cache_clear()


if __name__ == "__main__":
    unittest.main()
