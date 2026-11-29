"""Exact section/list traversal over verified annotation and projection artifacts.

This service never performs ranking or text search.  It binds an exact
structure node, walks its closed annotation span, and projects only immutable
child evidence.  Ambiguous anchors and any unresolved unit fail closed.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any

from app.services.document_retrieval_projection_service import (
    ProjectionV3Error,
    validate_document_retrieval_projection_v3,
)
from app.services.document_structure_annotation_service import (
    StructureAnnotationError,
    validate_document_structure_annotation,
)
from app.services.document_structural_receipt_service import (
    issue_structural_receipt,
    multi_document_exhaustive_limitation,
    structural_limitation,
    structural_result,
)


def _canonical_hash(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _exact_text(value: Any) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split()).casefold()


def _scope(
    document_ir: dict[str, Any],
    annotation: dict[str, Any],
    projection: dict[str, Any],
) -> dict[str, str]:
    return {
        "source_document_id": str(annotation.get("source_document_id") or ""),
        "parse_run_id": str(annotation.get("parse_run_id") or ""),
        "document_ir_hash": str(document_ir.get("ir_hash") or ""),
        "structure_annotation_id": str(annotation.get("annotation_id") or ""),
        "annotation_hash": str(annotation.get("annotation_hash") or ""),
        "projection_id": str(projection.get("projection_id") or ""),
    }


def _find_nodes(
    annotation: dict[str, Any],
    *,
    kind: str,
    selector: dict[str, Any],
) -> list[dict[str, Any]]:
    node_kind = "list_group" if kind in {"list", "list_group"} else "section"
    nodes = [
        node
        for node in annotation.get("structure_nodes") or []
        if isinstance(node, dict) and str(node.get("node_kind") or "") == node_kind
    ]
    candidate_node_ids = {
        str(value).strip()
        for value in selector.get("candidate_node_ids") or []
        if str(value or "").strip()
    }
    if "candidate_node_ids" in selector:
        nodes = [
            node
            for node in nodes
            if str(node.get("structure_node_id") or "") in candidate_node_ids
        ]
    node_id = str(
        selector.get("structure_node_id")
        or selector.get("list_group_node_id")
        or selector.get("section_node_id")
        or ""
    ).strip()
    if node_id:
        return [node for node in nodes if str(node.get("structure_node_id") or "") == node_id]

    if node_kind == "list_group":
        parent_id = str(selector.get("parent_section_node_id") or "").strip()
        if parent_id:
            nodes = [node for node in nodes if str(node.get("parent_node_id") or "") == parent_id]

    label = _exact_text(selector.get("label"))
    if label:
        nodes = [node for node in nodes if _exact_text(node.get("label")) == label]
    path_value = selector.get("path_json") if "path_json" in selector else selector.get("path")
    if path_value is not None:
        path = [_exact_text(item) for item in list(path_value or [])]
        nodes = [
            node
            for node in nodes
            if [_exact_text(item) for item in node.get("path_json") or []] == path
        ]
    return nodes


_NUMBERED_LABEL_PREFIX_RE = re.compile(
    r"^(?:第\s*[一二三四五六七八九十百千零〇0-9]+\s*[章节篇部]|"
    r"[一二三四五六七八九十百千零〇]+[、.．]|"
    r"[（(][一二三四五六七八九十百千零〇0-9]+[）)]|"
    r"\d+(?:\.\d+){0,7}[、.．]?)\s*"
)


def _label_aliases(value: Any) -> tuple[str, ...]:
    label = str(value or "").strip()
    aliases = [_exact_text(label)]
    stripped = _NUMBERED_LABEL_PREFIX_RE.sub("", label).strip()
    if stripped:
        aliases.append(_exact_text(stripped))
    return tuple(dict.fromkeys(alias for alias in aliases if len(alias) >= 2))


def exact_anchor_selector_from_question(
    structure_annotation: dict[str, Any],
    *,
    kind: str,
    question: str,
) -> dict[str, Any]:
    """Resolve only exact label aliases; preserve zero/multi-match semantics."""
    normalized_kind = "list" if str(kind or "") == "list_group" else str(kind or "")
    question_text = _exact_text(question)
    sections = {
        str(node.get("structure_node_id") or ""): node
        for node in structure_annotation.get("structure_nodes") or []
        if isinstance(node, dict) and str(node.get("node_kind") or "") == "section"
    }
    candidates: list[str] = []
    if normalized_kind == "section":
        for node_id, node in sections.items():
            if any(alias in question_text for alias in _label_aliases(node.get("label"))):
                candidates.append(node_id)
    elif normalized_kind == "list":
        list_nodes = [
            node
            for node in structure_annotation.get("structure_nodes") or []
            if isinstance(node, dict) and str(node.get("node_kind") or "") == "list_group"
        ]
        for node in list_nodes:
            parent = sections.get(str(node.get("parent_node_id") or ""))
            if parent and any(
                alias in question_text for alias in _label_aliases(parent.get("label"))
            ):
                candidates.append(str(node.get("structure_node_id") or ""))
        if not candidates and len(list_nodes) == 1:
            candidates = [str(list_nodes[0].get("structure_node_id") or "")]
    return {"candidate_node_ids": list(dict.fromkeys(value for value in candidates if value))}


def _span_units(
    annotation: dict[str, Any],
    node: dict[str, Any],
) -> list[dict[str, Any]]:
    start = node.get("start_unit_order")
    end = node.get("end_unit_order")
    if not isinstance(start, int) or not isinstance(end, int) or end < start:
        return []
    return sorted(
        (
            item
            for item in annotation.get("unit_annotations") or []
            if isinstance(item, dict)
            and isinstance(item.get("unit_order"), int)
            and start <= int(item["unit_order"]) <= end
        ),
        key=lambda item: (int(item["unit_order"]), str(item.get("source_unit_id") or "")),
    )


def _record_for_chunk(chunk: dict[str, Any], scope: dict[str, str]) -> dict[str, Any]:
    evidence = str(chunk.get("evidence_text") or "")
    return {
        "unit_id": str(chunk.get("chunk_id") or ""),
        "unit_kind": "projection_chunk",
        "chunk_id": str(chunk.get("chunk_id") or ""),
        "source_unit_id": str(chunk.get("source_unit_id") or ""),
        **scope,
        "page_no": chunk.get("page_no"),
        "paragraph_id": chunk.get("paragraph_id"),
        "locator": (chunk.get("source_ref") or {}).get("locator"),
        "evidence_text": evidence,
        "quote_text": evidence,
        "matched_excerpt": evidence,
        "evidence_text_hash": str(chunk.get("evidence_text_hash") or ""),
        # Search data may be retained for audit, but never occupies quote_text.
        "search_text": str(chunk.get("search_text") or ""),
        "search_context": str(chunk.get("search_context") or ""),
        "source_ref": dict(chunk.get("source_ref") or {}),
    }


def execute_section_or_list_exhaustive(
    *,
    document_ir: dict[str, Any],
    structure_annotation: dict[str, Any],
    retrieval_projection: dict[str, Any],
    kind: str,
    anchor_selector: dict[str, Any],
    document_scope_count: int = 1,
) -> dict[str, Any]:
    """Enumerate one exact section or list group without semantic retrieval."""
    if int(document_scope_count) != 1:
        return multi_document_exhaustive_limitation()
    normalized_kind = "list" if str(kind or "") == "list_group" else str(kind or "")
    if normalized_kind not in {"section", "list"}:
        return structural_limitation("structural_traversal_kind_unsupported")
    try:
        validate_document_structure_annotation(
            structure_annotation,
            document_ir=document_ir,
        )
        validate_document_retrieval_projection_v3(
            retrieval_projection,
            document_ir=document_ir,
            structure_annotation=structure_annotation,
        )
    except (StructureAnnotationError, ProjectionV3Error, ValueError):
        return structural_limitation("structural_artifact_verification_failed")

    scope = _scope(document_ir, structure_annotation, retrieval_projection)
    if (
        str(retrieval_projection.get("source_document_id") or "")
        != scope["source_document_id"]
        or str(retrieval_projection.get("parse_run_id") or "") != scope["parse_run_id"]
        or str(retrieval_projection.get("document_ir_hash") or "")
        != scope["document_ir_hash"]
    ):
        return structural_limitation("structural_artifact_scope_mismatch")

    matches = _find_nodes(
        structure_annotation,
        kind=normalized_kind,
        selector=dict(anchor_selector or {}),
    )
    if len(matches) != 1:
        return structural_limitation(
            "structural_anchor_not_found" if not matches else "structural_anchor_ambiguous"
        )
    node = matches[0]
    from app.services.document_ocr_quality import EXCLUDED_PAGES
    if node.get("start_page_number") in (retrieval_projection.get("chunk_policy") or {}).get(EXCLUDED_PAGES, []):
        return structural_limitation("structural_anchor_unresolved")
    eligibility = str(node.get("eligibility") or "")
    if eligibility == "unresolved":
        return structural_limitation("structural_anchor_unresolved")
    if eligibility != "exhaustive_eligible":
        return structural_limitation("structural_anchor_not_exhaustive")
    units = _span_units(structure_annotation, node)
    if not units:
        return structural_limitation("structural_anchor_span_invalid")
    unresolved = [
        str(item.get("source_unit_id") or "")
        for item in units
        if str(item.get("resolution_status") or "") != "resolved"
    ]
    if unresolved:
        return structural_limitation("structural_span_unresolved")

    coverage_by_key = {
        (str(item.get("unit_kind") or ""), str(item.get("unit_id") or "")): item
        for item in retrieval_projection.get("unit_coverage") or []
        if isinstance(item, dict)
    }
    chunks_by_id = {
        str(item.get("chunk_id") or ""): item
        for item in retrieval_projection.get("chunks") or []
        if isinstance(item, dict) and str(item.get("chunk_id") or "")
    }
    expected: list[str] = []
    returned: list[str] = []
    empty: list[str] = []
    unknown: list[str] = []
    partial: list[str] = []
    hashes: dict[str, str] = {}
    records: list[dict[str, Any]] = []
    ledger: list[dict[str, Any]] = []

    for unit in units:
        key = (str(unit.get("unit_kind") or ""), str(unit.get("unit_id") or ""))
        coverage = coverage_by_key.get(key)
        source_unit_id = str(unit.get("source_unit_id") or "")
        if coverage is None:
            expected.append(source_unit_id)
            unknown.append(source_unit_id)
            hashes[source_unit_id] = _canonical_hash({"unit": unit, "coverage": None})
            ledger.append({"source_unit_id": source_unit_id, "state": "unknown_unparsed"})
            continue
        chunk_ids = [str(value) for value in coverage.get("chunk_ids") or [] if str(value)]
        if str(coverage.get("status") or "") == "returned" and chunk_ids:
            missing_chunks = [value for value in chunk_ids if value not in chunks_by_id]
            if missing_chunks:
                expected.append(source_unit_id)
                unknown.append(source_unit_id)
                hashes[source_unit_id] = _canonical_hash(coverage)
                ledger.append({"source_unit_id": source_unit_id, "state": "unknown_unparsed"})
                continue
            for chunk_id in chunk_ids:
                chunk = chunks_by_id[chunk_id]
                expected.append(chunk_id)
                returned.append(chunk_id)
                hashes[chunk_id] = str(chunk.get("evidence_text_hash") or "")
                records.append(_record_for_chunk(chunk, scope))
            ledger.append(
                {
                    "source_unit_id": source_unit_id,
                    "state": "returned",
                    "chunk_ids": chunk_ids,
                }
            )
            continue
        expected.append(source_unit_id)
        hashes[source_unit_id] = _canonical_hash(coverage)
        reason = str(coverage.get("reason") or "")
        if reason in {"empty_source_unit", "no_retrievable_content", "no_retrievable_table_content"}:
            empty.append(source_unit_id)
            state = "empty_observed"
        else:
            partial.append(source_unit_id)
            state = "partial"
        ledger.append({"source_unit_id": source_unit_id, "state": state, "reason": reason})

    receipt = issue_structural_receipt(
        kind=normalized_kind,
        exact_document_scope=scope,
        anchor_identity={
            "structure_node_id": str(node.get("structure_node_id") or ""),
            "node_kind": str(node.get("node_kind") or ""),
            "label": str(node.get("label") or ""),
            "path_json": list(node.get("path_json") or []),
        },
        predicate={"operation": "exact_annotation_span"},
        expected_unit_ids=expected,
        returned_unit_ids=returned,
        empty_observed_unit_ids=empty,
        unknown_unparsed_unit_ids=unknown,
        partial_unit_ids=partial,
        unit_hashes=hashes,
        traversal_ledger=ledger,
    )
    return structural_result(receipt=receipt, records=records)


__all__ = [
    "exact_anchor_selector_from_question",
    "execute_section_or_list_exhaustive",
]
