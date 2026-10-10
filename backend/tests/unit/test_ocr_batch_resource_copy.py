"""Shared PDF resources must not create spurious serial size splits."""
from tests.support import test_env  # noqa: F401
import hashlib
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import patch

import fitz

from app.parsing import vlm_ocr_parser as parser
from app.parsing.types import ParseResult


class OcrBatchResourceCopyTests(unittest.TestCase):
    def test_shared_image_batch_stays_one_call_and_preserves_noncontiguous_pages(self):
        image = b"P6\n600 600\n255\n" + random.Random(7).randbytes(600 * 600 * 3)
        with tempfile.TemporaryDirectory() as directory, fitz.open() as source:
            xref = 0
            for index in range(18):
                page = source.new_page(width=300, height=340)
                xref = page.insert_image(fitz.Rect(0, 0, 300, 300), stream=image if not xref else None, xref=xref)
                page.insert_text((10, 320), f"PAGE_{index}")
            indices = [0, 1, 3, 4, 6, 7, 9, 10, 12, 13, 15, 17]
            expected = [hashlib.sha256(source[i].get_pixmap(matrix=fitz.Matrix(0.5, 0.5)).samples).hexdigest()
                        for i in indices]
            calls = []

            def provider(path, **kwargs):
                with fitz.open(path) as batch:
                    calls.append({"size": Path(path).stat().st_size,
                                  "renders": [hashlib.sha256(p.get_pixmap(matrix=fitz.Matrix(0.5, 0.5)).samples).hexdigest()
                                              for p in batch]})
                    pages = [{"page_no": i + 1, "text": page.get_text()} for i, page in enumerate(batch)]
                    return ParseResult(text="\n".join(p["text"] for p in pages), pages=pages,
                                       total_pages=len(batch), ocr_pages=len(batch), parse_status="success")

            original_insert = fitz.Document.insert_pdf

            def old_insert(target, *args, **kwargs):
                kwargs.pop("final", None)
                return original_insert(target, *args, **kwargs)

            with patch.object(parser, "_parse_pdf_batch_with_vlm", side_effect=provider), \
                 patch.object(parser, "_batch_max_size_mb", return_value=8):
                # Reproduce the previous final=True behavior without editing source.
                with patch.object(fitz.Document, "insert_pdf", old_insert):
                    parser._ocr_batch(source, indices, Path(directory) / "synthetic.pdf")
                self.assertEqual(len(calls), 2)
                self.assertEqual([digest for call in calls for digest in call["renders"]], expected)
                calls.clear()
                output = parser._ocr_batch(source, indices, Path(directory) / "synthetic.pdf")
            self.assertEqual(len(calls), 1)
            self.assertLess(calls[0]["size"], 8 * 1024 * 1024)
            self.assertEqual(calls[0]["renders"], expected)
            self.assertEqual([text.strip() for text in output.texts], [f"PAGE_{i}" for i in indices])
