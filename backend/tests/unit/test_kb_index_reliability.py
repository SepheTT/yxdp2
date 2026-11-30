from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.retrieval.pg_fts import upsert_retrieval_chunks  # noqa: E402
from app.retrieval.pg_qdrant_stack import index_kb_chunks  # noqa: E402
from app.retrieval.vector_qdrant import (  # noqa: E402
    _upsert_qdrant_points,
    count_qdrant_points_by_doc,
    scroll_qdrant_chunk_identities_by_run,
)


_CHUNKS = [
    {
        "chunk_id": "doc-1::kb::0",
        "source_scope": "kb",
        "doc_id": "doc-1",
        "text": "患者使用阿司匹林。",
        "is_searchable": True,
    },
    {
        "chunk_id": "doc-1::kb::1",
        "source_scope": "kb",
        "doc_id": "doc-1",
        "text": "需关注出血风险。",
        "is_searchable": True,
    },
]


class KBIndexReliabilityTests(unittest.TestCase):
    @patch("app.retrieval.pg_qdrant_stack.get_settings")
    @patch("app.retrieval.pg_qdrant_stack.upsert_semantic_chunks")
    @patch("app.retrieval.pg_qdrant_stack.upsert_retrieval_chunks")
    @patch("app.retrieval.pg_fts.ensure_pg_schema", side_effect=AssertionError("runtime DDL"))
    def test_index_kb_chunks_fails_when_pg_fts_writes_fewer_chunks(
        self,
        _ensure_schema,
        mock_fts,
        mock_vector,
        mock_settings,
    ) -> None:
        mock_fts.return_value = 1
        mock_vector.return_value = 2
        mock_settings.return_value = SimpleNamespace(vector_backend="qdrant", qdrant_url="http://qdrant")

        with self.assertRaisesRegex(RuntimeError, "PG FTS indexed 1/2"):
            index_kb_chunks(_CHUNKS)

    @patch("app.retrieval.pg_qdrant_stack.get_settings")
    @patch("app.retrieval.pg_qdrant_stack.upsert_semantic_chunks")
    @patch("app.retrieval.pg_qdrant_stack.upsert_retrieval_chunks")
    @patch("app.retrieval.pg_fts.ensure_pg_schema", side_effect=AssertionError("runtime DDL"))
    def test_index_kb_chunks_fails_when_qdrant_writes_fewer_chunks(
        self,
        _ensure_schema,
        mock_fts,
        mock_vector,
        mock_settings,
    ) -> None:
        mock_fts.return_value = 2
        mock_vector.return_value = 0
        mock_settings.return_value = SimpleNamespace(vector_backend="qdrant", qdrant_url="http://qdrant")

        with self.assertRaisesRegex(RuntimeError, "Qdrant indexed 0/2"):
            index_kb_chunks(_CHUNKS)

    @patch("app.retrieval.pg_qdrant_stack.get_settings")
    @patch("app.retrieval.pg_qdrant_stack.upsert_semantic_chunks")
    @patch("app.retrieval.pg_qdrant_stack.upsert_retrieval_chunks")
    @patch("app.retrieval.pg_fts.ensure_pg_schema", side_effect=AssertionError("runtime DDL"))
    def test_index_kb_chunks_allows_disabled_qdrant(
        self,
        _ensure_schema,
        mock_fts,
        mock_vector,
        mock_settings,
    ) -> None:
        mock_fts.return_value = 2
        mock_vector.return_value = 0
        mock_settings.return_value = SimpleNamespace(vector_backend="local", qdrant_url="")

        self.assertEqual(index_kb_chunks(_CHUNKS), 2)

    @patch("app.retrieval.pg_fts.logger")
    @patch("app.retrieval.pg_fts._connect", side_effect=RuntimeError("db down"))
    @patch("app.retrieval.pg_fts.ensure_pg_schema", return_value=True)
    @patch("app.retrieval.pg_fts.pg_available", return_value=True)
    def test_upsert_retrieval_chunks_can_raise_on_write_failure(
        self,
        _pg_available,
        _ensure_schema,
        _connect,
        _logger,
    ) -> None:
        with self.assertRaisesRegex(RuntimeError, "db down"):
            upsert_retrieval_chunks(_CHUNKS, raise_on_error=True)

    @patch("app.retrieval.vector_qdrant._qdrant_request")
    @patch("app.retrieval.vector_qdrant.get_settings")
    def test_count_qdrant_points_by_doc_uses_doc_filter(self, mock_settings, mock_request) -> None:
        mock_settings.return_value = SimpleNamespace(
            vector_backend="qdrant",
            qdrant_url="http://qdrant",
            qdrant_collection="chunks",
            qdrant_api_key="",
        )
        mock_request.return_value = (200, {"result": {"count": 2}})

        self.assertEqual(count_qdrant_points_by_doc("doc-1"), 2)

        method, url, payload = mock_request.call_args.args
        self.assertEqual(method, "POST")
        self.assertEqual(url, "http://qdrant/collections/chunks/points/count")
        self.assertEqual(
            payload["filter"]["must"],
            [
                {"key": "doc_id", "match": {"value": "doc-1"}},
                {"key": "source_scope", "match": {"value": "kb"}},
            ],
        )


    @patch("app.retrieval.vector_qdrant._get_embed_dim", return_value=3)
    @patch("app.retrieval.vector_qdrant._qdrant_request")
    @patch("app.retrieval.vector_qdrant.embed_texts_with_diagnostics")
    def test_failed_embedding_never_indexes_placeholder_vectors(
        self, mock_embed, mock_request, _mock_dim
    ) -> None:
        mock_embed.return_value = ([[0.1, 0.2, 0.3]] * 2, "timeout", {"failure_kind": "timeout"})

        with self.assertRaisesRegex(RuntimeError, "INDEX_EMBEDDING_UNAVAILABLE: timeout"):
            _upsert_qdrant_points("http://qdrant", "chunks", _CHUNKS, raise_on_error=True)
        self.assertEqual(_upsert_qdrant_points("http://qdrant", "chunks", _CHUNKS), 0)
        mock_request.assert_not_called()

    @patch("app.retrieval.vector_qdrant._get_embed_dim", return_value=3)
    @patch("app.retrieval.vector_qdrant._qdrant_request", return_value=(200, {}))
    @patch("app.retrieval.vector_qdrant.embed_texts_with_diagnostics")
    def test_offline_placeholder_vectors_are_still_indexed(
        self, mock_embed, mock_request, _mock_dim
    ) -> None:
        mock_embed.return_value = ([[0.1, 0.2, 0.3]] * 2, "placeholder", {"failure_kind": "no_api_key"})

        self.assertEqual(_upsert_qdrant_points("http://qdrant", "chunks", _CHUNKS, raise_on_error=True), 2)
        mock_request.assert_called_once()


