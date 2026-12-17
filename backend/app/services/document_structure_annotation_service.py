"""Pure Document IR v3 -> Structure Annotation v2 builder.

The annotation is a rebuildable derivative.  It never mutates Document IR and
never re-opens the source file. Numbered headings establish hierarchy while
unnumbered headings inside a numbered section form non-exhaustive semantic
groups without destroying the numbered stack. Explicit document-level terminal
headings remain flat boundaries. Conflicts remain fail-closed.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import unicodedata
from typing import Any

from app.services import document_mineru_ir_service as mineru_ir
from app.services.document_distillation_scope import canonical_hash, canonical_json
from app.services.document_structure_contract import page_order_at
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
_DOCUMENT_LEVEL_FLAT_BOUNDARY_HEADINGS = frozenset(
    {
        "参考文献",
        "审定专家",
        "执笔专家",
        "首席专家",
        "指导委员会",
        "秘书组",
        "证据评价组",
        "外审组",
        "利益冲突",
        "利益冲突声明",
    }
)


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


def _ordered_ir_units(document_ir: dict[str, Any], *, label_spans: bool = False, repair_reference_headings: bool = False, strict_context: bool = False) -> list[dict[str, Any]]:
    from app.services.document_label_heading_service import structural_ir_blocks
    units: list[dict[str, Any]] = []
    blocks = (structural_ir_blocks(document_ir, repair_reference_headings=repair_reference_headings,
                                   strict_context=strict_context) if label_spans else document_ir.get("blocks") or [])
    for block in blocks:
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
                "source_fragment_coverage_status": str(
                    block.get("source_fragment_coverage_status") or ""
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
                "page_order_index": _safe_int(page_order_at(table, table.get("page_no"))),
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
            (unit["value"].get("label_heading_span") or {}).get("char_start", 0),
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


def _deterministic_heading(
    text: str,
    *,
    source_heading_label: Any = None,
    source_heading_label_kind: Any = None,
) -> dict[str, Any] | None:
    value = _compact(text)
    source_label = _compact(source_heading_label)
    if not value:
        return None
    heading_value = source_label or value
    # A source label reconstructed from native PDF visual lines is useful when
    # a long parser block contains a short heading followed by body text.  For
    # a compact numbered block, however, that visual line may end mid-sentence
    # because of column width.  When both values prove the same multi-level
    # numbering, retain the complete parser block instead of publishing the
    # visually truncated label into section paths and retrieval context.
    if (
        source_label
        and str(source_heading_label_kind or "").strip() == "first_visual_line"
        and len(value) <= 180
    ):
        normalized_source = re.sub(
            r"(?<=\d)\s*[.．]\s*(?=\d)", ".", source_label
        )
        normalized_value = re.sub(
            r"(?<=\d)\s*[.．]\s*(?=\d)", ".", value
        )
        source_number = re.match(
            r"^(\d+(?:\.\d+){1,7})(?![\d.])", normalized_source
        )
        value_number = re.match(
            r"^(\d+(?:\.\d+){1,7})(?![\d.])", normalized_value
        )
        if (
            source_number
            and value_number
            and source_number.group(1) == value_number.group(1)
        ):
            heading_value = value
    # Native PDF heading recovery may preserve layout spacing around a decimal
    # separator (for example ``4 . 2``). That spacing is not part of the
    # numbering identity. Normalize only digit-to-digit separators so prose
    # punctuation remains untouched.
    heading_value = re.sub(r"(?<=\d)\s*[.．]\s*(?=\d)", ".", heading_value)
    if len(heading_value) > 180:
        return None

    # Some PDFs put the section number and title in separate native text
    # runs. In that case source_heading_label can prove only the number while
    # the parser block carries the title/body. A multi-level number is still a
    # complete deterministic hierarchy fact; do not demote it to an
    # unnumbered top-level heading merely because no label text follows it.
    if source_label and re.fullmatch(r"\d+(?:\.\d+){1,7}", heading_value):
        return {
            "level": heading_value.count(".") + 1,
            "label": heading_value,
            "source_kind": "deterministic_numbered",
            "numbering": heading_value,
        }

    match = re.match(rf"^第([{_CHINESE_NUMBER}0-9]+)[章节篇部]\s*[:：、.]?\s*(.+)$", heading_value)
    if match:
        return {
            "level": 1,
            "label": heading_value,
            "source_kind": "deterministic_chinese_numbering",
            "numbering": match.group(1),
        }
    match = re.match(rf"^([{_CHINESE_NUMBER}]+)[、.．]\s*(.+)$", heading_value)
    if match:
        return {
            "level": 1,
            "label": heading_value,
            "source_kind": "deterministic_chinese_numbering",
            "numbering": match.group(1),
        }
    match = re.match(rf"^[（(]([{_CHINESE_NUMBER}]+)[）)]\s*(.+)$", heading_value)
    if match:
        return {
            "level": 2,
            "label": heading_value,
            "source_kind": "deterministic_chinese_numbering",
            "numbering": match.group(1),
        }
    # Resolve the longest numeric prefix before interpreting its separator.
    # A single regex with ``.`` as both numbering punctuation and delimiter
    # can backtrack ``3.1共识意见`` to numbering=3 + label=1共识意见.  That
    # silently changes the hierarchy and any downstream exhaustive span.
    match = re.match(r"^(\d+(?:\.\d+){0,7})", heading_value)
    if match:
        numbering = match.group(1)
        remainder = heading_value[match.end() :]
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
            "label": heading_value,
            "source_kind": "deterministic_numbered",
            "numbering": numbering,
        }
    match = re.match(r"^[（(](\d+)[）)]\s*(\S.+)$", heading_value)
    if match:
        return {
            "level": 2,
            "label": heading_value,
            "source_kind": "deterministic_numbered",
            "numbering": match.group(1),
        }
    match = re.match(r"^【([^】]{1,80})】\s*$", heading_value)
    if match:
        return {
            "level": None,
            "label": match.group(1).strip(),
            "source_kind": "deterministic_bracket_heading",
            "numbering": None,
        }
    return None


def _table_reference_key(value: Any) -> str | None:
    normalized = unicodedata.normalize("NFKC", _compact(value)).casefold()
    normalized = re.sub(r"[—–‑−]", "-", normalized)
    normalized = re.sub(r"\s+", "", normalized)
    match = re.search(r"表(\d+(?:[-.]\d+)+)", normalized)
    return f"表{match.group(1).replace('.', '-')}" if match else None


def _is_parser_heading(block: dict[str, Any]) -> bool:
    kind = str(block.get("block_kind") or "").strip().lower()
    role = str(block.get("role_hint") or block.get("source_role") or "").strip().lower()
    text = _compact(block.get("text"))
    if re.fullmatch(
        r"[\[【].*(?:证据等级|证据级别).*(?:推荐级别|推荐强度).*[\]】]",
        text,
        flags=re.IGNORECASE,
    ):
        return False
    return kind in _HEADING_KINDS or role in _HEADING_KINDS


def _is_list_item(block: dict[str, Any]) -> bool:
    kind = str(block.get("block_kind") or "").strip().lower()
    role = str(block.get("role_hint") or block.get("source_role") or "").strip().lower()
    return kind in _LIST_KINDS or role in _LIST_KINDS


def _is_document_level_flat_boundary_heading(value: Any) -> bool:
    normalized = unicodedata.normalize("NFKC", _compact(value))
    normalized = re.sub(r"^[【\[]|[】\]]$", "", normalized).strip()
    normalized = re.sub(r"[：:]$", "", normalized).strip()
    return (
        normalized in _DOCUMENT_LEVEL_FLAT_BOUNDARY_HEADINGS
        or bool(re.fullmatch(r"(?:共识|指南)(?:制定|修订|起草)?组(?:\s*\(.*\))?", normalized))
    )


def _is_full_width_heading_banner(block: dict[str, Any]) -> bool:
    """Return whether a heading is a detached full-width page banner.

    MinerU's normalized 1000-space is the only geometry contract used here.
    A block that crosses the page gutter and was not assigned to either column
    must not inherit whichever numbered column happened to precede it in page
    order.  Other bbox spaces remain unclassified and therefore conservative.
    """
    if block.get("region_ordinal") is not None:
        return False
    if str(block.get("bbox_space") or "") != "mineru_normalized_1000":
        return False
    bbox = block.get("bbox")
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        return False
    try:
        x0, _y0, x1, _y1 = (float(value) for value in bbox)
    except (TypeError, ValueError):
        return False
    return x0 <= 380.0 and x1 >= 620.0 and (x1 - x0) >= 350.0


def _next_unit_starts_numbered_root(
    units: list[dict[str, Any]], unit_index: int
) -> bool:
    """Detect an unnumbered banner immediately introducing a new root."""
    if unit_index + 1 >= len(units):
        return False
    following = units[unit_index + 1]
    if following.get("unit_kind") != "block":
        return False
    value = following.get("value")
    if not isinstance(value, dict) or not _is_parser_heading(value):
        return False
    deterministic = _deterministic_heading(
        value.get("text"),
        source_heading_label=value.get("source_heading_label"),
        source_heading_label_kind=value.get("source_heading_label_kind"),
    )
    return bool(deterministic and deterministic.get("level") == 1)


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
    units = _ordered_ir_units(document_ir, label_spans=ruleset_version in {"document_structure_rules/v13", "document_structure_rules/v14", "document_structure_rules/v15", "document_structure_rules/v16"},
                              repair_reference_headings=ruleset_version in {"document_structure_rules/v14", "document_structure_rules/v15", "document_structure_rules/v16"},
                              strict_context=ruleset_version in {"document_structure_rules/v15", "document_structure_rules/v16"})
    nodes: list[dict[str, Any]] = []
    nodes_by_id: dict[str, dict[str, Any]] = {}
    unit_annotations: list[dict[str, Any]] = []
    numbered_stack: list[tuple[int, dict[str, Any]]] = []
    current_section: dict[str, Any] | None = None
    current_semantic_group: dict[str, Any] | None = None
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

    for unit_index, unit in enumerate(units):
        value = unit["value"]
        is_block = unit["unit_kind"] == "block"
        if (
            is_block
            and _source_boundary_required(value)
            and not mineru_ir.source_boundary_admitted(unit.get("source_boundary_status"))
        ):
            # The text is not proven to belong to its declared page/bbox. It
            # cannot extend a section span or establish a new heading. Keep the
            # existing stack so a bad body item does not invent a boundary, but
            # mark the unit unresolved so every enclosing exhaustive claim is
            # revoked by the span validator below.
            current_list = None
            current_semantic_group = None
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
        parser_heading = is_block and _is_parser_heading(value)
        deterministic = (
            _deterministic_heading(
                value.get("text"),
                source_heading_label=value.get("source_heading_label"),
                source_heading_label_kind=value.get("source_heading_label_kind"),
            )
            if is_block
            and not _is_list_item(value)
            and (parser_heading or value.get("source_heading_label"))
            else None
        )
        heading = deterministic if deterministic is not None else ({} if parser_heading else None)

        if heading is not None:
            current_list = None
            deterministic_level = deterministic.get("level") if deterministic else None
            detached_flat_boundary = (
                _is_full_width_heading_banner(value)
                or _next_unit_starts_numbered_root(units, unit_index)
            )
            force_flat_boundary = (
                detached_flat_boundary
                or _is_document_level_flat_boundary_heading(value.get("text"))
            )
            node_kind = "section"
            semantic_group_parent = False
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
            elif (
                not force_flat_boundary
                and (deterministic is None or deterministic_level is None)
            ) and (
                current_section is not None
                and current_section.get("eligibility") != ELIGIBILITY_UNRESOLVED
                and (numbered_stack or (
                    # v16: a label's 【X】 section owns its parser sub-headings
                    # ("风险总结：", "血管性水肿."); another 【Y】 still starts a section.
                    ruleset_version == "document_structure_rules/v16"
                    and current_section.get("source_kind") == "deterministic_bracket_heading"
                    and (deterministic or {}).get("source_kind") != "deterministic_bracket_heading"))
            ):
                # A parser-proven heading nested inside an active numbered
                # section is a semantic group, not a new top-level section.
                # It can organize retrieval context but can never authorize an
                # exhaustive claim and must not clear the numbered stack.
                source_kind = (
                    str(deterministic.get("source_kind"))
                    if deterministic is not None
                    else f"parser_inferred:{parser_backend}"
                )
                node_kind = "semantic_group"
                semantic_group_parent = True
                level = None
                parent = current_section
                path = list(current_section.get("path_json") or [])
                eligibility = _eligible(source_kind)
                conflict_reason = None
            elif (
                force_flat_boundary
                or deterministic is None
                or deterministic_level is None
            ):
                # Without a numbered parent, retain the conservative flat
                # top-level boundary behavior.
                source_kind = (
                    str(deterministic.get("source_kind"))
                    if deterministic is not None
                    else f"parser_inferred:{parser_backend}"
                )
                level = 1
                parent = None
                path = []
                eligibility = _eligible(source_kind)
                if not detached_flat_boundary:
                    numbered_stack = []
                current_semantic_group = None
                conflict_reason = None
            else:
                current_semantic_group = None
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
                "structure_node_id": _node_id(version_id, node_kind, unit["source_unit_id"]),
                "annotation_id": version_id,
                "node_kind": node_kind,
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
            if semantic_group_parent:
                current_semantic_group = node
            else:
                current_section = node
                current_semantic_group = None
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
            list_parent = current_semantic_group or current_section
            path = list(list_parent.get("path_json") or []) if list_parent else []
            current_list = {
                "structure_node_id": _node_id(version_id, "list_group", unit["source_unit_id"]),
                "annotation_id": version_id,
                "node_kind": "list_group",
                "parent_node_id": list_parent.get("structure_node_id") if section_resolved and list_parent else None,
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
        active_node = current_list if is_list else (current_semantic_group or current_section)
        resolved = bool(
            active_node and active_node.get("eligibility") != ELIGIBILITY_UNRESOLVED
        )
        if unit.get("source_fragment_coverage_status") == "partial":
            _mark_span_conflict(active_node, "source_fragment_partial")
        unit_annotations.append(
            {
                "source_unit_id": unit["source_unit_id"],
                "unit_kind": unit["unit_kind"],
                "unit_id": unit["unit_id"],
                "unit_order": unit["unit_order"],
                "section_node_id": current_section.get("structure_node_id") if section_resolved else None,
                "list_group_node_id": current_list.get("structure_node_id") if is_list and resolved else None,
                "semantic_group_node_id": active_node.get("structure_node_id") if resolved else None,
                "section_path_json": list(active_node.get("path_json") or []) if resolved else [],
                "structure_source_kind": active_node.get("source_kind") if active_node else "unresolved",
                "resolution_status": "resolved" if resolved else "unresolved",
                "source_fragment_coverage_status": unit.get(
                    "source_fragment_coverage_status"
                )
                or None,
                "unresolved_reason": None if resolved else (
                    active_node.get("conflict_reason") if active_node else "no_reliable_section"
                ),
            }
        )
        ancestor = current_semantic_group or current_section
        while ancestor is not None:
            _touch(ancestor, unit)
            parent_id = ancestor.get("parent_node_id")
            ancestor = nodes_by_id.get(str(parent_id)) if parent_id else None
        if is_list:
            _touch(current_list, unit)

    # Floating tables are related to sections by explicit references, never by
    # their physical page position. Resolve them only after prose sections are
    # complete so the association is deterministic and fail-closed.
    annotation_by_unit = {
        (str(item.get("unit_kind") or ""), str(item.get("unit_id") or "")): item
        for item in unit_annotations
    }
    block_units = [unit for unit in units if unit.get("unit_kind") == "block"]
    for table_unit in [unit for unit in units if unit.get("unit_kind") == "table"]:
        table_value = table_unit.get("value") or {}
        keys = {
            key
            for key in (
                _table_reference_key(value)
                for value in table_value.get("caption") or []
            )
            if key
        }
        owner_ids: set[str] = set()
        for block_unit in block_units:
            block_annotation = annotation_by_unit.get(
                ("block", str(block_unit.get("unit_id") or ""))
            )
            if (
                not block_annotation
                or block_annotation.get("resolution_status") != "resolved"
                or not block_annotation.get("section_node_id")
            ):
                continue
            text_key = unicodedata.normalize(
                "NFKC", _compact((block_unit.get("value") or {}).get("text"))
            ).casefold()
            text_key = re.sub(r"[—–‑−]", "-", text_key)
            text_key = re.sub(r"\s+", "", text_key)
            if any(key in text_key for key in keys):
                owner_ids.add(str(block_annotation["section_node_id"]))
        table_annotation = annotation_by_unit.get(
            ("table", str(table_unit.get("unit_id") or ""))
        )
        if not table_annotation:
            continue
        physical_section_id = str(table_annotation.get("section_node_id") or "")
        if len(owner_ids) == 1:
            owner_id = next(iter(owner_ids))
            owner = nodes_by_id.get(owner_id)
            if owner is None or owner.get("eligibility") == ELIGIBILITY_UNRESOLVED:
                owner_ids.clear()
            else:
                table_annotation.update(
                    {
                        "section_node_id": owner_id,
                        "list_group_node_id": None,
                        "semantic_group_node_id": None,
                        "section_path_json": list(owner.get("path_json") or []),
                        "structure_source_kind": "deterministic_table_reference/v1",
                        "resolution_status": "resolved",
                        "unresolved_reason": None,
                        "reference_owner_section_id": owner_id,
                    }
                )
                if physical_section_id and physical_section_id != owner_id:
                    _mark_span_conflict(
                        nodes_by_id.get(physical_section_id),
                        "table_reference_reassigned:"
                        + str(table_unit.get("unit_id") or ""),
                    )
                continue
        table_annotation.update(
            {
                "section_node_id": None,
                "list_group_node_id": None,
                "semantic_group_node_id": None,
                "section_path_json": [],
                "structure_source_kind": "unresolved",
                "resolution_status": "unresolved",
                "unresolved_reason": (
                    "table_reference_ambiguous" if len(owner_ids) > 1 else "table_reference_missing"
                ),
                "reference_owner_section_id": None,
            }
        )
        if physical_section_id:
            _mark_span_conflict(
                nodes_by_id.get(physical_section_id),
                "table_reference_unresolved:" + str(table_unit.get("unit_id") or ""),
            )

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
            "semantic_group_count": sum(
                1 for node in nodes if node["node_kind"] == "semantic_group"
            ),
            "resolved_unit_count": sum(
                1 for item in unit_annotations if item["resolution_status"] == "resolved"
            ),
            "unresolved_unit_count": sum(
                1 for item in unit_annotations if item["resolution_status"] == "unresolved"
            ),
            "structure_bearing_denominator": sum(
                1
                for unit in units
                if unit.get("unit_kind") == "table"
                or _source_boundary_required(unit.get("value") or {})
            ),
            "structure_resolved_numerator": sum(
                1
                for unit in units
                if (
                    unit.get("unit_kind") == "table"
                    or _source_boundary_required(unit.get("value") or {})
                )
                and (
                    annotation_by_unit.get(
                        (str(unit.get("unit_kind") or ""), str(unit.get("unit_id") or "")),
                        {},
                    ).get("resolution_status")
                    == "resolved"
                )
            ),
        },
    }
    denominator = int(annotation["metrics"]["structure_bearing_denominator"] or 0)
    numerator = int(annotation["metrics"]["structure_resolved_numerator"] or 0)
    annotation["metrics"]["structure_resolved_coverage"] = (
        round(numerator / denominator, 6) if denominator else 1.0
    )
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
        expected_units = {unit["source_unit_id"] for unit in _ordered_ir_units(document_ir,
            label_spans=annotation["ruleset_version"] in {"document_structure_rules/v13", "document_structure_rules/v14", "document_structure_rules/v15", "document_structure_rules/v16"},
            repair_reference_headings=annotation["ruleset_version"] in {"document_structure_rules/v14", "document_structure_rules/v15", "document_structure_rules/v16"},
            strict_context=annotation["ruleset_version"] in {"document_structure_rules/v15", "document_structure_rules/v16"})}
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
