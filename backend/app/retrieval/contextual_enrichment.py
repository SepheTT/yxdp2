"""Contextual enrichment for RAG chunks.

Implements Anthropic's "Contextual Retrieval" technique:
each chunk gets a 2-3 sentence LLM-generated prefix that
situates it within the full document context.

This dramatically improves retrieval relevance because the
chunk embedding now captures document-level context, not just
local fragment semantics.

Usage:
    from app.retrieval.contextual_enrichment import enrich_chunks_with_context

    enriched = enrich_chunks_with_context(
        chunks=[{"text": "...", "page_no": 1}, ...],
        full_document_title="脑卒中诊治指南 2023",
        full_document_summary="本文档为...",
    )
"""
from __future__ import annotations

import logging
from typing import Any

from app.core.config import get_settings

logger = logging.getLogger(__name__)

# Template for generating contextual prefix
_CONTEXT_PROMPT = """你是一个文档分析助手。下面是一篇文档的片段。

文档标题: {doc_title}
文档概述: {doc_summary}

以下是该文档中的一个片段:
---
{chunk_text}
---

请用1-2句话简要说明这个片段在整篇文档中的位置和上下文。
格式: "本段出自《{doc_title}》，讨论了..."
只输出上下文描述，不要重复片段内容。"""


def enrich_chunks_with_context(
    chunks: list[dict[str, Any]],
    *,
    full_document_title: str = "",
    full_document_summary: str = "",
    batch_size: int = 10,
) -> list[dict[str, Any]]:
    """Add contextual prefix to each chunk using LLM.

    Args:
        chunks: List of chunk dicts, each with 'text' key.
        full_document_title: Title of the source document.
        full_document_summary: Brief summary of the document (first ~500 chars).
        batch_size: Process chunks in batches to limit API calls.

    Returns:
        Same chunks with 'context_prefix' and 'enriched_text' fields added.
    """
    settings = get_settings()
    if not settings.llm_enabled:
        # Skip enrichment if LLM is disabled
        for chunk in chunks:
            chunk["context_prefix"] = ""
            chunk["enriched_text"] = chunk.get("text", "")
        return chunks

    # Truncate summary for prompt efficiency
    doc_summary = (full_document_summary or "（未提供概述）")[:500]
    doc_title = full_document_title or "未知文档"

    enriched: list[dict[str, Any]] = []
    for i in range(0, len(chunks), batch_size):
        batch = chunks[i : i + batch_size]
        for chunk in batch:
            chunk_text = str(chunk.get("text", ""))[:800]  # Limit for prompt
            prefix = _generate_context_prefix(
                chunk_text=chunk_text,
                doc_title=doc_title,
                doc_summary=doc_summary,
            )
            chunk["context_prefix"] = prefix
            chunk["enriched_text"] = f"{prefix}\n{chunk.get('text', '')}" if prefix else chunk.get("text", "")
            enriched.append(chunk)

    return enriched


def _generate_context_prefix(
    chunk_text: str,
    doc_title: str,
    doc_summary: str,
) -> str:
    """Generate a contextual prefix for a single chunk."""
    try:
        from app.llm.client import call_llm

        prompt = _CONTEXT_PROMPT.format(
            doc_title=doc_title,
            doc_summary=doc_summary,
            chunk_text=chunk_text,
        )
        response = call_llm(
            prompt=prompt,
            system_prompt="你是文档分析助手，用中文简洁回答。",
            max_tokens=150,
            temperature=0.1,
        )
        prefix = str(response or "").strip()
        # Sanity check: prefix should be short
        if len(prefix) > 200:
            prefix = prefix[:200]
        return prefix
    except Exception as exc:
        logger.debug("Context prefix generation failed: %s", exc)
        return ""


def generate_document_summary(
    full_text: str,
    *,
    max_input_chars: int = 3000,
) -> str:
    """Generate a brief summary of the full document for context enrichment."""
    try:
        from app.llm.client import call_llm

        truncated = full_text[:max_input_chars]
        response = call_llm(
            prompt=f"请用2-3句话概括以下文档的主要内容：\n\n{truncated}",
            system_prompt="你是文档分析助手。",
            max_tokens=200,
            temperature=0.1,
        )
        return str(response or "").strip()
    except Exception:
        return ""
