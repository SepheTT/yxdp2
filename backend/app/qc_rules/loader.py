from __future__ import annotations

import copy
import hashlib
from pathlib import Path
from typing import Any, TypedDict

import yaml


class RuleEntry(TypedDict, total=False):
    rule_code: str
    qc_type: str
    rule_name: str
    rule_summary: str
    severity: str
    applicability: dict[str, Any]
    is_active: bool
    clinical_reviewer: str
    source_file: str
    na_is_suppressed: bool
    na_suppressed_reason: str


class CatalogBundle(TypedDict):
    version: str
    catalog_hash: str
    active_rules: list[RuleEntry]
    inactive_rules: list[RuleEntry]


_CATALOG_DIR = Path(__file__).parent / "catalog"
_VALID_QC_TYPES = {"form_qc", "content_qc", "cross_document_qc"}
_REQUIRED_FIELDS = (
    "rule_code",
    "qc_type",
    "rule_name",
    "rule_summary",
    "severity",
    "applicability",
    "is_active",
    "clinical_reviewer",
)


def _catalog_paths(catalog_dir: Path | None = None) -> list[Path]:
    catalog_dir = catalog_dir or _CATALOG_DIR
    return sorted(catalog_dir.glob("*.yaml"), key=lambda path: path.name)


def _compute_catalog_hash(paths: list[Path]) -> str:
    return hashlib.sha256(
        b"".join(
            path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0"
            for path in paths
        )
    ).hexdigest()[:16]


def _load_yaml_file(path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name} must contain a YAML mapping")
    return raw


def _validate_rule(rule: dict[str, Any], *, source_file: str) -> RuleEntry:
    for field in _REQUIRED_FIELDS:
        if field not in rule:
            raise ValueError(f"{source_file}:{rule.get('rule_code') or '<unknown>'} missing {field}")

    rule_code = str(rule.get("rule_code") or "").strip()
    if not rule_code:
        raise ValueError(f"{source_file} has blank rule_code")
    qc_type = str(rule.get("qc_type") or "").strip()
    if qc_type not in _VALID_QC_TYPES:
        raise ValueError(f"{source_file}:{rule_code} invalid qc_type: {qc_type}")

    applicability = rule.get("applicability")
    if not isinstance(applicability, dict):
        raise ValueError(f"{source_file}:{rule_code} applicability must be a mapping")
    scope = str(applicability.get("scope") or "").strip()
    if not scope:
        raise ValueError(f"{source_file}:{rule_code} applicability.scope is required")
    if scope == "listed_subtypes":
        subtypes = applicability.get("subtypes")
        if not isinstance(subtypes, list) or not [str(item or "").strip() for item in subtypes if str(item or "").strip()]:
            raise ValueError(f"{source_file}:{rule_code} listed_subtypes requires non-empty subtypes")

    is_active = bool(rule.get("is_active"))
    clinical_reviewer = str(rule.get("clinical_reviewer") or "").strip()
    if not clinical_reviewer:
        raise ValueError(f"{source_file}:{rule_code} clinical_reviewer is required")
    if is_active and clinical_reviewer == "pending":
        raise ValueError(f"{source_file}:{rule_code} active rule requires signed clinical_reviewer")

    na_is_suppressed = bool(rule.get("na_is_suppressed"))
    na_suppressed_reason = str(rule.get("na_suppressed_reason") or "").strip()
    if na_is_suppressed and not na_suppressed_reason:
        raise ValueError(f"{source_file}:{rule_code} na_is_suppressed requires na_suppressed_reason")

    entry: RuleEntry = copy.deepcopy(rule)
    entry["rule_code"] = rule_code
    entry["qc_type"] = qc_type
    entry["is_active"] = is_active
    entry["clinical_reviewer"] = clinical_reviewer
    entry["source_file"] = source_file
    if na_is_suppressed:
        entry["na_is_suppressed"] = True
        entry["na_suppressed_reason"] = na_suppressed_reason
    return entry


def load_active_catalog(*, include_inactive: bool = False) -> CatalogBundle:
    paths = _catalog_paths()
    active_rules: list[RuleEntry] = []
    inactive_rules: list[RuleEntry] = []
    versions: list[str] = []
    active_codes: set[str] = set()
    inactive_sources_by_code: dict[str, set[str]] = {}

    for path in paths:
        raw = _load_yaml_file(path)
        version = str(raw.get("version") or "").strip()
        if not version:
            raise ValueError(f"{path.name} requires version")
        versions.append(version)
        raw_rules = raw.get("rules")
        if not isinstance(raw_rules, list):
            raise ValueError(f"{path.name} requires rules list")
        for raw_rule in raw_rules:
            if not isinstance(raw_rule, dict):
                raise ValueError(f"{path.name} rule entry must be a mapping")
            rule = _validate_rule(raw_rule, source_file=path.name)
            code = rule["rule_code"]
            if rule["is_active"]:
                if code in active_codes:
                    raise ValueError(f"duplicate active rule_code: {code}")
                active_codes.add(code)
                active_rules.append(rule)
            else:
                sources = inactive_sources_by_code.setdefault(code, set())
                if path.name in sources:
                    raise ValueError(f"duplicate inactive rule_code in same file: {code}")
                sources.add(path.name)
                inactive_rules.append(rule)

    version = ",".join(sorted(set(versions))) if versions else "chart_qc_rules_v1"
    return {
        "version": version,
        "catalog_hash": _compute_catalog_hash(paths),
        "active_rules": active_rules,
        "inactive_rules": inactive_rules if include_inactive else [],
    }


def augment_skill_bundle(review_type_dsl: dict[str, Any], catalog: CatalogBundle) -> dict[str, Any]:
    next_dsl = copy.deepcopy(review_type_dsl or {})
    next_dsl["catalog_rules"] = copy.deepcopy(catalog.get("active_rules") or [])
    return next_dsl
