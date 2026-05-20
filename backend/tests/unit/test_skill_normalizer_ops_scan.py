from __future__ import annotations

import os
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_all, get_conn, init_db, utc_now_iso
from app.services.skill_normalizer.ops_scan import scan_nl_authoring_views


class TestSkillNormalizerOpsScan(unittest.TestCase):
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

    def _insert_skill_version(self, conn) -> tuple[str, str]:
        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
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
                "ops scan skill",
                f"ops_{uuid.uuid4().hex[:8]}",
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
              skill_version_id, skill_id, version_label, authoring_source, is_published, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                version_id,
                skill_id,
                "v1",
                "nl_clinical_method_authoring_v1",
                1,
                now,
            ),
        )
        return skill_id, version_id

    def test_evidence_monitor_scan_creates_single_unresolved_alert(self) -> None:
        with get_conn() as conn:
            skill_id, version_id = self._insert_skill_version(conn)
            case_id = str(uuid.uuid4())
            base_day = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=13)
            scan_now = (base_day + timedelta(days=13, hours=12)).isoformat()
            execute(
                conn,
                "INSERT INTO review_cases(case_id, case_name, patient_id_masked, created_at) VALUES (%s, %s, %s, %s)",
                (case_id, "case", "P001", base_day.isoformat()),
            )
            for day in range(14):
                date = (base_day + timedelta(days=day)).isoformat()
                run_id = str(uuid.uuid4())
                finding_id = str(uuid.uuid4())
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
                        date,
                        "production_review",
                    ),
                )
                qc_run_id = str(uuid.uuid4())
                execute(
                    conn,
                    """
                    INSERT INTO qc_run(
                      qc_run_id, review_run_id, run_type, skill_id, capability_type,
                      status, sequence_no, attempt_no, is_active, execution_path
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (qc_run_id, run_id, "full", skill_id, "chart_qc_case_review",
                     "succeeded", 0, 1, True, "v1"),
                )
                execute(
                    conn,
                    """
                    INSERT INTO findings(
                      finding_id, run_id, case_skill_run_id, capability_type, finding_type, risk_level, blocked, created_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (finding_id, run_id, qc_run_id, "chart_qc_case_review", "issue", "medium", 0, date),
                )

            notifications: list[str] = []
            result = scan_nl_authoring_views(
                conn,
                now_iso=scan_now,
                renotify_after_hours=48,
                notifier=lambda user_id, task_name, payload: notifications.append(user_id),
            )
            matching_result_alerts = [
                alert for alert in result["evidence_alerts"]
                if alert.get("skill_version_id") == version_id
            ]
            alerts = fetch_all(
                conn,
                "SELECT alert_id, metric_name FROM nl_authoring_alerts WHERE skill_version_id = %s",
                (version_id,),
            )
            self.assertEqual(len(matching_result_alerts), 1)
            self.assertEqual(len(alerts), 1)
            self.assertEqual(alerts[0]["metric_name"], "empty_evidence_ratio")

            second = scan_nl_authoring_views(
                conn,
                now_iso=scan_now,
                renotify_after_hours=48,
                notifier=lambda user_id, task_name, payload: notifications.append(user_id),
            )
            alerts_again = fetch_all(conn, "SELECT alert_id FROM nl_authoring_alerts", ())
            matching_second_alerts = [
                alert for alert in second["evidence_alerts"]
                if alert.get("skill_version_id") == version_id
            ]
            self.assertEqual(
                len([row for row in alerts_again if row.get("alert_id") == alerts[0]["alert_id"]]),
                1,
            )
            self.assertEqual(len(matching_second_alerts), 1)
            self.assertFalse(matching_second_alerts[0]["created"])
            conn.rollback()

    def test_mapping_gap_scan_requires_14_day_span(self) -> None:
        with get_conn() as conn:
            _, version_id = self._insert_skill_version(conn)
            for day in (1, 7, 14):
                date = f"2026-04-{day:02d}T00:00:00+00:00"
                execute(
                    conn,
                    """
                    INSERT INTO nl_authoring_mapping_gaps(
                      id, gap_kind, missing_item, draft_id, created_at
                    ) VALUES (%s, %s, %s, %s, %s)
                    """,
                    (str(uuid.uuid4()), "section_role", "术后病程记录", version_id, date),
                )

            result = scan_nl_authoring_views(
                conn,
                now_iso="2026-04-19T12:00:00+00:00",
                renotify_after_hours=48,
                notifier=lambda user_id, task_name, payload: None,
            )
            self.assertEqual(len(result["mapping_gap_alerts"]), 1)
            alert_row = fetch_all(
                conn,
                "SELECT metric_name FROM nl_authoring_alerts WHERE skill_version_id = %s",
                (version_id,),
            )
            self.assertEqual(len(alert_row), 1)
            self.assertIn("mapping_gap:section_role", alert_row[0]["metric_name"])
            conn.rollback()
