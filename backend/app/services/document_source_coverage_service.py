from __future__ import annotations

import hashlib
from typing import Any, Iterable

from app.services.document_distillation_scope import canonical_hash, canonical_json


COVERAGE_LEDGER_SCHEMA_VERSION = "document_source_coverage/v1"
COVERAGE_STATUSES = {
    "pending",
    "extracted",
    "no_eligible_knowledge",
    "excluded_with_reason",
    "needs_human_review",
    "parse_failed",
}
TERMINAL_NONBLOCKING_STATUSES = {"extracted", "no_eligible_knowledge", "excluded_with_reason"}
MUTABLE_COVERAGE_FIELDS = (
    "coverage_status",
    "reason",
    "reviewed_by",
    "reviewed_at",
    "candidate_item_ids_json",
    "spot_check_decision",
    "value_tier_override",
)
_VISUAL_BLOCK_KINDS = {"figure", "image", "chart", "flowchart", "diagram"}


class CoverageStateConflict(ValueError):
    pass


def _coverage_unit_id(parse_run_id: str, unit_type: str, source_ref: dict[str, Any]) -> str:
    value = canonical_json([parse_run_id, unit_type, source_ref])
    return "coverage_unit_" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def table_footnote_id(table_id: str, footnote_index: int, text: str) -> str:
    value = canonical_json([table_id, footnote_index, text])
    return "dfootnote_" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def table_caption_id(table_id: str, caption_index: int, text: str) -> str:
    value = canonical_json([table_id, caption_index, text])
    return "dcaption_" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:24]


def coverage_state_hash(units: Iterable[dict[str, Any]]) -> str:
    normalized = [
        {
            "coverage_unit_id": str(unit.get("coverage_unit_id") or ""),
            **{field: unit.get(field) for field in MUTABLE_COVERAGE_FIELDS},
        }
        for unit in sorted(units, key=lambda value: str(value.get("coverage_unit_id") or ""))
    ]
    return canonical_hash(normalized)


