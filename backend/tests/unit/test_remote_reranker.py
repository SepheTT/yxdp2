from __future__ import annotations

import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from app.retrieval.remote_reranker import RemoteReranker
from app.retrieval import reranker as runtime


class RemoteRerankerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.scorer = RemoteReranker(
            api_base="https://aiapi.example/v1",
            api_key="private-test-key",
            model="bge-reranker-v2-m3",
            timeout_seconds=15,
        )

    def test_full_scores_restore_original_indices(self) -> None:
        captured = []

        def respond(request):
            captured.append(request)
            return httpx.Response(200, json={"results": [
                {"index": 1, "relevance_score": 0.9},
                {"index": 0, "relevance_score": 0.2},
            ]})

        real_client = httpx.Client
        with patch("app.retrieval.remote_reranker.httpx.Client", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(respond), **kw)):
            scores = self.scorer.compute_score([["问题", "甲"], ["问题", "乙"]], timeout_seconds=3)
        self.assertEqual(scores, [0.2, 0.9])
        self.assertEqual(captured[0].url.path, "/v1/rerank")
        self.assertEqual(json.loads(captured[0].content), {
            "model": "bge-reranker-v2-m3", "query": "问题",
            "documents": ["甲", "乙"], "top_n": 2, "return_documents": False,
        })
        self.assertEqual(captured[0].headers["authorization"], "Bearer private-test-key")

    def test_stalled_first_attempt_is_retried_once_within_the_deadline(self) -> None:
        timeouts, calls, clock = [], [], [100.0]

        def respond(request):
            calls.append(request)
            if len(calls) == 1:
                clock[0] += timeouts[-1]  # A stall uses the whole attempt.
                raise httpx.ReadTimeout("stalled upstream", request=request)
            return httpx.Response(200, json={"results": [{"index": 0, "relevance_score": 0.7}]})

        real_client = httpx.Client
        def client(**kw):
            timeouts.append(kw["timeout"])
            return real_client(transport=httpx.MockTransport(respond), **kw)
        monotonic = patch("app.retrieval.remote_reranker.time.monotonic", side_effect=lambda: clock[0])
        with monotonic, patch("app.retrieval.remote_reranker.httpx.Client", side_effect=client):
            self.assertEqual(self.scorer.compute_score([["问题", "甲"]], timeout_seconds=10), [0.7])
        self.assertEqual(len(calls), 2)
        self.assertEqual(timeouts[0], 1.0)
        self.assertEqual(timeouts[1], 9.0)
        # A short caller deadline is split, never exceeded.
        timeouts.clear(); calls.clear()
        monotonic = patch("app.retrieval.remote_reranker.time.monotonic", side_effect=lambda: clock[0])
        with monotonic, patch("app.retrieval.remote_reranker.httpx.Client", side_effect=client):
            self.scorer.compute_score([["问题", "甲"]], timeout_seconds=2)
        self.assertEqual(timeouts[0], 1.0)
        self.assertEqual(sum(timeouts), 2.0)

    def test_large_batch_first_attempt_fits_a_healthy_reply(self) -> None:
        # 11-03: the healthy node needs 1.5 s for 100 x 600 chars; a 1 s first
        # attempt would cut it and the retry would land on the stalled node.
        from app.retrieval.remote_reranker import first_attempt_seconds
        self.assertEqual(first_attempt_seconds(200), 1.0)
        self.assertAlmostEqual(first_attempt_seconds(30_000), 2.7)
        self.assertEqual(first_attempt_seconds(60_000), 3.0)
        timeouts, calls = [], []

        def respond(request):
            calls.append(request)
            if timeouts[-1] < 1.5:  # healthy upstream still working when cut
                raise httpx.ReadTimeout("cut before the healthy reply", request=request)
            n = len(json.loads(request.content)["documents"])
            return httpx.Response(200, json={"results": [{"index": i, "relevance_score": 0.5} for i in range(n)]})

        real_client = httpx.Client
        def client(**kw):
            timeouts.append(kw["timeout"])
            return real_client(transport=httpx.MockTransport(respond), **kw)
        pairs = [["问题", "段" * 600] for _ in range(100)]
        with patch("app.retrieval.remote_reranker.httpx.Client", side_effect=client):
            self.assertEqual(len(self.scorer.compute_score(pairs, timeout_seconds=15)), 100)
        self.assertEqual((len(calls), timeouts[0]), (1, 3.0))

    def test_second_stall_and_non_timeout_errors_are_not_retried_again(self) -> None:
        calls = []

        def stalled(request):
            calls.append(request)
            raise httpx.ReadTimeout("stalled upstream", request=request)

        real_client = httpx.Client
        with patch("app.retrieval.remote_reranker.httpx.Client", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(stalled), **kw)):
            with self.assertRaises(httpx.TimeoutException):
                self.scorer.compute_score([["问题", "甲"]], timeout_seconds=4)
        self.assertEqual(len(calls), 2)
        calls.clear()

        def refused(request):
            calls.append(request)
            return httpx.Response(401, json={})
        with patch("app.retrieval.remote_reranker.httpx.Client", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(refused), **kw)):
            with self.assertRaises(httpx.HTTPStatusError):
                self.scorer.compute_score([["问题", "甲"]], timeout_seconds=4)
        self.assertEqual(len(calls), 1)

    def test_incomplete_duplicate_and_invalid_scores_are_rejected(self) -> None:
        for results in (
            [{"index": 0, "relevance_score": 0.3}],
            [{"index": 0, "relevance_score": 0.3}, {"index": 0, "relevance_score": 0.4}],
            [{"index": 0, "relevance_score": 0.3}, {"index": 1, "relevance_score": "0.4"}],
            [{"index": 0, "relevance_score": 0.3}, {"index": 1, "relevance_score": float("nan")}],
            [{"index": 0, "relevance_score": 0.3}, {"index": 1, "relevance_score": 2.0}],
        ):
            with self.subTest(results=results), patch("app.retrieval.remote_reranker.httpx.Client") as client:
                client.return_value.__enter__.return_value.post.return_value = Mock(
                    json=Mock(return_value={"results": results}),
                    raise_for_status=Mock(),
                )
                with self.assertRaises(ValueError):
                    self.scorer.compute_score([["问", "甲"], ["问", "乙"]])

    def test_configuration_does_not_accept_insecure_external_endpoint(self) -> None:
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            RemoteReranker(api_base="http://aiapi.example/v1", api_key="key", model="bge-reranker-v2-m3", timeout_seconds=5)
        with self.assertRaisesRegex(ValueError, "key"):
            RemoteReranker(api_base="https://aiapi.example/v1", api_key="", model="bge-reranker-v2-m3", timeout_seconds=5)

    def test_remote_selection_preserves_candidate_identity(self) -> None:
        settings = SimpleNamespace(
            reranker_enabled=True, reranker_backend="remote",
            reranker_model_name="bge-reranker-v2-m3", reranker_api_base="https://aiapi.example/v1",
            reranker_api_key="private-test-key", reranker_request_timeout_seconds=15,
            reranker_use_fp16=False,
        )
        with patch.object(runtime, "get_settings", return_value=settings), patch.object(runtime, "_get_reranker") as get_scorer:
            get_scorer.return_value.compute_score.return_value = [0.1, 0.8]
            ranked = runtime.rerank("问", [{"id": "a", "text": "甲"}, {"id": "b", "text": "乙"}], top_k=2)
        self.assertEqual([item["id"] for item in ranked], ["b", "a"])
        self.assertEqual([item["_rerank_score"] for item in ranked], [0.8, 0.1])

    def test_remote_readiness_uses_one_synthetic_pair_without_flagembedding(self) -> None:
        settings = SimpleNamespace(
            reranker_enabled=True, reranker_backend="remote",
            reranker_model_name="bge-reranker-v2-m3", reranker_api_base="https://aiapi.example/v1",
            reranker_api_key="private-test-key", reranker_request_timeout_seconds=15,
            reranker_use_fp16=False,
        )
        with patch.object(runtime, "get_settings", return_value=settings), patch.object(runtime, "_reranker", None), patch.object(runtime, "_reranker_load_failed", False), patch.object(runtime, "_reranker_scoring_ready", False), patch("app.retrieval.remote_reranker.RemoteReranker") as remote:
            remote.return_value.compute_score.return_value = [0.7]
            status = runtime.assert_reranker_ready(load_model=True)
            self.assertEqual(status["backend"], "remote")
            self.assertTrue(status["scoring_ready"])
            self.assertTrue(runtime.is_reranker_ready_in_process())
            self.assertEqual(remote.return_value.compute_score.call_count, 1)
            self.assertEqual(runtime.warm_fast_answer_reranker_batch()["batch_probe_pair_count"], 0)

    def test_failed_remote_score_cannot_look_like_applied_rerank(self) -> None:
        with patch.object(runtime, "get_settings", return_value=SimpleNamespace(reranker_enabled=True, reranker_backend="remote")), patch.object(runtime, "_get_reranker", return_value=None):
            result, reason = runtime.rerank_before_deadline(
                "问", [{"text": "原候选"}], deadline_monotonic=time.monotonic() + 2,
                rerank_fn=runtime.rerank,
            )
        self.assertIsNone(result)
        self.assertEqual(reason, "unavailable")


if __name__ == "__main__":
    unittest.main()
