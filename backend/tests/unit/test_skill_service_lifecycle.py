from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from app.services.skill_service import list_skills


class TestListSkillsLifecycleFilters(unittest.TestCase):
    @patch("app.services.skill_service.fetch_all", return_value=[])
    def test_non_admin_default_excludes_drift_rows(self, mock_fetch_all):
        list_skills(MagicMock(), user_id="viewer-1", role="viewer")

        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("status != 'archived'", sql)
        self.assertIn("NULLIF(BTRIM(archived_at), '') IS NULL", sql)

    @patch("app.services.skill_service.fetch_all", return_value=[])
    def test_admin_default_preserves_raw_lifecycle_rows(self, mock_fetch_all):
        list_skills(MagicMock(), user_id="admin-1", role="admin")

        sql = mock_fetch_all.call_args.args[1]
        self.assertNotIn("status != 'archived'", sql)
        self.assertNotIn("NULLIF(BTRIM(archived_at), '') IS NULL", sql)
        self.assertIn("NULLIF(BTRIM(replaced_by_skill_id), '') IS NULL", sql)

    @patch("app.services.skill_service.fetch_all", return_value=[])
    def test_admin_can_query_drift_lifecycle_state(self, mock_fetch_all):
        list_skills(MagicMock(), user_id="admin-1", role="admin", lifecycle_state="drift")

        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("status != 'archived'", sql)
        self.assertIn("NULLIF(BTRIM(archived_at), '') IS NOT NULL", sql)

    @patch("app.services.skill_service.fetch_all", return_value=[])
    def test_default_list_excludes_replaced_skills(self, mock_fetch_all):
        list_skills(MagicMock(), user_id="viewer-1", role="viewer")

        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("NULLIF(BTRIM(replaced_by_skill_id), '') IS NULL", sql)

    @patch("app.services.skill_service.fetch_all", return_value=[])
    def test_admin_can_query_replaced_lifecycle_state(self, mock_fetch_all):
        list_skills(MagicMock(), user_id="admin-1", role="admin", lifecycle_state="replaced")

        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("NULLIF(BTRIM(replaced_by_skill_id), '') IS NOT NULL", sql)
        self.assertNotIn("NULLIF(BTRIM(replaced_by_skill_id), '') IS NULL", sql)

    @patch("app.services.skill_service.fetch_all", return_value=[])
    def test_explicit_status_filter_preserves_replaced_rows(self, mock_fetch_all):
        list_skills(MagicMock(), user_id="admin-1", role="admin", status="archived")

        sql = mock_fetch_all.call_args.args[1]
        self.assertIn("status = %s", sql)
        self.assertNotIn("NULLIF(BTRIM(replaced_by_skill_id), '') IS NULL", sql)


if __name__ == "__main__":
    unittest.main()
