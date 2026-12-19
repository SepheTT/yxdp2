from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any

from app.services import document_mineru_ir_service as mineru_ir
from app.services.document_distillation_scope import canonical_hash, canonical_json, sha256_uri
from app.services.document_source_coverage_service import table_caption_id, table_footnote_id
from app.services.document_structure_contract import (
    GRAPH_NEEDS_REVIEW,
    GRAPH_UNREVIEWED,
    apply_table_matrix_contract,
    validate_figure_graph,
)
from app.services.document_structure_serialization_service import render_table_html


# D4: v3 retains v2's page anchors and adds first-class figures plus matrix-safe
# table slots. v1/v2 payloads remain readable but cannot claim the new structural
# guarantees when their fields are absent.
IR_SCHEMA_VERSION = "document_ir/v3"
IR_LEGACY_SCHEMA_VERSIONS = frozenset({"document_ir/v1", "document_ir/v2"})
MINERU_STRUCTURED_SCHEMA_VERSION = mineru_ir.MINERU_STRUCTURED_SCHEMA_VERSION
STRUCTURED_PARSE_STRATEGIES = {"vlm_ocr", "force_vlm_ocr", "mineru_table_first"}
parse_html_table_cells = mineru_ir.parse_html_table_cells
parse_markdown_table_cells = mineru_ir.parse_markdown_table_cells

FIGURE_CROP_TRANSFORM_V2 = "normalized_1000_to_pdf_page_rect_padded_v1"
FIGURE_CROP_PADDING_NORMALIZED = {
    "left": 16,
    "top": 0,
    "right": 16,
    "bottom": 32,
}


def _stable_id(prefix: str, payload: Any, *, length: int = 24) -> str:
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:length]
    return f"{prefix}_{digest}"


def _normalize_text(value: Any) -> str:
    return re.sub(r"[ \t]+\n", "\n", str(value or "").replace("\r\n", "\n").replace("\r", "\n")).strip()


def _strict_candidate_isolation_active(manifest: dict[str, Any]) -> bool:
    if manifest.get("mineru_content_policy") == mineru_ir.MINERU_CONTENT_POLICY:
        return False
    snapshot = manifest.get("parse_policy_snapshot")
    if not isinstance(snapshot, dict):
        return False
    visual = snapshot.get("visual_structure")
    if not isinstance(visual, dict):
        return False
    receipt = str(visual.get("table_candidate_negative_benchmark_receipt") or "")
    return bool(
        str(visual.get("policy") or "") in {"local_trusted", "external_authorized"}
        and str(visual.get("mode") or "") == "active"
        and str(visual.get("table_candidate_isolation_mode") or "") == "active"
        and visual.get("table_candidate_negative_benchmark_verified") is True
        and re.fullmatch(r"sha256:[0-9a-f]{64}", receipt)
    )


def _padded_figure_crop_transform(bbox: Any) -> dict[str, Any] | None:
    """Persist the exact v2 crop rect once so later rendering is reproducible."""
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return None
    try:
        source_bbox = [float(value) for value in bbox]
    except (TypeError, ValueError):
        return None
    if (
        not all(math.isfinite(value) and 0 <= value <= 1000 for value in source_bbox)
        or source_bbox[0] >= source_bbox[2]
        or source_bbox[1] >= source_bbox[3]
    ):
        return None
    padding = dict(FIGURE_CROP_PADDING_NORMALIZED)
    effective_bbox = [
        max(0.0, source_bbox[0] - padding["left"]),
        max(0.0, source_bbox[1] - padding["top"]),
        min(1000.0, source_bbox[2] + padding["right"]),
        min(1000.0, source_bbox[3] + padding["bottom"]),
    ]
    return {
        "kind": FIGURE_CROP_TRANSFORM_V2,
        "source_extent": [1000, 1000],
        "source_bbox": source_bbox,
        "effective_bbox": effective_bbox,
        "padding_normalized": padding,
        "node_bbox_space": "crop_normalized_1000",
    }


