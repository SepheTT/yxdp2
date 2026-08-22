"""Read model for the single library ``查看解析内容`` entry point.

The service intentionally reads either the DB-pinned canonical Document IR or
the active generic KB chunk projection.  It never combines two parse versions
and never accepts a client-supplied storage path.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import uuid
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.core.storage import FileResolverError, require_local_path
from app.services.document_ir_repository_service import DocumentIrRepositoryError, load_document_ir
from app.services.document_mineru_ir_service import detect_suspected_table_candidates
from app.services.document_parse_orchestrator_service import load_document_table_preview
from app.services.document_retrieval_diagnostics_service import (
    DocumentRetrievalDiagnosticsError,
    load_active_structural_snapshot,
)
from app.services.document_structure_contract import GRAPH_REVIEWABLE_STATUSES, graph_qa_eligible
from app.services.document_version_scope_service import active_version_predicate


MAX_CONTENT_LIMIT = 100
MAX_PAGE_CONTENT_LIMIT = 500
CONTENT_KINDS = frozenset({"all", "text", "table", "figure"})
_ACTIVE_CHUNK_VERSION = active_version_predicate(alias="kc")


class ParsedContentError(ValueError):
    def __init__(self, code: str, *, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


def table_source_identity_hash(document_ir: dict[str, Any], table_id: str) -> str:
    """Hash the exact source table and cells that an edited version replaces."""
    table = next(
        (
            item
            for item in document_ir.get("tables") or []
            if str(item.get("table_id") or "") == str(table_id or "")
        ),
        None,
    )
    if not table:
        raise ParsedContentError("table_not_found", status=404)
    cells = sorted(
        (
            item
            for item in document_ir.get("table_cells") or []
            if str(item.get("table_id") or "") == str(table_id or "")
        ),
        key=lambda item: (
            int(item.get("row_index") or 0),
            int(item.get("column_index") or 0),
            str(item.get("cell_id") or ""),
        ),
    )
    payload = json.dumps(
        {"table": table, "cells": cells},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def _cursor_secret() -> bytes:
    secret = str(get_settings().jwt_secret or "").strip()
    if not secret:
        raise ParsedContentError("parsed_content_cursor_secret_unavailable", status=503)
    return secret.encode("utf-8")


def _encode_cursor(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signature = hmac.new(_cursor_secret(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(raw + b"." + signature).decode("ascii").rstrip("=")


def _decode_cursor(value: str) -> dict[str, Any]:
    try:
        padded = str(value or "") + "=" * (-len(str(value or "")) % 4)
        encoded = base64.urlsafe_b64decode(padded.encode("ascii"))
        if len(encoded) < 33 or encoded[-33:-32] != b".":
            raise ValueError
        raw, signature = encoded[:-33], encoded[-32:]
        expected = hmac.new(_cursor_secret(), raw, hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            raise ValueError
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError
        return payload
    except (ValueError, TypeError, UnicodeError, binascii.Error, json.JSONDecodeError) as exc:
        raise ParsedContentError("parsed_content_cursor_invalid", status=400) from exc


def _page(value: Any) -> int | None:
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _order(item: dict[str, Any]) -> tuple[int, int, int, str]:
    kind_order = {"text": 0, "table": 1, "figure": 2}
    return (
        _page(item.get("page_no")) or 0,
        int(item.get("page_order_index") or item.get("order_index") or 0),
        kind_order.get(str(item.get("kind") or ""), 9),
        str(item.get("id") or ""),
    )


def _figure_reviews(conn: Any, parse_run_id: str, figure_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Read only exact-hash reviews; a missing/failed review stays fail-closed."""
    ids = [str(value).strip() for value in figure_ids if str(value).strip()]
    if not conn or not parse_run_id or not ids:
        return {}
    try:
        rows = fetch_all(
            conn,
            """SELECT review_id,parse_run_id,figure_id,graph_hash,decision,reason,reviewer_user_id,reviewed_at
                 FROM document_figure_structure_reviews
                WHERE parse_run_id=%s AND figure_id = ANY(%s)
                ORDER BY reviewed_at DESC, review_id DESC""",
            (parse_run_id, ids),
        )
    except Exception:  # noqa: BLE001 - an unavailable review projection cannot make QA eligible
        return {}
    selected: dict[str, dict[str, Any]] = {}
    for row in rows:
        figure_id = str(row.get("figure_id") or "")
        if figure_id and figure_id not in selected:
            selected[figure_id] = dict(row)
    return selected


def _effective_figure(figure: dict[str, Any], review: dict[str, Any] | None = None) -> dict[str, Any]:
    effective = dict(figure)
    if review and str(review.get("graph_hash") or "") == str(figure.get("graph_hash") or ""):
        effective["structure_review"] = {
            "review_id": review.get("review_id"),
            "graph_hash": review.get("graph_hash"),
            "decision": review.get("decision"),
            "reason": review.get("reason"),
            "reviewer_user_id": review.get("reviewer_user_id"),
            "reviewed_at": review.get("reviewed_at"),
            "parse_run_id": review.get("parse_run_id"),
        }
        effective["graph_review_status"] = str(review.get("decision") or "unreviewed")
    effective["qa_eligible"] = graph_qa_eligible(effective)
    return effective


