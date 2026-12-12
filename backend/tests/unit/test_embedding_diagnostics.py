from __future__ import annotations

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import httpx

from app.llm.embedding import (
    embed_texts,
    embed_texts_with_diagnostics,
    embed_texts_with_status,
    sanitize_embedding_input,
)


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


class EmbeddingStalledAttemptTests(TestCase):
    def _settings(self, timeout):
        return SimpleNamespace(**{**vars(_settings()), "embedding_timeout_seconds": timeout})

    def _ok(self, n):
        request = httpx.Request("POST", "https://embedding.invalid/v1/embeddings")
        return httpx.Response(200, request=request, json={"data": [
            {"index": i, "embedding": [0.1, 0.2, 0.3]} for i in range(n)]})

    def test_stalled_query_embedding_is_retried_in_short_attempts(self) -> None:
        timeouts, clock = [], [100.0]

        def post(url, json, headers, timeout):
            timeouts.append(timeout)
            if len(timeouts) <= 2:
                clock[0] += timeout  # a stalled attempt uses its whole budget
                raise httpx.ReadTimeout("stalled upstream")
            return self._ok(len(json["input"]))

        with patch("app.llm.embedding.get_settings", side_effect=lambda: self._settings(20.0)), \
                patch("app.llm.embedding.time.monotonic", side_effect=lambda: clock[0]), \
                patch("app.llm.embedding.httpx.post", side_effect=post):
            vectors, status, diagnostic = embed_texts_with_diagnostics(["query"])
            explicit = embed_texts(["query"], timeout=4.0)
        self.assertEqual((status, diagnostic), ("remote_ok", {"failure_kind": None}))
        self.assertEqual(vectors, [[0.1, 0.2, 0.3]])
        self.assertEqual(explicit, [[0.1, 0.2, 0.3]])
        self.assertEqual(timeouts, [1.0, 2.0, 4.0, 1.0])  # 1 s, 2 s stalls, then success; explicit call succeeds first

    def test_second_stall_still_reports_timeout_within_the_deadline(self) -> None:
        clock = [100.0]

        def post(url, json, headers, timeout):
            clock[0] += timeout
            raise httpx.ReadTimeout("stalled upstream")

        with patch("app.llm.embedding.get_settings", side_effect=lambda: self._settings(2.0)), \
                patch("app.llm.embedding.time.monotonic", side_effect=lambda: clock[0]), \
                patch("app.llm.embedding.httpx.post", side_effect=post) as mock_post:
            _vectors, status, diagnostic = embed_texts_with_diagnostics(["query"])
            with self.assertRaises(httpx.TimeoutException):
                embed_texts(["query"], timeout=2.0)
        self.assertEqual((status, diagnostic), ("timeout", {"failure_kind": "timeout"}))
        self.assertTrue(all(call.kwargs["timeout"] <= 2.0 for call in mock_post.call_args_list))

    def test_stalled_bulk_ingest_batch_is_retried_within_its_budget(self) -> None:
        timeouts, clock = [], [100.0]

        def post(url, json, headers, timeout):
            timeouts.append(timeout)
            if len(timeouts) == 1:
                clock[0] += timeout
                raise httpx.ReadTimeout("stalled upstream")
            return self._ok(len(json["input"]))

        texts = [f"段落{i}" for i in range(64)]
        with patch("app.llm.embedding.get_settings", side_effect=lambda: self._settings(30.0)), \
                patch("app.llm.embedding.time.monotonic", side_effect=lambda: clock[0]), \
                patch("app.llm.embedding.httpx.post", side_effect=post):
            vectors, status, _diagnostic = embed_texts_with_diagnostics(texts)
        self.assertEqual((len(vectors), status), (64, "remote_ok"))
        self.assertEqual(timeouts, [5.0, 10.0])

    def test_eight_long_texts_first_wait_fits_a_healthy_reply(self) -> None:
        timeouts = []

        def post(url, json, headers, timeout):
            timeouts.append(timeout)
            if timeout < 0.6:  # a healthy reply for 8 x 2,000 chars
                raise httpx.ReadTimeout("cut before the healthy reply")
            return self._ok(len(json["input"]))

        with patch("app.llm.embedding.get_settings", side_effect=lambda: self._settings(15.0)), \
                patch("app.llm.embedding.httpx.post", side_effect=post):
            vectors, status, _diagnostic = embed_texts_with_diagnostics(["段" * 2000] * 8)
        self.assertEqual((len(vectors), status), (8, "remote_ok"))
        self.assertEqual(len(timeouts), 1)
        self.assertAlmostEqual(timeouts[0], 3 * (0.15 + 16_000 / 40_000))


class EmbeddingInputSanitizeTests(TestCase):
    def test_gateway_failing_samples_are_normalised(self) -> None:
        self.assertEqual(sanitize_embedding_input("阿莫西林 &&& 口服"), "阿莫西林 & 口服")
        self.assertEqual(sanitize_embedding_input("x&&&y"), "x&y")
        self.assertEqual(sanitize_embedding_input("a\x01&b"), "a&b")
        self.assertEqual(sanitize_embedding_input("a\x85b\x7f\x00c"), "abc")
        self.assertEqual(sanitize_embedding_input("&&\x01&"), "&")
        self.assertEqual(sanitize_embedding_input("————、、、***===||||"), "—、*=|")

    def test_plain_text_newlines_tabs_and_short_runs_unchanged(self) -> None:
        for text in ("阿莫西林胶囊，口服，一次0.5g，一日3次。", "第一行\n第二行\t列", "a&&b", "1000mg", "好好好", ""):
            self.assertEqual(sanitize_embedding_input(text), text)

    def test_idempotent(self) -> None:
        for text in ("阿莫西林 &&& 口服", "x\x02&&\x03&&y!!!", "……………。。。"):
            once = sanitize_embedding_input(text)
            self.assertEqual(sanitize_embedding_input(once), once)

    def test_both_entry_points_send_sanitised_text_and_keep_count(self) -> None:
        sent = []

        def post(url, json, headers, timeout):
            sent.append(list(json["input"]))
            request = httpx.Request("POST", url)
            return httpx.Response(200, request=request, json={"data": [
                {"index": i, "embedding": [0.1, 0.2, 0.3]} for i in range(len(json["input"]))]})

        texts = ["阿莫西林 &&& 口服", "x&&&y", "正常文本\n第二行", ""]
        with patch("app.llm.embedding.get_settings", side_effect=lambda: _settings()), \
                patch("app.llm.embedding.httpx.post", side_effect=post):
            vectors, status, _ = embed_texts_with_diagnostics(texts)
            plain = embed_texts(texts)
        expected = ["阿莫西林 & 口服", "x&y", "正常文本\n第二行", ""]
        self.assertEqual(sent, [expected, expected])
        self.assertEqual(status, "remote_ok")
        self.assertEqual(len(vectors), len(texts))
        self.assertEqual(len(plain), len(texts))
        self.assertEqual(texts[0], "阿莫西林 &&& 口服")  # caller's list is not mutated
