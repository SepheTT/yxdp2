"""A4.0: error_stage three-way consistency in the sync + async exception paths.

When a run fails with an EvidenceConvergenceInputError, error_stage
'convergence_input_invalid' must surface in ALL THREE sinks:
  1. general_runs.error_stage  (DB column)
  2. trace_json.error_stage     (built via build_general_run_trace_payload)
  3. the 'failed' event payload  (general_run_events.payload_json)
…for BOTH run_skill_sync (sync) and _run_task (async). A plain DeepAgentError
(no error_stage attr) must still land 'execution' in all three (zero change).

This drives the REAL exception paths with _execute_deep_agent patched to raise —
a source grep would not prove all three sinks were wired (a builder sink was
missed pre-v6). Reuses a real ready deep_agent version for FK; gated on PG.
"""
from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import json
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

PG_DSN = os.environ.get("PG_DSN", DEFAULT_TEST_PG_DSN)


def _pg_available() -> bool:
    try:
        import psycopg
        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


@unittest.skipUnless(_pg_available(), "PG not available")
class TestEclErrorStageThreeWay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.rows import dict_row

        os.environ.setdefault("PG_DSN", PG_DSN)
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            ver = conn.execute(
                """SELECT * FROM skill_versions
                   WHERE runtime_mode = 'deep_agent' AND runtime_status = 'ready'
                   LIMIT 1"""
            ).fetchone()
            if not ver:
                raise unittest.SkipTest("no ready deep_agent version for FK")
            # Borrowed only for the FK: whatever skill other tests left behind, run it as a
            # plain deep_agent version (no record input, no authoring result contract).
            cls.version = dict(ver, input_schema_json=None, output_schema_json=None, authoring_meta_json=None)
            cls.skill_id = ver["skill_id"]

    def setUp(self):
        self.run_id = f"ecl-stage-{uuid.uuid4().hex[:12]}"

    def tearDown(self):
        import psycopg
        try:
            with psycopg.connect(PG_DSN) as conn:
                conn.execute("DELETE FROM general_run_events WHERE run_id = %s", (self.run_id,))
                conn.execute("DELETE FROM general_runs WHERE run_id = %s", (self.run_id,))
                conn.commit()
        except Exception:
            pass

    # ── helpers ──────────────────────────────────────────────────────
    def _insert_run(self, status: str):
        import psycopg
        with psycopg.connect(PG_DSN) as conn:
            conn.execute(
                """INSERT INTO general_runs
                    (run_id, skill_id, user_id, engine_profile, input_text,
                     status, runtime_mode, execution_protocol, run_purpose, created_at)
                   VALUES (%s, %s, 'test-user', 'general_flexible', 'x',
                           %s, 'deep_agent', 'tool_runtime_v1', 'eval', NOW()::text)""",
                (self.run_id, self.skill_id, status),
            )
            conn.commit()

    def _read_sinks(self):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            run = conn.execute(
                "SELECT status, error_stage, trace_json FROM general_runs WHERE run_id = %s",
                (self.run_id,),
            ).fetchone()
            evt = conn.execute(
                """SELECT payload_json FROM general_run_events
                   WHERE run_id = %s AND event_type = 'failed'
                   ORDER BY seq DESC LIMIT 1""",
                (self.run_id,),
            ).fetchone()
        db_stage = run["error_stage"] if run else None
        trace = json.loads(run["trace_json"]) if run and run["trace_json"] else {}
        trace_stage = trace.get("error_stage")
        payload = json.loads(evt["payload_json"]) if evt and evt["payload_json"] else {}
        evt_stage = payload.get("error_stage")
        return run["status"] if run else None, db_stage, trace_stage, evt_stage

    def _raise(self, exc):
        def _boom(*a, **k):
            raise exc
        return _boom

    # ── sync ─────────────────────────────────────────────────────────
    def _drive_sync(self, exc):
        from app.services import general_task_service as gts

        self.run_id = f"ecl-stage-sync-{uuid.uuid4().hex[:12]}"
        # run_skill_sync creates the row itself via run_id_override.
        with patch.object(gts, "_execute_deep_agent", side_effect=self._raise(exc)):
            import psycopg
            from psycopg.rows import dict_row
            conn = psycopg.connect(PG_DSN, row_factory=dict_row)
            try:
                with self.assertRaises(Exception):
                    gts.run_skill_sync(
                        conn,
                        skill_id=self.skill_id,
                        version=dict(self.version),
                        input_text="x",
                        lifecycle_enforcement="allow_non_active",
                        run_purpose="eval",
                        run_id_override=self.run_id,
                    )
            finally:
                conn.close()
        return self._read_sinks()

    # ── async ────────────────────────────────────────────────────────
    def _drive_async(self, exc):
        from app.services import general_task_service as gts

        self.run_id = f"ecl-stage-async-{uuid.uuid4().hex[:12]}"
        self._insert_run("queued")
        with patch.object(gts, "_execute_deep_agent", side_effect=self._raise(exc)):
            gts._run_task(self.run_id, {"input_text": "x"}, dict(self.version))
        return self._read_sinks()

    # ── tests ────────────────────────────────────────────────────────
    def test_sync_ecl_error_stage_three_way(self):
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError
        status, db, trace, evt = self._drive_sync(EvidenceConvergenceInputError("bad ecl"))
        self.assertEqual(status, "failed")
        self.assertEqual(db, "convergence_input_invalid")
        self.assertEqual(trace, "convergence_input_invalid")
        self.assertEqual(evt, "convergence_input_invalid")

    def test_sync_plain_error_stays_execution(self):
        from app.services.general_agent_runtime_service import DeepAgentError
        status, db, trace, evt = self._drive_sync(DeepAgentError("generic"))
        self.assertEqual(status, "failed")
        self.assertEqual(db, "execution")
        self.assertEqual(trace, "execution")
        self.assertEqual(evt, "execution")

    def test_async_ecl_error_stage_three_way(self):
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError
        status, db, trace, evt = self._drive_async(EvidenceConvergenceInputError("bad ecl"))
        self.assertEqual(status, "failed")
        self.assertEqual(db, "convergence_input_invalid")
        self.assertEqual(trace, "convergence_input_invalid")
        self.assertEqual(evt, "convergence_input_invalid")

    def test_async_plain_error_stays_execution(self):
        from app.services.general_agent_runtime_service import DeepAgentError
        status, db, trace, evt = self._drive_async(DeepAgentError("generic"))
        self.assertEqual(status, "failed")
        self.assertEqual(db, "execution")
        self.assertEqual(trace, "execution")
        self.assertEqual(evt, "execution")


if __name__ == "__main__":
    unittest.main()