def _canonical_items(
    document_ir: dict[str, Any],
    conn: Any = None,
    *,
    raw_ocr_payload: dict[str, Any] | None = None,
    raw_artifact_hash: str = "",
    visual_structure_shadow: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    candidates = detect_suspected_table_candidates(
        document_ir=document_ir,
        structured_content=raw_ocr_payload,
        raw_artifact_hash=raw_artifact_hash,
    )
    candidates_by_block = {
        str(candidate.get("display_block_id") or ""): candidate
        for candidate in candidates
        if str(candidate.get("display_block_id") or "")
    }
    serving_shadow = (
        visual_structure_shadow
        if isinstance(visual_structure_shadow, dict)
        and not bool(visual_structure_shadow.get("serving_disabled"))
        else {}
    )
    visual_suggestions = {
        (str(item.get("source_item_id") or ""), str(item.get("candidate_hash") or "")): item
        for item in serving_shadow.get("table_candidates") or []
        if isinstance(item, dict)
    }
    for block in document_ir.get("blocks") or []:
        if str(block.get("block_kind") or "") == "figure":
            continue
        text = str(block.get("text") or "")
        if not text.strip():
            continue
        block_id = str(block.get("block_id") or "")
        candidate = candidates_by_block.get(block_id)
        if candidate:
            suggestion = visual_suggestions.get(
                (str(candidate.get("source_item_id") or ""), str(candidate.get("candidate_hash") or ""))
            )
            if suggestion:
                candidate = {
                    **candidate,
                    "visual_crop_bbox": suggestion.get("visual_crop_bbox"),
                    "visual_suggestion": suggestion,
                }
        items.append(
            {
                "kind": "text",
                "id": block.get("block_id"),
                "text": text,
                "source_kind": "canonical_ir",
                "page_no": _page(block.get("page_no")),
                "page_order_index": block.get("page_order_index"),
                "order_index": block.get("order_index"),
                "bbox": block.get("bbox"),
                "source_ref": block.get("source_ref") or {},
                "text_hash": block.get("text_hash"),
                "role_hint": block.get("role_hint"),
                "source_boundary_status": block.get("source_boundary_status"),
                "source_boundary_reason": block.get("source_boundary_reason"),
                "source_fragment_coverage_status": block.get(
                    "source_fragment_coverage_status"
                ),
                "structure_candidate": candidate,
                "candidate_asset_url": (
                    f"/api/v1/library/files/{{file_id}}/parsed-content/candidates/"
                    f"{candidate.get('source_item_id')}/asset"
                    if candidate
                    else None
                ),
            }
        )
    for table in document_ir.get("tables") or []:
        items.append(
            {
                "kind": "table",
                "id": table.get("table_id"),
                "page_no": _page(table.get("page_no")),
                "page_order_index": table.get("page_order_index"),
                "order_index": table.get("order_index"),
                "caption": table.get("caption") or [],
                "footnote": table.get("footnote") or [],
                "structure_status": table.get("structure_status"),
                "matrix_status": table.get("matrix_status") or "untrusted",
                "row_count": table.get("row_count"),
                "column_count": table.get("column_count"),
                "slot_map_hash": table.get("slot_map_hash"),
                "slot_map_unknown_reasons": table.get("slot_map_unknown_reasons") or [],
                "hydrate_url": f"/api/v1/library/files/{{file_id}}/parsed-content/tables/{table.get('table_id')}",
                "source_ref": {
                    "source_type": "document_table",
                    "parse_run_id": document_ir.get("parse_run_id"),
                    "table_id": table.get("table_id"),
                    "page_no": table.get("page_no"),
                    "bbox": table.get("bbox"),
                },
            }
        )
    nodes_by_figure: dict[str, list[dict[str, Any]]] = {}
    edges_by_figure: dict[str, list[dict[str, Any]]] = {}
    for node in document_ir.get("figure_nodes") or []:
        nodes_by_figure.setdefault(str(node.get("figure_id") or ""), []).append(node)
    for edge in document_ir.get("figure_edges") or []:
        edges_by_figure.setdefault(str(edge.get("figure_id") or ""), []).append(edge)
    figures = [figure for figure in document_ir.get("figures") or [] if isinstance(figure, dict)]
    reviews = _figure_reviews(
        conn,
        str(document_ir.get("parse_run_id") or ""),
        [str(figure.get("figure_id") or "") for figure in figures],
    )
    for raw_figure in figures:
        figure = _effective_figure(raw_figure, reviews.get(str(raw_figure.get("figure_id") or "")))
        figure_id = str(figure.get("figure_id") or "")
        items.append(
            {
                "kind": "figure",
                "id": figure_id,
                "page_no": _page(figure.get("page_no")),
                "page_order_index": figure.get("page_order_index"),
                "figure_kind": figure.get("figure_kind"),
                "bbox": figure.get("bbox"),
                "bbox_space": figure.get("bbox_space") or "unknown",
                "caption": figure.get("caption") or [],
                "asset_ref": figure.get("asset_ref") or None,
                "asset_hash": figure.get("asset_hash") or None,
                "crop_transform": figure.get("crop_transform"),
                "graph_extraction_status": figure.get("graph_extraction_status") or "unsupported",
                "graph_review_status": figure.get("graph_review_status") or "unreviewed",
                "graph_hash": figure.get("graph_hash") or None,
                "qa_eligible": graph_qa_eligible(figure),
                "node_count": len(nodes_by_figure.get(figure_id, [])),
                "edge_count": len(edges_by_figure.get(figure_id, [])),
                "hydrate_url": f"/api/v1/library/files/{{file_id}}/parsed-content/figures/{figure_id}",
                "asset_url": f"/api/v1/library/files/{{file_id}}/parsed-content/figures/{figure_id}/asset",
                "source_ref": {
                    "source_type": "document_figure",
                    "parse_run_id": document_ir.get("parse_run_id"),
                    "figure_id": figure_id,
                    "page_no": figure.get("page_no"),
                    "bbox": figure.get("bbox"),
                    "graph_hash": figure.get("graph_hash") or "",
                },
            }
        )
    return sorted(items, key=_order)


def _generic_items(conn: Any, doc_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    document = fetch_one(
        conn,
        "SELECT doc_id,doc_title,parse_status,index_status,active_parse_run_id FROM kb_documents WHERE doc_id=%s",
        (doc_id,),
    )
    if not document:
        raise ParsedContentError("parsed_content_document_not_found", status=404)
    rows = fetch_all(
        conn,
        f"""SELECT kc.chunk_order,kc.page_no,kc.paragraph_id,kc.chunk_text,kc.parse_run_id
            FROM kb_chunks kc WHERE kc.doc_id=%s AND {_ACTIVE_CHUNK_VERSION}
            ORDER BY kc.chunk_order,kc.kb_chunk_id""",
        (doc_id,),
    )
    items = [
        {
            "kind": "text",
            "id": row.get("paragraph_id") or f"chunk-{row.get('chunk_order')}",
            "text": row.get("chunk_text") or "",
            "page_no": _page(row.get("page_no")),
            "order_index": row.get("chunk_order"),
            "page_order_index": row.get("chunk_order"),
            "source_kind": "generic_kb",
            "source_ref": {
                "source_type": "generic_kb_chunk",
                "doc_id": doc_id,
                "parse_run_id": row.get("parse_run_id") or document.get("active_parse_run_id"),
                "paragraph_id": row.get("paragraph_id"),
                "chunk_order": row.get("chunk_order"),
            },
        }
        for row in rows
        if str(row.get("chunk_text") or "").strip()
    ]
    return items, document


def _active_identity(row: dict[str, Any], *, parse_run_id: str | None, document_ir_hash: str | None) -> str:
    return ":".join(
        [
            str(row.get("file_id") or ""),
            str(row.get("doc_id") or ""),
            str(parse_run_id or ""),
            str(document_ir_hash or ""),
        ]
    )


def _apply_cursor(
    items: list[dict[str, Any]],
    *,
    cursor: str | None,
    identity: str,
    kind: str,
    page_no: int | None,
) -> int:
    if not cursor:
        return 0
    payload = _decode_cursor(cursor)
    if (
        str(payload.get("identity") or "") != identity
        or str(payload.get("kind") or "") != kind
        or payload.get("page_no") != page_no
    ):
        raise ParsedContentError("parsed_content_version_changed", status=409)
    return max(0, min(len(items), int(payload.get("offset") or 0)))


def list_parsed_content(
    conn: Any,
    row: dict[str, Any],
    *,
    cursor: str | None = None,
    limit: int = 50,
    kind: str = "all",
    page_no: int | None = None,
) -> dict[str, Any]:
    normalized_kind = str(kind or "all").strip().lower()
    if normalized_kind not in CONTENT_KINDS:
        raise ParsedContentError("parsed_content_kind_invalid", status=422)
    if limit < 1 or limit > (MAX_PAGE_CONTENT_LIMIT if page_no is not None else MAX_CONTENT_LIMIT):
        raise ParsedContentError("parsed_content_limit_invalid", status=422)

    parse_run_id = str(row.get("active_parse_run_id") or "").strip() or None
    source_kind = "canonical_ir" if parse_run_id else "generic_kb"
    document_ir: dict[str, Any] = {}
    if parse_run_id:
        try:
            loaded = load_document_ir(conn, parse_run_id)
            document_ir = loaded.get("document_ir") or {}
        except DocumentIrRepositoryError as exc:
            raise ParsedContentError("parsed_content_unavailable", status=409) from exc
        all_items = _canonical_items(
            document_ir,
            conn,
            raw_ocr_payload=loaded.get("raw_ocr_payload"),
            raw_artifact_hash=str(loaded.get("raw_artifact_hash") or ""),
            visual_structure_shadow=loaded.get("visual_structure_shadow"),
        )
        document_ir_hash = str(document_ir.get("ir_hash") or "")
        document_id = str(row.get("doc_id") or loaded.get("source_document_id") or "")
        document_state = "ready"
    elif row.get("doc_id"):
        all_items, document = _generic_items(conn, str(row["doc_id"]))
        document_ir_hash = None
        document_id = str(document.get("doc_id") or "")
        document_state = "ready" if document.get("parse_status") == "success" else str(document.get("parse_status") or "unavailable")
    else:
        all_items = []
        document_ir_hash = None
        document_id = ""
        document_state = "unavailable"

    filtered = [
        item for item in all_items
        if (normalized_kind == "all" or item.get("kind") == normalized_kind)
        and (page_no is None or item.get("page_no") == page_no)
    ]
    identity = _active_identity(row, parse_run_id=parse_run_id, document_ir_hash=document_ir_hash)
    if page_no is not None and len(filtered) > MAX_PAGE_CONTENT_LIMIT:
        raise ParsedContentError("page_too_large", status=422)
    offset = 0 if page_no is not None else _apply_cursor(
        filtered, cursor=cursor, identity=identity, kind=normalized_kind, page_no=page_no
    )
    page_items = filtered if page_no is not None else filtered[offset : offset + limit]
    next_cursor = None
    if page_no is None and offset + len(page_items) < len(filtered):
        next_cursor = _encode_cursor(
            {
                "identity": identity,
                "kind": normalized_kind,
                "page_no": page_no,
                "offset": offset + len(page_items),
            }
        )
    for item in page_items:
        if item.get("hydrate_url"):
            item["hydrate_url"] = str(item["hydrate_url"]).replace("{file_id}", str(row.get("file_id") or ""))
        if item.get("asset_url"):
            item["asset_url"] = str(item["asset_url"]).replace("{file_id}", str(row.get("file_id") or ""))
        if item.get("candidate_asset_url"):
            item["candidate_asset_url"] = str(item["candidate_asset_url"]).replace(
                "{file_id}", str(row.get("file_id") or "")
            )
    metrics = document_ir.get("metrics") if isinstance(document_ir.get("metrics"), dict) else {}
    limitations: list[str] = []
    if source_kind == "canonical_ir":
        if int(metrics.get("untrusted_table_count") or 0) or int(metrics.get("limited_table_count") or 0):
            limitations.append("table_structure_untrusted")
        if int(metrics.get("figure_count") or 0) and not int(metrics.get("structured_figure_count") or 0):
            limitations.append("figure_structure_unavailable")
        if any(item.get("structure_candidate") for item in all_items):
            limitations.append("suspected_missing_table")
    document_pages = sorted(
        {
            int(item["page_no"])
            for item in all_items
            if isinstance(item.get("page_no"), int) and not isinstance(item.get("page_no"), bool)
        }
    )
    previous_page_no = None
    next_page_no = None
    if page_no is not None and page_no in document_pages:
        page_index = document_pages.index(page_no)
        previous_page_no = document_pages[page_index - 1] if page_index > 0 else None
        next_page_no = document_pages[page_index + 1] if page_index + 1 < len(document_pages) else None
    return {
        "source_kind": source_kind,
        "source_document_id": document_id,
        "document_id": document_id,
        "parse_run_id": parse_run_id,
        "document_ir_hash": document_ir_hash,
        "state": document_state,
        "capabilities": {
            "text": "available" if any(item.get("kind") == "text" for item in all_items) else "none",
            "tables": (
                "matrix_safe" if any(item.get("matrix_status") == "matrix_safe" for item in all_items)
                else "available_with_limits" if any(item.get("kind") == "table" for item in all_items)
                else "none"
            ),
            "figures": (
                "qa_eligible" if any(item.get("qa_eligible") for item in all_items)
                else "available_with_limits" if any(item.get("kind") == "figure" for item in all_items)
                else "none"
            ),
        },
        "limitations": limitations,
        "suspected_table_candidate_count": sum(
            1 for item in all_items if item.get("structure_candidate")
        ),
        "total": len(filtered),
        "page_item_total": len(filtered) if page_no is not None else None,
        "document_item_total": len(all_items),
        "previous_page_no": previous_page_no,
        "next_page_no": next_page_no,
        "items": page_items,
        "next_cursor": next_cursor,
        "generated_at": utc_now_iso(),
    }


def get_document_workspace_summary(
    conn: Any,
    row: dict[str, Any],
    *,
    user_id: str,
    is_admin: bool,
) -> dict[str, Any]:
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    projection_id = str(row.get("active_retrieval_projection_id") or "").strip()
    if not parse_run_id or not row.get("doc_id"):
        raise ParsedContentError("document_workspace_unavailable", status=409)
    try:
        loaded = load_document_ir(conn, parse_run_id)
    except DocumentIrRepositoryError as exc:
        raise ParsedContentError("document_workspace_unavailable", status=409) from exc
    document_ir = loaded.get("document_ir") or {}
    items = _canonical_items(
        document_ir,
        conn,
        raw_ocr_payload=loaded.get("raw_ocr_payload"),
        raw_artifact_hash=str(loaded.get("raw_artifact_hash") or ""),
        visual_structure_shadow=loaded.get("visual_structure_shadow"),
    )
    pages = sorted(
        {
            int(item["page_no"])
            for item in items
            if isinstance(item.get("page_no"), int) and not isinstance(item.get("page_no"), bool)
        }
    )
    outline: list[dict[str, Any]] = []
    try:
        snapshot = load_active_structural_snapshot(conn, str(row["doc_id"]), verify_index=False)
        annotation = snapshot.get("annotation") or {}
        for node in sorted(
            annotation.get("structure_nodes") or [],
            key=lambda item: (int(item.get("start_unit_order") or 0), str(item.get("structure_node_id") or "")),
        ):
            # The reader outline is navigation, not a structural debugger.
            # List/semantic grouping nodes are useful internally but labels
            # such as ``list_group`` have no user-facing meaning.
            if str(node.get("node_kind") or "") not in {"document", "section"}:
                continue
            label = str(node.get("label") or node.get("numbering") or "").strip()
            if label:
                outline.append(
                    {
                        "id": node.get("structure_node_id"),
                        "label": label,
                        "level": node.get("level"),
                        "page_start": node.get("start_page_number"),
                        "page_end": node.get("end_page_number"),
                        "eligibility": node.get("eligibility"),
                    }
                )
    except DocumentRetrievalDiagnosticsError:
        outline = []
    review_count = sum(
        1
        for item in items
        if (
            item.get("structure_candidate")
            or (item.get("kind") == "table" and item.get("matrix_status") != "matrix_safe")
            or (
                item.get("kind") == "figure"
                and (
                    item.get("graph_review_status") != "accepted"
                    or item.get("graph_extraction_status") in {"unsupported", "parse_failed", "needs_human_review"}
                )
            )
        )
    )
    owner = str(row.get("owner_user_id") or "") == str(user_id or "")
    modify_structure_block_reason = (
        None
        if is_admin and owner
        else "owner_required"
        if is_admin
        else "admin_required"
    )
    return {
        "file_id": row.get("file_id"),
        "document_id": row.get("doc_id"),
        "title": row.get("original_name") or document_ir.get("source_title") or "未命名文档",
        "page_count": max(pages) if pages else 0,
        "pages": pages,
        "state": row.get("availability_state") or ("ready" if row.get("is_searchable") else "partial_ready"),
        "capabilities": {
            "can_read": True,
            "can_review": bool(is_admin),
            "can_modify_structure": bool(is_admin and owner),
            "modify_structure_block_reason": modify_structure_block_reason,
            "can_view_search_units": bool(is_admin),
            "can_view_diagnostics": bool(is_admin),
        },
        "review_count": review_count if is_admin else None,
        "outline": outline,
        "object_counts": {
            "text": sum(1 for item in items if item.get("kind") == "text"),
            "table": sum(1 for item in items if item.get("kind") == "table"),
            "figure": sum(1 for item in items if item.get("kind") == "figure"),
        },
        "active_identity": (
            {
                "parse_run_id": parse_run_id,
                "projection_id": projection_id,
                "document_ir_hash": document_ir.get("ir_hash"),
            }
            if is_admin
            else None
        ),
    }


def get_document_workspace_review_queue(
    conn: Any,
    row: dict[str, Any],
) -> dict[str, Any]:
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    if not parse_run_id:
        raise ParsedContentError("document_workspace_unavailable", status=409)
    loaded = load_document_ir(conn, parse_run_id)
    document_ir = loaded.get("document_ir") or {}
    items = _canonical_items(
        document_ir,
        conn,
        raw_ocr_payload=loaded.get("raw_ocr_payload"),
        raw_artifact_hash=str(loaded.get("raw_artifact_hash") or ""),
        visual_structure_shadow=loaded.get("visual_structure_shadow"),
    )
    queue: list[dict[str, Any]] = []
    for item in items:
        reason = None
        if item.get("structure_candidate"):
            reason = "疑似表格未恢复"
        elif item.get("kind") == "table" and item.get("matrix_status") != "matrix_safe":
            reason = "表格结构需要核对"
        elif item.get("kind") == "figure" and item.get("graph_extraction_status") in {"unsupported", "parse_failed"}:
            reason = "当前仅保留原图，暂不支持结构化"
        elif item.get("kind") == "figure" and item.get("graph_review_status") != "accepted":
            reason = "流程结构需要核对"
        if reason:
            queue.append(
                {
                    "object_id": item.get("id"),
                    "kind": item.get("kind"),
                    "figure_kind": item.get("figure_kind"),
                    "page_no": item.get("page_no"),
                    "caption": list(item.get("caption") or []),
                    "reason": reason,
                    "asset_url": item.get("asset_url") or item.get("candidate_asset_url"),
                    "graph_hash": item.get("graph_hash"),
                    "structure_html_hash": item.get("structure_html_hash"),
                    "editable": item.get("kind") == "table" or (
                        item.get("kind") == "figure" and item.get("figure_kind") == "flowchart"
                    ),
                }
            )
    return {"items": queue, "total": len(queue), "parse_run_id": parse_run_id}


def get_document_workspace_search_units(
    conn: Any,
    row: dict[str, Any],
    *,
    include_diagnostics: bool = False,
) -> dict[str, Any]:
    from app.retrieval.pg_fts import (
        get_retrieval_chunks_table,
        get_semantic_search_unit_members_table,
    )

    doc_id = str(row.get("doc_id") or "").strip()
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    projection_id = str(row.get("active_retrieval_projection_id") or "").strip()
    if not doc_id or not parse_run_id or not projection_id:
        raise ParsedContentError("document_workspace_unavailable", status=409)
    chunks_table = get_retrieval_chunks_table()
    members_table = get_semantic_search_unit_members_table()
    units = fetch_all(
        conn,
        f"""SELECT chunk_id,semantic_unit_kind,search_text,page_start,page_end,
                  member_count,short_unit_reason,search_text_hash,
                  semantic_builder_version,projection_write_token
             FROM {chunks_table}
            WHERE doc_id=%s AND run_id=%s AND projection_id=%s
              AND retrieval_tier='semantic_search_unit'
              AND lifecycle_status='active' AND is_searchable=TRUE
            ORDER BY page_start,chunk_id""",
        (doc_id, parse_run_id, projection_id),
    )
    unit_ids = [str(item.get("chunk_id") or "") for item in units]
    member_rows = fetch_all(
        conn,
        f"""SELECT m.search_unit_id,m.member_order,m.membership_role,m.member_chunk_id,
                  c.page_no,c.evidence_text,c.source_ref_json
             FROM {members_table} m
             JOIN {chunks_table} c ON c.chunk_id=m.member_chunk_id
            WHERE m.projection_id=%s AND m.search_unit_id=ANY(%s)
            ORDER BY m.search_unit_id,m.member_order""",
        (projection_id, unit_ids or [""]),
    )
    by_unit: dict[str, list[dict[str, Any]]] = {}
    for member in member_rows:
        source_ref = member.get("source_ref_json")
        if isinstance(source_ref, str):
            try:
                source_ref = json.loads(source_ref)
            except json.JSONDecodeError:
                source_ref = {}
        source_ref = source_ref if isinstance(source_ref, dict) else {}
        object_id = str(source_ref.get("table_id") or source_ref.get("figure_id") or "") or None
        by_unit.setdefault(str(member.get("search_unit_id") or ""), []).append(
            {
                "chunk_id": member.get("member_chunk_id"),
                "order": member.get("member_order"),
                "role": member.get("membership_role"),
                "page_no": member.get("page_no"),
                "object_id": object_id,
                "evidence_preview": str(member.get("evidence_text") or "")[:240],
            }
        )
    items = []
    for unit in units:
        unit_id = str(unit.get("chunk_id") or "")
        item = {
            "search_unit_id": unit_id,
            "unit_kind": unit.get("semantic_unit_kind"),
            "search_text": unit.get("search_text"),
            "page_start": unit.get("page_start"),
            "page_end": unit.get("page_end"),
            "member_count": unit.get("member_count"),
            "short_unit_reason": unit.get("short_unit_reason"),
            "members": by_unit.get(unit_id, []),
            "object_ids": list(dict.fromkeys(
                str(member.get("object_id") or "")
                for member in by_unit.get(unit_id, [])
                if str(member.get("object_id") or "")
            )),
        }
        if include_diagnostics:
            item["diagnostics"] = {
                "search_text_hash": unit.get("search_text_hash"),
                "builder_version": unit.get("semantic_builder_version"),
                "projection_write_token": unit.get("projection_write_token"),
            }
        items.append(item)
    return {"items": items, "total": len(items), "projection_id": projection_id}


def get_document_structure(
    conn: Any,
    row: dict[str, Any],
    *,
    cursor: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Return a safe, paginated view of the verified active structure tuple."""
    if limit < 1 or limit > MAX_CONTENT_LIMIT:
        raise ParsedContentError("parsed_content_limit_invalid", status=422)
    doc_id = str(row.get("doc_id") or "").strip()
    if not doc_id:
        raise ParsedContentError("document_structure_unavailable", status=409)
    try:
        snapshot = load_active_structural_snapshot(conn, doc_id, verify_index=False)
    except DocumentRetrievalDiagnosticsError as exc:
        raise ParsedContentError(exc.code, status=exc.status) from exc
    active = snapshot["row"]
    document_ir = snapshot["document_ir"]
    suspected_table_candidate_count = len(
        detect_suspected_table_candidates(
            document_ir=document_ir,
            structured_content=snapshot.get("raw_ocr_payload"),
            raw_artifact_hash=str(snapshot.get("raw_artifact_hash") or ""),
        )
    )
    annotation = snapshot["annotation"]
    projection = snapshot["projection"]
    projection_coverage = {
        (str(item.get("unit_kind") or ""), str(item.get("unit_id") or "")): item
        for item in projection.get("unit_coverage") or []
        if isinstance(item, dict)
    }
    identity = ":".join(
        str(active.get(field) or "")
        for field in (
            "source_document_id",
            "parse_run_id",
            "annotation_id",
            "annotation_hash",
            "projection_id",
            "projection_hash",
        )
    )
    if cursor:
        payload = _decode_cursor(cursor)
        if str(payload.get("identity") or "") != identity or payload.get("kind") != "structure":
            raise ParsedContentError("parsed_content_version_changed", status=409)
        offset = max(0, int(payload.get("offset") or 0))
    else:
        offset = 0

    child_counts: dict[str, int] = {}
    for node in annotation.get("structure_nodes") or []:
        parent_id = str(node.get("parent_node_id") or "")
        if parent_id:
            child_counts[parent_id] = child_counts.get(parent_id, 0) + 1
    nodes = [
        {
            "display_type": "node",
            "structure_node_id": node.get("structure_node_id"),
            "node_kind": node.get("node_kind"),
            "parent_node_id": node.get("parent_node_id"),
            "label": node.get("label"),
            "numbering": node.get("numbering"),
            "level": node.get("level"),
            "path": list(node.get("path_json") or []),
            "eligibility": node.get("eligibility"),
            "source_kind": node.get("source_kind"),
            "start_page_no": node.get("start_page_number"),
            "end_page_no": node.get("end_page_number"),
            "start_page_order": node.get("start_page_order"),
            "end_page_order": node.get("end_page_order"),
            "start_unit_order": node.get("start_unit_order"),
            "child_count": child_counts.get(str(node.get("structure_node_id") or ""), 0),
            "span_conflicts": list(node.get("span_conflict_reasons") or []),
        }
        for node in sorted(
            annotation.get("structure_nodes") or [],
            key=lambda item: (
                int(item.get("start_unit_order") or 0),
                str(item.get("structure_node_id") or ""),
            ),
        )
    ]
    blocks = {
        str(item.get("block_id") or ""): item
        for item in document_ir.get("blocks") or []
    }
    tables = {
        str(item.get("table_id") or ""): item
        for item in document_ir.get("tables") or []
    }
    units: list[dict[str, Any]] = []
    for item in sorted(
        annotation.get("unit_annotations") or [],
        key=lambda value: (
            int(value.get("unit_order") or 0),
            str(value.get("source_unit_id") or ""),
        ),
    ):
        unit_kind = str(item.get("unit_kind") or "")
        unit_id = str(item.get("unit_id") or "")
        source = blocks.get(unit_id) if unit_kind == "block" else tables.get(unit_id)
        source = source or {}
        text = str(source.get("text") or "")
        coverage = projection_coverage.get((unit_kind, unit_id), {})
        units.append(
            {
                "display_type": "unit",
                "source_unit_id": item.get("source_unit_id"),
                "unit_kind": unit_kind,
                "unit_id": unit_id,
                "unit_order": item.get("unit_order"),
                "section_node_id": item.get("section_node_id"),
                "list_group_node_id": item.get("list_group_node_id"),
                "semantic_group_node_id": item.get("semantic_group_node_id"),
                "path": list(item.get("section_path_json") or []),
                "resolution_status": item.get("resolution_status"),
                "unresolved_reason": item.get("unresolved_reason"),
                "structure_source_kind": item.get("structure_source_kind"),
                "reference_owner_section_id": item.get("reference_owner_section_id"),
                "page_no": source.get("page_no"),
                "page_order_index": source.get("page_order_index"),
                "locator": source.get("locator"),
                "bbox": source.get("bbox"),
                "role_hint": source.get("role_hint"),
                "source_boundary_status": source.get("source_boundary_status"),
                "source_boundary_reason": source.get("source_boundary_reason"),
                "source_fragment_coverage_status": source.get(
                    "source_fragment_coverage_status"
                )
                or item.get("source_fragment_coverage_status"),
                "retrieval_status": coverage.get("status"),
                "retrieval_reason": coverage.get("reason"),
                "retrieval_chunk_count": len(coverage.get("chunk_ids") or []),
                "text_preview": text[:500] if text else None,
                "caption": list(source.get("caption") or []),
                "matrix_status": source.get("matrix_status"),
                "structure_status": source.get("structure_status"),
            }
        )
    combined = [*nodes, *units]
    page_entries = combined[offset : offset + limit]
    next_cursor = None
    if offset + len(page_entries) < len(combined):
        next_cursor = _encode_cursor(
            {
                "identity": identity,
                "kind": "structure",
                "offset": offset + len(page_entries),
            }
        )
    page_nodes = [item for item in page_entries if item["display_type"] == "node"]
    page_units = [item for item in page_entries if item["display_type"] == "unit"]
    partial_source_unit_count = sum(
        1
        for item in units
        if item.get("source_fragment_coverage_status") == "partial"
    )
    unresolved_unit_count = sum(
        1 for item in units if item.get("resolution_status") == "unresolved"
    )
    return {
        "source_document_id": doc_id,
        "parse_run_id": active.get("parse_run_id"),
        "annotation_id": active.get("annotation_id"),
        "projection_id": active.get("projection_id"),
        "schema_versions": {
            "document_ir": document_ir.get("schema_version"),
            "annotation": annotation.get("schema_version"),
            "ruleset": annotation.get("ruleset_version"),
            "projection": projection.get("schema_version"),
        },
        "document_ir_hash": document_ir.get("ir_hash"),
        "annotation_hash": annotation.get("annotation_hash"),
        "projection_hash": projection.get("projection_hash"),
        "metrics": {
            **dict(annotation.get("metrics") or {}),
            "suspected_table_candidate_count": suspected_table_candidate_count,
        },
        "evidence_state": (
            "partial_with_limits"
            if partial_source_unit_count or unresolved_unit_count or suspected_table_candidate_count
            else "ready"
        ),
        "projection_summary": {
            "child_chunk_count": len(projection.get("chunks") or []),
            "semantic_parent_count": len(projection.get("semantic_parents") or []),
            "returned_unit_count": sum(
                1
                for item in projection_coverage.values()
                if item.get("status") == "returned"
            ),
            "excluded_unit_count": len(projection.get("excluded_units") or []),
            "partial_source_unit_count": partial_source_unit_count,
            "chunk_policy": dict(projection.get("chunk_policy") or {}),
            "lexical_analyzer_version": projection.get("lexical_analyzer_version"),
        },
        "total_nodes": len(nodes),
        "total_units": len(units),
        "nodes": page_nodes,
        "units": page_units,
        "unresolved": [
            item for item in page_units if item.get("resolution_status") == "unresolved"
        ],
        "next_cursor": next_cursor,
        "generated_at": utc_now_iso(),
    }


def get_structure_candidate(
    conn: Any,
    row: dict[str, Any],
    *,
    source_item_id: str,
) -> dict[str, Any]:
    """Resolve one candidate only from the current active hash-verified pair."""
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    if not parse_run_id:
        raise ParsedContentError("structure_candidate_unavailable", status=422)
    try:
        loaded = load_document_ir(conn, parse_run_id)
    except DocumentIrRepositoryError as exc:
        raise ParsedContentError("parsed_content_unavailable", status=409) from exc
    document_ir = loaded.get("document_ir") or {}
    candidate = next(
        (
            item
            for item in detect_suspected_table_candidates(
                document_ir=document_ir,
                structured_content=loaded.get("raw_ocr_payload"),
                raw_artifact_hash=str(loaded.get("raw_artifact_hash") or ""),
            )
            if str(item.get("source_item_id") or "") == str(source_item_id or "")
        ),
        None,
    )
    if not candidate:
        raise ParsedContentError("structure_candidate_not_found", status=404)
    visual_shadow = loaded.get("visual_structure_shadow") or {}
    visual_suggestion = next(
        (
            item
            for item in (
                visual_shadow.get("table_candidates") or []
                if not bool(visual_shadow.get("serving_disabled"))
                else []
            )
            if isinstance(item, dict)
            and str(item.get("source_item_id") or "") == str(candidate.get("source_item_id") or "")
            and str(item.get("candidate_hash") or "") == str(candidate.get("candidate_hash") or "")
        ),
        None,
    )
    return {
        **candidate,
        "source_document_id": row.get("doc_id") or loaded.get("source_document_id"),
        "parse_run_id": parse_run_id,
        "document_ir_hash": document_ir.get("ir_hash"),
        "source_file_sha256": document_ir.get("source_file_sha256"),
        "visual_crop_bbox": (visual_suggestion or {}).get("visual_crop_bbox"),
        "visual_suggestion": visual_suggestion,
    }


def get_table_content(conn: Any, row: dict[str, Any], table_id: str) -> dict[str, Any]:
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    if not parse_run_id:
        raise ParsedContentError("table_matrix_unavailable", status=422)
    try:
        loaded = load_document_ir(conn, parse_run_id)
    except DocumentIrRepositoryError as exc:
        raise ParsedContentError("parsed_content_unavailable", status=409) from exc
    document_ir = loaded.get("document_ir") or {}
    if not any(str(table.get("table_id") or "") == str(table_id) for table in document_ir.get("tables") or []):
        raise ParsedContentError("table_not_found", status=404)
    preview = load_document_table_preview(
        conn,
        parse_run_id=parse_run_id,
        table_id=table_id,
        document_ir=document_ir,
    )
    preview.update(
        {
            "source_document_id": row.get("doc_id") or loaded.get("source_document_id"),
            "parse_run_id": parse_run_id,
            "document_ir_hash": document_ir.get("ir_hash"),
            "table_source_identity_hash": table_source_identity_hash(document_ir, table_id),
        }
    )
    return preview


def get_figure_content(conn: Any, row: dict[str, Any], figure_id: str) -> dict[str, Any]:
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    if not parse_run_id:
        raise ParsedContentError("figure_structure_unavailable", status=422)
    try:
        loaded = load_document_ir(conn, parse_run_id)
        document_ir = loaded.get("document_ir") or {}
    except DocumentIrRepositoryError as exc:
        raise ParsedContentError("parsed_content_unavailable", status=409) from exc
    figure = next(
        (item for item in document_ir.get("figures") or [] if str(item.get("figure_id") or "") == str(figure_id)),
        None,
    )
    if not figure:
        raise ParsedContentError("figure_not_found", status=404)
    reviews = _figure_reviews(conn, parse_run_id, [str(figure_id)])
    figure = _effective_figure(figure, reviews.get(str(figure_id)))
    nodes = [node for node in document_ir.get("figure_nodes") or [] if str(node.get("figure_id") or "") == str(figure_id)]
    edges = [edge for edge in document_ir.get("figure_edges") or [] if str(edge.get("figure_id") or "") == str(figure_id)]
    return {
        **figure,
        "source_document_id": row.get("doc_id") or loaded.get("source_document_id"),
        "parse_run_id": parse_run_id,
        "document_ir_hash": document_ir.get("ir_hash"),
        "nodes": nodes,
        "edges": edges,
        "qa_eligible": graph_qa_eligible(figure),
    }


def review_figure_structure(
    conn: Any,
    row: dict[str, Any],
    *,
    figure_id: str,
    expected_parse_run_id: str,
    expected_graph_hash: str,
    decision: str,
    reason: str | None,
    reviewer_user_id: str,
) -> dict[str, Any]:
    """Append an exact-identity admin decision and return the effective figure."""
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    if not parse_run_id or parse_run_id != str(expected_parse_run_id or "").strip():
        raise ParsedContentError("parsed_content_version_changed", status=409)
    normalized_decision = str(decision or "").strip().lower()
    if normalized_decision not in {"accepted", "rejected"}:
        raise ParsedContentError("figure_review_decision_invalid", status=422)
    try:
        document_ir = load_document_ir(conn, parse_run_id).get("document_ir") or {}
    except DocumentIrRepositoryError as exc:
        raise ParsedContentError("parsed_content_unavailable", status=409) from exc
    figure = next(
        (item for item in document_ir.get("figures") or [] if str(item.get("figure_id") or "") == str(figure_id)),
        None,
    )
    if not figure:
        raise ParsedContentError("figure_not_found", status=404)
    graph_hash = str(figure.get("graph_hash") or "")
    if str(expected_graph_hash or "").strip() != graph_hash:
        raise ParsedContentError("figure_graph_version_changed", status=409)
    if str(figure.get("graph_extraction_status") or "") not in GRAPH_REVIEWABLE_STATUSES or not graph_hash:
        raise ParsedContentError("figure_structure_not_reviewable", status=422)
    review_reason = str(reason or "").strip() or None
    existing = _figure_reviews(conn, parse_run_id, [str(figure_id)]).get(str(figure_id))
    if existing and str(existing.get("graph_hash") or "") == graph_hash and str(existing.get("decision") or "") == normalized_decision and str(existing.get("reason") or "") == str(review_reason or ""):
        return get_figure_content(conn, row, figure_id)
    review_id = "figreview_" + uuid.uuid4().hex
    reviewed_at = utc_now_iso()
    execute(
        conn,
        """INSERT INTO document_figure_structure_reviews(
             review_id,parse_run_id,figure_id,graph_hash,decision,reason,reviewer_user_id,reviewed_at)
             VALUES(%s,%s,%s,%s,%s,%s,%s,%s)""",
        (review_id, parse_run_id, str(figure_id), graph_hash, normalized_decision, review_reason, reviewer_user_id, reviewed_at),
    )
    return get_figure_content(conn, row, figure_id)


def render_pdf_bbox_crop(
    source_path: Path,
    *,
    page_no: int | None,
    bbox: Any,
    bbox_space: str,
) -> tuple[bytes, str]:
    """Render one server-resolved PDF bbox; callers may not supply paths/bboxes."""
    safe_page_no = _page(page_no)
    if (
        safe_page_no is None
        or not isinstance(bbox, (list, tuple))
        or len(bbox) != 4
        or str(bbox_space or "") != "mineru_normalized_1000"
    ):
        raise ParsedContentError("candidate_asset_unavailable", status=422)
    try:
        coordinates = [float(value) for value in bbox]
        if not all(math.isfinite(value) and 0 <= value <= 1000 for value in coordinates):
            raise ValueError
        import fitz  # type: ignore

        with fitz.open(str(source_path)) as document:
            if safe_page_no < 1 or safe_page_no > len(document):
                raise ValueError
            page = document[safe_page_no - 1]
            page_rect = page.rect
            rect = fitz.Rect(
                page_rect.x0 + coordinates[0] / 1000 * page_rect.width,
                page_rect.y0 + coordinates[1] / 1000 * page_rect.height,
                page_rect.x0 + coordinates[2] / 1000 * page_rect.width,
                page_rect.y0 + coordinates[3] / 1000 * page_rect.height,
            )
            if (
                rect.is_empty
                or rect.x0 < page_rect.x0
                or rect.y0 < page_rect.y0
                or rect.x1 > page_rect.x1
                or rect.y1 > page_rect.y1
            ):
                raise ValueError
            pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), clip=rect, alpha=False)
            payload = pixmap.tobytes("png")
    except (OSError, RuntimeError, ValueError, TypeError) as exc:
        raise ParsedContentError("candidate_asset_unavailable", status=422) from exc
    return payload, "sha256:" + hashlib.sha256(payload).hexdigest()


def render_pdf_figure_crop(source_path: Path, figure: dict[str, Any]) -> tuple[bytes, str]:
    """Render one exact PDF bbox from an already-authorized local source path."""
    page_no = _page(figure.get("page_no"))
    source_bbox = figure.get("bbox")
    transform = figure.get("crop_transform") if isinstance(figure.get("crop_transform"), dict) else {}
    transform_kind = str(transform.get("kind") or "")
    if transform_kind == "normalized_1000_to_pdf_page_rect":
        bbox = source_bbox
        transform_valid = transform.get("source_extent") == [1000, 1000]
    elif transform_kind == "normalized_1000_to_pdf_page_rect_padded_v1":
        bbox = transform.get("effective_bbox")
        transform_valid = (
            transform.get("source_extent") == [1000, 1000]
            and transform.get("source_bbox") == source_bbox
            and transform.get("node_bbox_space") == "crop_normalized_1000"
            and transform.get("padding_normalized")
            == {"left": 16, "top": 0, "right": 16, "bottom": 32}
        )
    else:
        bbox = None
        transform_valid = False
    if not transform_valid:
        raise ParsedContentError("figure_asset_unavailable", status=422)
    try:
        return render_pdf_bbox_crop(
            source_path,
            page_no=page_no,
            bbox=bbox,
            bbox_space=str(figure.get("bbox_space") or ""),
        )
    except ParsedContentError as exc:
        raise ParsedContentError("figure_asset_unavailable", status=422) from exc


def render_figure_asset(file_row: dict[str, Any], figure: dict[str, Any]) -> tuple[bytes, str]:
    """Resolve an authorized source file, then render only the exact figure bbox."""
    try:
        source_path = require_local_path(file_row)
    except FileResolverError as exc:
        raise ParsedContentError("figure_asset_unavailable", status=422) from exc
    return render_pdf_figure_crop(source_path, figure)


def render_structure_candidate_asset(
    file_row: dict[str, Any], candidate: dict[str, Any]
) -> tuple[bytes, str]:
    """Render one server-resolved candidate bbox from its authorized source."""
    try:
        source_path = require_local_path(file_row)
    except FileResolverError as exc:
        raise ParsedContentError("candidate_asset_unavailable", status=422) from exc
    try:
        return render_pdf_bbox_crop(
            source_path,
            page_no=candidate.get("page_no"),
            bbox=candidate.get("visual_crop_bbox") or candidate.get("bbox"),
            bbox_space=str(candidate.get("bbox_space") or ""),
        )
    except ParsedContentError as exc:
        raise ParsedContentError("candidate_asset_unavailable", status=422) from exc
