"""Tests for ARQ worker health configuration."""
from __future__ import annotations

import importlib
import unittest
from unittest.mock import patch

from arq.constants import default_queue_name


class TestWorkerHealthSettings(unittest.TestCase):
    def test_health_check_interval_is_short_enough_for_ingest_liveness(self) -> None:
        from app.worker import WorkerSettings

        self.assertLessEqual(WorkerSettings.health_check_interval, 10)

    def test_worker_uses_shared_arq_redis_settings_parser(self) -> None:
        import app.worker as worker_module

        sentinel = object()
        with patch("app.services.sandbox_arq_utils.get_arq_redis_settings", return_value=sentinel):
            worker_module = importlib.reload(worker_module)
            self.assertIs(worker_module.WorkerSettings.redis_settings, sentinel)

        importlib.reload(worker_module)


class TestKbQueueRouting(unittest.TestCase):
    @patch("app.services.kb_service._has_live_arq_worker")
    def test_prefers_dedicated_queue_when_kb_worker_is_healthy(self, mock_has_live_worker) -> None:
        from app.services.kb_service import KB_INGEST_QUEUE_NAME, _resolve_enqueue_queue_name

        mock_has_live_worker.side_effect = lambda queue_name: queue_name == KB_INGEST_QUEUE_NAME

        self.assertEqual(_resolve_enqueue_queue_name(KB_INGEST_QUEUE_NAME), KB_INGEST_QUEUE_NAME)

    @patch("app.services.kb_service._has_live_arq_worker")
    def test_falls_back_to_default_queue_without_kb_worker(self, mock_has_live_worker) -> None:
        from app.services.kb_service import KB_INGEST_QUEUE_NAME, _resolve_enqueue_queue_name

        mock_has_live_worker.side_effect = lambda queue_name: queue_name == default_queue_name

        self.assertEqual(_resolve_enqueue_queue_name(KB_INGEST_QUEUE_NAME), default_queue_name)

    @patch("app.services.kb_service._has_live_arq_worker", return_value=False)
    def test_defaults_to_legacy_queue_when_no_worker_health_key_exists(self, _mock_has_live_worker) -> None:
        from app.services.kb_service import KB_INGEST_QUEUE_NAME, _resolve_enqueue_queue_name

        self.assertEqual(_resolve_enqueue_queue_name(KB_INGEST_QUEUE_NAME), default_queue_name)


if __name__ == "__main__":
    unittest.main()
