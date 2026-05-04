from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


_CATALOG_ROOT = Path(__file__).resolve().parents[2] / "qc_rules" / "catalog" / "library"


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_json(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _load_catalog_file(catalog_id: str) -> dict[str, Any]:
    normalized = str(catalog_id or "").strip()
    if not normalized or normalized.startswith("__"):
        raise ValueError("catalog_id_required")
    path = _CATALOG_ROOT / f"{normalized}.yaml"
    if not path.exists():
        raise ValueError(f"catalog_not_found:{normalized}")
    payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"catalog_invalid:{normalized}")
    return payload


def compute_catalog_hash(catalog: dict[str, Any]) -> str:
    payload = dict(catalog)
    for key in (
        "catalog_hash",
        "catalog_published_at",
        "clinical_signoff",
        "production_status",
    ):
        payload.pop(key, None)
    return _sha256_json(payload)


@dataclass(frozen=True)
class ChartQcCatalogMetadata:
    catalog_id: str
    catalog_version: str | None
    catalog_hash: str
    summary: dict[str, Any]


def load_catalog_metadata(catalog_id: str) -> ChartQcCatalogMetadata:
    catalog = _load_catalog_file(catalog_id)
    rules = list(catalog.get("rules") or [])
    severity_distribution: dict[str, int] = {}
    determinability_breakdown: dict[str, int] = {}
    for rule in rules:
        if not isinstance(rule, dict):
            continue
        severity = str(rule.get("severity") or "unknown").strip() or "unknown"
        determinability = str(rule.get("determinability") or "unknown").strip() or "unknown"
        severity_distribution[severity] = severity_distribution.get(severity, 0) + 1
        determinability_breakdown[determinability] = determinability_breakdown.get(determinability, 0) + 1

    source_doc_refs = []
    for doc in catalog.get("source_docs") or []:
        if not isinstance(doc, dict):
            continue
        source_doc_refs.append(
            {
                "doc_id": str(doc.get("doc_id") or "").strip(),
                "source_type": str(doc.get("source_type") or "").strip(),
                "version": str(doc.get("version") or "").strip(),
                "hash": str(doc.get("hash") or "").strip(),
            }
        )

    resolved_catalog_id = str(catalog.get("catalog_id") or catalog_id).strip()
    catalog_version = str(catalog.get("catalog_version") or "").strip() or None
    production_status = str(catalog.get("production_status") or "").strip() or None
    clinical_signoff = str(catalog.get("clinical_signoff") or "").strip() or None
    catalog_hash = compute_catalog_hash(catalog)
    return ChartQcCatalogMetadata(
        catalog_id=resolved_catalog_id,
        catalog_version=catalog_version,
        catalog_hash=catalog_hash,
        summary={
            "catalog_id": resolved_catalog_id,
            "catalog_version": catalog_version,
            "catalog_hash": catalog_hash,
            "production_status": production_status,
            "clinical_signoff": clinical_signoff,
            "rule_count": len([rule for rule in rules if isinstance(rule, dict)]),
            "severity_distribution": severity_distribution,
            "source_doc_refs": source_doc_refs,
            "determinability_breakdown": determinability_breakdown,
        },
    )


def load_catalog_detail(catalog_id: str) -> dict[str, Any]:
    catalog = _load_catalog_file(catalog_id)
    metadata = load_catalog_metadata(catalog_id)
    rules = [rule for rule in (catalog.get("rules") or []) if isinstance(rule, dict)]
    return {
        **metadata.summary,
        "source_docs": [doc for doc in (catalog.get("source_docs") or []) if isinstance(doc, dict)],
        "rules": rules,
    }


def stable_payload_hash(value: Any) -> str:
    return _sha256_json(value)


__all__ = ["ChartQcCatalogMetadata", "load_catalog_detail", "load_catalog_metadata", "stable_payload_hash"]
