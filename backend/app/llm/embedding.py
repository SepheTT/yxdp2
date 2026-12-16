from __future__ import annotations

import json
import time
import unicodedata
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
_INDEX_BATCH_MAX_ATTEMPTS = 32  # actual HTTP sends, including timeout retries


class _IndexBatchRequestBudget:
    def __init__(self) -> None:
        self.remaining = _INDEX_BATCH_MAX_ATTEMPTS


def _post(
    url: str, payload: dict, headers: dict, timeout: float, *,
    request_budget: _IndexBatchRequestBudget | None = None,
    use_full_timeout: bool = False,
) -> httpx.Response:
    deadline = time.monotonic() + timeout
    chars = sum(len(text) for text in payload["input"])
    attempt = (first_attempt_seconds(chars) if len(payload["input"]) <= RETRY_MAX_TEXTS
               else max(BULK_FIRST_ATTEMPT_SECONDS, 3 * first_attempt_seconds(chars)))
    if use_full_timeout:
        attempt = timeout
    while True:
        remaining = deadline - time.monotonic()
        if request_budget is not None:
            if request_budget.remaining == 0 or remaining <= 0:
                raise httpx.TimeoutException("embedding HTTP request budget exhausted")
            request_budget.remaining -= 1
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


# Since about 12-08 the remote bge-m3 gateway answers HTTP 502 for some symbol
# combinations ("&&&", "<>>", ...), like a WAF; garbled PDF text layers carry
# them, and one such text failed its whole batch so a record/document got no
# vector index. The set cannot be listed, so normal text is sent unchanged (and
# matches existing indexes); only after a batch is rejected is each text sent
# alone, and a text that still fails alone is sent with its symbols removed.
# If every text fails alone the provider itself is down and the call fails.
_CONTENT_REJECTION_EXCLUDED = {401, 403, 404, 429}
EMPTY_TEXT_PLACEHOLDER = "（无可读文字）"
RETRY_SECONDS_PER_TEXT = 2.0
GATEWAY_BAD_RESPONSE_CODE = "bad_response_status_code"
_INDEX_BATCH_MAX_SPLIT_DEPTH = 8  # a maximum 256-text index window can reach singletons


def strip_to_words(text: str) -> str:
    """Keep only letters/digits (Unicode L*/N*); every other character becomes
    a space and whitespace is merged."""
    kept = "".join(ch if unicodedata.category(ch)[0] in "LN" else " " for ch in text or "")
    return " ".join(kept.split()) or EMPTY_TEXT_PLACEHOLDER


