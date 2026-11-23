"""A-group entry repairs exercised in the actual DOM with synthetic API failures."""
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import subprocess
import unittest


class EntryAuditChatFrontendTests(unittest.TestCase):
    def run_frontend(self, name, count):
        frontend = Path(__file__).resolve().parents[3] / "frontend"
        deps = Path(os.environ.get("FRONTEND_TEST_NODE_MODULES") or frontend / "node_modules")
        result = subprocess.run(
            [str(deps / ".bin/tsx"), "src/components/chat/" + name],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)),
            capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"{count} passed, 0 failed", result.stdout)

    def test_capability_menus_model_and_reply_copy(self):
        self.run_frontend("EntryCapabilityMenus.dom.test.tsx", 10)

    def test_artifact_versions_and_copy(self):
        self.run_frontend("ArtifactPanel.entry-audit.dom.test.tsx", 5)

    def test_market_installs_and_history_artifacts(self):
        self.run_frontend("EntryMarketRunHistory.dom.test.tsx", 5)
