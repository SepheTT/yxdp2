"""Tests for nanobot_config_service."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class TestGetConfigSnapshot(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.patcher = patch("app.services.nanobot_config_service.get_settings")
        self.mock_settings = self.patcher.start()
        self.mock_settings.return_value.nanobot_config_dir = self.tmpdir

    def tearDown(self):
        self.patcher.stop()
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_reads_normal_directory(self):
        from app.services.nanobot_config_service import get_config_snapshot
        # Create test files
        agents_dir = Path(self.tmpdir) / "agents"
        agents_dir.mkdir()
        (agents_dir / "main.md").write_text("# Agent Config", encoding="utf-8")
        (Path(self.tmpdir) / "mcp-servers.yaml").write_text("yxdp2:\n  url: http://proxy:9000/\n", encoding="utf-8")
        (Path(self.tmpdir) / ".env").write_text("LOG_LEVEL=DEBUG\nMCP_HMAC_SECRET=abc123\n", encoding="utf-8")

        result = get_config_snapshot()
        self.assertEqual(result["agent_md"], "# Agent Config")
        self.assertIn("yxdp2", result["mcp_servers_yaml"])
        self.assertEqual(result["env_vars"]["LOG_LEVEL"], "DEBUG")
        self.assertEqual(result["env_vars"]["MCP_HMAC_SECRET"], "***")

    def test_directory_not_found_raises(self):
        from app.services.nanobot_config_service import get_config_snapshot
        self.mock_settings.return_value.nanobot_config_dir = "/nonexistent/path"
        with self.assertRaises(ValueError) as ctx:
            get_config_snapshot()
        self.assertEqual(str(ctx.exception), "CONFIG_DIR_NOT_FOUND")

    def test_directory_not_set_raises(self):
        from app.services.nanobot_config_service import get_config_snapshot
        self.mock_settings.return_value.nanobot_config_dir = ""
        with self.assertRaises(ValueError) as ctx:
            get_config_snapshot()
        self.assertEqual(str(ctx.exception), "CONFIG_DIR_NOT_SET")


class TestUpdateEnvVar(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.patcher = patch("app.services.nanobot_config_service.get_settings")
        mock_settings = self.patcher.start()
        mock_settings.return_value.nanobot_config_dir = self.tmpdir

    def tearDown(self):
        self.patcher.stop()
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_update_existing_key(self):
        from app.services.nanobot_config_service import update_env_var
        env_path = Path(self.tmpdir) / ".env"
        env_path.write_text("LOG_LEVEL=INFO\nPORT=8000\n", encoding="utf-8")

        update_env_var("LOG_LEVEL", "DEBUG")
        content = env_path.read_text(encoding="utf-8")
        self.assertIn("LOG_LEVEL=DEBUG", content)
        self.assertIn("PORT=8000", content)
        self.assertNotIn("LOG_LEVEL=INFO", content)

    def test_append_new_key(self):
        from app.services.nanobot_config_service import update_env_var
        env_path = Path(self.tmpdir) / ".env"
        env_path.write_text("PORT=8000\n", encoding="utf-8")

        update_env_var("NEW_VAR", "hello")
        content = env_path.read_text(encoding="utf-8")
        self.assertIn("NEW_VAR=hello", content)
        self.assertIn("PORT=8000", content)

    def test_invalid_key_rejected(self):
        from app.services.nanobot_config_service import update_env_var
        for bad_key in ["", "has space", "has=eq", "123start", "中文key"]:
            with self.assertRaises(ValueError) as ctx:
                update_env_var(bad_key, "val")
            self.assertEqual(str(ctx.exception), "INVALID_ENV_KEY", f"failed for key: {bad_key!r}")

    def test_value_with_newline_rejected(self):
        from app.services.nanobot_config_service import update_env_var
        with self.assertRaises(ValueError) as ctx:
            update_env_var("VALID_KEY", "line1\nline2")
        self.assertEqual(str(ctx.exception), "INVALID_ENV_VALUE")


class TestParseEnvFile(unittest.TestCase):
    """Pattern-based env masking tests."""

    def test_secret_masked(self):
        from app.services.nanobot_config_service import _parse_env_file
        tmpfile = Path(tempfile.mktemp())
        try:
            tmpfile.write_text("MCP_HMAC_SECRET=supersecret\n", encoding="utf-8")
            result = _parse_env_file(tmpfile)
            self.assertEqual(result["MCP_HMAC_SECRET"], "***")
        finally:
            tmpfile.unlink(missing_ok=True)

    def test_token_masked_case_insensitive(self):
        from app.services.nanobot_config_service import _parse_env_file
        tmpfile = Path(tempfile.mktemp())
        try:
            tmpfile.write_text("FEISHU_VERIFICATION_TOKEN=abc\n", encoding="utf-8")
            result = _parse_env_file(tmpfile)
            self.assertEqual(result["FEISHU_VERIFICATION_TOKEN"], "***")
        finally:
            tmpfile.unlink(missing_ok=True)

    def test_non_sensitive_plaintext(self):
        from app.services.nanobot_config_service import _parse_env_file
        tmpfile = Path(tempfile.mktemp())
        try:
            tmpfile.write_text("NANOBOT_LOG_LEVEL=DEBUG\n", encoding="utf-8")
            result = _parse_env_file(tmpfile)
            self.assertEqual(result["NANOBOT_LOG_LEVEL"], "DEBUG")
        finally:
            tmpfile.unlink(missing_ok=True)

    def test_safe_key_whitelist(self):
        from app.services.nanobot_config_service import _parse_env_file
        tmpfile = Path(tempfile.mktemp())
        try:
            tmpfile.write_text("FEATURE_KEY=abc\n", encoding="utf-8")
            result = _parse_env_file(tmpfile)
            # FEATURE_KEY matches KEY pattern but is in _SAFE_KEYS whitelist
            self.assertEqual(result["FEATURE_KEY"], "abc")
        finally:
            tmpfile.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
