from __future__ import annotations

import importlib
import os
import base64
import asyncio
import io
import json
import unittest
import zipfile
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


class _AsyncStreamResponse:
    def __init__(self, content: bytes, *, status_code: int = 200, headers: dict | None = None, chunk_size: int = 65536):
        self.status_code = status_code
        self.headers = headers or {}
        self._content = content
        self._chunk_size = chunk_size

    async def aiter_bytes(self):
        for idx in range(0, len(self._content), self._chunk_size):
            yield self._content[idx:idx + self._chunk_size]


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

    def _use_mineru_env(self, **overrides):
        from app.config import get_settings

        env = {
            "OCR_BACKEND": "mineru_api",
            "ADAPTER_INTERNAL_TOKEN": "internal-token",
            "MINERU_API_BASE": "https://mineru.example",
            "MINERU_API_TOKEN": "mineru-token",
            "MINERU_MODEL_VERSION": "vlm",
            "MINERU_IS_OCR": "true",
            "MINERU_ENABLE_TABLE": "true",
            "MINERU_ENABLE_FORMULA": "true",
            "MINERU_APPLY_TIMEOUT_SECONDS": "15",
            "MINERU_UPLOAD_TIMEOUT_SECONDS": "25",
            "MINERU_POLL_TIMEOUT_SECONDS": "5",
            "MINERU_POLL_INTERVAL_SECONDS": "1",
            "MINERU_DOWNLOAD_TIMEOUT_SECONDS": "20",
        }
        env.update(overrides)
        get_settings.cache_clear()
        return patch.dict(os.environ, env, clear=True)

    def _json_response(self, body: dict, *, status_code: int = 200, content: bytes | None = None) -> MagicMock:
        response = MagicMock()
        response.status_code = status_code
        response.json.return_value = body
        response.text = json.dumps(body, ensure_ascii=False)
        response.content = content or b""
        return response

    def _zip_stream(self, content: bytes, *, status_code: int = 200, headers: dict | None = None):
        stream_cm = AsyncMock()
        stream_cm.__aenter__.return_value = _AsyncStreamResponse(content, status_code=status_code, headers=headers)
        stream_cm.__aexit__.return_value = False
        return stream_cm

    def _mineru_zip(
        self,
        *,
        legacy: bool = True,
        unsafe_name: str | None = None,
        duplicate_member: bool = False,
        large_uncompressed: bool = False,
    ) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("full.md", "# 病历\n\n第一页文本\n\n第二页文本")
            if duplicate_member:
                zf.writestr("full.md", "# duplicate")
            if large_uncompressed:
                zf.writestr("large.txt", "x" * (1024 * 1024 + 1))
            if legacy:
                zf.writestr(
                    "content_list.json",
                    json.dumps(
                        [
                            {"type": "title", "text": "病历", "page_idx": 0},
                            {"type": "text", "text": "第一页文本", "page_idx": 0},
                            {"type": "table", "table_body": "<table><tr><td>项目</td><td>值</td></tr></table>", "page_idx": 1},
                        ],
                        ensure_ascii=False,
                    ),
                )
            else:
                zf.writestr(
                    "content_list_v2.json",
                    json.dumps(
                        {
                            "pages": [
                                {
                                    "page_idx": 0,
                                    "paragraphs": [{"type": "paragraph", "content": {"paragraph_content": "第一页文本"}}],
                                },
                                {
                                    "page_idx": 1,
                                    "paragraphs": [
                                        {
                                            "type": "table",
                                            "bbox": [10, 20, 300, 180],
                                            "content": {
                                                "html": "<table><tr><th rowspan=\"2\">药物</th><th>剂量</th></tr><tr><td>10 mg</td></tr></table>",
                                                "table_caption": ["表 1 妊娠期用药"],
                                                "table_footnote": ["注：需个体化评估"],
                                                "image_source": "images/table-1.png",
                                                "table_type": "standard",
                                            },
                                        }
                                    ],
                                },
                            ]
                        },
                        ensure_ascii=False,
                    ),
                )
            if unsafe_name:
                zf.writestr(unsafe_name, "bad")
        return buf.getvalue()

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

    def test_mineru_ready_requires_token(self):
        from app.config import AdapterConfigError, get_settings

        with self._use_mineru_env(MINERU_API_TOKEN=""):
            client = self._client()
            try:
                resp = client.get("/ready")
            finally:
                client.close()
            self.assertEqual(resp.status_code, 503)
            self.assertIn("MINERU_API_TOKEN is required", resp.json()["error"])
            with self.assertRaises(AdapterConfigError):
                with self._client():
                    pass

    def test_mineru_ready_rejects_html_model_for_pdf_adapter(self):
        from app.config import AdapterConfigError

        with self._use_mineru_env(MINERU_MODEL_VERSION="MinerU-HTML"):
            client = self._client()
            try:
                resp = client.get("/ready")
            finally:
                client.close()
            self.assertEqual(resp.status_code, 503)
            self.assertIn("MINERU_MODEL_VERSION must be pipeline or vlm", resp.json()["error"])
            with self.assertRaises(AdapterConfigError):
                with self._client():
                    pass

    def test_mineru_data_id_is_sanitized_bounded_and_unique(self):
        from app.backends.mineru_api import _make_data_id, _sanitize_data_id

        sanitized = _sanitize_data_id(" run:abc/中文?value.. ")
        self.assertEqual(sanitized, "run-abc-value")

        with patch("app.backends.mineru_api.time.time", return_value=1700000000.123), \
             patch("app.backends.mineru_api.secrets.token_hex", return_value="abcdef"):
            data_id = _make_data_id("run:abc/中文?value", local_sequence=7)

        self.assertLessEqual(len(data_id), 128)
        self.assertEqual(data_id, "run-abc-value-1700000000123-abcdef-b7")
        self.assertNotRegex(data_id, r"[^A-Za-z0-9_.-]")

        first = _make_data_id("same-run", local_sequence=0)
        second = _make_data_id("same-run", local_sequence=0)
        self.assertNotEqual(first, second)

    def test_mineru_batch_flow_uploads_file_and_normalizes_zip(self):
        data_id = "run-1-1700000000000-abcdef-b0"
        upload_resp = self._json_response({
            "code": 0,
            "data": {"batch_id": "batch-1", "file_urls": ["https://upload.example/signed"]},
        })
        result_resp = self._json_response({
            "code": 0,
            "data": {
                "extract_result": [
                    {
                        "data_id": data_id,
                        "file_name": f"{data_id}.pdf",
                        "state": "done",
                        "full_zip_url": "https://download.example/full.zip",
                    }
                ]
            },
        })
        mock_client = AsyncMock()
        mock_client.post.return_value = upload_resp
        mock_client.put.return_value = self._json_response({})
        mock_client.get.return_value = result_resp
        mock_client.stream = MagicMock(return_value=self._zip_stream(self._mineru_zip()))
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_mineru_env():
            with patch("app.backends.mineru_api._make_data_id", return_value=data_id):
                with patch("app.backends.mineru_api.httpx.AsyncClient", return_value=mock_cm):
                    with self._client() as client:
                        resp = client.post(
                            "/api/paas/v4/layout_parsing",
                            json=_payload(),
                            headers={
                                "Authorization": "Bearer internal-token",
                                "X-Trace-Context": '{"run_id":"run-1","user_id":"u-1"}',
                            },
                        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["data_info"]["backend"], "mineru_api")
        self.assertEqual(body["data_info"]["batch_id"], "batch-1")
        self.assertEqual(body["data_info"]["data_id"], data_id)
        self.assertIn("第一页文本", body["md_results"])
        self.assertEqual(len(body["layout_details"]), 2)

        post_call = mock_client.post.call_args
        self.assertEqual(post_call.args[0], "https://mineru.example/api/v4/file-urls/batch")
        request_json = post_call.kwargs["json"]
        self.assertEqual(request_json["model_version"], "vlm")
        self.assertEqual(request_json["files"][0]["name"], f"{data_id}.pdf")
        self.assertEqual(request_json["files"][0]["data_id"], data_id)
        self.assertIs(request_json["files"][0]["is_ocr"], True)
        self.assertEqual(post_call.kwargs["headers"]["Authorization"], "Bearer mineru-token")

        put_call = mock_client.put.call_args
        self.assertEqual(put_call.args[0], "https://upload.example/signed")
        self.assertNotIn("headers", put_call.kwargs)

    def test_mineru_content_list_v2_fallback_succeeds(self):
        data_id = "run-1-1700000000000-abcdef-b0"
        mock_client = AsyncMock()
        mock_client.post.return_value = self._json_response({
            "code": 0,
            "data": {"batch_id": "batch-1", "file_urls": ["https://upload.example/signed"]},
        })
        mock_client.put.return_value = self._json_response({})
        mock_client.get.return_value = self._json_response({
            "code": 0,
            "data": {"extract_result": [{"data_id": data_id, "state": "done", "full_zip_url": "https://download.example/full.zip"}]},
        })
        mock_client.stream = MagicMock(return_value=self._zip_stream(self._mineru_zip(legacy=False)))
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_mineru_env():
            with patch("app.backends.mineru_api._make_data_id", return_value=data_id):
                with patch("app.backends.mineru_api.httpx.AsyncClient", return_value=mock_cm):
                    with self._client() as client:
                        resp = client.post(
                            "/api/paas/v4/layout_parsing",
                            json=_payload(),
                            headers={"Authorization": "Bearer internal-token"},
                        )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["data_info"]["content_list_version"], "v2")
        self.assertEqual(len(body["layout_details"]), 2)
        self.assertIn("10 mg", body["layout_details"][1][0]["content"])
        structured = body["structured_content"]
        self.assertEqual(structured["schema_version"], "mineru_structured_content/v1")
        self.assertEqual(structured["table_count"], 1)
        table = structured["tables"][0]
        self.assertEqual(table["bbox"], [10.0, 20.0, 300.0, 180.0])
        self.assertIn("rowspan", table["content"]["html"])
        self.assertEqual(table["content"]["caption"], ["表 1 妊娠期用药"])
        self.assertEqual(table["content"]["footnote"], ["注：需个体化评估"])
        self.assertEqual(table["content"]["image_source"], "images/table-1.png")
        self.assertEqual(table["content"]["table_type"], "standard")

    def test_mineru_v2_page_arrays_preserve_physical_page_count(self):
        from app.backends.mineru_common import _content_list_to_pages, extract_structured_content

        payload = [
            [
                {
                    "type": "paragraph",
                    "content": {
                        "paragraph_content": [
                            {"type": "text", "content": "第一页正文"},
                        ],
                    },
                },
                {
                    "type": "title",
                    "content": {
                        "title_content": [
                            {"type": "text", "content": "第一页标题"},
                        ],
                    },
                },
            ],
            [
                {
                    "type": "table",
                    "content": {
                        "html": "<table><tr><td>第二页表格</td></tr></table>",
                        "table_caption": [
                            {"type": "text", "content": "表 1"},
                        ],
                    },
                },
            ],
            [
                {
                    "type": "list",
                    "content": {
                        "list_items": [
                            [{"type": "text", "content": "第三页条目一"}],
                            [{"type": "text", "content": "第三页条目二"}],
                        ],
                    },
                },
            ],
        ]

        pages = _content_list_to_pages(payload, content_list_version="v2")
        structured = extract_structured_content(payload, content_list_version="v2")

        self.assertEqual(pages, ["第一页正文\n\n第一页标题", "第二页表格", "第三页条目一\n第三页条目二"])
        self.assertEqual([page["page_idx"] for page in structured["pages"]], [0, 1, 2])
        self.assertEqual(structured["table_count"], 1)
        self.assertEqual(structured["tables"][0]["page_idx"], 1)
        self.assertEqual(structured["tables"][0]["content"]["caption"], ["表 1"])

    def test_mineru_v2_empty_page_still_preserves_physical_page_slot(self):
        from app.backends.mineru_common import _content_list_to_pages

        pages = _content_list_to_pages(
            [
                [{"type": "paragraph", "content": {"paragraph_content": [{"type": "text", "content": "第一页"}]}}],
                [],
            ],
            content_list_version="v2",
        )

        self.assertEqual(pages, ["第一页", ""])

    def test_mineru_prefers_v2_when_zip_contains_both_contracts(self):
        from app.backends.mineru_api import _read_content_list

        content, version = _read_content_list(
            {
                "content_list.json": json.dumps([{"type": "text", "text": "legacy"}]).encode(),
                "nested/content_list_v2.json": json.dumps({"pages": [{"page_idx": 0, "paragraphs": []}]}).encode(),
            }
        )
        self.assertEqual(version, "v2")
        self.assertIn("pages", content)

    def test_mineru_structured_contract_keeps_cross_page_and_missing_bbox_tables(self):
        from app.backends.mineru_common import extract_structured_content

        payload = {
            "pages": [
                {
                    "page_idx": 0,
                    "paragraphs": [
                        {
                            "type": "table",
                            "bbox": [1, 2, 3, 4],
                            "content": {"html": "<table><tr><td>A</td></tr></table>", "table_caption": ["表 2"]},
                        }
                    ],
                },
                {
                    "page_idx": 1,
                    "paragraphs": [
                        {
                            "type": "table",
                            "content": {"html": "<table><tr><td>B</td></tr></table>", "table_caption": ["表 2"]},
                        }
                    ],
                },
            ]
        }
        structured = extract_structured_content(payload, content_list_version="v2")
        self.assertEqual(structured["table_count"], 2)
        self.assertEqual([table["page_idx"] for table in structured["tables"]], [0, 1])
        self.assertEqual(structured["tables"][0]["bbox"], [1.0, 2.0, 3.0, 4.0])
        self.assertIsNone(structured["tables"][1]["bbox"])
        self.assertIn("<table>", structured["tables"][1]["content"]["html"])

    def test_mineru_poll_timeout_is_not_retryable(self):
        data_id = "run-1-1700000000000-abcdef-b0"
        mock_client = AsyncMock()
        mock_client.post.return_value = self._json_response({
            "code": 0,
            "data": {"batch_id": "batch-1", "file_urls": ["https://upload.example/signed"]},
        })
        mock_client.put.return_value = self._json_response({})
        mock_client.get.return_value = self._json_response({
            "code": 0,
            "data": {"extract_result": [{"data_id": data_id, "state": "running"}]},
        })
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_mineru_env(MINERU_POLL_TIMEOUT_SECONDS="0.001", MINERU_POLL_INTERVAL_SECONDS="0.001"):
            with patch("app.backends.mineru_api._make_data_id", return_value=data_id):
                with patch("app.backends.mineru_api.httpx.AsyncClient", return_value=mock_cm):
                    with self._client() as client:
                        resp = client.post(
                            "/api/paas/v4/layout_parsing",
                            json=_payload(),
                            headers={"Authorization": "Bearer internal-token"},
                        )

        self.assertEqual(resp.status_code, 504)
        self.assertEqual(resp.json()["error"]["type"], "backend_timeout")
        self.assertIs(resp.json()["error"]["retryable"], False)

    def test_mineru_result_5xx_after_batch_is_not_backend_retryable(self):
        data_id = "run-1-1700000000000-abcdef-b0"
        mock_client = AsyncMock()
        mock_client.post.return_value = self._json_response({
            "code": 0,
            "data": {"batch_id": "batch-1", "file_urls": ["https://upload.example/signed"]},
        })
        mock_client.put.return_value = self._json_response({})
        mock_client.get.return_value = self._json_response({"error": "temporary"}, status_code=500)
        mock_client.stream = MagicMock()
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_mineru_env():
            with patch("app.backends.mineru_api._make_data_id", return_value=data_id):
                with patch("app.backends.mineru_api.httpx.AsyncClient", return_value=mock_cm):
                    with self._client() as client:
                        resp = client.post(
                            "/api/paas/v4/layout_parsing",
                            json=_payload(),
                            headers={"Authorization": "Bearer internal-token"},
                        )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error"]["type"], "backend_server_error")
        self.assertIs(resp.json()["error"]["retryable"], False)
        mock_client.stream.assert_not_called()

    def test_mineru_zip_download_failure_after_batch_is_not_backend_retryable(self):
        data_id = "run-1-1700000000000-abcdef-b0"
        mock_client = AsyncMock()
        mock_client.post.return_value = self._json_response({
            "code": 0,
            "data": {"batch_id": "batch-1", "file_urls": ["https://upload.example/signed"]},
        })
        mock_client.put.return_value = self._json_response({})
        mock_client.get.return_value = self._json_response({
            "code": 0,
            "data": {"extract_result": [{"data_id": data_id, "state": "done", "full_zip_url": "https://download.example/full.zip"}]},
        })
        mock_client.stream = MagicMock(return_value=self._zip_stream(b"server error", status_code=502))
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_mineru_env():
            with patch("app.backends.mineru_api._make_data_id", return_value=data_id):
                with patch("app.backends.mineru_api.httpx.AsyncClient", return_value=mock_cm):
                    with self._client() as client:
                        resp = client.post(
                            "/api/paas/v4/layout_parsing",
                            json=_payload(),
                            headers={"Authorization": "Bearer internal-token"},
                        )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error"]["type"], "backend_download_failed")
        self.assertIs(resp.json()["error"]["retryable"], False)

    def _post_mineru_done_with_zip(
        self,
        zip_bytes: bytes,
        *,
        env_overrides: dict | None = None,
        stream_headers: dict | None = None,
    ):
        data_id = "run-1-1700000000000-abcdef-b0"
        mock_client = AsyncMock()
        mock_client.post.return_value = self._json_response({
            "code": 0,
            "data": {"batch_id": "batch-1", "file_urls": ["https://upload.example/signed"]},
        })
        mock_client.put.return_value = self._json_response({})
        mock_client.get.return_value = self._json_response({
            "code": 0,
            "data": {"extract_result": [{"data_id": data_id, "state": "done", "full_zip_url": "https://download.example/full.zip"}]},
        })
        mock_client.stream = MagicMock(return_value=self._zip_stream(zip_bytes, headers=stream_headers))
        mock_cm = AsyncMock()
        mock_cm.__aenter__.return_value = mock_client
        mock_cm.__aexit__.return_value = False

        with self._use_mineru_env(**(env_overrides or {})):
            with patch("app.backends.mineru_api._make_data_id", return_value=data_id):
                with patch("app.backends.mineru_api.httpx.AsyncClient", return_value=mock_cm):
                    with self._client() as client:
                        return client.post(
                            "/api/paas/v4/layout_parsing",
                            json=_payload(),
                            headers={"Authorization": "Bearer internal-token"},
                        )

    def test_mineru_rejects_unsafe_zip_member(self):
        resp = self._post_mineru_done_with_zip(self._mineru_zip(unsafe_name="../evil.txt"))

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error"]["type"], "backend_invalid_zip")
        self.assertIs(resp.json()["error"]["retryable"], False)

    def test_mineru_rejects_duplicate_zip_member(self):
        resp = self._post_mineru_done_with_zip(self._mineru_zip(duplicate_member=True))

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error"]["type"], "backend_invalid_zip")
        self.assertIs(resp.json()["error"]["retryable"], False)

    def test_mineru_rejects_uncompressed_zip_over_limit(self):
        resp = self._post_mineru_done_with_zip(
            self._mineru_zip(large_uncompressed=True),
            env_overrides={"MINERU_ZIP_MAX_UNCOMPRESSED_MB": "1"},
        )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error"]["type"], "backend_invalid_zip")
        self.assertIs(resp.json()["error"]["retryable"], False)

    def test_mineru_rejects_compressed_zip_download_over_limit(self):
        resp = self._post_mineru_done_with_zip(
            b"x" * (1024 * 1024 + 1),
            env_overrides={"MINERU_ZIP_MAX_COMPRESSED_MB": "1"},
            stream_headers={"Content-Length": str(1024 * 1024 + 1)},
        )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error"]["type"], "backend_download_too_large")
        self.assertIs(resp.json()["error"]["retryable"], False)

    def test_mineru_rejects_streamed_zip_over_limit_without_content_length(self):
        resp = self._post_mineru_done_with_zip(
            b"x" * (1024 * 1024 + 1),
            env_overrides={"MINERU_ZIP_MAX_COMPRESSED_MB": "1"},
        )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["error"]["type"], "backend_download_too_large")
        self.assertIs(resp.json()["error"]["retryable"], False)


if __name__ == "__main__":
    unittest.main()
