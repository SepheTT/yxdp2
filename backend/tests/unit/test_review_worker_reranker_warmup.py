from __future__ import annotations

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.worker import _warm_review_worker_reranker


class ReviewWorkerRerankerWarmupTests(unittest.IsolatedAsyncioTestCase):
    async def test_enabled_worker_awaits_load_and_scoring_probe(self) -> None:
        ctx: dict = {}
        with (
            patch(
                "app.retrieval.reranker.get_reranker_status",
                return_value={"enabled": True, "loaded": False, "scoring_ready": False},
            ),
            patch(
                "app.retrieval.reranker.assert_reranker_ready",
                return_value={"enabled": True, "loaded": True, "scoring_ready": True},
            ) as ready,
        ):
            await _warm_review_worker_reranker(ctx, SimpleNamespace(reranker_enabled=True))

        ready.assert_called_once_with(load_model=True)
        self.assertEqual(
            {key: ctx["reranker_readiness"][key] for key in ("enabled", "loaded", "scoring_ready")},
            {"enabled": True, "loaded": True, "scoring_ready": True},
        )

    async def test_disabled_worker_does_not_load_model(self) -> None:
        ctx: dict = {}
        with (
            patch(
                "app.retrieval.reranker.get_reranker_status",
                return_value={"enabled": False, "loaded": False, "scoring_ready": False},
            ),
            patch("app.retrieval.reranker.assert_reranker_ready") as ready,
        ):
            await _warm_review_worker_reranker(ctx, SimpleNamespace(reranker_enabled=False))

        ready.assert_not_called()
        self.assertFalse(ctx["reranker_readiness"]["enabled"])

    async def test_load_failure_keeps_worker_available_but_not_ready(self) -> None:
        ctx: dict = {}
        with (
            patch(
                "app.retrieval.reranker.get_reranker_status",
                return_value={"enabled": True, "loaded": False, "scoring_ready": False},
            ),
            patch("app.retrieval.reranker.assert_reranker_ready", side_effect=RuntimeError("broken")),
        ):
            await _warm_review_worker_reranker(ctx, SimpleNamespace(reranker_enabled=True))

        self.assertEqual(ctx["reranker_readiness"]["error"], "RuntimeError")
        self.assertFalse(ctx["reranker_readiness"]["scoring_ready"])


if __name__ == "__main__":
    unittest.main()
