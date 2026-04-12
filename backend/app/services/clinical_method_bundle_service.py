from __future__ import annotations

import copy
from typing import Any

from app.services.skill_authoring_service import resolve_skill_authoring_bundle


CLINICAL_METHOD_BUNDLE_TYPE = "clinical_method_bundle"
CLINICAL_METHOD_BUNDLE_VERSION = "clinical_case_v1"
CLINICAL_CASE_RUNTIME_ADAPTER = "clinical_case"


def is_clinical_method_bundle(bundle: Any) -> bool:
    if not isinstance(bundle, dict):
        return False
    bundle_type = str(bundle.get("bundle_type") or bundle.get("pack_format") or "").strip()
    return bundle_type == CLINICAL_METHOD_BUNDLE_TYPE


def build_clinical_method_bundle(
    *,
    review_type: str = "",
    capability_type: str | None = None,
    clinical_intent: str = "",
    logic_notes: str = "",
    section_schema: dict[str, Any] | None = None,
    facts_contract: dict[str, Any] | None = None,
    report_template: dict[str, Any] | None = None,
    authoring_meta: dict[str, Any] | None = None,
    reasoning_schema: dict[str, Any] | None = None,
    resolved_sources: dict[str, Any] | None = None,
    explicit_fields: set[str] | None = None,
    fill_missing: bool = True,
    source: str = "chart_studio",
    runtime_adapter: str = CLINICAL_CASE_RUNTIME_ADAPTER,
) -> dict[str, Any]:
    authoring_bundle = resolve_skill_authoring_bundle(
        review_type=review_type,
        capability_type=capability_type,
        section_schema=section_schema,
        facts_contract=facts_contract,
        report_template=report_template,
        authoring_meta=authoring_meta,
        fill_missing=fill_missing,
        explicit_fields=explicit_fields,
    )
    compatibility: dict[str, Any] = {"source": str(source or "chart_studio")}
    compat_mode = str((authoring_bundle.get("authoring_meta") or {}).get("compat_mode") or "").strip()
    if compat_mode:
        compatibility["compat_mode"] = compat_mode
    if source.startswith("legacy") or compat_mode:
        compatibility["adapter"] = "legacy_chart_qc_adapter"

    return {
        "bundle_type": CLINICAL_METHOD_BUNDLE_TYPE,
        "bundle_version": CLINICAL_METHOD_BUNDLE_VERSION,
        "runtime_adapter": str(runtime_adapter or CLINICAL_CASE_RUNTIME_ADAPTER),
        "clinical_mode": "clinical_case",
        "review_type": str(review_type or ""),
        "capability_type": str(capability_type or ""),
        "clinical_intent": str(clinical_intent or ""),
        "logic_notes": str(logic_notes or ""),
        "authoring_bundle": copy.deepcopy(authoring_bundle),
        "reasoning_schema": copy.deepcopy(reasoning_schema) if isinstance(reasoning_schema, dict) else None,
        "resolved_sources": copy.deepcopy(resolved_sources or authoring_bundle.get("resolved_sources") or {}),
        "compatibility": compatibility,
    }


def extract_clinical_method_components(
    bundle: dict[str, Any] | None,
    *,
    review_type: str = "",
    capability_type: str | None = None,
) -> dict[str, Any] | None:
    if not is_clinical_method_bundle(bundle):
        return None
    runtime_bundle = bundle or {}
    raw_authoring = runtime_bundle.get("authoring_bundle")
    if isinstance(raw_authoring, dict):
        section_schema = raw_authoring.get("section_schema")
        facts_contract = raw_authoring.get("facts_contract")
        report_template = raw_authoring.get("report_template")
        authoring_meta = raw_authoring.get("authoring_meta")
    else:
        section_schema = runtime_bundle.get("section_schema")
        facts_contract = runtime_bundle.get("facts_contract")
        report_template = runtime_bundle.get("report_template")
        authoring_meta = runtime_bundle.get("authoring_meta")

    resolved_authoring = resolve_skill_authoring_bundle(
        review_type=str(review_type or runtime_bundle.get("review_type") or ""),
        capability_type=capability_type or runtime_bundle.get("capability_type"),
        section_schema=copy.deepcopy(section_schema) if isinstance(section_schema, dict) else None,
        facts_contract=copy.deepcopy(facts_contract) if isinstance(facts_contract, dict) else None,
        report_template=copy.deepcopy(report_template) if isinstance(report_template, dict) else None,
        authoring_meta=copy.deepcopy(authoring_meta) if isinstance(authoring_meta, dict) else None,
        fill_missing=True,
        explicit_fields={
            field_name
            for field_name, value in (
                ("section_schema", section_schema),
                ("facts_contract", facts_contract),
                ("report_template", report_template),
                ("authoring_meta", authoring_meta),
            )
            if isinstance(value, dict)
        },
    )
    return {
        "source": "runtime_bundle",
        "authoring_bundle": resolved_authoring,
        "reasoning_schema": copy.deepcopy(runtime_bundle.get("reasoning_schema"))
        if isinstance(runtime_bundle.get("reasoning_schema"), dict)
        else None,
        "clinical_intent": str(runtime_bundle.get("clinical_intent") or ""),
        "logic_notes": str(runtime_bundle.get("logic_notes") or ""),
        "resolved_sources": copy.deepcopy(runtime_bundle.get("resolved_sources") or resolved_authoring.get("resolved_sources") or {}),
        "runtime_adapter": str(runtime_bundle.get("runtime_adapter") or CLINICAL_CASE_RUNTIME_ADAPTER),
        "compatibility": copy.deepcopy(runtime_bundle.get("compatibility") or {}),
    }


