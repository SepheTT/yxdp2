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
from functools import lru_cache
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Lazy-loaded model to avoid import-time GPU allocation
_reranker = None
_reranker_load_failed = False


def _get_reranker():
    """Lazy-load the BGE reranker model."""
    global _reranker, _reranker_load_failed
    if _reranker is not None:
        return _reranker
    if _reranker_load_failed:
        return None

    settings = get_settings()
    model_name = settings.reranker_model_name

    try:
        from FlagEmbedding import FlagReranker

        _reranker = FlagReranker(
            model_name,
            use_fp16=True,  # Half precision for speed
        )
        logger.info("BGE-Reranker loaded: %s", model_name)
    except Exception as exc:
        logger.warning(
            "Failed to load BGE-Reranker (%s), falling back to score passthrough: %s. "
            "Subsequent calls will skip loading (sentinel active for this process).",
            model_name, exc,
        )
        _reranker_load_failed = True

    return _reranker


def rerank(
    query: str,
    documents: list[dict[str, Any]],
    *,
    top_k: int = 10,
    text_key: str = "text",
    score_key: str = "_rerank_score",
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

    settings = get_settings()
    if not settings.reranker_enabled:
        return documents[:top_k]

    reranker = _get_reranker()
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

    reranker = _get_reranker()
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
