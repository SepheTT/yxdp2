#!/usr/bin/env python3
"""Audit and guarded backfill for retiring legacy KB PDF parse_strategy rows.

By default this script is read-only. It scans KB PDF documents whose
parse_strategy is still "legacy", inspects the PDF text layer with PyMuPDF,
and writes a report recommending the future strategy:

- fast: text layer is already sufficient.
- vlm_ocr: one or more pages likely need OCR.
- unknown: missing/unreadable/non-PDF rows that need manual handling.

The optional apply mode is deliberately report-driven and fail-closed: it
requires a previously reviewed JSON report, refuses partial coverage/unknown
rows, updates only parse_strategy, and does not enqueue reparse jobs. The
verify and reparse-plan modes are read-only operator aids for the execution
window.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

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


LEGACY_COVERAGE_QUERY = """
    SELECT
      COUNT(*) AS total_legacy_docs,
      SUM(CASE WHEN f.file_id IS NULL THEN 1 ELSE 0 END) AS missing_source_file,
      SUM(CASE WHEN f.file_id IS NOT NULL AND (
        LOWER(COALESCE(f.original_name, '')) LIKE '%%.pdf'
        OR LOWER(COALESCE(f.storage_key, '')) LIKE '%%.pdf'
        OR LOWER(COALESCE(f.stored_path, '')) LIKE '%%.pdf'
      ) THEN 1 ELSE 0 END) AS legacy_pdf_candidates,
      SUM(CASE WHEN f.file_id IS NOT NULL AND NOT (
        LOWER(COALESCE(f.original_name, '')) LIKE '%%.pdf'
        OR LOWER(COALESCE(f.storage_key, '')) LIKE '%%.pdf'
        OR LOWER(COALESCE(f.stored_path, '')) LIKE '%%.pdf'
      ) THEN 1 ELSE 0 END) AS legacy_unmatched_docs
    FROM kb_documents d
    LEFT JOIN files f ON f.file_id = d.source_file_id
    WHERE d.parse_strategy = 'legacy'
"""


APPLY_UPDATE_SQL = """
    UPDATE kb_documents
    SET parse_strategy = %s, status_updated_at = NOW()
    WHERE doc_id = %s AND parse_strategy = 'legacy'
"""


PARSE_STRATEGY_COUNTS_QUERY = """
    SELECT COALESCE(parse_strategy, '') AS parse_strategy, COUNT(*) AS count
    FROM kb_documents
    GROUP BY COALESCE(parse_strategy, '')
    ORDER BY COALESCE(parse_strategy, '')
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


def fetch_legacy_strategy_coverage(conn: Any) -> dict[str, int]:
    row = conn.execute(LEGACY_COVERAGE_QUERY, ()).fetchone()
    if row is None:
        row = {}
    return {
        "total_legacy_docs": int((row.get("total_legacy_docs") if isinstance(row, dict) else row[0]) or 0),
        "missing_source_file": int((row.get("missing_source_file") if isinstance(row, dict) else row[1]) or 0),
        "legacy_pdf_candidates": int((row.get("legacy_pdf_candidates") if isinstance(row, dict) else row[2]) or 0),
        "legacy_unmatched_docs": int((row.get("legacy_unmatched_docs") if isinstance(row, dict) else row[3]) or 0),
    }


def fetch_parse_strategy_counts(conn: Any) -> dict[str, int]:
    rows = conn.execute(PARSE_STRATEGY_COUNTS_QUERY, ()).fetchall()
    counts: dict[str, int] = {}
    for row in rows:
        if isinstance(row, Mapping):
            strategy = str(row.get("parse_strategy") or "")
            count = int(row.get("count") or 0)
        else:
            strategy = str(row[0] or "")
            count = int(row[1] or 0)
        counts[strategy or "<null>"] = count
    return counts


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
        weak_page_indices = [
            idx + 1 for idx, count in enumerate(page_char_counts)
            if count < min_page_chars
        ]
        total_chars = sum(page_char_counts)
        return {
            "ok": True,
            "total_pages": total_pages,
            "total_text_chars": total_chars,
            "rich_pages": rich_pages,
            "weak_pages": total_pages - rich_pages,
            "weak_page_indices": weak_page_indices,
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
    coverage: Mapping[str, Any] | None = None,
    limited: bool = False,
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
    coverage_summary = _build_coverage_summary(
        coverage=coverage,
        report_recommendations=len(recommendations),
        limited=limited,
    )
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
        "coverage": coverage_summary,
        "recommendations": recommendations,
    }


