"""Real spawn workers + loopback OCR server: concurrency, ordering and cancellation."""
from tests.support import test_env  # noqa: F401
import base64
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import sys
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import fitz
from pypdf import PdfReader
from app.parsing import vlm_ocr_parser as parser
from app.core.config import get_settings


class OcrBoundedConcurrencyTests(unittest.TestCase):
    def setUp(self):
        # Platform acceptance runs from stdin; spawn needs no nonexistent main file.
        main = sys.modules["__main__"]
        main_path = getattr(main, "__file__", None)
        if main_path and not Path(main_path).is_file():
            self.enterContext(patch.object(main, "__file__", None))
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "synthetic.pdf"
        with fitz.open() as doc:
            for i in range(8):
                doc.new_page().insert_text((30, 30), f"PAGE_{i+1}")
            doc.save(self.path)
        self.state = {"inflight": 0, "maximum": 0, "calls": [], "finished": [], "retry": False,
                      "fail": False, "delay": 0.12, "retry_seen": False, "first_wave_barrier": None}
        state = self.state
        lock = threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                pdf = PdfReader(io.BytesIO(base64.b64decode(body["file"].split(",", 1)[1])))
                texts = [p.extract_text().strip() for p in pdf.pages]
                with lock:
                    state["inflight"] += 1
                    state["maximum"] = max(state["maximum"], state["inflight"])
                    state["calls"].append(texts)
                    first_wave = len(state["calls"]) <= 3
                    retry = state["retry"] and texts[0] == "PAGE_3" and not state["retry_seen"]
                    state["retry_seen"] |= retry
                try:
                    if first_wave and state["first_wave_barrier"] is not None:
                        state["first_wave_barrier"].wait()
                    time.sleep(state["delay"] * (4 if texts[0] == "PAGE_1" else 1))
                    failed = state["fail"] and texts[0] == "PAGE_3"
                    if failed or retry:
                        self.send_response(503 if retry else 504)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Retry-After", "0")
                        self.end_headers()
                        self.wfile.write(json.dumps({"error": {"retryable": bool(retry)}}).encode())
                        return
                    pages = [{"page_idx": i, "items": [{"item_id": "item-1", "page_idx": i,
                        "type": "paragraph", "content": {"text": text}}]} for i, text in enumerate(texts)]
                    response = {"md_results": "\n\n".join(texts), "data_info": {"num_pages": len(texts)},
                        "layout_details": [[{"index": 0, "content": text, "label": "text"}] for text in texts],
                        "structured_content": {"schema_version": "mineru_structured_content/v1",
                            "pagination_trusted": True, "pages": pages, "tables": []}}
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps(response).encode())
                    with lock:
                        state["finished"].append(texts[0])
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with lock:
                        state["inflight"] -= 1

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        settings = replace(get_settings(), vlm_ocr_enabled=True, vlm_ocr_internal_token="synthetic",
            vlm_ocr_api_base=f"http://127.0.0.1:{server.server_port}/api/paas/v4",
            vlm_ocr_max_pages=100, vlm_ocr_retry_local_timeout=False)
        self.enterContext(patch.object(parser, "get_settings", return_value=settings))
        self.enterContext(patch.dict(os.environ, {"VLM_OCR_BATCH_MAX_PAGES": "2", "VLM_OCR_BATCH_CONCURRENCY": "3",
                                                "TEST_REDIS_URL": os.environ["REDIS_URL"]}))

    def parse(self, **kwargs):
        return parser.parse_pdf_with_vlm(self.path, force_all_pages=True, **kwargs)

    def test_bound_order_and_monotonic_progress_with_out_of_order_completion(self):
        # Hold the first requests until all three spawned workers arrive. A short
        # sleep alone measures interpreter startup speed, not dispatch capacity.
        barrier = threading.Barrier(3, timeout=5)
        self.addCleanup(barrier.abort)
        self.state["first_wave_barrier"] = barrier
        progress = []
        with self.assertLogs(parser.logger, level="INFO") as capture:
            result = self.parse(progress_callback=progress.append)
        receipts = [json.loads(record.getMessage().split("ocr_timing ", 1)[1])
                    for record in capture.records if record.getMessage().startswith("ocr_timing ")]
        self.assertEqual(len(receipts), 4)
        self.assertEqual(len({receipt["batch_id"] for receipt in receipts}), 4)
        self.assertEqual({receipt["slot"] for receipt in receipts}, {0, 1, 2})
        for receipt in receipts:
            self.assertEqual(receipt["status"], "success")
            self.assertEqual(receipt["page_count"], 2)
            self.assertLessEqual(receipt["submitted_at"], receipt["completed_at"])
            self.assertGreater(receipt["total_seconds"], 0)
            self.assertLessEqual(receipt["inflight_at_submit"], 3)
            self.assertNotIn("PAGE_", json.dumps(receipt))
            self.assertNotIn("synthetic.pdf", json.dumps(receipt))
        self.assertEqual(self.state["maximum"], 3)
        self.assertNotEqual(self.state["finished"][0], "PAGE_1")
        self.assertEqual([p["text"] for p in result.pages], [f"PAGE_{i+1}" for i in range(8)])
        self.assertEqual([p["page_idx"] for p in result.metadata["structured_content"]["pages"]], list(range(8)))
        self.assertEqual([p["recognized_pages"] for p in progress], sorted(p["recognized_pages"] for p in progress))
        self.assertEqual(progress[-1], {"total_pages": 8, "processed_pages": 8, "recognized_pages": 8, "failed_pages": 0})

    def test_retry_and_nonretryable_failure_keep_page_local_semantics(self):
        self.state["retry"] = True
        result = self.parse()
        self.assertEqual(result.ocr_pages, 8)
        self.assertEqual(self.state["calls"].count(["PAGE_3", "PAGE_4"]), 2)
        self.assertLessEqual(self.state["maximum"], 3)
        self.state["fail"] = True
        self.state["retry"] = False
        self.state["calls"] = []
        progress = []
        result = self.parse(progress_callback=progress.append)
        self.assertEqual(result.parse_status, "failed")
        self.assertEqual(result.parse_failed_pages, 2)
        self.assertEqual(self.state["calls"].count(["PAGE_3", "PAGE_4"]), 1)
        self.assertEqual(progress[-1]["recognized_pages"], 6)
        self.assertEqual(progress[-1]["processed_pages"], 8)

    def test_cancel_stops_refill_and_joins_children(self):
        self.state["delay"] = 1
        def check():
            if len(self.state["calls"]) >= 3:
                raise RuntimeError("cancelled_by_test")
        with self.assertRaisesRegex(RuntimeError, "cancelled_by_test"):
            self.parse(check_cancelled=check)
        from multiprocessing import active_children
        self.assertFalse(active_children())
        self.assertEqual(len(self.state["calls"]), 3)

    def test_total_timeout_joins_children_without_unbounded_retry(self):
        started = time.monotonic()
        with patch.object(parser, "_OCR_TOTAL_TIMEOUT_SECONDS", 0.3), self.assertRaisesRegex(TimeoutError, "ocr_parse_total_timeout"):
            self.parse(check_cancelled=lambda: None)
        self.assertLess(time.monotonic() - started, 5)
        from multiprocessing import active_children
        self.assertFalse(active_children())

    def test_configuration_is_default_three_and_clamped_to_four(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("VLM_OCR_BATCH_CONCURRENCY", None)
            self.assertEqual(parser._batch_concurrency(), 3)
        for value, expected in [("99", 4), ("0", 1), ("-2", 1), ("bad", 3), ("2", 2)]:
            with self.subTest(value=value), patch.dict(os.environ, {"VLM_OCR_BATCH_CONCURRENCY": value}):
                self.assertEqual(parser._batch_concurrency(), expected)
