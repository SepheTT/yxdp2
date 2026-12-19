"""Deterministic structural contracts for canonical document IR.

This module deliberately contains no model calls.  It turns parser-emitted
table cells into an auditable matrix read model and validates graph-shaped
figure payloads.  A missing fact is represented as ``parse_unknown`` rather
than being guessed from neighbouring text.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any

from app.services.document_distillation_scope import canonical_hash, sha256_uri

FIGURE_TEXT_POLICY = "source-qa-figure-text/v1"
FIGURE_TEXT_KIND = "figure_node_text"
# Figure node text is searched with its figure's caption (search text only, never evidence).
FIGURE_CAPTION_POLICY = "figure_caption_context/v1"


def page_order_at(unit: dict, page_no: int | None) -> int | None:
    """Read a structure's physical page slot, falling back to its shared anchor."""
    positions = unit.get("page_order_index_by_page") or {}
    slot = positions.get(page_no, positions.get(str(page_no)))
    return slot if slot is not None else unit.get("page_order_index")


def figure_text_binding(ir: dict, figure: dict, node: dict) -> dict | None:
    """Bind recognized text to its exact image region, never accept graph edges.

    The repository verifies the enclosing immutable IR. This narrower receipt
    is recomputed on projection replay and every canonical read.
    Document IR uses source_id; source_document_id belongs to repository envelopes.
    """
    def hash_value(value):
        return isinstance(value, str) and bool(re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", value))

    def bbox(value):
        return (isinstance(value, list) and len(value) == 4
                and all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1000 for v in value)
                and value[0] < value[2] and value[1] < value[3])

    receipt = figure.get("extractor_receipt") or {}
    crop = figure.get("crop_transform") or {}
    text = node.get("text")
    if (not isinstance(receipt, dict) or not isinstance(crop, dict)
            or figure.get("graph_extraction_status") not in GRAPH_REVIEWABLE_STATUSES
            or figure.get("graph_review_status") not in {GRAPH_UNREVIEWED, GRAPH_ACCEPTED}
            or not ir.get("source_id") or not ir.get("parse_run_id")
            or figure.get("parse_run_id") != ir["parse_run_id"]
            or not hash_value(ir.get("ir_hash")) or not hash_value(ir.get("source_file_sha256"))
            or type(figure.get("page_no")) is not int or figure["page_no"] < 1
            or not figure.get("figure_id") or node.get("figure_id") != figure["figure_id"]
            or not node.get("node_id") or not isinstance(text, str) or not text.strip()
            or node.get("text_hash") != sha256_uri(text)
            or not bbox(figure.get("bbox")) or not bbox(node.get("bbox"))
            or figure.get("bbox_space") != "mineru_normalized_1000"
            or crop.get("node_bbox_space") != "crop_normalized_1000"
            or crop.get("source_bbox") != figure["bbox"] or not bbox(crop.get("effective_bbox"))
            or not hash_value(figure.get("asset_hash"))
            or receipt.get("contract_version") != "document_visual_structure/v1"
            or receipt.get("activation_mode") != "active"
            or receipt.get("asset_hash") != figure["asset_hash"]
            or receipt.get("crop_transform") != crop
            or (node.get("text_status") in {"damaged", "rejected", "unreadable"})
            or sum(f.get("figure_id") == figure["figure_id"] for f in ir.get("figures", [])) != 1
            or sum(n.get("node_id") == node["node_id"] for n in ir.get("figure_nodes", [])) != 1):
        return None
    return copy.deepcopy({"contract_version": FIGURE_TEXT_POLICY, "status": "ocr_accepted",
        "reason": "visual_node_source_bound", "origin": "program_recognized",
        "human_review": "unreviewed", "text_layer_verified": False,
        "document_id": ir["source_id"], "parse_run_id": ir["parse_run_id"],
        "document_ir_hash": ir["ir_hash"], "source_file_sha256": ir["source_file_sha256"],
        "figure_id": figure["figure_id"], "node_id": node["node_id"], "page_no": figure["page_no"],
        "figure_bbox": figure["bbox"], "node_bbox": node["bbox"], "crop_transform": crop,
        "asset_hash": figure["asset_hash"], "node_text_hash": node["text_hash"], "node_text_length": len(text),
        "extractor_receipt_hash": canonical_hash(receipt)})


