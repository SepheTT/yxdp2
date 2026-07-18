from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.api.deps import get_current_user, get_db
from app.api.v1 import auth as auth_api
from app.api.v1 import users as users_api
from app.schemas.auth import CurrentUser


def _mock_db():
    yield MagicMock()


def _make_auth_client(*, user: CurrentUser | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(auth_api.router)
    app.dependency_overrides[get_db] = _mock_db
    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(app, raise_server_exceptions=False)


def _make_users_client() -> TestClient:
    app = FastAPI()
    app.include_router(users_api.router)
    app.dependency_overrides[get_db] = _mock_db
    app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        user_id="admin-1",
        role="admin",
        display_name="Admin",
        auth_method="test",
    )
    return TestClient(app, raise_server_exceptions=False)


def _user_row(*, role: str = "member", access_profile: str = "standard") -> dict:
    return {
        "user_id": "user-1",
        "username": "alice",
        "display_name": "Alice",
        "email": "alice@example.com",
        "password_hash": "hashed",
        "role": role,
        "access_profile": access_profile,
        "department": None,
        "is_department_head": False,
        "is_clinical_reviewer": False,
        "is_active": True,
        "created_at": "2026-04-22T10:00:00Z",
        "updated_at": "2026-04-22T10:00:00Z",
    }


