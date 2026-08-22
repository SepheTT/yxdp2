"""Deterministic, non-citable semantic retrieval units for Document RAG.

Canonical projection chunks remain the only evidence objects.  This module
groups those atoms into search documents that are complete enough for lexical
and vector retrieval, then records the exact ordered atom membership used to
hydrate citations after a match.
"""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Any, Iterable

from app.services.document_distillation_scope import canonical_hash
from app.services.document_ingest_contract import analyze_search_text, unicode_tokenizer_v1
from app.services.document_retrieval_projection_service import chunk_text_hash
from app.services.document_structure_contract import graph_qa_eligible


SEMANTIC_SEARCH_UNIT_BUILDER_VERSION = "document_semantic_search_unit/v4"
SEMANTIC_SEARCH_UNIT_TIER = "semantic_search_unit"
MAX_UNIT_TOKENS = 640
MAX_UNIT_MEMBERS = 8
MAX_FLOW_PATH_NODES = 6
MAX_FLOW_PATHS = 32
MAX_FLOW_UNITS_PER_FIGURE = 96

_RECOMMENDATION_MARKERS = (
    "优化建议",
    "推荐意见",
    "专家建议",
    "推荐强度",
    "证据等级",
    "证据质量",
    "同意率",
    "共识率",
)


class SemanticSearchUnitError(ValueError):
    pass


def _compact(value: Any) -> str:
    return " ".join(str(value or "").split())


def _token_count(text: str) -> int:
    return len(unicode_tokenizer_v1(str(text or "")))


def _member(chunk: dict[str, Any], order: int, role: str) -> dict[str, Any]:
    return {
        "projection_id": str(chunk.get("projection_id") or ""),
        "member_chunk_id": str(chunk.get("chunk_id") or ""),
        "member_order": int(order),
        "membership_role": str(role),
        "member_evidence_text_hash": str(chunk.get("evidence_text_hash") or ""),
    }


def _unit_id(
    *, projection_id: str, unit_kind: str, members: list[dict[str, Any]], search_text_hash: str
) -> str:
    digest = canonical_hash(
        {
            "projection_id": projection_id,
            "unit_kind": unit_kind,
            "members": [
                [
                    item["member_chunk_id"],
                    item["member_evidence_text_hash"],
                    item["membership_role"],
                ]
                for item in members
            ],
            "search_text_hash": search_text_hash,
            "builder_version": SEMANTIC_SEARCH_UNIT_BUILDER_VERSION,
        }
    )[7:47]
    return f"dsu_{digest}"


