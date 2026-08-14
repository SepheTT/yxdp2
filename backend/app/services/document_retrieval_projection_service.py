"""The one canonical Document IR → retrieval chunk projection (D5/D6).

Every canonical source chunk in `kb_chunks`, `retrieval_chunks(source_scope='kb')`
and Qdrant comes from this module, with the same IDs and the same full text hash.
Nothing downstream may renumber, re-filter or re-hash what this returns.

Ordering contract (§1.2 item 7): page_no → page_order_index → unit_index. Body
text and table rows are one interleaved sequence, so a table can no longer be
pushed behind every body chunk of its page.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri
from app.services.document_ingest_contract import RETRIEVAL_PROJECTION_SCHEMA_VERSION

MAX_CHUNK_CHARS = 1100

CHUNK_KIND_BODY = "body"
CHUNK_KIND_HEADING = "heading"
CHUNK_KIND_LIST = "list"
CHUNK_KIND_TABLE_CAPTION = "table_caption"
CHUNK_KIND_TABLE_ROW = "table_row"
CHUNK_KIND_TABLE_FOOTNOTE = "table_footnote"
CHUNK_KINDS = frozenset(
    {
        CHUNK_KIND_BODY,
        CHUNK_KIND_HEADING,
        CHUNK_KIND_LIST,
        CHUNK_KIND_TABLE_CAPTION,
        CHUNK_KIND_TABLE_ROW,
        CHUNK_KIND_TABLE_FOOTNOTE,
    }
)

# Projection policy: these roles stay in the IR (D4 rule 6) but are not indexed.
EXCLUDED_BLOCK_ROLES = frozenset(
    {"header", "footer", "bibliography", "reference", "metadata", "publication_metadata"}
)
VISUAL_BLOCK_KINDS = frozenset({"figure", "image", "chart", "flowchart", "diagram"})
_BLOCK_KIND_TO_CHUNK_KIND = {
    "section_heading": CHUNK_KIND_HEADING,
    "list_item": CHUNK_KIND_LIST,
}


class EmptyProjectionError(ValueError):
    """The IR yielded no non-empty retrievable unit (D6)."""


def _compact(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def chunk_text_hash(text: str) -> str:
    """Hash of the *builder* text, never of a truncated display copy (D10)."""
    return sha256_uri(str(text or ""))


def canonical_chunk_id(
    *,
    source_document_id: str,
    parse_run_id: str,
    source_identity: dict[str, Any],
    unit_index: int,
    text_hash: str,
) -> str:
    """D6 chunk identity. Same parse run → same ID; new parse run → new ID."""
    if not str(source_document_id or "").strip():
        raise ValueError("canonical_chunk_source_document_required")
    if not str(parse_run_id or "").strip():
        raise ValueError("canonical_chunk_parse_run_required")
    digest = hashlib.sha256(
        canonical_json(
            [
                str(source_document_id),
                str(parse_run_id),
                source_identity,
                int(unit_index),
                str(text_hash),
            ]
        ).encode("utf-8")
    ).hexdigest()[:40]
    return f"kbc_{digest}"


def sentence_windows(text: str, *, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
    normalized = _compact(text)
    if not normalized:
        return []
    if len(normalized) <= max_chars:
        return [normalized]
    fragments = [
        part.strip()
        for part in re.split(r"(?<=[。！？；!?;])\s*|(?<=\.)\s+", normalized)
        if part.strip()
    ]
    windows: list[str] = []
    current = ""
    for fragment in fragments:
        if len(fragment) > max_chars:
            if current:
                windows.append(current)
                current = ""
            windows.extend(
                fragment[offset : offset + max_chars]
                for offset in range(0, len(fragment), max_chars)
            )
            continue
        candidate = f"{current} {fragment}".strip() if current else fragment
        if len(candidate) <= max_chars:
            current = candidate
        else:
            windows.append(current)
            current = fragment
    if current:
        windows.append(current)
    return windows


def _header_label(header: Any) -> str:
    """Read one header-path entry as text.

    `assign_table_header_paths` stores each entry as an object carrying the
    header's own identity next to its `text`; only the text belongs in retrieval
    content. Plain strings stay accepted so historical rows keep rendering.
    """
    if isinstance(header, dict):
        return _compact(header.get("text"))
    return _compact(header)


def render_table_row(
    table: dict[str, Any],
    row: dict[str, Any],
    cells_by_id: dict[str, dict[str, Any]],
) -> str:
    captions = [_compact(value) for value in table.get("caption") or [] if _compact(value)]
    footnotes = [_compact(value) for value in table.get("footnote") or [] if _compact(value)]
    cells: list[str] = []
    for cell_id in row.get("cell_ids") or []:
        cell = cells_by_id.get(str(cell_id))
        if not cell:
            continue
        value = _compact(cell.get("text"))
        if not value:
            continue
        headers = [text for text in map(_header_label, cell.get("header_path_json") or []) if text]
        label = " > ".join(dict.fromkeys(headers))
        # Only a label that repeats the value verbatim is noise ("药物: 药物").
        cells.append(value if label == value else (f"{label}: {value}" if label else value))
    pieces = []
    if captions:
        pieces.append("表题：" + "；".join(captions))
    pieces.append("表格行：" + "；".join(cells or [_compact(row.get("text"))]))
    if footnotes:
        pieces.append("表注：" + "；".join(footnotes))
    return "\n".join(piece for piece in pieces if piece and not piece.endswith("："))


def _anchor_for_row(table: dict[str, Any], row: dict[str, Any]) -> int | None:
    explicit = _int_or_none(row.get("page_order_index"))
    if explicit is not None:
        return explicit
    anchors = table.get("page_order_index_by_page") or {}
    page_no = _int_or_none(row.get("page_no"))
    if page_no is not None and anchors:
        candidate = anchors.get(page_no, anchors.get(str(page_no)))
        resolved = _int_or_none(candidate)
        if resolved is not None:
            return resolved
    return _int_or_none(table.get("page_order_index"))


def build_document_retrieval_projection(
    document_ir: dict[str, Any],
    *,
    source_document_id: str,
    parse_run_id: str,
    file_id: str = "",
    visibility_scope: str = "user",
    owner_user_id: str | None = None,
    folder_id: str | None = None,
    doc_title: str = "",
    doc_version: str = "uploaded",
) -> dict[str, Any]:
    """Project one immutable parse run into its complete retrieval chunk set."""
    document_key = str(source_document_id or "").strip()
    run_key = str(parse_run_id or "").strip()
    if not document_key:
        raise ValueError("canonical_projection_document_required")
    if not run_key:
        raise ValueError("canonical_projection_parse_run_required")

    title = _compact(doc_title) or _compact(document_ir.get("source_title")) or "未命名文档"
    excluded: list[dict[str, Any]] = []
    staged: list[dict[str, Any]] = []

    def _emit(
        *,
        chunk_kind: str,
        page_no: Any,
        page_order_index: Any,
        unit_index: int,
        paragraph_id: str,
        text: str,
        source_identity: dict[str, Any],
        source_ref: dict[str, Any],
    ) -> None:
        body = str(text or "").strip()
        if not body:
            # Empty chunks are never written; PG/Qdrant must not each filter a
            # different set, so the filter happens exactly once, here.
            return
        text_hash = chunk_text_hash(body)
        staged.append(
            {
                "chunk_id": canonical_chunk_id(
                    source_document_id=document_key,
                    parse_run_id=run_key,
                    source_identity=source_identity,
                    unit_index=unit_index,
                    text_hash=text_hash,
                ),
                "chunk_kind": chunk_kind,
                "source_scope": "kb",
                "run_id": run_key,
                "parse_run_id": run_key,
                "doc_id": document_key,
                "file_id": str(file_id or "") or None,
                "doc_title": title,
                "doc_version": str(doc_version or "uploaded"),
                "page_no": _int_or_none(page_no),
                "page_order_index": _int_or_none(page_order_index),
                "unit_index": int(unit_index),
                "paragraph_id": paragraph_id,
                "text": body,
                "text_hash": text_hash,
                "source_ref": source_ref,
                "visibility_scope": str(visibility_scope or "user"),
                "owner_user_id": owner_user_id,
                "folder_id": folder_id,
                "lifecycle_status": "active",
            }
        )

    # ── Body / heading / list units ──
    for block in document_ir.get("blocks") or []:
        block_id = str(block.get("block_id") or "").strip()
        role = str(block.get("role_hint") or block.get("source_role") or "").strip().lower()
        block_kind = str(block.get("block_kind") or "").strip().lower()
        text = str(block.get("text") or "").strip()
        if not block_id or not text:
            continue
        if role in EXCLUDED_BLOCK_ROLES:
            excluded.append(
                {
                    "unit_kind": "block",
                    "unit_id": block_id,
                    "page_no": _int_or_none(block.get("page_no")),
                    "reason": f"projection_policy_role_excluded:{role}",
                }
            )
            continue
        if block_kind in VISUAL_BLOCK_KINDS:
            excluded.append(
                {
                    "unit_kind": "block",
                    "unit_id": block_id,
                    "page_no": _int_or_none(block.get("page_no")),
                    "reason": f"projection_policy_visual_structure_excluded:{block_kind}",
                }
            )
            continue
        chunk_kind = _BLOCK_KIND_TO_CHUNK_KIND.get(
            block_kind, CHUNK_KIND_BODY
        )
        windows = sentence_windows(text)
        if not windows:
            excluded.append(
                {
                    "unit_kind": "block",
                    "unit_id": block_id,
                    "page_no": _int_or_none(block.get("page_no")),
                    "reason": "empty_after_normalization",
                }
            )
            continue
        for window_index, window in enumerate(windows, start=1):
            _emit(
                chunk_kind=chunk_kind,
                page_no=block.get("page_no"),
                page_order_index=block.get("page_order_index"),
                unit_index=window_index,
                paragraph_id=f"block:{block_id}:window:{window_index}",
                text=window,
                source_identity={"kind": "block", "block_id": block_id, "window": window_index},
                source_ref={
                    "unit_kind": "block",
                    "block_id": block_id,
                    "source_item_id": block.get("source_item_id"),
                    "block_kind": block.get("block_kind"),
                    "role_hint": block.get("role_hint"),
                    "page_no": _int_or_none(block.get("page_no")),
                    "page_order_index": _int_or_none(block.get("page_order_index")),
                    "window_index": window_index,
                    "locator": block.get("locator"),
                    "bbox": block.get("bbox"),
                },
            )

    # ── Table units: caption → rows → footnotes, all on the table's anchor ──
    tables_by_id = {
        str(table.get("table_id") or ""): table
        for table in document_ir.get("tables") or []
        if str(table.get("table_id") or "")
    }
    cells_by_id = {
        str(cell.get("cell_id") or ""): cell
        for cell in document_ir.get("table_cells") or []
        if str(cell.get("cell_id") or "")
    }
    rows_by_table: dict[str, list[dict[str, Any]]] = {}
    for row in document_ir.get("table_rows") or []:
        rows_by_table.setdefault(str(row.get("table_id") or ""), []).append(row)

    for table_id, table in tables_by_id.items():
        structure_status = str(table.get("structure_status") or "unknown")
        table_anchor = _int_or_none(table.get("page_order_index"))
        unit_cursor = 0

        for caption_index, caption in enumerate(table.get("caption") or [], start=1):
            unit_cursor += 1
            _emit(
                chunk_kind=CHUNK_KIND_TABLE_CAPTION,
                page_no=table.get("page_no"),
                page_order_index=table_anchor,
                unit_index=unit_cursor,
                paragraph_id=f"table:{table_id}:caption:{caption_index}",
                text=f"表题：{_compact(caption)}",
                source_identity={
                    "kind": "table_caption",
                    "table_id": table_id,
                    "caption_index": caption_index,
                },
                source_ref={
                    "unit_kind": "table_caption",
                    "table_id": table_id,
                    "caption_index": caption_index,
                    "page_no": _int_or_none(table.get("page_no")),
                    "page_order_index": table_anchor,
                    "structure_status": structure_status,
                    "bbox": table.get("bbox"),
                },
            )

        for row in sorted(
            rows_by_table.get(table_id, []),
            key=lambda value: (
                _int_or_none(value.get("page_no")) if _int_or_none(value.get("page_no")) is not None else 1 << 30,
                _int_or_none(value.get("row_index")) or 0,
                str(value.get("row_id") or ""),
            ),
        ):
            row_id = str(row.get("row_id") or "").strip()
            if not row_id:
                continue
            rendered = render_table_row(table, row, cells_by_id)
            if not rendered:
                excluded.append(
                    {
                        "unit_kind": "table_row",
                        "unit_id": row_id,
                        "page_no": _int_or_none(row.get("page_no")),
                        "reason": "empty_row_render",
                    }
                )
                continue
            unit_cursor += 1
            _emit(
                chunk_kind=CHUNK_KIND_TABLE_ROW,
                page_no=row.get("page_no") or table.get("page_no"),
                page_order_index=_anchor_for_row(table, row),
                unit_index=unit_cursor,
                # Frozen grammar: table rescue paths and evidence anchors parse
                # `table:<table_id>:row:<row_id>`.
                paragraph_id=f"table:{table_id}:row:{row_id}",
                text=f"表格结构状态：{structure_status}\n{rendered}",
                source_identity={"kind": "table_row", "table_id": table_id, "row_id": row_id},
                source_ref={
                    "unit_kind": "table_row",
                    "table_id": table_id,
                    "row_id": row_id,
                    "row_index": _int_or_none(row.get("row_index")),
                    "cell_ids": [str(value) for value in row.get("cell_ids") or []],
                    "page_no": _int_or_none(row.get("page_no") or table.get("page_no")),
                    "page_order_index": _anchor_for_row(table, row),
                    "structure_status": structure_status,
                    "bbox": table.get("bbox"),
                },
            )

        for footnote_index, footnote in enumerate(table.get("footnote") or [], start=1):
            unit_cursor += 1
            _emit(
                chunk_kind=CHUNK_KIND_TABLE_FOOTNOTE,
                page_no=table.get("page_numbers")[-1] if table.get("page_numbers") else table.get("page_no"),
                page_order_index=table_anchor,
                unit_index=unit_cursor,
                paragraph_id=f"table:{table_id}:footnote:{footnote_index}",
                text=f"表注：{_compact(footnote)}",
                source_identity={
                    "kind": "table_footnote",
                    "table_id": table_id,
                    "footnote_index": footnote_index,
                },
                source_ref={
                    "unit_kind": "table_footnote",
                    "table_id": table_id,
                    "footnote_index": footnote_index,
                    "page_no": _int_or_none(
                        table.get("page_numbers")[-1] if table.get("page_numbers") else table.get("page_no")
                    ),
                    "page_order_index": table_anchor,
                    "structure_status": structure_status,
                },
            )

    ordered = sorted(
        staged,
        key=lambda chunk: (
            chunk["page_no"] if chunk["page_no"] is not None else 1 << 30,
            chunk["page_order_index"] if chunk["page_order_index"] is not None else 1 << 30,
            chunk["unit_index"],
            chunk["paragraph_id"],
            chunk["chunk_id"],
        ),
    )
    for chunk_order, chunk in enumerate(ordered):
        chunk["chunk_order"] = chunk_order

    duplicate_ids = len(ordered) - len({chunk["chunk_id"] for chunk in ordered})
    if duplicate_ids:
        # Two chunks with the same identity would silently collapse in kb_chunks
        # and leave PG/Qdrant with different counts.
        raise ValueError(f"canonical_projection_duplicate_chunk_ids:{duplicate_ids}")

    return {
        "schema_version": RETRIEVAL_PROJECTION_SCHEMA_VERSION,
        "source_document_id": document_key,
        "parse_run_id": run_key,
        "document_ir_hash": str(document_ir.get("ir_hash") or ""),
        "chunks": ordered,
        "excluded_units": excluded,
        "projection_hash": canonical_hash(
            [
                {"chunk_id": chunk["chunk_id"], "text_hash": chunk["text_hash"]}
                for chunk in ordered
            ]
        ),
        "stats": {
            "chunk_count": len(ordered),
            "body_chunk_count": sum(
                1
                for chunk in ordered
                if chunk["chunk_kind"] in {CHUNK_KIND_BODY, CHUNK_KIND_HEADING, CHUNK_KIND_LIST}
            ),
            "table_row_chunk_count": sum(
                1 for chunk in ordered if chunk["chunk_kind"] == CHUNK_KIND_TABLE_ROW
            ),
            "excluded_unit_count": len(excluded),
        },
    }


def build_document_retrieval_chunks(
    document_ir: dict[str, Any],
    *,
    source_document_id: str,
    parse_run_id: str,
    file_id: str = "",
    visibility_scope: str = "user",
    owner_user_id: str | None = None,
    folder_id: str | None = None,
    doc_title: str = "",
    doc_version: str = "uploaded",
) -> list[dict[str, Any]]:
    """D5 entry point: the only builder allowed to produce canonical KB chunks."""
    return build_document_retrieval_projection(
        document_ir,
        source_document_id=source_document_id,
        parse_run_id=parse_run_id,
        file_id=file_id,
        visibility_scope=visibility_scope,
        owner_user_id=owner_user_id,
        folder_id=folder_id,
        doc_title=doc_title,
        doc_version=doc_version,
    )["chunks"]


def assert_projection_not_empty(projection: dict[str, Any]) -> None:
    """D6: no chunks → keep the parse facts, fail the attempt, never activate."""
    if not projection.get("chunks"):
        raise EmptyProjectionError("empty_projection")


def retrieval_payload(chunk: dict[str, Any], *, projection_write_token: str, is_searchable: bool) -> dict[str, Any]:
    """Shape one builder chunk for retrieval_chunks / Qdrant without renumbering."""
    return {
        "chunk_id": chunk["chunk_id"],
        "source_scope": "kb",
        "run_id": chunk["parse_run_id"],
        "doc_id": chunk["doc_id"],
        "doc_title": chunk.get("doc_title"),
        "doc_version": chunk.get("doc_version"),
        "page_no": chunk.get("page_no"),
        "paragraph_id": chunk.get("paragraph_id"),
        "text": chunk["text"],
        "text_hash": chunk["text_hash"],
        "projection_write_token": projection_write_token,
        "visibility_scope": chunk.get("visibility_scope") or "user",
        "owner_user_id": chunk.get("owner_user_id"),
        "file_id": chunk.get("file_id"),
        "folder_id": chunk.get("folder_id"),
        "lifecycle_status": "active",
        "is_searchable": bool(is_searchable),
    }