def build_document_ir(
    *,
    manifest: dict[str, Any],
    source_packet: dict[str, Any],
    parsed: Any | None = None,
    native_table_packet: dict[str, Any] | None = None,
    source_path: str | Path | None = None,
) -> dict[str, Any]:
    parse_strategy = _effective_parse_strategy(manifest, parsed)
    plan = (getattr(parsed, "metadata", None) or {}).get("parse_plan") or {}
    if parse_strategy in STRUCTURED_PARSE_STRATEGIES and plan.get("parser_contract_version") in {"kb_parser/v15", "kb_parser/v16"}:
        manifest = {**manifest, "mineru_content_policy": mineru_ir.MINERU_CONTENT_POLICY}
    native_document_packet = _native_document_packet_from_parse(parsed)
    structured = _structured_content_from_parse(parsed) if parse_strategy in STRUCTURED_PARSE_STRATEGIES else None
    if native_document_packet is not None:
        blocks = _blocks_from_native_document_packet(manifest, native_document_packet)
    elif structured is not None:
        blocks = _merge_structured_source_blocks(
            manifest=manifest,
            source_packet=source_packet,
            structured_content=structured,
            source_path=source_path,
        )
    else:
        blocks = _blocks_from_source_packet(manifest, source_packet)
    raw_hash = str(((getattr(parsed, "metadata", None) or {}).get("raw_ocr_structured_payload_hash") or ""))
    if native_document_packet is not None:
        tables, table_cells = _tables_from_native_document_packet(manifest, native_document_packet)
    else:
        tables, table_cells = mineru_ir.normalize_mineru_structured_content(
            manifest=manifest,
            structured_content=structured,
            raw_artifact_hash=raw_hash,
        )
    if not tables and native_table_packet:
        tables, table_cells = _tables_from_native_packet(manifest, native_table_packet)
    admission = (getattr(parsed, "metadata", None) or {}).get("table_page_alignment") or {}
    for table in tables:
        if table.get("page_no") in admission.get("different_page_numbers", []):
            table["recognition_issue_codes"] = ["source_pdf_text_layer_differs"]
    if not tables:
        table_candidates = _table_placeholders_from_blocks(manifest, blocks)
        tables.extend(table_candidates)
    if structured is not None:
        mineru_ir.assign_page_order_indices(
            blocks=blocks,
            tables=tables,
            source_path=source_path,
        )
    figures, figure_nodes, figure_edges = _build_figures(manifest, blocks)
    ir = {
        "schema_version": IR_SCHEMA_VERSION,
        **({"program_recognition": "binary_word_anydoc/v1"}
           if (native_document_packet or {}).get("source_format") == "doc" else {}),
        **({"mineru_content_policy": manifest["mineru_content_policy"],
            "mineru_table_admission": (getattr(parsed, "metadata", None) or {}).get("table_page_alignment")}
           if manifest.get("mineru_content_policy") else {}),
        "run_id": manifest.get("run_id"),
        "parse_run_id": manifest.get("parse_run_id"),
        "source_id": manifest.get("source_id"),
        "source_title": manifest.get("source_title"),
        "source_file_sha256": manifest.get("source_file_sha256"),
        "parse_strategy": manifest.get("parse_strategy"),
        "page_semantics": str(
            (native_document_packet or {}).get("page_semantics")
            or source_packet.get("page_semantics")
            or "physical_page"
        ),
        "parser_backend": str(
            (native_document_packet or {}).get("parser_backend")
            or ((getattr(parsed, "metadata", None) or {}).get("parser_backend") if parsed is not None else "")
            or ""
        ),
        "parser_sources": list(getattr(parsed, "parse_sources", None) or []),
        **({"ocr_page_numbers": [page["page_no"] for page in parsed.pages
                                if page.get("source") == "vlm_ocr"]}
           if "pymupdf" in (getattr(parsed, "parse_sources", None) or [])
           and "vlm_ocr" in (getattr(parsed, "parse_sources", None) or []) else {}),
        "source_alignment_contract_version": mineru_ir.PDF_BBOX_TEXT_ALIGNMENT_VERSION,
        "source_fragment_repair_version": mineru_ir.SOURCE_FRAGMENT_REPAIR_VERSION,
        "page_order_contract_version": mineru_ir.PDF_READING_ORDER_VERSION,
        "blocks": blocks,
        "tables": tables,
        "table_rows": [],
        "table_cells": table_cells,
        "figures": figures,
        "figure_nodes": figure_nodes,
        "figure_edges": figure_edges,
        "metrics": {},
    }
    ir = rebuild_document_ir_derived_fields(ir)
    strict_source_items = (
        mineru_ir.strict_table_candidate_source_item_ids(
            document_ir=ir,
            structured_content=structured,
            raw_artifact_hash=raw_hash,
        )
        if _strict_candidate_isolation_active(manifest)
        else set()
    )
    candidate_blocks = [
        block
        for block in ir.get("blocks") or []
        if str(block.get("source_item_id") or (block.get("source_ref") or {}).get("source_item_id") or "")
        in strict_source_items
    ]
    other_retrievable_units = [
        block
        for block in ir.get("blocks") or []
        if block not in candidate_blocks
        and str(block.get("text") or "").strip()
        and str(block.get("role_hint") or "")
        not in {"header", "footer", "bibliography", "reference", "metadata", "publication_metadata"}
    ]
    other_retrievable_units.extend(ir.get("tables") or [])
    if candidate_blocks and other_retrievable_units:
        for block in candidate_blocks:
            block["structure_candidate_confidence"] = "high"
            block["retrieval_exclusion_reason"] = "suspected_visual_table_review_required"
        ir = rebuild_document_ir_derived_fields(ir)
    elif candidate_blocks:
        ir["metrics"]["strict_candidate_isolation_fallback_count"] = len(candidate_blocks)
    return ir


