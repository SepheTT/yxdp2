from __future__ import annotations

import os
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db


class TestNLAuthoringEvidenceLinkMonitor(unittest.TestCase):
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

    def test_view_uses_only_production_runs_and_computes_ratio(self) -> None:
        with get_conn() as conn:
            skill_id = str(uuid.uuid4())
            version_id = str(uuid.uuid4())
            case_prod_id = str(uuid.uuid4())
            case_dryrun_id = str(uuid.uuid4())
            run_prod_1 = str(uuid.uuid4())
            run_prod_2 = str(uuid.uuid4())
            run_dryrun = str(uuid.uuid4())
            finding_prod_with_evidence = str(uuid.uuid4())
            finding_prod_without_evidence = str(uuid.uuid4())
            finding_dryrun = str(uuid.uuid4())
            evidence_id = str(uuid.uuid4())
            future_day = datetime.now(timezone.utc).replace(hour=9, minute=30, second=0, microsecond=0).isoformat()
            future_day_late = (datetime.fromisoformat(future_day) + timedelta(minutes=15)).isoformat()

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
                    "monitor skill",
                    f"monitor_{uuid.uuid4().hex[:8]}",
                    "record",
                    "chart_qc_case_review",
                    "published",
                    "author-1",
                    "author-1",
                    future_day,
                    future_day,
                ),
            )
            execute(
                conn,
                """
                INSERT INTO skill_versions(
                  skill_version_id, skill_id, version_label, authoring_source,
                  source_type, is_published, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    version_id,
                    skill_id,
                    "v1",
                    "nl_clinical_method_authoring_v1",
                    "guideline_doc",
                    1,
                    future_day,
                ),
            )

            execute(
                conn,
                "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
                (case_prod_id, "prod-case", "P001", future_day),
            )
            execute(
                conn,
                "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
                (case_dryrun_id, "dryrun-case", "P002", future_day),
            )

            qc_run_ids: dict[str, str] = {}
            for run_id, case_id, purpose in (
                (run_prod_1, case_prod_id, "production_review"),
                (run_prod_2, case_prod_id, "production_review"),
                (run_dryrun, case_dryrun_id, "authoring_dryrun"),
            ):
                execute(
                    conn,
                    """
                    INSERT INTO review_runs(
                      run_id, case_id, review_types_json, skill_ids_json, runner_scope, primary_skill_id,
                      status, final_outcome, created_at, run_purpose
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        run_id,
                        case_id,
                        '["chart_qc_case_review"]',
                        f'["{skill_id}"]',
                        "case",
                        skill_id,
                        "success",
                        "normal",
                        future_day,
                        purpose,
                    ),
                )
                qc_run_id = str(uuid.uuid4())
                qc_run_ids[run_id] = qc_run_id
                execute(
                    conn,
                    """
                    INSERT INTO qc_run(
                      qc_run_id, review_run_id, run_type, skill_id, capability_type,
                      status, sequence_no, attempt_no, is_active, execution_path
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (qc_run_id, run_id, "full", skill_id, "chart_qc",
                     "succeeded", 0, 1, True, "v1"),
                )

            execute(
                conn,
                """
                INSERT INTO findings(
                  finding_id, run_id, case_skill_run_id, capability_type,
                  finding_type, risk_level, trigger_conditions_json, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (finding_prod_with_evidence, run_prod_1, qc_run_ids[run_prod_1], "chart_qc",
                 "issue", "high", "[]", future_day),
            )
            execute(
                conn,
                """
                INSERT INTO findings(
                  finding_id, run_id, case_skill_run_id, capability_type,
                  finding_type, risk_level, trigger_conditions_json, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (finding_prod_without_evidence, run_prod_2, qc_run_ids[run_prod_2], "chart_qc",
                 "issue", "medium", "[]", future_day_late),
            )
            execute(
                conn,
                """
                INSERT INTO findings(
                  finding_id, run_id, case_skill_run_id, capability_type,
                  finding_type, risk_level, trigger_conditions_json, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (finding_dryrun, run_dryrun, qc_run_ids[run_dryrun], "chart_qc",
                 "issue", "low", "[]", future_day_late),
            )
            execute(
                conn,
                """
                INSERT INTO evidence_links(
                  evidence_id, finding_id, doc_title, quote_text,
                  anchor_owner_kind, anchor_owner_id, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    evidence_id,
                    finding_prod_with_evidence,
                    "指南",
                    "证据文本",
                    "finding",
                    finding_prod_with_evidence,
                    future_day,
                ),
            )

            row = fetch_one(
                conn,
                """
                SELECT empty_evidence_ratio, findings_total, findings_without_evidence
                FROM v_nl_authoring_evidence_link_monitor
                WHERE day = date_trunc('day', %s::timestamptz)
                """,
                (future_day,),
            )
            self.assertIsNotNone(row)
            self.assertEqual(row["findings_total"], 2)
            self.assertEqual(row["findings_without_evidence"], 1)
            self.assertAlmostEqual(float(row["empty_evidence_ratio"]), 0.5)
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
