"""Fail-closed defaults for both supported unittest import forms."""

import os
import builtins
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.support import test_env


class TestEnvironmentBootstrapTests(unittest.TestCase):
    def test_missing_database_startup_operational_error_creates_verified_absent_test_db(self):
        import psycopg
        admin = MagicMock()
        admin.__enter__.return_value = admin
        admin.execute.return_value.fetchone.return_value = None
        with patch.object(psycopg, 'connect', side_effect=[psycopg.OperationalError('startup FATAL'), admin]) as connect:
            test_env._ensure_test_database('postgresql://postgres@127.0.0.1/isolated_new_test')
        self.assertEqual(connect.call_count, 2)
        self.assertEqual(admin.execute.call_count, 2)

    def test_existing_database_operational_error_is_rethrown_without_creating(self):
        import psycopg
        admin = MagicMock()
        admin.__enter__.return_value = admin
        admin.execute.return_value.fetchone.return_value = (1,)
        failure = psycopg.OperationalError('connection failure')
        with patch.object(psycopg, 'connect', side_effect=[failure, admin]):
            with self.assertRaises(psycopg.OperationalError) as caught:
                test_env._ensure_test_database('postgresql://postgres@127.0.0.1/isolated_existing_test')
        self.assertIs(caught.exception, failure)
        self.assertEqual(admin.execute.call_count, 1)

    def test_defaults_are_isolated_before_app_import(self):
        # Other suites temporarily mutate process environment; assert the
        # defaults captured at import, before any application module runs.
        self.assertTrue(getattr(builtins, "_yxdp2_test_bootstrap_done", False))
        initial = builtins._yxdp2_test_bootstrap_env
        self.assertEqual(initial["YXDP2_TEST_MODE"], "1")
        self.assertEqual(initial["LLM_MOCK_MODE"], "true")
        self.assertTrue(test_env.validate_test_pg_dsn(initial["PG_DSN"]))
        self.assertTrue(test_env.validate_test_redis_url(initial["REDIS_URL"]))
        self.assertTrue(Path(initial["STORAGE_ROOT"]).is_relative_to(Path(tempfile.gettempdir())))

    def test_production_database_and_redis_db0_are_rejected(self):
        with self.assertRaises(ValueError):
            test_env.validate_test_pg_dsn(
                "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review"
            )
        with self.assertRaises(ValueError):
            test_env.validate_test_pg_dsn("postgresql://postgres@db.example/pharmacy_review_test")
        with self.assertRaises(ValueError):
            test_env.validate_test_redis_url("redis://127.0.0.1:6379/0")

        import psycopg

        with self.assertRaises(ValueError):
            psycopg.connect("postgresql://postgres@127.0.0.1:5432/pharmacy_review")
        with self.assertRaises(ValueError):
            asyncio.run(psycopg.AsyncConnection.connect(
                "postgresql://postgres@127.0.0.1:5432/pharmacy_review"
            ))

    def test_nonlocal_target_rejected_without_connecting(self):
        with self.assertRaises(OSError):
            test_env.assert_loopback_target(("203.0.113.10", 443))
        with self.assertRaises(OSError):
            test_env.assert_loopback_target(("example.invalid", 443))

    def test_env_file_is_ignored_in_test_mode(self):
        from app.core import config

        original = config._load_env_file
        try:
            def forbidden(_path):
                raise AssertionError("test must never read .env")

            config._load_env_file = forbidden
            config.get_settings.cache_clear()
            config.get_settings()
        finally:
            config._load_env_file = original
            config.get_settings.cache_clear()


if __name__ == "__main__":
    unittest.main()