def rebuild_document_ir_derived_fields(document_ir: dict[str, Any]) -> dict[str, Any]:
    """Recompute table contracts, rows, metrics and the canonical IR hash.

    Both parser-built IR and manual structure-repair IR use this single hash
    owner, so a repair cannot drift from the normal ingest contract.
    """
    ir = document_ir
    blocks = list(ir.get("blocks") or [])
    tables = list(ir.get("tables") or [])
    table_cells = list(ir.get("table_cells") or [])
    figures = list(ir.get("figures") or [])
    figure_nodes = list(ir.get("figure_nodes") or [])
    figure_edges = list(ir.get("figure_edges") or [])
    current_parse_run_id = str(ir.get("parse_run_id") or "").strip()
    if current_parse_run_id:
        for figure in figures:
            if isinstance(figure, dict):
                figure["parse_run_id"] = current_parse_run_id
    for table in tables:
        # Existing immutable tables in a cloned IR already own a finalized
        # slot map and asset hash. Re-finalizing those hashes would make this
        # helper non-idempotent. Only newly constructed tables lack a slot map.
        if not str(table.get("slot_map_hash") or ""):
            apply_table_matrix_contract(table, table_cells)
            table["table_asset_hash"] = canonical_hash(
                {
                    "table_asset_hash": table.get("table_asset_hash"),
                    "slot_map_hash": table.get("slot_map_hash"),
                    "matrix_status": table.get("matrix_status"),
                }
            )
        table["structure_html"] = render_table_html(table, table_cells)
        table["structure_html_hash"] = sha256_uri(table["structure_html"])
    table_rows = _build_table_rows(tables, table_cells)
    ir.update(
        {
            "blocks": blocks,
            "tables": tables,
            "table_cells": table_cells,
            "table_rows": table_rows,
            "figures": figures,
            "figure_nodes": figure_nodes,
            "figure_edges": figure_edges,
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
                "matrix_safe_table_count": sum(1 for table in tables if table.get("matrix_status") == "matrix_safe"),
                "limited_table_count": sum(
                    1 for table in tables if table.get("matrix_status") == "available_with_limits"
                ),
                "untrusted_table_count": sum(1 for table in tables if table.get("matrix_status") == "untrusted"),
                "figure_count": len(figures),
                "structured_figure_count": sum(
                    1 for figure in figures if figure.get("graph_extraction_status") == "structured"
                ),
                "figure_needs_review_count": sum(
                    1 for figure in figures if figure.get("graph_extraction_status") == "needs_human_review"
                ),
                "unmapped_source_text_block_count": sum(
                    1 for block in blocks if block.get("block_kind") == "unmapped_source_text"
                ),
            },
        }
    )
    ir["ir_hash"] = canonical_hash(
        {
            **{
                key: ir[key]
                for key in (
                    "mineru_content_policy",
                    "mineru_table_admission",
                    "program_recognition",
                    "page_coverage",
                    "ocr_page_numbers",
                    "text_supplement_operations",
                    "text_supplement_inverse_markers",
                    "page_repair_manifest",
                )
                if key in ir
            },
            "schema_version": ir["schema_version"],
            "source_file_sha256": ir["source_file_sha256"],
            "page_semantics": ir["page_semantics"],
            "parser_backend": ir["parser_backend"],
            "blocks": [
                {
                    key: block.get(key)
                    for key in (
                        "block_id",
                        "page_no",
                        "page_order_index",
                        "block_kind",
                        "role_hint",
                        "source_boundary_status",
                        "source_boundary_reason",
                        "source_boundary_receipt",
                        "structure_candidate_confidence",
                        "retrieval_exclusion_reason",
                        "source_heading_label",
                        "block_hash",
                    )
                }
                for block in blocks
            ],
            "tables": [
                {
                    **{
                        key: table.get(key)
                        for key in (
                            "table_id",
                            "page_no",
                            "page_numbers",
                            "page_order_index",
                            "bbox",
                            "structure_status",
                            "matrix_status",
                            "row_count",
                            "column_count",
                            "slot_map_hash",
                            "table_asset_hash",
                            "structure_html_hash",
                            "source_block_ids",
                        )
                    },
                    **(
                        {"recognition_issue_codes": table["recognition_issue_codes"]}
                        if "recognition_issue_codes" in table
                        else {}
                    ),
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
                        "cell_value_state",
                    )
                }
                for cell in table_cells
            ],
            "table_rows": [
                {
                    key: row.get(key)
                    for key in (
                        "row_id",
                        "table_id",
                        "row_index",
                        "page_no",
                        "page_order_index",
                        "text_hash",
                        "cell_ids",
                    )
                }
                for row in table_rows
            ],
            "figures": figures,
            "figure_nodes": figure_nodes,
            "figure_edges": figure_edges,
            "source_alignment_contract_version": ir["source_alignment_contract_version"],
            "source_fragment_repair_version": ir["source_fragment_repair_version"],
            "page_order_contract_version": ir["page_order_contract_version"],
        }
    )
    return ir


