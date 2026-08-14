from __future__ import annotations

import hashlib
from typing import Any

from app.parsing.native_document_packet import sha256_uri
from app.services.document_distillation_scope import canonical_hash
from app.services.document_structure_contract import GRAPH_REVIEWABLE_STATUSES
from app.services.grounded_extraction.schemas import SourceLocator, SourceUnit


def _stable_unit_id(prefix: str, parts: list[Any]) -> str:
    digest = hashlib.sha256(canonical_hash(parts).encode("utf-8")).hexdigest()[:24]
    return f"{prefix}_{digest}"


def _document_ir_structural_path(value: Any, *, collection: str, index: int) -> str:
    """Return a stable absolute path for both native and legacy Document IR.

    Native-document IR already carries JSON-pointer-like paths. Older PDF IR
    does not, so the runtime evidence packet must derive one from the canonical
    collection position instead of rejecting the source after ingest.
    """
    candidate = str(value or "").strip()
    return candidate if candidate.startswith("/") else f"/{collection}/{index}"


def build_case_source_units(state: dict[str, Any]) -> list[SourceUnit]:
    run_id = str(state.get("run_id") or "")
    case_id = str(state.get("case_id") or "")
    file_id = str(state.get("file_id") or state.get("source_file_id") or "") or None
    units: list[SourceUnit] = []
    for page in state.get("parsed_pages") or []:
        if not isinstance(page, dict):
            continue
        text = str(page.get("text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        page_no = int(page.get("page_no") or 0)
        if not text or page_no <= 0:
            continue
        text_hash = sha256_uri(text)
        file_sha_by_id = {
            str(item.get("file_id") or item.get("source_file_id") or ""): str(item.get("file_sha256") or "")
            for item in state.get("files") or []
            if isinstance(item, dict)
        }
        page_file_id = str(page.get("file_id") or file_id or "") or None
        source_version = str(
            page.get("source_hash")
            or file_sha_by_id.get(str(page_file_id or ""))
            or state.get("source_file_sha256")
            or text_hash
        )
        unit_id = _stable_unit_id("case_page", [case_id, run_id, page_no, text_hash])
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=text,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="case_page",
                    source_id=case_id or run_id,
                    source_version=source_version,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=page_no,
                    page_semantics="physical_page",
                    file_id=page_file_id,
                    run_id=run_id,
                    case_id=case_id or None,
                ),
            )
        )
    patient_context = state.get("patient_context") if isinstance(state.get("patient_context"), dict) else {}
    manual_note = str(patient_context.get("manual_notes") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if manual_note:
        text_hash = sha256_uri(manual_note)
        case_version = str(state.get("case_version") or state.get("source_file_sha256") or "current")
        unit_id = _stable_unit_id("case_note", [case_id, case_version, text_hash])
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=manual_note,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="case_manual_note",
                    source_id=case_id or run_id,
                    source_version=case_version,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=None,
                    page_semantics="manual_note",
                    run_id=run_id,
                    case_id=case_id or None,
                ),
            )
        )
    return units


