from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


class TestChartAssetsSchemaSourcePages(unittest.TestCase):
    def test_source_file_is_files_overlay_without_case_identity_columns(self):
        from app.core.database_pg import source_file

        self.assertEqual(
            set(source_file.c.keys()) & {"case_id", "hospital_id", "patient_id"},
            set(),
        )
        self.assertEqual(list(source_file.c.storage_file_id.foreign_keys)[0].target_fullname, "files.file_id")
        unique_names = {constraint.name for constraint in source_file.constraints if getattr(constraint, "name", None)}
        self.assertIn("uq_source_file_storage_file_id", unique_names)

    def test_pdf_page_has_source_page_uniqueness_and_text_check(self):
        from app.core.database_pg import pdf_page

        unique_names = {constraint.name for constraint in pdf_page.constraints if getattr(constraint, "name", None)}
        self.assertIn("uq_pdf_page_source_page", unique_names)
        self.assertIn("ck_pdf_page_has_text", unique_names)
        self.assertFalse(pdf_page.c.raw_text.nullable is False and pdf_page.c.ocr_text.nullable is False)


if __name__ == "__main__":
    unittest.main()
