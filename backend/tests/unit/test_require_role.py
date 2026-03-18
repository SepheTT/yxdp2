"""Tests for require_role() factory dependency."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.api.deps import get_current_user, get_db, get_is_admin, require_role
from app.schemas.auth import CurrentUser


def _mock_db():
    yield MagicMock()


def _make_user(role: str) -> CurrentUser:
    return CurrentUser(
        user_id="test-user", role=role, display_name="Test", auth_method="jwt"
    )


def _make_app(min_role: str) -> FastAPI:
    app = FastAPI()
    app.dependency_overrides[get_db] = _mock_db

    @app.get("/protected")
    def protected(current_user: CurrentUser = Depends(require_role(min_role))):
        return {"user_id": current_user.user_id, "role": current_user.role}

    @app.get("/is-admin")
    def is_admin_check(is_admin: bool = Depends(get_is_admin)):
        return {"is_admin": is_admin}

    return app


class TestRequireRoleAdmin(unittest.TestCase):
    """require_role("admin") tests."""

    def setUp(self):
        self.app = _make_app("admin")

    def test_admin_passes(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("admin")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/protected")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["role"], "admin")

    def test_member_rejected(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("member")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/protected")
        self.assertEqual(resp.status_code, 403)

    def test_viewer_rejected(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("viewer")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/protected")
        self.assertEqual(resp.status_code, 403)


class TestRequireRoleMember(unittest.TestCase):
    """require_role("member") tests."""

    def setUp(self):
        self.app = _make_app("member")

    def test_admin_passes(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("admin")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/protected")
        self.assertEqual(resp.status_code, 200)

    def test_member_passes(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("member")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/protected")
        self.assertEqual(resp.status_code, 200)

    def test_viewer_rejected(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("viewer")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/protected")
        self.assertEqual(resp.status_code, 403)


class TestRequireRoleViewer(unittest.TestCase):
    """require_role("viewer") — all roles pass."""

    def setUp(self):
        self.app = _make_app("viewer")

    def test_viewer_passes(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("viewer")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/protected")
        self.assertEqual(resp.status_code, 200)

    def test_member_passes(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("member")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/protected")
        self.assertEqual(resp.status_code, 200)

    def test_admin_passes(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("admin")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/protected")
        self.assertEqual(resp.status_code, 200)


class TestGetIsAdmin(unittest.TestCase):
    def setUp(self):
        self.app = _make_app("viewer")  # use viewer min so all pass

    def test_admin_is_true(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("admin")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/is-admin")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["is_admin"])

    def test_member_is_false(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("member")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/is-admin")
        self.assertFalse(resp.json()["is_admin"])

    def test_viewer_is_false(self):
        self.app.dependency_overrides[get_current_user] = lambda: _make_user("viewer")
        client = TestClient(self.app, raise_server_exceptions=False)
        resp = client.get("/is-admin")
        self.assertFalse(resp.json()["is_admin"])


class TestReturnType(unittest.TestCase):
    def test_returns_current_user_object(self):
        app = _make_app("member")
        app.dependency_overrides[get_db] = _mock_db
        app.dependency_overrides[get_current_user] = lambda: _make_user("admin")
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.get("/protected")
        data = resp.json()
        self.assertEqual(data["user_id"], "test-user")
        self.assertEqual(data["role"], "admin")


if __name__ == "__main__":
    unittest.main()
