from __future__ import annotations

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.services.default_agent_query_embedding_service import embed_default_agent_query


class DefaultAgentQueryEmbeddingTests(TestCase):
    @patch("app.services.default_agent_query_embedding_service.time.monotonic")
    @patch("app.services.default_agent_query_embedding_service.get_settings")
    def test_success_uses_one_attempt(self, mock_settings, mock_monotonic) -> None:
        mock_settings.return_value = SimpleNamespace(
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            embedding_model_name="bge-m3",
            embedding_dim=3,
        )
        mock_monotonic.side_effect = [0.0, 0.0, 0.0, 0.2, 0.2]
        calls: list[float] = []

        def embed(_texts, *, model, timeout):
            calls.append(timeout)
            return [[0.1, 0.2, 0.3]], "remote_ok"

        result = embed_default_agent_query("query", deadline_monotonic=8.0, embed_fn=embed)
        self.assertEqual(result.status, "remote_ok")
        self.assertEqual(result.trace["attempt_count"], 1)
        self.assertEqual(calls, [2.5])

    @patch("app.services.default_agent_query_embedding_service.time.monotonic")
    @patch("app.services.default_agent_query_embedding_service.get_settings")
    def test_timeout_retries_once_with_remaining_budget(self, mock_settings, mock_monotonic) -> None:
        mock_settings.return_value = SimpleNamespace(
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            embedding_model_name="bge-m3",
            embedding_dim=2,
        )
        mock_monotonic.side_effect = [0.0, 0.0, 0.0, 2.5, 2.5, 2.5, 3.0, 3.0]
        statuses = iter([([[0.0, 0.0]], "timeout"), ([[0.1, 0.2]], "remote_ok")])

        result = embed_default_agent_query(
            "query",
            deadline_monotonic=8.0,
            embed_fn=lambda *_args, **_kwargs: next(statuses),
        )
        self.assertEqual(result.status, "remote_ok")
        self.assertEqual(result.trace["attempt_count"], 2)

    @patch("app.services.default_agent_query_embedding_service.time.monotonic")
    @patch("app.services.default_agent_query_embedding_service.get_settings")
    def test_transient_provider_502_retries_once(self, mock_settings, mock_monotonic) -> None:
        mock_settings.return_value = SimpleNamespace(
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            embedding_model_name="bge-m3",
            embedding_dim=2,
        )
        mock_monotonic.side_effect = [0.0, 0.0, 0.0, 0.3, 0.3, 0.3, 0.5, 0.5]
        results = iter(
            [
                ([], "error", {"failure_kind": "http_status", "http_status": 502}),
                ([[0.1, 0.2]], "remote_ok", {"failure_kind": None}),
            ]
        )

        result = embed_default_agent_query(
            "query",
            deadline_monotonic=8.0,
            embed_fn=lambda *_args, **_kwargs: next(results),
        )

        self.assertEqual(result.status, "remote_ok")
        self.assertEqual(result.trace["attempt_count"], 2)
        self.assertEqual(result.trace["attempts"][0]["http_status"], 502)

    @patch("app.services.default_agent_query_embedding_service.time.monotonic")
    @patch("app.services.default_agent_query_embedding_service.get_settings")
    def test_non_retryable_provider_429_does_not_retry(self, mock_settings, mock_monotonic) -> None:
        mock_settings.return_value = SimpleNamespace(
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            embedding_model_name="bge-m3",
            embedding_dim=2,
        )
        mock_monotonic.side_effect = [0.0, 0.0, 0.0, 0.1, 0.1]

        result = embed_default_agent_query(
            "query",
            deadline_monotonic=8.0,
            embed_fn=lambda *_args, **_kwargs: (
                [],
                "error",
                {"failure_kind": "http_status", "http_status": 429},
            ),
        )

        self.assertEqual(result.status, "error")
        self.assertEqual(result.trace["attempt_count"], 1)

    @patch("app.services.default_agent_query_embedding_service.time.monotonic")
    @patch("app.services.default_agent_query_embedding_service.get_settings")
    def test_non_timeout_and_low_budget_do_not_retry(self, mock_settings, mock_monotonic) -> None:
        mock_settings.return_value = SimpleNamespace(
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            embedding_model_name="bge-m3",
            embedding_dim=2,
        )
        mock_monotonic.side_effect = [0.0, 0.0, 0.0, 0.1, 0.1]
        result = embed_default_agent_query(
            "query",
            deadline_monotonic=8.0,
            embed_fn=lambda *_args, **_kwargs: ([[0.0, 0.0]], "error"),
        )
        self.assertEqual(result.status, "error")
        self.assertEqual(result.trace["attempt_count"], 1)
        self.assertEqual(result.trace["attempts"][0]["failure_kind"], "error")

        mock_monotonic.side_effect = [0.0, 0.0, 0.0]
        exhausted = embed_default_agent_query(
            "query",
            deadline_monotonic=1.0,
            embed_fn=lambda *_args, **_kwargs: ([[0.0, 0.0]], "timeout"),
        )
        self.assertEqual(exhausted.status, "budget_exhausted")
        self.assertEqual(exhausted.trace["attempt_count"], 0)

    @patch("app.services.default_agent_query_embedding_service.time.monotonic")
    @patch("app.services.default_agent_query_embedding_service.get_settings")
    def test_provider_exception_degrades_without_escaping_or_retrying(
        self, mock_settings, mock_monotonic
    ) -> None:
        mock_settings.return_value = SimpleNamespace(
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            embedding_model_name="bge-m3",
            embedding_dim=2,
        )
        mock_monotonic.side_effect = [10.0, 10.0, 10.0, 10.1, 10.2]
        calls = 0

        def failing_embed(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            raise RuntimeError("provider unavailable")

        result = embed_default_agent_query(
            "query",
            deadline_monotonic=18.0,
            embed_fn=failing_embed,
        )
        self.assertEqual(result.status, "error")
        self.assertIsNone(result.vector)
        self.assertEqual(result.trace["attempt_count"], 1)
        self.assertEqual(result.trace["attempts"][0]["failure_kind"], "adapter_error")
        self.assertEqual(calls, 1)

    @patch("app.services.default_agent_query_embedding_service.time.monotonic")
    @patch("app.services.default_agent_query_embedding_service.get_settings")
    def test_structured_diagnostic_is_preserved_without_raw_provider_text(
        self, mock_settings, mock_monotonic
    ) -> None:
        mock_settings.return_value = SimpleNamespace(
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            embedding_model_name="bge-m3",
            embedding_dim=2,
        )
        mock_monotonic.side_effect = [0.0, 0.0, 0.0, 0.1, 0.1]
        result = embed_default_agent_query(
            "private query",
            deadline_monotonic=8.0,
            embed_fn=lambda *_args, **_kwargs: (
                [[0.0, 0.0]], "error",
                {"failure_kind": "http_status", "http_status": 429, "raw": "secret"},
            ),
        )

        self.assertEqual(result.trace["attempts"][0]["failure_kind"], "http_status")
        self.assertEqual(result.trace["attempts"][0]["http_status"], 429)
        self.assertNotIn("raw", result.trace["attempts"][0])

    @patch("app.services.default_agent_query_embedding_service.time.monotonic")
    @patch("app.services.default_agent_query_embedding_service.get_settings")
    def test_malformed_http_status_does_not_escape_or_enter_trace(
        self, mock_settings, mock_monotonic
    ) -> None:
        mock_settings.return_value = SimpleNamespace(
            default_agent_kb_query_embedding_timeout_seconds=2.5,
            embedding_model_name="bge-m3",
            embedding_dim=2,
        )
        mock_monotonic.side_effect = [0.0, 0.0, 0.0, 0.1, 0.1]

        result = embed_default_agent_query(
            "query",
            deadline_monotonic=8.0,
            embed_fn=lambda *_args, **_kwargs: (
                [],
                "error",
                {"failure_kind": "http_status", "http_status": "502 Bad Gateway"},
            ),
        )

        self.assertEqual(result.status, "error")
        self.assertEqual(result.trace["attempt_count"], 1)
        self.assertNotIn("http_status", result.trace["attempts"][0])
