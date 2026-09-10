"""F: constructed worksets and mocked storage, not real tool receipts or E-real."""
import copy
import unittest

from backend.tests.unit import test_agent_composable_completion_loop as fixtures
from app.services import agent_controlled_excerpt_tool_service as service
from app.services.agent_controlled_excerpt_contract_service import (
    COMPOSABLE_REFERENCE_CONTRACT_VERSION as VERSION,
    COMPOSABLE_REVIEW_RETURN_CONTRACT_VERSION,
    COMPOSABLE_ANCHORED_READING_CONTRACT_VERSION as OLD_VERSION,
    controlled_contract_limits, controlled_contract_policy,
)
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_limited_explanation_service import (
    build_explanation_candidate, CandidateUnissuedReferenceError,
)


class CandidateReferenceProtocolTests(unittest.TestCase):
    def fixture(self, version=VERSION):
        f = fixtures.ComposableCompletionLoopFixedTests()
        f.setUp()
        f.policy = {**controlled_contract_policy(version), "delivery_mode_bound": False}
        f.contract.update(contract_version=version, limits=controlled_contract_limits(version))
        f.invocation["frozen_target_json"]["composable_qfo_contract"] = f.contract
        f.invocation["frozen_target_json"]["composable_qfo_contract_hash"] = canonical_sha256(f.contract)
        f.prior[0]["contract_version"] = f.policy["tool_contract_version"]
        return f

    def args(self, ref="unit:first"):
        return {"action": "explain", "explanation_segments": [{"text": "资料中的完整事实。", "evidence_refs": [ref]}]}

    def test_unissued_ref_preserves_workset_without_freezing_then_model_corrects_and_review_publishes(self):
        f = self.fixture()
        before = copy.deepcopy(f.prior[-1]["_host_state"]["read_units"])
        result = f.step(self.args("unit:from-another-run"))
        self.assertEqual("protocol_error_recoverable", result["status"])
        self.assertEqual(["unit:from-another-run"], result["protocol_error"]["details"]["invalid_refs"])
        self.assertEqual(result["allowed_actions"], result["protocol_error"]["current_allowed_actions"])
        self.assertEqual(before, result["_host_state"]["read_units"])
        self.assertEqual(2, result["_host_state"]["tool_action_count"])
        for key in ("candidate", "reviewer_context", "publication_result"):
            self.assertNotIn(key, result)
        self.assertFalse(result["_host_state"].get("pending_explanation"))
        corrected = f.step(self.args())
        self.assertNotIn("publication_result", corrected)
        self.assertEqual(["review", "stop"], corrected["allowed_actions"])
        self.assertEqual("segment-bound-review-tool/v1", corrected["reviewer_context"]["review_contract"]["tool_shape_version"])
        final = f.review(corrected, complete=True)
        self.assertEqual("published", final["publication_result"]["publication"]["status"])
        self.assertEqual(["unit:first"], corrected["candidate"]["cited_unit_refs"])

    def test_revise_bad_ref_preserves_rejected_candidate_and_requires_current_hash(self):
        f = self.fixture()
        original, rejected = f.rejected()
        result = f.step({**self.args("unit:not-issued"), "action": "revise",
                         "base_candidate_hash": original["candidate"]["candidate_hash"]})
        self.assertEqual("protocol_error_recoverable", result["status"])
        self.assertEqual(original["candidate"], result["rejected_candidate"])
        self.assertIn("revise", result["allowed_actions"])
        self.assertNotIn("explain", result["allowed_actions"])
        self.assertNotIn("publication_result", result)

    def test_only_well_shaped_unknown_strings_are_classified(self):
        valid = self.args("unit:not-issued")["explanation_segments"]
        with self.assertRaises(CandidateUnissuedReferenceError):
            build_explanation_candidate(question="q", segments=valid, read_units=[], classify_unissued_refs=True)
        for malformed in (
            {"text": "bad", "evidence_refs": ["unit:not-issued"], "claim": "hidden"},
            {"text": "x" * 1201, "evidence_refs": ["unit:not-issued"]},
            {"text": "bad", "evidence_refs": [7]},
            {"text": "bad", "evidence_refs": ["unit:not-issued", "unit:not-issued"]},
            {"text": "bad", "evidence_refs": [""]},
        ):
            with self.subTest(malformed=malformed), self.assertRaises(ValueError) as caught:
                build_explanation_candidate(question="q", segments=valid + [malformed],
                                            read_units=[], classify_unissued_refs=True)
            self.assertNotIsInstance(caught.exception, CandidateUnissuedReferenceError)
        with self.assertRaises(ValueError) as caught:
            build_explanation_candidate(question="q", segments=valid, read_units=[])
        self.assertNotIsInstance(caught.exception, CandidateUnissuedReferenceError)

    def test_old_v16_behavior_and_limits_unchanged(self):
        f = self.fixture(OLD_VERSION)
        result = f.step(self.args("unit:not-issued"))
        self.assertNotEqual("protocol_error_recoverable", result.get("status"))
        self.assertEqual("limited_explanation_candidate_invalid", result["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual(controlled_contract_limits(OLD_VERSION), controlled_contract_limits(VERSION))

    def test_v18_inherits_reference_and_review_rules_and_existing_limits(self):
        f = self.fixture(COMPOSABLE_REVIEW_RETURN_CONTRACT_VERSION)
        self.assertEqual(controlled_contract_limits(VERSION), controlled_contract_limits(COMPOSABLE_REVIEW_RETURN_CONTRACT_VERSION))
        candidate = f.step(self.args())
        self.assertEqual("default-agent-controlled-excerpt-tool/v18", candidate["reviewer_context"]["tool_contract_version"])
        self.assertEqual("published", f.review(candidate, complete=True)["publication_result"]["publication"]["status"])

    def test_no_correction_promised_when_model_budget_exhausted(self):
        f = self.fixture()
        result = service._recoverable_protocol_result(
            object(), invocation={**f.invocation, "host_current_round": 16}, context=f.base.context,
            prior=f.prior, budget=service._reading_budget(f.prior, f.policy), policy=f.policy,
            failure_kind="agent_controlled_candidate_ref_not_issued", model_input_bytes=0)
        self.assertEqual([], result["allowed_actions"])
        self.assertEqual("agent_controlled_protocol_retry_budget_exhausted", result["publication_result"]["retrieval_meta"]["failure_kind"])

    def test_invalid_ref_at_last_review_reserve_exposes_only_affordable_terminal_actions(self):
        f = self.fixture()
        result = f.step(self.args("unit:not-issued"), round_number=14)
        self.assertEqual("protocol_error_recoverable", result["status"])
        self.assertEqual(["select", "stop"], result["allowed_actions"])
        self.assertEqual(result["allowed_actions"], result["protocol_error"]["current_allowed_actions"])
        self.assertNotIn("candidate", result)

    def test_ref_correction_cannot_bypass_source_hash_recheck(self):
        from unittest.mock import patch
        f = self.fixture()
        f.step(self.args("unit:unissued"))
        candidate = f.step(self.args())
        with patch("app.services.agent_controlled_excerpt_tool_service.build_limited_explanation_result",
                   side_effect=ValueError("source_hash_invalid")):
            final = f.review(candidate, complete=True)
        self.assertNotEqual("published", final["publication_result"]["publication"]["status"])
        self.assertNotEqual("protocol_error_recoverable", final.get("status"))


if __name__ == "__main__":
    unittest.main()
