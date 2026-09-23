"""F only: constructed evidence and mocked storage readers, never E-real."""
from __future__ import annotations

import copy
from contextlib import ExitStack
import unittest
from unittest.mock import patch

from backend.tests.unit import test_agent_controlled_excerpt_native_service as fixtures
from app.services import agent_controlled_excerpt_tool_service as service
from app.services.agent_controlled_excerpt_contract_service import (
    COMPOSABLE_COMPLETION_LOOP_CONTRACT_VERSION as VERSION,
    DOCTOR_TEST_CONTRACT_VERSION,
    COMPOSABLE_REVIEW_RECOVERY_CONTRACT_VERSION,
    controlled_contract_limits, controlled_contract_policy,
)
from app.services.agent_runtime_contracts import canonical_sha256
from app.services.document_source_reading_service import ReadingBudget

MODULE = "app.services.agent_controlled_excerpt_tool_service."


class ComposableCompletionLoopFixedTests(unittest.TestCase):
    def _preflight_row(self, *, parent=False):
        state = {"phase": "completion_review", "evidence_requirement": "required"}
        result = {"contract_version": self.policy["tool_contract_version"],
                  "phase": "completion_review", "local_completion": True,
                  "status": "evidence_required", "_host_state": state,
                  "_host_state_hash": canonical_sha256(state)}
        if parent:
            result["parent_decision"] = "continue"
        return {"status": "succeeded", "effect_committed": True, "result_json": result}

    def test_both_completion_reviews_are_not_reading_history(self):
        policy = {**self.policy, "delivery_obligation": True}
        for parent in (False, True):
            with self.subTest(parent=parent):
                prior = service._prior_results(object(), self.invocation, policy,
                                               rows_override=[self._preflight_row(parent=parent)])
                self.assertEqual([], prior)
                self.assertEqual({"query"}, service._expected_actions(prior, policy, current_round=2))
                state = copy.deepcopy(self.base._query_result()["_host_state"])
                result = service._budgeted_result(object(), invocation={**self.invocation, "host_current_round": 3},
                    context=self.base.context, prior=prior, budget=ReadingBudget(48_000, 12, action_count=1),
                    policy=policy, phase="query", status="empty", allowed_actions=[], host_state=state)
                self.assertEqual(2, result["_host_state"]["local_start_parent_round"])
                self.assertEqual(3, result["_host_state"]["parent_model_round"])
                self.assertEqual(1, result["_host_state"]["reading_budget"]["action_count"])

    def test_completion_review_does_not_reset_existing_reading_or_all_task_indices(self):
        reading = {"status": "succeeded", "effect_committed": True, "result_json": self.prior[0]}
        for all_tasks in (False, True):
            prior = service._prior_results(object(), self.invocation,
                {**self.policy, "delivery_obligation": True},
                rows_override=[self._preflight_row(), reading, self._preflight_row(parent=True)], all_tasks=all_tasks)
            self.assertEqual(self.prior, prior)
            self.assertEqual(0, prior[-1]["_host_state"]["local_start_parent_round"])

    def test_completion_review_still_requires_committed_valid_history(self):
        for kind in ("hash", "failed", "uncommitted", "version"):
            row = self._preflight_row()
            if kind == "hash": row["result_json"]["_host_state_hash"] = "wrong"
            if kind == "failed": row["status"] = "failed"
            if kind == "uncommitted": row["effect_committed"] = False
            if kind == "version": row["result_json"]["contract_version"] = "unknown"
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "history_invalid"):
                service._prior_results(object(), self.invocation, self.policy, rows_override=[row])

    def test_invalid_local_round_is_execution_failure_not_selection_invalid(self):
        prior = copy.deepcopy(self.prior)
        prior[0]["_host_state"].pop("local_start_parent_round")
        prior[0]["_host_state_hash"] = canonical_sha256(prior[0]["_host_state"])
        with patch(MODULE + "_prior_results", return_value=prior):
            result = service.execute_controlled_excerpt_tool(object(),
                {**self.invocation, "host_current_round": 3, "args_json": {"action": "query"}})
            failure = service.controlled_execution_failure_result(object(), self.invocation,
                "agent_controlled_local_model_identity_invalid")
        self.assertFalse(result["ok"])
        self.assertEqual("failed", result["status"])
        self.assertEqual("agent_controlled_local_model_identity_invalid", result["error"])
        self.assertNotIn("原文选择结果未通过校验", str(result))
        self.assertEqual(prior[0]["_host_state"]["reading_budget"], failure["_host_state"]["reading_budget"])
        self.assertFalse(failure["ok"])
        self.assertEqual("failed", failure["status"])

    def setUp(self):
        base = fixtures.NativeControlledExcerptFixedEvidenceTests()
        base.setUp()
        self.base = base
        self.policy = {**controlled_contract_policy(VERSION), "delivery_mode_bound": False}
        self.contract = {**base.contract, "contract_version": VERSION,
                         "mode": self.policy["mode"], "limits": controlled_contract_limits(VERSION)}
        self.invocation = copy.deepcopy(base.invocation)
        self.invocation["host_current_round"] = 1
        self.invocation["frozen_target_json"] = {
            "execution_request": "请说明两个步骤。",
            "composable_qfo_enabled": True,
            "composable_qfo_contract": self.contract,
            "composable_qfo_contract_hash": canonical_sha256(self.contract),
        }
        self.first = copy.deepcopy(base.unit)
        self.first["candidate_id"] = "unit:first"
        self.second = copy.deepcopy(base.unit)
        self.second.update(candidate_id="unit:second", source_unit_id="unit-2", chunk_id="chunk-2", child_id="chunk-2")
        self.second["source_identity"]["source_unit_id"] = "unit-2"
        self.second["child_identity"]["child_id"] = "chunk-2"
        state = base._query_result()["_host_state"]
        state.update(read_units=[self.first], local_start_parent_round=0, parent_model_round=1)
        self.prior = [service._budgeted_result(
            object(), invocation=self.invocation, context=base.context, prior=[],
            budget=ReadingBudget(max_total_bytes=48_000, max_actions=12, action_count=1),
            policy=self.policy, phase="query", status="ok", allowed_actions=[], host_state=state,
        )]

    def step(self, args, *, round_number=None, extra_patches=None):
        invocation = {**self.invocation, "invocation_id": f"call-{len(self.prior)+1}",
                      "host_current_round": round_number or len(self.prior)+1, "args_json": args}
        with ExitStack() as stack:
            stack.enter_context(patch(MODULE + "_prior_results", return_value=copy.deepcopy(self.prior)))
            stack.enter_context(patch(MODULE + "get_settings", return_value=self.base._settings()))
            stack.enter_context(patch(MODULE + "revalidate_selected_query_units", side_effect=lambda *a, **k: k["selected_candidates"]))
            stack.enter_context(patch("app.services.chat_content_work_context_service._current_evidence_rows", return_value=({}, [])))
            for key, value in (extra_patches or {}).items():
                stack.enter_context(patch(MODULE + key, return_value=value))
            result = service.execute_controlled_excerpt_tool(object(), invocation)
        self.prior.append(result)
        return result

    def review(self, candidate_result, *, complete):
        context = candidate_result["reviewer_context"]
        return self.step({
            "action": "review", "candidate_hash": context["candidate_hash"],
            "evidence_hash": context["evidence_hash"], "support_assessment": "complete",
            "task_completeness": "complete" if complete else "partial",
            "applicability_boundary": "within_source_scope",
            "segment_reviews": [{"segment_id": item["segment_id"], "verdict": "supported",
                                 "evidence_refs": item["evidence_unit_refs"]}
                                for item in context["candidate"]["segments"]],
        })

    def rejected(self, segments=1):
        candidate = self.step({"action": "explain", "explanation_segments": [
            {"text": f"已取得的第{i+1}项。", "evidence_refs": ["unit:first"]} for i in range(segments)
        ]})
        rejected = self.review(candidate, complete=False)
        self.assertFalse(rejected.get("local_completion", False))
        self.assertEqual({"find", "read", "revise", "stop"}, set(rejected["allowed_actions"]))
        return candidate, rejected

    def test_supported_partial_find_read_full_revision_then_complete_review(self):
        candidate, rejected = self.rejected()
        self.assertNotIn("publication_result", rejected)
        found = self.step({"action": "find", "literal_keyword": "第二步", "evidence_gap": "缺第二步"}, extra_patches={
            "find_bound_units": {"status": "matched", "matches": [{"open_ref": "open:second", "preview": "第二步", "_host_identity": {}}]},
        })
        self.assertEqual(candidate["candidate"], found["rejected_candidate"])
        self.assertEqual(["unit:first"], [u["unit_ref"] for u in found["units"]])
        opened = self.step({"action": "read", "read_ref": "open:second", "evidence_gap": "读第二步全文"}, extra_patches={
            "open_bound_units": {"status": "opened", "complete_units": [self.second]},
        })
        self.assertEqual("read", opened["phase"])
        self.assertIn("units", opened, opened)
        refs = [u["unit_ref"] for u in opened["units"]]
        self.assertEqual(2, len(refs))
        self.assertEqual("unit:first", refs[0])
        self.assertEqual(candidate["candidate"], opened["rejected_candidate"])
        revised = self.step({"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                             "explanation_segments": [{"text": "两个步骤分别如资料所示。", "evidence_refs": refs}]})
        self.assertEqual(["review", "stop"], revised["allowed_actions"])
        self.assertNotEqual(candidate["candidate"]["candidate_hash"], revised["candidate"]["candidate_hash"])
        self.assertEqual(2, len(revised["reviewer_context"]["evidence"]["units"]))
        published = self.review(revised, complete=True)
        self.assertTrue(published["local_completion"])
        self.assertFalse(published["terminal"])
        self.assertEqual("published", published["publication_result"]["publication"]["status"])
        self.assertEqual(["query"], published["allowed_actions"])

    def test_six_supported_segments_can_be_reorganized_but_not_bypass_review(self):
        candidate, _ = self.rejected(segments=6)
        revised = self.step({"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                             "explanation_segments": [{"text": "六项重新组织成完整回答。", "evidence_refs": ["unit:first"]}]})
        self.assertEqual(1, len(revised["candidate"]["segments"]))
        self.assertNotIn("publication_result", revised)
        self.assertEqual(["review", "stop"], revised["allowed_actions"])

    def test_query_sufficient_explains_and_publishes_without_reading_again(self):
        candidate = self.step({"action": "explain", "explanation_segments": [
            {"text": "两个步骤如原文所示。", "evidence_refs": ["unit:first"]},
        ]})
        result = self.review(candidate, complete=True)
        self.assertEqual("published", result["publication_result"]["publication"]["status"])
        self.assertEqual(["query", "explain", "review"], [r["phase"] for r in self.prior])

    def test_durable_failure_receipt_does_not_erase_history_on_restore(self):
        closed = self.step({"action": "stop"})
        rows = [{"status": "succeeded", "effect_committed": True, "result_json": r}
                for r in self.prior]
        restored = service._prior_results(object(), self.invocation, self.policy, rows_override=rows)
        self.assertEqual(self.prior, restored)
        self.assertTrue(restored[-1]["_host_state"]["qfo_closed_for_parent_turn"])
        self.assertEqual(set(), service._expected_actions(restored, self.policy))
        with patch(MODULE + "_prior_results", return_value=restored):
            state = service.controlled_no_tool_recovery_context(object(), run_id="agent-run-1", attempt_id="attempt-1",
                frozen_target=self.invocation["frozen_target_json"], current_round=4)
        self.assertEqual(0, state["remaining_model_rounds"])
        self.assertEqual("unpublished", service._completed_composable_qfo_status(
            object(), {**self.invocation, "_test_prior_tool_rows": rows}, self.policy))

    def test_current_public_action_metadata_is_measured_after_budget_projection(self):
        _, rejected = self.rejected()
        state = copy.deepcopy(rejected["_host_state"])
        state["tool_action_count"] = 14
        result = service._budgeted_result(
            object(), invocation={**self.invocation, "host_current_round": 4}, context=self.base.context,
            prior=self.prior, budget=ReadingBudget(max_total_bytes=48_000, max_actions=12),
            policy=self.policy, phase="protocol_error_recoverable", status="invalid_action",
            allowed_actions=["find", "read", "revise", "stop"], host_state=state,
            incomplete={"continuation_available": True},
            protocol_error={"current_allowed_actions": ["find", "read", "revise", "stop"]},
        )
        self.assertEqual(["revise", "stop"], result["allowed_actions"])
        self.assertFalse(result["incomplete"]["continuation_available"])
        self.assertEqual(["revise", "stop"], result["protocol_error"]["current_allowed_actions"])
        projection = service._terminal_input_projection(object(), self.invocation, self.policy)
        self.assertEqual(service._next_model_input_bytes(result, projection),
                         result["_host_state"]["terminal_input_budget"]["next_terminal_input_bytes"])

    def test_missing_or_forged_local_model_counter_fails_closed(self):
        state = copy.deepcopy(self.prior[0]["_host_state"])
        for value in (None, True, -1, 2):
            with self.subTest(start=value), self.assertRaisesRegex(ValueError, "local_model_identity_invalid"):
                service._completion_loop_budget({**state, "local_start_parent_round": value}, self.policy)

    def test_automatic_stop_uses_current_rejection_instead_of_prior_pending_review(self):
        candidate, rejected = self.rejected()
        state = copy.deepcopy(rejected["_host_state"])
        state["tool_action_count"] = 15
        result = service._budgeted_result(
            object(), invocation={**self.invocation, "host_current_round": 4}, context=self.base.context,
            prior=[candidate], budget=ReadingBudget(max_total_bytes=48_000, max_actions=12),
            policy=controlled_contract_policy(COMPOSABLE_REVIEW_RECOVERY_CONTRACT_VERSION),
            phase="review_rejected", status="candidate_rejected_revision_available",
            allowed_actions=["revise", "stop"], host_state=state,
        )
        self.assertTrue(result["terminal"])
        self.assertEqual([], result["allowed_actions"])
        self.assertEqual("review_failed", result["publication_result"]["publication"]["status"])

    def test_input_projection_leaving_only_stop_also_closes_without_a_model(self):
        _, rejected = self.rejected()
        state = copy.deepcopy(rejected["_host_state"])
        state["tool_action_count"] = 14
        with patch(MODULE + "_maximum_reviewer_input_bytes", return_value=192_001):
            result = service._budgeted_result(
                object(), invocation={**self.invocation, "host_current_round": 4}, context=self.base.context,
                prior=self.prior, budget=ReadingBudget(max_total_bytes=48_000, max_actions=12),
                policy=self.policy, phase="review_rejected", status="candidate_rejected_revision_available",
                allowed_actions=["revise", "stop"], host_state=state,
            )
        self.assertTrue(result["terminal"])
        self.assertEqual([], result["allowed_actions"])
        meta = result["publication_result"]["retrieval_meta"]
        self.assertEqual("agent_controlled_terminal_input_budget_exhausted", meta["failure_kind"])
        self.assertTrue(meta["reading_trace"]["model_input_budget_exhausted"])
        self.assertEqual("no_qualified_excerpt", result["publication_result"]["publication"]["status"])

    def test_before_model_has_no_current_uuid_to_exclude_from_causal_receipts(self):
        with patch("app.services.agent_tool_causal_order_service.causally_ordered_tool_rows", return_value=[]) as read:
            service.assert_composable_local_model_round(object(), run_id="agent-run-1", attempt_id="attempt-1",
                frozen_target=self.invocation["frozen_target_json"], next_round=1)
            self.assertIsNone(read.call_args.kwargs["exclude_invocation_id"])

    def test_pending_review_reserves_only_the_remaining_truncation_attempt(self):
        candidate = self.step({"action": "explain", "explanation_segments": [
            {"text": "完整候选。", "evidence_refs": ["unit:first"]},
        ]})
        state = candidate["_host_state"]
        self.assertNotIn("review", service._allowed_actions_for_state("explain", {
            **state, "local_start_parent_round": 0, "parent_model_round": 15,
            "pending_review_start_parent_round": 15,
        }, self.policy))
        self.assertIn("review", service._allowed_actions_for_state("explain", {
            **state, "local_start_parent_round": 0, "parent_model_round": 15,
            "pending_review_start_parent_round": 14,
        }, self.policy))

    def test_rejection_disallows_select_and_explain_even_after_read_phase(self):
        self.rejected()
        state = copy.deepcopy(self.prior[-1]["_host_state"])
        for phase in ("review_rejected", "find", "read", "protocol_error_recoverable"):
            actions = service._allowed_actions_for_state(phase, state, self.policy)
            self.assertNotIn("select", actions)
            self.assertNotIn("explain", actions)
            self.assertIn("revise", actions)

    def test_revision_rejects_stale_hash_unread_refs_extra_fields_and_no_change(self):
        candidate, _ = self.rejected()
        original = copy.deepcopy(self.prior)
        valid = {"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                 "explanation_segments": [{"text": "新回答。", "evidence_refs": ["unit:first"]}]}
        invalid = [
            {**valid, "base_candidate_hash": "sha256:" + "0"*64},
            {**valid, "explanation_segments": [{"text": "新回答。", "evidence_refs": ["unit:unread"]}]},
            {**valid, "claim_text": "额外正文"},
            {**valid, "explanation_segments": [{"text": "已取得的第1项。", "evidence_refs": ["unit:first"]}]},
        ]
        for args in invalid:
            with self.subTest(args=args):
                self.prior = copy.deepcopy(original)
                result = self.step(args)
                self.assertNotEqual("published", ((result.get("publication_result") or {}).get("publication") or {}).get("status"))
                self.assertNotIn("reviewer_context", result)

    def test_failed_revision_closes_parent_qfo_without_restarting(self):
        candidate, _ = self.rejected()
        revised = self.step({"action": "revise", "base_candidate_hash": candidate["candidate"]["candidate_hash"],
                             "explanation_segments": [{"text": "依然不完整。", "evidence_refs": ["unit:first"]}]})
        closed = self.review(revised, complete=False)
        self.assertTrue(closed["_host_state"]["qfo_closed_for_parent_turn"])
        self.assertEqual([], closed["allowed_actions"])
        restarted = self.step({"action": "query"})
        self.assertEqual("agent_controlled_qfo_parent_turn_closed", restarted["publication_result"]["retrieval_meta"]["failure_kind"])
        self.assertEqual(set(), service._expected_actions([closed], self.policy))

    def test_action_chain_budget_counts_find_read_review_and_parent_finish(self):
        _, rejected = self.rejected()
        base = rejected["_host_state"]
        for tools_used, forbidden, expected in (
            (12, set(), {"find", "read", "revise", "stop"}),
            (13, {"find"}, {"read", "revise", "stop"}),
            (14, {"find", "read"}, {"revise", "stop"}),
            (15, {"find", "read", "revise"}, {"stop"}),
            (16, {"stop"}, set()),
        ):
            state = {**base, "tool_action_count": tools_used}
            actions = service._allowed_actions_for_state("review_rejected", state, self.policy)
            self.assertEqual(expected, actions)
            self.assertFalse(actions & forbidden)
        self.assertEqual({"stop"}, service._allowed_actions_for_state("review_rejected", {
            **base, "local_start_parent_round": 35, "parent_model_round": 45,
        }, self.policy))
        self.assertEqual(set(), service._allowed_actions_for_state("review_rejected", {
            **base, "local_start_parent_round": 35, "parent_model_round": 46,
        }, self.policy))

    def test_same_turn_restore_and_before_request_guard_use_durable_local_start(self):
        state = copy.deepcopy(self.prior[0]["_host_state"])
        state.update(local_start_parent_round=20, parent_model_round=22)
        receipt = {**self.prior[0], "_host_state": state, "_host_state_hash": canonical_sha256(state)}
        with patch(MODULE + "_prior_results", return_value=[receipt]):
            context = service.controlled_no_tool_recovery_context(object(), run_id="agent-run-1", attempt_id="attempt-1",
                frozen_target=self.invocation["frozen_target_json"], current_round=23)
            self.assertEqual(13, context["remaining_model_rounds"])
            service.assert_composable_local_model_round(object(), run_id="agent-run-1", attempt_id="attempt-1",
                frozen_target=self.invocation["frozen_target_json"], next_round=36)
            with self.assertRaisesRegex(ValueError, "local_model_budget_exhausted"):
                service.assert_composable_local_model_round(object(), run_id="agent-run-1", attempt_id="attempt-1",
                    frozen_target=self.invocation["frozen_target_json"], next_round=37)

    def test_version_does_not_upgrade_dedicated_contract_or_old_revision(self):
        old = controlled_contract_policy(DOCTOR_TEST_CONTRACT_VERSION)
        self.assertTrue(old["structured_revision"])
        self.assertFalse(old.get("completion_loop", False))
        dedicated = copy.deepcopy(self.invocation)
        dedicated["frozen_target_json"] = {"controlled_publication_contract": self.contract,
            "controlled_publication_contract_hash": canonical_sha256(self.contract)}
        with self.assertRaisesRegex(ValueError, "contract_invalid"):
            service._contract(dedicated)


if __name__ == "__main__":
    unittest.main()
