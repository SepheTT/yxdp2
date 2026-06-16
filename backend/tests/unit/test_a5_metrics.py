"""A5 Phase 3: metrics aggregation (synthetic per-record traces, NO PHI / NO LLM).

Verifies the counts-only report: blocked/degraded rates, the gate_reason histogram
(single source of truth = finding_reasons, no double-count), verifier counts, caps,
latency percentiles vs the per-call timeout / run budget, and the Phase-4 gates.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "a5"))
import metrics  # noqa: E402


def _rec(*, findings, blocked, degraded, reasons, per_call, run_level, caps=None, gate_checked=0):
    return {
        "input_invalid": False,
        "gate": {"checked": gate_checked, "blocked": blocked, "by_reason": dict(reasons)},
        "verifier": {"checked": len(per_call), "stripped": 0, "downgraded": blocked, "degraded": degraded},
        "caps": caps or {},
        "summary": {"status": "blocked_present" if blocked else "passed",
                    "finding_count": findings, "blocked_count": blocked, "degraded_count": degraded},
        "finding_reasons": dict(reasons),
        "run_level_verifier_elapsed_s": run_level,
        "per_call_latencies": [{"duration_s": d, "status": "ok"} for d in per_call],
    }


class TestPercentile(unittest.TestCase):
    def test_empty_is_zero(self):
        self.assertEqual(metrics.percentile([], 95), 0.0)

    def test_nearest_rank(self):
        xs = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        self.assertEqual(metrics.percentile(xs, 100), 10)
        self.assertEqual(metrics.percentile(xs, 50), 5)
        self.assertEqual(metrics.percentile(xs, 95), 10)
        self.assertEqual(metrics.percentile(xs, 10), 1)


class TestSummarize(unittest.TestCase):
    def test_rates_and_histogram_no_double_count(self):
        recs = [
            _rec(findings=3, blocked=1, degraded=1, reasons={"verifier_unavailable": 1},
                 per_call=[0.5, 0.6], run_level=1.2, gate_checked=3),
            _rec(findings=2, blocked=0, degraded=0, reasons={},
                 per_call=[0.4, 0.7], run_level=1.1, gate_checked=2),
        ]
        r = metrics.summarize(recs, verifier_timeout_s=60, max_total_timeout_s=180)
        self.assertEqual(r["n_records"], 2)
        self.assertEqual(r["n_valid"], 2)
        self.assertEqual(r["findings"]["total"], 5)
        self.assertEqual(r["findings"]["blocked"], 1)
        self.assertEqual(r["findings"]["blocked_rate"], round(1 / 5, 4))
        self.assertEqual(r["findings"]["degraded"], 1)
        # finding_reasons is the only source → verifier_unavailable counted exactly once
        self.assertEqual(r["gate_reason_histogram"], {"verifier_unavailable": 1})
        self.assertEqual(r["verifier"]["unavailable_findings"], 1)

    def test_latency_gates_pass(self):
        recs = [_rec(findings=1, blocked=0, degraded=0, reasons={},
                     per_call=[1.0, 2.0, 3.0], run_level=10.0)]
        r = metrics.summarize(recs, verifier_timeout_s=60, max_total_timeout_s=180)
        self.assertEqual(r["latency"]["per_call_count"], 3)
        self.assertTrue(r["gates"]["per_call_p95_within_timeout"])
        self.assertTrue(r["gates"]["run_level_p95_within_budget"])
        self.assertEqual(r["latency"]["per_call_over_timeout"], 0)

    def test_latency_gate_fails_when_over_budget(self):
        recs = [_rec(findings=1, blocked=1, degraded=1, reasons={"verifier_budget_exceeded": 1},
                     per_call=[90.0], run_level=200.0, caps={"verifier_budget_exceeded": True})]
        r = metrics.summarize(recs, verifier_timeout_s=60, max_total_timeout_s=180)
        self.assertFalse(r["gates"]["per_call_p95_within_timeout"])   # 90 > 60
        self.assertFalse(r["gates"]["run_level_p95_within_budget"])   # 200 > 180
        self.assertEqual(r["latency"]["per_call_over_timeout"], 1)
        self.assertEqual(r["latency"]["run_over_budget"], 1)
        self.assertEqual(r["gates"]["budget_exceeded_rate"], 1.0)
        self.assertEqual(r["caps_histogram"]["verifier_budget_exceeded"], 1)

    def test_input_invalid_excluded_from_findings(self):
        recs = [
            {"input_invalid": True, "input_error": "schema mismatch"},
            _rec(findings=2, blocked=0, degraded=0, reasons={}, per_call=[0.5], run_level=0.6),
        ]
        r = metrics.summarize(recs, verifier_timeout_s=60, max_total_timeout_s=180)
        self.assertEqual(r["n_records"], 2)
        self.assertEqual(r["n_input_invalid"], 1)
        self.assertEqual(r["n_valid"], 1)
        self.assertEqual(r["findings"]["total"], 2)
        self.assertEqual(r["gates"]["input_invalid_rate"], 0.5)

    def test_report_is_counts_only(self):
        # No free-text / quote / conclusion keys should appear anywhere in the report.
        recs = [_rec(findings=1, blocked=0, degraded=0, reasons={}, per_call=[0.5], run_level=0.6)]
        import json
        blob = json.dumps(metrics.summarize(recs, verifier_timeout_s=60, max_total_timeout_s=180))
        for forbidden in ("quote_text", "conclusion", "patient", "drug_name", "diagnosis"):
            self.assertNotIn(forbidden, blob)


    def test_new_summary_fields_aggregated(self):
        """Verifies that downgraded/invalid_citation/evidence_stripped/modified counts
        from per-record summary are summed into findings.modifications in the report."""
        def _rec_with_mods(*, findings, blocked, degraded, downgraded, invalid_citation,
                           evidence_stripped, modified):
            return {
                "input_invalid": False,
                "gate": {"checked": findings, "blocked": blocked, "by_reason": {}},
                "verifier": {"checked": 0, "stripped": 0, "downgraded": 0, "degraded": degraded},
                "caps": {},
                "summary": {
                    "status": "blocked_present" if blocked else ("modified_present" if modified or degraded else "passed"),
                    "finding_count": findings,
                    "blocked_count": blocked,
                    "degraded_count": degraded,
                    "downgraded_to_insufficient_count": downgraded,
                    "invalid_citation_count": invalid_citation,
                    "evidence_stripped_count": evidence_stripped,
                    "gate_modified_count": modified,
                },
                "finding_reasons": {},
                "run_level_verifier_elapsed_s": 0.5,
                "per_call_latencies": [],
            }

        recs = [
            _rec_with_mods(findings=3, blocked=1, degraded=0,
                           downgraded=1, invalid_citation=1, evidence_stripped=0, modified=2),
            _rec_with_mods(findings=2, blocked=0, degraded=1,
                           downgraded=0, invalid_citation=0, evidence_stripped=1, modified=1),
        ]
        r = metrics.summarize(recs, verifier_timeout_s=60, max_total_timeout_s=180)
        mods = r["findings"]["modifications"]
        self.assertEqual(mods["downgraded_to_insufficient"], 1)   # only from rec 1
        self.assertEqual(mods["invalid_citation"], 1)             # only from rec 1
        self.assertEqual(mods["evidence_stripped"], 1)            # only from rec 2
        self.assertEqual(mods["gate_modified"], 3)                     # 2 + 1
        # existing fields still present
        self.assertEqual(r["findings"]["total"], 5)
        self.assertEqual(r["findings"]["blocked"], 1)
        self.assertEqual(r["findings"]["degraded"], 1)


if __name__ == "__main__":
    unittest.main()