def figure_text_from_ref(ir: dict, ref: dict) -> str:
    """Reconstruct only the cited node range; malformed bindings fail closed."""
    figure = next((f for f in ir.get("figures", []) if f.get("figure_id") == ref.get("figure_id")), {})
    node = next((n for n in ir.get("figure_nodes", []) if n.get("node_id") == ref.get("node_id")), {})
    binding = figure_text_binding(ir, figure, node)
    if (not binding or ref.get("unit_kind") != FIGURE_TEXT_KIND
            or ref.get("figure_text_policy") != FIGURE_TEXT_POLICY or ref.get("text_only") is not True
            or ref.get("source_boundary_receipt") != binding or ref.get("page_no") != binding["page_no"]):
        raise ValueError("figure_text_binding_invalid")
    text = node["text"]
    start, end = ref.get("char_start"), ref.get("char_end")
    index, count = ref.get("window_index"), ref.get("window_count")
    if (type(start) is not int or type(end) is not int or not 0 <= start < end <= len(text)
            or type(index) is not int or type(count) is not int or not 1 <= index <= count
            or (count == 1 and (start != 0 or end != len(text)))):
        raise ValueError("figure_text_range_invalid")
    from app.services.document_retrieval_projection_service import source_unit_token_windows
    policy = ref.get("window_policy") or {}
    max_tokens, overlap = policy.get("max_tokens"), policy.get("overlap_tokens")
    if (type(max_tokens) is not int or type(overlap) is not int
            or not 1 <= max_tokens <= 4096 or not 0 <= overlap < max_tokens):
        raise ValueError("figure_text_window_policy_invalid")
    windows = source_unit_token_windows(text, max_tokens=max_tokens, overlap_tokens=overlap)
    if count != len(windows) or any(ref.get(k) != windows[index - 1][k]
                                  for k in ("char_start", "char_end", "window_index", "window_count")):
        raise ValueError("figure_text_range_invalid")
    return text[start:end]


TABLE_MATRIX_SAFE = "matrix_safe"
TABLE_MATRIX_LIMITED = "available_with_limits"
TABLE_MATRIX_UNTRUSTED = "untrusted"
TABLE_MATRIX_STATUSES = frozenset({TABLE_MATRIX_SAFE, TABLE_MATRIX_LIMITED, TABLE_MATRIX_UNTRUSTED})

CELL_SOURCE_VALUE = "source_value"
CELL_SOURCE_BLANK = "source_blank"
CELL_MERGED_INHERITED = "merged_inherited"
CELL_PARSE_UNKNOWN = "parse_unknown"
CELL_VALUE_STATES = frozenset(
    {CELL_SOURCE_VALUE, CELL_SOURCE_BLANK, CELL_MERGED_INHERITED, CELL_PARSE_UNKNOWN}
)

GRAPH_STRUCTURED = "structured"
GRAPH_NEEDS_REVIEW = "needs_human_review"
GRAPH_UNSUPPORTED = "unsupported"
GRAPH_PARSE_FAILED = "parse_failed"
GRAPH_EXTRACTION_STATUSES = frozenset(
    {GRAPH_STRUCTURED, GRAPH_NEEDS_REVIEW, GRAPH_UNSUPPORTED, GRAPH_PARSE_FAILED}
)
GRAPH_REVIEWABLE_STATUSES = frozenset({GRAPH_STRUCTURED, GRAPH_NEEDS_REVIEW})
GRAPH_UNREVIEWED = "unreviewed"
GRAPH_ACCEPTED = "accepted"
GRAPH_REJECTED = "rejected"
GRAPH_REVIEW_STATUSES = frozenset({GRAPH_UNREVIEWED, GRAPH_ACCEPTED, GRAPH_REJECTED})


def _positive_int(value: Any) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _slot_id(table_id: str, row_index: int, column_index: int) -> str:
    return "tslot_" + canonical_hash([str(table_id), int(row_index), int(column_index)])[7:31]


