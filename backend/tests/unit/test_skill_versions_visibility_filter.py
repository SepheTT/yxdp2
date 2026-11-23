from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, get_conn, init_db, utc_now_iso
from app.services.skill_service import list_skill_versions


class TestSkillVersionsVisibilityFilter(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._orig_llm_mock_mode = os.environ.get("LLM_MOCK_MODE")
        os.environ["LLM_MOCK_MODE"] = "true"
        get_settings.cache_clear()
        init_db()

    @classmethod
    def tearDownClass(cls) -> None:
        if cls._orig_llm_mock_mode is None:
            os.environ.pop("LLM_MOCK_MODE", None)
        else:
            os.environ["LLM_MOCK_MODE"] = cls._orig_llm_mock_mode
        get_settings.cache_clear()

    def test_non_owner_sees_only_published_versions(self) -> None:
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """
                INSERT INTO skills(
                  skill_id, skill_name, skill_code, skill_category, applicable_review_type,
                  status, owner_user_id, updated_by, created_at, updated_at, visibility_scope
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    skill_id,
                    "nl skill",
                    f"nl_{uuid.uuid4().hex[:8]}",
                    "record",
                    "chart_qc_case_review",
                    "draft",
                    "owner-1",
                    "owner-1",
                    now,
                    now,
                    "shared",
                ),
            )
            rows = [
                (str(uuid.uuid4()), "published", 1, "manual"),
                (str(uuid.uuid4()), "manual-draft", 0, "manual"),
                (str(uuid.uuid4()), "nl-draft", 0, "nl_clinical_method_authoring_v1"),
            ]
            for version_id, label, is_published, authoring_source in rows:
                execute(
                    conn,
                    """
                    INSERT INTO skill_versions(
                      skill_version_id, skill_id, version_label, is_published, authoring_source, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (version_id, skill_id, label, is_published, authoring_source, now),
                )

            visible_to_viewer = list_skill_versions(
                conn,
                skill_id,
                viewer_user_id="viewer-1",
                is_admin=False,
            )
            visible_labels = [item["version_label"] for item in visible_to_viewer]
            self.assertIn("published", visible_labels)
            self.assertNotIn("manual-draft", visible_labels)
            self.assertNotIn("nl-draft", visible_labels)

            visible_to_owner = list_skill_versions(
                conn,
                skill_id,
                viewer_user_id="owner-1",
                is_admin=False,
            )
            owner_labels = [item["version_label"] for item in visible_to_owner]
            self.assertIn("nl-draft", owner_labels)

            from fastapi import FastAPI
            from fastapi.testclient import TestClient
            from app.api.deps import get_current_user, get_db
            from app.api.v1.skills import router
            from app.schemas.auth import CurrentUser

            app = FastAPI()
            app.include_router(router, prefix="/api/v1")
            app.dependency_overrides[get_db] = lambda: conn
            app.dependency_overrides[get_current_user] = lambda: CurrentUser("viewer-1", "member", "Member", "test")
            route = f"/api/v1/skills/{skill_id}/versions"
            with TestClient(app) as client:
                self.assertEqual(client.get(route, params={"version_id": rows[0][0]}).status_code, 200)
                for entry in rows[1:]:
                    self.assertEqual(client.get(route, params={"version_id": entry[0]}).status_code, 404)
                for user_id, role in (("owner-1", "member"), ("administrator", "admin")):
                    app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id, role, "Owner", "test")
                    self.assertEqual(client.get(route, params={"version_id": rows[1][0]}).status_code, 200)
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
