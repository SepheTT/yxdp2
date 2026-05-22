from __future__ import annotations

from typing import Any

import httpx
from pydantic import ValidationError

from app.backends.base import OcrBackendError
from app.config import Settings
from app.models.schemas import LayoutParsingRequest, LayoutParsingResponse


class ZhipuCloudBackend:
    def __init__(self, settings: Settings):
        self._settings = settings

    async def call(
        self,
        req: LayoutParsingRequest,
        *,
        trace_headers: dict[str, str],
    ) -> dict[str, Any]:
        url = self._settings.zhipu_api_base.rstrip("/") + "/layout_parsing"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._settings.zhipu_api_key}",
        }
        request_id = trace_headers.get("X-Request-Id")
        if request_id:
            headers["X-Request-Id"] = request_id

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(self._settings.adapter_backend_timeout)
            ) as client:
                response = await client.post(
                    url,
                    json=req.model_dump(mode="json"),
                    headers=headers,
                )
        except httpx.TimeoutException as exc:
            raise OcrBackendError(504, "backend_timeout", "OCR backend timed out") from exc
        except httpx.HTTPError as exc:
            raise OcrBackendError(502, "backend_http_error", str(exc)) from exc

        if 400 <= response.status_code < 500:
            raise OcrBackendError(
                502,
                "backend_client_error",
                f"OCR backend returned HTTP {response.status_code}: {response.text[:500]}",
            )
        if response.status_code >= 500:
            raise OcrBackendError(
                502,
                "backend_server_error",
                f"OCR backend returned HTTP {response.status_code}",
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise OcrBackendError(502, "backend_invalid_json", "OCR backend returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise OcrBackendError(502, "backend_invalid_schema", "OCR backend response must be a JSON object")
        try:
            LayoutParsingResponse.model_validate(data)
        except ValidationError as exc:
            raise OcrBackendError(502, "backend_invalid_schema", str(exc)) from exc
        return data
