"""Entry audit regressions for the product matrix and surviving form entry."""
from tests.support import test_env  # noqa: F401
import re
from pathlib import Path
import subprocess
import unittest


class EntryAuditStudioFrontendTests(unittest.TestCase):
    def run_dom(self, path):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        result = subprocess.run(['node', '--import', 'tsx', path], cwd=frontend,
                                text=True, capture_output=True, timeout=120)
        self.assertTrue(result.returncode == 0, "FormPage DOM failed; operands suppressed")
        self.assertTrue(bool(re.search(r"\bfail\s+0\b", result.stdout)), "FormPage DOM summary")

    def test_form_is_the_creation_entry(self):
        self.run_dom('src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx')
