"""Constructed enhanced state: real admission, feedback and publication; no LLM."""
import copy
import unittest
from unittest.mock import patch

from backend.tests.unit import test_composable_delivery_boundary as fixtures
from backend.tests.unit.test_chat_review_recovery import bind_dispatch
from app.services.agent_composable_delivery_service import publication_outcome, source_coverage
from app.services import agent_controlled_excerpt_tool_service as service
from app.services.agent_runtime_contracts import canonical_sha256


class EnhancedActionNotOfferedTests(unittest.TestCase):
    def fixture(self):
        f = fixtures.DeliveryStateTransitions().fixture()
        # Host closed semantic Query after no progress, while delivered units
        # remain available. This is a real state constraint, not mocked admission.
        state = f.prior[-1]["_host_state"]
        state["query_no_progress_count"] = 2
        f.prior[-1]["allowed_actions"] = ["explain", "find", "read", "stop"]
        f.prior[-1]["_host_state_hash"] = canonical_sha256(state)
        return f

    def test_unoffered_query_has_no_retrieval_then_corrected_candidate_is_reviewed(self):
        f = self.fixture()
        before = copy.deepcopy(f.prior[-1]["_host_state"]["read_units"])
        with patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates") as retrieve:
            rejected = f.step({"action": "query", "query_text": "多药说明书"})
        retrieve.assert_not_called()
        self.assertEqual("protocol_error_recoverable", rejected["status"])
        self.assertEqual("agent_controlled_tool_transition_invalid", rejected["protocol_error"]["code"])
        self.assertEqual("query", rejected["protocol_error"]["rejected_action"])
        self.assertFalse(rejected["protocol_error"]["side_effect_committed"])
        self.assertNotIn("query", rejected["allowed_actions"])
        self.assertEqual(rejected["allowed_actions"], rejected["protocol_error"]["current_allowed_actions"])
        self.assertEqual(before, rejected["_host_state"]["read_units"])
        self.assertNotIn("publication_result", rejected)
        bounded = source_coverage(rejected["_host_state"])["bounded_read_result_text"]
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": f.first["text"], "evidence_refs": ["unit:first"]},
            {"text": bounded, "evidence_refs": ["unit:first"]}]})
        self.assertEqual(["review", "stop"], candidate["allowed_actions"])
        self.assertNotIn("publication_result", candidate, "Explain alone cannot publish")
        bind_dispatch(f, candidate["reviewer_context"])
        reviewed = f.step({"action": "review", "answer_support": "partial",
            "applicability_boundary": "within_source_scope", "segment_verdicts": ["supported"] * 2,
            "segment_support_bases": ["source_text", "bounded_read_result"]})
        publication = reviewed["publication_result"]["publication"]
        self.assertEqual("published", publication["status"])
        self.assertEqual("partial", publication["review"]["answer_support"])
        self.assertIn(bounded, publication["body_markdown"])
        self.assertTrue(publication["sources"], "partial facts retain source citations")

    def test_repeated_unoffered_query_closes_honestly_without_retrieval(self):
        f = self.fixture()
        args = {"action": "query", "query_text": "same unavailable question"}
        with patch("app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates") as retrieve:
            f.step(args)
            terminal = f.step(args)
        retrieve.assert_not_called()
        self.assertEqual([], terminal["allowed_actions"])
        self.assertEqual("agent_controlled_repeated_query_no_progress",
                         terminal["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual("insufficient_evidence", publication_outcome(terminal["publication_result"]["publication"]))

    def test_closed_reading_does_not_reopen_after_unoffered_find(self):
        f = self.fixture()
        state = f.prior[-1]["_host_state"]
        state["reading_converged_after_no_progress"] = True
        f.prior[-1]["allowed_actions"] = ["explain", "stop"]
        f.prior[-1]["_host_state_hash"] = canonical_sha256(state)
        with patch.object(service, "find_bound_units") as find:
            result = f.step({"action": "find", "literal_keyword": "地高辛", "evidence_gap": "未解决条件"})
        find.assert_not_called()
        self.assertEqual([], result["allowed_actions"])
        self.assertEqual("agent_controlled_reading_no_progress",
                         result["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual("execution_failed", publication_outcome(result["publication_result"]["publication"]))

    def test_repeated_read_feedback_uses_final_budget_filtered_actions(self):
        f = self.fixture()
        # Three models remain: Read + Explain + Review fits; Find additionally
        # requires Read and no longer fits. Mirrors the original round 15.
        result = service._recoverable_protocol_result(
            object(), invocation={**f.invocation, "host_current_round": 13, "args_json": {"action": "find"}},
            context=f.base.context, prior=f.prior, budget=service._reading_budget(f.prior, f.policy),
            policy=f.policy, failure_kind="agent_controlled_repeated_read_request", model_input_bytes=0,
            failure_details={"request_hash": "first-repeated-keyword"})
        self.assertNotIn("find", result["allowed_actions"])
        self.assertIn("read", result["allowed_actions"])
        instruction = result["protocol_error"]["instruction"]
        self.assertIn("Find is closed", instruction)
        self.assertNotIn("Change the keyword when Find", instruction)
        self.assertIn("Use a still-unread Host-issued read_ref", instruction)

    def test_exhausted_model_budget_cannot_promise_recovery(self):
        f = self.fixture()
        result = service._recoverable_protocol_result(
            object(), invocation={**f.invocation, "host_current_round": 16, "args_json": {"action": "query"}},
            context=f.base.context, prior=f.prior, budget=service._reading_budget(f.prior, f.policy),
            policy=f.policy, failure_kind="agent_controlled_tool_transition_invalid", model_input_bytes=0)
        self.assertEqual([], result["allowed_actions"])
        self.assertEqual("agent_controlled_protocol_retry_budget_exhausted",
                         result["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual("execution_failed", publication_outcome(result["publication_result"]["publication"]))
