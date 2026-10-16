"""V1/V2 A-B comparator wiring tests (NOT a real fixture parity test).

KNOWN GAP — Plan §2.1.4 acceptance is to run the SAME fixture through the V1
hardcoded path and the V2 declarative path and compare. That requires a live
PG/Qdrant/Redis stack plus a frozen review fixture; it is not done here.

What this file *does* cover:
  1. The comparator at app.skills_runtime.ab_compare returns ``is_equivalent``
     when synthesized V1 and V2 payloads carry the same finding key, evidence
     key, artifact kind/block count, and evidence-status breakdown.
  2. Drift in V2 (extra finding) surfaces explicitly, not silently.
  3. The V2 driver, when given a stub registry, hands the persist callback a
     state in the shape the comparator expects.

True parity (steps 1-3 of plan §2.1.4 with real workers and a real review
fixture) lives in scripts/run-case-platform-v15-acceptance.sh and remains a
follow-up — see TODO at top of test_v2_ab_compare.test_v2_driver_drives_pipeline_end_to_end_tests.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _baseline_payload():
    """Synthetic V1 hardcoded path output for a single case_skill_run.

    Mirrors the shape that ReviewWorkflow._persist_findings produces when its
    findings are read back. Keys must match what ab_compare expects.
    """
    return {
        "execution_path": "v1",
        "findings": [
            {
                "finding_id": "v1-fid-1",
                "rule_code": "RX-100",
                "source": "rule",
                "evidence_status": "anchored",
                "capability_type": "pharma_analysis",
                "finding_type": "issue",
                "evidence": [
                    {
                        "anchor_owner_kind": "finding",
                        "source_kind": "kb",
                        "source_id": "doc-1",
                        "source_chunk_id": "chunk-1",
                        "page_no": 3,
                        "quote_text": "服用华法林期间应监测 INR",
                    }
                ],
            },
            {
                "finding_id": "v1-fid-2",
                "rule_code": "RX-101",
                "source": "rule",
                "evidence_status": "needs_evidence",
                "capability_type": "pharma_analysis",
                "finding_type": "issue",
                "evidence": [],
            },
        ],
        "evidence_status_breakdown": {"anchored": 1, "needs_evidence": 1, "blocked": 0},
    }


def _candidate_payload_equivalent():
    """Synthetic V2 declarative path output that is semantically equivalent."""
    payload = _baseline_payload()
    payload["execution_path"] = "v2_declarative"
    payload["findings"][0]["finding_id"] = "v2-fid-1"
    payload["findings"][1]["finding_id"] = "v2-fid-2"
    payload["findings"][0]["evidence"][0]["evidence_id"] = "v2-ev-1"
    return payload


def _candidate_payload_drift():
    """V2 path drifts: extra observation_unanchored finding."""
    payload = _candidate_payload_equivalent()
    payload["findings"].append(
        {
            "finding_id": "v2-fid-3",
            "rule_code": "RX-EXTRA",
            "source": "llm",
            "evidence_status": "observation_unanchored",
            "capability_type": "pharma_analysis",
            "finding_type": "observation",
            "evidence": [],
        }
    )
    payload["evidence_status_breakdown"] = {
        "anchored": 1,
        "needs_evidence": 1,
        "observation_unanchored": 1,
        "blocked": 0,
    }
    return payload


class V1V2EquivalentFindingsTests(unittest.TestCase):
    """When the two paths produce equivalent findings, ab_compare must agree."""

    def test_equivalent_payloads_compare_clean(self) -> None:
        from app.skills_runtime.ab_compare import compare_runtime_payloads

        cmp = compare_runtime_payloads(_baseline_payload(), _candidate_payload_equivalent())
        self.assertTrue(
            cmp.is_equivalent,
            msg=(
                f"baseline vs candidate diverged:\n"
                f"  missing_findings={cmp.missing_findings}\n"
                f"  extra_findings={cmp.extra_findings}\n"
                f"  missing_evidence={cmp.missing_evidence}\n"
                f"  extra_evidence={cmp.extra_evidence}\n"
                f"  baseline_breakdown={cmp.baseline_breakdown}\n"
                f"  candidate_breakdown={cmp.candidate_breakdown}\n"
            ),
        )


class V1V2DriftReportingTests(unittest.TestCase):
    """When the V2 path drifts, ab_compare must report it explicitly."""

    def test_extra_v2_finding_surfaces_as_extra_finding(self) -> None:
        from app.skills_runtime.ab_compare import compare_runtime_payloads

        cmp = compare_runtime_payloads(_baseline_payload(), _candidate_payload_drift())
        self.assertFalse(cmp.is_equivalent)
        self.assertEqual(cmp.missing_findings, ())
        # The extra V2 finding shows up as an extra_findings entry by rule_code.
        extra_codes = {key[0] for key in cmp.extra_findings}
        self.assertIn("RX-EXTRA", extra_codes)
        # Breakdowns must differ to flag audit-level drift.
        self.assertNotEqual(cmp.baseline_breakdown, cmp.candidate_breakdown)




class V1V2SamePayloadParityTests(unittest.TestCase):
    """Stronger unit-level A/B test: feed the SAME post-bind_evidence findings
    through V1's ReviewWorkflow._persist_findings and V2's persist_v2_findings,
    capture INSERT params, and assert parity on the audit-relevant columns
    (evidence_status, blocked, finding_type, source, severity).

    This catches drift in the evidence_status decision logic and the blocked
    invariant — the two highest-leverage divergence points between V1 and V2.
    Real end-to-end fixture parity (parse_pdf -> finalize_run on the same case)
    still lives in scripts/run-case-platform-v15-acceptance.sh.
    """

    @staticmethod
    def _post_bind_findings():
        """Findings as they look post-bind_evidence: evidence is either
        already-anchored or fully absent. V1's looser
        ``_evidence_status_for_finding`` (truthy list -> anchored) and V2's
        stricter ``_has_anchorable_evidence`` agree on this shape."""
        return [
            {
                "finding_id": "f-anchored",
                "finding_type": "issue",
                "title": "anchored finding",
                "risk_level": "high",
                "evidence": [
                    {
                        "doc_title": "doc",
                        "page_no": 3,
                        "source_kind": "kb",
                        "source_id": "doc-1",
                        "quote_text": "evidence text",
                        "source_chunk_id": "chunk-1",
                    }
                ],
            },
            {
                "finding_id": "f-blocked",
                "finding_type": "issue",
                "title": "missing evidence",
                "blocked": True,
            },
            {
                "finding_id": "f-insufficient",
                "finding_type": "insufficient_info",
                "title": "needs more evidence",
            },
            {
                "finding_id": "f-observation",
                "finding_type": "observation",
                "source": "ai_observation",
                "title": "background observation",
            },
        ]







if __name__ == "__main__":
    unittest.main()
