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
        self.assertNotIn("binding_capacity", diagnostic)

    def test_over_capacity_review_requires_fact_split_and_fresh_review(self):
        f = fixtures.CandidateReferenceProtocolTests().fixture(
            "default-agent-composable-evidence-model-view/v19"
        )
        units = [f.first]
        for number in range(2, 6):
            unit = copy.deepcopy(f.second)
            unit.update(candidate_id=f"unit:{number}", source_unit_id=f"unit-{number}",
                        chunk_id=f"chunk-{number}", child_id=f"chunk-{number}")
            unit["source_identity"]["source_unit_id"] = f"unit-{number}"
            unit["child_identity"]["child_id"] = f"chunk-{number}"
            units.append(unit)
        f.prior[0]["_host_state"]["read_units"] = units
        refs = [unit["candidate_id"] for unit in units]
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "五项分别有各自来源的事实。", "evidence_refs": refs[:4]},
        ]})
        frozen = copy.deepcopy(candidate)
        args = self.review_args(candidate)
        args["segment_reviews"] = [
            {"segment_id": "segment-1", "verdict": "supported", "evidence_refs": refs},
        ]
        rejected = f.step(args)
        self.assertEqual(frozen, candidate)
        self.assertEqual(units, rejected["_host_state"]["read_units"])
        self.assertEqual(candidate["candidate"], rejected["rejected_candidate"])
        self.assertIsNone(rejected["revision_guidance"]["review"])
        self.assertNotIn("publication_result", rejected)
        capacity = rejected["revision_guidance"]["review_protocol_error"]["binding_capacity"]
        self.assertEqual(4, capacity["max_refs_per_segment"])
        self.assertEqual(6, capacity["max_segments"])
        self.assertEqual([{"segment_id": "segment-1", "reviewer_selected_ref_count": 5}],
                         capacity["segments"])
        self.assertEqual("reviewer_source_selection_is_diagnostic_not_approval", capacity["authority"])
        revised = f.step({
            "action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
            "explanation_segments": [
                {"text": "前四项事实。", "evidence_refs": refs[:4]},
                {"text": "第五项事实。", "evidence_refs": refs[4:]},
            ],
        })
        self.assertEqual(["review", "stop"], revised["allowed_actions"])
        self.assertNotIn("publication_result", revised)
        self.assertNotEqual(candidate["candidate"]["candidate_hash"], revised["candidate"]["candidate_hash"])
        self.assertEqual("published", f.review(revised, complete=True)["publication_result"]["publication"]["status"])

    def test_candidate_reference_capacity_is_unchanged(self):
        f, _ = self.fixture()
        units = [f.first, f.second]
        for number in range(3, 6):
            unit = copy.deepcopy(f.second)
            unit["candidate_id"] = f"unit:{number}"
            units.append(unit)
        refs = [unit["candidate_id"] for unit in units]
        candidate = limited.build_explanation_candidate(
            question="q", segments=[{"text": "四处引用。", "evidence_refs": refs[:4]}],
            read_units=units, classify_unissued_refs=True,
        )
        self.assertEqual(refs[:4], candidate["cited_unit_refs"])
        with self.assertRaises(ValueError):
            limited.build_explanation_candidate(
                question="q", segments=[{"text": "五处引用。", "evidence_refs": refs}],
                read_units=units, classify_unissued_refs=True,
            )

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

    def semantically_revised(self):
        f, candidate = self.fixture()
        args = self.review_args(candidate)
        args.update(support_assessment="partial", task_completeness="partial")
        args["segment_reviews"][1].update(verdict="unsupported", evidence_refs=["unit:second"])
        rejected = f.step(args)
        self.assertEqual("candidate_rejected_revision_available", rejected["status"])
        self.assertIsNone(rejected["_host_state"]["rejected_review_diagnostic"])
        revision = self.revise_args(candidate)
        revision["explanation_segments"][1]["evidence_refs"] = ["unit:second"]
        return f, f.step(revision)

    def test_first_binding_defect_after_semantic_revision_gets_fresh_full_review(self):
        f, revised = self.semantically_revised()
        before = copy.deepcopy(revised)
        rejected = f.step(self.review_args(revised))
        self.assertEqual(before, revised)
        self.assertEqual("candidate_rejected_revision_available", rejected["status"])
        self.assertIn("revise", rejected["allowed_actions"])
        self.assertNotIn("publication_result", rejected)
        self.assertIsNone(rejected["revision_guidance"]["review"])
        self.assertEqual(1, rejected["_host_state"]["revision_index"])
        self.assertTrue(rejected["_host_state"]["citation_binding_revision_pending"])
        self.assertEqual(before["_host_state"]["read_units"], rejected["_host_state"]["read_units"])
        corrected = f.step(self.revise_args(revised))
        self.assertEqual(2, corrected["reviewer_context"]["revision_index"])
        self.assertNotIn("citation_binding_revision_pending", corrected["_host_state"])
        self.assertEqual(["review", "stop"], corrected["allowed_actions"])
        self.assertNotIn("publication_result", corrected)
        self.assertEqual("published", f.review(corrected, complete=True)["publication_result"]["publication"]["status"])

    def test_binding_correction_after_semantic_revision_still_stops_on_repeat(self):
        f, revised = self.semantically_revised()
        f.step(self.review_args(revised))
        args = self.revise_args(revised)
        args["explanation_segments"][1].update(text="仍缺引用的另一项事实。", evidence_refs=["unit:second"])
        corrected = f.step(args)
        self.assert_closed(f.step(self.review_args(corrected)))

    def test_late_binding_correction_keeps_total_model_budget(self):
        f, revised = self.semantically_revised()
        rejected = f.step(self.review_args(revised), round_number=15)
        self.assert_closed(rejected)
        self.assertEqual("agent_controlled_completion_chain_budget_exhausted",
                         rejected["publication_result"]["retrieval_meta"]["failure_kind"])

    def test_late_binding_correction_preserves_pending_state_on_wrong_candidate(self):
        f, revised = self.semantically_revised()
        rejected = f.step(self.review_args(revised))
        args = self.revise_args(revised)
        args["base_candidate_hash"] = "sha256:" + "0" * 64
        wrong = f.step(args)
        self.assertEqual("protocol_error_recoverable", wrong["status"])
        self.assertEqual(rejected["revision_guidance"], wrong["revision_guidance"])
        self.assertTrue(wrong["_host_state"]["citation_binding_revision_pending"])
        self.assertIn("revise", wrong["allowed_actions"])
        self.assertNotIn("reviewer_context", wrong)

    def test_second_semantic_rejection_does_not_get_binding_correction(self):
        f, revised = self.semantically_revised()
        args = self.review_args(revised)
        args.update(support_assessment="partial", task_completeness="partial")
        args["segment_reviews"][1].update(verdict="unsupported", evidence_refs=["unit:second"])
        # 2026-09-28 用户决定 B：混合段落改为标注后发布。
        result = f.step(args)
        publication = result["publication_result"]["publication"]
        self.assertEqual("published", publication["status"])
        self.assertEqual("published_with_notice", publication["publication_outcome"])
        self.assertEqual(["supported", "unsupported"],
                         [row["verdict"] for row in publication["review"]["segment_reviews"]])
        self.assertIn("比较两项的事实。\n\n【未经核实：该段缺乏资料支持】",
                      publication["body_markdown"])
        self.assertNotIn("revise", result["allowed_actions"])
        self.assertNotIn("revision_guidance", result)
        self.assertEqual(["query", "explain", "review_rejected", "revise", "review"],
                         [row["phase"] for row in f.prior])
        for overall in ("unsupported", "conflict"):
            with self.subTest(overall=overall):
                f, revised = self.semantically_revised()
                args = self.review_args(revised)
                args.update(support_assessment=overall, task_completeness="partial")
                args["segment_reviews"][1].update(verdict="unsupported", evidence_refs=["unit:second"])
                self.assert_closed(f.step(args))
                self.assertEqual(["query", "explain", "review_rejected", "revise", "review"],
                                 [row["phase"] for row in f.prior])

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
        result = f.step(self.review_args(candidate), round_number=15)
        self.assertNotIn("revise", result["allowed_actions"])
        self.assert_closed(result)  # Host performs the only remaining safe action.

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