def expand_table_slot_map(
    table: dict[str, Any],
    cells: list[dict[str, Any]],
) -> dict[str, Any]:
    """Expand origin cells/spans to every declared matrix coordinate.

    The returned slots are a deterministic read model.  Only explicit v3 cell
    value states can make a table matrix-safe.  Legacy rows, missing cells,
    overlapping spans and unknown coordinates remain visible but fail closed.
    """
    table_id = str(table.get("table_id") or "")
    row_count = _positive_int(table.get("row_count"))
    column_count = _positive_int(table.get("column_count"))
    by_coordinate: dict[tuple[int, int], dict[str, Any]] = {}
    unknown_reasons: set[str] = set()
    table_cells = [cell for cell in cells if str(cell.get("table_id") or "") == table_id]

    for cell in table_cells:
        row = _positive_int(cell.get("row_index"))
        column = _positive_int(cell.get("column_index"))
        rowspan = max(1, _positive_int(cell.get("rowspan")) or 1)
        colspan = max(1, _positive_int(cell.get("colspan")) or 1)
        if not row or not column:
            unknown_reasons.add("cell_coordinate_invalid")
            continue
        row_count = max(row_count, row + rowspan - 1)
        column_count = max(column_count, column + colspan - 1)
        state = str(cell.get("cell_value_state") or "").strip()
        if state not in {CELL_SOURCE_VALUE, CELL_SOURCE_BLANK}:
            origin_state = CELL_PARSE_UNKNOWN
            unknown_reasons.add("cell_value_state_missing")
        else:
            origin_state = state
        origin_id = str(cell.get("cell_id") or "")
        for row_offset in range(rowspan):
            for column_offset in range(colspan):
                coordinate = (row + row_offset, column + column_offset)
                if coordinate in by_coordinate:
                    unknown_reasons.add("span_overlap")
                    existing = by_coordinate[coordinate]
                    existing.update(
                        {
                            "slot_kind": "ambiguous",
                            "cell_value_state": CELL_PARSE_UNKNOWN,
                            "text": "",
                            "cell_id": None,
                            "origin_cell_id": None,
                        }
                    )
                    continue
                inherited = row_offset != 0 or column_offset != 0
                by_coordinate[coordinate] = {
                    "slot_id": _slot_id(table_id, *coordinate),
                    "table_id": table_id,
                    "row_index": coordinate[0],
                    "column_index": coordinate[1],
                    "cell_id": origin_id,
                    "origin_cell_id": origin_id,
                    "slot_kind": "merged_inherited" if inherited else "origin",
                    "cell_value_state": CELL_MERGED_INHERITED if inherited else origin_state,
                    "text": "" if inherited else str(cell.get("text") or ""),
                    "header_path_json": list(cell.get("header_path_json") or []),
                    "rowspan": rowspan,
                    "colspan": colspan,
                }

    if not row_count or not column_count:
        matrix_status = TABLE_MATRIX_UNTRUSTED
        unknown_reasons.add("matrix_dimensions_missing")
    else:
        for row in range(1, row_count + 1):
            for column in range(1, column_count + 1):
                if (row, column) not in by_coordinate:
                    by_coordinate[(row, column)] = {
                        "slot_id": _slot_id(table_id, row, column),
                        "table_id": table_id,
                        "row_index": row,
                        "column_index": column,
                        "cell_id": None,
                        "origin_cell_id": None,
                        "slot_kind": "missing",
                        "cell_value_state": CELL_PARSE_UNKNOWN,
                        "text": "",
                        "header_path_json": [],
                        "rowspan": 1,
                        "colspan": 1,
                    }
                    unknown_reasons.add("missing_slot")
        if str(table.get("structure_status") or "") != "structured":
            unknown_reasons.add("table_structure_untrusted")
        if str(table.get("matrix_source_version") or "") != "v3":
            # v1/v2 and PyMuPDF/native fallback rows never declared a
            # slot-complete source contract. Their null cell state cannot be
            # upgraded to source_blank during compatibility hydration.
            unknown_reasons.add("matrix_contract_legacy")
        if any(
            slot.get("cell_value_state") == CELL_PARSE_UNKNOWN
            for slot in by_coordinate.values()
        ):
            unknown_reasons.add("cell_value_unknown")
        # A complete slot map is a prerequisite for every structural claim. A
        # table with a parser warning, untrusted structure, or an overlapping
        # span remains displayable but must not be advertised as matrix-safe.
        matrix_status = (
            TABLE_MATRIX_SAFE
            if not unknown_reasons
            else TABLE_MATRIX_UNTRUSTED
            if {
                "matrix_contract_legacy",
                "cell_value_unknown",
                "missing_slot",
                "span_overlap",
                "table_structure_untrusted",
                "cell_coordinate_invalid",
            }
            & unknown_reasons
            else TABLE_MATRIX_LIMITED
        )

    slots = [by_coordinate[key] for key in sorted(by_coordinate)]
    slot_map_hash = canonical_hash(
        [
            {
                key: slot.get(key)
                for key in (
                    "slot_id",
                    "row_index",
                    "column_index",
                    "cell_id",
                    "origin_cell_id",
                    "slot_kind",
                    "cell_value_state",
                    "text",
                    "rowspan",
                    "colspan",
                )
            }
            for slot in slots
        ]
    )
    return {
        "row_count": row_count,
        "column_count": column_count,
        "matrix_status": matrix_status,
        "slot_map_hash": slot_map_hash,
        "unknown_reasons": sorted(unknown_reasons),
        "slots": slots,
    }


