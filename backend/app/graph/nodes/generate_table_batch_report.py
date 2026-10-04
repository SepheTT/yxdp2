from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from app.core.database import dumps_json, utc_now_iso
from app.graph.state import GraphState
from app.skills_runtime.prescription_review_engine.dimensions import (
    PPI_RULE_GROUP_LABELS_ZH,
    PPI_RULE_GROUPS,
)

_MAX_ROWS = 5000
_MAX_PATIENTS = 500
_MAX_SHEETS = 5
_MAX_FILE_BYTES = 50 * 1024 * 1024
_MAX_FINDINGS = 10000
_MAX_EVIDENCE_PER_FINDING = 50
_MAX_ANALYSIS_RESULT_BYTES = 5 * 1024 * 1024

_REPORT_TITLE = "PPI 表格规则筛查 Pilot 报告（待药师复核）"
_PPI_SINGLE_REPORT_TITLE = "PPI-Single点评报告（待药师复核）"
_PILOT_WATERMARK = "Pilot 阶段，未完成临床签核"
_RULE_GROUPS = PPI_RULE_GROUPS
_RULE_GROUP_LABELS = PPI_RULE_GROUP_LABELS_ZH
_RULE_GROUP_REVIEW_POINTS = {
    "indication_missing": "诊断中未抽取到 PPI 使用指征标签，需结合病历与指南依据复核。",
    "drug_selection_review": "处方存在特殊人群或器官功能标记，需复核 PPI 品种选择依据。",
    "duplicate_medication": "同一处方内命中同类抑酸药重复或 PPI/P-CAB 合用规则。",
    "dose_out_of_range": "给药剂量、途径或频次命中 package 内置筛查规则。",
    "ddi_pair_hit": "处方内药物组合命中 DDI 字典或重点关注清单。",
}
_MANAGEMENT_ACTIONS = (
    "复核命中患者的原始表格行、诊断字段与药品字段，确认列映射和合并处方是否正确。",
    "对适应证标签缺失的处方，补充消化道诊断、根除 Hp、应激预防或其他用药依据后再形成药师意见。",
    "对重复用药、剂量/途径/频次和 DDI 命中项，逐条核对说明书、院内规则和已绑定参考文献。",
    "本报告仅提供 deterministic 规则筛查结果；最终用药评价需药师结合完整病历与患者情况复核。",
)
_PPI_INDICATION_EXAMPLES = "胃食管反流/食管炎、消化性溃疡、幽门螺杆菌根除、上消化道出血、应激性溃疡预防"
_PARSE_RATE_KEYS = (
    "merged_cell_restoration",
    "column_mapping_hit",
    "patient_grouping_consistency",
    "drug_class_normalization",
    "dose_split_accuracy",
    "frequency_normalization",
    "route_normalization",
    "duration_extraction",
    "indication_tags_accuracy",
    "cell_provenance_completeness",
    "insufficient_abuse_rate",
)


