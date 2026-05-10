from __future__ import annotations

import copy
from typing import Any
from uuid import uuid4

from app.services.launch_contract_service import infer_launch_contract
from app.services.skill_authoring_service import load_facts_contract_preset, load_report_template_preset
from app.services.skill_service import create_skill, create_skill_version
from app.services.skill_normalizer.registry import get_registry_entry
from app.services.skill_normalizer.product_registry_v1 import get_product_entry

_CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER = "clinical_table_batch"

_PPI_TABLE_BATCH_PARSER_PRESET: dict[str, Any] = {
    "parser_id": "ppi_table_parser_v1",
    "sheet_strategy": "first_non_empty",
    "column_mapping": {
        "patient_id": ["住院号", "病案号", "患者ID", "患者编号", "patient_id"],
        "patient_name": ["患者姓名", "姓名", "patient_name"],
        "medications.raw_name": ["药品名称", "药名", "医嘱名称", "raw_name"],
        "medications.dose": ["剂量", "单次剂量", "dose"],
        "medications.frequency": ["频次", "用药频次", "frequency"],
        "medications.route": ["给药途径", "途径", "route"],
        "medications.start_date": ["开始日期", "开始时间", "start_date"],
        "medications.end_date": ["结束日期", "停药日期", "end_date"],
        "diagnoses": ["诊断", "临床诊断", "diagnoses"],
    },
    "required_columns": ["patient_id", "medications.raw_name"],
}

_TABLE_BATCH_REQUIRED_COLUMN_MAPPING_KEYS = ("patient_id", "medications.raw_name")


