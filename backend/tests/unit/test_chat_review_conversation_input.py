"""Conversation input identity/authority tests; no semantic-accuracy claims."""
import copy
import hashlib
import json
import unittest

from backend.tests.unit import test_composable_candidate_reference_protocol as reference
from backend.tests.unit.test_chat_review_recovery import bind_dispatch, bind_revision_dispatch
from app.services import agent_controlled_excerpt_tool_service as tools
from app.services import document_source_limited_explanation_service as service


def snapshot(text='上一答只写了“检查甲”。\n保留引号、空格及符号 😀。'):
    return {"message_id": "previous-message", "source_text": text,
        "source_text_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "source_citations": [{"unit_ref": "old-not-authorized"}], "reasoning_content": "private reasoning"}


class ConversationInputTests(unittest.TestCase):
    def fixture(self, prior=None, version="default-agent-composable-review-recovery/v23"):
        f = reference.CandidateReferenceProtocolTests().fixture(version)
        if prior is not None:
            f.invocation["frozen_target_json"]["content_work_context"] = {"previous_answer": prior}
        frozen = f.step({"action": "explain", "explanation_segments": [
            {"text": "资料中的完整事实。", "evidence_refs": ["unit:first"]}]})
        return f, frozen

    def test_exact_visible_body_only_and_no_mutation(self):
        raw = snapshot()
        before = copy.deepcopy(raw)
        record = service.conversation_record_from_snapshot(raw)
        self.assertEqual(before, raw)
        self.assertEqual(raw["source_text"], record["text"])
        self.assertEqual(raw["source_text_sha256"], record["text_sha256"])
        self.assertFalse(record["document_evidence"])
        self.assertEqual("prior_answer_content_only", record["authority"])
        self.assertNotIn("source_citations", record)
        self.assertNotIn("reasoning_content", record)
        self.assertIsNone(service.conversation_record_from_snapshot(None))
        for invalid in ([], "bad", {}, {**raw, "source_text": "tampered"}, {**raw, "source_text_sha256": "f" * 64},
                        {**raw, "message_id": None}, {**raw, "source_text": ""}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                service.conversation_record_from_snapshot(invalid)

    def test_freeze_and_projection_preserve_source_authority_and_review_shape(self):
        _, old = self.fixture()
        _, new = self.fixture(snapshot())
        a, b = old["reviewer_context"], new["reviewer_context"]
        for key in ("question", "candidate", "candidate_hash", "evidence", "evidence_hash", "review_tool", "review_execution", "review_contract"):
            self.assertEqual(a[key], b[key], key)
        self.assertNotEqual(a["review_context_hash"], b["review_context_hash"])
        projected = service.project_isolated_review_agent_context(b)
        self.assertEqual(1, len(projected["messages"]))
        source = json.loads(projected["messages"][0]["content"])
        self.assertEqual(b["conversation_record"], source["conversation_record"])
        self.assertEqual(b["evidence_model_view"], source["evidence"])
        self.assertNotIn("conversation_verdicts", projected["tools"][0]["parameters"]["properties"])
        self.assertNotIn("old-not-authorized", json.dumps(projected))
        self.assertNotIn("private reasoning", json.dumps(projected))

    def test_record_cannot_be_promoted_or_smuggled_even_with_recomputed_outer_hash(self):
        _, frozen = self.fixture(snapshot())
        for change in ({"document_evidence": True}, {"authority": "document_evidence"}, {"text": "changed"},
                       {"source_citations": []}, {"reasoning_content": "private"}, {"message_id": " "}):
            bad = copy.deepcopy(frozen["reviewer_context"])
            bad["conversation_record"].update(change)
            bad["review_context_hash"] = service._object_hash({k: v for k, v in bad.items() if k != "review_context_hash"})
            with self.subTest(change=change), self.assertRaises(ValueError):
                service.project_isolated_review_agent_context(bad)

    def test_review_rebuild_checks_the_same_record_before_publication(self):
        for drift in (False, True):
            f, frozen = self.fixture(snapshot())
            bind_dispatch(f, frozen["reviewer_context"])
            if drift:
                f.invocation["frozen_target_json"]["content_work_context"]["previous_answer"] = snapshot("不同的上一答。")
            result = f.step({"action": "review", "answer_support": "direct", "applicability_boundary": "within_source_scope",
                             "segment_verdicts": ["supported"]})
            if drift:
                self.assertNotEqual("published", result["publication_result"]["publication"]["status"])
                self.assertEqual("limited_explanation_review_context_drift", result["publication_result"]["retrieval_meta"]["failure_kind"])
            else:
                self.assertEqual("published", result["publication_result"]["publication"]["status"])

    def test_revision_and_fresh_full_review_keep_the_record(self):
        f, frozen = self.fixture(snapshot())
        bind_dispatch(f, frozen["reviewer_context"])
        rejected = f.step({"action": "review", "answer_support": "partial", "applicability_boundary": "within_source_scope",
                           "segment_verdicts": ["unsupported"]})
        record = frozen["reviewer_context"]["conversation_record"]
        self.assertEqual(record, rejected["revision_guidance"]["conversation_record"])
        bind_revision_dispatch(f, frozen["candidate"])
        revised = f.step({"action": "revise", "segment_updates": [{"segment_id": "segment-1", "text": "修正后的事实。"}]})
        self.assertEqual(record, revised["reviewer_context"]["conversation_record"])
        self.assertNotEqual(frozen["reviewer_context"]["review_context_hash"], revised["reviewer_context"]["review_context_hash"])
        self.assertNotIn("publication_result", revised)

    def test_record_id_is_not_an_issued_document_reference(self):
        f, _ = self.fixture(snapshot())
        # Use a new fixture's read state, not the already-frozen candidate state.
        f.prior = f.prior[:1]
        result = f.step({"action": "explain", "explanation_segments": [
            {"text": "不被资料证明的事实。", "evidence_refs": ["previous-message"]}]})
        self.assertEqual("agent_controlled_candidate_ref_not_issued", result["protocol_error"]["code"])
        self.assertNotIn("publication_result", result)

    def test_old_contract_and_absent_record_keep_old_inputs(self):
        _, absent = self.fixture()
        self.assertNotIn("conversation_record", absent["reviewer_context"])
        _, old = self.fixture(snapshot(), "default-agent-composable-review-decisions/v22")
        self.assertNotIn("conversation_record", old["reviewer_context"])
        with self.assertRaises(ValueError):
            service.with_conversation_record(old["reviewer_context"], service.conversation_record_from_snapshot(snapshot()))

    def test_capacity_reserve_measures_the_actual_record_without_shortening(self):
        f = reference.CandidateReferenceProtocolTests().fixture("default-agent-composable-review-recovery/v23")
        args = dict(invocation=f.invocation, context=f.base.context, host_state=f.prior[-1]["_host_state"],
                    projection=f.invocation["host_context"], policy=f.policy)
        before = tools._maximum_reviewer_input_bytes(**args)
        text = '完整的上一答。"\n' * 200
        f.invocation["frozen_target_json"]["content_work_context"] = {"previous_answer": snapshot(text)}
        after = tools._maximum_reviewer_input_bytes(**args)
        self.assertGreater(after, before + len(text.encode()))
        self.assertEqual(text, tools._frozen_conversation_record(f.invocation, f.policy)["text"])


if __name__ == "__main__":
    unittest.main()
