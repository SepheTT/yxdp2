"""Unit tests for pdf_router and selective VLM OCR layout_parsing integration."""
from __future__ import annotations

import unittest
import os
import sys
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx

_BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.parsing.types import ParseResult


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
    @patch("app.parsing.pdf_router.parse_non_pdf_document")
    def test_non_pdf_uses_non_pdf_parser(self, mock_parse, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_parse.return_value = _make_parse_result()
        result = parse_pdf_routed(Path("/tmp/test.docx"), parse_strategy="vlm_ocr")
        mock_parse.assert_called_once()
        self.assertEqual(result.text, "sample text")

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=False)
    @patch("app.parsing.fast_parser.parse_pdf_fast")
    def test_router_disabled_forces_fast(self, mock_fast, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_fast.return_value = _make_parse_result(parse_sources=["pymupdf"])
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="vlm_ocr")
        mock_fast.assert_called_once_with(Path("/tmp/test.pdf"))
        self.assertEqual(result.parse_sources, ["fast_router_disabled"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    def test_strategy_legacy_is_removed(self, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="legacy")
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["invalid_parse_strategy"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_vlm_ocr")
    def test_strategy_vlm_ocr_enabled(self, mock_vlm, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_vlm.return_value = _make_parse_result(parse_sources=["vlm_ocr"])
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="vlm_ocr")
        mock_vlm.assert_called_once_with(
            Path("/tmp/test.pdf"),
            vlm_page_limit_mode="fail",
            trace_context=None,
            force_all_pages=False,
        )
        self.assertEqual(result.parse_sources, ["vlm_ocr"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_vlm_ocr")
    def test_strategy_vlm_ocr_truncate_mode(self, mock_vlm, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_vlm.return_value = _make_parse_result(parse_sources=["vlm_ocr"])
        result = parse_pdf_routed(
            Path("/tmp/test.pdf"), parse_strategy="vlm_ocr", vlm_page_limit_mode="truncate"
        )
        mock_vlm.assert_called_once_with(
            Path("/tmp/test.pdf"),
            vlm_page_limit_mode="truncate",
            trace_context=None,
            force_all_pages=False,
        )

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_vlm_ocr")
    def test_strategy_force_vlm_ocr_requires_all_pages(self, mock_vlm, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_vlm.return_value = _make_parse_result(parse_sources=["force_vlm_ocr"])

        result = parse_pdf_routed(
            Path("/tmp/test.pdf"), parse_strategy="force_vlm_ocr", vlm_page_limit_mode="truncate"
        )

        mock_vlm.assert_called_once_with(
            Path("/tmp/test.pdf"),
            vlm_page_limit_mode="truncate",
            trace_context=None,
            force_all_pages=True,
        )
        self.assertEqual(result.parse_sources, ["force_vlm_ocr"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_vlm_ocr")
    def test_strategy_mineru_table_first_requires_all_pages(self, mock_vlm, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed

        mock_vlm.return_value = _make_parse_result(parse_sources=["force_vlm_ocr"])
        parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="mineru_table_first")

        mock_vlm.assert_called_once_with(
            Path("/tmp/test.pdf"),
            vlm_page_limit_mode="fail",
            trace_context=None,
            force_all_pages=True,
        )

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=False)
    @patch("app.parsing.fast_parser.parse_pdf_fast")
    def test_force_vlm_ocr_router_disabled_fails_closed(self, mock_fast, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed

        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="force_vlm_ocr")

        mock_fast.assert_not_called()
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["force_vlm_ocr_unavailable"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_vlm_ocr")
    def test_missing_strategy_defaults_to_force_vlm_ocr(self, mock_vlm, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_vlm.return_value = _make_parse_result(parse_sources=["force_vlm_ocr"])

        parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy=None)

        self.assertTrue(mock_vlm.call_args.kwargs["force_all_pages"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.fast_parser.parse_pdf_fast")
    def test_strategy_fast(self, mock_fast, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        mock_fast.return_value = _make_parse_result(parse_sources=["pymupdf"])
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="fast")
        mock_fast.assert_called_once_with(Path("/tmp/test.pdf"))
        self.assertEqual(result.parse_sources, ["pymupdf"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_vlm_ocr")
    def test_removed_opendataloader_fails_closed(self, mock_vlm, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="opendataloader")
        mock_vlm.assert_not_called()
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["invalid_parse_strategy"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    @patch("app.parsing.pdf_router._route_vlm_ocr")
    def test_removed_adaptive_fails_closed(self, mock_vlm, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="adaptive")
        mock_vlm.assert_not_called()
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["invalid_parse_strategy"])

    @patch("app.parsing.pdf_router._is_router_enabled", return_value=True)
    def test_strategy_unknown_fails_closed(self, mock_enabled):
        from app.parsing.pdf_router import parse_pdf_routed
        result = parse_pdf_routed(Path("/tmp/test.pdf"), parse_strategy="unknown_engine")
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_sources, ["invalid_parse_strategy"])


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


class TestVlmOcrLayoutParsing(unittest.TestCase):
    """Tests for OCR adapter layout_parsing integration (_parse_pdf_batch_with_vlm)."""

    def _mock_settings(self, **overrides):
        s = MagicMock()
        s.vlm_ocr_max_pages = overrides.get("max_pages", 100)
        s.vlm_ocr_timeout_seconds = overrides.get("timeout", 180)
        s.vlm_ocr_api_base = overrides.get("api_base", "https://api.example.com/v4")
        s.vlm_ocr_internal_token = overrides.get("internal_token", "internal-token")
        s.vlm_ocr_model = overrides.get("model", "glm-ocr")
        s.vlm_ocr_retry_local_timeout = overrides.get("retry_local_timeout", True)
        return s

    def _mock_fitz_doc(self, total_pages: int):
        mock_doc = MagicMock()
        mock_doc.__len__ = MagicMock(return_value=total_pages)
        mock_doc.close = MagicMock()
        mock_doc.insert_pdf = MagicMock()
        return mock_doc

    def _api_response(self, *, pages=3, md_results="# Title\n\nContent",
                      layout_details=None, status_code=200):
        """Build a mock httpx response for layout_parsing."""
        if layout_details is None and pages > 0:
            layout_details = [
                [{"index": 0, "content": f"Page {i+1} text", "label": "text"}]
                for i in range(pages)
            ]
        body = {
            "id": "test-id",
            "request_id": "req-123",
            "model": "glm-ocr",
            "data_info": {"num_pages": pages},
            "md_results": md_results,
            "layout_details": layout_details,
            "usage": {"total_tokens": 1000},
        }
        resp = MagicMock()
        resp.status_code = status_code
        resp.json.return_value = body
        resp.text = str(body)
        return resp

    def _run_vlm(self, total_pages=3, on_page_limit="fail",
                 response=None, settings_overrides=None,
                 file_size=1024, fitz_open_error=None):
        """Helper that wires up all mocks and calls _parse_pdf_batch_with_vlm."""
        import sys
        from app.parsing.vlm_ocr_parser import _parse_pdf_batch_with_vlm

        s = self._mock_settings(**(settings_overrides or {}))

        mock_fitz = MagicMock()
        if fitz_open_error:
            mock_fitz.open.side_effect = fitz_open_error
        else:
            mock_fitz.open.return_value = self._mock_fitz_doc(total_pages)

        mock_stat = MagicMock()
        mock_stat.st_size = file_size

        mock_client = MagicMock()
        if response is not None:
            mock_client.__enter__ = MagicMock(return_value=mock_client)
            mock_client.__exit__ = MagicMock(return_value=False)
            mock_client.post.return_value = response

        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=s), \
             patch.dict(sys.modules, {"fitz": mock_fitz}), \
             patch("app.parsing.vlm_ocr_parser.httpx.Client", return_value=mock_client), \
             patch("pathlib.Path.stat", return_value=mock_stat), \
             patch("pathlib.Path.read_bytes", return_value=b"%PDF-1.4 fake"):
            result = _parse_pdf_batch_with_vlm(Path("/tmp/test.pdf"), on_page_limit=on_page_limit)

        return result, mock_client

    # --- Basic success ---

    def test_normal_3_page_success(self):
        resp = self._api_response(pages=3)
        result, client = self._run_vlm(total_pages=3, response=resp)
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.total_pages, 3)
        self.assertEqual(result.ocr_pages, 3)
        self.assertEqual(len(result.pages), 3)
        self.assertEqual(result.skipped_pages, 0)
        self.assertEqual(result.parse_failed_pages, 0)
        self.assertEqual(result.parse_sources, ["vlm_ocr"])
        # Verify text/pages consistency
        expected_text = "\n\n".join(p["text"] for p in result.pages)
        self.assertEqual(result.text, expected_text)

    def test_page_numbers_are_1_indexed(self):
        resp = self._api_response(pages=3)
        result, _ = self._run_vlm(total_pages=3, response=resp)
        page_nos = [p["page_no"] for p in result.pages]
        self.assertEqual(page_nos, [1, 2, 3])

    def test_request_body_has_correct_model_and_base64(self):
        resp = self._api_response(pages=1)
        result, client = self._run_vlm(total_pages=1, response=resp)
        call_args = client.post.call_args
        payload = call_args.kwargs.get("json") or call_args[1].get("json")
        self.assertEqual(payload["model"], "glm-ocr")
        self.assertTrue(payload["file"].startswith("data:application/pdf;base64,"))

    def test_request_uses_internal_token_and_trace_context(self):
        resp = self._api_response(pages=1)
        import sys
        from app.parsing.vlm_ocr_parser import _parse_pdf_batch_with_vlm

        s = self._mock_settings()
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = self._mock_fitz_doc(1)
        mock_stat = MagicMock()
        mock_stat.st_size = 1024
        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.post.return_value = resp

        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=s), \
             patch.dict(sys.modules, {"fitz": mock_fitz}), \
             patch("app.parsing.vlm_ocr_parser.httpx.Client", return_value=mock_client), \
             patch("pathlib.Path.stat", return_value=mock_stat), \
             patch("pathlib.Path.read_bytes", return_value=b"%PDF-1.4 fake"):
            _parse_pdf_batch_with_vlm(
                Path("/tmp/test.pdf"),
                trace_context={"run_id": "run-1", "selected_skill_ids": ["s1", "s2"]},
            )

        headers = mock_client.post.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer internal-token")
        self.assertIn('"run_id":"run-1"', headers["X-Trace-Context"])
        self.assertIn('"selected_skill_ids":["s1","s2"]', headers["X-Trace-Context"])

    def test_trace_context_header_filters_sensitive_keys(self):
        from app.parsing.vlm_ocr_parser import _trace_context_header

        header = _trace_context_header(
            {
                "run_id": "run-1",
                "api_key": "vendor-secret",
                "adapter_token": "internal-secret",
                "password": "hidden",
                "selected_skill_ids": ["s1"],
            }
        )

        self.assertIsNotNone(header)
        self.assertIn('"run_id":"run-1"', header)
        self.assertIn('"selected_skill_ids":["s1"]', header)
        self.assertNotIn("vendor-secret", header)
        self.assertNotIn("internal-secret", header)
        self.assertNotIn("hidden", header)

    def test_trace_context_header_drops_oversized_payload(self):
        from app.parsing.vlm_ocr_parser import _trace_context_header

        header = _trace_context_header({"selected_skill_ids": [f"skill-{idx:04d}" for idx in range(500)]})

        self.assertIsNone(header)

    # --- Page limit: fail mode ---

    def test_200_pages_fail_mode_returns_failed(self):
        result, client = self._run_vlm(
            total_pages=200,
            on_page_limit="fail",
            settings_overrides={"max_pages": 50},
        )
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.total_pages, 200)
        self.assertEqual(result.text, "")
        # Should NOT have called the API
        client.post.assert_not_called()

    # --- Page limit: truncate mode ---

    def test_200_pages_truncate_mode_correct_counts(self):
        resp = self._api_response(pages=50)
        result, _ = self._run_vlm(
            total_pages=200,
            on_page_limit="truncate",
            response=resp,
            settings_overrides={"max_pages": 50},
        )
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.total_pages, 200)
        self.assertEqual(result.ocr_pages, 50)
        self.assertEqual(result.skipped_pages, 150)
        self.assertEqual(len(result.pages), 50)

    def test_30_pages_under_limit_both_modes_same(self):
        resp = self._api_response(pages=30)
        result_fail, _ = self._run_vlm(
            total_pages=30, on_page_limit="fail", response=resp,
            settings_overrides={"max_pages": 50},
        )
        result_trunc, _ = self._run_vlm(
            total_pages=30, on_page_limit="truncate", response=resp,
            settings_overrides={"max_pages": 50},
        )
        self.assertEqual(result_fail.skipped_pages, 0)
        self.assertEqual(result_trunc.skipped_pages, 0)
        self.assertEqual(result_fail.total_pages, 30)
        self.assertEqual(result_trunc.total_pages, 30)

    # --- File size ---

    def test_file_too_large_returns_failed_no_api_call(self):
        result, client = self._run_vlm(
            total_pages=5,
            file_size=60 * 1024 * 1024,  # 60MB > 50MB limit
        )
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.total_pages, 5)
        client.post.assert_not_called()

    # --- PDF open failure ---

    def test_pdf_open_failure_returns_failed(self):
        result, client = self._run_vlm(
            fitz_open_error=RuntimeError("corrupted PDF"),
        )
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.total_pages, 0)
        client.post.assert_not_called()

    # --- HTTP errors ---

    def test_4xx_returns_failed(self):
        resp = self._api_response(status_code=400)
        resp.text = "Bad Request"
        result, _ = self._run_vlm(total_pages=3, response=resp)
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.total_pages, 3)

    def test_5xx_returns_failed(self):
        resp = self._api_response(status_code=500)
        result, _ = self._run_vlm(total_pages=3, response=resp)
        self.assertEqual(result.parse_status, "failed")

    def test_502_retries_then_succeeds(self):
        import sys
        from app.parsing.vlm_ocr_parser import _parse_pdf_batch_with_vlm

        s = self._mock_settings()
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = self._mock_fitz_doc(3)
        mock_stat = MagicMock()
        mock_stat.st_size = 1024
        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.post.side_effect = [
            self._api_response(status_code=502),
            self._api_response(pages=3),
        ]

        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=s), \
             patch.dict(sys.modules, {"fitz": mock_fitz}), \
             patch("app.parsing.vlm_ocr_parser.httpx.Client", return_value=mock_client), \
             patch("app.parsing.vlm_ocr_parser.time.sleep") as mock_sleep, \
             patch("pathlib.Path.stat", return_value=mock_stat), \
             patch("pathlib.Path.read_bytes", return_value=b"%PDF"):
            result = _parse_pdf_batch_with_vlm(Path("/tmp/test.pdf"))

        self.assertEqual(result.parse_status, "success")
        self.assertEqual(mock_client.post.call_count, 2)
        mock_sleep.assert_called_once()

    def test_timeout_returns_failed(self):
        import sys
        from app.parsing.vlm_ocr_parser import _parse_pdf_batch_with_vlm

        s = self._mock_settings()
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = self._mock_fitz_doc(3)

        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.post.side_effect = httpx.TimeoutException("timeout")

        mock_stat = MagicMock()
        mock_stat.st_size = 1024

        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=s), \
             patch.dict(sys.modules, {"fitz": mock_fitz}), \
             patch("app.parsing.vlm_ocr_parser.httpx.Client", return_value=mock_client), \
             patch("app.parsing.vlm_ocr_parser.time.sleep"), \
             patch("pathlib.Path.stat", return_value=mock_stat), \
             patch("pathlib.Path.read_bytes", return_value=b"%PDF"):
            result = _parse_pdf_batch_with_vlm(Path("/tmp/test.pdf"))

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(mock_client.post.call_count, 4)

    def test_timeout_retry_can_be_disabled(self):
        import sys
        from app.parsing.vlm_ocr_parser import _parse_pdf_batch_with_vlm

        s = self._mock_settings(retry_local_timeout=False)
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = self._mock_fitz_doc(3)

        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        mock_client.post.side_effect = httpx.TimeoutException("timeout")

        mock_stat = MagicMock()
        mock_stat.st_size = 1024

        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=s), \
             patch.dict(sys.modules, {"fitz": mock_fitz}), \
             patch("app.parsing.vlm_ocr_parser.httpx.Client", return_value=mock_client), \
             patch("app.parsing.vlm_ocr_parser.time.sleep") as mock_sleep, \
             patch("pathlib.Path.stat", return_value=mock_stat), \
             patch("pathlib.Path.read_bytes", return_value=b"%PDF"):
            result = _parse_pdf_batch_with_vlm(Path("/tmp/test.pdf"))

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(mock_client.post.call_count, 1)
        mock_sleep.assert_not_called()

    def test_structured_backend_timeout_504_does_not_retry(self):
        import sys
        from app.parsing.vlm_ocr_parser import _parse_pdf_batch_with_vlm

        s = self._mock_settings()
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = self._mock_fitz_doc(3)
        mock_stat = MagicMock()
        mock_stat.st_size = 1024
        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        response = self._api_response(status_code=504)
        response.json.return_value = {
            "error": {"type": "backend_timeout", "message": "MinerU timed out", "retryable": False}
        }
        response.text = json.dumps(response.json.return_value)
        mock_client.post.return_value = response

        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=s), \
             patch.dict(sys.modules, {"fitz": mock_fitz}), \
             patch("app.parsing.vlm_ocr_parser.httpx.Client", return_value=mock_client), \
             patch("app.parsing.vlm_ocr_parser.time.sleep") as mock_sleep, \
             patch("pathlib.Path.stat", return_value=mock_stat), \
             patch("pathlib.Path.read_bytes", return_value=b"%PDF"):
            result = _parse_pdf_batch_with_vlm(Path("/tmp/test.pdf"))

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(mock_client.post.call_count, 1)
        mock_sleep.assert_not_called()

    def test_post_submission_502_retryable_false_does_not_retry(self):
        import sys
        from app.parsing.vlm_ocr_parser import _parse_pdf_batch_with_vlm

        s = self._mock_settings()
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = self._mock_fitz_doc(3)
        mock_stat = MagicMock()
        mock_stat.st_size = 1024
        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        response = self._api_response(status_code=502)
        response.json.return_value = {
            "error": {"type": "backend_invalid_zip", "message": "MinerU returned invalid zip", "retryable": False}
        }
        response.text = json.dumps(response.json.return_value)
        mock_client.post.return_value = response

        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=s), \
             patch.dict(sys.modules, {"fitz": mock_fitz}), \
             patch("app.parsing.vlm_ocr_parser.httpx.Client", return_value=mock_client), \
             patch("app.parsing.vlm_ocr_parser.time.sleep") as mock_sleep, \
             patch("pathlib.Path.stat", return_value=mock_stat), \
             patch("pathlib.Path.read_bytes", return_value=b"%PDF"):
            result = _parse_pdf_batch_with_vlm(Path("/tmp/test.pdf"))

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(mock_client.post.call_count, 1)
        mock_sleep.assert_not_called()

    def test_backend_timeout_504_without_retryable_false_still_retries(self):
        import sys
        from app.parsing.vlm_ocr_parser import _parse_pdf_batch_with_vlm

        s = self._mock_settings()
        mock_fitz = MagicMock()
        mock_fitz.open.return_value = self._mock_fitz_doc(3)
        mock_stat = MagicMock()
        mock_stat.st_size = 1024
        mock_client = MagicMock()
        mock_client.__enter__ = MagicMock(return_value=mock_client)
        mock_client.__exit__ = MagicMock(return_value=False)
        response = self._api_response(status_code=504)
        response.json.return_value = {
            "error": {"type": "backend_timeout", "message": "legacy provider timed out"}
        }
        response.text = json.dumps(response.json.return_value)
        mock_client.post.return_value = response

        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=s), \
             patch.dict(sys.modules, {"fitz": mock_fitz}), \
             patch("app.parsing.vlm_ocr_parser.httpx.Client", return_value=mock_client), \
             patch("app.parsing.vlm_ocr_parser.time.sleep") as mock_sleep, \
             patch("pathlib.Path.stat", return_value=mock_stat), \
             patch("pathlib.Path.read_bytes", return_value=b"%PDF"):
            result = _parse_pdf_batch_with_vlm(Path("/tmp/test.pdf"))

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(mock_client.post.call_count, 4)
        self.assertEqual(mock_sleep.call_count, 3)

    # --- Response parsing edge cases ---

    def test_empty_md_results_returns_failed(self):
        resp = self._api_response(pages=3, md_results="")
        result, _ = self._run_vlm(total_pages=3, response=resp)
        self.assertEqual(result.parse_status, "failed")

    def test_missing_md_results_returns_failed(self):
        resp = self._api_response(pages=3)
        body = resp.json.return_value
        del body["md_results"]
        result, _ = self._run_vlm(total_pages=3, response=resp)
        self.assertEqual(result.parse_status, "failed")

    def test_single_page_no_layout_details_uses_md_results(self):
        """Single-page PDF with missing layout_details → fallback to md_results."""
        resp = self._api_response(pages=1, md_results="Fallback text")
        body = resp.json.return_value
        body["layout_details"] = None
        result, _ = self._run_vlm(total_pages=1, response=resp)
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.text, "Fallback text")
        self.assertEqual(len(result.pages), 1)
        self.assertEqual(result.pages[0]["page_no"], 1)

    def test_multi_page_no_layout_details_returns_failed(self):
        """Multi-page PDF with missing layout_details → must fail."""
        resp = self._api_response(pages=5, md_results="Some text")
        body = resp.json.return_value
        body["layout_details"] = None
        result, _ = self._run_vlm(total_pages=5, response=resp)
        self.assertEqual(result.parse_status, "failed")

    def test_layout_details_page_count_mismatch_returns_failed(self):
        """layout_details has 2 pages but PDF has 5 → fail."""
        resp = self._api_response(pages=5, md_results="Text")
        body = resp.json.return_value
        body["layout_details"] = [
            [{"index": 0, "content": "p1"}],
            [{"index": 0, "content": "p2"}],
        ]
        result, _ = self._run_vlm(total_pages=5, response=resp)
        self.assertEqual(result.parse_status, "failed")

    def test_data_info_num_pages_mismatch_does_not_override_local(self):
        """data_info.num_pages differs from local → warning only, local wins."""
        resp = self._api_response(pages=3)
        body = resp.json.return_value
        body["data_info"]["num_pages"] = 99  # disagrees with local 3 pages
        result, _ = self._run_vlm(total_pages=3, response=resp)
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.ocr_pages, 3)  # local count wins

    # --- layout_details element handling ---

    def test_layout_elements_sorted_by_index(self):
        """Elements out of order in layout_details → sorted by index."""
        resp = self._api_response(pages=1)
        body = resp.json.return_value
        body["layout_details"] = [[
            {"index": 2, "content": "Third", "label": "text"},
            {"index": 0, "content": "First", "label": "text"},
            {"index": 1, "content": "Second", "label": "text"},
        ]]
        result, _ = self._run_vlm(total_pages=1, response=resp)
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.pages[0]["text"], "First\n\nSecond\n\nThird")

    def test_empty_content_elements_skipped(self):
        """Elements with empty or whitespace content → skipped."""
        resp = self._api_response(pages=1)
        body = resp.json.return_value
        body["layout_details"] = [[
            {"index": 0, "content": "Real content", "label": "text"},
            {"index": 1, "content": "", "label": "text"},
            {"index": 2, "content": "   ", "label": "text"},
            {"index": 3, "content": "More content", "label": "text"},
        ]]
        result, _ = self._run_vlm(total_pages=1, response=resp)
        self.assertEqual(result.pages[0]["text"], "Real content\n\nMore content")

    def test_json_parse_error_returns_failed(self):
        resp = MagicMock()
        resp.status_code = 200
        resp.json.side_effect = ValueError("invalid json")
        result, _ = self._run_vlm(total_pages=3, response=resp)
        self.assertEqual(result.parse_status, "failed")

    def test_malformed_elements_in_layout_details_skipped(self):
        """Non-dict, null content, or missing content entries → skipped gracefully."""
        resp = self._api_response(pages=1)
        body = resp.json.return_value
        body["layout_details"] = [[
            {"index": 0, "content": "Good", "label": "text"},
            None,                                       # stray null
            "unexpected string",                        # scalar
            {"index": 2, "content": None, "label": "x"},  # null content
            {"index": 3, "label": "text"},              # missing content key
            {"index": 4, "content": 42, "label": "x"},  # non-string content
            {"index": 5, "content": "Also good", "label": "text"},
        ]]
        result, _ = self._run_vlm(total_pages=1, response=resp)
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.pages[0]["text"], "Good\n\nAlso good")


