"""MCP list_reviews ACL tests — AC 10, 11."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestListReviewsACL(unittest.TestCase):
    """AC 10-11: list_reviews owner filtering."""

    # AC 10: normal user only sees their own reviews (owner filter applied)
    @patch("app.services.review_service.fetch_all")
    @patch("app.services.review_service.fetch_one")
    def test_ac10_normal_user_filtered(self, mock_fetch_one, mock_fetch_all):
        """list_reviews with owner_im_subject includes WHERE clause for non-admin."""
        from app.services.review_service import list_reviews

        conn = MagicMock()
        mock_fetch_one.return_value = {"total": 0}
        mock_fetch_all.return_value = []

        # Must pass role="member" — admin bypasses all filters
        list_reviews(conn, owner_im_subject="feishu:user1", user_id="user1", role="member")

        # Verify count query includes owner_im_subject
        count_call = mock_fetch_one.call_args
        count_sql = count_call[0][1]
        count_params = count_call[0][2]
        self.assertIn("owner_im_subject", count_sql)
        self.assertIn("feishu:user1", count_params)

        # Verify data query also includes owner_im_subject
        data_call = mock_fetch_all.call_args
        data_sql = data_call[0][1]
        data_params = data_call[0][2]
        self.assertIn("owner_im_subject", data_sql)
        self.assertIn("feishu:user1", data_params)

    # AC 11: admin sees all reviews (no owner filter)
    @patch("app.services.review_service.fetch_all")
    @patch("app.services.review_service.fetch_one")
    def test_ac11_admin_sees_all(self, mock_fetch_one, mock_fetch_all):
        """list_reviews without owner_im_subject does not filter by owner."""
        from app.services.review_service import list_reviews

        conn = MagicMock()
        mock_fetch_one.return_value = {"total": 0}
        mock_fetch_all.return_value = []

        list_reviews(conn)

        # Verify SQL does NOT contain owner_im_subject
        count_call = mock_fetch_one.call_args
        count_sql = count_call[0][1]
        self.assertNotIn("owner_im_subject", count_sql)


if __name__ == "__main__":
    unittest.main()
