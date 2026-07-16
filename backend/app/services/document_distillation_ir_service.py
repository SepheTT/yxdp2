from __future__ import annotations

import hashlib
import re
from typing import Any

from app.services import document_mineru_ir_service as mineru_ir
from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri
from app.services.document_source_coverage_service import table_caption_id, table_footnote_id


IR_SCHEMA_VERSION = "document_ir/v1"
MINERU_STRUCTURED_SCHEMA_VERSION = mineru_ir.MINERU_STRUCTURED_SCHEMA_VERSION
STRUCTURED_PARSE_STRATEGIES = {"vlm_ocr", "force_vlm_ocr", "mineru_table_first"}
parse_html_table_cells = mineru_ir.parse_html_table_cells
parse_markdown_table_cells = mineru_ir.parse_markdown_table_cells


def _stable_id(prefix: str, payload: Any, *, length: int = 24) -> str:
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:length]
    return f"{prefix}_{digest}"


def _normalize_text(value: Any) -> str:
    return re.sub(r"[ \t]+\n", "\n", str(value or "").replace("\r\n", "\n").replace("\r", "\n")).strip()


def build_document_ir(
    *,
    manifest: dict[str, Any],
    source_packet: dict[str, Any],
    parsed: Any | None = None,
    native_table_packet: dict[str, Any] | None = None,
) -> dict[str, Any]:
    parse_strategy = _effective_parse_strategy(manifest, parsed)
    structured = _structured_content_from_parse(parsed) if parse_strategy in STRUCTURED_PARSE_STRATEGIES else None
    if structured is not None:
        blocks = _merge_structured_source_blocks(
            manifest=manifest,
            source_packet=source_packet,
            structured_content=structured,
        )
    else:
        blocks = _blocks_from_source_packet(manifest, source_packet)
    raw_hash = str(((getattr(parsed, "metadata", None) or {}).get("raw_ocr_structured_payload_hash") or ""))
    tables, table_cells = mineru_ir.normalize_mineru_structured_content(
        manifest=manifest,
        structured_content=structured,
        raw_artifact_hash=raw_hash,
    )
    if not tables and native_table_packet:
        tables, table_cells = _tables_from_native_packet(manifest, native_table_packet)
    if not tables:
        table_candidates = _table_placeholders_from_blocks(manifest, blocks)
        tables.extend(table_candidates)
    table_rows = _build_table_rows(tables, table_cells)
    ir = {
        "schema_version": IR_SCHEMA_VERSION,
        "run_id": manifest.get("run_id"),
        "parse_run_id": manifest.get("parse_run_id"),
        "source_id": manifest.get("source_id"),
        "source_title": manifest.get("source_title"),
        "source_file_sha256": manifest.get("source_file_sha256"),
        "parse_strategy": manifest.get("parse_strategy"),
        "parser_sources": list(getattr(parsed, "parse_sources", None) or []),
        "blocks": blocks,
        "tables": tables,
        "table_rows": table_rows,
        "table_cells": table_cells,
        "metrics": {
            "block_count": len(blocks),
            "table_count": len(tables),
            "table_cell_count": len(table_cells),
            "table_row_count": len(table_rows),
            "structured_table_count": sum(1 for table in tables if table.get("structure_status") == "structured"),
            "placeholder_table_count": sum(1 for table in tables if table.get("structure_status") == "placeholder"),
            "needs_human_review_table_count": sum(
                1 for table in tables if table.get("structure_status") == "needs_human_review"
            ),
            "parse_failed_table_count": sum(1 for table in tables if table.get("structure_status") == "parse_failed"),
            "unmapped_source_text_block_count": sum(
                1 for block in blocks if block.get("block_kind") == "unmapped_source_text"
            ),
        },
    }
    ir["ir_hash"] = canonical_hash(
        {
            "schema_version": ir["schema_version"],
            "source_file_sha256": ir["source_file_sha256"],
            "blocks": [
                {
                    key: block.get(key)
                    for key in ("block_id", "page_no", "block_kind", "role_hint", "block_hash")
                }
                for block in blocks
            ],
            "tables": [
                {
                    key: table.get(key)
                    for key in (
                        "table_id",
                        "page_no",
                        "page_numbers",
                        "bbox",
                        "structure_status",
                        "table_asset_hash",
                        "source_block_ids",
                    )
                }
                for table in tables
            ],
            "table_cells": [
                {
                    key: cell.get(key)
                    for key in (
                        "cell_id",
                        "table_id",
                        "row_index",
                        "column_index",
                        "text_hash",
                        "header_path_json",
                    )
                }
                for cell in table_cells
            ],
            "table_rows": [
                {key: row.get(key) for key in ("row_id", "table_id", "row_index", "text_hash", "cell_ids")}
                for row in table_rows
            ],
        }
    )
    return ir


