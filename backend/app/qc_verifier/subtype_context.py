"""Subtype resolution helpers for Chart QC verifier logic."""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any


def _as_subtype(value: Any) -> str | None:
    text = str(value or "").strip()
    return text or None


def _iter_trigger_conditions(finding: dict[str, Any]) -> Iterable[dict[str, Any]]:
    trigger_conditions = finding.get("trigger_conditions")
    if isinstance(trigger_conditions, dict):
        yield trigger_conditions
        return
    if isinstance(trigger_conditions, list):
        for item in trigger_conditions:
            if isinstance(item, dict):
                yield item


def _lookup_context_map(
    finding: dict[str, Any],
    context: dict[str, Any],
    *,
    map_name: str,
    key_fields: tuple[str, ...],
) -> str | None:
    mapping = context.get(map_name)
    if not isinstance(mapping, dict):
        return None
    for key_field in key_fields:
        key = _as_subtype(finding.get(key_field))
        if not key:
            continue
        subtype = _as_subtype(mapping.get(key))
        if subtype:
            return subtype
    return None


def resolve_document_subtype_for_finding(
    finding: dict[str, Any],
    qc_verifier_context: dict[str, Any] | None = None,
) -> str | None:
    """Resolve an explicitly supplied document subtype for a finding.

    This function intentionally does not infer subtype from title, filename, or
    text. Blank subtype strings are treated as missing.
    """
    for key in ("document_subtype", "_document_subtype"):
        subtype = _as_subtype(finding.get(key))
        if subtype:
            return subtype

    for trigger in _iter_trigger_conditions(finding):
        for key in ("document_subtype", "subtype_hint"):
            subtype = _as_subtype(trigger.get(key))
            if subtype:
                return subtype

    context = qc_verifier_context if isinstance(qc_verifier_context, dict) else {}
    if not context:
        return None

    lookups = (
        (
            "document_subtype_by_finding_id",
            ("finding_id", "_finding_id"),
        ),
        (
            "document_subtype_by_section_id",
            ("section_id", "_section_id"),
        ),
        (
            "document_subtype_by_chart_document_id",
            ("chart_document_id", "_chart_document_id"),
        ),
        (
            "document_subtype_by_source_file_id",
            ("source_file_id", "_source_file_id"),
        ),
    )
    for map_name, key_fields in lookups:
        subtype = _lookup_context_map(
            finding,
            context,
            map_name=map_name,
            key_fields=key_fields,
        )
        if subtype:
            return subtype

    return None
