from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _run_context(run_id: str = "run-1") -> SimpleNamespace:
    return SimpleNamespace(run_id=run_id)


def _gateway_bundle(hits: list[dict]) -> SimpleNamespace:
    return SimpleNamespace(
        candidates=tuple(hits),
        trace={
            "provider": {"provider": "hybrid"},
            "retrieval_contract_version": "document_retrieval/v1",
            "authorization_scope_hash": "sha256:test-scope",
        },
        receipt={
            "contract_version": "document_retrieval_receipt/v1",
            "authorization_scope_hash": "sha256:test-scope",
        },
        limitations=(),
    )


def _version_scope_conn(active_run_by_doc: dict[str, str | None] | None = None):
    """A connection stub that answers only the `doc_id → active_parse_run_id` read.

    D14 made the KB rescue paths version-aware, so they resolve each document's
    active parse run before touching an index. These tests are about ranking and
    formatting, not about version resolution, so the stub returns whatever
    pointer state the case needs and nothing else.

    A key mapped to a run id is a canonical document; a key mapped to ``None`` is
    a legacy document with no pointer; a key that is *absent* is a document that
    does not exist, which must resolve to no scope at all.
    """
    mapping = active_run_by_doc if active_run_by_doc is not None else {}

    class _Cursor:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

        def fetchone(self):
            return self._rows[0] if self._rows else None

    class _Conn:
        def execute(self, query, params=None):
            text = " ".join(str(query).split())
            if "FROM kb_documents" in text and "active_parse_run_id" in text:
                requested = list((params or ([],))[0] or [])
                return _Cursor([
                    {"doc_id": doc_id, "active_parse_run_id": mapping.get(doc_id)}
                    for doc_id in requested
                    if doc_id in mapping
                ])
            raise AssertionError(f"unexpected query in version-scope stub: {text}")

    return _Conn()


