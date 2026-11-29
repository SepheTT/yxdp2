"""Fail-closed page isolation for degraded canonical table parses.

Version 1 excludes whole physical pages. Version 2 additionally binds an exact
allowlist of independently verified prose outside failed table regions. Neither
version repairs tables or infers missing page provenance.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.core.database import fetch_all, fetch_one, loads_json
from app.services.document_distillation_scope import canonical_hash
from app.services.document_ocr_quality import EXCLUDED_PAGES, PARTIAL_CODE, REJECT_CODE


TABLE_PAGE_SAFETY_CONTRACT = "table_page_safety/v1"
TABLE_PAGE_SAFETY_MODE = "exclude_pages"
VERIFIED_PROSE_CONTRACT = "table_page_safety/v2"
CONFIRMED_TABLE_CONTRACT = "table_page_safety/v3"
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
    ocr_unverified_page_numbers: list[int] | set[int] | None = None,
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
        "ocr_unverified_page_numbers": sorted(set(ocr_unverified_page_numbers or [])),
    }
    validate_table_page_safety_receipt({**receipt, "receipt_hash": canonical_hash(receipt)})
    receipt["receipt_hash"] = canonical_hash(receipt)
    return receipt


def validate_table_page_safety_receipt(receipt: Any) -> dict[str, Any]:
    if not isinstance(receipt, dict):
        raise TablePageSafetyError("table_page_safety_missing")
    if str(receipt.get("contract_version") or "") not in {TABLE_PAGE_SAFETY_CONTRACT, VERIFIED_PROSE_CONTRACT, CONFIRMED_TABLE_CONTRACT}:
        raise TablePageSafetyError("table_page_safety_contract_invalid")
    expected_mode = ("exclude_unconfirmed_tables" if receipt["contract_version"] == CONFIRMED_TABLE_CONTRACT else "exclude_tables_keep_verified_prose" if receipt["contract_version"] == VERIFIED_PROSE_CONTRACT else TABLE_PAGE_SAFETY_MODE)
    if str(receipt.get("mode") or "") != expected_mode:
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
        (receipt.get("ocr_unverified_page_numbers", []), "table_page_safety_ocr_pages_invalid"),
    ):
        if not isinstance(values, list):
            raise TablePageSafetyError(code)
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
    if receipt["contract_version"] == VERIFIED_PROSE_CONTRACT or (receipt["contract_version"] == CONFIRMED_TABLE_CONTRACT and receipt.get("verified_prose")):
        entries = receipt.get("verified_prose")
        if not isinstance(entries, list) or not entries:
            raise TablePageSafetyError("table_page_safety_prose_invalid")
        for entry in entries:
            if (not isinstance(entry, dict)
                or set(entry) != {"source_item_id", "page_no", "text_hash", "block_hash"}
                or type(entry["page_no"]) is not int
                or entry["page_no"] not in excluded
                or any(not isinstance(entry[key], str) or not entry[key]
                       for key in ("source_item_id", "text_hash", "block_hash"))):
                raise TablePageSafetyError("table_page_safety_prose_invalid")
    if receipt["contract_version"] == CONFIRMED_TABLE_CONTRACT:
        entries = receipt.get("confirmed_tables")
        if not isinstance(entries, list) or not entries:
            raise TablePageSafetyError("table_page_safety_confirmed_tables_invalid")
        ids = set()
        for entry in entries:
            if (not isinstance(entry, dict) or set(entry) != {"table_id", "source_file_sha256", "source_item_id", "page_no", "repair_hash", "content_hash"}
                or type(entry.get("page_no")) is not int or entry["page_no"] not in excluded
                or any(not isinstance(entry.get(k), str) or not entry[k] for k in ("table_id", "source_file_sha256", "source_item_id", "repair_hash", "content_hash"))
                or entry["table_id"] in ids):
                raise TablePageSafetyError("table_page_safety_confirmed_tables_invalid")
            ids.add(entry["table_id"])
    supplied_hash = str(receipt.get("receipt_hash") or "")
    expected_hash = canonical_hash({key: value for key, value in receipt.items() if key != "receipt_hash"})
    if supplied_hash != expected_hash:
        raise TablePageSafetyError("table_page_safety_hash_mismatch")
    return receipt


def preserve_verified_prose(receipt: dict[str, Any], *, source_path: Any,
                            structured_content: dict[str, Any]) -> dict[str, Any]:
    """Re-admit only independently aligned prose outside known failed tables.

    Missing/ambiguous table geometry and structural failures remain whole-page
    quarantines. Original raw artifacts and v1 receipts are never rewritten.
    """
    import hashlib
    from pathlib import Path
    from app.services.document_mineru_ir_service import (
        normalize_mineru_blocks, _table_bboxes_by_page, _valid_normalized_bbox,
    )
    validate_table_page_safety_receipt(receipt)
    if receipt["reason_codes"] != ["table_alignment_failed"]:
        return receipt
    try:
        source_hash = hashlib.sha256(Path(source_path).read_bytes()).hexdigest()
    except OSError:
        return receipt
    boxes = _table_bboxes_by_page(structured_content)
    invalid_pages = {
        table.get("page_idx", -1) + 1 for table in structured_content.get("tables", [])
        if _valid_normalized_bbox(table.get("bbox")) is None
    }
    blocks = normalize_mineru_blocks(
        manifest={"source_file_sha256": source_hash},
        structured_content=structured_content, source_path=source_path,
    )
    eligible = []
    for block in blocks:
        page = block.get("page_no")
        bbox = _valid_normalized_bbox(block.get("bbox"))
        if (page not in receipt["excluded_page_numbers"] or page in invalid_pages
            or not boxes.get(page) or bbox is None
            or block.get("source_boundary_status") != "verified"
            or block.get("source_fragment_coverage_status") not in {"complete", "partial"}
            or block_authority_pages(block) != {page}
            or block.get("block_kind") not in {"text_segment", "section_heading", "list_item"}):
            continue
        if any(bbox[0] < box[2] and box[0] < bbox[2]
               and bbox[1] < box[3] and box[1] < bbox[3] for box in boxes[page]):
            continue
        eligible.append({key: block[key] for key in
                         ("source_item_id", "page_no", "text_hash", "block_hash")})
    if not eligible:
        return receipt
    result = {**receipt, "contract_version": VERIFIED_PROSE_CONTRACT,
              "mode": "exclude_tables_keep_verified_prose",
              "verified_prose": eligible}
    result["receipt_hash"] = canonical_hash({k: v for k, v in result.items() if k != "receipt_hash"})
    return validate_table_page_safety_receipt(result)


def _allowed_prose(block: dict[str, Any], receipt: dict[str, Any]) -> bool:
    if receipt.get("contract_version") not in {VERIFIED_PROSE_CONTRACT, CONFIRMED_TABLE_CONTRACT}:
        return False
    from app.services.document_distillation_scope import sha256_uri
    ref = block.get("source_ref") or {}
    if (block.get("source_boundary_status") != "verified"
        or block.get("text_hash") != sha256_uri(block.get("text") or "")
        or block.get("block_hash") != canonical_hash({"source_ref": ref, "text_hash": block.get("text_hash")})):
        return False
    identity = {key: block.get(key) for key in ("source_item_id", "page_no", "text_hash", "block_hash")}
    return identity in receipt.get("verified_prose", []) and block_authority_pages(block) == {block.get("page_no")}


def filter_parse_result_for_table_page_safety(parsed: Any) -> Any:
    """Build an IR input without excluded page content; keep raw parse intact.

    Empty or divergent table structures must be isolated before IR table
    normalization/serialization, not only when projecting retrieval chunks.
    The original ParseResult remains the persisted raw OCR artifact.
    """
    metadata = getattr(parsed, "metadata", None) or {}
    admission = metadata.get("table_page_alignment") or {}
    if admission.get("contract_version") == "table_page_alignment/v2":
        # This report names exact malformed table objects. Keep every other
        # table and all prose on the page; the persisted raw OCR is untouched.
        excluded = {(v["page_no"] - 1, v["source_item_id"]) for v in admission["excluded_table_items"]}
        if not excluded:
            return parsed
        filtered = deepcopy(parsed)
        structured = filtered.metadata["structured_content"]
        for page in structured["pages"]:
            page["items"] = [item for item in page["items"] if item.get("type") != "table"
                             or (page["page_idx"], item.get("item_id")) not in excluded]
        structured["tables"] = [t for t in structured["tables"] if (t["page_idx"], t.get("item_id")) not in excluded]
        structured["table_count"] = len(structured["tables"])
        from app.services.document_parse_orchestrator_service import mineru_page_text
        page_texts = {p["page_idx"] + 1: mineru_page_text(p) for p in structured["pages"]}
        for page in filtered.pages:
            if page["page_no"] in {p + 1 for p, _ in excluded}:
                page["text"] = page_texts[page["page_no"]]
        filtered.text = "\n\n".join(p["text"] for p in filtered.pages if p.get("text"))
        return filtered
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
            allowed_ids = {
                entry["source_item_id"] for entry in receipt.get("verified_prose", [])
                if receipt.get("contract_version") == VERIFIED_PROSE_CONTRACT
                and entry["page_no"] == page["page_idx"] + 1
            }
            page["items"] = [item for item in page["items"]
                             if item.get("type") != "table" and item.get("item_id") in allowed_ids]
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
    for value in (block, source_ref):
        page_numbers = value.get("page_numbers")
        if page_numbers is not None:
            if not isinstance(page_numbers, list) or any(_positive_page(page) is None for page in page_numbers):
                return None
            pages.update(page_numbers)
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
    return filter_document_ir_pages(
        document_ir, set(receipt["excluded_page_numbers"]),
        allow_block=lambda block: _allowed_prose(block, receipt),
        allow_table=lambda table: _allowed_table(table, document_ir, receipt),
    )


def filter_document_ir_pages(
    document_ir: dict[str, Any], excluded_pages: set[int], *,
    allow_block=None, allow_table=None, keep_figures: bool = False,
) -> dict[str, Any]:
    filtered = dict(document_ir)
    filtered["blocks"] = [
        block
        for block in document_ir.get("blocks") or []
        if (pages := block_authority_pages(block)) is not None
        and (pages.isdisjoint(excluded_pages) or (allow_block and allow_block(block)))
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
        if table_id and pages is not None and (pages.isdisjoint(excluded_pages) or (allow_table and allow_table(table))):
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
    figure_ids = {
        figure["figure_id"] for figure in document_ir.get("figures") or []
        if keep_figures and (pages := block_authority_pages(figure)) is not None
        and pages.isdisjoint(excluded_pages)
    }
    for key in ("figures", "figure_nodes", "figure_edges"):
        filtered[key] = [item for item in document_ir.get(key) or [] if item.get("figure_id") in figure_ids]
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
    ocr_pages = stats.get(EXCLUDED_PAGES) or []
    if not projection_valid:
        warning = {"code": REJECT_CODE, "excluded_page_numbers": []} if not active_parse and REJECT_CODE in warnings else _warning(False, [])
        return {"state": "indeterminate", "doc_id": row.get("doc_id"), "excluded_page_numbers": [], "warnings": [warning]}
    if (not isinstance(ocr_pages, list) or any(_positive_page(page) is None for page in ocr_pages)
            or bool(ocr_pages) != (PARTIAL_CODE in warnings)):
        return {"state": "indeterminate", "doc_id": row.get("doc_id"), "excluded_page_numbers": [], "warnings": [_warning(False, [])]}
    table_pages = []
    if has_warning or receipt is not None:
        try:
            validate_table_page_safety_receipt(receipt)
            if not has_warning or str(stats.get("table_page_safety_hash") or "") != str(receipt["receipt_hash"]):
                raise TablePageSafetyError("table_page_safety_projection_mismatch")
        except (TablePageSafetyError, KeyError, TypeError):
            return {"state": "indeterminate", "doc_id": row.get("doc_id"), "excluded_page_numbers": [], "warnings": [_warning(False, [])]}
        table_pages = list(receipt["excluded_page_numbers"])
    if table_pages or ocr_pages:
        return {
            "state": "degraded",
            "doc_id": str(row.get("doc_id") or ""),
            "parse_run_id": active_parse,
            "projection_id": active_projection,
            "table_page_safety": receipt,
            "excluded_page_numbers": sorted(set(table_pages) | set(ocr_pages)),
            **({EXCLUDED_PAGES: ocr_pages} if ocr_pages else {}),
            "warnings": ([_warning(True, table_pages)] if table_pages else []) + (
                [{"code": PARTIAL_CODE, "excluded_page_numbers": ocr_pages}] if ocr_pages else []),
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
    original_chars = len(content)
    if max_chars is not None:
        content = content[: max(0, int(max_chars))]
    return {**safety, "content": content, 'original_chars': original_chars,
        'delivered_chars': len(content), 'truncated': len(content) < original_chars}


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


def _table_content_hash(document_ir: dict[str, Any], table: dict[str, Any]) -> str:
    table_id = table["table_id"]
    return canonical_hash({"table": table,
        "cells": [x for x in document_ir.get("table_cells", []) if x.get("table_id") == table_id],
        "rows": [x for x in document_ir.get("table_rows", []) if x.get("table_id") == table_id]})


def _table_permission(document_ir: dict[str, Any], table: dict[str, Any]) -> dict[str, Any]:
    return {"table_id": table["table_id"], "source_file_sha256": document_ir.get("source_file_sha256"),
            "source_item_id": table.get("source_item_id"), "page_no": table.get("page_no"),
            "repair_hash": table.get("repair_hash"), "content_hash": _table_content_hash(document_ir, table)}


def allow_confirmed_table(receipt: dict[str, Any], document_ir: dict[str, Any], table_id: str) -> dict[str, Any]:
    """Called only after authenticated image confirmation and canonical rebuild."""
    validate_table_page_safety_receipt(receipt)
    table = next(t for t in document_ir["tables"] if t["table_id"] == table_id)
    updated = deepcopy(receipt)
    updated.update(contract_version=CONFIRMED_TABLE_CONTRACT, mode="exclude_unconfirmed_tables")
    updated["confirmed_tables"] = [x for x in updated.get("confirmed_tables", []) if x["table_id"] != table_id]
    updated["confirmed_tables"].append(_table_permission(document_ir, table))
    updated.pop("receipt_hash", None)
    updated["receipt_hash"] = canonical_hash(updated)
    return validate_table_page_safety_receipt(updated)


def _allowed_table(table: dict[str, Any], document_ir: dict[str, Any], receipt: dict[str, Any]) -> bool:
    return (receipt.get("contract_version") == CONFIRMED_TABLE_CONTRACT
            and _table_permission(document_ir, table) in receipt.get("confirmed_tables", []))
