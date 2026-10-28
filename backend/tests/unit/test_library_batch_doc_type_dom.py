"""Run actual frontend components as part of zero-skip offline acceptance."""
import subprocess
import unittest
from pathlib import Path


class LibraryBatchDocTypeDomTests(unittest.TestCase):
    def test_actual_library_and_picker_components(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        runner = frontend / 'node_modules/.bin/tsx'
        self.assertTrue(runner.exists(), 'frontend dependencies must be available; do not skip DOM acceptance')
        for name in (
            'src/components/library/FileTable.batchDocType.dom.test.tsx',
            'src/components/library/UploadDialog.dom.test.tsx',
            'src/components/library/DocumentIdentityDrawer.dom.test.tsx',
            'src/components/library/DocumentVersionDrawer.dom.test.tsx',
            'src/components/skill-editor/EnhancedFilePicker.folder-list.dom.test.tsx',
            'src/app/(admin)/library/LibraryDocumentKnowledgeEntry.dom.test.tsx',
        ):
            with self.subTest(component=name):
                result = subprocess.run([str(runner), name], cwd=frontend, capture_output=True, text=True, timeout=90)
                self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])
