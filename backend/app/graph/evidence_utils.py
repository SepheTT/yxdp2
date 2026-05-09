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


def is_valid_evidence_item(item: dict[str, Any]) -> bool:
    """Return True if the evidence item should count as valid.

    Excludes:
    - Items flagged as cross-domain (runtime ``_cross_domain`` or persisted ``is_cross_domain``).
    - Items with empty/missing ``source_scope``.
    """
    if not isinstance(item, dict):
        return False
    if item.get("_cross_domain") or item.get("is_cross_domain"):
        return False
    scope = normalize_evidence_source_scope(item)
    if not scope:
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
