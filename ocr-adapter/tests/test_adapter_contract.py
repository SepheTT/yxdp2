from __future__ import annotations

import importlib
import os
import base64
import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient


def _payload() -> dict:
    return {
        "model": "glm-ocr",
        "file": "data:application/pdf;base64,JVBERi0xLjQ=",
    }


def _pdf_payload(*, pages: int = 2) -> dict:
    import fitz

    doc = fitz.open()
    for idx in range(pages):
        page = doc.new_page(width=120, height=120)
        page.insert_text((20, 60), f"page {idx + 1}")
    data = doc.tobytes()
    doc.close()
    return {
        "model": "glm-ocr",
        "file": "data:application/pdf;base64," + base64.b64encode(data).decode("ascii"),
    }


class AdapterContractTests(unittest.TestCase):
    def setUp(self):
        env = {
            "OCR_BACKEND": "zhipu_cloud",
            "ADAPTER_INTERNAL_TOKEN": "internal-token",
            "ZHIPU_API_BASE": "https://zhipu.example/api/paas/v4",
            "ZHIPU_API_KEY": "vendor-key",
            "ADAPTER_BACKEND_TIMEOUT": "160",
        }
        self.env_patch = patch.dict(os.environ, env, clear=True)
        self.env_patch.start()
        from app.config import get_settings
        get_settings.cache_clear()

    def tearDown(self):
        from app.config import get_settings
        get_settings.cache_clear()
        self.env_patch.stop()

    def _client(self) -> TestClient:
        import app.main as main
        importlib.reload(main)
        return TestClient(main.app)

    def test_health_and_ready(self):
        with self._client() as client:
            self.assertEqual(client.get("/health").json(), {"status": "ok"})
            ready = client.get("/ready")
            self.assertEqual(ready.status_code, 200)
            self.assertEqual(ready.json()["backend"], "zhipu_cloud")

    def test_rejects_missing_or_wrong_internal_token(self):
        with self._client() as client:
            resp = client.post("/api/paas/v4/layout_parsing", json=_payload())
            self.assertEqual(resp.status_code, 401)
            resp = client.post(
                "/api/paas/v4/layout_parsing",
                json=_payload(),
                headers={"Authorization": "Bearer wrong"},
            )
            self.assertEqual(resp.status_code, 401)

    def test_zhipu_passthrough_uses_vendor_key_not_upstream_token(self):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {
            "md_results": "ok",
            "layout_details": [[{"index": 0, "content": "ok"}]],
            "data_info": {"num_pages": 1},
            "request_id": "vendor-req",
        }

        mock_client = AsyncMock()
        mock_client.post.return_value = response
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with patch("app.backends.zhipu_cloud.httpx.AsyncClient", return_value=mock_cm):
            with self._client() as client:
                resp = client.post(
                    "/api/paas/v4/layout_parsing",
                    json=_payload(),
                    headers={
                        "Authorization": "Bearer internal-token",
                        "X-Trace-Context": '{"run_id":"run-1","user_id":"u-1","api_key":"blocked"}',
                    },
                )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["request_id"], "vendor-req")
        call = mock_client.post.call_args
        self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer vendor-key")
        self.assertEqual(call.kwargs["headers"]["X-Request-Id"], "run-1")
        self.assertNotIn("X-User-Id", call.kwargs["headers"])
        self.assertEqual(call.kwargs["json"]["model"], "glm-ocr")

    def test_backend_timeout_maps_to_504(self):
        import httpx

        mock_client = AsyncMock()
        mock_client.post.side_effect = httpx.TimeoutException("timeout")
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with patch("app.backends.zhipu_cloud.httpx.AsyncClient", return_value=mock_cm):
            with self._client() as client:
                resp = client.post(
                    "/api/paas/v4/layout_parsing",
                    json=_payload(),
                    headers={"Authorization": "Bearer internal-token"},
                )

        self.assertEqual(resp.status_code, 504)
        self.assertEqual(resp.json()["error"]["type"], "backend_timeout")

    def test_backend_schema_error_maps_to_502(self):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"data_info": {"num_pages": 1}}

        mock_client = AsyncMock()
        mock_client.post.return_value = response
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with patch("app.backends.zhipu_cloud.httpx.AsyncClient", return_value=mock_cm):
            with self._client() as client:
                resp = client.post(
                    "/api/paas/v4/layout_parsing",
                    json=_payload(),
                    headers={"Authorization": "Bearer internal-token"},
                )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error"]["type"], "backend_invalid_schema")

    def test_missing_zhipu_key_is_not_ready(self):
        from app.config import get_settings

        with patch.dict(os.environ, {"ZHIPU_API_KEY": ""}, clear=False):
            get_settings.cache_clear()
            settings = get_settings()
            with self.assertRaises(Exception):
                settings.validate()
            client = self._client()
            try:
                resp = client.get("/ready")
            finally:
                client.close()

        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["status"], "not_ready")
        self.assertEqual(resp.json()["backend"], "zhipu_cloud")

    def test_missing_zhipu_key_fails_lifespan_startup(self):
        from app.config import AdapterConfigError, get_settings

        with patch.dict(os.environ, {"ZHIPU_API_KEY": ""}, clear=False):
            get_settings.cache_clear()
            with self.assertRaises(AdapterConfigError):
                with self._client():
                    pass

    def _use_vllm_env(self, **overrides):
        from app.config import get_settings

        env = {
            "OCR_BACKEND": "vllm",
            "ADAPTER_INTERNAL_TOKEN": "internal-token",
            "VLLM_URL": "http://hospital.example/v1/chat/completions",
            "VLLM_MODEL": "hospital-ocr",
            "VLLM_MAX_PAGES": "4",
            "VLLM_CONCURRENCY": "2",
            "VLLM_PAGE_TIMEOUT_SECONDS": "60",
            "VLLM_TOTAL_TIMEOUT_SECONDS": "150",
        }
        env.update(overrides)
        get_settings.cache_clear()
        return patch.dict(os.environ, env, clear=True)

    def _vllm_response(self, text: str, *, usage: dict | None = None) -> MagicMock:
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {
            "choices": [{"message": {"content": text}}],
            "usage": usage or {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
        }
        return response

    def test_vllm_ready_requires_valid_url(self):
        from app.config import AdapterConfigError, get_settings

        with self._use_vllm_env(VLLM_URL=""):
            client = self._client()
            try:
                resp = client.get("/ready")
            finally:
                client.close()
            self.assertEqual(resp.status_code, 503)
            self.assertIn("VLLM_URL is required", resp.json()["error"])
            with self.assertRaises(AdapterConfigError):
                with self._client():
                    pass

        for bad_url in ("http://172.18.11.95:8085", "ftp://example/v1/chat/completions"):
            with self.subTest(url=bad_url):
                with self._use_vllm_env(VLLM_URL=bad_url):
                    get_settings.cache_clear()
                    with self.assertRaises(AdapterConfigError):
                        get_settings().validate()

        for good_url in (
            "http://172.18.11.95:8085/v1/chat/completions",
            "http://172.18.11.95:8085/v1/chat/completions/",
            "http://172.18.11.95:8085/v1/chat/completions?tenant=hospital",
        ):
            with self.subTest(url=good_url):
                with self._use_vllm_env(VLLM_URL=good_url):
                    get_settings.cache_clear()
                    get_settings().validate()

    def test_vllm_renders_pdf_pages_and_calls_chat_completions(self):
        responses = [
            self._vllm_response("第一页文本", usage={"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 5}),
            self._vllm_response("第二页文本", usage={"prompt_tokens": 4, "completion_tokens": 5, "total_tokens": 9}),
        ]
        mock_client = AsyncMock()
        mock_client.post.side_effect = responses
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_vllm_env(VLLM_KEY="secret-key"):
            with patch("app.backends.vllm.httpx.AsyncClient", return_value=mock_cm):
                with self._client() as client:
                    resp = client.post(
                        "/api/paas/v4/layout_parsing",
                        json=_pdf_payload(pages=2),
                        headers={
                            "Authorization": "Bearer internal-token",
                            "X-Trace-Context": '{"run_id":"run-1","user_id":"u-1","selected_skill_ids":["s1"]}',
                        },
                    )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["md_results"], "第一页文本\n\n第二页文本")
        self.assertEqual(body["data_info"]["num_pages"], 2)
        self.assertEqual(body["data_info"]["backend"], "vllm")
        self.assertEqual(body["usage"]["total_tokens"], 14)
        self.assertEqual(len(body["layout_details"]), 2)
        self.assertEqual(body["layout_details"][0][0]["content"], "第一页文本")
        self.assertEqual(body["layout_details"][1][0]["content"], "第二页文本")

        first_call = mock_client.post.call_args_list[0]
        self.assertEqual(first_call.args[0], "http://hospital.example/v1/chat/completions")
        request_json = first_call.kwargs["json"]
        self.assertEqual(request_json["model"], "hospital-ocr")
        self.assertEqual(request_json["temperature"], 0)
        content = request_json["messages"][0]["content"]
        self.assertEqual(content[0]["type"], "text")
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/png;base64,"))
        headers = first_call.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer secret-key")
        self.assertEqual(headers["X-Request-Id"], "run-1")
        self.assertNotIn("X-User-Id", headers)
        self.assertNotIn("X-Skill-Id", headers)

    def test_vllm_optional_auth_header(self):
        mock_client = AsyncMock()
        mock_client.post.return_value = self._vllm_response("ok")
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_vllm_env(VLLM_KEY=""):
            with patch("app.backends.vllm.httpx.AsyncClient", return_value=mock_cm):
                with self._client() as client:
                    resp = client.post(
                        "/api/paas/v4/layout_parsing",
                        json=_pdf_payload(pages=1),
                        headers={"Authorization": "Bearer internal-token"},
                    )

        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("Authorization", mock_client.post.call_args.kwargs["headers"])

    def test_vllm_page_failure_fails_whole_batch(self):
        import httpx

        mock_client = AsyncMock()
        mock_client.post.side_effect = [
            self._vllm_response("第一页文本"),
            httpx.TimeoutException("slow page"),
        ]
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_vllm_env():
            with patch("app.backends.vllm.httpx.AsyncClient", return_value=mock_cm):
                with self._client() as client:
                    resp = client.post(
                        "/api/paas/v4/layout_parsing",
                        json=_pdf_payload(pages=2),
                        headers={"Authorization": "Bearer internal-token"},
                    )

        self.assertEqual(resp.status_code, 504)
        self.assertEqual(resp.json()["error"]["type"], "backend_timeout")
        self.assertNotIn("layout_details", resp.json())

    def test_vllm_total_timeout_maps_to_504(self):
        async def slow_batch(*args, **kwargs):
            await asyncio.sleep(0.05)
            return ["too late"], {}

        with self._use_vllm_env(VLLM_TOTAL_TIMEOUT_SECONDS="0.001"):
            with patch("app.backends.vllm.VllmBackend._ocr_pages", side_effect=slow_batch):
                with self._client() as client:
                    resp = client.post(
                        "/api/paas/v4/layout_parsing",
                        json=_pdf_payload(pages=1),
                        headers={"Authorization": "Bearer internal-token"},
                    )

        self.assertEqual(resp.status_code, 504)
        self.assertEqual(resp.json()["error"]["type"], "backend_timeout")

    def test_vllm_invalid_schema_maps_to_502(self):
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {"choices": []}

        mock_client = AsyncMock()
        mock_client.post.return_value = response
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_vllm_env():
            with patch("app.backends.vllm.httpx.AsyncClient", return_value=mock_cm):
                with self._client() as client:
                    resp = client.post(
                        "/api/paas/v4/layout_parsing",
                        json=_pdf_payload(pages=1),
                        headers={"Authorization": "Bearer internal-token"},
                    )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error"]["type"], "backend_invalid_schema")

    def test_vllm_max_pages_exceeded_fails_closed(self):
        with self._use_vllm_env(VLLM_MAX_PAGES="1"):
            with self._client() as client:
                resp = client.post(
                    "/api/paas/v4/layout_parsing",
                    json=_pdf_payload(pages=2),
                    headers={"Authorization": "Bearer internal-token"},
                )

        self.assertEqual(resp.status_code, 413)
        self.assertEqual(resp.json()["error"]["type"], "page_limit_exceeded")

    def test_vllm_render_dpi_is_clamped(self):
        from app.config import get_settings

        with self._use_vllm_env(VLLM_RENDER_DPI="999"):
            get_settings.cache_clear()
            self.assertEqual(get_settings().vllm_render_dpi, 240)
        with self._use_vllm_env(VLLM_RENDER_DPI="1"):
            get_settings.cache_clear()
            self.assertEqual(get_settings().vllm_render_dpi, 96)


if __name__ == "__main__":
    unittest.main()
