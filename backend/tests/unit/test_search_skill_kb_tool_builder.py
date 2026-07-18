from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestSearchSkillKbToolBuilder(unittest.TestCase):
    @patch("app.services.library_access_service.resolve_readable_doc_ids_for_skill")
    def test_resolves_readable_docs_with_user_and_scope(self, mock_resolve):
        from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids

        mock_resolve.return_value = ["doc-1", "doc-2"]
        conn = object()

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

    def test_default_agent_dual_layer_search_backfills_exact_runs_before_retrieval(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        scope = {
            "ordinary_kb_doc_ids": ["ordinary"],
            "distilled_kb_doc_ids": ["approved"],
            "document_source_run_ids": ["run-source"],
        }
        with patch(
            "app.services.document_source_retrieval_service.ensure_document_source_indexes"
        ) as ensure, patch(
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
            payload = builder.build_executor(None, None)({"query": "问题"}).payload

        ensure.assert_called_once_with(["run-source"])
        self.assertEqual(scope, rag.call_args.kwargs["scope"])
        self.assertEqual("用户原始问题", rag.call_args.kwargs["question"])
        self.assertEqual("问题", rag.call_args.kwargs["retrieval_query"])
        self.assertEqual("source_document", payload["evidence_tier"])

    def test_default_agent_stops_retrieval_after_direct_answer(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        with patch(
            "app.services.document_source_retrieval_service.ensure_document_source_indexes"
        ), patch(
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
            executor = builder.build_executor(None, None)
            first = executor({"query": "第一次"}).payload
            second = executor({"query": "不应执行"}).payload

        self.assertTrue(first["ok"])
        self.assertFalse(second["ok"])
        self.assertTrue(second["direct_answer_already_found"])
        self.assertEqual(1, rag.call_count)

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_dispatch_caps_top_k_and_formats_hits(self, mock_search):
        # The helper imports get_settings inside the executor; patching the
        # module-level alias would be fragile, so patch the canonical config call.
        from app.core import config as config_mod
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        mock_search.return_value = [
            {"chunk_id": "chunk-1", "source_chunk_id": "chunk-1", "ref_id": "asset-1", "version_id": "version-1", "source_type": "table", "doc_title": "指南", "page_no": 3, "text": "abc", "retrieval_score": 0.33333}
        ]
        conn = object()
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
            result = builder.build_executor(None, None)({"query": "ppi", "top_k": 999}).payload

        mock_search.assert_called_once_with(query="ppi", doc_ids=["doc-1"], top_k=20, conn=conn)
        self.assertIs(result["ok"], True)
        self.assertEqual(result["total"], 1)
        self.assertEqual(result["results"][0]["score"], 0.3333)
        self.assertEqual("asset-1", result["results"][0]["ref_id"])
        self.assertEqual("version-1", result["results"][0]["version_id"])
        self.assertEqual("table", result["results"][0]["source_type"])
        self.assertNotIn("evidence_token_id", result["results"][0])

    @patch("app.retrieval.pg_qdrant_stack.enrich_kb_search_hits")
    @patch("app.retrieval.pg_fts.search_retrieval_chunks_fts")
    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_clinical_grounding_rescue_prioritizes_specific_lexical_hit(
        self,
        mock_search,
        mock_fts,
        mock_enrich,
    ):
        from app.core import config as config_mod
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        mock_search.return_value = [
            {
                "chunk_id": "noise",
                "doc_title": "无关指南",
                "page_no": 1,
                "text": "一般用药原则",
                "retrieval_score": 0.9,
            }
        ]
        target = {
            "chunk_id": "target",
            "doc_id": "distilled-doc",
            "doc_title": "【2024年2月发布】抗癫痫发作药物联合使用中国专家共识",
            "page_no": 3,
            "text": "妊娠或计划妊娠女性在第1种ASM治疗失败后可考虑另一种单药治疗。",
            "_lexical_score": 0.2,
        }
        mock_fts.return_value = [target]
        mock_enrich.return_value = [
            {
                **target,
                "source_chunk_id": "target",
                "ref_id": "asset-target",
                "version_id": "version-target",
                "source_type": "paragraph",
            }
        ]
        conn = object()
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
                bound_doc_ids=["distilled-doc", "noise-doc"],
            )
            result = builder.build_executor(None, None)(
                {"query": "孕期服用抗癫痫药的核心原则", "top_k": 5}
            ).payload

        self.assertEqual("target", result["results"][0]["source_chunk_id"])
        self.assertEqual("asset-target", result["results"][0]["ref_id"])
        self.assertEqual("version-target", result["results"][0]["version_id"])
        self.assertEqual(
            ["妊娠 asm", "妊娠 asm 孕妇 育龄妇女"],
            [call.args[0] for call in mock_fts.call_args_list],
        )

    @patch("app.retrieval.pg_qdrant_stack.enrich_kb_search_hits")
    @patch("app.retrieval.pg_fts.search_retrieval_chunks_fts")
    def test_pregnancy_grounding_interleaves_paragraph_and_table_row(
        self,
        mock_fts,
        mock_enrich,
    ):
        from app.services.tool_runtime.search_skill_kb_tool import _grounded_lexical_rescue

        paragraph = {
            "chunk_id": "paragraph",
            "doc_title": "共识",
            "page_no": 3,
            "paragraph_id": "block-1",
            "text": "妊娠或计划妊娠女性在第1种ASM治疗失败后可考虑另一种单药治疗。",
            "_lexical_score": 0.2,
        }
        table_index = {
            "chunk_id": "table-index",
            "doc_title": "共识",
            "page_no": 5,
            "paragraph_id": "table:table-2:index",
            "text": "孕妇及育龄妇女慎用丙戊酸盐。",
            "_lexical_score": 0.3,
        }
        table_row = {
            "chunk_id": "table-row",
            "doc_title": "共识",
            "page_no": 5,
            "paragraph_id": "table:table-2:row-1",
            "text": "孕妇及育龄妇女慎用丙戊酸盐。",
            "_lexical_score": 0.2,
        }
        mock_fts.side_effect = [
            [paragraph],
            [table_index, table_row],
        ]
        mock_enrich.side_effect = lambda _conn, hits: hits

        result = _grounded_lexical_rescue(
            object(),
            query="孕期服用抗癫痫药的核心原则",
            bound_doc_ids=["doc-1"],
            top_k=5,
        )

        self.assertEqual(["paragraph", "table-row"], [item["chunk_id"] for item in result])

    @patch("app.retrieval.pg_qdrant_stack.enrich_kb_search_hits")
    @patch("app.services.tool_runtime.search_skill_kb_tool.fetch_all")
    def test_table_inventory_rescue_returns_requested_indexes_in_order(
        self,
        mock_fetch_all,
        mock_enrich,
    ):
        from app.services.tool_runtime.search_skill_kb_tool import _table_inventory_rescue

        mock_fetch_all.return_value = [
            {
                "chunk_id": f"table-{number}",
                "doc_id": "doc-1",
                "doc_title": "【2024年2月发布】抗癫痫发作药物联合使用中国专家共识",
                "page_no": 3 + number,
                "paragraph_id": f"table:t{number}:index",
                "chunk_text": f"表 {number} 主题 {number}",
            }
            for number in range(1, 8)
        ]
        mock_enrich.side_effect = lambda _conn, hits: hits

        result = _table_inventory_rescue(
            object(),
            query="请列出《抗癫痫发作药物联合使用中国专家共识》中表1至表7的主题",
            bound_doc_ids=["doc-1"],
            top_k=10,
        )

        self.assertEqual(
            [f"table-{number}" for number in range(1, 8)],
            [item["chunk_id"] for item in result],
        )

        single_result = _table_inventory_rescue(
            object(),
            query="请说明《抗癫痫发作药物联合使用中国专家共识》的表2",
            bound_doc_ids=["doc-1"],
            top_k=10,
        )
        self.assertEqual(
            ["table-2", "table-1", "table-3", "table-4", "table-5", "table-6", "table-7"],
            [item["chunk_id"] for item in single_result],
        )

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_dispatch_hard_caps_kb_searches_per_run(self, mock_search):
        from app.core import config as config_mod
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        mock_search.return_value = []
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
            execute = builder.build_executor(None, None)
            results = [execute({"query": "ppi"}).payload for _ in range(4)]

        self.assertEqual(3, mock_search.call_count)
        self.assertTrue(results[3]["search_limit_reached"])
        self.assertFalse(results[3]["ok"])

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid")
    def test_dispatch_mints_tokens_when_dispatch_context_has_ledger(self, mock_search):
        from app.core import config as config_mod
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
        from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_runtime_tool

        mock_search.return_value = [
            {"chunk_id": "chunk-1", "source_chunk_id": "chunk-1", "ref_id": "asset-1", "doc_title": "指南", "page_no": 3, "text": "abc", "retrieval_score": 0.33333}
        ]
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
                object(),
                skill_id="sk-1",
                user_id="u1",
                is_admin=False,
                kb_scope=None,
                linearrag_trace=[],
                bound_doc_ids=["doc-1"],
            )
            result = builder.build_executor(None, ctx)({"query": "ppi"}).payload

        token_id = result["results"][0]["evidence_token_id"]
        self.assertTrue(token_id.startswith("evtk_"))
        self.assertEqual(len(ctx.evidence_ledger), 1)
        self.assertEqual(ctx.evidence_ledger.resolve(token_id).quote_text, "abc")
        self.assertEqual(ctx.evidence_ledger.resolve(token_id).ref_id, "asset-1")

    @patch("app.retrieval.pg_qdrant_stack.search_kb_hybrid", side_effect=RuntimeError("boom"))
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
            result = builder.build_executor(None, None)({"query": "ppi"}).payload

        self.assertIs(result["ok"], False)
        self.assertIn("检索失败: boom", result["error"])


if __name__ == "__main__":
    unittest.main()
