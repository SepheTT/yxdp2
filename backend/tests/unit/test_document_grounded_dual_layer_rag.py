from __future__ import annotations

import copy
import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.retrieval.query_priority_terms import prioritize_candidates
from app.services.document_dual_layer_rag_service import (
    DocumentRagGenerationError,
    RetrievalProvenanceError,
    _normalize_hit,
    assess_answerability,
    keep_retrieval_order,
    resolve_authoritative_retrieval_provenance,
    retrieve_dual_layer_candidates,
    run_dual_layer_rag,
)
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    RetrievedContextBundle,
    rank_validated_candidates,
)
from app.services.document_rag_answerability_runtime import (
    DocumentRagAnswerabilityUnavailable,
)


AUTH = AuthorizationContext(kind="user_chat", actor_user_id="user-1")


def _receipt_hash(payload: dict) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _exact_scope(name: str) -> dict:
    return {
        "doc_id": "doc-1",
        "active_parse_run_id": "parse-1",
        "active_projection_id": "projection-1",
        "retrieval_tier": f"canonical:{name}",
    }


def _receipt(
    candidates: list[dict],
    *,
    query: str,
    authorization_scope_hash: str = "sha256:test",
    candidate_ids: list[str] | None = None,
) -> dict:
    raw_ids = (
        list(candidate_ids)
        if candidate_ids is not None
        else [str(candidate.get("chunk_id") or "") for candidate in candidates]
    )
    scope_by_chunk_id = {
        str(candidate.get("chunk_id") or ""): candidate.get("exact_evidence_scope")
        for candidate in candidates
    }
    payload = {
        "contract_version": "document_retrieval_receipt/v1",
        "authorization_scope_hash": authorization_scope_hash,
        "query_hash": _receipt_hash(query),
        "candidate_ids": raw_ids,
        "candidate_scope_hashes": [
            _receipt_hash(scope_by_chunk_id.get(candidate_id) or _exact_scope(candidate_id))
            for candidate_id in raw_ids
        ],
        "complete": False,
    }
    return {**payload, "receipt_hash": _receipt_hash(payload)}


def _retrieval_meta(
    candidates: list[dict],
    *,
    query: str,
    authorization_scope_hash: str = "sha256:test",
    candidate_ids: list[str] | None = None,
) -> dict:
    return {
        "retrieval_mode": "lexical_only",
        "reranker_applied": False,
        "authorization_scope_hash": authorization_scope_hash,
        "retrieval_receipt": _receipt(
            candidates,
            query=query,
            authorization_scope_hash=authorization_scope_hash,
            candidate_ids=candidate_ids,
        ),
    }


def _rescue_candidate(
    candidate_id: str,
    chunk_id: str,
    text: str,
    *,
    scope: dict | None = None,
) -> dict:
    return {
        "candidate_id": candidate_id,
        "chunk_id": chunk_id,
        "exact_evidence_scope": dict(scope or _exact_scope(chunk_id)),
        "evidence_tier": "source_document",
        "text": text,
        "run_id": "parse-1",
        "file_id": "file-1",
        "page_no": 1,
        "paragraph_id": f"block:{chunk_id}:window:0",
    }


