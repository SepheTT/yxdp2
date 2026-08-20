from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable

from app.core.config import get_settings
from app.llm.embedding import embed_texts_with_diagnostics


_MIN_PROVIDER_RESERVE_SECONDS = 1.9
_MIN_EMBEDDING_ATTEMPT_SECONDS = 0.1


def _is_retryable_failure(status: str, diagnostic: dict[str, Any]) -> bool:
    if status == "timeout":
        return True
    failure_kind = str(diagnostic.get("failure_kind") or "")
    if failure_kind == "transport":
        return True
    http_status = diagnostic.get("http_status")
    return (
        failure_kind == "http_status"
        and isinstance(http_status, int)
        and 500 <= http_status <= 599
    )


@dataclass(frozen=True)
class DefaultAgentQueryEmbedding:
    vector: list[float] | None
    status: str
    trace: dict[str, Any]


def embed_default_agent_query(
    query: str,
    *,
    deadline_monotonic: float,
    embed_fn: Callable[..., Any] = embed_texts_with_diagnostics,
) -> DefaultAgentQueryEmbedding:
    started = time.monotonic()
    settings = get_settings()
    per_attempt = max(
        _MIN_EMBEDDING_ATTEMPT_SECONDS,
        float(settings.default_agent_kb_query_embedding_timeout_seconds),
    )
    attempts: list[dict[str, Any]] = []
    final_status = "budget_exhausted"

    for attempt_index in range(2):
        remaining = float(deadline_monotonic) - time.monotonic()
        available = remaining - _MIN_PROVIDER_RESERVE_SECONDS
        if available < _MIN_EMBEDDING_ATTEMPT_SECONDS:
            final_status = "budget_exhausted"
            break
        timeout = min(per_attempt, available)
        attempt_started = time.monotonic()
        try:
            embed_result = embed_fn(
                [str(query or "").strip()],
                model=settings.embedding_model_name,
                timeout=timeout,
            )
            vectors, status = embed_result[:2]
            diagnostic = (
                dict(embed_result[2])
                if len(embed_result) >= 3 and isinstance(embed_result[2], dict)
                else {"failure_kind": None if status == "remote_ok" else str(status)}
            )
        except Exception as exc:  # Never let a provider adapter escape the lexical fallback.
            vectors = []
            status = (
                "timeout"
                if isinstance(exc, TimeoutError) or "timeout" in type(exc).__name__.lower()
                else "error"
            )
            diagnostic = {
                "failure_kind": "timeout" if status == "timeout" else "adapter_error"
            }
        elapsed_ms = round((time.monotonic() - attempt_started) * 1000, 1)
        vector = vectors[0] if isinstance(vectors, list) and len(vectors) == 1 else None
        if status == "remote_ok" and (
            not isinstance(vector, list)
            or len(vector) != int(settings.embedding_dim)
        ):
            status = "dimension_mismatch"
            vector = None
            diagnostic = {"failure_kind": "dimension_mismatch"}
        attempts.append(
            {
                "attempt": attempt_index + 1,
                "status": str(status),
                "timeout_ms": round(timeout * 1000, 1),
                "elapsed_ms": elapsed_ms,
                "failure_kind": diagnostic.get("failure_kind"),
                **(
                    {"http_status": diagnostic["http_status"]}
                    if isinstance(diagnostic.get("http_status"), int)
                    else {}
                ),
            }
        )
        final_status = str(status)
        if status == "remote_ok" and vector is not None:
            return DefaultAgentQueryEmbedding(
                vector=vector,
                status="remote_ok",
                trace={
                    "attempts": attempts,
                    "attempt_count": len(attempts),
                    "status": "remote_ok",
                    "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
                },
            )
        if not _is_retryable_failure(str(status), diagnostic):
            break

    return DefaultAgentQueryEmbedding(
        vector=None,
        status=final_status,
        trace={
            "attempts": attempts,
            "attempt_count": len(attempts),
            "status": final_status,
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
        },
    )


__all__ = ["DefaultAgentQueryEmbedding", "embed_default_agent_query"]
