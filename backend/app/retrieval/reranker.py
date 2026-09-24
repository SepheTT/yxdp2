"""BGE-Reranker cross-encoder for evidence re-ranking.

After initial vector retrieval returns Top-K candidates, this module
re-scores them with a cross-encoder model for much higher precision.
Typical improvement: +30-40% accuracy on relevant evidence selection.

Usage:
    from app.retrieval.reranker import rerank
    hits = rerank(query="阿司匹林禁忌", documents=raw_hits, top_k=10)
"""
from __future__ import annotations

import logging
import math
import time
import copy
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from threading import BoundedSemaphore
from importlib import util as importlib_util
from pathlib import Path
from typing import Any

from app.services.reranker_settings_service import resolve_reranker_settings as get_settings

logger = logging.getLogger(__name__)

# Lazy-loaded model to avoid import-time GPU allocation
_reranker = None
_reranker_load_failed = False
_reranker_last_error = ""
_reranker_scoring_ready = False
_BOUNDED_RERANK_SLOT = BoundedSemaphore(1)
_BOUNDED_RERANK_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kb-rerank")


def rerank_before_deadline(query, documents, *, deadline_monotonic, rerank_fn, **kwargs):
    """Bound optional ranking, not evidence reads or their authorization.

    Native model inference cannot be forcibly interrupted in a Python thread.
    Keep at most one bounded job in flight, never queue more work behind a
    timed-out inference, and never adopt/mutate caller data after the deadline.
    The caller retains the already authorized unranked candidates.
    """
    remaining = deadline_monotonic - time.monotonic()
    if remaining <= 0:
        return None, "deadline_exhausted"
    if not _BOUNDED_RERANK_SLOT.acquire(blocking=False):
        return None, "busy"
    if rerank_fn is rerank:
        kwargs = {**kwargs, "request_timeout_seconds": remaining}
    try:
        future = _BOUNDED_RERANK_EXECUTOR.submit(rerank_fn, query, copy.deepcopy(documents), **kwargs)
    except BaseException:
        _BOUNDED_RERANK_SLOT.release()
        raise
    future.add_done_callback(lambda _: _BOUNDED_RERANK_SLOT.release())
    try:
        result = future.result(timeout=max(0, deadline_monotonic - time.monotonic()))
        if rerank_fn is rerank and result and not any("_rerank_score" in item for item in result):
            return None, "unavailable"
        return (result, None) if time.monotonic() < deadline_monotonic else (None, "deadline_exhausted")
    except FutureTimeout:
        return None, "deadline_exhausted"
_FAST_WARMUP_TEXT_LENGTHS = (
    231, 306, 360, 392, 367, 543, 341, 250, 358,
    392, 129, 280, 208, 265, 167, 396, 69, 204,
)


def _assert_scoring_compatible(reranker: Any) -> float:
    """Run the API surface used in production, not merely model construction."""

    raw = reranker.compute_score(
        [["检索兼容性检查", "检索兼容性检查"]],
        normalize=True,
    )
    if hasattr(raw, "tolist"):
        raw = raw.tolist()
    if isinstance(raw, (list, tuple)):
        if not raw:
            raise RuntimeError("reranker scoring returned no scores")
        raw = raw[0]
    score = float(raw)
    if not math.isfinite(score):
        raise RuntimeError("reranker scoring returned a non-finite score")
    return score


def _get_reranker(settings=None):
    """Lazy-load the BGE reranker model."""
    global _reranker, _reranker_load_failed, _reranker_last_error, _reranker_scoring_ready
    settings = settings or get_settings()
    if getattr(settings, "reranker_backend", "local") == "remote":
        from app.retrieval.remote_reranker import RemoteReranker
        return RemoteReranker(api_base=settings.reranker_api_base, api_key=settings.reranker_api_key,
                              model=settings.reranker_model_name, timeout_seconds=settings.reranker_request_timeout_seconds)
    if _reranker is not None:
        return _reranker
    if _reranker_load_failed:
        return None

    model_name = settings.reranker_model_name
    use_fp16 = bool(getattr(settings, "reranker_use_fp16", False))

    try:
        from FlagEmbedding import FlagReranker
        _reranker = FlagReranker(model_name, use_fp16=use_fp16)
        _reranker_last_error = ""
        logger.info("BGE-Reranker loaded: %s use_fp16=%s", model_name, use_fp16)
    except Exception as exc:
        _reranker_scoring_ready = False
        _reranker_last_error = f"{type(exc).__name__}: {exc}"
        logger.warning(
            "Failed to load BGE-Reranker (%s), falling back to score passthrough: %s. "
            "Subsequent calls will skip loading (sentinel active for this process).",
            model_name, exc,
        )
        _reranker_load_failed = True

    return _reranker


