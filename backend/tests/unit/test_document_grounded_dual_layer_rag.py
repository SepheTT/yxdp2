from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from app.services.document_dual_layer_rag_service import (
    DocumentRagGenerationError,
    _json_answerability_retry_call,
    _normalize_hit,
    _select_complete_candidate_groups,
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
            "retrieval_contract_version": "document_retrieval_gateway/v4",
            "authorization_scope_hash": "sha256:test",
            "provider": {"provider": "hybrid", "document_source": {}},
        },
        receipt={"contract_version": "document_retrieval_receipt/v2"},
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

    def test_semantic_group_reranks_on_private_unit_text_and_expands_whole_group(
        self,
    ) -> None:
        atoms = [
            {
                "chunk_id": chunk_id,
                "doc_id": "doc-1",
                "retrieval_tier": "canonical",
                "text": text,
            }
            for chunk_id, text in (
                ("caption", "表 1 推荐意见"),
                ("row", "质子泵抑制剂抑制 H-K ATP 酶"),
                ("footnote", "注：适用于胃酸相关疾病"),
            )
        ]
        direct = {
            "chunk_id": "direct",
            "doc_id": "doc-1",
            "retrieval_tier": "canonical",
            "text": "直接命中的补充证据",
        }
        private_unit_text = "质子泵抑制剂作用机制完整表格检索表示"
        group = {
            "retrieval_match": {
                "search_unit_id": "search-unit-1",
                "search_text_hash": "sha256:search",
                "score": 0.9,
            },
            "membership_hash": "sha256:membership",
            "evidence_atoms": atoms,
            "_internal_rerank_text": private_unit_text,
        }
        captured: dict = {}

        def group_rerank(_query, documents, *, top_k, text_key, score_key):
            captured["documents"] = documents
            captured["text_key"] = text_key
            semantic = next(
                document
                for document in documents
                if document[text_key] == private_unit_text
            )
            singleton = next(
                document
                for document in documents
                if "直接命中的补充证据" in document[text_key]
            )
            return [
                {**semantic, score_key: 0.95},
                {**singleton, score_key: 0.8},
            ][:top_k]

        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(
                [*atoms, direct],
                candidate_groups=(group,),
            ),
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="质子泵抑制剂作用机制",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                top_k=2,
                rerank_fn=group_rerank,
                authorization_context=AUTH,
            )

        self.assertEqual(captured["text_key"], "_rerank_text")
        self.assertEqual(
            [candidate["chunk_id"] for candidate in candidates],
            ["caption", "row", "footnote", "direct"],
        )
        self.assertEqual(
            len({candidate["retrieval_group_id"] for candidate in candidates[:3]}),
            1,
        )
        self.assertEqual(
            [candidate["retrieval_group_order"] for candidate in candidates[:3]],
            [0, 1, 2],
        )
        self.assertNotIn(
            private_unit_text,
            json.dumps(candidates, ensure_ascii=False),
        )
        self.assertTrue(
            all("search-unit-1" not in candidate["candidate_id"] for candidate in candidates)
        )
        self.assertEqual(meta["semantic_group_count"], 1)
        self.assertEqual(meta["direct_singleton_group_count"], 1)
        self.assertEqual(meta["group_split_count"], 0)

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

    def test_primary_and_retry_windows_keep_complete_groups(self) -> None:
        contexts: list[dict] = []
        grouped = [
            {
                "candidate_id": f"group-member-{index}",
                "evidence_tier": "source_document",
                "retrieval_group_id": "group-a",
                "retrieval_group_order": index,
                "text": f"同组原子 {index}",
            }
            for index in range(3)
        ]
        singletons = [
            {
                "candidate_id": f"singleton-{index}",
                "evidence_tier": "source_document",
                "text": f"单例 {index}",
            }
            for index in range(8)
        ]

        def generate(context):
            contexts.append(context)
            return (
                {
                    "question_targets": ["同组原子"],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [],
                    "unresolved_claims": [],
                },
                (
                    {"llm_mode": "remote_fallback", "validation_error": "bad"}
                    if len(contexts) == 1
                    else {"llm_mode": "remote"}
                ),
            )

        _result, meta = assess_answerability(
            question="同组原子是什么？",
            candidates=[*grouped, *singletons],
            call_fn=generate,
        )

        self.assertEqual(len(contexts[0]["candidates"]), 10)
        self.assertEqual(len(contexts[1]["candidates"]), 6)
        for context in contexts:
            group_members = [
                candidate
                for candidate in context["candidates"]
                if candidate.get("retrieval_group_id") == "group-a"
            ]
            self.assertEqual(
                [candidate["candidate_id"] for candidate in group_members],
                ["group-member-0", "group-member-1", "group-member-2"],
            )
        self.assertEqual(meta["visible_group_count"], 4)
        self.assertEqual(meta["group_split_count"], 0)

    def test_complete_group_is_skipped_when_atom_budget_cannot_fit(self) -> None:
        oversized = [
            {
                "candidate_id": f"large-{index}",
                "retrieval_group_id": "large-group",
                "retrieval_group_order": index,
            }
            for index in range(4)
        ]
        singleton = {"candidate_id": "singleton"}

        selected, group_count, skipped = _select_complete_candidate_groups(
            [*oversized, singleton],
            group_limit=2,
            atom_limit=3,
        )

        self.assertEqual(
            [candidate["candidate_id"] for candidate in selected],
            ["singleton"],
        )
        self.assertEqual(group_count, 1)
        self.assertEqual(skipped, 1)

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

    def test_target_rescue_adds_complete_group_without_splitting(self) -> None:
        initial = {
            "candidate_id": "initial",
            "evidence_tier": "source_document",
            "text": "相关但不足",
        }
        rescue_group = [
            {
                "candidate_id": f"rescue-{index}",
                "evidence_tier": "source_document",
                "retrieval_group_id": "rescue-group",
                "retrieval_group_order": index,
                "text": f"头孢他啶 CRRT 证据 {index}",
            }
            for index in range(2)
        ]
        retrieval_calls = 0
        contexts: list[dict] = []

        def retrieve(_conn, **_kwargs):
            nonlocal retrieval_calls
            retrieval_calls += 1
            return (
                [initial] if retrieval_calls == 1 else rescue_group,
                {
                    "retrieval_mode": "lexical_only",
                    "reranker_applied": False,
                    "group_split_count": 0,
                    "skipped_complete_group_count": 0,
                },
            )

        def answer(context):
            contexts.append(context)
            candidate_ids = {
                candidate["candidate_id"] for candidate in context["candidates"]
            }
            common = {
                "question_targets": ["头孢他啶"],
                "retrieval_focus_terms": ["头孢他啶", "CRRT"],
                "disposition_hint": "none",
                "clarifying_question": "",
                "unresolved_claims": [],
            }
            if "rescue-0" not in candidate_ids:
                return ({**common, "resolved_claims": []}, {"llm_mode": "remote"})
            return (
                {
                    **common,
                    "resolved_claims": [{
                        "text": "存在 CRRT 证据。",
                        "target_text": "头孢他啶",
                        "supports": [{
                            "candidate_id": "rescue-0",
                            "exact_quote": "头孢他啶 CRRT 证据 0",
                            "evidence_subject": "头孢他啶",
                            "target_relation": "same_target",
                        }],
                    }],
                },
                {"llm_mode": "remote"},
            )

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            side_effect=retrieve,
        ):
            result = run_dual_layer_rag(
                object(),
                question="CRRT 时头孢他啶如何使用？",
                scope={},
                answerability_call=answer,
                authorization_context=AUTH,
            )

        self.assertEqual(
            [candidate["candidate_id"] for candidate in contexts[1]["candidates"]],
            ["initial", "rescue-0", "rescue-1"],
        )
        self.assertEqual(result["retrieval_meta"]["target_rescue_added_group_count"], 1)
        self.assertEqual(result["retrieval_meta"]["target_rescue_added_count"], 2)
        self.assertEqual(result["retrieval_meta"]["group_split_count"], 0)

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


if __name__ == "__main__":
    unittest.main()
