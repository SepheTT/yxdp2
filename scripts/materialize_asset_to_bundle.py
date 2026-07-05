#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import fetch_all, fetch_one, get_conn, loads_json  # noqa: E402
from app.skills_runtime.prescription_review_engine.asset_loader import compute_asset_content_hash  # noqa: E402
from app.skills_runtime.prescription_review_engine.facts import CLINICAL_DICTIONARY_FILES  # noqa: E402


TEMPLATE_RULES_PATH = REPO_ROOT / "storage" / "skill-templates" / "ppi-prescription-table-review-v1" / "references" / "rules.json"
PARSER_SCHEMA_VERSION = "ppi_prescription_rules_v3_draft"

CLASS_TERM_KEYS: dict[str, tuple[str, ...]] = {
    "PPI": ("ppi",),
    "P-CAB": ("pcab",),
    "H2RA": ("h2ra",),
    "NSAID": ("nsaid",),
    "antiplatelet": ("antiplatelet_or_antithrombotic",),
    "anticoagulant": ("antiplatelet_or_antithrombotic",),
}

DDI_CATEGORY_TERM_KEYS: dict[str, tuple[str, ...]] = {
    "tyrosine_kinase_inhibitor": ("tki_absorption_risk_examples",),
    "antiviral": ("antiviral_interaction_examples",),
    "antiretroviral": ("antiviral_interaction_examples",),
    "antimetabolite": ("high_dose_methotrexate_context",),
}


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _terms_from_value(value: Any) -> list[str]:
    if isinstance(value, dict):
        terms: list[str] = []
        for key, nested in value.items():
            terms.append(_text(key))
            terms.extend(_terms_from_value(nested))
        return terms
    if isinstance(value, list):
        terms = []
        for item in value:
            terms.extend(_terms_from_value(item))
        return terms
    text = _text(value)
    return [text] if text else []


def _add_terms(target: dict[str, set[str]], keys: tuple[str, ...], terms: list[str]) -> None:
    clean_terms = [_text(term) for term in terms if _text(term)]
    if not clean_terms:
        return
    for key in keys:
        target.setdefault(key, set()).update(clean_terms)


def build_drug_class_terms(dictionaries: dict[str, Any]) -> dict[str, list[str]]:
    terms: dict[str, set[str]] = {}
    classes = ((dictionaries.get("drug_classes") or {}).get("classes") or {})
    if isinstance(classes, dict):
        for class_id, payload in classes.items():
            keys = CLASS_TERM_KEYS.get(str(class_id), (str(class_id).lower().replace("-", ""),))
            if isinstance(payload, dict):
                class_terms: list[str] = []
                class_terms.extend(_terms_from_value(payload.get("aliases")))
                class_terms.extend(_terms_from_value(payload.get("canonical_aliases")))
                _add_terms(terms, keys, class_terms)

    entries = ((dictionaries.get("drug_master") or {}).get("entries") or [])
    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            class_id = _text(entry.get("class_id"))
            keys = CLASS_TERM_KEYS.get(class_id, (class_id.lower().replace("-", ""),) if class_id else ())
            entry_terms: list[str] = []
            for field in ("canonical_name", "generic_name", "aliases", "brand_names"):
                entry_terms.extend(_terms_from_value(entry.get(field)))
            _add_terms(terms, keys, entry_terms)

    ddi_entries = ((dictionaries.get("ddi_catalog") or {}).get("interacting_drugs") or [])
    if isinstance(ddi_entries, list):
        for entry in ddi_entries:
            if not isinstance(entry, dict):
                continue
            keys = DDI_CATEGORY_TERM_KEYS.get(_text(entry.get("category")))
            if not keys:
                continue
            aliases = _terms_from_value(entry.get("aliases"))
            if _text(entry.get("drug")) == "methotrexate" or entry.get("category") != "antimetabolite":
                _add_terms(terms, keys, aliases)

    return {key: sorted(values, key=lambda item: (item.lower(), item)) for key, values in sorted(terms.items())}


def _template_base() -> dict[str, Any]:
    template = json.loads(TEMPLATE_RULES_PATH.read_text(encoding="utf-8"))
    return {
        "schema_version": PARSER_SCHEMA_VERSION,
        "draft_status": "generated_from_signed_asset",
        "clinical_disclaimer": template.get("clinical_disclaimer", ""),
        "runtime_activation": template.get("runtime_activation", {}),
        "status_legend": template.get("status_legend", {}),
        "dimension_assessability_legend": template.get("dimension_assessability_legend", {}),
        "real_use_guardrails": template.get("real_use_guardrails", {}),
        "dimension_assessability_defaults": template.get("dimension_assessability_defaults", {}),
    }


def _status_on_match(card: dict[str, Any]) -> str:
    status = _text(card.get("status_on_match"))
    if status:
        return status
    alert_level = _text(card.get("alert_level")).lower()
    if alert_level in {"block", "hard_block", "suspected_inappropriate"}:
        return "suspected_inappropriate"
    return "needs_review"


