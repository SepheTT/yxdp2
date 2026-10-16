"""Entry audit regressions for the product matrix and reachable professional shell."""
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import subprocess
import unittest


class EntryAuditStudioFrontendTests(unittest.TestCase):
    def run_dom(self, path, success):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_NODE_MODULES', frontend / 'node_modules'))
        result = subprocess.run(['node', '--import', 'tsx', path], cwd=frontend,
                                text=True, capture_output=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(success, result.stdout)

    def test_runtime_input_can_bind_reference_documents(self):
        self.run_dom('src/components/skill-studio/authoring/authoring-gaps-batch1.dom.test.tsx',
                     'Authoring gaps DOM:')