def resolve_clinical_runtime_context(
    *,
    review_type: str = "",
    capability_type: str | None = None,
    runtime_bundle: dict[str, Any] | None = None,
    authoring_bundle: dict[str, Any] | None = None,
    section_schema: dict[str, Any] | None = None,
    facts_contract: dict[str, Any] | None = None,
    report_template: dict[str, Any] | None = None,
    authoring_meta: dict[str, Any] | None = None,
    reasoning_schema: dict[str, Any] | None = None,
    clinical_intent: str = "",
    logic_notes: str = "",
    explicit_fields: set[str] | None = None,
) -> dict[str, Any]:
    from_runtime = extract_clinical_method_components(
        runtime_bundle,
        review_type=review_type,
        capability_type=capability_type,
    )
    if from_runtime:
        return from_runtime

    if isinstance(authoring_bundle, dict):
        resolved_authoring = resolve_skill_authoring_bundle(
            review_type=review_type,
            capability_type=capability_type,
            section_schema=copy.deepcopy(authoring_bundle.get("section_schema"))
            if isinstance(authoring_bundle.get("section_schema"), dict)
            else None,
            facts_contract=copy.deepcopy(authoring_bundle.get("facts_contract"))
            if isinstance(authoring_bundle.get("facts_contract"), dict)
            else None,
            report_template=copy.deepcopy(authoring_bundle.get("report_template"))
            if isinstance(authoring_bundle.get("report_template"), dict)
            else None,
            authoring_meta=copy.deepcopy(authoring_bundle.get("authoring_meta"))
            if isinstance(authoring_bundle.get("authoring_meta"), dict)
            else None,
            fill_missing=True,
            explicit_fields={
                field_name
                for field_name in ("section_schema", "facts_contract", "report_template", "authoring_meta")
                if isinstance(authoring_bundle.get(field_name), dict)
            },
        )
        return {
            "source": "authoring_bundle",
            "authoring_bundle": resolved_authoring,
            "reasoning_schema": copy.deepcopy(authoring_bundle.get("reasoning_schema"))
            if isinstance(authoring_bundle.get("reasoning_schema"), dict)
            else (copy.deepcopy(reasoning_schema) if isinstance(reasoning_schema, dict) else None),
            "clinical_intent": str(clinical_intent or ""),
            "logic_notes": str(logic_notes or ""),
            "resolved_sources": copy.deepcopy(resolved_authoring.get("resolved_sources") or {}),
            "runtime_adapter": CLINICAL_CASE_RUNTIME_ADAPTER,
            "compatibility": {},
        }

    resolved_authoring = resolve_skill_authoring_bundle(
        review_type=review_type,
        capability_type=capability_type,
        section_schema=copy.deepcopy(section_schema) if isinstance(section_schema, dict) else None,
        facts_contract=copy.deepcopy(facts_contract) if isinstance(facts_contract, dict) else None,
        report_template=copy.deepcopy(report_template) if isinstance(report_template, dict) else None,
        authoring_meta=copy.deepcopy(authoring_meta) if isinstance(authoring_meta, dict) else None,
        fill_missing=True,
        explicit_fields=explicit_fields,
    )
    return {
        "source": "legacy_fields",
        "authoring_bundle": resolved_authoring,
        "reasoning_schema": copy.deepcopy(reasoning_schema) if isinstance(reasoning_schema, dict) else None,
        "clinical_intent": str(clinical_intent or ""),
        "logic_notes": str(logic_notes or ""),
        "resolved_sources": copy.deepcopy(resolved_authoring.get("resolved_sources") or {}),
        "runtime_adapter": CLINICAL_CASE_RUNTIME_ADAPTER,
        "compatibility": {},
    }
