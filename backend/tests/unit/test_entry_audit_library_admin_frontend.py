"""Entry audit B02-B10/B14-B19: actual frontend components, no model calls."""
import subprocess
import unittest
from pathlib import Path


class EntryAuditLibraryAdminFrontendTests(unittest.TestCase):
    def test_entry_routing_and_failure_feedback(self):
        frontend = Path(__file__).resolve().parents[3] / 'frontend'
        runner = frontend / 'node_modules/.bin/tsx'
        self.assertTrue(runner.exists(), 'frontend dependencies are required; never skip DOM acceptance')
        for name in (
            'tests/entry-audit/library-routing.dom.test.tsx',
            'tests/entry-audit/document-failures.dom.test.tsx',
            'tests/entry-audit/scheduler-failures.dom.test.tsx',
            'tests/entry-audit/home-scheduler.dom.test.tsx',
            'tests/entry-audit/admin-entry.test.ts',
            'src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx',
            'src/components/document-distillation/DocumentSourceWorkspace.dom.test.tsx',
            'src/components/content-release/ContentReleasePage.dom.test.tsx',
        ):
            with self.subTest(component=name):
                result = subprocess.run(['node', '--import', 'tsx', name], cwd=frontend, capture_output=True, text=True, timeout=120)
                self.assertEqual(result.returncode, 0, result.stdout[-2000:] + result.stderr[-2000:])