def apply_table_matrix_contract(table: dict[str, Any], cells: list[dict[str, Any]]) -> dict[str, Any]:
    """Mutate and return one IR table with the v3 matrix projection fields."""
    projection = expand_table_slot_map(table, cells)
    table.update(
        {
            "row_count": projection["row_count"],
            "column_count": projection["column_count"],
            "matrix_status": projection["matrix_status"],
            "slot_map_hash": projection["slot_map_hash"],
            "slot_map_unknown_reasons": projection["unknown_reasons"],
            "slot_map": projection["slots"],
        }
    )
    return table


def graph_qa_eligible(figure: dict[str, Any]) -> bool:
    """Only an exact accepted graph may enter structure-aware QA."""
    review = figure.get("structure_review") if isinstance(figure.get("structure_review"), dict) else {}
    figure_parse_run_id = str(figure.get("parse_run_id") or "").strip()
    review_parse_run_id = str(review.get("parse_run_id") or "").strip()
    parse_binding_valid = (
        figure_parse_run_id == review_parse_run_id
        if figure_parse_run_id or review_parse_run_id
        else True
    )
    return (
        str(figure.get("graph_extraction_status") or "") in GRAPH_REVIEWABLE_STATUSES
        and str(figure.get("graph_review_status") or "") == GRAPH_ACCEPTED
        and bool(str(figure.get("graph_hash") or ""))
        and str(review.get("graph_hash") or "") == str(figure.get("graph_hash") or "")
        and bool(str(review.get("reviewer_user_id") or ""))
        and parse_binding_valid
    )


def validate_figure_graph(
    figure: dict[str, Any],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate graph references without claiming visual correctness."""
    figure_id = str(figure.get("figure_id") or "")
    node_ids = {str(node.get("node_id") or "") for node in nodes if node.get("node_id")}
    edge_ids = {str(edge.get("edge_id") or "") for edge in edges if edge.get("edge_id")}
    errors: list[str] = []
    if not figure_id:
        errors.append("figure_id_missing")
    if len(node_ids) != len([node for node in nodes if node.get("node_id")]):
        errors.append("duplicate_node_id")
    if len(edge_ids) != len([edge for edge in edges if edge.get("edge_id")]):
        errors.append("duplicate_edge_id")
    for edge in edges:
        if str(edge.get("figure_id") or "") != figure_id:
            errors.append("edge_figure_mismatch")
        if str(edge.get("from_node_id") or "") not in node_ids:
            errors.append("edge_from_node_missing")
        if str(edge.get("to_node_id") or "") not in node_ids:
            errors.append("edge_to_node_missing")
        if not str(edge.get("edge_id") or ""):
            errors.append("edge_id_missing")
    if errors:
        return {"valid": False, "errors": sorted(set(errors)), "graph_hash": ""}
    graph_hash = canonical_hash(
        {
            "figure_id": figure_id,
            "nodes": nodes,
            "edges": edges,
        }
    )
    return {"valid": True, "errors": [], "graph_hash": graph_hash}


__all__ = [
    "CELL_MERGED_INHERITED",
    "CELL_PARSE_UNKNOWN",
    "CELL_SOURCE_BLANK",
    "CELL_SOURCE_VALUE",
    "GRAPH_ACCEPTED",
    "GRAPH_NEEDS_REVIEW",
    "GRAPH_PARSE_FAILED",
    "GRAPH_REJECTED",
    "GRAPH_REVIEWABLE_STATUSES",
    "GRAPH_STRUCTURED",
    "GRAPH_UNSUPPORTED",
    "TABLE_MATRIX_LIMITED",
    "TABLE_MATRIX_SAFE",
    "TABLE_MATRIX_UNTRUSTED",
    "apply_table_matrix_contract",
    "expand_table_slot_map",
    "graph_qa_eligible",
    "validate_figure_graph",
]
