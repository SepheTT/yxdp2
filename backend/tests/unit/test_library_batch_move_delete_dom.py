"""Actual component acceptance; missing dependencies fail rather than skip."""
import subprocess
import unittest
from pathlib import Path


class LibraryBatchMoveDeleteDomTests(unittest.TestCase):
    def test_actual_batch_move_delete_component(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        runner = frontend / 'node_modules/.bin/tsx'
        self.assertTrue(runner.exists(), 'frontend dependencies are required')
        result = subprocess.run([str(runner), 'src/components/library/FileTable.batchMoveDelete.dom.test.tsx'],
                                cwd=frontend, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])
