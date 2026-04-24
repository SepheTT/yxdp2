from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

ROUTER_VERSION = "chart_subtypes_v1"

TITLE_FIELDS = ("normalized_title", "document_title", "title")
METADATA_FIELDS = (
    "normalized_title",
    "document_title",
    "title",
    "document_type",
    "section_type",
    "instance_name",
    "checklist_category",
    "text_preview",
)

_VOCAB_PATH = Path(__file__).parent / "vocab" / "subtypes.yaml"


@dataclass(frozen=True)
class PatternMatch:
    subtype_code: str
    field: str
    value: str
    pattern: str
    specificity_rank: int


@dataclass(frozen=True)
class SubtypeEntry:
    code: str
    title_patterns: tuple[re.Pattern[str], ...]
    field_patterns: tuple[re.Pattern[str], ...]
    specificity_rank: int
    is_active: bool
    clinical_reviewer: str


@dataclass(frozen=True)
class SubtypeCatalog:
    version: str
    catalog_hash: str
    entries: tuple[SubtypeEntry, ...]


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _title_value(document: dict[str, Any]) -> tuple[str, str | None]:
    for field in TITLE_FIELDS:
        value = _clean(document.get(field))
        if value:
            return value, field
    return "", None


def _metadata_values(document: dict[str, Any]) -> list[tuple[str, str]]:
    values: list[tuple[str, str]] = []
    for field in METADATA_FIELDS:
        value = _clean(document.get(field))
        if value:
            values.append((field, value))
    return values


def _compile_patterns(raw_patterns: Any, *, field_name: str, code: str) -> tuple[re.Pattern[str], ...]:
    if raw_patterns is None:
        return ()
    if not isinstance(raw_patterns, list):
        raise ValueError(f"{code}.{field_name} must be a list")
    patterns: list[re.Pattern[str]] = []
    for raw in raw_patterns:
        pattern_text = str(raw or "").strip()
        if not pattern_text:
            continue
        patterns.append(re.compile(pattern_text, re.IGNORECASE))
    return tuple(patterns)


def _catalog_hash(path: Path) -> str:
    return hashlib.sha256(
        path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0"
    ).hexdigest()[:16]


