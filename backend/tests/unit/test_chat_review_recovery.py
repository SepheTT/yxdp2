"""Constructed source/decision tests, not medical quality certification."""
import copy
import hashlib
import json
import unittest
from unittest.mock import patch

from backend.tests.unit import test_composable_candidate_reference_protocol as fixtures
from app.services import agent_controlled_excerpt_tool_service as service
from app.services.agent_controlled_excerpt_contract_service import controlled_contract_limits
from app.services.agent_default_tool_spec_service import COMPOSABLE_QFO_EXECUTOR_SCHEMA
from app.services.agent_runtime_contracts import canonical_sha256, canonical_domain_hash
from app.services.document_source_limited_explanation_service import (
    project_isolated_review_model_request, bind_review_decisions, review_failure_diagnostics,
    validate_isolated_review_response,
)

VERSION = "default-agent-composable-review-recovery/v23"


def bind_dispatch(fixture, context):
    p = {**fixture.invocation["host_context"], "schema_version": "agent-terminal-input-budget/v2",
         "dispatched_review_context_hash": context["review_context_hash"]}
    p.pop("dispatched_revision_candidate_hash", None)
    p["context_hash"] = canonical_sha256({k: v for k, v in p.items() if k != "context_hash"})
    fixture.invocation["host_context"] = p


def bind_revision_dispatch(fixture, candidate):
    p = {**fixture.invocation["host_context"], "schema_version": "agent-terminal-input-budget/v3",
         "dispatched_revision_candidate_hash": candidate["candidate_hash"]}
    p.pop("dispatched_review_context_hash", None)
    p["context_hash"] = canonical_sha256({k: v for k, v in p.items() if k != "context_hash"})
    fixture.invocation["host_context"] = p


