"""Exercise the compiled Node transport boundary through offline acceptance."""
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import shutil
import subprocess
import unittest


class PostExplainDispatchTests(unittest.TestCase):
    def test_post_explain_transport_regressions(self):
        root = Path(__file__).resolve().parents[3]
        node = os.environ.get('AGENT_RUNTIME_TEST_NODE_BIN') or shutil.which('node')
        self.assertTrue(node, 'Node is required for post-explain transport acceptance')
        result = subprocess.run(
            [node, '--test', '--test-name-pattern=oversized local|transport text|oversized frozen',
             'dist/test/gateway-provider.test.js'],
            cwd=root / 'agent-runtime', env=os.environ.copy(), capture_output=True,
            text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('# tests 4', result.stdout)
        self.assertIn('# pass 4', result.stdout)
        self.assertIn('# skipped 0', result.stdout)
