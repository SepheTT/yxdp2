from __future__ import annotations

import json
import unittest

from app.skills_runtime.ab_compare import compare_runtime_payloads


class TestRuntimeAbCompare(unittest.TestCase):
    def test_equivalent_payloads_ignore_ids_and_timestamps(self) -> None:
        baseline = {
            "findings": [
                {
                    "finding_id": "baseline-id",
                    "rule_code": "RX-1",
                    "source": "rule",
                    "evidence_status": "anchored",
                    "capability_type": "pharma_analysis",
                    "finding_type": "issue",
                    "created_at": "2026-01-01",
                    "evidence": [
                        {
                            "evidence_id": "ev-a",
                            "anchor_owner_kind": "finding",
                            "source_kind": "kb",
                            "source_id": "doc-1",
                            "source_chunk_id": "chunk-1",
                            "page_no": 2,
                            "quote_text": "  same   quote ",
                        }
                    ],
                }
            ],
            "evidence_status_breakdown": {"anchored": 1, "blocked": 0},
        }
        candidate = {
            "findings": [
                {
                    "finding_id": "candidate-id",
                    "rule_code": "RX-1",
                    "source": "rule",
                    "evidence_status": "anchored",
                    "capability_type": "pharma_analysis",
                    "finding_type": "issue",
                    "created_at": "2026-01-02",
                    "evidence": [
                        {
                            "evidence_id": "ev-b",
                            "anchor_owner_kind": "finding",
                            "source_kind": "kb",
                            "source_id": "doc-1",
                            "source_chunk_id": "chunk-1",
                            "page_no": 2,
                            "quote_text": "same quote",
                        }
                    ],
                }
            ],
            "audit": {"evidence_status_breakdown": {"anchored": 1, "blocked": 0}},
        }

        comparison = compare_runtime_payloads(baseline, candidate)

        self.assertTrue(comparison.is_equivalent)

    def test_reports_missing_and_extra_findings(self) -> None:
        baseline = {
            "findings": [
                {
                    "rule_code": "RX-1",
                    "source": "rule",
                    "evidence_status": "anchored",
                    "capability_type": "pharma_analysis",
                }
            ],
            "evidence_status_breakdown": {"anchored": 1},
        }
        candidate = {
            "findings": [
                {
                    "rule_code": "RX-2",
                    "source": "llm",
                    "evidence_status": "observation_unanchored",
                    "capability_type": "pharma_analysis",
                }
            ],
            "evidence_status_breakdown": {"observation_unanchored": 1},
        }

        comparison = compare_runtime_payloads(baseline, candidate)

        self.assertFalse(comparison.is_equivalent)
        self.assertEqual(comparison.missing_findings[0][0], "RX-1")
        self.assertEqual(comparison.extra_findings[0][0], "RX-2")

    def test_reports_artifact_kind_and_block_count_drift(self) -> None:
        """Plan §2.1.4 requires artifact comparison; missing kinds and block-count
        drift must surface."""
        baseline = {
            "findings": [],
            "evidence_status_breakdown": {},
            "artifacts": [
                {
                    "artifact_kind": "pharma_education_card",
                    "content": {"sections": [{"id": "a"}, {"id": "b"}]},
                }
            ],
        }
        candidate_block_drift = {
            "findings": [],
            "evidence_status_breakdown": {},
            "artifacts": [
                {
                    "artifact_kind": "pharma_education_card",
                    "content": {"sections": [{"id": "a"}]},
                }
            ],
        }
        cmp = compare_runtime_payloads(baseline, candidate_block_drift)
        self.assertFalse(cmp.is_equivalent)
        # baseline artifact (pharma_education_card, 2 blocks) is missing on candidate
        self.assertIn(("pharma_education_card", 2), cmp.missing_artifacts)
        self.assertIn(("pharma_education_card", 1), cmp.extra_artifacts)

        candidate_kind_drift = {
            "findings": [],
            "evidence_status_breakdown": {},
            "artifacts": [
                {
                    "artifact_kind": "case_summary",
                    "content": {"sections": [{"id": "a"}, {"id": "b"}]},
                }
            ],
        }
        cmp2 = compare_runtime_payloads(baseline, candidate_kind_drift)
        self.assertFalse(cmp2.is_equivalent)
        self.assertIn(("pharma_education_card", 2), cmp2.missing_artifacts)
        self.assertIn(("case_summary", 2), cmp2.extra_artifacts)

    def test_evidence_key_does_not_diff_on_chunk_id_or_quote(self) -> None:
        """Plan §2.1.4 evidence key is anchor_owner_kind+source_kind+source_id+page_no.
        chunk_id / quote text differences must NOT produce diffs."""
        baseline = {
            "findings": [
                {
                    "rule_code": "RX-1",
                    "source": "rule",
                    "evidence_status": "anchored",
                    "capability_type": "pharma_analysis",
                    "evidence": [
                        {
                            "anchor_owner_kind": "finding",
                            "source_kind": "kb",
                            "source_id": "doc-1",
                            "page_no": 3,
                            "source_chunk_id": "chunk-A",
                            "quote_text": "  same   quote ",
                        }
                    ],
                }
            ],
            "evidence_status_breakdown": {"anchored": 1},
        }
        candidate = {
            "findings": [
                {
                    "rule_code": "RX-1",
                    "source": "rule",
                    "evidence_status": "anchored",
                    "capability_type": "pharma_analysis",
                    "evidence": [
                        {
                            "anchor_owner_kind": "finding",
                            "source_kind": "kb",
                            "source_id": "doc-1",
                            "page_no": 3,
                            "source_chunk_id": "chunk-DIFFERENT",
                            "quote_text": "totally different wording",
                        }
                    ],
                }
            ],
            "evidence_status_breakdown": {"anchored": 1},
        }
        cmp = compare_runtime_payloads(baseline, candidate)
        self.assertTrue(cmp.is_equivalent)


