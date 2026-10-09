"""PR3 DOM acceptance stays offline and is required by the platform manifest."""
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import re
import subprocess
import unittest


class AuthoringFormFrontendTests(unittest.TestCase):
    def test_authoring_form_dom(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result = subprocess.run(
            [str(deps / '.bin/tsx'), 'src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        summary = dict(re.findall(r'^(?:#|ℹ) (tests|pass|fail|cancelled|skipped|todo) (\d+)\s*$', result.stdout, re.MULTILINE))
        self.assertGreater(int(summary.get('tests', '0')), 0, result.stdout)
        self.assertEqual(summary.get('pass'), summary['tests'], result.stdout)
        for status in ('fail', 'cancelled', 'skipped', 'todo'):
            self.assertEqual(summary.get(status), '0', result.stdout)
