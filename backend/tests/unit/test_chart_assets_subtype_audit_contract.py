from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestChartAssetsSubtypeAuditContract(unittest.TestCase):
    def setUp(self):
        self._tmpdir = Path(tempfile.mkdtemp(prefix="chart-assets-subtype-"))

    def tearDown(self):
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_documents_do_not_inline_subtype_audit(self):
        from app.chart_repository.json_store import ChartAssetsJsonStore

        store = ChartAssetsJsonStore.for_storage_file(storage_root=self._tmpdir, storage_file_id="file-2")
        store.write_bundle(
            source_file={"source_file_id": "sf-2", "storage_file_id": "file-2"},
            pages=[],
            documents=[
                {
                    "chart_document_id": "doc-2",
                    "source_file_id": "sf-2",
                    "page_spans": [{"page": 1}],
                    "subtype_audit": {"unexpected": True},
                }
            ],
            sections=[],
            subtype_audits=[{"chart_document_id": "doc-2", "final_subtype": "pathology_report"}],
        )

        document_path = self._tmpdir / "chart_assets" / "file-2" / "documents" / "doc-2.json"
        payload = json.loads(document_path.read_text(encoding="utf-8"))
        self.assertNotIn("subtype_audit", payload)


if __name__ == "__main__":
    unittest.main()
