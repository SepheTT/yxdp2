"""build_extension_facts — extract section-aware extension facts.

Consumes:
  - document_sections_bundle (from build_document_sections)
  - skill_authoring_bundle (section_schema → semantic_roles, facts_contract)

Produces:
  - extension_facts (per review_type)
  - extension_facts_status ("ready" | "partial" | "skipped")

Extension facts are section-aware: they use semantic_roles to find relevant
sections, then apply an extractor to produce structured output.

V1 extractor modes (no LLM calls):
  - derive_from_sections: derive from document_sections_bundle metadata
  - aggregate_section_text: collect text from matching sections
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from app.graph.state import GraphState

logger = logging.getLogger(__name__)

_FACTS_REGISTRY_PATH = (
    Path(__file__).resolve().parents[2] / "chart_platform" / "presets" / "facts" / "registry.json"
)

_registry_cache: dict[str, Any] | None = None


def _load_facts_registry() -> dict[str, Any]:
    global _registry_cache
    if _registry_cache is not None:
        return _registry_cache
    with _FACTS_REGISTRY_PATH.open("r", encoding="utf-8") as fp:
        _registry_cache = json.load(fp)
    return _registry_cache


def _get_extension_def(extension_id: str) -> dict[str, Any] | None:
    registry = _load_facts_registry()
    for ext in registry.get("extensions") or []:
        if ext.get("extension_id") == extension_id:
            return ext
    return None


def _resolve_enabled_extensions(facts_contract: dict[str, Any] | None) -> list[str]:
    """Get list of enabled extension IDs from facts_contract."""
    if not isinstance(facts_contract, dict):
        return []
    enabled = facts_contract.get("enabled_extensions")
    if isinstance(enabled, list):
        return [str(e).strip() for e in enabled if str(e).strip()]
    # Default: if facts_contract exists but no explicit list, enable document_structure
    return ["document_structure_facts_v1"]


def _build_section_type_to_roles(
    section_schema: dict[str, Any] | None,
) -> dict[str, list[str]]:
    """Build section_type → semantic_roles mapping from the active section_schema.

    Reads roles directly from the schema definition, so custom schemas with
    renamed section_types or different roles work correctly.
    """
    mapping: dict[str, list[str]] = {}
    if not isinstance(section_schema, dict):
        return mapping
    for section_def in section_schema.get("sections") or []:
        if not isinstance(section_def, dict):
            continue
        section_type = str(section_def.get("section_type") or "").strip()
        if not section_type:
            continue
        roles = [
            str(r).strip()
            for r in (section_def.get("semantic_roles") or [])
            if str(r).strip()
        ]
        if roles:
            mapping[section_type] = roles
    return mapping


def _build_role_to_sections_map(
    document_bundle: dict[str, Any],
    section_schema: dict[str, Any] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Build a mapping from semantic_role → list of sections.

    Reads semantic_roles from section_schema (not a hard-coded map).
    A section may have multiple roles, but each (section_index, role) pair
    appears only once.
    """
    type_to_roles = _build_section_type_to_roles(section_schema)

    role_map: dict[str, list[dict[str, Any]]] = {}
    section_files = document_bundle.get("section_files") or []
    scan_summary = document_bundle.get("scan_summary") or {}
    summary_sections = scan_summary.get("sections") or []

    meta_by_index: dict[int, dict[str, Any]] = {}
    for meta in summary_sections:
        if isinstance(meta, dict):
            meta_by_index[int(meta.get("index") or 0)] = meta

    for section in section_files:
        if not isinstance(section, dict):
            continue
        idx = int(section.get("index") or 0)
        meta = meta_by_index.get(idx, {})
        section_type = str(section.get("section_type") or meta.get("section_type") or "")
        roles = type_to_roles.get(section_type, [])

        entry = {
            "index": idx,
            "section_type": section_type,
            "instance_name": str(section.get("instance_name") or meta.get("instance_name") or ""),
            "text": str(section.get("text") or ""),
            "char_count": int(section.get("char_count") or len(section.get("text") or "")),
            "pages": list(section.get("pages") or meta.get("pages") or []),
        }
        for role in roles:
            role_map.setdefault(role, []).append(entry)

    return role_map


def _find_sections_by_roles(
    role_map: dict[str, list[dict[str, Any]]],
    preferred_roles: list[str],
    fallback_roles: list[str],
) -> list[dict[str, Any]]:
    """Find sections matching preferred roles, falling back if empty.

    Deduplicates by section index to avoid processing the same section twice
    when it has multiple matching roles.
    """
    seen_indexes: set[int] = set()
    result: list[dict[str, Any]] = []

    for role in preferred_roles:
        for section in role_map.get(role, []):
            idx = section["index"]
            if idx not in seen_indexes:
                seen_indexes.add(idx)
                result.append(section)

    if not result:
        for role in fallback_roles:
            for section in role_map.get(role, []):
                idx = section["index"]
                if idx not in seen_indexes:
                    seen_indexes.add(idx)
                    result.append(section)

    return result


def _filter_by_keywords(
    sections: list[dict[str, Any]],
    keywords: list[str] | None,
) -> list[dict[str, Any]]:
    """Filter sections to only those containing any of the keywords."""
    if not keywords:
        return sections
    pattern = re.compile("|".join(re.escape(kw) for kw in keywords), re.IGNORECASE)
    return [s for s in sections if pattern.search(s.get("text") or "")]


