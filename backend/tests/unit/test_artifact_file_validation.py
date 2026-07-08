from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile


class TestArtifactFileValidation(unittest.TestCase):
    def test_validates_pptx_required_ooxml_member(self):
        from app.services.artifact_file_validation import validate_artifact_file

        with tempfile.TemporaryDirectory() as tmp:
            deck = Path(tmp) / "deck.pptx"
            with ZipFile(deck, "w") as archive:
                archive.writestr("[Content_Types].xml", "<Types/>")
                archive.writestr("ppt/presentation.xml", "<presentation/>")

            result = validate_artifact_file(deck, "deck.pptx")

        self.assertTrue(result.valid, result)
        self.assertEqual(result.detected_type, "pptx")

    def test_validates_docx_required_ooxml_member(self):
        from app.services.artifact_file_validation import validate_artifact_file

        with tempfile.TemporaryDirectory() as tmp:
            document = Path(tmp) / "report.docx"
            with ZipFile(document, "w") as archive:
                archive.writestr("[Content_Types].xml", "<Types/>")
                archive.writestr("word/document.xml", "<document/>")

            result = validate_artifact_file(document, "report.docx")

        self.assertTrue(result.valid, result)
        self.assertEqual(result.detected_type, "docx")

    def test_validates_xlsx_required_ooxml_member(self):
        from app.services.artifact_file_validation import validate_artifact_file

        with tempfile.TemporaryDirectory() as tmp:
            workbook = Path(tmp) / "book.xlsx"
            with ZipFile(workbook, "w") as archive:
                archive.writestr("[Content_Types].xml", "<Types/>")
                archive.writestr("xl/workbook.xml", "<workbook/>")

            result = validate_artifact_file(workbook, "book.xlsx")

        self.assertTrue(result.valid, result)
        self.assertEqual(result.detected_type, "xlsx")

    def test_validates_pdf_header(self):
        from app.services.artifact_file_validation import validate_artifact_file

        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "report.pdf"
            pdf.write_bytes(b"%PDF-1.4\n%fake body\n")

            result = validate_artifact_file(pdf, "report.pdf")

        self.assertTrue(result.valid, result)
        self.assertEqual(result.detected_type, "pdf")

    def test_rejects_text_disguised_as_pdf(self):
        from app.services.artifact_file_validation import validate_artifact_file

        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "report.pdf"
            pdf.write_text("This is not a PDF.", encoding="utf-8")

            result = validate_artifact_file(pdf, "report.pdf")

        self.assertFalse(result.valid)
        self.assertEqual(result.reason, "pdf_signature_missing")
        self.assertEqual(result.detected_type, "text")

    def test_rejects_text_disguised_as_pptx(self):
        from app.services.artifact_file_validation import validate_artifact_file

        with tempfile.TemporaryDirectory() as tmp:
            deck = Path(tmp) / "deck.pptx"
            deck.write_text("This is only a pointer to another artifact.", encoding="utf-8")

            result = validate_artifact_file(deck, "deck.pptx")

        self.assertFalse(result.valid)
        self.assertEqual(result.reason, "zip_signature_missing")
        self.assertEqual(result.detected_type, "text")

    def test_rejects_ooxml_zip_missing_expected_member(self):
        from app.services.artifact_file_validation import validate_artifact_file

        with tempfile.TemporaryDirectory() as tmp:
            workbook = Path(tmp) / "book.xlsx"
            with ZipFile(workbook, "w") as archive:
                archive.writestr("word/document.xml", "<document/>")

            result = validate_artifact_file(workbook, "book.xlsx")

        self.assertFalse(result.valid)
        self.assertEqual(result.reason, "ooxml_member_missing:xl/workbook.xml")
        self.assertEqual(result.detected_type, "zip")

    def test_filter_valid_output_artifacts_skips_invalid_binary_claims(self):
        from app.services.artifact_file_validation import filter_valid_output_artifacts

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "notes.md").write_text("# notes", encoding="utf-8")
            (root / "deck.pptx").write_text("not a pptx", encoding="utf-8")

            valid, rejected = filter_valid_output_artifacts(
                root,
                [
                    {"name": "notes.md", "path": "notes.md", "size_bytes": 7},
                    {"name": "deck.pptx", "path": "deck.pptx", "size_bytes": 10},
                ],
            )

        self.assertEqual([item["path"] for item in valid], ["notes.md"])
        self.assertEqual(rejected[0]["path"], "deck.pptx")
        self.assertEqual(rejected[0]["validation"]["reason"], "zip_signature_missing")

    def test_file_content_target_rejects_binary_extension(self):
        from app.services.artifact_file_validation import validate_text_file_content_target

        result = validate_text_file_content_target("slides.pptx")

        self.assertFalse(result.valid)
        self.assertEqual(result.reason, "binary_extension_requires_existing_file")

    def test_file_content_target_allows_tsv(self):
        from app.services.artifact_file_validation import validate_text_file_content_target

        result = validate_text_file_content_target("data.tsv")

        self.assertTrue(result.valid, result)


if __name__ == "__main__":
    unittest.main()