class TestSearchSkillKbToolBuilder(unittest.TestCase):
    def test_v2_none_output_discloses_semantic_degradation(self):
        from app.services.tool_runtime.search_skill_kb_tool import (
            _render_v2_output,
        )

        output = _render_v2_output(
            answerability="none",
            resolved_claims=[],
            unresolved_claims=[],
            clarifying_question="",
            conflict_evidence=[],
            checked_candidate_count=0,
            omitted_candidate_count=0,
            semantic_degraded=True,
        )

        self.assertIn("已降级为关键词检索", output)

    def test_v2_mints_token_from_exact_quote_beyond_800_char_preview(self):
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
        from app.services.tool_runtime.search_skill_kb_tool import (
            _finalize_v2_grounding_payload,
        )

        exact_quote = "第九百字符后的真实原文。"
        candidate_text = f"{'前' * 900}{exact_quote}后文"
        ledger = EvidenceTokenLedger(run_id="run-v2-exact-quote")
        payload = {
            "contract_version": "default_agent_kb_decision_v2",
            "decision_status": "ok",
            "answerability": "direct",
            "resolved_claims": [{
                "question_unit_id": "q1",
                "text": exact_quote,
                "supports": [{"candidate_id": "c-1", "exact_quote": exact_quote}],
            }],
            "unresolved_claims": [],
            "clarifying_question": "",
            "audit": {"model_name": "qwen3.6-27b"},
            "candidate_records": [{
                "candidate_id": "c-1",
                "chunk_id": "chunk-1",
                "source_chunk_id": "chunk-1",
                "evidence_tier": "source_document",
                "doc_title": "原始标题/指南.pdf",
                "page_no": 7,
                "text": candidate_text,
                "retrieval_scores": {"hybrid": 0.8},
            }],
            "retrieval_path": "fast",
            "conflict_scope": "fast_checked_candidates",
            "checked_candidate_ids": ["c-1"],
            "checked_candidate_count": 1,
            "omitted_candidate_count": 0,
            "timings_ms": {},
            "evidence_query": "用户原始问题",
        }
        result = _finalize_v2_grounding_payload(
            args={"query": "问题"},
            payload=payload,
            dispatch_ctx=SimpleNamespace(evidence_ledger=ledger),
            tool_started=__import__("time").monotonic(),
        )

        self.assertTrue(result["terminal"])
        self.assertEqual(result["status"], "success")
        citation = result["resolved_claims"][0]["citations"][0]
        token = ledger.resolve(citation["evidence_token_id"])
        self.assertIsNotNone(token)
        self.assertEqual(token.quote_text, exact_quote)
        self.assertEqual(token.query, "用户原始问题")
        self.assertEqual(token.quote_hash, citation["quote_hash"])
        self.assertEqual(citation["doc_title"], "原始标题/指南.pdf")
        self.assertEqual(result["results"][0]["content"], exact_quote)

    def test_v2_rejects_entire_decision_before_mint_when_one_support_is_invalid(self):
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
        from app.services.tool_runtime.search_skill_kb_tool import (
            _finalize_v2_grounding_payload,
        )

        quote = "候选 A 中的原文。"
        ledger = EvidenceTokenLedger(run_id="run-v2-invalid-support")
        payload = {
            "contract_version": "default_agent_kb_decision_v2",
            "decision_status": "ok",
            "answerability": "direct",
            "resolved_claims": [{
                "question_unit_id": "q1",
                "text": quote,
                "supports": [{"candidate_id": "b", "exact_quote": quote}],
            }],
            "unresolved_claims": [],
            "candidate_records": [
                {"candidate_id": "a", "text": quote},
                {"candidate_id": "b", "text": "候选 B 不支持该 claim。"},
            ],
            "checked_candidate_ids": ["a", "b"],
            "checked_candidate_count": 2,
            "timings_ms": {},
        }
        result = _finalize_v2_grounding_payload(
            args={"query": "问题"},
            payload=payload,
            dispatch_ctx=SimpleNamespace(evidence_ledger=ledger),
            tool_started=__import__("time").monotonic(),
        )

        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["decision_status"], "contract_invalid")
        self.assertEqual(len(ledger), 0)
        self.assertEqual(
            result["trace_step"]["validation_error_kind"],
            "exact_quote_not_in_candidate",
        )

    def test_v2_builder_enforces_one_search_per_run(self):
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
        from app.services.tool_runtime.search_skill_kb_tool import (
            build_search_skill_kb_runtime_tool,
        )

        raw_payload = {
            "contract_version": "default_agent_kb_decision_v2",
            "decision_status": "ok",
            "answerability": "none",
            "resolved_claims": [],
            "unresolved_claims": [{
                "question_unit_id": "q1",
                "text": "问题",
                "reason": "not_found",
            }],
            "clarifying_question": "",
            "candidate_records": [],
            "checked_candidate_ids": [],
            "checked_candidate_count": 0,
            "omitted_candidate_count": 0,
            "timings_ms": {},
        }
        dispatch_ctx = SimpleNamespace(
            evidence_ledger=EvidenceTokenLedger(run_id="run-v2-search-limit"),
            kb_search_audit=[],
        )
        with patch(
            "app.services.tool_runtime.search_skill_kb_tool.get_settings",
            return_value=SimpleNamespace(feature_default_agent_kb_grounding_v2=True),
        ), patch(
            "app.services.tool_runtime.search_skill_kb_tool.build_search_skill_kb_payload_executor",
            return_value=lambda _args: dict(raw_payload),
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="platform-default-agent-chat",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
                dual_layer_scope={"ordinary_kb_doc_ids": ["doc-1"]},
            )
            executor = builder.build_executor(None, dispatch_ctx)
            first = executor({"query": "第一次"}).payload
            second = executor({"query": "第二次"}).payload

        self.assertTrue(first["terminal"])
        self.assertEqual(first["status"], "success")
        self.assertTrue(second["terminal"])
        self.assertEqual(second["status"], "failed")
        self.assertEqual(
            second["trace_step"]["validation_error_kind"],
            "search_limit_reached",
        )

    @patch("app.services.library_access_service.resolve_readable_doc_ids_for_skill")
    def test_resolves_readable_docs_with_user_and_scope(self, mock_resolve):
        from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids

        mock_resolve.return_value = ["doc-1", "doc-2"]
        conn = _version_scope_conn({"doc-1": "prun-active"})

        result = _resolve_bound_doc_ids(
            conn,
            skill_id="sk-1",
            user_id="u1",
            is_admin=False,
            kb_scope={"doc_ids": ["doc-2"]},
        )

        self.assertEqual(result, ["doc-2"])
        mock_resolve.assert_called_once_with(conn, user_id="u1", is_admin=False, skill_id="sk-1")

    @patch("app.services.tool_runtime.search_skill_kb_tool.fetch_all")
    @patch("app.services.library_access_service.resolve_readable_doc_ids_for_skill")
    def test_collection_scope_filters_readable_docs(self, mock_resolve, mock_fetch_all):
        from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids

        mock_resolve.return_value = ["doc-1", "doc-2", "doc-3"]
        mock_fetch_all.return_value = [
            {"doc_id": "doc-1", "folder_id": "folder-a"},
            {"doc_id": "doc-2", "folder_id": "folder-b"},
        ]

        result = _resolve_bound_doc_ids(
            object(),
            skill_id="sk-1",
            user_id="u1",
            is_admin=True,
            kb_scope={"collection_ids": ["folder-b"]},
        )

        self.assertEqual(result, ["doc-2"])

    def test_no_readable_docs_returns_none(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        builder = build_search_skill_kb_runtime_tool(
            object(),
            skill_id="sk-1",
            user_id="u1",
            is_admin=False,
            kb_scope=None,
            linearrag_trace=[],
            bound_doc_ids=[],
        )

        self.assertIsNone(builder)

    def test_empty_query_returns_empty_payload(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        builder = build_search_skill_kb_runtime_tool(
            object(),
            skill_id="sk-1",
            user_id="u1",
            is_admin=False,
            kb_scope=None,
            linearrag_trace=[],
            bound_doc_ids=["doc-1"],
        )

        result = builder.build_executor(None, None)({"query": "  "}).payload

        self.assertEqual(result, {"ok": True, "results": [], "total": 0})

    def test_display_copy_is_tier_aware_only_for_default_agent_dual_layer_search(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        ordinary = build_search_skill_kb_runtime_tool(
            object(),
            skill_id="ordinary-skill",
            user_id="u1",
            is_admin=False,
            kb_scope=None,
            linearrag_trace=[],
            bound_doc_ids=["doc-1"],
        )
        dual_layer = build_search_skill_kb_runtime_tool(
            object(),
            skill_id="platform-default-agent-chat",
            user_id="u1",
            is_admin=False,
            kb_scope=None,
            linearrag_trace=[],
            bound_doc_ids=["doc-1"],
            dual_layer_scope={"ordinary_kb_doc_ids": ["doc-1"]},
        )

        self.assertIsNotNone(ordinary)
        self.assertIsNotNone(dual_layer)
        self.assertEqual(
            ordinary.display_projection({}, None),
            {"display_title": "检索知识库", "display_summary": "查找可引用的知识库线索"},
        )
        self.assertEqual(
            dual_layer.display_projection(
                {},
                {"results": [{"evidence_tier": "source_document"}]},
            ),
            {"display_title": "检索文献依据", "display_summary": "找到可引用的文献原文"},
        )

    def test_legacy_default_agent_search_backfills_exact_runs_before_retrieval(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        scope = {
            "ordinary_kb_doc_ids": ["ordinary"],
            "distilled_kb_doc_ids": ["approved"],
            "document_source_run_ids": ["run-source"],
        }
        with patch(
            "app.services.tool_runtime.search_skill_kb_tool.get_settings",
            return_value=SimpleNamespace(
                feature_default_agent_kb_grounding_v2=False
            ),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(
                feature_default_agent_kb_grounding_v2=False
            ),
        ), patch(
            "app.services.document_source_retrieval_service.ensure_document_source_indexes"
        ) as ensure, patch(
            "app.services.document_retrieval_gateway.authorize_document_source_index_runs",
            return_value=("run-source",),
        ) as authorize, patch(
            "app.services.document_dual_layer_rag_service.run_dual_layer_rag",
            return_value={
                "answerability": "direct",
                "answer_text": "原文直接回答。",
                "clarifying_question": "",
                "missing_information": "",
                "evidence_tier": "source_document",
                "selected_candidates": [],
                "retrieval_mode": "hybrid",
                "reranker_applied": True,
            },
        ) as rag:
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="platform-default-agent-chat",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["ordinary", "approved"],
                dual_layer_scope=scope,
                answer_question="用户原始问题",
            )
            payload = builder.build_executor(_run_context(), None)({"query": "问题"}).payload

        ensure.assert_called_once_with(["run-source"])
        requested_scope = authorize.call_args.kwargs["requested_scope"]
        self.assertEqual(
            requested_scope.requested_doc_ids,
            ("ordinary", "approved"),
        )
        self.assertEqual(
            requested_scope.document_source_run_ids,
            ("run-source",),
        )
        self.assertEqual(scope, rag.call_args.kwargs["scope"])
        self.assertEqual("用户原始问题", rag.call_args.kwargs["question"])
        self.assertEqual("问题", rag.call_args.kwargs["retrieval_query"])
        self.assertEqual("source_document", payload["evidence_tier"])

    def test_v2_default_agent_search_does_not_repair_indexes_on_user_path(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        scope = {
            "ordinary_kb_doc_ids": ["ordinary"],
            "distilled_kb_doc_ids": ["approved"],
            "document_source_run_ids": ["run-source"],
        }
        settings = SimpleNamespace(feature_default_agent_kb_grounding_v2=True)
        with patch(
            "app.services.tool_runtime.search_skill_kb_tool.get_settings",
            return_value=settings,
        ), patch(
            "app.core.config.get_settings",
            return_value=settings,
        ), patch(
            "app.services.document_source_retrieval_service.ensure_document_source_indexes"
        ) as ensure, patch(
            "app.services.document_dual_layer_rag_service.run_dual_layer_rag",
            return_value={
                "answerability": "none",
                "selected_candidates": [],
                "retrieval_mode": "lexical_only",
                "reranker_applied": False,
            },
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="platform-default-agent-chat",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["ordinary", "approved"],
                dual_layer_scope=scope,
                answer_question="用户原始问题",
            )
            builder.build_executor(_run_context(), None)({"query": "问题"})

        ensure.assert_not_called()

    def test_default_agent_stops_retrieval_after_direct_answer(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        with patch(
            "app.services.tool_runtime.search_skill_kb_tool.get_settings",
            return_value=SimpleNamespace(
                feature_default_agent_kb_grounding_v2=False
            ),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(
                feature_default_agent_kb_grounding_v2=False
            ),
        ), patch(
            "app.services.document_source_retrieval_service.ensure_document_source_indexes"
        ) as ensure, patch(
            "app.services.document_dual_layer_rag_service.run_dual_layer_rag",
            return_value={
                "answerability": "direct",
                "answer_text": "直接回答。",
                "clarifying_question": "",
                "missing_information": "",
                "evidence_tier": "source_document",
                "selected_candidates": [],
                "retrieval_mode": "hybrid",
                "reranker_applied": True,
            },
        ) as rag:
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="platform-default-agent-chat",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["approved"],
                dual_layer_scope={
                    "ordinary_kb_doc_ids": [],
                    "distilled_kb_doc_ids": ["approved"],
                    "document_source_run_ids": [],
                },
                answer_question="用户原始问题",
            )
            executor = builder.build_executor(_run_context(), None)
            first = executor({"query": "第一次"}).payload
            second = executor({"query": "不应执行"}).payload

        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertTrue(second["direct_answer_already_found"])
        self.assertEqual(1, rag.call_count)
        ensure.assert_not_called()

    def test_legacy_default_agent_revoked_acl_stops_before_all_index_side_effects(
        self,
    ) -> None:
        from app.services.tool_runtime.search_skill_kb_tool import (
            build_search_skill_kb_runtime_tool,
        )

        scope = {
            "ordinary_kb_doc_ids": ["revoked-doc"],
            "distilled_kb_doc_ids": [],
            "document_source_run_ids": ["legacy-run-revoked"],
        }
        with patch(
            "app.services.tool_runtime.search_skill_kb_tool.get_settings",
            return_value=SimpleNamespace(
                feature_default_agent_kb_grounding_v2=False
            ),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(
                feature_default_agent_kb_grounding_v2=False
            ),
        ), patch(
            "app.services.document_retrieval_gateway.resolve_retrieval_scope",
            return_value=SimpleNamespace(document_source_scopes=()),
        ) as resolve_scope, patch(
            "app.services.document_source_retrieval_service.ensure_document_source_indexes",
        ) as ensure, patch(
            "pathlib.Path.read_text",
        ) as artifact_reader, patch(
            "app.services.document_distillation_ir_service.build_document_ir",
        ) as ir_builder, patch(
            "app.services.document_source_retrieval_service.replace_retrieval_chunks_by_run",
        ) as pg_writer, patch(
            "app.services.document_source_retrieval_service.delete_qdrant_by_run",
        ) as qdrant_delete, patch(
            "app.services.document_source_retrieval_service.upsert_document_source_semantic_chunks",
        ) as qdrant_upsert, patch(
            "app.retrieval.vector_qdrant.embed_texts_with_status",
        ) as embedding, patch(
            "app.services.document_dual_layer_rag_service.run_dual_layer_rag",
        ) as rag:
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="platform-default-agent-chat",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["revoked-doc"],
                dual_layer_scope=scope,
                answer_question="用户原始问题",
            )
            payload = builder.build_executor(_run_context(), None)(
                {"query": "问题"}
            ).payload

        self.assertFalse(payload["ok"])
        self.assertIn(
            "document_source_index_authorization_required",
            payload["error"],
        )
        resolve_scope.assert_called_once()
        ensure.assert_not_called()
        artifact_reader.assert_not_called()
        ir_builder.assert_not_called()
        embedding.assert_not_called()
        pg_writer.assert_not_called()
        qdrant_delete.assert_not_called()
        qdrant_upsert.assert_not_called()
        rag.assert_not_called()

    @patch("app.services.document_retrieval_gateway.search")
    def test_dispatch_caps_top_k_and_formats_hits(self, mock_search):
        # The helper imports get_settings inside the executor; patching the
        # module-level alias would be fragile, so patch the canonical config call.
        from app.core import config as config_mod
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        mock_search.return_value = _gateway_bundle([
            {"chunk_id": "chunk-1", "source_chunk_id": "chunk-1", "ref_id": "asset-1", "version_id": "version-1", "source_type": "table", "doc_title": "指南", "page_no": 3, "text": "abc", "retrieval_score": 0.33333}
        ])
        conn = _version_scope_conn({"doc-1": "prun-active"})
        with patch.object(
            config_mod,
            "get_settings",
            return_value=SimpleNamespace(
                feature_linearrag=False,
                feature_linearrag_general_enabled=False,
                linearrag_general_mode="off",
                linearrag_general_skill_allowlist="",
            ),
        ):
            builder = build_search_skill_kb_runtime_tool(
                conn,
                skill_id="sk-1",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
            )
            result = builder.build_executor(_run_context(), None)(
                {"query": "ppi", "top_k": 999}
            ).payload

        call = mock_search.call_args
        self.assertEqual(call.kwargs["query"], "ppi")
        self.assertEqual(call.kwargs["candidate_budget"], 20)
        self.assertEqual(call.kwargs["context_token_budget"], 0)
        self.assertEqual(call.kwargs["requested_scope"].requested_doc_ids, ("doc-1",))
        self.assertEqual(call.kwargs["authorization_context"].kind, "skill_run")
        self.assertEqual(call.kwargs["authorization_context"].persisted_run_id, "run-1")
        self.assertIs(result["ok"], True)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["score"], 0.3333)
        self.assertEqual("asset-1", result["results"][0]["ref_id"])
        self.assertEqual("version-1", result["results"][0]["version_id"])
        self.assertEqual("table", result["results"][0]["source_type"])
        self.assertNotIn("evidence_token_id", result["results"][0])

    @patch("app.services.document_retrieval_gateway.search")
    def test_non_dual_layer_search_keeps_recall_budget_but_caps_model_evidence(self, mock_search):
        from app.services.tool_runtime.search_skill_kb_tool import (
            _MAX_MODEL_VISIBLE_EVIDENCE,
            build_search_skill_kb_runtime_tool,
        )

        mock_search.return_value = _gateway_bundle([
            {
                "chunk_id": f"chunk-{index}",
                "doc_title": "指南",
                "page_no": index,
                "text": f"证据 {index}",
                "retrieval_score": 1.0 - (index / 100),
            }
            for index in range(20)
        ])
        builder = build_search_skill_kb_runtime_tool(
            object(),
            skill_id="sk-1",
            user_id="u1",
            is_admin=False,
            kb_scope=None,
            linearrag_trace=[],
            bound_doc_ids=["doc-1"],
        )

        result = builder.build_executor(_run_context(), None)(
            {"query": "ppi", "top_k": 20}
        ).payload

        self.assertEqual(mock_search.call_args.kwargs["candidate_budget"], 20)
        self.assertEqual(result["total"], _MAX_MODEL_VISIBLE_EVIDENCE)
        self.assertEqual(len(result["results"]), _MAX_MODEL_VISIBLE_EVIDENCE)
        self.assertEqual(
            [item["source_chunk_id"] for item in result["results"]],
            [f"chunk-{index}" for index in range(_MAX_MODEL_VISIBLE_EVIDENCE)],
        )

    @patch("app.services.document_retrieval_gateway.search")
    def test_non_dual_layer_search_preserves_smaller_top_k(self, mock_search):
        from app.services.tool_runtime.search_skill_kb_tool import (
            build_search_skill_kb_runtime_tool,
        )

        mock_search.return_value = _gateway_bundle([
            {
                "chunk_id": f"chunk-{index}",
                "doc_title": "指南",
                "page_no": index,
                "text": f"证据 {index}",
                "retrieval_score": 1.0 - (index / 100),
            }
            for index in range(20)
        ])
        builder = build_search_skill_kb_runtime_tool(
            object(),
            skill_id="sk-1",
            user_id="u1",
            is_admin=False,
            kb_scope=None,
            linearrag_trace=[],
            bound_doc_ids=["doc-1"],
        )

        result = builder.build_executor(_run_context(), None)(
            {"query": "ppi", "top_k": 5}
        ).payload

        self.assertEqual(mock_search.call_args.kwargs["candidate_budget"], 5)
        self.assertEqual(result["total"], 5)
        self.assertEqual(len(result["results"]), 5)

    @patch("app.services.document_retrieval_gateway.search")
    def test_gateway_result_is_not_replaced_by_local_rescue(self, gateway_search):
        from app.services.tool_runtime.search_skill_kb_tool import (
            build_search_skill_kb_runtime_tool,
        )

        gateway_search.return_value = _gateway_bundle([
            {
                "chunk_id": "gateway-child",
                "doc_title": "正式知识",
                "page_no": 3,
                "text": "网关唯一返回的证据。",
                "retrieval_score": 0.9,
            }
        ])
        builder = build_search_skill_kb_runtime_tool(
            object(),
            skill_id="sk-1",
            user_id="u1",
            is_admin=False,
            kb_scope=None,
            linearrag_trace=[],
            bound_doc_ids=["doc-1"],
        )
        result = builder.build_executor(_run_context(), None)(
            {"query": "孕期服药原则", "top_k": 5}
        ).payload

        self.assertEqual(
            ["gateway-child"],
            [item["source_chunk_id"] for item in result["results"]],
        )

    def test_local_lexical_and_table_rescue_symbols_are_removed(self):
        from app.services.tool_runtime import search_skill_kb_tool

        self.assertFalse(hasattr(search_skill_kb_tool, "_grounded_lexical_rescue"))
        self.assertFalse(hasattr(search_skill_kb_tool, "_table_inventory_rescue"))

    @patch("app.services.document_retrieval_gateway.search")
    def test_dispatch_hard_caps_kb_searches_per_run(self, mock_search):
        from app.core import config as config_mod
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        mock_search.return_value = _gateway_bundle([])
        with patch.object(
            config_mod,
            "get_settings",
            return_value=SimpleNamespace(
                feature_linearrag=False,
                feature_linearrag_general_enabled=False,
                linearrag_general_mode="off",
                linearrag_general_skill_allowlist="",
            ),
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="sk-1",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
            )
            execute = builder.build_executor(_run_context(), None)
            results = [execute({"query": "ppi"}).payload for _ in range(4)]

        self.assertEqual(3, mock_search.call_count)
        self.assertTrue(results[3]["search_limit_reached"])
        self.assertFalse(results[3]["ok"])

    @patch("app.services.document_retrieval_gateway.search")
    def test_dispatch_citation_and_token_use_gateway_authoritative_renamed_title(
        self, mock_search
    ):
        from app.core import config as config_mod
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
        from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        mock_search.return_value = _gateway_bundle([
            {"chunk_id": "chunk-1", "source_chunk_id": "chunk-1", "ref_id": "asset-1", "doc_title": "用户重命名后的指南.pdf", "page_no": 3, "text": "abc", "retrieval_score": 0.33333}
        ])
        ctx = SandboxDispatchContext(
            session=object(),
            warnings=[],
            trace_steps=[],
            emit=lambda *a, **k: None,
            strategy={},
            version_meta={},
            evidence_ledger=EvidenceTokenLedger(run_id="run-1"),
        )
        with patch.object(
            config_mod,
            "get_settings",
            return_value=SimpleNamespace(
                feature_linearrag=False,
                feature_linearrag_general_enabled=False,
                linearrag_general_mode="off",
                linearrag_general_skill_allowlist="",
            ),
        ):
            builder = build_search_skill_kb_runtime_tool(
                _version_scope_conn({"doc-1": "prun-active"}),
                skill_id="sk-1",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
            )
            result = builder.build_executor(_run_context(), ctx)({"query": "ppi"}).payload

        token_id = result["results"][0]["evidence_token_id"]
        self.assertTrue(token_id.startswith("evtk_"))
        self.assertEqual(len(ctx.evidence_ledger), 1)
        token = ctx.evidence_ledger.resolve(token_id)
        self.assertEqual(result["results"][0]["doc_title"], "用户重命名后的指南.pdf")
        self.assertEqual(token.doc_title, "用户重命名后的指南.pdf")
        self.assertEqual(token.quote_text, "abc")
        self.assertEqual(token.ref_id, "asset-1")

    @patch(
        "app.services.document_retrieval_gateway.search",
        side_effect=RuntimeError("boom"),
    )
    def test_retrieval_exception_returns_error_payload(self, _mock_search):
        from app.core import config as config_mod
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        with patch.object(
            config_mod,
            "get_settings",
            return_value=SimpleNamespace(
                feature_linearrag=False,
                feature_linearrag_general_enabled=False,
                linearrag_general_mode="off",
                linearrag_general_skill_allowlist="",
            ),
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="sk-1",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
            )
            result = builder.build_executor(_run_context(), None)({"query": "ppi"}).payload

        self.assertIs(result["ok"], False)
        self.assertIn("检索失败: boom", result["error"])


if __name__ == "__main__":
    unittest.main()
