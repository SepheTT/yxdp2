"""Retry policy for replay-safe model requests with explicit HTTP rejection."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import math
import random
import time

import httpx

from app.llm.provider_quota import quota_code

MAX_HTTP_RETRIES = 2
MAX_RETRY_DELAY = 30.0
_TERMINAL_CODES = (
    "quota", "credit", "balance", "billing", "auth", "permission_denied",
    "invalid_api_key", "invalid_token", "context", "length", "token_limit", "too_long", "max_tokens",
)


def _response_object(response):
    try:
        body = response.json()
    except (AttributeError, ValueError, httpx.ResponseNotRead):
        return {}
    return body if isinstance(body, dict) else {}


def has_processing_signs(response):
    body = _response_object(response)
    return any(body.get(key) for key in ("usage", "choices", "id"))


def _retry_after(response):
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        delay = float(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            delay = (date - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
        return min(MAX_RETRY_DELAY, max(0.0, delay))
    return min(MAX_RETRY_DELAY, delay) if math.isfinite(delay) and delay >= 0 else None


def _backoff(retry_index):
    return min(MAX_RETRY_DELAY, 2.0 * 2 ** retry_index + random.uniform(0, 1))


def retry_backoff(response, retry_index):
    """Delay for existing callers that already own their response admission policy."""
    delay = _retry_after(response)
    return _backoff(retry_index) if delay is None else delay


def retry_delay(response, retry_index, *, replay_safe, streaming=False):
    """Return a delay only for an eligible rejection; None means propagate it."""
    if not replay_safe or streaming or retry_index >= MAX_HTTP_RETRIES or response.status_code not in (429, 503):
        return None
    body = _response_object(response)
    if any(body.get(key) for key in ("usage", "choices", "id")) or quota_code(body):
        return None
    error = body.get("error")
    codes = (str(error.get(key) or "").lower() for key in ("code", "type")) if isinstance(error, dict) else ()
    if any(term in code for code in codes for term in _TERMINAL_CODES):
        return None
    delay = _retry_after(response)
    if delay is None and response.status_code == 429:
        return _backoff(retry_index)
    return delay


def post_before_deadline(url, *, deadline, **kwargs):
    """Use cancellable I/O for an admitted replay in a synchronous worker."""
    async def send():
        async with httpx.AsyncClient() as client:
            return await client.post(url, **kwargs)

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise httpx.ReadTimeout("llm_retry_deadline")
    try:
        return asyncio.run(asyncio.wait_for(send(), timeout=remaining))
    except asyncio.TimeoutError as exc:
        raise httpx.ReadTimeout("llm_retry_deadline") from exc
