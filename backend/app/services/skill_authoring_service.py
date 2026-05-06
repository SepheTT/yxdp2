from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from app.services.document_section_service import load_section_preset

_PRESET_ROOT = Path(__file__).resolve().parents[1] / "chart_platform" / "presets"
_FACTS_CONTRACT_ROOT = _PRESET_ROOT / "facts_contracts"
_REPORT_TEMPLATE_ROOT = _PRESET_ROOT / "report_templates"

_DEFAULT_CHART_QC_PRESET_REFS = {
    "section_schema_id": "inpatient_cn_base_v1",
    "facts_contract_id": "chart_qc_inpatient_v1",
    "report_template_id": "chart_qc_inpatient_v1",
}

# Phase 1 medication analysis is checklist-free by design: it reuses the
# inpatient section schema for coarse case section discovery, then gates
# publishability through chunk-level bind_evidence + method_run_assertion.
_DEFAULT_MEDICATION_ANALYSIS_PRESET_REFS = {
    "section_schema_id": "inpatient_cn_base_v1",
    "facts_contract_id": "generic_clinical_facts_contract_v1",
    "report_template_id": "medication_analysis_case_review_v1",
}

_DEFAULT_FOLLOWUP_PLAN_PRESET_REFS = {
    "section_schema_id": "inpatient_cn_base_v1",
    "facts_contract_id": "generic_clinical_facts_contract_v1",
    "report_template_id": "followup_plan_v1",
}

_DEFAULT_INSURANCE_APPEAL_PRESET_REFS = {
    "section_schema_id": "inpatient_cn_base_v1",
    "facts_contract_id": "generic_clinical_facts_contract_v1",
    "report_template_id": "insurance_appeal_v1",
}


def _load_json_file(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ValueError(f"unknown authoring preset: {path.name}")
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"authoring preset must be an object: {path}")
    return payload


def load_facts_contract_preset(preset_id: str) -> dict[str, Any]:
    preset_dir = _FACTS_CONTRACT_ROOT / str(preset_id or "").strip()
    manifest = _load_json_file(preset_dir / "manifest.json")
    fact_groups_payload: dict[str, Any] = {}
    fact_groups_file = str(manifest.get("fact_groups_file") or "").strip()
    if fact_groups_file:
        fact_groups_payload = _load_json_file(preset_dir / fact_groups_file)
    outputs: list[dict[str, Any]] = []
    for entry in manifest.get("checklist_files") or []:
        if not isinstance(entry, dict):
            continue
        filename = str(entry.get("filename") or "").strip()
        if not filename:
            continue
        checklist = _load_json_file(preset_dir / filename)
        outputs.append(
            {
                "section_type": str(entry.get("section_type") or checklist.get("section_type") or "").strip(),
                "checklist_category": str(
                    entry.get("checklist_category") or checklist.get("section_type") or ""
                ).strip(),
                "result_file_key": str(entry.get("result_file_key") or "").strip() or None,
                "checklist": checklist,
            }
        )
    return {
        "contract_id": str(manifest.get("contract_id") or preset_id).strip() or str(preset_id),
        "contract_name": str(manifest.get("contract_name") or "").strip() or str(preset_id),
        "contract_version": str(manifest.get("contract_version") or "").strip() or None,
        "source_schema_id": str(manifest.get("source_schema_id") or "").strip() or None,
        "required_facts": list(manifest.get("required_facts") or []),
        "required_fact_groups": list(manifest.get("required_fact_groups") or []),
        "fact_groups": list(fact_groups_payload.get("fact_groups") or manifest.get("fact_groups") or []),
        "provenance_schema": dict(fact_groups_payload.get("provenance_schema") or {}),
        "section_result_contract": dict(manifest.get("section_result_contract") or {}),
        "outputs": outputs,
    }


def load_report_template_preset(preset_id: str) -> dict[str, Any]:
    return _load_json_file(_REPORT_TEMPLATE_ROOT / f"{preset_id}.json")


def resolve_default_authoring_preset_refs(
    *,
    review_type: str = "",
    capability_type: str | None = None,
) -> dict[str, str] | None:
    capability = str(capability_type or "").strip().lower()
    review = str(review_type or "").strip().lower()
    if capability == "chart_qc" or review == "chart_qc_case_review":
        return dict(_DEFAULT_CHART_QC_PRESET_REFS)
    if capability == "medication_analysis" or review == "medication_analysis_case_review":
        return dict(_DEFAULT_MEDICATION_ANALYSIS_PRESET_REFS)
    if review == "followup_plan":
        return dict(_DEFAULT_FOLLOWUP_PLAN_PRESET_REFS)
    if capability == "hybrid_method" or review == "insurance_appeal":
        return dict(_DEFAULT_INSURANCE_APPEAL_PRESET_REFS)
    return None