def build_source_coverage_ledger(document_ir: dict[str, Any]) -> dict[str, Any]:
    parse_run_id = str(document_ir.get("parse_run_id") or "")
    units: list[dict[str, Any]] = []
    tables_by_id = {str(table["table_id"]): table for table in document_ir.get("tables") or []}
    for block in document_ir.get("blocks") or []:
        role_hint = str(block.get("role_hint") or "body")
        block_kind = str(block.get("block_kind") or "").lower()
        if block_kind in _VISUAL_BLOCK_KINDS:
            status = "excluded_with_reason"
            reason = "visual_unit_covered_by_figure_unit"
        elif role_hint == "unmapped_source_text":
            status = "needs_human_review"
            reason = "structured_page_text_unmapped"
        else:
            status = "excluded_with_reason" if role_hint in {"header", "footer"} else "pending"
            reason = "repeated_page_margin" if status == "excluded_with_reason" else ""
        source_ref = {
            "source_type": "document_block",
            "parse_run_id": parse_run_id,
            "block_id": block.get("block_id"),
            "page_no": block.get("page_no"),
            "locator": block.get("locator"),
        }
        units.append(_new_unit(parse_run_id, "block", source_ref, status=status, reason=reason))
    for table in document_ir.get("tables") or []:
        blocked = table.get("structure_status") in {"needs_human_review", "parse_failed", "placeholder"}
        status = "parse_failed" if table.get("structure_status") == "parse_failed" else "needs_human_review" if blocked else "pending"
        source_ref = {
            "source_type": "document_table",
            "parse_run_id": parse_run_id,
            "table_id": table.get("table_id"),
            "page_no": table.get("page_no"),
            "page_numbers": table.get("page_numbers") or ([table.get("page_no")] if table.get("page_no") else []),
            "bbox": table.get("bbox"),
            "caption": table.get("caption") or [],
            "footnote": table.get("footnote") or [],
            "coverage_derivation_policy": "structure_blocked" if blocked else "child_units",
        }
        units.append(
            _new_unit(
                parse_run_id,
                "table",
                source_ref,
                status=status,
                reason="table_structure_unproven" if blocked else "",
                value_tier_override="high",
            )
        )
        for caption_index, caption_text in enumerate(table.get("caption") or [], start=1):
            normalized_caption = str(caption_text or "").strip()
            if not normalized_caption:
                continue
            caption_ref = {
                "source_type": "document_table_caption",
                "parse_run_id": parse_run_id,
                "table_id": table.get("table_id"),
                "caption_id": table_caption_id(str(table.get("table_id") or ""), caption_index, normalized_caption),
                "caption_index": caption_index,
                "page_no": table.get("page_no"),
                "page_numbers": table.get("page_numbers") or [],
                "bbox": table.get("bbox"),
                "text_hash": canonical_hash(normalized_caption),
            }
            units.append(
                _new_unit(
                    parse_run_id,
                    "table_caption",
                    caption_ref,
                    status=status,
                    reason="table_structure_unproven" if blocked else "",
                    value_tier_override="high",
                )
            )
        for footnote_index, footnote_text in enumerate(table.get("footnote") or [], start=1):
            normalized_footnote = str(footnote_text or "").strip()
            if not normalized_footnote:
                continue
            footnote_ref = {
                "source_type": "document_table_footnote",
                "parse_run_id": parse_run_id,
                "table_id": table.get("table_id"),
                "footnote_id": table_footnote_id(str(table.get("table_id") or ""), footnote_index, normalized_footnote),
                "footnote_index": footnote_index,
                "page_no": table.get("page_no"),
                "page_numbers": table.get("page_numbers") or [],
                "bbox": table.get("bbox"),
                "text_hash": canonical_hash(normalized_footnote),
            }
            units.append(
                _new_unit(
                    parse_run_id,
                    "table_footnote",
                    footnote_ref,
                    status=status,
                    reason="table_structure_unproven" if blocked else "",
                    value_tier_override="high",
                )
            )
    rows_by_id = {str(row["row_id"]): row for row in document_ir.get("table_rows") or []}
    for row in rows_by_id.values():
        table = tables_by_id.get(str(row.get("table_id") or ""), {})
        blocked = table.get("structure_status") != "structured"
        source_ref = {
            "source_type": "document_table_row",
            "parse_run_id": parse_run_id,
            "table_id": row.get("table_id"),
            "row_id": row.get("row_id"),
            "row_index": row.get("row_index"),
            "cell_ids": row.get("cell_ids") or [],
            "page_no": row.get("page_no"),
            "locator": row.get("locator"),
        }
        units.append(
            _new_unit(
                parse_run_id,
                "table_row",
                source_ref,
                status="needs_human_review" if blocked else "pending",
                reason="table_structure_unproven" if blocked else "",
                value_tier_override="high",
            )
        )
    for cell in document_ir.get("table_cells") or []:
        table = tables_by_id.get(str(cell.get("table_id") or ""), {})
        blocked = table.get("structure_status") != "structured"
        source_ref = {
            "source_type": "document_table_cell",
            "parse_run_id": parse_run_id,
            "table_id": cell.get("table_id"),
            "row_id": cell.get("row_id"),
            "cell_ids": [cell.get("cell_id")],
            "page_no": cell.get("page_no"),
            "bbox": cell.get("bbox"),
            "locator": cell.get("locator"),
        }
        units.append(
            _new_unit(
                parse_run_id,
                "table_cell",
                source_ref,
                status="needs_human_review" if blocked else "pending",
                reason="table_structure_unproven" if blocked else "",
                value_tier_override="high",
            )
        )
    for figure in document_ir.get("figures") or []:
        graph_status = str(figure.get("graph_extraction_status") or "unsupported")
        # Figure structure has its own exact review/QA lifecycle.  It remains
        # visible as a source limitation but must not become a second,
        # impossible-to-complete distillation publishing gate.
        status = "excluded_with_reason"
        reason = (
            "figure_requires_separate_structure_review"
            if graph_status in {"structured", "needs_human_review"}
            else "visual_structure_route_unavailable"
            if graph_status == "unsupported"
            else "visual_structure_parse_failed"
        )
        source_ref = {
            "source_type": "document_figure",
            "parse_run_id": parse_run_id,
            "figure_id": figure.get("figure_id"),
            "page_no": figure.get("page_no"),
            "bbox": figure.get("bbox"),
            "graph_hash": figure.get("graph_hash") or "",
            "graph_extraction_status": graph_status,
            "coverage_derivation_policy": "separate_structure_review",
        }
        units.append(_new_unit(parse_run_id, "figure", source_ref, status=status, reason=reason, value_tier_override="high"))
    ledger = {
        "schema_version": COVERAGE_LEDGER_SCHEMA_VERSION,
        "parse_run_id": parse_run_id,
        "document_ir_hash": document_ir.get("ir_hash"),
        "units": units,
    }
    return _with_report_and_hash(ledger)


