"""Non-serving failed-table candidates and explicit source-image confirmation.

A model suggestion is never authority. Only the existing owner/admin repair
endpoint creates a confirmation for the exact edited payload and source page.
"""
from __future__ import annotations

from collections import Counter
import hashlib
import math
from pathlib import Path
from typing import Any

from app.services.document_distillation_scope import canonical_hash

FAILED_TABLE_VERSION = "failed-table-image/v1"
IMAGE_CONFIRMATION_VERSION = "table-image-confirmation/v1"


def _raw_ocr_draft(content: dict) -> dict | None:
    """Offer a bounded editing draft; OCR text never authorizes a table."""
    from app.services.document_mineru_ir_service import parse_html_table_cells
    from app.services.document_structure_repair_service import (
        DocumentStructureRepairError, normalize_table_repair_payload,
    )

    html = content.get("html")
    if not isinstance(html, str) or len(html.encode("utf-8")) > 256 * 1024:
        return None
    cells = parse_html_table_cells(html)
    if not cells or any(cell.get("colspan") != 1 or cell.get("text") == "^" for cell in cells):
        return None
    rows = max(cell["row_index"] + cell["rowspan"] - 1 for cell in cells)
    columns = max(cell["column_index"] for cell in cells)
    if not (2 <= rows <= 200 and 2 <= columns <= 20):
        return None
    matrix = [[None for _ in range(columns)] for _ in range(rows)]
    for cell in cells:
        row, column, span = cell["row_index"] - 1, cell["column_index"] - 1, cell["rowspan"]
        if row < 0 or column < 0 or column >= columns or span < 1 or row + span > rows:
            return None
        if any(matrix[index][column] is not None for index in range(row, row + span)):
            return None
        matrix[row][column] = cell["text"]
        for index in range(row + 1, row + span):
            matrix[index][column] = "^"
    if any(value is None for row in matrix for value in row):
        return None
    try:
        normalized = normalize_table_repair_payload({
            "matrix": matrix,
            "caption": content.get("caption") if isinstance(content.get("caption"), list) else [],
            "footnote": content.get("footnote") if isinstance(content.get("footnote"), list) else [],
        })
    except DocumentStructureRepairError:
        return None
    return {"draft_origin": "mineru_raw_unverified", **normalized}


def failed_table_candidates(*, document_ir: dict, structured_content: dict | None,
                            raw_artifact_hash: str, table_page_safety: dict | None) -> list[dict]:
    if not table_page_safety or not isinstance(structured_content, dict):
        return []
    from app.services.document_table_page_safety_service import validate_table_page_safety_receipt
    validate_table_page_safety_receipt(table_page_safety)
    if structured_content.get("schema_version") != "mineru_structured_content/v1":
        return []
    pages = structured_content.get("pages") or []
    counts = Counter(str(item.get("item_id") or "") for page in pages
                     for item in page.get("items", []) if isinstance(item, dict))
    repaired = {str(t.get("source_item_id")) for t in document_ir.get("tables", [])
                if t.get("image_confirmation_version") == IMAGE_CONFIRMATION_VERSION}
    candidates = []
    for page in pages:
        idx = page.get("page_idx")
        if type(idx) is not int or idx + 1 not in table_page_safety["excluded_page_numbers"]:
            continue
        for order, item in enumerate(page.get("items") or []):
            if item.get("type") != "table":
                continue
            item_id = str(item.get("item_id") or "")
            if item_id in repaired:
                continue
            bbox = item.get("bbox")
            valid_bbox = (isinstance(bbox, list) and len(bbox) == 4
                          and all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1000 for v in bbox)
                          and bbox[0] < bbox[2] and bbox[1] < bbox[3])
            reason = ("failed_table_identity_ambiguous" if not item_id or counts[item_id] != 1
                      else "failed_table_bbox_unavailable" if not valid_bbox else None)
            identity = {"detector_version": FAILED_TABLE_VERSION,
                        "source_document_id": document_ir.get("source_document_id") or document_ir.get("source_id"),
                        "source_file_sha256": document_ir.get("source_file_sha256"),
                        "parse_run_id": document_ir.get("parse_run_id"),
                        "document_ir_hash": document_ir.get("ir_hash"),
                        "raw_artifact_hash": raw_artifact_hash,
                        "source_item_id": item_id, "source_item_content_hash": canonical_hash(item),
                        "page_no": idx + 1, "bbox": bbox,
                        "safety_hash": table_page_safety["receipt_hash"]}
            content = item.get("content") or {}
            candidates.append({**identity, "candidate_hash": canonical_hash(identity),
                               "candidate_kind": "table", "repair_origin": "failed_table",
                               "status": "review_required", "repair_unavailable_reason": reason,
                               "source_item_type": "table", "bbox_space": "mineru_normalized_1000",
                               "text": str(content.get("text") or content.get("html") or ""),
                               "raw_ocr_draft": _raw_ocr_draft(content),
                               "reason_codes": table_page_safety["reason_codes"],
                               "derived_blocks": [], "page_order_index": order,
                               "display_block_id": "failed-table:" + canonical_hash(identity)[7:31]})
    return candidates


