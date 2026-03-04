"""Tests for get_user_id auth hardening: Bearer token, DEBUG mode, cross-user isolation."""
from __future__ import annotations

import unittest
from unittest.mock import patch, MagicMock

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_user_id, _parse_token_map


def _make_app() -> FastAPI:
    """Create a minimal FastAPI app with a protected endpoint."""
    app = FastAPI()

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
    """Tests with AUTH_DEBUG_MODE=false (production mode)."""

    def setUp(self):
        self.app = _make_app()
        self.client = TestClient(self.app, raise_server_exceptions=False)

    # T1: No header → 401
    @patch("app.api.deps.get_settings")
    def test_no_auth_header_returns_401(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        resp = self.client.get("/whoami")
        self.assertEqual(resp.status_code, 401)
        self.assertIn("authentication required", resp.json()["detail"])

    # T2: Wrong token → 401
    @patch("app.api.deps.get_settings")
    def test_wrong_token_returns_401(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer wrongtoken"})
        self.assertEqual(resp.status_code, 401)
        self.assertIn("invalid", resp.json()["detail"])

    # T3: Correct token → user_id
    @patch("app.api.deps.get_settings")
    def test_correct_token_returns_user_id(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1,bob:secret2"
        mock_settings.return_value.auth_debug_mode = False
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer secret1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "alice")

    @patch("app.api.deps.get_settings")
    def test_correct_token_second_user(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1,bob:secret2"
        mock_settings.return_value.auth_debug_mode = False
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer secret2"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "bob")

    # X-User-Id alone should NOT work in production mode
    @patch("app.api.deps.get_settings")
    def test_x_user_id_only_returns_401(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        resp = self.client.get("/whoami", headers={"X-User-Id": "alice"})
        self.assertEqual(resp.status_code, 401)

    # No configured tokens + no debug → 401
    @patch("app.api.deps.get_settings")
    def test_no_tokens_configured_returns_401(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = False
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer anything"})
        self.assertEqual(resp.status_code, 401)

    # Bearer prefix case insensitive
    @patch("app.api.deps.get_settings")
    def test_bearer_case_insensitive(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        resp = self.client.get("/whoami", headers={"Authorization": "bearer secret1"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "alice")

    # Empty Bearer token → 401
    @patch("app.api.deps.get_settings")
    def test_empty_bearer_token_returns_401(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = False
        resp = self.client.get("/whoami", headers={"Authorization": "Bearer "})
        self.assertEqual(resp.status_code, 401)


class TestGetUserIdDebugMode(unittest.TestCase):
    """Tests with AUTH_DEBUG_MODE=true (local dev mode)."""

    def setUp(self):
        self.app = _make_app()
        self.client = TestClient(self.app, raise_server_exceptions=False)

    # T4: DEBUG mode + X-User-Id → trust header
    @patch("app.api.deps.get_settings")
    def test_debug_mode_trusts_x_user_id(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = True
        resp = self.client.get("/whoami", headers={"X-User-Id": "testuser"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "testuser")

    # T5: DEBUG mode + no header → "default"
    @patch("app.api.deps.get_settings")
    def test_debug_mode_no_header_returns_default(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = True
        resp = self.client.get("/whoami")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "default")

    # Bearer token takes priority even in debug mode
    @patch("app.api.deps.get_settings")
    def test_debug_mode_bearer_takes_priority(self, mock_settings):
        mock_settings.return_value.auth_user_tokens = "alice:secret1"
        mock_settings.return_value.auth_debug_mode = True
        resp = self.client.get("/whoami", headers={
            "Authorization": "Bearer secret1",
            "X-User-Id": "imposter",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "alice")


class TestCrossUserIsolation(unittest.TestCase):
    """T6/T7: Cross-user access control via chat endpoints."""

    def _make_chat_app(self):
        """Create app with chat session endpoints for isolation testing."""
        from app.api.v1.chat import router as chat_router
        app = FastAPI()
        app.include_router(chat_router, prefix="/api/v1")
        return app

    @patch("app.api.deps.get_settings")
    @patch("app.api.v1.chat.get_settings")
    @patch("app.api.v1.chat.get_conn")
    def test_user_a_cannot_access_user_b_session(
        self, mock_get_conn, mock_chat_settings, mock_deps_settings
    ):
        """T6: User A creates a session, User B cannot access it → 403."""
        # Configure auth
        for m in [mock_deps_settings, mock_chat_settings]:
            m.return_value.auth_user_tokens = "alice:tok_a,bob:tok_b"
            m.return_value.auth_debug_mode = False
            m.return_value.feature_chat = True
            m.return_value.chat_available_models = ""

        # Mock DB: create_session for alice
        mock_conn = MagicMock()
        mock_get_conn.return_value.__enter__ = lambda s: mock_conn
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        # Mock get_session to return alice's session
        with patch("app.api.v1.chat.get_session") as mock_get_session:
            mock_get_session.return_value = {
                "session_id": "sess-1",
                "user_id": "alice",
                "title": "Alice session",
                "status": "active",
            }

            app = self._make_chat_app()
            client = TestClient(app, raise_server_exceptions=False)

            # Bob tries to access Alice's session → 403
            resp = client.get(
                "/api/v1/chat/sessions/sess-1",
                headers={"Authorization": "Bearer tok_b"},
            )
            self.assertEqual(resp.status_code, 403)

    @patch("app.api.deps.get_settings")
    @patch("app.api.v1.chat.get_settings")
    @patch("app.api.v1.chat.get_conn")
    def test_same_user_can_access_own_session(
        self, mock_get_conn, mock_chat_settings, mock_deps_settings
    ):
        """T7: User alice can access her own session → 200."""
        for m in [mock_deps_settings, mock_chat_settings]:
            m.return_value.auth_user_tokens = "alice:tok_a"
            m.return_value.auth_debug_mode = False
            m.return_value.feature_chat = True
            m.return_value.chat_available_models = ""
            m.return_value.chat_max_history_messages = 20

        mock_conn = MagicMock()
        mock_get_conn.return_value.__enter__ = lambda s: mock_conn
        mock_get_conn.return_value.__exit__ = MagicMock(return_value=False)

        with patch("app.api.v1.chat.get_session") as mock_get_session, \
             patch("app.api.v1.chat.get_session_messages_core") as mock_msgs, \
             patch("app.api.v1.chat.core_to_ui_messages") as mock_ui:
            mock_get_session.return_value = {
                "session_id": "sess-1",
                "user_id": "alice",
                "title": "Alice session",
                "status": "active",
            }
            mock_msgs.return_value = []
            mock_ui.return_value = []

            app = self._make_chat_app()
            client = TestClient(app, raise_server_exceptions=False)

            resp = client.get(
                "/api/v1/chat/sessions/sess-1",
                headers={"Authorization": "Bearer tok_a"},
            )
            self.assertEqual(resp.status_code, 200)


class TestAuthConfig(unittest.TestCase):
    """Test auth config fields in Settings."""

    @patch.dict("os.environ", {"AUTH_USER_TOKENS": "alice:tok1,bob:tok2", "AUTH_DEBUG_MODE": "true"}, clear=False)
    def test_auth_config_loaded(self):
        from app.core.config import get_settings
        get_settings.cache_clear()
        try:
            s = get_settings()
            self.assertEqual(s.auth_user_tokens, "alice:tok1,bob:tok2")
            self.assertTrue(s.auth_debug_mode)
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
