"""Shared evidence validity helpers.

Single source of truth for determining whether an evidence item
should be counted as "valid" for gate / citation / reporting purposes.
"""
from __future__ import annotations

from typing import Any


_KB_SOURCE_KINDS = {"kb", "kb_chunk", "kb_doc"}
_CASE_SOURCE_KINDS = {"case", "chart", "chart_document", "chart_section", "table_cell"}


def normalize_evidence_source_scope(item: dict[str, Any]) -> str:
    """Normalize persisted and runtime source names to the display scope.

    Newer finding/artifact paths may carry granular ``source_kind`` values such
    as ``chart_section`` or ``kb_chunk`` while older report/export code expects
    the two stable scopes: ``case`` and ``kb``.
    """
    if not isinstance(item, dict):
        return ""
    raw_scope = str(item.get("source_scope") or "").strip().lower()
    if raw_scope in _KB_SOURCE_KINDS:
        return "kb"
    if raw_scope in _CASE_SOURCE_KINDS:
        return "case"
    raw_kind = str(item.get("source_kind") or "").strip().lower()
    if raw_kind in _KB_SOURCE_KINDS:
        return "kb"
    if raw_kind in _CASE_SOURCE_KINDS:
        return "case"
    return raw_scope


def has_conflicting_chunk_identity(item: dict[str, Any]) -> bool:
    """True when a KB evidence names two different chunks (D11 fail-closed).

    The canonical builder emits one id that lands in ``kb_chunks.kb_chunk_id``,
    ``retrieval_chunks.chunk_id`` and the Qdrant payload alike, so a row where
    ``kb_chunk_id`` and ``source_chunk_id`` disagree means something downstream
    renumbered the chunk. Such an anchor cannot be previewed back to the text it
    claims, so it must not satisfy an evidence gate.
    """
    if not isinstance(item, dict):
        return False
    kb_chunk_id = str(item.get("kb_chunk_id") or "").strip()
    source_chunk_id = str(item.get("source_chunk_id") or "").strip()
    return bool(kb_chunk_id and source_chunk_id and kb_chunk_id != source_chunk_id)


def is_valid_evidence_item(item: dict[str, Any]) -> bool:
    """Return True if the evidence item should count as valid.

    Excludes:
    - Items flagged as cross-domain (runtime ``_cross_domain`` or persisted ``is_cross_domain``).
    - Items with empty/missing ``source_scope``.
    - KB items whose two chunk ids disagree (D11 version/identity conflict).
    """
    if not isinstance(item, dict):
        return False
    if item.get("_cross_domain") or item.get("is_cross_domain"):
        return False
    scope = normalize_evidence_source_scope(item)
    if not scope:
        return False
    if scope == "kb" and has_conflicting_chunk_identity(item):
        return False
    return True


def has_valid_case_and_kb(finding: dict[str, Any]) -> tuple[bool, bool]:
    """Check for valid case and kb evidence on a finding.

    Returns (has_case, has_kb) using only valid evidence items.
    """
    case = False
    kb = False
    for item in finding.get("evidence") or []:
        if not is_valid_evidence_item(item):
            continue
        scope = normalize_evidence_source_scope(item)
        if scope == "case":
            case = True
        elif scope == "kb":
            kb = True
    return case, kb
