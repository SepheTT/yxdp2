"""Exact quote matching helpers for Chart QC verifier."""
from __future__ import annotations

from typing import Any
import unicodedata


OffsetSpan = tuple[int, int]


def _is_combining_mark(char: str) -> bool:
    return unicodedata.category(char).startswith("M")


def _iter_clusters(text: str) -> list[tuple[str, int, int]]:
    clusters: list[tuple[str, int, int]] = []
    current = ""
    start = 0
    end = 0
    for idx, char in enumerate(text or ""):
        if current and _is_combining_mark(char):
            current += char
            end = idx + 1
            continue
        if current:
            clusters.append((current, start, end))
        current = char
        start = idx
        end = idx + 1
    if current:
        clusters.append((current, start, end))
    return clusters


def _collapse_with_offsets(text: str) -> tuple[str, list[OffsetSpan]]:
    chars: list[str] = []
    offsets: list[OffsetSpan] = []
    in_space = False
    for raw_cluster, start, end in _iter_clusters(text):
        normalized = unicodedata.normalize("NFKC", raw_cluster)
        for char in normalized:
            if char.isspace():
                if chars and not in_space:
                    chars.append(" ")
                    offsets.append((start, end))
                in_space = True
                continue
            chars.append(char)
            offsets.append((start, end))
            in_space = False
    if chars and chars[-1] == " ":
        chars.pop()
        offsets.pop()
    return "".join(chars), offsets


def normalize_quote_text(text: str | None) -> str:
    collapsed, _ = _collapse_with_offsets(str(text or ""))
    return collapsed.strip()


def _dedupe_quotes(quotes: list[dict[str, Any]] | list[str] | None) -> list[dict[str, Any]]:
    deduped: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in quotes or []:
        if isinstance(item, dict):
            quote = item.get("quote_text") or item.get("quote") or item.get("text")
            payload = dict(item)
        else:
            quote = item
            payload = {"quote_text": item}
        normalized = normalize_quote_text(str(quote or ""))
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        payload["quote_text"] = str(quote or "")
        payload["_normalized_quote"] = normalized
        deduped.append(payload)
    return deduped


def match_quote_anchors(
    text: str | None,
    quotes: list[dict[str, Any]] | list[str] | None,
    *,
    source_file_id: str | None = None,
    chart_document_id: str | None = None,
    chart_section_id: str | None = None,
    page_number: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    collapsed_text, offsets = _collapse_with_offsets(str(text or ""))
    anchors: list[dict[str, Any]] = []
    misses: list[dict[str, Any]] = []
    for quote in _dedupe_quotes(quotes):
        normalized_quote = quote["_normalized_quote"]
        match_idx = collapsed_text.find(normalized_quote)
        if match_idx < 0:
            misses.append({"quote_text": quote.get("quote_text"), "reason": "quote_exact_match_failed"})
            continue
        start_offset = offsets[match_idx][0] if match_idx < len(offsets) else None
        end_idx = match_idx + len(normalized_quote) - 1
        end_offset = offsets[end_idx][1] if 0 <= end_idx < len(offsets) else None
        hint_page = quote.get("page_number", quote.get("page"))
        try:
            resolved_page = int(hint_page if hint_page is not None else page_number) if (hint_page is not None or page_number is not None) else None
        except (TypeError, ValueError):
            try:
                resolved_page = int(page_number) if page_number is not None else None
            except (TypeError, ValueError):
                resolved_page = None
        anchors.append(
            {
                "source_file_id": quote.get("source_file_id") or source_file_id,
                "chart_document_id": quote.get("chart_document_id") or chart_document_id,
                "chart_section_id": quote.get("chart_section_id") or chart_section_id,
                "source_kind": quote.get("source_kind"),
                "source_id": quote.get("source_id"),
                "page_number": resolved_page,
                "quote_text": quote.get("quote_text"),
                "start_offset": start_offset,
                "end_offset": end_offset,
            }
        )
    return anchors, misses
