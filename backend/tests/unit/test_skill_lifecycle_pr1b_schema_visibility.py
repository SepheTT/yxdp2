from __future__ import annotations

import inspect
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.api.v1 import chart_studio, skills as skills_api
from app.api.v1 import skills_from_blueprint
from app.core import database_pg
from app.schemas.auth import CurrentUser
from app.services import bootstrap, github_import_service, skill_run_service
from app.services.skill_resources_service import SkillResourcesError, get_skill_resources


def _viewer(user_id: str = "viewer-1") -> CurrentUser:
    return CurrentUser(
        user_id=user_id,
        role="viewer",
        display_name=user_id,
        auth_method="test",
    )


class SkillLifecyclePr1BSchemaVisibilityTests(unittest.TestCase):
    def test_skills_visibility_default_is_fail_closed_user(self):
        source = inspect.getsource(database_pg.init_pg_tables)

        self.assertIn("ALTER TABLE skills ADD COLUMN IF NOT EXISTS visibility_scope VARCHAR DEFAULT 'user'", source)
        self.assertIn("ALTER TABLE skills ALTER COLUMN visibility_scope SET DEFAULT 'user'", source)
        self.assertNotIn("ALTER TABLE skills ADD COLUMN IF NOT EXISTS visibility_scope VARCHAR DEFAULT 'system'", source)

    def test_explicit_skill_insert_visibility_sources(self):
        blueprint_source = inspect.getsource(skills_from_blueprint._persist_artifact_skill)
        bootstrap_source = inspect.getsource(bootstrap.ensure_seed_data)
        github_source = inspect.getsource(github_import_service.import_skill_from_github)

        self.assertIn("updated_by, visibility_scope", blueprint_source)
        self.assertIn('"user"', blueprint_source)
        self.assertIn("status, visibility_scope", bootstrap_source)
        self.assertIn('"system"', bootstrap_source)
        self.assertIn('"user"', github_source)

    @patch("app.api.v1.skills.get_skill_detail")
    def test_skill_detail_missing_visibility_is_not_public(self, mock_get_detail):
        mock_get_detail.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        with self.assertRaises(HTTPException) as raised:
            skills_api.get_skill_item("skill-1", conn=object(), current_user=_viewer())

        self.assertEqual(raised.exception.status_code, 404)

    @patch("app.api.v1.skills.list_skill_versions")
    @patch("app.api.v1.skills.get_skill_detail")
    def test_skill_versions_missing_visibility_is_not_public(self, mock_get_detail, mock_list_versions):
        mock_get_detail.return_value = {
            "skill_id": "skill-1",
            "owner_user_id": "owner-1",
            "updated_by": "owner-1",
        }

        with self.assertRaises(HTTPException) as raised:
            skills_api.get_skill_versions("skill-1", conn=object(), current_user=_viewer())

        self.assertEqual(raised.exception.status_code, 404)
        mock_list_versions.assert_not_called()

    def test_chart_studio_missing_visibility_is_not_public(self):
        with self.assertRaises(HTTPException) as raised:
            chart_studio._check_skill_visibility(
                {
                    "skill_id": "skill-1",
                    "owner_user_id": "owner-1",
                    "updated_by": "owner-1",
                    "department_id": None,
                },
                _viewer(),
            )

        self.assertEqual(raised.exception.status_code, 404)

    def test_skill_resources_missing_visibility_is_not_public(self):
        with patch(
            "app.services.skill_resources_service.fetch_one",
            return_value={
                "skill_id": "skill-1",
                "owner_user_id": "owner-1",
                "updated_by": "owner-1",
                "department_id": None,
            },
        ):
            with self.assertRaises(SkillResourcesError) as raised:
                get_skill_resources(
                    object(),
                    "skill-1",
                    viewer_user_id="viewer-1",
                    role="viewer",
                )

        self.assertEqual(raised.exception.code, "skill_not_found")

    def test_public_run_missing_visibility_is_not_public(self):
        self.assertFalse(
            skill_run_service._is_skill_visible_to_user(
                {
                    "skill_id": "skill-1",
                    "owner_user_id": "owner-1",
                    "updated_by": "owner-1",
                },
                user_id="viewer-1",
                is_admin=False,
            )
        )


if __name__ == "__main__":
    unittest.main()
