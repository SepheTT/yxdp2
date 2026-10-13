"""Constructed source/decision fixtures; these do not certify model answers."""
import copy
import unittest
from unittest.mock import patch

from backend.tests.unit import test_composable_review_citation_recovery as recovery
from app.services import agent_controlled_excerpt_tool_service as controlled
from app.services import document_source_limited_explanation_service as limited


class UnchangedRevisionPartialTests(unittest.TestCase):
    def rejected(self, *, unbound=True, overall="complete"):
        f, candidate = recovery.ReviewCitationRecoveryTests().fixture()
        args = recovery.ReviewCitationRecoveryTests().review_args(candidate)
        args["support_assessment"] = overall
        if not unbound:
            args["support_assessment"] = "partial"
            args["task_completeness"] = "partial"
            args["segment_reviews"][1].update(verdict="unsupported", evidence_refs=["unit:second"])
        f.step(args)
        revision = {"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                    "explanation_segments": [{"text": s["text"], "evidence_refs": s["evidence_unit_refs"]}
                                             for s in candidate["candidate"]["segments"]]}
        return f, candidate, revision

    def test_unbound_row_is_withheld_and_bound_supported_row_survives_unchanged_retry(self):
        f, candidate, revision = self.rejected()
        first = f.step(revision)
        self.assertNotIn("publication_result", first)
        result = f.step(revision)
        pub = result["publication_result"]["publication"]
        self.assertEqual("published", pub["status"])
        self.assertEqual("published_with_notice", pub["publication_outcome"])
        self.assertEqual(candidate["candidate"]["candidate_hash"], pub["review"]["candidate_hash"])
        self.assertEqual(["segment-1"], [s["segment_id"] for s in pub["segments"]])
        self.assertIn("第一项的事实。", pub["body_markdown"])
        self.assertNotIn("比较两项的事实。", pub["body_markdown"])
        self.assertIn("segment-2", pub["body_markdown"])
        self.assertIn("未能核实、未发布", pub["body_markdown"])
        self.assertNotIn("reviewer_context", result)
        limited.validate_limited_explanation_publication(pub, context=f.base.context)

    def test_semantically_rejected_row_is_also_never_published_as_unverified_assertion(self):
        f, _, revision = self.rejected(unbound=False)
        f.step(revision)
        pub = f.step(revision)["publication_result"]["publication"]
        self.assertEqual("published", pub["status"])
        self.assertNotIn("比较两项的事实。", pub["body_markdown"])
        self.assertEqual(["supported", "unsupported"], [r["verdict"] for r in pub["review"]["segment_reviews"]])
        limited.validate_limited_explanation_publication(pub, context=f.base.context)

    def test_overall_veto_cannot_be_salvaged_from_one_supported_row(self):
        for overall in ("unsupported", "conflict", "unknown"):
            with self.subTest(overall=overall):
                f, _, revision = self.rejected(overall=overall)
                f.step(revision)
                self.assertNotEqual("published", f.step(revision)["publication_result"]["publication"]["status"])

    def test_source_drift_at_closeout_prevents_partial_publication(self):
        f, _, revision = self.rejected()
        f.step(revision)
        with patch.object(controlled, "_revalidate_scoped_candidates", side_effect=ValueError("source_changed")):
            result = f.step(revision)
        self.assertNotEqual("published", result["publication_result"]["publication"]["status"])

    def test_malformed_later_row_cannot_preserve_an_earlier_supported_row(self):
        f, candidate = recovery.ReviewCitationRecoveryTests().fixture()
        args = recovery.ReviewCitationRecoveryTests().review_args(candidate)
        args["segment_reviews"][1]["evidence_refs"] = ["unit:not-read"]
        result = f.step(args)
        self.assertNotEqual("published", result["publication_result"]["publication"]["status"])

    def test_partial_without_any_supported_row_stays_closed(self):
        f, candidate = recovery.ReviewCitationRecoveryTests().fixture()
        args = recovery.ReviewCitationRecoveryTests().review_args(candidate)
        args["segment_reviews"][0]["evidence_refs"] = ["unit:second"]
        f.step(args)
        revision = {"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                    "explanation_segments": [{"text": s["text"], "evidence_refs": s["evidence_unit_refs"]}
                                             for s in candidate["candidate"]["segments"]]}
        f.step(revision)
        self.assertNotEqual("published", f.step(revision)["publication_result"]["publication"]["status"])


