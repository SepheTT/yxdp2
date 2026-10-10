"""Workflow input guidance and publish feedback in offline DOM, zero skips."""
from tests.support import test_env  # noqa: F401
from pathlib import Path
import os
import re
import subprocess
import unittest


class WorkflowDetailFrontendTests(unittest.TestCase):
    def run_dom(self, relative_path):
        frontend=Path(__file__).resolve().parents[3] / 'frontend'
        deps=Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result=subprocess.run([str(deps / '.bin/tsx'),relative_path],cwd=frontend,
            env=dict(os.environ,NODE_PATH=str(deps)),capture_output=True,text=True,timeout=60)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        counts={k:int(v) for k,v in re.findall(r'ℹ (tests|pass|fail|skipped) (\d+)',result.stdout)}
        self.assertGreater(counts.get('tests',0),0,result.stdout)
        self.assertEqual(counts.get('pass'),counts['tests'],result.stdout)
        self.assertEqual(counts.get('fail'),0,result.stdout)
        self.assertEqual(counts.get('skipped'),0,result.stdout)

    def test_fixed_workflow_input_guidance(self):
        self.run_dom('src/components/chat/ChatWelcome.dom.test.tsx')

    def test_publish_local_time_and_automatic_toast_expiry(self):
        self.run_dom('src/components/skill-editor/workflow-mode/v2/WorkflowPublishFeedback.dom.test.tsx')
