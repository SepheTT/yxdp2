from __future__ import annotations

from pathlib import Path
import sys
import unittest


REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "scripts"))

from evidence_qa_task_semantics_v1 import score_task_semantics  # noqa: E402


class EvidenceQaTaskSemanticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rubric = {
            "schema_version": "evidence-qa-task-semantics-rubric/v1",
            "required_subquestions": ["location", "hours"],
            "necessary_evidence_combinations": [["u_place_time"]],
            "acceptable_related_units": ["u_identity"],
            "prohibited_units": ["u_rain_umbrella"],
            "cross_document_relation": "separate_by_document",
        }
        self.facts = {
            "protocol_valid": True,
            "publication_integrity": True,
            "required_subquestions_answered": True,
            "necessary_evidence_complete": True,
            "conclusions_supported": True,
            "source_attribution_correct": True,
            "scope_within_evidence": True,
            "cross_document_relation_correct": True,
            "answered_subquestions": ["location", "hours"],
            "used_unit_ids": ["u_place_time", "u_identity"],
            "related_but_optional_unit_ids": ["u_identity"],
            "unsupported_or_irrelevant_unit_ids": [],
            "adjudication_status": "engineering_reviewed",
        }

    def test_related_extra_evidence_does_not_fail_an_otherwise_complete_answer(self) -> None:
        result = score_task_semantics(rubric=self.rubric, facts=self.facts)
        self.assertTrue(result["task_complete"])

    def test_each_gate_can_independently_block_task_completion(self) -> None:
        for field in (
            "protocol_valid",
            "publication_integrity",
            "required_subquestions_answered",
            "necessary_evidence_complete",
            "conclusions_supported",
            "source_attribution_correct",
            "scope_within_evidence",
            "cross_document_relation_correct",
        ):
            with self.subTest(field=field):
                facts = {**self.facts, field: False}
                result = score_task_semantics(rubric=self.rubric, facts=facts)
                self.assertFalse(result["task_complete"])
                self.assertIn(field, result["failed_dimensions"])

    def test_missing_adjudication_is_not_vacuously_true(self) -> None:
        result = score_task_semantics(rubric=self.rubric, facts={})
        self.assertFalse(result["verified"])
        self.assertFalse(result["task_complete"])
        self.assertTrue(result["missing_facts"])


if __name__ == "__main__":
    unittest.main()
