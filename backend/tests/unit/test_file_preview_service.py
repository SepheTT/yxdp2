from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class TestFilePreviewService(unittest.TestCase):
    @patch("app.services.file_preview_service.resolve_file_reference_path")
    def test_read_file_structure_accepts_file_row(self, mock_resolve_file_reference_path):
        from app.services.file_preview_service import read_file_structure

        with tempfile.TemporaryDirectory() as tmp_dir:
            csv_path = Path(tmp_dir) / "preview.csv"
            csv_path.write_text("列A,列B\n1,2\n", encoding="utf-8")
            mock_resolve_file_reference_path.return_value = csv_path

            result = read_file_structure(
                {
                    "file_id": "file-1",
                    "storage_backend": "local",
                    "storage_key": "uploads/preview.csv",
                    "stored_path": "/old/storage/uploads/preview.csv",
                }
            )

        self.assertEqual(result["file_type"], "csv")
        self.assertEqual(result["sheets"][0]["columns"], ["列A", "列B"])
        mock_resolve_file_reference_path.assert_called_once()

    @patch("app.core.storage.normalize_stored_path")
    def test_read_file_structure_rebases_legacy_string_path(self, mock_normalize_stored_path):
        from app.services.file_preview_service import read_file_structure

        with tempfile.TemporaryDirectory() as tmp_dir:
            csv_path = Path(tmp_dir) / "preview.csv"
            csv_path.write_text("列A,列B\n1,2\n", encoding="utf-8")
            mock_normalize_stored_path.return_value = str(csv_path)

            result = read_file_structure("/old/storage/uploads/preview.csv")

        self.assertEqual(result["file_type"], "csv")
        self.assertEqual(result["sheets"][0]["columns"], ["列A", "列B"])
        mock_normalize_stored_path.assert_called_once_with("/old/storage/uploads/preview.csv")


if __name__ == "__main__":
    unittest.main()