def _evidence_refs(card: dict[str, Any]) -> list[dict[str, Any]]:
    existing = card.get("evidence_refs")
    if isinstance(existing, list):
        return [item for item in existing if isinstance(item, dict)]
    refs = card.get("source_refs") if isinstance(card.get("source_refs"), list) else []
    evidence: list[dict[str, Any]] = []
    for ref in refs:
        if not isinstance(ref, dict):
            continue
        source_id = _text(ref.get("doc_id") or ref.get("source_id") or ref.get("source_chunk_id"))
        if not source_id:
            continue
        evidence.append(
            {
                "source_id": source_id,
                "source_chunk_id": _text(ref.get("source_chunk_id")) or None,
                "quote_hash": _text(ref.get("quote_hash")) or None,
                "support_level": _text(card.get("evidence_grade")) or "asset_source_ref",
            }
        )
    return evidence


def _materialize_rule(card: dict[str, Any]) -> dict[str, Any]:
    rule_id = _text(card.get("rule_id") or card.get("id"))
    if not rule_id:
        raise ValueError("rule_card_missing_rule_id")
    materialized = {
        "rule_id": rule_id,
        "implementation_status": _text(card.get("implementation_status")) or "materialized_from_signed_asset",
        "dimension": _text(card.get("dimension")) or "unknown",
        "status_on_match": _status_on_match(card),
        "pharmacist_validation_status": _text(card.get("pharmacist_validation_status")) or "asset_signed",
        "real_use_requires_pharmacist_validation": bool(card.get("real_use_requires_pharmacist_validation", True)),
        "match": card.get("match") if isinstance(card.get("match"), dict) else {"type": "asset_rule_requires_engine"},
        "reason_template": _text(card.get("reason_template"))
        or _text((card.get("recommendation") or {}).get("text") if isinstance(card.get("recommendation"), dict) else "")
        or rule_id,
        "evidence_refs": _evidence_refs(card),
        "data_requirements": card.get("data_requirements") if isinstance(card.get("data_requirements"), dict) else {},
        "missing_data_behavior": _text(card.get("missing_data_behavior")) or "needs_review",
        "asset_metadata": {
            "evidence_grade": _text(card.get("evidence_grade")) or None,
            "alert_level": _text(card.get("alert_level")) or None,
        },
    }
    if isinstance(card.get("limitations"), list):
        materialized["limitations"] = card["limitations"]
    return materialized


def _load_collection_payload(conn: Any, collection_id: str) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, Any]]:
    collection = fetch_one(conn, "SELECT * FROM rule_collections WHERE collection_id = %s", (collection_id,))
    if not collection:
        raise ValueError("RULE_COLLECTION_NOT_FOUND")
    if (
        _text(collection.get("status")) != "published"
        or not _text(collection.get("signed_by"))
        or collection.get("signed_at") is None
    ):
        raise ValueError("ASSET_COLLECTION_NOT_PUBLISHED")
    dictionaries = loads_json(collection.get("clinical_dictionaries_json"), {})
    missing = sorted(key for key in CLINICAL_DICTIONARY_FILES if key not in dictionaries)
    if missing:
        raise ValueError(f"ASSET_DICTIONARIES_INCOMPLETE:{','.join(missing)}")
    rows = fetch_all(
        conn,
        """
        SELECT rule_id, rule_card_json
        FROM rule_assets
        WHERE collection_id = %s AND status = 'published'
        ORDER BY rule_id ASC
        """,
        (collection_id,),
    )
    rules: dict[str, dict[str, Any]] = {}
    for row in rows:
        rule_id = _text(row.get("rule_id"))
        card = loads_json(row.get("rule_card_json"), {})
        if not rule_id or not isinstance(card, dict):
            continue
        rules[rule_id] = card
    if not rules:
        raise ValueError("ASSET_RULES_EMPTY")
    expected_hash = _text(collection.get("content_hash"))
    actual_hash = compute_asset_content_hash(rules=rules, dictionaries=dictionaries)
    if expected_hash and expected_hash != actual_hash:
        raise ValueError(f"ASSET_CONTENT_HASH_MISMATCH:{expected_hash}:{actual_hash}")
    return collection, rules, dictionaries


def build_materialized_rules_payload(conn: Any, collection_id: str) -> dict[str, Any]:
    collection, rules, dictionaries = _load_collection_payload(conn, collection_id)
    payload = _template_base()
    content_hash = _text(collection.get("content_hash"))
    version = _text(collection.get("version"))
    payload.update(
        {
            "generated_from": f"{collection_id}@{version}+{content_hash}",
            "asset_collection_id": collection_id,
            "asset_version": version,
            "asset_content_hash": content_hash,
            "created_date": _text(collection.get("signed_at"))[:10],
            "drug_class_terms": build_drug_class_terms(dictionaries),
            "rules": [_materialize_rule(rules[rule_id]) for rule_id in sorted(rules)],
        }
    )
    return payload


def materialize(conn: Any, collection_id: str, out_dir: str | Path) -> Path:
    target_dir = Path(out_dir)
    target_path = target_dir / "references" / "rules.json"
    payload = build_materialized_rules_payload(conn, collection_id)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return target_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Materialize a published knowledge asset into a PPI bundle copy.")
    parser.add_argument("--collection-id", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)
    with get_conn() as conn:
        path = materialize(conn, args.collection_id, Path(args.out_dir))
    print(json.dumps({"rules_path": str(path)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
