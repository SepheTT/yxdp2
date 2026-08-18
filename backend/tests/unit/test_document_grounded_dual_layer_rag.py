from __future__ import annotations

import unittest
from unittest.mock import patch

from app.services.document_dual_layer_rag_service import (
    DocumentRagGenerationError,
    _json_answerability_retry_call,
    _normalize_hit,
    assess_answerability,
    keep_retrieval_order,
    retrieve_dual_layer_candidates,
    run_dual_layer_rag,
)
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    RetrievedContextBundle,
)


AUTH = AuthorizationContext(kind="user_chat", actor_user_id="user-1")


def _bundle(
    candidates: list[dict],
    *,
    parent_contexts: tuple[dict, ...] = (),
) -> RetrievedContextBundle:
    return RetrievedContextBundle(
        candidates=tuple(candidates),
        parent_contexts=parent_contexts,
        resolved_scope=None,
        trace={
            "retrieval_contract_version": "document_retrieval_gateway/v3",
            "authorization_scope_hash": "sha256:test",
            "provider": {"provider": "hybrid", "document_source": {}},
        },
        receipt={"contract_version": "document_retrieval_receipt/v1"},
        limitations=(),
    )


def _stable_rerank(_query, documents, *, top_k, text_key, score_key):
    return [
        {**document, score_key: 0.9 - index * 0.1}
        for index, document in enumerate(documents[:top_k])
        if document.get(text_key)
    ]


