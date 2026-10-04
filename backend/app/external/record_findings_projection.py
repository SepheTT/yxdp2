from __future__ import annotations

import json
from typing import Any


RECORD_FINDINGS_SCHEMA_VERSION = "record_findings_v1"
CLINICAL_PRESCRIPTION_REVIEW_ADAPTER_KIND = "clinical_prescription_review"
_SEED_PPI_REFERENCE_DOC_ID = "seed-ppi-prescription-review-reference-kb"
_SEED_PPI_REFERENCE_TITLE = "PPI 表格批量规则筛查参考依据"
_SEED_PPI_REFERENCE_PUBLIC_TITLE = "PPI 规则筛查参考依据"

INTERNAL_RESULT_DENYLIST = frozenset(
    {
        "run_id",
        "review_run_id",
        "case_id",
        "case_skill_run_id",
        "file_id",
        "storage_key",
        "stored_path",
        "artifact_id",
        "kb_chunk_id",
        "chart_document_id",
        "internal_error",
        "raw_graph_state",
    }
)

_DIMENSION_LABELS = {
    "indication_missing": "适应证",
    "drug_selection_review": "药物选择",
    "duplicate_medication": "重复用药",
    "dose_out_of_range": "用法用量",
    "ddi_pair_hit": "相互作用",
    "indication": "适应证",
    "drug_selection": "药物选择",
    "duplicate": "重复用药",
    "dose": "用法用量",
    "dosage": "用法用量",
    "dose_route_frequency": "用法用量",
    "ddi": "相互作用",
}

# Package-backed PPI runs may still carry English recommendation text in frozen
# compiled bundles. Keep this map in sync with the built-in YAML fallback until
# the package is recompiled and republished with Chinese recommendation text.
_PPI_RULE_RECOMMENDATIONS_ZH = {
    "ppi_omeprazole_clopidogrel_ddi_v1": "如需在氯吡格雷治疗期间进行胃保护，请优先评估换用 CYP2C19 抑制作用较弱的 PPI，并记录联合用药理由。",
    "ppi_high_risk_ddi_watchlist_v1": "请结合相互作用严重度、发生机制和患者用药目的，复核是否需要调整给药时间、加强监测、替代治疗或更换药物。",
    "ppi_dose_route_frequency_required_v1": "请结合说明书蒸馏的给药方案，复核给药途径、单次剂量、频次、日剂量、疗程及注射给药约束后，再判断 PPI 用法用量是否合理。",
    "ppi_selection_special_population_v1": "请结合年龄、肝肾功能、妊娠哺乳等特殊人群因素，复核所选 PPI 品种、给药途径、剂量和监测要求是否合适。",
    "ppi_duplicate_ppi_or_pcab_v1": "除非有明确专科理由支持短期联合抑酸治疗，否则建议保留一种有临床依据的抑酸药物并避免重复用药。",
    "ppi_indication_required_v1": "请确认是否存在 GERD、消化性溃疡、Hp 根除、上消化道出血、应激性溃疡预防或其他指南支持的 PPI 适应证。",
    "ppi_hp_eradication_regimen_incomplete_v1": "当适应证为 Hp 根除时，请核对医嘱是否包含抑酸药、铋剂和两种合适抗菌药；如方案不完整，应记录原因或补齐医嘱。",
}

_PPI_RULE_TITLES_ZH = {
    "ppi_omeprazole_clopidogrel_ddi_v1": "PPI 与氯吡格雷相互作用需复核",
    "ppi_high_risk_ddi_watchlist_v1": "PPI 相关相互作用需复核",
    "ppi_dose_route_frequency_required_v1": "PPI 用法用量需复核",
    "ppi_selection_special_population_v1": "PPI 特殊人群用药需复核",
    "ppi_duplicate_ppi_or_pcab_v1": "重复抑酸用药需复核",
    "ppi_indication_required_v1": "PPI 适应证需复核",
    "ppi_hp_eradication_regimen_incomplete_v1": "Hp 根除方案完整性需核对",
}


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).strip()


def _loads_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return default


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _text_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [text for item in value if (text := _text(item))]
    text = _text(value)
    return [text] if text else []