class ChatReviewRecoveryTests(unittest.TestCase):
    def fixture(self):
        f = fixtures.CandidateReferenceProtocolTests().fixture(VERSION)
        result = f.step({"action": "explain", "explanation_segments": [
            {"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]},
        ]})
        self.assertIn("reviewer_context", result, result)
        bind_dispatch(f, result["reviewer_context"])
        args = {"action": "review", "answer_support": "direct", "applicability_boundary": "within_source_scope",
                "segment_verdicts": ["unsupported"], "diagnostics": [{
                    "segment_index": 1, "kind": "claim_mismatch", "candidate_quote": "完整事实",
                    "evidence_refs": ["unit:first"], "message": "候选的限定条件与已交付原文不同，请核查该条件。",
                }]}
        return f, result, args

    def test_same_call_diagnosis_reaches_actual_guidance_and_complete_revision_is_reviewed(self):
        f, candidate, args = self.fixture()
        rejected = f.step(args)
        guidance = rejected["revision_guidance"]
        self.assertEqual("document-source-candidate-revision-guidance/v4", guidance["schema_version"])
        issue = guidance["diagnostics"]["issues"][0]
        self.assertEqual("segment-1", issue["segment_id"])
        self.assertEqual("already_delivered", issue["evidence_state"])
        self.assertEqual("reviewer_opinion_not_evidence", issue["authority"])
        self.assertEqual([], guidance["review"]["segment_reviews"][0]["evidence_unit_refs"])
        self.assertEqual({"find", "read", "revise", "stop"}, set(rejected["allowed_actions"]))
        bind_revision_dispatch(f, candidate["candidate"])
        revised = f.step({"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
            "explanation_segments": [{"text": "保留原文限定条件的完整事实。", "evidence_refs": ["unit:first"]}]})
        self.assertEqual(["review", "stop"], revised["allowed_actions"])
        self.assertNotIn("publication_result", revised)
        bind_dispatch(f, revised["reviewer_context"])
        published = f.step({k: v for k, v in {**args, "segment_verdicts": ["supported"]}.items() if k != "diagnostics"})
        publication = published["publication_result"]["publication"]
        self.assertEqual("published", publication["status"])
        self.assertEqual(revised["candidate"]["candidate_hash"], publication["review"]["candidate_hash"])
        self.assertNotEqual(candidate["candidate"]["candidate_hash"], publication["review"]["candidate_hash"])
        self.assertEqual(["query", "explain", "review_rejected", "revise", "review"], [r["phase"] for r in f.prior])

    def test_normal_path_keeps_three_actions_and_execution_limits(self):
        f, candidate, args = self.fixture()
        args.pop("diagnostics")
        args["segment_verdicts"] = ["supported"]
        result = f.step(args)
        self.assertEqual("published", result["publication_result"]["publication"]["status"])
        self.assertEqual(["query", "explain", "review"], [r["phase"] for r in f.prior])
        request = project_isolated_review_model_request(candidate["reviewer_context"])
        self.assertEqual(16384, request["max_tokens"])
        self.assertEqual(1, candidate["reviewer_context"]["review_execution"]["max_attempts"])
        self.assertEqual(controlled_contract_limits(VERSION), controlled_contract_limits("default-agent-composable-review-decisions/v22"))
        self.assertEqual("host-bound-review-decisions/v3", json.loads(request["messages"][1]["content"])["schema_version"])
        self.assertEqual({}, COMPOSABLE_QFO_EXECUTOR_SCHEMA["function"]["parameters"]["properties"]["diagnostics"])
        self.assertIn("For each non-supported segment, include one diagnostics item", request["messages"][0]["content"])
        self.assertNotIn("Do not emit nested objects, refs", request["messages"][0]["content"])
        self.assertNotIn("For none, prefer Stop immediately", request["messages"][0]["content"])

    def test_bad_optional_diagnosis_never_loses_rejection_or_adds_model_call(self):
        for defect in [None, "not-an-array", [{}], [{"segment_index": 1}],
                       {"segment_index": True}, {"segment_index": 9}, {"kind": "supported"},
                       {"candidate_quote": "不存在的引用"},
                       {"evidence_refs": ["unit:other-run"]}, {"evidence_refs": [{"forged": True}]},
                       {"evidence_refs": []}]:
            with self.subTest(defect=defect):
                f, _, args = self.fixture()
                args["diagnostics"] = ([{**args["diagnostics"][0], **defect}] if isinstance(defect, dict) else defect)
                rejected = f.step(args)
                self.assertEqual("candidate_rejected_revision_available", rejected["status"])
                self.assertEqual([], rejected["revision_guidance"]["diagnostics"]["issues"])
                self.assertEqual(3, len(f.prior))

    def test_supported_segment_diagnosis_is_discarded_not_an_extra_rejection(self):
        f, _, args = self.fixture()
        args["segment_verdicts"] = ["supported"]
        self.assertEqual("published", f.step(args)["publication_result"]["publication"]["status"])

    def test_none_is_repairable_and_stop_after_rejection_is_not_evidence_absence(self):
        f, _, args = self.fixture()
        args["answer_support"] = "none"
        rejected = f.step(args)
        self.assertEqual("candidate_rejected_revision_available", rejected["status"])
        ended = f.step({"action": "stop"})
        self.assertEqual("review_failed", ended["publication_result"]["publication"]["status"])
        self.assertTrue(ended["qfo_closed_for_parent_turn"])
        self.assertEqual([], f.step({"action": "query"})["allowed_actions"])

    def test_unknown_conflict_and_unread_gaps_keep_main_verdict_and_scope(self):
        for verdict, kind in [("unknown", "missing_evidence"), ("conflict", "source_conflict"), ("unknown", "undetermined")]:
            f, _, args = self.fixture()
            args["segment_verdicts"] = [verdict]
            args["diagnostics"][0]["kind"] = kind
            if kind != "source_conflict":
                args["diagnostics"][0]["evidence_refs"] = []
            rejected = f.step(args)
            self.assertEqual(verdict, rejected["revision_guidance"]["review"]["segment_reviews"][0]["verdict"])
            self.assertEqual(kind, rejected["revision_guidance"]["diagnostics"]["issues"][0]["kind"])
            found = f.step({"action": "find", "literal_keyword": "下一步", "evidence_gap": "核查具体缺口"}, extra_patches={
                "find_bound_units": {"status": "not_found", "matches": []},
            })
            self.assertEqual(rejected["revision_guidance"]["diagnostics"], found["revision_guidance"]["diagnostics"])

    def test_invalid_main_review_is_incomplete_not_a_semantic_rejection(self):
        for changes in [{"segment_verdicts": []}, {"applicability_boundary": "fake"}, {"answer_support": "fake"},
                        {"candidate_hash": "model-supplied"}]:
            f, _, args = self.fixture()
            result = f.step({**args, **changes})
            self.assertEqual("review_incomplete", result["publication_result"]["publication"]["status"])
            self.assertTrue(result["qfo_closed_for_parent_turn"])
            self.assertNotIn("revision_guidance", result)
            self.assertNotIn("完整事实", result["publication_result"]["publication"]["body_markdown"])

    def test_dispatch_mismatch_and_review_stop_cannot_publish(self):
        f, _, args = self.fixture()
        f.invocation["host_context"]["dispatched_review_context_hash"] = "sha256:" + "f" * 64
        result = f.step(args)
        self.assertEqual("review_incomplete", result["publication_result"]["publication"]["status"])
        f, _, _ = self.fixture()
        self.assertEqual("review_incomplete", f.step({"action": "stop"})["publication_result"]["publication"]["status"])

    def test_incomplete_review_blocks_finalizer_before_success_receipt(self):
        from app.services import agent_default_finalizer_service as finalizer
        f, _, _ = self.fixture()
        incomplete = f.step({"action": "stop"})
        host = {"attempt_id": "attempt-1", "state": "active", "run_state": "active",
                "session_state": "active", "runtime_profile": "default_agent_v1",
                "frozen_target_json": f.invocation["frozen_target_json"]}
        body = {"schema_version": "agent-runtime.v1", "request_id": "finalize-incomplete", "request_hash": "",
                "attempt_id": "attempt-1", "candidate_text": "不可发布的候选",
                "candidate_text_hash": hashlib.sha256("不可发布的候选".encode()).hexdigest(),
                "tool_receipt_refs": ["tool-1"], "model_receipt_refs": ["audit-1"]}
        body["request_hash"] = canonical_domain_hash("assistant_finalization_request_hash", body)
        row = {"receipt_id": "tool-1", "tool_name": "document_source_quote", "result_json": incomplete}
        with patch.object(finalizer, "fetch_one", side_effect=[{}, None, host, {}]) as fetch, \
             patch.object(finalizer, "_tool_rows", return_value=[row]), \
             patch.object(finalizer, "_model_refs", return_value=(["audit-1"], True)), \
             patch.object(finalizer, "_host_registry", return_value=(object(), [])), \
             patch.object(finalizer, "_artifact_projection") as projection:
            with self.assertRaisesRegex(finalizer.AgentAssistantFinalizationError, "agent_review_incomplete"):
                finalizer.finalize_default_agent_assistant(object(), run_id="run-1", body=body, allow_default_agent=True)
            projection.assert_not_called()
            statements = [call.args[1] for call in fetch.call_args_list]
            self.assertTrue(any("state='lifecycle_blocked'" in sql for sql in statements))
            self.assertFalse(any("INSERT" in sql for sql in statements))

    def test_no_change_and_old_review_cannot_approve_revised_candidate(self):
        f, frozen, args = self.fixture()
        f.step(args)
        bind_revision_dispatch(f, frozen["candidate"])
        unchanged = f.step({"action": "revise", "base_candidate_hash": frozen["candidate"]["candidate_hash"],
            "explanation_segments": [{"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]}]})
        self.assertEqual("protocol_error_recoverable", unchanged["status"])
        self.assertNotIn("reviewer_context", unchanged)
        revised = f.step({"action": "revise", "base_candidate_hash": frozen["candidate"]["candidate_hash"],
            "explanation_segments": [{"text": "重新核对原文后的完整事实。", "evidence_refs": ["unit:first"]}]})
        # Dispatch still points at the original; even an approved response cannot carry forward.
        args["segment_verdicts"] = ["supported"]
        self.assertEqual("review_incomplete", f.step(args)["publication_result"]["publication"]["status"])
        self.assertNotEqual(frozen["candidate"]["candidate_hash"], revised["candidate"]["candidate_hash"])


if __name__ == "__main__":
    unittest.main()
