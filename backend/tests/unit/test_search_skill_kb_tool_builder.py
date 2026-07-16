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
