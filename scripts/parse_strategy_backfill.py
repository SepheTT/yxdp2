#!/usr/bin/env python3
"""Dry-run audit for retiring legacy KB PDF parse_strategy rows.

This script is intentionally read-only. It scans KB PDF documents whose
parse_strategy is still "legacy", inspects the PDF text layer with PyMuPDF,
and recommends the future strategy:

- fast: text layer is already sufficient.
- vlm_ocr: one or more pages likely need OCR.
- unknown: missing/unreadable/non-PDF rows that need manual handling.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Mapping

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.core.database import fetch_all, get_conn
from app.core.storage import require_local_path

RECOMMEND_FAST = "fast"
RECOMMEND_VLM_OCR = "vlm_ocr"
RECOMMEND_UNKNOWN = "unknown"

DEFAULT_MIN_PAGE_CHARS = 50
DEFAULT_MIN_RICH_PAGE_RATIO = 0.80


LEGACY_PDF_QUERY = """
    SELECT d.doc_id, d.doc_title, d.doc_type, d.parse_strategy,
           d.parse_status, d.index_status, d.source_file_id,
           d.visibility_scope, d.owner_user_id, d.source_channel,
           d.total_pages AS recorded_total_pages,
           f.original_name, f.storage_backend, f.storage_key, f.stored_path,
           f.file_size_bytes
    FROM kb_documents d
    JOIN files f ON f.file_id = d.source_file_id
    WHERE d.parse_strategy = 'legacy'
      AND (
        LOWER(COALESCE(f.original_name, '')) LIKE '%%.pdf'
        OR LOWER(COALESCE(f.storage_key, '')) LIKE '%%.pdf'
        OR LOWER(COALESCE(f.stored_path, '')) LIKE '%%.pdf'
      )
    ORDER BY d.created_at, d.doc_id
