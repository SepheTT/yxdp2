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
                    "finding_type": "issue",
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
                    "finding_type": "observation",
                }
            ],
            "evidence_status_breakdown": {"observation_unanchored": 1},
        }

        comparison = compare_runtime_payloads(baseline, candidate)

        self.assertFalse(comparison.is_equivalent)
        self.assertEqual(comparison.missing_findings[0][0], "RX-1")
        self.assertEqual(comparison.extra_findings[0][0], "RX-2")


if __name__ == "__main__":
    unittest.main()
