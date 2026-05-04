from __future__ import annotations

import hashlib
import json
from typing import Any

from app.blueprint.compiler import CONDITION_MAP
from app.blueprint.mappings import FACT_NAME_MAP, SECTION_NAME_MAP


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def get_mappings_snapshot_hash() -> str:
    payload = {
        "section_name_map": SECTION_NAME_MAP,
        "fact_name_map": FACT_NAME_MAP,
        "condition_map": CONDITION_MAP,
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def compute_method_compile_hash(
    reasoning_schema_json: Any,
    *,
    section_schema_json: Any = None,
    facts_contract_json: Any = None,
) -> str:
    payload = {
        "reasoning_schema": reasoning_schema_json,
        "section_schema": section_schema_json,
        "facts_contract": facts_contract_json,
        "mappings_snapshot_hash": get_mappings_snapshot_hash(),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def _required_hash(label: str, value: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{label}_required")
    return normalized


def compute_method_compile_hash_v2(
    reasoning_schema_json: Any,
    *,
    section_schema_json: Any = None,
    catalog_hash: str,
    facts_contract_hash: str,
    report_template_hash: str,
    checker_registry_version: str,
) -> str:
    payload = {
        "hash_version": "chart_qc_v2",
        "reasoning_schema": reasoning_schema_json,
        "section_schema": section_schema_json,
        "catalog_hash": _required_hash("catalog_hash", catalog_hash),
        "facts_contract_hash": _required_hash("facts_contract_hash", facts_contract_hash),
        "report_template_hash": _required_hash("report_template_hash", report_template_hash),
        "checker_registry_version": _required_hash("checker_registry_version", checker_registry_version),
        "mappings_snapshot_hash": get_mappings_snapshot_hash(),
    }
    return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


__all__ = ["compute_method_compile_hash", "compute_method_compile_hash_v2", "get_mappings_snapshot_hash"]