class TestSelectiveVlmOcrParser(unittest.TestCase):
    """Tests for the public selective OCR parser."""

    def setUp(self):
        serial = patch("app.parsing.vlm_ocr_parser._batch_concurrency", return_value=1)
        serial.start()
        self.addCleanup(serial.stop)

    def _settings(self, *, max_pages=100, enabled=True, internal_token="internal-token"):
        s = MagicMock()
        s.vlm_ocr_enabled = enabled
        s.vlm_ocr_internal_token = internal_token
        s.vlm_ocr_max_pages = max_pages
        s.vlm_ocr_timeout_seconds = 180
        s.vlm_ocr_api_base = "https://api.example.com/v4"
        s.vlm_ocr_model = "glm-ocr"
        return s

    def _page(self, text: str, *, images: bool = False, drawings: bool = False):
        page = MagicMock()
        if text:
            page.get_text.return_value = [(0, 0, 100, 100, text, 0, 0)]
        else:
            page.get_text.return_value = []
        page.get_images.return_value = [("image",)] if images else []
        page.get_drawings.return_value = [{"type": "s"}] if drawings else []
        rect = MagicMock()
        rect.width = 100
        rect.height = 100
        page.rect = rect
        return page

    def _fitz_module(self, pages):
        doc = MagicMock()
        doc.__len__ = MagicMock(return_value=len(pages))
        doc.__getitem__.side_effect = lambda idx: pages[idx]
        doc.close = MagicMock()
        fitz = MagicMock()
        fitz.open.return_value = doc
        return fitz

    def test_text_layer_pages_do_not_call_ocr(self):
        import sys
        from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

        pages = [
            self._page("第一页已有足够文本" * 8),
            self._page("第二页也有足够文本" * 8),
        ]
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings()), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch") as mock_ocr:
            result = parse_pdf_with_vlm(Path("/tmp/text.pdf"))

        mock_ocr.assert_not_called()
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.ocr_pages, 0)
        self.assertEqual([page["source"] for page in result.pages], ["pymupdf", "pymupdf"])

    def test_selective_ocr_preserves_original_page_number(self):
        import sys
        from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

        pages = [
            self._page("第一页已有足够文本" * 8),
            self._page("", images=True),
            self._page("第三页已有足够文本" * 8),
        ]
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings()), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch", return_value=["第二页 OCR 文本"]) as mock_ocr:
            result = parse_pdf_with_vlm(Path("/tmp/mixed.pdf"))

        self.assertEqual(mock_ocr.call_args.args[1], [1])
        self.assertEqual([page["page_no"] for page in result.pages], [1, 2, 3])
        self.assertEqual(result.pages[1]["text"], "第二页 OCR 文本")
        self.assertEqual(result.pages[1]["source"], "vlm_ocr")
        self.assertEqual(result.text, "\n\n".join(page["text"] for page in result.pages if page["text"]))

    def test_truncate_marks_extra_ocr_pages_failed(self):
        import sys
        from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

        pages = [self._page("", images=True), self._page("", images=True), self._page("", images=True)]
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings(max_pages=1)), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch", return_value=["第一页 OCR 文本"]):
            result = parse_pdf_with_vlm(Path("/tmp/scanned.pdf"), on_page_limit="truncate")

        self.assertEqual(result.skipped_pages, 2)
        self.assertEqual(result.parse_failed_pages, 0)
        self.assertEqual(result.ocr_pages, 1)
        self.assertEqual([page["source"] for page in result.pages], ["vlm_ocr", "ocr_failed", "ocr_failed"])

    def test_selective_ocr_skips_blank_non_raster_pages(self):
        import sys
        from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

        pages = [self._page("封面", drawings=True), self._page(""), self._page("章节", drawings=True)]
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings()), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch") as mock_ocr:
            result = parse_pdf_with_vlm(Path("/tmp/text-only.pdf"))

        mock_ocr.assert_not_called()
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.ocr_pages, 0)
        self.assertEqual([page["source"] for page in result.pages], ["pymupdf", "pymupdf", "pymupdf"])

    def test_force_vlm_ocr_calls_ocr_for_text_layer_pages(self):
        import sys
        from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

        pages = [
            self._page("第一页已有足够文本" * 8),
            self._page("第二页也有足够文本" * 8),
        ]
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings()), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch", return_value=["第一页 OCR 文本", "第二页 OCR 文本"]) as mock_ocr:
            result = parse_pdf_with_vlm(Path("/tmp/text.pdf"), force_all_pages=True)

        self.assertEqual(mock_ocr.call_args.args[1], [0, 1])
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.ocr_pages, 2)
        self.assertEqual(result.parse_sources, ["force_vlm_ocr"])
        self.assertEqual([page["source"] for page in result.pages], ["vlm_ocr", "vlm_ocr"])

    def test_force_vlm_ocr_preserves_and_remaps_batch_structured_content(self):
        import sys
        from app.parsing.vlm_ocr_parser import _OcrBatchOutput, parse_pdf_with_vlm

        pages = [self._page(""), self._page("")]
        structured = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": []}],
            "tables": [{"item_id": "table-1", "page_idx": 0, "order_index": 1, "content": {"html": "<table/>"}}],
            "pagination_mode": "content_list_fallback",
            "fallback_reason": "ordered_coverage_below_threshold",
            "pagination_trusted": False,
        }
        output = _OcrBatchOutput(["第一页 OCR 文本", "第二页 OCR 文本"], structured)
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings()), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch", return_value=output):
            result = parse_pdf_with_vlm(Path("/tmp/text.pdf"), force_all_pages=True)

        self.assertEqual(result.metadata["structured_content"]["table_count"], 1)
        self.assertEqual(result.metadata["structured_content"]["tables"][0]["page_idx"], 0)
        self.assertEqual(result.metadata["structured_content"]["tables"][0]["page_idx_source"], "batch_remap")
        self.assertFalse(result.metadata["structured_content"]["pagination_trusted"])
        self.assertEqual(
            result.metadata["structured_content"]["fallback_reasons"],
            ["ordered_coverage_below_threshold"],
        )

    def test_malformed_structured_page_index_does_not_crash_ocr_text_parse(self):
        import sys
        from app.parsing.vlm_ocr_parser import _OcrBatchOutput, parse_pdf_with_vlm

        pages = [self._page("")]
        malformed = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": "not-an-index", "items": []}],
            "tables": [],
        }
        output = _OcrBatchOutput(["OCR 正文"], malformed)
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings()), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch", return_value=output):
            result = parse_pdf_with_vlm(Path("/tmp/text.pdf"), force_all_pages=True)

        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.pages[0]["text"], "OCR 正文")
        self.assertFalse((result.metadata or {}).get("structured_content"))

    def test_structured_table_contract_detects_empty_item_on_mixed_page(self):
        from app.parsing.vlm_ocr_parser import _structured_table_contract

        full = {
            "item_id": "full",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>阿莫西林</td></tr></table>"},
        }
        empty = {
            "item_id": "empty",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table></table>"},
        }
        contract = _structured_table_contract(
            {
                "pages": [{"page_idx": 0, "items": [full, empty]}],
                "tables": [full, empty],
            }
        )

        self.assertFalse(contract["valid"])
        self.assertEqual(contract["suspect_item_count"], 1)
        self.assertEqual(contract["table_pages"], [0])

    def test_structured_table_contract_rejects_balanced_duplicate_identities(self):
        from app.parsing.vlm_ocr_parser import _structured_table_contract

        table = {
            "item_id": "duplicate",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>阿莫西林</td></tr></table>"},
        }
        contract = _structured_table_contract(
            {
                "pages": [{"page_idx": 0, "items": [table, dict(table)]}],
                "tables": [table, dict(table)],
            }
        )

        self.assertFalse(contract["valid"])
        self.assertEqual(contract["suspect_item_count"], 2)

    def test_structured_table_contract_rejects_page_top_content_divergence(self):
        from app.parsing.vlm_ocr_parser import _structured_table_contract

        page_table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>第一页内容</td></tr></table>"},
        }
        top_level_table = {
            **page_table,
            "content": {"html": "<table><tr><td>错误供体内容</td></tr></table>"},
        }

        contract = _structured_table_contract(
            {
                "pages": [{"page_idx": 0, "items": [page_table]}],
                "tables": [top_level_table],
            }
        )

        self.assertFalse(contract["valid"])
        self.assertEqual(contract["content_mismatch_count"], 1)
        self.assertEqual(contract["suspect_item_count"], 1)

    def test_structured_table_contract_rejects_empty_page_item_with_full_top_level_table(self):
        from app.parsing.vlm_ocr_parser import _structured_table_contract

        page_table = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table></table>"},
        }
        top_level_table = {
            **page_table,
            "content": {"html": "<table><tr><td>完整内容</td></tr></table>"},
        }

        contract = _structured_table_contract(
            {
                "pages": [{"page_idx": 0, "items": [page_table]}],
                "tables": [top_level_table],
            }
        )

        self.assertFalse(contract["valid"])
        self.assertEqual(contract["suspect_item_count"], 1)

    def test_structured_table_contract_does_not_infer_table_from_code_or_numbered_prose(self):
        from app.parsing.vlm_ocr_parser import _structured_table_contract

        items = [
            {
                "item_id": "paragraph-1",
                "type": "paragraph",
                "page_idx": 0,
                "bbox": [120.0, 180.0, 900.0, 880.0],
                "content": {"text": "1 安装依赖\n2 运行服务\n3 检查日志"},
            },
            {
                "item_id": "code-1",
                "type": "code",
                "page_idx": 0,
                "bbox": [120.0, 180.0, 900.0, 880.0],
                "content": {"text": "def one(): pass\ndef two(): pass\ndef three(): pass"},
            },
            {
                "item_id": "code-2",
                "type": "code",
                "page_idx": 0,
                "content": {"text": "mask = READ | WRITE | EXEC"},
            },
        ]

        for item in items:
            with self.subTest(item_type=item["type"]):
                contract = _structured_table_contract(
                    {
                        "pages": [{"page_idx": 0, "items": [item]}],
                        "tables": [],
                    }
                )

                self.assertTrue(contract["valid"])
                self.assertEqual(contract["missing_candidate_pages"], [])
                self.assertEqual(contract["table_pages"], [])

    def test_structured_table_contract_requires_standard_markdown_table_syntax(self):
        from app.parsing.vlm_ocr_parser import _structured_table_contract

        item = {
            "item_id": "paragraph-1",
            "type": "paragraph",
            "page_idx": 0,
            "content": {
                "markdown": "| 名称 | 剂型 |\n| --- | --- |\n| 青霉素 | 注射剂 |"
            },
        }

        contract = _structured_table_contract(
            {
                "pages": [{"page_idx": 0, "items": [item]}],
                "tables": [],
            }
        )

        self.assertFalse(contract["valid"])
        self.assertEqual(contract["missing_candidate_pages"], [0])

    def test_structured_table_repair_does_not_retry_unmarked_no_table_content(self):
        from app.parsing.vlm_ocr_parser import _repair_provider_structured_output

        code = {
            "item_id": "code-1",
            "type": "code",
            "page_idx": 0,
            "bbox": [120.0, 180.0, 900.0, 880.0],
            "content": {"text": "def one(): pass\ndef two(): pass\ndef three(): pass"},
        }
        original = {
            "pages": [{"page_idx": 0, "items": [code]}],
            "tables": [],
        }

        with patch("app.parsing.vlm_ocr_parser._write_ocr_batch_pdf"), patch(
            "app.parsing.vlm_ocr_parser._native_table_candidate_local_pages",
            return_value=set(),
        ), patch("app.parsing.vlm_ocr_parser._ocr_prepared_batch") as retry:
            output = _repair_provider_structured_output(
                doc=MagicMock(),
                page_indices=[5],
                original_path=Path("/tmp/source.pdf"),
                texts=[code["content"]["text"]],
                structured_content=original,
                trace_context=None,
            )

        retry.assert_not_called()
        self.assertEqual(output.structured_content["table_candidate_pages"], [])
        self.assertNotIn("pagination_trusted", output.structured_content)

    def test_structured_table_repair_recovers_native_candidate_degraded_to_paragraph(self):
        from app.parsing.vlm_ocr_parser import _OcrBatchOutput, _repair_provider_structured_output

        paragraph = {
            "item_id": "paragraph-1",
            "type": "paragraph",
            "page_idx": 0,
            "content": {"text": "序号 品种名称 剂型"},
        }
        repaired_table = {
            "item_id": "mineru_p1_i1",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>青霉素</td></tr></table>"},
        }
        single_page = _OcrBatchOutput(
            texts=["青霉素"],
            structured_content={
                "pages": [{"page_idx": 0, "items": [repaired_table]}],
                "tables": [repaired_table],
            },
        )

        with patch("app.parsing.vlm_ocr_parser._write_ocr_batch_pdf"), patch(
            "app.parsing.vlm_ocr_parser._native_table_candidate_local_pages",
            return_value={0},
        ), patch(
            "app.parsing.vlm_ocr_parser._ocr_prepared_batch",
            return_value=single_page,
        ) as retry:
            repaired = _repair_provider_structured_output(
                doc=MagicMock(),
                page_indices=[5],
                original_path=Path("/tmp/source.pdf"),
                texts=["序号 品种名称 剂型"],
                structured_content={
                    "pages": [{"page_idx": 0, "items": [paragraph]}],
                    "tables": [],
                },
                trace_context=None,
            )

        self.assertEqual(repaired.structured_content["table_candidate_pages"], [0])
        self.assertEqual(len(repaired.structured_content["tables"]), 1)
        self.assertTrue(repaired.structured_content["structured_repair_events"][0]["success"])
        retry.assert_called_once()
        self.assertTrue(retry.call_args.kwargs["request_slot_reserved"])

    def test_structured_table_repair_replaces_all_declared_table_pages_atomically(self):
        from app.parsing.vlm_ocr_parser import (
            _OcrBatchOutput,
            _repair_provider_structured_output,
            _structured_table_contract,
        )

        original_full = {
            "item_id": "table-0",
            "type": "table",
            "page_idx": 0,
            "order_index": 1,
            "content": {"html": "<table><tr><td>旧第一页</td></tr></table>"},
        }
        original_empty = {
            "item_id": "table-1",
            "type": "table",
            "page_idx": 1,
            "order_index": 1,
            "content": {"html": "<table></table>"},
        }
        original = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [
                {"page_idx": 0, "items": [original_full]},
                {"page_idx": 1, "items": [original_empty]},
            ],
            "tables": [original_full, original_empty],
        }

        def single_page_output(text: str) -> _OcrBatchOutput:
            table = {
                "item_id": "mineru_p1_i1",
                "type": "table",
                "page_idx": 0,
                "order_index": 1,
                "content": {"html": f"<table><tr><td>{text}</td></tr></table>"},
            }
            return _OcrBatchOutput(
                texts=[text],
                structured_content={
                    "schema_version": "mineru_structured_content/v1",
                    "pages": [{"page_idx": 0, "items": [table]}],
                    "tables": [table],
                },
            )

        with patch("app.parsing.vlm_ocr_parser._write_ocr_batch_pdf"), patch(
            "app.parsing.vlm_ocr_parser._ocr_prepared_batch",
            side_effect=lambda path, *args, **kwargs: [single_page_output("新第一页"), single_page_output("新第二页")][int(path.stem)],
        ) as retry:
            repaired = _repair_provider_structured_output(
                doc=MagicMock(),
                page_indices=[5, 6],
                original_path=Path("/tmp/source.pdf"),
                texts=["旧第一页", "旧第二页"],
                structured_content=original,
                trace_context={"run_id": "run-1"},
            )

        self.assertEqual(repaired.texts, ["新第一页", "新第二页"])
        self.assertTrue(_structured_table_contract(repaired.structured_content)["valid"])
        self.assertEqual(
            [table["item_id"] for table in repaired.structured_content["tables"]],
            ["single-page:0:mineru_p1_i1", "single-page:1:mineru_p1_i1"],
        )
        event = repaired.structured_content["structured_repair_events"][0]
        self.assertEqual(event["page_numbers"], [0, 1])
        self.assertEqual(event["retry_page_count"], 2)
        self.assertEqual(event["repair_http_attempt_limit"], 8)
        self.assertTrue(event["success"])
        self.assertEqual(retry.call_count, 2)
        self.assertTrue(all(call.kwargs["request_slot_reserved"] is True for call in retry.call_args_list))

    def test_structured_table_repair_discards_partial_results_when_one_retry_fails(self):
        from app.parsing.vlm_ocr_parser import _OcrBatchOutput, _repair_provider_structured_output

        tables = [
            {
                "item_id": f"table-{page_idx}",
                "type": "table",
                "page_idx": page_idx,
                "order_index": 1,
                "content": {
                    "html": (
                        "<table><tr><td>旧内容</td></tr></table>"
                        if page_idx == 0
                        else "<table></table>"
                    )
                },
            }
            for page_idx in range(2)
        ]
        original = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [
                {"page_idx": page_idx, "items": [tables[page_idx]]}
                for page_idx in range(2)
            ],
            "tables": tables,
        }
        successful_table = {
            "item_id": "retry-table",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table><tr><td>新内容</td></tr></table>"},
        }
        successful = _OcrBatchOutput(
            texts=["新内容"],
            structured_content={
                "pages": [{"page_idx": 0, "items": [successful_table]}],
                "tables": [successful_table],
            },
        )
        failed_table = {
            "item_id": "retry-table",
            "type": "table",
            "page_idx": 0,
            "content": {"html": "<table></table>"},
        }
        failed = _OcrBatchOutput(
            texts=[""],
            structured_content={
                "pages": [{"page_idx": 0, "items": [failed_table]}],
                "tables": [failed_table],
            },
        )

        with patch("app.parsing.vlm_ocr_parser._write_ocr_batch_pdf"), patch("app.parsing.vlm_ocr_parser._ocr_prepared_batch", side_effect=lambda path, *args, **kwargs: [successful, failed][int(path.stem)]):
            repaired = _repair_provider_structured_output(
                doc=MagicMock(),
                page_indices=[5, 6],
                original_path=Path("/tmp/source.pdf"),
                texts=["旧第一页", "旧第二页"],
                structured_content=original,
                trace_context=None,
            )

        self.assertEqual(repaired.texts, ["旧第一页", "旧第二页"])
        self.assertEqual(repaired.structured_content["tables"], tables)
        self.assertNotIn("pagination_trusted", repaired.structured_content)
        event = repaired.structured_content["structured_repair_events"][0]
        self.assertFalse(event["success"])
        self.assertEqual(event["page_numbers"], [0, 1])

    def test_structured_repair_events_remap_with_batch_page_indexes(self):
        from app.parsing.vlm_ocr_parser import _remap_structured_content

        remapped = _remap_structured_content(
            {
                "pages": [
                    {"page_idx": 0, "items": []},
                    {"page_idx": 1, "items": []},
                ],
                "tables": [],
                "table_candidate_pages": [0, 1],
                "structured_repair_events": [
                    {"page_numbers": [0, 1], "retry_page_count": 2, "success": True}
                ],
            },
            [7, 9],
        )

        self.assertEqual(remapped["structured_repair_events"][0]["page_numbers"], [7, 9])
        self.assertEqual(remapped["table_candidate_pages"], [7, 9])

    def test_recursive_structured_merge_uses_physical_page_count_for_sparse_second_half(self):
        from app.parsing.vlm_ocr_parser import _merge_batch_structured_content

        first = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": []}],
            "tables": [],
        }
        second = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 1, "items": []}],
            "tables": [],
            "table_candidate_pages": [1],
        }

        merged = _merge_batch_structured_content(
            first,
            second,
            first_page_count=1,
            second_page_count=2,
        )

        self.assertEqual([page["page_idx"] for page in merged["pages"]], [0, 2])
        self.assertEqual(merged["table_candidate_pages"], [2])

    def test_recursive_structured_merge_preserves_plural_pagination_modes(self):
        from app.parsing.vlm_ocr_parser import _merge_batch_structured_content

        first = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": []}],
            "tables": [],
            "pagination_modes": ["explicit_page_idx", "page_container"],
        }
        second = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": []}],
            "tables": [],
            "pagination_mode": "content_list_fallback",
        }

        merged = _merge_batch_structured_content(
            first,
            second,
            first_page_count=1,
            second_page_count=1,
        )

        self.assertEqual(
            merged["pagination_modes"],
            ["content_list_fallback", "explicit_page_idx", "page_container"],
        )

    def test_recursive_structured_merge_discards_bad_sidecar_without_raising(self):
        from app.parsing.vlm_ocr_parser import _merge_batch_structured_content, _remap_structured_content

        first = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": 0, "items": []}],
            "tables": [],
        }
        malformed_second = {
            "schema_version": "mineru_structured_content/v1",
            "pages": [{"page_idx": "bad", "items": []}],
            "tables": [],
        }

        merged = _merge_batch_structured_content(
            first,
            malformed_second,
            first_page_count=1,
            second_page_count=1,
        )

        self.assertEqual([page["page_idx"] for page in merged["pages"]], [0])
        self.assertFalse(merged["pagination_trusted"])
        self.assertIn("structured_page_idx_invalid", merged["fallback_reasons"])
        remapped_again = _remap_structured_content(merged, [10])
        self.assertFalse(remapped_again["pagination_trusted"])
        self.assertIn("structured_page_idx_invalid", remapped_again["fallback_reasons"])

    def test_force_vlm_ocr_batches_large_documents_conservatively(self):
        from app.parsing.vlm_ocr_parser import _split_batches

        pages = [(idx, 100) for idx in range(48)]

        self.assertEqual(_split_batches(pages), [list(range(24)), list(range(24, 48))])

    def test_force_vlm_ocr_single_page_failure_continues_with_warning_count(self):
        import sys
        from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

        pages = [self._page("第一页已有足够文本" * 8), self._page("第二页已有足够文本" * 8)]
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings()), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch", return_value=["第一页 OCR 文本", ""]), \
             patch("app.parsing.vlm_ocr_parser._retry_empty_ocr_pages_with_rotations", return_value=["第一页 OCR 文本", ""]):
            result = parse_pdf_with_vlm(Path("/tmp/text.pdf"), force_all_pages=True)

        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.text, "第一页 OCR 文本")
        self.assertEqual(result.parse_failed_pages, 1)
        self.assertEqual(result.ocr_pages, 1)
        self.assertEqual([page["source"] for page in result.pages], ["vlm_ocr", "ocr_failed"])
        self.assertEqual(result.parse_sources, ["force_vlm_ocr"])

    def test_force_vlm_ocr_multiple_page_failures_still_fails_closed(self):
        import sys
        from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

        pages = [
            self._page("第一页已有足够文本" * 8),
            self._page("第二页已有足够文本" * 8),
            self._page("第三页已有足够文本" * 8),
        ]
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings()), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch", return_value=["第一页 OCR 文本", "", ""]), \
             patch("app.parsing.vlm_ocr_parser._retry_empty_ocr_pages_with_rotations", return_value=["第一页 OCR 文本", "", ""]):
            result = parse_pdf_with_vlm(Path("/tmp/text.pdf"), force_all_pages=True)

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.text, "")
        self.assertEqual(result.parse_failed_pages, 2)
        self.assertEqual(result.parse_sources, ["force_vlm_ocr"])

    def test_force_vlm_ocr_recovers_empty_rotated_page(self):
        import sys
        from app.parsing.vlm_ocr_parser import parse_pdf_with_vlm

        pages = [self._page("第一页已有足够文本" * 8), self._page("第二页已有足够文本" * 8)]
        with patch("app.parsing.vlm_ocr_parser.get_settings", return_value=self._settings()), \
             patch.dict(sys.modules, {"fitz": self._fitz_module(pages)}), \
             patch("app.parsing.vlm_ocr_parser._ocr_batch", return_value=["第一页 OCR 文本", ""]) as mock_ocr, \
             patch(
                 "app.parsing.vlm_ocr_parser._retry_empty_ocr_pages_with_rotations",
                 return_value=["第一页 OCR 文本", "第二页旋转 OCR 文本"],
             ) as mock_retry:
            result = parse_pdf_with_vlm(Path("/tmp/text.pdf"), force_all_pages=True)

        self.assertEqual(mock_ocr.call_args.args[1], [0, 1])
        mock_retry.assert_called_once()
        self.assertEqual(result.parse_status, "success")
        self.assertEqual(result.parse_failed_pages, 0)
        self.assertEqual(result.ocr_pages, 2)
        self.assertEqual([page["text"] for page in result.pages], ["第一页 OCR 文本", "第二页旋转 OCR 文本"])
        self.assertEqual(result.parse_sources, ["force_vlm_ocr"])


