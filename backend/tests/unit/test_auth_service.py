"""Tests for auth_service: password hashing, JWT, API tokens."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.auth_service import (
    hash_password,
    verify_password,
    create_jwt,
    decode_jwt,
)


class TestPasswordHashing(unittest.TestCase):
    def test_hash_and_verify(self):
        plain = "MySecretPass123"
        hashed = hash_password(plain)
        self.assertNotEqual(plain, hashed)
        self.assertTrue(verify_password(plain, hashed))

    def test_wrong_password(self):
        hashed = hash_password("correct")
        self.assertFalse(verify_password("wrong", hashed))

    def test_different_hashes(self):
        h1 = hash_password("same")
        h2 = hash_password("same")
        # bcrypt generates different salts
        self.assertNotEqual(h1, h2)
        self.assertTrue(verify_password("same", h1))
        self.assertTrue(verify_password("same", h2))


class TestJWT(unittest.TestCase):
    @patch("app.services.auth_service.get_settings")
    def test_create_and_decode(self, mock_settings):
        mock_settings.return_value.jwt_secret = "test-secret-key-for-unit-test"
        mock_settings.return_value.jwt_expire_hours = 24
        token = create_jwt("user-123", "admin", "Test User")
        payload = decode_jwt(token)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["sub"], "user-123")
        self.assertEqual(payload["role"], "admin")
        self.assertEqual(payload["display_name"], "Test User")

    @patch("app.services.auth_service.get_settings")
    def test_invalid_token(self, mock_settings):
        mock_settings.return_value.jwt_secret = "test-secret"
        result = decode_jwt("invalid.token.here")
        self.assertIsNone(result)

    @patch("app.services.auth_service.get_settings")
    def test_wrong_secret(self, mock_settings):
        mock_settings.return_value.jwt_secret = "secret-a"
        mock_settings.return_value.jwt_expire_hours = 24
        token = create_jwt("user-1", "member", "User")
        # Decode with different secret
        mock_settings.return_value.jwt_secret = "secret-b"
        result = decode_jwt(token)
        self.assertIsNone(result)

    @patch("app.services.auth_service.get_settings")
    def test_expired_token(self, mock_settings):
        mock_settings.return_value.jwt_secret = "test-secret"
        mock_settings.return_value.jwt_expire_hours = 0  # immediate expiry
        token = create_jwt("user-1", "member", "User")
        import time
        time.sleep(0.1)
        result = decode_jwt(token)
        self.assertIsNone(result)

    @patch("app.services.auth_service.get_settings")
    def test_empty_secret_returns_none(self, mock_settings):
        mock_settings.return_value.jwt_secret = ""
        result = decode_jwt("any-token")
        self.assertIsNone(result)

    @patch("app.services.auth_service.get_settings")
    def test_empty_secret_raises_on_create(self, mock_settings):
        mock_settings.return_value.jwt_secret = ""
        with self.assertRaises(RuntimeError):
            create_jwt("user-1", "admin", "User")


class TestToolGateMemberRole(unittest.TestCase):
    """MCP tool_gate with member role (was reviewer)."""

    def test_role_hierarchy(self):
        from app.mcp.tool_gate import ROLE_HIERARCHY
        self.assertEqual(ROLE_HIERARCHY["viewer"], 0)
        self.assertEqual(ROLE_HIERARCHY["member"], 1)
        self.assertEqual(ROLE_HIERARCHY["admin"], 2)
        self.assertNotIn("reviewer", ROLE_HIERARCHY)

    def test_member_can_create_review(self):
        from app.mcp.tool_gate import check_tool_gate
        result = check_tool_gate(
            tool_name="create_review", role="member", source_skill="review-assistant"
        )
        self.assertIsNone(result)

    def test_viewer_cannot_create_review(self):
        from app.mcp.tool_gate import check_tool_gate
        result = check_tool_gate(
            tool_name="create_review", role="viewer", source_skill="review-assistant"
        )
        self.assertEqual(result, "FORBIDDEN")

    def test_member_can_upload_file(self):
        from app.mcp.tool_gate import check_tool_gate
        result = check_tool_gate(
            tool_name="upload_file", role="member", source_skill="general-task"
        )
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
