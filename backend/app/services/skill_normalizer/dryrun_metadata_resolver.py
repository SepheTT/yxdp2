from __future__ import annotations

import hashlib
import json
from typing import Any

from app.core.database import dumps_json, loads_json

from .registry import get_review_type_entry

LEGACY_NO_CATALOG = "__legacy_no_catalog__"
UNKNOWN_LEGACY_CONTRACT = "__unknown_legacy_contract__"


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _dict_from_json(value: Any) -> dict[str, Any]:
    parsed = loads_json(value, {}) if isinstance(value, str) else value
    return parsed if isinstance(parsed, dict) else {}


def _contract_id_from_payload(value: Any) -> str | None:
    payload = _dict_from_json(value)
    raw = payload.get("contract_id") or payload.get("facts_contract_id")
    normalized = str(raw or "").strip()
    return normalized or None


def _report_template_id_from_payload(value: Any) -> str | None:
    payload = _dict_from_json(value)
    raw = payload.get("template_id") or payload.get("report_template_id")
    normalized = str(raw or "").strip()
    return normalized or None


def _catalog_metadata_from_authoring(value: Any) -> dict[str, str | None]:
    payload = _dict_from_json(value)
    selected = payload.get("selected_catalog") if isinstance(payload.get("selected_catalog"), dict) else {}
    catalog = payload.get("catalog") if isinstance(payload.get("catalog"), dict) else {}
    source = {**catalog, **selected}
    return {
        "catalog_id": str(source.get("catalog_id") or payload.get("catalog_id") or "").strip() or None,
        "catalog_version": str(source.get("catalog_version") or payload.get("catalog_version") or "").strip() or None,
        "catalog_hash": str(source.get("catalog_hash") or payload.get("catalog_hash") or "").strip() or None,
    }


def _fixture_set_hash(*, fixture_id: str, patient_record_text: str) -> str:
    content_hash = hashlib.sha256(str(patient_record_text or "").encode("utf-8")).hexdigest()
    material = [{"fixture_id": str(fixture_id or ""), "fixture_content_hash": f"sha256:{content_hash}"}]
    return hashlib.sha256(_canonical_json(material).encode("utf-8")).hexdigest()


def resolve_method_dryrun_metadata(
    *,
    draft: dict[str, Any],
    skill: dict[str, Any],
    fixture_id: str,
    patient_record_text: str,
) -> dict[str, Any]:
    review_type = str(skill.get("applicable_review_type") or "").strip()
    contract_id = str(draft.get("facts_contract_id") or "").strip() or _contract_id_from_payload(
        draft.get("facts_contract_json")
    )
    if not contract_id:
        entry = get_review_type_entry(review_type)
        contract_id = str(getattr(entry, "facts_contract_id", "") or "").strip() or None
    if not contract_id:
        contract_id = UNKNOWN_LEGACY_CONTRACT

    catalog_meta = _catalog_metadata_from_authoring(draft.get("authoring_meta_json"))
    catalog_id = str(draft.get("catalog_id") or "").strip() or catalog_meta["catalog_id"]
    catalog_version = str(draft.get("catalog_version") or "").strip() or catalog_meta["catalog_version"]
    catalog_hash = str(draft.get("catalog_hash") or "").strip() or catalog_meta["catalog_hash"]
    if not catalog_id and review_type == "chart_qc_case_review" and contract_id != "chart_qc_inpatient_v2":
        catalog_id = LEGACY_NO_CATALOG

    blocking_reasons: list[str] = []
    dryrun_status = "pending"
    if contract_id == UNKNOWN_LEGACY_CONTRACT:
        dryrun_status = "blocked"
        blocking_reasons.append("facts_contract_unknown")

    return {
        "catalog_id": catalog_id,
        "catalog_version": catalog_version,
        "catalog_hash": catalog_hash,
        "facts_contract_id": contract_id,
        "report_template_id": str(draft.get("report_template_id") or "").strip()
        or _report_template_id_from_payload(draft.get("report_template_json")),
        "method_compile_hash": str(draft.get("method_compile_hash") or "").strip() or None,
        "fixture_set_hash": _fixture_set_hash(
            fixture_id=fixture_id,
            patient_record_text=patient_record_text,
        ),
        "provider_id": None,
        "model_id": None,
        "llm_seed_support": "unknown",
        "dryrun_status": dryrun_status,
        "blocking_reasons_json": dumps_json(blocking_reasons),
        "assertion_payload_json": None,
    }


__all__ = [
    "LEGACY_NO_CATALOG",
    "UNKNOWN_LEGACY_CONTRACT",
    "resolve_method_dryrun_metadata",
]