@lru_cache(maxsize=1)
def load_subtype_catalog() -> SubtypeCatalog:
    raw = yaml.safe_load(_VOCAB_PATH.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("subtypes.yaml must be a mapping")
    version = str(raw.get("version") or "").strip()
    if not version:
        raise ValueError("subtypes.yaml requires version")
    raw_entries = raw.get("subtypes")
    if not isinstance(raw_entries, list):
        raise ValueError("subtypes.yaml requires subtypes list")

    entries: list[SubtypeEntry] = []
    seen_codes: set[str] = set()
    for item in raw_entries:
        if not isinstance(item, dict):
            raise ValueError("subtype entry must be a mapping")
        code = str(item.get("code") or "").strip()
        if not code:
            raise ValueError("subtype entry requires code")
        if code in seen_codes:
            raise ValueError(f"duplicate subtype code: {code}")
        seen_codes.add(code)
        clinical_reviewer = str(item.get("clinical_reviewer") or "").strip()
        if not clinical_reviewer:
            raise ValueError(f"{code} requires clinical_reviewer")
        try:
            specificity_rank = int(item.get("specificity_rank"))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{code} requires integer specificity_rank") from exc
        is_active = bool(item.get("is_active"))
        title_patterns = _compile_patterns(
            item.get("title_patterns"),
            field_name="title_patterns",
            code=code,
        )
        field_patterns = _compile_patterns(
            item.get("field_patterns"),
            field_name="field_patterns",
            code=code,
        )
        if is_active and not title_patterns and not field_patterns:
            raise ValueError(f"active subtype {code} requires title_patterns or field_patterns")
        entries.append(
            SubtypeEntry(
                code=code,
                title_patterns=title_patterns,
                field_patterns=field_patterns,
                specificity_rank=specificity_rank,
                is_active=is_active,
                clinical_reviewer=clinical_reviewer,
            )
        )
    return SubtypeCatalog(
        version=version,
        catalog_hash=_catalog_hash(_VOCAB_PATH),
        entries=tuple(entries),
    )


def _unknown_result(
    *,
    catalog: SubtypeCatalog,
    reason: str,
    title_field: str | None,
    matched_fields: list[dict[str, str]] | None = None,
    matched_patterns: list[dict[str, str]] | None = None,
    matched_subtypes: list[str] | None = None,
    conflict_reason: str | None = None,
    matched_rule: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "classifier_version": f"yaml:{catalog.version}",
        "title_field": title_field,
        "matched_fields": matched_fields or [],
        "matched_rule": matched_rule,
        "unknown_reason": reason,
        "router_version": catalog.version,
        "catalog_hash": catalog.catalog_hash,
        "matched_patterns": matched_patterns or [],
        "matched_subtypes": matched_subtypes or [],
    }
    if conflict_reason:
        payload["conflict_reason"] = conflict_reason
    if reason == "missing_title_fields":
        payload["missing_title_fields"] = list(TITLE_FIELDS)
    return {
        "rule_based_subtype": "unknown_report",
        "llm_subtype": None,
        "final_subtype": "unknown_report",
        "decision_source": "rule_based",
        "audit_payload": payload,
    }


def _match_entry(entry: SubtypeEntry, values: list[tuple[str, str]]) -> list[PatternMatch]:
    matches: list[PatternMatch] = []
    for field, value in values:
        if field in TITLE_FIELDS:
            patterns = entry.title_patterns + entry.field_patterns
        else:
            patterns = entry.field_patterns
        for pattern in patterns:
            if pattern.search(value):
                matches.append(
                    PatternMatch(
                        subtype_code=entry.code,
                        field=field,
                        value=value[:120],
                        pattern=pattern.pattern,
                        specificity_rank=entry.specificity_rank,
                    )
                )
    return matches


def route_chart_document_subtype(
    document: dict[str, Any],
    *,
    include_inactive: bool = False,
) -> dict[str, Any]:
    """Route a chart document using YAML subtype vocabulary only."""
    catalog = load_subtype_catalog()
    title, title_field = _title_value(document)
    if not title:
        return _unknown_result(
            catalog=catalog,
            reason="missing_title_fields",
            title_field=None,
        )

    values = _metadata_values(document)
    matches: list[PatternMatch] = []
    for entry in catalog.entries:
        if not entry.is_active and not include_inactive:
            continue
        matches.extend(_match_entry(entry, values))

    if not matches:
        return _unknown_result(
            catalog=catalog,
            reason="no_subtype_keyword_matched",
            title_field=title_field,
            matched_fields=[{"field": title_field or "title", "value": title[:120]}],
        )

    subtype_codes = sorted({match.subtype_code for match in matches})
    matched_fields = [
        {"field": match.field, "value": match.value, "pattern": match.pattern}
        for match in matches
    ]
    matched_patterns = [
        {
            "subtype": match.subtype_code,
            "field": match.field,
            "pattern": match.pattern,
        }
        for match in matches
    ]
    if len(subtype_codes) > 1:
        marker = f"conflict:{','.join(subtype_codes)}"
        return _unknown_result(
            catalog=catalog,
            reason="distinct_subtype_conflict",
            title_field=title_field,
            matched_fields=matched_fields,
            matched_patterns=matched_patterns,
            matched_subtypes=subtype_codes,
            conflict_reason=marker,
            matched_rule=marker,
        )

    subtype = subtype_codes[0]
    best = sorted(
        matches,
        key=lambda match: (-match.specificity_rank, match.field, match.pattern),
    )[0]
    matched_rule = f"{subtype}:{best.field}:{best.pattern}"
    return {
        "rule_based_subtype": subtype,
        "llm_subtype": None,
        "final_subtype": subtype,
        "decision_source": "rule_based",
        "audit_payload": {
            "classifier_version": f"yaml:{catalog.version}",
            "title_field": title_field,
            "matched_fields": matched_fields,
            "matched_rule": matched_rule,
            "unknown_reason": None,
            "router_version": catalog.version,
            "catalog_hash": catalog.catalog_hash,
            "matched_patterns": matched_patterns,
            "matched_subtypes": [subtype],
        },
    }

