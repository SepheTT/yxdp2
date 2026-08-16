"""Pure Document IR v3 -> Structure Annotation v1 builder.

The annotation is a rebuildable derivative.  It never mutates Document IR and
never re-opens the source file.  Numbered headings may establish hierarchy;
an unnumbered parser heading only starts a new top-level sibling.  A parser /
deterministic level conflict is isolated to the span that starts at the
conflicting heading and is emitted as ``unresolved``.
"""
from __future__ import annotations

import hashlib
import re
import secrets
from typing import Any

from app.services.document_distillation_scope import canonical_hash, canonical_json
from app.services.document_ingest_contract import (
    STRUCTURE_ANNOTATION_SCHEMA_VERSION,
    STRUCTURE_RULESET_VERSION,
    structure_annotation_identity_hash,
)

ELIGIBILITY_PARENT_EXPANDABLE = "parent_expandable"
ELIGIBILITY_EXHAUSTIVE = "exhaustive_eligible"
ELIGIBILITY_UNRESOLVED = "unresolved"

_HEADING_KINDS = frozenset({"heading", "section_heading", "title"})
_LIST_KINDS = frozenset({"list_item", "list"})
_CHINESE_NUMBER = "一二三四五六七八九十百千零〇"


class StructureAnnotationError(ValueError):
    """A structure artifact cannot be built or replayed safely."""


def new_annotation_id() -> str:
    return "dsa_" + secrets.token_hex(16)


def annotation_identity_hash(
    *,
    document_ir_hash: str,
    schema_version: str = STRUCTURE_ANNOTATION_SCHEMA_VERSION,
    ruleset_version: str = STRUCTURE_RULESET_VERSION,
) -> str:
    if not str(document_ir_hash or "").strip():
        raise StructureAnnotationError("document_ir_hash_required")
    return structure_annotation_identity_hash(
        document_ir_hash=str(document_ir_hash),
        annotation_schema_version=str(schema_version),
        ruleset_version=str(ruleset_version),
    )


