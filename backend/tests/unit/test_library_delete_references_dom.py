"""Single and batch deletion must display the same backend reference decision."""
import subprocess
import unittest
from pathlib import Path

class LibraryDeleteReferencesDomTests(unittest.TestCase):
    def test_single_delete_references(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        runner = frontend / 'node_modules/.bin/tsx'
        self.assertTrue(runner.exists(), 'frontend dependencies are required')
        result = subprocess.run([str(runner), 'src/components/library/FileDetailPanel.deleteReferences.dom.test.tsx'],
                                cwd=frontend, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])