class TestFastParser(unittest.TestCase):
    def _page(self, text: str):
        page = MagicMock()
        page.get_text.return_value = [(0, 0, 100, 100, text, 0, 0)] if text else []
        return page

    def test_empty_text_layer_fails_without_ocr_failed_count(self):
        import sys
        from app.parsing.fast_parser import parse_pdf_fast

        pages = [self._page("")]
        doc = MagicMock()
        doc.__len__ = MagicMock(return_value=1)
        doc.__getitem__.side_effect = lambda idx: pages[idx]
        doc.close = MagicMock()
        fitz = MagicMock()
        fitz.open.return_value = doc

        with patch.dict(sys.modules, {"fitz": fitz}):
            result = parse_pdf_fast(Path("/tmp/scanned.pdf"))

        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_failed_pages, 0)
        self.assertEqual(result.pages, [{"page_no": 1, "text": "", "source": "pymupdf"}])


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

    @patch("app.graph.nodes.parse_pdf._load_cached_pages_for_file")
    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_missing_pdf_fails_closed_even_when_page_cache_exists(self, mock_router, mock_cache):
        from app.graph.nodes.parse_pdf import parse_pdf

        mock_cache.return_value = [
            {
                "file_id": "file-1",
                "file_order": 1,
                "page_no": 1,
                "global_page_no": 1,
                "text": "cached page one",
                "source": "cached_vlm_ocr",
                "file_name": "missing.pdf",
            },
            {
                "file_id": "file-1",
                "file_order": 1,
                "page_no": 2,
                "global_page_no": 2,
                "text": "cached page two",
                "source": "cached_vlm_ocr",
                "file_name": "missing.pdf",
            },
        ]
        state = self._make_state(
            files=[{
                "file_id": "file-1",
                "stored_path": "/tmp/does-not-exist-chart-qc.pdf",
                "storage_status": "missing",
                "original_name": "missing.pdf",
            }],
            runtime_options={"_allow_missing_source_cache_fallback": False},
        )

        result = parse_pdf(state)

        mock_router.assert_not_called()
        mock_cache.assert_not_called()
        self.assertTrue(any("原始 PDF 文件缺失" in e.get("message", "") for e in result.get("errors", [])))
        self.assertNotIn("cached page one", result["parsed_text"])
        self.assertEqual(len(result["parsed_pages"]), 0)
        self.assertFalse(any("页面解析缓存" in w.get("message", "") for w in result.get("warnings", [])))

    @patch("app.core.config._load_env_file")
    @patch("app.graph.nodes.parse_pdf._load_cached_pages_for_file")
    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_missing_pdf_default_env_fails_closed_without_runtime_override(
        self,
        mock_router,
        mock_cache,
        _mock_load_env,
    ):
        from app.core.config import get_settings
        from app.graph.nodes.parse_pdf import parse_pdf

        mock_cache.return_value = [
            {
                "file_id": "file-1",
                "file_order": 1,
                "page_no": 1,
                "global_page_no": 1,
                "text": "cached page one",
                "source": "cached_vlm_ocr",
                "file_name": "missing.pdf",
            },
        ]
        state = self._make_state(files=[{
            "file_id": "file-1",
            "stored_path": "/tmp/does-not-exist-chart-qc.pdf",
            "storage_status": "missing",
            "original_name": "missing.pdf",
        }])

        with patch.dict(os.environ, {}, clear=True):
            get_settings.cache_clear()
            self.addCleanup(get_settings.cache_clear)
            result = parse_pdf(state)

        mock_router.assert_not_called()
        mock_cache.assert_not_called()
        self.assertTrue(any("原始 PDF 文件缺失" in e.get("message", "") for e in result.get("errors", [])))

    @patch("app.graph.nodes.parse_pdf.get_settings")
    @patch("app.graph.nodes.parse_pdf._load_cached_pages_for_file")
    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_missing_pdf_cache_fallback_requires_operator_escape_hatch(self, mock_router, mock_cache, mock_settings):
        from app.graph.nodes.parse_pdf import parse_pdf

        mock_settings.return_value.allow_missing_source_cache_fallback = True
        mock_cache.return_value = [
            {
                "file_id": "file-1",
                "file_order": 1,
                "page_no": 1,
                "global_page_no": 1,
                "text": "cached page one",
                "source": "cached_vlm_ocr",
                "file_name": "missing.pdf",
            },
        ]
        state = self._make_state(files=[{
            "file_id": "file-1",
            "stored_path": "/tmp/does-not-exist-chart-qc.pdf",
            "storage_status": "missing",
            "original_name": "missing.pdf",
        }])

        result = parse_pdf(state)

        mock_router.assert_not_called()
        self.assertFalse(result.get("errors", []))
        self.assertIn("cached page one", result["parsed_text"])
        self.assertEqual(len(result["parsed_pages"]), 1)
        self.assertTrue(any("页面解析缓存" in w.get("message", "") for w in result.get("warnings", [])))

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

    @patch("app.graph.nodes.parse_pdf._load_cached_pages_for_file")
    @patch("app.graph.nodes.parse_pdf.parse_pdf_routed")
    def test_force_vlm_ocr_failure_does_not_use_historical_page_cache(self, mock_router, mock_cache):
        from app.graph.nodes.parse_pdf import parse_pdf

        mock_router.return_value = _make_parse_result(
            text="",
            pages=[],
            total_pages=3,
            parse_status="failed",
            parse_failed_pages=3,
            parse_sources=["force_vlm_ocr"],
        )
        mock_cache.return_value = [
            {
                "file_id": "file-1",
                "file_order": 1,
                "page_no": 1,
                "global_page_no": 1,
                "text": "cached pymupdf text",
                "source": "cached_pymupdf",
                "file_name": "test.pdf",
            },
        ]

        with TemporaryDirectory() as tmpdir:
            pdf_path = Path(tmpdir) / "test.pdf"
            pdf_path.write_bytes(b"%PDF-1.4\n")
            state = self._make_state(
                files=[{"file_id": "file-1", "stored_path": str(pdf_path), "original_name": "test.pdf"}],
                runtime_options={"_parse_strategy": "force_vlm_ocr"},
            )

            result = parse_pdf(state)

        mock_cache.assert_not_called()
        self.assertTrue(any("解析失败" in e.get("message", "") for e in result.get("errors", [])))
        self.assertNotIn("cached pymupdf text", result["parsed_text"])
        self.assertEqual(result["parsed_pages"], [])
        self.assertTrue(any("OCR 失败" in w.get("message", "") for w in result.get("warnings", [])))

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
    def test_multi_file_parse_preserves_file_metadata_and_file_local_page_numbers(self, mock_router):
        from app.graph.nodes.parse_pdf import parse_pdf

        mock_router.side_effect = [
            _make_parse_result(
                text="file a",
                pages=[
                    {"page_no": 1, "text": "A-1", "source": "text_layer"},
                    {"page_no": 2, "text": "A-2", "source": "text_layer"},
                ],
                total_pages=2,
            ),
            _make_parse_result(
                text="file b",
                pages=[
                    {"page_no": 1, "text": "B-1", "source": "ocr"},
                ],
                total_pages=1,
            ),
        ]
        state = self._make_state(files=[
            {"file_id": "file-a", "file_order": 1, "stored_path": "/tmp/a.pdf", "original_name": "a.pdf"},
            {"file_id": "file-b", "file_order": 2, "stored_path": "/tmp/b.pdf", "original_name": "b.pdf"},
        ])

        result = parse_pdf(state)

        self.assertEqual(
            result["parsed_pages"],
            [
                {
                    "file_id": "file-a",
                    "file_order": 1,
                    "page_no": 1,
                    "global_page_no": 1,
                    "text": "A-1",
                    "source": "text_layer",
                    "file_name": "a.pdf",
                },
                {
                    "file_id": "file-a",
                    "file_order": 1,
                    "page_no": 2,
                    "global_page_no": 2,
                    "text": "A-2",
                    "source": "text_layer",
                    "file_name": "a.pdf",
                },
                {
                    "file_id": "file-b",
                    "file_order": 2,
                    "page_no": 1,
                    "global_page_no": 3,
                    "text": "B-1",
                    "source": "ocr",
                    "file_name": "b.pdf",
                },
            ],
        )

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
    def test_missing_strategy_defaults_to_force_vlm_ocr(self, mock_router):
        from app.graph.nodes.parse_pdf import parse_pdf
        mock_router.return_value = _make_parse_result()
        state = self._make_state(files=[{"stored_path": "/tmp/test.pdf"}])
        parse_pdf(state)
        call_args = mock_router.call_args
        self.assertEqual(call_args.kwargs["parse_strategy"], "force_vlm_ocr")


if __name__ == "__main__":
    unittest.main()