def get_reranker_status(*, load_model: bool = False, runtime_settings=None) -> dict[str, Any]:
    """Return an operational status snapshot for deployment checks."""
    settings = runtime_settings or get_settings()
    model_name = str(getattr(settings, "reranker_model_name", "") or "").strip()
    backend = str(getattr(settings, "reranker_backend", "local"))
    package_available = backend == "remote" or importlib_util.find_spec("FlagEmbedding") is not None
    model_path = Path(model_name).expanduser() if model_name else None
    model_is_local_path = bool(
        model_path and (model_name.startswith("/") or model_name.startswith(".") or model_name.startswith("~"))
    )
    model_path_exists = bool(model_path and model_path.exists()) if model_is_local_path else None

    status: dict[str, Any] = {
        "enabled": bool(getattr(settings, "reranker_enabled", False)),
        "backend": backend,
        "config_version": getattr(settings, "config_version", 0),
        "model_name": model_name,
        "package": "remote /v1/rerank" if backend == "remote" else "FlagEmbedding",
        "package_available": package_available,
        "use_fp16": bool(getattr(settings, "reranker_use_fp16", False)),
        "model_is_local_path": model_is_local_path if backend == "local" else False,
        "model_path_exists": model_path_exists if backend == "local" else None,
        "loaded": _reranker is not None,
        "load_failed": _reranker_load_failed,
        "last_error": _reranker_last_error,
        "load_attempted": False,
        "scoring_checked": False,
        "scoring_ready": bool(_reranker is not None and _reranker_scoring_ready),
    }

    if load_model and status["enabled"]:
        status["load_attempted"] = True
        reranker = _get_reranker(settings)
        status["loaded"] = reranker is not None
        status["load_failed"] = _reranker_load_failed
        status["last_error"] = _reranker_last_error

    return status


def assert_reranker_ready(*, load_model: bool = True) -> dict[str, Any]:
    """Raise RuntimeError if enabled BGE reranking cannot run."""
    global _reranker_scoring_ready
    settings = get_settings()
    status = get_reranker_status(load_model=False, runtime_settings=settings)
    if not status["enabled"]:
        return status
    if not status["package_available"]:
        raise RuntimeError("FlagEmbedding is not installed in this Python environment")
    if status["model_is_local_path"] and not status["model_path_exists"]:
        raise RuntimeError(f"local reranker model path does not exist: {status['model_name']}")
    if load_model:
        reranker = _get_reranker(settings)
        status["load_attempted"] = True
        status["loaded"] = reranker is not None
        status["load_failed"] = _reranker_load_failed
        status["last_error"] = _reranker_last_error
    if load_model and not status["loaded"]:
        raise RuntimeError(status.get("last_error") or "BGE reranker failed to load")
    if load_model:
        status["scoring_checked"] = True
        try:
            status["scoring_probe_score"] = _assert_scoring_compatible(reranker)
            status["scoring_ready"] = True
            _reranker_scoring_ready = True
        except Exception as exc:
            _reranker_scoring_ready = False
            status["last_error"] = f"{type(exc).__name__}: {exc}"
            raise RuntimeError(status["last_error"]) from exc
    return status


def warm_fast_answer_reranker_batch() -> dict[str, Any]:
    """Exercise one realistic, user-data-free Fast Answer scoring batch."""
    if getattr(get_settings(), "reranker_backend", "local") == "remote":
        # assert_reranker_ready already exercised a single synthetic pair.
        return {"batch_probe_pair_count": 0, "batch_probe_elapsed_ms": 0.0}
    reranker = _get_reranker()
    if reranker is None:
        raise RuntimeError(_reranker_last_error or "BGE reranker failed to load")
    query = "知识库问题中的事实、条件、阈值和注意事项是什么？"
    seed = "这是用于启动预热的无用户数据知识库候选文本。"
    pairs = [
        [query, (seed * 80)[:length]]
        for length in _FAST_WARMUP_TEXT_LENGTHS
    ]
    started = time.monotonic()
    raw = reranker.compute_score(pairs, normalize=True)
    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    if hasattr(raw, "tolist"):
        raw = raw.tolist()
    if not isinstance(raw, (list, tuple)) or len(raw) != len(pairs):
        raise RuntimeError("reranker batch warmup returned an invalid score count")
    if any(not math.isfinite(float(score)) for score in raw):
        raise RuntimeError("reranker batch warmup returned a non-finite score")
    return {
        "batch_probe_pair_count": len(pairs),
        "batch_probe_elapsed_ms": elapsed_ms,
    }