def _new_unit(
    parse_run_id: str,
    unit_type: str,
    source_ref: dict[str, Any],
    *,
    status: str,
    reason: str,
    value_tier_override: str | None = None,
) -> dict[str, Any]:
    return {
        "coverage_unit_id": _coverage_unit_id(parse_run_id, unit_type, source_ref),
        "unit_type": unit_type,
        "source_ref": source_ref,
        "coverage_status": status,
        "reason": reason,
        "reviewed_by": None,
        "reviewed_at": None,
        "candidate_item_ids_json": [],
        "spot_check_decision": None,
        "value_tier_override": value_tier_override,
    }


def _with_report_and_hash(ledger: dict[str, Any]) -> dict[str, Any]:
    units = list(ledger.get("units") or [])
    counts = {status: sum(1 for unit in units if unit.get("coverage_status") == status) for status in sorted(COVERAGE_STATUSES)}
    blocking = counts["pending"] + counts["needs_human_review"] + counts["parse_failed"]
    ledger["metrics"] = {
        "total_unit_count": len(units),
        "block_unit_count": sum(1 for unit in units if unit.get("unit_type") == "block"),
        "table_unit_count": sum(1 for unit in units if unit.get("unit_type") == "table"),
        "table_caption_unit_count": sum(1 for unit in units if unit.get("unit_type") == "table_caption"),
        "table_row_unit_count": sum(1 for unit in units if unit.get("unit_type") == "table_row"),
        "table_cell_unit_count": sum(1 for unit in units if unit.get("unit_type") == "table_cell"),
        "table_footnote_unit_count": sum(1 for unit in units if unit.get("unit_type") == "table_footnote"),
        "blocking_unit_count": blocking,
        **{f"{status}_count": count for status, count in counts.items()},
    }
    ledger["coverage_complete"] = bool(units) and blocking == 0
    ledger["coverage_state_hash"] = coverage_state_hash(units)
    return ledger


def finalize_coverage_ledger(ledger: dict[str, Any]) -> dict[str, Any]:
    """Recompute derived coverage metrics and the live optimistic-lock hash."""
    return _with_report_and_hash(ledger)


