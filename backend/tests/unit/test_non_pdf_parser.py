from __future__ import annotations

import tempfile
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.parsing import non_pdf_parser
from app.parsing.non_pdf_parser import _extract_docx_text, parse_non_pdf_document


class TestNonPdfParser(unittest.TestCase):
    def test_txt_uses_strict_complete_utf8_contract_without_text_cleanup(self):
        raw = b"\xef\xbb\xbfObject  A  B\nDo not stop the medication unless reviewed.\n"
        with tempfile.NamedTemporaryFile(suffix=".txt") as handle:
            path = Path(handle.name)
            path.write_bytes(raw)
            result = parse_non_pdf_document(path)

        expected = "Object  A  B\nDo not stop the medication unless reviewed.\n"
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.text, expected)
        self.assertEqual(result.pages[0]["text"], expected)
        self.assertEqual(result.parse_sources, ["plain_text_utf8"])
        self.assertEqual(
            result.metadata["plain_text_contract_version"],
            non_pdf_parser.PLAIN_TEXT_PARSE_CONTRACT_VERSION,
        )
        self.assertEqual(result.metadata["coverage_status"], "complete")
        self.assertFalse(result.metadata["truncated"])
        self.assertEqual(result.metadata["text_transformations"], ["utf8_bom_removed"])

    def test_txt_invalid_utf8_fails_without_dropping_bytes(self):
        raw = b"valid-prefix\xffnegation"
        with tempfile.NamedTemporaryFile(suffix=".txt") as handle:
            path = Path(handle.name)
            path.write_bytes(raw)
            result = parse_non_pdf_document(path)

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.pages, [])
        self.assertEqual(result.text, "")
        self.assertEqual(result.metadata["failure_reason"], "plain_text_invalid_utf8")
        self.assertEqual(result.metadata["source_byte_count"], len(raw))

    def test_txt_over_limit_fails_instead_of_truncating(self):
        with tempfile.NamedTemporaryFile(suffix=".txt") as handle:
            path = Path(handle.name)
            path.write_bytes(b"abcdef")
            with patch.object(non_pdf_parser, "PLAIN_TEXT_MAX_SOURCE_BYTES", 5):
                result = parse_non_pdf_document(path)

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.pages, [])
        self.assertEqual(result.metadata["failure_reason"], "plain_text_source_too_large")
        self.assertFalse(result.metadata["truncated"])

    def test_txt_blank_and_nul_are_not_complete_sources(self):
        cases = (
            (b" \n\t", "plain_text_empty"),
            (b"a\x00b", "plain_text_nul_not_allowed"),
        )
        for raw, reason in cases:
            with self.subTest(reason=reason):
                with tempfile.NamedTemporaryFile(suffix=".txt") as handle:
                    path = Path(handle.name)
                    path.write_bytes(raw)
                    result = parse_non_pdf_document(path)
                self.assertEqual(result.parse_status, "failed")
                self.assertEqual(result.metadata["failure_reason"], reason)

    def test_extract_docx_text_preserves_paragraph_boundaries(self):
        xml = """<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>
<w:document xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\">
  <w:body>
    <w:p><w:r><w:t>第一段</w:t></w:r></w:p>
    <w:p><w:r><w:t>第二段</w:t></w:r></w:p>
  </w:body>
</w:document>
"""
        with tempfile.NamedTemporaryFile(suffix=".docx") as handle:
            path = Path(handle.name)
            with ZipFile(path, "w") as zf:
                zf.writestr("word/document.xml", xml)
            text = _extract_docx_text(path)

        self.assertEqual(text, "第一段\n第二段")

    def test_docx_simple_body_is_complete_and_identity_bound(self):
        xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t xml:space="preserve">Object  A </w:t></w:r><w:r><w:t>is blue.</w:t></w:r></w:p>
    <w:p><w:r><w:t>Do not remove the label.</w:t></w:r></w:p>
  </w:body>
</w:document>
"""
        with tempfile.NamedTemporaryFile(suffix=".docx") as handle:
            path = Path(handle.name)
            with ZipFile(path, "w") as zf:
                zf.writestr("word/document.xml", xml)
            result = parse_non_pdf_document(path)

        self.assertEqual(result.text, "Object  A is blue.\nDo not remove the label.")
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.metadata["coverage_status"], "complete_body_text_projection")
        self.assertEqual(result.metadata["page_semantics"], "logical_partition")
        self.assertFalse(result.metadata["truncated"])
        self.assertTrue(result.metadata["source_bytes_hash"].startswith("sha256:"))

    def test_docx_invalid_container_fails_instead_of_placeholder(self):
        with tempfile.NamedTemporaryFile(suffix=".docx") as handle:
            path = Path(handle.name)
            path.write_bytes(b"not-a-docx")
            result = parse_non_pdf_document(path)

        self.assertEqual(result.text, "")
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.metadata["failure_reason"], "docx_container_invalid")

    def test_docx_table_text_remains_available_but_is_marked_ineligible_for_controlled_evidence(self):
        xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body><w:tbl><w:tr><w:tc><w:p><w:r><w:t>hidden condition</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body>
</w:document>
"""
        with tempfile.NamedTemporaryFile(suffix=".docx") as handle:
            path = Path(handle.name)
            with ZipFile(path, "w") as zf:
                zf.writestr("word/document.xml", xml)
            result = parse_non_pdf_document(path)

        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.text, "hidden condition")
        self.assertEqual(
            result.metadata["coverage_status"],
            "body_text_projection_with_limits",
        )
        self.assertIn("body_structure:tbl", result.metadata["structure_limitations"])
        self.assertIn("docx_structure_limited", result.parse_sources)

    def test_docx_content_control_paragraph_is_not_silently_dropped(self):
        xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>普通正文。</w:t></w:r></w:p>
    <w:sdt><w:sdtContent><w:p><w:r><w:t>仅满足限定条件时才可以进入。</w:t></w:r></w:p></w:sdtContent></w:sdt>
  </w:body>
</w:document>
"""
        with tempfile.NamedTemporaryFile(suffix=".docx") as handle:
            path = Path(handle.name)
            with ZipFile(path, "w") as zf:
                zf.writestr("word/document.xml", xml)
            result = parse_non_pdf_document(path)

        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.text, "普通正文。\n仅满足限定条件时才可以进入。")
        self.assertEqual(
            result.metadata["coverage_status"], "complete_body_text_projection"
        )


class HtmlNulTests(unittest.TestCase):
    def test_saved_web_page_with_stray_nul_keeps_its_text(self):
        # 10-22: a saved label page had two NUL bytes inside tracking script
        # markup; indexing then failed for the whole document.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "甲硝唑片.html"
            path.write_bytes("<p>【适应症】用于厌氧菌感染</p><a href='x'>\x00</a>".encode())
            result = parse_non_pdf_document(path)
        self.assertNotIn("\x00", result.text)
        self.assertIn("【适应症】用于厌氧菌感染", result.text)
        self.assertTrue(all("\x00" not in page["text"] for page in result.pages))