def is_reranker_ready_in_process(*, runtime_settings=None) -> bool:
    """Return whether this process loaded and exercised the production scorer."""

    if getattr(runtime_settings or get_settings(), "reranker_backend", "local") == "remote":
        return True  # Remote scoring requires no process-local model preload.
    return bool(_reranker is not None and _reranker_scoring_ready)


def rerank(
    query: str,
    documents: list[dict[str, Any]],
    *,
    top_k: int = 10,
    text_key: str = "text",
    score_key: str = "_rerank_score",
    reuse_probe: bool = False,
    request_timeout_seconds: float | None = None,
    runtime_settings=None,
) -> list[dict[str, Any]]:
    """Re-rank documents using BGE cross-encoder.

    Args:
        query: The search query string.
        documents: List of document dicts, each containing a text field.
        top_k: Maximum number of results to return.
        text_key: Key in each document dict containing the text to rank.
        score_key: Key to store the reranker score in results.

    Returns:
        Documents re-sorted by cross-encoder relevance, truncated to top_k.
    """
    if not documents or not query.strip():
        return documents[:top_k]

    settings = runtime_settings or get_settings()
    if not settings.reranker_enabled:
        return documents[:top_k]

    reranker = _get_reranker(settings)
    if reranker is None:
        # Fallback: return original order with existing scores
        return documents[:top_k]

    # Prepare query-document pairs for cross-encoder
    pairs: list[list[str]] = []
    valid_indices: list[int] = []
    for idx, doc in enumerate(documents):
        text = str(doc.get(text_key) or "").strip()
        if text:
            pairs.append([query, text])
            valid_indices.append(idx)

    if not pairs:
        return documents[:top_k]

    try:
        if getattr(settings, "reranker_backend", "local") == "remote":
            scores = reranker.compute_score(pairs, normalize=True, timeout_seconds=request_timeout_seconds)
        elif reuse_probe:
            from app.retrieval.reranker_probe_reuse import score_existing
            scores = score_existing(reranker, pairs, normalize=True)
        else:
            scores = reranker.compute_score(pairs, normalize=True)
        # compute_score returns a single float if only one pair
        if isinstance(scores, (int, float)):
            scores = [scores]

        # Attach scores to documents
        scored_docs: list[dict[str, Any]] = []
        for i, idx in enumerate(valid_indices):
            doc = dict(documents[idx])
            doc[score_key] = float(scores[i])
            scored_docs.append(doc)

        # Sort by reranker score (highest first)
        scored_docs.sort(key=lambda x: x.get(score_key, 0.0), reverse=True)
        return scored_docs[:top_k]

    except Exception as exc:
        logger.warning("Reranker scoring failed, returning original order: %s", exc)
        return documents[:top_k]


def rerank_simple(
    query: str,
    texts: list[str],
    *,
    top_k: int = 10,
) -> list[tuple[int, float]]:
    """Re-rank plain text strings. Returns (original_index, score) pairs."""
    if not texts or not query.strip():
        return [(i, 0.0) for i in range(min(len(texts), top_k))]

    settings = get_settings()
    if not settings.reranker_enabled:
        return [(i, 0.0) for i in range(min(len(texts), top_k))]

    reranker = _get_reranker(settings)
    if reranker is None:
        return [(i, 0.0) for i in range(min(len(texts), top_k))]

    pairs = [[query, t] for t in texts if t.strip()]
    try:
        scores = reranker.compute_score(pairs, normalize=True)
        if isinstance(scores, (int, float)):
            scores = [scores]

        indexed = [(i, float(s)) for i, s in enumerate(scores)]
        indexed.sort(key=lambda x: x[1], reverse=True)
        return indexed[:top_k]
    except Exception:
        return [(i, 0.0) for i in range(min(len(texts), top_k))]