def apply_coverage_updates(
    ledger: dict[str, Any],
    updates: Iterable[dict[str, Any]],
    *,
    expected_coverage_state_hash: str,
    reviewer_user_id: str,
    reviewed_at: str,
) -> dict[str, Any]:
    computed_current_hash = coverage_state_hash(ledger.get("units") or [])
    supplied_current_hash = str(ledger.get("coverage_state_hash") or "")
    if supplied_current_hash and supplied_current_hash != computed_current_hash:
        raise CoverageStateConflict("coverage_state_hash_mismatch")
    if expected_coverage_state_hash != computed_current_hash:
        raise CoverageStateConflict("coverage_state_conflict")
    by_id = {str(unit["coverage_unit_id"]): dict(unit) for unit in ledger.get("units") or []}
    manual_decision_fields = {
        "coverage_status",
        "reason",
        "candidate_item_ids_json",
        "spot_check_decision",
    }
    preserve_table_unit_ids: set[str] = set()
    for update in updates:
        unit_id = str(update.get("coverage_unit_id") or "")
        unit = by_id.get(unit_id)
        if unit is None:
            raise ValueError("coverage_unit_not_found")
        status = str(update.get("coverage_status") or unit.get("coverage_status") or "")
        if status not in COVERAGE_STATUSES:
            raise ValueError("coverage_status_invalid")
        reason = str(update.get("reason") if "reason" in update else unit.get("reason") or "").strip()
        if status in {"excluded_with_reason", "needs_human_review", "parse_failed"} and not reason:
            raise ValueError("coverage_reason_required")
        candidate_source = update.get("candidate_item_ids_json", unit.get("candidate_item_ids_json") or [])
        if "coverage_status" in update and status != "extracted" and "candidate_item_ids_json" not in update:
            candidate_source = []
        candidate_item_ids = sorted(
            {
                str(value)
                for value in candidate_source
                if str(value)
            }
        )
        if status == "extracted" and not candidate_item_ids:
            raise ValueError("coverage_candidate_item_required")
        manual_decision = any(field in update for field in manual_decision_fields)
        unit.update(
            {
                "coverage_status": status,
                "reason": reason,
                "reviewed_by": reviewer_user_id if manual_decision else unit.get("reviewed_by"),
                "reviewed_at": reviewed_at if manual_decision else unit.get("reviewed_at"),
                "candidate_item_ids_json": candidate_item_ids,
                "spot_check_decision": update.get("spot_check_decision", unit.get("spot_check_decision")),
                "value_tier_override": update.get("value_tier_override", unit.get("value_tier_override")),
            }
        )
        if unit.get("unit_type") == "table" and (
            "coverage_status" in update or "reason" in update
        ):
            preserve_table_unit_ids.add(unit_id)
    force_derive_table_unit_ids = {
        unit_id
        for unit_id, unit in by_id.items()
        if unit.get("unit_type") == "table"
        and unit.get("spot_check_decision") == "confirmed"
        and unit_id not in preserve_table_unit_ids
    }
    updated = {key: value for key, value in ledger.items() if key not in {"metrics", "coverage_complete", "coverage_state_hash"}}
    updated["units"] = _derive_table_parent_states(
        [by_id[key] for key in sorted(by_id)],
        preserve_table_unit_ids=preserve_table_unit_ids,
        force_derive_table_unit_ids=force_derive_table_unit_ids,
    )
    return _with_report_and_hash(updated)


def backfill_extracted_units(ledger: dict[str, Any], items: Iterable[dict[str, Any]]) -> dict[str, Any]:
    item_refs: list[tuple[str, dict[str, Any]]] = []
    for item in items:
        item_id = str(item.get("item_id") or "")
        for ref in item.get("source_refs") or []:
            if isinstance(ref, dict):
                item_refs.append((item_id, ref))
    units = []
    for original in ledger.get("units") or []:
        unit = dict(original)
        if unit.get("reviewed_by") or unit.get("reviewed_at"):
            units.append(unit)
            continue
        source_ref = unit.get("source_ref") if isinstance(unit.get("source_ref"), dict) else {}
        matched = sorted({item_id for item_id, ref in item_refs if item_id and _source_ref_matches(source_ref, ref)})
        if matched:
            unit["coverage_status"] = "extracted"
            unit["reason"] = ""
            unit["candidate_item_ids_json"] = matched
        units.append(unit)
    updated = {key: value for key, value in ledger.items() if key not in {"metrics", "coverage_complete", "coverage_state_hash"}}
    updated["units"] = _derive_table_parent_states(units)
    return _with_report_and_hash(updated)


