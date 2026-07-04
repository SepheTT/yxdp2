from __future__ import annotations

import json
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

    @patch("app.services.skill_service.fetch_all", return_value=[])
    def test_catalog_filters_and_sort_are_projected_safely(self, mock_fetch_all):
        list_skills(
            MagicMock(),
            user_id="admin-1",
            role="admin",
            category="learn",
            capability_type="evaluate",
            execution_profile="general_flexible",
            visibility_scope="user",
            tag="ppt",
            sort_by="name",
            sort_order="asc",
        )

        sql = mock_fetch_all.call_args.args[1]
        params = mock_fetch_all.call_args.args[2]
        self.assertIn("skill_category = %s", sql)
        self.assertIn("capability_type = %s", sql)
        self.assertIn("execution_profile = %s", sql)
        self.assertIn("visibility_scope = %s", sql)
        self.assertIn("ltag.tags ILIKE %s", sql)
        self.assertIn("ORDER BY skill_name ASC, skill_id ASC", sql)
        self.assertIn("learn", params)
        self.assertIn("evaluate", params)
        self.assertIn("general_flexible", params)
        self.assertIn("user", params)
        self.assertIn("%ppt%", params)

    def test_catalog_sort_rejects_unsupported_field(self):
        with self.assertRaisesRegex(ValueError, "unsupported_sort_by"):
            list_skills(MagicMock(), user_id="admin-1", role="admin", sort_by=";drop")

    @patch("app.services.skill_service.fetch_all")
    def test_catalog_projects_market_tags_without_second_category_source(self, mock_fetch_all):
        skill_row = {
            "skill_id": "skill-1",
            "skill_name": "Demo Skill",
            "skill_code": "demo",
            "skill_category": "learn",
            "applicable_review_type": "general_task",
            "execution_profile": "general_flexible",
            "status": "published",
            "visibility_scope": "user",
            "owner_user_id": "admin-1",
            "updated_by": "admin-1",
            "created_at": "2026-01-01T00:00:00Z",
            "updated_at": "2026-01-02T00:00:00Z",
        }
        version_row = {
            "skill_id": "skill-1",
            "version_label": "v1",
            "is_published": 1,
            "clinical_intent": "Demo",
            "runtime_mode": "default",
            "runtime_adapter": "prompt",
            "output_object_types_json": None,
            "launch_contract_json": None,
            "reasoning_schema_json": None,
            "entry_shell_policy": None,
            "package_id": None,
            "package_source_type": None,
            "package_source_ref": None,
            "package_source_repo": None,
            "package_source_path": None,
            "package_source_branch": None,
            "package_import_status": None,
            "package_pack_format": None,
            "rn_latest": 1,
            "rn_pub": 1,
        }
        mock_fetch_all.side_effect = [
            [skill_row],
            [version_row],
            [{"skill_id": "skill-1", "tags": json.dumps(["ppt", "learn"])}],
        ]

        rows = list_skills(MagicMock(), user_id="admin-1", role="admin")

        self.assertEqual(rows[0]["skill_category"], "learn")
        self.assertEqual(rows[0]["tags"], ["ppt", "learn"])


if __name__ == "__main__":
    unittest.main()
