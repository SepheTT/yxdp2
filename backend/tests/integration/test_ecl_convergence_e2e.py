"""A4.6: ECL acceptance — flag-OFF zero-change seam + real-KB gate paths.

1. flag-OFF: with EVIDENCE_CONVERGENCE_ENABLED=false the runtime seam passes
   evidence_convergence=None into run_tool_runtime_agent even for an ECL-declared
   version → the finalize hook is never invoked (root cause of zero-change). flag-ON
   passes the parsed config (the hook activates).
2. canonical real KB: the gate runs against the REAL distilled KB via the canonical
   bundle root (safe-join), confirming G2/G3/G4 work on real evidence_refs (not just a
   temp sqlite). A verbatim citation is kept; a fabricated quote is G2-blocked.
3. snapshot-dir: the gate also runs against a publish-snapshot-shaped bundle root
   (storage/skill-bundles/<version_id>/references/...), the immutable copy A3.S
   produces, proving safe-join resolves a snapshot bundle_root_path (Codex P2).
"""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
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
class TestCanonicalRealKbGate(unittest.TestCase):
    """Gate against the REAL KB via the CANONICAL bundle root (safe-join).

    (Codex P2: honestly the canonical bundle, NOT a publish snapshot — the
    snapshot bundle_root_path shape is covered by TestSnapshotDirGate below.)
    """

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

    def _gate(self, evidence, *, bundle_root=str(_BUNDLE)):
        from app.services.evidence_convergence_service import run_evidence_gate
        result = {"schema_version": "ppi_single_agentic_findings_v1",
                  "records": [{"record_id": "rx1", "findings": [
                      {"finding_id": "f1", "dimension": "ddi", "status": "needs_review",
                       "conclusion": "c", "reasoning": "r", "evidence": evidence}]}]}
        out = run_evidence_gate(result, self.cfg, bundle_root_path=bundle_root)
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


@unittest.skipUnless(_KB.is_file(), "real distilled KB not present")
class TestSnapshotDirGate(unittest.TestCase):
    """Gate against a PUBLISH-SNAPSHOT-shaped bundle root (Codex P2).

    A3.S copies the bundle into an immutable storage/skill-bundles/<version_id>/ dir
    and points version_meta.bundle_root_path there. This mirrors that layout (a real KB
    copied into a versioned snapshot dir) and confirms the gate's safe-join resolves it
    exactly as it does the canonical dir — the publish-snapshot runtime path.
    """

    def setUp(self):
        import shutil
        self.tmp = tempfile.mkdtemp(prefix="ecl-snap-")
        # storage/skill-bundles/<version_id>/references/ppi_distilled_kb.sqlite
        snap = Path(self.tmp) / "skill-bundles" / "ver-abc123" / "references"
        snap.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(_KB), str(snap / "ppi_distilled_kb.sqlite"))
        self.bundle_root = str(snap.parent)
        conn = sqlite3.connect(str(_KB))
        conn.row_factory = sqlite3.Row
        self.row = conn.execute(
            "SELECT ref_id, doc_title, quote_text FROM evidence_refs WHERE owner_type='ddi_interaction' "
            "AND length(quote_text) > 6 LIMIT 1"
        ).fetchone()
        conn.close()
        if not self.row:
            self.skipTest("no usable ddi_interaction ref in real KB")

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_gate_resolves_snapshot_bundle_root(self):
        from app.services.evidence_convergence_service import run_evidence_gate
        cfg = {"enabled": True, "kb_ref": "references/ppi_distilled_kb.sqlite"}
        result = {"schema_version": "ppi_single_agentic_findings_v1",
                  "records": [{"record_id": "rx1", "findings": [
                      {"finding_id": "f1", "dimension": "ddi", "status": "needs_review",
                       "conclusion": "c", "reasoning": "r", "evidence": [
                           {"source_type": "kb", "doc_title": self.row["doc_title"],
                            "quote_text": self.row["quote_text"][:6], "ref_id": self.row["ref_id"]}]}]}]}
        out = run_evidence_gate(result, cfg, bundle_root_path=self.bundle_root)
        self.assertEqual(out["converged"]["records"][0]["findings"][0]["status"], "needs_review")


if __name__ == "__main__":
    unittest.main()
