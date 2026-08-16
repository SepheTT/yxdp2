from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from app.services.document_dual_layer_rag_service import (
    _default_answerability_v2_call,
    _grounding_aware_hybrid_order,
    _normalize_hit,
    _v2_constrained_response_schema,
    assemble_fast_candidate_pool,
    assess_answerability,
    assess_answerability_v2,
    retrieve_dual_layer_candidates,
    retrieve_dual_layer_candidates_v2,
    run_dual_layer_rag,
)
from app.services.document_retrieval_gateway import (
    AuthorizationContext,
    RetrievedContextBundle,
)


_AUTHORIZATION_CONTEXT = AuthorizationContext(
    kind="user_chat",
    actor_user_id="user-1",
)


def _retrieved_context_bundle(
    candidates: list[dict],
    *,
    parent_contexts: tuple[dict, ...] = (),
    limitations: tuple[str, ...] = (),
    source_meta: dict | None = None,
) -> RetrievedContextBundle:
    return RetrievedContextBundle(
        candidates=tuple(candidates),
        parent_contexts=parent_contexts,
        resolved_scope=None,
        trace={
            "retrieval_contract_version": "document_retrieval_gateway/v3",
            "authorization_scope_hash": "sha256:test-scope",
            "provider": {"document_source": source_meta or {}},
        },
        receipt={"contract_version": "document_retrieval_receipt/v1"},
        limitations=limitations,
    )


def _rerank(query, documents, *, top_k, text_key, score_key):
    del query, text_key
    return [{**document, score_key: 0.9 - index * 0.1} for index, document in enumerate(documents[:top_k])]


