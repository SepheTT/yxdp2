"""Tests for ARQ worker health configuration."""
from __future__ import annotations

import unittest


class TestWorkerHealthSettings(unittest.TestCase):
    def test_health_check_interval_is_short_enough_for_ingest_liveness(self) -> None:
        from app.worker import WorkerSettings

        self.assertLessEqual(WorkerSettings.health_check_interval, 10)


if __name__ == "__main__":
    unittest.main()