def _extract_aggregate_text(
    sections: list[dict[str, Any]],
    *,
    max_chars: int = 8000,
    keyword_filter: list[str] | None = None,
) -> str:
    """Aggregate text from sections, applying keyword filter and char limit."""
    filtered = _filter_by_keywords(sections, keyword_filter)
    parts: list[str] = []
    total = 0
    for section in filtered:
        text = str(section.get("text") or "").strip()
        if not text:
            continue
        if total + len(text) > max_chars:
            remaining = max_chars - total
            if remaining > 100:
                parts.append(text[:remaining] + "…")
            break
        parts.append(text)
        total += len(text)
    return "\n\n".join(parts)


def _extract_boolean_presence(
    sections: list[dict[str, Any]],
    keyword_filter: list[str] | None = None,
) -> bool:
    """Check if any matching section contains the keywords."""
    if not keyword_filter:
        return len(sections) > 0
    filtered = _filter_by_keywords(sections, keyword_filter)
    return len(filtered) > 0


def _extract_document_structure_facts(
    document_bundle: dict[str, Any],
) -> dict[str, Any]:
    """Derive document structure facts from the scan summary."""
    scan_summary = document_bundle.get("scan_summary") or {}
    summary = scan_summary.get("summary") or {}
    sections = scan_summary.get("sections") or []
    not_identified = scan_summary.get("not_identified_in_file") or []

    section_coverage: dict[str, dict[str, Any]] = {}
    for section_meta in sections:
        if not isinstance(section_meta, dict):
            continue
        st = str(section_meta.get("section_type") or "")
        if not st:
            continue
        if st not in section_coverage:
            section_coverage[st] = {
                "section_type": st,
                "instance_count": 0,
                "total_chars": 0,
                "pages": [],
            }
        entry = section_coverage[st]
        entry["instance_count"] += 1
        entry["total_chars"] += int(section_meta.get("char_count") or 0)
        for p in section_meta.get("pages") or []:
            if p not in entry["pages"]:
                entry["pages"].append(p)

    return {
        "section_coverage": section_coverage,
        "missing_required_sections": [
            {"section_type": item.get("section_type"), "note": item.get("note")}
            for item in not_identified
        ],
        "total_section_count": int(summary.get("sections_found") or len(sections)),
    }


def _extract_extension_fields(
    extension_def: dict[str, Any],
    role_map: dict[str, list[dict[str, Any]]],
    document_bundle: dict[str, Any],
) -> dict[str, Any]:
    """Extract all fields for a single extension definition."""
    extractor_mode = str(extension_def.get("extractor_mode") or "")
    fields = extension_def.get("fields") or {}
    result: dict[str, Any] = {}

    if extractor_mode == "derive_from_sections":
        return _extract_document_structure_facts(document_bundle)

    for field_name, field_def in fields.items():
        if not isinstance(field_def, dict):
            continue
        preferred = field_def.get("preferred_roles") or []
        fallback = field_def.get("fallback_roles") or []
        output_type = str(field_def.get("output_type") or "text")
        keyword_filter = field_def.get("keyword_filter")
        max_chars = int(field_def.get("max_chars") or 8000)

        sections = _find_sections_by_roles(role_map, preferred, fallback)

        if output_type == "boolean":
            result[field_name] = _extract_boolean_presence(sections, keyword_filter)
        elif output_type == "text":
            result[field_name] = _extract_aggregate_text(
                sections, max_chars=max_chars, keyword_filter=keyword_filter,
            )
        elif output_type in ("integer", "object", "list"):
            # These are handled by derive_from_sections mode
            result[field_name] = None
        else:
            result[field_name] = _extract_aggregate_text(
                sections, max_chars=max_chars, keyword_filter=keyword_filter,
            )

    return result


def build_extension_facts(state: GraphState) -> GraphState:
    """Build extension_facts for each review_type that has enabled extensions.

    Reads document_sections_bundle and facts_contract from skill_authoring_bundle,
    then runs V1 extractors (no LLM calls) to produce structured extension facts.
    """
    authoring_bundle = state.get("skill_authoring_bundle") or {}
    doc_sections_bundle = state.get("document_sections_bundle") or {}

    if not authoring_bundle or not doc_sections_bundle:
        state["extension_facts"] = {}
        state["extension_facts_status"] = "skipped"
        return state

    all_extension_facts: dict[str, Any] = {}
    any_ready = False
    any_failed = False

    for review_type, authoring in authoring_bundle.items():
        if not isinstance(authoring, dict):
            continue
        facts_contract = authoring.get("facts_contract")
        document_bundle = doc_sections_bundle.get(review_type)
        if not isinstance(document_bundle, dict):
            continue

        section_schema = authoring.get("section_schema")
        enabled_ids = _resolve_enabled_extensions(facts_contract)
        if not enabled_ids:
            continue

        role_map = _build_role_to_sections_map(document_bundle, section_schema)
        review_facts: dict[str, Any] = {}

        for ext_id in enabled_ids:
            ext_def = _get_extension_def(ext_id)
            if not ext_def:
                logger.warning(
                    "build_extension_facts: unknown extension %s for %s",
                    ext_id, review_type,
                )
                continue
            try:
                review_facts[ext_id] = _extract_extension_fields(
                    ext_def, role_map, document_bundle,
                )
                any_ready = True
            except Exception as exc:
                logger.warning(
                    "build_extension_facts: %s failed for %s: %s",
                    ext_id, review_type, exc,
                )
                review_facts[ext_id] = {"_error": str(exc)}
                any_failed = True

        if review_facts:
            all_extension_facts[review_type] = review_facts

    state["extension_facts"] = all_extension_facts
    if any_ready and not any_failed:
        state["extension_facts_status"] = "ready"
    elif any_ready:
        state["extension_facts_status"] = "partial"
    elif all_extension_facts:
        state["extension_facts_status"] = "partial"
    else:
        state["extension_facts_status"] = "skipped"

    return state
