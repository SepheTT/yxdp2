"""Shared evidence validity helpers.

Single source of truth for determining whether an evidence item
should be counted as "valid" for gate / citation / reporting purposes.
"""
from __future__ import annotations

from typing import Any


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
    scope = str(item.get("source_scope") or "").strip().lower()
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
        scope = str(item.get("source_scope") or "").lower()
        if scope == "case":
            case = True
        elif scope == "kb":
            kb = True
    return case, kb