def _confirmation_answers(plan: dict[str, Any]) -> dict[str, Any]:
    raw = plan.get("confirmation_answers") if isinstance(plan, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {str(key): value for key, value in raw.items() if str(key or "").strip()}


def _missing_table_batch_confirmation_answers(answers: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    if not str(answers.get("table_sheet_name") or "").strip():
        missing.append("table_sheet_name")
    column_mapping = answers.get("table_column_mapping")
    if not isinstance(column_mapping, dict) or any(
        not str(column_mapping.get(key) or "").strip()
        for key in _TABLE_BATCH_REQUIRED_COLUMN_MAPPING_KEYS
    ):
        missing.append("table_column_mapping")
    return missing


def _merge_parser_column_mapping(parser_preset: dict[str, Any], mapping: dict[str, Any]) -> None:
    raw_column_mapping = parser_preset.setdefault("column_mapping", {})
    if not isinstance(raw_column_mapping, dict):
        raw_column_mapping = {}
        parser_preset["column_mapping"] = raw_column_mapping

    for key, value in mapping.items():
        canonical = str(key or "").strip()
        alias = str(value or "").strip()
        if not canonical or not alias:
            continue
        existing = raw_column_mapping.get(canonical)
        if isinstance(existing, list):
            aliases = [str(item) for item in existing if str(item or "").strip()]
        elif str(existing or "").strip():
            aliases = [str(existing)]
        else:
            aliases = []
        if alias not in aliases:
            aliases.insert(0, alias)
        raw_column_mapping[canonical] = aliases


def _apply_table_batch_confirmation_answers(parser_preset: dict[str, Any], answers: dict[str, Any]) -> None:
    sheet_name = str(answers.get("table_sheet_name") or "").strip()
    if sheet_name:
        parser_preset["sheet_name"] = sheet_name

    column_mapping = answers.get("table_column_mapping")
    if isinstance(column_mapping, dict):
        _merge_parser_column_mapping(parser_preset, column_mapping)


def _table_batch_launch_contract(product: Any) -> dict[str, Any]:
    return infer_launch_contract(
        skill={
            "execution_profile": product.execution_profile,
            "skill_scope": product.skill_scope,
            "applicable_review_type": product.review_type,
        },
        version={
            "runtime_mode": "default",
            "runtime_adapter": product.runtime_adapter,
        },
    )


def create_skill_from_plan(
    conn: Any,
    plan: dict[str, Any],
    *,
    owner_user_id: str,
    department_id: str | None = None,
    publish: bool = False,
) -> dict[str, str]:
    """Create an unpublished draft skill from a V1 SkillCreationPlan.

    PR1 intentionally does not publish real vertical skills. `publish=True` is rejected
    until later steps add product-specific runtime validation.
    """
    if publish:
        raise ValueError("create_skill_from_plan publish=true is not supported in PR1")

    recommendation = plan.get("recommendation") if isinstance(plan, dict) else None
    if not isinstance(recommendation, dict):
        raise ValueError("plan.recommendation is required")
    product_id = str(recommendation.get("product_id") or "").strip()
    product = get_product_entry(product_id)
    if product is None:
        raise ValueError(f"unknown product_id: {product_id}")
    if product.support_status not in {"supported", "pilot"}:
        raise ValueError(f"product {product_id} is not creatable in V1")
    confirmation_answers = _confirmation_answers(plan)
    registry_entry = get_registry_entry(product.review_type)
    capability_type = (registry_entry.capability_type if registry_entry else None) or product.method_type
    facts_contract = None
    report_template = None
    parser_preset = None
    launch_contract = None
    if product.runtime_adapter == _CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        if _missing_table_batch_confirmation_answers(confirmation_answers):
            raise ValueError("clinical_table_batch_confirmation_answers_required")
        if not product.facts_contract_preset or not product.report_template_preset:
            raise ValueError("clinical_table_batch_presets_missing")
        facts_contract = load_facts_contract_preset(product.facts_contract_preset)
        report_template = load_report_template_preset(product.report_template_preset)
        parser_preset = copy.deepcopy(_PPI_TABLE_BATCH_PARSER_PRESET)
        _apply_table_batch_confirmation_answers(parser_preset, confirmation_answers)
        launch_contract = _table_batch_launch_contract(product)

    skill_code = f"{product.product_id}-draft-{uuid4().hex[:12]}"
    skill_id = create_skill(
        conn,
        {
            "skill_name": product.title,
            "skill_code": skill_code,
            "skill_category": "skill_creator_v1",
            "applicable_review_type": product.review_type,
            "execution_profile": product.execution_profile,
            "skill_scope": product.skill_scope,
            "capability_type": capability_type,
            "skill_kind": "package",
            "domain_engine": "clinical" if product.execution_profile == "medical_strict" else "general",
            "capability_family": "evaluate",
            "updated_by": owner_user_id,
            "owner_user_id": owner_user_id,
            "visibility_scope": "user",
            "department_id": department_id,
        },
    )
    authoring_bundle = {
        "product_id": product.product_id,
        "review_type": product.review_type,
        "method_type": product.method_type,
        "domain_variant": product.domain_variant,
        "runtime_adapter": product.runtime_adapter,
        "support_status": product.support_status,
        "capability_bundle": product.capability_bundle(),
        "creator_plan_schema_version": plan.get("plan_schema_version", "v1"),
    }
    if confirmation_answers:
        authoring_bundle["confirmation_answers"] = confirmation_answers
    version_payload: dict[str, Any] = {
        "version_label": "creator-draft-v1",
        "clinical_intent": str(plan.get("user_intent") or product.description),
        "logic_notes": "Generated by ProductRegistry V1 creator stub. Not published.",
        "input_schema": {},
        "output_schema": {},
        "skill_config": {},
        "runtime_mode": "default",
        "runtime_adapter": product.runtime_adapter,
        "authoring_bundle": authoring_bundle,
    }
    if product.runtime_adapter == _CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        authoring_bundle["parser_preset"] = parser_preset
        authoring_bundle["facts_contract_preset"] = product.facts_contract_preset
        authoring_bundle["report_template_preset"] = product.report_template_preset
        version_payload["facts_contract"] = facts_contract
        version_payload["report_template"] = report_template
        version_payload["launch_contract"] = launch_contract

    version_id = create_skill_version(conn, skill_id, version_payload)
    return {"skill_id": skill_id, "skill_version_id": version_id}


__all__ = ["create_skill_from_plan"]