def build_document_ir_source_units(
    document_ir: dict[str, Any],
    *,
    structure_reviews: dict[str, dict[str, Any]] | None = None,
) -> list[SourceUnit]:
    source_id = str(document_ir.get("source_id") or "")
    parse_run_id = str(document_ir.get("parse_run_id") or "")
    ir_hash = str(document_ir.get("ir_hash") or "")
    page_semantics = str(document_ir.get("page_semantics") or "physical_page")
    units: list[SourceUnit] = []
    for block_index, block in enumerate(document_ir.get("blocks") or []):
        if not isinstance(block, dict):
            continue
        block_kind = str(block.get("block_kind") or "").strip().lower()
        if block_kind.startswith("table_") or block_kind in {
            "table", "figure", "image", "chart", "flowchart", "diagram"
        }:
            # Table relations are emitted only by the complete matrix unit
            # below; visual relations require an accepted graph. Isolated row,
            # cell or OCR figure text is not an extraction-safe source unit.
            continue
        text = str(block.get("text") or "")
        if not text:
            continue
        text_hash = str(block.get("text_hash") or sha256_uri(text))
        unit_id = str(block.get("block_id") or _stable_unit_id("dblock", [ir_hash, text_hash]))
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=text,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="document_ir_block",
                    source_id=source_id,
                    source_version=ir_hash,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=block.get("page_no"),
                    page_semantics="logical_partition" if page_semantics == "logical_partition" else "physical_page",
                    structural_path=_document_ir_structural_path(
                        block.get("structural_path"),
                        collection="blocks",
                        index=block_index,
                    ),
                    parse_run_id=parse_run_id or None,
                    document_ir_hash=ir_hash or None,
                ),
            )
        )
    for table_index, table in enumerate(document_ir.get("tables") or []):
        if not isinstance(table, dict) or str(table.get("matrix_status") or "") != "matrix_safe":
            continue
        slots = [slot for slot in table.get("slot_map") or [] if isinstance(slot, dict)]
        if not slots:
            continue
        caption = "；".join(str(value).strip() for value in table.get("caption") or [] if str(value).strip())
        rows: dict[int, list[str]] = {}
        origins = {
            str(slot.get("origin_cell_id") or ""): slot
            for slot in slots
            if str(slot.get("slot_kind") or "") == "origin" and str(slot.get("origin_cell_id") or "")
        }
        for slot in slots:
            row = int(slot.get("row_index") or 0)
            column = int(slot.get("column_index") or 0)
            if row <= 0 or column <= 0:
                continue
            state = str(slot.get("cell_value_state") or "parse_unknown")
            if state == "parse_unknown":
                # A matrix-safe table cannot contain this state.  Re-check here
                # so a forged status cannot enter extraction.
                rows = {}
                break
            if state == "source_blank":
                value = "[源表为空/未标示]"
            elif state == "merged_inherited":
                origin = origins.get(str(slot.get("origin_cell_id") or ""))
                if not origin or str(origin.get("cell_value_state") or "") not in {"source_value", "source_blank"}:
                    rows = {}
                    break
                origin_value = (
                    "[源表为空/未标示]"
                    if str(origin.get("cell_value_state") or "") == "source_blank"
                    else str(origin.get("text") or "")
                )
                value = f"{origin_value} [合并自 {origin.get('slot_id')}]"
            else:
                value = str(slot.get("text") or "")
            rows.setdefault(row, []).append(f"C{column}={value}")
        if not rows:
            continue
        text = (f"表题：{caption}\n" if caption else "") + "\n".join(
            f"R{row}: " + "；".join(values) for row, values in sorted(rows.items())
        )
        footnote = "；".join(str(value).strip() for value in table.get("footnote") or [] if str(value).strip())
        if footnote:
            text += f"\n表注：{footnote}"
        text_hash = sha256_uri(text)
        unit_id = _stable_unit_id(
            "dtable_matrix",
            [parse_run_id, table.get("table_id"), table.get("slot_map_hash"), text_hash],
        )
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=text,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="document_ir_table_matrix",
                    source_id=source_id,
                    source_version=ir_hash,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=table.get("page_no"),
                    page_semantics="logical_partition" if page_semantics == "logical_partition" else "physical_page",
                    structural_path=f"/tables/{table_index}/slot_map",
                    parse_run_id=parse_run_id or None,
                    document_ir_hash=ir_hash or None,
                ),
            )
        )
    reviews = structure_reviews or {}
    nodes_by_figure: dict[str, list[dict[str, Any]]] = {}
    edges_by_figure: dict[str, list[dict[str, Any]]] = {}
    for node in document_ir.get("figure_nodes") or []:
        if isinstance(node, dict):
            nodes_by_figure.setdefault(str(node.get("figure_id") or ""), []).append(node)
    for edge in document_ir.get("figure_edges") or []:
        if isinstance(edge, dict):
            edges_by_figure.setdefault(str(edge.get("figure_id") or ""), []).append(edge)
    for figure_index, figure in enumerate(document_ir.get("figures") or []):
        if not isinstance(figure, dict):
            continue
        figure_id = str(figure.get("figure_id") or "")
        graph_hash = str(figure.get("graph_hash") or "")
        review = reviews.get(figure_id) if isinstance(reviews.get(figure_id), dict) else {}
        if (
            str(figure.get("graph_extraction_status") or "") not in GRAPH_REVIEWABLE_STATUSES
            or not graph_hash
            or str(review.get("decision") or "") != "accepted"
            or str(review.get("graph_hash") or "") != graph_hash
        ):
            continue
        nodes = {str(node.get("node_id") or ""): node for node in nodes_by_figure.get(figure_id, [])}
        edge_lines: list[str] = []
        for edge in edges_by_figure.get(figure_id, []):
            source = nodes.get(str(edge.get("from_node_id") or ""))
            target = nodes.get(str(edge.get("to_node_id") or ""))
            if not source or not target:
                edge_lines = []
                break
            condition = str(edge.get("condition_label") or "").strip()
            arrow = f"--[{condition}]-->" if condition else "-->"
            edge_lines.append(
                f"{edge.get('edge_id')}: {source.get('text') or source.get('node_id')} {arrow} {target.get('text') or target.get('node_id')}"
            )
        if not edge_lines:
            continue
        text = "已审核流程图：\n" + "\n".join(edge_lines)
        text_hash = sha256_uri(text)
        unit_id = _stable_unit_id("dflow_graph", [parse_run_id, figure_id, graph_hash, text_hash])
        units.append(
            SourceUnit(
                unit_id=unit_id,
                text=text,
                text_hash=text_hash,
                locator=SourceLocator(
                    locator_space="document_ir_flow_graph",
                    source_id=source_id,
                    source_version=ir_hash,
                    unit_id=unit_id,
                    source_text_hash=text_hash,
                    page_no=figure.get("page_no"),
                    page_semantics="logical_partition" if page_semantics == "logical_partition" else "physical_page",
                    structural_path=f"/figures/{figure_index}/graph/{graph_hash}",
                    parse_run_id=parse_run_id or None,
                    document_ir_hash=ir_hash or None,
                ),
            )
        )
    return units
