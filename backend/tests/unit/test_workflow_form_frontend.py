"""Run the durable-return adapter DOM/API checks in offline acceptance."""
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import subprocess
import unittest

class WorkflowFormFrontend(unittest.TestCase):
    def test_durable_return_adapter_dom_and_api(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        run = subprocess.run([str(deps / '.bin/tsx'), 'src/components/skill-studio/authoring/workflow-cards/workflow-return-adapter.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