def _build_coverage_summary(
    *,
    coverage: Mapping[str, Any] | None,
    report_recommendations: int,
    limited: bool,
) -> dict[str, Any]:
    if coverage is None:
        return {
            "checked": False,
            "limited": limited,
            "report_recommendations": report_recommendations,
            "passes": not limited,
        }
    total_legacy_docs = int(coverage.get("total_legacy_docs") or 0)
    legacy_pdf_candidates = int(coverage.get("legacy_pdf_candidates") or 0)
    missing_source_file = int(coverage.get("missing_source_file") or 0)
    legacy_unmatched_docs = int(coverage.get("legacy_unmatched_docs") or 0)
    passes = (
        not limited
        and total_legacy_docs == report_recommendations
        and legacy_pdf_candidates == report_recommendations
        and missing_source_file == 0
        and legacy_unmatched_docs == 0
    )
    return {
        "checked": True,
        "limited": limited,
        "passes": passes,
        "report_recommendations": report_recommendations,
        "total_legacy_docs": total_legacy_docs,
        "legacy_pdf_candidates": legacy_pdf_candidates,
        "missing_source_file": missing_source_file,
        "legacy_unmatched_docs": legacy_unmatched_docs,
    }


def _valid_apply_recommendations(report: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    recommendations = list(report.get("recommendations") or [])
    if not recommendations:
        raise ValueError("report has no recommendations")
    summary = report.get("summary") or {}
    if int(summary.get("unknown") or 0) != 0:
        raise ValueError("report contains unknown recommendations; resolve them before apply")

    seen: set[str] = set()
    valid: list[Mapping[str, Any]] = []
    for item in recommendations:
        doc_id = _row_text(item, "doc_id")
        recommendation = _row_text(item, "recommendation")
        if not doc_id:
            raise ValueError("recommendation missing doc_id")
        if doc_id in seen:
            raise ValueError(f"duplicate doc_id in report: {doc_id}")
        if recommendation not in {RECOMMEND_FAST, RECOMMEND_VLM_OCR}:
            raise ValueError(f"unsupported recommendation for apply: {doc_id}={recommendation}")
        seen.add(doc_id)
        valid.append(item)
    return valid


def _validate_report_for_apply(
    report: Mapping[str, Any],
    *,
    current_coverage: Mapping[str, int],
) -> list[Mapping[str, Any]]:
    if report.get("mode") != "dry-run":
        raise ValueError("input report must be a dry-run report")
    if report.get("would_write_db") is not False:
        raise ValueError("input report must have would_write_db=false")

    recommendations = _valid_apply_recommendations(report)
    report_coverage = report.get("coverage") or {}
    if report_coverage.get("checked") is not True:
        raise ValueError("input report lacks coverage check")
    if report_coverage.get("limited"):
        raise ValueError("cannot apply a limited dry-run report")
    if report_coverage.get("passes") is not True:
        raise ValueError("input report coverage did not pass")
    if int(report_coverage.get("report_recommendations") or -1) != len(recommendations):
        raise ValueError("input report coverage count does not match recommendations")
    if int((report.get("summary") or {}).get("total_legacy_pdf_docs") or -1) != len(recommendations):
        raise ValueError("input report summary count does not match recommendations")

    expected_count = len(recommendations)
    current_summary = _build_coverage_summary(
        coverage=current_coverage,
        report_recommendations=expected_count,
        limited=False,
    )
    if current_summary.get("passes") is not True:
        raise ValueError(f"current DB coverage does not match report: {current_summary}")
    for key in ("total_legacy_docs", "legacy_pdf_candidates", "missing_source_file", "legacy_unmatched_docs"):
        if int(report_coverage.get(key) or 0) != int(current_summary.get(key) or 0):
            raise ValueError(f"current DB coverage differs from report for {key}")
    return recommendations


def apply_backfill_plan(
    conn: Any,
    report: Mapping[str, Any],
    *,
    confirm_apply: bool,
    current_coverage: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Apply reviewed parse_strategy recommendations.

    This updates only kb_documents.parse_strategy. It intentionally does not
    enqueue reparse jobs or modify chunks.
    """
    if not confirm_apply:
        raise ValueError("apply requires confirm_apply=true")
    coverage = dict(current_coverage or fetch_legacy_strategy_coverage(conn))
    recommendations = _validate_report_for_apply(report, current_coverage=coverage)

    updated_counts: Counter[str] = Counter()
    updated_doc_ids: list[str] = []
    for item in recommendations:
        recommendation = _row_text(item, "recommendation")
        doc_id = _row_text(item, "doc_id")
        cursor = conn.execute(APPLY_UPDATE_SQL, (recommendation, doc_id))
        rowcount = int(getattr(cursor, "rowcount", 0) or 0)
        if rowcount != 1:
            raise RuntimeError(f"expected to update 1 legacy row for doc_id={doc_id}, updated {rowcount}")
        updated_counts[recommendation] += 1
        updated_doc_ids.append(doc_id)

    return {
        "mode": "apply",
        "would_write_db": True,
        "updated_total": len(updated_doc_ids),
        "updated_counts": {
            RECOMMEND_FAST: updated_counts.get(RECOMMEND_FAST, 0),
            RECOMMEND_VLM_OCR: updated_counts.get(RECOMMEND_VLM_OCR, 0),
        },
        "updated_doc_ids": updated_doc_ids,
        "reparse_enqueued": False,
        "note": "parse_strategy updated only; no reparse jobs were enqueued",
    }


def build_post_apply_verification(conn: Any) -> dict[str, Any]:
    coverage = fetch_legacy_strategy_coverage(conn)
    strategy_counts = fetch_parse_strategy_counts(conn)
    legacy_rows_remaining = int(coverage.get("total_legacy_docs") or 0)
    passes = legacy_rows_remaining == 0
    return {
        "mode": "verify",
        "would_write_db": False,
        "passes": passes,
        "summary": {
            "legacy_rows_remaining": legacy_rows_remaining,
            "legacy_pdf_candidates": int(coverage.get("legacy_pdf_candidates") or 0),
            "missing_source_file": int(coverage.get("missing_source_file") or 0),
            "legacy_unmatched_docs": int(coverage.get("legacy_unmatched_docs") or 0),
            "fast_rows": int(strategy_counts.get(RECOMMEND_FAST, 0)),
            "vlm_ocr_rows": int(strategy_counts.get(RECOMMEND_VLM_OCR, 0)),
        },
        "coverage": coverage,
        "strategy_counts": dict(sorted(strategy_counts.items())),
    }


def build_reparse_plan(report: Mapping[str, Any]) -> dict[str, Any]:
    """Build a no-op list of vlm_ocr rows that may need reparse.

    This deliberately does not touch the database or enqueue jobs. It only
    translates a reviewed dry-run report into an operator-facing candidate list.
    """
    if report.get("mode") != "dry-run":
        raise ValueError("input report must be a dry-run report")
    if report.get("would_write_db") is not False:
        raise ValueError("input report must have would_write_db=false")

    recommendations = list(report.get("recommendations") or [])
    candidates: list[dict[str, Any]] = []
    for item in recommendations:
        recommendation = _row_text(item, "recommendation")
        if recommendation != RECOMMEND_VLM_OCR:
            continue
        doc_id = _row_text(item, "doc_id")
        if not doc_id:
            raise ValueError("reparse candidate missing doc_id")
        candidates.append({
            "doc_id": doc_id,
            "source_file_id": _row_text(item, "source_file_id"),
            "original_name": _row_text(item, "original_name"),
            "reason": _row_text(item, "reason"),
            "total_pages": item.get("total_pages"),
            "weak_page_indices": list(item.get("weak_page_indices") or []),
        })

    summary = report.get("summary") or {}
    return {
        "mode": "reparse-plan",
        "would_write_db": False,
        "would_enqueue": False,
        "source_report_mode": "dry-run",
        "summary": {
            "candidate_count": len(candidates),
            "unknown_recommendations": int(summary.get("unknown") or 0),
            "note": "No reparse jobs were enqueued; this is an operator review list only.",
        },
        "candidates": candidates,
    }


def load_report(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON report: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("input report must be a JSON object")
    return payload


def _markdown_table_row(values: list[Any]) -> str:
    return "| " + " | ".join(str(value).replace("\n", " ") for value in values) + " |"


def format_markdown_report(result: Mapping[str, Any], *, sample_limit: int = 20) -> str:
    summary = result.get("summary") or {}
    thresholds = result.get("thresholds") or {}
    coverage = result.get("coverage") or {}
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
        "## Coverage",
        "",
        "| Metric | Value |",
        "|---|---:|",
        _markdown_table_row(["checked", coverage.get("checked", False)]),
        _markdown_table_row(["passes", coverage.get("passes", False)]),
        _markdown_table_row(["limited", coverage.get("limited", False)]),
        _markdown_table_row(["total_legacy_docs", coverage.get("total_legacy_docs", "")]),
        _markdown_table_row(["legacy_pdf_candidates", coverage.get("legacy_pdf_candidates", "")]),
        _markdown_table_row(["missing_source_file", coverage.get("missing_source_file", "")]),
        _markdown_table_row(["legacy_unmatched_docs", coverage.get("legacy_unmatched_docs", "")]),
        _markdown_table_row(["report_recommendations", coverage.get("report_recommendations", "")]),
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
            "| doc_id | original_name | recommendation | reason | pages | rich_ratio | weak_pages |",
            "|---|---|---|---|---:|---:|---|",
        ])
        for item in recommendations[:sample_limit]:
            lines.append(_markdown_table_row([
                item.get("doc_id", ""),
                item.get("original_name", ""),
                item.get("recommendation", ""),
                item.get("reason", ""),
                item.get("total_pages", ""),
                item.get("text_rich_page_ratio", ""),
                ",".join(str(i) for i in (item.get("weak_page_indices") or [])[:20]),
            ]))
    lines.append("")
    return "\n".join(lines)


def format_markdown_verification(result: Mapping[str, Any]) -> str:
    summary = result.get("summary") or {}
    strategy_counts = result.get("strategy_counts") or {}
    lines = [
        "# PDF OCR P1-B Legacy Backfill Verification",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        _markdown_table_row(["passes", result.get("passes", False)]),
        _markdown_table_row(["legacy_rows_remaining", summary.get("legacy_rows_remaining", 0)]),
        _markdown_table_row(["legacy_pdf_candidates", summary.get("legacy_pdf_candidates", 0)]),
        _markdown_table_row(["missing_source_file", summary.get("missing_source_file", 0)]),
        _markdown_table_row(["legacy_unmatched_docs", summary.get("legacy_unmatched_docs", 0)]),
        _markdown_table_row(["fast_rows", summary.get("fast_rows", 0)]),
        _markdown_table_row(["vlm_ocr_rows", summary.get("vlm_ocr_rows", 0)]),
        "",
        "## Parse Strategy Counts",
        "",
        "| Strategy | Count |",
        "|---|---:|",
    ]
    for strategy, count in sorted(strategy_counts.items()):
        lines.append(_markdown_table_row([strategy, count]))
    lines.append("")
    return "\n".join(lines)


def format_markdown_reparse_plan(result: Mapping[str, Any], *, sample_limit: int = 50) -> str:
    summary = result.get("summary") or {}
    candidates = list(result.get("candidates") or [])
    lines = [
        "# PDF OCR P1-B Reparse Candidate Plan",
        "",
        "## Scope",
        "",
        "- DB writes: false",
        "- Reparse jobs enqueued: false",
        "",
        "## Summary",
        "",
        "| Metric | Value |",
        "|---|---:|",
        _markdown_table_row(["candidate_count", summary.get("candidate_count", 0)]),
        _markdown_table_row(["unknown_recommendations", summary.get("unknown_recommendations", 0)]),
        "",
        "## Candidate Sample",
        "",
    ]
    if not candidates:
        lines.append("No vlm_ocr reparse candidates found.")
    else:
        lines.extend([
            "| doc_id | source_file_id | original_name | reason | pages | weak_pages |",
            "|---|---|---|---|---:|---|",
        ])
        for item in candidates[:sample_limit]:
            lines.append(_markdown_table_row([
                item.get("doc_id", ""),
                item.get("source_file_id", ""),
                item.get("original_name", ""),
                item.get("reason", ""),
                item.get("total_pages", ""),
                ",".join(str(i) for i in (item.get("weak_page_indices") or [])[:20]),
            ]))
    lines.append("")
    return "\n".join(lines)


def format_markdown_payload(result: Mapping[str, Any], *, sample_limit: int = 20) -> str:
    mode = result.get("mode")
    if mode == "verify":
        return format_markdown_verification(result)
    if mode == "reparse-plan":
        return format_markdown_reparse_plan(result, sample_limit=sample_limit)
    return format_markdown_report(result, sample_limit=sample_limit)


def _write_or_print(payload: str, output: Path | None) -> None:
    if output is None:
        print(payload)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(payload, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit and guarded parse_strategy backfill for legacy KB PDF documents"
    )
    parser.add_argument("--limit", type=int, help="Limit scanned legacy PDF rows")
    parser.add_argument("--sample-limit", type=int, default=20, help="Markdown sample row count")
    parser.add_argument("--min-page-chars", type=int, default=DEFAULT_MIN_PAGE_CHARS)
    parser.add_argument("--min-rich-page-ratio", type=float, default=DEFAULT_MIN_RICH_PAGE_RATIO)
    parser.add_argument("--format", choices=["json", "markdown"], default="json")
    parser.add_argument("--output", type=Path, help="Write report to this path instead of stdout")
    parser.add_argument("--apply", action="store_true", help="Apply a reviewed dry-run JSON report")
    parser.add_argument("--verify", action="store_true", help="Verify no legacy parse_strategy rows remain")
    parser.add_argument(
        "--reparse-plan",
        action="store_true",
        help="Build a no-op vlm_ocr reparse candidate list from a dry-run JSON report",
    )
    parser.add_argument("--input-report", type=Path, help="JSON report produced by dry-run mode")
    parser.add_argument(
        "--confirm-apply",
        action="store_true",
        help="Required with --apply; acknowledges parse_strategy rows will be updated",
    )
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
    explicit_modes = sum(1 for enabled in (args.apply, args.verify, args.reparse_plan) if enabled)
    if explicit_modes > 1:
        print("ERROR: choose only one of --apply, --verify, or --reparse-plan", file=sys.stderr)
        return 2
    if args.confirm_apply and not args.apply:
        print("ERROR: --confirm-apply is only valid with --apply", file=sys.stderr)
        return 2
    if args.apply and args.format != "json":
        print("ERROR: --apply only supports --format json", file=sys.stderr)
        return 2
    if args.limit is not None and (args.apply or args.verify or args.reparse_plan):
        print("ERROR: --limit is only valid in dry-run scan mode", file=sys.stderr)
        return 2
    if args.apply:
        if args.input_report is None:
            print("ERROR: --apply requires --input-report", file=sys.stderr)
            return 2
        if not args.confirm_apply:
            print("ERROR: --apply requires --confirm-apply", file=sys.stderr)
            return 2
    elif args.reparse_plan and args.input_report is None:
        print("ERROR: --reparse-plan requires --input-report", file=sys.stderr)
        return 2
    elif args.verify and args.input_report is not None:
        print("ERROR: --verify does not accept --input-report", file=sys.stderr)
        return 2
    elif args.input_report is not None and not args.reparse_plan:
        print("ERROR: --input-report is only valid with --apply or --reparse-plan", file=sys.stderr)
        return 2

    input_report: dict[str, Any] | None = None
    if args.apply or args.reparse_plan:
        try:
            input_report = load_report(args.input_report)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    try:
        if args.reparse_plan:
            result = build_reparse_plan(input_report or {})
        else:
            with get_conn() as conn:
                if args.apply:
                    result = apply_backfill_plan(
                        conn,
                        input_report or {},
                        confirm_apply=args.confirm_apply,
                    )
                    conn.commit()
                elif args.verify:
                    result = build_post_apply_verification(conn)
                else:
                    coverage = fetch_legacy_strategy_coverage(conn)
                    rows = fetch_legacy_pdf_rows(conn, limit=args.limit)
                    result = build_backfill_plan(
                        rows,
                        min_page_chars=args.min_page_chars,
                        min_rich_page_ratio=args.min_rich_page_ratio,
                        coverage=coverage,
                        limited=args.limit is not None,
                    )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except Exception:
        try:
            conn.rollback()  # type: ignore[name-defined]
        except Exception:
            pass
        raise

    if args.format == "markdown":
        payload = format_markdown_payload(result, sample_limit=args.sample_limit)
    else:
        payload = json.dumps(result, ensure_ascii=False, indent=2)
    _write_or_print(payload, args.output)
    if args.verify and result.get("passes") is not True:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
