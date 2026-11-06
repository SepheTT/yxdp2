"""Offline checks for truthful terminal task presentation in the actual UI."""
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import subprocess
import unittest


class AgentActivityTerminalFrontendTests(unittest.TestCase):
    def test_mapper(self):
        self.run_frontend("agentActivity.test.ts", r"\b[1-9]\d* passed, 0 failed\b")

    def test_actual_task_rows(self):
        self.run_frontend("AgentActivityCard.dom.test.tsx", "6 passed, 0 failed")

    def run_frontend(self, name, summary):
        frontend = Path(__file__).resolve().parents[3] / "frontend"
        deps = Path(os.environ.get("FRONTEND_TEST_NODE_MODULES") or frontend / "node_modules")
        result = subprocess.run(
            [str(deps / ".bin/tsx"), "src/components/chat/" + name],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)),
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, summary)
