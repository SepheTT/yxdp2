"""DOM checks run real product components; missing dependencies are failures."""
from tests.support import test_env  # noqa: F401
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[3]


class OcrProgressFrontendTests(unittest.TestCase):
    def test_library_table_detail_and_kb_detail_progress_dom(self):
        frontend = ROOT / "frontend"
        runner = frontend / "node_modules/.bin/tsx"
        self.assertTrue(runner.is_file(), "frontend dependencies are required for acceptance")
        # FileTable.documentKnowledgeColumn.dom.test.tsx runs (with a stricter
        # pass-marker check) in test_authoring_attachments_not_knowledge.
        for script in ("src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx",
                       "src/components/kb/KbPreviewDrawer.diagnostics.dom.test.tsx"):
            with self.subTest(script=script):
                result = subprocess.run([str(runner),script],cwd=frontend,capture_output=True,text=True,timeout=90)
                self.assertEqual(result.returncode,0,result.stdout[-1000:]+result.stderr[-2000:])
