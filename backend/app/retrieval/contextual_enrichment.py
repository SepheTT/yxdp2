"""Contextual enrichment module (phase-B safe mode).

This module is intentionally default-off.
Previous implementation depended on a removed `call_llm` API,
which made the module stale/broken. We keep a deterministic
implementation here for rollback safety:

- `CONTEXTUAL_ENRICHMENT_ENABLED=false` (default): strict pass-through.
- `CONTEXTUAL_ENRICHMENT_ENABLED=true`: lightweight prefixing without LLM calls.
"""
from __future__ import annotations

import logging
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger(__name__)


def _compact_text(value: str, *, max_len: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > max_len:
        return text[:max_len]
    return text


def _pass_through(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for chunk in chunks:
        item = dict(chunk)
        text = str(item.get("text") or "")
        item["context_prefix"] = ""
        item["enriched_text"] = text
        output.append(item)
    return output


def _build_lightweight_prefix(*, doc_title: str, doc_summary: str) -> str:
    title = _compact_text(doc_title, max_len=50).strip() or "文档"
    summary = _compact_text(doc_summary, max_len=90).strip()
    if summary:
        return f"本段来自《{title}》，背景摘要：{summary}"
    return f"本段来自《{title}》"


def enrich_chunks_with_context(
    chunks: list[dict[str, Any]],
    *,
    full_document_title: str = "",
    full_document_summary: str = "",
    batch_size: int = 10,
    enabled: bool | None = None,
) -> list[dict[str, Any]]:
    """Add contextual prefix to chunks.

    Default behavior is pass-through (feature disabled).
    When enabled, apply lightweight deterministic prefixing.
    """
    _ = batch_size  # Kept for API compatibility.
    settings = get_settings()
    feature_enabled = bool(settings.contextual_enrichment_enabled) if enabled is None else bool(enabled)

    if not feature_enabled:
        return _pass_through(chunks)

    logger.info("contextual enrichment enabled in lightweight mode")
    prefix = _build_lightweight_prefix(
        doc_title=full_document_title,
        doc_summary=full_document_summary,
    )

    enriched: list[dict[str, Any]] = []
    for chunk in chunks:
        item = dict(chunk)
        text = str(item.get("text") or "")
        item["context_prefix"] = prefix
        item["enriched_text"] = f"{prefix}\n{text}" if text else prefix
        enriched.append(item)
    return enriched


def generate_document_summary(
    full_text: str,
    *,
    max_input_chars: int = 3000,
) -> str:
    """Generate a lightweight summary without LLM dependency.

    Returns empty string when contextual enrichment is disabled.
    """
    settings = get_settings()
    if not settings.contextual_enrichment_enabled:
        return ""

    text = _compact_text(full_text, max_len=max_input_chars)
    if not text:
        return ""

    # Keep summary short and deterministic.
    return _compact_text(text, max_len=160)
