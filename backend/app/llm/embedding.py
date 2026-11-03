from __future__ import annotations

import json
import time
from typing import Any

import httpx

from app.core.config import get_settings
from app.retrieval.remote_reranker import first_attempt_seconds

# A provider behind a load balancer with a stalled upstream hangs random
# requests until the timeout (11-02: about 1 in 12, sometimes twice in a row),
# so a short request is sent again after a first wait sized like the remote
# reranker's (healthy query embeddings take 0.13-0.35 s), doubling each time
# until the caller's time runs out; the interactive 3.5 s budget keeps room for
# a second try. Bulk ingest batches (healthy 64 x ~700 chars: 0.6-1.0 s) get a
# longer first wait; a single 30 s attempt left about one ingest batch in four
# on hash placeholders during the 11-03 stall.
RETRY_MAX_TEXTS = 8
BULK_FIRST_ATTEMPT_SECONDS = 5.0


def _post(url: str, payload: dict, headers: dict, timeout: float) -> httpx.Response:
    deadline = time.monotonic() + timeout
    chars = sum(len(text) for text in payload["input"])
    attempt = (first_attempt_seconds(chars) if len(payload["input"]) <= RETRY_MAX_TEXTS
               else max(BULK_FIRST_ATTEMPT_SECONDS, 3 * first_attempt_seconds(chars)))
    while True:
        remaining = deadline - time.monotonic()
        try:
            return httpx.post(url, json=payload, headers=headers, timeout=min(attempt, remaining))
        except httpx.TimeoutException:
            if deadline - time.monotonic() <= 0.05:
                raise
            attempt *= 2


def _embedding_url(base: str) -> str:
    normalized = base.rstrip("/")
    if normalized.endswith("/embeddings"):
        return normalized
    # Match any version prefix: /v1, /v4, etc.
    import re
    if re.search(r"/v\d+$", normalized):
        return f"{normalized}/embeddings"
    return f"{normalized}/v1/embeddings"


