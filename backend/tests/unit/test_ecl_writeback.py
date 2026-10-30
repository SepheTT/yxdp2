"""A4b: canonical write-back gated on evidence_convergence_active (sync + async).

When (and only when) the runtime returns evidence_convergence_active is True, the
terminal UPDATE persists output_object_json (the converged result) and folds the
convergence_trace into trace_json.evidence_convergence. A non-ECL run — or a run
whose result merely *has* an output_object but no active flag (P1-5) — uses the
original SQL verbatim: output_object_json stays NULL. The general_result external
exit (_public_general_result) reads output_object_json, so this also proves that
exit returns the converged object.

Drives the REAL write-back paths with _execute_deep_agent patched to RETURN a
crafted result. Reuses a ready deep_agent version for FK; gated on PG.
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

_CONVERGED = {
    "schema_version": "ppi_single_agentic_findings_v1",
    "records": [{"record_id": "rx1", "findings": [
        {"finding_id": "f1", "dimension": "ddi", "status": "blocked",
         "gate_reason": "G1_no_source_backed", "conclusion": "c", "reasoning": "r", "evidence": []}
    ]}],
}
_TRACE = {"checked": 1, "blocked": 1, "by_reason": {"G1_no_source_backed": 1}, "g4_granularity": "coarse_family"}


def _pg_available() -> bool:
    try:
        import psycopg
        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


def _result_dict(*, ecl_active: bool, with_output_object: bool):
    d = {
        "output": "done",
        "trace": {"steps": []},
        "artifacts": [],
        "warnings": [],
        "sandbox_session_id": f"sess-{uuid.uuid4().hex[:8]}",
    }
    if with_output_object:
        d["output_object"] = _CONVERGED
        d["convergence_trace"] = _TRACE
    if ecl_active:
        d["evidence_convergence_active"] = True
    return d


@unittest.skipUnless(_pg_available(), "PG not available")
class TestEclWriteback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            ver = conn.execute(
                "SELECT * FROM skill_versions WHERE runtime_mode='deep_agent' AND runtime_status='ready' LIMIT 1"
            ).fetchone()
            if not ver:
                raise unittest.SkipTest("no ready deep_agent version for FK")
            # Borrowed only for the FK: whatever skill other tests left behind, run it as a
            # plain deep_agent version (no record input, no authoring result contract).
            cls.version = dict(ver, input_schema_json=None, output_schema_json=None, authoring_meta_json=None)
            cls.skill_id = ver["skill_id"]

    def setUp(self):
        self.run_id = f"ecl-wb-{uuid.uuid4().hex[:12]}"

    def tearDown(self):
        import psycopg
        try:
            with psycopg.connect(PG_DSN) as conn:
                conn.execute("DELETE FROM general_run_events WHERE run_id = %s", (self.run_id,))
                conn.execute("DELETE FROM general_runs WHERE run_id = %s", (self.run_id,))
                conn.commit()
        except Exception:
            pass

    def _read(self):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT status, output_object_json, trace_json FROM general_runs WHERE run_id = %s",
                (self.run_id,),
            ).fetchone()
        return row

    def _drive_sync(self, result):
        from app.services import general_task_service as gts
        self.run_id = f"ecl-wb-sync-{uuid.uuid4().hex[:12]}"
        import psycopg
        from psycopg.rows import dict_row
        with patch.object(gts, "_execute_deep_agent", return_value=result):
            conn = psycopg.connect(PG_DSN, row_factory=dict_row)
            try:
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
        return self._read()

    def _drive_async(self, result):
        from app.services import general_task_service as gts
        import psycopg
        self.run_id = f"ecl-wb-async-{uuid.uuid4().hex[:12]}"
        with psycopg.connect(PG_DSN) as conn:
            conn.execute(
                """INSERT INTO general_runs
                    (run_id, skill_id, user_id, engine_profile, input_text,
                     status, runtime_mode, execution_protocol, run_purpose, created_at)
                   VALUES (%s, %s, 'test-user', 'general_flexible', 'x',
                           'queued', 'deep_agent', 'tool_runtime_v1', 'eval', NOW()::text)""",
                (self.run_id, self.skill_id),
            )
            conn.commit()
        with patch.object(gts, "_execute_deep_agent", return_value=result):
            gts._run_task(self.run_id, {"input_text": "x"}, dict(self.version))
        return self._read()

    # ── sync ─────────────────────────────────────────────────────────
    def test_sync_ecl_active_persists_output_object_and_trace(self):
        row = self._drive_sync(_result_dict(ecl_active=True, with_output_object=True))
        self.assertEqual(row["status"], "success")
        self.assertEqual(json.loads(row["output_object_json"]), _CONVERGED)
        self.assertEqual(json.loads(row["trace_json"])["evidence_convergence"], _TRACE)

    def test_sync_non_ecl_leaves_output_object_null(self):
        row = self._drive_sync(_result_dict(ecl_active=False, with_output_object=False))
        self.assertEqual(row["status"], "success")
        self.assertIsNone(row["output_object_json"])
        self.assertNotIn("evidence_convergence", json.loads(row["trace_json"]) if row["trace_json"] else {})

    def test_sync_output_object_without_active_flag_not_written(self):
        # P1-5: judging on the flag, not the shape
        row = self._drive_sync(_result_dict(ecl_active=False, with_output_object=True))
        self.assertEqual(row["status"], "success")
        self.assertIsNone(row["output_object_json"])

    def test_general_result_exit_returns_converged(self):
        from app.external.adapters import _public_general_result
        self._drive_sync(_result_dict(ecl_active=True, with_output_object=True))
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(PG_DSN, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT output, output_object_json FROM general_runs WHERE run_id = %s",
                (self.run_id,),
            ).fetchone()
        public = _public_general_result(dict(row))
        self.assertEqual(public.get("schema_version"), "ppi_single_agentic_findings_v1")

    # ── async ────────────────────────────────────────────────────────
    def test_async_ecl_active_persists_output_object_and_trace(self):
        row = self._drive_async(_result_dict(ecl_active=True, with_output_object=True))
        self.assertEqual(row["status"], "success")
        self.assertEqual(json.loads(row["output_object_json"]), _CONVERGED)
        self.assertEqual(json.loads(row["trace_json"])["evidence_convergence"], _TRACE)

    def test_async_non_ecl_leaves_output_object_null(self):
        row = self._drive_async(_result_dict(ecl_active=False, with_output_object=False))
        self.assertEqual(row["status"], "success")
        self.assertIsNone(row["output_object_json"])


if __name__ == "__main__":
    unittest.main()
