from __future__ import annotations

import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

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


class QdrantEmbeddingRetryTests(unittest.TestCase):
    def check_batch(self, texts, rejection_for, *, batch_size=64, timeout_on_request=None,
                    delay_for=None, embedding_timeout=5.0):
        sent = []
        clock = [100.0]
        expected = {text: [float(i + 1), 0.25, -0.5] for i, text in enumerate(texts)}
        settings = SimpleNamespace(
            embedding_model_name="fixture", embedding_dim=3, embedding_timeout_seconds=embedding_timeout,
            embedding_api_base="https://embedding.invalid/v1", embedding_api_key="fixture",
        )

        def post(url, json, headers, timeout):
            batch = json["input"]
            sent.append(batch)
            request = httpx.Request("POST", url)
            if len(sent) == timeout_on_request:
                raise httpx.ReadTimeout("fixture read timeout", request=request)
            if delay_for is not None:
                delay = delay_for(batch)
                self.assertGreater(timeout, 0)
                clock[0] += min(delay, timeout)
                if delay > timeout:
                    raise httpx.ReadTimeout("fixture read timeout", request=request)
            rejection = rejection_for(batch)
            if rejection == 403:
                return httpx.Response(403, request=request, json={"error": {
                    "message": "openai_error", "type": "bad_response_status_code",
                    "code": "bad_response_status_code", "param": "untrusted fixture response",
                }})
            if rejection is not None:
                status, error = rejection
                return httpx.Response(status, request=request, json={"error": error})
            return httpx.Response(200, request=request, json={"data": [
                {"index": i, "embedding": expected[text]} for i, text in reversed(list(enumerate(batch)))
            ]})

        chunks = [dict(chunk_id=f"chunk-{i}", source_scope="kb", search_text=text)
                  for i, text in enumerate(texts)]
        with (
            patch.dict("os.environ", {"QDRANT_UPSERT_BATCH_SIZE": str(batch_size)}),
            patch("app.llm.embedding.get_settings", return_value=settings),
            patch("app.llm.embedding.time.monotonic", side_effect=lambda: clock[0]) if delay_for else nullcontext(),
            patch("app.llm.embedding.httpx.post", side_effect=post),
            patch("app.retrieval.vector_qdrant._get_embed_dim", return_value=3),
            patch("app.retrieval.vector_qdrant._qdrant_request", return_value=(200, {})) as upsert,
        ):
            try:
                count = _upsert_qdrant_points("http://qdrant", "chunks", chunks, raise_on_error=True)
            except RuntimeError as exc:
                upsert.assert_not_called()
                self.elapsed = clock[0] - 100.0
                return sent, str(exc)

        self.assertEqual(count, len(chunks))
        upsert.assert_called_once()
        points = upsert.call_args.args[2]["points"]
        self.assertEqual([(point["payload"]["chunk_id"], point["vector"]) for point in points],
                         [(chunk["chunk_id"], expected[text]) for chunk, text in zip(chunks, texts)])
        self.elapsed = clock[0] - 100.0
        return sent, None

    def test_timeout_bisects_a_slow_64_text_window_in_order(self):
        texts = [f"原文 {i}" for i in range(64)]
        sent, failure = self.check_batch(
            texts, lambda _: None, delay_for=lambda batch: float(len(batch)), embedding_timeout=30,
        )
        self.assertIsNone(failure)
        self.assertEqual(list(dict.fromkeys(map(tuple, sent))), [
            tuple(texts[start:stop]) for start, stop in
            ((0, 64), (0, 32), (0, 16), (16, 32), (32, 64), (32, 48), (48, 64))
        ])
        self.assertLessEqual(self.elapsed, 158)

    def test_timeout_on_later_singleton_fails_whole_window_without_writing(self):
        texts = ["甲", "乙", "丙"]
        sent, failure = self.check_batch(
            texts, lambda _: None, delay_for=lambda batch: 100 if "丙" in batch else 0.5,
            embedding_timeout=8,
        )
        self.assertEqual(sent[-3:], [["乙", "丙"], ["乙"], ["丙"]])
        self.assertIn("INDEX_EMBEDDING_UNAVAILABLE: timeout failure_kind=timeout", failure)

    def test_timeout_split_stops_at_window_deadline(self):
        texts = [f"原文 {i}" for i in range(64)]
        sent, failure = self.check_batch(
            texts, lambda _: None, delay_for=lambda batch: 60 if len(batch) > 1 else 0.5,
            embedding_timeout=30,
        )
        self.assertIn("INDEX_EMBEDDING_UNAVAILABLE: timeout failure_kind=timeout", failure)
        self.assertLess(len(sent), 32)
        self.assertAlmostEqual(self.elapsed, 158, delta=0.05)

    def test_timeout_and_gateway_403_share_request_budget(self):
        texts = [f"原文 {i}" for i in range(64)]
        sent, failure = self.check_batch(
            texts, lambda batch: 403 if len(batch) > 1 else None,
            delay_for=lambda batch: 60 if batch == texts else 0.1, embedding_timeout=30,
        )
        self.assertEqual(len(sent), 32)
        first_split = next(i for i, batch in enumerate(sent) if len(batch) < 64)
        self.assertEqual(sent[first_split:first_split + 3], [texts[:32], texts[:1], texts[:16]])
        self.assertIn("failure_kind=http_status http_status=403 gateway_code=bad_response_status_code", failure)

    def test_gateway_403_bisects_only_rejected_batches_in_order(self):
        texts = [f"原文 [{i}] <>>\n" for i in range(64)]
        sent, failure = self.check_batch(
            texts, lambda batch: 403 if batch in (texts, texts[32:]) else None,
        )
        self.assertIsNone(failure)
        self.assertEqual(sent, [texts, texts[:1], texts[:32], texts[32:], texts[32:48], texts[48:]])

    def test_gateway_403_on_single_text_fails_with_safe_detail(self):
        rejected = "原文 <>>\n"
        for texts, expected_requests in (([rejected], [[rejected]]),
                                         (["通过", rejected], [["通过", rejected], ["通过"], [rejected]])):
            with self.subTest(texts=texts):
                sent, failure = self.check_batch(texts, lambda batch: 403 if rejected in batch else None)
                self.assertEqual(sent, expected_requests)
                self.assertIn("failure_kind=http_status http_status=403 gateway_code=bad_response_status_code", failure)
                self.assertNotIn("untrusted fixture response", failure)
                self.assertNotIn(rejected, failure)

    def test_gateway_403_stops_if_first_original_text_is_also_rejected(self):
        texts = ["禁止", "另一条"]
        sent, failure = self.check_batch(texts, lambda _: 403)
        self.assertEqual(sent, [texts, texts[:1]])
        self.assertIn("http_status=403 gateway_code=bad_response_status_code", failure)

    def test_gateway_403_stops_at_request_budget(self):
        texts = [f"原文 {i}" for i in range(256)]
        sent, failure = self.check_batch(texts, lambda batch: 403 if len(batch) > 1 else None,
                                         batch_size=256)
        self.assertEqual(len(sent), 32)
        self.assertIn("http_status=403 gateway_code=bad_response_status_code", failure)

    def test_gateway_403_counts_timeout_resends_toward_request_budget(self):
        texts = [f"原文 {i}" for i in range(256)]
        for stage, attempt in (("initial", 1), ("probe", 2), ("split", 3)):
            with self.subTest(stage=stage):
                sent, failure = self.check_batch(
                    texts, lambda batch: 403 if len(batch) > 1 else None,
                    batch_size=256, timeout_on_request=attempt,
                )
                self.assertEqual(sent[attempt - 1], sent[attempt])
                self.assertEqual(len(sent), 32)
                self.assertIn("http_status=403 gateway_code=bad_response_status_code", failure)

    def test_gateway_403_does_not_resend_after_timeout_on_final_attempt(self):
        texts = [f"原文 {i}" for i in range(256)]
        sent, failure = self.check_batch(
            texts, lambda batch: 403 if len(batch) > 1 else None,
            batch_size=256, timeout_on_request=32,
        )
        self.assertEqual(len(sent), 32)
        self.assertIn("failure_kind=timeout", failure)

    def test_existing_502_recovery_is_not_limited_by_403_request_budget(self):
        texts = [f"原文 {i}" for i in range(64)]
        sent, failure = self.check_batch(texts, lambda batch: (502, {}) if batch == texts else None)
        self.assertIsNone(failure)
        self.assertEqual(sent, [texts, *([text] for text in texts)])

    def test_forbidden_without_known_gateway_signature_does_not_split(self):
        texts = ["第一条", "第二条"]
        sent, failure = self.check_batch(texts, lambda _: (403, {"type": "access_denied"}))
        self.assertEqual(sent, [texts])
        self.assertIn("failure_kind=http_status http_status=403", failure)
        self.assertNotIn("access_denied", failure)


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
