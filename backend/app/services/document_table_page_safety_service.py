"""Fail-closed page isolation for degraded canonical table parses.

This module deliberately has a narrow contract: one signed receipt excludes
whole physical pages.  It does not repair tables or infer missing page
provenance.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.core.database import fetch_all, fetch_one, loads_json
from app.services.document_distillation_scope import canonical_hash


TABLE_PAGE_SAFETY_CONTRACT = "table_page_safety/v1"
TABLE_PAGE_SAFETY_MODE = "exclude_pages"
WARNING_TABLE_PAGES_EXCLUDED = "table_pages_excluded"
WARNING_SOURCE_SAFETY_INDETERMINATE = "document_source_safety_indeterminate"
TABLE_PAGE_FAILURE_REASONS = {
    "table_alignment_failed",
    "structured_table_identity_mismatch",
    "structured_table_matrix_empty",
    "structured_table_content_mismatch",
    "structured_table_candidate_missing",
    "structured_table_page_alignment_unavailable",
}


class TablePageSafetyError(ValueError):
    pass


def build_table_page_safety_receipt(
    *,
    excluded_page_numbers: list[int] | set[int],
    checked_page_numbers: list[int] | set[int],
    checked_cell_count: int,
    minimum_similarity: float | None,
    threshold: float,
    reason_codes: list[str] | None = None,
) -> dict[str, Any]:
    receipt = {
        "contract_version": TABLE_PAGE_SAFETY_CONTRACT,
        "mode": TABLE_PAGE_SAFETY_MODE,
        "excluded_page_numbers": sorted(set(excluded_page_numbers)),
        "reason_codes": sorted(set(reason_codes if reason_codes is not None else ["table_alignment_failed"])),
        "checked_page_numbers": sorted(set(checked_page_numbers)),
        "checked_cell_count": int(checked_cell_count),
        "minimum_similarity": minimum_similarity,
        "threshold": float(threshold),
    }
    validate_table_page_safety_receipt({**receipt, "receipt_hash": canonical_hash(receipt)})
    receipt["receipt_hash"] = canonical_hash(receipt)
    return receipt


def validate_table_page_safety_receipt(receipt: Any) -> dict[str, Any]:
    if not isinstance(receipt, dict):
        raise TablePageSafetyError("table_page_safety_missing")
    if str(receipt.get("contract_version") or "") != TABLE_PAGE_SAFETY_CONTRACT:
        raise TablePageSafetyError("table_page_safety_contract_invalid")
    if str(receipt.get("mode") or "") != TABLE_PAGE_SAFETY_MODE:
        raise TablePageSafetyError("table_page_safety_mode_invalid")
    excluded = receipt.get("excluded_page_numbers")
    checked = receipt.get("checked_page_numbers")
    if not isinstance(excluded, list) or not excluded:
        raise TablePageSafetyError("table_page_safety_excluded_pages_invalid")
    if not isinstance(checked, list):
        raise TablePageSafetyError("table_page_safety_checked_pages_invalid")
    for values, code in (
        (excluded, "table_page_safety_excluded_pages_invalid"),
        (checked, "table_page_safety_checked_pages_invalid"),
    ):
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0 for value in values):
            raise TablePageSafetyError(code)
        if values != sorted(set(values)):
            raise TablePageSafetyError(code)
    reasons = receipt.get("reason_codes")
    if (
        not isinstance(reasons, list) or not reasons
        or any(not isinstance(reason, str) or reason not in TABLE_PAGE_FAILURE_REASONS for reason in reasons)
        or reasons != sorted(set(reasons))
    ):
        raise TablePageSafetyError("table_page_safety_reason_invalid")
    count = receipt.get("checked_cell_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise TablePageSafetyError("table_page_safety_metrics_invalid")
    threshold = receipt.get("threshold")
    if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or threshold <= 0:
        raise TablePageSafetyError("table_page_safety_metrics_invalid")
    minimum = receipt.get("minimum_similarity")
    if minimum is not None and (
        isinstance(minimum, bool) or not isinstance(minimum, (int, float)) or minimum < 0
    ):
        raise TablePageSafetyError("table_page_safety_metrics_invalid")
    supplied_hash = str(receipt.get("receipt_hash") or "")
    expected_hash = canonical_hash({key: value for key, value in receipt.items() if key != "receipt_hash"})
    if supplied_hash != expected_hash:
        raise TablePageSafetyError("table_page_safety_hash_mismatch")
    return receipt


def filter_parse_result_for_table_page_safety(parsed: Any) -> Any:
    """Build an IR input without excluded page content; keep raw parse intact.

    Empty or divergent table structures must be isolated before IR table
    normalization/serialization, not only when projecting retrieval chunks.
    The original ParseResult remains the persisted raw OCR artifact.
    """
    metadata = getattr(parsed, "metadata", None) or {}
    receipt = metadata.get("table_page_safety")
    if receipt is None:
        return parsed
    validate_table_page_safety_receipt(receipt)
    excluded = set(receipt["excluded_page_numbers"])
    filtered = deepcopy(parsed)
    for page in filtered.pages:
        if page["page_no"] in excluded:
            page["text"] = ""
            page["source"] = "table_page_excluded"
    filtered.text = "\n\n".join(page["text"] for page in filtered.pages if page.get("text"))
    structured = filtered.metadata["structured_content"]
    for page in structured["pages"]:
        if page["page_idx"] + 1 in excluded:
            page["items"] = []
    structured["tables"] = [table for table in structured["tables"] if table["page_idx"] + 1 not in excluded]
    structured["table_count"] = len(structured["tables"])
    structured["table_candidate_pages"] = [
        idx for idx in structured.get("table_candidate_pages", []) if idx + 1 not in excluded
    ]
    return filtered


def _positive_page(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def block_authority_pages(block: Any) -> set[int] | None:
    if not isinstance(block, dict):
        return None
    source_ref = block.get("source_ref") if isinstance(block.get("source_ref"), dict) else {}
    direct_values = [
        block.get("page_no"),
        source_ref.get("page_no"),
        source_ref.get("source_item_page_no"),
    ]
    receipts = [
        block.get("source_boundary_receipt"),
        source_ref.get("source_boundary_receipt"),
    ]
    pages: set[int] = set()
    for value in direct_values:
        if value is None:
            continue
        page = _positive_page(value)
        if page is None:
            return None
        pages.add(page)
    receipt_pages: list[int] = []
    for receipt in receipts:
        if receipt is None:
            continue
        if not isinstance(receipt, dict) or "page_no" not in receipt:
            return None
        page = _positive_page(receipt.get("page_no"))
        if page is None:
            return None
        receipt_pages.append(page)
        pages.add(page)
    if len(set(receipt_pages)) > 1:
        return None
    return pages or None


def table_authority_pages(
    table: Any,
    *,
    rows: list[dict[str, Any]],
    cells: list[dict[str, Any]],
) -> set[int] | None:
    if not isinstance(table, dict):
        return None
    pages: set[int] = set()
    if table.get("page_no") is not None:
        page = _positive_page(table.get("page_no"))
        if page is None:
            return None
        pages.add(page)
    page_numbers = table.get("page_numbers")
    if page_numbers is not None:
        if not isinstance(page_numbers, list):
            return None
        for value in page_numbers:
            page = _positive_page(value)
            if page is None:
                return None
            pages.add(page)
    for item in (*rows, *cells):
        if "page_no" not in item:
            return None
        page = _positive_page(item.get("page_no"))
        if page is None:
            return None
        pages.add(page)
    return pages or None


def filter_document_ir_for_table_page_safety(
    document_ir: dict[str, Any], receipt: dict[str, Any]
) -> dict[str, Any]:
    """Return a conservative IR subset for projection/extraction consumers."""
    validate_table_page_safety_receipt(receipt)
    excluded_pages = set(receipt["excluded_page_numbers"])
    filtered = deepcopy(document_ir)
    filtered["blocks"] = [
        block
        for block in document_ir.get("blocks") or []
        if (pages := block_authority_pages(block)) is not None and pages.isdisjoint(excluded_pages)
    ]
    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    cells_by_table: dict[str, list[dict[str, Any]]] = {}
    for row in document_ir.get("table_rows") or []:
        if isinstance(row, dict):
            rows_by_table.setdefault(str(row.get("table_id") or ""), []).append(row)
    for cell in document_ir.get("table_cells") or []:
        if isinstance(cell, dict):
            cells_by_table.setdefault(str(cell.get("table_id") or ""), []).append(cell)
    retained_table_ids: set[str] = set()
    retained_tables: list[dict[str, Any]] = []
    for table in document_ir.get("tables") or []:
        table_id = str(table.get("table_id") or "") if isinstance(table, dict) else ""
        pages = table_authority_pages(
            table,
            rows=rows_by_table.get(table_id, []),
            cells=cells_by_table.get(table_id, []),
        )
        if table_id and pages is not None and pages.isdisjoint(excluded_pages):
            retained_table_ids.add(table_id)
            retained_tables.append(table)
    filtered["tables"] = retained_tables
    filtered["table_rows"] = [
        row for row in document_ir.get("table_rows") or []
        if isinstance(row, dict) and str(row.get("table_id") or "") in retained_table_ids
    ]
    filtered["table_cells"] = [
        cell for cell in document_ir.get("table_cells") or []
        if isinstance(cell, dict) and str(cell.get("table_id") or "") in retained_table_ids
    ]
    filtered["figures"] = []
    filtered["figure_nodes"] = []
    filtered["figure_edges"] = []
    return filtered


def resolve_canonical_source_safety(conn: Any, file_id: str) -> dict[str, Any]:
    """Resolve the active canonical file state without consulting raw content."""
    try:
        row = fetch_one(
            conn,
            """SELECT d.doc_id,d.active_parse_run_id,d.active_retrieval_projection_id,
                      d.ingest_warning_codes_json,
                      p.source_document_id AS projection_document_id,
                      p.parse_run_id AS projection_parse_run_id,
                      p.status AS projection_status,p.stats_json
                 FROM kb_documents d
                 LEFT JOIN document_retrieval_projections p
                   ON p.projection_id=d.active_retrieval_projection_id
                WHERE d.source_file_id=%s
                ORDER BY d.status_updated_at DESC NULLS LAST,d.created_at DESC,d.doc_id DESC
                LIMIT 1""",
            (str(file_id),),
        )
    except Exception:
        return {"state": "indeterminate", "excluded_page_numbers": [], "warnings": [_warning(False, [])]}
    if not row:
        return {"state": "not_canonical", "excluded_page_numbers": [], "warnings": []}
    active_parse = str(row.get("active_parse_run_id") or "")
    active_projection = str(row.get("active_retrieval_projection_id") or "")
    projection_valid = (
        bool(active_parse and active_projection)
        and str(row.get("projection_status") or "") == "active"
        and str(row.get("projection_document_id") or "") == str(row.get("doc_id") or "")
        and str(row.get("projection_parse_run_id") or "") == active_parse
    )
    try:
        raw_warnings = row.get("ingest_warning_codes_json")
        warnings = raw_warnings if isinstance(raw_warnings, list) else loads_json(raw_warnings, []) or []
        warnings = warnings if isinstance(warnings, list) else []
        raw_stats = row.get("stats_json")
        stats = raw_stats if isinstance(raw_stats, dict) else loads_json(raw_stats, {}) or {}
        stats = stats if isinstance(stats, dict) else {}
    except (TypeError, ValueError):
        return {
            "state": "indeterminate",
            "doc_id": row.get("doc_id"),
            "excluded_page_numbers": [],
            "warnings": [_warning(False, [])],
        }
    receipt = stats.get("table_page_safety")
    has_warning = WARNING_TABLE_PAGES_EXCLUDED in warnings
    if not projection_valid:
        return {"state": "indeterminate", "doc_id": row.get("doc_id"), "excluded_page_numbers": [], "warnings": [_warning(False, [])]}
    if has_warning or receipt is not None:
        try:
            validate_table_page_safety_receipt(receipt)
            if not has_warning or str(stats.get("table_page_safety_hash") or "") != str(receipt["receipt_hash"]):
                raise TablePageSafetyError("table_page_safety_projection_mismatch")
        except (TablePageSafetyError, KeyError, TypeError):
            return {"state": "indeterminate", "doc_id": row.get("doc_id"), "excluded_page_numbers": [], "warnings": [_warning(False, [])]}
        excluded = list(receipt["excluded_page_numbers"])
        return {
            "state": "degraded",
            "doc_id": str(row.get("doc_id") or ""),
            "parse_run_id": active_parse,
            "projection_id": active_projection,
            "table_page_safety": receipt,
            "excluded_page_numbers": excluded,
            "warnings": [_warning(True, excluded)],
        }
    return {
        "state": "full",
        "doc_id": str(row.get("doc_id") or ""),
        "parse_run_id": active_parse,
        "projection_id": active_projection,
        "excluded_page_numbers": [],
        "warnings": [],
    }


def read_degraded_safe_text(
    conn: Any, file_id: str, *, max_chars: int | None = None
) -> dict[str, Any]:
    safety = resolve_canonical_source_safety(conn, file_id)
    if safety["state"] != "degraded":
        return {**safety, "content": None if safety["state"] in {"full", "not_canonical"} else ""}
    try:
        chunks = fetch_all(
            conn,
            """SELECT chunk_text FROM kb_chunks
                WHERE doc_id=%s AND parse_run_id=%s AND projection_id=%s
                ORDER BY chunk_order""",
            (safety["doc_id"], safety["parse_run_id"], safety["projection_id"]),
        )
    except Exception:
        return {
            "state": "indeterminate",
            "doc_id": safety.get("doc_id"),
            "excluded_page_numbers": [],
            "warnings": [_warning(False, [])],
            "content": "",
        }
    content = "\n\n".join(str(row.get("chunk_text") or "") for row in chunks).strip()
    if max_chars is not None:
        content = content[: max(0, int(max_chars))]
    return {**safety, "content": content}


def active_projection_excluded_pages(
    *,
    projection_status: Any,
    stats_json: Any,
    warning_codes: Any,
) -> list[int]:
    """Project UI page numbers only from an active, self-consistent receipt."""
    if str(projection_status or "") != "active":
        return []
    try:
        codes = loads_json(warning_codes, []) if not isinstance(warning_codes, list) else warning_codes
    except (TypeError, ValueError):
        return []
    if not isinstance(codes, list) or WARNING_TABLE_PAGES_EXCLUDED not in codes:
        return []
    try:
        stats = loads_json(stats_json, {}) if not isinstance(stats_json, dict) else stats_json
    except (TypeError, ValueError):
        return []
    if not isinstance(stats, dict):
        return []
    receipt = stats.get("table_page_safety")
    try:
        validate_table_page_safety_receipt(receipt)
    except TablePageSafetyError:
        return []
    if str(stats.get("table_page_safety_hash") or "") != str(receipt["receipt_hash"]):
        return []
    return list(receipt["excluded_page_numbers"])


def _warning(degraded: bool, excluded_pages: list[int]) -> dict[str, Any]:
    return {
        "code": WARNING_TABLE_PAGES_EXCLUDED if degraded else WARNING_SOURCE_SAFETY_INDETERMINATE,
        "excluded_page_numbers": list(excluded_pages),
    }
