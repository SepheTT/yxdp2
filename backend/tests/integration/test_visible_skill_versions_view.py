from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_all, get_conn, init_db, utc_now_iso


class TestVisibleSkillVersionsView(unittest.TestCase):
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

    def test_view_hides_unpublished_versions(self) -> None:
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """
                INSERT INTO skills(
                  skill_id, skill_name, skill_code, skill_category, applicable_review_type,
                  status, owner_user_id, updated_by, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    skill_id,
                    "visible skill",
                    f"visible_{uuid.uuid4().hex[:8]}",
                    "record",
                    "chart_qc_case_review",
                    "draft",
                    "owner-1",
                    "owner-1",
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, is_published, authoring_source, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (str(uuid.uuid4()), skill_id, "published-v1", 1, "manual", now),
            )
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, is_published, authoring_source, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (str(uuid.uuid4()), skill_id, "draft-v2", 0, "nl_clinical_method_authoring_v1", now),
            )

            rows = fetch_all(
                conn,
                """
                SELECT version_label, is_published
                FROM visible_skill_versions
                WHERE skill_id = %s
                ORDER BY created_at DESC, skill_version_id DESC
                """,
                (skill_id,),
            )

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["version_label"], "published-v1")
            self.assertEqual(rows[0]["is_published"], 1)
            conn.rollback()

    def test_view_exposes_all_current_version_columns(self) -> None:
        with get_conn() as conn:
            columns = {}
            for table in ("skill_versions", "visible_skill_versions"):
                columns[table] = [
                    row["column_name"]
                    for row in fetch_all(
                        conn,
                        """
                        SELECT column_name
                        FROM information_schema.columns
                        WHERE table_schema = current_schema() AND table_name = %s
                        ORDER BY ordinal_position
                        """,
                        (table,),
                    )
                ]
            self.assertEqual(columns["visible_skill_versions"], columns["skill_versions"])


if __name__ == "__main__":
    unittest.main()
