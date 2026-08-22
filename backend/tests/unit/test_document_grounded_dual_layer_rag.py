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
    candidate_groups: tuple[dict, ...] = (),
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
        candidate_groups=candidate_groups,
    )


def _stable_rerank(_query, documents, *, top_k, text_key, score_key):
    return [
        {**document, score_key: 0.9 - index * 0.1}
        for index, document in enumerate(documents[:top_k])
        if document.get(text_key)
    ]


class DocumentGroundedDualLayerRagTests(unittest.TestCase):
    def test_interactive_request_skips_cold_reranker_and_marks_degraded(self) -> None:
        with (
            patch(
                "app.services.document_dual_layer_rag_service.search_documents",
                return_value=_bundle([
                    {
                        "chunk_id": "cold-skip",
                        "doc_id": "doc-1",
                        "retrieval_tier": "canonical",
                        "text": "儿童流感证据",
                    }
                ]),
            ),
            patch(
                "app.services.document_dual_layer_rag_service.get_reranker_status",
                return_value={"enabled": True},
            ),
            patch(
                "app.services.document_dual_layer_rag_service.is_reranker_ready_in_process",
                return_value=False,
            ),
            patch("app.retrieval.reranker._get_reranker") as lazy_loader,
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(), query="儿童流感", scope={"ordinary_kb_doc_ids": ["doc-1"]},
                top_k=1, authorization_context=AUTH, require_preloaded_reranker=True,
            )

        self.assertEqual([item["chunk_id"] for item in candidates], ["cold-skip"])
        self.assertEqual(meta["retrieval_status"], "degraded")
        self.assertEqual(meta["reranker_skipped_reason"], "not_ready")
        self.assertFalse(meta["reranker_loaded_before"])
        self.assertFalse(meta["reranker_applied"])
        lazy_loader.assert_not_called()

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

    def test_dual_layer_reranks_unit_text_then_expands_all_ordered_atoms(self) -> None:
        atoms = [
            {
                "chunk_id": "heading",
                "doc_id": "doc-1",
                "doc_title": "指南",
                "retrieval_tier": "canonical",
                "text": "2.2.1 消化性溃疡",
            },
            {
                "chunk_id": "recommendation",
                "doc_id": "doc-1",
                "doc_title": "指南",
                "retrieval_tier": "canonical",
                "text": "【优化建议】通常口服常规剂量 PPIs，每日 1 次。",
            },
            {
                "chunk_id": "strength",
                "doc_id": "doc-1",
                "doc_title": "指南",
                "retrieval_tier": "canonical",
                "text": "推荐强度：强推荐",
            },
        ]
        group = {
            "retrieval_match": {
                "search_unit_id": "unit-1",
                "unit_kind": "recommendation",
                "search_text": "消化性溃疡的 PPI 优化建议为每日一次，推荐强度为强推荐。",
                "score": 0.8,
            },
            "evidence_atoms": atoms,
        }
        seen_inputs: list[list[dict]] = []

        def strict_group_rerank(_query, documents, *, top_k, text_key, score_key):
            seen_inputs.append(documents)
            self.assertEqual(len(documents), 1)
            self.assertIn("推荐强度为强推荐", documents[0][text_key])
            self.assertNotEqual(documents[0][text_key], atoms[0]["text"])
            return [{**documents[0], score_key: 0.97}][:top_k]

        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(atoms, candidate_groups=(group,)),
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="消化性溃疡 PPI 推荐强度",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                top_k=1,
                rerank_fn=strict_group_rerank,
                authorization_context=AUTH,
            )

        self.assertEqual(len(seen_inputs), 1)
        self.assertEqual(
            [item["chunk_id"] for item in candidates],
            ["heading", "recommendation", "strength"],
        )
        self.assertEqual(meta["reranker_group_count"], 1)
        self.assertEqual(meta["expanded_evidence_count"], 3)
        self.assertTrue(all(item["_rerank_score"] == 0.97 for item in candidates))

    def test_retrieval_forwards_deadline_and_semantic_mode_to_gateway(self) -> None:
        calls: list[dict] = []

        def strict_search(
            _conn,
            *,
            query,
            authorization_context,
            requested_scope,
            candidate_budget,
            context_token_budget,
            deadline_monotonic,
            query_vector,
            query_embedding_status,
            query_embedding_trace,
            semantic_enabled,
        ):
            calls.append({
                "query": query,
                "authorization_context": authorization_context,
                "requested_scope": requested_scope,
                "candidate_budget": candidate_budget,
                "context_token_budget": context_token_budget,
                "deadline_monotonic": deadline_monotonic,
                "query_vector": query_vector,
                "query_embedding_status": query_embedding_status,
                "query_embedding_trace": query_embedding_trace,
                "semantic_enabled": semantic_enabled,
            })
            return _bundle([])

        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            side_effect=strict_search,
        ):
            retrieve_dual_layer_candidates(
                object(),
                query="首轮",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
            )
            retrieve_dual_layer_candidates(
                object(),
                query="救援",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
                deadline_monotonic=123.0,
                semantic_enabled=False,
            )

        self.assertIsNone(calls[0]["deadline_monotonic"])
        self.assertTrue(calls[0]["semantic_enabled"])
        self.assertEqual(calls[1]["deadline_monotonic"], 123.0)
        self.assertFalse(calls[1]["semantic_enabled"])

    def test_retrieval_meta_preserves_safe_query_embedding_diagnostics(self) -> None:
        trace = {
            "attempts": [
                {
                    "attempt": 1,
                    "status": "timeout",
                    "timeout_ms": 1200.0,
                    "elapsed_ms": 1201.4,
                }
            ],
            "attempt_count": 1,
            "status": "timeout",
            "elapsed_ms": 1201.4,
        }
        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle([]),
        ):
            _candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="儿童流感",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
                query_embedding_status="timeout",
                query_embedding_trace=trace,
            )

        self.assertEqual(meta["query_embedding_status"], "timeout")
        self.assertEqual(meta["query_embedding_trace"], trace)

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
            question="答案材料是什么？",
            candidates=candidates,
            call_fn=lambda _context: (
                {
                    "question_targets": ["答案材料"],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [{
                        "text": "自然回答",
                        "target_text": "答案材料",
                        "supports": [
                            {"candidate_id": "unknown", "exact_quote": "答案材料", "evidence_subject": "答案材料", "target_relation": "same_target"},
                            {"candidate_id": "candidate-1", "exact_quote": "答案材料", "evidence_subject": "答案材料", "target_relation": "same_target"},
                        ],
                    }],
                    "unresolved_claims": [],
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
                    "question_targets": ["新机房"],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [{
                        "text": "新地址。",
                        "target_text": "新机房",
                        "supports": [{"candidate_id": "candidate-1", "exact_quote": "新机房：新地址。", "evidence_subject": "新机房", "target_relation": "same_target"}],
                    }],
                    "unresolved_claims": [],
                },
                {"llm_mode": "remote"},
            )

        assess_answerability(
            question="新机房地址是什么？",
            candidates=[
                {
                    "candidate_id": "candidate-1",
                    "evidence_tier": "source_document",
                    "text": "新机房：新地址。",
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
        self.assertEqual(
            set(captured),
            {"source_kind", "source_id", "question", "candidates"},
        )
        self.assertNotIn("模型通用知识", str(captured))

    def test_answerability_window_never_splits_a_retrieval_group(self) -> None:
        captured: dict = {}
        candidates = [
            {
                "candidate_id": f"singleton-{index}",
                "evidence_tier": "source_document",
                "text": f"独立证据 {index}",
            }
            for index in range(6)
        ] + [
            {
                "candidate_id": f"member-{index}",
                "evidence_tier": "source_document",
                "retrieval_group_id": "table-row-unit",
                "text": f"同一表格检索单元成员 {index}",
            }
            for index in range(3)
        ]

        def generate(context):
            captured.update(context)
            return ({
                "question_targets": [],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"})

        _, meta = assess_answerability(
            question="问题",
            candidates=candidates,
            call_fn=generate,
            allow_retry=False,
        )

        self.assertEqual(
            [item["candidate_id"] for item in captured["candidates"]],
            [f"singleton-{index}" for index in range(6)]
            + [f"member-{index}" for index in range(3)],
        )
        self.assertEqual(meta["visible_candidate_count"], 9)
        self.assertEqual(meta["visible_group_count"], 7)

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
                        "question_targets": ["444"],
                        "retrieval_focus_terms": [],
                        "disposition_hint": "none",
                        "clarifying_question": "",
                        "resolved_claims": [],
                        "unresolved_claims": [],
                    },
                    {"llm_mode": "remote_fallback", "validation_error": "invalid json"},
                )
            return (
                {
                    "question_targets": ["444"],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [{
                        "text": "降载后生成成功。",
                        "target_text": "444",
                        "supports": [
                            {"candidate_id": "candidate-4", "exact_quote": "444", "evidence_subject": "444", "target_relation": "same_target"},
                            {"candidate_id": "candidate-5", "exact_quote": "444", "evidence_subject": "444", "target_relation": "same_target"},
                        ],
                    }],
                    "unresolved_claims": [],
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
            question="444 是什么？",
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
                        "question_targets": ["办理时限"],
                        "retrieval_focus_terms": [],
                        "disposition_hint": "none",
                        "clarifying_question": "",
                        "resolved_claims": [{
                            "text": "办理时限为五个工作日。",
                            "target_text": "办理时限",
                            "supports": [{"candidate_id": "candidate-1", "exact_quote": "办理时限为五个工作日", "evidence_subject": "办理时限", "target_relation": "same_target"}],
                        }],
                        "unresolved_claims": [],
                    },
                    {"llm_mode": "remote"},
                ),
                authorization_context=AUTH,
            )

        self.assertEqual(result["answer_status"], "answered")
        self.assertEqual(result["evidence_tier"], "source_document")
        self.assertEqual(result["answer_text"], "办理时限为五个工作日。")

    def test_compound_connector_cannot_be_mislabeled_as_same_target(self) -> None:
        result, _ = assess_answerability(
            question="头孢他啶如何给药？",
            candidates=[{
                "candidate_id": "compound",
                "evidence_tier": "source_document",
                "text": "头孢他啶-阿维巴坦推荐剂量为 2.5 g。",
            }],
            call_fn=lambda _context: ({
                "question_targets": ["头孢他啶"],
                "retrieval_focus_terms": ["头孢他啶"],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "text": "推荐剂量为 2.5 g。",
                    "target_text": "头孢他啶",
                    "supports": [{
                        "candidate_id": "compound",
                        "exact_quote": "头孢他啶-阿维巴坦推荐剂量为 2.5 g。",
                        "evidence_subject": "头孢他啶",
                        "target_relation": "same_target",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["selected_candidate_ids"], [])
        self.assertEqual(result["object_relation_counts"]["related_other"], 1)

    def test_ordered_table_fields_expand_to_one_literal_source_span(self) -> None:
        source = (
            "年龄: >15~23 kg；治疗 > 剂量: 45 mg/次；治疗 > 次数: 2次/d；"
            "治疗 > 推荐疗程: 5 d；预防 > 剂量: 45 mg/次；预防 > 次数: 1次/d；"
            "药物 > 名称: 奥司他韦"
        )
        result, _ = assess_answerability(
            question="18 kg儿童使用奥司他韦的治疗剂量是什么？",
            candidates=[{
                "candidate_id": "dose-row",
                "evidence_tier": "source_document",
                "text": source,
            }],
            call_fn=lambda _context: ({
                "question_targets": ["奥司他韦"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "text": "18 kg儿童每次使用45 mg奥司他韦。",
                    "target_text": "奥司他韦",
                    "supports": [{
                        "candidate_id": "dose-row",
                        "exact_quote": "年龄: >15~23 kg；治疗 > 剂量: 45 mg/次；药物 > 名称: 奥司他韦",
                        "evidence_subject": "奥司他韦",
                        "target_relation": "same_target",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(result["selected_candidate_ids"], ["dose-row"])
        self.assertEqual(result["resolved_claims"][0]["supports"][0]["exact_quote"], source)

    def test_host_semantic_fallback_accepts_only_literal_claim_target(self) -> None:
        question = "哪些对象A属于高风险人群？"
        result, _ = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1",
                "question_span": question,
                "origin": "host_semantic_fallback",
                "fact_targets": [],
                "retrieval_terms": ["对象A", "高风险人群"],
                "source_constraints": [],
                "hard_constraints": [],
                "requested_dimensions": [],
            }]},
            candidates=[{
                "candidate_id": "fallback-evidence",
                "evidence_tier": "source_document",
                "text": "对象A高风险人群包括子类甲。",
            }],
            call_fn=lambda _context: ({
                "question_targets": [],
                "retrieval_focus_terms": ["对象A"],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1",
                    "text": "对象A的高风险人群包括子类甲。",
                    "question_span": question,
                    "target_text": "对象A",
                    "answered_dimensions": [],
                    "supports": [{
                        "candidate_id": "fallback-evidence",
                        "exact_quote": "对象A高风险人群包括子类甲。",
                        "fact_subject": "对象A",
                        "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(result["resolved_claims"][0]["fact_targets"], ["对象A"])

    def test_structurally_valid_unit_omission_gets_one_focused_retry(self) -> None:
        contexts: list[dict] = []

        def answer(context):
            contexts.append(context)
            common = {
                "question_targets": ["指标A"],
                "retrieval_focus_terms": ["指标A", "阈值"],
                "disposition_hint": "none",
                "clarifying_question": "",
            }
            if len(contexts) == 1:
                return ({
                    **common,
                    "resolved_claims": [],
                    "unresolved_claims": [{
                        "unit_id": "unit_1",
                        "text": "尚未回答",
                        "question_span": "指标A的阈值是什么？",
                        "reason": "未选择候选",
                    }],
                }, {"llm_mode": "remote"})
            return ({
                **common,
                "resolved_claims": [{
                    "unit_id": "unit_1",
                    "text": "指标A阈值为13。",
                    "question_span": "指标A的阈值是什么？",
                    "target_text": "指标A",
                    "answered_dimensions": ["阈值"],
                    "supports": [{
                        "candidate_id": "threshold",
                        "exact_quote": "指标A阈值为13。",
                        "fact_subject": "指标A",
                        "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"})

        result, meta = assess_answerability(
            question="指标A的阈值是什么？",
            question_plan={"units": [{
                "unit_id": "unit_1",
                "question_span": "指标A的阈值是什么？",
                "fact_targets": ["指标A"],
                "requested_dimensions": ["阈值"],
                "source_constraints": [],
                "hard_constraints": [],
            }]},
            candidates=[{
                "candidate_id": "threshold",
                "evidence_tier": "source_document",
                "text": "指标A阈值为13。",
            }],
            call_fn=answer,
            retry_call_fn=lambda _context: self.fail(
                "semantic retry must retain the primary structured call"
            ),
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(meta["answerability_call_count"], 2)
        self.assertEqual(
            contexts[1]["retry_feedback"]["reason"],
            "host_unit_coverage_incomplete",
        )

    def test_related_other_auxiliary_claim_does_not_downgrade_direct_support(self) -> None:
        result, _ = assess_answerability(
            question="能否联合使用抗IFV药物治疗儿童流感？",
            candidates=[
                {
                    "candidate_id": "recommendation-8",
                    "evidence_tier": "source_document",
                    "text": "推荐意见 8: 不推荐联合使用抗 IFV 药物治疗儿童流感(1A)。",
                },
                {
                    "candidate_id": "background",
                    "evidence_tier": "source_document",
                    "text": "奥司他韦联合扎那米韦未显示较单用 NAIs 有更好疗效。",
                },
            ],
            call_fn=lambda _context: (
                {
                    "question_targets": ["抗IFV药物"],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [
                        {
                            "text": "不推荐联合使用抗IFV药物治疗儿童流感。",
                            "question_span": "能否联合使用抗IFV药物治疗儿童流感",
                            "target_text": "抗IFV药物",
                            "supports": [{
                                "candidate_id": "recommendation-8",
                                "exact_quote": "推荐意见 8: 不推荐联合使用抗 IFV 药物治疗儿童流感(1A)。",
                                "evidence_subject": "抗 IFV 药物",
                                "target_relation": "same_target",
                            }],
                        },
                        {
                            "text": "其他联合方案未显示更好疗效。",
                            "question_span": "能否联合使用抗IFV药物治疗儿童流感",
                            "target_text": "抗IFV药物",
                            "supports": [{
                                "candidate_id": "background",
                                "exact_quote": "奥司他韦联合扎那米韦未显示较单用 NAIs 有更好疗效。",
                                "evidence_subject": "奥司他韦联合扎那米韦",
                                "target_relation": "related_other",
                            }],
                        },
                    ],
                    "unresolved_claims": [],
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(
            result["answer_text"],
            "不推荐联合使用抗IFV药物治疗儿童流感。",
        )
        self.assertEqual(result["unresolved_claims"], [])
        self.assertEqual(result["selected_candidate_ids"], ["recommendation-8"])
        self.assertEqual(result["object_relation_counts"]["related_other"], 1)

    def test_distinct_unanswered_question_unit_keeps_answer_partial(self) -> None:
        result, _ = assess_answerability(
            question="抗IFV药物对儿童流感和妊娠期流感分别怎么用？",
            candidates=[
                {
                    "candidate_id": "child-guidance",
                    "evidence_tier": "source_document",
                    "text": "抗 IFV 药物用于儿童流感时应尽早给药。",
                },
                {
                    "candidate_id": "other-population",
                    "evidence_tier": "source_document",
                    "text": "抗 IFV 药物用于老年流感患者时需评估肾功能。",
                },
            ],
            call_fn=lambda _context: (
                {
                    "question_targets": ["抗IFV药物"],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [
                        {
                            "text": "儿童流感应尽早使用抗IFV药物。",
                            "question_span": "儿童流感",
                            "target_text": "抗IFV药物",
                            "supports": [{
                                "candidate_id": "child-guidance",
                                "exact_quote": "抗 IFV 药物用于儿童流感时应尽早给药。",
                                "evidence_subject": "抗 IFV 药物",
                                "target_relation": "same_target",
                            }],
                        },
                        {
                            "text": "妊娠期流感需评估肾功能。",
                            "question_span": "妊娠期流感",
                            "target_text": "抗IFV药物",
                            "supports": [{
                                "candidate_id": "other-population",
                                "exact_quote": "抗 IFV 药物用于老年流感患者时需评估肾功能。",
                                "evidence_subject": "老年流感患者",
                                "target_relation": "related_other",
                            }],
                        },
                    ],
                    "unresolved_claims": [],
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(result["answerability"], "partial")
        self.assertEqual(result["answer_text"], "儿童流感应尽早使用抗IFV药物。")
        self.assertEqual(result["selected_candidate_ids"], ["child-guidance"])
        self.assertEqual(result["unresolved_claims"][0]["question_span"], "妊娠期流感")

    def test_model_relation_blocks_non_connector_cross_domain_mismatches(self) -> None:
        cases = [
            ("Model 3 的续航？", "Model 3", "Model 3 Performance 续航为 623 km。", "Model 3 Performance"),
            ("PM2.5 的限值？", "PM2.5", "PM10 的日均限值为 150。", "PM10"),
        ]
        for question, target, quote, subject in cases:
            with self.subTest(question=question):
                result, _ = assess_answerability(
                    question=question,
                    candidates=[{"candidate_id": "other", "evidence_tier": "source_document", "text": quote}],
                    call_fn=lambda _context, target=target, quote=quote, subject=subject: ({
                        "question_targets": [target],
                        "retrieval_focus_terms": [target],
                        "disposition_hint": "none",
                        "clarifying_question": "",
                        "resolved_claims": [{
                            "text": quote,
                            "target_text": target,
                            "supports": [{
                                "candidate_id": "other",
                                "exact_quote": quote,
                                "evidence_subject": subject,
                                "target_relation": "related_other",
                            }],
                        }],
                        "unresolved_claims": [],
                    }, {"llm_mode": "remote"}),
                )
                self.assertEqual(result["answerability"], "none")

    def test_same_target_modifier_stays_in_quote_without_changing_subject(self) -> None:
        result, _ = assess_answerability(
            question="Model 3 的保修期？",
            candidates=[{
                "candidate_id": "modifier",
                "evidence_tier": "source_document",
                "text": "全新款 Model 3 的整车保修期为 4 年。",
            }],
            call_fn=lambda _context: ({
                "question_targets": ["Model 3"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "text": "整车保修期为 4 年。",
                    "target_text": "Model 3",
                    "supports": [{
                        "candidate_id": "modifier",
                        "exact_quote": "全新款 Model 3 的整车保修期为 4 年。",
                        "evidence_subject": "Model 3",
                        "target_relation": "same_target",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(result["selected_candidate_ids"], ["modifier"])

    def test_same_target_accepts_cjk_ascii_layout_spaces_without_rewriting_quote(self) -> None:
        quote = "推荐意见 8: 不推荐联合使用抗 IFV 药物治疗儿童流感(1A)。"
        result, _ = assess_answerability(
            question="能否联合使用抗IFV药物治疗儿童流感？",
            candidates=[{
                "candidate_id": "recommendation-8",
                "evidence_tier": "source_document",
                "text": quote,
            }],
            call_fn=lambda _context: ({
                "question_targets": ["抗IFV药物", "儿童流感"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "text": "不推荐联合使用抗IFV药物治疗儿童流感。",
                    "target_text": "抗IFV药物",
                    "supports": [{
                        "candidate_id": "recommendation-8",
                        "exact_quote": quote,
                        "evidence_subject": "抗 IFV 药物",
                        "target_relation": "same_target",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(result["selected_candidate_ids"], ["recommendation-8"])
        self.assertEqual(result["resolved_claims"][0]["supports"][0]["exact_quote"], quote)

    def test_layout_normalization_does_not_merge_distinct_medical_targets(self) -> None:
        cases = [
            ("儿童流感", "成人流感"),
            ("抗IFV药物", "抗 IFV 联合制剂"),
            ("抗IFV药物", "奥司他韦"),
        ]
        for target, subject in cases:
            with self.subTest(target=target, subject=subject):
                quote = f"{subject}可用于治疗。"
                result, _ = assess_answerability(
                    question=f"{target}如何治疗？",
                    candidates=[{
                        "candidate_id": "different-target",
                        "evidence_tier": "source_document",
                        "text": quote,
                    }],
                    call_fn=lambda _context, target=target, subject=subject, quote=quote: ({
                        "question_targets": [target],
                        "retrieval_focus_terms": [],
                        "disposition_hint": "none",
                        "clarifying_question": "",
                        "resolved_claims": [{
                            "text": "可用于治疗。",
                            "target_text": target,
                            "supports": [{
                                "candidate_id": "different-target",
                                "exact_quote": quote,
                                "evidence_subject": subject,
                                "target_relation": "same_target",
                            }],
                        }],
                        "unresolved_claims": [],
                    }, {"llm_mode": "remote"}),
                )
                self.assertEqual(result["answerability"], "none")

    def test_one_lexical_rescue_appends_without_replacing_initial_candidates(self) -> None:
        initial = {"candidate_id": "compound", "evidence_tier": "source_document", "text": "头孢他啶-阿维巴坦剂量。"}
        rescued = {"candidate_id": "single", "evidence_tier": "source_document", "text": "头孢他啶在 CRRT 时推荐 2 g。"}
        retrieval_calls: list[dict] = []

        def retrieve(_conn, **kwargs):
            retrieval_calls.append(kwargs)
            return (
                ([initial] if len(retrieval_calls) == 1 else [rescued]),
                {"retrieval_mode": "lexical_only", "reranker_applied": False},
            )

        answer_contexts: list[dict] = []

        def answer(context):
            answer_contexts.append(context)
            candidate_ids = [item["candidate_id"] for item in context["candidates"]]
            common = {
                "question_targets": ["头孢他啶"],
                "retrieval_focus_terms": ["头孢他啶", "CRRT", "剂量"],
                "disposition_hint": "none",
                "clarifying_question": "",
                "unresolved_claims": [],
            }
            if "single" not in candidate_ids:
                return ({**common, "resolved_claims": []}, {"llm_mode": "remote"})
            return ({
                **common,
                "resolved_claims": [{
                    "text": "CRRT 时推荐 2 g。",
                    "target_text": "头孢他啶",
                    "supports": [{
                        "candidate_id": "single",
                        "exact_quote": "头孢他啶在 CRRT 时推荐 2 g。",
                        "evidence_subject": "头孢他啶",
                        "target_relation": "same_target",
                    }],
                }],
            }, {"llm_mode": "remote"})

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            side_effect=retrieve,
        ):
            result = run_dual_layer_rag(
                object(),
                question="CRRT 时头孢他啶剂量？",
                scope={},
                answerability_call=answer,
                authorization_context=AUTH,
            )

        self.assertEqual(result["answer_status"], "answered")
        self.assertEqual(result["selected_candidates"][0]["candidate_id"], "single")
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 2)
        self.assertTrue(result["retrieval_meta"]["target_rescue_applied"])
        self.assertEqual(
            [item["candidate_id"] for item in answer_contexts[1]["candidates"]],
            ["compound", "single"],
        )
        self.assertFalse(retrieval_calls[1]["semantic_enabled"])
        self.assertIsNotNone(retrieval_calls[1]["deadline_monotonic"])

    def test_full_answerability_window_skips_target_rescue(self) -> None:
        candidates = [
            {
                "candidate_id": f"candidate-{index}",
                "evidence_tier": "source_document",
                "text": f"相关但不足的材料 {index}",
            }
            for index in range(8)
        ]
        retrieval_calls = 0
        answer_calls = 0

        def retrieve(_conn, **_kwargs):
            nonlocal retrieval_calls
            retrieval_calls += 1
            return candidates, {"retrieval_mode": "lexical_only", "reranker_applied": False}

        def answer(_context):
            nonlocal answer_calls
            answer_calls += 1
            return ({
                "question_targets": ["头孢他啶"],
                "retrieval_focus_terms": ["头孢他啶", "CRRT", "剂量"],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"})

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            side_effect=retrieve,
        ):
            result = run_dual_layer_rag(
                object(),
                question="CRRT 时头孢他啶剂量？",
                scope={},
                answerability_call=answer,
                authorization_context=AUTH,
            )

        self.assertEqual(retrieval_calls, 1)
        self.assertEqual(answer_calls, 1)
        self.assertFalse(result["retrieval_meta"]["target_rescue_applied"])
        self.assertEqual(result["retrieval_meta"]["target_rescue_skip_reason"], "window_full")
        self.assertEqual(result["retrieval_meta"]["retrieved_candidate_count"], 8)
        self.assertEqual(result["retrieval_meta"]["visible_candidate_count"], 8)

    def test_multi_target_dimension_source_matrix_cannot_collapse_to_one_target(self) -> None:
        question = "比较两份资料对PPI与氯吡格雷联用建议的异同。"
        result, _meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1",
                "question_span": question,
                "fact_targets": ["PPI", "氯吡格雷"],
                "requested_dimensions": ["联用建议的异同"],
                "source_constraints": [
                    {"doc_id": "doc-a"},
                    {"doc_id": "doc-b"},
                ],
                "hard_constraints": [],
                "answer_form": "compare",
            }]},
            candidates=[
                {
                    "candidate_id": "a",
                    "doc_id": "doc-a",
                    "evidence_tier": "source_document",
                    "text": "PPI可以使用。",
                },
                {
                    "candidate_id": "b",
                    "doc_id": "doc-b",
                    "evidence_tier": "source_document",
                    "text": "PPI应谨慎使用。",
                },
            ],
            call_fn=lambda _context: ({
                "question_targets": ["PPI", "氯吡格雷"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1",
                    "text": "两份资料对PPI的建议不同。",
                    "question_span": question,
                    "target_text": "PPI",
                    "answered_dimensions": ["联用建议的异同"],
                    "supports": [
                        {
                            "candidate_id": "a",
                            "exact_quote": "PPI可以使用。",
                            "fact_subject": "PPI",
                            "subject_relation": "same",
                        },
                        {
                            "candidate_id": "b",
                            "exact_quote": "PPI应谨慎使用。",
                            "fact_subject": "PPI",
                            "subject_relation": "same",
                        },
                    ],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "partial")
        coverage = result["unit_outcomes"][0]["coverage"]
        self.assertEqual(coverage["required_cell_count"], 4)
        self.assertEqual(coverage["covered_cell_count"], 2)
        self.assertTrue(any(
            cell["target"] == "氯吡格雷" for cell in coverage["missing_cells"]
        ))

    def test_relation_frame_uses_same_source_classification_support(self) -> None:
        question = "比较两份手册对设备系列与适配器兼容建议的异同。"
        plan = {"units": [{
            "unit_id": "unit_1",
            "question_span": question,
            "fact_targets": ["设备系列", "适配器"],
            "requested_dimensions": ["兼容建议"],
            "source_constraints": [{"doc_id": "a"}, {"doc_id": "b"}],
            "hard_constraints": [],
            "answer_form": "compare",
            "relation_frames": [{
                "relation_id": "relation_1",
                "participants": ["设备系列", "适配器"],
                "predicate_span": "兼容建议",
                "comparison_modes": ["similarity", "difference"],
            }],
        }]}
        candidates = [
            {"candidate_id": "a-row", "doc_id": "a", "evidence_tier": "source_document",
             "text": "设备系列与适配器兼容，建议直接连接。"},
            {"candidate_id": "b-row", "doc_id": "b", "evidence_tier": "source_document",
             "text": "型号X与适配器兼容，建议使用转换器。"},
            {"candidate_id": "b-class", "doc_id": "b", "evidence_tier": "source_document",
             "text": "设备系列包括型号X和型号Y。"},
        ]
        raw = {
            "question_targets": ["设备系列", "适配器"],
            "retrieval_focus_terms": [],
            "disposition_hint": "none",
            "clarifying_question": "",
            "resolved_claims": [
                {"unit_id": "unit_1", "text": "共同点是两份手册都给出了兼容建议。",
                 "question_span": question, "target_text": "设备系列",
                 "answered_dimensions": ["兼容建议"], "supports": [
                     {"candidate_id": "a-row", "exact_quote": "设备系列与适配器兼容，建议直接连接。",
                      "fact_subject": "设备系列", "subject_relation": "same"}]},
                {"unit_id": "unit_1", "text": "但差异是手册B对型号X要求使用转换器。",
                 "question_span": question, "target_text": "设备系列",
                 "answered_dimensions": ["兼容建议"], "supports": [
                     {"candidate_id": "b-row", "exact_quote": "型号X与适配器兼容，建议使用转换器。",
                      "fact_subject": "型号X", "subject_relation": "instance_of"},
                     {"candidate_id": "b-class", "exact_quote": "设备系列包括型号X和型号Y。",
                      "fact_subject": "设备系列", "subject_relation": "same"}]},
            ],
            "unresolved_claims": [],
            "comparison_items": [
                {"unit_id": "unit_1", "kind": "similarity",
                 "text": "共同点：设备系列与适配器兼容；其中型号X与适配器同样兼容。",
                 "basis_candidate_ids": ["a-row", "b-row"]},
                {"unit_id": "unit_1", "kind": "difference",
                 "text": "差异是手册B对型号X要求使用转换器。",
                 "basis_candidate_ids": ["a-row", "b-row"]},
            ],
        }
        result, _meta = assess_answerability(
            question=question,
            question_plan=plan,
            candidates=candidates,
            call_fn=lambda _context: (raw, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(result["unit_outcomes"][0]["coverage"]["required_cell_count"], 2)

        without_class = dict(raw)
        without_class["resolved_claims"] = [
            dict(raw["resolved_claims"][0]),
            {**raw["resolved_claims"][1], "supports": [raw["resolved_claims"][1]["supports"][0]]},
        ]
        partial, _meta = assess_answerability(
            question=question,
            question_plan=plan,
            candidates=candidates[:2],
            call_fn=lambda _context: (without_class, {"llm_mode": "remote"}),
            allow_retry=False,
        )
        self.assertEqual(partial["answerability"], "partial")
        self.assertIn("instance_relation_unproven", partial["support_rejection_codes"])

    def test_relation_instance_cannot_use_section_or_parent_as_classification(self) -> None:
        question = "设备系列与适配器是否兼容？"
        plan = {"units": [{
            "unit_id": "unit_1", "question_span": question,
            "fact_targets": ["设备系列", "适配器"],
            "requested_dimensions": ["兼容性"], "source_constraints": [],
            "hard_constraints": [], "answer_form": "scalar",
            "relation_frames": [{
                "relation_id": "relation_1",
                "participants": ["设备系列", "适配器"],
                "predicate_span": "兼容", "comparison_modes": [],
            }],
        }]}
        result, _meta = assess_answerability(
            question=question,
            question_plan=plan,
            candidates=[{
                "candidate_id": "row", "doc_id": "doc-b",
                "evidence_tier": "source_document",
                "text": "型号X与适配器不兼容。",
                "section_path": ["设备系列技术说明"],
                "parent_context": {"text": "设备系列技术说明。"},
            }],
            call_fn=lambda _context: ({
                "question_targets": ["设备系列", "适配器"],
                "retrieval_focus_terms": [], "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1", "text": "型号X与适配器不兼容。",
                    "question_span": question, "target_text": "设备系列",
                    "answered_dimensions": ["兼容性"],
                    "supports": [{
                        "candidate_id": "row", "exact_quote": "型号X与适配器不兼容。",
                        "fact_subject": "型号X", "subject_relation": "instance_of",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertNotEqual(result["answerability"], "direct")
        self.assertIn("instance_relation_unproven", result["support_rejection_codes"])

    def test_single_source_relation_uses_any_source_coverage_lane(self) -> None:
        question = "对象A加对象B联合方案如何使用？"
        result, _meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1", "question_span": question,
                "fact_targets": ["对象A", "对象B"],
                "requested_dimensions": [], "source_constraints": [],
                "hard_constraints": [], "answer_form": "scalar",
                "relation_frames": [{
                    "relation_id": "relation_1",
                    "participants": ["对象A", "对象B"],
                    "predicate_span": "联合方案", "comparison_modes": [],
                }],
            }]},
            candidates=[{
                "candidate_id": "row", "doc_id": "doc-a",
                "evidence_tier": "source_document",
                "text": "对象A与对象B联合方案为每日2次，共14天。",
            }],
            call_fn=lambda _context: ({
                "question_targets": ["对象A", "对象B"],
                "retrieval_focus_terms": [], "disposition_hint": "none",
                "clarifying_question": "", "resolved_claims": [{
                    "unit_id": "unit_1",
                    "text": "对象A与对象B联合方案为每日2次，共14天。",
                    "question_span": question, "target_text": "对象A",
                    "answered_dimensions": [], "supports": [{
                        "candidate_id": "row",
                        "exact_quote": "对象A与对象B联合方案为每日2次，共14天。",
                        "fact_subject": "对象A", "subject_relation": "same",
                    }],
                }], "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(
            result["unit_outcomes"][0]["coverage"]["covered_cell_count"], 1,
        )

    def test_instance_comparison_rejects_universal_scope_with_existential_escape(self) -> None:
        question = "比较两份手册的兼容性异同。"
        plan = {"units": [{
            "unit_id": "unit_1", "question_span": question,
            "fact_targets": ["设备系列", "适配器"],
            "requested_dimensions": ["兼容建议"],
            "source_constraints": [{"doc_id": "a"}, {"doc_id": "b"}],
            "hard_constraints": [], "answer_form": "compare",
            "relation_frames": [{
                "relation_id": "relation_1",
                "participants": ["设备系列", "适配器"],
                "predicate_span": "兼容建议",
                "comparison_modes": ["similarity", "difference"],
            }],
        }]}
        candidates = [
            {"candidate_id": "a", "doc_id": "a", "evidence_tier": "source_document",
             "text": "设备系列与适配器兼容。"},
            {"candidate_id": "b", "doc_id": "b", "evidence_tier": "source_document",
             "text": "型号X与适配器不兼容。"},
            {"candidate_id": "class", "doc_id": "b", "evidence_tier": "source_document",
             "text": "设备系列包括型号X。"},
        ]
        raw_claims = [
            {"unit_id": "unit_1", "text": "设备系列与适配器兼容。",
             "question_span": question, "target_text": "设备系列",
             "answered_dimensions": ["兼容建议"], "supports": [
                 {"candidate_id": "a", "exact_quote": "设备系列与适配器兼容。",
                  "fact_subject": "设备系列", "subject_relation": "same"}]},
            {"unit_id": "unit_1", "text": "型号X与适配器不兼容。",
             "question_span": question, "target_text": "设备系列",
             "answered_dimensions": ["兼容建议"], "supports": [
                 {"candidate_id": "b", "exact_quote": "型号X与适配器不兼容。",
                  "fact_subject": "型号X", "subject_relation": "instance_of"},
                 {"candidate_id": "class", "exact_quote": "设备系列包括型号X。",
                  "fact_subject": "设备系列", "subject_relation": "same"}]},
        ]
        result, _meta = assess_answerability(
            question=question, question_plan=plan, candidates=candidates,
            call_fn=lambda _context: ({
                "question_targets": ["设备系列", "适配器"],
                "retrieval_focus_terms": [], "disposition_hint": "none",
                "clarifying_question": "", "resolved_claims": raw_claims,
                "unresolved_claims": [], "comparison_items": [{
                    "unit_id": "unit_1", "kind": "similarity",
                    "text": "所有设备系列均与适配器兼容，至少已有一项证据。",
                    "basis_candidate_ids": ["a", "b"],
                }, {
                    "unit_id": "unit_1", "kind": "difference",
                    "text": "差异是型号X与适配器不兼容。",
                    "basis_candidate_ids": ["a", "b"],
                }],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "partial")
        self.assertIn("comparison_basis_unproven", result["support_rejection_codes"])

    def test_source_level_quantifier_does_not_widen_instance_scope(self) -> None:
        question = "比较两份手册的兼容性异同。"
        plan = {"units": [{
            "unit_id": "unit_1", "question_span": question,
            "fact_targets": ["设备系列", "适配器"],
            "requested_dimensions": ["兼容建议"],
            "source_constraints": [{"doc_id": "a"}, {"doc_id": "b"}],
            "hard_constraints": [], "answer_form": "compare",
            "relation_frames": [{
                "relation_id": "relation_1",
                "participants": ["设备系列", "适配器"],
                "predicate_span": "兼容建议",
                "comparison_modes": ["similarity", "difference"],
            }],
        }]}
        candidates = [
            {"candidate_id": "a", "doc_id": "a", "evidence_tier": "source_document",
             "text": "设备系列与适配器可以联用，无需更改设置。"},
            {"candidate_id": "b", "doc_id": "b", "evidence_tier": "source_document",
             "text": "型号X与适配器可以联用，无需调整参数。"},
            {"candidate_id": "class", "doc_id": "b", "evidence_tier": "source_document",
             "text": "设备系列包括型号X。"},
        ]
        claims = [
            {"unit_id": "unit_1", "text": "设备系列与适配器可以联用，无需更改设置。",
             "question_span": question, "target_text": "设备系列",
             "answered_dimensions": ["兼容建议"], "supports": [
                 {"candidate_id": "a", "exact_quote": "设备系列与适配器可以联用，无需更改设置。",
                  "fact_subject": "设备系列", "subject_relation": "same"}]},
            {"unit_id": "unit_1", "text": "型号X与适配器可以联用，无需调整参数。",
             "question_span": question, "target_text": "设备系列",
             "answered_dimensions": ["兼容建议"], "supports": [
                 {"candidate_id": "b", "exact_quote": "型号X与适配器可以联用，无需调整参数。",
                  "fact_subject": "型号X", "subject_relation": "instance_of"},
                 {"candidate_id": "class", "exact_quote": "设备系列包括型号X。",
                  "fact_subject": "设备系列", "subject_relation": "same"}]},
        ]
        result, _meta = assess_answerability(
            question=question, question_plan=plan, candidates=candidates,
            call_fn=lambda _context: ({
                "question_targets": ["设备系列", "适配器"],
                "retrieval_focus_terms": [], "disposition_hint": "none",
                "clarifying_question": "", "resolved_claims": claims,
                "unresolved_claims": [], "comparison_items": [{
                    "unit_id": "unit_1", "kind": "similarity",
                    "text": "两份手册均在各自明确范围内认为可以联用且无需常规调整；第二份仅支持型号X实例。",
                    "basis_candidate_ids": ["a", "b"],
                }, {
                    "unit_id": "unit_1", "kind": "difference",
                    "text": "范围不同：第一份针对设备系列，而第二份仅针对具体实例型号X。",
                    "basis_candidate_ids": ["a", "b"],
                }],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "direct")

    def test_shared_topic_does_not_satisfy_similarity(self) -> None:
        question = "比较两份手册对对象A的建议异同。"
        plan = {"units": [{
            "unit_id": "unit_1", "question_span": question,
            "fact_targets": ["对象A"], "requested_dimensions": ["建议"],
            "source_constraints": [{"doc_id": "a"}, {"doc_id": "b"}],
            "hard_constraints": [], "answer_form": "compare",
            "relation_frames": [{"relation_id": "relation_1",
                "participants": ["对象A"], "predicate_span": "建议",
                "comparison_modes": ["similarity", "difference"]}],
        }]}
        candidates = [
            {"candidate_id": "a", "doc_id": "a", "evidence_tier": "source_document",
             "text": "对象A建议启用。"},
            {"candidate_id": "b", "doc_id": "b", "evidence_tier": "source_document",
             "text": "对象A建议停用。"},
        ]
        claims = [
            {"unit_id": "unit_1", "text": candidate["text"],
             "question_span": question, "target_text": "对象A",
             "answered_dimensions": ["建议"], "supports": [{
                 "candidate_id": candidate["candidate_id"], "exact_quote": candidate["text"],
                 "fact_subject": "对象A", "subject_relation": "same"}]}
            for candidate in candidates
        ]
        result, _meta = assess_answerability(
            question=question, question_plan=plan, candidates=candidates,
            call_fn=lambda _context: ({
                "question_targets": ["对象A"], "retrieval_focus_terms": [],
                "disposition_hint": "none", "clarifying_question": "",
                "resolved_claims": claims, "unresolved_claims": [],
                "comparison_items": [{
                    "unit_id": "unit_1", "kind": "similarity",
                    "text": "两份手册都给出了建议。",
                    "basis_candidate_ids": ["a", "b"],
                }, {
                    "unit_id": "unit_1", "kind": "difference",
                    "text": "差异是一份启用，另一份停用。",
                    "basis_candidate_ids": ["a", "b"],
                }],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "partial")
        self.assertIn("comparison_shared_topic_only", result["support_rejection_codes"])

    def test_enumeration_missing_items_is_partial_and_gets_one_retry(self) -> None:
        question = "对象A的高风险类型有哪些？"
        calls = 0

        def incomplete_answer(_context):
            nonlocal calls
            calls += 1
            return ({
                "question_targets": ["对象A"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1",
                    "text": "对象A高风险类型包括甲。",
                    "question_span": question,
                    "target_text": "对象A",
                    "answered_dimensions": ["高风险类型"],
                    "supports": [{
                        "candidate_id": "list",
                        "exact_quote": "对象A高风险类型包括甲",
                        "fact_subject": "对象A",
                        "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"})

        result, meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1",
                "question_span": question,
                "fact_targets": ["对象A"],
                "requested_dimensions": ["高风险类型"],
                "source_constraints": [],
                "hard_constraints": [],
                "answer_form": "enumerate",
            }]},
            candidates=[{
                "candidate_id": "list",
                "evidence_tier": "source_document",
                "text": "对象A高风险类型包括甲、乙、丙。",
            }],
            call_fn=incomplete_answer,
            retry_call_fn=incomplete_answer,
        )

        self.assertEqual(result["answerability"], "partial")
        self.assertEqual(meta["answerability_call_count"], 2)
        self.assertEqual(calls, 2)
        self.assertEqual(
            result["unit_outcomes"][0]["coverage"]["missing_enumeration_items"],
            ["乙", "丙"],
        )

    def test_enumeration_obligation_includes_other_visible_related_candidates(self) -> None:
        question = "对象A的注意事项有哪些？"
        result, _meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1",
                "question_span": question,
                "fact_targets": ["对象A"],
                "requested_dimensions": ["注意事项"],
                "source_constraints": [],
                "hard_constraints": [],
                "answer_form": "enumerate",
            }]},
            candidates=[
                {"candidate_id": "c1", "evidence_tier": "source_document",
                 "text": "对象A注意事项包括甲、乙。"},
                {"candidate_id": "c2", "evidence_tier": "source_document",
                 "text": "对象A注意事项还包括丙、丁。"},
            ],
            call_fn=lambda _context: ({
                "question_targets": ["对象A"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1",
                    "text": "对象A注意事项包括甲、乙。",
                    "question_span": question,
                    "target_text": "对象A",
                    "answered_dimensions": ["注意事项"],
                    "supports": [{
                        "candidate_id": "c1",
                        "exact_quote": "对象A注意事项包括甲、乙。",
                        "fact_subject": "对象A",
                        "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "partial")
        self.assertEqual(
            result["unit_outcomes"][0]["coverage"]["missing_enumeration_items"],
            ["丙", "丁"],
        )

    def test_semantic_retry_uses_focused_groups_and_literal_target_options(self) -> None:
        question = "对象A的阈值是什么？"
        contexts: list[dict] = []

        def answer(context):
            contexts.append(context)
            if len(contexts) == 1:
                return ({
                    "question_targets": ["对象A"],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [],
                    "unresolved_claims": [],
                }, {"llm_mode": "remote"})
            return ({
                "question_targets": ["对象A"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1", "text": "对象A阈值为13。",
                    "question_span": question, "target_text": "对象A",
                    "answered_dimensions": ["阈值"],
                    "supports": [{"candidate_id": "hit", "exact_quote": "对象A阈值为13。",
                                  "fact_subject": "对象A", "subject_relation": "same"}],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"})

        result, meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1", "question_span": question,
                "fact_targets": ["对象A"], "context_qualifiers": [],
                "requested_dimensions": ["阈值"], "source_constraints": [],
                "hard_constraints": [], "answer_form": "scalar",
            }]},
            candidates=[
                {"candidate_id": f"noise-{index}", "evidence_tier": "source_document",
                 "text": f"无关材料{index}。"}
                for index in range(6)
            ] + [{"candidate_id": "hit", "evidence_tier": "source_document",
                  "text": "对象A阈值为13。"}],
            call_fn=answer,
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(len(contexts[1]["candidates"]), 1)
        self.assertEqual(contexts[1]["candidates"][0]["candidate_id"], "hit")
        self.assertIn(
            "对象A",
            contexts[1]["retry_feedback"]["unanswered_units"][0]["literal_target_options"],
        )
        self.assertEqual(meta["attempt_candidate_ids"][1], ["hit"])

    def test_focused_retry_prioritizes_numeric_answer_shape_over_topic_text(self) -> None:
        question = "对象A的诊断阈值是什么？"
        contexts: list[dict] = []

        def answer(context):
            contexts.append(context)
            if len(contexts) == 1:
                return ({
                    "question_targets": ["对象A"], "retrieval_focus_terms": [],
                    "disposition_hint": "none", "clarifying_question": "",
                    "resolved_claims": [], "unresolved_claims": [],
                }, {"llm_mode": "remote"})
            return ({
                "question_targets": ["对象A"], "retrieval_focus_terms": [],
                "disposition_hint": "none", "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1", "text": "对象A>13可诊断为异常。",
                    "question_span": question, "target_text": "对象A",
                    "answered_dimensions": ["诊断阈值"],
                    "supports": [{"candidate_id": "numeric", "exact_quote": "对象A>13可诊断为异常。",
                                  "fact_subject": "对象A", "subject_relation": "same"}],
                }], "unresolved_claims": [],
            }, {"llm_mode": "remote"})

        result, meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1", "question_span": question,
                "fact_targets": ["对象A"], "context_qualifiers": [],
                "requested_dimensions": ["诊断阈值"], "source_constraints": [],
                "hard_constraints": [], "answer_form": "scalar",
            }]},
            candidates=[
                {"candidate_id": "topic", "retrieval_group_id": "topic-group",
                 "evidence_tier": "source_document", "text": "对象A诊断研究的背景介绍。"},
                {"candidate_id": "numeric", "retrieval_group_id": "numeric-group",
                 "evidence_tier": "source_document", "text": "对象A>13可诊断为异常。"},
            ],
            call_fn=answer,
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(meta["attempt_candidate_ids"][1][0], "numeric")

    def test_numeric_value_from_wrong_context_cannot_cover_dimension(self) -> None:
        question = "对象A的诊断阈值是什么？"
        result, _meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1", "question_span": question,
                "fact_targets": ["对象A"], "context_qualifiers": [],
                "requested_dimensions": ["诊断阈值"], "source_constraints": [],
                "hard_constraints": [], "answer_form": "scalar",
            }]},
            candidates=[{
                "candidate_id": "outcome", "evidence_tier": "source_document",
                "text": "疗效评价要求对象A评分降低≥6。",
            }],
            call_fn=lambda _context: ({
                "question_targets": ["对象A"], "retrieval_focus_terms": [],
                "disposition_hint": "none", "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1", "text": "对象A评分降低≥6。",
                    "question_span": question, "target_text": "对象A",
                    "answered_dimensions": ["诊断阈值"],
                    "supports": [{
                        "candidate_id": "outcome",
                        "exact_quote": "疗效评价要求对象A评分降低≥6。",
                        "fact_subject": "对象A", "subject_relation": "same",
                    }],
                }], "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "partial")
        self.assertIn("dimension_context_unproven", result["support_rejection_codes"])

    def test_comparison_retry_preserves_accepted_claims_and_missing_modes(self) -> None:
        question = "比较两份来源对对象A与对象B联用建议的异同。"
        contexts: list[dict] = []
        claims = [
            {
                "unit_id": "unit_1",
                "text": "来源一认为对象A与对象B可以联用，且无需调整对象A剂量。",
                "question_span": question,
                "target_text": "对象A",
                "answered_dimensions": ["联用建议"],
                "supports": [{
                    "candidate_id": "source-a",
                    "exact_quote": "对象A与对象B可以联用，且无需调整对象A剂量。",
                    "fact_subject": "对象A",
                    "subject_relation": "same",
                }],
            },
            {
                "unit_id": "unit_1",
                "text": "来源二认为对象A与对象B可以联用，但需要监测指标X。",
                "question_span": question,
                "target_text": "对象A",
                "answered_dimensions": ["联用建议"],
                "supports": [{
                    "candidate_id": "source-b",
                    "exact_quote": "对象A与对象B可以联用，但需要监测指标X。",
                    "fact_subject": "对象A",
                    "subject_relation": "same",
                }],
            },
        ]

        def answer(context):
            contexts.append(context)
            payload = {
                "question_targets": ["对象A", "对象B"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": claims,
                "unresolved_claims": [],
                "comparison_items": [],
            }
            if len(contexts) == 2:
                payload["comparison_items"] = [
                    {
                        "unit_id": "unit_1",
                        "kind": "similarity",
                        "text": "共同点：两份来源在各自范围内均认为对象A与对象B可以联用。",
                        "basis_candidate_ids": ["source-a", "source-b"],
                    },
                    {
                        "unit_id": "unit_1",
                        "kind": "difference",
                        "text": "差异：来源一无需调整对象A剂量，来源二要求监测指标X。",
                        "basis_candidate_ids": ["source-a", "source-b"],
                    },
                ]
            return payload, {"llm_mode": "remote"}

        result, meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1",
                "question_span": question,
                "fact_targets": ["对象A", "对象B"],
                "context_qualifiers": [],
                "requested_dimensions": ["联用建议"],
                "source_constraints": [
                    {"doc_id": "doc-a", "doc_title": "来源一"},
                    {"doc_id": "doc-b", "doc_title": "来源二"},
                ],
                "hard_constraints": [],
                "answer_form": "compare",
                "relation_frames": [{
                    "relation_id": "relation_1",
                    "participants": ["对象A", "对象B"],
                    "predicate_span": "联用建议",
                    "comparison_modes": ["similarity", "difference"],
                }],
            }]},
            candidates=[
                {
                    "candidate_id": "source-a",
                    "doc_id": "doc-a",
                    "retrieval_group_id": "group-a",
                    "evidence_tier": "source_document",
                    "text": "对象A与对象B可以联用，且无需调整对象A剂量。",
                },
                {
                    "candidate_id": "source-b",
                    "doc_id": "doc-b",
                    "retrieval_group_id": "group-b",
                    "evidence_tier": "source_document",
                    "text": "对象A与对象B可以联用，但需要监测指标X。",
                },
            ],
            call_fn=answer,
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(meta["answerability_call_count"], 2)
        feedback = contexts[1]["retry_feedback"]
        self.assertEqual(
            feedback["unanswered_units"][0]["missing_comparison_modes"],
            ["difference", "similarity"],
        )
        self.assertEqual(len(feedback["accepted_claims"]), 2)
        self.assertEqual(
            set(feedback["allowed_comparison_basis_candidate_ids"]),
            {"source-a", "source-b"},
        )
        self.assertEqual(
            set(meta["attempt_candidate_ids"][1]),
            {"source-a", "source-b"},
        )

    def test_second_empty_semantic_answer_returns_bound_quote_partial(self) -> None:
        question = "对象A的阈值是什么？"
        result, meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1", "question_span": question,
                "fact_targets": ["对象A"], "context_qualifiers": [],
                "requested_dimensions": ["阈值"], "source_constraints": [],
                "hard_constraints": [], "answer_form": "scalar",
            }]},
            candidates=[{"candidate_id": "hit", "evidence_tier": "source_document",
                         "text": "对象A阈值为13。"}],
            call_fn=lambda _context: ({
                "question_targets": ["对象A"], "retrieval_focus_terms": [],
                "disposition_hint": "none", "clarifying_question": "",
                "resolved_claims": [], "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
        )

        self.assertEqual(result["answerability"], "partial")
        self.assertIn("对象A阈值为13", result["answer_text"])
        self.assertEqual(result["host_fallback_codes"], ["evidence_only_partial"])
        self.assertTrue(meta["evidence_only_fallback"])

    def test_complete_enumeration_ignores_source_refs_and_harmless_particles(self) -> None:
        question = "哪些儿童流感患儿属于高风险人群？"
        source = (
            "儿童流感高危人群包括年龄< 5岁（尤其2岁以下）[26-27]；"
            "早产儿[28]；患有基础疾病，包括神经系统疾病（如神经发育异常、"
            "神经肌肉疾病）、肥胖[31]。"
        )
        answer = (
            "儿童流感高危人群包括：年龄<5岁（尤其2岁以下）；早产儿；"
            "患有基础疾病者，包括神经系统疾病（如神经发育异常、"
            "神经肌肉疾病）、肥胖。"
        )
        result, _meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1",
                "question_span": question,
                "fact_targets": ["儿童流感"],
                "requested_dimensions": ["高风险人群"],
                "source_constraints": [],
                "hard_constraints": [],
                "answer_form": "enumerate",
            }]},
            candidates=[{
                "candidate_id": "list",
                "evidence_tier": "source_document",
                "text": source,
            }],
            call_fn=lambda _context: ({
                "question_targets": ["儿童流感"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1",
                    "text": answer,
                    "question_span": question,
                    "target_text": "儿童流感",
                    "answered_dimensions": ["高风险人群"],
                    "supports": [{
                        "candidate_id": "list",
                        "exact_quote": source,
                        "fact_subject": "儿童流感",
                        "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(
            result["unit_outcomes"][0]["coverage"]["missing_enumeration_items"],
            [],
        )

    def test_fallback_answer_category_cannot_become_fact_identity(self) -> None:
        question = "药物A的适应证是什么？"
        result, _meta = assess_answerability(
            question=question,
            question_plan={"units": [{
                "unit_id": "unit_1",
                "question_span": question,
                "origin": "host_semantic_fallback",
                "fact_targets": [],
                "retrieval_terms": ["药物A", "适应证"],
                "requested_dimensions": [],
                "source_constraints": [],
                "hard_constraints": [],
                "answer_form": "scalar",
            }]},
            candidates=[{
                "candidate_id": "wrong-object",
                "evidence_tier": "source_document",
                "text": "药物B适应证：治疗疾病X。",
            }],
            call_fn=lambda _context: ({
                "question_targets": ["适应证"],
                "retrieval_focus_terms": [],
                "disposition_hint": "none",
                "clarifying_question": "",
                "resolved_claims": [{
                    "unit_id": "unit_1",
                    "text": "适应证是治疗疾病X。",
                    "question_span": question,
                    "target_text": "适应证",
                    "answered_dimensions": [],
                    "supports": [{
                        "candidate_id": "wrong-object",
                        "exact_quote": "药物B适应证：治疗疾病X。",
                        "fact_subject": "适应证",
                        "subject_relation": "same",
                    }],
                }],
                "unresolved_claims": [],
            }, {"llm_mode": "remote"}),
            allow_retry=False,
        )

        self.assertEqual(result["answerability"], "none")
        self.assertIn("answer_category_as_target", result["support_rejection_codes"])


if __name__ == "__main__":
    unittest.main()
