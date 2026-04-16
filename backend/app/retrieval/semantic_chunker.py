"""Semantic chunking based on embedding similarity.

Replaces fixed-size character splitting with semantically-aware
boundaries. Splits text at natural topic transitions detected by
measuring cosine similarity between consecutive sentence embeddings.

This ensures each chunk is:
- Semantically coherent (no mid-sentence breaks)
- Topic-focused (breaks at natural boundaries)
- Configurable in size (soft upper bound)
"""
from __future__ import annotations

import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

# ─── Sentence Splitting ──────────────────────────────────────────────

# Chinese sentence-ending punctuation + western period
_SENTENCE_BOUNDARY = re.compile(r"(?<=[。！？；\n.!?])\s*")


def _split_sentences(text: str) -> list[str]:
    """Split text into sentences by Chinese/English punctuation."""
    parts = _SENTENCE_BOUNDARY.split(text)
    sentences = [s.strip() for s in parts if s.strip()]
    return sentences


# ─── Cosine Similarity ───────────────────────────────────────────────

def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    import math
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


# ─── Semantic Chunker ────────────────────────────────────────────────

def semantic_chunk(
    text: str,
    *,
    max_chunk_tokens: int = 1024,
    similarity_threshold: float = 0.5,
    min_chunk_chars: int = 60,
    embed_fn: Any | None = None,
) -> list[dict[str, Any]]:
    """Split text into semantically coherent chunks.

    Algorithm:
    1. Split text into sentences
    2. Embed each sentence (using embed_fn or fallback)
    3. Calculate similarity between consecutive sentences
    4. Split at points where similarity drops below threshold
    5. Merge small chunks to meet min_chunk_chars

    Args:
        text: Full document text.
        max_chunk_tokens: Soft upper bound for chunk size (in chars * 0.5 est tokens).
        similarity_threshold: Split threshold — lower = more splits.
        min_chunk_chars: Minimum characters per chunk.
        embed_fn: Optional callable(list[str]) -> list[list[float]].

    Returns:
        List of chunk dicts with 'text', 'start_char', 'end_char', 'chunk_method'.
    """
    if not text or not text.strip():
        return []

    sentences = _split_sentences(text)
    if not sentences:
        return [{"text": text, "start_char": 0, "end_char": len(text), "chunk_method": "semantic_single"}]

    # If we can't embed, fall back to paragraph-based splitting
    if embed_fn is None:
        embed_fn = _get_default_embed_fn()

    if embed_fn is None:
        return _paragraph_fallback(text, max_chunk_chars=max_chunk_tokens * 2)

    # Step 1: Embed all sentences
    try:
        embeddings = embed_fn(sentences)
    except Exception as exc:
        logger.warning("Embedding failed for semantic chunking, using paragraph fallback: %s", exc)
        return _paragraph_fallback(text, max_chunk_chars=max_chunk_tokens * 2)

    if not embeddings or len(embeddings) != len(sentences):
        return _paragraph_fallback(text, max_chunk_chars=max_chunk_tokens * 2)

    # Step 2: Compute similarities between consecutive sentences
    similarities: list[float] = []
    for i in range(len(embeddings) - 1):
        sim = _cosine_similarity(embeddings[i], embeddings[i + 1])
        similarities.append(sim)

    # Step 3: Find split points (similarity drops below threshold)
    split_indices: list[int] = []
    for i, sim in enumerate(similarities):
        if sim < similarity_threshold:
            split_indices.append(i + 1)  # Split after sentence i

    # Step 4: Build chunks from split points
    chunk_boundaries = [0] + split_indices + [len(sentences)]
    raw_chunks: list[str] = []
    for i in range(len(chunk_boundaries) - 1):
        start_idx = chunk_boundaries[i]
        end_idx = chunk_boundaries[i + 1]
        chunk_text = "".join(sentences[start_idx:end_idx])
        raw_chunks.append(chunk_text)

    # Step 5: Merge small chunks and enforce max size
    merged = _merge_and_limit(raw_chunks, min_chars=min_chunk_chars, max_chars=max_chunk_tokens * 2)

    # Step 6: Build output with character offsets
    result: list[dict[str, Any]] = []
    offset = 0
    for chunk_text in merged:
        start_char = text.find(chunk_text[:50], offset)
        if start_char == -1:
            start_char = offset
        end_char = start_char + len(chunk_text)
        result.append({
            "text": chunk_text,
            "start_char": start_char,
            "end_char": end_char,
            "chunk_method": "semantic",
        })
        offset = end_char

    return result


