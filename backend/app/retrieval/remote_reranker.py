"""Bounded /v1/rerank scorer. Configuration is server-owned, never user input."""

from __future__ import annotations

import math
import time
from urllib.parse import urlparse

import httpx

from app.core.config import get_settings
from app.core.forbidden_models import assert_api_base_allowed, assert_model_allowed

# A provider behind a load balancer with one stalled upstream hangs every other
# request, so a stalled first attempt is cut short and retried once on the
# remaining time. The first attempt must still fit a healthy reply, which grows
# with the payload (11-03: 8 short passages 0.15 s, 50 x 600 chars 0.7 s,
# 100 x 600 chars 1.5 s; production pools reach 36 x ~2,200 chars): allow about
# three times the estimate, at least 1 s and at most 3 s.
MIN_FIRST_ATTEMPT_SECONDS = 1.0
MAX_FIRST_ATTEMPT_SECONDS = 3.0
HEALTHY_BASE_SECONDS = 0.15
HEALTHY_CHARS_PER_SECOND = 40_000


def first_attempt_seconds(chars: int) -> float:
    healthy = HEALTHY_BASE_SECONDS + chars / HEALTHY_CHARS_PER_SECOND
    return min(MAX_FIRST_ATTEMPT_SECONDS, max(MIN_FIRST_ATTEMPT_SECONDS, 3 * healthy))


class RemoteReranker:
    def __init__(self, *, api_base: str, api_key: str, model: str, timeout_seconds: float):
        assert_api_base_allowed(api_base, where="remote reranker")
        assert_model_allowed(model, where="remote reranker")
        parsed = urlparse(api_base.rstrip("/"))
        scheme_ok = parsed.scheme == "https" or (
            parsed.scheme == "http" and getattr(get_settings(), "llm_registry_allow_http", False)
        )
        if not scheme_ok or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("remote reranker requires an HTTPS API base")
        if not api_key:
            raise ValueError("remote reranker API key is required")
        if not model or model.startswith(("/", ".", "~")):
            raise ValueError("remote reranker requires a model identifier, not a local path")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("remote reranker timeout must be positive")
        self.url = api_base.rstrip("/") + "/rerank"
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds

    def compute_score(self, pairs: list[list[str]], *, normalize: bool = True, timeout_seconds: float | None = None) -> list[float]:
        if not pairs or any(len(pair) != 2 or not all(isinstance(text, str) and text for text in pair) for pair in pairs):
            raise ValueError("reranker requires nonempty query-document pairs")
        query = pairs[0][0]
        if any(pair[0] != query for pair in pairs):
            raise ValueError("remote reranker requires one query per batch")
        timeout = min(self.timeout_seconds, timeout_seconds) if timeout_seconds is not None else self.timeout_seconds
        if timeout <= 0:
            raise TimeoutError("reranker deadline exhausted")
        body = {
            "model": self.model,
            "query": query,
            "documents": [pair[1] for pair in pairs],
            "top_n": len(pairs),
            "return_documents": False,
        }
        deadline = time.monotonic() + timeout
        chars = len(query) + sum(len(pair[1]) for pair in pairs)
        attempt = min(first_attempt_seconds(chars), timeout / 2)
        try:
            payload = self._post(body, attempt)
        except httpx.TimeoutException:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            payload = self._post(body, remaining)
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list) or len(results) != len(pairs):
            raise ValueError("remote reranker returned incomplete results")
        scores: list[float | None] = [None] * len(pairs)
        for item in results:
            if not isinstance(item, dict):
                raise ValueError("remote reranker returned an invalid result")
            index = item.get("index")
            if type(index) is not int or index < 0 or index >= len(pairs) or scores[index] is not None:
                raise ValueError("remote reranker returned an invalid or duplicate index")
            value = item.get("relevance_score")
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError("remote reranker returned an invalid score")
            score = float(value)
            if not math.isfinite(score) or not 0.0 <= score <= 1.0:
                raise ValueError("remote reranker returned an unnormalized score")
            scores[index] = score
        if any(score is None for score in scores):
            raise ValueError("remote reranker omitted an input")
        # The provider returns relevance scores; no second sigmoid is applied.
        return [float(score) for score in scores]

    def _post(self, body, timeout):
        with httpx.Client(timeout=timeout, follow_redirects=False) as client:
            response = client.post(self.url, headers={"Authorization": f"Bearer {self.api_key}"}, json=body)
            response.raise_for_status()
            return response.json()
