"""MCP Object ACL tests — AC 19, 20 + PR5 visibility_scope."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.mcp.acl import check_review_access
from app.mcp.identity import McpIdentity


def _make_identity(*, im_platform="feishu", im_user_id="user1", platform_user_id="plat1", role="member"):
    return McpIdentity(
        binding_id="b1",
        im_platform=im_platform,
        im_user_id=im_user_id,
        platform_user_id=platform_user_id,
        role=role,
        display_name="Test User",
        im_subject=f"{im_platform}:{im_user_id}",
    )


class TestObjectACL(unittest.TestCase):
    """AC 19-20: IDOR protection + admin exception + visibility_scope."""

    # AC 19: IDOR — user tries to access another user's review → OWNER_MISMATCH
    @patch("app.mcp.acl._fetch_run_acl")
    def test_ac19_idor_owner_mismatch(self, mock_fetch):
        mock_fetch.return_value = {
            "run_id": "r1", "owner_user_id": "other_plat",
            "owner_im_subject": "feishu:other_user", "visibility_scope": "user",
        }
        identity = _make_identity(im_user_id="user1")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertEqual(result, "OWNER_MISMATCH")

    # AC 20: admin can access any review
    @patch("app.mcp.acl._fetch_run_acl")
    def test_ac20_admin_exception(self, mock_fetch):
        mock_fetch.return_value = {
            "run_id": "r1", "owner_user_id": "other_plat",
            "owner_im_subject": "feishu:other_user", "visibility_scope": "user",
        }
        identity = _make_identity(role="admin", im_user_id="admin1")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertIsNone(result)

    # Owner matches via platform_user_id → pass
    @patch("app.mcp.acl._fetch_run_acl")
    def test_owner_match_by_platform_user_id(self, mock_fetch):
        mock_fetch.return_value = {
            "run_id": "r1", "owner_user_id": "plat1",
            "owner_im_subject": None, "visibility_scope": "user",
        }
        identity = _make_identity(im_user_id="user1", platform_user_id="plat1")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertIsNone(result)

    # Owner matches via im_subject (legacy) → pass
    @patch("app.mcp.acl._fetch_run_acl")
    def test_owner_match_by_im_subject(self, mock_fetch):
        mock_fetch.return_value = {
            "run_id": "r1", "owner_user_id": None,
            "owner_im_subject": "feishu:user1", "visibility_scope": "user",
        }
        identity = _make_identity(im_user_id="user1")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertIsNone(result)

    # NULL owner — non-admin, private scope → OWNER_MISMATCH
    @patch("app.mcp.acl._fetch_run_acl")
    def test_null_owner_non_admin(self, mock_fetch):
        mock_fetch.return_value = {
            "run_id": "r1", "owner_user_id": None,
            "owner_im_subject": None, "visibility_scope": "user",
        }
        identity = _make_identity(role="member")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertEqual(result, "OWNER_MISMATCH")

    # NULL owner — admin → pass
    @patch("app.mcp.acl._fetch_run_acl")
    def test_null_owner_admin_pass(self, mock_fetch):
        mock_fetch.return_value = {
            "run_id": "r1", "owner_user_id": None,
            "owner_im_subject": None, "visibility_scope": "user",
        }
        identity = _make_identity(role="admin")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertIsNone(result)

    # Run not found → OWNER_MISMATCH
    @patch("app.mcp.acl._fetch_run_acl")
    def test_run_not_found(self, mock_fetch):
        mock_fetch.return_value = None
        identity = _make_identity()
        result = check_review_access(MagicMock(), run_id="nonexistent", identity=identity)
        self.assertEqual(result, "OWNER_MISMATCH")

    # PR5: shared visibility_scope → non-owner can access
    @patch("app.mcp.acl._fetch_run_acl")
    def test_shared_scope_allows_non_owner(self, mock_fetch):
        mock_fetch.return_value = {
            "run_id": "r1", "owner_user_id": "other_plat",
            "owner_im_subject": "feishu:other_user", "visibility_scope": "shared",
        }
        identity = _make_identity(im_user_id="user1", platform_user_id="plat1")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertIsNone(result)

    # PR5: system visibility_scope → non-owner can access
    @patch("app.mcp.acl._fetch_run_acl")
    def test_system_scope_allows_non_owner(self, mock_fetch):
        mock_fetch.return_value = {
            "run_id": "r1", "owner_user_id": "other_plat",
            "owner_im_subject": None, "visibility_scope": "system",
        }
        identity = _make_identity(im_user_id="user1", platform_user_id="plat1")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
