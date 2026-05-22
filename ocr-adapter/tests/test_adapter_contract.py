from __future__ import annotations

import importlib
import os
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi.testclient import TestClient


def _payload() -> dict:
    return {
        "model": "glm-ocr",
        "file": "data:application/pdf;base64,JVBERi0xLjQ=",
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


if __name__ == "__main__":
    unittest.main()
