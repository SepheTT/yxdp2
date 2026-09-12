import copy
import inspect
import unittest
from unittest.mock import patch

from app.services import chat_model_reference_service as service
from app.services.chat_message_adapter import core_to_ui_messages


def receipt(phase, **fields):
    return {"status": "succeeded", "effect_committed": True, "result_json": {"ok": True, "phase": phase,
        **({"retrieval_status": "complete"} if phase == "query" else {}), **fields}}


def missing():
    return receipt("stop", local_completion=True, publication_result={
        "answer_status": "not_found_in_document",
        "retrieval_meta": {"status": "complete", "failure_kind": "model_stopped"},
        "publication": {"status": "no_qualified_excerpt"}})


class ReferenceContractTests(unittest.TestCase):
    def test_merged_assistant_row_keeps_the_actual_final_source_owner(self):
        messages = core_to_ui_messages([
            {"message_id": "prior", "role": "assistant", "message_type": "text", "content": "执行信息"},
            {"message_id": "final", "role": "assistant", "message_type": "text", "content": "资料不足", "runtime_ref_id": "run:r:final"},
        ], artifacts_enabled=False)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["id"], "prior")
        self.assertEqual(messages[0]["modelReferenceSourceMessageId"], "final")
        with patch.object(service, "reference_sources", return_value={"final": {"message_id": "final", "kind": "insufficient_support"}}) as sources:
            service.attach_reference_actions(object(), "session", messages)
            self.assertEqual(sources.call_args.args[-1], ["final"])
            self.assertEqual(messages[0]["modelReferenceAction"]["sourceMessageId"], "final")

    def test_only_clean_read_stop_is_eligible(self):
        clean = [receipt("query"), missing()]
        self.assertEqual(service.reference_eligibility(clean), "insufficient_support")
        for failure in ("timeout", "source_context_changed", "permission_denied", "review_rejected", "budget_exhausted"):
            rows = copy.deepcopy(clean)
            rows[-1]["result_json"]["publication_result"]["retrieval_meta"]["failure_kind"] = failure
            self.assertIsNone(service.reference_eligibility(rows), failure)
        self.assertIsNone(service.reference_eligibility([missing()]))
        self.assertIsNone(service.reference_eligibility([receipt("query")]))
        self.assertIsNone(service.reference_eligibility([receipt("stop", publication_result=["invalid"])]))
        self.assertIsNone(service.reference_eligibility([receipt("query"), receipt("review_rejected"), missing()]))
        rows = copy.deepcopy(clean)
        rows[0]["effect_committed"] = False
        self.assertIsNone(service.reference_eligibility(rows))
        rows[0]["status"] = "failed"
        self.assertIsNone(service.reference_eligibility(rows))

    def test_partial_requires_a_distinct_missing_local_task(self):
        published = receipt("review", local_completion=True, publication_result={"publication": {"status": "published"}})
        self.assertIsNone(service.reference_eligibility([receipt("query"), published]))
        self.assertEqual(service.reference_eligibility([receipt("query"), published, receipt("query"), missing()]), "partial")
        self.assertIsNone(service.reference_eligibility([receipt("query"), published, missing()]))

    def test_reference_uses_exact_registered_route_and_valid_session_audit_source(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from app.services.document_grounded_chat_service import build_document_model_general_answer
        client = MagicMock()
        client.call_structured_exact.return_value = ({"answer_text": "一般性参考", "uncertainty_note": "存在适用限制"}, {"model_id": "m", "prompt_hash": "p"})
        with patch("app.core.database.get_conn", return_value=nullcontext(SimpleNamespace(commit=lambda: None))), patch(
            "app.services.llm_registry_service.resolve_provider_for_task", return_value="resolved"
        ), patch("app.services.document_grounded_chat_service.get_llm_client", return_value=client):
            result = build_document_model_general_answer("问题", actor_user_id="u", source_user_message_id="q",
                previous_questions=["主题"], strict_route=True, chat_session_id="s")
        client.call_structured.assert_not_called()
        kwargs = client.call_structured_exact.call_args.kwargs
        self.assertEqual(kwargs["source_context"], {"source_kind": "chat_session", "source_id": "s", "user_id": "u"})
        self.assertEqual(kwargs["context"]["previous_user_questions"], ["主题"])
        self.assertEqual(result["knowledge_citations"], [])
        self.assertEqual(result["evidence_tier"], "none")

    def test_history_retains_origin_without_merging_into_a_source_answer(self):
        import json
        answer = {"answer_status": "model_general_answer", "answer_origin": "model_general_knowledge",
                  "evidence_tier": "none", "answer_text": "参考内容", "answer_markdown": "模型参考回答（未经知识库文献验证）\n参考内容",
                  "knowledge_citations": [], "raw_block_matches": []}
        messages = core_to_ui_messages([
            {"message_id": "source", "role": "assistant", "message_type": "text", "content": "资料不足"},
            {"message_id": "reference", "role": "assistant", "message_type": "text", "content": answer["answer_markdown"],
             "artifact_json": json.dumps({"document_grounded_answer": answer})},
        ], artifacts_enabled=False)
        self.assertEqual(len(messages), 2)
        self.assertEqual(messages[1]["documentGroundedAnswer"]["answer_origin"], "model_general_knowledge")
        self.assertNotIn("controlledExcerptPublication", messages[1])

    def test_pi_next_turn_uses_only_bound_user_input_not_reference_messages(self):
        from app.services.agent_runtime_chat_adapter import _default_agent_chat_prepare_body
        body = inspect.getsource(_default_agent_chat_prepare_body)
        self.assertNotIn("chat_messages", body)
        self.assertNotIn("get_session_messages", body)
        self.assertIn('"role": "user"', body)

    def test_candidate_style_stays_before_review(self):
        from app.services.agent_controlled_excerpt_contract_service import COMPOSABLE_QFO_SYSTEM_PROMPT
        from app.services.document_source_limited_explanation_service import MEDICAL_REVIEWER_SYSTEM_PROMPT
        self.assertIn("never add a summary or polish after publication", COMPOSABLE_QFO_SYSTEM_PROMPT)
        self.assertIn("short exact contiguous quotation", COMPOSABLE_QFO_SYSTEM_PROMPT)
        self.assertIn("Mark that segment unsupported", MEDICAL_REVIEWER_SYSTEM_PROMPT)
        self.assertIn("actual combination partners/interactions", MEDICAL_REVIEWER_SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()
