from __future__ import annotations

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso
from app.services.skill_normalizer.restriction import (
    check_restriction_trigger,
    consume_approval_token,
    grant_approval_token,
    lift_restriction,
)


class TestSkillNormalizerRestriction(unittest.TestCase):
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

    def _insert_skill(self, conn, *, publish_restricted: bool = False) -> tuple[str, str]:
        skill_id = str(uuid.uuid4())
        version_id = str(uuid.uuid4())
        now = utc_now_iso()
        execute(
            conn,
            """
            INSERT INTO skills(
              skill_id, skill_name, skill_code, skill_category, applicable_review_type,
              status, owner_user_id, updated_by, publish_restricted, created_at, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                skill_id,
                "restriction skill",
                f"restriction_{uuid.uuid4().hex[:8]}",
                "record",
                "chart_qc_case_review",
                "published",
                "owner-1",
                "owner-1",
                publish_restricted,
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

    def test_two_non_accept_resolutions_enable_publish_restricted(self) -> None:
        with get_conn() as conn:
            skill_id, version_id = self._insert_skill(conn)
            for idx, action in enumerate(("rollback_to_prev", "downgrade_to_draft"), start=1):
                execute(
                    conn,
                    """
                    INSERT INTO nl_authoring_alerts(
                      alert_id, skill_version_id, metric_name, threshold, observed_value,
                      created_at, resolved_at, resolved_by, resolved_action
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        str(uuid.uuid4()),
                        version_id,
                        "empty_evidence_ratio",
                        0.3,
                        0.6,
                        utc_now_iso(),
                        f"2026-04-1{idx}T00:00:00+00:00",
                        "reviewer-1",
                        action,
                    ),
                )
            notifications: list[str] = []
            active = check_restriction_trigger(
                conn,
                skill_id=skill_id,
                notifier=lambda user_id, task_name, payload: notifications.append(user_id),
            )
            row = fetch_one(conn, "SELECT publish_restricted FROM skills WHERE skill_id = %s", (skill_id,))
            self.assertTrue(active)
            self.assertTrue(row["publish_restricted"])
            self.assertIn("owner-1", notifications)
            conn.rollback()

    def test_grant_and_consume_token_is_single_use(self) -> None:
        with get_conn() as conn:
            skill_id, _ = self._insert_skill(conn, publish_restricted=True)
            token = grant_approval_token(conn, skill_id=skill_id, granted_by="head-1")
            self.assertTrue(
                consume_approval_token(conn, skill_id=skill_id, token_id=token["token_id"], consumed_by="author-1")
            )
            self.assertFalse(
                consume_approval_token(conn, skill_id=skill_id, token_id=token["token_id"], consumed_by="author-1")
            )
            conn.rollback()

    def test_expired_token_is_rejected(self) -> None:
        with get_conn() as conn:
            skill_id, _ = self._insert_skill(conn, publish_restricted=True)
            execute(
                conn,
                """
                INSERT INTO skill_publish_approval_tokens(
                  token_id, skill_id, granted_by, granted_at, expires_at
                ) VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    "expired-token",
                    skill_id,
                    "head-1",
                    "2026-04-15T00:00:00+00:00",
                    "2026-04-16T00:00:00+00:00",
                ),
            )
            self.assertFalse(
                consume_approval_token(conn, skill_id=skill_id, token_id="expired-token", consumed_by="author-1")
            )
            conn.rollback()

    def test_lift_restriction_clears_flag(self) -> None:
        with get_conn() as conn:
            skill_id, _ = self._insert_skill(conn, publish_restricted=True)
            result = lift_restriction(
                conn,
                skill_id=skill_id,
                approver_user_id="head-1",
                approver_note="manual lift",
            )
            row = fetch_one(conn, "SELECT publish_restricted FROM skills WHERE skill_id = %s", (skill_id,))
            self.assertFalse(row["publish_restricted"])
            self.assertFalse(result["publish_restricted"])
            conn.rollback()