def _effective_parse_strategy(manifest: dict[str, Any], parsed: Any | None) -> str:
    manifest_strategy = str(manifest.get("parse_strategy") or "").strip().lower()
    if manifest_strategy:
        return manifest_strategy
    metadata = getattr(parsed, "metadata", None)
    parse_plan = metadata.get("parse_plan") if isinstance(metadata, dict) else None
    if isinstance(parse_plan, dict):
        return str(parse_plan.get("effective_strategy") or "").strip().lower()
    return "fast"


def _merge_structured_source_blocks(
    *,
    manifest: dict[str, Any],
    source_packet: dict[str, Any],
    structured_content: dict[str, Any],
) -> list[dict[str, Any]]:
    """Deduplicate only proven source fragments and retain every unmatched source block."""
    structured_blocks = mineru_ir.normalize_mineru_blocks(
        manifest=manifest,
        structured_content=structured_content,
    )
    structured_pages = {
        int(block.get("page_no") or 0)
        for block in structured_blocks
        if int(block.get("page_no") or 0) > 0
    }
    table_pages = {
        page_idx + 1
        for page_idx in mineru_ir.structured_table_page_indexes(structured_content)
    }
    structured_coverage = mineru_ir.structured_text_coverage_by_page(structured_content)
    coverage_cursor_by_page: dict[int, int] = {}
    flat_blocks: list[dict[str, Any]] = []
    for block in _blocks_from_source_packet(manifest, source_packet):
        page_no = int(block.get("page_no") or 0)
        if page_no not in structured_pages and page_no not in table_pages:
            flat_blocks.append(block)
            continue
        match_end = mineru_ir.structured_text_match_end(
            block.get("text"),
            structured_coverage.get(page_no - 1, ()),
            start_fragment_index=coverage_cursor_by_page.get(page_no, 0),
        )
        if match_end is not None:
            coverage_cursor_by_page[page_no] = match_end
            continue
        fallback = dict(block)
        fallback["block_kind"] = "unmapped_source_text"
        fallback["role_hint"] = "unmapped_source_text"
        fallback["locator"] = ";".join(
            value
            for value in (str(block.get("locator") or ""), "structured-text-unmapped")
            if value
        )
        fallback["source_ref"] = {
            "source_type": "structured_page_text_fallback",
            "source_block_id": block.get("source_block_id") or block.get("block_id"),
            "page_no": page_no,
        }
        fallback["block_hash"] = canonical_hash(
            {
                "source_block_hash": block.get("block_hash"),
                "block_kind": fallback["block_kind"],
                "role_hint": fallback["role_hint"],
            }
        )
        flat_blocks.append(fallback)
    merged = sorted(
        [*flat_blocks, *structured_blocks],
        key=lambda value: (
            int(value.get("page_no") or 0),
            int(value.get("order_index") or 0),
            str(value.get("block_id") or ""),
        ),
    )
    for order_index, block in enumerate(merged, start=1):
        block["order_index"] = order_index
    return merged


