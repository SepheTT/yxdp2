"""PR4 headless saved-version transport runs offline in the required manifest."""
from tests.support.node_test_result import assert_node_tests_passed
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
        self.assertIn('tests 6', result.stdout)
        self.assertIn('pass 6', result.stdout)

    def test_trial_panel_reload_restores_confirmed_mapping_dom(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result = subprocess.run([str(deps / '.bin/tsx'), 'src/components/skill-studio/authoring-v3/TrialPanel.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=120)
        assert_node_tests_passed(self, result, expected_names=(
            'reload continues from the latest list mapping: unchanged it can fill, edited it turns old',
            'real column UI shows the restored grouping, continuation and module columns without invalidating them'))
