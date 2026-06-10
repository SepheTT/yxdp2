from __future__ import annotations

import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_PROVIDER_LABELS = {
    "mineru_api": "MinerU 精准解析",
    "mineru_selfhost": "院内 MinerU 解析",
    "zhipu_cloud": "旧云 OCR provider",
    "vllm": "院内 VLM OCR",
    "glmocr_sdk": "GLMOCR SDK",
    "unknown": "未知 OCR provider",
}


def get_ocr_adapter_status(*, timeout_seconds: float = 1.5) -> dict[str, Any]:
    """Return sanitized OCR adapter/provider status for settings UI.

    The provider truth lives in the adapter process (`OCR_BACKEND`).  This
    helper intentionally performs one short, non-retried `/ready` request and
    returns only enums/booleans so tokens, API bases, and signed URLs never leak.
    """
    ready_url = _resolve_ready_url()
    if not ready_url:
        return _status(provider="unknown", ready=False, configured=False, error="ready_url_unresolved")

    try:
        payload, status_code = _get_ready_json(ready_url, timeout_seconds=timeout_seconds)
    except Exception:
        logger.info("OCR adapter /ready probe failed", exc_info=True)
        return _status(provider="unknown", ready=False, configured=False, error="adapter_unreachable")

    provider = _safe_provider(payload.get("backend") or payload.get("provider"))
    ready = status_code < 400 and str(payload.get("status") or "").lower() == "ready"
    configured_value = payload.get("configured")
    configured = bool(configured_value) if isinstance(configured_value, bool) else ready
    error = None if ready else "adapter_not_ready"
    return _status(provider=provider, ready=ready, configured=configured, error=error)


def _resolve_ready_url() -> str:
    s = get_settings()
    if s.ocr_adapter_ready_url:
        return s.ocr_adapter_ready_url
    raw = s.vlm_ocr_api_base
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return ""
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, "/ready", "", ""))


def _get_ready_json(url: str, *, timeout_seconds: float) -> tuple[dict[str, Any], int]:
    request = urllib.request.Request(url, method="GET", headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            raw = response.read().decode("utf-8")
            return _loads_object(raw), int(response.status)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return _loads_object(raw), int(exc.code)


def _loads_object(raw: str) -> dict[str, Any]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _safe_provider(value: object) -> str:
    provider = str(value or "").strip().lower()
    return provider if provider in _PROVIDER_LABELS and provider != "unknown" else "unknown"


def _status(*, provider: str, ready: bool, configured: bool, error: str | None) -> dict[str, Any]:
    provider = _safe_provider(provider)
    return {
        "ocr_provider": provider,
        "ocr_provider_label": _PROVIDER_LABELS.get(provider, _PROVIDER_LABELS["unknown"]),
        "ocr_provider_configured": bool(configured),
        "ocr_adapter_ready": bool(ready),
        "ocr_adapter_reachable": provider != "unknown" or error == "adapter_not_ready",
        "ocr_adapter_error": error,
        "ocr_provider_runtime_switchable": False,
    }
