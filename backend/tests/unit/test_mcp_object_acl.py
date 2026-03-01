"""MCP Object ACL tests — AC 19, 20."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.mcp.acl import check_review_access
from app.mcp.identity import McpIdentity


def _make_identity(*, im_platform="feishu", im_user_id="user1", role="reviewer"):
    return McpIdentity(
        binding_id="b1",
        im_platform=im_platform,
        im_user_id=im_user_id,
        platform_user_id="plat1",
        role=role,
        display_name="Test User",
        im_subject=f"{im_platform}:{im_user_id}",
    )


class TestObjectACL(unittest.TestCase):
    """AC 19-20: IDOR protection + admin exception."""

    # AC 19: IDOR — user tries to access another user's review → OWNER_MISMATCH
    @patch("app.mcp.acl.fetch_one")
    def test_ac19_idor_owner_mismatch(self, mock_fetch):
        mock_fetch.return_value = {"run_id": "r1", "owner_im_subject": "feishu:other_user"}
        identity = _make_identity(im_user_id="user1")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertEqual(result, "OWNER_MISMATCH")

    # AC 20: admin can access any review
    @patch("app.mcp.acl.fetch_one")
    def test_ac20_admin_exception(self, mock_fetch):
        mock_fetch.return_value = {"run_id": "r1", "owner_im_subject": "feishu:other_user"}
        identity = _make_identity(role="admin", im_user_id="admin1")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertIsNone(result)

    # Additional: owner matches → pass
    @patch("app.mcp.acl.fetch_one")
    def test_owner_match_pass(self, mock_fetch):
        mock_fetch.return_value = {"run_id": "r1", "owner_im_subject": "feishu:user1"}
        identity = _make_identity(im_user_id="user1")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertIsNone(result)

    # Additional: NULL owner (historical Web run) — non-admin → OWNER_MISMATCH
    @patch("app.mcp.acl.fetch_one")
    def test_null_owner_non_admin(self, mock_fetch):
        mock_fetch.return_value = {"run_id": "r1", "owner_im_subject": None}
        identity = _make_identity(role="reviewer")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertEqual(result, "OWNER_MISMATCH")

    # Additional: NULL owner — admin → pass
    @patch("app.mcp.acl.fetch_one")
    def test_null_owner_admin_pass(self, mock_fetch):
        mock_fetch.return_value = {"run_id": "r1", "owner_im_subject": None}
        identity = _make_identity(role="admin")
        result = check_review_access(MagicMock(), run_id="r1", identity=identity)
        self.assertIsNone(result)

    # Additional: run not found → OWNER_MISMATCH
    @patch("app.mcp.acl.fetch_one")
    def test_run_not_found(self, mock_fetch):
        mock_fetch.return_value = None
        identity = _make_identity()
        result = check_review_access(MagicMock(), run_id="nonexistent", identity=identity)
        self.assertEqual(result, "OWNER_MISMATCH")


if __name__ == "__main__":
    unittest.main()
