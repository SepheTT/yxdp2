from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.document_dual_layer_rag_service import (
    assess_answerability,
    retrieve_dual_layer_candidates,
    run_dual_layer_rag,
)


def _rerank(query, documents, *, top_k, text_key, score_key):
    del query, text_key
    return [{**document, score_key: 0.9 - index * 0.1} for index, document in enumerate(documents[:top_k])]


class DocumentGroundedDualLayerRagTests(unittest.TestCase):
    def test_recall_query_can_be_focused_while_answerability_uses_user_question(self) -> None:
        captured: dict = {}
        candidates = [{"candidate_id": "source", "evidence_tier": "source_document", "text": "直接证据"}]

        def answerability(context):
            captured.update(context)
            return ({
                "answerability": "direct",
                "answer_text": "直接回答。",
                "selected_candidate_ids": ["source"],
                "missing_information": "",
                "clarifying_question": "",
            }, {"llm_mode": "remote"})

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(candidates, {"retrieval_mode": "hybrid", "reranker_applied": True}),
        ) as retrieve:
            run_dual_layer_rag(
                object(),
                question="用户原始问题",
                retrieval_query="聚焦召回词",
                scope={},
                answerability_call=answerability,
            )

        self.assertEqual("聚焦召回词", retrieve.call_args.kwargs["query"])
        self.assertEqual("用户原始问题", captured["question"])

    def test_three_adapters_join_one_rerank_without_tier_bonus(self) -> None:
        def kb_hits(*, doc_ids, **_kwargs):
            if doc_ids == ["approved-doc"]:
                return [{"chunk_id": "approved-1", "source_scope": "kb", "text": "年龄是心血管风险因素"}]
            return [{"chunk_id": "ordinary-1", "source_scope": "kb", "text": "普通文献中的年龄范围"}]

        with patch(
            "app.services.document_dual_layer_rag_service.search_kb_hybrid",
            side_effect=kb_hits,
        ), patch(
            "app.services.document_dual_layer_rag_service.search_document_source_hybrid",
            return_value=([{"chunk_id": "source-1", "source_scope": "document_source", "run_id": "run-1", "text": "儿童适用年龄为2岁及以上"}], {"retrieval_mode": "hybrid", "embedding_status": "remote_ok"}),
        ), patch("app.services.document_dual_layer_rag_service._hydrate_approved_source_refs"):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="抗癫痫药物的使用年龄范围",
                scope={
                    "ordinary_kb_doc_ids": ["ordinary-doc"],
                    "distilled_kb_doc_ids": ["approved-doc"],
                    "document_source_run_ids": ["run-1"],
                },
                rerank_fn=_rerank,
            )
        self.assertEqual({row["chunk_id"] for row in candidates}, {"approved-1", "ordinary-1", "source-1"})
        self.assertTrue(meta["reranker_applied"])
        self.assertNotIn("tier_bonus", candidates[0]["retrieval_scores"])

    def test_weak_approved_hit_does_not_suppress_direct_source_answer(self) -> None:
        candidates = [
            {"candidate_id": "approved", "evidence_tier": "approved_knowledge", "text": "年龄是心血管风险因素"},
            {"candidate_id": "source", "evidence_tier": "source_document", "text": "拉莫三嗪适用于2岁及以上儿童"},
        ]
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(candidates, {"retrieval_mode": "hybrid", "reranker_applied": True}),
        ):
            result = run_dual_layer_rag(
                object(),
                question="拉莫三嗪的使用年龄范围",
                scope={},
                answerability_call=lambda _context: ({
                    "answerability": "direct",
                    "answer_text": "文献说明拉莫三嗪适用于2岁及以上儿童。",
                    "selected_candidate_ids": ["source"],
                    "missing_information": "",
                    "clarifying_question": "",
                }, {"llm_mode": "remote"}),
            )
        self.assertEqual(result["evidence_tier"], "source_document")
        self.assertEqual(result["answer_status"], "possible_distillation_gap")
        self.assertEqual([row["candidate_id"] for row in result["selected_candidates"]], ["source"])

    def test_direct_approved_candidate_is_preferred_when_it_answers(self) -> None:
        candidates = [
            {"candidate_id": "approved", "evidence_tier": "approved_knowledge", "text": "拉莫三嗪适用于2岁及以上儿童"},
            {"candidate_id": "source", "evidence_tier": "source_document", "text": "拉莫三嗪适用于2岁及以上儿童"},
        ]
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(candidates, {"retrieval_mode": "hybrid", "reranker_applied": True}),
        ):
            result = run_dual_layer_rag(
                object(),
                question="拉莫三嗪的使用年龄范围",
                scope={},
                answerability_call=lambda _context: ({
                    "answerability": "direct",
                    "answer_text": "适用于2岁及以上儿童。",
                    "selected_candidate_ids": ["approved"],
                    "missing_information": "",
                    "clarifying_question": "",
                }, {"llm_mode": "remote"}),
            )
        self.assertEqual(result["answer_status"], "answered")
        self.assertEqual(result["evidence_tier"], "approved_knowledge")

    def test_unknown_selected_candidate_id_fails_closed(self) -> None:
        result, meta = assess_answerability(
            question="问题",
            candidates=[{"candidate_id": "known", "evidence_tier": "source_document", "text": "证据"}],
            call_fn=lambda _context: ({
                "answerability": "direct",
                "answer_text": "伪造答案",
                "selected_candidate_ids": ["invented"],
                "missing_information": "",
                "clarifying_question": "",
            }, {"llm_mode": "remote"}),
        )
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["answer_text"], "")
        self.assertTrue(meta["invalid_selected_candidate"])

    def test_model_fallback_does_not_restore_list_copy_answer(self) -> None:
        result, _meta = assess_answerability(
            question="问题",
            candidates=[{"candidate_id": "known", "evidence_tier": "approved_knowledge", "text": "相似但不回答"}],
            call_fn=lambda _context: ({
                "answerability": "direct",
                "answer_text": "不应采信",
                "selected_candidate_ids": ["known"],
                "missing_information": "",
                "clarifying_question": "",
            }, {"llm_mode": "remote_fallback"}),
        )
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["selected_candidate_ids"], [])

    def test_age_range_no_answer_becomes_a_specific_clarification(self) -> None:
        result, _meta = assess_answerability(
            question="抗癫痫药物的使用年龄范畴",
            candidates=[{
                "candidate_id": "weak-approved",
                "evidence_tier": "approved_knowledge",
                "text": "年龄是心血管风险因素",
            }],
            call_fn=lambda _context: ({
                "answerability": "none",
                "answer_text": "",
                "selected_candidate_ids": [],
                "missing_information": "未提供统一年龄范围",
                "clarifying_question": "",
            }, {"llm_mode": "remote"}),
        )
        self.assertEqual("needs_clarification", result["answerability"])
        self.assertIn("具体抗癫痫药物", result["clarifying_question"])
        self.assertEqual([], result["selected_candidate_ids"])

    def test_default_agent_source_runs_derive_only_from_readable_distilled_docs(self) -> None:
        from app.services import default_agent_kb_scope_service as scope_service

        def fake_fetch_all(_conn, sql, _params=()):
            if "SELECT doc_id,source_channel" in sql:
                return [
                    {"doc_id": "ordinary", "source_channel": "library_upload"},
                    {"doc_id": "distilled-readable", "source_channel": "distillation"},
                ]
            if "FROM distilled_document_versions" in sql:
                return [
                    {"version_id": "version-readable", "run_id": "run-readable"},
                    {"version_id": "version-unreadable", "run_id": "run-unreadable"},
                ]
            return []

        with patch.object(
            scope_service,
            "resolve_default_agent_kb_doc_ids",
            return_value=(["ordinary", "distilled-readable"], {"mode": "all_readable_formal_kb"}),
        ), patch.object(scope_service, "fetch_all", side_effect=fake_fetch_all), patch(
            "app.services.document_distillation_lifecycle_service.projected_kb_doc_id",
            side_effect=lambda version_id: {
                "version-readable": "distilled-readable",
                "version-unreadable": "distilled-unreadable",
            }[version_id],
        ):
            scope, summary = scope_service.resolve_default_agent_retrieval_scope(
                object(), user_id="low-privilege", is_admin=False
            )
        self.assertEqual(scope["ordinary_kb_doc_ids"], ["ordinary"])
        self.assertEqual(scope["distilled_kb_doc_ids"], ["distilled-readable"])
        self.assertEqual(scope["document_source_run_ids"], ["run-readable"])
        self.assertEqual(summary["source_run_count"], 1)


if __name__ == "__main__":
    unittest.main()