def _as_record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_records(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _as_strings(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    result: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if text:
            result.append(text)
    return result


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        key = str(item or "").strip()
        if key and key not in seen:
            seen.add(key)
            result.append(key)
    return result


def _mask_name(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "*" in text:
        return text[:40]
    if len(text) == 1:
        return "*"
    return f"{text[0]}***"


def _block(state: GraphState, *, code: str, message: str, **extra: Any) -> GraphState:
    state.setdefault("flags", {})["blocked"] = True
    error = {"node": "generate_table_batch_report", "error_type": code, "message": message}
    error.update(extra)
    state.setdefault("errors", []).append(error)
    state["report"] = {
        "final_outcome": "blocked",
        "overall_summary": message,
        "overall_risk_level": "low",
        "findings": [],
    }
    return state


def _source_file(state: GraphState, sheet: dict[str, Any]) -> dict[str, Any]:
    files = _as_records(state.get("files") or [])
    if files:
        return files[0]
    return {
        "file_id": sheet.get("source_file_id"),
        "original_name": sheet.get("source_file_name"),
        "size_bytes": sheet.get("source_file_size_bytes"),
    }


def _file_size_bytes(file_item: dict[str, Any]) -> int:
    for key in ("size_bytes", "file_size_bytes", "file_size", "size"):
        size = _as_int(file_item.get(key), -1)
        if size >= 0:
            return size
    return 0


def _normalise_parse_rates(sheet: dict[str, Any]) -> dict[str, float]:
    raw = _as_record(sheet.get("parse_layer_pass_rate") or sheet.get("parse_metrics"))
    rates: dict[str, float] = {}
    for key in _PARSE_RATE_KEYS:
        value = _as_number(raw.get(key))
        rates[key] = min(100.0, max(0.0, value))
    return rates


def _prescription_fact(raw: dict[str, Any], patient_id: str, index: int) -> dict[str, Any]:
    normalized = _as_record(raw.get("normalized"))
    raw_columns = _as_record(raw.get("raw_columns"))
    source_row_idx = _as_int(raw.get("source_row_idx") or raw.get("row_idx") or raw.get("row_number"), index)
    prescription_id = str(raw.get("prescription_id") or raw.get("id") or f"{patient_id}-rx-{index}")
    return {
        "prescription_id": prescription_id,
        "prescription_serial_no": str(raw.get("prescription_serial_no") or raw.get("serial_no") or ""),
        "prescription_date": str(raw.get("prescription_date") or raw.get("date") or ""),
        "source_row_idx": source_row_idx,
        "raw_columns": {
            "raw_name": str(raw_columns.get("raw_name") or raw.get("raw_name") or raw.get("medication_name") or ""),
            "medication_frequency": str(raw_columns.get("medication_frequency") or ""),
            "medication_route": str(raw_columns.get("medication_route") or ""),
            "medication_grade": str(raw_columns.get("medication_grade") or raw.get("medication_grade") or ""),
            "medication_specification": str(raw_columns.get("medication_specification") or raw.get("medication_specification") or ""),
            "medication_quantity": str(raw_columns.get("medication_quantity") or raw.get("medication_quantity") or ""),
            "medication_package_unit": str(raw_columns.get("medication_package_unit") or raw.get("medication_package_unit") or ""),
            "medication_cost": str(raw_columns.get("medication_cost") or raw.get("medication_cost") or ""),
            "diagnoses": str(raw_columns.get("diagnoses") or raw.get("diagnoses") or ""),
            "doctor_id": str(raw_columns.get("doctor_id") or raw.get("doctor_id") or ""),
        },
        "normalized": {
            "drug_class_normalized": str(normalized.get("drug_class_normalized") or raw.get("drug_class_normalized") or ""),
            "dose_value": normalized.get("dose_value") if isinstance(normalized.get("dose_value"), (int, float)) else None,
            "dose_unit": str(normalized.get("dose_unit") or raw.get("dose_unit") or "") or None,
            "frequency_normalized": str(normalized.get("frequency_normalized") or raw.get("frequency_normalized") or "") or None,
            "route_normalized": str(normalized.get("route_normalized") or raw.get("route_normalized") or "") or None,
            "duration_days": normalized.get("duration_days") if isinstance(normalized.get("duration_days"), (int, float)) else None,
            "indication_tags": _as_strings(normalized.get("indication_tags") or raw.get("indication_tags")),
        },
        "triggered_rule_finding_ids": _as_strings(raw.get("triggered_rule_finding_ids")),
        "terminology": _as_record(raw.get("terminology")),
        "terminology_ref": _as_record(raw.get("terminology_ref")),
        "terminology_mode": str(raw.get("terminology_mode") or ""),
    }


def _rule_group(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    if not text:
        return None
    if text in _RULE_GROUPS:
        return text
    if "indication" in text:
        return "indication_missing"
    if "selection" in text or "drug_choice" in text or "special_population" in text:
        return "drug_selection_review"
    if "duplicate" in text or "repeat" in text:
        return "duplicate_medication"
    if "dose" in text or "dosage" in text or "route" in text or "frequency" in text:
        return "dose_out_of_range"
    if "ddi" in text or "interaction" in text:
        return "ddi_pair_hit"
    return None


def _finding_patient_id(finding: dict[str, Any]) -> str:
    payload = _as_record(finding.get("payload") or finding.get("payload_json"))
    for key in ("patient_id", "patient_key"):
        value = finding.get(key) or payload.get(key)
        if value:
            return str(value)
    return ""


def _normalise_table_cell_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    provenance = _as_record(evidence.get("provenance") or evidence.get("provenance_json"))
    row_idx = _as_int(provenance.get("row_idx") or evidence.get("row_idx"), 0)
    return {
        "evidence_id": str(evidence.get("evidence_id") or evidence.get("id") or ""),
        "source_id": str(evidence.get("source_id") or evidence.get("cell_source_id") or ""),
        "provenance": {
            "row_idx": row_idx,
            "sheet_name": str(provenance.get("sheet_name") or evidence.get("sheet_name") or ""),
            "col_letter": str(provenance.get("col_letter") or evidence.get("col_letter") or ""),
            "col_name": str(provenance.get("col_name") or evidence.get("col_name") or ""),
            "raw_value": str(provenance.get("raw_value") or evidence.get("raw_value") or ""),
            "merged_from_coord": str(provenance.get("merged_from_coord") or ""),
            "unmerged_from": str(provenance.get("unmerged_from") or ""),
            "evidence_subtype": str(provenance.get("evidence_subtype") or "primary"),
        },
    }


def _normalise_kb_evidence(evidence: dict[str, Any]) -> dict[str, Any]:
    return {
        "evidence_id": str(evidence.get("evidence_id") or evidence.get("id") or ""),
        "doc_title": str(evidence.get("doc_title") or evidence.get("source_title") or ""),
        "doc_version": str(evidence.get("doc_version") or ""),
        "page_no": evidence.get("page_no") if isinstance(evidence.get("page_no"), int) else None,
        "paragraph_id": str(evidence.get("paragraph_id") or ""),
        "source_id": str(evidence.get("source_id") or evidence.get("doc_id") or ""),
        "source_chunk_id": str(evidence.get("source_chunk_id") or evidence.get("chunk_id") or ""),
        "rule_ref": str(evidence.get("rule_ref") or evidence.get("rule_id") or ""),
        "quote_text": str(evidence.get("quote_text") or evidence.get("text") or ""),
        "structured_asset_ref": _as_record(evidence.get("structured_asset_ref")),
        "quote_hash": str(evidence.get("quote_hash") or ""),
    }


def _rule_hit(finding: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    group = _rule_group(
        finding.get("rule_group")
        or finding.get("rule_kind")
        or finding.get("finding_type")
        or finding.get("source")
    )
    if not group:
        return None, None

    evidence_items = _as_records(finding.get("evidence") or [])
    table_evidence: list[dict[str, Any]] = []
    kb_evidence: list[dict[str, Any]] = []
    for item in evidence_items:
        kind = str(item.get("source_kind") or item.get("evidence_kind") or "").lower()
        provenance = _as_record(item.get("provenance") or item.get("provenance_json"))
        source_id = str(item.get("cell_source_id") or item.get("source_id") or "")
        has_cell_shape = bool(
            item.get("cell_source_id")
            or provenance.get("row_idx")
            or (source_id.count(":") == 2 and provenance)
        )
        if kind == "table_cell" or has_cell_shape:
            table_evidence.append(_normalise_table_cell_evidence(item))
        else:
            kb_evidence.append(_normalise_kb_evidence(item))

    evidence_count = len(table_evidence) + len(kb_evidence)
    if evidence_count > _MAX_EVIDENCE_PER_FINDING:
        raise ValueError("table_batch_evidence_limit_exceeded")

    finding_id = str(finding.get("finding_id") or finding.get("id") or "")
    rule_id = str(finding.get("rule_id") or finding.get("rule_ref") or finding.get("source_rule_ref") or "rule_id_unknown")
    involved_prescription_ids = _as_strings(finding.get("involved_prescription_ids") or finding.get("prescription_ids"))
    involved_source_rows = [
        _as_int(item)
        for item in (finding.get("involved_source_rows") or finding.get("source_rows") or [])
        if _as_int(item) > 0
    ] if isinstance(finding.get("involved_source_rows") or finding.get("source_rows"), list) else []
    evidence_status = str(finding.get("evidence_status") or ("anchored" if table_evidence and kb_evidence else "needs_evidence"))
    if evidence_status not in {"anchored", "blocked", "needs_evidence"}:
        evidence_status = "needs_evidence"
    trigger_conditions = _as_records(finding.get("trigger_conditions") or [])
    evaluation = _as_record(trigger_conditions[0].get("evaluation")) if trigger_conditions else {}
    payload = _as_record(finding.get("payload") or finding.get("payload_json"))
    trigger_explanation = str(payload.get("trigger_explanation") or finding.get("trigger_description") or f"rule_id={rule_id} 触发")
    clinical_action = payload.get("clinical_action")
    recommendation = payload.get("recommendation")
    return group, {
        "finding_id": finding_id,
        "rule_id": rule_id,
        "rule_group": group,
        "dimension": str(finding.get("dimension") or payload.get("rule_dimension") or ""),
        "rule_kind": "deterministic",
        "trigger_description": trigger_explanation,
        "involved_prescription_ids": involved_prescription_ids,
        "involved_source_rows": involved_source_rows,
        "trigger_conditions": trigger_conditions,
        "evaluation": evaluation,
        "condition_results": _as_records(payload.get("condition_results")),
        "expected_vs_actual": _as_record(payload.get("expected_vs_actual")),
        "matched_assets": _as_records(payload.get("matched_assets")),
        "evidence": {
            "table_cell_evidences": table_evidence,
            "kb_chunk_evidences": kb_evidence,
        },
        "display_text": trigger_explanation or f"命中规则：rule_id={rule_id}",
        "llm_explanation": None,
        "clinical_action": clinical_action if isinstance(clinical_action, (str, dict)) else None,
        "recommendation": recommendation if isinstance(recommendation, (str, dict)) else None,
        "evidence_status": evidence_status,
        "needs_pharmacist_review": True,
    }


def _patient_report(
    raw: dict[str, Any],
    *,
    index: int,
    rule_hits: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    patient_id = str(raw.get("patient_id") or raw.get("patient_key") or f"patient_{index}")
    prescriptions = [
        _prescription_fact(item, patient_id, idx)
        for idx, item in enumerate(_as_records(raw.get("prescriptions") or raw.get("prescription_facts")), start=1)
    ]
    row_values = raw.get("source_rows") or raw.get("row_indices") or []
    source_rows = [_as_int(item) for item in row_values if _as_int(item) > 0] if isinstance(row_values, list) else []
    if not source_rows:
        source_rows = [item["source_row_idx"] for item in prescriptions if item.get("source_row_idx")]

    patient_meta_raw = _as_record(raw.get("patient_meta"))
    patient_meta = {
        "name_masked": str(patient_meta_raw.get("name_masked") or raw.get("name_masked") or _mask_name(patient_meta_raw.get("name") or raw.get("name"))),
        "gender": str(patient_meta_raw.get("gender") or raw.get("gender") or ""),
        "age_group": str(patient_meta_raw.get("age_group") or raw.get("age_group") or ""),
        "department": str(patient_meta_raw.get("department") or raw.get("department") or ""),
        "patient_external_id": str(patient_meta_raw.get("patient_external_id") or raw.get("patient_external_id") or ""),
    }

    indication_tags = _unique([
        tag
        for prescription in prescriptions
        for tag in _as_strings(_as_record(prescription.get("normalized")).get("indication_tags"))
    ] + _as_strings(raw.get("indication_tags")))
    drug_classes = Counter(
        str(_as_record(prescription.get("normalized")).get("drug_class_normalized") or "")
        for prescription in prescriptions
    )
    drug_class_rows = [
        {"drug_class": drug_class, "count": count}
        for drug_class, count in sorted(drug_classes.items())
        if drug_class
    ]

    return {
        "patient_id": patient_id,
        "patient_meta": patient_meta,
        "source_rows": source_rows,
        "prescriptions": prescriptions,
        "rule_hits": {group: rule_hits.get(group, []) for group in _RULE_GROUPS},
        "facts_display": {
            "indication_dim": {
                "indication_tags": indication_tags,
                "hits": rule_hits.get("indication_missing", []),
                "llm_disabled": True,
            },
            "drug_choice_dim": {
                "drug_classes": drug_class_rows,
                "hits": rule_hits.get("drug_selection_review", []),
                "llm_disabled": True,
            },
            "duplicate_dim": {"hits": rule_hits.get("duplicate_medication", [])},
            "dose_dim": {"hits": rule_hits.get("dose_out_of_range", [])},
            "ddi_dim": {
                "hits": rule_hits.get("ddi_pair_hit", []),
                "clinical_action_hidden": True,
            },
        },
        "insufficient_facts": _as_strings(raw.get("insufficient_facts") or raw.get("missing_fields")),
        "not_judged": _as_records(raw.get("not_judged")),
    }


def _issue_only_table(patient_reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for patient in patient_reports:
        rule_hits = _as_record(patient.get("rule_hits"))
        hit_counts = {
            group: len(_as_records(rule_hits.get(group)))
            for group in _RULE_GROUPS
        }
        total_hits = sum(hit_counts.values())
        if total_hits <= 0:
            continue
        prescriptions = _as_records(patient.get("prescriptions"))
        rows.append({
            "patient_id": str(patient.get("patient_id") or ""),
            "patient_meta": _as_record(patient.get("patient_meta")),
            "source_rows": patient.get("source_rows") if isinstance(patient.get("source_rows"), list) else [],
            "prescription_count": len(prescriptions),
            "rule_hit_count": total_hits,
            "rule_groups": {group: count for group, count in hit_counts.items() if count},
            "prescriptions": [
                {
                    "prescription_id": str(prescription.get("prescription_id") or ""),
                    "source_row_idx": prescription.get("source_row_idx"),
                    "drug_name": str(_as_record(prescription.get("raw_columns")).get("raw_name") or ""),
                    "diagnoses": str(_as_record(prescription.get("raw_columns")).get("diagnoses") or ""),
                }
                for prescription in prescriptions[:20]
            ],
        })
    return rows


def _prescription_text(prescription: dict[str, Any]) -> str:
    raw_columns = _as_record(prescription.get("raw_columns"))
    normalized = _as_record(prescription.get("normalized"))
    name = str(raw_columns.get("raw_name") or "")
    parts = [name] if name else []
    dose_value = normalized.get("dose_value")
    dose_unit = str(normalized.get("dose_unit") or "")
    if isinstance(dose_value, (int, float)):
        parts.append(f"{dose_value:g}{dose_unit}")
    route = str(raw_columns.get("medication_route") or normalized.get("route_normalized") or "")
    frequency = str(raw_columns.get("medication_frequency") or normalized.get("frequency_normalized") or "")
    if route:
        parts.append(route)
    if frequency:
        parts.append(frequency)
    return " ".join(parts) or "-"


def _patient_prescription_ids(prescriptions: list[dict[str, Any]]) -> str:
    return "、".join(_unique([
        str(item.get("prescription_serial_no") or item.get("prescription_id") or "")
        for item in prescriptions
    ])) or "-"


def _patient_diagnoses(prescriptions: list[dict[str, Any]]) -> str:
    diagnoses = _unique([
        str(_as_record(item.get("raw_columns")).get("diagnoses") or "")
        for item in prescriptions
    ])
    return "；".join(diagnoses) or "-"


def _ppi_medication_summary(prescriptions: list[dict[str, Any]]) -> str:
    ppi_rows = []
    for prescription in prescriptions:
        normalized = _as_record(prescription.get("normalized"))
        drug_class = str(normalized.get("drug_class_normalized") or "").upper()
        if drug_class in {"PPI", "P-CAB", "PCAB"}:
            ppi_rows.append(_prescription_text(prescription))
    if not ppi_rows:
        ppi_rows = [_prescription_text(item) for item in prescriptions]
    return "；".join(_unique(ppi_rows)) or "-"


def _short_text(value: Any, *, limit: int = 140) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return f"{text[:limit].rstrip()}..."


def _involved_prescriptions(hit: dict[str, Any], prescriptions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids = set(_as_strings(hit.get("involved_prescription_ids")))
    if not ids:
        return prescriptions
    selected = [
        item
        for item in prescriptions
        if str(item.get("prescription_id") or "") in ids
    ]
    return selected or prescriptions


def _prescription_normalized_summary(prescriptions: list[dict[str, Any]]) -> str:
    rows: list[str] = []
    for item in prescriptions:
        normalized = _as_record(item.get("normalized"))
        name = _prescription_text(item)
        dose = normalized.get("dose_value")
        dose_unit = str(normalized.get("dose_unit") or "")
        dose_text = f"{dose:g}{dose_unit}" if isinstance(dose, (int, float)) else "剂量缺失"
        route = str(normalized.get("route_normalized") or "途径缺失")
        frequency = str(normalized.get("frequency_normalized") or "频次缺失")
        rows.append(f"{name}（{dose_text}，{route}，{frequency}）")
    return "；".join(_unique(rows)) or "-"


def _hit_cell_value_summary(hit: dict[str, Any], *, limit: int = 4) -> str:
    evidence = _as_record(hit.get("evidence"))
    values: list[str] = []
    for item in _as_records(evidence.get("table_cell_evidences")):
        provenance = _as_record(item.get("provenance"))
        raw_value = str(provenance.get("raw_value") or "").strip()
        if not raw_value:
            continue
        col_name = str(provenance.get("col_name") or provenance.get("col_letter") or "字段").strip()
        values.append(f"{col_name}: {_short_text(raw_value, limit=80)}")
    return "；".join(_unique(values)[:limit])


def _hit_rule_id(hit: dict[str, Any]) -> str:
    return str(hit.get("rule_id") or "rule_id_unknown")


_VALUE_LABELS = {
    "drug": "药品",
    "normalized_drug": "规范药名",
    "dose": "单次剂量",
    "daily_dose": "日剂量",
    "frequency": "频次",
    "route": "途径",
    "duration": "疗程",
    "single_dose": "单次剂量",
    "diluents": "允许溶媒",
    "diluent": "溶媒",
    "infusion_minutes": "滴注时间",
    "max_duration": "最长疗程",
    "max_reconstitution_elapsed": "复溶/配制后最长时间",
    "reconstitution_elapsed_hours": "复溶/配制后时间",
    "components": "方案组成",
    "has_acid_suppressor": "PPI/P-CAB",
    "has_bismuth": "铋剂",
    "hp_antibiotic_count": "Hp 抗菌药种数",
    "management": "处置建议",
}
_VALUE_ORDER = (
    "drug",
    "normalized_drug",
    "single_dose",
    "dose",
    "daily_dose",
    "frequency",
    "route",
    "duration",
    "diluent",
    "diluents",
    "infusion_minutes",
    "reconstitution_elapsed_hours",
    "max_duration",
    "max_reconstitution_elapsed",
    "components",
    "has_acid_suppressor",
    "has_bismuth",
    "hp_antibiotic_count",
    "management",
)
_OP_LABELS = {
    "dose_outside_range": "单次剂量",
    "daily_dose_outside_range": "日剂量",
    "duration_outside_range": "疗程",
    "route_not_allowed": "给药途径",
    "frequency_not_allowed": "频次",
    "administration_constraint_violation": "注射给药约束",
    "hp_regimen_incomplete": "Hp 根除方案完整性",
    "ddi_pair_in_catalog": "DDI",
    "has_drug_pair": "DDI",
}


def _format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "有" if value else "无"
    if isinstance(value, (int, float)):
        return f"{value:g}" if isinstance(value, float) else str(value)
    if isinstance(value, dict):
        return _format_value_map(value)
    if isinstance(value, list):
        return "、".join(_format_value(item) for item in value if _format_value(item)) or "-"
    return str(value or "").strip()


def _format_value_map(value: dict[str, Any]) -> str:
    if not value:
        return "-"
    ordered_keys = [key for key in _VALUE_ORDER if key in value]
    ordered_keys.extend(key for key in value if key not in set(ordered_keys) and key != "violations")
    parts: list[str] = []
    for key in ordered_keys:
        item = value.get(key)
        if item in (None, "", [], {}):
            continue
        parts.append(f"{_VALUE_LABELS.get(key, key)}={_format_value(item)}")
    return "，".join(parts) or "-"


def _format_expected_violations(expected_vs_actual: dict[str, Any]) -> str:
    violations = _as_records(expected_vs_actual.get("violations"))
    if not violations:
        actual = _format_value_map(_as_record(expected_vs_actual.get("actual")))
        expected = _format_value_map(_as_record(expected_vs_actual.get("expected")))
        reason = str(expected_vs_actual.get("reason") or "").strip()
        return f"{reason}；实际：{actual}；期望：{expected}" if reason else f"实际：{actual}；期望：{expected}"

    rows: list[str] = []
    for item in violations:
        op = str(item.get("op") or "").strip()
        label = _OP_LABELS.get(op, op or "命中项")
        reason = str(item.get("reason") or "").strip()
        actual = _format_value_map(_as_record(item.get("actual")))
        expected = _format_value_map(_as_record(item.get("expected")))
        rows.append(f"{label}：{reason or '命中'}；实际：{actual}；期望：{expected}")
    return "；".join(rows)


def _format_hp_missing_components(actual: dict[str, Any]) -> str:
    missing: list[str] = []
    if actual.get("has_acid_suppressor") is False:
        missing.append("PPI/P-CAB")
    if actual.get("has_bismuth") is False:
        missing.append("铋剂")
    antibiotic_count = _as_int(actual.get("hp_antibiotic_count"), 0)
    if antibiotic_count < 2:
        missing.append(f"第{antibiotic_count + 1}种 Hp 抗菌药" if antibiotic_count == 1 else "两种 Hp 抗菌药")
    return "、".join(missing) or "待核对完整医嘱"


def _first_asset_summary(hit: dict[str, Any], asset_type: str) -> str:
    for asset in _as_records(hit.get("matched_assets")):
        if str(asset.get("asset_type") or "") == asset_type:
            return str(asset.get("summary") or asset.get("label") or "").strip()
    return ""


def _hit_detail(
    *,
    group: str,
    hit: dict[str, Any],
    patient: dict[str, Any],
    prescriptions: list[dict[str, Any]],
) -> str:
    involved = _involved_prescriptions(hit, prescriptions)
    medications = _ppi_medication_summary(involved)
    diagnoses = _patient_diagnoses(prescriptions)
    cell_values = _hit_cell_value_summary(hit)
    rule_id = _hit_rule_id(hit)

    if group == "indication_missing":
        return (
            f"适应证评估：诊断为「{_short_text(diagnoses)}」，处方含 PPI「{_short_text(medications)}」，"
            f"当前适应证词典未识别到 {_PPI_INDICATION_EXAMPLES} 等 PPI 指征标签；需结合病历和已绑定参考文献复核用药依据。"
            f"（规则 {rule_id}）"
        )
    if group == "drug_selection_review":
        expected_vs_actual = _as_record(hit.get("expected_vs_actual"))
        hp_asset_summary = _first_asset_summary(hit, "hp_eradication_regimen")
        if hp_asset_summary or _hit_rule_id(hit) == "ppi_hp_eradication_regimen_incomplete_v1":
            actual = _as_record(expected_vs_actual.get("actual"))
            expected = _as_record(expected_vs_actual.get("expected"))
            return (
                f"Hp 根除方案完整性：诊断为「{_short_text(diagnoses)}」，上传医嘱为「{_short_text(_prescription_normalized_summary(involved))}」；"
                f"期望方案为「{_short_text(_format_value_map(expected))}」，当前为「{_short_text(_format_value_map(actual))}」，"
                f"缺少或需核对「{_format_hp_missing_components(actual)}」。"
                f"{_short_text(hp_asset_summary, limit=100) if hp_asset_summary else ''}（规则 {rule_id}）"
            )
        context = cell_values or _short_text(diagnoses)
        return (
            f"药物选择：患者年龄、诊断或器官功能字段命中需复核信号「{context}」，同时处方含 PPI「{_short_text(medications)}」；"
            f"需复核该品种在特殊人群/器官功能状态下的选择依据、剂量和监测要求。（规则 {rule_id}）"
        )
    if group == "duplicate_medication":
        return (
            f"重复用药：同一序号内出现多个抑酸相关药品「{_short_text(_ppi_medication_summary(involved or prescriptions))}」；"
            f"需复核是否为重复 PPI 或 PPI/P-CAB 合用。（规则 {rule_id}）"
        )
    if group == "dose_out_of_range":
        expected = _as_record(hit.get("expected_vs_actual"))
        if expected:
            return (
                f"用法用量：{_short_text(str(hit.get('trigger_description') or '命中用法用量规则'))}；"
                f"{_short_text(_format_expected_violations(expected), limit=260)}。（规则 {rule_id}）"
            )
        return (
            f"用法用量：处方字段为「{_short_text(_prescription_normalized_summary(involved))}」，"
            f"命中当前 package 的剂量、给药途径或频次筛查规则；需对照说明书和院内规则复核。（规则 {rule_id}）"
        )
    if group == "ddi_pair_hit":
        clinical_action = hit.get("clinical_action")
        action_text = ""
        if isinstance(clinical_action, dict):
            action_text = "；".join(
                str(clinical_action.get(key) or "")
                for key in ("severity", "mechanism", "management", "monitoring")
                if clinical_action.get(key)
            )
        return (
            f"相互作用 DDI：同一序号内药品组合「{_short_text('；'.join(_prescription_text(item) for item in involved) or medications)}」"
            f"命中 PPI 相互作用重点关注规则；{_short_text(action_text or '需结合说明书/指南确认相互作用风险与处置方式')}。（规则 {rule_id}）"
        )
    label = _RULE_GROUP_LABELS.get(group, group)
    return f"{label}：命中规则 {rule_id}，需药师结合原始表格和参考文献复核。"


def _hit_summary(
    rule_hits: dict[str, Any],
    *,
    patient: dict[str, Any],
    prescriptions: list[dict[str, Any]],
) -> tuple[int, str, list[str]]:
    details: list[str] = []
    total = 0
    for group in _RULE_GROUPS:
        hits = _as_records(rule_hits.get(group))
        if not hits:
            continue
        total += len(hits)
        for hit in hits:
            details.append(_hit_detail(group=group, hit=hit, patient=patient, prescriptions=prescriptions))
    return total, "；".join(details) or "-", details


def _rule_hit_prescription_count(prescriptions: list[dict[str, Any]]) -> int:
    return sum(1 for item in prescriptions if _as_strings(item.get("triggered_rule_finding_ids")))


def _business_rows(patient_reports: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    all_rows: list[dict[str, Any]] = []
    hit_rows: list[dict[str, Any]] = []
    hit_prescription_count = 0
    for patient in patient_reports:
        prescriptions = _as_records(patient.get("prescriptions"))
        meta = _as_record(patient.get("patient_meta"))
        rule_hits = _as_record(patient.get("rule_hits"))
        hit_count, issue_text, issue_details = _hit_summary(rule_hits, patient=patient, prescriptions=prescriptions)
        patient_hit_prescriptions = _rule_hit_prescription_count(prescriptions)
        if hit_count and patient_hit_prescriptions == 0:
            patient_hit_prescriptions = len(prescriptions)
        hit_prescription_count += patient_hit_prescriptions
        row = {
            "serial_no": str(patient.get("patient_id") or ""),
            "prescription_no": _patient_prescription_ids(prescriptions),
            "patient_id": str(meta.get("patient_external_id") or "-"),
            "department": str(meta.get("department") or ""),
            "diagnoses": _patient_diagnoses(prescriptions),
            "ppi_medications": _ppi_medication_summary(prescriptions),
            "screening_status": (("规则命中，需药师复核；部分规则未判断（信息不足）" if hit_count else "未判断（信息不足）")
                                 if patient.get("insufficient_facts") or patient.get("not_judged")
                                 else "规则命中，需药师复核" if hit_count else "未命中规则"),
            "issue_summary": issue_text,
            "issue_details": issue_details,
            "rule_hit_count": hit_count,
            "insufficient_facts": patient.get("insufficient_facts") or [],
            "not_judged": patient.get("not_judged") or [],
        }
        all_rows.append(row)
        if hit_count:
            hit_rows.append({key: value for key, value in row.items() if key != "screening_status"})
    return all_rows, hit_rows, hit_prescription_count


def _reason_analysis(patient_reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for group in _RULE_GROUPS:
        patient_count = 0
        finding_count = 0
        for patient in patient_reports:
            hits = _as_records(_as_record(patient.get("rule_hits")).get(group))
            if hits:
                patient_count += 1
                finding_count += len(hits)
        rows.append({
            "rule_group": group,
            "dimension": _RULE_GROUP_LABELS.get(group, group),
            "patient_count": patient_count,
            "finding_count": finding_count,
            "review_point": _RULE_GROUP_REVIEW_POINTS.get(group, ""),
        })
    return rows


def _business_summary(
    total_patients: int,
    total_prescriptions: int,
    hit_rows: list[dict[str, Any]],
    hit_prescription_count: int,
) -> dict[str, Any]:
    hit_patient_count = len(hit_rows)
    rate = round((hit_patient_count / total_patients * 100), 2) if total_patients else 0.0
    return {
        "reviewed_patient_count": total_patients,
        "reviewed_prescription_count": total_prescriptions,
        "rule_hit_prescription_count": hit_prescription_count,
        "rule_hit_patient_count": hit_patient_count,
        "rule_hit_rate_percent": rate,
    }


def refresh_table_batch_human_facing_views(report: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(report, dict):
        return report
    patient_reports = _as_records(report.get("patients"))
    if not patient_reports:
        return report
    total_prescriptions = sum(len(patient.get("prescriptions") or []) for patient in patient_reports)
    prescription_rows, rule_hit_rows, rule_hit_prescription_count = _business_rows(patient_reports)
    business_summary = _business_summary(
        len(patient_reports),
        total_prescriptions,
        rule_hit_rows,
        rule_hit_prescription_count,
    )
    human_views = dict(_as_record(report.get("human_facing_views")))
    human_views.update({
        "issue_only_table": _issue_only_table(patient_reports),
        "prescription_screening_table": prescription_rows,
        "rule_hit_detail_table": rule_hit_rows,
        "reason_analysis": _reason_analysis(patient_reports),
        "management_actions": list(_MANAGEMENT_ACTIONS),
        "business_summary": business_summary,
        "full_machine_readable_preserved": True,
    })
    refreshed = dict(report)
    refreshed["human_facing_views"] = human_views
    return refreshed


def _capacity_check(
    state: GraphState,
    *,
    sheet: dict[str, Any],
    patients: list[dict[str, Any]],
    findings: list[dict[str, Any]],
) -> tuple[str, str, dict[str, Any]] | None:
    file_item = _source_file(state, sheet)
    row_count = len(_as_records(sheet.get("rows") or []))
    if row_count == 0:
        row_count = sum(max(0, _as_int(item.get("row_count"))) for item in patients)
    sheet_count = _as_int(sheet.get("sheet_count"), len(_as_records(sheet.get("sheets") or [])))
    file_size = _file_size_bytes(file_item)
    if file_size > _MAX_FILE_BYTES:
        return "table_batch_file_size_limit_exceeded", "表格文件超过 50 MB，请拆分为多个 run。", {"file_size_bytes": file_size}
    if row_count > _MAX_ROWS:
        return "table_batch_row_limit_exceeded", "表格行数超过 5000，请拆分为多个 run。", {"row_count": row_count}
    if len(patients) > _MAX_PATIENTS:
        return "table_batch_patient_limit_exceeded", "患者数超过 500，请拆分为多个 run。", {"patient_count": len(patients)}
    if sheet_count > _MAX_SHEETS:
        return "table_batch_sheet_limit_exceeded", "工作表数量超过 5，请拆分为多个 run。", {"sheet_count": sheet_count}
    if len(findings) > _MAX_FINDINGS:
        return "table_batch_finding_limit_exceeded", "规则命中数量超过 10000，请拆分为多个 run。", {"finding_count": len(findings)}
    return None


def generate_table_batch_report(state: GraphState) -> GraphState:
    sheet = _as_record(state.get("expanded_table_sheet"))
    table_patient_facts = _as_records(state.get("table_patient_facts") or [])
    findings = _as_records(state.get("findings") or [])
    capacity_error = _capacity_check(state, sheet=sheet, patients=table_patient_facts, findings=findings)
    if capacity_error:
        code, message, extra = capacity_error
        return _block(state, code=code, message=message, **extra)

    file_item = _source_file(state, sheet)
    source_file_id = str(sheet.get("source_file_id") or file_item.get("file_id") or "")
    product_id = str(state.get("product_id") or "clinical_table_batch_review")
    runtime_adapter = str(state.get("runtime_adapter") or "clinical_table_batch")
    preloaded = _as_record(state.get("preloaded_skill_config"))
    report_title = str(preloaded.get("report_title") or _REPORT_TITLE)
    if runtime_adapter == "clinical_prescription_json":
        report_title = str(preloaded.get("report_title") or _PPI_SINGLE_REPORT_TITLE)
    if "点评" in report_title:
        report_title = _PPI_SINGLE_REPORT_TITLE if runtime_adapter == "clinical_prescription_json" else _REPORT_TITLE

    raw_rule_hits_by_patient: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    all_rule_hits: dict[str, list[dict[str, Any]]] = defaultdict(list)
    single_patient_id = ""
    if len(table_patient_facts) == 1:
        single_patient_id = str(table_patient_facts[0].get("patient_id") or table_patient_facts[0].get("patient_key") or "patient_1")

    try:
        for finding in findings:
            group, hit = _rule_hit(finding)
            if not group or not hit:
                continue
            patient_id = _finding_patient_id(finding) or single_patient_id
            if patient_id:
                raw_rule_hits_by_patient[patient_id][group].append(hit)
            all_rule_hits[group].append(hit)
    except ValueError as exc:
        if str(exc) == "table_batch_evidence_limit_exceeded":
            return _block(
                state,
                code="table_batch_evidence_limit_exceeded",
                message="单条规则证据数量超过 50，请拆分为多个 run。",
            )
        raise

    patient_reports = [
        _patient_report(
            patient,
            index=idx,
            rule_hits=raw_rule_hits_by_patient.get(
                str(patient.get("patient_id") or patient.get("patient_key") or f"patient_{idx}"),
                {},
            ),
        )
        for idx, patient in enumerate(table_patient_facts, start=1)
    ]
    total_prescriptions = sum(len(patient.get("prescriptions") or []) for patient in patient_reports)
    indication_count = sum(
        len(_as_strings(_as_record(prescription.get("normalized")).get("indication_tags")))
        for patient in patient_reports
        for prescription in _as_records(patient.get("prescriptions") or [])
    )
    if indication_count == 0:
        indication_count = sum(
            len(_as_record(_as_record(patient.get("facts_display")).get("indication_dim")).get("indication_tags") or [])
            for patient in patient_reports
        )
    drug_class_count = sum(
        1
        for patient in patient_reports
        for prescription in _as_records(patient.get("prescriptions") or [])
        if _as_record(prescription.get("normalized")).get("drug_class_normalized")
    )
    insufficient_count = sum(1 for patient in patient_reports if patient.get("insufficient_facts"))
    table_batch_report = {
        "schema_version": "v2",
        "product_id": product_id,
        "runtime_adapter": runtime_adapter,
        "pilot_status": "pilot_unsigned_by_clinician",
        "report_title": report_title,
        "generated_at": utc_now_iso(),
        "run_id": str(state.get("run_id") or ""),
        "source_file_id": source_file_id,
        "terminology_ref": _as_record(state.get("terminology_ref")),
        "terminology_identity": _as_record(state.get("terminology_identity")),
        "watermark": _PILOT_WATERMARK,
        "summary": {
            "total_patients": len(patient_reports),
            "total_prescriptions": total_prescriptions,
            "rules_triggered": {
                **{group: len(all_rule_hits.get(group, [])) for group in _RULE_GROUPS},
                "indication_extracted": indication_count,
                "drug_class_categorized": drug_class_count,
            },
            "insufficient_info_count": insufficient_count,
            "parse_layer_pass_rate": _normalise_parse_rates(sheet),
        },
        "patients": patient_reports,
        "human_facing_views": {},
    }
    table_batch_report = refresh_table_batch_human_facing_views(table_batch_report)

    report_bytes = len(dumps_json(table_batch_report).encode("utf-8"))
    if report_bytes > _MAX_ANALYSIS_RESULT_BYTES:
        return _block(
            state,
            code="table_batch_report_size_limit_exceeded",
            message="表格报告超过 5 MB，请拆分为多个 run。",
            report_size_bytes=report_bytes,
        )

    state["table_batch_report"] = table_batch_report
    state["report"] = {
        "final_outcome": "insufficient_info",
        "overall_summary": "PPI 表格规则筛查报告已生成；当前结果需药师复核。",
        "overall_risk_level": "low",
        "findings": findings,
        "table_batch_report": table_batch_report,
    }
    return state