class TestAuthAccessProfileResponses(unittest.TestCase):
    @patch("app.api.v1.auth.create_jwt", return_value="jwt-token")
    @patch("app.api.v1.auth.authenticate_user")
    def test_login_returns_access_profile(self, mock_authenticate, _mock_create_jwt):
        mock_authenticate.return_value = _user_row(access_profile="chat_first")
        client = _make_auth_client()

        response = client.post("/auth/login", json={"username": "alice", "password": "secret123"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["access_profile"], "chat_first")

    @patch("app.api.v1.auth.create_jwt", return_value="jwt-token")
    @patch("app.api.v1.auth.authenticate_user")
    def test_login_clamps_dirty_admin_access_profile(self, mock_authenticate, _mock_create_jwt):
        mock_authenticate.return_value = _user_row(role="admin", access_profile="chat_first")
        client = _make_auth_client()

        response = client.post("/auth/login", json={"username": "alice", "password": "secret123"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["access_profile"], "standard")

    @patch("app.api.v1.auth.get_user_by_id")
    def test_me_returns_access_profile(self, mock_get_user_by_id):
        row = _user_row(access_profile="chat_first")
        row["is_clinical_reviewer"] = True
        mock_get_user_by_id.return_value = row
        client = _make_auth_client(
            user=CurrentUser(
                user_id="user-1",
                role="member",
                display_name="Alice",
                auth_method="test",
                access_profile="chat_first",
            )
        )

        response = client.get("/auth/me")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["access_profile"], "chat_first")
        self.assertTrue(response.json()["data"]["is_clinical_reviewer"])


class TestUsersAccessProfileValidation(unittest.TestCase):
    def setUp(self):
        self.client = _make_users_client()

    @patch("app.api.v1.users.get_user_by_id")
    @patch("app.api.v1.users.create_user", return_value="user-1")
    @patch("app.api.v1.users.get_user_by_username", return_value=None)
    def test_create_user_passes_access_profile(
        self,
        _mock_get_user_by_username,
        mock_create_user,
        mock_get_user_by_id,
    ):
        mock_get_user_by_id.return_value = _user_row(access_profile="chat_first")

        response = self.client.post(
            "/users",
            json={
                "username": "alice",
                "password": "secret123",
                "role": "member",
                "access_profile": "chat_first",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["access_profile"], "chat_first")
        self.assertEqual(mock_create_user.call_args.kwargs["access_profile"], "chat_first")

    def test_create_clinical_reviewer_requires_meaningful_reason(self):
        response = self.client.post(
            "/users",
            json={
                "username": "reviewer-user",
                "password": "secret123",
                "role": "member",
                "is_clinical_reviewer": True,
                "clinical_reviewer_reason": " x ",
            },
        )
        self.assertEqual(response.status_code, 400)

    @patch("app.api.v1.users.get_user_by_id")
    @patch("app.api.v1.users.create_user", return_value="user-1")
    @patch("app.api.v1.users.get_user_by_username", return_value=None)
    def test_create_user_defaults_access_profile_to_standard(
        self,
        _mock_get_user_by_username,
        mock_create_user,
        mock_get_user_by_id,
    ):
        mock_get_user_by_id.return_value = _user_row(access_profile="standard")

        response = self.client.post(
            "/users",
            json={
                "username": "alice",
                "password": "secret123",
                "role": "member",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(mock_create_user.call_args.kwargs["access_profile"], "standard")

    def test_create_user_rejects_admin_chat_first(self):
        response = self.client.post(
            "/users",
            json={
                "username": "alice",
                "password": "secret123",
                "role": "admin",
                "access_profile": "chat_first",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("standard access_profile", response.json()["detail"])

    def test_create_user_rejects_unknown_access_profile(self):
        response = self.client.post(
            "/users",
            json={
                "username": "alice",
                "password": "secret123",
                "role": "member",
                "access_profile": "chat_only",
            },
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("invalid access_profile", response.json()["detail"])

    @patch("app.api.v1.users.get_user_by_id")
    def test_update_user_rejects_admin_chat_first_existing_profile(self, mock_get_user_by_id):
        mock_get_user_by_id.return_value = _user_row(role="member", access_profile="chat_first")

        response = self.client.patch("/users/user-1", json={"role": "admin"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("standard access_profile", response.json()["detail"])

    @patch("app.api.v1.users.get_user_by_id")
    def test_update_user_rejects_admin_access_profile_change_only(self, mock_get_user_by_id):
        mock_get_user_by_id.return_value = _user_row(role="admin", access_profile="standard")

        response = self.client.patch("/users/user-1", json={"access_profile": "chat_first"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("standard access_profile", response.json()["detail"])

    @patch("app.api.v1.users.get_user_by_id")
    def test_update_user_rejects_unknown_access_profile(self, mock_get_user_by_id):
        mock_get_user_by_id.return_value = _user_row(role="member", access_profile="standard")

        response = self.client.patch("/users/user-1", json={"access_profile": "foo"})

        self.assertEqual(response.status_code, 400)
        self.assertIn("invalid access_profile", response.json()["detail"])

    @patch("app.api.v1.users.execute")
    @patch("app.api.v1.users.get_user_by_id")
    def test_demoting_clinical_reviewer_to_viewer_revokes_and_audits(
        self,
        mock_get_user_by_id,
        mock_execute,
    ):
        before = _user_row(role="member")
        before["is_clinical_reviewer"] = True
        after = _user_row(role="viewer")
        mock_get_user_by_id.side_effect = [before, after]

        response = self.client.patch("/users/user-1", json={"role": "viewer"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["role"], "viewer")
        self.assertFalse(response.json()["data"]["is_clinical_reviewer"])
        self.assertIn("UPDATE users SET role = %s", mock_execute.call_args_list[0].args[1])
        self.assertIn("UPDATE users SET is_clinical_reviewer", mock_execute.call_args_list[1].args[1])
        self.assertIn("INSERT INTO permission_grant_audit", mock_execute.call_args_list[2].args[1])
        audit_params = mock_execute.call_args_list[2].args[2]
        self.assertEqual(audit_params[2], "clinical_reviewer")
        self.assertFalse(audit_params[4])
        self.assertEqual(audit_params[5], "role demoted to viewer")

    @patch("app.api.v1.users.fetch_all")
    @patch("app.api.v1.users.fetch_one")
    def test_list_users_returns_access_profile(self, mock_fetch_one, mock_fetch_all):
        mock_fetch_one.return_value = {"cnt": 1}
        row = _user_row(access_profile="chat_first")
        row["is_clinical_reviewer"] = True
        mock_fetch_all.return_value = [row]

        response = self.client.get("/users")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["items"][0]["access_profile"], "chat_first")
        self.assertTrue(response.json()["data"]["items"][0]["is_clinical_reviewer"])

    @patch("app.api.v1.users.execute")
    @patch("app.api.v1.users.get_user_by_id")
    def test_clinical_reviewer_grant_updates_user_and_writes_audit(self, mock_get_user_by_id, mock_execute):
        before = _user_row()
        after = _user_row()
        after["is_clinical_reviewer"] = True
        mock_get_user_by_id.side_effect = [before, after]

        response = self.client.post(
            "/users/user-1/clinical-reviewer",
            json={"granted": True, "reason": "chart qc dry-run reviewer"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["data"]["is_clinical_reviewer"])
        self.assertIn("UPDATE users SET is_clinical_reviewer", mock_execute.call_args_list[0].args[1])
        self.assertIn("INSERT INTO permission_grant_audit", mock_execute.call_args_list[1].args[1])
        self.assertEqual(mock_execute.call_args_list[1].args[2][2], "clinical_reviewer")
        self.assertTrue(mock_execute.call_args_list[1].args[2][4])

    @patch("app.api.v1.users.get_user_by_id")
    def test_clinical_reviewer_grant_requires_reason(self, mock_get_user_by_id):
        mock_get_user_by_id.return_value = _user_row()
        response = self.client.post(
            "/users/user-1/clinical-reviewer",
            json={"granted": True, "reason": ""},
        )
        self.assertEqual(response.status_code, 422)

    @patch("app.api.v1.users.get_user_by_id")
    def test_viewer_cannot_receive_clinical_reviewer_capability(self, mock_get_user_by_id):
        mock_get_user_by_id.return_value = _user_row(role="viewer")
        response = self.client.post(
            "/users/user-1/clinical-reviewer",
            json={"granted": True, "reason": "clinical sign-off duty"},
        )
        self.assertEqual(response.status_code, 400)

    @patch("app.api.v1.users.fetch_all")
    @patch("app.api.v1.users.fetch_one")
    def test_list_users_normalizes_dirty_access_profile_value(self, mock_fetch_one, mock_fetch_all):
        mock_fetch_one.return_value = {"cnt": 1}
        mock_fetch_all.return_value = [_user_row(access_profile="legacy_mode")]

        response = self.client.get("/users")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["items"][0]["access_profile"], "standard")

    @patch("app.api.v1.users.logger")
    @patch("app.api.v1.users.execute")
    @patch("app.api.v1.users.get_user_by_id")
    def test_update_user_repairs_dirty_admin_access_profile_when_updating_other_fields(
        self,
        mock_get_user_by_id,
        mock_execute,
        mock_logger,
    ):
        dirty_user = _user_row(role="admin", access_profile="chat_first")
        repaired_user = _user_row(role="admin", access_profile="standard")
        repaired_user["display_name"] = "Alice Updated"
        mock_get_user_by_id.side_effect = [dirty_user, repaired_user]

        response = self.client.patch("/users/user-1", json={"display_name": "Alice Updated"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["data"]["access_profile"], "standard")
        self.assertTrue(response.json()["data"]["access_profile_repaired"])
        self.assertIn("access_profile = %s", mock_execute.call_args.args[1])
        self.assertIn("standard", mock_execute.call_args.args[2])
        mock_logger.info.assert_called_once()


if __name__ == "__main__":
    unittest.main()
