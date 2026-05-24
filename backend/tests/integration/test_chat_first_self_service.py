"""Chat_first user self-service: change password + update profile.

These tests verify that the existing /auth/change-password and /auth/me PATCH
endpoints work for users with access_profile='chat_first', and reject the
expected error cases. The backend has no access_profile check on these
endpoints; these tests lock that contract in.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

# Match the sys.path pattern used by all existing integration tests
# (e.g. test_nl_authored_skill_publish.py:9). parents[2] resolves to backend/.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import execute, get_conn, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.services.auth_service import create_jwt, create_user  # noqa: E402


class ChatFirstSelfServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_llm_mock_mode = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        get_settings.cache_clear()
        init_db()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_llm_mock_mode is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = cls._orig_llm_mock_mode
        get_settings.cache_clear()

    def setUp(self) -> None:
        self.username = f"cf_user_{os.urandom(4).hex()}"
        self.old_password = "OldPwd!234"
        with get_conn() as conn:
            self.user_id = create_user(
                conn,
                username=self.username,
                password=self.old_password,
                role="member",
                access_profile="chat_first",
                display_name="ChatFirst Tester",
                email=f"{self.username}@example.com",
            )
        self.token = create_jwt(
            user_id=self.user_id,
            role="member",
            display_name="ChatFirst Tester",
        )
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self._extra_user_ids: list[str] = []

    def tearDown(self) -> None:
        user_ids = [self.user_id, *self._extra_user_ids]
        with get_conn() as conn:
            execute(
                conn,
                "DELETE FROM users WHERE user_id = ANY(%s)",
                (user_ids,),
            )

    def _envelope(self, response) -> dict:
        """Unwrap the standard `{"success": True, "data": ...}` envelope."""
        body = response.json()
        self.assertTrue(body.get("success"), msg=f"non-success body: {body}")
        return body["data"]

    def test_chat_first_user_can_change_own_password(self) -> None:
        new_password = "NewPwd!5678"
        r = self.client.post(
            "/api/v1/auth/change-password",
            json={"old_password": self.old_password, "new_password": new_password},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 200, r.text)

        r2 = self.client.post(
            "/api/v1/auth/login",
            json={"username": self.username, "password": self.old_password},
        )
        self.assertIn(r2.status_code, (400, 401), r2.text)

        r3 = self.client.post(
            "/api/v1/auth/login",
            json={"username": self.username, "password": new_password},
        )
        self.assertEqual(r3.status_code, 200, r3.text)
        data = self._envelope(r3)
        self.assertEqual(data["username"], self.username)
        self.assertEqual(data["access_profile"], "chat_first")

    def test_change_password_rejects_wrong_old(self) -> None:
        r = self.client.post(
            "/api/v1/auth/change-password",
            json={"old_password": "wrong-old", "new_password": "NewPwd!5678"},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("incorrect current password", r.text)

    def test_chat_first_user_can_update_own_profile(self) -> None:
        new_email = f"updated_{self.username}@example.com"
        r = self.client.patch(
            "/api/v1/auth/me",
            json={"display_name": "Updated Name", "email": new_email},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 200, r.text)
        data = self._envelope(r)
        self.assertEqual(data["display_name"], "Updated Name")
        self.assertEqual(data["email"], new_email)

        r2 = self.client.get("/api/v1/auth/me", headers=self.headers)
        self.assertEqual(r2.status_code, 200, r2.text)
        me = self._envelope(r2)
        self.assertEqual(me["display_name"], "Updated Name")
        self.assertEqual(me["email"], new_email)

    def test_update_profile_email_unique_violation(self) -> None:
        other_username = f"other_{os.urandom(4).hex()}"
        other_email = f"taken_{other_username}@example.com"
        with get_conn() as conn:
            other_user_id = create_user(
                conn,
                username=other_username,
                password="anything-1",
                role="member",
                access_profile="standard",
                email=other_email,
            )
        self._extra_user_ids.append(other_user_id)

        r = self.client.patch(
            "/api/v1/auth/me",
            json={"email": other_email},
            headers=self.headers,
        )
        self.assertEqual(r.status_code, 409, r.text)


if __name__ == "__main__":
    unittest.main()