class DocumentGroundedDualLayerRagTests(unittest.TestCase):
    def test_keep_retrieval_order_skips_cross_encoder_scoring(self) -> None:
        documents = [
            {"candidate_id": "first", "_rerank_text": "第一条"},
            {"candidate_id": "second", "_rerank_text": "第二条"},
        ]

        ranked = keep_retrieval_order(
            "问题",
            documents,
            top_k=1,
            text_key="_rerank_text",
            score_key="_rerank_score",
        )

        self.assertEqual([item["candidate_id"] for item in ranked], ["first"])
        self.assertNotIn("_rerank_score", ranked[0])

    def test_retrieval_order_path_preserves_gateway_order_and_honest_telemetry(self) -> None:
        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(
                [
                    {
                        "chunk_id": "first",
                        "doc_id": "doc-1",
                        "retrieval_tier": "canonical",
                        "text": "第一条",
                    },
                    {
                        "chunk_id": "second",
                        "doc_id": "doc-1",
                        "retrieval_tier": "canonical",
                        "text": "第二条",
                    },
                ]
            ),
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="问题",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                top_k=2,
                rerank_fn=keep_retrieval_order,
                authorization_context=AUTH,
            )

        self.assertEqual([item["chunk_id"] for item in candidates], ["first", "second"])
        self.assertFalse(meta["reranker_applied"])
        self.assertTrue(
            all("reranker" not in item["retrieval_scores"] for item in candidates)
        )

    @patch("app.services.document_dual_layer_rag_service.resolve_task_model", return_value="qwen3.6-27b")
    @patch("app.services.document_dual_layer_rag_service.get_llm_client")
    def test_json_retry_transport_does_not_send_internal_marker(
        self,
        mock_get_client,
        _mock_resolve,
    ) -> None:
        mock_get_client.return_value.call_structured.return_value = ({}, {})

        _json_answerability_retry_call(
            {
                "question": "问题",
                "candidates": [],
            }
        )

        kwargs = mock_get_client.return_value.call_structured.call_args.kwargs
        self.assertIsNone(kwargs["response_json_schema"])

    def test_normalize_preserves_exact_gateway_candidate_identity(self) -> None:
        first = _normalize_hit(
            {
                "chunk_id": "chunk-1",
                "doc_id": "doc-1",
                "text": "正文",
                "exact_evidence_scope": {
                    "doc_id": "doc-1",
                    "retrieval_tier": "canonical",
                    "active_parse_run_id": "run-1",
                    "active_projection_id": "projection-1",
                },
            },
            tier="source_document",
        )
        second = _normalize_hit(
            {
                "chunk_id": "chunk-1",
                "doc_id": "doc-1",
                "text": "正文",
                "exact_evidence_scope": {
                    "doc_id": "doc-1",
                    "retrieval_tier": "canonical",
                    "active_parse_run_id": "run-2",
                    "active_projection_id": "projection-2",
                },
            },
            tier="source_document",
        )

        self.assertNotEqual(first["candidate_id"], second["candidate_id"])
        self.assertEqual(first["exact_evidence_scope"]["active_parse_run_id"], "run-1")

    def test_retrieval_keeps_tiers_and_reranks_with_document_title(self) -> None:
        captured: dict = {}

        def rerank(_query, documents, *, top_k, text_key, score_key):
            captured["documents"] = documents
            captured["text_key"] = text_key
            return [{**documents[0], score_key: 0.95}]

        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(
                [
                    {
                        "chunk_id": "seed-1",
                        "doc_id": "seed-doc",
                        "doc_title": "Case 平台样板参考依据",
                        "retrieval_tier": "seed",
                        "text": "用药分析、用药教育、病历质控。",
                    },
                    {
                        "chunk_id": "source-1",
                        "doc_id": "doc-1",
                        "doc_title": "组织制度",
                        "retrieval_tier": "canonical",
                        "text": "办理时限为五个工作日。",
                    },
                ]
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service._hydrate_approved_source_refs"
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="Case 平台样板参考依据列出哪些任务？",
                scope={"ordinary_kb_doc_ids": ["seed-doc", "doc-1"]},
                rerank_fn=rerank,
                authorization_context=AUTH,
            )

        self.assertEqual(captured["text_key"], "_rerank_text")
        self.assertIn("Case 平台样板参考依据", captured["documents"][0]["_rerank_text"])
        self.assertNotIn("_rerank_text", candidates[0])
        self.assertEqual(candidates[0]["evidence_tier"], "approved_knowledge")
        self.assertTrue(meta["reranker_applied"])

    def test_retrieval_attaches_one_context_only_window_per_parent(self) -> None:
        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(
                [
                    {
                        "chunk_id": "new-addresses",
                        "doc_id": "doc-1",
                        "doc_title": "接口文档",
                        "retrieval_tier": "canonical",
                        "semantic_parent_id": "parent-1",
                        "text": "新机房地址列表",
                    },
                    {
                        "chunk_id": "old-addresses",
                        "doc_id": "doc-1",
                        "doc_title": "接口文档",
                        "retrieval_tier": "canonical",
                        "semantic_parent_id": "parent-1",
                        "text": "老机房地址列表",
                    },
                ],
                parent_contexts=(
                    {
                        "semantic_parent_id": "parent-1",
                        "context_text": "接口地址（老机房） 老地址 接口地址（新机房） 新地址",
                        "context_truncated": False,
                        "context_is_evidence": False,
                    },
                ),
            ),
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="新机房地址",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                rerank_fn=_stable_rerank,
                authorization_context=AUTH,
            )

        self.assertEqual(candidates[0]["text"], "新机房地址列表")
        self.assertEqual(
            candidates[0]["parent_context"]["text"],
            "接口地址（老机房） 老地址 接口地址（新机房） 新地址",
        )
        self.assertFalse(candidates[0]["parent_context"]["context_is_evidence"])
        self.assertNotIn("parent_context", candidates[1])
        self.assertEqual(meta["parent_context_count"], 1)
        self.assertEqual(meta["model_parent_context_count"], 1)

    def test_retrieval_does_not_attach_source_context_to_approved_candidate(self) -> None:
        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(
                [
                    {
                        "chunk_id": "approved-1",
                        "doc_id": "doc-1",
                        "doc_title": "已审核知识",
                        "retrieval_tier": "approved_derived",
                        "semantic_parent_id": "parent-1",
                        "text": "已审核结论",
                    },
                ],
                parent_contexts=(
                    {
                        "semantic_parent_id": "parent-1",
                        "context_text": "未审核原文上下文",
                        "context_truncated": False,
                        "context_is_evidence": False,
                    },
                ),
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service._hydrate_approved_source_refs"
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="结论",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                rerank_fn=_stable_rerank,
                authorization_context=AUTH,
            )

        self.assertNotIn("parent_context", candidates[0])
        self.assertEqual(meta["parent_context_count"], 1)
        self.assertEqual(meta["model_parent_context_count"], 0)

    def test_answer_generation_keeps_only_returned_candidate_ids(self) -> None:
        candidates = [
            {
                "candidate_id": "candidate-1",
                "evidence_tier": "source_document",
                "doc_title": "指南",
                "page_no": 1,
                "source_type": "paragraph",
                "section_path": [],
                "text": "答案材料",
            }
        ]
        result, _ = assess_answerability(
            question="问题",
            candidates=candidates,
            call_fn=lambda _context: (
                {
                    "answerability": "direct",
                    "answer_text": "自然回答",
                    "selected_candidate_ids": ["unknown", "candidate-1"],
                    "missing_information": "",
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(result["selected_candidate_ids"], ["candidate-1"])
        self.assertEqual(result["answer_text"], "自然回答")

    def test_answer_generation_receives_bounded_parent_context(self) -> None:
        captured: dict = {}

        def generate(context):
            captured.update(context)
            return (
                {
                    "answerability": "direct",
                    "answer_text": "新地址。",
                    "selected_candidate_ids": ["candidate-1"],
                    "missing_information": "",
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        assess_answerability(
            question="新机房地址是什么？",
            candidates=[
                {
                    "candidate_id": "candidate-1",
                    "evidence_tier": "source_document",
                    "text": "新地址。",
                    "parent_context": {
                        "text": "老机房：旧地址。新机房：新地址。",
                        "context_is_evidence": False,
                        "context_truncated": False,
                    },
                }
            ],
            call_fn=generate,
        )

        self.assertEqual(
            captured["candidates"][0]["parent_context"]["text"],
            "老机房：旧地址。新机房：新地址。",
        )

    def test_generation_failure_is_not_rewritten_as_document_miss(self) -> None:
        calls = 0

        def fail(_context):
            nonlocal calls
            calls += 1
            raise RuntimeError("provider down")

        with self.assertRaisesRegex(DocumentRagGenerationError, "document_answer_generation_failed"):
            assess_answerability(
                question="问题",
                candidates=[
                    {
                        "candidate_id": "candidate-1",
                        "evidence_tier": "source_document",
                        "text": "材料",
                    }
                ],
                call_fn=fail,
            )
        self.assertEqual(calls, 2)

    def test_answer_generation_retries_once_with_smaller_evidence_window(self) -> None:
        contexts: list[dict] = []

        def generate(context):
            contexts.append(context)
            if len(contexts) == 1:
                return (
                    {
                        "answerability": "none",
                        "answer_text": "",
                        "selected_candidate_ids": [],
                        "missing_information": "",
                        "clarifying_question": "",
                    },
                    {"llm_mode": "remote_fallback", "validation_error": "invalid json"},
                )
            return (
                {
                    "answerability": "direct",
                    "answer_text": "降载后生成成功。",
                    "selected_candidate_ids": ["candidate-4", "candidate-5"],
                    "missing_information": "",
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        candidates = [
            {
                "candidate_id": f"candidate-{index}",
                "evidence_tier": "source_document",
                "text": str(index) * 2000,
                **(
                    {
                        "parent_context": {
                            "text": "父" * 2000,
                            "context_is_evidence": False,
                            "context_truncated": True,
                        }
                    }
                    if index == 1
                    else {}
                ),
            }
            for index in range(1, 11)
        ]

        result, meta = assess_answerability(
            question="问题",
            candidates=candidates,
            call_fn=generate,
        )

        self.assertEqual(len(contexts), 2)
        self.assertEqual(len(contexts[0]["candidates"]), 8)
        self.assertEqual(len(contexts[0]["candidates"][0]["text"]), 1200)
        self.assertEqual(
            len(contexts[0]["candidates"][0]["parent_context"]["text"]),
            1200,
        )
        self.assertEqual(len(contexts[1]["candidates"]), 4)
        self.assertEqual(len(contexts[1]["candidates"][0]["text"]), 800)
        self.assertNotIn("_structured_transport", contexts[0])
        self.assertNotIn("_structured_transport", contexts[1])
        self.assertEqual(
            len(contexts[1]["candidates"][0]["parent_context"]["text"]),
            800,
        )
        self.assertEqual(result["selected_candidate_ids"], ["candidate-4"])
        self.assertEqual(meta["structured_retry_count"], 1)
        self.assertEqual(
            meta["structured_attempt_modes"],
            ["remote_fallback", "remote"],
        )

    def test_source_only_direct_answer_is_a_normal_answer(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "制度规定办理时限为五个工作日。",
        }
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(
                [candidate],
                {"retrieval_mode": "hybrid", "reranker_applied": True},
            ),
        ):
            result = run_dual_layer_rag(
                object(),
                question="办理时限多久？",
                scope={},
                answerability_call=lambda _context: (
                    {
                        "answerability": "direct",
                        "answer_text": "办理时限为五个工作日。",
                        "selected_candidate_ids": ["candidate-1"],
                        "missing_information": "",
                        "clarifying_question": "",
                    },
                    {"llm_mode": "remote"},
                ),
                authorization_context=AUTH,
            )

        self.assertEqual(result["answer_status"], "answered")
        self.assertEqual(result["evidence_tier"], "source_document")
        self.assertEqual(result["answer_text"], "办理时限为五个工作日。")


if __name__ == "__main__":
    unittest.main()