def document_ir_page_order_is_trusted(document_ir: dict[str, Any]) -> bool:
    """Whether the IR's in-page order came from the parser, not from a guess.

    A v1 payload has no `page_order_index` at all. Callers that need real reading
    order (source preview, body/table interleave) must either rebuild the run or
    show the order as approximate — never claim v1 order is exact.
    """
    if str(document_ir.get("schema_version") or "") not in {IR_SCHEMA_VERSION, *IR_LEGACY_SCHEMA_VERSIONS}:
        return False
    if str(document_ir.get("schema_version") or "") != IR_SCHEMA_VERSION:
        return False
    units = [*(document_ir.get("blocks") or []), *(document_ir.get("tables") or [])]
    if not units:
        return True
    return all(
        isinstance(unit.get("page_order_index"), int) and not isinstance(unit.get("page_order_index"), bool)
        for unit in units
    )


def _build_figures(
    manifest: dict[str, Any],
    blocks: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Promote parser figure blocks to a first-class, fail-closed IR contract.

    The current MinerU adapter exposes layout/image evidence but no verified
    graph extraction route.  We therefore persist the figure identity and
    asset hints while marking graph QA unsupported; a later exact visual route
    may append nodes/edges without rewriting the source block.
    """
    figures: list[dict[str, Any]] = []
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    parse_run_id = str(manifest.get("parse_run_id") or "")
    for block in blocks:
        if str(block.get("block_kind") or "") != "figure":
            continue
        figure_id = _stable_id(
            "dfigure",
            [parse_run_id, block.get("source_item_id") or block.get("block_id"), block.get("page_no"), block.get("bbox")],
        )
        figure_kind = str(block.get("figure_kind") or "other")
        figure = {
            "figure_id": figure_id,
            "page_no": block.get("page_no"),
            "page_order_index": block.get("page_order_index"),
            "bbox": block.get("bbox"),
            "bbox_space": block.get("bbox_space") or "unknown",
            "figure_kind": "flowchart" if figure_kind == "flowchart" else figure_kind,
            "caption": [],
            "note": [],
            "asset_ref": str(block.get("asset_ref") or ""),
            "asset_hash": str(block.get("asset_hash") or ""),
            "crop_transform": (
                _padded_figure_crop_transform(block.get("bbox"))
                if block.get("bbox_space") == "mineru_normalized_1000"
                else None
            ),
            "source_block_id": block.get("block_id"),
            "graph_extraction_status": "unsupported",
            "graph_review_status": GRAPH_UNREVIEWED,
            "graph_hash": "",
            "qa_eligible": False,
            "extractor_receipt": {
                "route": None,
                "reason": "visual_structure_route_unavailable",
            },
        }
        # If a future parser supplies a graph payload, validate references but
        # keep the review gate independent from structural self-consistency.
        raw_nodes = block.get("figure_nodes") if isinstance(block.get("figure_nodes"), list) else []
        raw_edges = block.get("figure_edges") if isinstance(block.get("figure_edges"), list) else []
        if raw_nodes or raw_edges:
            normalized_nodes = [dict(node, figure_id=figure_id) for node in raw_nodes if isinstance(node, dict)]
            normalized_edges = [dict(edge, figure_id=figure_id) for edge in raw_edges if isinstance(edge, dict)]
            validation = validate_figure_graph(figure, normalized_nodes, normalized_edges)
            if validation["valid"]:
                figure.update(
                    {
                        "graph_extraction_status": "structured",
                        "graph_hash": validation["graph_hash"],
                    }
                )
                nodes.extend(normalized_nodes)
                edges.extend(normalized_edges)
            else:
                figure["graph_extraction_status"] = GRAPH_NEEDS_REVIEW
                figure["extractor_receipt"] = {
                    "route": None,
                    "reason": "graph_validation_failed",
                    "errors": validation["errors"],
                }
        figures.append(figure)
    return figures, nodes, edges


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
    source_path: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Deduplicate only proven source fragments and retain every unmatched source block."""
    structured_blocks = mineru_ir.normalize_mineru_blocks(
        manifest=manifest,
        structured_content=structured_content,
        source_path=source_path,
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
        fallback["source_boundary_status"] = "unresolved"
        fallback["source_boundary_reason"] = "structured_source_text_unmapped"
        fallback["source_boundary_receipt"] = {
            "contract_version": mineru_ir.PDF_BBOX_TEXT_ALIGNMENT_VERSION,
            "status": "unresolved",
            "reason": "structured_source_text_unmapped",
            "page_no": page_no,
            "bbox": None,
            "bbox_space": "unknown",
            "source_file_sha256": str(manifest.get("source_file_sha256") or ""),
            "parser_text_hash": sha256_uri(str(block.get("text") or "")),
            "source_page_text_hash": None,
            "source_bbox_text_hash": None,
            "normalized_similarity": None,
            "normalized_length_ratio": None,
            "verifier_engine": None,
        }
        fallback["source_ref"]["source_boundary_receipt"] = fallback[
            "source_boundary_receipt"
        ]
        fallback["block_hash"] = canonical_hash(
            {
                "source_block_hash": block.get("block_hash"),
                "block_kind": fallback["block_kind"],
                "role_hint": fallback["role_hint"],
                "source_boundary_receipt": fallback["source_boundary_receipt"],
            }
        )
        flat_blocks.append(fallback)
    merged = sorted(
        [*flat_blocks, *structured_blocks],
        key=lambda value: (
            int(value.get("page_no") or 0),
            # IR v2: in-page anchor first. `order_index` only breaks ties between
            # units that claim the same in-page position.
            int(value.get("page_order_index") or 0),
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


def _native_document_packet_from_parse(parsed: Any | None) -> dict[str, Any] | None:
    metadata = getattr(parsed, "metadata", None)
    if not isinstance(metadata, dict):
        return None
    packet = metadata.get("native_document_packet")
    if not isinstance(packet, dict) or packet.get("schema_version") != "native_document_packet/v1":
        return None
    return packet


def _blocks_from_native_document_packet(
    manifest: dict[str, Any],
    packet: dict[str, Any],
) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    for unit in packet.get("units") or []:
        if not isinstance(unit, dict) or not unit.get("emits_text") or unit.get("kind") == "table_cell":
            continue
        text = str(unit.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
        if not text:
            continue
        unit_id = str(unit.get("unit_id") or _stable_id("nunit", unit.get("structural_path")))
        kind = str(unit.get("kind") or "paragraph")
        role_hint = (
            "heading"
            if kind == "heading"
            else "note"
            if kind == "note"
            else "list_item"
            if kind == "list_item"
            else "body"
        )
        text_hash = str(unit.get("text_hash") or sha256_uri(text))
        source_ref = {
            "source_type": "document_ir_block",
            "parse_run_id": manifest.get("parse_run_id"),
            "unit_id": unit_id,
            "unit_hash": text_hash,
            "structural_path": unit.get("structural_path"),
            "page_no": int(unit.get("logical_partition") or 1),
            "page_semantics": "logical_partition",
            "serialized_char_start": unit.get("serialized_char_start"),
            "serialized_char_end": unit.get("serialized_char_end"),
        }
        blocks.append(
            {
                "block_id": unit_id,
                "source_block_id": unit_id,
                "page_no": int(unit.get("logical_partition") or 1),
                "order_index": int(unit.get("order_index") or len(blocks) + 1),
                "page_order_index": int(unit.get("order_index") or len(blocks) + 1),
                "page_order_source": "native_document_packet",
                "unit_kind": "block",
                "source_item_id": unit_id,
                "bbox": None,
                "block_kind": kind,
                "role_hint": role_hint,
                "locator": f"native:{unit.get('structural_path')}",
                "structural_path": unit.get("structural_path"),
                "serialized_char_start": unit.get("serialized_char_start"),
                "serialized_char_end": unit.get("serialized_char_end"),
                "text": text,
                "text_hash": text_hash,
                "block_hash": canonical_hash({"source_ref": source_ref, "text_hash": text_hash}),
                "source_ref": source_ref,
            }
        )
    return blocks


def _tables_from_native_document_packet(
    manifest: dict[str, Any],
    packet: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    units_by_path = {
        str(unit.get("structural_path") or ""): unit
        for unit in packet.get("units") or []
        if isinstance(unit, dict) and unit.get("structural_path")
    }
    tables: list[dict[str, Any]] = []
    cells: list[dict[str, Any]] = []
    for table_index, native_table in enumerate(packet.get("tables") or [], start=1):
        if not isinstance(native_table, dict):
            continue
        table_path = str(native_table.get("table_path") or f"/tables/{table_index - 1}")
        table_id = _stable_id("dtable", [manifest.get("source_file_sha256"), table_path])
        header_rows = int(native_table.get("header_rows") or 0)
        grid = native_table.get("grid") or []
        native_table_unit = units_by_path.get(table_path) or {}
        for row_index, row in enumerate(grid, start=1):
            for column_index, slot in enumerate(row or [], start=1):
                if not isinstance(slot, dict) or slot.get("slot") != "origin":
                    continue
                cell_path = str(slot.get("cell_path") or "")
                unit = units_by_path.get(cell_path) or {}
                text = str(unit.get("text") or "").replace("\r\n", "\n").replace("\r", "\n")
                text_hash = str(unit.get("text_hash") or sha256_uri(text))
                cells.append(
                    {
                        "cell_id": _stable_id("dcell", [table_id, cell_path]),
                        "table_id": table_id,
                        "page_no": int(native_table.get("logical_partition") or 1),
                        "row_index": row_index,
                        "column_index": column_index,
                        "rowspan": int(slot.get("rowspan") or 1),
                        "colspan": int(slot.get("colspan") or 1),
                        "is_header": bool(header_rows and row_index <= header_rows),
                        "text": text,
                        "text_hash": text_hash,
                        "bbox": None,
                        "source": "native_document_packet",
                        "locator": f"native:{cell_path}",
                        "structural_path": cell_path,
                        "serialized_char_start": unit.get("serialized_char_start"),
                        "serialized_char_end": unit.get("serialized_char_end"),
                        "source_ref": {
                            "source_type": "document_ir_cell",
                            "parse_run_id": manifest.get("parse_run_id"),
                            "table_id": table_id,
                            "unit_id": unit.get("unit_id"),
                            "unit_hash": text_hash,
                            "structural_path": cell_path,
                            "page_no": int(native_table.get("logical_partition") or 1),
                            "page_semantics": "logical_partition",
                            "serialized_char_start": unit.get("serialized_char_start"),
                            "serialized_char_end": unit.get("serialized_char_end"),
                        },
                    }
                )
        table_cells = [cell for cell in cells if cell["table_id"] == table_id]
        header_paths = mineru_ir.assign_table_header_paths(table_cells)
        structure_status = str(native_table.get("structure_status") or "structured")
        page_no = int(native_table.get("logical_partition") or 1)
        page_order_index = int(native_table_unit.get("order_index") or table_index)
        tables.append(
            {
                "table_id": table_id,
                "page_no": page_no,
                "page_numbers": [page_no],
                "order_index": table_index,
                "page_order_index": page_order_index,
                "page_order_index_by_page": {page_no: page_order_index},
                "unit_kind": "table",
                "bbox": None,
                "caption": [],
                "footnote": [],
                "image_source": "",
                "html_hash": "",
                "text_hash": canonical_hash([cell["text_hash"] for cell in table_cells]),
                "structure_status": structure_status,
                "parser": str(packet.get("parser_backend") or "anydoc"),
                "source_block_ids": [],
                "structural_path": table_path,
                "header_rows_json": header_paths,
                "row_count": len(grid),
                "column_count": max((len(row or []) for row in grid), default=0),
                "table_kind": str(native_table.get("kind") or "data"),
                "table_asset_hash": canonical_hash(
                    {
                        "structural_path": table_path,
                        "structure_status": structure_status,
                        "header_rows_json": header_paths,
                        "grid": grid,
                        "cells": [
                            {
                                "text_hash": cell["text_hash"],
                                "rowspan": cell["rowspan"],
                                "colspan": cell["colspan"],
                            }
                            for cell in table_cells
                        ],
                    }
                ),
            }
        )
    return tables, cells


def _blocks_from_source_packet(manifest: dict[str, Any], packet: dict[str, Any]) -> list[dict[str, Any]]:
    blocks: list[dict[str, Any]] = []
    role_hints = _header_footer_role_hints(packet.get("blocks") or [])
    # D4 rule 3: an unstructured parser has no per-item anchor, so the in-page
    # order is the block's position inside its own page, in packet order.
    page_cursor: dict[int, int] = {}
    for index, block in enumerate(packet.get("blocks") or [], start=1):
        text = _normalize_text(block.get("text") or "")
        if not text:
            continue
        page_no = int(block.get("page_no") or 0)
        raw_page_order = block.get("page_order_index")
        if isinstance(raw_page_order, int) and not isinstance(raw_page_order, bool):
            page_order_index = raw_page_order
            page_order_source = "source_packet"
        else:
            page_cursor[page_no] = page_cursor.get(page_no, 0) + 1
            page_order_index = page_cursor[page_no]
            page_order_source = "packet_page_position"
        blocks.append(
            {
                "block_id": str(block.get("block_id") or _stable_id("dblock", [manifest.get("source_file_sha256"), index, text])),
                "source_block_id": block.get("block_id"),
                "page_no": page_no,
                "order_index": index,
                "page_order_index": page_order_index,
                "page_order_source": page_order_source,
                "unit_kind": "block",
                "source_item_id": block.get("source_item_id") or block.get("block_id"),
                "bbox": block.get("bbox"),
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
                "page_order_index": (
                    int(table["page_order_index"])
                    if isinstance(table.get("page_order_index"), int)
                    and not isinstance(table.get("page_order_index"), bool)
                    else index
                ),
                "page_order_index_by_page": (
                    {
                        int(table["page_no"]): (
                            int(table["page_order_index"])
                            if isinstance(table.get("page_order_index"), int)
                            and not isinstance(table.get("page_order_index"), bool)
                            else index
                        )
                    }
                    if table.get("page_no")
                    else {}
                ),
                "unit_kind": "table",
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
                # A placeholder table *is* the block it was recognised from, so it
                # inherits that block's in-page anchor rather than inventing one.
                "page_order_index": block.get("page_order_index"),
                "page_order_index_by_page": (
                    {int(block["page_no"]): block.get("page_order_index")}
                    if block.get("page_no")
                    else {}
                ),
                "unit_kind": "table",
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
        owning_table = tables_by_id.get(table_id, {})
        row_page_no = page_numbers[0] if page_numbers else owning_table.get("page_no")
        # D4 rule 5: a row on a continued page keeps that page's table anchor, so
        # it interleaves with that page's body instead of the first page's.
        anchors_by_page = owning_table.get("page_order_index_by_page") or {}
        row_page_order_index = anchors_by_page.get(
            int(row_page_no) if isinstance(row_page_no, int) and not isinstance(row_page_no, bool) else None,
            owning_table.get("page_order_index"),
        )
        row = {
            "row_id": row_id,
            "table_id": table_id,
            "row_index": row_index,
            "page_no": row_page_no,
            "page_order_index": row_page_order_index,
            "unit_kind": "table_row",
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
    page_semantics = str(document_ir.get("page_semantics") or "physical_page")
    for block in blocks:
        source_ref = dict(block.get("source_ref") or {})
        if source_ref:
            source_ref["document_ir_hash"] = document_ir.get("ir_hash")
            source_ref["page_semantics"] = page_semantics
            block["source_ref"] = source_ref
        block["page_semantics"] = page_semantics
    for figure in document_ir.get("figures") or []:
        source_ref = {
            "source_type": "document_figure",
            "parse_run_id": document_ir.get("parse_run_id"),
            "figure_id": figure.get("figure_id"),
            "page_no": figure.get("page_no"),
            "bbox": figure.get("bbox"),
            "graph_hash": figure.get("graph_hash") or "",
        }
        blocks.append(
            {
                "block_id": "fblock_" + str(figure.get("figure_id") or "").split("_", 1)[-1],
                "source_block_id": figure.get("source_block_id"),
                "page_no": figure.get("page_no"),
                "page_order_index": figure.get("page_order_index"),
                "order_index": 3_000_000 + len(blocks),
                "block_kind": "figure",
                "role_hint": "figure_candidate",
                "locator": f"figure:{figure.get('figure_id')}",
                "text": "",
                "text_hash": sha256_uri(""),
                "block_hash": canonical_hash(source_ref),
                "source_ref": source_ref,
            }
        )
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
            "page_semantics": page_semantics,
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
        "page_semantics": page_semantics,
        "blocks": blocks,
    }