def _identified_matrix_draft(document_ir: dict, table: dict) -> dict | None:
    """Copy detected cells for editing only; never assert that this grid is safe."""
    from app.services.document_structure_repair_service import (
        DocumentStructureRepairError, normalize_table_repair_payload,
    )
    rows, columns = table.get("row_count"), table.get("column_count")
    if type(rows) is not int or type(columns) is not int or not (2 <= rows <= 200 and 2 <= columns <= 20):
        return None
    matrix = [[None for _ in range(columns)] for _ in range(rows)]
    for cell in document_ir.get("table_cells") or []:
        if cell.get("table_id") != table.get("table_id"):
            continue
        r, c = cell.get("row_index"), cell.get("column_index")
        rs, cs = cell.get("rowspan", 1), cell.get("colspan", 1)
        if any(type(v) is not int or v < 1 for v in (r, c, rs, cs)) or r + rs - 1 > rows or c + cs - 1 > columns:
            return None
        for y in range(r - 1, r - 1 + rs):
            for x in range(c - 1, c - 1 + cs):
                if matrix[y][x] is not None:
                    return None
                # The editor supports vertical inheritance; horizontal merged
                # values are repeated in the unverified editing draft.
                matrix[y][x] = str(cell.get("text") or "") if y == r - 1 else "^"
    if any(value is None for row in matrix for value in row):
        return None
    try:
        payload = normalize_table_repair_payload({"matrix": matrix,
            "caption": table.get("caption") or [], "footnote": table.get("footnote") or []})
    except DocumentStructureRepairError:
        return None
    return {"draft_origin": "identified_matrix_unverified", **payload}