class NamedComparisonFindTests(unittest.TestCase):
    def test_comparison_reading_leaves_room_for_existing_revision_and_review(self):
        f, _ = recovery.ReviewCitationRecoveryTests().fixture()
        original = copy.deepcopy(f.prior[0]["_host_state"])
        original.update(local_start_parent_round=0, parent_model_round=int(f.policy["max_model_rounds"])-4,
                        tool_action_count=1, reading_budget={"action_count": 1, "consumed_bytes": 10})
        comparison = {**original, "comparison_find_progress": {"a": {"attempts": 2}, "b": {"attempts": 2}},
                      "comparison_find_no_progress_count": 2}
        self.assertIn("read", controlled._allowed_actions_for_state("find", original, f.policy))
        actions = controlled._allowed_actions_for_state("find", comparison, f.policy)
        self.assertNotIn("read", actions)
        self.assertNotIn("query", actions)
        self.assertIn("explain", actions)
        comparison["parent_model_round"] -= 1
        self.assertIn("read", controlled._allowed_actions_for_state("find", comparison, f.policy))

    def test_new_read_cannot_reopen_find_after_two_navigation_stalls(self):
        for stalls in (1, 2):
            with self.subTest(stalls=stalls):
                f, _ = recovery.ReviewCitationRecoveryTests().fixture()
                f.prior = f.prior[:1]
                state = f.prior[-1]["_host_state"]
                state["read_units"] = [f.first]
                state.update(comparison_find_progress={"doc-1": {"attempts": stalls}},
                             comparison_find_no_progress_count=stalls)
                state["browse_cursors"] = [{"cursor_ref": "cursor:new"}]
                result = f.step({"action": "read", "read_ref": "cursor:new", "evidence_gap": "尚未读取的正文"},
                    extra_patches={"browse_bound_units": {"status": "opened", "complete_units": [f.second], "has_more": False}})
                self.assertEqual("opened", result["status"])
                self.assertEqual(0 if stalls == 1 else 2, result["_host_state"]["comparison_find_no_progress_count"])
                self.assertEqual(stalls == 1, "find" in result["allowed_actions"])
                self.assertIn("explain", result["allowed_actions"])

    def test_every_named_document_is_searched_with_shared_original_limits(self):
        contexts = [{"source_document_id": "a", "document_title": "甲"},
                    {"source_document_id": "b", "document_title": "乙"}]
        budget = controlled.ReadingBudget(max_total_bytes=48_000, max_actions=12)
        def find(*a, **kw):
            kw["budget"].begin()
            if kw["context"]["source_document_id"] == "b":
                return {"status": "no_match", "matches": [], "total_unit_matches": 0}
            kw["budget"].consume(50, per_call_remaining=50)
            return {"status": "matched", "matches": [{"open_ref": "open:a"}], "total_unit_matches": 1}
        with patch.object(controlled, "find_bound_units", autospec=True, side_effect=find) as calls:
            result = controlled._find_comparison_units(object(), contexts=contexts,
                authorization_context=object(), keyword="专题", budget=budget,
                session_binding_id="fixture", supported_source_types={"paragraph"}, ranking_query="q", exclude_chunk_ids=[])
        self.assertEqual(["a", "b"], [c.kwargs["context"]["source_document_id"] for c in calls.call_args_list])
        self.assertEqual(1, budget.action_count)
        self.assertEqual(50, budget.consumed_bytes)
        self.assertLessEqual(sum(c.kwargs["max_units"] for c in calls.call_args_list), controlled.MAX_FIND_UNITS)
        self.assertEqual(["matched", "no_match"], [r["status"] for r in result["comparison_documents"]])
        self.assertTrue(all(r["absence_inference_allowed"] is False for r in result["comparison_documents"]))
        self.assertFalse(result.get("complete_units"))

    def test_navigation_only_find_stalls_after_two_without_new_reading(self):
        state = {"read_units": [{"candidate_id": "unit:a", "doc_id": "a"}],
                 "comparison_find_progress": {"a": {"attempts": 1}, "b": {"attempts": 1}},
                 "comparison_find_no_progress_count": 2}
        f, _ = recovery.ReviewCitationRecoveryTests().fixture()
        actions = controlled._allowed_actions_for_state("find", {**f.prior[0]["_host_state"], **state}, f.policy)
        self.assertNotIn("find", actions)
        self.assertIn("read", actions)
        self.assertIn("explain", actions)

    def test_state_keeps_per_document_progress_across_actions(self):
        f, _ = recovery.ReviewCitationRecoveryTests().fixture()
        f.prior[-1]["_host_state"].update(comparison_find_progress={"a": {"attempts": 1}},
                                          comparison_find_no_progress_count=1)
        state = controlled._base_continuable_state(f.prior, phase="read", budget=controlled.ReadingBudget(), model_input_bytes=1)
        self.assertEqual({"a": {"attempts": 1}}, state["comparison_find_progress"])
        self.assertEqual(1, state["comparison_find_no_progress_count"])

    def test_only_multiple_explicit_resolved_documents_enable_the_guard(self):
        for ids, clarification in (([], False), (["a"], False), (["a", "b"], True)):
            self.assertEqual([], controlled._comparison_document_contexts({"delivery_requirement": {
                "target_document_ids": ids, "needs_clarification": clarification}}, []))
        contexts = [{"source_document_id": "a"}, {"source_document_id": "b"}, {"source_document_id": "c"}]
        self.assertEqual(contexts[:2], controlled._comparison_document_contexts({"delivery_requirement": {
            "target_document_ids": ["a", "b"], "needs_clarification": False}}, contexts))


if __name__ == "__main__":
    unittest.main()
