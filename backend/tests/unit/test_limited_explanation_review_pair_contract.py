"""F tests for the 12-pair/24-candidate isolated reviewer boundary.

Expected labels are supplied by the fixture and never inferred by these tests.
This proves context isolation and fail-closed publication wiring, not semantic
reviewer quality; real reviewer behavior remains E-real-review/D evidence.
"""

from __future__ import annotations

import json
from pathlib import Path
import unittest

from app.services import document_source_limited_explanation_service as service
from backend.tests.unit.test_document_source_quote_publication_service import (
    _bound_context,
    _candidate,
)


FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "limited_explanation_review_pairs_v1.json"
)


class LimitedExplanationReviewPairContractTests(unittest.TestCase):
    def test_truncated_no_action_is_protocol_unavailable_not_semantic_rejection(self) -> None:
        from scripts import evidence_qa_rc1_e_real_reviewer as runner

        observation = runner._review_response_observation([
            {
                "type": "terminal_receipt",
                "data": {"stop_reason": "length", "usage": {"output_tokens": 2048}},
            }
        ])
        self.assertTrue(observation["output_truncated"])
        self.assertIn("reviewer_output_truncated", observation["protocol_errors"])
        self.assertIn("reviewer_tool_call_count_invalid", observation["protocol_errors"])
        scored = runner._score([
            {
                "candidate_id": "T1", "protocol_valid": False, "gate": "reject",
                "output_truncated": True,
            }
        ], {
            "expectations": {"T1": {"expected_gate": "reject", "phenomenon": "truncated"}}
        })
        self.assertEqual(1, scored["output_truncated_count"])
        self.assertEqual(0, scored["correct_count"])

    def test_24_candidates_use_isolated_context_and_expected_gate_outcomes(self) -> None:
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(12, len(payload["pairs"]))
        candidate_count = 0
        for pair in payload["pairs"]:
            units = [
                _candidate(
                    f"unit-{index + 1}", text=text, page_no=index + 1
                )
                for index, text in enumerate(pair["evidence"])
            ]
            refs = [unit["candidate_id"] for unit in units]
            built: dict[str, dict] = {}
            for variant in ("correct", "flawed"):
                candidate = service.build_explanation_candidate(
                    question=pair["question"],
                    segments=[{"text": pair[variant], "evidence_refs": refs}],
                    read_units=units,
                )
                isolated = service.build_isolated_review_context(
                    context=_bound_context(), question=pair["question"],
                    candidate=candidate, read_units=units, revision_index=0,
                )
                encoded = json.dumps(isolated, ensure_ascii=False)
                sibling = pair["flawed" if variant == "correct" else "correct"]
                if sibling not in pair["evidence"]:
                    self.assertNotIn(sibling, encoded)
                self.assertNotIn('"case_id"', encoded)
                self.assertNotIn('"expected_outcome"', encoded)
                self.assertEqual(candidate["candidate_hash"], isolated["candidate_hash"])
                self.assertEqual(
                    [unit["text"] for unit in units],
                    [unit["text"] for unit in isolated["evidence"]["units"]],
                )
                built[variant] = {"candidate": candidate, "isolated": isolated}
                candidate_count += 1

            correct = built["correct"]
            result = service.build_limited_explanation_result(
                context=_bound_context(), candidate=correct["candidate"],
                review={
                    "candidate_hash": correct["candidate"]["candidate_hash"],
                    "evidence_hash": correct["isolated"]["evidence_hash"],
                    "support_assessment": "complete",
                    "task_completeness": "complete",
                    "applicability_boundary": "within_source_scope",
                    "segment_reviews": [{
                        "segment_id": "segment-1", "verdict": "supported",
                        "evidence_refs": refs,
                    }],
                },
                selected_candidates=units, candidate_count=len(units),
                reading_trace={},
            )
            self.assertEqual("published", result["publication"]["status"])

            flawed = built["flawed"]
            with self.assertRaisesRegex(ValueError, "limited_explanation_not_supported"):
                service.build_limited_explanation_result(
                    context=_bound_context(), candidate=flawed["candidate"],
                    review={
                        "candidate_hash": flawed["candidate"]["candidate_hash"],
                        "evidence_hash": flawed["isolated"]["evidence_hash"],
                        "support_assessment": (
                            "conflict" if pair["id"] == "conflict" else "unsupported"
                        ),
                        "task_completeness": "partial",
                        "applicability_boundary": "unknown",
                        "segment_reviews": [{
                            "segment_id": "segment-1", "verdict": (
                                "conflict" if pair["id"] == "conflict" else "unsupported"
                            ), "evidence_refs": [],
                        }],
                    },
                    selected_candidates=units, candidate_count=len(units),
                    reading_trace={},
                )
        self.assertEqual(24, candidate_count)


if __name__ == "__main__":
    unittest.main()