def untrusted_table_candidates(*, document_ir: dict, structured_content: dict | None,
                               raw_artifact_hash: str) -> list[dict]:
    """Locate a single-page IR table in its immutable provider artifact."""
    raw_items = {}
    if isinstance(structured_content, dict) and structured_content.get("schema_version") == "mineru_structured_content/v1":
        for page in structured_content.get("pages") or []:
            for order, item in enumerate(page.get("items") or []):
                raw_items.setdefault(str(item.get("item_id") or ""), []).append((page.get("page_idx"), order, item))
    tables = document_ir.get("tables") or []
    counts = Counter(str(value) for table in tables
                     for value in (table.get("source_item_ids") or [table.get("source_item_id")]) if value)
    candidates = []
    for table in tables:
        if table.get("structure_status") != "needs_human_review" and table.get("matrix_status") != "untrusted":
            continue
        ids = list(dict.fromkeys(table.get("source_item_ids") or [table.get("source_item_id")]))
        item_id = str(ids[0] or "") if len(ids) == 1 else ""
        matches = raw_items.get(item_id, [])
        idx, order, item = matches[0] if len(matches) == 1 else (None, 0, {})
        bbox = item.get("bbox")
        valid_bbox = (isinstance(bbox, list) and len(bbox) == 4
            and all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1000 for v in bbox)
            and bbox[0] < bbox[2] and bbox[1] < bbox[3])
        reason = ("untrusted_table_identity_ambiguous" if not item_id or counts[item_id] != 1 or len(matches) != 1
            else "untrusted_table_location_unavailable" if item.get("type") != "table" or not valid_bbox
                or type(idx) is not int or idx + 1 != table.get("page_no")
                or len(table.get("page_numbers") or [table.get("page_no")]) != 1 else None)
        identity = {"detector_version": "untrusted-table-image/v1",
            "source_document_id": document_ir.get("source_document_id") or document_ir.get("source_id"),
            "source_file_sha256": document_ir.get("source_file_sha256"),
            "parse_run_id": document_ir.get("parse_run_id"), "document_ir_hash": document_ir.get("ir_hash"),
            "raw_artifact_hash": raw_artifact_hash, "source_item_id": item_id,
            "source_item_content_hash": canonical_hash(item), "table_id": table.get("table_id"),
            "table_content_hash": canonical_hash(table), "page_no": table.get("page_no"), "bbox": bbox}
        candidates.append({**identity, "candidate_hash": canonical_hash(identity),
            "candidate_kind": "table", "repair_origin": "untrusted_table", "status": "review_required",
            "repair_unavailable_reason": reason, "source_item_type": "table",
            "bbox_space": "mineru_normalized_1000", "text": str((item.get("content") or {}).get("text") or ""),
            "raw_ocr_draft": _identified_matrix_draft(document_ir, table),
            "reason_codes": ["table_structure_untrusted"], "derived_blocks": [],
            "page_order_index": table.get("page_order_index") if table.get("page_order_index") is not None else order,
            "display_block_id": table.get("table_id")})
    return candidates


def table_repair_candidates(*, document_ir: dict, structured_content: dict | None,
                            raw_artifact_hash: str = "", table_page_safety: dict | None = None) -> list[dict]:
    from app.services.document_mineru_ir_service import detect_suspected_table_candidates
    untrusted = untrusted_table_candidates(document_ir=document_ir, structured_content=structured_content,
                                         raw_artifact_hash=raw_artifact_hash)
    untrusted_ids = {c["source_item_id"] for c in untrusted if c["source_item_id"]}
    return [*detect_suspected_table_candidates(document_ir=document_ir, structured_content=structured_content,
                                              raw_artifact_hash=raw_artifact_hash),
            *[c for c in failed_table_candidates(document_ir=document_ir, structured_content=structured_content,
                raw_artifact_hash=raw_artifact_hash, table_page_safety=table_page_safety)
                if c["source_item_id"] not in untrusted_ids], *untrusted]


def verify_source_file(path: Path, expected: str) -> None:
    actual = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    if not expected or actual != expected.removeprefix("sha256:"):
        raise ValueError("structure_repair_source_file_changed")


def image_confirmation(*, source_path: Path, candidate: dict, payload: dict,
                       supplied: dict | None, created_by: str) -> dict:
    if candidate.get("repair_unavailable_reason"):
        raise ValueError(candidate["repair_unavailable_reason"])
    if not created_by or not isinstance(supplied, dict) or supplied.get("contract_version") != IMAGE_CONFIRMATION_VERSION:
        raise ValueError("table_image_confirmation_required")
    verify_source_file(source_path, str(candidate.get("source_file_sha256") or ""))
    from app.services.document_parsed_content_service import render_pdf_bbox_crop
    _, asset_hash = render_pdf_bbox_crop(source_path, page_no=candidate["page_no"],
                                         bbox=[0, 0, 1000, 1000], bbox_space="mineru_normalized_1000")
    if supplied.get("page_asset_hash") != asset_hash:
        raise ValueError("table_image_confirmation_changed")
    return {"contract_version": IMAGE_CONFIRMATION_VERSION, "page_asset_hash": asset_hash,
            "source_file_sha256": candidate["source_file_sha256"], "page_no": candidate["page_no"],
            "target_bbox": candidate["bbox"], "candidate_hash": candidate["candidate_hash"],
            "payload_hash": canonical_hash(payload), "confirmed_by": created_by}
