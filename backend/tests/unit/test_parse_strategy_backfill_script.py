from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


def _load_script_module():
    script_path = Path(__file__).resolve().parents[3] / "scripts" / "parse_strategy_backfill.py"
    spec = importlib.util.spec_from_file_location("parse_strategy_backfill_script", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("failed to load parse_strategy_backfill.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakePage:
    def __init__(self, text: str):
        self._text = text

    def get_text(self, *_args):
        return self._text


class _FakeDoc:
    def __init__(self, texts: list[str]):
        self._pages = [_FakePage(text) for text in texts]
        self.closed = False

    def __len__(self):
        return len(self._pages)

    def __getitem__(self, idx: int):
        return self._pages[idx]

    def close(self):
        self.closed = True


class TestParseStrategyBackfillScript(unittest.TestCase):
    def setUp(self):
        self.module = _load_script_module()

    def _row(self, **overrides):
        row = {
            "doc_id": "doc-1",
            "doc_title": "Legacy PDF",
            "source_file_id": "file-1",
            "original_name": "legacy.pdf",
            "parse_status": "success",
            "index_status": "success",
            "recorded_total_pages": None,
        }
        row.update(overrides)
        return row

    def test_analyze_pdf_text_layer_counts_rich_pages(self):
        doc = _FakeDoc(["a" * 60, "short", "b" * 51])
        fake_fitz = MagicMock()
        fake_fitz.open.return_value = doc

        with tempfile.TemporaryDirectory() as tmp_dir, patch.dict(sys.modules, {"fitz": fake_fitz}):
            path = Path(tmp_dir) / "sample.pdf"
            path.write_bytes(b"%PDF-1.4")
            result = self.module.analyze_pdf_text_layer(path, min_page_chars=50)

        self.assertTrue(result["ok"])
        self.assertEqual(result["total_pages"], 3)
        self.assertEqual(result["rich_pages"], 2)
        self.assertEqual(result["weak_pages"], 1)
        self.assertEqual(result["page_char_counts"], [60, 5, 51])
        self.assertTrue(doc.closed)

    def test_classifies_text_rich_pdf_as_fast(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "text.pdf"
            path.write_bytes(b"%PDF-1.4")
            result = self.module.classify_legacy_pdf_row(
                self._row(original_name="text.pdf"),
                path_resolver=lambda _row: path,
                text_analyzer=lambda _path, **_kwargs: {
                    "ok": True,
                    "total_pages": 5,
                    "total_text_chars": 500,
                    "rich_pages": 4,
                    "weak_pages": 1,
                    "page_char_counts": [100, 100, 100, 100, 0],
                },
            )

        self.assertEqual(result["recommendation"], "fast")
        self.assertEqual(result["reason"], "text_layer_sufficient")
        self.assertEqual(result["text_rich_page_ratio"], 0.8)

    def test_classifies_weak_text_layer_pdf_as_vlm_ocr(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "scan.pdf"
            path.write_bytes(b"%PDF-1.4")
            result = self.module.classify_legacy_pdf_row(
                self._row(original_name="scan.pdf"),
                path_resolver=lambda _row: path,
                text_analyzer=lambda _path, **_kwargs: {
                    "ok": True,
                    "total_pages": 5,
                    "total_text_chars": 40,
                    "rich_pages": 1,
                    "weak_pages": 4,
                    "page_char_counts": [40, 0, 0, 0, 0],
                },
            )

        self.assertEqual(result["recommendation"], "vlm_ocr")
        self.assertEqual(result["reason"], "needs_ocr")

    def test_missing_file_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "missing.pdf"
            result = self.module.classify_legacy_pdf_row(
                self._row(original_name="missing.pdf"),
                path_resolver=lambda _row: path,
                text_analyzer=MagicMock(),
            )

        self.assertEqual(result["recommendation"], "unknown")
        self.assertEqual(result["reason"], "missing_file")

    def test_build_plan_summarizes_recommendations(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            fast_path = Path(tmp_dir) / "fast.pdf"
            scan_path = Path(tmp_dir) / "scan.pdf"
            fast_path.write_bytes(b"%PDF-1.4")
            scan_path.write_bytes(b"%PDF-1.4")
            path_by_doc = {"doc-fast": fast_path, "doc-scan": scan_path}

            def _resolver(row):
                return path_by_doc[row["doc_id"]]

            def _analyzer(path, **_kwargs):
                if path.name == "fast.pdf":
                    return {
                        "ok": True,
                        "total_pages": 2,
                        "total_text_chars": 200,
                        "rich_pages": 2,
                        "weak_pages": 0,
                    }
                return {
                    "ok": True,
                    "total_pages": 2,
                    "total_text_chars": 10,
                    "rich_pages": 0,
                    "weak_pages": 2,
                }

            result = self.module.build_backfill_plan(
                [
                    self._row(doc_id="doc-fast", original_name="fast.pdf"),
                    self._row(doc_id="doc-scan", original_name="scan.pdf"),
                ],
                path_resolver=_resolver,
                text_analyzer=_analyzer,
            )

        self.assertFalse(result["would_write_db"])
        self.assertEqual(result["summary"]["total_legacy_pdf_docs"], 2)
        self.assertEqual(result["summary"]["recommend_fast"], 1)
        self.assertEqual(result["summary"]["recommend_vlm_ocr"], 1)
        self.assertEqual(result["summary"]["unknown"], 0)

    def test_fetch_query_is_read_only(self):
        class _Cursor:
            def fetchall(self):
                return []

        class _Conn:
            def __init__(self):
                self.queries: list[str] = []
                self.params: list[tuple] = []

            def execute(self, query, params=()):
                self.queries.append(query)
                self.params.append(params)
                return _Cursor()

        conn = _Conn()
        rows = self.module.fetch_legacy_pdf_rows(conn, limit=3)

        self.assertEqual(rows, [])
        joined = "\n".join(conn.queries).upper()
        self.assertIn("SELECT", joined)
        self.assertNotIn("UPDATE", joined)
        self.assertNotIn("DELETE", joined)
        self.assertNotIn("INSERT", joined)
        self.assertEqual(conn.params[-1], (3,))

    def test_markdown_report_is_a_report_template(self):
        result = {
            "thresholds": {"min_page_chars": 50, "min_rich_page_ratio": 0.8},
            "summary": {
                "total_legacy_pdf_docs": 1,
                "recommend_fast": 1,
                "recommend_vlm_ocr": 0,
                "unknown": 0,
                "total_pages_scanned": 2,
                "total_text_chars": 200,
                "reasons": {"text_layer_sufficient": 1},
            },
            "recommendations": [
                {
                    "doc_id": "doc-1",
                    "original_name": "legacy.pdf",
                    "recommendation": "fast",
                    "reason": "text_layer_sufficient",
                    "total_pages": 2,
                    "text_rich_page_ratio": 1.0,
                }
            ],
        }
        report = self.module.format_markdown_report(result)

        self.assertIn("# PDF OCR P1-B Legacy Parse Strategy Backfill Dry-Run", report)
        self.assertIn("| total_legacy_pdf_docs | 1 |", report)
        self.assertIn("| doc-1 | legacy.pdf | fast | text_layer_sufficient | 2 | 1.0 |", report)


if __name__ == "__main__":
    unittest.main()
