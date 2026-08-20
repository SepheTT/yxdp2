from __future__ import annotations

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import httpx

from app.llm.embedding import embed_texts_with_diagnostics, embed_texts_with_status


def _settings():
    return SimpleNamespace(
        embedding_model_name="embedding-model",
        embedding_api_key="secret",
        llm_api_key="",
        embedding_api_base="https://embedding.invalid/v1",
        llm_api_base="",
        embedding_dim=3,
        embedding_timeout_seconds=2.0,
    )


class EmbeddingDiagnosticsTests(TestCase):
    @patch("app.llm.embedding.get_settings", side_effect=lambda: _settings())
    @patch("app.llm.embedding.httpx.post")
    def test_http_failure_reports_only_safe_status(self, mock_post, _mock_settings) -> None:
        request = httpx.Request("POST", "https://embedding.invalid/v1/embeddings")
        mock_post.return_value = httpx.Response(429, request=request, json={"secret": "not-traced"})

        vectors, status, diagnostic = embed_texts_with_diagnostics(["private query"])

        self.assertEqual(status, "error")
        self.assertEqual(diagnostic, {"failure_kind": "http_status", "http_status": 429})
        self.assertEqual(len(vectors[0]), 3)
        self.assertNotIn("private query", str(diagnostic))
        self.assertNotIn("secret", str(diagnostic))

    @patch("app.llm.embedding.get_settings", side_effect=lambda: _settings())
    @patch("app.llm.embedding.httpx.post")
    def test_response_shape_and_legacy_pair_contract(self, mock_post, _mock_settings) -> None:
        request = httpx.Request("POST", "https://embedding.invalid/v1/embeddings")
        mock_post.return_value = httpx.Response(200, request=request, json={"unexpected": []})

        _vectors, status, diagnostic = embed_texts_with_diagnostics(["query"])
        legacy_vectors, legacy_status = embed_texts_with_status(["query"])

        self.assertEqual((status, diagnostic["failure_kind"]), ("error", "response_shape"))
        self.assertEqual(legacy_status, "error")
        self.assertEqual(len(legacy_vectors[0]), 3)
