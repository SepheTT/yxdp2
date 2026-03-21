"""Unit tests for pdf_router and VLM OCR on_page_limit behavior."""
from __future__ import annotations

import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.parsing.docling_parser import ParseResult


def _make_parse_result(**overrides) -> ParseResult:
    defaults = dict(
        text="sample text",
        pages=[{"page_no": 1, "text": "sample text", "source": "test"}],
        total_pages=1,
        ocr_pages=0,
        parse_status="success",
        parse_failed_pages=0,
        skipped_pages=0,
        parse_sources=["test"],
    )
    defaults.update(overrides)
    return ParseResult(**defaults)


class TestPdfRouter(unittest.TestCase):
    """Tests for parse_pdf_routed routing logic."""

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router.parse_document")
    def test_non_pdf_always_legacy(self, mock_parse, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_parse.return_value = _make_parse_result()
        result = parse_pdf_routed(Path("/tmp/test.docx"), parse_strategy="vlm_ocr")
        mock_parse.assert_called_once()
        self.assertEqual(result.text, "sample text")

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=False)
    @patch("app.parsing.pdf_router.parse_document")
    def test_router_disabled_forces_legacy(self, mock_parse, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_parse.return_value = _make_parse_result()
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="vlm_ocr")
        mock_parse.assert_called_once()
        self.assertEqual(result.parse_sources, ["legacy_rollback"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router.parse_document")
    def test_strategy_legacy(self, mock_parse, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_parse.return_value = _make_parse_result()
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="legacy")
        mock_parse.assert_called_once()

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_vlm_ocr")
    def test_strategy_vlm_ocr_enabled(self, mock_vlm, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_vlm.return_value = _make_parse_result(parse_sources=["vlm_ocr"])
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="vlm_ocr")
        mock_vlm.assert_called_once_with(Path("/tmp/test.pdf"), vlm_page_limit_mode="fail")
        self.assertEqual(result.parse_sources, ["vlm_ocr"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_vlm_ocr")
    def test_strategy_vlm_ocr_truncate_mode(self, mock_vlm, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_vlm.return_value = _make_parse_result(parse_sources=["vlm_ocr"])
        result = parse_pdf_routed(
            Path("/tmp/test.pdf"), parse_strategy="vlm_ocr", vlm_page_limit_mode="truncate"
        )
        mock_vlm.assert_called_once_with(Path("/tmp/test.pdf"), vlm_page_limit_mode="truncate")

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_opendataloader")
    def test_strategy_opendataloader(self, mock_odl, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_odl.return_value = _make_parse_result(parse_sources=["opendataloader"])
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="opendataloader")
        mock_odl.assert_called_once()

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router.parse_document")
    def test_strategy_unknown_falls_to_legacy(self, mock_parse, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_parse.return_value = _make_parse_result()
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="unknown_engine")
        mock_parse.assert_called_once()


class TestRouterEnabledFlag(unittest.TestCase):
    """Tests for PDF_ENGINE_ROUTER_ENABLED vs KB_PDF_ENGINE_ROUTER_ENABLED priority."""

    def test_new_flag_explicit_false_overrides_old_true(self):
        from app.parsing.pdf_router import _is_router_enabled
        mock_settings = MagicMock()
        mock_settings.pdf_engine_router_enabled = False
        mock_settings.kb_pdf_engine_router_enabled = True
        with patch("app.core.config.get_settings", return_value=mock_settings):
            self.assertFalse(_is_router_enabled())

    def test_new_flag_none_falls_back_to_old(self):
        from app.parsing.pdf_router import _is_router_enabled
        mock_settings = MagicMock()
        mock_settings.pdf_engine_router_enabled = None
        mock_settings.kb_pdf_engine_router_enabled = True
        with patch("app.core.config.get_settings", return_value=mock_settings):
            self.assertTrue(_is_router_enabled())

    def test_new_flag_explicit_true(self):
        from app.parsing.pdf_router import _is_router_enabled
        mock_settings = MagicMock()
        mock_settings.pdf_engine_router_enabled = True
        mock_settings.kb_pdf_engine_router_enabled = False
        with patch("app.core.config.get_settings", return_value=mock_settings):
            self.assertTrue(_is_router_enabled())


class TestOdlDegradation(unittest.TestCase):
    """Tests for ODL unavailable → legacy degradation."""

    @patch("app.parsing.pdf_router.parse_document")
    def test_odl_import_error_degrades_to_legacy(self, mock_parse):
        from app.parsing.pdf_router import _route_opendataloader
        mock_parse.return_value = _make_parse_result()
        # Simulate ImportError when importing ODL
        with patch.dict("sys.modules", {"app.parsing.opendataloader_parser": None}):
            result = _route_opendataloader(Path("/tmp/test.pdf"))
        self.assertEqual(result.parse_sources, ["legacy_odl_unavailable"])

    @patch("app.parsing.pdf_router.parse_document")
    def test_odl_failed_result_degrades_to_legacy(self, mock_parse):
        """ODL returns ParseResult(status=failed) when Java is missing — should degrade."""
        from app.parsing.pdf_router import _route_opendataloader
        mock_parse.return_value = _make_parse_result(text="legacy fallback text")
        failed_odl = _make_parse_result(text="", parse_status="failed", parse_sources=["opendataloader"])
        with patch("app.parsing.opendataloader_parser.parse_pdf_with_opendataloader", return_value=failed_odl):
            result = _route_opendataloader(Path("/tmp/test.pdf"))
        self.assertEqual(result.parse_sources, ["legacy_odl_failed"])
        self.assertEqual(result.text, "legacy fallback text")

    @patch("app.parsing.pdf_router.parse_document")
    def test_odl_empty_output_degrades_to_legacy(self, mock_parse):
        """ODL returns success but empty text — should degrade."""
        from app.parsing.pdf_router import _route_opendataloader
        mock_parse.return_value = _make_parse_result(text="legacy fallback text")
        empty_odl = _make_parse_result(text="", parse_status="success", parse_sources=["opendataloader"])
        with patch("app.parsing.opendataloader_parser.parse_pdf_with_opendataloader", return_value=empty_odl):
            result = _route_opendataloader(Path("/tmp/test.pdf"))
        self.assertEqual(result.parse_sources, ["legacy_odl_failed"])

    def test_odl_success_returns_odl_result(self):
        """ODL returns valid text — should use ODL result directly."""
        from app.parsing.pdf_router import _route_opendataloader
        good_odl = _make_parse_result(text="ODL parsed text", parse_status="success", parse_sources=["opendataloader"])
        with patch("app.parsing.opendataloader_parser.parse_pdf_with_opendataloader", return_value=good_odl):
            result = _route_opendataloader(Path("/tmp/test.pdf"))
        self.assertEqual(result.parse_sources, ["opendataloader"])
        self.assertEqual(result.text, "ODL parsed text")


class TestVlmOcrOnPageLimit(unittest.TestCase):
    """Tests for VLM OCR on_page_limit parameter (fail vs truncate)."""

    def _mock_fitz_doc(self, total_pages: int):
        """Create a mock fitz document with given number of pages."""
        mock_doc = MagicMock()
        mock_doc.__len__ = MagicMock(return_value=total_pages)
        pages = []
        for i in range(total_pages):
            mock_page = MagicMock()
            mock_pix = MagicMock()
            mock_pix.tobytes.return_value = b"\x89PNG" + b"\x00" * 100
            mock_page.get_pixmap.return_value = mock_pix
            pages.append(mock_page)
        mock_doc.__getitem__ = MagicMock(side_effect=lambda idx: pages[idx])
        mock_doc.close = MagicMock()
        return mock_doc

    @patch("app.parsing.vlm_ocr.get_settings")
    def test_200_pages_fail_mode_returns_failed(self, mock_settings):
        from app.parsing.vlm_ocr import parse_pdf_with_vlm
        s = MagicMock()
        s.vlm_ocr_max_pages = 50
        mock_settings.return_value = s

        import sys
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = self._mock_fitz_doc(200)
        with patch.dict(sys.modules, {"fitz": mock_fitz}):
            result = parse_pdf_with_vlm(Path("/tmp/test.pdf"), on_page_limit="fail")

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.text, "")
        self.assertEqual(result.total_pages, 200)

    @patch("app.parsing.vlm_ocr._process_pages_async")
    @patch("app.parsing.vlm_ocr.get_settings")
    def test_200_pages_truncate_mode_processes_first_50(self, mock_settings, mock_process):
        from app.parsing.vlm_ocr import parse_pdf_with_vlm
        s = MagicMock()
        s.vlm_ocr_max_pages = 50
        s.vlm_ocr_render_dpi = 150
        s.vlm_ocr_render_max_mb = 5
        s.vlm_ocr_timeout_seconds = 60
        mock_settings.return_value = s

        # Mock async processing to return text for each page
        mock_process.return_value = [
            (i + 1, f"Page {i+1} text", None) for i in range(50)
        ]

        import sys
        mock_fitz = MagicMock()
        mock_doc = self._mock_fitz_doc(200)
        mock_fitz.open.return_value = mock_doc
        with patch.dict(sys.modules, {"fitz": mock_fitz}):
            result = parse_pdf_with_vlm(Path("/tmp/test.pdf"), on_page_limit="truncate")

        self.assertEqual(result.parse_status, "success")
        self.assertIn("Page 1 text", result.text)
        self.assertEqual(result.total_pages, 200)
        self.assertEqual(result.skipped_pages, 150)
        self.assertEqual(result.parse_failed_pages, 0)  # No real failures
        self.assertEqual(len(result.pages), 50)
        self.assertEqual(result.parse_sources, ["vlm_ocr"])

    @patch("app.parsing.vlm_ocr._process_pages_async")
    @patch("app.parsing.vlm_ocr.get_settings")
    def test_30_pages_both_modes_same(self, mock_settings, mock_process):
        from app.parsing.vlm_ocr import parse_pdf_with_vlm
        s = MagicMock()
        s.vlm_ocr_max_pages = 50
        s.vlm_ocr_render_dpi = 150
        s.vlm_ocr_render_max_mb = 5
        s.vlm_ocr_timeout_seconds = 60
        mock_settings.return_value = s

        mock_process.return_value = [(i + 1, f"Page {i+1}", None) for i in range(30)]

        import sys
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = self._mock_fitz_doc(30)
        with patch.dict(sys.modules, {"fitz": mock_fitz}):
            result_fail = parse_pdf_with_vlm(Path("/tmp/test.pdf"), on_page_limit="fail")
            result_trunc = parse_pdf_with_vlm(Path("/tmp/test.pdf"), on_page_limit="truncate")

        self.assertEqual(result_fail.skipped_pages, 0)
        self.assertEqual(result_trunc.skipped_pages, 0)
        self.assertEqual(result_fail.total_pages, 30)
        self.assertEqual(result_trunc.total_pages, 30)


class TestParsePdfNodeAlerts(unittest.TestCase):
    """Tests for parse_pdf node parse failure/warning logic."""

    def _make_state(self, files=None, runtime_options=None):
        return {
            "files": files or [],
            "runtime_options": runtime_options or {},
            "patient_context": {},
            "flags": {"insufficient_info": False, "blocked": False},
        }

    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_all_files_empty_text_writes_error(self, mock_router):
        from app.graph.nodes.parse_pdf import parse_pdf
        mock_router.return_value = _make_parse_result(text="", pages=[], total_pages=5)
        state = self._make_state(files=[{"stored_path": "/tmp/test.pdf"}])
        result = parse_pdf(state)
        self.assertTrue(any("解析失败" in e.get("message", "") for e in result.get("errors", [])))

    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_empty_text_with_manual_notes_still_errors(self, mock_router):
        from app.graph.nodes.parse_pdf import parse_pdf
        mock_router.return_value = _make_parse_result(text="", pages=[], total_pages=5)
        state = self._make_state(files=[{"stored_path": "/tmp/test.pdf"}])
        state["patient_context"] = {"manual_notes": "some notes"}
        result = parse_pdf(state)
        # manual_notes should not mask file parse failure
        self.assertTrue(any("解析失败" in e.get("message", "") for e in result.get("errors", [])))
        # But parsed_text should still contain the manual notes
        self.assertIn("manual_notes", result["parsed_text"])

    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_skipped_pages_writes_warning(self, mock_router):
        from app.graph.nodes.parse_pdf import parse_pdf
        mock_router.return_value = _make_parse_result(
            text="some text", total_pages=200, skipped_pages=150
        )
        state = self._make_state(files=[{"stored_path": "/tmp/test.pdf"}])
        result = parse_pdf(state)
        warnings = result.get("warnings", [])
        self.assertTrue(any("仅解析前" in w.get("message", "") for w in warnings))
        # Should not have errors (non-fatal)
        self.assertFalse(result.get("errors", []))

    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_real_failed_pages_writes_warning(self, mock_router):
        from app.graph.nodes.parse_pdf import parse_pdf
        mock_router.return_value = _make_parse_result(
            text="some text", total_pages=50, parse_failed_pages=5
        )
        state = self._make_state(files=[{"stored_path": "/tmp/test.pdf"}])
        result = parse_pdf(state)
        warnings = result.get("warnings", [])
        self.assertTrue(any("OCR 失败" in w.get("message", "") for w in warnings))
        self.assertFalse(result.get("errors", []))

    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_one_file_failed_in_batch_writes_warning(self, mock_router):
        """One failed file + one successful file → warning names the failed file."""
        from app.graph.nodes.parse_pdf import parse_pdf
        failed = _make_parse_result(text="", pages=[], total_pages=10, parse_status="failed")
        success = _make_parse_result(text="good text", total_pages=5)
        mock_router.side_effect = [failed, success]
        state = self._make_state(files=[
            {"stored_path": "/tmp/bad.pdf", "original_name": "bad.pdf"},
            {"stored_path": "/tmp/good.pdf", "original_name": "good.pdf"},
        ])
        result = parse_pdf(state)
        # Should have warning about bad.pdf, not an error
        warnings = result.get("warnings", [])
        self.assertTrue(any("bad.pdf" in w.get("message", "") for w in warnings))
        # Should NOT have errors (other file succeeded)
        self.assertFalse(result.get("errors", []))
        # parsed_text should contain the good file's text
        self.assertIn("good text", result["parsed_text"])

    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_single_file_failed_writes_error_not_warning(self, mock_router):
        """Single file review that fails → error (all files empty)."""
        from app.graph.nodes.parse_pdf import parse_pdf
        mock_router.return_value = _make_parse_result(text="", pages=[], total_pages=10, parse_status="failed")
        state = self._make_state(files=[{"stored_path": "/tmp/bad.pdf", "original_name": "bad.pdf"}])
        result = parse_pdf(state)
        self.assertTrue(any("解析失败" in e.get("message", "") for e in result.get("errors", [])))
        # Single file: no per-file warning (the error covers it)
        self.assertFalse(result.get("warnings", []))

    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_legacy_normal_no_alerts(self, mock_router):
        from app.graph.nodes.parse_pdf import parse_pdf
        mock_router.return_value = _make_parse_result()
        state = self._make_state(files=[{"stored_path": "/tmp/test.pdf"}])
        result = parse_pdf(state)
        self.assertFalse(result.get("errors", []))
        self.assertFalse(result.get("warnings", []))

    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_strategy_read_from_runtime_options(self, mock_router):
        from app.graph.nodes.parse_pdf import parse_pdf
        mock_router.return_value = _make_parse_result()
        state = self._make_state(
            files=[{"stored_path": "/tmp/test.pdf"}],
            runtime_options={"_parse_strategy": "vlm_ocr"},
        )
        parse_pdf(state)
        call_args = mock_router.call_args
        self.assertEqual(call_args.kwargs["parse_strategy"], "vlm_ocr")

    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_missing_strategy_defaults_to_legacy(self, mock_router):
        from app.graph.nodes.parse_pdf import parse_pdf
        mock_router.return_value = _make_parse_result()
        state = self._make_state(files=[{"stored_path": "/tmp/test.pdf"}])
        parse_pdf(state)
        call_args = mock_router.call_args
        self.assertEqual(call_args.kwargs["parse_strategy"], "legacy")


if __name__ == "__main__":
    unittest.main()
