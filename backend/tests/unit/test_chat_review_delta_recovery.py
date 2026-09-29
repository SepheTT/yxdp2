"""Actual service transitions with mocked storage, not clinical quality labels."""
import copy
import unittest

from backend.tests.unit import test_chat_review_recovery as recovery, test_composable_candidate_reference_protocol as reference
from backend.tests.unit.test_chat_review_recovery import bind_dispatch, bind_revision_dispatch
from app.services.document_source_limited_explanation_service import (
    review_failure_diagnostics,
)


class DeltaRecoveryTests(unittest.TestCase):
    def fixture(self):
        f = reference.CandidateReferenceProtocolTests().fixture("default-agent-composable-review-recovery/v23")
        f.prior[-1]["_host_state"]["read_units"].append(f.second)
        frozen = f.step({"action": "explain", "explanation_segments": [
            {"text": "第一段保留\n原格式。", "evidence_refs": ["unit:first"]},
            {"text": "第二段完整事实。", "evidence_refs": ["unit:first"]},
        ]})
        bind_dispatch(f, frozen["reviewer_context"])
        rejection = f.step({"action": "review", "answer_support": "partial",
            "applicability_boundary": "within_source_scope", "segment_verdicts": ["supported", "unsupported"]})
        self.assertIn("revision_guidance", rejection)
        bind_revision_dispatch(f, frozen["candidate"])
        return f, frozen, rejection

    def revise(self, frozen, updates):
        return {"action": "revise", "segment_updates": updates}

    def test_ref_only_keeps_all_text_and_rechecks_untouched_segment(self):
        f, frozen, _ = self.fixture()
        revised = f.step(self.revise(frozen, [{"segment_id": "segment-2", "evidence_refs": ["unit:second"]}]))
        self.assertEqual(["review", "stop"], revised["allowed_actions"])
        self.assertNotIn("publication_result", revised)
        old, new = frozen["candidate"], revised["candidate"]
        self.assertNotEqual(old["candidate_hash"], new["candidate_hash"])
        self.assertEqual(old["segments"][0], new["segments"][0])
        self.assertEqual([s["text"] for s in old["segments"]], [s["text"] for s in new["segments"]])
        self.assertEqual(["unit:second"], new["segments"][1]["evidence_unit_refs"])
        self.assertEqual(new, revised["reviewer_context"]["candidate"])
        self.assertEqual(2, len(revised["reviewer_context"]["candidate"]["segments"]))
        bind_dispatch(f, revised["reviewer_context"])
        # An unchanged, previously approved segment is rechecked in the new whole review.
        published = f.step({"action": "review", "answer_support": "partial",
            "applicability_boundary": "within_source_scope", "segment_verdicts": ["unsupported", "supported"]})
        # 2026-09-28 用户决定 B：混合段落改为标注后发布。
        publication = published["publication_result"]["publication"]
        self.assertEqual("published", publication["status"])
        self.assertEqual("published_with_notice", publication["publication_outcome"])
        self.assertEqual(new["candidate_hash"], publication["review"]["candidate_hash"])
        self.assertEqual(["unsupported", "supported"],
                         [row["verdict"] for row in publication["review"]["segment_reviews"]])
        self.assertEqual([s["text"] for s in new["segments"]],
                         [s["text"] for s in publication["segments"]])
        self.assertIn("第一段保留\n原格式。\n\n【未经核实：该段缺乏资料支持】",
                      publication["body_markdown"])

    def test_text_change_may_correct_previously_supported_segment_preserving_refs(self):
        f, frozen, _ = self.fixture()
        revised = f.step(self.revise(frozen, [{"segment_id": "segment-1", "text": "重新核对后的限定事实。"}]))
        self.assertEqual(frozen["candidate"]["segments"][1], revised["candidate"]["segments"][1])
        self.assertEqual(["unit:first"], revised["candidate"]["segments"][0]["evidence_unit_refs"])
        bind_dispatch(f, revised["reviewer_context"])
        published = f.step({"action": "review", "answer_support": "direct",
            "applicability_boundary": "within_source_scope", "segment_verdicts": ["supported", "supported"]})
        self.assertEqual("published", published["publication_result"]["publication"]["status"])
        self.assertEqual(revised["candidate"]["candidate_hash"], published["publication_result"]["publication"]["review"]["candidate_hash"])

    def test_old_dispatch_and_incomplete_coverage_never_approve_new_hash(self):
        for old_dispatch in (True, False):
            f, frozen, _ = self.fixture()
            revised = f.step(self.revise(frozen, [{"segment_id": "segment-2", "evidence_refs": ["unit:second"]}]))
            if not old_dispatch:
                bind_dispatch(f, revised["reviewer_context"])
            result = f.step({"action": "review", "answer_support": "direct", "applicability_boundary": "within_source_scope",
                "segment_verdicts": ["supported", "supported"] if old_dispatch else ["supported"]})
            self.assertEqual("review_incomplete", result["publication_result"]["publication"]["status"])

    def test_invalid_updates_are_atomic_and_do_not_freeze_or_publish(self):
        valid = {"segment_id": "segment-2", "evidence_refs": ["unit:second"]}
        defects = [[], None, "wrong", [{}], [{"segment_id": "segment-2"}],
            [valid, valid], [{**valid, "segment_id": "segment-3"}], [{**valid, "segment_id": True}],
            [{**valid, "operation": "delete"}], [{**valid, "evidence_refs": []}],
            [{**valid, "evidence_refs": ["unit:not-issued"]}], [{**valid, "evidence_refs": [{"bad": 1}]}],
            [{**valid, "evidence_refs": ["unit:first", "unit:first"]}],
            [{**valid, "text": None}], [{**valid, "text": " "}], [{**valid, "text": "x" * 1201}],
            [{"segment_id": "segment-2", "evidence_refs": ["unit:first"]}],
            [valid, {"segment_id": "segment-1", "text": "x" * 1201}]]
        for updates in defects:
            with self.subTest(updates=updates):
                f, frozen, _ = self.fixture()
                before = copy.deepcopy(f.prior[-1]["_host_state"])
                result = f.step(self.revise(frozen, updates))
                self.assertEqual("protocol_error_recoverable", result["status"], result)
                self.assertEqual(frozen["candidate"], result["rejected_candidate"])
                self.assertEqual(before["read_units"], result["_host_state"]["read_units"])
                self.assertNotIn("candidate", result)
                self.assertNotIn("reviewer_context", result)
                self.assertNotIn("publication_result", result)

    def test_mixed_forms_and_stale_base_rejected_full_replacement_still_supported(self):
        f, frozen, _ = self.fixture()
        args = self.revise(frozen, [{"segment_id": "segment-1", "text": "新事实。"}])
        result = f.step({**args, "base_candidate_hash": "sha256:" + "f" * 64})
        self.assertEqual("protocol_error_recoverable", result["status"])
        result = f.step({**args, "explanation_segments": [{"text": "另一事实。", "evidence_refs": ["unit:first"]}]})
        self.assertEqual("protocol_error_recoverable", result["status"])
        args.pop("segment_updates")
        revised = f.step({**args, "explanation_segments": [{"text": "重组后的完整事实。", "evidence_refs": ["unit:first"]}]})
        self.assertEqual(1, len(revised["candidate"]["segments"]))
        self.assertNotIn("publication_result", revised)

    def test_v22_does_not_accept_delta_or_change_policy(self):
        from app.services.agent_controlled_excerpt_contract_service import controlled_contract_policy
        from app.services.agent_controlled_excerpt_tool_service import _validate_args, AgentControlledExcerptToolError
        policy = controlled_contract_policy("default-agent-composable-review-decisions/v22")
        self.assertFalse(policy.get("candidate_delta_revision", False))
        with self.assertRaises(AgentControlledExcerptToolError):
            _validate_args({"action": "revise", "base_candidate_hash": "x", "segment_updates": []}, {"revise"},
                typed_action_fields=True, unified_read_ref=True, full_candidate_revision=True)

    def test_message_only_damage_preserves_exact_anchor_but_never_bad_anchor(self):
        _, frozen, args = recovery.ChatReviewRecoveryTests().fixture()
        for value in (None, 7, {}, [], "", "  ", "x" * 321):
            raw = copy.deepcopy(args)
            raw["diagnostics"][0]["message"] = value
            before = copy.deepcopy(raw)
            diagnostics = review_failure_diagnostics(frozen["reviewer_context"], raw)
            self.assertEqual(1, diagnostics["degraded_count"])
            issue, = diagnostics["issues"]
            self.assertEqual("完整事实", issue["candidate_quote"])
            self.assertEqual("omitted", issue["message_status"])
            self.assertNotIn("message", issue)
            self.assertEqual(before, raw)
            raw["diagnostics"][0]["evidence_refs"] = ["unit:forged"]
            self.assertEqual([], review_failure_diagnostics(frozen["reviewer_context"], raw)["issues"])
        raw = copy.deepcopy(args)
        raw["diagnostics"][0].pop("message")
        self.assertEqual(1, review_failure_diagnostics(frozen["reviewer_context"], raw)["degraded_count"])
        raw["diagnostics"][0]["message"] = "x" * 320
        self.assertEqual("retained", review_failure_diagnostics(frozen["reviewer_context"], raw)["issues"][0]["message_status"])
        raw["diagnostics"].append(raw["diagnostics"][0])
        self.assertEqual([], review_failure_diagnostics(frozen["reviewer_context"], raw)["issues"])


if __name__ == "__main__":
    unittest.main()
