import asyncio
import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import fitz
import httpx

from app import main
from app.backends.base import OcrBackendError
from app.backends.mineru_api import MineruApiBackend
from app.backends.mineru_selfhost import MineruSelfhostBackend
from app.models.schemas import LayoutParsingRequest
from app.timing import current_timing, poll_attempt, poll_sleep, set_page_count, stage


class CallTimingTests(unittest.IsolatedAsyncioTestCase):
    def receipts(self, capture):
        return [json.loads(record.getMessage().split("ocr_timing ", 1)[1])
                for record in capture.records if record.getMessage().startswith("ocr_timing ")]

    async def test_overlap_isolated_receipts_wait_time_and_no_payload_or_trace_values(self):
        class Backend:
            async def call(self, *args, **kwargs):
                set_page_count(2)
                with stage("poll"):
                    poll_attempt()
                    await poll_sleep(0.02)
                return {"md_results": "BODY_CANARY", "data_info": {"num_pages": 2}}

        main.app.state.mineru_slots = asyncio.Semaphore(1)
        main.app.state.ocr_inflight = 0
        req = LayoutParsingRequest(model="test", file="data:application/pdf;base64,Qk9EWV9DQU5BUlk=")
        trace = json.dumps({"request_id": "PRIVATE_CANARY", "ocr_batch_id": "a" * 32})
        with patch.object(main, "get_settings", return_value=SimpleNamespace(ocr_backend="mineru_api")), \
             patch.object(main, "_require_internal_token"), patch.object(main, "_backend", return_value=Backend()), \
             self.assertLogs(main.logger, level="INFO") as capture:
            await asyncio.gather(*(main.layout_parsing(req, authorization="CREDENTIAL_CANARY", x_trace_context=trace)
                                   for _ in range(3)))
        receipts = self.receipts(capture)
        self.assertEqual(len(receipts), 3)
        self.assertEqual(len({r["call_id"] for r in receipts}), 3)
        self.assertGreater(receipts[-1]["semaphore_wait_seconds"], 0.02)
        for receipt in receipts:
            self.assertEqual(receipt["parser_batch_id"], "a" * 32)
            self.assertEqual(receipt["page_count"], 2)
            self.assertEqual(receipt["poll_count"], 1)
            self.assertGreater(receipt["poll_sleep_seconds"], 0)
            self.assertEqual(receipt["inflight_at_acquire"], 1)
            self.assertEqual(receipt["status"], "success")
            self.assertLessEqual(receipt["started_at"], receipt["ended_at"])
            for value in ("BODY_CANARY", "PRIVATE_CANARY", "CREDENTIAL_CANARY"):
                self.assertNotIn(value, json.dumps(receipt))
        self.assertIsNone(current_timing.get())
        self.assertEqual(main.app.state.ocr_inflight, 0)

    async def test_failure_and_cancelled_waiter_emit_once_and_release(self):
        main.app.state.mineru_slots = asyncio.Semaphore(1)
        main.app.state.ocr_inflight = 0
        backend = SimpleNamespace(call=AsyncMock(side_effect=OcrBackendError(504, "backend_timeout", "BODY_CANARY")))
        req = LayoutParsingRequest(model="test", file="data:application/pdf;base64,Qk9EWV9DQU5BUlk=")
        with patch.object(main, "get_settings", return_value=SimpleNamespace(ocr_backend="mineru_api")), \
             patch.object(main, "_require_internal_token"), patch.object(main, "_backend", return_value=backend), \
             self.assertLogs(main.logger, level="INFO") as capture:
            with self.assertRaises(OcrBackendError):
                await main.layout_parsing(req, authorization=None, x_trace_context=None)
            await main.app.state.mineru_slots.acquire()
            task = asyncio.create_task(main.layout_parsing(req, authorization=None, x_trace_context=None))
            await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            main.app.state.mineru_slots.release()
        receipts = self.receipts(capture)
        self.assertEqual([r["status"] for r in receipts], ["error", "cancelled"])
        self.assertEqual(receipts[0]["http_status"], 504)
        self.assertGreater(receipts[1]["semaphore_wait_seconds"], 0)
        self.assertNotIn("BODY_CANARY", json.dumps(receipts))
        await asyncio.wait_for(main.app.state.mineru_slots.acquire(), 0.1)
        main.app.state.mineru_slots.release()

    async def test_cloud_and_selfhost_stage_fields_on_real_call_paths(self):
        with fitz.open() as doc:
            doc.new_page()
            req = LayoutParsingRequest(model="test", file="data:application/pdf;base64," + base64.b64encode(doc.tobytes()).decode())
        settings = SimpleNamespace(mineru_model_version="test", mineru_zip_max_uncompressed_mb=1,
                                   mineru_selfhost_api_base="http://synthetic", mineru_poll_timeout_seconds=1,
                                   mineru_selfhost_ab_enabled=False)
        normalized = {"md_results": "synthetic", "layout_details": [[{"content": "synthetic"}]],
                      "data_info": {"num_pages": 1}}
        for cls in (MineruApiBackend, MineruSelfhostBackend):
            receipt = {}
            context = current_timing.set(receipt)
            backend = cls(settings)
            try:
                if cls is MineruApiBackend:
                    with patch.object(backend, "_create_batch", AsyncMock(return_value=("b", "u"))), \
                         patch.object(backend, "_upload_file", AsyncMock()), \
                         patch.object(backend, "_poll_result", AsyncMock(return_value={"full_zip_url": "u"})), \
                         patch.object(backend, "_download_zip", AsyncMock(return_value=b"zip")), \
                         patch("app.backends.mineru_api._normalize_zip_output", return_value=normalized):
                        await backend.call(req, trace_headers={})
                    required = ("create_batch", "upload", "poll", "download", "normalize")
                else:
                    with patch.object(backend, "_submit", AsyncMock(return_value="t")), \
                         patch.object(backend, "_poll", AsyncMock()), \
                         patch.object(backend, "_fetch_result", AsyncMock(return_value={})), \
                         patch("app.backends.mineru_selfhost._extract_result", return_value=("synthetic", [])):
                        await backend.call(req, trace_headers={})
                    required = ("submit", "poll", "download", "normalize")
                self.assertEqual(receipt["page_count"], 1)
                for name in required:
                    self.assertGreaterEqual(receipt[name + "_seconds"], 0)
            finally:
                current_timing.reset(context)

    async def test_poll_counts_include_pending_responses_and_selfhost_result_wait(self):
        def response(payload):
            return httpx.Response(200, json=payload, request=httpx.Request("GET", "http://synthetic"))

        settings = SimpleNamespace(mineru_api_base="http://synthetic", mineru_poll_timeout_seconds=1,
                                   mineru_poll_interval_seconds=0.001, mineru_download_timeout_seconds=1)
        receipt = {}
        context = current_timing.set(receipt)
        try:
            cloud = MineruApiBackend(settings)
            client = SimpleNamespace(get=AsyncMock(side_effect=[
                response({"data": {"extract_result": [{"data_id": "d", "state": "pending"}]}}),
                response({"data": {"extract_result": [{"data_id": "d", "state": "done"}]}}),
            ]))
            with patch.object(cloud, "_auth_headers", return_value={}):
                await cloud._poll_result(client, batch_id="b", data_id="d", filename="synthetic.pdf")
            self.assertEqual(receipt["poll_count"], 2)
            self.assertGreater(receipt["poll_sleep_seconds"], 0)
            receipt.clear()
            selfhost = MineruSelfhostBackend(settings)
            client.get = AsyncMock(side_effect=[
                response({"status": "pending"}), response({"status": "completed"}),
                response({"status": "processing"}), response({"results": {"sample": {"md_content": "ok"}}}),
            ])
            import time
            with patch.object(selfhost, "_headers", return_value={}):
                deadline = time.monotonic() + 1
                await selfhost._poll(client, "http://synthetic", "t", deadline)
                await selfhost._fetch_result(client, "http://synthetic", "t", deadline)
            self.assertEqual(receipt["poll_count"], 2)
            self.assertEqual(receipt["result_poll_count"], 2)
        finally:
            current_timing.reset(context)
