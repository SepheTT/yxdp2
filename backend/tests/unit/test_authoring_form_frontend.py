"""The skill-creation route DOM acceptance stays offline and is required by the platform manifest."""
from tests.support.node_test_result import assert_node_tests_passed
from tests.support import test_env  # noqa: F401
import os
from pathlib import Path
import subprocess
import unittest


class AuthoringFormFrontendTests(unittest.TestCase):
    def test_authoring_create_page_dom(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result = subprocess.run(
            [str(deps / '.bin/tsx'), 'src/components/skill-studio/authoring-v3/AuthoringCreatePage.dom.test.tsx'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60,
        )
        assert_node_tests_passed(self, result)

    def test_authoring_form_api_transport(self):
        # Includes the "describe first" request: raw text only, reason code propagated.
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        deps = Path(os.environ.get('FRONTEND_TEST_NODE_MODULES') or frontend / 'node_modules')
        result = subprocess.run(
            [str(deps / '.bin/tsx'), 'src/lib/authoring-form-api.test.ts'],
            cwd=frontend, env=dict(os.environ, NODE_PATH=str(deps)), capture_output=True, text=True, timeout=60,
        )
        assert_node_tests_passed(self, result)