def embed_texts(texts: list[str], *, model: str | None = None, timeout: float | None = None) -> list[list[float]]:
    """Call Qwen3-Embedding (or compatible) API to generate embeddings.

    Falls back to a deterministic hash-based placeholder when no API key is set
    or the remote call fails, ensuring the workflow never hard-fails on embedding.

    Args:
        timeout: Per-call HTTP timeout in seconds. Overrides the global
                 ``embedding_timeout_seconds`` setting when provided, allowing
                 callers (e.g. LinearRAG entity activation) to enforce a tighter
                 budget without leaving background requests running.
    """
    settings = get_settings()
    model_name = model or settings.embedding_model_name
    api_key = settings.embedding_api_key or settings.llm_api_key

    if not api_key:
        return [_hash_embed(text, dim=settings.embedding_dim) for text in texts]

    url = _embedding_url(settings.embedding_api_base or settings.llm_api_base)
    payload = {
        "model": model_name,
        "input": texts,
        "encoding_format": "float",
    }
    if settings.embedding_dim and settings.embedding_dim != 1024:
        payload["dimensions"] = settings.embedding_dim

    effective_timeout = timeout if timeout is not None else settings.embedding_timeout_seconds
    try:
        resp = _post(
            url,
            payload,
            {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            effective_timeout,
        )
        resp.raise_for_status()
        body = resp.json()
        data = body.get("data", [])
        data.sort(key=lambda item: item.get("index", 0))
        result = [item["embedding"] for item in data]
        if len(result) == len(texts):
            return result
        # Fallback: API returned unexpected result count
        return [_hash_embed(text, dim=settings.embedding_dim) for text in texts]
    except Exception as exc:
        # When the caller passed an explicit timeout, re-raise httpx timeout
        # exceptions so they can distinguish "timed out" from "other error".
        # This preserves the "never fails" contract for default-timeout callers
        # while giving LinearRAG the ability to detect and handle timeouts.
        if timeout is not None and isinstance(exc, httpx.TimeoutException):
            raise
        return [_hash_embed(text, dim=settings.embedding_dim) for text in texts]


def embed_texts_with_status(
    texts: list[str], *, model: str | None = None, timeout: float | None = None
) -> tuple[list[list[float]], str]:
    """Return (vectors, status) with explicit status for callers that need
    to distinguish real embeddings from fallback placeholders.

    status: "remote_ok" | "timeout" | "error" | "placeholder"

    Unlike embed_texts() which silently falls back to hash placeholders,
    this function preserves the failure reason so callers (e.g. skill matching)
    can decide whether to use the vectors for ranking.
    """
    vectors, status, _diagnostic = embed_texts_with_diagnostics(
        texts,
        model=model,
        timeout=timeout,
    )
    return vectors, status


def embed_texts_with_diagnostics(
    texts: list[str], *, model: str | None = None, timeout: float | None = None
) -> tuple[list[list[float]], str, dict[str, Any]]:
    """Default-Agent diagnostic variant with a bounded, secret-free taxonomy."""

    settings = get_settings()
    model_name = model or settings.embedding_model_name
    api_key = settings.embedding_api_key or settings.llm_api_key

    if not api_key:
        return (
            [_hash_embed(text, dim=settings.embedding_dim) for text in texts],
            "placeholder",
            {"failure_kind": "no_api_key"},
        )

    url = _embedding_url(settings.embedding_api_base or settings.llm_api_base)
    payload = {
        "model": model_name,
        "input": texts,
        "encoding_format": "float",
    }
    if settings.embedding_dim and settings.embedding_dim != 1024:
        payload["dimensions"] = settings.embedding_dim

    effective_timeout = timeout if timeout is not None else settings.embedding_timeout_seconds
    fallback = lambda: [_hash_embed(text, dim=settings.embedding_dim) for text in texts]
    try:
        resp = _post(
            url,
            payload,
            {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            effective_timeout,
        )
    except httpx.TimeoutException:
        return fallback(), "timeout", {"failure_kind": "timeout"}
    except httpx.RequestError:
        return fallback(), "error", {"failure_kind": "transport"}
    except Exception:
        return fallback(), "error", {"failure_kind": "adapter_error"}

    try:
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return fallback(), "error", {
            "failure_kind": "http_status",
            "http_status": int(exc.response.status_code),
        }
    except Exception:
        return fallback(), "error", {"failure_kind": "http_status"}

    try:
        body = resp.json()
    except Exception:
        return fallback(), "error", {"failure_kind": "response_shape"}
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return fallback(), "error", {"failure_kind": "response_shape"}
    data = list(body["data"])
    try:
        data.sort(key=lambda item: item.get("index", 0))
        result = [item["embedding"] for item in data]
    except (AttributeError, KeyError, TypeError):
        return fallback(), "error", {"failure_kind": "response_shape"}
    if len(result) != len(texts):
        return fallback(), "error", {"failure_kind": "result_count"}
    if any(not isinstance(vector, list) for vector in result):
        return fallback(), "error", {"failure_kind": "response_shape"}
    return result, "remote_ok", {"failure_kind": None}


def embed_single(text: str, *, model: str | None = None) -> list[float]:
    """Convenience wrapper for embedding a single text."""
    results = embed_texts([text], model=model)
    return results[0] if results else _hash_embed(text)


def _hash_embed(text: str, dim: int = 256) -> list[float]:
    """Deterministic placeholder embedding for dev/mock mode."""
    import hashlib
    import math

    h = hashlib.sha256(text.encode("utf-8")).digest()
    raw = []
    for i in range(dim):
        byte_val = h[i % len(h)]
        raw.append(float(byte_val) / 255.0 * 2.0 - 1.0)
    norm = math.sqrt(sum(v * v for v in raw)) or 1.0
    return [v / norm for v in raw]