def _emit_unit(
    *,
    projection: dict[str, Any],
    unit_kind: str,
    chunks: list[dict[str, Any]],
    roles: list[str],
    search_text: str,
    short_unit_reason: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not chunks or len(chunks) != len(roles):
        raise SemanticSearchUnitError("semantic_search_unit_members_invalid")
    if len(chunks) > MAX_UNIT_MEMBERS:
        raise SemanticSearchUnitError("semantic_search_unit_member_budget_exceeded")
    projection_id = str(projection.get("projection_id") or "")
    normalized_text = _compact(search_text)
    if not projection_id or not normalized_text:
        raise SemanticSearchUnitError("semantic_search_unit_required_field_missing")
    search_hash = chunk_text_hash(normalized_text)
    memberships = [_member(chunk, index, roles[index]) for index, chunk in enumerate(chunks)]
    search_unit_id = _unit_id(
        projection_id=projection_id,
        unit_kind=unit_kind,
        members=memberships,
        search_text_hash=search_hash,
    )
    page_values = [
        int(chunk["page_no"])
        for chunk in chunks
        if isinstance(chunk.get("page_no"), int) and not isinstance(chunk.get("page_no"), bool)
    ]
    first = chunks[0]
    unit = {
        "search_unit_id": search_unit_id,
        "chunk_id": search_unit_id,
        "projection_id": projection_id,
        "source_document_id": str(projection.get("source_document_id") or first.get("doc_id") or ""),
        "doc_id": str(projection.get("source_document_id") or first.get("doc_id") or ""),
        "parse_run_id": str(projection.get("parse_run_id") or first.get("parse_run_id") or ""),
        "run_id": str(projection.get("parse_run_id") or first.get("parse_run_id") or ""),
        "structure_annotation_id": str(projection.get("structure_annotation_id") or ""),
        "unit_kind": unit_kind,
        "builder_version": SEMANTIC_SEARCH_UNIT_BUILDER_VERSION,
        "retrieval_tier": SEMANTIC_SEARCH_UNIT_TIER,
        "search_text": normalized_text,
        "search_text_hash": search_hash,
        "lexical_text": analyze_search_text(normalized_text),
        "section_path_json": list(first.get("section_path_json") or []),
        "page_no": min(page_values) if page_values else None,
        "page_start": min(page_values) if page_values else None,
        "page_end": max(page_values) if page_values else None,
        "member_count": len(chunks),
        "member_chunk_ids": [str(chunk["chunk_id"]) for chunk in chunks],
        "token_count": _token_count(normalized_text),
        "short_unit_reason": short_unit_reason,
        "is_citable": False,
        "evidence_text": None,
        "evidence_text_hash": None,
        "source_ref": None,
        "text": normalized_text,
        "text_hash": search_hash,
        "paragraph_id": f"semantic-unit:{search_unit_id}",
        "doc_title": first.get("doc_title"),
        "doc_version": first.get("doc_version"),
        "file_id": first.get("file_id"),
        "visibility_scope": first.get("visibility_scope") or "user",
        "owner_user_id": first.get("owner_user_id"),
        "folder_id": first.get("folder_id"),
        "lifecycle_status": "staged",
        "is_searchable": False,
    }
    for membership in memberships:
        membership["search_unit_id"] = search_unit_id
    return unit, memberships


def _bounded_groups(chunks: Iterable[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_tokens = 0
    for chunk in chunks:
        tokens = max(1, int(chunk.get("token_count") or _token_count(chunk.get("evidence_text") or "")))
        if current and (len(current) >= MAX_UNIT_MEMBERS or current_tokens + tokens > MAX_UNIT_TOKENS):
            groups.append(current)
            current = []
            current_tokens = 0
        current.append(chunk)
        current_tokens += tokens
    if current:
        groups.append(current)
    return groups


def _is_reference_chunk(chunk: dict[str, Any]) -> bool:
    path = [_compact(item).casefold() for item in chunk.get("section_path_json") or []]
    text = _compact(chunk.get("evidence_text")).casefold()
    reference_labels = {"参考文献", "references", "reference", "bibliography"}
    if any(label in reference_labels or label.startswith("参考文献") for label in path):
        return True
    return str(chunk.get("chunk_kind") or "") == "heading" and (
        text in reference_labels or text.startswith("参考文献")
    )


def _is_recommendation_metadata_chunk(chunk: dict[str, Any]) -> bool:
    text = _compact(chunk.get("evidence_text"))
    return bool(text) and any(text.startswith(marker) for marker in _RECOMMENDATION_MARKERS)


def _is_recommendation_metadata_group(group: list[dict[str, Any]]) -> bool:
    return bool(group) and all(_is_recommendation_metadata_chunk(chunk) for chunk in group)


def _group_fits(chunks: list[dict[str, Any]]) -> bool:
    return len(chunks) <= MAX_UNIT_MEMBERS and sum(
        max(1, int(chunk.get("token_count") or _token_count(chunk.get("evidence_text") or "")))
        for chunk in chunks
    ) <= MAX_UNIT_TOKENS


def _prose_units(projection: dict[str, Any], excluded_ids: set[str]) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    chunks = [
        chunk
        for chunk in projection.get("chunks") or []
        if str(chunk.get("chunk_id") or "") not in excluded_ids
        and str(chunk.get("chunk_kind") or "") in {"heading", "body", "list"}
        and not _is_reference_chunk(chunk)
    ]
    by_parent: dict[str, list[dict[str, Any]]] = defaultdict(list)
    parent_order: list[str] = []
    for chunk in chunks:
        key = str(chunk.get("semantic_parent_id") or f"orphan:{chunk.get('chunk_id')}")
        if key not in by_parent:
            parent_order.append(key)
        by_parent[key].append(chunk)
    raw_groups: list[list[dict[str, Any]]] = []
    for parent_id in parent_order:
        raw_groups.extend(_bounded_groups(by_parent[parent_id]))

    # A heading is retrieval context, not a standalone fact.  Carry an
    # all-heading group forward into the next content group; if no content
    # follows, omit it from the semantic layer while keeping its canonical atom.
    # Recommendation metadata behaves symmetrically in the other direction: it
    # augments the preceding complete content group and never becomes a primary
    # search document by itself.
    normalized_groups: list[list[dict[str, Any]]] = []
    pending_headings: list[dict[str, Any]] = []
    pending_metadata: list[dict[str, Any]] = []
    for raw_group in raw_groups:
        group = [chunk for chunk in raw_group if _compact(chunk.get("evidence_text"))]
        if not group:
            continue
        if all(str(chunk.get("chunk_kind") or "") == "heading" for chunk in group):
            pending_headings.extend(group)
            pending_headings = pending_headings[-MAX_UNIT_MEMBERS:]
            continue
        if _is_recommendation_metadata_group(group):
            if normalized_groups and _group_fits([*normalized_groups[-1], *group]):
                normalized_groups[-1].extend(group)
            else:
                pending_metadata.extend(group)
                pending_metadata = pending_metadata[-MAX_UNIT_MEMBERS:]
            continue
        prefixes = [*pending_headings, *pending_metadata]
        pending_headings = []
        pending_metadata = []
        while prefixes and not _group_fits([*prefixes, *group]):
            prefixes.pop(0)
        normalized_groups.append([*prefixes, *group])

    output: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for group in normalized_groups:
        body = [_compact(chunk.get("evidence_text")) for chunk in group if _compact(chunk.get("evidence_text"))]
        if not body:
            continue
        combined = "\n".join(body)
        kind = "recommendation" if any(marker in combined for marker in _RECOMMENDATION_MARKERS) else "prose"
        section_path = [str(item) for item in group[0].get("section_path_json") or [] if str(item).strip()]
        # Retrieval text should lead with the actual recommendation/fact, then
        # append confidence metadata.  Membership stays in source order for
        # faithful hydration and citations.
        if kind == "recommendation":
            section_path = [
                item
                for item in section_path
                if not any(_compact(item).startswith(marker) for marker in _RECOMMENDATION_MARKERS)
            ]
            substantive = [
                _compact(chunk.get("evidence_text"))
                for chunk in group
                if not _is_recommendation_metadata_chunk(chunk)
                and _compact(chunk.get("evidence_text"))
            ]
            metadata = [
                _compact(chunk.get("evidence_text"))
                for chunk in group
                if _is_recommendation_metadata_chunk(chunk)
            ]
            ordered_body = "\n".join([*substantive, *metadata])
        else:
            ordered_body = combined
        search_text = "\n".join([*section_path[-3:], ordered_body])
        short_reason = "complete_short_fact" if _token_count(search_text) < 20 else None
        output.append(
            _emit_unit(
                projection=projection,
                unit_kind=kind,
                chunks=group,
                roles=["heading" if str(chunk.get("chunk_kind") or "") == "heading" else "content" for chunk in group],
                search_text=search_text,
                short_unit_reason=short_reason,
            )
        )
    return output


def _table_units(projection: dict[str, Any]) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    by_table: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for chunk in projection.get("chunks") or []:
        ref = chunk.get("source_ref") if isinstance(chunk.get("source_ref"), dict) else {}
        table_id = str(ref.get("table_id") or "")
        if table_id:
            by_table[table_id].append(chunk)
    output: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for table_chunks in by_table.values():
        captions = [chunk for chunk in table_chunks if str(chunk.get("chunk_kind") or "") == "table_caption"]
        notes = [chunk for chunk in table_chunks if str(chunk.get("chunk_kind") or "") == "table_footnote"]
        for row in [chunk for chunk in table_chunks if str(chunk.get("chunk_kind") or "") == "table_row"]:
            members = [*captions[:2], row, *notes[: max(0, MAX_UNIT_MEMBERS - len(captions[:2]) - 1)]]
            roles = ["caption"] * len(captions[:2]) + ["row"] + ["footnote"] * (len(members) - len(captions[:2]) - 1)
            note_text = "；".join(_compact(item.get("evidence_text")) for item in notes if _compact(item.get("evidence_text")))
            search_text = _compact(row.get("search_text") or row.get("evidence_text"))
            if note_text:
                search_text = f"{search_text} 表注：{note_text}"
            output.append(
                _emit_unit(
                    projection=projection,
                    unit_kind="table_row",
                    chunks=members,
                    roles=roles,
                    search_text=search_text,
                )
            )
    return output


def _flow_units(
    projection: dict[str, Any], document_ir: dict[str, Any]
) -> list[tuple[dict[str, Any], list[dict[str, Any]]]]:
    chunks = list(projection.get("chunks") or [])
    node_chunks: dict[tuple[str, str], dict[str, Any]] = {}
    edge_chunks: dict[tuple[str, str], dict[str, Any]] = {}
    for chunk in chunks:
        ref = chunk.get("source_ref") if isinstance(chunk.get("source_ref"), dict) else {}
        figure_id = str(ref.get("figure_id") or "")
        if ref.get("unit_kind") == "figure_node":
            node_chunks[(figure_id, str(ref.get("node_id") or ""))] = chunk
        elif ref.get("unit_kind") == "figure_edge":
            edge_chunks[(figure_id, str(ref.get("edge_id") or ""))] = chunk
    output: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for figure in document_ir.get("figures") or []:
        if not isinstance(figure, dict) or not graph_qa_eligible(figure):
            continue
        figure_id = str(figure.get("figure_id") or "")
        nodes = {
            str(node.get("node_id") or ""): node
            for node in document_ir.get("figure_nodes") or []
            if str(node.get("figure_id") or "") == figure_id
        }
        edges = [
            edge
            for edge in document_ir.get("figure_edges") or []
            if str(edge.get("figure_id") or "") == figure_id
        ]
        outgoing: dict[str, list[dict[str, Any]]] = defaultdict(list)
        incoming: set[str] = set()
        for edge in edges:
            outgoing[str(edge.get("from_node_id") or "")].append(edge)
            incoming.add(str(edge.get("to_node_id") or ""))
            edge_chunk = edge_chunks.get((figure_id, str(edge.get("edge_id") or "")))
            if not edge_chunk:
                continue
            member_pairs = [
                ("source_node", node_chunks.get((figure_id, str(edge.get("from_node_id") or "")))),
                ("edge", edge_chunk),
                ("target_node", node_chunks.get((figure_id, str(edge.get("to_node_id") or "")))),
            ]
            roles = [role for role, item in member_pairs if item is not None]
            member_chunks = [item for _role, item in member_pairs if item is not None]
            output.append(
                _emit_unit(
                    projection=projection,
                    unit_kind="flow_edge",
                    chunks=member_chunks,
                    roles=roles,
                    search_text=str(edge_chunk.get("search_text") or edge_chunk.get("evidence_text") or ""),
                )
            )
        starts = sorted(node_id for node_id in nodes if node_id not in incoming)
        queue: deque[tuple[list[str], list[dict[str, Any]]]] = deque(( [start], [] ) for start in starts)
        paths = 0
        while queue and paths < MAX_FLOW_PATHS and len(output) < MAX_FLOW_UNITS_PER_FIGURE:
            node_path, edge_path = queue.popleft()
            current = node_path[-1]
            next_edges = sorted(
                outgoing.get(current, []),
                key=lambda edge: (
                    _compact(edge.get("condition_label")),
                    str(edge.get("to_node_id") or ""),
                    str(edge.get("edge_id") or ""),
                ),
            )
            if not next_edges and edge_path:
                member_chunks = [
                    edge_chunks[(figure_id, str(edge.get("edge_id") or ""))]
                    for edge in edge_path
                    if (figure_id, str(edge.get("edge_id") or "")) in edge_chunks
                ]
                if 1 < len(member_chunks) <= MAX_UNIT_MEMBERS:
                    statements = [_compact(chunk.get("search_text") or chunk.get("evidence_text")) for chunk in member_chunks]
                    output.append(
                        _emit_unit(
                            projection=projection,
                            unit_kind="flow_path",
                            chunks=member_chunks,
                            roles=["path_edge"] * len(member_chunks),
                            search_text="；然后".join(statements),
                        )
                    )
                    paths += 1
                continue
            if len(node_path) >= MAX_FLOW_PATH_NODES:
                continue
            for edge in next_edges:
                target = str(edge.get("to_node_id") or "")
                if not target or target in node_path:
                    continue
                queue.append(([*node_path, target], [*edge_path, edge]))
    return output


def build_semantic_search_units(
    projection: dict[str, Any], *, document_ir: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build deterministic Search Units and ordered membership rows."""
    if not str(projection.get("projection_id") or ""):
        raise SemanticSearchUnitError("projection_id_required")
    structured_ids: set[str] = set()
    for chunk in projection.get("chunks") or []:
        if str(chunk.get("chunk_kind") or "") in {
            "table_caption",
            "table_row",
            "table_footnote",
            "figure_node",
            "figure_edge",
        }:
            structured_ids.add(str(chunk.get("chunk_id") or ""))
    built = [
        *_prose_units(projection, structured_ids),
        *_table_units(projection),
        *_flow_units(projection, document_ir),
    ]
    units = [unit for unit, _members in built]
    memberships = [member for _unit, members in built for member in members]
    if len(units) != len({str(unit.get("search_unit_id") or "") for unit in units}):
        raise SemanticSearchUnitError("semantic_search_unit_id_collision")
    validate_semantic_search_units(projection, units=units, memberships=memberships)
    return units, memberships


def validate_semantic_search_units(
    projection: dict[str, Any], *, units: list[dict[str, Any]], memberships: list[dict[str, Any]]
) -> None:
    projection_id = str(projection.get("projection_id") or "")
    chunks = {str(chunk.get("chunk_id") or ""): chunk for chunk in projection.get("chunks") or []}
    membership_by_unit: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for membership in memberships:
        membership_by_unit[str(membership.get("search_unit_id") or "")].append(membership)
    for unit in units:
        unit_id = str(unit.get("search_unit_id") or "")
        if str(unit.get("projection_id") or "") != projection_id:
            raise SemanticSearchUnitError("semantic_search_unit_projection_mismatch")
        if unit.get("is_citable") is not False or unit.get("source_ref") not in (None, ""):
            raise SemanticSearchUnitError("semantic_search_unit_citation_leak")
        if str(unit.get("retrieval_tier") or "") != SEMANTIC_SEARCH_UNIT_TIER:
            raise SemanticSearchUnitError("semantic_search_unit_tier_invalid")
        if chunk_text_hash(str(unit.get("search_text") or "")) != str(unit.get("search_text_hash") or ""):
            raise SemanticSearchUnitError("semantic_search_unit_hash_mismatch")
        ordered = sorted(membership_by_unit.get(unit_id, []), key=lambda item: int(item.get("member_order") or 0))
        if [int(item.get("member_order") or 0) for item in ordered] != list(range(len(ordered))):
            raise SemanticSearchUnitError("semantic_search_unit_member_order_invalid")
        if len(ordered) != int(unit.get("member_count") or 0) or not ordered:
            raise SemanticSearchUnitError("semantic_search_unit_member_count_mismatch")
        for member in ordered:
            chunk = chunks.get(str(member.get("member_chunk_id") or ""))
            if chunk is None or str(member.get("projection_id") or "") != projection_id:
                raise SemanticSearchUnitError("semantic_search_unit_dangling_member")
            if str(member.get("member_evidence_text_hash") or "") != str(chunk.get("evidence_text_hash") or ""):
                raise SemanticSearchUnitError("semantic_search_unit_member_hash_mismatch")
