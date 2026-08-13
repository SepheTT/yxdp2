from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.parsing.anydoc_parser import parse_with_anydoc
from app.parsing.native_document_packet import sha256_uri
from app.parsing.non_pdf_parser import parse_non_pdf_document


def _packet(source: bytes) -> dict:
    text = "药物\t剂量\n阿司匹林\t100 mg"
    return {
        "schema_version": "native_document_packet/v1",
        "parser_backend": "anydoc/0.1.8",
        "source_file_sha256": sha256_uri(source),
        "source_format": "docx",
        "page_semantics": "logical_partition",
        "partitions": [{"partition_index": 1, "label": "document", "text_hash": sha256_uri(text)}],
        "units": [
            {
                "unit_id": "u1",
                "structural_path": "/blocks/0",
                "parent_path": "/blocks",
                "kind": "paragraph",
                "logical_partition": 1,
                "order_index": 1,
                "text": text,
                "text_hash": sha256_uri(text),
                "emits_text": True,
                "serialized_char_start": 0,
                "serialized_char_end": len(text),
                "child_paths": [],
                "list_marker": None,
                "list_start": None,
                "marker_label": None,
                "checked": None,
                "metadata": {},
            }
        ],
        "tables": [],
        "notes": [],
        "assets": [],
        "warnings": [],
        "serialized_text": text,
    }


class AnyDocParserTests(unittest.TestCase):
    def test_pdf_is_never_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.pdf"
            path.write_bytes(b"%PDF-1.7")
            result = parse_with_anydoc(path)
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["anydoc_unsupported_format"])

    def test_packet_is_the_single_text_source(self):
        source = b"docx-bytes"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.docx"
            path.write_bytes(source)
            completed = SimpleNamespace(
                stdout=json.dumps({"ok": True, "packet": _packet(source)}, ensure_ascii=False),
                returncode=0,
            )
            with patch("app.parsing.anydoc_parser.subprocess.run", return_value=completed):
                result = parse_with_anydoc(path)
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.text, result.pages[0]["text"])
        self.assertEqual(result.text, result.metadata["native_document_packet"]["serialized_text"])
        self.assertEqual(result.metadata["page_semantics"], "logical_partition")

    def test_source_drift_after_worker_fails_closed(self):
        source = b"docx-bytes"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.docx"
            path.write_bytes(source)
            stale_packet = _packet(b"old-bytes")
            completed = SimpleNamespace(
                stdout=json.dumps({"ok": True, "packet": stale_packet}, ensure_ascii=False),
                returncode=0,
            )
            with patch("app.parsing.anydoc_parser.subprocess.run", return_value=completed):
                result = parse_with_anydoc(path)
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["anydoc_source_version_drift"])

    def test_worker_timeout_fails_closed(self):
        source = b"docx-bytes"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.docx"
            path.write_bytes(source)
            with patch(
                "app.parsing.anydoc_parser.subprocess.run",
                side_effect=__import__("subprocess").TimeoutExpired("anydoc-worker", 1),
            ):
                result = parse_with_anydoc(path)
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["anydoc_timeout"])

    def test_encrypted_worker_error_is_exposed_without_fallback(self):
        source = b"docx-bytes"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.docx"
            path.write_bytes(source)
            completed = SimpleNamespace(
                stdout=json.dumps({"ok": False, "error_code": "anydoc_encrypted"}),
                returncode=2,
            )
            with patch("app.parsing.anydoc_parser.subprocess.run", return_value=completed):
                result = parse_with_anydoc(path)
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["anydoc_encrypted"])

    def test_worker_crash_like_empty_response_fails_closed(self):
        source = b"docx-bytes"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.docx"
            path.write_bytes(source)
            completed = SimpleNamespace(stdout="", returncode=-11)
            with patch("app.parsing.anydoc_parser.subprocess.run", return_value=completed):
                result = parse_with_anydoc(path)
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["anydoc_worker_invalid_response"])

    def test_excel_formats_remain_on_legacy_parser_when_candidate_backend_is_enabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.xlsx"
            path.write_bytes(b"not-a-real-workbook")
            with patch(
                "app.core.config.get_settings",
                return_value=SimpleNamespace(non_pdf_parser_backend="anydoc"),
            ), patch("app.parsing.anydoc_parser.parse_with_anydoc") as candidate:
                result = parse_non_pdf_document(path)
        candidate.assert_not_called()
        self.assertNotIn("anydoc", result.parse_sources or [])


if __name__ == "__main__":
    unittest.main()