class DocumentGroundedDualLayerRagTests(unittest.TestCase):
    def test_normalize_preserves_exact_gateway_candidate_identity(self) -> None:
        scope = {
            "doc_id": "doc-1",
            "active_parse_run_id": "parse-1",
            "active_projection_id": "projection-1",
            "retrieval_tier": "canonical",
        }
        gateway_candidate = {
            "chunk_id": "child-1",
            "child_id": "child-1",
            "doc_id": "doc-1",
            # Exact-clause rows have no legacy run_id alias.
            "parse_run_id": "parse-1",
            "projection_id": "projection-1",
            "retrieval_tier": "canonical",
            "semantic_parent_id": "parent-1",
            "child_order_in_parent": 0,
            "source_unit_id": "unit-1",
            "page_no": 10,
            "paragraph_id": "paragraph-1",
            "evidence_text_hash": "sha256:evidence",
            "text": "6.3 共识意见：药物治疗是主要方法。",
            "child_identity": {
                "child_id": "child-1",
                "semantic_parent_id": "parent-1",
                "child_order_in_parent": 0,
            },
            "source_identity": {
                "doc_id": "doc-1",
                "source_unit_id": "unit-1",
                "page_no": 10,
                "paragraph_id": "paragraph-1",
                "evidence_text_hash": "sha256:evidence",
                "exact_evidence_scope": dict(scope),
            },
            "exact_evidence_scope": dict(scope),
        }

        normalized = _normalize_hit(gateway_candidate, tier="source_document")

        self.assertIsNone(normalized["run_id"])
        self.assertEqual(normalized["parse_run_id"], "parse-1")
        self.assertEqual(normalized["projection_id"], "projection-1")
        self.assertEqual(normalized["exact_evidence_scope"], scope)
        self.assertEqual(
            normalized["source_identity"]["exact_evidence_scope"], scope
        )
        self.assertEqual(
            normalized["child_identity"], gateway_candidate["child_identity"]
        )

        drifted_scope = {**scope, "active_projection_id": "projection-2"}
        drifted = _normalize_hit(
            {
                **gateway_candidate,
                "projection_id": "projection-2",
                "exact_evidence_scope": drifted_scope,
                "source_identity": {
                    **gateway_candidate["source_identity"],
                    "exact_evidence_scope": drifted_scope,
                },
            },
            tier="source_document",
        )
        self.assertNotEqual(normalized["candidate_id"], drifted["candidate_id"])

    def test_v2_parent_context_is_context_only_and_not_public_retrieval_meta(self) -> None:
        candidate = {
            "candidate_id": "candidate-1",
            "chunk_id": "child-1",
            "source_chunk_id": "child-1",
            "doc_id": "doc-1",
            "evidence_tier": "source_document",
            "text": "药物治疗是主要方法。",
        }
        parent = {
            "semantic_parent_id": "parent-1",
            "context_text": "章节标题和相邻上下文。",
            "hit_child_ids": ["child-1"],
            "context_is_evidence": False,
        }
        decision = {
            "decision_status": "ok",
            "answerability": "direct",
            "resolved_claims": [{
                "question_unit_id": "q1",
                "text": "药物治疗是主要方法。",
                "supports": [{
                    "candidate_id": "candidate-1",
                    "exact_quote": "药物治疗是主要方法。",
                }],
            }],
            "unresolved_claims": [],
            "clarifying_question": "",
            "audit": {"duration_ms": 0},
        }
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates_v2",
            return_value=(
                [candidate],
                [candidate],
                {
                    "retrieval_mode": "hybrid",
                    "_parent_contexts": [parent],
                    "retrieval_deadline_exceeded": False,
                },
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service.assess_answerability_v2",
            return_value=(decision, {"llm_mode": "mock"}),
        ) as assess:
            result = run_dual_layer_rag(
                object(),
                question="主要方法是什么？",
                scope={"ordinary_kb_doc_ids": ["doc-1"]},
                use_v2=True,
                authorization_context=_AUTHORIZATION_CONTEXT,
            )

        self.assertEqual(
            assess.call_args.kwargs["context_extra"]["parent_contexts"],
            [parent],
        )
        self.assertNotIn("_parent_contexts", result["retrieval_meta"])
        self.assertEqual(result["resolved_claims"][0]["supports"][0]["candidate_id"], "candidate-1")

    def test_prose_scope_excludes_raw_table_candidates_before_answerability(self) -> None:
        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_retrieved_context_bundle([
                {
                    "chunk_id": "prose",
                    "paragraph_id": "p:1",
                    "retrieval_tier": "canonical",
                    "text": "正文证据",
                },
                {
                    "chunk_id": "table",
                    "paragraph_id": "table:t1:row:1",
                    "retrieval_tier": "canonical",
                    "text": "表格行",
                },
            ]),
        ), patch(
            "app.services.document_dual_layer_rag_service._hydrate_approved_source_refs"
        ):
            candidates, _meta = retrieve_dual_layer_candidates(
                object(),
                query="问题",
                scope={
                    "ordinary_kb_doc_ids": ["doc-1"],
                    "exclude_raw_structural_candidates": True,
                },
                rerank_fn=_rerank,
                authorization_context=_AUTHORIZATION_CONTEXT,
            )

        self.assertEqual(["prose"], [candidate["chunk_id"] for candidate in candidates])

    def test_v2_retrieval_budgets_are_configurable(self) -> None:
        from app.core.config import get_settings

        with patch.dict(
            os.environ,
            {
                "DEFAULT_AGENT_KB_QUERY_EMBEDDING_TIMEOUT_SECONDS": "2.8",
                "DEFAULT_AGENT_KB_RETRIEVAL_DEADLINE_SECONDS": "3.9",
            },
            clear=False,
        ):
            get_settings.cache_clear()
            settings = get_settings()
            self.assertEqual(
                settings.default_agent_kb_query_embedding_timeout_seconds,
                2.8,
            )
            self.assertEqual(
                settings.default_agent_kb_retrieval_deadline_seconds,
                3.9,
            )
        get_settings.cache_clear()

    def test_v2_qwen_uses_deterministic_controls(self) -> None:
        with patch(
            "app.services.document_dual_layer_rag_service.get_llm_client",
        ) as get_client:
            get_client.return_value.call_structured.return_value = ({}, {})
            _default_answerability_v2_call({
                "question": "问题",
                "candidates": [],
            })

        kwargs = get_client.return_value.call_structured.call_args.kwargs
        self.assertTrue(kwargs["deterministic"])
        self.assertNotIn("temperature", kwargs)
        self.assertNotIn("top_p", kwargs)
        self.assertNotIn("seed", kwargs)

    def test_v2_schema_bounds_claims_by_question_units_and_one_support(self) -> None:
        schema = _v2_constrained_response_schema(
            [{
                "candidate_id": "a",
                "extractive_spans": ["原文 A"],
            }],
            question=(
                "配伍禁忌是什么意思？奥美拉唑和5%葡萄糖可以吗？"
                "并说明pH依据。请只依据当前可读正式知识库或文献原文回答。"
            ),
        )

        claims = schema["properties"]["resolved_claims"]
        self.assertEqual(claims["maxItems"], 3)
        self.assertEqual(
            claims["items"]["properties"]["supports"]["maxItems"],
            1,
        )
        self.assertEqual(
            claims["items"]["properties"]["supports"]["items"]["properties"][
                "exact_quote"
            ]["enum"],
            ["原文 A"],
        )
        self.assertIn(
            "question_unit_id",
            claims["items"]["required"],
        )
        self.assertEqual(
            claims["items"]["properties"]["question_unit_id"]["enum"],
            ["q1", "q2", "q3"],
        )

    def test_v2_three_adapters_reuse_one_query_embedding(self) -> None:
        from app.core.config import get_settings

        vector = [0.0] * int(get_settings().embedding_dim)
        with patch(
            "app.services.document_dual_layer_rag_service.embed_texts_with_status",
            return_value=([vector], "remote_ok"),
        ) as embed, patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_retrieved_context_bundle([
                {
                    "chunk_id": "ordinary",
                    "retrieval_tier": "canonical",
                    "text": "普通证据",
                },
                {
                    "chunk_id": "approved",
                    "retrieval_tier": "approved_derived",
                    "text": "审核证据",
                },
                {
                    "chunk_id": "source",
                    "run_id": "run-1",
                    "retrieval_tier": "document_source",
                    "text": "原文证据",
                },
            ], parent_contexts=({
                "semantic_parent_id": "parent-1",
                "context_text": "相邻段落只作为上下文",
                "hit_child_ids": ["ordinary"],
                "context_is_evidence": False,
            },), source_meta={
                "retrieval_mode": "hybrid",
                "embedding_status": "remote_ok",
            }),
        ) as gateway_search, patch(
            "app.services.document_dual_layer_rag_service._hydrate_approved_source_refs"
        ):
            _fast, full, meta = retrieve_dual_layer_candidates_v2(
                object(),
                query="查询",
                scope={
                    "ordinary_kb_doc_ids": ["ordinary-doc"],
                    "distilled_kb_doc_ids": ["approved-doc"],
                    "document_source_run_ids": ["run-1"],
                },
                authorization_context=_AUTHORIZATION_CONTEXT,
            )

        embed.assert_called_once()
        self.assertEqual(embed.call_args.kwargs["timeout"], 2.5)
        self.assertEqual(len(full), 3)
        self.assertTrue(meta["query_embedding_reused"])
        gateway_search.assert_called_once()
        self.assertEqual(gateway_search.call_args.kwargs["query"], "查询")
        self.assertIs(
            gateway_search.call_args.kwargs["authorization_context"],
            _AUTHORIZATION_CONTEXT,
        )
        self.assertEqual(
            gateway_search.call_args.kwargs["requested_scope"].requested_doc_ids,
            ("ordinary-doc", "approved-doc"),
        )
        self.assertEqual(
            gateway_search.call_args.kwargs["requested_scope"].document_source_run_ids,
            ("run-1",),
        )
        self.assertIs(gateway_search.call_args.kwargs["query_vector"], vector)
        self.assertEqual(
            gateway_search.call_args.kwargs["query_embedding_status"],
            "remote_ok",
        )
        self.assertTrue(gateway_search.call_args.kwargs["semantic_enabled"])
        self.assertEqual(gateway_search.call_args.kwargs["candidate_budget"], 36)
        self.assertEqual(gateway_search.call_args.kwargs["context_token_budget"], 3200)
        self.assertEqual(meta["parent_context_count"], 1)
        self.assertFalse(meta["_parent_contexts"][0]["context_is_evidence"])

    def test_v2_uses_original_user_question_as_primary_retrieval_query(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        quote = "注射用奥美拉唑钠溶于5%葡萄糖注射液后应在6 h内使用。"
        candidates = [{
            "candidate_id": "source",
            "source_chunk_id": "source",
            "evidence_tier": "source_document",
            "text": quote,
        }]
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates_v2",
            return_value=(
                candidates,
                candidates,
                {
                    "retrieval_mode": "hybrid",
                    "semantic_degraded": False,
                    "retrieval_deadline_exceeded": False,
                },
            ),
        ) as retrieve, patch(
            "app.services.document_dual_layer_rag_service._v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question="配伍禁忌是什么意思？奥美拉唑和5%浓度的葡萄糖可以吗？",
                retrieval_query="静脉药物相容性稳定性",
                scope={},
                answerability_call=lambda _context: ({
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "partial",
                    "resolved_claims": [{
                        "question_unit_id": "q2",
                        "supports": [{
                            "candidate_id": "source",
                            "exact_quote": quote,
                        }],
                    }],
                    "unresolved_claims": [{
                        "question_unit_id": "q1",
                        "text": "配伍禁忌是什么意思",
                        "reason": "not_found",
                    }],
                    "clarifying_question": "",
                }, {"llm_mode": "remote"}),
            )

        self.assertEqual(
            retrieve.call_args.kwargs["query"],
            "配伍禁忌是什么意思？奥美拉唑和5%浓度的葡萄糖可以吗？",
        )
        self.assertEqual(result["evidence_query"], retrieve.call_args.kwargs["query"])
        self.assertEqual(
            result["retrieval_meta"]["query_source"],
            "user_question_primary",
        )
        self.assertFalse(result["retrieval_meta"]["agent_retrieval_query_used"])

    def test_v2_uses_agent_query_only_as_strong_extractive_supplement(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        original_question = "奥美拉唑和5%葡萄糖可以配伍使用吗？"
        agent_query = "奥美拉唑 5%葡萄糖 配伍 溶媒"
        weak = [{
            "candidate_id": "weak",
            "source_chunk_id": "weak",
            "evidence_tier": "source_document",
            "doc_title": "质子泵抑制剂相互作用",
            "text": (
                "(5)奥美拉唑通过CYP3A4酶代谢，竞争性抑制其他药物代谢，"
                "使用时需监测血药浓度。"
            ),
        }]
        exact_quote = (
            "注射用奥美拉唑钠（仅供静脉滴注）"
            "溶于5%葡萄糖注射液后应在6 h内使用"
        )
        strong = [{
            "candidate_id": "strong",
            "source_chunk_id": "strong",
            "evidence_tier": "source_document",
            "doc_title": "质子泵抑制剂临床应用指导原则",
            "text": f"{exact_quote}。",
        }]
        contexts: list[dict] = []

        def answerability(context):
            contexts.append(context)
            return ({
                "contract_version": "default_agent_kb_decision_v2",
                "decision_status": "ok",
                "answerability": "direct",
                "resolved_claims": [{
                    "question_unit_id": "q1",
                    "supports": [{
                        "candidate_id": "strong",
                        "exact_quote": exact_quote,
                    }],
                }],
                "unresolved_claims": [],
                "clarifying_question": "",
            }, {"llm_mode": "remote"})

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates_v2",
            side_effect=[
                (
                    weak,
                    weak,
                    {
                        "retrieval_mode": "hybrid",
                        "semantic_degraded": False,
                        "retrieval_deadline_exceeded": False,
                    },
                ),
                (
                    strong,
                    strong,
                    {
                        "retrieval_mode": "hybrid",
                        "query_embedding_status": "remote_ok",
                        "adapter_timings_ms": {"query_embedding": 10},
                        "semantic_degraded": False,
                        "retrieval_deadline_exceeded": False,
                    },
                ),
            ],
        ) as retrieve, patch(
            "app.services.document_dual_layer_rag_service._v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question=original_question,
                retrieval_query=agent_query,
                scope={},
                answerability_call=answerability,
            )

        self.assertEqual(
            [call.kwargs["query"] for call in retrieve.call_args_list],
            [original_question, agent_query],
        )
        self.assertNotIn("semantic_enabled", retrieve.call_args_list[0].kwargs)
        self.assertFalse(
            retrieve.call_args_list[1].kwargs["semantic_enabled"]
        )
        self.assertEqual(
            contexts[0]["candidates"][0]["candidate_id"],
            "strong",
        )
        self.assertTrue(result["retrieval_meta"]["agent_retrieval_query_used"])
        self.assertEqual(
            result["retrieval_meta"]["agent_retrieval_query_usage"],
            "supplemental_lexical_only",
        )
        self.assertEqual(result["evidence_query"], original_question)

    def test_v2_supplemental_is_intentional_lexical_only_not_degradation(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        question = "奥美拉唑和5%葡萄糖可以配伍吗？"
        weak = [{
            "candidate_id": "weak",
            "source_chunk_id": "weak",
            "evidence_tier": "source_document",
            "text": "一般用药原则。",
        }]
        quote = "奥美拉唑静滴可使用100mL 5%葡萄糖。"
        strong = [{
            "candidate_id": "strong",
            "source_chunk_id": "strong",
            "evidence_tier": "source_document",
            "text": quote,
        }]
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates_v2",
            side_effect=[
                (
                    weak,
                    weak,
                    {
                        "retrieval_mode": "hybrid",
                        "semantic_degraded": False,
                        "retrieval_deadline_exceeded": False,
                    },
                ),
                (
                    strong,
                    strong,
                    {
                        "retrieval_mode": "lexical_only",
                        "query_embedding_status": "skipped_supplemental_lexical",
                        "semantic_degraded": False,
                        "semantic_degradation_reason": "",
                        "retrieval_deadline_exceeded": False,
                    },
                ),
            ],
        ), patch(
            "app.services.document_dual_layer_rag_service._v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question=question,
                retrieval_query="奥美拉唑 5%葡萄糖 配伍 溶媒",
                scope={},
                answerability_call=lambda _context: ({
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": "strong",
                            "exact_quote": quote,
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                }, {"llm_mode": "remote"}),
            )

        self.assertFalse(result["retrieval_meta"]["semantic_degraded"])
        self.assertEqual(
            result["retrieval_meta"]["supplemental_query_embedding_status"],
            "skipped_supplemental_lexical",
        )
        self.assertEqual(
            result["retrieval_meta"]["supplemental_retrieval_mode"],
            "lexical_only",
        )

    def test_v2_lexical_only_supplement_skips_embedding_and_semantic_search(self) -> None:
        from types import SimpleNamespace

        settings = SimpleNamespace(
            embedding_model_name="bge-m3",
            embedding_dim=1024,
            embedding_timeout_seconds=30,
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            default_agent_kb_retrieval_deadline_seconds=3.5,
        )
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=settings,
        ), patch(
            "app.services.document_dual_layer_rag_service.embed_texts_with_status",
        ) as embed, patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_retrieved_context_bundle(
                [],
                source_meta={
                    "retrieval_mode": "lexical_only",
                    "embedding_status": "skipped_supplemental_lexical",
                },
            ),
        ) as gateway_search:
            _fast, _full, meta = retrieve_dual_layer_candidates_v2(
                object(),
                query="奥美拉唑 5%葡萄糖 配伍 溶媒",
                scope={
                    "ordinary_kb_doc_ids": ["ordinary"],
                    "document_source_run_ids": ["run-1"],
                },
                semantic_enabled=False,
                authorization_context=_AUTHORIZATION_CONTEXT,
            )

        embed.assert_not_called()
        gateway_search.assert_called_once()
        self.assertIs(
            gateway_search.call_args.kwargs["authorization_context"],
            _AUTHORIZATION_CONTEXT,
        )
        self.assertFalse(gateway_search.call_args.kwargs["semantic_enabled"])
        self.assertIsNone(gateway_search.call_args.kwargs["query_vector"])
        self.assertEqual(
            gateway_search.call_args.kwargs["query_embedding_status"],
            "skipped_supplemental_lexical",
        )
        self.assertEqual(gateway_search.call_args.kwargs["candidate_budget"], 36)
        self.assertEqual(
            meta["query_embedding_status"],
            "skipped_supplemental_lexical",
        )
        self.assertFalse(meta["semantic_degraded"])
        self.assertEqual(meta["adapter_timings_ms"]["query_embedding"], 0)

    def test_v2_embedding_timeout_marks_semantic_degradation(self) -> None:
        from types import SimpleNamespace

        settings = SimpleNamespace(
            embedding_model_name="bge-m3",
            embedding_dim=1024,
            embedding_timeout_seconds=30,
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            default_agent_kb_retrieval_deadline_seconds=3.5,
        )
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=settings,
        ), patch(
            "app.services.document_dual_layer_rag_service.embed_texts_with_status",
            return_value=([[0.0] * 1024], "timeout"),
        ), patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_retrieved_context_bundle(
                [],
                source_meta={
                    "retrieval_mode": "lexical_only",
                    "embedding_status": "timeout",
                },
            ),
        ) as gateway_search, patch(
            "app.services.document_dual_layer_rag_service._hydrate_approved_source_refs"
        ):
            _fast, _full, meta = retrieve_dual_layer_candidates_v2(
                object(),
                query="奥美拉唑和5%葡萄糖可以吗？",
                scope={
                    "ordinary_kb_doc_ids": ["ordinary"],
                    "distilled_kb_doc_ids": ["approved"],
                    "document_source_run_ids": ["run-1"],
                },
                authorization_context=_AUTHORIZATION_CONTEXT,
            )

        self.assertEqual(meta["retrieval_mode"], "lexical_only")
        self.assertTrue(meta["semantic_degraded"])
        self.assertEqual(
            meta["semantic_degradation_reason"],
            "query_embedding_timeout",
        )
        self.assertEqual(meta["query_embedding_timeout_ms"], 2500)
        self.assertEqual(meta["retrieval_deadline_ms"], 3500)
        self.assertIsNone(gateway_search.call_args.kwargs["query_vector"])
        self.assertEqual(
            gateway_search.call_args.kwargs["query_embedding_status"],
            "timeout",
        )

    def test_v2_does_not_start_retrieval_adapters_after_deadline(self) -> None:
        from types import SimpleNamespace

        settings = SimpleNamespace(
            embedding_model_name="bge-m3",
            embedding_dim=1024,
            embedding_timeout_seconds=30,
            default_agent_kb_query_embedding_timeout_seconds=0.1,
            default_agent_kb_retrieval_deadline_seconds=0.1,
        )
        monotonic_values = [0.0, 0.0, *([0.2] * 20)]
        with patch(
            "app.services.document_dual_layer_rag_service.get_settings",
            return_value=settings,
        ), patch(
            "app.services.document_dual_layer_rag_service.embed_texts_with_status",
            return_value=([[0.0] * 1024], "timeout"),
        ), patch(
            "app.services.document_dual_layer_rag_service.time.monotonic",
            side_effect=monotonic_values,
        ), patch(
            "app.services.document_dual_layer_rag_service.search_documents",
        ) as gateway_search, patch(
            "app.services.document_dual_layer_rag_service._hydrate_approved_source_refs"
        ):
            _fast, full, meta = retrieve_dual_layer_candidates_v2(
                object(),
                query="问题",
                scope={
                    "ordinary_kb_doc_ids": ["ordinary"],
                    "distilled_kb_doc_ids": ["approved"],
                    "document_source_run_ids": ["run-1"],
                },
                authorization_context=_AUTHORIZATION_CONTEXT,
            )

        self.assertEqual(full, [])
        self.assertTrue(meta["retrieval_deadline_exceeded"])
        gateway_search.assert_not_called()

    def test_v2_pg_adapter_deadline_cancels_and_fails_closed(self) -> None:
        import threading
        import time
        from contextlib import contextmanager

        from app.services.document_dual_layer_rag_service import (
            _run_retrieval_adapter_with_deadline,
        )

        class QueryCanceled(Exception):
            pass

        class FakeConnection:
            def __init__(self) -> None:
                self.cancelled = threading.Event()
                self.transaction_exited = False
                self.executed: list[tuple[str, tuple]] = []

            def execute(self, sql, params=()):
                self.executed.append((sql, params))

                class Cursor:
                    @staticmethod
                    def fetchone():
                        return {"statement_timeout": "0"}

                return Cursor()

            def cancel_safe(self) -> None:
                self.cancelled.set()

            @contextmanager
            def transaction(self):
                try:
                    yield
                finally:
                    self.transaction_exited = True

        conn = FakeConnection()

        def blocked_pg_call():
            self.assertTrue(conn.cancelled.wait(timeout=0.5))
            raise QueryCanceled("statement cancelled")

        started = time.monotonic()
        result, timed_out = _run_retrieval_adapter_with_deadline(
            conn,
            deadline_monotonic=started + 0.02,
            call=blocked_pg_call,
            fallback=[],
        )

        self.assertEqual(result, [])
        self.assertTrue(timed_out)
        self.assertTrue(conn.cancelled.is_set())
        self.assertTrue(conn.transaction_exited)
        self.assertEqual(conn.executed[0][0], "SHOW statement_timeout")
        self.assertEqual(
            conn.executed[1][0],
            "SELECT set_config('statement_timeout', %s, true)",
        )
        self.assertLess(time.monotonic() - started, 0.5)

    def test_v2_semantic_degradation_does_not_start_deep_rerank(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        fast = [{
            "candidate_id": "fast",
            "source_chunk_id": "fast",
            "evidence_tier": "source_document",
            "text": "候选未覆盖全部问题。",
        }]
        all_candidates = [
            *fast,
            {
                "candidate_id": "omitted",
                "source_chunk_id": "omitted",
                "evidence_tier": "source_document",
                "text": "省略候选。",
            },
        ]
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates_v2",
            return_value=(
                fast,
                all_candidates,
                {
                    "retrieval_mode": "lexical_only",
                    "semantic_degraded": True,
                    "semantic_degradation_reason": "query_embedding_timeout",
                    "retrieval_deadline_exceeded": False,
                },
            ),
        ) as retrieve, patch(
            "app.services.document_dual_layer_rag_service._v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question="奥美拉唑和5%葡萄糖可以配伍吗？",
                retrieval_query="Agent 改写词",
                scope={},
                rerank_fn=lambda *_args, **_kwargs: self.fail(
                    "degraded retrieval must not start deep rerank"
                ),
                answerability_call=lambda _context: ({
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "none",
                    "resolved_claims": [],
                    "unresolved_claims": [{
                        "question_unit_id": "q1",
                        "text": "奥美拉唑和5%葡萄糖可以配伍吗",
                        "reason": "not_found",
                    }],
                    "clarifying_question": "",
                }, {"llm_mode": "remote"}),
            )

        self.assertEqual(result["retrieval_path"], "fast")
        self.assertTrue(result["retrieval_meta"]["semantic_degraded"])
        self.assertEqual(result["timings_ms"]["rerank"], 0)
        retrieve.assert_called_once()

    def test_v2_none_with_no_extractive_omitted_candidate_stays_fast(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        fast = [{
            "candidate_id": "fast",
            "source_chunk_id": "fast",
            "evidence_tier": "source_document",
            "doc_title": "办公地址",
            "text": "青年楼405室。",
        }]
        all_candidates = [
            *fast,
            {
                "candidate_id": "omitted",
                "source_chunk_id": "omitted",
                "evidence_tier": "source_document",
                "doc_title": "会议通知",
                "text": "会议于周五下午举行。",
            },
        ]
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates_v2",
            return_value=(
                fast,
                all_candidates,
                {
                    "retrieval_mode": "hybrid",
                    "semantic_degraded": False,
                    "retrieval_deadline_exceeded": False,
                },
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service._v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question="奥美拉唑和5%葡萄糖可以配伍吗？",
                retrieval_query="Agent 改写词",
                scope={},
                rerank_fn=lambda *_args, **_kwargs: self.fail(
                    "irrelevant omitted candidates must not start BGE rerank"
                ),
                answerability_call=lambda _context: ({
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "none",
                    "resolved_claims": [],
                    "unresolved_claims": [{
                        "question_unit_id": "q1",
                        "text": "奥美拉唑和5%葡萄糖可以配伍吗",
                        "reason": "not_found",
                    }],
                    "clarifying_question": "",
                }, {"llm_mode": "remote"}),
            )

        self.assertEqual(result["retrieval_path"], "fast")
        self.assertEqual(result["retrieval_meta"]["deep_candidate_count"], 0)
        self.assertTrue(result["retrieval_meta"]["bge_reranker_skipped"])
        self.assertEqual(result["timings_ms"]["rerank"], 0)

    def test_v2_hybrid_grounding_order_reuses_one_candidate_set(self) -> None:
        ranked = _grounding_aware_hybrid_order(
            "奥美拉唑 5%葡萄糖 配伍 相容性",
            [
                {
                    "chunk_id": "irrelevant",
                    "doc_title": "办公地址",
                    "text": "青年楼 405 室",
                    "retrieval_score": 0.99,
                },
                {
                    "chunk_id": "supported",
                    "doc_title": "质子泵抑制剂临床应用指导原则",
                    "text": (
                        "注射用奥美拉唑钠应溶于100 mL 0.9%氯化钠注射液"
                        "或100 mL 5%葡萄糖注射液中。"
                    ),
                    "retrieval_score": 0.40,
                },
            ],
            2,
        )

        self.assertEqual(ranked[0]["chunk_id"], "supported")
        self.assertEqual(
            ranked[0]["_hybrid_score_before_grounding"],
            0.40,
        )
        self.assertIn("_grounding_score", ranked[0])

    def test_v2_fast_pool_round_robins_three_source_buckets(self) -> None:
        def candidate(candidate_id: str) -> dict:
            return {
                "candidate_id": candidate_id,
                "source_chunk_id": candidate_id,
                "doc_id": candidate_id.split("-")[0],
            }

        fast, full, omitted = assemble_fast_candidate_pool(
            {
                "approved_knowledge": [candidate("a-1"), candidate("a-2")],
                "ordinary_kb": [candidate("o-1"), candidate("o-2")],
                "document_source": [candidate("d-1"), candidate("d-2")],
            },
            limit=4,
        )

        self.assertEqual(
            [item["candidate_id"] for item in fast],
            ["a-1", "o-1", "d-1", "a-2"],
        )
        self.assertEqual(
            [item["candidate_id"] for item in full],
            ["a-1", "o-1", "d-1", "a-2", "o-2", "d-2"],
        )
        self.assertEqual(omitted, 2)

    def test_v2_direct_never_loads_reranker_even_with_omitted_candidates(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        quote = "奥美拉唑静滴可使用100mL 5%葡萄糖。"
        fast = [{
            "candidate_id": "c-1",
            "source_chunk_id": "c-1",
            "evidence_tier": "source_document",
            "text": quote,
        }]
        all_candidates = [
            *fast,
            {
                "candidate_id": "c-omitted",
                "source_chunk_id": "c-omitted",
                "evidence_tier": "source_document",
                "text": "冲突 fixture 位于 omitted candidate。",
            },
        ]
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates_v2",
            return_value=(
                fast,
                all_candidates,
                {
                    "retrieval_mode": "hybrid",
                    "reranker_applied": False,
                    "candidate_counts": {},
                    "omitted_candidate_count": 1,
                },
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service._v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question="奥美拉唑和5%葡萄糖可以配伍吗？",
                retrieval_query=None,
                scope={},
                rerank_fn=lambda *_args, **_kwargs: self.fail("reranker must not run"),
                answerability_call=lambda _context: ({
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "text": quote,
                        "supports": [{"candidate_id": "c-1", "exact_quote": quote}],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                }, {"llm_mode": "remote"}),
            )

        self.assertEqual(result["retrieval_path"], "fast")
        self.assertEqual(result["timings_ms"]["rerank"], 0)
        self.assertFalse(result["corpus_conflict_exhaustive"])
        self.assertEqual(result["omitted_candidate_count"], 1)

    def test_v2_partial_deep_only_rechecks_unresolved_and_freezes_resolved(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        first_quote = "配伍禁忌是指药物混合后发生不良反应。"
        deep_question = "奥美拉唑能否使用5%葡萄糖注射液"
        deep_quote = (
            "注射用奥美拉唑钠（仅供静脉滴注）"
            "溶于5%葡萄糖注射液后应在6 h内使用"
        )
        all_candidates = [
            {
                "candidate_id": f"c-{index}",
                "source_chunk_id": f"c-{index}",
                "evidence_tier": "source_document",
                "doc_title": (
                    "质子泵抑制剂临床应用指导原则"
                    if index == 13
                    else "测试文档"
                ),
                "text": (
                    first_quote
                    if index == 1
                    else f"{deep_quote}。"
                    if index == 13
                    else f"候选 {index}"
                ),
            }
            for index in range(1, 14)
        ]
        contexts: list[dict] = []

        def answerability(context):
            contexts.append(context)
            if len(contexts) == 1:
                return ({
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "partial",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "text": first_quote,
                        "supports": [{"candidate_id": "c-1", "exact_quote": first_quote}],
                    }],
                    "unresolved_claims": [{
                        "question_unit_id": "q2",
                        "text": deep_question,
                        "reason": "not_found",
                    }],
                    "clarifying_question": "",
                }, {"llm_mode": "remote"})
            return ({
                "contract_version": "default_agent_kb_decision_v2",
                "decision_status": "ok",
                "answerability": "direct",
                "resolved_claims": [{
                    "question_unit_id": "q2",
                    "text": deep_quote,
                    "supports": [{"candidate_id": "c-13", "exact_quote": deep_quote}],
                }],
                "unresolved_claims": [],
                "clarifying_question": "",
            }, {"llm_mode": "remote"})

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates_v2",
            return_value=(
                all_candidates[:12],
                all_candidates,
                {
                    "retrieval_mode": "hybrid",
                    "reranker_applied": False,
                    "candidate_counts": {},
                    "omitted_candidate_count": 1,
                },
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service._v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question=f"配伍禁忌定义是什么？{deep_question}？",
                retrieval_query=None,
                scope={},
                rerank_fn=lambda *_args, **_kwargs: self.fail(
                    "v2 deep path must not call BGE reranker"
                ),
                answerability_call=answerability,
            )

        self.assertEqual(result["retrieval_path"], "deep")
        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(
            [claim["text"] for claim in result["resolved_claims"]],
            [first_quote, deep_quote],
        )
        self.assertEqual(contexts[1]["question"], deep_question)
        self.assertEqual(
            contexts[1]["question_units"],
            [{"question_unit_id": "q2", "text": deep_question}],
        )
        self.assertEqual(
            contexts[1]["frozen_resolved_claims"][0]["text"],
            first_quote,
        )

    def test_v2_partial_merge_deduplicates_same_extractive_claim(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _merge_v2_partial_decisions,
        )

        quote = "同一条原文。"
        fast = {
            "contract_version": "default_agent_kb_decision_v2",
            "decision_status": "ok",
            "answerability": "partial",
            "resolved_claims": [{
                "question_unit_id": "q1",
                "text": quote,
                "supports": [{"candidate_id": "fast", "exact_quote": quote}],
            }],
            "unresolved_claims": [{
                "question_unit_id": "q2",
                "text": "未解决",
                "reason": "not_found",
            }],
            "clarifying_question": "",
            "audit": {},
        }
        deep = {
            "contract_version": "default_agent_kb_decision_v2",
            "decision_status": "ok",
            "answerability": "partial",
            "resolved_claims": [{
                "question_unit_id": "q1",
                "text": quote,
                "supports": [{"candidate_id": "deep", "exact_quote": quote}],
            }],
            "unresolved_claims": [{
                "question_unit_id": "q2",
                "text": "仍未解决",
                "reason": "not_found",
            }],
            "clarifying_question": "",
            "audit": {},
        }

        merged = _merge_v2_partial_decisions(fast, deep)

        self.assertEqual(len(merged["resolved_claims"]), 1)
        self.assertEqual(merged["resolved_claims"][0]["text"], quote)

    def test_v2_schema_fallback_is_not_misclassified_as_none(self) -> None:
        decision, _meta = assess_answerability_v2(
            question="奥美拉唑可以使用 5% 葡萄糖吗？",
            candidates=[{
                "candidate_id": "source",
                "evidence_tier": "source_document",
                "text": "奥美拉唑静滴可使用100mL 5%葡萄糖。",
            }],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "none",
                    "resolved_claims": [],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {
                    "llm_mode": "remote",
                    "validation_error": "overall_summary is not a valid field",
                    "tool_calls": [{"name": "schema_fallback", "source": "local"}],
                },
            ),
        )

        self.assertEqual(decision["decision_status"], "schema_invalid")
        self.assertIsNone(decision["answerability"])
        self.assertTrue(decision["audit"]["fallback_used"])

    def test_v2_claim_must_equal_each_support_exact_quote(self) -> None:
        decision, _meta = assess_answerability_v2(
            question="奥美拉唑和5%葡萄糖可以配伍吗",
            candidates=[
                {
                    "candidate_id": "a",
                    "evidence_tier": "source_document",
                    "text": "奥美拉唑静滴可使用100mL 5%葡萄糖。",
                },
                {
                    "candidate_id": "b",
                    "evidence_tier": "source_document",
                    "text": "另一来源只讨论氯化钠。",
                },
            ],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "text": "奥美拉唑静滴可使用100mL 5%葡萄糖。",
                        "supports": [{
                            "candidate_id": "b",
                            "exact_quote": "奥美拉唑静滴可使用100mL 5%葡萄糖。",
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["decision_status"], "contract_invalid")
        self.assertEqual(
            decision["audit"]["validation_error_kind"],
            "exact_quote_not_in_candidate",
        )

    def test_v2_accepts_nfc_and_whitespace_equivalent_extractive_claim(self) -> None:
        quote = "奥美拉唑静滴可使用 100mL 5% 葡萄糖。"
        decision, _meta = assess_answerability_v2(
            question="奥美拉唑和5%葡萄糖可以配伍吗",
            candidates=[{
                "candidate_id": "a",
                "evidence_tier": "source_document",
                "text": f"前文\n{quote}\n后文",
            }],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "text": "模型侧重复字段不会进入最终 claim",
                        "supports": [{"candidate_id": "a", "exact_quote": quote}],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {
                    "llm_mode": "remote",
                    "model_name": "qwen3.6-27b",
                    "model_id": "model-qwen",
                    "prompt_hash": "hash-v2",
                },
            ),
            require_model_name="qwen3.6-27b",
        )

        self.assertEqual(decision["decision_status"], "ok")
        self.assertEqual(decision["answerability"], "direct")
        self.assertEqual(decision["resolved_claims"][0]["text"], quote)
        self.assertTrue(decision["audit"]["candidate_ids_valid"])
        self.assertTrue(decision["audit"]["extractive_claims_valid"])

    def test_v2_model_context_contains_spans_without_duplicate_candidate_text(self) -> None:
        quote = "奥美拉唑静滴可使用100mL 5%葡萄糖。"
        captured: dict = {}

        def answerability(context):
            captured.update(context)
            return ({
                "contract_version": "default_agent_kb_decision_v2",
                "decision_status": "ok",
                "answerability": "direct",
                "resolved_claims": [{
                    "question_unit_id": "q1",
                    "supports": [{"candidate_id": "a", "exact_quote": quote}],
                }],
                "unresolved_claims": [],
                "clarifying_question": "",
            }, {"llm_mode": "remote"})

        decision, _meta = assess_answerability_v2(
            question="奥美拉唑和5%葡萄糖可以吗？",
            candidates=[{
                "candidate_id": "a",
                "evidence_tier": "source_document",
                "text": f"前文。{quote}后文。",
            }],
            call_fn=answerability,
        )

        from app.services.document_dual_layer_rag_service import (
            V2_UNIT_SPAN_LIMIT,
            canonicalize_extractive_text,
        )

        self.assertEqual(decision["decision_status"], "ok")
        offered = captured["candidates"][0]["extractive_spans"]
        self.assertTrue(offered)
        # The model receives the bounded per-unit span set, never the raw
        # candidate text, and every offered span stays an exact substring.
        self.assertLessEqual(len(offered), V2_UNIT_SPAN_LIMIT)
        candidate_text = canonicalize_extractive_text(f"前文。{quote}后文。")
        for span in offered:
            self.assertIn(canonicalize_extractive_text(span), candidate_text)
        self.assertIn(quote, offered)
        self.assertNotIn("text", captured["candidates"][0])
        self.assertNotIn("canonical_text_chars", captured["candidates"][0])

    def test_v2_rejects_table_cell_that_omits_required_question_entity(self) -> None:
        solvent_cell = "100mL5%葡萄糖注射液"
        candidate_text = (
            "<table><tr><td>奥美拉唑</td><td>静脉滴注</td>"
            f"<td>{solvent_cell}</td></tr></table>"
        )
        decision, _meta = assess_answerability_v2(
            question="奥美拉唑和5%葡萄糖可以配伍吗？",
            candidates=[{
                "candidate_id": "table-row",
                "evidence_tier": "source_document",
                "text": candidate_text,
            }],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": "table-row",
                            "exact_quote": solvent_cell,
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["decision_status"], "contract_invalid")
        self.assertEqual(
            decision["audit"]["validation_error_kind"],
            "quote_not_relevant_to_question_unit",
        )

    def test_v2_accepts_document_title_scope_for_a_distinctive_entity(self) -> None:
        quote = "ICA 的诊断依赖于对患者易感因素、临床表现及化验检查的全面评估。"
        decision, _meta = assess_answerability_v2(
            question="颅内曲霉菌病相关的诊断内容",
            candidates=[{
                "candidate_id": "ica-diagnosis",
                "evidence_tier": "source_document",
                "doc_title": "颅内曲霉菌病诊治中国专家共识",
                "text": quote,
            }],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": "ica-diagnosis",
                            "exact_quote": quote,
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["decision_status"], "ok")
        self.assertEqual(decision["answerability"], "direct")
        self.assertEqual(decision["resolved_claims"][0]["text"], quote)

    def test_v2_document_title_scope_does_not_hide_an_unmatched_entity(self) -> None:
        quote = "ICA 的诊断依赖于对患者易感因素、临床表现及化验检查的全面评估。"
        decision, _meta = assess_answerability_v2(
            question="颅内曲霉素相关的诊断内容",
            candidates=[{
                "candidate_id": "ica-diagnosis",
                "evidence_tier": "source_document",
                "doc_title": "颅内曲霉菌病诊治中国专家共识",
                "text": quote,
            }],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": "ica-diagnosis",
                            "exact_quote": quote,
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["decision_status"], "contract_invalid")
        self.assertEqual(
            decision["audit"]["validation_error_kind"],
            "quote_not_relevant_to_question_unit",
        )

    def test_v2_rejects_incomplete_multi_question_unit_coverage(self) -> None:
        quote = "奥美拉唑静滴可使用100mL 5%葡萄糖。"
        decision, _meta = assess_answerability_v2(
            question="配伍禁忌是什么意思？奥美拉唑和5%葡萄糖可以配伍吗？",
            candidates=[{
                "candidate_id": "source",
                "evidence_tier": "source_document",
                "text": quote,
            }],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q2",
                        "supports": [{
                            "candidate_id": "source",
                            "exact_quote": quote,
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["decision_status"], "contract_invalid")
        self.assertIn(
            decision["audit"]["validation_error_kind"],
            {"ValidationError", "question_unit_coverage_incomplete"},
        )

    def test_v2_extracts_exact_plain_text_cell_from_long_html_table(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _extractive_quote_spans,
            canonicalize_extractive_text,
        )

        solvent_cell = (
            "100mL0.9%氯化钠注射液或100mL5%葡萄糖注射液"
        )
        row = (
            "<table><tr>"
            "<td>奥美拉唑</td><td>静脉滴注</td>"
            f"<td>{solvent_cell}</td>"
            "<td>溶于5%葡萄糖注射液后应在6h内使用</td>"
            "</tr></table>"
        )
        candidate = {
            "doc_title": "质子泵抑制剂优化应用专家共识",
            "text": f"{row}{'补充说明' * 200}",
        }

        spans = _extractive_quote_spans(
            "奥美拉唑和5%葡萄糖可以配伍使用吗？",
            candidate,
            limit=3,
        )

        self.assertTrue(spans)
        self.assertTrue(any("5%葡萄糖注射液" in span for span in spans))
        normalized_candidate = canonicalize_extractive_text(candidate["text"])
        for span in spans:
            self.assertNotIn("<td>", span)
            self.assertIn(span, normalized_candidate)

    def test_v2_extracts_evidence_for_one_unit_of_multi_part_question(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _extractive_quote_spans,
        )

        quote = (
            "注射用奥美拉唑钠（仅供静脉滴注）"
            "溶于5%葡萄糖注射液后应在6 h内使用"
        )
        spans = _extractive_quote_spans(
            (
                "配伍禁忌是什么意思？奥美拉唑和5%浓度的葡萄糖可以吗？"
                "并说明pH 3.2-5.5的依据。"
            ),
            {
                "doc_title": "质子泵抑制剂临床应用指导原则",
                "text": f"{quote}。",
            },
        )

        self.assertIn(quote, spans)

    def test_v2_rejects_multiple_supports_for_one_question_unit(self) -> None:
        first_quote = "奥美拉唑静滴可使用100mL 5%葡萄糖。"
        second_quote = "本品可加入5%葡萄糖注射液中静脉滴注。"
        decision, _meta = assess_answerability_v2(
            question="奥美拉唑和5%葡萄糖可以配伍吗",
            candidates=[
                {
                    "candidate_id": "a",
                    "evidence_tier": "source_document",
                    "text": first_quote,
                },
                {
                    "candidate_id": "b",
                    "evidence_tier": "source_document",
                    "text": second_quote,
                },
            ],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [
                            {"candidate_id": "a", "exact_quote": first_quote},
                            {"candidate_id": "b", "exact_quote": second_quote},
                        ],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["decision_status"], "contract_invalid")
        self.assertEqual(
            decision["audit"]["validation_error_kind"],
            "claim_requires_one_support",
        )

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
                use_v2=False,
            )

        self.assertEqual("聚焦召回词", retrieve.call_args.kwargs["query"])
        self.assertEqual("用户原始问题", captured["question"])

    def test_three_adapters_join_one_rerank_without_tier_bonus(self) -> None:
        with patch(
            "app.services.document_dual_layer_rag_service.search_documents",
            return_value=_retrieved_context_bundle([
                {
                    "chunk_id": "ordinary-1",
                    "source_scope": "kb",
                    "retrieval_tier": "canonical",
                    "text": "普通文献中的年龄范围",
                },
                {
                    "chunk_id": "approved-1",
                    "source_scope": "kb",
                    "retrieval_tier": "approved_derived",
                    "text": "年龄是心血管风险因素",
                },
                {
                    "chunk_id": "source-1",
                    "source_scope": "document_source",
                    "run_id": "run-1",
                    "retrieval_tier": "document_source",
                    "text": "儿童适用年龄为2岁及以上",
                },
            ], source_meta={
                "retrieval_mode": "hybrid",
                "embedding_status": "remote_ok",
            }),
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
                authorization_context=_AUTHORIZATION_CONTEXT,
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
                use_v2=False,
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
                use_v2=False,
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


class DocumentGroundedQuestionUnitCoverageTests(unittest.TestCase):
    """§4.5: every independently requested unit is covered, or nothing is."""

    def test_high_confidence_respective_compound_splits_into_two_units(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _v2_question_unitization,
        )

        first = _v2_question_unitization("ICA 的诊断级别和首选药物分别是什么？")
        self.assertEqual(first["status"], "ready")
        self.assertEqual(
            [unit["text"] for unit in first["units"]],
            ["ICA 的诊断级别是什么", "ICA 的首选药物是什么"],
        )
        self.assertEqual(
            [unit["question_unit_id"] for unit in first["units"]], ["q1", "q2"]
        )

        second = _v2_question_unitization("ICA 的诊断级别以及首选药物分别有哪些？")
        self.assertEqual(second["status"], "ready")
        self.assertEqual(
            [unit["text"] for unit in second["units"]],
            ["ICA 的诊断级别有哪些", "ICA 的首选药物有哪些"],
        )

    def test_unsplittable_respective_request_asks_for_clarification(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _v2_question_unitization,
        )

        result = _v2_question_unitization("ICA 的诊断、治疗和预防分别应注意什么？")
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(result["reason"], "ambiguous_compound_question")
        self.assertEqual(result["units"], [])

    def test_medical_concepts_joined_by_he_or_ji_are_never_split(self) -> None:
        from app.services.document_dual_layer_rag_service import _v2_question_units

        self.assertEqual(_v2_question_units("症状和体征是什么？"), ["症状和体征是什么"])
        self.assertEqual(
            _v2_question_units("安全性及有效性如何？"), ["安全性及有效性如何"]
        )

    def test_host_clarification_runs_no_retrieval_and_no_model_call(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            V2_AMBIGUOUS_COMPOUND_CLARIFICATION,
            run_dual_layer_rag_v2,
        )

        calls: list[dict] = []

        def answerability(context):
            calls.append(context)
            raise AssertionError("the model must not be called before clarification")

        with patch(
            "app.services.document_dual_layer_rag_service."
            "retrieve_dual_layer_candidates_v2",
            side_effect=AssertionError("retrieval must not start"),
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question="ICA 的诊断、治疗和预防分别应注意什么？",
                retrieval_query=None,
                scope={},
                answerability_call=answerability,
            )

        self.assertEqual(calls, [])
        self.assertEqual(result["decision_status"], "ok")
        self.assertEqual(result["answerability"], "needs_clarification")
        self.assertEqual(
            result["clarifying_question"], V2_AMBIGUOUS_COMPOUND_CLARIFICATION
        )
        self.assertEqual(result["audit"]["llm_mode"], "not_called")
        self.assertEqual(result["audit"]["validation_status"], "valid")
        self.assertEqual(result["audit"]["model_name"], "")
        self.assertEqual(result["audit"]["prompt_hash"], "")
        self.assertEqual(result["candidate_records"], [])
        self.assertEqual(result["checked_candidate_ids"], [])
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 0)
        self.assertEqual(
            result["retrieval_meta"]["question_unitization_status"],
            "needs_clarification",
        )
        self.assertEqual(
            result["retrieval_meta"]["question_unitization_reason"],
            "ambiguous_compound_question",
        )

    def test_one_covered_unit_of_a_compound_question_is_partial_not_direct(self) -> None:
        diagnosis = "ICA 的诊断分为确诊、临床诊断和临床拟诊 3 个级别。"
        decision, _meta = assess_answerability_v2(
            question="ICA 的诊断级别和首选药物分别是什么？",
            candidates=[{
                "candidate_id": "diagnosis",
                "evidence_tier": "source_document",
                "text": diagnosis,
            }],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "partial",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": "diagnosis",
                            "exact_quote": diagnosis,
                        }],
                    }],
                    "unresolved_claims": [{
                        "question_unit_id": "q2",
                        "text": "ICA 的首选药物是什么",
                        "reason": "not_found",
                    }],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["decision_status"], "ok")
        self.assertEqual(decision["answerability"], "partial")
        self.assertEqual(
            [claim["question_unit_id"] for claim in decision["resolved_claims"]], ["q1"]
        )
        self.assertEqual(
            [claim["question_unit_id"] for claim in decision["unresolved_claims"]], ["q2"]
        )

    def test_q10_direct_carries_two_covered_units_into_the_document_view(self) -> None:
        from app.services.document_grounded_chat_service import (
            project_v2_document_answer,
        )

        diagnosis = "ICA 的诊断分为确诊、临床诊断和临床拟诊 3 个级别。"
        drug = "伏立康唑是治疗 ICA 的首选药物。"
        candidates = [
            {
                "candidate_id": "diagnosis",
                "evidence_tier": "source_document",
                "source_bucket": "document_source",
                "run_id": "run-source",
                "chunk_id": "chunk-diagnosis",
                "paragraph_id": "block:blk-1:window:0",
                "page_no": 3,
                "text": diagnosis,
            },
            {
                "candidate_id": "drug",
                "evidence_tier": "source_document",
                "source_bucket": "document_source",
                "run_id": "run-source",
                "chunk_id": "chunk-drug",
                "paragraph_id": "block:blk-2:window:0",
                "page_no": 5,
                "text": drug,
            },
        ]
        decision, _meta = assess_answerability_v2(
            question="ICA 的诊断级别和首选药物分别是什么？",
            candidates=candidates,
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [
                        {
                            "question_unit_id": "q1",
                            "supports": [{
                                "candidate_id": "diagnosis",
                                "exact_quote": diagnosis,
                            }],
                        },
                        {
                            "question_unit_id": "q2",
                            "supports": [{"candidate_id": "drug", "exact_quote": drug}],
                        },
                    ],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["decision_status"], "ok")
        self.assertEqual(decision["answerability"], "direct")
        self.assertEqual(
            [claim["question_unit_id"] for claim in decision["resolved_claims"]],
            ["q1", "q2"],
        )

        answer = project_v2_document_answer(
            {**decision, "candidate_records": candidates},
            document_contexts=[{
                "context_type": "document_source_qa",
                "document_id": "doc-source",
                "document_title": "源文档",
                "source_run_id": "run-source",
                "parse_run_id": "parse-source",
                "document_ir_hash": "sha256:ir",
                "source_file_id": "file-1",
                "source_file_sha256": "sha256:file",
            }],
        )

        self.assertEqual(answer["answer_status"], "possible_distillation_gap")
        # A compound request must never collapse into a single-claim answer.
        self.assertEqual(answer["answer_text"], f"1. {diagnosis}\n2. {drug}")
        self.assertEqual(len(answer["raw_block_matches"]), 2)
        self.assertEqual(
            sorted(match["page_no"] for match in answer["raw_block_matches"]), [3, 5]
        )

    def test_one_quote_cannot_silently_cover_both_generated_units(self) -> None:
        diagnosis = "ICA 的诊断分为确诊、临床诊断和临床拟诊 3 个级别。"
        decision, _meta = assess_answerability_v2(
            question="ICA 的诊断级别和首选药物分别是什么？",
            candidates=[{
                "candidate_id": "diagnosis",
                "evidence_tier": "source_document",
                "text": diagnosis,
            }],
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": "diagnosis",
                            "exact_quote": diagnosis,
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["decision_status"], "contract_invalid")
        self.assertIn(
            decision["audit"]["validation_error_kind"],
            {"ValidationError", "question_unit_coverage_incomplete"},
        )


