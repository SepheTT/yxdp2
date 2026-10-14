"""Record-center entry DOM acceptance uses synthetic data and no model calls."""
from tests.support import test_env  # noqa: F401

import os
from pathlib import Path
import subprocess
import unittest


class RecordCenterAskFrontendTests(unittest.TestCase):
    def test_record_center_ask_dom(self):
        frontend = Path(__file__).resolve().parents[3] / "frontend"
        result = subprocess.run(
            ["node", "--import", "tsx", "--test", "--test-reporter=tap", "src/components/patient-records/RecordAskEntry.dom.test.tsx"],
            cwd=frontend, env=dict(os.environ), capture_output=True, text=True, timeout=90,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("# tests 25", result.stdout)
        self.assertIn("# fail 0", result.stdout)
        self.assertIn("# skipped 0", result.stdout)
