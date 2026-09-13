"""Constructed verdicts prove publication control, not semantic model accuracy."""
import unittest

from backend.tests.unit import test_composable_candidate_reference_protocol as fixtures
from app.services.document_source_limited_explanation_service import _validated_review
from app.services.document_source_quote_publication_service import validate_controlled_excerpt_result_for_commit


class AnswerSupportBoundaryTests(unittest.TestCase):
    contract_version = "default-agent-composable-answer-support/v20"
    def fixture(self):
        f = fixtures.CandidateReferenceProtocolTests().fixture(self.contract_version)
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "本次未取得问题的依据。已读材料只介绍另一个主题。", "evidence_refs": ["unit:first"]},
        ]})
        self.assertEqual("candidate_frozen_for_review", candidate["status"])
        ctx = candidate["reviewer_context"]
        args = {
            "action": "review", "candidate_hash": ctx["candidate_hash"],
            "evidence_hash": ctx["evidence_hash"], "support_assessment": "complete",
            "task_completeness": "not_answered", "answer_support": "none",
            "applicability_boundary": "within_source_scope",
            "segment_reviews": [{"segment_id": "segment-1", "verdict": "supported", "evidence_refs": ["unit:first"]}],
        }
        return f, candidate, args

    def test_none_discards_status_candidate_and_unrelated_citations(self):
        f, _, args = self.fixture()
        result = f.step(args)
        self.assertEqual("stop", result["phase"])
        publication = result["publication_result"]["publication"]
        self.assertEqual("no_qualified_excerpt", publication["status"])
        self.assertEqual([], publication["excerpts"])
        self.assertEqual([], publication["sources"])
        self.assertNotIn("另一个主题", publication["body_markdown"])
        self.assertEqual("model_stopped", result["publication_result"]["retrieval_meta"]["failure_kind"])
        validate_controlled_excerpt_result_for_commit(result["publication_result"], context=f.base.context)

    def test_complete_enum_cannot_override_none(self):
        f, _, args = self.fixture()
        args["task_completeness"] = "complete"
        result = f.step(args)
        self.assertEqual("review_failed", result["publication_result"]["publication"]["status"])
        self.assertNotEqual("not_found_in_document", result["publication_result"]["answer_status"])
        validate_controlled_excerpt_result_for_commit(result["publication_result"], context=f.base.context)

    def test_missing_or_unknown_field_cannot_publish(self):
        for mode in ("missing", "unknown", "bad"):
            with self.subTest(mode=mode):
                f, _, args = self.fixture()
                if mode == "missing":
                    args.pop("answer_support")
                else:
                    args["answer_support"] = mode
                    args["task_completeness"] = "unknown"
                result = f.step(args)
                self.assertNotEqual("published", (result.get("publication_result") or {}).get("publication", {}).get("status"))

    def test_direct_and_partial_preserve_original_candidate_and_review(self):
        for support, completeness in (("direct", "complete"), ("partial", "partial")):
            f, candidate, args = self.fixture()
            # This test intentionally supplies a verdict, including for a bad
            # candidate: only a real reviewer test can prove semantic rejection.
            args.update(answer_support=support, task_completeness=completeness)
            result = f.step(args)
            pub = result["publication_result"]["publication"]
            self.assertEqual("published", pub["status"])
            self.assertEqual(support, pub["review"]["answer_support"])
            self.assertEqual(candidate["candidate"]["segments"][0]["text"], pub["segments"][0]["text"])
            validate_controlled_excerpt_result_for_commit(result["publication_result"], context=f.base.context)

    def test_new_contract_retains_single_review_attempt(self):
        _, candidate, _ = self.fixture()
        context = candidate["reviewer_context"]
        self.assertEqual(1, context["review_execution"]["max_attempts"])
        self.assertEqual(16384, context["review_execution"]["max_output_tokens"])
        self.assertIn("answer_support", context["review_tool"]["parameters"]["properties"])
        self.assertIn("evidence_model_view", context)
        self.assertIn("partial/partial", context["review_contract"]["publication_requires"])

    def test_legacy_and_non_string_verdicts_cannot_bypass_new_contract(self):
        _, candidate, args = self.fixture()
        frozen = candidate["candidate"]
        legacy = {"candidate_hash": frozen["candidate_hash"], "coverage": "complete", "segment_reviews": args["segment_reviews"]}
        with self.assertRaises(ValueError):
            _validated_review(frozen, legacy, answer_support_boundary=True)
        args.pop("action")
        for invalid in ({}, [], None):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _validated_review(frozen, {**args, "answer_support": invalid}, answer_support_boundary=True)


class JoinedReadingAnswerSupportBoundaryTests(AnswerSupportBoundaryTests):
    contract_version = "default-agent-composable-joined-reading/v21"


if __name__ == "__main__":
    unittest.main()
