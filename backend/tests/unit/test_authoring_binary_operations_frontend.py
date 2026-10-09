"""BIN-PR3 offline DOM tests for the direct-user file operation surface."""
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import subprocess
import unittest


class BinaryOperationsFrontendTests(unittest.TestCase):
    def test_bundle_asset_dom(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result = subprocess.run([str(deps / '.bin/tsx'), 'src/components/skill-studio/authoring/AuthoringBundleAssets.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('tests 5', result.stdout)
        self.assertIn('pass 5', result.stdout)
