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


def table_repair_candidates(*, document_ir: dict, structured_content: dict | None,
                            raw_artifact_hash: str = "", table_page_safety: dict | None = None) -> list[dict]:
    from app.services.document_mineru_ir_service import detect_suspected_table_candidates
    return [*detect_suspected_table_candidates(document_ir=document_ir, structured_content=structured_content,
                                              raw_artifact_hash=raw_artifact_hash),
            *failed_table_candidates(document_ir=document_ir, structured_content=structured_content,
                                     raw_artifact_hash=raw_artifact_hash, table_page_safety=table_page_safety)]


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
