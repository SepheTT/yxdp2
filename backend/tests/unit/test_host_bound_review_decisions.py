"""Constructed decisions test identity/control, not semantic model quality."""
import copy
import unittest
from unittest.mock import patch

from backend.tests.unit import test_composable_candidate_reference_protocol as fixtures
from app.services import agent_controlled_excerpt_tool_service as service
from app.services.document_source_limited_explanation_service import (
    bind_review_decisions, project_isolated_review_model_request,
    validate_isolated_review_response,
)
from app.services.agent_controlled_excerpt_contract_service import controlled_contract_limits
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.agent_runtime_async_tool_service import accept_async_tool, AgentAsyncToolError

VERSION = "default-agent-composable-review-decisions/v22"


class HostBoundReviewDecisionTests(unittest.TestCase):
    def fixture(self):
        f = fixtures.CandidateReferenceProtocolTests().fixture(VERSION)
        candidate = f.step({"action": "explain", "explanation_segments": [
            {"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]},
        ]})
        ctx = candidate["reviewer_context"]
        projection = {**f.invocation["host_context"], "schema_version": "agent-terminal-input-budget/v2",
                      "dispatched_review_context_hash": ctx["review_context_hash"]}
        projection["context_hash"] = canonical_sha256({k: v for k, v in projection.items() if k != "context_hash"})
        f.invocation["host_context"] = projection
        args = {"action": "review", "answer_support": "direct",
                "applicability_boundary": "within_source_scope", "segment_verdicts": ["supported"]}
        return f, candidate, args

    def test_decisions_publish_exact_frozen_object_with_host_owned_hashes(self):
        f, candidate, args = self.fixture()
        before = copy.deepcopy(candidate)
        result = f.step(args)
        publication = result["publication_result"]["publication"]
        self.assertEqual("published", publication["status"], result)
        self.assertEqual(before, candidate)
        self.assertEqual(candidate["candidate"]["candidate_hash"], publication["review"]["candidate_hash"])
        self.assertEqual(candidate["reviewer_context"]["evidence_hash"], publication["review"]["evidence_hash"])
        self.assertEqual("complete", publication["review"]["task_completeness"])

    def test_wire_has_no_echo_fields_but_host_retains_authority(self):
        _, candidate, _ = self.fixture()
        ctx = candidate["reviewer_context"]
        wire = project_isolated_review_model_request(ctx)
        for field in ("candidate_hash", "evidence_hash", "task_completeness", "support_assessment", "segment_reviews"):
            self.assertNotIn(field, wire["tools"][0]["function"]["parameters"]["properties"])
        self.assertIn("candidate_hash", ctx)
        self.assertIn("evidence_hash", ctx)
        self.assertEqual(16384, wire["max_tokens"])
        self.assertEqual(1, ctx["review_execution"]["max_attempts"])
        self.assertEqual(controlled_contract_limits(VERSION), controlled_contract_limits("default-agent-composable-joined-reading/v21"))

    def test_model_echo_fields_are_rejected_not_repaired_even_when_correct(self):
        for field in ("candidate_hash", "evidence_hash", "task_completeness", "review_context_hash", "segment_reviews", "support_assessment"):
            with self.subTest(field=field):
                f, candidate, args = self.fixture()
                args[field] = candidate["reviewer_context"].get(field, "complete")
                result = f.step(args)
                self.assertNotEqual("published", result["publication_result"]["publication"]["status"])
                self.assertEqual("limited_explanation_review_decisions_invalid", result["publication_result"]["retrieval_meta"]["failure_kind"])

    def test_missing_stale_or_tampered_dispatch_fails_closed(self):
        for defect in ("missing", "stale", "tampered"):
            with self.subTest(defect=defect):
                f, _, args = self.fixture()
                p = f.invocation["host_context"]
                if defect == "missing":
                    p.pop("dispatched_review_context_hash")
                    p["schema_version"] = "agent-terminal-input-budget/v1"
                else:
                    p["dispatched_review_context_hash"] = "sha256:" + "f" * 64
                if defect != "tampered":
                    p["context_hash"] = canonical_sha256({k: v for k, v in p.items() if k != "context_hash"})
                result = f.step(args)
                self.assertNotEqual("published", result["publication_result"]["publication"]["status"])

    def test_persisted_trusted_dispatch_survives_worker_reload(self):
        f, _, args = self.fixture()
        projection = f.invocation.pop("host_context")
        # The authenticated async acceptance service persists this separate
        # envelope beside raw args; callers cannot submit the reserved field.
        result = f.step({**args, "_host_terminal_input_budget": projection})
        self.assertEqual("published", result["publication_result"]["publication"]["status"])

    def test_model_cannot_forge_persisted_host_namespace_at_acceptance(self):
        with patch("app.services.agent_runtime_async_tool_service.validate_contract"), self.assertRaisesRegex(AgentAsyncToolError, "reserved_host_argument"):
            accept_async_tool(object(), body={"args": {"_host_terminal_input_budget": {}}}, grant_token="test", allow_async=True)

    def test_latest_dispatch_is_checked_in_same_run_and_attempt(self):
        f, _, _ = self.fixture()
        p = f.invocation["host_context"]
        for correct in (True, False):
            with patch.object(service, "fetch_one", return_value={"response_json": {
                "payload_hash": p["current_model_payload_hash"] if correct else "stale",
                "input_bytes": p["current_model_input_bytes"],
            }}) as fetch:
                if correct:
                    self.assertEqual(p, service._terminal_input_projection(None, f.invocation, f.policy))
                else:
                    with self.assertRaisesRegex(service.AgentControlledExcerptToolError, "projection_stale"):
                        service._terminal_input_projection(None, f.invocation, f.policy)
                self.assertEqual((f.invocation["run_id"], f.invocation["attempt_id"]), fetch.call_args.args[2])

    def test_bound_decisions_cannot_introduce_refs_and_still_reject_source_drift(self):
        f, candidate, args = self.fixture()
        context = candidate["reviewer_context"]
        decisions = {k: v for k, v in args.items() if k != "action"}
        decisions["evidence_refs"] = ["unit:other-run"]
        with self.assertRaises(ValueError):
            bind_review_decisions(context, decisions, dispatched_review_context_hash=context["review_context_hash"])
        f, _, args = self.fixture()
        with patch.object(service, "_revalidate_scoped_candidates", side_effect=ValueError("source_hash_invalid")):
            result = f.step(args)
        self.assertNotEqual("published", result["publication_result"]["publication"]["status"])

    def test_flat_decisions_bind_exact_order_and_never_add_support(self):
        _, candidate, args = self.fixture()
        ctx = candidate["reviewer_context"]
        for verdict in ("supported", "unsupported", "conflict", "unknown"):
            decisions = {k: v for k, v in args.items() if k != "action"}
            decisions["segment_verdicts"] = [verdict]
            bound = bind_review_decisions(ctx, decisions, dispatched_review_context_hash=ctx["review_context_hash"])
            self.assertEqual(["unit:first"] if verdict == "supported" else [], bound["segment_reviews"][0]["evidence_refs"])
            self.assertEqual("segment-1", bound["segment_reviews"][0]["segment_id"])
            validate_isolated_review_response(ctx, bound)
        for bad in ([], ["supported", "supported"], [{"verdict": "supported"}], [None], ["partial"], "supported"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                bind_review_decisions(ctx, {"segment_verdicts": bad, "answer_support": "direct", "applicability_boundary": "within_source_scope"},
                                     dispatched_review_context_hash=ctx["review_context_hash"])


if __name__ == "__main__":
    unittest.main()
