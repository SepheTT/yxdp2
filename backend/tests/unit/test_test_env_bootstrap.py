"""Fail-closed defaults for both supported unittest import forms."""

import os
import builtins
import asyncio
import subprocess
import sys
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
        self.assertEqual(initial["external_config_keys_present"], [])
        self.assertEqual(initial["frontend_api_base"], "http://127.0.0.1:1/api/v1")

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

    def test_rejected_database_is_named_in_the_error(self):
        with self.assertRaisesRegex(ValueError, "'pharmacy_review'"):
            test_env.validate_test_pg_dsn("host=127.0.0.1 dbname=pharmacy_review")

    def test_test_runs_that_skip_isolation_cannot_load_settings(self):
        # A test file run directly or discovered as a top-level module never imports
        # tests.support.test_env, so its settings would be the development ones.
        backend = Path(__file__).resolve().parents[2]
        probe = "from app.core.config import get_settings\nget_settings()\nprint('settings-loaded')\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "test_probe_direct.py").write_text(probe)
            (root / "probe_case.py").write_text(
                "import unittest\n"
                "class Probe(unittest.TestCase):\n"
                "    def test_settings(self):\n"
                "        from app.core.config import get_settings\n"
                "        get_settings()\n"
            )
            (root / "probe_script.py").write_text(probe)
            env = {
                "PATH": os.environ.get("PATH", ""),
                "PYTHONPATH": str(backend),  # without tests/support: no sitecustomize bootstrap
                "PYTHONDONTWRITEBYTECODE": "1",
                # Scripts set this only to skip .env; it is not test isolation.
                "YXDP2_TEST_MODE": "1",
                "LLM_MOCK_MODE": "true",
                "JWT_SECRET": "probe",
                "STORAGE_ROOT": str(root / "storage"),
                "PG_DSN": "postgresql://127.0.0.1:1/pharmacy_review",  # never connected
            }

            def run(*args):
                return subprocess.run(
                    [sys.executable, *args], cwd=root, env=env, capture_output=True, text=True, timeout=120
                )

            for result in (run("test_probe_direct.py"), run("-m", "unittest", "probe_case")):
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("tests.support.test_env isolation", result.stderr)
                self.assertNotIn("settings-loaded", result.stdout)
            script = run("probe_script.py")
            self.assertEqual(script.returncode, 0, script.stderr)
            self.assertIn("settings-loaded", script.stdout)


if __name__ == "__main__":
    unittest.main()
