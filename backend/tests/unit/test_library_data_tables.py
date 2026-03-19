"""Tests for GET /library/skills/{skill_id}/data-tables endpoint."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.schemas.auth import CurrentUser

_MOCK_MEMBER = CurrentUser(user_id="u-1", role="member", display_name="Test", auth_method="test")


class TestListSkillDataTables(unittest.TestCase):
    @patch("app.api.v1.library._assert_skill_access")
    @patch("app.services.data_table_service.list_skill_data_tables", return_value=[])
    @patch("app.api.v1.library.get_db")
    def test_returns_empty_for_unknown_skill(self, mock_get_db, mock_list, _mock_access):
        from app.api.v1.library import list_skill_data_tables_api

        conn = MagicMock()
        result = list_skill_data_tables_api(
            skill_id="nonexistent-skill",
            conn=conn,
            user_id="u-1",
            _current_user=_MOCK_MEMBER,
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["tables"], [])
        self.assertEqual(result["data"]["total"], 0)

    @patch("app.api.v1.library._assert_skill_access")
    @patch("app.services.data_table_service.list_skill_data_tables")
    @patch("app.api.v1.library.get_db")
    def test_returns_tables_with_correct_fields(self, mock_get_db, mock_list, _mock_access):
        from app.api.v1.library import list_skill_data_tables_api

        mock_list.return_value = [{
            "table_id": "t-1",
            "skill_id": "sk-1",
            "source_file_id": "f-1",
            "pg_table_name": "sdt_abc",
            "original_name": "drug_list.csv",
            "sheet_name": None,
            "column_names": '["name", "dose", "unit"]',
            "row_count": 100,
            "enabled": True,
            "owner_user_id": "default",
            "created_at": "2026-03-01T00:00:00Z",
            "updated_at": "2026-03-01T00:00:00Z",
        }]

        conn = MagicMock()
        result = list_skill_data_tables_api(
            skill_id="sk-1",
            conn=conn,
            user_id="u-1",
            _current_user=_MOCK_MEMBER,
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["data"]["total"], 1)
        table = result["data"]["tables"][0]
        self.assertEqual(table["pg_table_name"], "sdt_abc")
        self.assertEqual(table["original_name"], "drug_list.csv")
        self.assertEqual(table["row_count"], 100)

    def test_rejects_viewer_role(self):
        """Verify require_role('member') rejects viewer with 403."""
        from fastapi import HTTPException
        from app.api.deps import require_role

        checker = require_role("member")
        viewer = CurrentUser(user_id="v", role="viewer", display_name="V", auth_method="test")
        with self.assertRaises(HTTPException) as ctx:
            checker(current_user=viewer)
        self.assertEqual(ctx.exception.status_code, 403)


if __name__ == "__main__":
    unittest.main()