"""


def _row_text(row: Mapping[str, Any], key: str) -> str:
    return str(row.get(key) or "").strip()


def _is_pdf_candidate(row: Mapping[str, Any], path: Path | None = None) -> bool:
    values = [
        _row_text(row, "original_name"),
        _row_text(row, "storage_key"),
        _row_text(row, "stored_path"),
    ]
    if path is not None:
        values.append(path.name)
    return any(value.lower().endswith(".pdf") for value in values if value)


def fetch_legacy_pdf_rows(conn: Any, *, limit: int | None = None) -> list[dict[str, Any]]:
    if limit is not None and limit <= 0:
        raise ValueError("limit must be greater than 0")
    query = LEGACY_PDF_QUERY
    params: tuple[Any, ...] = ()
    if limit is not None:
        query += "\n    LIMIT %s"
        params = (limit,)
    return fetch_all(conn, query, params)


def _extract_page_text(page: Any) -> str:
    try:
        return str(page.get_text("text") or "")
    except TypeError:
        return str(page.get_text() or "")


def analyze_pdf_text_layer(
    path: Path,
    *,
    min_page_chars: int = DEFAULT_MIN_PAGE_CHARS,
) -> dict[str, Any]:
    """Inspect text-layer density for each PDF page using PyMuPDF."""
    try:
        import fitz  # type: ignore
    except Exception as exc:
        return {
            "ok": False,
            "error_code": "pymupdf_unavailable",
            "error": str(exc),
        }

    doc = None
    try:
        doc = fitz.open(path)
        total_pages = int(len(doc))
        page_char_counts: list[int] = []
        for idx in range(total_pages):
            text = _extract_page_text(doc[idx])
            page_char_counts.append(len(text.strip()))
        rich_pages = sum(1 for count in page_char_counts if count >= min_page_chars)
        total_chars = sum(page_char_counts)
        return {
            "ok": True,
            "total_pages": total_pages,
            "total_text_chars": total_chars,
            "rich_pages": rich_pages,
            "weak_pages": total_pages - rich_pages,
            "page_char_counts": page_char_counts,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error_code": "pdf_text_layer_error",
            "error": str(exc),
        }
    finally:
        close = getattr(doc, "close", None)
        if callable(close):
            close()


def classify_legacy_pdf_row(
    row: Mapping[str, Any],
    *,
    min_page_chars: int = DEFAULT_MIN_PAGE_CHARS,
    min_rich_page_ratio: float = DEFAULT_MIN_RICH_PAGE_RATIO,
    path_resolver: Callable[[Mapping[str, Any]], Path] = require_local_path,
    text_analyzer: Callable[..., dict[str, Any]] = analyze_pdf_text_layer,
) -> dict[str, Any]:
    base = {
        "doc_id": _row_text(row, "doc_id"),
        "doc_title": _row_text(row, "doc_title"),
        "source_file_id": _row_text(row, "source_file_id"),
        "original_name": _row_text(row, "original_name"),
        "parse_status": _row_text(row, "parse_status"),
        "index_status": _row_text(row, "index_status"),
        "recorded_total_pages": row.get("recorded_total_pages"),
    }

    try:
        path = path_resolver(row)
    except Exception as exc:
        return {
            **base,
            "recommendation": RECOMMEND_UNKNOWN,
            "reason": "file_resolution_failed",
            "error": str(exc),
        }

    resolved_path = str(path)
    if not _is_pdf_candidate(row, path):
        return {
            **base,
            "resolved_path": resolved_path,
            "recommendation": RECOMMEND_UNKNOWN,
            "reason": "not_pdf",
        }

    if not path.is_file():
        return {
            **base,
            "resolved_path": resolved_path,
            "recommendation": RECOMMEND_UNKNOWN,
            "reason": "missing_file",
        }

    analysis = text_analyzer(path, min_page_chars=min_page_chars)
    if not analysis.get("ok"):
        return {
            **base,
            "resolved_path": resolved_path,
            "recommendation": RECOMMEND_UNKNOWN,
            "reason": str(analysis.get("error_code") or "pdf_analysis_failed"),
            "error": str(analysis.get("error") or ""),
        }

    total_pages = int(analysis.get("total_pages") or 0)
    if total_pages <= 0:
        return {
            **base,
            "resolved_path": resolved_path,
            "recommendation": RECOMMEND_UNKNOWN,
            "reason": "zero_pages",
            **analysis,
        }

    rich_pages = int(analysis.get("rich_pages") or 0)
    rich_ratio = rich_pages / total_pages
    recommendation = RECOMMEND_FAST if rich_ratio >= min_rich_page_ratio else RECOMMEND_VLM_OCR
    reason = "text_layer_sufficient" if recommendation == RECOMMEND_FAST else "needs_ocr"

    return {
        **base,
        "resolved_path": resolved_path,
        "recommendation": recommendation,
        "reason": reason,
        "text_rich_page_ratio": round(rich_ratio, 4),
        **analysis,
    }


def build_backfill_plan(
    rows: list[Mapping[str, Any]],
    *,
    min_page_chars: int = DEFAULT_MIN_PAGE_CHARS,
    min_rich_page_ratio: float = DEFAULT_MIN_RICH_PAGE_RATIO,
    path_resolver: Callable[[Mapping[str, Any]], Path] = require_local_path,
    text_analyzer: Callable[..., dict[str, Any]] = analyze_pdf_text_layer,
) -> dict[str, Any]:
    recommendations = [
        classify_legacy_pdf_row(
            row,
            min_page_chars=min_page_chars,
            min_rich_page_ratio=min_rich_page_ratio,
            path_resolver=path_resolver,
            text_analyzer=text_analyzer,
        )
        for row in rows
    ]
    by_recommendation = Counter(item["recommendation"] for item in recommendations)
    by_reason = Counter(item["reason"] for item in recommendations)
    total_pages = sum(int(item.get("total_pages") or 0) for item in recommendations)
    total_text_chars = sum(int(item.get("total_text_chars") or 0) for item in recommendations)
    return {
        "mode": "dry-run",
        "would_write_db": False,
        "thresholds": {
            "min_page_chars": min_page_chars,
            "min_rich_page_ratio": min_rich_page_ratio,
        },
        "summary": {
            "total_legacy_pdf_docs": len(recommendations),
            "recommend_fast": by_recommendation.get(RECOMMEND_FAST, 0),
            "recommend_vlm_ocr": by_recommendation.get(RECOMMEND_VLM_OCR, 0),
            "unknown": by_recommendation.get(RECOMMEND_UNKNOWN, 0),
            "total_pages_scanned": total_pages,
            "total_text_chars": total_text_chars,
            "reasons": dict(sorted(by_reason.items())),
        },
        "recommendations": recommendations,
    }


def _markdown_table_row(values: list[Any]) -> str:
    return "| " + " | ".join(str(value).replace("\n", " ") for value in values) + " |"


def format_markdown_report(result: Mapping[str, Any], *, sample_limit: int = 20) -> str:
    summary = result.get("summary") or {}
    thresholds = result.get("thresholds") or {}
    recommendations = list(result.get("recommendations") or [])
    lines = [
        "# PDF OCR P1-B Legacy Parse Strategy Backfill Dry-Run",
        "",
        "## Scope",
        "",
        "- Mode: dry-run only",
        "- DB writes: false",
        f"- min_page_chars: {thresholds.get('min_page_chars')}",
        f"- min_rich_page_ratio: {thresholds.get('min_rich_page_ratio')}",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
    ]
    for key in [
        "total_legacy_pdf_docs",
        "recommend_fast",
        "recommend_vlm_ocr",
        "unknown",
        "total_pages_scanned",
        "total_text_chars",
    ]:
        lines.append(_markdown_table_row([key, summary.get(key, 0)]))

    lines.extend(["", "## Reasons", "", "| Reason | Count |", "|---|---:|"])
    for reason, count in sorted((summary.get("reasons") or {}).items()):
        lines.append(_markdown_table_row([reason, count]))

    lines.extend(["", "## Recommendation Sample", ""])
    if not recommendations:
        lines.append("No legacy PDF documents found.")
    else:
        lines.extend([
            "| doc_id | original_name | recommendation | reason | pages | rich_ratio |",
            "|---|---|---|---|---:|---:|",
        ])
        for item in recommendations[:sample_limit]:
            lines.append(_markdown_table_row([
                item.get("doc_id", ""),
                item.get("original_name", ""),
                item.get("recommendation", ""),
                item.get("reason", ""),
                item.get("total_pages", ""),
                item.get("text_rich_page_ratio", ""),
            ]))
    lines.append("")
    return "\n".join(lines)


def _write_or_print(payload: str, output: Path | None) -> None:
    if output is None:
        print(payload)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(payload, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Dry-run parse_strategy backfill plan for legacy KB PDF documents"
    )
    parser.add_argument("--limit", type=int, help="Limit scanned legacy PDF rows")
    parser.add_argument("--sample-limit", type=int, default=20, help="Markdown sample row count")
    parser.add_argument("--min-page-chars", type=int, default=DEFAULT_MIN_PAGE_CHARS)
    parser.add_argument("--min-rich-page-ratio", type=float, default=DEFAULT_MIN_RICH_PAGE_RATIO)
    parser.add_argument("--format", choices=["json", "markdown"], default="json")
    parser.add_argument("--output", type=Path, help="Write report to this path instead of stdout")
    args = parser.parse_args()

    if args.min_page_chars < 0:
        print("ERROR: --min-page-chars must be non-negative", file=sys.stderr)
        return 2
    if not 0 <= args.min_rich_page_ratio <= 1:
        print("ERROR: --min-rich-page-ratio must be between 0 and 1", file=sys.stderr)
        return 2
    if args.sample_limit < 0:
        print("ERROR: --sample-limit must be non-negative", file=sys.stderr)
        return 2

    with get_conn() as conn:
        rows = fetch_legacy_pdf_rows(conn, limit=args.limit)
        result = build_backfill_plan(
            rows,
            min_page_chars=args.min_page_chars,
            min_rich_page_ratio=args.min_rich_page_ratio,
        )

    if args.format == "markdown":
        payload = format_markdown_report(result, sample_limit=args.sample_limit)
    else:
        payload = json.dumps(result, ensure_ascii=False, indent=2)
    _write_or_print(payload, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
