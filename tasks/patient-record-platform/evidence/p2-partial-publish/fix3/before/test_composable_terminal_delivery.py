"""Offline Host state/binding checks; these do not claim native end-to-end delivery."""
import copy
import unittest
from unittest.mock import patch

from backend.tests.unit.test_chat_review_recovery import bind_dispatch
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services.agent_composable_delivery_service import source_coverage
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_limited_explanation_service import bind_review_decisions


class TerminalDeliveryHostTests(unittest.TestCase):
    def setUp(self):
        from backend.tests.unit.test_composable_delivery_boundary import DeliveryStateTransitions
        self.helpers = DeliveryStateTransitions()

    def fixture(self):
        f = self.helpers.fixture()
        state = f.prior[0]["_host_state"]
        state["source_availability"] = [{"doc_id": f.first["doc_id"],
            "projected_unit_count": 9, "excluded_unit_count": 2}]
        f.prior[0]["_host_state_hash"] = canonical_sha256(state)
        return f

    def test_bounded_statement_is_frozen_before_review_with_substantive_partial_answer(self):
        f = self.fixture()
        bounded = source_coverage(f.prior[-1]["_host_state"])["bounded_read_result_text"]
        segments = [{"text": f.first["text"], "evidence_refs": ["unit:first"]},
                    {"text": bounded, "evidence_refs": ["unit:first"]}]
        candidate = f.step({"action": "explain", "explanation_segments": segments})
        frozen = copy.deepcopy(candidate["candidate"])
        bind_dispatch(f, candidate["reviewer_context"])
        result = f.step({"action": "review", "answer_support": "partial",
            "applicability_boundary": "within_source_scope", "segment_verdicts": ["supported"] * 2,
            "segment_support_bases": ["source_text", "bounded_read_result"]})
        self.assertEqual(result["status"], "candidate_rejected_revision_available")
        revised = f.step({"action":"revise", "base_candidate_hash":frozen["candidate_hash"], "explanation_segments":[{**segments[0], "text":"资料记载："+segments[0]["text"]},segments[1]]})
        self.assertIn("reviewer_context", revised, revised)
        bind_dispatch(f, revised["reviewer_context"])
        result = f.step({"action": "review", "answer_support": "partial",
            "applicability_boundary": "within_source_scope", "segment_verdicts": ["supported"] * 2,
            "segment_support_bases": ["source_text", "bounded_read_result"]})
        pub = result["publication_result"]["publication"]
        self.assertEqual("published", pub["status"])
        self.assertIn(bounded, pub["body_markdown"])
        self.assertIn(f.first["text"], pub["body_markdown"])
        self.assertEqual(frozen, candidate["candidate"])

    def test_bounded_only_and_mixed_prose_cannot_publish_even_with_supported_label(self):
        for kind in ("bounded_only", "mixed"):
            f = self.fixture()
            text = source_coverage(f.prior[-1]["_host_state"])["bounded_read_result_text"]
            if kind == "mixed":
                text = f.first["text"] + " 整份文档没有说明具体用法。"
            candidate = f.step({"action": "explain", "explanation_segments": [
                {"text": text, "evidence_refs": ["unit:first"]}]})
            bind_dispatch(f, candidate["reviewer_context"])
            result = f.step({"action": "review", "answer_support": "partial",
                "applicability_boundary": "within_source_scope", "segment_verdicts": ["supported"],
                "segment_support_bases": ["bounded_read_result"]})
            self.assertNotIn("publication_result", result, kind)
            self.assertIn("revise", result["allowed_actions"])

    def test_source_text_misclassification_remains_a_semantic_boundary(self):
        # Deliberately incorrect reviewer opinion: no regex/second reviewer is
        # smuggled into the Host. This documents the residual, not a safe answer.
        f = self.fixture()
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "整份文档没有此项内容。", "evidence_refs": ["unit:first"]}]})
        context = candidate["reviewer_context"]
        bound = bind_review_decisions(context, {"answer_support": "partial",
            "applicability_boundary": "within_source_scope", "segment_verdicts": ["supported"],
            "segment_support_bases": ["source_text"]},
            dispatched_review_context_hash=context["review_context_hash"])
        self.assertEqual("supported", bound["segment_reviews"][0]["verdict"])

    def test_candidate_source_coverage_and_dispatch_drift_fail_closed(self):
        f = self.fixture()
        context = self.helpers.explain(f)["reviewer_context"]
        decisions = {"answer_support": "partial", "applicability_boundary": "within_source_scope",
                     "segment_verdicts": ["supported"], "segment_support_bases": ["source_text"]}
        for path in ("candidate", "evidence", "coverage", "dispatch"):
            changed = copy.deepcopy(context)
            if path == "candidate": changed["candidate"]["segments"][0]["text"] += "changed"
            if path == "evidence": changed["evidence_hash"] = "sha256:" + "0" * 64
            if path == "coverage": changed["evidence"]["source_coverage"]["whole_source_coverage_proven"] = True
            with self.assertRaises(ValueError, msg=path):
                bind_review_decisions(changed, decisions, dispatched_review_context_hash=(
                    "sha256:" + "0" * 64 if path == "dispatch" else context["review_context_hash"]))

    def test_same_unissued_ref_gets_one_actionable_feedback_then_closes(self):
        f = self.fixture()
        args = {"action": "explain", "explanation_segments": [
            {"text": "事实。", "evidence_refs": ["unit:never-issued"]}]}
        first = f.step(args)
        self.assertEqual(["unit:first"], first["protocol_error"]["issued_refs"])
        self.assertNotIn("candidate", first)
        second = f.step(args)
        self.assertEqual([], second["allowed_actions"])
        self.assertEqual("agent_controlled_candidate_ref_no_progress",
                         second["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertNotIn("reviewer_context", second)

    def test_navigation_overflow_preserves_complete_units_and_review_capacity(self):
        f = self.fixture()
        units = copy.deepcopy(f.prior[-1]["_host_state"]["read_units"])
        def size(result, projection):
            return 200000 if result.get("read_refs") or result.get("matches") else 50000
        with patch.object(tool, "_next_model_input_bytes", side_effect=size):
            result = f.step({"action": "find", "literal_keyword": "条件", "evidence_gap": "限定条件"},
                extra_patches={"find_bound_units": {"status": "matched", "matches": [],
                    "incomplete": {"continuation_available": True, "find_continuation_available": True}}})
        # The fixture has a browse cursor; the oversized navigation is omitted,
        # not evidence and not an increase to the input/token budgets.
        self.assertTrue(result["_host_state"]["reading_closed_for_input_budget"])
        self.assertEqual(units, result["_host_state"]["read_units"])
        self.assertIn("explain", result["allowed_actions"])
        self.assertFalse({"find", "read", "query"} & set(result["allowed_actions"]))
        self.assertNotIn("read_refs", result)
        self.assertFalse(result["incomplete"]["continuation_available"])
        self.assertFalse(result["incomplete"]["find_continuation_available"])
        self.assertIn("local task is still active", result["reading_guidance"])
        self.assertNotIn("Find/Read may fill", result["completion_loop"]["instruction"])
        self.assertFalse(result["terminal"])
        # The provider guard rejects before execution; Host independently keeps
        # the same restriction if an obsolete action reaches its boundary.
        saved_prior = copy.deepcopy(f.prior)
        with patch.object(tool, "find_bound_units") as find:
            rejected = f.step({"action": "find", "literal_keyword": "条件", "evidence_gap": "限定条件"})
            find.assert_not_called()
            self.assertIn("protocol_error", rejected)
            self.assertFalse({"find", "read", "query"} & set(rejected["allowed_actions"]))
        f.prior = saved_prior
        candidate = self.helpers.explain(f)
        published = self.helpers.review(f, candidate)
        self.assertEqual("published", published["publication_result"]["publication"]["status"])

    def test_a_disjoint_requested_task_does_not_inherit_closed_navigation(self):
        f = self.fixture()
        first, second = "请查第一份资料的条件。", "请查第二份资料的限制。"
        f.invocation["frozen_target_json"]["execution_request"] = first + "\n" + second
        state = f.prior[-1]["_host_state"]
        state.update(request_scope=[0, len(first)], reading_closed_for_input_budget=True)
        f.prior[-1]["_host_state_hash"] = canonical_sha256(state)
        f.prior[-1]["allowed_actions"] = sorted(tool._allowed_actions_for_state("query", state, f.policy))
        self.helpers.review(f, self.helpers.explain(f))
        new = self.helpers.query(f, second, round_number=8, unit=f.second)
        self.assertFalse(new["_host_state"]["reading_closed_for_input_budget"])
        self.assertIn("find", new["allowed_actions"])
        self.assertEqual(second, new["_host_state"]["task_question"])

    def test_delayed_closed_call_reuses_clarification_identity(self):
        f = self.fixture()
        f.prior = []
        f.contract["document_context"]["delivery_requirement"]["needs_clarification"] = True
        f.invocation["frozen_target_json"]["composable_qfo_contract_hash"] = canonical_sha256(f.contract)
        original = f.step({"action": "query"})
        delayed = f.step({"action": "query"})
        self.assertEqual(original["publication_result"], delayed["publication_result"])
        with patch("app.services.chat_content_work_context_service._current_evidence_rows",
                   return_value=({}, [{"result_json": original}])):
            # f.step patches this storage boundary itself; call the real outer
            # adoption with its usual storage substitutes instead.
            with patch.object(tool, "_execute_controlled_excerpt_tool", return_value={
                **original, "terminal": True}), patch.object(tool, "_prior_results", return_value=f.prior):
                result = tool.execute_controlled_excerpt_tool(object(), f.invocation)
        self.assertEqual("already_adopted", result["status"])
        self.assertNotIn("publication_result", result)
        self.assertEqual(original["publication_result"]["publication"]["publication_hash"], result["reused_publication_hash"])
        self.assertEqual("clarification_required", original["publication_result"]["publication"]["status"])

    def test_distinct_closed_tasks_with_identical_text_are_not_deduplicated(self):
        f = self.fixture()
        f.prior = []
        f.contract["document_context"]["delivery_requirement"]["needs_clarification"] = True
        f.invocation["frozen_target_json"]["composable_qfo_contract_hash"] = canonical_sha256(f.contract)
        original = f.step({"action": "query"})
        other = copy.deepcopy(original)
        other["_host_state"].update(request_scope=[100, 110], local_task_start_index=8)
        other["_host_state_hash"] = canonical_sha256(other["_host_state"])
        with patch("app.services.chat_content_work_context_service._current_evidence_rows",
                   return_value=({}, [{"result_json": other}])), patch.object(
                tool, "_execute_controlled_excerpt_tool", return_value={**original, "terminal": True}), patch.object(
                tool, "_prior_results", return_value=f.prior):
            result = tool.execute_controlled_excerpt_tool(object(), f.invocation)
        self.assertIn("publication_result", result)
        self.assertNotEqual("already_adopted", result["status"])

    def test_late_local_failure_reuses_the_existing_reviewed_partial_result(self):
        f = self.fixture()
        original = self.helpers.review(f, self.helpers.explain(f))
        failure = f.step({"action": "stop"})
        with patch("app.services.chat_content_work_context_service._current_evidence_rows",
                   return_value=({}, [{"result_json": original}])), patch.object(
                tool, "_execute_controlled_excerpt_tool", return_value={**failure, "terminal": True}), patch.object(
                tool, "_prior_results", return_value=f.prior):
            result = tool.execute_controlled_excerpt_tool(object(), f.invocation)
        self.assertEqual("already_adopted", result["status"])
        self.assertNotIn("publication_result", result)
        self.assertEqual(original["publication_result"]["publication"]["publication_hash"], result["reused_publication_hash"])


if __name__ == "__main__":
    unittest.main()
