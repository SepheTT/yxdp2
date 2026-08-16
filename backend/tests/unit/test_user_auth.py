"""Tests for get_user_id auth hardening: Bearer token, DEBUG mode, cross-user isolation.

Updated for PR1-RBAC: get_user_id now delegates to get_current_user which needs
a DB connection. Tests mock get_db and auth_service functions to test the legacy
AUTH_USER_TOKENS fallback path.
"""
from __future__ import annotations

import unittest
from unittest.mock import patch, MagicMock

from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.deps import (
    DEBUG_PRINCIPAL_USER_ID,
    DEBUG_PRINCIPAL_USERNAME,
    _parse_token_map,
    get_current_user,
    get_db,
    get_user_id,
)


def _db_user(
    user_id: str,
    *,
    role: str = "admin",
    is_active: bool = True,
) -> dict:
    return {
        "user_id": user_id,
        "username": user_id,
        "display_name": user_id,
        "email": None,
        "password_hash": "unused",
        "role": role,
        "access_profile": "standard",
        "department": None,
        "is_department_head": False,
        "is_clinical_reviewer": False,
        "is_active": is_active,
        "created_at": "2026-08-16T00:00:00+00:00",
        "updated_at": "2026-08-16T00:00:00+00:00",
    }


class _Rows:
    def __init__(self, rows: list[dict]):
        self._rows = rows

    def fetchone(self):
        return dict(self._rows[0]) if self._rows else None

    def fetchall(self):
        return [dict(row) for row in self._rows]


class _AuthContractConnection:
    """Small SQL contract double; application fetch helpers remain unmocked."""

    def __init__(self):
        self.users: dict[str, dict] = {}
        self.sessions: dict[str, str] = {}
        self.statements: list[str] = []

    def execute(self, query, params=()):
        sql = " ".join(str(query).split())
        self.statements.append(sql)
        if sql.startswith("INSERT INTO users("):
            user_id, username, display_name, password_hash, created_at, updated_at = params
            existing = self.users.get(user_id)
            if existing is None:
                self.users[user_id] = {
                    **_db_user(user_id),
                    "username": username,
                    "display_name": display_name,
                    "password_hash": password_hash,
                    "created_at": created_at,
                    "updated_at": updated_at,
                }
            elif existing.get("username") == username:
                existing.update(
                    role="admin",
                    access_profile="standard",
                    is_active=True,
                    updated_at=updated_at,
                )
            return _Rows([])
        if "FROM users WHERE user_id = %s" in sql or "FROM users WHERE user_id=%s" in sql:
            row = self.users.get(str(params[0]))
            return _Rows([row] if row else [])
        if "FROM chat_sessions WHERE session_id=%s" in sql:
            actor = self.sessions.get(str(params[0]))
            return _Rows([{"user_id": actor}] if actor else [])
        if sql.startswith("SELECT d.doc_id FROM kb_documents d"):
            return _Rows([])
        raise AssertionError(f"unexpected SQL in auth contract test: {sql}")


class _ConflictingInsertRaceConnection(_AuthContractConnection):
    """Inject a non-reserved row after the helper's initial ownership check."""

    def __init__(self):
        super().__init__()
        self._first_user_lookup = True

    def execute(self, query, params=()):
        sql = " ".join(str(query).split())
        if self._first_user_lookup and "FROM users WHERE user_id = %s" in sql:
            self._first_user_lookup = False
            self.statements.append(sql)
            return _Rows([])
        if sql.startswith("INSERT INTO users(") and DEBUG_PRINCIPAL_USER_ID not in self.users:
            self.users[DEBUG_PRINCIPAL_USER_ID] = {
                **_db_user(DEBUG_PRINCIPAL_USER_ID, role="member", is_active=True),
                "username": "racing-ordinary-user",
            }
        return super().execute(query, params)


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
    @patch(
        "app.services.auth_service.get_user_by_id",
        return_value=_db_user("testuser", role="member"),
    )
    def test_debug_mode_trusts_x_user_id(self, _gubi, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = True
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"X-User-Id": "testuser"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "testuser")

    @patch("app.api.deps.get_settings")
    @patch(
        "app.services.auth_service.get_user_by_id",
        return_value={
            **_db_user(DEBUG_PRINCIPAL_USER_ID),
            "username": DEBUG_PRINCIPAL_USERNAME,
        },
    )
    def test_debug_mode_no_header_returns_default(self, _gubi, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = True
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["user_id"], "default")

    @patch("app.api.deps.get_settings")
    @patch("app.services.auth_service.get_user_by_id", return_value=None)
    def test_debug_mode_never_synthesizes_unknown_header_actor(self, _gubi, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = True
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"X-User-Id": "missing-user"})
        self.assertEqual(resp.status_code, 401)

    @patch("app.api.deps.get_settings")
    @patch(
        "app.services.auth_service.get_user_by_id",
        return_value=_db_user("inactive-user", is_active=False),
    )
    def test_debug_mode_rejects_inactive_header_actor(self, _gubi, mock_settings):
        mock_settings.return_value.auth_user_tokens = ""
        mock_settings.return_value.auth_debug_mode = True
        mock_settings.return_value.jwt_secret = ""
        resp = self.client.get("/whoami", headers={"X-User-Id": "inactive-user"})
        self.assertEqual(resp.status_code, 401)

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