def _merge_and_limit(
    chunks: list[str],
    *,
    min_chars: int = 100,
    max_chars: int = 1024,
) -> list[str]:
    """Merge small chunks and split oversized ones."""
    merged: list[str] = []
    buffer = ""

    for chunk in chunks:
        if len(buffer) + len(chunk) <= max_chars:
            buffer += chunk
        else:
            if buffer:
                merged.append(buffer)
            buffer = chunk

        # If buffer exceeds max, flush it
        while len(buffer) > max_chars:
            merged.append(buffer[:max_chars])
            buffer = buffer[max_chars:]

    if buffer:
        merged.append(buffer)

    # Merge tiny trailing chunks
    if len(merged) >= 2 and len(merged[-1]) < min_chars:
        merged[-2] += merged[-1]
        merged.pop()

    return merged


def _paragraph_fallback(text: str, *, max_chunk_chars: int = 1024) -> list[dict[str, Any]]:
    """Fallback: split by paragraph boundaries when embedding is unavailable."""
    paragraphs = re.split(r"\n{2,}", text)
    chunks: list[str] = []
    buffer = ""

    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        if len(buffer) + len(para) + 1 <= max_chunk_chars:
            buffer = buffer + "\n" + para if buffer else para
        else:
            if buffer:
                chunks.append(buffer)
            buffer = para

    if buffer:
        chunks.append(buffer)

    result: list[dict[str, Any]] = []
    offset = 0
    for chunk_text in chunks:
        start = text.find(chunk_text[:50], offset)
        if start == -1:
            start = offset
        end = start + len(chunk_text)
        result.append({
            "text": chunk_text,
            "start_char": start,
            "end_char": end,
            "chunk_method": "paragraph_fallback",
        })
        offset = end

    return result


def _get_default_embed_fn():
    """Try to use the app's embedding client as the default embed function."""
    try:
        from app.llm.embedding import embed_texts
        return embed_texts
    except ImportError:
        return None


def semantic_chunk_pages(
    pages: list[dict[str, Any]],
    *,
    chunk_prefix: str = "chunk",
    max_chunk_tokens: int = 1024,
    similarity_threshold: float = 0.5,
    min_chunk_chars: int = 60,
) -> list[dict[str, Any]]:
    """Semantic chunking over a list of page dicts (same interface as chunk_pages).

    Concatenates all page texts, runs semantic_chunk(), then maps each chunk
    back to its source page number.

    Returns list of dicts with keys: chunk_id, page_no, paragraph_id, text.
    """
    if not pages:
        return []

    # Build full text + page offset mapping
    full_text_parts: list[str] = []
    page_offsets: list[tuple[int, int, int]] = []  # (start_char, end_char, page_no)
    offset = 0
    for page_idx, page in enumerate(pages, start=1):
        page_no = page.get("page_no") if isinstance(page, dict) else None
        page_no = page_no if isinstance(page_no, int) and page_no > 0 else page_idx
        page_text = page.get("text", "") if isinstance(page, dict) else ""
        if not page_text.strip():
            continue
        start = offset
        full_text_parts.append(page_text)
        offset += len(page_text) + 1  # +1 for separator
        page_offsets.append((start, offset - 1, page_no))

    if not full_text_parts:
        return []

    full_text = "\n".join(full_text_parts)

    chunks_raw = semantic_chunk(
        full_text,
        max_chunk_tokens=max_chunk_tokens,
        similarity_threshold=similarity_threshold,
        min_chunk_chars=min_chunk_chars,
    )
    if not chunks_raw:
        return []

    def _find_page(char_offset: int) -> int:
        for start, end, pno in page_offsets:
            if start <= char_offset < end:
                return pno
        return page_offsets[-1][2] if page_offsets else 1

    result: list[dict[str, Any]] = []
    for idx, chunk in enumerate(chunks_raw):
        page_no = _find_page(chunk.get("start_char", 0))
        result.append({
            "chunk_id": f"{chunk_prefix}_{idx}",
            "page_no": page_no,
            "paragraph_id": f"sem_p{page_no}_{idx}",
            "text": chunk["text"],
        })

    return result
