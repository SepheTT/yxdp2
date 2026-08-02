from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.services.document_dual_layer_rag_service import (
    _default_answerability_v2_call,
    _grounding_aware_hybrid_order,
    _v2_constrained_response_schema,
    assemble_fast_candidate_pool,
    assess_answerability,
    assess_answerability_v2,
    retrieve_dual_layer_candidates,
    retrieve_dual_layer_candidates_v2,
    run_dual_layer_rag,
)


def _rerank(query, documents, *, top_k, text_key, score_key):
    del query, text_key
    return [{**document, score_key: 0.9 - index * 0.1} for index, document in enumerate(documents[:top_k])]


class DocumentGroundedDualLayerRagTests(unittest.TestCase):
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
            "app.services.document_dual_layer_rag_service.search_kb_hybrid",
            side_effect=[
                [{"chunk_id": "ordinary", "text": "普通证据"}],
                [{"chunk_id": "approved", "text": "审核证据"}],
            ],
        ) as kb_search, patch(
            "app.services.document_dual_layer_rag_service.search_document_source_hybrid",
            return_value=(
                [{"chunk_id": "source", "run_id": "run-1", "text": "原文证据"}],
                {"retrieval_mode": "hybrid", "embedding_status": "remote_ok"},
            ),
        ) as source_search, patch(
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
            )

        embed.assert_called_once()
        self.assertEqual(embed.call_args.kwargs["timeout"], 2.5)
        self.assertEqual(len(full), 3)
        self.assertTrue(meta["query_embedding_reused"])
        self.assertEqual(kb_search.call_count, 2)
        for call in kb_search.call_args_list:
            self.assertIs(call.kwargs["query_vector"], vector)
            self.assertTrue(call.kwargs["query_vector_is_authoritative"])
        self.assertIs(source_search.call_args.kwargs["query_vector"], vector)
        self.assertTrue(
            source_search.call_args.kwargs["query_vector_is_authoritative"]
        )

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
            "app.services.document_dual_layer_rag_service.search_kb_hybrid",
            return_value=[],
        ) as kb_search, patch(
            "app.services.document_dual_layer_rag_service.search_document_source_hybrid",
            return_value=(
                [],
                {
                    "retrieval_mode": "lexical_only",
                    "embedding_status": "skipped_supplemental_lexical",
                },
            ),
        ) as source_search:
            _fast, _full, meta = retrieve_dual_layer_candidates_v2(
                object(),
                query="奥美拉唑 5%葡萄糖 配伍 溶媒",
                scope={
                    "ordinary_kb_doc_ids": ["ordinary"],
                    "document_source_run_ids": ["run-1"],
                },
                semantic_enabled=False,
            )

        embed.assert_not_called()
        self.assertFalse(kb_search.call_args.kwargs["semantic_enabled"])
        self.assertFalse(source_search.call_args.kwargs["semantic_enabled"])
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
            "app.services.document_dual_layer_rag_service.search_kb_hybrid",
            return_value=[],
        ), patch(
            "app.services.document_dual_layer_rag_service.search_document_source_hybrid",
            return_value=(
                [],
                {"retrieval_mode": "lexical_only", "embedding_status": "timeout"},
            ),
        ), patch(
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
            )

        self.assertEqual(meta["retrieval_mode"], "lexical_only")
        self.assertTrue(meta["semantic_degraded"])
        self.assertEqual(
            meta["semantic_degradation_reason"],
            "query_embedding_timeout",
        )
        self.assertEqual(meta["query_embedding_timeout_ms"], 2500)
        self.assertEqual(meta["retrieval_deadline_ms"], 3500)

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
            "app.services.document_dual_layer_rag_service.search_kb_hybrid",
        ) as kb_search, patch(
            "app.services.document_dual_layer_rag_service.search_document_source_hybrid",
        ) as source_search, patch(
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
            )

        self.assertEqual(full, [])
        self.assertTrue(meta["retrieval_deadline_exceeded"])
        kb_search.assert_not_called()
        source_search.assert_not_called()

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

        self.assertEqual(decision["decision_status"], "ok")
        self.assertEqual(len(captured["candidates"][0]["extractive_spans"]), 1)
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


if __name__ == "__main__":
    unittest.main()
