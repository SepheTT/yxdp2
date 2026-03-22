from __future__ import annotations

import json
from typing import Any

import httpx

from app.core.config import get_settings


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
        resp = httpx.post(
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=effective_timeout,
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
    settings = get_settings()
    model_name = model or settings.embedding_model_name
    api_key = settings.embedding_api_key or settings.llm_api_key

    if not api_key:
        return [_hash_embed(text, dim=settings.embedding_dim) for text in texts], "placeholder"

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
        resp = httpx.post(
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=effective_timeout,
        )
        resp.raise_for_status()
        body = resp.json()
        data = body.get("data", [])
        data.sort(key=lambda item: item.get("index", 0))
        result = [item["embedding"] for item in data]
        if len(result) == len(texts):
            return result, "remote_ok"
        # Unexpected result count — treat as error
        return [_hash_embed(text, dim=settings.embedding_dim) for text in texts], "error"
    except httpx.TimeoutException:
        return [_hash_embed(text, dim=settings.embedding_dim) for text in texts], "timeout"
    except Exception:
        return [_hash_embed(text, dim=settings.embedding_dim) for text in texts], "error"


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
