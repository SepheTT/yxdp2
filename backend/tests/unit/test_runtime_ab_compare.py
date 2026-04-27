from __future__ import annotations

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


if __name__ == "__main__":
    unittest.main()
