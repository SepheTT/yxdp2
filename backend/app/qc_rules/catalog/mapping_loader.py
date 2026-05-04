from __future__ import annotations

import json
from pathlib import Path
from typing import Any, TypedDict

import yaml

_MAPPINGS_DIR = Path(__file__).parent / "mappings"
_DEFAULT_MAPPING_PATH = _MAPPINGS_DIR / "chart_qc_inpatient_v1_to_v2.yaml"
_VALID_STATUSES = {"translated_to_v2", "merged_into", "out_of_scope", "legacy_only"}


class RuleRefMappingEntry(TypedDict, total=False):
    rule_ref: str
    status: str
    source_contracts: list[str]
    owner: str
    notes: str
    target_rule_code: str
    merged_into: str


class RuleRefMappingBundle(TypedDict):
    mapping_id: str
    version: str
    source_contracts: list[str]
    target_contract: str
    entries: list[RuleRefMappingEntry]


def _load_yaml(path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name} must contain a YAML mapping")
    return raw


def load_rule_ref_mapping(path: Path | None = None) -> RuleRefMappingBundle:
    path = path or _DEFAULT_MAPPING_PATH
    raw = _load_yaml(path)
    entries = raw.get("entries")
    if not isinstance(entries, list):
        raise ValueError(f"{path.name} requires entries list")
    source_contracts = raw.get("source_contracts")
    if not isinstance(source_contracts, list) or not source_contracts:
        raise ValueError(f"{path.name} requires source_contracts list")
    seen: set[str] = set()
    normalized_entries: list[RuleRefMappingEntry] = []
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError(f"{path.name} mapping entry must be a mapping")
        rule_ref = str(entry.get("rule_ref") or "").strip()
        status = str(entry.get("status") or "").strip()
        if not rule_ref:
            raise ValueError(f"{path.name} mapping entry has blank rule_ref")
        if rule_ref in seen:
            raise ValueError(f"{path.name} duplicate rule_ref: {rule_ref}")
        if status not in _VALID_STATUSES:
            raise ValueError(f"{path.name}:{rule_ref} invalid status: {status}")
        target_rule_code = str(entry.get("target_rule_code") or "").strip()
        if status == "translated_to_v2" and not target_rule_code:
            raise ValueError(f"{path.name}:{rule_ref} translated_to_v2 requires target_rule_code")
        entry_sources = entry.get("source_contracts")
        if not isinstance(entry_sources, list) or not entry_sources:
            raise ValueError(f"{path.name}:{rule_ref} requires source_contracts")
        unknown_sources = [str(item) for item in entry_sources if str(item) not in set(source_contracts)]
        if unknown_sources:
            raise ValueError(f"{path.name}:{rule_ref} unknown source_contract: {unknown_sources[0]}")
        seen.add(rule_ref)
        normalized_entries.append(
            {
                "rule_ref": rule_ref,
                "status": status,
                "source_contracts": [str(item) for item in entry_sources],
                "owner": str(entry.get("owner") or "").strip(),
                "notes": str(entry.get("notes") or "").strip(),
                "target_rule_code": target_rule_code,
            }
        )
    return {
        "mapping_id": str(raw.get("mapping_id") or "").strip(),
        "version": str(raw.get("version") or "").strip(),
        "source_contracts": [str(item) for item in source_contracts],
        "target_contract": str(raw.get("target_contract") or "").strip(),
        "entries": normalized_entries,
    }


def collect_contract_rule_refs(contract_dir: Path) -> set[str]:
    refs: set[str] = set()
    for path in sorted(contract_dir.glob("*.json")):
        if path.name == "manifest.json":
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for item in data.get("items") or []:
            if isinstance(item, dict):
                rule_ref = str(item.get("rule_ref") or "").strip()
                if rule_ref:
                    refs.add(rule_ref)
    return refs


__all__ = ["collect_contract_rule_refs", "load_rule_ref_mapping"]