def _request(
    url: str, texts: list[str], model_name: str, dimension: int | None, api_key: str, timeout: float, *,
    request_budget: _IndexBatchRequestBudget | None = None,
    use_full_timeout: bool = False,
) -> tuple[list[list[float]] | None, str, dict[str, Any]]:
    payload = {
        "model": model_name,
        "input": texts,
        "encoding_format": "float",
    }
    if dimension and dimension != 1024:
        payload["dimensions"] = dimension
    try:
        resp = _post(
            url,
            payload,
            {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout,
            request_budget=request_budget,
            use_full_timeout=use_full_timeout,
        )
    except httpx.TimeoutException:
        return None, "timeout", {"failure_kind": "timeout"}
    except httpx.RequestError:
        return None, "error", {"failure_kind": "transport"}
    except Exception:
        return None, "error", {"failure_kind": "adapter_error"}

    try:
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        diagnostic: dict[str, Any] = {
            "failure_kind": "http_status",
            "http_status": int(exc.response.status_code),
        }
        if diagnostic["http_status"] == 403:
            try:
                body = exc.response.json()
            except (ValueError, RecursionError):
                return None, "error", diagnostic
            error = body.get("error") if isinstance(body, dict) else None
            if isinstance(error, dict):
                if error.get("type") == "upstream_error":
                    diagnostic["upstream_rejection"] = True
                elif (error.get("message") == "openai_error"
                      and error.get("type") == GATEWAY_BAD_RESPONSE_CODE
                      and error.get("code") == GATEWAY_BAD_RESPONSE_CODE):
                    diagnostic["gateway_code"] = GATEWAY_BAD_RESPONSE_CODE
        return None, "error", diagnostic
    except Exception:
        return None, "error", {"failure_kind": "http_status"}

    try:
        body = resp.json()
    except Exception:
        return None, "error", {"failure_kind": "response_shape"}
    if not isinstance(body, dict) or not isinstance(body.get("data"), list):
        return None, "error", {"failure_kind": "response_shape"}
    data = list(body["data"])
    try:
        data.sort(key=lambda item: item.get("index", 0))
        result = [item["embedding"] for item in data]
    except (AttributeError, KeyError, TypeError):
        return None, "error", {"failure_kind": "response_shape"}
    if len(result) != len(texts):
        return None, "error", {"failure_kind": "result_count"}
    if any(not isinstance(vector, list) for vector in result):
        return None, "error", {"failure_kind": "response_shape"}
    return result, "remote_ok", {"failure_kind": None}


def _is_content_rejection(diagnostic: dict[str, Any]) -> bool:
    status = diagnostic.get("http_status")
    return isinstance(status, int) and status >= 400 and status not in _CONTENT_REJECTION_EXCLUDED


def _can_split_index_batch(diagnostic: dict[str, Any], *, split_gateway_403: bool, split_timeout: bool) -> bool:
    return ((split_timeout and diagnostic.get("failure_kind") == "timeout")
            or (split_gateway_403 and diagnostic.get("gateway_code") == GATEWAY_BAD_RESPONSE_CODE))


def _retry_index_batch(
    texts: list[str], send, deadline: float, per_request_timeout: float, failure: tuple[str, dict[str, Any]],
    request_budget: _IndexBatchRequestBudget, *, split_gateway_403: bool, split_timeout: bool,
) -> tuple[list[list[float]] | None, str, dict[str, Any]]:
    """Bisect failed batches into contiguous slices under one deadline and send budget."""
    probe_index = None
    probe_vectors = None

    def send_slice(start, stop, slow, parent_failure):
        if stop - start == 1 and start == probe_index:
            return probe_vectors, "remote_ok", {"failure_kind": None}
        remaining = deadline - time.monotonic()
        if request_budget.remaining == 0 or remaining <= 0.05:
            return None, *parent_failure
        seconds = min(per_request_timeout, remaining)
        if slow:
            # Fit ~1 s/text with 2 s overhead, with enough room for slow singletons.
            # Give the slice that time on its first send to avoid repeating slow work.
            seconds = min(seconds, max(BULK_FIRST_ATTEMPT_SECONDS, stop - start + 2))
        result = send(texts[start:stop], seconds, request_budget=request_budget, use_full_timeout=slow)
        if time.monotonic() > deadline:
            return None, "timeout", {"failure_kind": "timeout"}
        return result

    def split(start, stop, depth, parent_failure, slow):
        nonlocal probe_index, probe_vectors
        if request_budget.remaining == 0 or deadline - time.monotonic() <= 0.05:
            return None, *parent_failure
        status, diagnostic = parent_failure
        slow = slow or status == "timeout"
        if probe_vectors is None and diagnostic.get("gateway_code") == GATEWAY_BAD_RESPONSE_CODE:
            # A 403 can mean access denied. Require a successful original-text
            # probe against this provider before splitting a rejection.
            result, status, diagnostic = send_slice(start, start + 1, slow, parent_failure)
            if result is None:
                return None, status, diagnostic
            probe_index, probe_vectors = start, result

        midpoint = (start + stop) // 2
        vectors = []
        for left, right in ((start, midpoint), (midpoint, stop)):
            result, status, diagnostic = send_slice(left, right, slow, parent_failure)
            if (result is None and right - left > 1 and depth < _INDEX_BATCH_MAX_SPLIT_DEPTH
                    and _can_split_index_batch(diagnostic, split_gateway_403=split_gateway_403,
                                               split_timeout=split_timeout)):
                result, status, diagnostic = split(left, right, depth + 1, (status, diagnostic), slow)
            if result is None:
                return None, status, diagnostic
            vectors.extend(result)
        return vectors, "remote_ok", {"failure_kind": None}

    return split(0, len(texts), 1, failure, False)


def _retry_rejected_batch(
    texts: list[str], send, deadline: float, per_text_timeout: float, *,
    require_first_success: bool = False,
) -> tuple[list[list[float]] | None, int, str, dict[str, Any]]:
    """Return (vectors, texts sent with symbols removed, status, diagnostic);
    vectors is None on failure and status/diagnostic then carry the real
    reason of the send that ended the retries."""
    def one(text: str):
        remaining = deadline - time.monotonic()
        if remaining <= 0.05:
            return None, "timeout", {"failure_kind": "timeout"}
        return send([text], min(per_text_timeout, remaining))

    vectors: list[list[float] | None] = [None] * len(texts)
    if len(texts) == 1:
        rejected = [0]  # the rejected batch was this text alone
    else:
        rejected = []
        for index, text in enumerate(texts):
            result, status, diagnostic = one(text)
            if result is not None:
                vectors[index] = result[0]
            elif (index > 0 or not require_first_success) and _is_content_rejection(diagnostic):
                rejected.append(index)
            else:
                return None, 0, status, diagnostic
        if len(rejected) == len(texts):
            return None, 0, status, diagnostic
    for index in rejected:
        result, status, diagnostic = one(strip_to_words(texts[index]))
        if result is None:
            return None, 0, status, diagnostic
        vectors[index] = result[0]
    return vectors, len(rejected), "remote_ok", {"failure_kind": None, "stripped_texts": len(rejected)}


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
    vectors, status, _diagnostic = embed_texts_with_diagnostics(texts, model=model, timeout=timeout)
    # A caller that passed an explicit timeout tells "timed out" from "other
    # error" by the exception; default-timeout callers keep "never fails".
    if timeout is not None and status == "timeout":
        raise httpx.TimeoutException("embedding request timed out")
    return vectors


def embed_texts_with_status(
    texts: list[str], *, model: str | None = None, timeout: float | None = None, split_timeout: bool = False,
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
        split_timeout=split_timeout,
    )
    return vectors, status


def embed_texts_with_diagnostics(
    texts: list[str], *, model: str | None = None, timeout: float | None = None,
    split_gateway_403: bool = False, split_timeout: bool = False,
) -> tuple[list[list[float]], str, dict[str, Any]]:
    """Default-Agent diagnostic variant with a bounded, secret-free taxonomy."""

    settings = get_settings()
    model_name = model or settings.embedding_model_name
    api_key = settings.embedding_api_key or settings.llm_api_key
    fallback = lambda: [_hash_embed(text, dim=settings.embedding_dim) for text in texts]

    if not api_key:
        return fallback(), "placeholder", {"failure_kind": "no_api_key"}

    url = _embedding_url(settings.embedding_api_base or settings.llm_api_base)
    effective_timeout = timeout if timeout is not None else settings.embedding_timeout_seconds
    started = time.monotonic()

    def send(batch: list[str], seconds: float, *, request_budget: _IndexBatchRequestBudget | None = None,
             use_full_timeout: bool = False):
        return _request(url, batch, model_name, settings.embedding_dim, api_key, seconds,
                        request_budget=request_budget, use_full_timeout=use_full_timeout)

    request_budget = _IndexBatchRequestBudget() if (split_gateway_403 or split_timeout) and len(texts) > 1 else None
    result, status, diagnostic = send(texts, effective_timeout, request_budget=request_budget)
    if result is not None:
        return result, status, diagnostic
    # An upstream 403 may signal an authorization failure. Continue splitting
    # only if the first original text succeeds against the same provider.
    upstream_batch = len(texts) > 1 and diagnostic.get("upstream_rejection") is True
    split_batch = request_budget is not None and _can_split_index_batch(
        diagnostic, split_gateway_403=split_gateway_403, split_timeout=split_timeout)
    if split_batch or upstream_batch or _is_content_rejection(diagnostic):
        # The gateway is slow to reject a large batch (12-12: 64 texts, 10 s
        # of a 30 s budget), so bulk calls without an explicit timeout (index
        # writes) give recovery its own budget. Two seconds per text also lets
        # the default 64-text window finish timeout splits at ~1 s/text. A caller that
        # set a timeout (queries, LinearRAG, skill matching) keeps its deadline.
        if timeout is not None or len(texts) == 1:
            deadline = started + effective_timeout
        else:
            recovery_started = time.monotonic()
            if split_batch:
                recovery_started = min(recovery_started, started + effective_timeout)
            deadline = recovery_started + max(
                effective_timeout, RETRY_SECONDS_PER_TEXT * len(texts))
        if split_batch:
            retried, status, diagnostic = _retry_index_batch(
                texts, send, deadline, effective_timeout, (status, diagnostic), request_budget,
                split_gateway_403=split_gateway_403, split_timeout=split_timeout,
            )
        else:
            retried, _stripped, status, diagnostic = _retry_rejected_batch(
                texts, send, deadline, effective_timeout, require_first_success=upstream_batch)
        if retried is not None:
            return retried, status, diagnostic
    return fallback(), status, diagnostic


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