def _answerability_payload(
    selected_candidates: list[dict] | None = None,
    *,
    focus_terms: list[str] | None = None,
) -> dict:
    selected = list(selected_candidates or [])
    return {
        "question_targets": ["药物"],
        "retrieval_focus_terms": list(
            ["药物", "剂量"] if focus_terms is None else focus_terms
        ),
        "disposition_hint": "none",
        "clarifying_question": "",
        "resolved_claims": (
            [{
                "text": "药物有可核对的剂量依据。",
                "target_text": "药物",
                "supports": [
                    {
                        "candidate_id": candidate["candidate_id"],
                        "exact_quote": candidate["text"],
                        "evidence_subject": "药物",
                        "target_relation": "same_target",
                    }
                    for candidate in selected
                ],
            }]
            if selected
            else []
        ),
        "unresolved_claims": [],
    }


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
    def test_default_agent_candidate_pool_reranks_18_to_10(self) -> None:
        gateway_candidates = [
            {
                "chunk_id": f"chunk-{index:02d}",
                "doc_id": "doc-1",
                "doc_title": "指南",
                "retrieval_tier": "canonical",
                "text": f"证据 {index}",
                "retrieval_score": 1.0 - index / 100,
            }
            for index in range(18)
        ]

        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(gateway_candidates),
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="问题",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                top_k=10,
                rerank_fn=_stable_rerank,
                authorization_context=AUTH,
                provider_recall_budget=90,
                candidate_pool_limit=18,
            )

        self.assertEqual(len(candidates), 10)
        self.assertEqual(meta["gateway_candidate_count"], 18)
        self.assertEqual(meta["reranker_input_count"], 18)
        self.assertEqual(meta["reranker_output_count"], 10)

    def test_expanded_recall_selector_is_opt_in_for_default_agent_only(self) -> None:
        gateway_candidates = [
            {
                "chunk_id": f"chunk-{index}",
                "doc_id": "doc-1",
                "doc_title": "指南",
                "retrieval_tier": "canonical",
                "text": f"药物证据 {index}",
                "retrieval_score": 1.0 - index / 100,
            }
            for index in range(12)
        ]

        with (
            patch(
                "app.services.document_dual_layer_rag_service.search_documents",
                return_value=_bundle(gateway_candidates),
            ),
            patch(
                "app.services.document_dual_layer_rag_service.prioritize_candidates",
                wraps=prioritize_candidates,
            ) as legacy_selector,
            patch(
                "app.services.document_dual_layer_rag_service.rank_validated_candidates",
                wraps=rank_validated_candidates,
            ) as expanded_selector,
        ):
            retrieve_dual_layer_candidates(
                object(),
                query="药物问题",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                top_k=5,
                rerank_fn=_stable_rerank,
                authorization_context=AUTH,
            )

        legacy_selector.assert_called_once()
        expanded_selector.assert_not_called()

        with (
            patch(
                "app.services.document_dual_layer_rag_service.search_documents",
                return_value=_bundle(gateway_candidates),
            ),
            patch(
                "app.services.document_dual_layer_rag_service.prioritize_candidates",
                wraps=prioritize_candidates,
            ) as legacy_selector,
            patch(
                "app.services.document_dual_layer_rag_service.rank_validated_candidates",
                wraps=rank_validated_candidates,
            ) as expanded_selector,
        ):
            retrieve_dual_layer_candidates(
                object(),
                query="药物问题",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                top_k=5,
                rerank_fn=_stable_rerank,
                authorization_context=AUTH,
                provider_recall_budget=90,
            )

        legacy_selector.assert_not_called()
        expanded_selector.assert_called_once()

    def test_post_rerank_selection_keeps_named_sources_and_answer_dimension_in_first_five(self) -> None:
        gateway_candidates = [
            {
                "chunk_id": "guide-dose",
                "doc_id": "guide",
                "doc_title": "儿童流感诊疗及预防指南(1).pdf",
                "retrieval_tier": "canonical",
                "text": "18 kg儿童奥司他韦治疗剂量为45 mg/次。",
                "retrieval_score": 0.9,
            },
            *[
                {
                    "chunk_id": f"guide-noise-{index}",
                    "doc_id": "guide",
                    "doc_title": "儿童流感诊疗及预防指南(1).pdf",
                    "retrieval_tier": "canonical",
                    "text": "奥司他韦儿童治疗与预防资料。",
                    "retrieval_score": 0.89 - index / 100,
                }
                for index in range(5)
            ],
            {
                "chunk_id": "catalog-spec",
                "doc_id": "catalog",
                "doc_title": "国家基本药物目录（2026年版） - 副本_加水印.pdf",
                "retrieval_tier": "canonical",
                "text": "奥司他韦胶囊规格包括45 mg。",
                "retrieval_score": 0.4,
            },
            {
                "chunk_id": "final-recommendation",
                "doc_id": "consensus",
                "doc_title": "质子泵抑制剂优化应用专家共识.pdf",
                "retrieval_tier": "canonical",
                "text": "基于循证证据给出最终建议。",
                "retrieval_score": 0.3,
            },
            *[
                {
                    "chunk_id": f"other-{index}",
                    "doc_id": "other",
                    "doc_title": "其他资料.pdf",
                    "retrieval_tier": "canonical",
                    "text": "其他儿童治疗资料。",
                    "retrieval_score": 0.2 - index / 100,
                }
                for index in range(10)
            ],
        ]

        def scored_rerank(_query, documents, *, top_k, text_key, score_key):
            selected = documents[:7] + [documents[7]] + documents[8:10]
            return [
                {**item, score_key: 1.0 - index / 100}
                for index, item in enumerate(selected[:top_k])
            ]

        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(gateway_candidates),
        ):
            named, _ = retrieve_dual_layer_candidates(
                object(),
                query=(
                    "请结合《儿童流感诊疗及预防指南》和"
                    "《国家基本药物目录（2026年版）》回答18 kg儿童的"
                    "奥司他韦治疗剂量和目录规格"
                ),
                scope={"ordinary_kb_doc_ids": ["guide", "catalog"]},
                top_k=10,
                rerank_fn=scored_rerank,
                authorization_context=AUTH,
                provider_recall_budget=90,
                candidate_pool_limit=18,
            )

        self.assertIn("guide-dose", [item["chunk_id"] for item in named[:5]])
        self.assertIn("catalog-spec", [item["chunk_id"] for item in named[:5]])

        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(gateway_candidates[7:] + gateway_candidates[:7]),
        ):
            dimensioned, _ = retrieve_dual_layer_candidates(
                object(),
                query="请说明作用机制、证据不确定性和最终建议",
                scope={"ordinary_kb_doc_ids": ["consensus"]},
                top_k=10,
                rerank_fn=scored_rerank,
                authorization_context=AUTH,
                provider_recall_budget=90,
                candidate_pool_limit=18,
            )

        self.assertIn(
            "final-recommendation",
            [item["chunk_id"] for item in dimensioned[:5]],
        )

    def test_expanded_postselection_never_reintroduces_reranker_rejections(self) -> None:
        gateway_candidates = [
            {
                "chunk_id": f"accepted-{index}",
                "doc_id": "accepted-doc",
                "doc_title": "已接受来源.pdf",
                "retrieval_tier": "canonical",
                "text": f"已接受证据 {index}",
                "retrieval_score": 1.0 - index / 100,
            }
            for index in range(10)
        ]
        gateway_candidates.append(
            {
                "chunk_id": "rejected-named-source",
                "doc_id": "rejected-doc",
                "doc_title": "点名来源.pdf",
                "retrieval_tier": "canonical",
                "text": "点名来源中的最终建议。",
                "retrieval_score": 0.01,
            }
        )

        def rejecting_reranker(_query, documents, *, top_k, text_key, score_key):
            return [
                {**item, score_key: 0.9 - index / 100}
                for index, item in enumerate(documents[:2])
            ]

        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_bundle(gateway_candidates),
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="请依据《点名来源》给出最终建议",
                scope={"ordinary_kb_doc_ids": ["accepted-doc", "rejected-doc"]},
                top_k=10,
                rerank_fn=rejecting_reranker,
                authorization_context=AUTH,
                provider_recall_budget=90,
                candidate_pool_limit=18,
            )

        self.assertEqual(
            [item["chunk_id"] for item in candidates],
            ["accepted-0", "accepted-1"],
        )
        self.assertTrue(all("_rerank_score" in item for item in candidates))
        self.assertEqual(meta["reranker_input_count"], 11)
        self.assertEqual(meta["reranker_output_count"], 2)
        self.assertEqual(meta["selected_candidate_count"], 2)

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
        self.assertEqual(meta["retrieval_status"], "complete")
        self.assertTrue(meta["ranking_degraded"])
        self.assertEqual(meta["reranker_skipped_reason"], "not_ready")
        self.assertFalse(meta["reranker_loaded_before"])
        self.assertFalse(meta["reranker_applied"])
        lazy_loader.assert_not_called()

    def test_degraded_retrieval_preserves_gateway_reserved_first_ten(self) -> None:
        target = {
            "chunk_id": "final-recommendation",
            "doc_id": "doc-1",
            "retrieval_tier": "canonical",
            "text": "氯吡格雷与PPI联用的循证最终建议。",
            "retrieval_score": 0.01,
        }
        noise = [
            {
                "chunk_id": f"dense-noise-{index}",
                "doc_id": "doc-1",
                "retrieval_tier": "canonical",
                "text": "奥美拉唑、艾司奥美拉唑、氯吡格雷与PPI的作用机制。",
                "retrieval_score": 1.0 - index / 100,
            }
            for index in range(17)
        ]
        bundle = _bundle([target, *noise])
        bundle.receipt["retrieval_status"] = "degraded"

        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=bundle,
        ):
            candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query=(
                    "奥美拉唑或艾司奥美拉唑与氯吡格雷联用PPI的"
                    "作用机制、证据不确定性和最终建议"
                ),
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                top_k=10,
                authorization_context=AUTH,
                provider_recall_budget=90,
                candidate_pool_limit=18,
            )

        self.assertEqual(candidates[0]["chunk_id"], "final-recommendation")
        self.assertEqual(
            [item["chunk_id"] for item in candidates],
            ["final-recommendation", *[f"dense-noise-{i}" for i in range(9)]],
        )
        self.assertEqual(meta["reranker_skipped_reason"], "retrieval_degraded")
        self.assertEqual(meta["reranker_input_count"], 0)
        self.assertEqual(meta["reranker_output_count"], 0)
        self.assertEqual(meta["selected_candidate_count"], 10)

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
            provider_recall_budget,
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
                "provider_recall_budget": provider_recall_budget,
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
                provider_recall_budget=90,
                candidate_pool_limit=18,
            )
            retrieve_dual_layer_candidates(
                object(),
                query="救援",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
                provider_recall_budget=90,
                candidate_pool_limit=18,
                deadline_monotonic=123.0,
                semantic_enabled=False,
            )

        self.assertIsNone(calls[0]["deadline_monotonic"])
        self.assertEqual(calls[0]["provider_recall_budget"], 90)
        self.assertEqual(calls[0]["candidate_budget"], 18)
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

    def test_query_embedding_failure_is_classified_and_forces_lexical_only(self) -> None:
        with patch(
            "app.services.document_dual_layer_rag_service.embed_texts_with_diagnostics",
            return_value=([[0.1]], "error", {"failure_kind": "http_status", "http_status": 503}),
        ), patch(
            "app.services.document_dual_layer_rag_service._gateway_kb_candidates",
            return_value=([], None),
        ) as gateway, patch(
            "app.services.document_dual_layer_rag_service._hydrate_approved_source_refs"
        ):
            _candidates, meta = retrieve_dual_layer_candidates(
                object(),
                query="问题",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
                prepare_query_embedding=True,
                rerank_fn=_stable_rerank,
            )

        kwargs = gateway.call_args.kwargs
        self.assertFalse(kwargs["semantic_enabled"])
        self.assertIsNone(kwargs["query_vector"])
        self.assertEqual(kwargs["query_embedding_status"], "error")
        self.assertEqual(meta["query_embedding_trace"]["failure_kind"], "http_status")
        self.assertGreaterEqual(meta["embedding_elapsed_ms"], 0)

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
        self.assertEqual(calls, 1)

    def test_unavailable_model_route_returns_generation_error_not_document_miss(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "候选正文",
        }
        retrieval_meta = {
            "retrieval_mode": "lexical_only",
            "reranker_applied": False,
            "query_embedding_status": "remote_ok",
            "embedding_elapsed_ms": 2.0,
            "total_retrieval_elapsed_ms": 4.0,
        }
        runtime_context: dict = {}
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="enforce"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile",
            return_value=(object(), object()),
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=([candidate], retrieval_meta),
        ), patch(
            "app.services.document_dual_layer_rag_service.open_answerability_runtime_session",
            side_effect=DocumentRagAnswerabilityUnavailable(
                "answerability_route_unavailable",
                telemetry={"failure_kind": "model_route"},
            ),
        ):
            result = run_dual_layer_rag(
                object(),
                question="候选正文是什么？",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
                answerability_runtime_context=runtime_context,
            )

        self.assertEqual(result["answer_status"], "generation_error")
        self.assertEqual(result["decision_status"], "model_error")
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(runtime_context["failure_kind"], "model_route")
        self.assertNotIn("answerability_failure_kind", result["retrieval_meta"])

    def test_embedding_failure_without_lexical_candidates_returns_retrieval_error(self) -> None:
        retrieval_meta = {
            "retrieval_mode": "lexical_only",
            "reranker_applied": False,
            "query_embedding_status": "timeout",
            "query_embedding_trace": {"failure_kind": "timeout"},
            "embedding_elapsed_ms": 3000.0,
            "total_retrieval_elapsed_ms": 3001.0,
        }
        runtime_context: dict = {}
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="enforce"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile",
            return_value=(object(), object()),
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=([], retrieval_meta),
        ), patch(
            "app.services.document_dual_layer_rag_service.open_answerability_runtime_session",
        ) as open_runtime:
            result = run_dual_layer_rag(
                object(),
                question="问题",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
                answerability_runtime_context=runtime_context,
            )

        open_runtime.assert_not_called()
        self.assertEqual(result["answer_status"], "retrieval_error")
        self.assertEqual(result["decision_status"], "retrieval_error")
        self.assertNotEqual(result["answer_status"], "not_found_in_document")
        self.assertEqual(runtime_context["failure_kind"], "embedding_timeout")

    def test_default_legacy_mode_keeps_mainline_transport_and_retrieval(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "候选正文",
        }
        retrieval_meta = {
            "retrieval_mode": "lexical_only",
            "reranker_applied": False,
        }

        def none_call(_context):
            return (
                {
                    "question_targets": [],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [],
                    "unresolved_claims": [],
                },
                {"llm_mode": "remote"},
            )

        runtime_context: dict = {}
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="legacy"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile"
        ) as resolve_profile, patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=([candidate], retrieval_meta),
        ) as retrieve:
            result = run_dual_layer_rag(
                object(),
                question="候选正文是什么？",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                answerability_call=none_call,
                authorization_context=AUTH,
                answerability_runtime_context=runtime_context,
            )

        resolve_profile.assert_not_called()
        self.assertFalse(retrieve.call_args.kwargs["prepare_query_embedding"])
        self.assertEqual(result["answer_status"], "not_found_in_document")
        self.assertEqual(runtime_context, {"mode": "legacy"})
        self.assertNotIn("answerability_runtime_mode", result["retrieval_meta"])
        self.assertNotIn("answerability_profile_status", result["retrieval_meta"])
        self.assertNotIn("embedding_elapsed_ms", result["retrieval_meta"])

    def test_evidence_only_runs_retrieval_without_answerability_or_rescue(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "chunk_id": "chunk-1",
            "evidence_tier": "source_document",
            "retrieval_tier": "canonical",
            "source_type": "paragraph",
            "text": "普通正文中的相关原文。",
        }
        retrieval_meta = {
            "retrieval_mode": "lexical_only",
            "reranker_applied": True,
            "total_retrieval_elapsed_ms": 4.0,
            "retrieval_receipt": {"contract_version": "document_retrieval_receipt/v1"},
        }
        calls = 0

        def forbidden_call(_context):
            nonlocal calls
            calls += 1
            raise AssertionError("evidence_only_must_not_call_answerability")

        related: dict = {}
        runtime: dict = {}
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_prose_response_mode="evidence_only",
                document_rag_answerability_runtime_mode="enforce",
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile"
        ) as resolve_profile, patch(
            "app.services.document_dual_layer_rag_service.open_answerability_runtime_session"
        ) as open_runtime, patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=([candidate], retrieval_meta),
        ) as retrieve:
            result = run_dual_layer_rag(
                object(),
                question="这个问题有哪些相关原文？",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                answerability_call=forbidden_call,
                authorization_context=AUTH,
                related_evidence_context=related,
                answerability_runtime_context=runtime,
            )

        self.assertEqual(calls, 0)
        resolve_profile.assert_not_called()
        open_runtime.assert_not_called()
        retrieve.assert_called_once()
        self.assertFalse(retrieve.call_args.kwargs["prepare_query_embedding"])
        self.assertEqual(result["answer_status"], "evidence_review_required")
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["answer_text"], "")
        self.assertEqual(result["answer_markdown"], "")
        self.assertEqual(result["selected_candidates"], [])
        self.assertEqual(result["evidence_tier"], "none")
        self.assertFalse(result["absence_proven"])
        self.assertEqual(result["answer_interpretation"], "related_evidence_only")
        self.assertEqual(
            result["retrieval_meta"]["target_rescue_skip_reason"],
            "prose_response_mode_evidence_only",
        )
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 0)
        self.assertEqual(result["retrieval_meta"]["structured_retry_count"], 0)
        self.assertEqual(related["winning_candidates"], [candidate])
        self.assertEqual(runtime["call_count"], 0)

    def test_evidence_only_without_candidates_stays_review_state(self) -> None:
        related: dict = {}
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_prose_response_mode="evidence_only",
                document_rag_answerability_runtime_mode="legacy",
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(
                [],
                {
                    "retrieval_mode": "lexical_only",
                    "reranker_applied": False,
                    "total_retrieval_elapsed_ms": 1.0,
                },
            ),
        ):
            result = run_dual_layer_rag(
                object(),
                question="问题",
                scope={},
                answerability_call=lambda _context: self.fail(
                    "answerability must stay disabled"
                ),
                authorization_context=AUTH,
                related_evidence_context=related,
            )

        self.assertEqual(result["answer_status"], "evidence_review_required")
        self.assertEqual(result["answerability"], "none")
        self.assertFalse(result["absence_proven"])
        self.assertIn("没有可供展示", result["missing_information"])
        self.assertEqual(related["winning_candidates"], [])

    def test_explicit_and_implicit_legacy_prose_modes_are_byte_identical(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "候选正文",
        }

        def execute(settings: SimpleNamespace) -> bytes:
            with patch(
                "app.services.document_dual_layer_rag_service.get_settings",
                return_value=settings,
            ), patch(
                "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
                return_value=(
                    [candidate],
                    {"retrieval_mode": "lexical_only", "reranker_applied": False},
                ),
            ):
                result = run_dual_layer_rag(
                    object(),
                    question="问题",
                    scope={},
                    answerability_call=lambda _context: (
                        {
                            "question_targets": [],
                            "retrieval_focus_terms": [],
                            "disposition_hint": "none",
                            "clarifying_question": "",
                            "resolved_claims": [],
                            "unresolved_claims": [],
                        },
                        {"llm_mode": "remote"},
                    ),
                    authorization_context=AUTH,
                )
            return json.dumps(
                result,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")

        implicit = execute(
            SimpleNamespace(document_rag_answerability_runtime_mode="legacy")
        )
        explicit = execute(
            SimpleNamespace(
                document_rag_prose_response_mode="legacy",
                document_rag_answerability_runtime_mode="legacy",
            )
        )
        self.assertEqual(explicit, implicit)

    def test_qualified_fallback_without_profile_uses_legacy(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "候选正文",
        }

        calls: list[dict] = []

        def none_call(context):
            calls.append(context)
            return (
                {
                    "question_targets": [],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [],
                    "unresolved_claims": [],
                },
                {"llm_mode": "remote"},
            )

        runtime_context: dict = {}
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="qualified_fallback"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile",
            side_effect=RuntimeError("no passing profile"),
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(
                [candidate],
                {"retrieval_mode": "lexical_only", "reranker_applied": False},
            ),
        ) as retrieve:
            result = run_dual_layer_rag(
                object(),
                question="候选正文是什么？",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                answerability_call=none_call,
                authorization_context=AUTH,
                answerability_runtime_context=runtime_context,
            )

        self.assertFalse(retrieve.call_args.kwargs["prepare_query_embedding"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["answer_status"], "not_found_in_document")
        self.assertEqual(runtime_context["mode"], "qualified_fallback")
        self.assertEqual(runtime_context["profile_status"], "unavailable")
        self.assertEqual(
            runtime_context["fallback_reason"],
            "qualified_profile_unavailable",
        )
        self.assertNotIn("answerability_profile_status", result["retrieval_meta"])
        self.assertNotIn("answerability_fallback_reason", result["retrieval_meta"])

    def test_qualified_fallback_with_passing_profile_uses_new_runtime(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "候选正文",
        }

        class RuntimeSession:
            def call_snapshot(self, _snapshot, *, stage):
                self.assert_stage = stage
                return (
                    {
                        "question_targets": [],
                        "retrieval_focus_terms": [],
                        "disposition_hint": "none",
                        "clarifying_question": "",
                        "resolved_claims": [],
                        "unresolved_claims": [],
                    },
                    {
                        "llm_mode": "remote",
                        "answerability_transport": "native_json_schema",
                        "answerability_call_count": 1,
                        "structured_retry_count": 0,
                    },
                )

            def telemetry(self):
                return {
                    "llm_mode": "remote",
                    "answerability_transport": "native_json_schema",
                    "answerability_call_count": 1,
                    "structured_retry_count": 0,
                }

        session = RuntimeSession()
        runtime_context: dict = {}
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="qualified_fallback"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile",
            return_value=(object(), object()),
        ), patch(
            "app.services.document_dual_layer_rag_service.open_answerability_runtime_session",
            return_value=session,
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(
                [candidate],
                {"retrieval_mode": "lexical_only", "reranker_applied": False},
            ),
        ) as retrieve:
            result = run_dual_layer_rag(
                object(),
                question="候选正文是什么？",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
                answerability_runtime_context=runtime_context,
            )

        self.assertTrue(retrieve.call_args.kwargs["prepare_query_embedding"])
        self.assertEqual(result["answer_status"], "not_found_in_document")
        self.assertEqual(runtime_context["profile_status"], "qualified")
        self.assertEqual(runtime_context["transport"], "native_json_schema")
        self.assertNotIn("answerability_transport", result["retrieval_meta"])
        self.assertEqual(session.assert_stage, "initial")

    def test_enforce_without_profile_returns_generation_error_before_retrieval(self) -> None:
        runtime_context: dict = {}
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="enforce"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile",
            side_effect=RuntimeError("no passing profile"),
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
        ) as retrieve:
            result = run_dual_layer_rag(
                object(),
                question="问题",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
                answerability_runtime_context=runtime_context,
            )

        retrieve.assert_not_called()
        self.assertEqual(result["answer_status"], "generation_error")
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(runtime_context["mode"], "enforce")
        self.assertEqual(runtime_context["failure_kind"], "model_route")
        self.assertNotIn("answerability_runtime_mode", result["retrieval_meta"])

    def test_legacy_mode_preserves_direct_evidence_receipt_and_preview_context(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "正文是答案",
        }
        receipt = {"receipt_hash": "sha256:legacy"}
        related: dict = {}

        def direct_call(_context):
            return (
                {
                    "question_targets": ["正文"],
                    "retrieval_focus_terms": [],
                    "disposition_hint": "none",
                    "clarifying_question": "",
                    "resolved_claims": [
                        {
                            "text": "正文是答案",
                            "question_span": "正文",
                            "target_text": "正文",
                            "supports": [
                                {
                                    "candidate_id": "candidate-1",
                                    "exact_quote": "正文是答案",
                                    "evidence_subject": "正文",
                                    "target_relation": "same_target",
                                }
                            ],
                        }
                    ],
                    "unresolved_claims": [],
                },
                {"llm_mode": "remote"},
            )

        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="legacy"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(
                [candidate],
                {
                    "retrieval_mode": "lexical_only",
                    "reranker_applied": False,
                    "retrieval_receipt": receipt,
                },
            ),
        ):
            result = run_dual_layer_rag(
                object(),
                question="正文是什么？",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                answerability_call=direct_call,
                authorization_context=AUTH,
                related_evidence_context=related,
            )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(result["answer_text"], "正文是答案")
        self.assertEqual(result["selected_candidates"], [candidate])
        self.assertIs(result["retrieval_meta"]["retrieval_receipt"], receipt)
        self.assertEqual(related["winning_candidates"], [candidate])

    def test_qualified_host_validation_failure_fails_closed_before_rescue_or_preview(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "正文内容。",
        }
        related: dict = {}
        runtime_context: dict = {}

        class RuntimeSession:
            def call_snapshot(self, _snapshot, *, stage):
                self.stages.append(stage)
                return (
                    {
                        "question_targets": ["正文"],
                        "retrieval_focus_terms": ["正文"],
                        "disposition_hint": "none",
                        "clarifying_question": "",
                        "resolved_claims": [
                            {
                                "text": "结论",
                                "question_span": "正文",
                                "target_text": "正文",
                                "supports": [
                                    {
                                        "candidate_id": "unknown",
                                        "exact_quote": "正文内容。",
                                        "evidence_subject": "正文",
                                        "target_relation": "same_target",
                                    }
                                ],
                            }
                        ],
                        "unresolved_claims": [],
                    },
                    {
                        "llm_mode": "remote",
                        "answerability_call_count": len(self.stages),
                        "structured_retry_count": 0,
                        "answerability_attempts": self._attempts(),
                    },
                )

            def __init__(self):
                self.stages: list[str] = []

            def _attempts(self):
                return [
                    {
                        "stage": stage,
                        "attempt_index": 0,
                        "interface_retry": False,
                        "status": "success",
                        "failure_kind": None,
                        "schema_success": True,
                    }
                    for stage in self.stages
                ]

            def telemetry(self):
                return {
                    "llm_mode": "remote",
                    "answerability_call_count": len(self.stages),
                    "structured_retry_count": 0,
                    "answerability_attempts": self._attempts(),
                }

        session = RuntimeSession()
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="enforce"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile",
            return_value=(object(), object()),
        ), patch(
            "app.services.document_dual_layer_rag_service.open_answerability_runtime_session",
            return_value=session,
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(
                [candidate],
                {"retrieval_mode": "lexical_only", "reranker_applied": False},
            ),
        ) as retrieve:
            result = run_dual_layer_rag(
                object(),
                question="正文说明了什么？",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                authorization_context=AUTH,
                related_evidence_context=related,
                answerability_runtime_context=runtime_context,
            )

        self.assertEqual(retrieve.call_count, 1)
        self.assertEqual(session.stages, ["initial"])
        self.assertEqual(result["answer_status"], "generation_error")
        self.assertEqual(result["decision_status"], "model_error")
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["selected_candidates"], [])
        self.assertEqual(result["routing_trace"]["support_outcome"], "generation_error")
        expected_rescue_state = {
            "target_rescue_attempted": False,
            "target_rescue_applied": False,
            "target_rescue_added_count": 0,
            "target_rescue_skip_reason": "upstream_runtime_failure",
        }
        self.assertEqual(
            {
                key: result["retrieval_meta"].get(key)
                for key in expected_rescue_state
            },
            expected_rescue_state,
        )
        self.assertEqual(
            {
                key: result["routing_trace"].get(key)
                for key in expected_rescue_state
            },
            expected_rescue_state,
        )
        self.assertTrue(related["skip_preview"])
        self.assertEqual(runtime_context["failure_kind"], "host_validation")
        self.assertTrue(runtime_context["schema_success"])
        self.assertFalse(runtime_context["host_validation_success"])
        self.assertEqual(runtime_context["call_count"], 1)
        self.assertEqual(runtime_context["retry_count"], 0)
        self.assertEqual(
            [attempt["stage"] for attempt in runtime_context["attempts"]],
            ["initial"],
        )

    def test_target_rescue_host_validation_failure_preserves_attempt_state(self) -> None:
        initial = _rescue_candidate(
            "initial",
            "initial-chunk",
            "药物相关但剂量不足。",
        )
        rescued = _rescue_candidate(
            "rescued",
            "rescue-chunk",
            "药物剂量为每日一次。",
        )
        invalid_rescue_payload = _answerability_payload([rescued])
        invalid_rescue_payload["resolved_claims"][0]["supports"][0][
            "candidate_id"
        ] = "unknown"
        related: dict = {}
        runtime_context: dict = {}

        class RuntimeSession:
            def __init__(self):
                self.stages: list[str] = []

            def _attempts(self):
                return [
                    {
                        "stage": stage,
                        "attempt_index": 0,
                        "interface_retry": False,
                        "status": "success",
                        "failure_kind": None,
                        "schema_success": True,
                    }
                    for stage in self.stages
                ]

            def telemetry(self):
                return {
                    "llm_mode": "remote",
                    "answerability_call_count": len(self.stages),
                    "structured_retry_count": 0,
                    "answerability_attempts": self._attempts(),
                }

            def call_snapshot(self, _snapshot, *, stage):
                self.stages.append(stage)
                payload = (
                    _answerability_payload()
                    if stage == "initial"
                    else invalid_rescue_payload
                )
                return payload, self.telemetry()

        session = RuntimeSession()
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="enforce"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.resolve_qualified_answerability_profile",
            return_value=(object(), object()),
        ), patch(
            "app.services.document_dual_layer_rag_service.open_answerability_runtime_session",
            return_value=session,
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            side_effect=[
                (
                    [initial],
                    _retrieval_meta([initial], query="药物剂量如何？"),
                ),
                (
                    [rescued],
                    _retrieval_meta([rescued], query="药物 剂量"),
                ),
            ],
        ) as retrieve:
            result = run_dual_layer_rag(
                object(),
                question="药物剂量如何？",
                scope={},
                authorization_context=AUTH,
                related_evidence_context=related,
                answerability_runtime_context=runtime_context,
            )

        self.assertEqual(retrieve.call_count, 2)
        self.assertEqual(session.stages, ["initial", "target_rescue"])
        self.assertEqual(result["decision_status"], "model_error")
        self.assertEqual(result["answer_status"], "generation_error")
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["answer_text"], "")
        self.assertEqual(result["selected_candidates"], [])
        expected_rescue_state = {
            "target_rescue_attempted": True,
            "target_rescue_applied": False,
            "target_rescue_added_count": 1,
            "target_rescue_skip_reason": "target_rescue_host_validation_failed",
        }
        self.assertEqual(
            {
                key: result["retrieval_meta"].get(key)
                for key in expected_rescue_state
            },
            expected_rescue_state,
        )
        self.assertEqual(
            {
                key: result["routing_trace"].get(key)
                for key in expected_rescue_state
            },
            expected_rescue_state,
        )
        self.assertEqual(
            result["retrieval_meta"]["initial_candidate_ids"], ["initial"]
        )
        self.assertEqual(
            result["retrieval_meta"]["rescue_candidate_ids"], ["rescued"]
        )
        self.assertEqual(
            result["retrieval_meta"]["rescue_retrieval_mode"], "lexical_only"
        )
        self.assertEqual(
            result["routing_trace"]["support_outcome"], "generation_error"
        )
        self.assertEqual(runtime_context["failure_kind"], "host_validation")
        self.assertEqual(runtime_context["call_count"], 2)
        self.assertEqual(runtime_context["retry_count"], 0)
        self.assertEqual(
            [attempt["stage"] for attempt in runtime_context["attempts"]],
            ["initial", "target_rescue"],
        )
        self.assertTrue(related["skip_preview"])

        from app.services.document_grounded_chat_service import (
            _format_dual_layer_answer,
        )

        public_answer = _format_dual_layer_answer(result)
        self.assertEqual(public_answer["knowledge_citations"], [])
        self.assertEqual(public_answer["raw_block_matches"], [])

    def test_legacy_host_validation_behavior_remains_base_compatible(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "正文内容。",
        }
        runtime_context: dict = {}
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=SimpleNamespace(
                document_rag_answerability_runtime_mode="legacy"
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(
                [candidate],
                {"retrieval_mode": "lexical_only", "reranker_applied": False},
            ),
        ):
            result = run_dual_layer_rag(
                object(),
                question="正文说明了什么？",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                answerability_call=lambda _context: (
                    {
                        "question_targets": ["正文"],
                        "retrieval_focus_terms": [],
                        "disposition_hint": "none",
                        "clarifying_question": "",
                        "resolved_claims": [
                            {
                                "text": "结论",
                                "question_span": "正文",
                                "target_text": "正文",
                                "supports": [
                                    {
                                        "candidate_id": "unknown",
                                        "exact_quote": "正文内容。",
                                        "evidence_subject": "正文",
                                        "target_relation": "same_target",
                                    }
                                ],
                            }
                        ],
                        "unresolved_claims": [],
                    },
                    {"llm_mode": "remote"},
                ),
                authorization_context=AUTH,
                answerability_runtime_context=runtime_context,
            )

        self.assertEqual(result["answer_status"], "not_found_in_document")
        self.assertNotEqual(result["answer_status"], "generation_error")
        self.assertIn(
            "candidate_unknown_or_not_visible",
            result["retrieval_meta"]["support_rejection_codes"],
        )
        self.assertEqual(runtime_context, {"mode": "legacy"})

    def test_answer_generation_does_not_retry_or_change_semantic_snapshot(self) -> None:
        contexts: list[dict] = []

        def generate(context):
            contexts.append(context)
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

        self.assertEqual(len(contexts), 1)
        self.assertEqual(len(contexts[0]["candidates"]), 8)
        self.assertEqual(len(contexts[0]["candidates"][0]["text"]), 1200)
        self.assertEqual(
            len(contexts[0]["candidates"][0]["parent_context"]["text"]),
            1200,
        )
        self.assertNotIn("_structured_transport", contexts[0])
        self.assertEqual(result["selected_candidate_ids"], ["candidate-4"])
        self.assertEqual(meta["structured_retry_count"], 0)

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

    def test_related_evidence_context_captures_winning_candidates_without_public_leak(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "evidence_tier": "source_document",
            "text": "检索到的相关正文，但不足以形成答案。",
        }
        runtime_context: dict[str, object] = {"stale": True}
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(
                [candidate],
                {"retrieval_mode": "lexical_only", "reranker_applied": False},
            ),
        ):
            result = run_dual_layer_rag(
                object(),
                question="文档是否回答了这个问题？",
                scope={},
                answerability_call=lambda _context: (
                    {
                        "question_targets": [],
                        "retrieval_focus_terms": [],
                        "disposition_hint": "none",
                        "clarifying_question": "",
                        "resolved_claims": [],
                        "unresolved_claims": [],
                    },
                    {"llm_mode": "remote"},
                ),
                authorization_context=AUTH,
                related_evidence_context=runtime_context,
            )

        self.assertEqual(runtime_context["winning_candidates"], [candidate])
        self.assertEqual(runtime_context["resolved_claim_count"], 0)
        self.assertNotIn("stale", runtime_context)
        self.assertNotIn("related_evidence_context", result)
        self.assertNotIn("winning_candidates", result)
        self.assertFalse(result["retrieval_meta"]["target_rescue_attempted"])
        self.assertFalse(result["retrieval_meta"]["target_rescue_applied"])
        self.assertEqual(result["retrieval_meta"]["target_rescue_added_count"], 0)
        self.assertEqual(
            result["retrieval_meta"]["target_rescue_skip_reason"],
            "ineligible_focus_or_retry",
        )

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

    def _run_receipt_rescue(
        self,
        *,
        initial_candidates: list[dict],
        rescue_candidates: list[dict],
        rescue_selected: list[dict],
        initial_meta: dict | None = None,
        rescue_meta: dict | None = None,
        rescue_wins: bool = True,
        related_evidence_context: dict | None = None,
    ) -> dict:
        metas = [
            initial_meta
            or _retrieval_meta(initial_candidates, query="药物剂量如何？"),
            rescue_meta
            or _retrieval_meta(rescue_candidates, query="药物 剂量"),
        ]
        retrieval_results = [initial_candidates, rescue_candidates]
        answer_payloads = [
            _answerability_payload(),
            _answerability_payload(rescue_selected if rescue_wins else []),
        ]

        def retrieve(_conn, **_kwargs):
            index = 2 - len(retrieval_results)
            return retrieval_results.pop(0), metas[index]

        def answer(_context):
            return answer_payloads.pop(0), {"llm_mode": "mock"}

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            side_effect=retrieve,
        ):
            return run_dual_layer_rag(
                object(),
                question="药物剂量如何？",
                scope={},
                answerability_call=answer,
                authorization_context=AUTH,
                related_evidence_context=related_evidence_context,
            )

    def _valid_receipt_chain_result(
        self,
        *,
        mixed_support: bool = False,
    ) -> tuple[dict, dict, dict]:
        initial = _rescue_candidate(
            "initial",
            "initial-chunk",
            "药物初始材料。",
        )
        rescued = _rescue_candidate(
            "rescued",
            "rescue-chunk",
            "药物有明确剂量。",
        )
        selected = [initial, rescued] if mixed_support else [rescued]
        return (
            self._run_receipt_rescue(
                initial_candidates=[initial],
                rescue_candidates=[rescued],
                rescue_selected=selected,
            ),
            initial,
            rescued,
        )

    def test_one_lexical_rescue_appends_without_replacing_initial_candidates(self) -> None:
        initial = _rescue_candidate(
            "compound",
            "initial-chunk",
            "头孢他啶-阿维巴坦剂量。",
        )
        rescued = _rescue_candidate(
            "single",
            "rescue-chunk",
            "头孢他啶在 CRRT 时推荐 2 g。",
        )
        retrieval_calls: list[dict] = []

        def retrieve(_conn, **kwargs):
            retrieval_calls.append(kwargs)
            current = [initial] if len(retrieval_calls) == 1 else [rescued]
            return (
                current,
                _retrieval_meta(
                    current,
                    query=(
                        "CRRT 时头孢他啶剂量？"
                        if len(retrieval_calls) == 1
                        else "头孢他啶 CRRT 剂量"
                    ),
                ),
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
        chain = result["retrieval_meta"]["retrieval_receipt_chain"]
        self.assertEqual(
            chain["selected_candidate_coverage"],
            [{
                "candidate_id": "single",
                "retrieval_candidate_id": "rescue-chunk",
                "candidate_scope_hash": _receipt_hash(
                    rescued["exact_evidence_scope"]
                ),
                "receipt_hash": _retrieval_meta(
                    [rescued], query="头孢他啶 CRRT 剂量"
                )["retrieval_receipt"]["receipt_hash"],
                "retrieval_stage": "target_rescue",
            }],
        )
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 2)
        self.assertTrue(result["retrieval_meta"]["target_rescue_attempted"])
        self.assertTrue(result["retrieval_meta"]["target_rescue_applied"])
        self.assertEqual(
            result["retrieval_meta"]["retrieval_provenance_mode"],
            "receipt_chain",
        )
        self.assertEqual(
            result["retrieval_meta"]["retrieval_receipt_role"],
            "initial_stage",
        )
        self.assertTrue(result["routing_trace"]["target_rescue_attempted"])
        self.assertTrue(result["routing_trace"]["target_rescue_applied"])
        self.assertIsNone(result["routing_trace"]["target_rescue_skip_reason"])
        self.assertEqual(
            [item["candidate_id"] for item in answer_contexts[1]["candidates"]],
            ["compound", "single"],
        )
        self.assertFalse(retrieval_calls[1]["semantic_enabled"])
        self.assertIsNotNone(retrieval_calls[1]["deadline_monotonic"])

    def test_no_rescue_preserves_initial_receipt_exactly(self) -> None:
        initial = _rescue_candidate(
            "initial",
            "initial-chunk",
            "药物初始依据。",
        )
        initial_meta = _retrieval_meta([initial], query="药物剂量如何？")
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=([initial], initial_meta),
        ):
            result = run_dual_layer_rag(
                object(),
                question="药物剂量如何？",
                scope={},
                answerability_call=lambda _context: (
                    _answerability_payload([initial], focus_terms=[]),
                    {"llm_mode": "mock"},
                ),
                authorization_context=AUTH,
            )

        self.assertEqual(
            result["retrieval_meta"]["retrieval_receipt"],
            initial_meta["retrieval_receipt"],
        )
        self.assertFalse(result["retrieval_meta"]["target_rescue_attempted"])
        self.assertFalse(result["retrieval_meta"]["target_rescue_applied"])
        self.assertFalse(result["routing_trace"]["target_rescue_attempted"])
        self.assertFalse(result["routing_trace"]["target_rescue_applied"])
        self.assertNotIn("retrieval_receipt_chain", result["retrieval_meta"])
        self.assertNotIn("retrieval_provenance_mode", result["retrieval_meta"])

    def test_rescue_not_winning_preserves_initial_receipt_exactly(self) -> None:
        initial = _rescue_candidate("initial", "initial-chunk", "药物初始材料。")
        rescued = _rescue_candidate("rescued", "rescue-chunk", "药物补充材料。")
        initial_meta = _retrieval_meta([initial], query="药物剂量如何？")

        runtime_context: dict = {}
        result = self._run_receipt_rescue(
            initial_candidates=[initial],
            rescue_candidates=[rescued],
            rescue_selected=[],
            initial_meta=initial_meta,
            rescue_wins=False,
            related_evidence_context=runtime_context,
        )

        self.assertEqual(result["answerability"], "none")
        self.assertEqual(
            result["retrieval_meta"]["retrieval_receipt"],
            initial_meta["retrieval_receipt"],
        )
        self.assertTrue(result["retrieval_meta"]["target_rescue_attempted"])
        self.assertFalse(result["retrieval_meta"]["target_rescue_applied"])
        self.assertEqual(result["retrieval_meta"]["target_rescue_added_count"], 1)
        self.assertEqual(
            result["routing_trace"]["target_rescue_attempted"],
            result["retrieval_meta"]["target_rescue_attempted"],
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_applied"],
            result["retrieval_meta"]["target_rescue_applied"],
        )
        self.assertEqual(
            result["retrieval_meta"]["target_rescue_skip_reason"],
            "target_rescue_not_better",
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_added_count"],
            result["retrieval_meta"]["target_rescue_added_count"],
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_skip_reason"],
            result["retrieval_meta"]["target_rescue_skip_reason"],
        )
        self.assertEqual(runtime_context["winning_candidates"], [initial])
        self.assertNotIn("retrieval_receipt_chain", result["retrieval_meta"])

    def test_rescue_winner_with_initial_and_rescue_support_has_full_coverage(self) -> None:
        initial = _rescue_candidate(
            "initial",
            "initial-chunk",
            "药物需依据肾功能调整剂量。",
        )
        rescued = _rescue_candidate(
            "rescued",
            "rescue-chunk",
            "药物在 CRRT 时有明确剂量。",
        )

        runtime_context: dict = {}
        result = self._run_receipt_rescue(
            initial_candidates=[initial],
            rescue_candidates=[rescued],
            rescue_selected=[initial, rescued],
            related_evidence_context=runtime_context,
        )

        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(
            [item["candidate_id"] for item in result["selected_candidates"]],
            ["initial", "rescued"],
        )
        chain = result["retrieval_meta"]["retrieval_receipt_chain"]
        self.assertEqual(
            [entry["retrieval_stage"] for entry in chain["receipts"]],
            ["initial", "target_rescue"],
        )
        coverage = chain["selected_candidate_coverage"]
        self.assertEqual(
            {entry["candidate_id"] for entry in coverage},
            {"initial", "rescued"},
        )
        self.assertEqual(
            {entry["retrieval_stage"] for entry in coverage},
            {"initial", "target_rescue"},
        )
        self.assertEqual(
            resolve_authoritative_retrieval_provenance(
                result["retrieval_meta"],
                selected_candidates=result["selected_candidates"],
            ),
            chain,
        )
        self.assertTrue(result["retrieval_meta"]["target_rescue_attempted"])
        self.assertTrue(result["retrieval_meta"]["target_rescue_applied"])
        self.assertEqual(result["retrieval_meta"]["target_rescue_added_count"], 1)
        self.assertIsNone(result["retrieval_meta"]["target_rescue_skip_reason"])
        self.assertEqual(
            result["routing_trace"]["target_rescue_attempted"],
            result["retrieval_meta"]["target_rescue_attempted"],
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_applied"],
            result["retrieval_meta"]["target_rescue_applied"],
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_added_count"],
            result["retrieval_meta"]["target_rescue_added_count"],
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_skip_reason"],
            result["retrieval_meta"]["target_rescue_skip_reason"],
        )
        self.assertEqual(runtime_context["winning_candidates"], [initial, rescued])
        from app.services.document_grounded_chat_service import (
            _format_dual_layer_answer,
        )

        public_answer = _format_dual_layer_answer(result)
        self.assertEqual(public_answer["answer_text"], result["answer_text"])
        self.assertEqual(len(public_answer["raw_block_matches"]), 2)
        self.assertEqual(
            public_answer["retrieval_meta"]["retrieval_receipt_chain"],
            chain,
        )

    def test_rescue_scope_mismatch_keeps_initial_none_decision(self) -> None:
        initial = _rescue_candidate("initial", "initial-chunk", "药物初始材料。")
        rescued = _rescue_candidate("rescued", "rescue-chunk", "药物有明确剂量。")

        result = self._run_receipt_rescue(
            initial_candidates=[initial],
            rescue_candidates=[rescued],
            rescue_selected=[rescued],
            rescue_meta=_retrieval_meta(
                [rescued],
                query="药物 剂量",
                authorization_scope_hash="sha256:other-scope",
            ),
        )

        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["selected_candidates"], [])
        self.assertTrue(result["retrieval_meta"]["target_rescue_attempted"])
        self.assertFalse(result["retrieval_meta"]["target_rescue_applied"])
        self.assertEqual(result["retrieval_meta"]["target_rescue_added_count"], 1)
        self.assertEqual(
            result["routing_trace"]["target_rescue_attempted"],
            result["retrieval_meta"]["target_rescue_attempted"],
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_applied"],
            result["retrieval_meta"]["target_rescue_applied"],
        )
        self.assertEqual(
            result["retrieval_meta"]["target_rescue_skip_reason"],
            "target_rescue_not_adopted_receipt_unavailable",
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_added_count"],
            result["retrieval_meta"]["target_rescue_added_count"],
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_skip_reason"],
            result["retrieval_meta"]["target_rescue_skip_reason"],
        )
        self.assertNotIn("retrieval_receipt_chain", result["retrieval_meta"])

    def test_rescue_exception_is_attempted_but_not_applied(self) -> None:
        initial = _rescue_candidate("initial", "initial-chunk", "药物初始材料。")
        initial_meta = _retrieval_meta([initial], query="药物剂量如何？")
        retrieval_calls = 0

        def retrieve(_conn, **_kwargs):
            nonlocal retrieval_calls
            retrieval_calls += 1
            if retrieval_calls == 1:
                return [initial], initial_meta
            raise RuntimeError("bounded rescue failure")

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            side_effect=retrieve,
        ):
            result = run_dual_layer_rag(
                object(),
                question="药物剂量如何？",
                scope={},
                answerability_call=lambda _context: (
                    _answerability_payload(),
                    {"llm_mode": "mock"},
                ),
                authorization_context=AUTH,
            )

        self.assertEqual(retrieval_calls, 2)
        self.assertTrue(result["retrieval_meta"]["target_rescue_attempted"])
        self.assertFalse(result["retrieval_meta"]["target_rescue_applied"])
        self.assertEqual(
            result["retrieval_meta"]["target_rescue_skip_reason"],
            "RuntimeError",
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_attempted"],
            result["retrieval_meta"]["target_rescue_attempted"],
        )
        self.assertEqual(
            result["routing_trace"]["target_rescue_applied"],
            result["retrieval_meta"]["target_rescue_applied"],
        )

    def test_authoritative_provenance_resolver_keeps_single_receipt_compatibility(self) -> None:
        receipt = {"contract_version": "document_retrieval_receipt/v1"}
        self.assertIs(
            resolve_authoritative_retrieval_provenance(
                {"retrieval_receipt": receipt}
            ),
            receipt,
        )
        self.assertIs(
            resolve_authoritative_retrieval_provenance(
                {
                    "retrieval_provenance_mode": "single_receipt",
                    "retrieval_receipt": receipt,
                }
            ),
            receipt,
        )
        with self.assertRaises(RetrievalProvenanceError):
            resolve_authoritative_retrieval_provenance(
                {"retrieval_provenance_mode": "receipt_chain"}
            )
        with self.assertRaises(RetrievalProvenanceError):
            resolve_authoritative_retrieval_provenance(
                {
                    "retrieval_receipt": receipt,
                    "retrieval_receipt_chain": {},
                }
            )

    def test_authoritative_resolver_accepts_exact_selected_candidate_coverage(self) -> None:
        result, _initial, _rescued = self._valid_receipt_chain_result(
            mixed_support=True
        )

        self.assertIs(
            resolve_authoritative_retrieval_provenance(
                result["retrieval_meta"],
                selected_candidates=result["selected_candidates"],
            ),
            result["retrieval_meta"]["retrieval_receipt_chain"],
        )

    def test_authoritative_resolver_rejects_missing_or_nonexact_coverage(self) -> None:
        result, initial, rescued = self._valid_receipt_chain_result()
        valid_meta = result["retrieval_meta"]
        selected = result["selected_candidates"]
        valid_entry = valid_meta["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ][0]
        initial_receipt = valid_meta["retrieval_receipt"]

        invalid_metas: dict[str, dict] = {}

        empty_coverage = copy.deepcopy(valid_meta)
        empty_coverage["retrieval_receipt_chain"]["selected_candidate_coverage"] = []
        invalid_metas["empty_coverage"] = empty_coverage

        nonexistent_candidate = copy.deepcopy(valid_meta)
        nonexistent_candidate["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ][0]["candidate_id"] = "not-selected"
        invalid_metas["nonexistent_candidate"] = nonexistent_candidate

        duplicate_candidate = copy.deepcopy(valid_meta)
        duplicate_candidate["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ].append(copy.deepcopy(valid_entry))
        invalid_metas["duplicate_candidate_id"] = duplicate_candidate

        wrong_retrieval_candidate = copy.deepcopy(valid_meta)
        wrong_retrieval_candidate["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ][0]["retrieval_candidate_id"] = "unknown-chunk"
        invalid_metas["wrong_retrieval_candidate_id"] = wrong_retrieval_candidate

        wrong_stage = copy.deepcopy(valid_meta)
        wrong_stage["retrieval_receipt_chain"]["selected_candidate_coverage"][0][
            "retrieval_stage"
        ] = "unknown"
        invalid_metas["wrong_stage"] = wrong_stage

        wrong_receipt_hash = copy.deepcopy(valid_meta)
        wrong_receipt_hash["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ][0]["receipt_hash"] = "sha256:wrong"
        invalid_metas["wrong_receipt_hash"] = wrong_receipt_hash

        wrong_scope_hash = copy.deepcopy(valid_meta)
        wrong_scope_hash["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ][0]["candidate_scope_hash"] = "sha256:wrong"
        invalid_metas["wrong_scope_hash"] = wrong_scope_hash

        missing_field = copy.deepcopy(valid_meta)
        missing_field["retrieval_receipt_chain"]["selected_candidate_coverage"][
            0
        ].pop("receipt_hash")
        invalid_metas["missing_coverage_field"] = missing_field

        extra_coverage = copy.deepcopy(valid_meta)
        extra_coverage["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ].append({
            "candidate_id": "unused-initial",
            "retrieval_candidate_id": initial["chunk_id"],
            "candidate_scope_hash": _receipt_hash(initial["exact_evidence_scope"]),
            "receipt_hash": initial_receipt["receipt_hash"],
            "retrieval_stage": "initial",
        })
        invalid_metas["extra_unselected_candidate"] = extra_coverage

        for name, retrieval_meta in invalid_metas.items():
            with self.subTest(case=name):
                with self.assertRaises(RetrievalProvenanceError):
                    resolve_authoritative_retrieval_provenance(
                        retrieval_meta,
                        selected_candidates=selected,
                    )

        with self.subTest(case="selected_candidates_not_provided"):
            with self.assertRaisesRegex(
                RetrievalProvenanceError,
                "retrieval_provenance_selected_candidates_missing",
            ):
                resolve_authoritative_retrieval_provenance(valid_meta)
        with self.subTest(case="selected_candidates_empty"):
            with self.assertRaisesRegex(
                RetrievalProvenanceError,
                "retrieval_provenance_selected_candidates_missing",
            ):
                resolve_authoritative_retrieval_provenance(
                    valid_meta,
                    selected_candidates=[],
                )
        with self.subTest(case="selected_candidate_missing_chunk_id"):
            invalid_selected = [copy.deepcopy(rescued)]
            invalid_selected[0].pop("chunk_id")
            with self.assertRaises(RetrievalProvenanceError):
                resolve_authoritative_retrieval_provenance(
                    valid_meta,
                    selected_candidates=invalid_selected,
                )
        with self.subTest(case="selected_candidate_missing_exact_scope"):
            invalid_selected = [copy.deepcopy(rescued)]
            invalid_selected[0].pop("exact_evidence_scope")
            with self.assertRaises(RetrievalProvenanceError):
                resolve_authoritative_retrieval_provenance(
                    valid_meta,
                    selected_candidates=invalid_selected,
                )
        with self.subTest(case="duplicate_selected_candidate_id"):
            with self.assertRaises(RetrievalProvenanceError):
                resolve_authoritative_retrieval_provenance(
                    valid_meta,
                    selected_candidates=[rescued, copy.deepcopy(rescued)],
                )
        with self.subTest(case="conflicting_selected_candidate_identity"):
            conflicting = copy.deepcopy(rescued)
            conflicting["chunk_id"] = "different-chunk"
            with self.assertRaises(RetrievalProvenanceError):
                resolve_authoritative_retrieval_provenance(
                    valid_meta,
                    selected_candidates=[rescued, conflicting],
                )

    def test_authoritative_resolver_rejects_missing_final_candidate_coverage(self) -> None:
        result, _initial, _rescued = self._valid_receipt_chain_result(
            mixed_support=True
        )
        retrieval_meta = copy.deepcopy(result["retrieval_meta"])
        retrieval_meta["retrieval_receipt_chain"][
            "selected_candidate_coverage"
        ].pop()

        with self.assertRaises(RetrievalProvenanceError):
            resolve_authoritative_retrieval_provenance(
                retrieval_meta,
                selected_candidates=result["selected_candidates"],
            )

    def test_authoritative_resolver_revalidates_receipt_identity(self) -> None:
        result, initial, _rescued = self._valid_receipt_chain_result()
        selected = result["selected_candidates"]
        valid_meta = result["retrieval_meta"]

        candidate_count_mismatch = copy.deepcopy(valid_meta)
        rescue_receipt = candidate_count_mismatch["retrieval_receipt_chain"][
            "receipts"
        ][1]["receipt"]
        rescue_receipt["candidate_scope_hashes"] = []
        rescue_payload = {
            key: value for key, value in rescue_receipt.items() if key != "receipt_hash"
        }
        rescue_receipt["receipt_hash"] = _receipt_hash(rescue_payload)

        within_stage_scope_conflict = copy.deepcopy(valid_meta)
        rescue_receipt = within_stage_scope_conflict["retrieval_receipt_chain"][
            "receipts"
        ][1]["receipt"]
        rescue_receipt["candidate_ids"] = ["rescue-chunk", "rescue-chunk"]
        rescue_receipt["candidate_scope_hashes"] = [
            _receipt_hash(_exact_scope("rescue-chunk")),
            "sha256:conflicting-scope",
        ]
        rescue_payload = {
            key: value for key, value in rescue_receipt.items() if key != "receipt_hash"
        }
        rescue_receipt["receipt_hash"] = _receipt_hash(rescue_payload)

        cross_stage_scope_conflict = copy.deepcopy(valid_meta)
        rescue_receipt = cross_stage_scope_conflict["retrieval_receipt_chain"][
            "receipts"
        ][1]["receipt"]
        rescue_receipt["candidate_ids"] = [initial["chunk_id"]]
        rescue_payload = {
            key: value for key, value in rescue_receipt.items() if key != "receipt_hash"
        }
        rescue_receipt["receipt_hash"] = _receipt_hash(rescue_payload)

        wrong_contract = copy.deepcopy(valid_meta)
        rescue_receipt = wrong_contract["retrieval_receipt_chain"]["receipts"][1][
            "receipt"
        ]
        rescue_receipt["contract_version"] = "document_retrieval_receipt/v0"
        rescue_payload = {
            key: value for key, value in rescue_receipt.items() if key != "receipt_hash"
        }
        rescue_receipt["receipt_hash"] = _receipt_hash(rescue_payload)

        tampered_hash = copy.deepcopy(valid_meta)
        tampered_hash["retrieval_receipt_chain"]["receipts"][1]["receipt"][
            "receipt_hash"
        ] = "sha256:tampered"

        unknown_stage = copy.deepcopy(valid_meta)
        unknown_stage["retrieval_receipt_chain"]["receipts"].append(
            copy.deepcopy(
                unknown_stage["retrieval_receipt_chain"]["receipts"][1]
            )
        )
        unknown_stage["retrieval_receipt_chain"]["receipts"][2][
            "retrieval_stage"
        ] = "third_stage"

        for name, retrieval_meta in {
            "candidate_scope_count_mismatch": candidate_count_mismatch,
            "within_stage_scope_conflict": within_stage_scope_conflict,
            "cross_stage_scope_conflict": cross_stage_scope_conflict,
            "wrong_contract": wrong_contract,
            "tampered_receipt_hash": tampered_hash,
            "unknown_third_stage": unknown_stage,
        }.items():
            with self.subTest(case=name):
                with self.assertRaises(RetrievalProvenanceError):
                    resolve_authoritative_retrieval_provenance(
                        retrieval_meta,
                        selected_candidates=selected,
                    )

    def test_rescue_unknown_receipt_candidate_keeps_initial_none_decision(self) -> None:
        initial = _rescue_candidate("initial", "initial-chunk", "药物初始材料。")
        rescued = _rescue_candidate("rescued", "rescue-chunk", "药物有明确剂量。")

        result = self._run_receipt_rescue(
            initial_candidates=[initial],
            rescue_candidates=[rescued],
            rescue_selected=[rescued],
            rescue_meta=_retrieval_meta(
                [rescued],
                query="药物 剂量",
                candidate_ids=["unknown-chunk"],
            ),
        )

        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["answer_text"], "")
        self.assertEqual(
            result["retrieval_meta"]["target_rescue_skip_reason"],
            "target_rescue_not_adopted_receipt_unavailable",
        )

    def test_conflicting_duplicate_receipt_candidate_identity_fails_closed(self) -> None:
        initial = _rescue_candidate(
            "initial",
            "shared-chunk",
            "药物初始材料。",
            scope=_exact_scope("initial-scope"),
        )
        rescued = _rescue_candidate(
            "rescued",
            "shared-chunk",
            "药物有明确剂量。",
            scope=_exact_scope("rescue-scope"),
        )

        result = self._run_receipt_rescue(
            initial_candidates=[initial],
            rescue_candidates=[rescued],
            rescue_selected=[rescued],
        )

        self.assertEqual(result["answerability"], "none")
        self.assertEqual(
            result["retrieval_meta"]["target_rescue_skip_reason"],
            "target_rescue_not_adopted_receipt_unavailable",
        )
        self.assertNotIn("retrieval_receipt_chain", result["retrieval_meta"])

    def test_tampered_rescue_receipt_hash_fails_closed(self) -> None:
        initial = _rescue_candidate("initial", "initial-chunk", "药物初始材料。")
        rescued = _rescue_candidate("rescued", "rescue-chunk", "药物有明确剂量。")
        rescue_meta = _retrieval_meta([rescued], query="药物 剂量")
        rescue_meta["retrieval_receipt"]["receipt_hash"] = "sha256:tampered"

        result = self._run_receipt_rescue(
            initial_candidates=[initial],
            rescue_candidates=[rescued],
            rescue_selected=[rescued],
            rescue_meta=rescue_meta,
        )

        self.assertEqual(result["answerability"], "none")
        self.assertEqual(
            result["retrieval_meta"]["target_rescue_skip_reason"],
            "target_rescue_not_adopted_receipt_unavailable",
        )

    def test_rescue_receipt_for_different_query_fails_closed(self) -> None:
        initial = _rescue_candidate("initial", "initial-chunk", "药物初始材料。")
        rescued = _rescue_candidate("rescued", "rescue-chunk", "药物有明确剂量。")

        result = self._run_receipt_rescue(
            initial_candidates=[initial],
            rescue_candidates=[rescued],
            rescue_selected=[rescued],
            rescue_meta=_retrieval_meta(
                [rescued],
                query="另一条并未执行的检索",
            ),
        )

        self.assertEqual(result["answerability"], "none")
        self.assertEqual(
            result["retrieval_meta"]["target_rescue_skip_reason"],
            "target_rescue_not_adopted_receipt_unavailable",
        )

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
        self.assertFalse(result["retrieval_meta"]["target_rescue_attempted"])
        self.assertFalse(result["retrieval_meta"]["target_rescue_applied"])
        self.assertFalse(result["routing_trace"]["target_rescue_attempted"])
        self.assertFalse(result["routing_trace"]["target_rescue_applied"])
        self.assertEqual(result["retrieval_meta"]["target_rescue_skip_reason"], "window_full")
        self.assertEqual(result["retrieval_meta"]["retrieved_candidate_count"], 8)
        self.assertEqual(result["retrieval_meta"]["visible_candidate_count"], 8)


if __name__ == "__main__":
    unittest.main()
