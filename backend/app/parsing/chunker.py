from __future__ import annotations

import re
from typing import Any


def _clean_text(value: str) -> str:
    cleaned = (value or "").replace("\r\n", "\n").replace("\r", "\n")
    # Strip XML/HTML-like markup leaked from office converters.
    cleaned = re.sub(r"<[^>\n]{1,320}>", " ", cleaned)
    cleaned = re.sub(r"</?w:[^>\n]{1,120}>", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bxmlns:[a-z0-9_:-]+=\"[^\"]{1,200}\"", " ", cleaned, flags=re.IGNORECASE)
    # Normalize markdown table separators that pollute retrieval relevance.
    cleaned = cleaned.replace("|", " ")
    cleaned = re.sub(r"\s*-{2,}\s*", " ", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _split_paragraphs(text: str) -> list[str]:
    normalized = _clean_text(text)
    if not normalized:
        return []

    blocks = [item.strip() for item in re.split(r"\n\s*\n+", normalized) if item.strip()]
    paragraphs: list[str] = []
    for block in blocks:
        # For long lines without explicit newlines, apply punctuation-based fallback splitting.
        if len(block) > 1200:
            fragments = re.split(r"(?<=[。！？；.!?;])\s+", block)
            paragraphs.extend([item.strip() for item in fragments if item.strip()])
        else:
            paragraphs.append(block)
    return paragraphs


def _merge_short_paragraphs(
    paragraphs: list[str],
    merge_threshold: int = 80,
    max_merged: int = 700,
) -> list[str]:
    """Merge short paragraphs with neighbors and discard tiny fragments.

    Paragraphs shorter than *merge_threshold* characters are combined with the
    next paragraph (or the previous one if it's the last).  The merged result
    never exceeds *max_merged* characters.  After merging, any paragraph still
    shorter than 10 characters is dropped as noise.
    """
    if not paragraphs:
        return []

    merged: list[str] = []
    buf = ""
    for para in paragraphs:
        if not buf:
            buf = para
            continue
        if len(buf) < merge_threshold and len(buf) + len(para) + 1 <= max_merged:
            buf = buf + "\n" + para
        else:
            merged.append(buf)
            buf = para
    if buf:
        merged.append(buf)

    # Second pass: merge trailing short tail into previous
    if len(merged) >= 2 and len(merged[-1]) < merge_threshold:
        if len(merged[-2]) + len(merged[-1]) + 1 <= max_merged:
            merged[-2] = merged[-2] + "\n" + merged[-1]
            merged.pop()

    # Drop tiny fragments (single chars, bullets, etc.)
    return [p for p in merged if len(p) >= 10]


def _chunk_units(text: str, *, chunk_size: int, overlap: int) -> list[str]:
    normalized = _clean_text(text)
    if not normalized:
        return []

    units: list[str] = []
    start = 0
    while start < len(normalized):
        end = min(len(normalized), start + chunk_size)
        units.append(normalized[start:end].strip())
        if end == len(normalized):
            break
        start = max(0, end - overlap)
    return [item for item in units if item]


def chunk_pages(
    pages: list[dict[str, Any]],
    *,
    chunk_size: int = 500,
    overlap: int = 80,
    chunk_prefix: str = "chunk",
) -> list[dict]:
    chunks: list[dict] = []
    chunk_index = 0

    for page_idx, page in enumerate(pages, start=1):
        page_no = page.get("page_no") if isinstance(page, dict) else None
        page_no = page_no if isinstance(page_no, int) and page_no > 0 else page_idx
        global_page_no = page.get("global_page_no") if isinstance(page, dict) else None
        global_page_no = global_page_no if isinstance(global_page_no, int) and global_page_no > 0 else None
        page_text = page.get("text", "") if isinstance(page, dict) else ""
        source_file_name = page.get("file_name") if isinstance(page, dict) else None
        source_file_id = page.get("file_id") if isinstance(page, dict) else None
        source_file_order = page.get("file_order") if isinstance(page, dict) else None

        paragraphs = _split_paragraphs(page_text)
        paragraphs = _merge_short_paragraphs(paragraphs, max_merged=chunk_size)
        if not paragraphs:
            continue

        for para_idx, paragraph in enumerate(paragraphs, start=1):
            units = _chunk_units(paragraph, chunk_size=chunk_size, overlap=overlap)
            if not units:
                continue
            for part_idx, unit in enumerate(units, start=1):
                paragraph_id = f"p{page_no}_{para_idx}_{part_idx}"
                chunks.append(
                    {
                        "chunk_id": f"{chunk_prefix}_{chunk_index}",
                        "file_id": source_file_id,
                        "file_name": source_file_name,
                        "file_order": source_file_order,
                        "page_no": page_no,
                        "global_page_no": global_page_no,
                        "paragraph_id": paragraph_id,
                        "text": unit,
                        "doc_title": source_file_name if source_file_name else None,
                        "doc_version": "uploaded" if source_file_name else None,
                        "source_scope": "case",
                    }
                )
                chunk_index += 1
    return chunks


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 80) -> list[dict]:
    pages = [{"page_no": 1, "text": text}]
    return chunk_pages(pages, chunk_size=chunk_size, overlap=overlap, chunk_prefix="chunk")
