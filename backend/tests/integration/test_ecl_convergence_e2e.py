"""A4.6: ECL acceptance — flag-OFF zero-change seam + real-snapshot-path gate.

1. flag-OFF: with EVIDENCE_CONVERGENCE_ENABLED=false the runtime seam passes
   evidence_convergence=None into run_tool_runtime_agent even for an ECL-declared
   version → the finalize hook is never invoked (root cause of zero-change). flag-ON
   passes the parsed config (the hook activates).
2. real-snapshot-path: the gate runs against the REAL distilled KB via a real bundle
   root (safe-join), confirming G2/G3/G4 work on real evidence_refs (not just a temp
   sqlite). A verbatim citation is kept; a fabricated quote is G2-blocked.
"""
from __future__ import annotations

import os
import sqlite3
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

# canonical bundle (real KB lives here; gitignored but present on disk)
_BUNDLE = Path(__file__).resolve().parents[3] / "storage" / "skill-templates" / "ppi-single-agentic-v2"
_KB = _BUNDLE / "references" / "ppi_distilled_kb.sqlite"


class TestFlagOffSeam(unittest.TestCase):
    """flag-OFF zero-change: the seam must pass None (hook never runs)."""

    def _drive(self, *, flag_on: bool):
        from app.services import general_task_service as gts

        version = {
            "runtime_mode": "deep_agent",
            "execution_protocol": "tool_runtime_v1",
            "evidence_convergence_json": '{"enabled": true, "kb_ref": "references/ppi_distilled_kb.sqlite"}',
        }
        with patch.object(gts, "get_settings",
                          return_value=SimpleNamespace(evidence_convergence_enabled=flag_on)), \
                patch.object(gts, "_build_system_prompt", return_value=""), \
                patch.object(gts, "_extract_model_config", return_value={}), \
                patch.object(gts, "_resolve_version_authoring_bundle", return_value=None), \
                patch.object(gts, "_resolve_execution_protocol", return_value="tool_runtime_v1"), \
                patch("app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent",
                      return_value={"ok": True}) as mock_run:
            gts._execute_deep_agent(run_id="r-ecl-e2e", version=version, input_text="hi",
                                    bound_files_snapshot_json=None, conn=None)
        return mock_run.call_args.kwargs.get("evidence_convergence")

    def test_flag_off_passes_none(self):
        self.assertIsNone(self._drive(flag_on=False))

    def test_flag_on_passes_config(self):
        ec = self._drive(flag_on=True)
        self.assertIsInstance(ec, dict)
        self.assertIs(ec.get("enabled"), True)


@unittest.skipUnless(_KB.is_file(), "real distilled KB not present")
class TestRealSnapshotPathGate(unittest.TestCase):
    """Gate against the REAL KB via a real bundle root (safe-join)."""

    @classmethod
    def setUpClass(cls):
        conn = sqlite3.connect(str(_KB))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT ref_id, doc_title, quote_text FROM evidence_refs WHERE owner_type='ddi_interaction' "
            "AND length(quote_text) > 6 LIMIT 1"
        ).fetchone()
        conn.close()
        if not row:
            raise unittest.SkipTest("no usable ddi_interaction ref in real KB")
        cls.ref_id = row["ref_id"]
        cls.doc_title = row["doc_title"]
        cls.quote = row["quote_text"]
        cls.cfg = {"enabled": True, "kb_ref": "references/ppi_distilled_kb.sqlite"}

    def _gate(self, evidence):
        from app.services.evidence_convergence_service import run_evidence_gate
        result = {"schema_version": "ppi_single_agentic_findings_v1",
                  "records": [{"record_id": "rx1", "findings": [
                      {"finding_id": "f1", "dimension": "ddi", "status": "needs_review",
                       "conclusion": "c", "reasoning": "r", "evidence": evidence}]}]}
        out = run_evidence_gate(result, self.cfg, bundle_root_path=str(_BUNDLE))
        return out["converged"]["records"][0]["findings"][0]

    def test_verbatim_citation_against_real_kb_kept(self):
        # cite a real substring of the real quote → G2/G3/G4 all pass
        snippet = self.quote[:6]
        f = self._gate([{"source_type": "kb", "doc_title": self.doc_title,
                         "quote_text": snippet, "ref_id": self.ref_id}])
        self.assertEqual(f["status"], "needs_review")

    def test_fabricated_quote_against_real_kb_blocked(self):
        f = self._gate([{"source_type": "kb", "doc_title": self.doc_title,
                         "quote_text": "这是知识库里根本不存在的伪造原文片段XYZ", "ref_id": self.ref_id}])
        self.assertEqual(f["status"], "blocked")
        self.assertEqual(f["gate_reason"], "G2_quote_mismatch")


if __name__ == "__main__":
    unittest.main()
