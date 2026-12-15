from __future__ import annotations

import importlib.util
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import PackageNotFoundError
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from app import main, page_text_candidate as candidate
from app.config import get_settings

ROUTE = "/internal/page-text-candidate"
HEADERS = {"Authorization": "Bearer candidate-test-token", "Content-Type": "image/png"}


def _png() -> bytes:
    import fitz

    pixmap = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 3, 2), False)
    pixmap.set_rect(pixmap.irect, (200, 40, 10))
    return pixmap.tobytes("png")


class PageTextCandidateTests(unittest.TestCase):
    def setUp(self):
        environment = patch.dict(
            os.environ,
            {
                "OCR_BACKEND": "mineru_selfhost",
                "MINERU_SELFHOST_API_BASE": "http://mineru.example.invalid",
                "ADAPTER_INTERNAL_TOKEN": "candidate-test-token",
            },
            clear=True,
        )
        self.enterContext(environment)
        get_settings.cache_clear()
        candidate._load_engine.cache_clear()
        self.addCleanup(get_settings.cache_clear)
        self.addCleanup(candidate._load_engine.cache_clear)
        self.client = self.enterContext(TestClient(main.app))

    def test_requires_existing_adapter_token(self):
        response = self.client.post(ROUTE, content=_png(), headers={"Content-Type": "image/png"})
        self.assertEqual(response.status_code, 401)
        response = self.client.post(ROUTE, content=_png(), headers={**HEADERS, "Authorization": "Bearer wrong"})
        self.assertEqual(response.status_code, 401)

    def test_rejects_non_png_media_type(self):
        response = self.client.post(ROUTE, content=_png(), headers={"Authorization": HEADERS["Authorization"]})
        self.assertEqual(response.status_code, 415)
        self.assertEqual(response.json(), {"status": "incomplete", "reason": "unsupported_media_type"})

    def test_limits_encoded_body_with_or_without_content_length(self):
        with patch.object(main, "MAX_PNG_BYTES", 4), patch.object(main, "recognize_page_text") as recognize:
            for body in (b"abcdef", iter((b"abc", b"def"))):
                response = self.client.post(ROUTE, content=body, headers=HEADERS)
                self.assertEqual(response.status_code, 413)
                self.assertEqual(response.json(), {"status": "incomplete", "reason": "payload_too_large"})
            recognize.assert_not_called()

    def test_invalid_and_oversize_pngs_are_rejected_before_loading_engine(self):
        with patch.object(candidate, "MAX_PNG_EDGE", 2), patch.object(candidate, "_load_engine") as engine:
            response = self.client.post(ROUTE, content=b"broken", headers=HEADERS)
            self.assertEqual(response.status_code, 400)
            self.assertEqual(response.json(), {"status": "incomplete", "reason": "invalid_png"})
            response = self.client.post(ROUTE, content=_png(), headers=HEADERS)
            self.assertEqual(response.status_code, 413)
            self.assertEqual(response.json(), {"status": "incomplete", "reason": "image_too_large"})
            engine.assert_not_called()

    def test_uses_red_channel_only_when_requested(self):
        pixels = []

        def run_engine(image):
            pixels.append((image.mode, image.getpixel((0, 0))))
            return SimpleNamespace(txts=["first line", "second line"])

        with patch.object(candidate, "_load_engine", return_value=run_engine):
            for value in ("true", "false"):
                response = self.client.post(f"{ROUTE}?red_channel={value}", content=_png(), headers=HEADERS)
                self.assertEqual(
                    response.json(),
                    {
                        "status": "complete",
                        "text": "first line\nsecond line",
                        "engine_version": candidate.ENGINE_VERSION,
                    },
                )
        self.assertEqual(pixels, [("L", 200), ("RGB", (200, 40, 10))])

    def test_missing_or_corrupt_models_do_not_initialize_engine(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            rapid = SimpleNamespace(
                version=candidate.RAPIDOCR_VERSION,
                locate_file=lambda name: Path(temp_dir) / Path(name).name,
            )
            ort = SimpleNamespace(version=candidate.ONNXRUNTIME_VERSION)
            with (
                patch.object(candidate, "distribution", side_effect=lambda name: {"rapidocr": rapid, "onnxruntime": ort}[name]),
                patch.dict("sys.modules", {"rapidocr": None}),
            ):
                for corrupt in (False, True):
                    if corrupt:
                        for name, _ in candidate.MODELS.values():
                            rapid.locate_file(name).write_bytes(b"wrong hash")
                    response = self.client.post(ROUTE, content=_png(), headers=HEADERS)
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json(), {"status": "incomplete", "reason": "model_unavailable"})

    def test_unavailable_engine_and_failed_inference_are_explicit(self):
        with patch.object(candidate, "distribution", side_effect=PackageNotFoundError("rapidocr")):
            response = self.client.post(ROUTE, content=_png(), headers=HEADERS)
            self.assertEqual(response.json(), {"status": "incomplete", "reason": "engine_unavailable"})

        with patch.object(candidate, "_load_engine", return_value=Mock(side_effect=RuntimeError("private"))):
            response = self.client.post(ROUTE, content=_png(), headers=HEADERS)
            self.assertEqual(response.json(), {"status": "incomplete", "reason": "engine_failed"})

        with patch.object(candidate, "_load_engine", return_value=Mock(return_value=SimpleNamespace(txts=None))):
            response = self.client.post(ROUTE, content=_png(), headers=HEADERS)
            self.assertEqual(response.json(), {"status": "incomplete", "reason": "no_text"})

    def test_only_one_candidate_is_admitted_per_worker(self):
        entered = threading.Event()
        release = threading.Event()

        def recognize(_png_bytes, _red_channel):
            entered.set()
            if not release.wait(timeout=5):
                raise TimeoutError("test did not release candidate worker")
            return {"status": "complete"}

        with patch.object(main, "recognize_page_text", side_effect=recognize), ThreadPoolExecutor() as executor:
            future = executor.submit(self.client.post, ROUTE, content=_png(), headers=HEADERS)
            try:
                self.assertTrue(entered.wait(timeout=3))
                self.assertEqual(self.client.get("/health").status_code, 200)
                response = self.client.post(ROUTE, content=_png(), headers=HEADERS)
                self.assertEqual(response.json(), {"status": "incomplete", "reason": "busy"})
            finally:
                release.set()
            self.assertEqual(future.result(timeout=3).json(), {"status": "complete"})
            self.assertEqual(self.client.post(ROUTE, content=_png(), headers=HEADERS).json(), {"status": "complete"})

    @unittest.skipUnless(
        importlib.util.find_spec("rapidocr") and importlib.util.find_spec("onnxruntime"),
        "page-text-candidate extra is required for offline inference",
    )
    def test_infers_using_the_wheel_without_invoking_downloads(self):
        import fitz

        with fitz.open() as doc:
            page = doc.new_page(width=720, height=260)
            page.insert_text((30, 65), "PAGE 12345", fontsize=42)
            page.insert_text((30, 135), "单页文字核对", fontname="china-s", fontsize=42)
            page.insert_text((30, 205), "RED STAMP", fontsize=42, color=(1, 0, 0))
            png = page.get_pixmap().tobytes("png")

        with patch("rapidocr.utils.download_file.DownloadFile.run", side_effect=AssertionError) as download:
            original = self.client.post(ROUTE, content=png, headers=HEADERS).json()
            red = self.client.post(f"{ROUTE}?red_channel=true", content=png, headers=HEADERS).json()
            download.assert_not_called()

        for result in (original, red):
            self.assertEqual(result["status"], "complete")
            self.assertIn("PAGE 12345", result["text"])
            self.assertIn("单页文字核对", result["text"].replace(" ", ""))
            self.assertEqual(result["engine_version"], candidate.ENGINE_VERSION)
        self.assertIn("RED STAMP", original["text"])
        self.assertNotIn("RED STAMP", red["text"])
