"""Frozen-candidate protocol tests with constructed evidence and mocked storage.

These prove bounded native control flow, not model/medical answer quality.
"""
import copy
import unittest
from unittest.mock import patch

from backend.tests.unit import test_composable_candidate_reference_protocol as fixtures
from app.services import document_source_limited_explanation_service as limited


class ReviewCitationRecoveryTests(unittest.TestCase):
    def fixture(self):
        f = fixtures.CandidateReferenceProtocolTests().fixture("default-agent-composable-evidence-model-view/v19")
        f.prior[0]["_host_state"]["read_units"].append(f.second)
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "第一项的事实。", "evidence_refs": ["unit:first"]},
            {"text": "比较两项的事实。", "evidence_refs": ["unit:second"]},
        ]})
        return f, candidate

    def review_args(self, candidate):
        context = candidate["reviewer_context"]
        return {
            "action": "review", "candidate_hash": context["candidate_hash"],
            "evidence_hash": context["evidence_hash"], "support_assessment": "complete",
            "task_completeness": "complete", "applicability_boundary": "within_source_scope",
            "segment_reviews": [
                {"segment_id": "segment-1", "verdict": "supported", "evidence_refs": ["unit:first"]},
                {"segment_id": "segment-2", "verdict": "supported", "evidence_refs": ["unit:second", "unit:first"]},
            ],
        }

    def revise_args(self, candidate):
        return {
            "action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
            "explanation_segments": [
                {"text": s["text"], "evidence_refs": ["unit:first", "unit:second"]}
                for s in candidate["candidate"]["segments"]
            ],
        }

    def assert_closed(self, result):
        self.assertEqual([], result["allowed_actions"])
        self.assertTrue(result["_host_state"]["qfo_closed_for_parent_turn"])
        self.assertNotEqual("published", result["publication_result"]["publication"]["status"])

    def test_mismatch_returns_diagnostic_without_accepting_review_or_mutating_candidate(self):
        f, candidate = self.fixture()
        before = copy.deepcopy(candidate)
        rejected = f.step(self.review_args(candidate))
        self.assertEqual("candidate_rejected_revision_available", rejected["status"])
        self.assertIn("revise", rejected["allowed_actions"])
        for forbidden in ("explain", "select", "review"):
            self.assertNotIn(forbidden, rejected["allowed_actions"])
        self.assertNotIn("publication_result", rejected)
        self.assertEqual(before, candidate)
        self.assertEqual(candidate["candidate"], rejected["rejected_candidate"])
        self.assertEqual(candidate["_host_state"]["read_units"], rejected["_host_state"]["read_units"])
        guidance = rejected["revision_guidance"]
        self.assertIsNone(guidance["review"])
        self.assertTrue(guidance["full_candidate_re_review_required"])
        diagnostic = guidance["review_protocol_error"]
        self.assertEqual("supported_refs_not_bound_to_segment", diagnostic["kind"])
        self.assertEqual([{
            "segment_id": "segment-2", "bound_evidence_refs": ["unit:second"],
            "reviewer_evidence_refs": ["unit:second", "unit:first"],
            "unbound_evidence_refs": ["unit:first"],
        }], diagnostic["segments"])

    def test_full_revision_requires_fresh_review_before_publication(self):
        f, candidate = self.fixture()
        f.step(self.review_args(candidate))
        revised = f.step(self.revise_args(candidate))
        self.assertNotIn("publication_result", revised)
        self.assertEqual(["review", "stop"], revised["allowed_actions"])
        self.assertNotEqual(candidate["candidate"]["candidate_hash"], revised["candidate"]["candidate_hash"])
        self.assertEqual(1, revised["reviewer_context"]["revision_index"])
        self.assertIsNone(revised["_host_state"].get("rejected_review_diagnostic"))
        published = f.review(revised, complete=True)
        self.assertEqual("published", published["publication_result"]["publication"]["status"])

    def test_second_mismatch_closes_instead_of_granting_another_revision(self):
        f, candidate = self.fixture()
        f.step(self.review_args(candidate))
        args = self.revise_args(candidate)
        args["explanation_segments"][1]["evidence_refs"] = ["unit:second"]
        revised = f.step(args)
        self.assert_closed(f.step(self.review_args(revised)))

    def test_source_drift_is_not_recoverable_citation_mismatch(self):
        f, candidate = self.fixture()
        with patch("app.services.agent_controlled_excerpt_tool_service._revalidate_scoped_candidates",
                   side_effect=ValueError("source_hash_invalid")):
            self.assert_closed(f.step(self.review_args(candidate)))

    def test_other_malformed_reviews_remain_closed_even_with_a_mismatch(self):
        for defect in ("unknown_ref", "wrong_candidate", "wrong_evidence", "extra_field", "bad_later_row"):
            with self.subTest(defect=defect):
                f, candidate = self.fixture()
                args = self.review_args(candidate)
                if defect == "unknown_ref":
                    args["segment_reviews"][1]["evidence_refs"].append("unit:not-read")
                elif defect == "wrong_candidate":
                    args["candidate_hash"] = "sha256:" + "0" * 64
                elif defect == "wrong_evidence":
                    args["evidence_hash"] = "sha256:" + "0" * 64
                elif defect == "extra_field":
                    args["segment_reviews"][1]["claim"] = "forged"
                else:
                    args["segment_reviews"][0]["evidence_refs"] = ["unit:second"]
                    args["segment_reviews"][1]["segment_id"] = "segment-forged"
                self.assert_closed(f.step(args))

    def test_stale_candidate_cannot_revise_and_diagnostic_survives_protocol_correction(self):
        f, candidate = self.fixture()
        rejected = f.step(self.review_args(candidate))
        args = self.revise_args(candidate)
        args["base_candidate_hash"] = "sha256:" + "0" * 64
        result = f.step(args)
        self.assertEqual("protocol_error_recoverable", result["status"])
        self.assertNotIn("reviewer_context", result)
        self.assertEqual(rejected["revision_guidance"], result["revision_guidance"])

    def test_diagnostic_survives_navigation_without_becoming_a_semantic_verdict(self):
        f, candidate = self.fixture()
        rejected = f.step(self.review_args(candidate))
        result = f.step({"action": "find", "literal_keyword": "第二项", "evidence_gap": "核对逐段引用"},
                        extra_patches={"find_bound_units": {"status": "not_found", "matches": []}})
        self.assertEqual(rejected["revision_guidance"], result["revision_guidance"])
        self.assertIsNone(result["_host_state"]["rejected_review"])

    def test_exhausted_model_budget_does_not_offer_revision(self):
        f, candidate = self.fixture()
        result = f.step(self.review_args(candidate), round_number=14)
        self.assertNotIn("revise", result["allowed_actions"])
        self.assertNotIn("publication_result", result)  # Stop remains affordable.
        self.assertEqual(["stop"], result["allowed_actions"])

    def test_validator_rejects_mismatch_without_modifying_review(self):
        _, candidate = self.fixture()
        args = self.review_args(candidate)
        args.pop("action")
        before = copy.deepcopy(args)
        with self.assertRaises(limited.ReviewUnboundSegmentRefsError):
            limited.validate_isolated_review_response(candidate["reviewer_context"], args)
        self.assertEqual(before, args)

    def test_malformed_refs_are_not_classified_as_binding_mismatches(self):
        _, candidate = self.fixture()
        for refs in ([{}], [1], [None], ["unit:first", "unit:first"], [], ["unit:not-read"]):
            with self.subTest(refs=refs):
                args = self.review_args(candidate)
                args.pop("action")
                args["segment_reviews"][1]["evidence_refs"] = refs
                with self.assertRaises(ValueError) as caught:
                    limited.validate_isolated_review_response(candidate["reviewer_context"], args)
                self.assertNotIsInstance(caught.exception, limited.ReviewUnboundSegmentRefsError)

    def test_workset_refs_are_still_allowed_as_diagnostics_for_negative_verdicts(self):
        _, candidate = self.fixture()
        args = self.review_args(candidate)
        args.pop("action")
        args["segment_reviews"][1]["verdict"] = "unsupported"
        review = limited.validate_isolated_review_response(candidate["reviewer_context"], args)
        self.assertFalse(limited.review_allows_publication(review))


if __name__ == "__main__":
    unittest.main()
