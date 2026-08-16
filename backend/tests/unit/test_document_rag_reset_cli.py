from __future__ import annotations

from contextlib import redirect_stderr
import io
import json
import tempfile
import unittest
from pathlib import Path

from backend.tests.unit.test_document_rag_reset_service import (
    _catalog_fks,
    _inventory,
    _preserved,
)
from scripts.document_rag_reset import main


class DocumentRagResetCliTests(unittest.TestCase):
    def test_cli_only_builds_default_dry_run_manifest(self) -> None:
        payload = {
            "inventory": _inventory(),
            "catalog_fks": _catalog_fks(),
            "semantic_references": [],
            "dependency_records": {},
            "preserved_inventory": _preserved(),
            "catalog_scan_complete": True,
            "semantic_scan_complete": True,
        }
        with tempfile.TemporaryDirectory() as raw:
            source = Path(raw) / "inventory.json"
            output = Path(raw) / "manifest.json"
            source.write_text(json.dumps(payload), encoding="utf-8")
            code = main([
                "--input",
                str(source),
                "--output",
                str(output),
                "--reset-operation-id",
                "reset-cli-1",
                "--generated-at",
                "2026-08-16T00:00:00Z",
            ])
            self.assertEqual(code, 0)
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertTrue(result["manifest"]["dry_run"])
            self.assertEqual(result["saga_preview"]["status"], "dry_run_ready")
            self.assertEqual(result["saga_preview"]["completed_steps"], [])

    def test_cli_explicitly_rejects_execute_mode(self) -> None:
        stderr = io.StringIO()
        with redirect_stderr(stderr):
            code = main([
                "--input",
                "/does/not/matter.json",
                "--reset-operation-id",
                "reset-cli-1",
                "--generated-at",
                "2026-08-16T00:00:00Z",
                "--execute",
            ])
        self.assertEqual(code, 2)
        self.assertIn("physical_reset_execution_not_available", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