class TestRuleKeyFallbackChain(unittest.TestCase):
    """V1 hardcoded path emits ``rule_code`` directly. V2 declarative path
    (rule_engine + persisted payload_json) emits ``rule_id``. Older general
    skill paths used ``checkpoint_id`` / ``_checkpoint_id``. The comparator
    must treat all of them as the same logical "rule identification" slot,
    otherwise V2 chart_qc blocked findings collapse into a single bucket
    keyed on '' and rule-level drift hides behind matching counts.
    """

    def _make_finding(self, **fields: object) -> dict[str, object]:
        base = {
            "source": "llm",
            "evidence_status": "blocked",
            "capability_type": "chart_qc",
        }
        base.update(fields)
        return base

    def test_payload_rule_id_distinguishes_chart_qc_blocked_findings(self) -> None:
        """Persisted V2 chart_qc findings carry the rule key in
        ``payload['rule_id']`` (no top-level rule_code). Two findings with
        different rule_ids must not collapse into the same comparator key."""
        baseline = {
            "findings": [
                self._make_finding(payload={"rule_id": "chart-qc-001"}),
                self._make_finding(payload={"rule_id": "chart-qc-002"}),
            ],
            "evidence_status_breakdown": {"blocked": 2},
        }
        candidate = {
            "findings": [
                self._make_finding(payload={"rule_id": "chart-qc-001"}),
                self._make_finding(payload={"rule_id": "chart-qc-099"}),
            ],
            "evidence_status_breakdown": {"blocked": 2},
        }

        cmp = compare_runtime_payloads(baseline, candidate)

        self.assertFalse(cmp.is_equivalent)
        missing_rules = {key[0] for key in cmp.missing_findings}
        extra_rules = {key[0] for key in cmp.extra_findings}
        self.assertEqual(missing_rules, {"chart-qc-002"})
        self.assertEqual(extra_rules, {"chart-qc-099"})

    def test_top_level_rule_id_used_when_no_payload(self) -> None:
        baseline = {
            "findings": [self._make_finding(rule_id="chart-qc-001")],
            "evidence_status_breakdown": {"blocked": 1},
        }
        candidate = {
            "findings": [self._make_finding(rule_id="chart-qc-002")],
            "evidence_status_breakdown": {"blocked": 1},
        }

        cmp = compare_runtime_payloads(baseline, candidate)

        self.assertFalse(cmp.is_equivalent)
        self.assertEqual(cmp.missing_findings[0][0], "chart-qc-001")
        self.assertEqual(cmp.extra_findings[0][0], "chart-qc-002")

    def test_payload_underscored_checkpoint_id_fallback(self) -> None:
        """Older general-skill payloads used ``_checkpoint_id``; comparator
        must still see it after rule_code/rule_id are exhausted."""
        baseline = {
            "findings": [
                self._make_finding(payload={"_checkpoint_id": "cp-1"}),
                self._make_finding(payload={"_checkpoint_id": "cp-2"}),
            ],
            "evidence_status_breakdown": {"blocked": 2},
        }
        candidate = {
            "findings": [
                self._make_finding(payload={"_checkpoint_id": "cp-1"}),
                self._make_finding(payload={"_checkpoint_id": "cp-9"}),
            ],
            "evidence_status_breakdown": {"blocked": 2},
        }
        cmp = compare_runtime_payloads(baseline, candidate)
        self.assertFalse(cmp.is_equivalent)
        self.assertEqual(
            {k[0] for k in cmp.missing_findings}, {"cp-2"}
        )
        self.assertEqual(
            {k[0] for k in cmp.extra_findings}, {"cp-9"}
        )

    def test_raw_payload_json_string_is_lazy_parsed(self) -> None:
        """Callers handing the comparator raw DB rows (carrying
        ``payload_json`` as a JSON string instead of ``payload`` as a dict)
        must still get rule-level diffs. Otherwise any future caller that
        forgets to pre-parse the column will silently re-introduce the
        bucket-collapse bug the harness fix already addressed."""
        baseline = {
            "findings": [
                {
                    "source": "llm",
                    "evidence_status": "blocked",
                    "capability_type": "chart_qc",
                    "payload_json": json.dumps({"rule_id": "chart-qc-001"}),
                },
                {
                    "source": "llm",
                    "evidence_status": "blocked",
                    "capability_type": "chart_qc",
                    "payload_json": json.dumps({"rule_id": "chart-qc-002"}),
                },
            ],
            "evidence_status_breakdown": {"blocked": 2},
        }
        candidate = {
            "findings": [
                {
                    "source": "llm",
                    "evidence_status": "blocked",
                    "capability_type": "chart_qc",
                    "payload_json": json.dumps({"rule_id": "chart-qc-001"}),
                },
                {
                    "source": "llm",
                    "evidence_status": "blocked",
                    "capability_type": "chart_qc",
                    "payload_json": json.dumps({"rule_id": "chart-qc-099"}),
                },
            ],
            "evidence_status_breakdown": {"blocked": 2},
        }

        cmp = compare_runtime_payloads(baseline, candidate)

        self.assertFalse(cmp.is_equivalent)
        self.assertEqual({k[0] for k in cmp.missing_findings}, {"chart-qc-002"})
        self.assertEqual({k[0] for k in cmp.extra_findings}, {"chart-qc-099"})

    def test_malformed_payload_json_falls_through_to_empty_payload(self) -> None:
        """Bad JSON in payload_json must not crash the comparator. The
        finding key just collapses to '' for that row — same as if no
        rule identifier was present anywhere — and the row top-level is
        still consulted."""
        baseline = {
            "findings": [
                {
                    "rule_code": "RX-1",
                    "source": "rule",
                    "evidence_status": "anchored",
                    "capability_type": "pharma_analysis",
                    "payload_json": "{not valid json",
                }
            ],
            "evidence_status_breakdown": {"anchored": 1},
        }
        candidate = {
            "findings": [
                {
                    "rule_code": "RX-1",
                    "source": "rule",
                    "evidence_status": "anchored",
                    "capability_type": "pharma_analysis",
                    "payload_json": "[not even an object]",
                }
            ],
            "evidence_status_breakdown": {"anchored": 1},
        }
        cmp = compare_runtime_payloads(baseline, candidate)
        # Top-level rule_code still drives the key; malformed JSON ignored.
        self.assertTrue(cmp.is_equivalent)

    def test_rule_code_takes_precedence_over_rule_id(self) -> None:
        """When both fields exist (V1 path that also stamps rule_id for
        downstream consumers), rule_code wins so V1↔V1 diffs stay stable
        even if the V2 mirror later changes how rule_id is generated."""
        baseline = {
            "findings": [
                {
                    "rule_code": "RX-1",
                    "rule_id": "internal-7",
                    "source": "rule",
                    "evidence_status": "anchored",
                    "capability_type": "pharma_analysis",
                }
            ],
            "evidence_status_breakdown": {"anchored": 1},
        }
        candidate = {
            "findings": [
                {
                    "rule_code": "RX-1",
                    "rule_id": "internal-DIFFERENT",
                    "source": "rule",
                    "evidence_status": "anchored",
                    "capability_type": "pharma_analysis",
                }
            ],
            "evidence_status_breakdown": {"anchored": 1},
        }
        cmp = compare_runtime_payloads(baseline, candidate)
        self.assertTrue(cmp.is_equivalent)


if __name__ == "__main__":
    unittest.main()