@patch(
    "app.retrieval.vector_qdrant.get_settings",
    return_value=SimpleNamespace(
        vector_backend="qdrant", qdrant_url="http://qdrant", qdrant_collection="chunks"
    ),
)
class QdrantRunScrollTests(unittest.TestCase):
    @patch(
        "app.retrieval.vector_qdrant._qdrant_request",
        return_value=(404, {"status": {"error": "Not found: Collection `chunks` doesn't exist!"}, "time": 0.005}),
    )
    def test_missing_collection_on_first_page_is_empty(self, mock_request, _mock_settings) -> None:
        self.assertEqual(scroll_qdrant_chunk_identities_by_run("run-1"), [])
        mock_request.assert_called_once()
        self.assertNotIn("offset", mock_request.call_args.args[2])

    @patch("app.retrieval.vector_qdrant._qdrant_request")
    def test_other_first_page_404_is_an_error(self, mock_request, _mock_settings) -> None:
        bodies = (
            {},
            {"raw": "<html>route not found</html>"},
            {"status": {"error": "Not found: Collection `other` doesn't exist!"}},
            {"status": {"error": "Not found: Point with id 1 does not exists!"}},
        )
        for body in bodies:
            with self.subTest(body=body):
                mock_request.reset_mock()
                mock_request.return_value = (404, body)
                with self.assertRaisesRegex(RuntimeError, "Qdrant scroll failed: status=404"):
                    scroll_qdrant_chunk_identities_by_run("run-1")

    @patch("app.retrieval.vector_qdrant._qdrant_request")
    def test_missing_collection_on_later_page_is_an_error(self, mock_request, _mock_settings) -> None:
        for payload in ({"chunk_id": "chunk-1"}, {}):
            with self.subTest(payload=payload):
                mock_request.reset_mock()
                mock_request.side_effect = [
                    (200, {"result": {"points": [{"id": 1, "payload": payload}], "next_page_offset": 2}}),
                    (404, {"status": {"error": "Not found: Collection `chunks` doesn't exist!"}}),
                ]

                with self.assertRaisesRegex(RuntimeError, "Qdrant scroll failed: status=404"):
                    scroll_qdrant_chunk_identities_by_run("run-1")
                self.assertEqual(mock_request.call_count, 2)
                self.assertEqual(mock_request.call_args.args[2]["offset"], 2)


if __name__ == "__main__":
    unittest.main()
