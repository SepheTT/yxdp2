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

from app.parsing.non_pdf_parser import _extract_docx_text, parse_non_pdf_document


class TestNonPdfParser(unittest.TestCase):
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

    def test_docx_prefers_native_extraction(self):
        with tempfile.NamedTemporaryFile(suffix=".docx") as handle:
            path = Path(handle.name)
            with patch("app.parsing.non_pdf_parser._extract_docx_text", return_value="病历正文") as mock_native:
                result = parse_non_pdf_document(path)

        self.assertEqual(result.text, "病历正文")
        self.assertEqual(result.parse_status, "success_docx_native")
        mock_native.assert_called_once_with(path)

    def test_docx_returns_placeholder_when_safe_extractors_empty(self):
        with tempfile.NamedTemporaryFile(suffix=".docx") as handle:
            path = Path(handle.name)
            with patch("app.parsing.non_pdf_parser._extract_docx_text", return_value=""):
                with patch("app.parsing.non_pdf_parser._extract_text_with_textutil", return_value=""):
                    result = parse_non_pdf_document(path)

        self.assertEqual(result.text, "")
        self.assertEqual(result.parse_status, "success_placeholder")
