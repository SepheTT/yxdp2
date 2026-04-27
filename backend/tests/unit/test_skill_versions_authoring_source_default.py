from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso


class TestSkillVersionsAuthoringSourceDefault(unittest.TestCase):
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

    def test_default_manual_when_authoring_source_omitted(self) -> None:
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            version_id = str(uuid.uuid4())
            now = utc_now_iso()
            execute(
                conn,
                """INSERT INTO skills(skill_id, skill_name, skill_code, skill_category,
                   applicable_review_type, status, created_at, updated_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    skill_id,
                    "test",
                    f"tc_{uuid.uuid4().hex[:8]}",
                    "test",
                    "stroke_medication_review",
                    "draft",
                    now,
                    now,
                ),
            )
            execute(
                conn,
                """INSERT INTO skill_versions(skill_version_id, skill_id, version_label, created_at)
                VALUES (%s, %s, %s, %s)""",
                (version_id, skill_id, "v1", now),
            )
            row = fetch_one(
                conn,
                "SELECT authoring_source FROM skill_versions WHERE skill_version_id = %s",
                (version_id,),
            )
            self.assertEqual(row["authoring_source"], "manual")
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
