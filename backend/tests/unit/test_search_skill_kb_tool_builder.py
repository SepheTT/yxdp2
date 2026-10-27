from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


def _run_context(run_id: str = "run-1", **audit_context) -> SimpleNamespace:
    return SimpleNamespace(run_id=run_id, audit_source_context=audit_context)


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
    def test_default_agent_returns_raw_candidates_and_allows_one_search(self):
        from app.services.tool_runtime.search_skill_kb_tool import (
            build_search_skill_kb_runtime_tool,
        )

        candidate = {
            "candidate_id": "source-1",
            "evidence_tier": "source_document",
            "doc_title": "组织制度",
            "page_no": 3,
            "text": "制度规定的办理时限为五个工作日。",
            "source_chunk_id": "chunk-1",
            "source_type": "paragraph",
            "section_path": ["办理时限"],
            "parent_context": {
                "text": "办理流程。制度规定的办理时限为五个工作日。" + "补" * 1000,
                "context_is_evidence": False,
                "context_truncated": False,
            },
            "retrieval_scores": {"reranker": 0.91},
        }
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=([candidate], {"retrieval_mode": "hybrid", "reranker_applied": True}),
        ) as retrieve, patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(default_agent_kb_retrieval_deadline_seconds=99.0),
        ), patch(
            "app.services.default_agent_query_embedding_service.embed_default_agent_query",
            return_value=SimpleNamespace(
                vector=None,
                status="budget_exhausted",
                trace={"status": "budget_exhausted", "attempt_count": 0},
            ),
        ):
            before = __import__("time").monotonic()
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
            executor = builder.build_executor(
                _run_context(default_agent_kb_search_ordinal=1),
                SimpleNamespace(kb_search_audit=[]),
            )
            first = executor({"query": "办理时限是多久？"}).payload
            rebuilt = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="platform-default-agent-chat",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
                dual_layer_scope={"ordinary_kb_doc_ids": ["doc-1"]},
            )
            second = rebuilt.build_executor(
                _run_context(default_agent_kb_search_ordinal=2),
                SimpleNamespace(kb_search_audit=[]),
            )({"query": "再次搜索"}).payload

        self.assertTrue(first["ok"])
        self.assertEqual(first["results"][0]["content"], candidate["text"])
        self.assertEqual(
            first["results"][0]["parent_context"]["text"],
            candidate["parent_context"]["text"][:800],
        )
        self.assertFalse(first["results"][0]["parent_context"]["context_is_evidence"])
        self.assertIn("不可作为答案事实来源或引用依据", builder.schema["function"]["description"])
        self.assertNotIn("answerability", first)
        self.assertNotIn("terminal_reason", first)
        self.assertFalse(second["ok"])
        self.assertTrue(second["search_limit_reached"])
        self.assertEqual(second["error_code"], "search_limit_reached")
        retrieve.assert_called_once()
        self.assertEqual(retrieve.call_args.kwargs["query"], "办理时限是多久？")
        self.assertEqual(retrieve.call_args.kwargs["provider_recall_budget"], 90)
        self.assertEqual(retrieve.call_args.kwargs["top_k"], 10)
        self.assertEqual(retrieve.call_args.kwargs["candidate_pool_limit"], 18)
        from app.services.document_retrieval_gateway import MAX_RETRIEVAL_DEADLINE_SECONDS
        self.assertLessEqual(
            retrieve.call_args.kwargs["deadline_monotonic"],
            before + MAX_RETRIEVAL_DEADLINE_SECONDS + 0.01,
        )
        self.assertEqual(retrieve.call_args.kwargs["query_embedding_status"], "budget_exhausted")
        self.assertFalse(retrieve.call_args.kwargs["semantic_enabled"])
        authorization = retrieve.call_args.kwargs["authorization_context"]
        self.assertEqual(authorization.kind, "user_chat")
        self.assertIsNone(authorization.persisted_run_id)

    def test_default_agent_augments_query_from_frozen_user_message(self):
        from app.services.tool_runtime.search_skill_kb_tool import (
            build_search_skill_kb_runtime_tool,
        )

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=([], {"retrieval_status": "complete"}),
        ) as retrieve, patch(
            "app.services.default_agent_query_embedding_service.embed_default_agent_query",
            return_value=SimpleNamespace(
                vector=None,
                status="budget_exhausted",
                trace={"status": "budget_exhausted", "attempt_count": 0},
            ),
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(), skill_id="platform-default-agent-chat", user_id="u1",
                is_admin=False, kb_scope=None, linearrag_trace=[], bound_doc_ids=["doc-1"],
                dual_layer_scope={"ordinary_kb_doc_ids": ["doc-1"]},
            )
            result = builder.build_executor(
                _run_context(
                    default_agent_kb_search_ordinal=1,
                    current_user_message="15 kg儿童流感时奥司他韦治疗和预防的剂量及疗程是什么？",
                ),
                SimpleNamespace(kb_search_audit=[]),
            )({"query": "奥司他韦 儿童 流感 剂量", "top_k": 20}).payload

        effective_query = retrieve.call_args.kwargs["query"]
        self.assertIn("15 kg", effective_query)
        self.assertIn("治疗", effective_query)
        self.assertIn("预防", effective_query)
        self.assertIn("疗程", effective_query)
        self.assertEqual(retrieve.call_args.kwargs["top_k"], 10)
        self.assertEqual(retrieve.call_args.kwargs["candidate_pool_limit"], 18)
        self.assertTrue(result["query_fidelity"]["augmented"])

    def test_default_agent_freezes_90_18_10_5_and_mints_only_visible_hits(self):
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
        from app.services.tool_runtime.search_skill_kb_tool import (
            build_search_skill_kb_runtime_tool,
        )

        candidates = [
            {
                "candidate_id": f"candidate-{index}",
                "chunk_id": f"chunk-{index}",
                "doc_id": f"doc-{index}",
                "doc_title": f"指南 {index}",
                "page_no": index,
                "text": f"证据 {index}",
                "evidence_tier": "source_document",
                "retrieval_scores": {"reranker": 1.0 - index / 100},
                "exact_evidence_scope": {
                    "doc_id": f"doc-{index}",
                    "retrieval_tier": "canonical",
                    "active_parse_run_id": f"run-{index}",
                    "active_projection_id": f"projection-{index}",
                },
            }
            for index in range(10)
        ]
        minted: list[str] = []

        def minter(hit):
            minted.append(hit["chunk_id"])
            return f"source:{hit['chunk_id']}"

        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=(
                candidates,
                {
                    "retrieval_status": "complete",
                    "retrieval_mode": "hybrid",
                    "reranker_applied": True,
                    "gateway_candidate_count": 18,
                    "reranker_input_count": 18,
                    "reranker_output_count": 10,
                },
            ),
        ) as retrieve, patch(
            "app.services.default_agent_query_embedding_service.embed_default_agent_query",
            return_value=SimpleNamespace(
                vector=[0.1],
                status="remote_ok",
                trace={"status": "remote_ok", "attempt_count": 1},
            ),
        ), patch(
            "app.core.config.get_settings",
            return_value=SimpleNamespace(default_agent_kb_retrieval_deadline_seconds=3.5),
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(),
                skill_id="platform-default-agent-chat",
                user_id="user-1",
                is_admin=False,
                kb_scope=None,
                bound_doc_ids=["doc-1"],
                linearrag_trace=[],
                dual_layer_scope={"ordinary_kb_doc_ids": ["doc-1"]},
                receipt_minter=minter,
            )
            dispatch_ctx = SimpleNamespace(
                kb_search_audit=[],
                evidence_ledger=EvidenceTokenLedger(run_id="run-1"),
            )
            result = builder.build_executor(
                _run_context(default_agent_kb_search_ordinal=1),
                dispatch_ctx,
            )({"query": "问题"}).payload

        self.assertEqual(retrieve.call_args.kwargs["provider_recall_budget"], 90)
        self.assertEqual(retrieve.call_args.kwargs["candidate_pool_limit"], 18)
        self.assertEqual(retrieve.call_args.kwargs["top_k"], 10)
        self.assertTrue(result["ok"])
        self.assertEqual(result["total"], 5)
        self.assertEqual(minted, [f"chunk-{index}" for index in range(5)])
        self.assertEqual(len(dispatch_ctx.evidence_ledger), 5)
        for index, item in enumerate(result["results"]):
            token = dispatch_ctx.evidence_ledger.resolve(item["evidence_token_id"])
            self.assertEqual(token.source_chunk_id, f"chunk-{index}")
            self.assertEqual(token.source_ref, f"source:chunk-{index}")
        self.assertEqual(result["retrieval_meta"]["gateway_candidate_count"], 18)
        self.assertEqual(result["retrieval_meta"]["reranker_output_count"], 10)
        self.assertEqual(result["retrieval_meta"]["model_visible_count"], 5)

    def test_default_agent_timeout_is_error_not_empty_success(self):
        from app.services.tool_runtime.search_skill_kb_tool import (
            build_search_skill_kb_runtime_tool,
        )

        audit = []
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=([], {
                "retrieval_status": "failed",
                "limitations": ["retrieval_deadline_exceeded"],
            }),
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(), skill_id="platform-default-agent-chat", user_id="u1",
                is_admin=False, kb_scope=None, linearrag_trace=[],
                bound_doc_ids=["doc-1"],
                dual_layer_scope={"ordinary_kb_doc_ids": ["doc-1"]},
            )
            result = builder.build_executor(
                _run_context(), SimpleNamespace(kb_search_audit=audit)
            )({"query": "玛巴洛沙韦 用法用量"}).payload

        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "retrieval_deadline_exceeded")
        self.assertEqual(audit[0]["status"], "error")
        self.assertEqual(audit[0]["retrieval_status"], "failed")
        self.assertNotIn("total", result)

    def test_default_agent_degraded_hits_remain_grounded_success(self):
        from app.services.tool_runtime.search_skill_kb_tool import (
            build_search_skill_kb_runtime_tool,
        )

        candidate = {
            "evidence_tier": "source_document",
            "doc_title": "儿童流感诊疗及预防指南",
            "page_no": 8,
            "text": "玛巴洛沙韦：体重小于20 kg者，2 mg/kg单次口服。",
            "source_chunk_id": "chunk-1",
            "retrieval_scores": {"lexical": 1.0},
        }
        audit = []
        with patch(
            "app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates",
            return_value=([candidate], {
                "retrieval_status": "degraded",
                "retrieval_mode": "lexical_only",
                "limitations": ["semantic_timeout_degraded"],
                "reranker_applied": False,
            }),
        ):
            builder = build_search_skill_kb_runtime_tool(
                object(), skill_id="platform-default-agent-chat", user_id="u1",
                is_admin=False, kb_scope=None, linearrag_trace=[],
                bound_doc_ids=["doc-1"],
                dual_layer_scope={"ordinary_kb_doc_ids": ["doc-1"]},
            )
            result = builder.build_executor(
                _run_context(), SimpleNamespace(kb_search_audit=audit)
            )({"query": "玛巴洛沙韦 用法用量"}).payload

        self.assertTrue(result["ok"])
        self.assertEqual(result["retrieval_status"], "degraded")
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["score"], 1.0)
        self.assertEqual(audit[0]["status"], "success")
        self.assertEqual(audit[0]["retrieval_status"], "degraded")
        self.assertTrue(audit[0]["dosage_evidence_sufficient"])
        self.assertEqual(
            audit[0]["results"],
            [{"doc_title": "儿童流感诊疗及预防指南", "page_no": 8}],
        )
        self.assertNotIn("content", audit[0]["results"][0])
        self.assertEqual(
            builder.display_projection({}, result)["display_summary"],
            "语义检索超时，已使用词法结果",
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

    @patch("app.services.document_retrieval_gateway.search")
    def test_hybrid_delivery_mints_host_receipts_and_floor_uses_only_served_span(self, mock_search):
        from app.services.deep_agent_tool_runtime_service import _build_generic_kb_receipt_minter
        from app.services.evidence_floor_service import apply_evidence_floor, delivered_sources
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
        from app.services.tool_runtime.kb_delivery import MAX_KB_CHUNK_CHARS, delivered_text
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        raw = "兰索拉唑口服规则原文。" + "甲" * MAX_KB_CHUNK_CHARS + "未交付尾部"
        mock_search.return_value = _gateway_bundle([
            dict(doc_id="doc-1", doc_title="审方规则", chunk_id="chunk-1",
                 parse_run_id="parse-1", projection_id="projection-1", page_no=6,
                 evidence_text_hash="a" * 64, text=raw),
            dict(doc_id="doc-1", doc_title="审方规则", chunk_id="discarded",
                 parse_run_id="parse-1", projection_id="projection-1", page_no=6,
                 evidence_text_hash="b" * 64, text="未返回的候选"),
        ])
        registry = HostReceiptRegistry(request_id="run-1", scope=SCOPE_SKILL_KB, run_id="run-1")
        ledger = EvidenceTokenLedger(run_id="run-1")
        builder = build_search_skill_kb_runtime_tool(
            object(), skill_id="sk-1", user_id="u1", is_admin=False,
            kb_scope=None, linearrag_trace=[], bound_doc_ids=["doc-1"],
            receipt_minter=_build_generic_kb_receipt_minter(registry),
        )
        payload = builder.build_executor(_run_context(), SimpleNamespace(evidence_ledger=ledger))(
            {"query": "兰索拉唑 口服", "top_k": 1, "_runtime_general_run_id": "forged-run"}
        ).payload
        self.assertFalse(mock_search.call_args.kwargs["allow_linearrag"])
        self.assertEqual(mock_search.call_args.kwargs["authorization_context"].persisted_run_id, "run-1")
        self.assertEqual(payload["retrieval_mode"], "hybrid")
        self.assertEqual(len(registry.receipts), 1)
        receipt = registry.receipts[0]
        item = payload["results"][0]
        self.assertEqual(item["source_ref"], receipt.source_ref)
        self.assertEqual(receipt.excerpt, raw[:MAX_KB_CHUNK_CHARS])
        self.assertEqual(receipt.excerpt, delivered_text(item))
        self.assertEqual(receipt.evidence_text_hash, "a" * 64)
        self.assertEqual(receipt.parse_run_id, "parse-1")
        self.assertEqual(receipt.projection_id, "projection-1")
        self.assertEqual(len(delivered_sources(registry)), 1)
        self.assertEqual(ledger.resolve(item["evidence_token_id"]).quote_text, receipt.excerpt)
        version = {"evidence_requirements": [{"item": "剂量", "require": "source_text"}]}
        supported = apply_evidence_floor(
            {"output": f"1. 剂量不合理。[[source:{receipt.source_ref}]]\n依据原文：兰索拉唑口服规则原文。"},
            version=version, registry=registry, run_id="run-1",
        )
        self.assertFalse(supported["trace"]["evidence_floor"]["needs_manual"])
        rejected = apply_evidence_floor(
            {"output": f"1. 剂量不合理。[[source:{receipt.source_ref}]]\n依据原文：未交付尾部"},
            version=version, registry=registry, run_id="run-1",
        )
        self.assertTrue(rejected["trace"]["evidence_floor"]["needs_manual"])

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
        self.assertFalse(call.kwargs["allow_linearrag"])
        self.assertEqual(call.kwargs["requested_scope"].requested_doc_ids, ("doc-1",))
        self.assertEqual(call.kwargs["authorization_context"].kind, "skill_run")
        self.assertEqual(call.kwargs["authorization_context"].persisted_run_id, "run-1")
        self.assertIs(result["ok"], True)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["score"], 0.3333)
        # Asset identity stays host-side (audit, evidence tokens); the model keeps passages and locators.
        self.assertNotIn("ref_id", result["results"][0])
        self.assertNotIn("version_id", result["results"][0])
        self.assertNotIn("retrieval_receipt", result)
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
    def test_skill_searches_use_native_loop_budget_instead_of_hidden_three_search_cap(self, mock_search):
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
            results = [execute({"query": "ppi"}).payload for _ in range(7)]

        self.assertEqual(7, mock_search.call_count)
        self.assertTrue(all(result["ok"] for result in results))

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
        self.assertIn("检索失败: RuntimeError: boom", result["error"])
        self.assertEqual(result["error_code"], "retrieval_exception")


if __name__ == "__main__":
    unittest.main()