def _extract_preset_refs(authoring_meta: dict[str, Any] | None) -> dict[str, str] | None:
    if not isinstance(authoring_meta, dict):
        return None
    refs = authoring_meta.get("preset_refs")
    if not isinstance(refs, dict):
        return None
    extracted: dict[str, str] = {}
    for key in ("section_schema_id", "facts_contract_id", "report_template_id"):
        value = str(refs.get(key) or "").strip()
        if value:
            extracted[key] = value
    return extracted or None


def _build_default_authoring_meta(
    *,
    review_type: str,
    capability_type: str | None,
    preset_refs: dict[str, str],
    resolved_sources: dict[str, str],
) -> dict[str, Any]:
    capability = str(capability_type or "").strip()
    return {
        "preset_bundle_id": preset_refs.get("facts_contract_id") or preset_refs.get("report_template_id"),
        "resolved_from": "platform_default_preset",
        "review_type": review_type,
        "capability_type": capability or None,
        "preset_refs": copy.deepcopy(preset_refs),
        "resolved_sources": copy.deepcopy(resolved_sources),
        "compat_mode": "legacy_chart_qc_defaults" if capability.lower() == "chart_qc" else "platform_default",
    }


def resolve_skill_authoring_bundle(
    *,
    review_type: str = "",
    capability_type: str | None = None,
    section_schema: dict[str, Any] | None = None,
    facts_contract: dict[str, Any] | None = None,
    report_template: dict[str, Any] | None = None,
    authoring_meta: dict[str, Any] | None = None,
    fill_missing: bool = False,
    explicit_fields: set[str] | None = None,
) -> dict[str, Any]:
    explicit = set(explicit_fields or set())
    meta = copy.deepcopy(authoring_meta) if isinstance(authoring_meta, dict) else None
    preset_refs = _extract_preset_refs(meta) or resolve_default_authoring_preset_refs(
        review_type=review_type,
        capability_type=capability_type,
    )

    resolved_section_schema = copy.deepcopy(section_schema) if isinstance(section_schema, dict) else None
    resolved_facts_contract = copy.deepcopy(facts_contract) if isinstance(facts_contract, dict) else None
    resolved_report_template = copy.deepcopy(report_template) if isinstance(report_template, dict) else None

    resolved_sources = {
        "section_schema": "stored" if resolved_section_schema is not None else "missing",
        "facts_contract": "stored" if resolved_facts_contract is not None else "missing",
        "report_template": "stored" if resolved_report_template is not None else "missing",
        "authoring_meta": "stored" if meta is not None else "missing",
    }

    if fill_missing and preset_refs:
        if resolved_section_schema is None and "section_schema" not in explicit and preset_refs.get("section_schema_id"):
            resolved_section_schema = load_section_preset(preset_refs["section_schema_id"])
            resolved_sources["section_schema"] = "preset"
        if resolved_facts_contract is None and "facts_contract" not in explicit and preset_refs.get("facts_contract_id"):
            resolved_facts_contract = load_facts_contract_preset(preset_refs["facts_contract_id"])
            resolved_sources["facts_contract"] = "preset"
        if resolved_report_template is None and "report_template" not in explicit and preset_refs.get("report_template_id"):
            resolved_report_template = load_report_template_preset(preset_refs["report_template_id"])
            resolved_sources["report_template"] = "preset"

    if meta is None and fill_missing and preset_refs and "authoring_meta" not in explicit:
        if any(source == "preset" for source in resolved_sources.values()):
            meta = _build_default_authoring_meta(
                review_type=review_type,
                capability_type=capability_type,
                preset_refs=preset_refs,
                resolved_sources=resolved_sources,
            )
            resolved_sources["authoring_meta"] = "preset"
    elif meta is not None and fill_missing and "authoring_meta" not in explicit and preset_refs:
        meta = copy.deepcopy(meta)
        meta.setdefault("preset_refs", copy.deepcopy(preset_refs))
        meta.setdefault("resolved_sources", copy.deepcopy(resolved_sources))

    return {
        "section_schema": resolved_section_schema,
        "facts_contract": resolved_facts_contract,
        "report_template": resolved_report_template,
        "authoring_meta": meta,
        "resolved_sources": resolved_sources,
    }
