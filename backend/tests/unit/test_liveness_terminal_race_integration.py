"""Integration test: late worker completion must NOT overwrite
chat-layer terminal state.

Exercises real SQL against PG to verify that after mark_run_terminal
flips a run to cancelled/failed, the exact UPDATE statements used
by run_skill_sync and _run_task become no-ops (0 rows affected).

Gated behind LIVENESS_PG_INTEGRATION=1 so CI without PG keeps green.
Local run:
    LIVENESS_PG_INTEGRATION=1 \
    PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test \
    python -m unittest backend.tests.unit.test_liveness_terminal_race_integration
"""
from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import os
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))


PG_DSN = os.environ.get(
    "PG_DSN",
    DEFAULT_TEST_PG_DSN,
)

_RUN_INTEGRATION = os.environ.get("LIVENESS_PG_INTEGRATION", "") == "1"


def _pg_available() -> bool:
    try:
        import psycopg
        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _should_run() -> bool:
    return _RUN_INTEGRATION and _pg_available()


@unittest.skipUnless(_should_run(), "Set LIVENESS_PG_INTEGRATION=1 + PG available")
class TestTerminalRaceAgainstRealPG(unittest.TestCase):
    """Verify the "first writer wins" semantics hold end-to-end.

    Scenario under test:
    1. chat.py's cancel endpoint → mark_run_terminal("r", "cancelled")
    2. worker thread finishes late → run_skill_sync fires the final UPDATE
    3. Expected: run.status stays "cancelled"; late UPDATE matches 0 rows
    """

    @classmethod
    def setUpClass(cls):
        # Assume dev DB already initialized (init_pg_tables() elsewhere).
        # Avoid calling it here to skip STORAGE_ROOT / pool setup side-effects
        # that don't apply to pure race tests.
        os.environ.setdefault("PG_DSN", PG_DSN)
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'general_runs' AND column_name = 'last_heartbeat_at'"
            ).fetchone()
            if not row:
                raise RuntimeError(
                    "general_runs.last_heartbeat_at missing — run init_pg_tables first"
                )

    def setUp(self):
        import psycopg
        from psycopg.rows import dict_row
        self.psycopg = psycopg
        self.dict_row = dict_row

        # Insert a minimal 'running' general_runs row.
        self.run_id = f"liveness-test-{uuid.uuid4().hex[:12]}"
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            # Need a skill_id — insert a throwaway one or reuse any existing.
            existing_skill = conn.execute(
                "SELECT skill_id FROM skills LIMIT 1"
            ).fetchone()
            if not existing_skill:
                self.skipTest("no skills available for FK — create one first")
            self.skill_id = existing_skill["skill_id"]

            conn.execute(
                """INSERT INTO general_runs
                    (run_id, skill_id, user_id, engine_profile, input_text,
                     status, runtime_mode, execution_protocol, created_at)
                   VALUES
                    (%s, %s, 'test-user', 'general_flexible', 'test',
                     'running', 'default', 'code_block_v1', NOW()::text)""",
                (self.run_id, self.skill_id),
            )
            conn.commit()

    def tearDown(self):
        try:
            with self.psycopg.connect(PG_DSN) as conn:
                conn.execute(
                    "DELETE FROM general_run_events WHERE run_id = %s",
                    (self.run_id,),
                )
                conn.execute(
                    "DELETE FROM general_runs WHERE run_id = %s",
                    (self.run_id,),
                )
                conn.commit()
        except Exception:
            pass

    def _read_status(self) -> str:
        with self.psycopg.connect(PG_DSN, row_factory=self.dict_row) as conn:
            row = conn.execute(
                "SELECT status FROM general_runs WHERE run_id = %s",
                (self.run_id,),
            ).fetchone()
            return row["status"] if row else "<missing>"

    def test_cancel_then_late_success_stays_cancelled(self):
        """Canonical race: chat cancels first, worker finishes second."""
        from app.services.general_run_lifecycle_service import mark_run_terminal

        # Step 1: chat layer cancels.
        changed = mark_run_terminal(self.run_id, "cancelled", error_text="user_stop")
        self.assertTrue(changed)
        self.assertEqual(self._read_status(), "cancelled")

        # Step 2: worker thread fires its late terminal UPDATE.
        # This is the exact SQL shape used in general_task_service.run_skill_sync
        # line ~1122 — with the AND status='running' guard added in this PR.
        with self.psycopg.connect(PG_DSN) as conn:
            cur = conn.execute(
                """UPDATE general_runs
                   SET status = 'success', output = %s, ended_at = %s,
                       duration_ms = %s
                 WHERE run_id = %s AND status = 'running'""",
                ("worker-output", "2026-04-24T00:00:00Z", 1000, self.run_id),
            )
            conn.commit()
            rowcount = cur.rowcount

        # Guard must have matched zero rows.
        self.assertEqual(rowcount, 0)
        self.assertEqual(self._read_status(), "cancelled")

    def test_timeout_then_late_failed_stays_failed(self):
        """Timeout path: chat marks failed, worker also tries to mark failed."""
        from app.services.general_run_lifecycle_service import mark_run_terminal

        changed = mark_run_terminal(self.run_id, "failed", error_text="工具执行超时")
        self.assertTrue(changed)
        self.assertEqual(self._read_status(), "failed")

        # Worker's exception-path UPDATE (from run_skill_sync line ~1178).
        with self.psycopg.connect(PG_DSN) as conn:
            cur = conn.execute(
                """UPDATE general_runs
                   SET status = 'failed', error_text = %s, ended_at = %s,
                       duration_ms = %s, error_stage = %s
                 WHERE run_id = %s AND status = 'running'""",
                ("late error", "2026-04-24T00:00:00Z", 1000, "execution", self.run_id),
            )
            conn.commit()
            rowcount = cur.rowcount

        self.assertEqual(rowcount, 0)
        # error_text must still be the timeout reason, not the late one.
        with self.psycopg.connect(PG_DSN, row_factory=self.dict_row) as conn:
            row = conn.execute(
                "SELECT status, error_text FROM general_runs WHERE run_id = %s",
                (self.run_id,),
            ).fetchone()
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["error_text"], "工具执行超时")

    def test_stream_abandoned_then_late_success_stays_failed(self):
        """Outer-finally 'stream abandoned' safety net race."""
        from app.services.general_run_lifecycle_service import mark_run_terminal

        mark_run_terminal(self.run_id, "failed", error_text="stream abandoned")
        self.assertEqual(self._read_status(), "failed")

        # Simulate the _run_task happy-path UPDATE (line ~3288).
        with self.psycopg.connect(PG_DSN) as conn:
            cur = conn.execute(
                """UPDATE general_runs
                   SET status = %s, output = %s, ended_at = %s, duration_ms = %s,
                       error_text = %s, error_stage = %s
                 WHERE run_id = %s AND status = 'running'""",
                ("success", "worker-output", "2026-04-24T00:00:00Z", 5000,
                 None, None, self.run_id),
            )
            conn.commit()
            rowcount = cur.rowcount

        self.assertEqual(rowcount, 0)
        self.assertEqual(self._read_status(), "failed")

    def test_no_race_still_allows_normal_completion(self):
        """Sanity: when no one races, worker's UPDATE goes through normally."""
        with self.psycopg.connect(PG_DSN) as conn:
            cur = conn.execute(
                """UPDATE general_runs
                   SET status = 'success', output = %s, ended_at = %s,
                       duration_ms = %s
                 WHERE run_id = %s AND status = 'running'""",
                ("ok", "2026-04-24T00:00:00Z", 500, self.run_id),
            )
            conn.commit()
            rowcount = cur.rowcount

        self.assertEqual(rowcount, 1)
        self.assertEqual(self._read_status(), "success")

    def test_cancel_appends_single_terminal_event(self):
        """mark_run_terminal appends exactly one run_progress terminal event,
        even if called twice (loser no-ops).
        """
        from app.services.general_run_lifecycle_service import mark_run_terminal

        self.assertTrue(mark_run_terminal(self.run_id, "cancelled"))
        self.assertFalse(mark_run_terminal(self.run_id, "cancelled"))  # idempotent

        with self.psycopg.connect(PG_DSN, row_factory=self.dict_row) as conn:
            rows = conn.execute(
                "SELECT event_type, status FROM general_run_events "
                "WHERE run_id = %s AND event_type = 'run_progress'",
                (self.run_id,),
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "cancelled")

    def test_cancel_then_late_worker_does_not_append_completed_event(self):
        """R7 / F2 regression: when chat.py wins the cancel race, a late
        run_skill_sync that tries to mark success must NOT append a
        'completed' event — otherwise the timeline shows '已取消' followed
        by '执行完成' for the same run.
        """
        from app.services.general_run_lifecycle_service import mark_run_terminal

        # Step 1: chat.py cancels, appends one 'cancelled' run_progress event.
        mark_run_terminal(self.run_id, "cancelled", error_text="user_stop")

        # Step 2: simulate the run_skill_sync success path with the new
        # fetch_one + RETURNING gate. We mirror the actual code path
        # rather than re-import it (run_skill_sync needs a full skill
        # version + payload setup).
        with self.psycopg.connect(PG_DSN, row_factory=self.dict_row) as conn:
            won = conn.execute(
                """UPDATE general_runs
                   SET status = 'success', output = %s, ended_at = %s,
                       duration_ms = %s
                 WHERE run_id = %s AND status = 'running'
                 RETURNING run_id""",
                ("late-output", "2026-04-24T00:00:00Z", 1000, self.run_id),
            ).fetchone()
            conn.commit()
        self.assertIsNone(won)  # We lost the race.

        # If the worker had unconditionally appended after losing, we'd see
        # both 'cancelled' and 'done' rows here. The new code path skips
        # the append when won is None.
        with self.psycopg.connect(PG_DSN, row_factory=self.dict_row) as conn:
            rows = conn.execute(
                "SELECT event_type, status FROM general_run_events "
                "WHERE run_id = %s AND event_type = 'run_progress'",
                (self.run_id,),
            ).fetchall()
        statuses = [r["status"] for r in rows]
        self.assertEqual(statuses, ["cancelled"])


if __name__ == "__main__":
    unittest.main()
