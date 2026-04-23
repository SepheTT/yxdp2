from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestChartAssetsJsonStore(unittest.TestCase):
    def setUp(self):
        self._tmpdir = Path(tempfile.mkdtemp(prefix="chart-assets-json-store-"))

    def tearDown(self):
        shutil.rmtree(self._tmpdir, ignore_errors=True)

    def test_write_bundle_creates_expected_tree(self):
        from app.chart_repository.json_store import ChartAssetsJsonStore

        store = ChartAssetsJsonStore.for_storage_file(storage_root=self._tmpdir, storage_file_id="file-1")
        store.write_bundle(
            source_file={"source_file_id": "sf-1", "storage_file_id": "file-1"},
            pages=[{"pdf_page_id": "page-1", "source_file_id": "sf-1", "page_number": 1, "raw_text": "ok"}],
            documents=[{"chart_document_id": "doc-1", "source_file_id": "sf-1", "page_spans": [{"page": 1}]}],
            sections=[{"chart_section_id": "sec-1", "chart_document_id": "doc-1", "page_spans": [{"page": 1}]}],
            subtype_audits=[{"chart_document_id": "doc-1", "final_subtype": "lab_report"}],
        )

        base = self._tmpdir / "chart_assets" / "file-1"
        self.assertTrue((base / "source_file.json").exists())
        self.assertTrue((base / "pages" / "page-1.json").exists())
        self.assertTrue((base / "documents" / "doc-1.json").exists())
        self.assertTrue((base / "sections" / "sec-1.json").exists())
        self.assertTrue((base / "subtype_audit" / "doc-1.json").exists())


if __name__ == "__main__":
    unittest.main()
