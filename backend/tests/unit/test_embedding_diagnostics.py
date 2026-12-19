from __future__ import annotations

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import httpx

from app.llm.embedding import (
    embed_texts,
    embed_texts_with_diagnostics,
    embed_texts_with_status,
    strip_to_words,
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



class EmbeddingRejectedTextFallbackTests(TestCase):
    """Gateway rejects some symbol combinations with 502 (12-08 onward)."""

    def _gateway(self, *, down=False):
        sent = []

        def post(url, json, headers, timeout):
            batch = list(json["input"])
            sent.append(batch)
            request = httpx.Request("POST", url)
            if down or any("&&&" in text or "<>>" in text for text in batch):
                return httpx.Response(502, request=request, text="bad gateway")
            return httpx.Response(200, request=request, json={"data": [
                {"index": i, "embedding": [float(len(text)), 0.0, 1.0]} for i, text in enumerate(batch)]})
        return sent, post

    def _run(self, texts, **kwargs):
        sent, post = self._gateway(**kwargs)
        with patch("app.llm.embedding.get_settings", side_effect=lambda: _settings()), \
                patch("app.llm.embedding.httpx.post", side_effect=post):
            return embed_texts_with_diagnostics(texts), sent

    def test_strip_to_words(self) -> None:
        self.assertEqual(strip_to_words("阿莫西林 &&& 口服"), "阿莫西林 口服")
        self.assertEqual(strip_to_words("x<>>y\n0.5g\x01"), "x y 0 5g")
        self.assertEqual(strip_to_words("<>>&&&"), "（无可读文字）")

    def test_normal_batch_is_sent_once_unchanged(self) -> None:
        texts = ["阿莫西林 口服", "a&&b\n第二行"]
        (vectors, status, diagnostic), sent = self._run(texts)
        self.assertEqual(sent, [texts])
        self.assertEqual((status, diagnostic), ("remote_ok", {"failure_kind": None}))
        self.assertEqual(len(vectors), 2)

    def test_mixed_batch_keeps_good_texts_and_strips_only_rejected(self) -> None:
        texts = ["阿莫西林 &&& 口服", "正常文本", "x<>>y"]
        (vectors, status, diagnostic), sent = self._run(texts)
        self.assertEqual(status, "remote_ok")
        self.assertEqual(diagnostic, {"failure_kind": None, "stripped_texts": 2})
        self.assertEqual(sent[1:], [["阿莫西林 &&& 口服"], ["正常文本"], ["x<>>y"], ["阿莫西林 口服"], ["x y"]])
        self.assertEqual(vectors, [[7.0, 0.0, 1.0], [4.0, 0.0, 1.0], [3.0, 0.0, 1.0]])

    def test_single_rejected_query_is_stripped(self) -> None:
        (vectors, status, diagnostic), sent = self._run(["x<>>y"])
        self.assertEqual((status, diagnostic["stripped_texts"]), ("remote_ok", 1))
        self.assertEqual(sent, [["x<>>y"], ["x y"]])

    def test_provider_down_still_fails(self) -> None:
        (vectors, status, diagnostic), sent = self._run(["a", "b"], down=True)
        self.assertEqual((status, diagnostic), ("error", {"failure_kind": "http_status", "http_status": 502}))
        self.assertEqual(sent, [["a", "b"], ["a"], ["b"]])  # no stripped retries when every text fails alone
        self.assertEqual(len(vectors), 2)

    def test_excluded_failures_are_not_retried(self) -> None:
        request = httpx.Request("POST", "https://embedding.invalid/v1/embeddings")
        for code in (401, 403, 404, 429):
            error_type = "access_denied" if code == 403 else "upstream_error"
            reply = httpx.Response(code, request=request, json={"error": {"type": error_type}})
            with self.subTest(code=code), \
                    patch("app.llm.embedding.get_settings", return_value=_settings()), \
                    patch("app.llm.embedding.httpx.post", return_value=reply) as post:
                _vectors, status, diagnostic = embed_texts_with_diagnostics(["a", "b"])
                self.assertEqual((status, diagnostic), (
                    "error", {"failure_kind": "http_status", "http_status": code}))
                post.assert_called_once()

    def test_upstream_403_diagnostic_only_exposes_fixed_marker(self) -> None:
        request = httpx.Request("POST", "https://embedding.invalid/v1/embeddings")
        private = "fixture-key and fixture-body"
        cases = [
            ({"text": private}, {}),
            ({"json": [private]}, {}),
            ({"json": {"error": private}}, {}),
            ({"json": {"error": {"type": private, "message": private}}}, {}),
            ({"json": {"error": {"type": "UPSTREAM_ERROR", "message": private}}}, {}),
            ({"json": {"error": {"type": "upstream_error", "message": private}}},
             {"upstream_rejection": True}),
        ]
        for index, (body, marker) in enumerate(cases):
            reply = httpx.Response(403, request=request, **body)
            with self.subTest(index=index), \
                    patch("app.llm.embedding.get_settings", return_value=_settings()), \
                    patch("app.llm.embedding.httpx.post", return_value=reply) as post:
                _vectors, status, diagnostic = embed_texts_with_diagnostics(["0.5g"])
                self.assertEqual((status, diagnostic), (
                    "error", {"failure_kind": "http_status", "http_status": 403, **marker}))
                post.assert_called_once()
                self.assertEqual(post.call_args.kwargs["json"]["input"], ["0.5g"])

    def test_upstream_403_batch_retries_original_texts_in_order(self) -> None:
        texts = ["a&&b", "0.5g"]
        request = httpx.Request("POST", "https://embedding.invalid/v1/embeddings")
        expected = [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
        replies = [httpx.Response(403, request=request, json={"error": {"type": "upstream_error"}})]
        replies.extend(
            httpx.Response(200, request=request, json={"data": [{"index": 0, "embedding": values}]})
            for values in expected
        )
        with patch("app.llm.embedding.get_settings", return_value=_settings()), \
                patch("app.llm.embedding.httpx.post", side_effect=replies) as post:
            vectors, status, diagnostic = embed_texts_with_diagnostics(texts)
        self.assertEqual((vectors, status, diagnostic), (
            expected, "remote_ok", {"failure_kind": None, "stripped_texts": 0}))
        self.assertEqual([call.kwargs["json"]["input"] for call in post.call_args_list],
                         [texts, ["a&&b"], ["0.5g"]])

    def test_upstream_403_batch_stops_on_first_original_failure(self) -> None:
        texts = ["a&&b"] + [f"段落{i}" for i in range(63)]
        request = httpx.Request("POST", "https://embedding.invalid/v1/embeddings")
        rejected = httpx.Response(403, request=request, json={"error": {"type": "upstream_error"}})
        for reply, diagnostic in (
            (rejected, {"failure_kind": "http_status", "http_status": 403, "upstream_rejection": True}),
            (httpx.Response(502, request=request), {"failure_kind": "http_status", "http_status": 502}),
        ):
            with self.subTest(code=reply.status_code), \
                    patch("app.llm.embedding.get_settings", return_value=_settings()), \
                    patch("app.llm.embedding.httpx.post", side_effect=[rejected, reply]) as post:
                _vectors, status, actual = embed_texts_with_diagnostics(texts)
                self.assertEqual((status, actual), ("error", diagnostic))
                self.assertEqual([call.kwargs["json"]["input"] for call in post.call_args_list],
                                 [texts, ["a&&b"]])

    def test_embed_texts_uses_same_fallback(self) -> None:
        sent, post = self._gateway()
        with patch("app.llm.embedding.get_settings", side_effect=lambda: _settings()), \
                patch("app.llm.embedding.httpx.post", side_effect=post):
            vectors = embed_texts(["正常", "x<>>y"])
        self.assertEqual(vectors, [[2.0, 0.0, 1.0], [3.0, 0.0, 1.0]])

    def test_slow_batch_rejection_leaves_retry_budget(self) -> None:
        clock = [100.0]
        sent, post = self._gateway()

        def timed_post(url, json, headers, timeout):
            # a rejected 64-text batch takes most of the 30 s budget; each single send 0.5 s
            clock[0] += 29.0 if len(json["input"]) > 1 else 0.5
            return post(url, json, headers, timeout)

        texts = [f"正常段落{i}" for i in range(63)] + ["x<>>y"]
        settings = SimpleNamespace(**{**vars(_settings()), "embedding_timeout_seconds": 30.0})
        with patch("app.llm.embedding.get_settings", side_effect=lambda: settings), \
                patch("app.llm.embedding.time.monotonic", side_effect=lambda: clock[0]), \
                patch("app.llm.embedding.httpx.post", side_effect=timed_post):
            vectors, status, diagnostic = embed_texts_with_diagnostics(texts)
        self.assertEqual((status, diagnostic), ("remote_ok", {"failure_kind": None, "stripped_texts": 1}))
        self.assertEqual(len(vectors), 64)
        self.assertEqual(len(sent), 1 + 64 + 1)

    def _scripted(self, replies, *, cost=lambda batch, timeout: 0.1):
        """replies(batch) -> 'ok' | int status | 'timeout' | 'transport'."""
        clock, sent = [100.0], []

        def post(url, json, headers, timeout):
            batch = list(json["input"])
            sent.append(batch)
            clock[0] += cost(batch, timeout)
            reply = replies(batch)
            request = httpx.Request("POST", url)
            if reply == "timeout":
                raise httpx.ReadTimeout("stalled")
            if reply == "transport":
                raise httpx.ConnectError("refused", request=request)
            if reply != "ok":
                return httpx.Response(reply, request=request)
            return httpx.Response(200, request=request, json={"data": [
                {"index": i, "embedding": [0.1, 0.2, 0.3]} for i in range(len(batch))]})
        return clock, sent, post

    def _patched(self, clock, post):
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch("app.llm.embedding.get_settings", side_effect=lambda: _settings()))
        stack.enter_context(patch("app.llm.embedding.time.monotonic", side_effect=lambda: clock[0]))
        stack.enter_context(patch("app.llm.embedding.httpx.post", side_effect=post))
        return stack

    def test_other_single_failure_is_not_stripped_and_keeps_its_reason(self) -> None:
        for reply, expected in ((429, {"failure_kind": "http_status", "http_status": 429}),
                                ("transport", {"failure_kind": "transport"})):
            clock, sent, post = self._scripted(
                lambda batch, reply=reply: 502 if len(batch) > 1 else ("ok" if batch == ["ok"] else reply))
            with self._patched(clock, post):
                _vectors, status, diagnostic = embed_texts_with_diagnostics(["ok", "0.5g"])
            self.assertEqual((status, diagnostic), ("error", expected))
            self.assertEqual(sent, [["ok", "0.5g"], ["ok"], ["0.5g"]])  # "0 5g" never sent

    def test_stripped_send_timeout_is_reported_and_raised_for_explicit_timeout(self) -> None:
        replies = lambda batch: 502 if batch == ["x<>>y"] else "timeout"
        cost = lambda batch, timeout: 0.1 if batch == ["x<>>y"] else timeout
        clock, sent, post = self._scripted(replies, cost=cost)
        with self._patched(clock, post):
            _vectors, status, diagnostic = embed_texts_with_diagnostics(["x<>>y"])
        self.assertEqual((status, diagnostic), ("timeout", {"failure_kind": "timeout"}))
        clock, sent, post = self._scripted(replies, cost=cost)
        with self._patched(clock, post), self.assertRaises(httpx.TimeoutException):
            embed_texts(["x<>>y"], timeout=1.0)

    def test_explicit_short_budget_is_not_extended_for_a_batch(self) -> None:
        texts = ["query"] + [f"实体{i}" for i in range(31)] + ["x<>>y"]
        clock, sent, post = self._scripted(
            lambda batch: 502 if any("<>>" in t for t in batch) else "ok",
            cost=lambda batch, timeout: min(timeout, 1.5 if len(batch) > 1 else 0.3))
        with self._patched(clock, post):
            _vectors, status, _diagnostic = embed_texts_with_diagnostics(texts, timeout=2.0)
        self.assertEqual(status, "timeout")
        self.assertLessEqual(clock[0] - 100.0, 2.0 + 1e-9)
        self.assertLess(len(sent), 5)
