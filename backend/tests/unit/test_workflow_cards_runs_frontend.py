"""PR5 offline card result projection and DOM checks; no browser/model."""
from tests.support import test_env  # noqa: F401
from pathlib import Path
import os
import re
import subprocess
import unittest


class CardsRunsFrontendTests(unittest.TestCase):
    def test_projection_and_results_dom_zero_skips(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        for name in ('workflow-card-run-projection.test.ts', 'WorkflowCardRunResults.dom.test.tsx'):
            with self.subTest(name=name):
                result = subprocess.run([str(deps / '.bin/tsx'), 'src/components/skill-studio/authoring/workflow-cards/' + name],
                    cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                counts = {key: int(value) for key, value in re.findall(r'ℹ (tests|pass|fail|skipped) (\d+)', result.stdout)}
                self.assertGreater(counts.get('tests', 0), 0, result.stdout)
                self.assertEqual(counts.get('pass'), counts['tests'], result.stdout)
                self.assertEqual(counts.get('fail'), 0, result.stdout)
                self.assertEqual(counts.get('skipped'), 0, result.stdout)