def _structured_content_from_parse(parsed: Any | None) -> dict[str, Any] | None:
    metadata = getattr(parsed, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    structured = metadata.get("structured_content")
    if not isinstance(structured, dict):
        return None
    if structured.get("schema_version") != MINERU_STRUCTURED_SCHEMA_VERSION:
        return None
    return structured


def _blocks_from_source_packet(manifest: dict[str, Any], packet: dict[str, Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    role_hints = _header_footer_role_hints(packet.get("blocks") or [])
    for index, block in enumerate(packet.get("blocks") or [], start=1):
        text = _normalize_text(block.get("text") or "")
        if not text:
            continue
        blocks.append(
            {
                "block_id": str(block.get("block_id") or _stable_id("dblock", [manifest.get("source_file_sha256"), index, text])),
                "source_block_id": block.get("block_id"),
                "page_no": int(block.get("page_no") or 0),
                "order_index": index,
                "block_kind": block.get("block_kind") or "text_segment",
                "role_hint": role_hints.get(str(block.get("block_id") or ""), block.get("role_hint") or "body"),
                "locator": block.get("locator"),
                "text": text,
                "text_hash": sha256_uri(text),
                "block_hash": block.get("block_hash") or sha256_uri(text),
            }
        )
    return blocks


def _tables_from_native_packet(
    manifest: dict[str, Any],
    packet: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tables: list[dict[str, Any]] = []
    cells: list[dict[str, Any]] = []
    for index, table in enumerate(packet.get("tables") or [], start=1):
        table_id = str(table.get("table_id") or _stable_id("dtable", [manifest.get("source_file_sha256"), index]))
        row_count = 0
        column_count = 0
        for row_index, row in enumerate(table.get("rows") or [], start=1):
            row_count = max(row_count, row_index)
            for column_index, cell in enumerate(row.get("cells") or [], start=1):
                column_count = max(column_count, column_index)
                text = _normalize_text(cell.get("text") or "")
                cells.append(
                    {
                        "cell_id": str(cell.get("cell_id") or _stable_id("dcell", [table_id, row_index, column_index, text])),
                        "table_id": table_id,
                        "page_no": int(table.get("page_no") or 0),
                        "row_index": row_index,
                        "column_index": column_index,
                        "rowspan": 1,
                        "colspan": 1,
                        "is_header": row_index == 1,
                        "text": text,
                        "text_hash": sha256_uri(text),
                        "bbox": cell.get("bbox"),
                        "source": "pymupdf_find_tables",
                    }
                )
        table_cells = [cell for cell in cells if cell["table_id"] == table_id]
        header_rows = mineru_ir.assign_table_header_paths(table_cells)
        structure_status = (
            "structured"
            if table.get("structure_status") == "verified"
            else "needs_human_review"
            if table.get("structure_status") == "candidate"
            else "parse_failed"
        )
        tables.append(
            {
                "table_id": table_id,
                "page_no": int(table.get("page_no") or 0),
                "order_index": index,
                "bbox": table.get("bbox"),
                "caption": [],
                "footnote": [],
                "image_source": "",
                "html_hash": "",
                "text_hash": canonical_hash([cell["text_hash"] for cell in cells if cell["table_id"] == table_id]),
                "structure_status": structure_status,
                "parser": "pymupdf_find_tables",
                "source_block_ids": [],
                "header_rows_json": header_rows,
                "row_count": row_count,
                "column_count": column_count,
                "table_asset_hash": canonical_hash(
                    {
                        "bbox": table.get("bbox"),
                        "structure_status": structure_status,
                        "header_rows_json": header_rows,
                        "cells": [
                            {
                                "text_hash": cell["text_hash"],
                                "header_path_json": cell.get("header_path_json") or [],
                            }
                            for cell in table_cells
                        ],
                    }
                ),
            }
        )
    return tables, cells


def _table_placeholders_from_blocks(manifest: dict[str, Any], blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    tables: list[dict[str, Any]] = []
    for block in blocks:
        if block.get("block_kind") != "table_like_text_candidate":
            continue
        text = _normalize_text(block.get("text") or "")
        tables.append(
            {
                "table_id": _stable_id("dtable", [manifest.get("source_file_sha256"), block.get("block_id"), block.get("text_hash")]),
                "page_no": block.get("page_no"),
                "order_index": block.get("order_index"),
                "bbox": None,
                "caption": [],
                "footnote": [],
                "image_source": "",
                "html_hash": "",
                "text_hash": sha256_uri(text),
                "structure_status": "placeholder",
                "parser": "flat_text_table_candidate",
                "source_block_ids": [block.get("block_id")],
                "row_count": len([line for line in text.splitlines() if line.strip()]),
                "column_count": 0,
                "table_asset_hash": canonical_hash(
                    {
                        "source_block_ids": [block.get("block_id")],
                        "text_hash": sha256_uri(text),
                        "structure_status": "placeholder",
                    }
                ),
            }
        )
    return tables


def _build_table_rows(tables: list[dict[str, Any]], cells: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    tables_by_id = {str(table["table_id"]): table for table in tables}
    grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for cell in cells:
        grouped.setdefault((str(cell["table_id"]), int(cell["row_index"])), []).append(cell)
    for (table_id, row_index), row_cells in sorted(grouped.items()):
        ordered = sorted(row_cells, key=lambda value: int(value.get("column_index") or 0))
        row_id = _stable_id("drow", [table_id, row_index, [cell.get("text_hash") for cell in ordered]])
        row_text = " | ".join(str(cell.get("text") or "") for cell in ordered)
        page_numbers = sorted({int(cell["page_no"]) for cell in ordered if cell.get("page_no")})
        row = {
            "row_id": row_id,
            "table_id": table_id,
            "row_index": row_index,
            "page_no": page_numbers[0] if page_numbers else tables_by_id.get(table_id, {}).get("page_no"),
            "cell_ids": [str(cell["cell_id"]) for cell in ordered],
            "text": row_text,
            "text_hash": sha256_uri(row_text),
            "is_header": bool(ordered) and all(bool(cell.get("is_header")) for cell in ordered),
            "locator": f"table:{table_id};row:{row_index}",
        }
        rows.append(row)
        for cell in ordered:
            cell["row_id"] = row_id
    rows_by_table: dict[str, list[str]] = {}
    for row in rows:
        rows_by_table.setdefault(str(row["table_id"]), []).append(str(row["row_id"]))
    for table in tables:
        table["row_ids"] = rows_by_table.get(str(table["table_id"]), [])
    return rows


def _header_footer_role_hints(raw_blocks: list[dict[str, Any]]) -> dict[str, str]:
    by_page: dict[int, list[dict[str, Any]]] = {}
    for block in raw_blocks:
        page_no = int(block.get("page_no") or 0)
        if page_no:
            by_page.setdefault(page_no, []).append(block)
    first_keys: dict[str, list[str]] = {}
    last_keys: dict[str, list[str]] = {}
    for page_blocks in by_page.values():
        ordered = sorted(page_blocks, key=lambda value: str(value.get("locator") or value.get("block_id") or ""))
        if not ordered:
            continue
        first = re.sub(r"\s+", "", _normalize_text(ordered[0].get("text")))
        last = re.sub(r"\s+", "", _normalize_text(ordered[-1].get("text")))
        first = first if len(first) <= 200 else ""
        last = last if len(last) <= 200 else ""
        if first:
            first_keys.setdefault(first, []).append(str(ordered[0].get("block_id") or ""))
        if last:
            last_keys.setdefault(last, []).append(str(ordered[-1].get("block_id") or ""))
    hints: dict[str, str] = {}
    for ids in first_keys.values():
        if len(ids) >= 2:
            hints.update({block_id: "header" for block_id in ids})
    for ids in last_keys.values():
        if len(ids) >= 2:
            hints.update({block_id: "footer" for block_id in ids})
    return hints


def build_scope_source_packet(document_ir: dict[str, Any]) -> dict[str, Any]:
    blocks = [dict(block) for block in document_ir.get("blocks") or []]
    tables_by_id = {str(table["table_id"]): table for table in document_ir.get("tables") or []}
    cells_by_id = {str(cell["cell_id"]): cell for cell in document_ir.get("table_cells") or []}
    for table in document_ir.get("tables") or []:
        for caption_index, caption_text in enumerate(table.get("caption") or [], start=1):
            normalized_caption = str(caption_text or "").strip()
            if not normalized_caption:
                continue
            caption_id = table_caption_id(str(table.get("table_id") or ""), caption_index, normalized_caption)
            source_ref = {
                "source_type": "document_table_caption",
                "parse_run_id": document_ir.get("parse_run_id"),
                "table_id": table.get("table_id"),
                "caption_id": caption_id,
                "caption_index": caption_index,
                "page_no": table.get("page_no"),
                "bbox": table.get("bbox"),
            }
            blocks.append(
                {
                    "block_id": "cblock_" + caption_id.split("_", 1)[-1],
                    "source_block_id": None,
                    "page_no": table.get("page_no"),
                    "order_index": 900_000 + len(blocks),
                    "block_kind": "table_caption",
                    "role_hint": "table_candidate",
                    "locator": f"table:{table.get('table_id')};caption:{caption_index}",
                    "text": normalized_caption,
                    "text_hash": sha256_uri(normalized_caption),
                    "block_hash": canonical_hash({"source_ref": source_ref, "text": normalized_caption}),
                    "source_ref": source_ref,
                }
            )
    for row in document_ir.get("table_rows") or []:
        table = tables_by_id.get(str(row.get("table_id") or ""), {})
        cells = [cells_by_id[value] for value in row.get("cell_ids") or [] if value in cells_by_id]
        row_text = str(row.get("text") or "")
        text = row_text
        source_ref = {
            "source_type": "document_table_row",
            "parse_run_id": document_ir.get("parse_run_id"),
            "table_id": row.get("table_id"),
            "row_id": row.get("row_id"),
            "row_index": row.get("row_index"),
            "cell_ids": [str(cell["cell_id"]) for cell in cells],
            "cell_header_paths": {
                str(cell["cell_id"]): cell.get("header_path_json") or []
                for cell in cells
            },
            "page_no": row.get("page_no"),
            "bbox": table.get("bbox"),
        }
        blocks.append(
            {
                "block_id": "tblock_" + str(row["row_id"]).split("_", 1)[-1],
                "source_block_id": None,
                "page_no": row.get("page_no"),
                "order_index": 1_000_000 + len(blocks),
                "block_kind": "table_row",
                "role_hint": "table_candidate",
                "locator": row.get("locator"),
                "text": text,
                "text_hash": sha256_uri(text),
                "block_hash": canonical_hash({"source_ref": source_ref, "text": text}),
                "source_ref": source_ref,
            }
        )
    for table in document_ir.get("tables") or []:
        for footnote_index, footnote_text in enumerate(table.get("footnote") or [], start=1):
            normalized_footnote = str(footnote_text or "").strip()
            if not normalized_footnote:
                continue
            footnote_id = table_footnote_id(str(table.get("table_id") or ""), footnote_index, normalized_footnote)
            text = normalized_footnote
            source_ref = {
                "source_type": "document_table_footnote",
                "parse_run_id": document_ir.get("parse_run_id"),
                "table_id": table.get("table_id"),
                "footnote_id": footnote_id,
                "footnote_index": footnote_index,
                "page_no": table.get("page_no"),
                "bbox": table.get("bbox"),
            }
            blocks.append(
                {
                    "block_id": "tfblock_" + footnote_id.split("_", 1)[-1],
                    "source_block_id": None,
                    "page_no": table.get("page_no"),
                    "order_index": 2_000_000 + len(blocks),
                    "block_kind": "table_footnote",
                    "role_hint": "table_candidate",
                    "locator": f"table:{table.get('table_id')};footnote:{footnote_index}",
                    "text": text,
                    "text_hash": sha256_uri(text),
                    "block_hash": canonical_hash({"source_ref": source_ref, "text": text}),
                    "source_ref": source_ref,
                }
            )
    return {
        "schema_version": "document_distillation_source_packet/ir-v1",
        "source_id": document_ir.get("source_id"),
        "source_title": document_ir.get("source_title"),
        "document_ir_hash": document_ir.get("ir_hash"),
        "blocks": blocks,
    }
