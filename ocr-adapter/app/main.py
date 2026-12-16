from __future__ import annotations

import logging
import asyncio
import json
import time
import uuid
import re
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from app.backends.base import OcrBackendError
from app.backends.glmocr_sdk import GlmocrSdkBackend
from app.backends.mineru_api import MineruApiBackend
from app.backends.mineru_selfhost import MineruSelfhostBackend
from app.backends.vllm import VllmBackend
from app.backends.zhipu_cloud import ZhipuCloudBackend
from app.config import AdapterConfigError, Settings, get_settings
from app.models.schemas import LayoutParsingRequest
from app.page_text_candidate import (
    MAX_PNG_BYTES,
    PageTextCandidateError,
    recognize_page_text,
)
from app.timing import current_timing, utc_now
from app.trace import parse_trace_context

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    logging.basicConfig(level=getattr(logging, settings.adapter_log_level.upper(), logging.INFO))
    settings.validate()
    # INFO HTTP client logs contain signed upload/download URLs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    _app.state.mineru_slots = asyncio.Semaphore(settings.ocr_batch_concurrency)
    _app.state.ocr_inflight = 0
    _app.state.page_text_slot = asyncio.Lock()
    yield


app = FastAPI(title="yxdp2 OCR Adapter", version="0.1.0", lifespan=lifespan)


def _backend(settings: Settings):
    if settings.ocr_backend == "zhipu_cloud":
        return ZhipuCloudBackend(settings)
    if settings.ocr_backend == "glmocr_sdk":
        return GlmocrSdkBackend()
    if settings.ocr_backend == "vllm":
        return VllmBackend(settings)
    if settings.ocr_backend == "mineru_api":
        return MineruApiBackend(settings)
    if settings.ocr_backend == "mineru_selfhost":
        return MineruSelfhostBackend(settings)
    raise AdapterConfigError(f"unsupported OCR_BACKEND={settings.ocr_backend}")


def _require_internal_token(authorization: str | None, settings: Settings) -> None:
    expected = f"Bearer {settings.adapter_internal_token}"
    if not authorization or authorization != expected:
        raise HTTPException(status_code=401, detail="invalid adapter token")


@app.exception_handler(OcrBackendError)
async def backend_error_handler(_request: Request, exc: OcrBackendError):
    error = {"type": exc.error_type, "message": exc.message}
    if exc.retryable is not None:
        error["retryable"] = exc.retryable
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": error},
    )


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/ready")
async def ready() -> dict[str, Any]:
    settings = get_settings()
    try:
        settings.validate()
    except AdapterConfigError as exc:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "backend": settings.ocr_backend,
                "error": str(exc),
            },
        )
    return {
        "status": "ready",
        "backend": settings.ocr_backend,
        "provider": settings.ocr_backend,
        "configured": True,
    }


@app.post("/internal/page-text-candidate")
async def page_text_candidate(
    request: Request,
    red_channel: bool = False,
    include_lines: bool = False,
    authorization: str | None = Header(default=None),
):
    _require_internal_token(authorization, get_settings())
    try:
        media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if media_type != "image/png":
            raise PageTextCandidateError("unsupported_media_type", 415)
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                declared_size = int(content_length)
            except ValueError as exc:
                raise PageTextCandidateError("invalid_content_length", 400) from exc
            if declared_size < 0:
                raise PageTextCandidateError("invalid_content_length", 400)
            if declared_size > MAX_PNG_BYTES:
                raise PageTextCandidateError("payload_too_large", 413)

        slot = request.app.state.page_text_slot
        if slot.locked():
            raise PageTextCandidateError("busy")
        async with slot:
            png = bytearray()
            try:
                async with asyncio.timeout(15):
                    async for chunk in request.stream():
                        if len(png) + len(chunk) > MAX_PNG_BYTES:
                            raise PageTextCandidateError("payload_too_large", 413)
                        png.extend(chunk)
            except TimeoutError as exc:
                raise PageTextCandidateError("body_timeout", 408) from exc
            if include_lines:
                return await run_in_threadpool(recognize_page_text, bytes(png), red_channel, include_lines=True)
            return await run_in_threadpool(recognize_page_text, bytes(png), red_channel)
    except PageTextCandidateError as exc:
        return JSONResponse(
            status_code=exc.http_status,
            content={"status": "incomplete", "reason": exc.reason},
        )


@app.post("/api/paas/v4/layout_parsing")
async def layout_parsing(
    payload: LayoutParsingRequest,
    authorization: str | None = Header(default=None),
    x_trace_context: str | None = Header(default=None, alias="X-Trace-Context"),
):
    settings = get_settings()
    trace_headers = parse_trace_context(x_trace_context)
    started = time.monotonic()
    receipt = {
        "event": "ocr_adapter_call", "call_id": uuid.uuid4().hex,
        "backend": settings.ocr_backend, "started_at": utc_now(),
        "page_count": None, "semaphore_wait_seconds": 0.0,
        "create_batch_seconds": 0.0, "upload_seconds": 0.0,
        "submit_seconds": 0.0, "poll_seconds": 0.0,
        "poll_count": 0, "poll_sleep_seconds": 0.0,
        "download_seconds": 0.0, "result_poll_count": 0,
        "normalize_seconds": 0.0, "status": "error",
        "inflight_at_start": getattr(app.state, "ocr_inflight", 0),
    }
    # Only our opaque batch nonce is logged; arbitrary trace IDs may contain PHI.
    batch_id = trace_headers.get("X-Ocr-Batch-Id", "")
    if re.fullmatch(r"[0-9a-f]{32}", batch_id):
        receipt["parser_batch_id"] = batch_id
    call_kind = trace_headers.get("X-Ocr-Call-Kind", "")
    if call_kind in {"batch", "size_split", "table_repair", "page_coverage_repair", "empty_rotation"}:
        receipt["call_kind"] = call_kind
    context = current_timing.set(receipt)
    acquired = False
    entered = False
    waiting = None
    try:
        _require_internal_token(authorization, settings)
        if settings.ocr_backend in {"mineru_api", "mineru_selfhost"}:
            waiting = time.monotonic()
            await app.state.mineru_slots.acquire()
            acquired = True
            receipt["semaphore_wait_seconds"] = round(time.monotonic() - waiting, 6)
        app.state.ocr_inflight = getattr(app.state, "ocr_inflight", 0) + 1
        entered = True
        receipt["inflight_at_acquire"] = app.state.ocr_inflight
        result = await _backend(settings).call(payload, trace_headers=trace_headers)
        if receipt["page_count"] is None:
            count = (result.get("data_info") or {}).get("num_pages")
            if isinstance(count, int):
                receipt["page_count"] = count
        receipt["status"] = "success"
        receipt["http_status"] = 200
        return result
    except asyncio.CancelledError:
        receipt["status"] = "cancelled"
        raise
    except (OcrBackendError, HTTPException) as exc:
        receipt["http_status"] = exc.status_code
        # Error messages/provider payloads are deliberately excluded.
        raise
    finally:
        if waiting is not None and not acquired:
            receipt["semaphore_wait_seconds"] = round(time.monotonic() - waiting, 6)
        if entered:
            app.state.ocr_inflight -= 1
        if acquired:
            app.state.mineru_slots.release()
        receipt["inflight_at_end"] = getattr(app.state, "ocr_inflight", 0)
        receipt["ended_at"] = utc_now()
        receipt["total_seconds"] = round(time.monotonic() - started, 6)
        current_timing.reset(context)
        logger.info("ocr_timing %s", json.dumps(receipt, separators=(",", ":")))
