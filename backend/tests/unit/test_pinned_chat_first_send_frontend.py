"""Offline first-send DOM acceptance; Node and frontend dependencies are required."""
from tests.support import test_env  # noqa: F401

import os
from pathlib import Path
import shutil
import subprocess
import unittest


class PinnedChatFirstSendFrontendTests(unittest.TestCase):
    def test_entry_handoff_and_unsent_draft_dom(self):
        root = Path(__file__).resolve().parents[3]
        node = shutil.which("node")
        self.assertTrue(node, "Node is required; this acceptance cannot skip")
        result = subprocess.run(
            [node, "node_modules/tsx/dist/cli.mjs",
             "src/components/chat/ChatView.first-send.dom.test.tsx"],
            cwd=root / "frontend", env=dict(os.environ),
            capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
