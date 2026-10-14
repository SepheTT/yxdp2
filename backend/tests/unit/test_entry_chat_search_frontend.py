"""Run the entry search and missing-page DOM regressions in offline acceptance."""
import subprocess
import unittest
from pathlib import Path


class EntryChatSearchFrontendTests(unittest.TestCase):
    def test_search_dom(self):
        self.run_dom('src/components/search/EntryChatSearch.dom.test.tsx')

    def test_not_found_dom(self):
        self.run_dom('src/app/not-found.dom.test.tsx')

    def test_message_locator_dom(self):
        self.run_dom('src/components/search/ChatSearchLocator.dom.test.tsx')

    def run_dom(self, path):
        root = Path(__file__).resolve().parents[3] / 'frontend'
        result = subprocess.run([str(root / 'node_modules/.bin/tsx'), path], cwd=root,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