def _derive_table_parent_states(
    units: list[dict[str, Any]],
    *,
    preserve_table_unit_ids: set[str] | None = None,
    force_derive_table_unit_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    preserved = preserve_table_unit_ids or set()
    forced = force_derive_table_unit_ids or set()
    children_by_table: dict[str, list[dict[str, Any]]] = {}
    for unit in units:
        if unit.get("unit_type") == "table":
            continue
        source_ref = unit.get("source_ref") if isinstance(unit.get("source_ref"), dict) else {}
        table_id = str(source_ref.get("table_id") or "")
        if table_id:
            children_by_table.setdefault(table_id, []).append(unit)
    for unit in units:
        if unit.get("unit_type") != "table":
            continue
        unit_id = str(unit.get("coverage_unit_id") or "")
        if unit_id in preserved:
            continue
        if unit_id not in forced and (unit.get("reviewed_by") or unit.get("reviewed_at")):
            continue
        source_ref = unit.get("source_ref") if isinstance(unit.get("source_ref"), dict) else {}
        derivation_policy = str(source_ref.get("coverage_derivation_policy") or "")
        if derivation_policy == "structure_blocked" or (
            not derivation_policy
            and (
                unit.get("coverage_status") in {"needs_human_review", "parse_failed"}
                or unit.get("reason") == "table_structure_unproven"
            )
        ):
            continue
        children = children_by_table.get(str(source_ref.get("table_id") or ""), [])
        if not children or any(child.get("coverage_status") not in TERMINAL_NONBLOCKING_STATUSES for child in children):
            unit["coverage_status"] = "pending"
            unit["reason"] = ""
            unit["candidate_item_ids_json"] = []
            continue
        candidate_ids = sorted(
            {
                str(item_id)
                for child in children
                for item_id in child.get("candidate_item_ids_json") or []
                if str(item_id)
            }
        )
        unit["coverage_status"] = "extracted" if candidate_ids else "no_eligible_knowledge"
        unit["reason"] = "derived_from_child_coverage"
        unit["candidate_item_ids_json"] = candidate_ids
    return units


def _source_ref_matches(unit_ref: dict[str, Any], item_ref: dict[str, Any]) -> bool:
    unit_parse_run_id = str(unit_ref.get("parse_run_id") or "")
    item_parse_run_id = str(item_ref.get("parse_run_id") or "")
    if unit_parse_run_id and item_parse_run_id and unit_parse_run_id != item_parse_run_id:
        return False
    source_type = str(unit_ref.get("source_type") or "")
    if source_type == "document_block":
        block_id = str(unit_ref.get("block_id") or "")
        return bool(
            block_id
            and block_id
            in {
                str(item_ref.get("source_chunk_id") or ""),
                str(item_ref.get("document_block_id") or ""),
            }
        )
    unit_table_id = str(unit_ref.get("table_id") or "")
    item_table_id = str(item_ref.get("table_id") or "")
    if not unit_table_id or unit_table_id != item_table_id:
        return False
    if source_type == "document_table":
        return False
    if source_type == "document_table_row":
        row_id = str(unit_ref.get("row_id") or "")
        return bool(row_id and row_id == str(item_ref.get("row_id") or ""))
    if source_type == "document_table_footnote":
        footnote_id = str(unit_ref.get("footnote_id") or "")
        return bool(footnote_id and footnote_id == str(item_ref.get("footnote_id") or ""))
    if source_type == "document_table_caption":
        caption_id = str(unit_ref.get("caption_id") or "")
        return bool(caption_id and caption_id == str(item_ref.get("caption_id") or ""))
    if source_type != "document_table_cell":
        return False
    unit_cells = {str(value) for value in unit_ref.get("cell_ids") or []}
    item_cells = {str(value) for value in item_ref.get("cell_ids") or []}
    return bool(unit_cells and unit_cells.intersection(item_cells))
