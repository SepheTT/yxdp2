"""Unit tests for build_ecl_summary — pure, no LLM/KB/DB.

Shape: {"records":[{"findings":[...]}]}
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services.evidence_convergence_service import build_ecl_summary


def _converged(*findings: dict) -> dict:
    """Wrap a list of finding dicts into the shape expected by _iter_findings."""
    return {"records": [{"findings": list(findings)}]}


class TestBuildEclSummary(unittest.TestCase):
    # ── 1. all-clean ──────────────────────────────────────────────────────────
    def test_all_clean_is_passed(self):
        converged = _converged({"finding_id": "f1", "status": "needs_review"})
        s = build_ecl_summary(converged, {})
        self.assertEqual(s["status"], "passed")
        self.assertEqual(s["finding_count"], 1)
        self.assertEqual(s["blocked_count"], 0)
        self.assertEqual(s["downgraded_to_insufficient_count"], 0)
        self.assertEqual(s["invalid_citation_count"], 0)
        self.assertEqual(s["evidence_stripped_count"], 0)
        self.assertEqual(s["gate_modified_count"], 0)
        self.assertEqual(s["degraded_count"], 0)

    # ── 2. downgraded to insufficient_info ───────────────────────────────────
    def test_downgraded_is_modified_present(self):
        converged = _converged({
            "finding_id": "f1",
            "status": "insufficient_info",
            "gate_reason": "G1_downgraded_unverified",
        })
        s = build_ecl_summary(converged, {})
        self.assertEqual(s["status"], "modified_present")
        self.assertEqual(s["downgraded_to_insufficient_count"], 1)
        self.assertEqual(s["gate_modified_count"], 1)
        self.assertEqual(s["blocked_count"], 0)
        self.assertEqual(s["evidence_stripped_count"], 0)
        self.assertEqual(s["invalid_citation_count"], 0)
        self.assertEqual(s["finding_count"], 1)

    # ── 3. evidence stripped (no gate_reason) ────────────────────────────────
    def test_evidence_stripped_is_modified_present(self):
        converged = _converged({
            "finding_id": "f1",
            "status": "needs_review",
            "evidence_convergence": {
                "stripped_evidence": [{"reason": "G2_quote_mismatch"}]
            },
        })
        s = build_ecl_summary(converged, {})
        self.assertEqual(s["status"], "modified_present")
        self.assertEqual(s["evidence_stripped_count"], 1)
        self.assertEqual(s["gate_modified_count"], 1)
        self.assertEqual(s["blocked_count"], 0)
        self.assertEqual(s["downgraded_to_insufficient_count"], 0)
        self.assertEqual(s["finding_count"], 1)

    # ── 4. blocked with invalid_citation ─────────────────────────────────────
    def test_blocked_invalid_citation_is_blocked_present(self):
        converged = _converged({
            "finding_id": "f1",
            "status": "blocked",
            "gate_reason": "invalid_citation",
        })
        s = build_ecl_summary(converged, {})
        self.assertEqual(s["status"], "blocked_present")
        self.assertEqual(s["blocked_count"], 1)
        self.assertEqual(s["invalid_citation_count"], 1)
        self.assertEqual(s["gate_modified_count"], 1)
        self.assertEqual(s["downgraded_to_insufficient_count"], 0)
        self.assertEqual(s["evidence_stripped_count"], 0)
        self.assertEqual(s["finding_count"], 1)

    # ── 5. clean findings but verifier degraded ───────────────────────────────
    def test_verifier_degraded_triggers_modified_present(self):
        converged = _converged({"finding_id": "f1", "status": "needs_review"})
        s = build_ecl_summary(converged, {"degraded": 1, "model_purpose": "evidence_verifier"})
        self.assertEqual(s["status"], "modified_present")
        self.assertEqual(s["degraded_count"], 1)
        self.assertEqual(s["blocked_count"], 0)
        self.assertEqual(s["gate_modified_count"], 0)   # no gate mark on the finding itself
        self.assertEqual(s["finding_count"], 1)

    # ── verifier_model_purpose is forwarded ──────────────────────────────────
    def test_verifier_model_purpose_forwarded(self):
        s = build_ecl_summary(_converged(), {"model_purpose": "custom_verifier"})
        self.assertEqual(s["verifier_model_purpose"], "custom_verifier")

    def test_verifier_model_purpose_default(self):
        s = build_ecl_summary(_converged(), {})
        self.assertEqual(s["verifier_model_purpose"], "evidence_verifier")

    def test_none_verifier_trace_handled(self):
        s = build_ecl_summary(_converged(), None)
        self.assertEqual(s["degraded_count"], 0)
        self.assertEqual(s["verifier_model_purpose"], "evidence_verifier")


if __name__ == "__main__":
    unittest.main()
