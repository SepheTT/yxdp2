from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_all, get_conn, init_db, utc_now_iso


class TestProductionSkillRunsView(unittest.TestCase):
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

    def test_production_view_filters_out_authoring_dryrun(self) -> None:
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            skill_version_id = str(uuid.uuid4())
            case_dryrun_id = str(uuid.uuid4())
            case_prod_id = str(uuid.uuid4())
            review_dryrun_id = str(uuid.uuid4())
            review_prod_id = str(uuid.uuid4())
            general_run_id = str(uuid.uuid4())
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
                    "production view skill",
                    f"prod_view_{uuid.uuid4().hex[:8]}",
                    "record",
                    "chart_qc_case_review",
                    "published",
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
                  skill_version_id, skill_id, version_label, is_published, created_at
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (skill_version_id, skill_id, "v1", 1, now),
            )
            execute(
                conn,
                "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
                (case_dryrun_id, "dryrun-case", "P001", now),
            )
            execute(
                conn,
                "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
                (case_prod_id, "prod-case", "P002", now),
            )
            execute(
                conn,
                """
                INSERT INTO review_runs(
                  run_id, case_id, review_types_json, skill_ids_json, runner_scope, primary_skill_id,
                  status, final_outcome, created_at, run_purpose
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    review_dryrun_id,
                    case_dryrun_id,
                    '["chart_qc_case_review"]',
                    f'["{skill_id}"]',
                    "case",
                    skill_id,
                    "success",
                    "normal",
                    now,
                    "authoring_dryrun",
                ),
            )
            execute(
                conn,
                """
                INSERT INTO review_runs(
                  run_id, case_id, review_types_json, skill_ids_json, runner_scope, primary_skill_id,
                  status, final_outcome, created_at, run_purpose
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    review_prod_id,
                    case_prod_id,
                    '["chart_qc_case_review"]',
                    f'["{skill_id}"]',
                    "case",
                    skill_id,
                    "success",
                    "normal",
                    now,
                    "production_review",
                ),
            )
            execute(
                conn,
                """
                INSERT INTO general_runs(
                  run_id, skill_id, skill_version_id, user_id, input_text, status,
                  created_at, run_purpose
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    general_run_id,
                    skill_id,
                    skill_version_id,
                    "member-1",
                    "hello",
                    "success",
                    now,
                    "production_review",
                ),
            )

            tracked_run_ids = (review_dryrun_id, review_prod_id, general_run_id)
            all_rows = fetch_all(
                conn,
                """
                SELECT run_id
                FROM skill_runs_view
                WHERE run_id = ANY(%s)
                ORDER BY run_id
                """,
                (list(tracked_run_ids),),
            )
            production_rows = fetch_all(
                conn,
                """
                SELECT run_id
                FROM production_skill_runs_view
                WHERE run_id = ANY(%s)
                ORDER BY run_id
                """,
                (list(tracked_run_ids),),
            )

            self.assertEqual({row["run_id"] for row in all_rows}, {review_dryrun_id, review_prod_id, general_run_id})
            self.assertEqual({row["run_id"] for row in production_rows}, {review_prod_id, general_run_id})
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