def _join_texts(values: list[Any], *, limit: int = 5) -> str:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = _text(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
        if len(result) >= limit:
            break
    return "、".join(result)


def _safe_strip(value: Any) -> Any:
    if isinstance(value, dict):
        stripped: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if key_text.startswith("_") or key_text in INTERNAL_RESULT_DENYLIST:
                continue
            stripped[key_text] = _safe_strip(item)
        return stripped
    if isinstance(value, list):
        return [_safe_strip(item) for item in value]
    return value


def validate_prescription_review_input(input_payload: Any) -> list[dict[str, Any]]:
    errors: list[dict[str, Any]] = []
    if not isinstance(input_payload, dict):
        return [{"code": "INVALID_JSON_SCHEMA", "message": "input must be a JSON object."}]
    records = input_payload.get("records")
    if not isinstance(records, list) or not records:
        return [{"code": "INVALID_JSON_SCHEMA", "message": "input.records must be a non-empty array."}]
    seen_record_ids: set[str] = set()
    for index, record in enumerate(records):
        path = f"records[{index}]"
        if not isinstance(record, dict):
            errors.append({"code": "INVALID_JSON_SCHEMA", "message": f"{path} must be an object."})
            continue
        record_id = _text(record.get("record_id"))
        if not record_id:
            errors.append({"code": "MISSING_RECORD_ID", "message": f"{path}.record_id is required."})
        elif record_id in seen_record_ids:
            errors.append({"code": "DUPLICATE_RECORD_ID", "message": f"{path}.record_id must be unique."})
        else:
            seen_record_ids.add(record_id)
        drugs = record.get("drugs")
        if not isinstance(drugs, list) or not drugs:
            errors.append({"code": "INVALID_JSON_SCHEMA", "message": f"{path}.drugs must be a non-empty array."})
            continue
        for drug_index, drug in enumerate(drugs):
            drug_path = f"{path}.drugs[{drug_index}]"
            if not isinstance(drug, dict):
                errors.append({"code": "INVALID_JSON_SCHEMA", "message": f"{drug_path} must be an object."})
                continue
            if not _text(drug.get("drug_name")):
                errors.append({"code": "INVALID_JSON_SCHEMA", "message": f"{drug_path}.drug_name is required."})
    return errors


def _input_records(input_payload: Any) -> list[dict[str, Any]]:
    if not isinstance(input_payload, dict):
        return []
    return [record for record in _as_list(input_payload.get("records")) if isinstance(record, dict)]


def _request_input_from_run_row(run_row: dict[str, Any]) -> dict[str, Any]:
    request = _loads_json(run_row.get("request_json"), {})
    if not isinstance(request, dict):
        return {}
    input_payload = request.get("input")
    return input_payload if isinstance(input_payload, dict) else {}


def _record_shell(record: dict[str, Any], *, default_status: str) -> dict[str, Any]:
    patient = record.get("patient") if isinstance(record.get("patient"), dict) else {}
    return {
        "record_id": _text(record.get("record_id")),
        "row_index": record.get("row_index"),
        "prescription_no": _text(record.get("prescription_no")) or None,
        "patient_id": _text(patient.get("id")) or None,
        "status": default_status,
        "findings": [],
        "error_code": None,
        "error_message": None,
        "retryable": False,
    }


# Fallback display-only filter for PPI/P-CAB drug names. The rule engine remains
# dictionary-driven; keep this list broad enough that projection fallback text
# does not pull unrelated co-medications into PPI conclusions.
_PPI_DRUG_NAME_TOKENS = (
    "奥美拉唑",
    "艾司奥美拉唑",
    "埃索美拉唑",
    "泮托拉唑",
    "兰索拉唑",
    "雷贝拉唑",
    "右兰索拉唑",
    "艾普拉唑",
    "伏诺拉生",
    "替戈拉生",
)

_ROUTE_DISPLAY_LABELS = {
    "oral": "口服",
    "po": "口服",
    "iv": "静脉给药",
    "iv_drip": "静脉滴注",
    "intravenous": "静脉给药",
    "im": "肌注",
    "sc": "皮下注射",
    "subcutaneous": "皮下注射",
    "inhalation": "吸入",
}


def _ensure_terminal_punctuation(value: str) -> str:
    text = value.strip()
    if not text:
        return ""
    return text if text.endswith(("。", "！", "？", ".", "!", "?")) else text + "。"


def _record_diagnosis_text(record: dict[str, Any] | None) -> str:
    if not isinstance(record, dict):
        return ""
    diagnoses = _text_list(record.get("diagnosis"))
    if diagnoses:
        return _join_texts(diagnoses, limit=8)
    raw_record = record.get("raw_record") if isinstance(record.get("raw_record"), dict) else {}
    return _text(raw_record.get("诊断") or raw_record.get("diagnosis") or raw_record.get("diagnoses"))


def _record_age_text(record: dict[str, Any] | None) -> str:
    if not isinstance(record, dict):
        return ""
    patient = record.get("patient") if isinstance(record.get("patient"), dict) else {}
    age = _text(patient.get("age"))
    if age and age.endswith("岁"):
        return age
    return f"{age}岁" if age else ""


def _record_drug_names(record: dict[str, Any] | None, *, ppi_only: bool = False) -> list[str]:
    if not isinstance(record, dict):
        return []
    names: list[str] = []
    for item in _as_list(record.get("drugs")):
        if not isinstance(item, dict):
            continue
        raw_drug = item.get("raw_drug") if isinstance(item.get("raw_drug"), dict) else {}
        name = _text(item.get("drug_name") or raw_drug.get("drug_name"))
        if not name:
            continue
        if ppi_only and not any(token in name for token in _PPI_DRUG_NAME_TOKENS):
            continue
        names.append(name)
    if ppi_only and not names:
        return _record_drug_names(record, ppi_only=False)
    return names


def _finding_drug_text(expected_vs_actual: dict[str, Any], record: dict[str, Any] | None, *, ppi_only: bool = True) -> str:
    actual = _as_dict(expected_vs_actual.get("actual"))
    candidates = [actual.get("drug"), actual.get("drug_name"), actual.get("drug_pair")]
    for violation in _as_list(expected_vs_actual.get("violations")):
        if not isinstance(violation, dict):
            continue
        violation_actual = _as_dict(violation.get("actual"))
        candidates.extend([violation_actual.get("drug"), violation_actual.get("drug_name")])
    text = _join_texts(candidates, limit=4)
    if text:
        return text
    text = _join_texts([actual.get("normalized_drug")], limit=1)
    if text:
        return text
    return _join_texts(_record_drug_names(record, ppi_only=ppi_only), limit=4)


def _value_map_text(value: Any) -> str:
    data = _as_dict(value)
    labels = {
        "drug": "药品",
        "normalized_drug": "归一化药品",
        "dose": "单次剂量",
        "daily_dose": "日剂量",
        "frequency": "频次",
        "route": "给药途径",
        "duration": "疗程",
        "single_dose": "单次剂量",
        "max_duration": "最长疗程",
        "supported_indications": "支持适应证",
        "components": "方案组成",
        "management": "处理建议",
    }
    parts: list[str] = []
    for key in (
        "drug",
        "normalized_drug",
        "dose",
        "single_dose",
        "daily_dose",
        "frequency",
        "route",
        "duration",
        "max_duration",
        "supported_indications",
        "components",
        "management",
    ):
        text = _text(data.get(key))
        if text:
            if key == "route":
                text = _ROUTE_DISPLAY_LABELS.get(text.lower(), text)
            parts.append(f"{labels.get(key, key)}{text}")
    return "，".join(parts)


def _missing_hp_components(actual: dict[str, Any]) -> str:
    missing: list[str] = []
    if actual.get("has_acid_suppressor") is not True:
        missing.append("PPI/P-CAB")
    if actual.get("has_bismuth") is not True:
        missing.append("铋剂")
    try:
        antibiotic_count = int(actual.get("hp_antibiotic_count") or 0)
    except (TypeError, ValueError):
        antibiotic_count = 0
    if antibiotic_count < 2:
        missing.append(f"第{antibiotic_count + 1}种 Hp 抗菌药")
    return "、".join(missing)


def _status_progress(status: str) -> int:
    if status == "accepted":
        return 0
    if status == "processing":
        return 50
    return 100


def _status_counts(records: list[dict[str, Any]]) -> tuple[int, int, int]:
    completed_count = sum(1 for record in records if record.get("status") == "completed")
    failed_count = sum(1 for record in records if record.get("status") in {"failed", "expired", "cancelled"})
    finding_count = sum(len(_as_list(record.get("findings"))) for record in records)
    return completed_count, failed_count, finding_count


def project_prescription_review_status_result(
    *,
    request_input: dict[str, Any],
    run_row: dict[str, Any],
    status: str,
    error_code: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    records = [_record_shell(record, default_status=status) for record in _input_records(request_input)]
    if status in {"failed", "expired", "cancelled"}:
        for record in records:
            record["error_code"] = error_code
            record["error_message"] = error_message
    completed_count, failed_count, finding_count = _status_counts(records)
    return {
        "result_schema_version": RECORD_FINDINGS_SCHEMA_VERSION,
        "task_id": _text(run_row.get("external_run_id")),
        "job_id": _text(request_input.get("job_id")) or None,
        "user_id": _text(request_input.get("user_id")) or None,
        "status": status,
        "progress": _status_progress(status),
        "record_count": len(records),
        "completed_count": completed_count,
        "failed_count": failed_count,
        "finding_count": finding_count,
        "records": records,
        "error_code": error_code,
        "error_message": error_message,
        "retryable": False,
        "updated_at": run_row.get("completed_at") or run_row.get("started_at") or run_row.get("created_at"),
    }


def _patient_reports_by_id(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    patients = _as_list(report.get("patients"))
    result: dict[str, dict[str, Any]] = {}
    for patient in patients:
        if not isinstance(patient, dict):
            continue
        patient_id = _text(patient.get("patient_id") or patient.get("patient_key"))
        if patient_id:
            result[patient_id] = patient
    return result


def _finding_record_id(finding: dict[str, Any]) -> str:
    payload = _as_dict(finding.get("payload") or finding.get("payload_json"))
    return _text(finding.get("patient_id") or finding.get("patient_key") or payload.get("patient_id") or payload.get("patient_key"))


def _findings_by_record(
    findings: list[Any],
    *,
    records: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    single_record_id = _text(records[0].get("record_id")) if len(records) == 1 else ""
    by_record: dict[str, list[dict[str, Any]]] = {}
    for item in findings:
        if not isinstance(item, dict):
            continue
        record_id = _finding_record_id(item) or single_record_id
        if not record_id:
            continue
        by_record.setdefault(record_id, []).append(item)
    return by_record


def _table_batch_rule_hit_findings(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten table-batch rule hits into finding-like records for PPI-Single.

    The clinical prescription JSON workflow exposes the per-record screening truth in
    `table_batch_report.patients[].rule_hits`. The top-level `analysis_result.findings`
    can be summarized or missing record ids after report generation, so external
    record_findings must prefer the table report when it is available.
    """
    findings: list[dict[str, Any]] = []
    for patient in _as_list(report.get("patients")):
        if not isinstance(patient, dict):
            continue
        patient_id = _text(patient.get("patient_id") or patient.get("patient_key"))
        rule_hits = _as_dict(patient.get("rule_hits"))
        for hits in rule_hits.values():
            for hit in _as_list(hits):
                if not isinstance(hit, dict):
                    continue
                item = dict(hit)
                if patient_id and not _text(item.get("patient_id")):
                    item["patient_id"] = patient_id
                if patient_id and not _text(item.get("patient_key")):
                    item["patient_key"] = patient_id
                if not _text(item.get("finding_type")):
                    item["finding_type"] = "issue"
                findings.append(item)
    return findings


def _dimension_label(finding: dict[str, Any]) -> str:
    payload = _as_dict(finding.get("payload") or finding.get("payload_json"))
    generic_finding_types = {"issue", "ok", "needs_plan", "insufficient", "insufficient_info"}
    for candidate in (
        payload.get("rule_dimension"),
        finding.get("dimension"),
        finding.get("rule_group"),
        finding.get("finding_type"),
    ):
        raw = _text(candidate)
        if not raw or raw in generic_finding_types:
            continue
        return _DIMENSION_LABELS.get(raw, raw)
    raw = _text(finding.get("finding_type"))
    return _DIMENSION_LABELS.get(raw, raw)


def _finding_status(finding: dict[str, Any]) -> str:
    evidence_status = _text(finding.get("evidence_status")).lower()
    if bool(finding.get("blocked")) or evidence_status == "blocked":
        return "blocked"
    finding_type = _text(finding.get("finding_type")).lower()
    if finding_type in {"insufficient", "insufficient_info"}:
        return "insufficient_info"
    return "issue"


def _recommendation_text(value: Any, *, rule_id: str = "") -> Any:
    if rule_id in _PPI_RULE_RECOMMENDATIONS_ZH:
        return _PPI_RULE_RECOMMENDATIONS_ZH[rule_id]
    if isinstance(value, dict):
        for key in ("text", "action", "management", "recommendation", "summary"):
            text = _text(value.get(key))
            if text:
                return text
        return _safe_strip(value)
    if isinstance(value, list):
        return _safe_strip(value)
    return _text(value) or None


def _expected_vs_actual(finding: dict[str, Any]) -> dict[str, Any]:
    payload = _as_dict(finding.get("payload") or finding.get("payload_json"))
    data = _as_dict(payload.get("expected_vs_actual") or finding.get("expected_vs_actual"))
    return _safe_strip(data)


def _trigger_reason(finding: dict[str, Any], expected_vs_actual: dict[str, Any], *, rule_id: str = "") -> str:
    payload = _as_dict(finding.get("payload") or finding.get("payload_json"))
    if rule_id in _PPI_RULE_RECOMMENDATIONS_ZH:
        return (
            _text(expected_vs_actual.get("reason"))
            or _text(payload.get("trigger_explanation"))
            or _text(finding.get("trigger_description"))
            or _text(finding.get("conclusion_text"))
            or rule_id
        )
    return (
        _text(payload.get("trigger_explanation"))
        or _text(finding.get("trigger_description"))
        or _text(expected_vs_actual.get("reason"))
        or _text(finding.get("conclusion_text"))
        or _text(finding.get("rule_id"))
    )


def _title_text(finding: dict[str, Any], *, rule_id: str, payload: dict[str, Any]) -> str:
    title = _text(payload.get("title") or finding.get("title") or finding.get("rule_id") or finding.get("finding_type"))
    if rule_id in _PPI_RULE_TITLES_ZH and (not title or title == rule_id or title.startswith("rule_id=")):
        return _PPI_RULE_TITLES_ZH[rule_id]
    return title


def _summary_text(finding: dict[str, Any], *, title: str, payload: dict[str, Any]) -> str:
    summary = _text(finding.get("conclusion_text") or payload.get("summary") or title)
    if title and summary.startswith("rule_id="):
        return title
    return summary


def _conclusion_text(
    finding: dict[str, Any],
    expected_vs_actual: dict[str, Any],
    record: dict[str, Any] | None,
    *,
    rule_id: str,
    title: str,
    trigger_reason: str,
) -> str:
    actual = _as_dict(expected_vs_actual.get("actual"))
    expected = _as_dict(expected_vs_actual.get("expected"))
    diagnosis_text = _text(actual.get("diagnoses")) or _record_diagnosis_text(record)
    drug_text = _finding_drug_text(expected_vs_actual, record, ppi_only=True)

    if rule_id == "ppi_indication_required_v1":
        diagnosis_part = f"患者诊断为「{diagnosis_text}」" if diagnosis_text else "当前处方记录"
        drug_part = f"，处方含 PPI「{drug_text}」" if drug_text else "，处方含 PPI"
        expected_part = _text(expected.get("supported_indications")) or "GERD/反流性食管炎、消化性溃疡、Hp 根除、上消化道出血、应激性溃疡预防等 PPI 支持适应证"
        return f"{diagnosis_part}{drug_part}；当前诊断/医嘱与「{expected_part}」未匹配，判定为 PPI 适应证需复核。"

    if rule_id == "ppi_selection_special_population_v1":
        age_text = _text(actual.get("age")) or _record_age_text(record)
        context = "、".join(part for part in [age_text, diagnosis_text] if part)
        drug_part = f"处方含 PPI「{drug_text}」" if drug_text else "处方含 PPI"
        return f"患者{context or '信息'}命中特殊人群/器官功能状态复核信号，且{drug_part}；判定为 PPI 品种、剂量、疗程及监测要求需复核。"

    if rule_id == "ppi_dose_route_frequency_required_v1":
        violations = [
            _text(item.get("reason"))
            for item in _as_list(expected_vs_actual.get("violations"))
            if isinstance(item, dict) and _text(item.get("reason"))
        ]
        actual_text = _value_map_text(actual)
        expected_text = _value_map_text(expected)
        detail = "；".join(violations[:3]) or _text(expected_vs_actual.get("reason")) or trigger_reason
        parts = [f"处方含 PPI「{drug_text}」" if drug_text else "处方含 PPI"]
        if actual_text:
            parts.append(f"实际为{actual_text}")
        if expected_text:
            parts.append(f"推荐为{expected_text}")
        if detail:
            parts.append(f"命中原因：{detail}")
        return "；".join(parts) + "，判定为 PPI 用法用量需复核。"

    if rule_id == "ppi_duplicate_ppi_or_pcab_v1":
        drug_text = drug_text or _join_texts(_record_drug_names(record, ppi_only=False), limit=4)
        return f"处方中存在重复或联合抑酸用药「{drug_text or '未命名药品'}」；未见明确短期联合理由时，判定为重复抑酸用药需复核。"

    if rule_id in {"ppi_omeprazole_clopidogrel_ddi_v1", "ppi_high_risk_ddi_watchlist_v1"}:
        pair_text = _text(actual.get("drug_pair")) or drug_text
        payload_local = _as_dict(finding.get("payload") or finding.get("payload_json"))
        clinical_action = _as_dict(payload_local.get("clinical_action"))
        asset_severity = _text(clinical_action.get("severity") or expected.get("severity") or finding.get("severity"))
        # Prefer asset-derived management/mechanism so critical/contraindicated DDI surface as
        # specific clinical actions ("禁止合用", "避免合用", "监测 INR" …) instead of the rule-level
        # generic recommendation. Rule recommendation is fallback only.
        asset_management = _text(clinical_action.get("management") or expected.get("management"))
        asset_mechanism = _text(clinical_action.get("mechanism") or expected.get("mechanism"))
        asset_monitoring = _text(clinical_action.get("monitoring") or expected.get("monitoring"))
        management = asset_management or _PPI_RULE_RECOMMENDATIONS_ZH.get(rule_id, "")
        severity_label_zh = {
            "critical": "高危禁忌",
            "high": "高风险",
            "medium": "需复核",
            "low": "轻度",
        }
        severity_label = severity_label_zh.get(asset_severity.lower(), "")
        parts: list[str] = []
        prefix = f"处方药物组合「{pair_text or '未命名组合'}」命中 PPI 相关相互作用"
        if severity_label:
            prefix += f"（{severity_label}）"
        parts.append(prefix)
        if asset_mechanism:
            parts.append(f"机制：{asset_mechanism}")
        if management:
            parts.append(f"建议处理：{management}")
        if asset_monitoring:
            parts.append(f"监测：{asset_monitoring}")
        return _ensure_terminal_punctuation("；".join(parts))

    if rule_id == "ppi_hp_eradication_regimen_incomplete_v1":
        missing = _missing_hp_components(actual)
        expected_text = _text(expected.get("components")) or "PPI/P-CAB + 铋剂 + 两种 Hp 抗菌药"
        if missing:
            return f"当前记录为 Hp 根除相关适应证，但医嘱未完整匹配「{expected_text}」；缺少或需核对「{missing}」，判定为 Hp 根除方案完整性需核对。"
        return f"当前记录为 Hp 根除相关适应证，医嘱需按「{expected_text}」核对方案完整性。"

    existing = _text(finding.get("conclusion") or finding.get("conclusion_text"))
    if existing and not existing.startswith("rule_id="):
        return existing
    return trigger_reason or title


def _evidence_source_type(item: dict[str, Any]) -> str:
    kind = _text(item.get("source_kind") or item.get("evidence_kind") or item.get("_evidence_source")).lower()
    if kind == "table_cell":
        return "table_cell"
    return "kb"


def _is_seed_ppi_reference_evidence(item: dict[str, Any]) -> bool:
    identifiers = {
        _text(item.get("doc_id") or item.get("kb_doc_id") or item.get("document_id")),
        _text(item.get("source_id")),
    }
    chunk_id = _text(item.get("source_chunk_id") or item.get("chunk_id"))
    title = _text(item.get("doc_title") or item.get("title"))
    return (
        _SEED_PPI_REFERENCE_DOC_ID in identifiers
        or chunk_id.startswith(_SEED_PPI_REFERENCE_DOC_ID)
        or title == _SEED_PPI_REFERENCE_TITLE
    )


def _evidence_parse_run(item: dict[str, Any]) -> str | None:
    """D11 version anchor for an outbound evidence citation (None for non-KB)."""
    from app.services.evidence_version_anchor import anchored_values

    try:
        parse_run_id, _ = anchored_values(item)
    except Exception:
        # A conflicting pair of chunk ids is reported by the persistence path;
        # the outbound projection degrades to "unversioned" rather than dropping
        # the whole record.
        return None
    return parse_run_id


def _project_evidence(items: Any) -> list[dict[str, Any]]:
    projected: list[dict[str, Any]] = []
    if isinstance(items, dict):
        raw_items = _as_list(items.get("kb_chunk_evidences")) + _as_list(items.get("table_cell_evidences"))
    else:
        raw_items = _as_list(items)
    has_structured_asset_evidence = any(
        isinstance(raw_item, dict) and isinstance(raw_item.get("structured_asset_ref"), dict)
        for raw_item in raw_items
    )
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            continue
        is_seed_ppi_reference = _is_seed_ppi_reference_evidence(raw_item)
        if has_structured_asset_evidence and is_seed_ppi_reference:
            continue
        structured_asset_ref = raw_item.get("structured_asset_ref")
        structured_asset_ref = structured_asset_ref if isinstance(structured_asset_ref, dict) else None
        quote_hash = raw_item.get("quote_hash")
        if quote_hash is None and structured_asset_ref:
            quote_hash = structured_asset_ref.get("quote_hash")
        doc_title = raw_item.get("doc_title") or raw_item.get("title")
        quote_text = raw_item.get("quote_text") or raw_item.get("quote")
        if is_seed_ppi_reference:
            doc_title = _SEED_PPI_REFERENCE_PUBLIC_TITLE
            if isinstance(quote_text, str):
                quote_text = quote_text.replace(_SEED_PPI_REFERENCE_TITLE, _SEED_PPI_REFERENCE_PUBLIC_TITLE)
        item = {
            "source_type": _evidence_source_type(raw_item),
            "doc_id": raw_item.get("doc_id") or raw_item.get("kb_doc_id") or raw_item.get("document_id"),
            "doc_title": doc_title,
            "doc_version": raw_item.get("doc_version"),
            "source_chunk_id": raw_item.get("source_chunk_id") or raw_item.get("chunk_id"),
            # D11: an external consumer that keeps this citation must be able to
            # re-open the *same* parse version later, not whatever is active then.
            "source_parse_run_id": _evidence_parse_run(raw_item),
            "page_no": raw_item.get("page_no"),
            "paragraph_id": raw_item.get("paragraph_id"),
            "section": raw_item.get("section") or raw_item.get("section_title"),
            "quote_text": quote_text,
            "quote_hash": quote_hash,
            "structured_asset_ref": structured_asset_ref,
            "retrieval_score": raw_item.get("retrieval_score"),
        }
        projected.append({key: _safe_strip(value) for key, value in item.items() if value not in (None, "", [])})
    return projected


def _finding_public_id(finding: dict[str, Any], index: int) -> str:
    return _text(finding.get("finding_id") or finding.get("id")) or f"finding-{index:03d}"


def _project_finding(finding: dict[str, Any], index: int, *, record: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = _as_dict(finding.get("payload") or finding.get("payload_json"))
    expected_vs_actual = _expected_vs_actual(finding)
    status = _finding_status(finding)
    evidence = [] if status == "blocked" else _project_evidence(finding.get("evidence") or payload.get("evidence"))
    error_code = "EVIDENCE_BLOCKED" if status == "blocked" else None
    error_message = "该问题缺少必要证据锚点，已按证据约束阻断。" if status == "blocked" else None
    rule_id = _text(finding.get("rule_id") or finding.get("rule_ref") or finding.get("source_rule_ref")) or None
    if status == "blocked":
        return {
            "finding_id": _finding_public_id(finding, index),
            "finding_status": status,
            "dimension": _dimension_label(finding),
            "rule_id": rule_id,
            "severity": _text(finding.get("severity") or finding.get("risk_level")) or None,
            "title": "证据不足已阻断",
            "summary": error_message,
            "conclusion": error_message,
            "trigger_reason": error_message,
            "actual": {},
            "expected": {},
            "violations": [],
            "recommendation": error_message,
            "action_recommendation": None,
            "evidence": evidence,
            "error_code": error_code,
            "error_message": error_message,
        }
    title = _title_text(finding, rule_id=rule_id or "", payload=payload)
    trigger_reason = _trigger_reason(finding, expected_vs_actual, rule_id=rule_id or "")
    action_recommendation = _recommendation_text(payload.get("recommendation") or finding.get("recommendation"), rule_id=rule_id or "")
    conclusion = _conclusion_text(
        finding,
        expected_vs_actual,
        record,
        rule_id=rule_id or "",
        title=title,
        trigger_reason=trigger_reason,
    )
    return {
        "finding_id": _finding_public_id(finding, index),
        "finding_status": status,
        "dimension": _dimension_label(finding),
        "rule_id": rule_id,
        "severity": _text(finding.get("severity") or finding.get("risk_level")) or None,
        "title": title or None,
        "summary": conclusion or _summary_text(finding, title=title, payload=payload) or None,
        "conclusion": conclusion or None,
        "trigger_reason": trigger_reason,
        "actual": _safe_strip(expected_vs_actual.get("actual") or {}),
        "expected": _safe_strip(expected_vs_actual.get("expected") or {}),
        "violations": _safe_strip(expected_vs_actual.get("violations") or []),
        "recommendation": conclusion or action_recommendation,
        "action_recommendation": action_recommendation,
        "evidence": evidence,
        "error_code": error_code,
        "error_message": error_message,
    }


def project_prescription_review_to_record_findings(
    analysis_result: dict[str, Any],
    request_input: dict[str, Any],
    run_row: dict[str, Any],
) -> dict[str, Any]:
    records_in = _input_records(request_input)
    table_batch_report = _as_dict(analysis_result.get("table_batch_report"))
    patients_by_id = _patient_reports_by_id(table_batch_report)
    report_findings = _table_batch_rule_hit_findings(table_batch_report)
    findings_by_record = _findings_by_record(
        report_findings or _as_list(analysis_result.get("findings")),
        records=records_in,
    )
    records_out: list[dict[str, Any]] = []

    for record in records_in:
        record_id = _text(record.get("record_id"))
        output = _record_shell(record, default_status="completed")
        patient = patients_by_id.get(record_id)
        if patient:
            meta = _as_dict(patient.get("patient_meta"))
            output["patient_id"] = _text(meta.get("patient_external_id")) or output.get("patient_id")
            if "not_judged" in patient:
                # completed is a job status, not clinical approval. Preserve
                # the old-engine rule gaps in the JSON report projection too.
                output["insufficient_facts"] = _as_list(patient.get("insufficient_facts"))
                output["not_judged"] = _as_list(patient.get("not_judged"))
        else:
            output.update(
                {
                    "status": "failed",
                    "error_code": "RECORD_SKIPPED_BY_PARSER",
                    "error_message": "该处方记录未形成可点评药品行，请检查 drugs 与 drug_name。",
                }
            )
        output["findings"] = [
            _project_finding(finding, index, record=record)
            for index, finding in enumerate(findings_by_record.get(record_id) or [], start=1)
            if isinstance(finding, dict)
        ]
        records_out.append(output)

    completed_count, failed_count, finding_count = _status_counts(records_out)
    return {
        "result_schema_version": RECORD_FINDINGS_SCHEMA_VERSION,
        "task_id": _text(run_row.get("external_run_id")),
        "job_id": _text(request_input.get("job_id")) or None,
        "user_id": _text(request_input.get("user_id")) or None,
        "status": "completed",
        "progress": 100,
        "record_count": len(records_out),
        "completed_count": completed_count,
        "failed_count": failed_count,
        "finding_count": finding_count,
        "records": records_out,
        "error_code": None,
        "error_message": None,
        "retryable": False,
        "updated_at": run_row.get("completed_at") or run_row.get("ended_at") or run_row.get("started_at") or run_row.get("created_at"),
    }


def public_error_for_prescription_review(run_row: dict[str, Any]) -> dict[str, Any] | None:
    error = _loads_json(run_row.get("error_json"), None)
    if not isinstance(error, dict):
        return None
    code = _text(error.get("code"))
    message = _text(error.get("message"))
    if code == "EXTERNAL_WORKER_LOST":
        return {
            "code": "TASK_EXPIRED",
            "message": message or "任务已过期或外部 worker 心跳超时，请重新提交。",
            "retryable": False,
        }
    return {
        "code": code or "INTERNAL_RUN_FAILED",
        "message": message or "任务处理失败。",
        "retryable": False,
    }


def status_result_for_run_row(run_row: dict[str, Any]) -> dict[str, Any] | None:
    request_input = _request_input_from_run_row(run_row)
    status = _text(run_row.get("status")).lower()
    if status == "accepted":
        return project_prescription_review_status_result(request_input=request_input, run_row=run_row, status="accepted")
    if status == "running":
        return project_prescription_review_status_result(request_input=request_input, run_row=run_row, status="processing")
    if status == "cancelled":
        return project_prescription_review_status_result(request_input=request_input, run_row=run_row, status="cancelled")
    if status == "failed":
        error = public_error_for_prescription_review(run_row) or {"code": "INTERNAL_RUN_FAILED", "message": "任务处理失败。"}
        caller_status = "expired" if error.get("code") == "TASK_EXPIRED" else "failed"
        return project_prescription_review_status_result(
            request_input=request_input,
            run_row=run_row,
            status=caller_status,
            error_code=str(error.get("code") or ""),
            error_message=str(error.get("message") or ""),
        )
    return None
