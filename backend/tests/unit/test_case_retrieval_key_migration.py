from __future__ import annotations

import asyncio
import unittest
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch


class TestCaseRetrievalKeyMigration(unittest.TestCase):
    @patch("app.retrieval.pg_qdrant_stack.upsert_semantic_chunks")
    @patch("app.retrieval.pg_qdrant_stack.upsert_retrieval_chunks")
    @patch("app.retrieval.pg_fts.ensure_pg_schema", side_effect=AssertionError("runtime DDL"))
    def test_index_case_chunks_uses_case_snapshot_key(
        self,
        mock_ensure_schema,
        mock_upsert_retrieval,
        mock_upsert_semantic,
    ) -> None:
        from app.retrieval.pg_qdrant_stack import index_case_chunks


        count = index_case_chunks(
            case_id="case-1",
            case_version=3,
            run_id="run-1",
            chunks=[
                {
                    "chunk_id": "case_0",
                    "file_id": "file-1",
                    "doc_title": "case-a.pdf",
                    "page_no": 1,
                    "paragraph_id": "p1_1",
                    "text": "阿司匹林 100mg qd",
                }
            ],
            doc_title="retry-case",
        )

        self.assertEqual(count, 1)
        payload = mock_upsert_retrieval.call_args.args[0]
        self.assertEqual(payload[0]["chunk_id"], "case-1::v3::case_0")
        self.assertEqual(payload[0]["case_id"], "case-1")
        self.assertEqual(payload[0]["case_version"], 3)
        self.assertEqual(payload[0]["run_id"], "run-1")
        self.assertEqual(payload[0]["file_id"], "file-1")
        self.assertEqual(payload[0]["doc_title"], "case-a.pdf")
        mock_upsert_semantic.assert_called_once()


    @patch("app.retrieval.pg_qdrant_stack.search_semantic_remote", return_value=[])
    @patch("app.retrieval.pg_qdrant_stack.search_retrieval_chunks_fts", return_value=[])
    def test_search_case_hybrid_passes_case_snapshot_filters(
        self,
        mock_search_fts,
        mock_search_semantic,
    ) -> None:
        from app.retrieval.pg_qdrant_stack import search_case_hybrid

        search_case_hybrid(case_id="case-1", case_version=3, query="阿司匹林", top_k=12)

        self.assertEqual(mock_search_fts.call_args.kwargs["case_id"], "case-1")
        self.assertEqual(mock_search_fts.call_args.kwargs["case_version"], 3)
        self.assertEqual(mock_search_semantic.call_args.kwargs["case_id"], "case-1")
        self.assertEqual(mock_search_semantic.call_args.kwargs["case_version"], 3)

    @patch("app.retrieval.pg_fts.ensure_pg_schema", return_value=True)
    @patch("app.retrieval.pg_fts.pg_available", return_value=True)
    @patch("app.retrieval.pg_fts._connect")
    def test_pg_fts_case_search_uses_case_id_and_version(
        self,
        mock_connect,
        _mock_available,
        _mock_schema,
    ) -> None:
        from app.retrieval.pg_fts import search_retrieval_chunks_fts

        mock_cursor = MagicMock()
        mock_cursor.fetchall.return_value = []
        mock_conn = MagicMock()
        mock_conn.__enter__ = lambda s: s
        mock_conn.__exit__ = MagicMock(return_value=False)
        mock_conn.cursor.return_value.__enter__ = lambda s: mock_cursor
        mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)
        mock_connect.return_value = mock_conn

        search_retrieval_chunks_fts(
            "阿司匹林",
            source_scope="case",
            case_id="case-1",
            case_version=3,
            limit=10,
        )

        executed_sql = mock_cursor.execute.call_args.args[0]
        sql_params = mock_cursor.execute.call_args.args[1]
        self.assertIn("case_id = %s", executed_sql)
        self.assertIn("case_version = %s", executed_sql)
        self.assertIn("case-1", sql_params)
        self.assertIn(3, sql_params)

    @patch("app.retrieval.vector_qdrant._ensure_qdrant_collection", return_value=True)
    @patch("app.retrieval.vector_qdrant._embed", return_value=[0.1] * 1024)
    @patch("app.retrieval.vector_qdrant._qdrant_request")
    @patch("app.retrieval.vector_qdrant.get_settings")
    def test_qdrant_case_search_uses_case_id_and_version(
        self,
        mock_settings,
        mock_request,
        _mock_embed,
        _mock_ensure,
    ) -> None:
        from app.retrieval.vector_qdrant import search_semantic_remote

        mock_settings.return_value = MagicMock(
            vector_backend="qdrant",
            qdrant_url="http://localhost:6333",
            qdrant_collection="test",
        )
        mock_request.return_value = (200, {"result": []})

        search_semantic_remote(
            query="阿司匹林",
            source_scope="case",
            case_id="case-1",
            case_version=3,
            limit=10,
        )

        payload = mock_request.call_args.args[2]
        must_filters = payload["filter"]["must"]
        self.assertIn({"key": "case_id", "match": {"value": "case-1"}}, must_filters)
        self.assertIn({"key": "case_version", "match": {"value": 3}}, must_filters)




if __name__ == "__main__":
    unittest.main()
