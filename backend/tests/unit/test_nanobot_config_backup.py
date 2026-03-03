"""Tests for config backup-before-write strategy in nanobot_config_service."""
from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


class TestBackupBeforeWrite(unittest.TestCase):
    """Verify _backup_before_write creates backups and prunes old ones."""

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.patcher = patch("app.services.nanobot_config_service.get_settings")
        mock_settings = self.patcher.start()
        mock_settings.return_value.nanobot_config_dir = self.tmpdir

    def tearDown(self):
        self.patcher.stop()
        import shutil
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def test_backup_created_on_env_update(self):
        from app.services.nanobot_config_service import update_env_var

        env_path = Path(self.tmpdir) / ".env"
        env_path.write_text("KEY=old\n", encoding="utf-8")

        update_env_var("KEY", "new")

        backups = sorted(Path(self.tmpdir).glob(".env.bak.*"))
        self.assertEqual(len(backups), 1)
        # Backup should contain old content
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "KEY=old\n")
        # Original file should have new content
        self.assertIn("KEY=new", env_path.read_text(encoding="utf-8"))

    def test_backup_created_on_agent_md_update(self):
        from app.services.nanobot_config_service import update_agent_md

        agents_dir = Path(self.tmpdir) / "agents"
        agents_dir.mkdir()
        agent_path = agents_dir / "main.md"
        agent_path.write_text("# Old", encoding="utf-8")

        update_agent_md("# New")

        backups = sorted(agents_dir.glob("main.md.bak.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "# Old")
        self.assertEqual(agent_path.read_text(encoding="utf-8"), "# New")

    def test_no_backup_when_file_missing(self):
        """First write to non-existent file should not create a backup."""
        from app.services.nanobot_config_service import update_env_var

        update_env_var("NEW_KEY", "value")

        backups = list(Path(self.tmpdir).glob(".env.bak.*"))
        self.assertEqual(len(backups), 0)

    def test_prune_keeps_latest_3(self):
        from app.services.nanobot_config_service import _backup_before_write

        env_path = Path(self.tmpdir) / ".env"
        env_path.write_text("data\n", encoding="utf-8")

        # Create 5 backups manually to simulate history
        for i in range(5):
            _backup_before_write(env_path)

        backups = sorted(Path(self.tmpdir).glob(".env.bak.*"))
        self.assertEqual(len(backups), 3, f"expected 3 backups, got {len(backups)}: {backups}")

    def test_nanosecond_timestamps_unique(self):
        """Rapid successive backups should produce distinct filenames."""
        from app.services.nanobot_config_service import _backup_before_write

        env_path = Path(self.tmpdir) / ".env"
        env_path.write_text("data\n", encoding="utf-8")

        # Create 3 backups in tight loop (tests ns-level uniqueness)
        for _ in range(3):
            _backup_before_write(env_path)

        backups = sorted(Path(self.tmpdir).glob(".env.bak.*"))
        # All 3 should exist (no overwrites)
        self.assertEqual(len(backups), 3)
        # All names should be distinct
        names = [b.name for b in backups]
        self.assertEqual(len(set(names)), 3)


if __name__ == "__main__":
    unittest.main()
