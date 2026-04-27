from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn, init_db, utc_now_iso
from app.services.skill_normalizer.alerting import check_and_alert, renotify_overdue_alerts


class TestSkillNormalizerAlerting(unittest.TestCase):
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

    def _insert_user(self, conn, *, user_id: str, role: str = "member", is_department_head: bool = False) -> None:
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO users(
              user_id, username, display_name, email, password_hash, role, department,
              is_active, created_at, updated_at, is_department_head
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE, %s, %s, %s)
            """,
            (
                user_id,
                f"{user_id}_{uuid.uuid4().hex[:6]}",
                user_id,
                f"{user_id}_{uuid.uuid4().hex[:6]}@example.com",
                "pw",
                role,
                "pharmacy",
                now,
                now,
                is_department_head,
            ),
        )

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
                "alert skill",
                f"alert_{uuid.uuid4().hex[:8]}",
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
            (version_id, skill_id, "v1", 1, now),
        )
        return skill_id, version_id

    def test_check_and_alert_persists_row_and_notifies_owner_admin_and_head(self) -> None:
        with get_conn() as conn:
            self._insert_user(conn, user_id="owner-1")
            self._insert_user(conn, user_id="admin-1", role="admin")
            self._insert_user(conn, user_id="head-1", is_department_head=True)
            _, version_id = self._insert_skill_version(conn)
            notifications: list[tuple[str, str]] = []

            result = check_and_alert(
                conn,
                metric_name="empty_evidence_ratio",
                value=0.6,
                threshold=0.3,
                version_id=version_id,
                notifier=lambda user_id, task_name, payload: notifications.append((user_id, task_name)),
            )

            row = fetch_one(conn, "SELECT * FROM nl_authoring_alerts WHERE alert_id = %s", (result["alert_id"],))
            self.assertIsNotNone(row)
            self.assertEqual(row["metric_name"], "empty_evidence_ratio")
            recipients = set(result["recipient_user_ids"])
            self.assertIn("owner-1", recipients)
            self.assertIn("admin-1", recipients)
            self.assertIn("head-1", recipients)
            self.assertGreaterEqual(len(notifications), 3)
            conn.rollback()

    def test_renotify_overdue_alerts_after_48_hours(self) -> None:
        with get_conn() as conn:
            self._insert_user(conn, user_id="owner-1")
            self._insert_user(conn, user_id="admin-1", role="admin")
            _, version_id = self._insert_skill_version(conn)
            alert_id = str(uuid.uuid4())
            execute(
                conn,
                """
                INSERT INTO nl_authoring_alerts(
                  alert_id, skill_version_id, metric_name, threshold, observed_value, created_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (alert_id, version_id, "empty_evidence_ratio", 0.3, 0.6, "2026-04-16T00:00:00+00:00"),
            )
            notifications: list[str] = []
            overdue = renotify_overdue_alerts(
                conn,
                now_iso="2026-04-19T01:00:00+00:00",
                notifier=lambda user_id, task_name, payload: notifications.append(user_id),
            )

            self.assertEqual(len(overdue), 1)
            self.assertIn("owner-1", set(notifications))
            self.assertIn("admin-1", set(notifications))
            events = fetch_all(
                conn,
                "SELECT event_type FROM nl_authoring_events WHERE event_type = 'alert_renotified'",
            )
            self.assertEqual(len(events), 1)
            notifications.clear()
            overdue_again = renotify_overdue_alerts(
                conn,
                now_iso="2026-04-19T01:00:00+00:00",
                notifier=lambda user_id, task_name, payload: notifications.append(user_id),
            )
            self.assertEqual(overdue_again, [])
            self.assertEqual(notifications, [])
            conn.rollback()
