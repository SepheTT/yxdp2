"""A4d: public summary (P1-3) + trace read-side exposure (P2-2) + artifact privacy (P1-1).

- The finalize hook merges a public evidence_convergence_summary INTO the converged
  object so general_result (output_object) and artifact_json (result.json) are
  same-source; it writes NO extra /output file (no convergence_report.json).
- parse_general_run_trace_view returns a 5-tuple; get_general_task surfaces
  evidence_convergence for ECL runs and OMITS the key for non-ECL runs (field
  absent, not None).
"""
from __future__ import annotations

from tests.support.test_env import DEFAULT_TEST_PG_DSN

import json
import os
import sqlite3
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

PG_DSN = os.environ.get("PG_DSN", DEFAULT_TEST_PG_DSN)


def _build_kb(path: str) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE evidence_refs (ref_id TEXT, doc_title TEXT, page_no INTEGER,
           paragraph_id TEXT, section TEXT, quote_text TEXT, source_chunk_id TEXT,
           source_type TEXT, retrieval_score REAL, owner_type TEXT, owner_id TEXT)"""
    )
    conn.execute(
        "INSERT INTO evidence_refs (ref_id, doc_title, quote_text, owner_type, owner_id) VALUES (?,?,?,?,?)",
        ("r-ddi", "相互作用", "与氯吡格雷合用降低其抗血小板疗效。", "ddi_interaction", "o1"),
    )
    conn.commit()
    conn.close()


class _MockSession:
    def __init__(self, result_text: str):
        self._full = result_text
        self.written: dict[str, str] = {}

    def read_text_file(self, path, max_chars=12000, offset=0):
        return (True, self._full) if path == "/output/result.json" else (False, "missing")

    def write_text_file(self, path, content):
        self.written[path] = content
        return (True, "")

    def copy_from_runtime(self, path, host_path):
        Path(host_path).write_text(self._full, encoding="utf-8")
        return True


def _pg_available() -> bool:
    try:
        import psycopg
        with psycopg.connect(PG_DSN, connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


# ── parse_general_run_trace_view (pure) ──────────────────────────────────────
class TestTraceParseTuple(unittest.TestCase):
    def test_ecl_trace_json_yields_evidence_convergence(self):
        from app.services.trace_view_service import parse_general_run_trace_view
        row = {"trace_json": json.dumps({"run_type": "general", "agent_trace": {"x": 1},
                                         "evidence_convergence": {"gate": {"blocked": 2}}})}
        agent, wf, ver, ec, _kg = parse_general_run_trace_view(row)
        self.assertEqual(ec, {"gate": {"blocked": 2}})
        self.assertEqual(agent, {"x": 1})

    def test_non_ecl_trace_json_yields_none(self):
        from app.services.trace_view_service import parse_general_run_trace_view
        row = {"trace_json": json.dumps({"run_type": "general", "agent_trace": {"x": 1}})}
        _, _, _, ec, _kg = parse_general_run_trace_view(row)
        self.assertIsNone(ec)

    def test_legacy_columns_yield_none(self):
        from app.services.trace_view_service import parse_general_run_trace_view
        row = {"trace_json": None, "agent_trace_json": json.dumps({"x": 1})}
        _, _, _, ec, _kg = parse_general_run_trace_view(row)
        self.assertIsNone(ec)


# ── finalize hook: summary same-source + artifact privacy ────────────────────
class TestHookSummaryAndPrivacy(unittest.TestCase):
    def setUp(self):
        from app.core.config import get_settings
        self._mock_mode = patch.dict(os.environ, {"LLM_MOCK_MODE": "true"})
        self._mock_mode.start()
        get_settings.cache_clear()
        self.tmp = tempfile.mkdtemp(prefix="ecl-a4d-")
        refs = Path(self.tmp) / "references"
        refs.mkdir(parents=True, exist_ok=True)
        _build_kb(str(refs / "kb.sqlite"))
        self.cfg = {"enabled": True, "kb_ref": "references/kb.sqlite",
                    "verifier": {"timeout_s": 60, "max_total_timeout_s": 180,
                                 "max_findings": 20, "max_evidence_snippets": 8}}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)
        self._mock_mode.stop()
        from app.core.config import get_settings
        get_settings.cache_clear()

    def _result(self):
        return {
            "schema_version": "ppi_single_agentic_findings_v1",
            "records": [{"record_id": "rx1", "findings": [
                {"finding_id": "f1", "dimension": "ddi", "status": "needs_review",
                 "conclusion": "c", "reasoning": "r",
                 "evidence": [{"source_type": "kb", "doc_title": "相互作用",
                               "quote_text": "与氯吡格雷合用降低其抗血小板疗效。", "ref_id": "r-ddi"}]},
                {"finding_id": "f2", "dimension": "ddi", "status": "needs_review",
                 "conclusion": "c", "reasoning": "r",
                 "evidence": [{"source_type": "table_cell", "quote_text": "x"}]},  # needs_review + no source-backed → G1 blocked
            ]}],
        }

    def test_summary_same_source_and_no_extra_artifact(self):
        from app.services.deep_agent_tool_runtime_service import _finalize_evidence_convergence
        session = _MockSession(json.dumps(self._result(), ensure_ascii=False))
        out = _finalize_evidence_convergence(
            session=session, evidence_convergence=self.cfg,
            bundle_root_path=self.tmp, run_id="run-a4d", emit=lambda *a, **k: None,
        )
        # public summary present in the returned output_object (→ general_result exit)
        summary = out["output_object"]["evidence_convergence_summary"]
        self.assertEqual(summary["blocked_count"], 1)         # f2 blocked by G1
        self.assertEqual(summary["status"], "blocked_present")
        self.assertEqual(summary["verifier_model_purpose"], "evidence_verifier")
        # P1-1: hook writes ONLY result.json — no convergence_report / ecl_ file
        self.assertEqual(set(session.written.keys()), {"/output/result.json"})
        for path in session.written:
            self.assertNotIn("convergence", path.split("/")[-1])
            self.assertNotIn("ecl_", path.split("/")[-1])
        # P1-3: artifact_json exit (result.json file) carries the SAME summary
        written = json.loads(session.written["/output/result.json"])
        self.assertEqual(written["evidence_convergence_summary"], summary)

    def test_write_failure_fails_closed(self):
        # Codex P1: if the result.json overwrite fails, the run must FAIL — otherwise
        # the DB persists the converged object while artifacts keep the old result.json.
        from app.services.deep_agent_tool_runtime_service import _finalize_evidence_convergence
        from app.services.general_agent_runtime_service import EvidenceConvergenceInputError

        class _FailWriteSession(_MockSession):
            def write_text_file(self, path, content):
                return (False, "disk full")

        session = _FailWriteSession(json.dumps(self._result(), ensure_ascii=False))
        with self.assertRaises(EvidenceConvergenceInputError):
            _finalize_evidence_convergence(
                session=session, evidence_convergence=self.cfg,
                bundle_root_path=self.tmp, run_id="run-fail", emit=lambda *a, **k: None,
            )


# ── get_general_task detail exposure (DB) ────────────────────────────────────
@unittest.skipUnless(_pg_available(), "PG not available")
class TestGetGeneralTaskExposure(unittest.TestCase):
    def setUp(self):
        self.run_id = f"ecl-detail-{uuid.uuid4().hex[:12]}"

    def tearDown(self):
        import psycopg
        try:
            with psycopg.connect(PG_DSN) as conn:
                conn.execute("DELETE FROM general_run_events WHERE run_id = %s", (self.run_id,))
                conn.execute("DELETE FROM general_runs WHERE run_id = %s", (self.run_id,))
                conn.execute("DELETE FROM skills WHERE skill_id = %s", (self.run_id,))
                conn.commit()
        except Exception:
            pass

    def _insert(self, trace_json: dict):
        import psycopg
        with psycopg.connect(PG_DSN) as conn:
            # Own synthetic skill: the database carries no seeded sample skills.
            sk = self.run_id
            conn.execute("INSERT INTO skills(skill_id,skill_name,skill_code,skill_category,applicable_review_type,"
                         "owner_user_id,updated_by,visibility_scope,created_at,updated_at) "
                         "VALUES(%s,'合成技能',%s,'prompt','general','u','u','shared','now','now')", (sk, sk))
            conn.execute(
                """INSERT INTO general_runs
                    (run_id, skill_id, user_id, engine_profile, input_text, status,
                     runtime_mode, execution_protocol, run_purpose, created_at,
                     trace_json, trace_version)
                   VALUES (%s,%s,'u','general_flexible','x','success','deep_agent',
                           'tool_runtime_v1','production_review',NOW()::text,%s,'phase1_v2')""",
                (self.run_id, sk, json.dumps(trace_json)),
            )
            conn.commit()

    def test_ecl_run_exposes_evidence_convergence(self):
        from app.services.general_task_service import get_general_task
        from app.core.database import get_conn
        self._insert({"run_type": "general", "evidence_convergence": {"gate": {"blocked": 1}, "verifier": {"checked": 2}}})
        with get_conn() as conn:
            task = get_general_task(conn, self.run_id)
        self.assertIsNotNone(task)
        self.assertEqual(task["evidence_convergence"], {"gate": {"blocked": 1}, "verifier": {"checked": 2}})

    def test_non_ecl_run_omits_field(self):
        from app.services.general_task_service import get_general_task
        from app.core.database import get_conn
        self._insert({"run_type": "general", "agent_trace": {"x": 1}})
        with get_conn() as conn:
            task = get_general_task(conn, self.run_id)
        self.assertIsNotNone(task)
        self.assertNotIn("evidence_convergence", task)   # absent, not None (P2-2)


if __name__ == "__main__":
    unittest.main()
