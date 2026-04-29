from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.skill_lifecycle_service import archive_skill, restore_skill
from app.services.skill_service import list_skills


class TestPublishRestrictedOrthogonalToStatus(unittest.TestCase):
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

    def test_publish_restricted_does_not_change_archive_restore_or_listing_visibility(self) -> None:
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            version_id = str(uuid.uuid4())
            listing_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """
                INSERT INTO skills(
                  skill_id, skill_name, skill_code, skill_category, applicable_review_type,
                  status, owner_user_id, updated_by, visibility_scope, publish_restricted, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s)
                """,
                (
                    skill_id,
                    "restricted published skill",
                    f"restricted_{uuid.uuid4().hex[:8]}",
                    "record",
                    "chart_qc_case_review",
                    "published",
                    "owner-1",
                    "owner-1",
                    "system",
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, is_published, created_at
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (version_id, skill_id, "v1", 1, now),
            )
            execute(
                conn,
                """
                INSERT INTO skill_market_listings(
                  listing_id, skill_id, version_id, publisher_id, source_type, status, trust_level,
                  display_name, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (listing_id, skill_id, version_id, "system", "local", "published", "trusted", "Listing", now, now),
            )

            visible_before = list_skills(conn, user_id="admin-1", role="admin")
            self.assertIn(skill_id, {row["skill_id"] for row in visible_before})

            archived = archive_skill(conn, skill_id, archived_by="admin-1", reason="test")
            self.assertEqual(archived["skill"]["status"], "archived")
            listing_row = fetch_one(
                conn,
                "SELECT status FROM skill_market_listings WHERE listing_id = %s",
                (listing_id,),
            )
            self.assertEqual(listing_row["status"], "archived")

            restored = restore_skill(conn, skill_id)
            self.assertEqual(restored["status"], "published")
            restored_skill = fetch_one(
                conn,
                "SELECT publish_restricted, status FROM skills WHERE skill_id = %s",
                (skill_id,),
            )
            self.assertTrue(restored_skill["publish_restricted"])
            self.assertEqual(restored_skill["status"], "published")
            conn.rollback()
