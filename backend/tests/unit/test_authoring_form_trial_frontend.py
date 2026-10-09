"""PR4 headless saved-version transport runs offline in the required manifest."""
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import subprocess
import unittest


class AuthoringTrialFrontendTests(unittest.TestCase):
    def test_saved_version_transport_dom(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result = subprocess.run([str(deps / '.bin/tsx'), 'src/components/skill-studio/authoring-v3/TrialTransport.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('tests 5', result.stdout)
        self.assertIn('pass 5', result.stdout)