class TestDebugPrincipalGatewayContract(unittest.TestCase):
    """Exercise dependency -> persisted session -> public gateway auth seam."""

    @staticmethod
    def _settings(*, debug: bool):
        settings = MagicMock()
        settings.auth_user_tokens = ""
        settings.auth_debug_mode = debug
        settings.jwt_secret = ""
        return settings

    @patch("app.api.deps.get_settings")
    def test_default_principal_is_idempotent_active_and_gateway_authenticated(
        self,
        mock_settings,
    ):
        from app.services.document_retrieval_gateway import (
            AuthorizationContext,
            RequestedScope,
            resolve_retrieval_scope,
        )

        mock_settings.return_value = self._settings(debug=True)
        conn = _AuthContractConnection()

        first = get_current_user(
            authorization=None,
            x_user_id=None,
            conn=conn,
        )
        second = get_current_user(
            authorization=None,
            x_user_id=DEBUG_PRINCIPAL_USER_ID,
            conn=conn,
        )

        self.assertEqual(first.user_id, DEBUG_PRINCIPAL_USER_ID)
        self.assertEqual(second.user_id, DEBUG_PRINCIPAL_USER_ID)
        self.assertEqual(first.role, "admin")
        self.assertTrue(conn.users[DEBUG_PRINCIPAL_USER_ID]["is_active"])
        self.assertEqual(len(conn.users), 1)
        self.assertEqual(
            conn.users[DEBUG_PRINCIPAL_USER_ID]["username"],
            DEBUG_PRINCIPAL_USERNAME,
        )

        conn.sessions["legacy-session"] = first.user_id
        resolved = resolve_retrieval_scope(
            conn,
            AuthorizationContext(
                kind="user_chat",
                actor_user_id=first.user_id,
                session_id="legacy-session",
            ),
            RequestedScope(),
        )
        self.assertEqual(resolved.actor_user_id, DEBUG_PRINCIPAL_USER_ID)
        self.assertTrue(resolved.is_empty())
        self.assertEqual(
            sum(statement.startswith("INSERT INTO users(") for statement in conn.statements),
            1,
        )

    @patch("app.api.deps.get_settings")
    def test_reserved_default_row_is_reactivated_without_session_migration(
        self,
        mock_settings,
    ):
        from app.services.document_retrieval_gateway import (
            AuthorizationContext,
            RequestedScope,
            resolve_retrieval_scope,
        )

        mock_settings.return_value = self._settings(debug=True)
        conn = _AuthContractConnection()
        conn.users[DEBUG_PRINCIPAL_USER_ID] = {
            **_db_user(DEBUG_PRINCIPAL_USER_ID, role="member", is_active=False),
            "username": DEBUG_PRINCIPAL_USERNAME,
        }
        conn.sessions["legacy-session"] = DEBUG_PRINCIPAL_USER_ID

        actor = get_current_user(
            authorization=None,
            x_user_id=None,
            conn=conn,
        )

        self.assertEqual(actor.user_id, DEBUG_PRINCIPAL_USER_ID)
        self.assertEqual(actor.role, "admin")
        self.assertTrue(conn.users[DEBUG_PRINCIPAL_USER_ID]["is_active"])
        self.assertEqual(
            conn.users[DEBUG_PRINCIPAL_USER_ID]["username"],
            DEBUG_PRINCIPAL_USERNAME,
        )
        self.assertEqual(conn.sessions["legacy-session"], DEBUG_PRINCIPAL_USER_ID)
        resolved = resolve_retrieval_scope(
            conn,
            AuthorizationContext(
                kind="user_chat",
                actor_user_id=actor.user_id,
                session_id="legacy-session",
            ),
            RequestedScope(),
        )
        self.assertEqual(resolved.actor_user_id, DEBUG_PRINCIPAL_USER_ID)

    @patch("app.api.deps.get_settings")
    def test_existing_non_reserved_default_user_fails_closed_without_elevation(
        self,
        mock_settings,
    ):
        mock_settings.return_value = self._settings(debug=True)
        conn = _AuthContractConnection()
        conn.users[DEBUG_PRINCIPAL_USER_ID] = {
            **_db_user(DEBUG_PRINCIPAL_USER_ID, role="member", is_active=True),
            "username": "ordinary-default-user",
        }
        original = dict(conn.users[DEBUG_PRINCIPAL_USER_ID])

        with self.assertRaises(HTTPException) as raised:
            get_current_user(
                authorization=None,
                x_user_id=None,
                conn=conn,
            )

        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn("identity conflict", raised.exception.detail)
        self.assertEqual(conn.users[DEBUG_PRINCIPAL_USER_ID], original)
        self.assertFalse(
            any(statement.startswith("INSERT INTO users(") for statement in conn.statements)
        )

    @patch("app.api.deps.get_settings")
    def test_insert_race_cannot_elevate_non_reserved_default_user(
        self,
        mock_settings,
    ):
        mock_settings.return_value = self._settings(debug=True)
        conn = _ConflictingInsertRaceConnection()

        with self.assertRaises(HTTPException) as raised:
            get_current_user(
                authorization=None,
                x_user_id=None,
                conn=conn,
            )

        self.assertEqual(raised.exception.status_code, 503)
        conflicting = conn.users[DEBUG_PRINCIPAL_USER_ID]
        self.assertEqual(conflicting["username"], "racing-ordinary-user")
        self.assertEqual(conflicting["role"], "member")
        self.assertTrue(conflicting["is_active"])
        self.assertEqual(
            sum(statement.startswith("INSERT INTO users(") for statement in conn.statements),
            1,
        )

    @patch("app.api.deps.get_settings")
    def test_non_debug_header_cannot_create_or_assume_debug_principal(
        self,
        mock_settings,
    ):
        mock_settings.return_value = self._settings(debug=False)
        conn = _AuthContractConnection()
        with self.assertRaises(HTTPException) as raised:
            get_current_user(
                authorization=None,
                x_user_id=DEBUG_PRINCIPAL_USER_ID,
                conn=conn,
            )
        self.assertEqual(raised.exception.status_code, 401)
        self.assertEqual(conn.users, {})
        self.assertFalse(
            any(statement.startswith("INSERT INTO users(") for statement in conn.statements)
        )

    @patch("app.api.v1.auth.create_api_token")
    @patch("app.api.v1.auth.get_user_by_id")
    def test_persisted_debug_principal_cannot_mint_durable_api_key(
        self,
        get_user,
        create_token,
    ):
        from app.api.v1.auth import router as auth_router
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(auth_router)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id=DEBUG_PRINCIPAL_USER_ID,
            role="admin",
            display_name="Local Debug Administrator",
            auth_method="debug",
            access_profile="standard",
        )
        app.dependency_overrides[get_db] = lambda: MagicMock()
        client = TestClient(app, raise_server_exceptions=False)

        response = client.post("/auth/api-tokens", json={"name": "must-not-exist"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("debug users", response.json()["detail"])
        get_user.assert_not_called()
        create_token.assert_not_called()

    @patch(
        "app.api.v1.auth.create_api_token",
        return_value=("token-1", "mao_plain-token"),
    )
    @patch("app.api.v1.auth.get_user_by_id", return_value=_db_user("member-1", role="member"))
    def test_persisted_non_debug_user_api_key_flow_is_unchanged(
        self,
        get_user,
        create_token,
    ):
        from app.api.v1.auth import router as auth_router
        from app.schemas.auth import CurrentUser

        app = FastAPI()
        app.include_router(auth_router)
        app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="member-1",
            role="member",
            display_name="Member",
            auth_method="jwt",
            access_profile="standard",
        )
        conn = MagicMock()
        app.dependency_overrides[get_db] = lambda: conn
        client = TestClient(app, raise_server_exceptions=False)

        response = client.post("/auth/api-tokens", json={"name": "normal"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["token_id"], "token-1")
        get_user.assert_called_once_with(conn, "member-1")
        create_token.assert_called_once_with(conn, "member-1", "normal")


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