def _safe_int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _compact(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _source_unit_id(kind: str, value: str) -> str:
    digest = hashlib.sha256(canonical_json([kind, value]).encode("utf-8")).hexdigest()[:32]
    return f"dsu_{digest}"


def _node_id(annotation_id: str, node_kind: str, source_unit_id: str) -> str:
    digest = hashlib.sha256(
        canonical_json([annotation_id, node_kind, source_unit_id]).encode("utf-8")
    ).hexdigest()[:32]
    return f"dsn_{digest}"


def _ordered_ir_units(document_ir: dict[str, Any]) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    for block in document_ir.get("blocks") or []:
        if not isinstance(block, dict) or not str(block.get("block_id") or "").strip():
            continue
        block_id = str(block["block_id"])
        units.append(
            {
                "unit_kind": "block",
                "unit_id": block_id,
                "source_unit_id": _source_unit_id("block", block_id),
                "page_no": _safe_int(block.get("page_no")),
                "page_order_index": _safe_int(block.get("page_order_index")),
                "order_index": _safe_int(block.get("order_index")),
                "source_boundary_status": str(
                    block.get("source_boundary_status") or ""
                ),
                "source_boundary_reason": str(
                    block.get("source_boundary_reason") or ""
                ),
                "value": block,
            }
        )
    for table in document_ir.get("tables") or []:
        if not isinstance(table, dict) or not str(table.get("table_id") or "").strip():
            continue
        table_id = str(table["table_id"])
        units.append(
            {
                "unit_kind": "table",
                "unit_id": table_id,
                "source_unit_id": _source_unit_id("table", table_id),
                "page_no": _safe_int(table.get("page_no")),
                "page_order_index": _safe_int(table.get("page_order_index")),
                "order_index": None,
                "value": table,
            }
        )
    units.sort(
        key=lambda unit: (
            unit["page_no"] if unit["page_no"] is not None else 1 << 30,
            unit["page_order_index"] if unit["page_order_index"] is not None else 1 << 30,
            0 if unit["unit_kind"] == "block" else 1,
            unit["order_index"] if unit["order_index"] is not None else 1 << 30,
            unit["unit_id"],
        )
    )
    for ordinal, unit in enumerate(units):
        if unit["page_no"] is None or unit["page_order_index"] is None:
            raise StructureAnnotationError(
                f"structure_unit_position_required:{unit['unit_kind']}:{unit['unit_id']}"
            )
        unit["unit_order"] = ordinal
    return units


def _deterministic_heading(text: str) -> dict[str, Any] | None:
    value = _compact(text)
    if not value or len(value) > 180:
        return None

    match = re.match(rf"^第([{_CHINESE_NUMBER}0-9]+)[章节篇部]\s*[:：、.]?\s*(.+)$", value)
    if match:
        return {
            "level": 1,
            "label": value,
            "source_kind": "deterministic_chinese_numbering",
            "numbering": match.group(1),
        }
    match = re.match(rf"^([{_CHINESE_NUMBER}]+)[、.．]\s*(.+)$", value)
    if match:
        return {
            "level": 1,
            "label": value,
            "source_kind": "deterministic_chinese_numbering",
            "numbering": match.group(1),
        }
    match = re.match(rf"^[（(]([{_CHINESE_NUMBER}]+)[）)]\s*(.+)$", value)
    if match:
        return {
            "level": 2,
            "label": value,
            "source_kind": "deterministic_chinese_numbering",
            "numbering": match.group(1),
        }
    # Resolve the longest numeric prefix before interpreting its separator.
    # A single regex with ``.`` as both numbering punctuation and delimiter
    # can backtrack ``3.1共识意见`` to numbering=3 + label=1共识意见.  That
    # silently changes the hierarchy and any downstream exhaustive span.
    match = re.match(r"^(\d+(?:\.\d+){0,7})", value)
    if match:
        numbering = match.group(1)
        remainder = value[match.end() :]
        if remainder[:1] in {"、", ".", "．"}:
            remainder = remainder[1:].lstrip()
        elif remainder[:1].isspace():
            remainder = remainder.lstrip()
        elif "." not in numbering:
            # Keep the existing top-level boundary conservative: ``2022年``
            # is not a numbered heading merely because the parser labelled it
            # as one.  No-separator syntax is accepted only for multi-level
            # numbers such as ``3.1共识意见``.
            remainder = ""
        if len(remainder) < 2:
            match = None
    if match:
        return {
            "level": numbering.count(".") + 1,
            "label": value,
            "source_kind": "deterministic_numbered",
            "numbering": numbering,
        }
    match = re.match(r"^[（(](\d+)[）)]\s*(\S.+)$", value)
    if match:
        return {
            "level": 2,
            "label": value,
            "source_kind": "deterministic_numbered",
            "numbering": match.group(1),
        }
    match = re.match(r"^【([^】]{1,80})】\s*$", value)
    if match:
        return {
            "level": None,
            "label": match.group(1).strip(),
            "source_kind": "deterministic_bracket_heading",
            "numbering": None,
        }
    return None


def _is_parser_heading(block: dict[str, Any]) -> bool:
    kind = str(block.get("block_kind") or "").strip().lower()
    role = str(block.get("role_hint") or block.get("source_role") or "").strip().lower()
    return kind in _HEADING_KINDS or role in _HEADING_KINDS


def _is_list_item(block: dict[str, Any]) -> bool:
    kind = str(block.get("block_kind") or "").strip().lower()
    role = str(block.get("role_hint") or block.get("source_role") or "").strip().lower()
    return kind in _LIST_KINDS or role in _LIST_KINDS


def _source_boundary_required(block: dict[str, Any]) -> bool:
    """Whether a parser text block needs a verified PDF page/bbox receipt."""
    source_ref = block.get("source_ref") if isinstance(block.get("source_ref"), dict) else {}
    source_type = str(source_ref.get("source_type") or "").strip()
    role = str(block.get("role_hint") or "").strip().lower()
    kind = str(block.get("block_kind") or "").strip().lower()
    return (
        source_type in {"mineru_document_block", "structured_page_text_fallback"}
        and role not in {"header", "footer", "page_number"}
        and kind not in {"figure", "image", "chart", "flowchart", "diagram"}
    )


def _numbering_parent_prefix(numbering: Any) -> str | None:
    value = str(numbering or "").strip()
    if not re.fullmatch(r"\d+(?:\.\d+)+", value):
        return None
    return value.rsplit(".", 1)[0]


def _annotation_hash_payload(annotation: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in annotation.items() if key != "annotation_hash"}


def build_document_structure_annotation(
    document_ir: dict[str, Any],
    *,
    source_document_id: str,
    parse_run_id: str,
    annotation_id: str,
    ruleset_version: str = STRUCTURE_RULESET_VERSION,
) -> dict[str, Any]:
    """Build a deterministic annotation for one exact immutable IR.

    Callers that need byte-for-byte replay should supply the same
    ``annotation_id``.  The ID is a version identity and is deliberately not
    derived from content.
    """
    document_key = str(source_document_id or "").strip()
    run_key = str(parse_run_id or "").strip()
    version_id = str(annotation_id or "").strip()
    ir_hash = str(document_ir.get("ir_hash") or "").strip()
    if not document_key:
        raise StructureAnnotationError("source_document_id_required")
    if not run_key:
        raise StructureAnnotationError("parse_run_id_required")
    if not version_id:
        raise StructureAnnotationError("annotation_id_required")
    if str(document_ir.get("schema_version") or "") != "document_ir/v3":
        raise StructureAnnotationError("document_ir_v3_required")
    if not ir_hash:
        raise StructureAnnotationError("document_ir_hash_required")
    if document_ir.get("parse_run_id") and str(document_ir.get("parse_run_id")) != run_key:
        raise StructureAnnotationError("parse_run_scope_mismatch")

    parser_backend = _compact(document_ir.get("parser_backend")) or "unknown"
    units = _ordered_ir_units(document_ir)
    nodes: list[dict[str, Any]] = []
    nodes_by_id: dict[str, dict[str, Any]] = {}
    unit_annotations: list[dict[str, Any]] = []
    numbered_stack: list[tuple[int, dict[str, Any]]] = []
    current_section: dict[str, Any] | None = None
    current_list: dict[str, Any] | None = None

    def _eligible(source_kind: str, *, exhaustive: bool = False) -> str:
        return ELIGIBILITY_EXHAUSTIVE if exhaustive else ELIGIBILITY_PARENT_EXPANDABLE

    def _touch(node: dict[str, Any] | None, unit: dict[str, Any]) -> None:
        if node is None:
            return
        node["end_page_no"] = unit["page_no"]
        node["end_page_order_index"] = unit["page_order_index"]
        node["end_page_number"] = unit["page_no"]
        node["end_page_order"] = unit["page_order_index"]
        node["end_source_unit_id"] = unit["source_unit_id"]
        node["end_unit_order"] = unit["unit_order"]

    def _mark_span_conflict(node: dict[str, Any] | None, reason: str) -> None:
        cursor = node
        while cursor is not None:
            reasons = cursor.setdefault("span_conflict_reasons", [])
            if reason not in reasons:
                reasons.append(reason)
            parent_id = cursor.get("parent_node_id")
            cursor = nodes_by_id.get(str(parent_id)) if parent_id else None

    for unit in units:
        value = unit["value"]
        is_block = unit["unit_kind"] == "block"
        if (
            is_block
            and _source_boundary_required(value)
            and unit.get("source_boundary_status") != "verified"
        ):
            # The text is not proven to belong to its declared page/bbox. It
            # cannot extend a section span or establish a new heading. Keep the
            # existing stack so a bad body item does not invent a boundary, but
            # mark the unit unresolved so every enclosing exhaustive claim is
            # revoked by the span validator below.
            current_list = None
            _mark_span_conflict(
                current_section,
                "source_boundary_unresolved:"
                + str(
                    unit.get("source_boundary_reason")
                    or "source_boundary_receipt_missing"
                ),
            )
            unit_annotations.append(
                {
                    "source_unit_id": unit["source_unit_id"],
                    "unit_kind": unit["unit_kind"],
                    "unit_id": unit["unit_id"],
                    "unit_order": unit["unit_order"],
                    "section_node_id": None,
                    "list_group_node_id": None,
                    "semantic_group_node_id": None,
                    "section_path_json": [],
                    "structure_source_kind": "unresolved",
                    "resolution_status": "unresolved",
                    "unresolved_reason": "source_boundary_unresolved:"
                    + str(
                        unit.get("source_boundary_reason")
                        or "source_boundary_receipt_missing"
                    ),
                }
            )
            continue
        deterministic = (
            _deterministic_heading(value.get("text"))
            if is_block and not _is_list_item(value)
            else None
        )
        parser_heading = is_block and _is_parser_heading(value)
        heading = deterministic if deterministic is not None else ({} if parser_heading else None)

        if heading is not None:
            current_list = None
            deterministic_level = deterministic.get("level") if deterministic else None
            # IR v3 has no reliable parser heading level/range fact.  Therefore
            # a level-like parser hint cannot conflict with or override the
            # deterministic numbering.  Deterministic hierarchy gaps below
            # are the only currently provable unresolved branch condition.
            conflict = False
            if conflict:
                source_kind = "unresolved"
                level = None
                parent = None
                path: list[str] = []
                eligibility = ELIGIBILITY_UNRESOLVED
                numbered_stack = []
                conflict_reason = "parser_deterministic_structure_conflict"
            elif deterministic is None or deterministic_level is None:
                # An unnumbered parser/bracket heading is only a sibling
                # boundary.  Parser-provided levels are intentionally ignored.
                source_kind = (
                    str(deterministic.get("source_kind"))
                    if deterministic is not None
                    else f"parser_inferred:{parser_backend}"
                )
                level = 1
                parent = None
                path = []
                eligibility = _eligible(source_kind)
                numbered_stack = []
                conflict_reason = None
            else:
                source_kind = str(deterministic["source_kind"])
                level = int(deterministic_level)
                while numbered_stack and numbered_stack[-1][0] >= level:
                    numbered_stack.pop()
                parent = numbered_stack[-1][1] if numbered_stack else None
                path = list(parent.get("path_json") or []) if parent else []
                parent_unresolved = bool(
                    parent and parent.get("eligibility") == ELIGIBILITY_UNRESOLVED
                )
                numbered_parent_missing = bool(
                    level > 1 and (not numbered_stack or numbered_stack[-1][0] != level - 1)
                )
                expected_parent_numbering = _numbering_parent_prefix(
                    deterministic.get("numbering")
                )
                candidate_parent_numbering = str(
                    (parent or {}).get("numbering") or ""
                ).strip()
                numbered_parent_prefix_conflict = bool(
                    expected_parent_numbering
                    and candidate_parent_numbering != expected_parent_numbering
                )
                if numbered_parent_prefix_conflict:
                    _mark_span_conflict(
                        parent,
                        "numbered_child_parent_prefix_conflict:"
                        + str(deterministic.get("numbering") or ""),
                    )
                eligibility = (
                    ELIGIBILITY_UNRESOLVED
                    if parent_unresolved
                    or numbered_parent_missing
                    or numbered_parent_prefix_conflict
                    else _eligible(source_kind)
                )
                conflict_reason = (
                    "numbered_parent_prefix_conflict"
                    if numbered_parent_prefix_conflict
                    else "numbered_parent_missing"
                    if numbered_parent_missing
                    else "unresolved_parent_span"
                    if parent_unresolved
                    else None
                )
                if numbered_parent_missing or numbered_parent_prefix_conflict:
                    parent = None
                    path = []

            label = _compact((deterministic or {}).get("label") or value.get("text"))
            node = {
                "structure_node_id": _node_id(version_id, "section", unit["source_unit_id"]),
                "annotation_id": version_id,
                "node_kind": "section",
                "parent_node_id": parent.get("structure_node_id") if parent else None,
                "label": label,
                "numbering": (deterministic or {}).get("numbering"),
                "level": level,
                "path_json": [*path, label],
                "source_kind": source_kind,
                "source_provenance": [
                    item
                    for item in (
                        f"parser_inferred:{parser_backend}" if parser_heading else None,
                        str(deterministic.get("source_kind")) if deterministic else None,
                    )
                    if item
                ],
                "source_provenance_json": [
                    item
                    for item in (
                        f"parser_inferred:{parser_backend}" if parser_heading else None,
                        str(deterministic.get("source_kind")) if deterministic else None,
                    )
                    if item
                ],
                "eligibility": eligibility,
                "heading_block_id": unit["unit_id"],
                "start_page_no": unit["page_no"],
                "start_page_order_index": unit["page_order_index"],
                "start_page_number": unit["page_no"],
                "start_page_order": unit["page_order_index"],
                "start_source_unit_id": unit["source_unit_id"],
                "start_unit_order": unit["unit_order"],
                "end_page_no": unit["page_no"],
                "end_page_order_index": unit["page_order_index"],
                "end_page_number": unit["page_no"],
                "end_page_order": unit["page_order_index"],
                "end_source_unit_id": unit["source_unit_id"],
                "end_unit_order": unit["unit_order"],
                "conflict_reason": conflict_reason,
                "span_conflict_reasons": [],
            }
            nodes.append(node)
            nodes_by_id[node["structure_node_id"]] = node
            current_section = node
            if not conflict and deterministic is not None and deterministic_level is not None:
                numbered_stack.append((int(deterministic_level), node))

        is_list = is_block and _is_list_item(value) and heading is None
        if is_list and current_list is None:
            section_resolved = bool(
                current_section
                and current_section.get("eligibility") != ELIGIBILITY_UNRESOLVED
            )
            list_source_kind = (
                "deterministic_list_group" if section_resolved else "unresolved"
            )
            list_eligibility = (
                _eligible("deterministic_list_group", exhaustive=True)
                if section_resolved
                else ELIGIBILITY_UNRESOLVED
            )
            path = list(current_section.get("path_json") or []) if current_section else []
            current_list = {
                "structure_node_id": _node_id(version_id, "list_group", unit["source_unit_id"]),
                "annotation_id": version_id,
                "node_kind": "list_group",
                "parent_node_id": current_section.get("structure_node_id") if section_resolved else None,
                "label": "list_group",
                "level": None,
                "path_json": path,
                "source_kind": list_source_kind,
                "source_provenance": [list_source_kind],
                "source_provenance_json": [list_source_kind],
                "eligibility": list_eligibility,
                "heading_block_id": None,
                "start_page_no": unit["page_no"],
                "start_page_order_index": unit["page_order_index"],
                "start_page_number": unit["page_no"],
                "start_page_order": unit["page_order_index"],
                "start_source_unit_id": unit["source_unit_id"],
                "start_unit_order": unit["unit_order"],
                "end_page_no": unit["page_no"],
                "end_page_order_index": unit["page_order_index"],
                "end_page_number": unit["page_no"],
                "end_page_order": unit["page_order_index"],
                "end_source_unit_id": unit["source_unit_id"],
                "end_unit_order": unit["unit_order"],
                "conflict_reason": None if section_resolved else "unresolved_section_span",
                "span_conflict_reasons": [],
            }
            nodes.append(current_list)
            nodes_by_id[current_list["structure_node_id"]] = current_list
        elif not is_list:
            current_list = None

        section_resolved = bool(
            current_section
            and current_section.get("eligibility") != ELIGIBILITY_UNRESOLVED
        )
        active_node = current_list if is_list else current_section
        resolved = bool(
            active_node and active_node.get("eligibility") != ELIGIBILITY_UNRESOLVED
        )
        unit_annotations.append(
            {
                "source_unit_id": unit["source_unit_id"],
                "unit_kind": unit["unit_kind"],
                "unit_id": unit["unit_id"],
                "unit_order": unit["unit_order"],
                "section_node_id": current_section.get("structure_node_id") if section_resolved else None,
                "list_group_node_id": current_list.get("structure_node_id") if is_list and resolved else None,
                "semantic_group_node_id": active_node.get("structure_node_id") if resolved else None,
                "section_path_json": list(current_section.get("path_json") or []) if section_resolved else [],
                "structure_source_kind": active_node.get("source_kind") if active_node else "unresolved",
                "resolution_status": "resolved" if resolved else "unresolved",
                "unresolved_reason": None if resolved else (
                    active_node.get("conflict_reason") if active_node else "no_reliable_section"
                ),
            }
        )
        ancestor = current_section
        while ancestor is not None:
            _touch(ancestor, unit)
            parent_id = ancestor.get("parent_node_id")
            ancestor = nodes_by_id.get(str(parent_id)) if parent_id else None
        if is_list:
            _touch(current_list, unit)

    annotations_by_order = {
        int(item["unit_order"]): item
        for item in unit_annotations
        if isinstance(item.get("unit_order"), int)
    }
    for node in nodes:
        if (
            node.get("node_kind") != "section"
            or node.get("eligibility") != ELIGIBILITY_PARENT_EXPANDABLE
            or not str(node.get("source_kind") or "").startswith("deterministic_")
            or bool(node.get("span_conflict_reasons"))
        ):
            continue
        start = node.get("start_unit_order")
        end = node.get("end_unit_order")
        if not isinstance(start, int) or not isinstance(end, int) or end <= start:
            continue
        span = [annotations_by_order.get(order) for order in range(start, end + 1)]
        if all(
            isinstance(item, dict)
            and str(item.get("resolution_status") or "") == "resolved"
            for item in span
        ):
            node["eligibility"] = ELIGIBILITY_EXHAUSTIVE

    identity = annotation_identity_hash(
        document_ir_hash=ir_hash,
        ruleset_version=ruleset_version,
    )
    annotation = {
        "schema_version": STRUCTURE_ANNOTATION_SCHEMA_VERSION,
        "annotation_id": version_id,
        "source_document_id": document_key,
        "parse_run_id": run_key,
        "document_ir_hash": ir_hash,
        "ruleset_version": str(ruleset_version),
        "annotation_identity_hash": identity,
        "structure_nodes": nodes,
        "unit_annotations": unit_annotations,
        "metrics": {
            "source_unit_count": len(units),
            "section_count": sum(1 for node in nodes if node["node_kind"] == "section"),
            "list_group_count": sum(1 for node in nodes if node["node_kind"] == "list_group"),
            "resolved_unit_count": sum(
                1 for item in unit_annotations if item["resolution_status"] == "resolved"
            ),
            "unresolved_unit_count": sum(
                1 for item in unit_annotations if item["resolution_status"] == "unresolved"
            ),
        },
    }
    annotation["annotation_hash"] = canonical_hash(_annotation_hash_payload(annotation))
    return annotation


def validate_document_structure_annotation(
    annotation: dict[str, Any],
    *,
    document_ir: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Replay the hashes and exact-IR coverage; fail closed on tampering."""
    if str(annotation.get("schema_version") or "") != STRUCTURE_ANNOTATION_SCHEMA_VERSION:
        raise StructureAnnotationError("annotation_schema_mismatch")
    for field in (
        "annotation_id",
        "source_document_id",
        "parse_run_id",
        "document_ir_hash",
        "ruleset_version",
        "annotation_identity_hash",
        "annotation_hash",
    ):
        if not str(annotation.get(field) or "").strip():
            raise StructureAnnotationError(f"annotation_field_required:{field}")
    expected_identity = annotation_identity_hash(
        document_ir_hash=str(annotation["document_ir_hash"]),
        schema_version=str(annotation["schema_version"]),
        ruleset_version=str(annotation["ruleset_version"]),
    )
    if str(annotation["annotation_identity_hash"]) != expected_identity:
        raise StructureAnnotationError("annotation_identity_mismatch")
    if str(annotation["annotation_hash"]) != canonical_hash(_annotation_hash_payload(annotation)):
        raise StructureAnnotationError("annotation_hash_mismatch")

    nodes = list(annotation.get("structure_nodes") or [])
    node_ids = [str(node.get("structure_node_id") or "") for node in nodes]
    if not all(node_ids) or len(node_ids) != len(set(node_ids)):
        raise StructureAnnotationError("annotation_duplicate_structure_node")
    valid_nodes = set(node_ids)
    for node in nodes:
        for field in (
            "start_page_number",
            "start_page_order",
            "start_source_unit_id",
            "end_page_number",
            "end_page_order",
            "end_source_unit_id",
            "source_provenance_json",
            "span_conflict_reasons",
        ):
            if field not in node:
                raise StructureAnnotationError(f"annotation_node_field_required:{field}")
        parent_id = node.get("parent_node_id")
        if parent_id and str(parent_id) not in valid_nodes:
            raise StructureAnnotationError("annotation_parent_missing")
        eligibility = str(node.get("eligibility") or "")
        if eligibility not in {
            ELIGIBILITY_PARENT_EXPANDABLE,
            ELIGIBILITY_EXHAUSTIVE,
            ELIGIBILITY_UNRESOLVED,
        }:
            raise StructureAnnotationError("annotation_eligibility_invalid")
        if str(node.get("source_kind") or "") == "deterministic_numbered":
            numbering = str(node.get("numbering") or "").strip()
            if not numbering:
                raise StructureAnnotationError("annotation_numbering_required")
            expected_parent_numbering = _numbering_parent_prefix(numbering)
            if expected_parent_numbering and parent_id:
                parent = next(
                    (
                        candidate
                        for candidate in nodes
                        if str(candidate.get("structure_node_id") or "")
                        == str(parent_id)
                    ),
                    None,
                )
                if (
                    not isinstance(parent, dict)
                    or str(parent.get("numbering") or "").strip()
                    != expected_parent_numbering
                ):
                    raise StructureAnnotationError(
                        "annotation_numbered_parent_prefix_mismatch"
                    )

    units = list(annotation.get("unit_annotations") or [])
    source_unit_ids = [str(item.get("source_unit_id") or "") for item in units]
    if not all(source_unit_ids) or len(source_unit_ids) != len(set(source_unit_ids)):
        raise StructureAnnotationError("annotation_duplicate_source_unit")
    for item in units:
        for key in ("section_node_id", "list_group_node_id", "semantic_group_node_id"):
            if item.get(key) and str(item[key]) not in valid_nodes:
                raise StructureAnnotationError("annotation_unit_node_missing")

    units_by_order = {
        int(item["unit_order"]): item
        for item in units
        if isinstance(item.get("unit_order"), int)
    }
    for node in nodes:
        if (
            str(node.get("node_kind") or "") != "section"
            or str(node.get("eligibility") or "") != ELIGIBILITY_EXHAUSTIVE
        ):
            continue
        start = node.get("start_unit_order")
        end = node.get("end_unit_order")
        if (
            not str(node.get("source_kind") or "").startswith("deterministic_")
            or bool(node.get("span_conflict_reasons"))
            or not isinstance(start, int)
            or not isinstance(end, int)
            or end <= start
            or any(
                not isinstance(units_by_order.get(order), dict)
                or str(units_by_order[order].get("resolution_status") or "")
                != "resolved"
                for order in range(start, end + 1)
            )
        ):
            raise StructureAnnotationError("annotation_exhaustive_span_invalid")

    if document_ir is not None:
        if str(document_ir.get("ir_hash") or "") != str(annotation["document_ir_hash"]):
            raise StructureAnnotationError("document_ir_hash_mismatch")
        expected_units = {unit["source_unit_id"] for unit in _ordered_ir_units(document_ir)}
        if set(source_unit_ids) != expected_units:
            raise StructureAnnotationError("annotation_source_unit_coverage_mismatch")
    return annotation


__all__ = [
    "ELIGIBILITY_EXHAUSTIVE",
    "ELIGIBILITY_PARENT_EXPANDABLE",
    "ELIGIBILITY_UNRESOLVED",
    "STRUCTURE_ANNOTATION_SCHEMA_VERSION",
    "STRUCTURE_RULESET_VERSION",
    "StructureAnnotationError",
    "annotation_identity_hash",
    "build_document_structure_annotation",
    "new_annotation_id",
    "validate_document_structure_annotation",
]
