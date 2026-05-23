from __future__ import annotations

import asyncio
import base64
import logging
import uuid
from typing import Any

import httpx
from pydantic import ValidationError

from app.backends.base import OcrBackendError
from app.config import Settings
from app.models.schemas import LayoutParsingRequest, LayoutParsingResponse

logger = logging.getLogger(__name__)

_PDF_DATA_URI_PREFIX = "data:application/pdf;base64,"


class VllmBackend:
    def __init__(self, settings: Settings):
        self._settings = settings

    async def call(
        self,
        req: LayoutParsingRequest,
        *,
        trace_headers: dict[str, str],
    ) -> dict[str, Any]:
        pdf_bytes = _decode_pdf_data_uri(req.file)
        page_data_uris = _render_pdf_pages(
            pdf_bytes,
            dpi=self._settings.vllm_render_dpi,
            max_pages=self._settings.vllm_max_pages,
        )
        request_id = trace_headers.get("X-Request-Id") or f"adapter-{uuid.uuid4().hex}"

        try:
            page_texts, usage = await asyncio.wait_for(
                self._ocr_pages(page_data_uris, request_id=request_id),
                timeout=self._settings.vllm_total_timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            logger.warning(
                "vllm OCR total timeout request_id=%s pages=%d timeout=%ss",
                request_id,
                len(page_data_uris),
                self._settings.vllm_total_timeout_seconds,
            )
            raise OcrBackendError(504, "backend_timeout", "OCR backend batch timed out") from exc

        data = _normalize_layout_response(
            page_texts=page_texts,
            usage=usage,
            request_id=request_id,
            model=self._settings.vllm_model,
        )
        try:
            LayoutParsingResponse.model_validate(data)
        except ValidationError as exc:
            raise OcrBackendError(502, "backend_invalid_schema", str(exc)) from exc
        return data

    async def _ocr_pages(
        self,
        page_data_uris: list[str],
        *,
        request_id: str,
    ) -> tuple[list[str], dict[str, int]]:
        sem = asyncio.Semaphore(self._settings.vllm_concurrency)
        headers = self._request_headers(request_id)
        timeout = httpx.Timeout(self._settings.vllm_page_timeout_seconds)
        async with httpx.AsyncClient(timeout=timeout) as client:

            async def one(idx: int, page_data_uri: str) -> tuple[int, str, dict[str, Any]]:
                async with sem:
                    text, usage = await self._chat_completion_page(
                        client,
                        page_data_uri,
                        headers=headers,
                        page_no=idx + 1,
                    )
                    return idx, text, usage

            tasks = [one(idx, page) for idx, page in enumerate(page_data_uris)]
            results = await asyncio.gather(*tasks, return_exceptions=False)

        ordered = sorted(results, key=lambda item: item[0])
        return [text for _, text, _ in ordered], _sum_usage([usage for _, _, usage in ordered])

    def _request_headers(self, request_id: str) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "X-Request-Id": request_id,
        }
        if self._settings.vllm_key:
            headers["Authorization"] = f"Bearer {self._settings.vllm_key}"
        return headers

    async def _chat_completion_page(
        self,
        client: httpx.AsyncClient,
        page_data_uri: str,
        *,
        headers: dict[str, str],
        page_no: int,
    ) -> tuple[str, dict[str, Any]]:
        payload = {
            "model": self._settings.vllm_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": self._settings.vllm_prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": page_data_uri, "detail": "high"},
                        },
                    ],
                }
            ],
            "temperature": 0,
            "stream": False,
        }
        try:
            response = await client.post(self._settings.vllm_url, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise OcrBackendError(504, "backend_timeout", f"OCR backend page {page_no} timed out") from exc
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
        return _extract_chat_text(data), data.get("usage") if isinstance(data.get("usage"), dict) else {}


def _decode_pdf_data_uri(file_uri: str) -> bytes:
    if not file_uri.startswith(_PDF_DATA_URI_PREFIX):
        raise OcrBackendError(502, "backend_invalid_schema", "file must be a PDF data URI")
    encoded = file_uri[len(_PDF_DATA_URI_PREFIX):]
    try:
        return base64.b64decode(encoded, validate=True)
    except Exception as exc:
        raise OcrBackendError(502, "backend_invalid_schema", "file contains invalid base64") from exc


def _render_pdf_pages(pdf_bytes: bytes, *, dpi: int, max_pages: int) -> list[str]:
    try:
        import fitz
    except Exception as exc:
        raise OcrBackendError(502, "backend_unavailable", "PyMuPDF is required for vllm OCR") from exc

    doc = None
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        page_count = len(doc)
        if page_count <= 0:
            raise OcrBackendError(502, "backend_invalid_schema", "PDF has no pages")
        if page_count > max_pages:
            raise OcrBackendError(
                413,
                "page_limit_exceeded",
                f"OCR batch has {page_count} pages, limit is {max_pages}",
            )
        scale = dpi / 72.0
        matrix = fitz.Matrix(scale, scale)
        pages: list[str] = []
        for page in doc:
            pix = page.get_pixmap(matrix=matrix, alpha=False)
            png = pix.tobytes("png")
            b64 = base64.b64encode(png).decode("ascii")
            pages.append(f"data:image/png;base64,{b64}")
        return pages
    except OcrBackendError:
        raise
    except Exception as exc:
        raise OcrBackendError(502, "backend_invalid_schema", "failed to render PDF pages") from exc
    finally:
        if doc is not None:
            doc.close()


def _extract_chat_text(data: dict[str, Any]) -> str:
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise OcrBackendError(502, "backend_invalid_schema", "OCR backend response missing choices")
    first = choices[0]
    if not isinstance(first, dict):
        raise OcrBackendError(502, "backend_invalid_schema", "OCR backend choice must be an object")
    if isinstance(first.get("text"), str):
        return first["text"]
    message = first.get("message")
    if not isinstance(message, dict):
        raise OcrBackendError(502, "backend_invalid_schema", "OCR backend response missing message")
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if not isinstance(item, dict):
                continue
            text = item.get("text")
            if isinstance(text, str):
                parts.append(text)
                continue
            nested_content = item.get("content")
            if isinstance(nested_content, str):
                parts.append(nested_content)
        return "\n".join(parts)
    raise OcrBackendError(502, "backend_invalid_schema", "OCR backend response content is invalid")


def _sum_usage(usages: list[dict[str, Any]]) -> dict[str, int]:
    result: dict[str, int] = {}
    for usage in usages:
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            value = usage.get(key)
            if isinstance(value, int):
                result[key] = result.get(key, 0) + value
    return result


def _normalize_layout_response(
    *,
    page_texts: list[str],
    usage: dict[str, int],
    request_id: str,
    model: str,
) -> dict[str, Any]:
    return {
        "md_results": "\n\n".join(page_texts),
        "layout_details": [
            [{"index": 0, "content": text, "type": "text"}]
            for text in page_texts
        ],
        "data_info": {
            "num_pages": len(page_texts),
            "backend": "vllm",
            "model": model,
        },
        "usage": usage,
        "request_id": request_id,
    }
