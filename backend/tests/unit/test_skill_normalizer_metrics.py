from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one, get_conn, init_db
from app.services.skill_normalizer.metrics import (
    record_compile_failure,
    record_dryrun,
    record_mapping_gap,
    record_preview,
)


class TestSkillNormalizerMetrics(unittest.TestCase):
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

    def test_recorders_write_events_and_gap_view_aggregates(self) -> None:
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            version_id = str(uuid.uuid4())
            now = "2026-04-19T10:00:00+00:00"

            conn.execute(
                """
                INSERT INTO skills(
                  skill_id, skill_name, skill_code, skill_category, applicable_review_type,
                  status, owner_user_id, updated_by, created_at, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    skill_id,
                    "metrics skill",
                    f"metrics_{uuid.uuid4().hex[:8]}",
                    "record",
                    "chart_qc_case_review",
                    "draft",
                    "author-1",
                    "author-1",
                    now,
                    now,
                ),
            )
            conn.execute(
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, authoring_source,
                  source_type, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    version_id,
                    skill_id,
                    "draft-v1",
                    "nl_clinical_method_authoring_v1",
                    "guideline_doc",
                    now,
                ),
            )

            record_preview(
                conn,
                skill_version_id=version_id,
                skill_id=skill_id,
                source_type="guideline_doc",
                publishable=False,
                warning_codes=["insufficient_mapping_coverage"],
                review_type_source="candidate_pending_confirmation",
            )
            record_compile_failure(
                conn,
                skill_version_id=version_id,
                source_type="guideline_doc",
                failure_kind="compiled_schema_invalid",
                detail="mock failure",
            )
            record_dryrun(
                conn,
                skill_version_id=version_id,
                run_id="run-1",
                fixture_id="fixture-1",
                status="success",
                success=True,
                findings_count=3,
            )
            record_mapping_gap(
                conn,
                draft_id=version_id,
                gap_kind="section_role",
                missing_item="术后病程记录",
            )
            record_mapping_gap(
                conn,
                draft_id=version_id,
                gap_kind="section_role",
                missing_item="术后病程记录",
            )
            record_mapping_gap(
                conn,
                draft_id=version_id,
                gap_kind="section_role",
                missing_item="术后病程记录",
            )

            rows = fetch_all(
                conn,
                """
                SELECT event_type, success, failure_kind
                FROM nl_authoring_events
                WHERE skill_version_id = %s
                ORDER BY event_type
                """,
                (version_id,),
            )
            self.assertEqual([row["event_type"] for row in rows], ["compile_failure", "dryrun", "preview"])

            quality_row = fetch_one(
                conn,
                """
                SELECT preview_count, compile_failure_count, dryrun_count, dryrun_success_count
                FROM v_nl_authoring_quality
                ORDER BY day DESC
                LIMIT 1
                """,
                (),
            )
            self.assertGreaterEqual(quality_row["preview_count"], 1)
            self.assertGreaterEqual(quality_row["compile_failure_count"], 1)
            self.assertGreaterEqual(quality_row["dryrun_count"], 1)
            self.assertGreaterEqual(quality_row["dryrun_success_count"], 1)

            gap_row = fetch_one(
                conn,
                """
                SELECT occurrence_count, adr_trigger_candidate
                FROM v_nl_authoring_mapping_gaps
                WHERE gap_kind = %s AND missing_item = %s
                """,
                ("section_role", "术后病程记录"),
            )
            self.assertEqual(gap_row["occurrence_count"], 3)
            self.assertTrue(gap_row["adr_trigger_candidate"])
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