class DocumentGroundedCardinalCoverageTests(unittest.TestCase):
    """An explicit `哪 N <classifier>` request cannot be answered incompletely.

    Real defect this pins: Q04 (`曲霉菌通过哪两种途径侵入颅内导致 ICA`) was
    answered `direct` from a topically adjacent paragraph that describes only
    the nasal-sinus route and states neither required term nor the count.
    """

    QUESTION = "曲霉菌通过哪两种途径侵入颅内导致 ICA？"
    INCOMPLETE_TEXT = (
        "ICA可累及脑血管、脑实质、脑膜（硬脑膜为主)及颅底结构，导致坏死、化脓及慢性肉芽肿。"
        "经鼻窦浸润进入颅内的曲霉菌可引起颅底骨质破坏、眶尖-眶后-海绵窦内肉芽肿、"
        "硬脑膜肥厚、硬膜下或大脑镰脓肿等。"
    )
    COMPLETE_TEXT = (
        "当机体免疫力降低时,曲霉菌在组织、器官或血液中生长、繁殖,"
        "导致炎性反应及组织损伤,可经两种途径即局部浸润及血行播散侵入颅内导致ICA。"
    )

    def _decide(self, candidates, chosen_id, chosen_quote):
        return assess_answerability_v2(
            question=self.QUESTION,
            candidates=candidates,
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": chosen_id,
                            "exact_quote": chosen_quote,
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

    def _candidate(self, candidate_id, text):
        return {
            "candidate_id": candidate_id,
            "evidence_tier": "source_document",
            "source_bucket": "document_source",
            "chunk_id": candidate_id,
            "run_id": "run-source",
            "page_no": 2,
            "text": text,
        }

    def _accepted_quote(self, unit_text, candidate):
        """The quote the host validator itself would accept for this unit."""
        from app.services.document_dual_layer_rag_service import (
            V2_UNIT_SPAN_LIMIT,
            _extractive_quote_spans,
        )

        spans = _extractive_quote_spans(unit_text, candidate, limit=V2_UNIT_SPAN_LIMIT)
        self.assertTrue(spans, f"no eligible span for {unit_text!r}")
        return spans[0]

    def test_an_incomplete_quote_can_never_be_direct(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _extractive_quote_spans,
            _v2_quote_supports_question_unit,
        )

        candidate = self._candidate("incomplete", self.INCOMPLETE_TEXT)
        spans = _extractive_quote_spans(self.QUESTION, candidate, limit=3)
        self.assertTrue(spans, "the adversarial quote must still be span-eligible")
        quote = spans[0]
        # The pre-existing relevance guard alone accepts it — that is exactly
        # why the incomplete answer reached the user as `direct`.
        self.assertTrue(
            _v2_quote_supports_question_unit(self.QUESTION, quote, source_context="")
        )

        decision, _meta = self._decide([candidate], "incomplete", quote)

        self.assertEqual(decision["decision_status"], "ok")
        self.assertEqual(decision["answerability"], "none")
        self.assertEqual(decision["resolved_claims"], [])
        self.assertEqual(
            [claim["question_unit_id"] for claim in decision["unresolved_claims"]], ["q1"]
        )
        self.assertEqual(decision["audit"]["incomplete_cardinal_units"], ["q1"])
        self.assertEqual(decision["audit"]["validation_status"], "valid")

    def test_the_fully_supported_paragraph_is_direct(self) -> None:
        candidate = self._candidate("complete", self.COMPLETE_TEXT)
        quote = self._accepted_quote(self.QUESTION, candidate)
        self.assertIn("两种", quote)

        decision, _meta = self._decide([candidate], "complete", quote)

        self.assertEqual(decision["decision_status"], "ok")
        self.assertEqual(decision["answerability"], "direct")
        self.assertEqual(decision["resolved_claims"][0]["text"], quote)
        self.assertIn("局部浸润", decision["resolved_claims"][0]["text"])
        self.assertIn("血行播散", decision["resolved_claims"][0]["text"])
        self.assertEqual(decision["audit"]["incomplete_cardinal_units"], [])

    def test_the_incomplete_fast_answer_drives_the_bounded_deep_path(self) -> None:
        """The demotion must reach the exact supported candidate, not stop at none."""
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        fast = [self._candidate("incomplete", self.INCOMPLETE_TEXT)]
        omitted = [self._candidate("complete", self.COMPLETE_TEXT)]
        complete_quote = self._accepted_quote(self.QUESTION, omitted[0])
        incomplete_quote = self._accepted_quote(self.QUESTION, fast[0])
        paths: list[str] = []

        def answerability(context):
            paths.append(str(context.get("retrieval_path")))
            if context.get("retrieval_path") == "fast":
                return (
                    {
                        "contract_version": "default_agent_kb_decision_v2",
                        "decision_status": "ok",
                        "answerability": "direct",
                        "resolved_claims": [{
                            "question_unit_id": "q1",
                            "supports": [{
                                "candidate_id": "incomplete",
                                "exact_quote": incomplete_quote,
                            }],
                        }],
                        "unresolved_claims": [],
                        "clarifying_question": "",
                    },
                    {"llm_mode": "remote"},
                )
            return (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": "complete",
                            "exact_quote": complete_quote,
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        with patch(
            "app.services.document_dual_layer_rag_service."
            "retrieve_dual_layer_candidates_v2",
            return_value=(fast, fast + omitted, {"retrieval_mode": "lexical_only"}),
        ), patch(
            "app.services.document_dual_layer_rag_service."
            "_v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question=self.QUESTION,
                retrieval_query=None,
                scope={},
                answerability_call=answerability,
            )

        self.assertEqual(paths, ["fast", "deep"])
        self.assertEqual(result["decision_status"], "ok")
        self.assertEqual(result["answerability"], "direct")
        self.assertEqual(result["resolved_claims"][0]["text"], complete_quote)
        self.assertIn("局部浸润", result["resolved_claims"][0]["text"])
        self.assertIn("血行播散", result["resolved_claims"][0]["text"])
        self.assertEqual(result["retrieval_path"], "deep")
        # The bounded path is reused; no extra model call is introduced.
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 2)

    def test_a_degraded_query_embedding_does_not_veto_the_bounded_deep_call(self) -> None:
        """Live P1: a transient embedding 502 turned a repeatable Q04 into `none`.

        The deep candidates are selected locally from candidates already in
        hand, so a degraded query embedding says nothing about their validity.
        """
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        fast = [self._candidate("incomplete", self.INCOMPLETE_TEXT)]
        omitted = [self._candidate("complete", self.COMPLETE_TEXT)]
        complete_quote = self._accepted_quote(self.QUESTION, omitted[0])
        incomplete_quote = self._accepted_quote(self.QUESTION, fast[0])
        paths: list[str] = []

        def answerability(context):
            paths.append(str(context.get("retrieval_path")))
            candidate_id, quote = (
                ("incomplete", incomplete_quote)
                if context.get("retrieval_path") == "fast"
                else ("complete", complete_quote)
            )
            return (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": candidate_id,
                            "exact_quote": quote,
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        with patch(
            "app.services.document_dual_layer_rag_service."
            "retrieve_dual_layer_candidates_v2",
            return_value=(
                fast,
                fast + omitted,
                {
                    "retrieval_mode": "lexical_only",
                    "semantic_degraded": True,
                    "semantic_degradation_reason": "query_embedding_error",
                    "retrieval_deadline_exceeded": False,
                },
            ),
        ) as retrieve, patch(
            "app.services.document_dual_layer_rag_service."
            "_v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question=self.QUESTION,
                retrieval_query=None,
                scope={},
                answerability_call=answerability,
                rerank_fn=lambda *_a, **_kw: self.fail(
                    "the deep path must not start a reranker"
                ),
            )

        self.assertTrue(result["retrieval_meta"]["semantic_degraded"])
        self.assertEqual(paths, ["fast", "deep"])
        self.assertEqual(result["answerability"], "direct")
        self.assertIn("局部浸润", result["resolved_claims"][0]["text"])
        self.assertIn("血行播散", result["resolved_claims"][0]["text"])
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 2)
        # No new candidates and no second retrieval were introduced.
        retrieve.assert_called_once()
        self.assertEqual(result["timings_ms"]["rerank"], 0)

    def test_a_degraded_embedding_without_deep_candidates_stays_fast_only(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        fast = [self._candidate("incomplete", self.INCOMPLETE_TEXT)]
        # Present in the pool but not span-eligible for this question, so the
        # local selector yields nothing to deep-check.
        omitted = [self._candidate("unrelated", "本节介绍医院感染管理的组织架构与职责分工。")]
        calls: list[str] = []

        def answerability(context):
            calls.append(str(context.get("retrieval_path")))
            return (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "none",
                    "resolved_claims": [],
                    "unresolved_claims": [{
                        "question_unit_id": "q1",
                        "text": "曲霉菌通过哪两种途径侵入颅内导致 ICA",
                        "reason": "not_found",
                    }],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        with patch(
            "app.services.document_dual_layer_rag_service."
            "retrieve_dual_layer_candidates_v2",
            return_value=(
                fast,
                fast + omitted,
                {
                    "retrieval_mode": "lexical_only",
                    "semantic_degraded": True,
                    "semantic_degradation_reason": "query_embedding_error",
                    "retrieval_deadline_exceeded": False,
                },
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service."
            "_v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question=self.QUESTION,
                retrieval_query=None,
                scope={},
                answerability_call=answerability,
            )

        self.assertEqual(calls, ["fast"])
        self.assertEqual(result["retrieval_path"], "fast")
        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 1)
        self.assertEqual(result["deep_checked_candidate_ids"], [])

    def test_an_exceeded_deadline_still_vetoes_the_deep_call(self) -> None:
        """The deadline veto is unchanged: it bounds real remaining work."""
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        fast = [self._candidate("incomplete", self.INCOMPLETE_TEXT)]
        omitted = [self._candidate("complete", self.COMPLETE_TEXT)]
        calls: list[str] = []

        def answerability(context):
            calls.append(str(context.get("retrieval_path")))
            return (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "none",
                    "resolved_claims": [],
                    "unresolved_claims": [{
                        "question_unit_id": "q1",
                        "text": "曲霉菌通过哪两种途径侵入颅内导致 ICA",
                        "reason": "not_found",
                    }],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        with patch(
            "app.services.document_dual_layer_rag_service."
            "retrieve_dual_layer_candidates_v2",
            return_value=(
                fast,
                fast + omitted,
                {
                    "retrieval_mode": "lexical_only",
                    "semantic_degraded": True,
                    "retrieval_deadline_exceeded": True,
                },
            ),
        ), patch(
            "app.services.document_dual_layer_rag_service."
            "_v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question=self.QUESTION,
                retrieval_query=None,
                scope={},
                answerability_call=answerability,
            )

        self.assertEqual(calls, ["fast"])
        self.assertEqual(result["retrieval_path"], "fast")
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 1)

    def test_a_still_incomplete_deep_answer_stays_fail_closed(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        fast = [self._candidate("incomplete", self.INCOMPLETE_TEXT)]
        omitted = [self._candidate(
            "other",
            "ICA可累及脑血管、脑实质及颅底结构。"
            "经鼻窦浸润进入颅内的曲霉菌可引起颅底骨质破坏及硬脑膜肥厚。",
        )]
        quotes = {
            "incomplete": self._accepted_quote(self.QUESTION, fast[0]),
            "other": self._accepted_quote(self.QUESTION, omitted[0]),
        }

        def answerability(context):
            candidate_id = "incomplete" if context.get("retrieval_path") == "fast" else "other"
            return (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": candidate_id,
                            "exact_quote": quotes[candidate_id],
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        with patch(
            "app.services.document_dual_layer_rag_service."
            "retrieve_dual_layer_candidates_v2",
            return_value=(fast, fast + omitted, {"retrieval_mode": "lexical_only"}),
        ), patch(
            "app.services.document_dual_layer_rag_service."
            "_v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question=self.QUESTION,
                retrieval_query=None,
                scope={},
                answerability_call=answerability,
            )

        self.assertEqual(result["answerability"], "none")
        self.assertEqual(result["resolved_claims"], [])
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 2)

    def test_only_explicit_multi_item_requests_are_constrained(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _v2_quote_states_requested_cardinal,
            _v2_requested_cardinal,
        )

        self.assertEqual(_v2_requested_cardinal("曲霉菌通过哪两种途径侵入颅内"), 2)
        self.assertEqual(_v2_requested_cardinal("ICA 的诊断分为哪三个级别"), 3)
        self.assertEqual(_v2_requested_cardinal("影像学表现有哪三种模式"), 3)
        # Indefinite or single-item requests constrain nothing.
        self.assertIsNone(_v2_requested_cardinal("有哪几种模式"))
        self.assertIsNone(_v2_requested_cardinal("哪一种药物是首选"))
        self.assertIsNone(_v2_requested_cardinal("文中提到伏立康唑有哪些不良反应"))
        self.assertIsNone(_v2_requested_cardinal("颅内曲霉菌病在文中被归为哪类疾病"))

        # Chinese and Arabic numerals are the same claim.
        self.assertTrue(_v2_quote_states_requested_cardinal("可经两种途径即局部浸润及血行播散", 2))
        self.assertTrue(
            _v2_quote_states_requested_cardinal(
                "分为确诊、临床诊断和临床拟诊 3 个级别", 3
            )
        )
        self.assertTrue(
            _v2_quote_states_requested_cardinal("其影像学表现具有 3 种不同模式", 3)
        )
        self.assertFalse(
            _v2_quote_states_requested_cardinal("经鼻窦浸润进入颅内的曲霉菌可引起颅底骨质破坏", 2)
        )

    def test_a_satisfied_cardinal_unit_still_resolves_alongside_a_plain_unit(self) -> None:
        candidates = [
            self._candidate(
                "diagnosis", "ICA 的诊断分为确诊、临床诊断和临床拟诊 3 个级别。"
            ),
            self._candidate("drug", "伏立康唑是治疗 ICA 的首选药物。"),
        ]
        diagnosis_quote = self._accepted_quote("ICA 的诊断分为哪三个级别", candidates[0])
        drug_quote = self._accepted_quote("治疗 ICA 的首选药物是什么", candidates[1])
        decision, _meta = assess_answerability_v2(
            question="ICA 的诊断分为哪三个级别？治疗 ICA 的首选药物是什么？",
            candidates=candidates,
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [
                        {
                            "question_unit_id": "q1",
                            "supports": [{
                                "candidate_id": "diagnosis",
                                "exact_quote": diagnosis_quote,
                            }],
                        },
                        {
                            "question_unit_id": "q2",
                            "supports": [{
                                "candidate_id": "drug",
                                "exact_quote": drug_quote,
                            }],
                        },
                    ],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["answerability"], "direct")
        self.assertEqual(decision["audit"]["incomplete_cardinal_units"], [])

    def test_one_incomplete_unit_makes_a_compound_answer_partial(self) -> None:
        question = "曲霉菌通过哪两种途径侵入颅内？治疗 ICA 的首选药物是什么？"
        candidates = [
            self._candidate(
                "routes", "经鼻窦浸润的曲霉菌可侵入颅内引起颅底骨质破坏及硬脑膜肥厚。"
            ),
            self._candidate("drug", "伏立康唑是治疗 ICA 的首选药物。"),
        ]
        routes_quote = self._accepted_quote("曲霉菌通过哪两种途径侵入颅内", candidates[0])
        drug_quote = self._accepted_quote("治疗 ICA 的首选药物是什么", candidates[1])
        decision, _meta = assess_answerability_v2(
            question=question,
            candidates=candidates,
            call_fn=lambda _context: (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [
                        {
                            "question_unit_id": "q1",
                            "supports": [{
                                "candidate_id": "routes",
                                "exact_quote": routes_quote,
                            }],
                        },
                        {
                            "question_unit_id": "q2",
                            "supports": [{
                                "candidate_id": "drug",
                                "exact_quote": drug_quote,
                            }],
                        },
                    ],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            ),
        )

        self.assertEqual(decision["answerability"], "partial")
        self.assertEqual(
            [claim["question_unit_id"] for claim in decision["resolved_claims"]], ["q2"]
        )
        self.assertEqual(
            [claim["question_unit_id"] for claim in decision["unresolved_claims"]], ["q1"]
        )
        self.assertEqual(decision["audit"]["incomplete_cardinal_units"], ["q1"])


class DocumentGroundedWireToleranceTests(unittest.TestCase):
    """The support object is the only place unknown model keys are tolerated.

    Live P1: a provider echoed `supports[0].ty` despite receiving
    `additionalProperties: false`, and the whole decision failed closed as
    `schema_invalid` even though every constrained field was present.
    """

    QUOTE = "奥美拉唑静滴可使用100mL 5%葡萄糖。"

    def _candidates(self):
        return [{
            "candidate_id": "source",
            "evidence_tier": "source_document",
            "source_bucket": "document_source",
            "text": self.QUOTE,
        }]

    def _decide(self, raw):
        return assess_answerability_v2(
            question="奥美拉唑和5%葡萄糖可以配伍吗？",
            candidates=self._candidates(),
            call_fn=lambda _context: (raw, {"llm_mode": "remote"}),
        )

    def _raw(self, *, support_extra=None, claim_extra=None, top_extra=None, support=None):
        support_obj = dict(support if support is not None else {
            "candidate_id": "source",
            "exact_quote": self.QUOTE,
        })
        if support_extra:
            support_obj.update(support_extra)
        claim = {"question_unit_id": "q1", "supports": [support_obj]}
        if claim_extra:
            claim.update(claim_extra)
        raw = {
            "contract_version": "default_agent_kb_decision_v2",
            "decision_status": "ok",
            "answerability": "direct",
            "resolved_claims": [claim],
            "unresolved_claims": [],
            "clarifying_question": "",
        }
        if top_extra:
            raw.update(top_extra)
        return raw

    def test_an_unknown_support_key_is_discarded_not_fatal(self) -> None:
        decision, _meta = self._decide(self._raw(support_extra={"ty": "quote"}))

        self.assertEqual(decision["decision_status"], "ok")
        self.assertEqual(decision["answerability"], "direct")
        self.assertEqual(decision["audit"]["validation_status"], "valid")
        self.assertFalse(decision["audit"]["fallback_used"])
        claim = decision["resolved_claims"][0]
        self.assertEqual(claim["text"], self.QUOTE)
        self.assertEqual(
            claim["supports"],
            [{"candidate_id": "source", "exact_quote": self.QUOTE}],
        )
        # The unknown key must not survive anywhere in the persisted decision.
        def keys(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    yield key
                    yield from keys(item)
            elif isinstance(value, list):
                for item in value:
                    yield from keys(item)

        self.assertNotIn("ty", set(keys(decision)))
        self.assertNotIn("ty", set(keys(json.loads(json.dumps(decision)))))

    def test_the_wire_support_model_tolerates_while_the_final_one_forbids(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            DefaultAgentKbSupportV2,
            DefaultAgentKbSupportWireV2,
        )

        payload = {"candidate_id": "source", "exact_quote": self.QUOTE, "ty": "quote"}
        wire = DefaultAgentKbSupportWireV2.model_validate(payload)
        self.assertEqual(
            wire.model_dump(), {"candidate_id": "source", "exact_quote": self.QUOTE}
        )
        with self.assertRaises(Exception):
            DefaultAgentKbSupportV2.model_validate(payload)

    def test_required_support_fields_stay_mandatory(self) -> None:
        for missing in ("candidate_id", "exact_quote"):
            with self.subTest(missing=missing):
                support = {"candidate_id": "source", "exact_quote": self.QUOTE}
                support.pop(missing)
                decision, _meta = self._decide(
                    self._raw(support=support, support_extra={"ty": "quote"})
                )
                self.assertEqual(decision["decision_status"], "schema_invalid")
                self.assertEqual(decision["resolved_claims"], [])

    def test_unknown_top_level_and_claim_keys_still_fail_closed(self) -> None:
        cases = {
            "top_level": self._raw(top_extra={"reasoning": "模型解释"}),
            "claim": self._raw(claim_extra={"confidence": 0.9}),
            "unresolved_claim": {
                **self._raw(),
                "answerability": "partial",
                "unresolved_claims": [{
                    "question_unit_id": "q2",
                    "text": "另一个问题",
                    "reason": "not_found",
                    "note": "多余字段",
                }],
            },
        }
        for name, raw in cases.items():
            with self.subTest(case=name):
                decision, _meta = self._decide(raw)
                self.assertEqual(decision["decision_status"], "schema_invalid", name)
                self.assertEqual(decision["answerability"], None)
                self.assertEqual(decision["resolved_claims"], [])

    def test_evidence_validation_still_rejects_a_wrong_support(self) -> None:
        unknown_candidate = self._decide(
            self._raw(
                support={"candidate_id": "ghost", "exact_quote": self.QUOTE},
                support_extra={"ty": "quote"},
            )
        )[0]
        self.assertEqual(unknown_candidate["decision_status"], "contract_invalid")
        self.assertEqual(
            unknown_candidate["audit"]["validation_error_kind"], "unknown_candidate_id"
        )

        wrong_quote = self._decide(
            self._raw(
                support={
                    "candidate_id": "source",
                    "exact_quote": "这句话不在候选正文里。",
                },
                support_extra={"ty": "quote"},
            )
        )[0]
        self.assertEqual(wrong_quote["decision_status"], "contract_invalid")
        self.assertEqual(
            wrong_quote["audit"]["validation_error_kind"], "exact_quote_not_in_candidate"
        )

    def test_the_provider_response_schema_stays_strict(self) -> None:
        schema = _v2_constrained_response_schema(
            [{"candidate_id": "source", "extractive_spans": [self.QUOTE]}],
            question="奥美拉唑和5%葡萄糖可以配伍吗？",
        )
        support_schema = (
            schema["properties"]["resolved_claims"]["items"]["properties"]["supports"]
        )["items"]

        # Tolerating an echoed key on the way in must not relax what we ask for.
        self.assertIs(support_schema["additionalProperties"], False)
        self.assertEqual(
            sorted(support_schema["required"]), ["candidate_id", "exact_quote"]
        )
        self.assertIs(schema["additionalProperties"], False)


class DocumentGroundedCandidatePoolTests(unittest.TestCase):
    """§9.2: a deeper raw pool must not widen the model call."""

    def test_source_pool_reaches_36_while_the_model_still_sees_12(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT,
            ANSWERABILITY_V2_SOURCE_CANDIDATE_POOL_LIMIT,
        )

        buckets = {
            "approved_knowledge": [],
            "ordinary_kb": [],
            "document_source": [
                {"candidate_id": f"c{index}", "chunk_id": f"chunk-{index}", "run_id": "r"}
                for index in range(60)
            ],
        }
        fast, full, omitted = assemble_fast_candidate_pool(buckets, limit=12)

        self.assertEqual(len(fast), ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT)
        self.assertEqual(len(full), ANSWERABILITY_V2_SOURCE_CANDIDATE_POOL_LIMIT)
        self.assertEqual(omitted, len(full) - len(fast))
        self.assertEqual(
            [candidate["candidate_id"] for candidate in fast],
            [f"c{index}" for index in range(12)],
        )

    def test_ordinary_kb_and_approved_pools_are_not_widened(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT,
        )

        buckets = {
            "approved_knowledge": [
                {"candidate_id": f"a{index}", "chunk_id": f"a-{index}"}
                for index in range(40)
            ],
            "ordinary_kb": [
                {"candidate_id": f"o{index}", "chunk_id": f"o-{index}"}
                for index in range(40)
            ],
            "document_source": [],
        }
        _fast, full, _omitted = assemble_fast_candidate_pool(buckets, limit=12)

        self.assertEqual(len(full), 2 * ANSWERABILITY_V2_MODEL_CANDIDATE_LIMIT)

    def test_answerability_call_count_is_one_on_the_fast_only_path(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        calls: list[dict] = []

        def answerability(context):
            calls.append(context)
            return (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{
                            "candidate_id": "source",
                            "exact_quote": "奥美拉唑静滴可使用100mL 5%葡萄糖。",
                        }],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        candidates = [{
            "candidate_id": "source",
            "evidence_tier": "source_document",
            "source_bucket": "document_source",
            "text": "奥美拉唑静滴可使用100mL 5%葡萄糖。",
        }]
        with patch(
            "app.services.document_dual_layer_rag_service."
            "retrieve_dual_layer_candidates_v2",
            return_value=(candidates, candidates, {"retrieval_mode": "lexical_only"}),
        ), patch(
            "app.services.document_dual_layer_rag_service."
            "_v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question="奥美拉唑和5%葡萄糖可以配伍吗？",
                retrieval_query=None,
                scope={},
                answerability_call=answerability,
            )

        self.assertEqual(len(calls), 1)
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 1)
        self.assertEqual(result["retrieval_meta"]["question_unitization_status"], "ready")

    def test_answerability_call_count_is_two_when_the_deep_path_runs(self) -> None:
        from app.services.document_dual_layer_rag_service import run_dual_layer_rag_v2

        deep_quote = "奥美拉唑静滴可使用100mL 5%葡萄糖。"
        calls: list[dict] = []

        def answerability(context):
            calls.append(context)
            if context.get("retrieval_path") == "fast":
                return (
                    {
                        "contract_version": "default_agent_kb_decision_v2",
                        "decision_status": "ok",
                        "answerability": "none",
                        "resolved_claims": [],
                        "unresolved_claims": [{
                            "question_unit_id": "q1",
                            "text": "奥美拉唑和5%葡萄糖可以配伍吗",
                            "reason": "not_found",
                        }],
                        "clarifying_question": "",
                    },
                    {"llm_mode": "remote"},
                )
            return (
                {
                    "contract_version": "default_agent_kb_decision_v2",
                    "decision_status": "ok",
                    "answerability": "direct",
                    "resolved_claims": [{
                        "question_unit_id": "q1",
                        "supports": [{"candidate_id": "deep", "exact_quote": deep_quote}],
                    }],
                    "unresolved_claims": [],
                    "clarifying_question": "",
                },
                {"llm_mode": "remote"},
            )

        fast = [{
            "candidate_id": "fast",
            "evidence_tier": "source_document",
            "source_bucket": "document_source",
            "chunk_id": "fast",
            "text": "无关段落。",
        }]
        deep = [{
            "candidate_id": "deep",
            "evidence_tier": "source_document",
            "source_bucket": "document_source",
            "chunk_id": "deep",
            "text": deep_quote,
        }]
        with patch(
            "app.services.document_dual_layer_rag_service."
            "retrieve_dual_layer_candidates_v2",
            return_value=(fast, fast + deep, {"retrieval_mode": "lexical_only"}),
        ), patch(
            "app.services.document_dual_layer_rag_service."
            "_v2_registry_model_requirement",
            return_value=None,
        ):
            result = run_dual_layer_rag_v2(
                object(),
                question="奥美拉唑和5%葡萄糖可以配伍吗？",
                retrieval_query=None,
                scope={},
                answerability_call=answerability,
            )

        self.assertEqual(len(calls), 2)
        self.assertEqual(result["retrieval_path"], "deep")
        self.assertEqual(result["retrieval_meta"]["answerability_call_count"], 2)


class DocumentGroundedSpanCaptureTests(unittest.TestCase):
    """T3 row 2: a question frame must not hide a literally answering sentence."""

    TITLE = "颅内曲霉菌病诊治中国专家共识"
    DEFINITION = (
        "颅内曲霉菌病又称中枢神经系统曲霉菌病，"
        "是一种由曲霉菌侵袭感染引起的侵袭性真菌病。"
    )
    ADVERSE = (
        "伏立康唑主要经肝代谢。"
        "该药的不良反应包括肝毒性、短暂视觉障碍、皮疹、胃肠道反应及心律失常等。"
    )

    def test_document_reference_frames_do_not_block_the_answering_span(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _extractive_quote_spans,
            _v2_quote_supports_question_unit,
        )

        cases = [
            ("文中提到伏立康唑有哪些不良反应", self.ADVERSE, "不良反应"),
            ("颅内曲霉菌病在文中被归为哪类疾病", self.DEFINITION, "侵袭性真菌病"),
        ]
        for question, text, needle in cases:
            with self.subTest(question=question):
                spans = _extractive_quote_spans(
                    question, {"doc_title": self.TITLE, "text": text}, limit=3
                )
                self.assertTrue(spans, question)
                answering = [span for span in spans if needle in span]
                self.assertTrue(answering, spans)
                self.assertTrue(
                    any(
                        _v2_quote_supports_question_unit(
                            question, span, source_context=self.TITLE
                        )
                        for span in answering
                    ),
                    spans,
                )
                for span in spans:
                    self.assertIn(span.rstrip("。"), text)

    def test_the_answering_sentence_outranks_a_shorter_topical_neighbour(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _extractive_quote_spans,
        )

        text = (
            "ICA的临床及影像学表现缺乏特异性,诊断困难。"
            f"{self.DEFINITION}"
        )
        spans = _extractive_quote_spans(
            "颅内曲霉菌病在文中被归为哪类疾病",
            {"doc_title": self.TITLE, "text": text},
            limit=3,
        )

        self.assertTrue(spans)
        # The document title must not lend its anchors to every span and let
        # the shortest unrelated sentence win.
        self.assertIn("侵袭性真菌病", spans[0])

    def test_a_different_entity_is_still_rejected_after_the_frame_strip(self) -> None:
        from app.services.document_dual_layer_rag_service import (
            _v2_quote_supports_question_unit,
        )

        self.assertFalse(
            _v2_quote_supports_question_unit(
                "文中提到乳腺癌化疗有哪些心脏不良反应",
                "抗癫痫药治疗期间应监测心脏不良反应并评估心电图。",
                source_context=self.TITLE,
            )
        )
        self.assertFalse(
            _v2_quote_supports_question_unit(
                "文中提到颅内曲霉素被归为哪类疾病",
                self.DEFINITION,
                source_context=self.TITLE,
            )
        )


if __name__ == "__main__":
    unittest.main()
