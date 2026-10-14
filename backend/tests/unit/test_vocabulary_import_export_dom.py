"""Actual DOM regressions included in zero-skip platform acceptance."""
import subprocess
import unittest
from pathlib import Path


class VocabularyImportExportDom(unittest.TestCase):
    def test_import_export_dom(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        runner = frontend / 'node_modules/.bin/tsx'
        self.assertTrue(runner.exists(), 'DOM依赖必须存在，不允许跳过')
        result = subprocess.run([str(runner), 'src/app/(admin)/vocabulary/VocabularyImportExport.dom.test.tsx'], cwd=frontend, capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-2000:])
