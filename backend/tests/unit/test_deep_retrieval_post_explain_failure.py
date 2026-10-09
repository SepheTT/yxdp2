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
        # Check the four regressions by name; runner totals change as other suites add tests.
        for name in ('oversized local tool carrier reaches Host projection before transport validation',
                     'transport text limit remains enforced after Host projection=false',
                     'transport text limit remains enforced after Host projection=true',
                     'oversized frozen carrier dispatches the unchanged isolated review and preserves rejection'):
            self.assertIn('✔ ' + name, result.stdout, result.stdout)
        self.assertNotIn('✖', result.stdout, result.stdout)
        self.assertRegex(result.stdout, r'(?m)^(#|ℹ) fail 0$', result.stdout)
