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
        self.assertEqual(result["weak_page_indices"], [2])
        self.assertEqual(result["page_char_counts"], [60, 5, 51])
        self.assertTrue(doc.closed)

    def test_analyze_pdf_text_layer_reports_pymupdf_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp_dir, patch.dict(sys.modules, {"fitz": None}):
            path = Path(tmp_dir) / "sample.pdf"
            path.write_bytes(b"%PDF-1.4")
            result = self.module.analyze_pdf_text_layer(path, min_page_chars=50)

        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "pymupdf_unavailable")

    def test_analyze_pdf_text_layer_reports_open_error(self):
        fake_fitz = MagicMock()
        fake_fitz.open.side_effect = RuntimeError("cannot open")

        with tempfile.TemporaryDirectory() as tmp_dir, patch.dict(sys.modules, {"fitz": fake_fitz}):
            path = Path(tmp_dir) / "sample.pdf"
            path.write_bytes(b"%PDF-1.4")
            result = self.module.analyze_pdf_text_layer(path, min_page_chars=50)

        self.assertFalse(result["ok"])
        self.assertEqual(result["error_code"], "pdf_text_layer_error")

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
                    "weak_page_indices": [5],
                    "page_char_counts": [100, 100, 100, 100, 0],
                },
            )

        self.assertEqual(result["recommendation"], "fast")
        self.assertEqual(result["reason"], "text_layer_sufficient")
        self.assertEqual(result["text_rich_page_ratio"], 0.8)
        self.assertEqual(result["weak_page_indices"], [5])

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

    def test_file_resolution_failure_is_unknown(self):
        result = self.module.classify_legacy_pdf_row(
            self._row(original_name="legacy.pdf"),
            path_resolver=MagicMock(side_effect=FileNotFoundError("no source")),
            text_analyzer=MagicMock(),
        )

        self.assertEqual(result["recommendation"], "unknown")
        self.assertEqual(result["reason"], "file_resolution_failed")

    def test_non_pdf_candidate_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "legacy"
            path.write_text("not a pdf", encoding="utf-8")
            result = self.module.classify_legacy_pdf_row(
                self._row(original_name="legacy", storage_key="uploads/legacy"),
                path_resolver=lambda _row: path,
                text_analyzer=MagicMock(),
            )

        self.assertEqual(result["recommendation"], "unknown")
        self.assertEqual(result["reason"], "not_pdf")

    def test_zero_page_pdf_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "empty.pdf"
            path.write_bytes(b"%PDF-1.4")
            result = self.module.classify_legacy_pdf_row(
                self._row(original_name="empty.pdf"),
                path_resolver=lambda _row: path,
                text_analyzer=lambda _path, **_kwargs: {
                    "ok": True,
                    "total_pages": 0,
                    "total_text_chars": 0,
                    "rich_pages": 0,
                    "weak_pages": 0,
                    "weak_page_indices": [],
                    "page_char_counts": [],
                },
            )

        self.assertEqual(result["recommendation"], "unknown")
        self.assertEqual(result["reason"], "zero_pages")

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
                coverage={
                    "total_legacy_docs": 2,
                    "legacy_pdf_candidates": 2,
                    "missing_source_file": 0,
                    "legacy_unmatched_docs": 0,
                },
                path_resolver=_resolver,
                text_analyzer=_analyzer,
            )

        self.assertFalse(result["would_write_db"])
        self.assertTrue(result["coverage"]["passes"])
        self.assertEqual(result["summary"]["total_legacy_pdf_docs"], 2)
        self.assertEqual(result["summary"]["recommend_fast"], 1)
        self.assertEqual(result["summary"]["recommend_vlm_ocr"], 1)
        self.assertEqual(result["summary"]["unknown"], 0)

    def test_coverage_fails_for_unmatched_legacy_rows(self):
        result = self.module.build_backfill_plan(
            [self._row(doc_id="doc-fast", original_name="fast.pdf")],
            coverage={
                "total_legacy_docs": 2,
                "legacy_pdf_candidates": 1,
                "missing_source_file": 0,
                "legacy_unmatched_docs": 1,
            },
            path_resolver=lambda _row: Path("/tmp/missing.pdf"),
            text_analyzer=MagicMock(),
        )

        self.assertFalse(result["coverage"]["passes"])
        self.assertEqual(result["coverage"]["legacy_unmatched_docs"], 1)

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

    def test_fetch_coverage_counts_legacy_rows(self):
        class _Cursor:
            def fetchone(self):
                return {
                    "total_legacy_docs": 3,
                    "missing_source_file": 1,
                    "legacy_pdf_candidates": 1,
                    "legacy_unmatched_docs": 1,
                }

        class _Conn:
            def execute(self, query, params=()):
                self.query = query
                self.params = params
                return _Cursor()

        conn = _Conn()
        result = self.module.fetch_legacy_strategy_coverage(conn)

        self.assertEqual(result["total_legacy_docs"], 3)
        self.assertEqual(result["missing_source_file"], 1)
        self.assertEqual(result["legacy_pdf_candidates"], 1)
        self.assertEqual(result["legacy_unmatched_docs"], 1)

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
                    "weak_page_indices": [2],
                }
            ],
            "coverage": {
                "checked": True,
                "passes": True,
                "limited": False,
                "total_legacy_docs": 1,
                "legacy_pdf_candidates": 1,
                "missing_source_file": 0,
                "legacy_unmatched_docs": 0,
                "report_recommendations": 1,
            },
        }
        report = self.module.format_markdown_report(result)

        self.assertIn("# PDF OCR P1-B Legacy Parse Strategy Backfill Dry-Run", report)
        self.assertIn("| passes | True |", report)
        self.assertIn("| total_legacy_pdf_docs | 1 |", report)
        self.assertIn("| doc-1 | legacy.pdf | fast | text_layer_sufficient | 2 | 1.0 | 2 |", report)

    def _apply_report(self, recommendations=None, *, unknown=0, coverage=None):
        if recommendations is None:
            recommendations = [
                {
                    "doc_id": "doc-fast",
                    "source_file_id": "file-fast",
                    "original_name": "fast.pdf",
                    "recommendation": "fast",
                    "reason": "text_layer_sufficient",
                },
                {
                    "doc_id": "doc-ocr",
                    "source_file_id": "file-ocr",
                    "original_name": "scan.pdf",
                    "recommendation": "vlm_ocr",
                    "reason": "needs_ocr",
                    "total_pages": 5,
                    "weak_page_indices": [2, 4],
                },
            ]
        coverage = coverage or {
            "checked": True,
            "passes": True,
            "limited": False,
            "total_legacy_docs": len(recommendations),
            "legacy_pdf_candidates": len(recommendations),
            "missing_source_file": 0,
            "legacy_unmatched_docs": 0,
            "report_recommendations": len(recommendations),
        }
        return {
            "mode": "dry-run",
            "would_write_db": False,
            "summary": {
                "total_legacy_pdf_docs": len(recommendations),
                "recommend_fast": sum(1 for r in recommendations if r["recommendation"] == "fast"),
                "recommend_vlm_ocr": sum(1 for r in recommendations if r["recommendation"] == "vlm_ocr"),
                "unknown": unknown,
            },
            "coverage": coverage,
            "recommendations": recommendations,
        }

    def _current_coverage(self, count=2, *, missing_source_file=0, legacy_unmatched_docs=0):
        return {
            "total_legacy_docs": count + missing_source_file + legacy_unmatched_docs,
            "legacy_pdf_candidates": count,
            "missing_source_file": missing_source_file,
            "legacy_unmatched_docs": legacy_unmatched_docs,
        }

    def test_apply_requires_explicit_confirmation(self):
        with self.assertRaisesRegex(ValueError, "confirm_apply"):
            self.module.apply_backfill_plan(
                MagicMock(),
                self._apply_report(),
                confirm_apply=False,
                current_coverage={
                    "total_legacy_docs": 2,
                    "legacy_pdf_candidates": 2,
                    "missing_source_file": 0,
                    "legacy_unmatched_docs": 0,
                },
            )

    def test_apply_rejects_unknown_recommendations(self):
        report = self._apply_report(
            recommendations=[
                {
                    "doc_id": "doc-unknown",
                    "recommendation": "unknown",
                    "reason": "missing_file",
                }
            ],
            unknown=1,
            coverage={
                "checked": True,
                "passes": True,
                "limited": False,
                "total_legacy_docs": 1,
                "legacy_pdf_candidates": 1,
                "missing_source_file": 0,
                "legacy_unmatched_docs": 0,
                "report_recommendations": 1,
            },
        )

        with self.assertRaisesRegex(ValueError, "unknown"):
            self.module.apply_backfill_plan(
                MagicMock(),
                report,
                confirm_apply=True,
                current_coverage={
                    "total_legacy_docs": 1,
                    "legacy_pdf_candidates": 1,
                    "missing_source_file": 0,
                    "legacy_unmatched_docs": 0,
                },
            )

    def test_apply_rejects_coverage_mismatch(self):
        with self.assertRaisesRegex(ValueError, "coverage"):
            self.module.apply_backfill_plan(
                MagicMock(),
                self._apply_report(),
                confirm_apply=True,
                current_coverage={
                    "total_legacy_docs": 3,
                    "legacy_pdf_candidates": 2,
                    "missing_source_file": 0,
                    "legacy_unmatched_docs": 1,
                },
            )

    def test_apply_rejects_invalid_report_shapes(self):
        cases = [
            ("mode", {**self._apply_report(), "mode": "apply"}, "dry-run"),
            ("would_write_db", {**self._apply_report(), "would_write_db": True}, "would_write_db=false"),
            ("empty", self._apply_report(recommendations=[]), "no recommendations"),
            (
                "missing_doc_id",
                self._apply_report(recommendations=[{"recommendation": "fast"}]),
                "missing doc_id",
            ),
            (
                "duplicate_doc_id",
                self._apply_report(recommendations=[
                    {"doc_id": "doc-dup", "recommendation": "fast"},
                    {"doc_id": "doc-dup", "recommendation": "vlm_ocr"},
                ]),
                "duplicate doc_id",
            ),
            (
                "bad_recommendation",
                self._apply_report(recommendations=[{"doc_id": "doc-bad", "recommendation": "ocr_failed"}]),
                "unsupported recommendation",
            ),
            (
                "coverage_unchecked",
                self._apply_report(coverage={
                    "checked": False,
                    "passes": True,
                    "limited": False,
                    "total_legacy_docs": 2,
                    "legacy_pdf_candidates": 2,
                    "missing_source_file": 0,
                    "legacy_unmatched_docs": 0,
                    "report_recommendations": 2,
                }),
                "lacks coverage check",
            ),
            (
                "coverage_limited",
                self._apply_report(coverage={
                    "checked": True,
                    "passes": True,
                    "limited": True,
                    "total_legacy_docs": 2,
                    "legacy_pdf_candidates": 2,
                    "missing_source_file": 0,
                    "legacy_unmatched_docs": 0,
                    "report_recommendations": 2,
                }),
                "limited dry-run",
            ),
            (
                "coverage_not_passed",
                self._apply_report(coverage={
                    "checked": True,
                    "passes": False,
                    "limited": False,
                    "total_legacy_docs": 2,
                    "legacy_pdf_candidates": 1,
                    "missing_source_file": 0,
                    "legacy_unmatched_docs": 1,
                    "report_recommendations": 2,
                }),
                "coverage did not pass",
            ),
            (
                "coverage_count",
                self._apply_report(coverage={
                    "checked": True,
                    "passes": True,
                    "limited": False,
                    "total_legacy_docs": 2,
                    "legacy_pdf_candidates": 2,
                    "missing_source_file": 0,
                    "legacy_unmatched_docs": 0,
                    "report_recommendations": 99,
                }),
                "coverage count",
            ),
        ]

        for _name, report, message in cases:
            with self.subTest(_name), self.assertRaisesRegex(ValueError, message):
                self.module.apply_backfill_plan(
                    MagicMock(),
                    report,
                    confirm_apply=True,
                    current_coverage=self._current_coverage(),
                )

    def test_apply_rejects_summary_count_mismatch(self):
        report = self._apply_report()
        report["summary"]["total_legacy_pdf_docs"] = 99

        with self.assertRaisesRegex(ValueError, "summary count"):
            self.module.apply_backfill_plan(
                MagicMock(),
                report,
                confirm_apply=True,
                current_coverage=self._current_coverage(),
            )

    def test_apply_rejects_specific_current_coverage_drift(self):
        report = self._apply_report()

        with self.assertRaisesRegex(ValueError, "legacy_unmatched_docs"):
            self.module.apply_backfill_plan(
                MagicMock(),
                report,
                confirm_apply=True,
                current_coverage=self._current_coverage(count=1, legacy_unmatched_docs=1),
            )

    def test_apply_fails_if_update_does_not_touch_exactly_one_legacy_row(self):
        class _Cursor:
            rowcount = 0

        class _Conn:
            def execute(self, _query, _params=()):
                return _Cursor()

        with self.assertRaisesRegex(RuntimeError, "expected to update 1 legacy row"):
            self.module.apply_backfill_plan(
                _Conn(),
                self._apply_report(),
                confirm_apply=True,
                current_coverage=self._current_coverage(),
            )

    def test_apply_updates_only_legacy_parse_strategy(self):
        class _Cursor:
            rowcount = 1

        class _Conn:
            def __init__(self):
                self.calls = []
                self.committed = False

            def execute(self, query, params=()):
                self.calls.append((query, params))
                return _Cursor()

            def commit(self):
                self.committed = True

        conn = _Conn()
        result = self.module.apply_backfill_plan(
            conn,
            self._apply_report(),
            confirm_apply=True,
            current_coverage={
                "total_legacy_docs": 2,
                "legacy_pdf_candidates": 2,
                "missing_source_file": 0,
                "legacy_unmatched_docs": 0,
            },
        )

        self.assertEqual(result["mode"], "apply")
        self.assertTrue(result["would_write_db"])
        self.assertFalse(result["reparse_enqueued"])
        self.assertEqual(result["updated_counts"], {"fast": 1, "vlm_ocr": 1})
        self.assertFalse(conn.committed)
        self.assertEqual(len(conn.calls), 2)
        for query, params in conn.calls:
            self.assertIn("UPDATE kb_documents", query)
            self.assertIn("parse_strategy = %s", query)
            self.assertIn("WHERE doc_id = %s", query)
            self.assertIn("parse_strategy = 'legacy'", query)
            self.assertNotIn("DELETE", query.upper())
            self.assertNotIn("INSERT", query.upper())
            self.assertNotIn("index_status", query)
            self.assertNotIn("parse_status", query)
            self.assertNotIn("total_pages", query)
            self.assertIn(params[0], {"fast", "vlm_ocr"})

    def test_build_post_apply_verification_reports_passes_only_when_no_legacy_rows_remain(self):
        class _Cursor:
            def __init__(self, payload):
                self.payload = payload

            def fetchone(self):
                return self.payload

            def fetchall(self):
                return self.payload

        class _Conn:
            def __init__(self, coverage):
                self.coverage = coverage

            def execute(self, query, params=()):
                if "GROUP BY" in query:
                    return _Cursor([
                        {"parse_strategy": "fast", "count": 3},
                        {"parse_strategy": "vlm_ocr", "count": 2},
                    ])
                return _Cursor(self.coverage)

        passing = self.module.build_post_apply_verification(_Conn({
            "total_legacy_docs": 0,
            "missing_source_file": 0,
            "legacy_pdf_candidates": 0,
            "legacy_unmatched_docs": 0,
        }))
        failing = self.module.build_post_apply_verification(_Conn({
            "total_legacy_docs": 1,
            "missing_source_file": 0,
            "legacy_pdf_candidates": 1,
            "legacy_unmatched_docs": 0,
        }))

        self.assertTrue(passing["passes"])
        self.assertEqual(passing["summary"]["fast_rows"], 3)
        self.assertEqual(passing["summary"]["vlm_ocr_rows"], 2)
        self.assertFalse(failing["passes"])
        self.assertEqual(failing["summary"]["legacy_rows_remaining"], 1)

    def test_reparse_plan_is_noop_and_lists_only_vlm_ocr_candidates(self):
        result = self.module.build_reparse_plan(self._apply_report())

        self.assertEqual(result["mode"], "reparse-plan")
        self.assertFalse(result["would_write_db"])
        self.assertFalse(result["would_enqueue"])
        self.assertEqual(result["summary"]["candidate_count"], 1)
        self.assertEqual(result["candidates"][0]["doc_id"], "doc-ocr")
        self.assertEqual(result["candidates"][0]["source_file_id"], "file-ocr")
        self.assertEqual(result["candidates"][0]["weak_page_indices"], [2, 4])

    def test_reparse_plan_rejects_non_dry_run_input(self):
        report = {**self._apply_report(), "mode": "apply"}

        with self.assertRaisesRegex(ValueError, "dry-run"):
            self.module.build_reparse_plan(report)


if __name__ == "__main__":
    unittest.main()
