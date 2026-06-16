"""A4a strip-keep: _gate_finding strips invalid source-backed evidence (not full-block),
keeps valid ones, then calls _g1_verdict to decide G1.

Fixtures mirror real PPI-single-agentic result shapes (a5_0001/0002/0006/0022).
All KB content is GENERIC clinical/guideline text — NO real patient data.
"""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path


# ── shared KB builder (same approach as test_ecl_gate.py) ─────────────────────

def _build_kb(path: str) -> None:
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE evidence_refs (
            ref_id TEXT, doc_title TEXT, page_no INTEGER, paragraph_id TEXT,
            section TEXT, quote_text TEXT, source_chunk_id TEXT, source_type TEXT,
            retrieval_score REAL, owner_type TEXT, owner_id TEXT)"""
    )
    rows = [
        # ref_id, doc_title, quote_text, owner_type
        # dose_regimen row — for indication / dose_frequency_route_duration findings
        ("r-dose", "泮托拉唑说明书", "适应症为胃溃疡、十二指肠溃疡，成人剂量40mg/次，每日一次。", "dose_regimen"),
        # ddi row
        ("r-ddi", "相互作用指南", "与氯吡格雷合用会降低其抗血小板疗效，应避免联用。", "ddi_interaction"),
        # administration row
        ("r-admin", "给药约束规范", "静脉滴注时间不少于15分钟，防止心脏不良事件。", "administration_constraint"),
    ]
    for ref_id, title, quote, owner in rows:
        conn.execute(
            "INSERT INTO evidence_refs (ref_id, doc_title, quote_text, owner_type, owner_id) "
            "VALUES (?,?,?,?,?)",
            (ref_id, title, quote, owner, "owner1"),
        )
    conn.commit()
    conn.close()


# ── helpers (same style as test_ecl_gate.py) ──────────────────────────────────

def _ev(ref_id=None, doc_title=None, quote_text=None, **extra):
    d = {"source_type": "kb"}
    if doc_title is not None:
        d["doc_title"] = doc_title
    if quote_text is not None:
        d["quote_text"] = quote_text
    if ref_id is not None:
        d["ref_id"] = ref_id
    d.update(extra)
    return d


def _finding(dimension, status, evidence, finding_id="f1"):
    return {
        "finding_id": finding_id,
        "dimension": dimension,
        "status": status,
        "conclusion": "c",
        "reasoning": "r",
        "evidence": evidence,
    }


def _result(findings):
    return {
        "schema_version": "ppi_single_agentic_findings_v1",
        "records": [{"record_id": "rx1", "findings": findings}],
    }


# ── test class ────────────────────────────────────────────────────────────────

class TestEclGateStripKeep(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ecl-strip-keep-")
        self.bundle_root = self.tmp
        refs_dir = Path(self.tmp) / "references"
        refs_dir.mkdir(parents=True, exist_ok=True)
        self.kb_rel = "references/test_strip_kb.sqlite"
        _build_kb(str(refs_dir / "test_strip_kb.sqlite"))
        self.cfg = {"enabled": True, "kb_ref": self.kb_rel}

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _gate(self, findings):
        from app.services.evidence_convergence_service import run_evidence_gate
        return run_evidence_gate(_result(findings), self.cfg, bundle_root_path=self.bundle_root)

    def _finding_at(self, out, idx=0):
        return out["converged"]["records"][0]["findings"][idx]

    def test_agent_seeded_evidence_convergence_is_discarded(self):
        """Adversarial: evidence_convergence is PLATFORM-OWNED. An agent that forges it must
        neither pollute gate_trace nor crash the gate (it is popped before gating)."""
        good = _ev("r-ddi", "相互作用指南", "与氯吡格雷合用会降低其抗血小板疗效，应避免联用。")
        # (1) forged stripped_evidence + otherwise-VALID evidence → gate strips nothing
        f1 = _finding("ddi", "needs_review", [good], finding_id="poison")
        f1["evidence_convergence"] = {"stripped_evidence": [{"reason": "FAKE_INJECTED"}]}
        out = self._gate([f1])
        self.assertEqual(out["gate_trace"]["evidence_stripped"], 0)          # not polluted
        self.assertEqual(out["gate_trace"]["strip_by_reason"], {})
        self.assertIsNone(self._finding_at(out).get("evidence_convergence"))  # forged field discarded
        # (2) forged malformed entry (no 'reason') must NOT crash (was KeyError before)
        f2 = _finding("ddi", "needs_review", [good], finding_id="crash")
        f2["evidence_convergence"] = {"stripped_evidence": [{}]}
        out2 = self._gate([f2])  # must not raise
        self.assertEqual(out2["gate_trace"]["evidence_stripped"], 0)

    def test_stripped_evidence_index_is_original_not_post_g6(self):
        """A leading unresolved lead must NOT shift a later stripped citation's recorded
        evidence_index — the audit index is the agent's ORIGINAL index."""
        lead = {"channel": "search_kb_lead", "lead_id": "lead:x", "source_type": "kb"}
        bad = _ev("r-ddi", "相互作用指南", "这句话不在知识库里，与原文都不匹配。")  # G2 mismatch → stripped
        f = _finding("ddi", "needs_review", [lead, bad], finding_id="idx")  # bad is ORIGINAL index 1
        out = self._gate([f])
        stripped = (self._finding_at(out).get("evidence_convergence") or {}).get("stripped_evidence", [])
        self.assertEqual(len(stripped), 1)
        self.assertEqual(stripped[0]["evidence_index"], 1)        # original, not 0 (post-G6)
        self.assertEqual(stripped[0]["reason"], "G2_quote_mismatch")

    # ── F3 (a5_0002 shape): single bad citation → block with invalid_citation ──
    def test_f3_single_bad_citation_blocked_with_invalid_citation(self):
        """needs_review/indication + ONE source-backed ev with mismatched quote (G2).
        OLD behavior: finding blocked, gate_reason='G2_quote_mismatch'.
        NEW behavior: strip the bad ev, no surviving source_backed → _g1_verdict →
          ('block', 'invalid_citation') because had_source_backed_attempt=True.
        gate_reason must be 'invalid_citation' (NOT 'G2_quote_mismatch', NOT 'insufficient_info').
        stripped_evidence must record the strip with reason='G2_quote_mismatch'.
        finding['evidence'] must be empty (bad ev stripped).
        """
        ev_bad = _ev(
            "r-dose",
            "泮托拉唑说明书",
            "这句话根本不在知识库里，与任何原文都不匹配。",  # G2 mismatch
        )
        f = _finding("indication", "needs_review", [ev_bad], finding_id="f3")
        out = self._gate([f])
        finding = self._finding_at(out)

        self.assertEqual(finding["status"], "blocked")
        self.assertEqual(finding["gate_reason"], "invalid_citation")

        # stripped_evidence must record the strip
        ec = finding.get("evidence_convergence", {})
        stripped = ec.get("stripped_evidence", [])
        self.assertEqual(len(stripped), 1)
        self.assertEqual(stripped[0]["reason"], "G2_quote_mismatch")
        self.assertIn("ref_id_hash", stripped[0])
        self.assertIn("evidence_index", stripped[0])

        # finding evidence is now empty
        self.assertEqual(finding["evidence"], [])

    # ── F4 (a5_0006 shape): two citations, one bad → keep good, strip bad ──────
    def test_f4_mixed_citations_keep_good_strip_bad(self):
        """needs_review/dose_frequency_route_duration + ev_good (valid) + ev_bad (G2 mismatch).
        OLD behavior: blocked on first failing ev.
        NEW behavior: strip ev_bad, keep ev_good → surviving_source_backed=1 → 'keep'.
        finding status stays needs_review, no gate_reason set.
        finding['evidence'] contains only ev_good.
        stripped_evidence has 1 entry with reason='G2_quote_mismatch'.
        gate_trace.evidence_stripped reflects the strip.
        """
        ev_good = _ev(
            "r-dose",
            "泮托拉唑说明书",
            "适应症为胃溃疡、十二指肠溃疡，成人剂量40mg/次，每日一次。",  # exact match
        )
        ev_bad = _ev(
            "r-dose",
            "泮托拉唑说明书",
            "这句话根本不在知识库里。",  # G2 mismatch
        )
        f = _finding("dose_frequency_route_duration", "needs_review", [ev_good, ev_bad], finding_id="f4")
        out = self._gate([f])
        finding = self._finding_at(out)

        # finding kept (not blocked, not downgraded)
        self.assertEqual(finding["status"], "needs_review")
        self.assertNotIn("gate_reason", finding)

        # only ev_good survived
        self.assertEqual(len(finding["evidence"]), 1)
        self.assertEqual(finding["evidence"][0]["ref_id"], "r-dose")
        self.assertEqual(finding["evidence"][0]["quote_text"], ev_good["quote_text"])

        # stripped_evidence records ev_bad
        ec = finding.get("evidence_convergence", {})
        stripped = ec.get("stripped_evidence", [])
        self.assertEqual(len(stripped), 1)
        self.assertEqual(stripped[0]["reason"], "G2_quote_mismatch")

        # gate_trace carries evidence_stripped count
        gt = out["gate_trace"]
        self.assertGreaterEqual(gt.get("evidence_stripped", 0), 1)

    # ── F1 (a5_0001 shape): reasonable + zero evidence → downgrade ───────────
    def test_f1_reasonable_zero_evidence_downgraded(self):
        """reasonable/ddi + no evidence at all.
        had_source_backed_attempt=False, status='reasonable' → _g1_verdict →
          ('downgrade', 'G1_downgraded_unverified').
        finding.status must be 'insufficient_info', gate_reason='G1_downgraded_unverified'.
        """
        f = _finding("ddi", "reasonable", [], finding_id="f1")
        out = self._gate([f])
        finding = self._finding_at(out)

        self.assertEqual(finding["status"], "insufficient_info")
        self.assertEqual(finding["gate_reason"], "G1_downgraded_unverified")

    # ── F2 (a5_0022 shape): reasonable + zero evidence, different dimension ───
    def test_f2_reasonable_dose_zero_evidence_downgraded(self):
        """reasonable/dose_frequency_route_duration + no evidence.
        Same downgrade path as F1 (dimension does not affect G1).
        """
        f = _finding("dose_frequency_route_duration", "reasonable", [], finding_id="f2")
        out = self._gate([f])
        finding = self._finding_at(out)

        self.assertEqual(finding["status"], "insufficient_info")
        self.assertEqual(finding["gate_reason"], "G1_downgraded_unverified")

    # ── combined: gate_trace has downgraded + evidence_stripped ──────────────
    def test_gate_trace_new_keys_present(self):
        """run_evidence_gate on a mix of F3 + F4 + F1 returns gate_trace with
        downgraded>=1, evidence_stripped>=1 (new keys added in this task).
        """
        ev_bad_f3 = _ev(
            "r-dose", "泮托拉唑说明书", "这句话根本不在知识库里，F3。",
        )
        ev_good_f4 = _ev(
            "r-dose",
            "泮托拉唑说明书",
            "适应症为胃溃疡、十二指肠溃疡，成人剂量40mg/次，每日一次。",
        )
        ev_bad_f4 = _ev("r-dose", "泮托拉唑说明书", "这句话根本不在知识库里，F4。")

        findings = [
            _finding("indication", "needs_review", [ev_bad_f3], finding_id="f3"),
            _finding("dose_frequency_route_duration", "needs_review", [ev_good_f4, ev_bad_f4], finding_id="f4"),
            _finding("ddi", "reasonable", [], finding_id="f1"),
        ]
        out = self._gate(findings)
        gt = out["gate_trace"]

        self.assertIn("downgraded", gt)
        self.assertGreaterEqual(gt["downgraded"], 1)
        self.assertIn("evidence_stripped", gt)
        self.assertGreaterEqual(gt["evidence_stripped"], 1)
        self.assertIn("strip_by_reason", gt)

        # existing keys still present
        self.assertIn("checked", gt)
        self.assertIn("blocked", gt)
        self.assertIn("by_reason", gt)
        self.assertIn("g4_granularity", gt)

    # ── verify ref_id_hash is a hex string (NO verbatim ref_id text) ─────────
    def test_stripped_evidence_ref_id_hash_is_hex(self):
        """stripped_evidence entries carry a ref_id_hash (hex), never the raw ref_id."""
        ev_bad = _ev("r-dose", "泮托拉唑说明书", "这句话根本不在知识库里。")
        f = _finding("indication", "needs_review", [ev_bad], finding_id="f-hash")
        out = self._gate([f])
        finding = self._finding_at(out)
        ec = finding.get("evidence_convergence", {})
        stripped = ec.get("stripped_evidence", [])
        self.assertEqual(len(stripped), 1)
        h = stripped[0]["ref_id_hash"]
        # must be a 12-char hex string
        self.assertIsInstance(h, str)
        self.assertEqual(len(h), 12)
        self.assertTrue(all(c in "0123456789abcdef" for c in h), f"not hex: {h!r}")
        # must NOT contain the raw ref_id text
        self.assertNotIn("r-dose", h)


if __name__ == "__main__":
    unittest.main()
