from __future__ import annotations

import re
from typing import Any


def _clean_text(value: str) -> str:
    cleaned = (value or "").replace("\r\n", "\n").replace("\r", "\n")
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
        page_text = page.get("text", "") if isinstance(page, dict) else ""

        paragraphs = _split_paragraphs(page_text)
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
                        "page_no": page_no,
                        "paragraph_id": paragraph_id,
                        "text": unit,
                    }
                )
                chunk_index += 1
    return chunks


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 80) -> list[dict]:
    pages = [{"page_no": 1, "text": text}]
    return chunk_pages(pages, chunk_size=chunk_size, overlap=overlap, chunk_prefix="chunk")
