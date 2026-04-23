from __future__ import annotations

import sys
import unittest
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestDirtyPreflight(unittest.TestCase):
    def test_clean_worktree_returns_clean(self):
        from app.qc_runtime.dirty_preflight import inspect_worktree

        with patch("app.qc_runtime.dirty_preflight.subprocess.run") as mock_run:
            mock_run.return_value = CompletedProcess(args=["git"], returncode=0, stdout="", stderr="")
            result = inspect_worktree(repo_root=Path.cwd(), allow_dirty=False)

        self.assertEqual(result.status, "clean")
        self.assertFalse(result.dirty)

    def test_dirty_worktree_blocks_by_default(self):
        from app.qc_runtime.dirty_preflight import inspect_worktree

        with patch("app.qc_runtime.dirty_preflight.subprocess.run") as mock_run:
            mock_run.return_value = CompletedProcess(args=["git"], returncode=0, stdout=" M backend/app/core/config.py\n", stderr="")
            result = inspect_worktree(repo_root=Path.cwd(), allow_dirty=False)

        self.assertEqual(result.status, "block")
        self.assertTrue(result.dirty)

    def test_dirty_worktree_warns_when_allow_dirty(self):
        from app.qc_runtime.dirty_preflight import inspect_worktree

        with patch("app.qc_runtime.dirty_preflight.subprocess.run") as mock_run:
            mock_run.return_value = CompletedProcess(args=["git"], returncode=0, stdout=" M backend/app/core/config.py\n", stderr="")
            result = inspect_worktree(repo_root=Path.cwd(), allow_dirty=True)

        self.assertEqual(result.status, "warn")
        self.assertTrue(result.dirty)


if __name__ == "__main__":
    unittest.main()
