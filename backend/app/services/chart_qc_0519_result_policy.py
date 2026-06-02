from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

CHART_QC_0519_PUBLIC_POLICY = "chart_qc_0519_insufficient_as_issue_v1"

_INSUFFICIENT_STATUSES = {"insufficient", "insufficient_info"}
_CHART_QC_0519_PREFIXES = (
    "chart_qc_0519_rule_",
    "chart_qc_0519_unit_",
    "chart_qc_0519_formal_",
)

_SECTION_ROLE_LABELS = {
    "admission_record": "入院记录",
    "administrative_summary": "病案首页",
    "anesthesia_preop_visit": "麻醉术前访视记录",
    "anesthesia_postop_visit": "麻醉术后访视记录",
    "anesthesia_record": "麻醉记录",
    "attending_round_note": "上级医师查房记录",
    "consultation_note": "会诊记录",
    "consent_form": "知情同意书",
    "cover_sheet": "病案首页",
    "daily_progress_note": "日常病程记录",
    "death_record": "死亡记录",
    "diagnostic_report": "检查检验报告",
    "discharge_summary": "出院记录",
    "invasive_procedure_note": "有创操作记录",
    "nursing_note": "护理记录",
    "orders": "医嘱单",
    "preop_discussion_note": "术前讨论记录",
    "procedure_note": "手术记录",
    "surgical_safety_checklist": "手术安全核查记录",
    "surgical_count_record": "手术清点记录",
    "temperature_chart": "体温单",
}

_SECTION_MISSING_RE = re.compile(r"^section:([^:]+):(.+)$")
_EXTRACTION_GAP_RE = re.compile(r"^extraction_gap:([^:]+):(.+)$")


def is_chart_qc_0519_detail(detail: Mapping[str, Any] | None) -> bool:
    if not isinstance(detail, Mapping):
        return False
    trace = detail.get("trace")
    if isinstance(trace, Mapping) and _outcomes_indicate_chart_qc_0519(trace.get("unit_outcomes")):
        return True
    if _findings_indicate_chart_qc_0519(detail.get("findings")):
        return True
    for item in detail.get("skill_version_bundle") or []:
        if isinstance(item, Mapping) and _text_indicates_chart_qc_0519(item.values()):
            return True
    return _text_indicates_chart_qc_0519(detail.get("skill_versions_used") or [])


def normalize_chart_qc_0519_public_detail(detail: dict[str, Any]) -> dict[str, Any]:
    """Project 0519 business output so unresolved evidence is a non-pass issue.

    The runtime may still keep raw insufficient outcomes for audit/debugging.
    This helper only changes the public review-detail shape used by the UI and
    external facade.
    """
    if not isinstance(detail, dict) or not is_chart_qc_0519_detail(detail):
        return detail

    normalized = dict(detail)
    trace = normalized.get("trace")
    checkpoint_ids: set[str] = set()
    if isinstance(trace, Mapping):
        trace_copy = dict(trace)
        outcomes = trace_copy.get("unit_outcomes")
        if isinstance(outcomes, list):
            converted_outcomes = []
            for outcome in outcomes:
                converted = _convert_0519_outcome(outcome)
                converted_outcomes.append(converted)
                if _is_chart_qc_0519_outcome(converted):
                    checkpoint_ids.update(_checkpoint_keys(converted))
            trace_copy["unit_outcomes"] = converted_outcomes
            trace_copy["outcome_summary"] = _build_outcome_summary(converted_outcomes)
        normalized["trace"] = trace_copy

    findings = normalized.get("findings")
    if isinstance(findings, list):
        normalized["findings"] = [
            _convert_0519_finding(item, checkpoint_ids)
            for item in findings
        ]

    agg_json = normalized.get("aggregated_findings_json")
    if agg_json:
        converted_json = _convert_aggregated_findings_json(agg_json, checkpoint_ids)
        if converted_json is not None:
            normalized["aggregated_findings_json"] = converted_json

    doctor_report = normalized.get("doctor_report")
    if isinstance(doctor_report, dict):
        normalized["doctor_report"] = _convert_0519_doctor_report(doctor_report)

    return normalized


def normalize_chart_qc_0519_external_result(result: Any) -> Any:
    if not isinstance(result, dict):
        return result
    if str(result.get("schema_version") or "") == "external_result_envelope/v1":
        output_json = result.get("output_json")
        if isinstance(output_json, dict):
            result = dict(result)
            result["output_json"] = normalize_chart_qc_0519_external_result(output_json)
        return result
    if not _external_result_indicates_chart_qc_0519(result):
        return result

    normalized = dict(result)
    checkpoint_ids = _chart_qc_0519_checkpoint_ids_from_rule_results(normalized.get("rule_results"))
    if isinstance(normalized.get("rule_results"), list):
        normalized["rule_results"] = [
            _convert_0519_rule_result(item)
            for item in normalized["rule_results"]
        ]
    for key in ("actionable_findings", "findings"):
        if isinstance(normalized.get(key), list):
            normalized[key] = [
                _convert_0519_finding(item, checkpoint_ids)
                for item in normalized[key]
            ]
    doctor_report = normalized.get("doctor_report")
    if isinstance(doctor_report, dict):
        normalized["doctor_report"] = _convert_0519_doctor_report(doctor_report)
    return normalized


def _outcomes_indicate_chart_qc_0519(outcomes: Any) -> bool:
    if not isinstance(outcomes, list):
        return False
    return any(_is_chart_qc_0519_outcome(item) for item in outcomes if isinstance(item, Mapping))


def _findings_indicate_chart_qc_0519(findings: Any) -> bool:
    if not isinstance(findings, list):
        return False
    return any(_mapping_has_0519_value(item) for item in findings if isinstance(item, Mapping))


def _external_result_indicates_chart_qc_0519(result: Mapping[str, Any]) -> bool:
    if _chart_qc_0519_checkpoint_ids_from_rule_results(result.get("rule_results")):
        return True
    return _findings_indicate_chart_qc_0519(result.get("findings")) or _findings_indicate_chart_qc_0519(
        result.get("actionable_findings")
    )


def _is_chart_qc_0519_outcome(outcome: Any) -> bool:
    if not isinstance(outcome, Mapping):
        return False
    return _mapping_has_0519_value(outcome)


def _mapping_has_0519_value(item: Mapping[str, Any]) -> bool:
    for key in (
        "rule_id",
        "unit_id",
        "source_unit_id",
        "formal_rule_id",
        "rule_ref",
        "reference",
    ):
        value = str(item.get(key) or "")
        if any(prefix in value for prefix in _CHART_QC_0519_PREFIXES):
            return True
    metadata = item.get("checkpoint_metadata")
    if isinstance(metadata, Mapping):
        return _mapping_has_0519_value(metadata)
    return False


def _text_indicates_chart_qc_0519(values: Any) -> bool:
    if isinstance(values, Mapping):
        values = values.values()
    if isinstance(values, (str, int, float, bool)) or values is None:
        values = [values]
    for value in values or []:
        text = str(value or "").strip()
        if not text:
            continue
        if "chart_qc_0519" in text or "病历质控0519" in text:
            return True
    return False


def _status(value: Any) -> str:
    status = str(value or "").strip().lower()
    if status == "insufficient":
        return "insufficient"
    if status == "insufficient_info":
        return "insufficient_info"
    return status


def _convert_0519_outcome(outcome: Any) -> Any:
    if not isinstance(outcome, dict):
        return outcome
    status = _status(outcome.get("status"))
    if status not in _INSUFFICIENT_STATUSES or not _is_chart_qc_0519_outcome(outcome):
        return outcome
    if outcome.get("conversion_policy") == CHART_QC_0519_PUBLIC_POLICY:
        return outcome
    converted = dict(outcome)
    converted["original_status"] = status
    converted["status"] = "issue"
    converted["conversion_policy"] = CHART_QC_0519_PUBLIC_POLICY
    issue_text = _issue_rationale_for_outcome(outcome)
    converted["rationale"] = issue_text
    converted["conclusion"] = issue_text
    converted["conclusion_text"] = issue_text
    if not str(converted.get("recommendation") or "").strip():
        converted["recommendation"] = "请补充或复核上述缺失的病历依据。"
    return converted


def _convert_0519_rule_result(item: Any) -> Any:
    if not isinstance(item, dict):
        return item
    status = _status(item.get("status"))
    if status not in _INSUFFICIENT_STATUSES:
        return item
    if item.get("conversion_policy") == CHART_QC_0519_PUBLIC_POLICY:
        return item
    converted = dict(item)
    converted["original_status"] = status
    converted["status"] = "issue"
    converted["result"] = "0"
    converted["result_label"] = "不通过"
    converted["conversion_policy"] = CHART_QC_0519_PUBLIC_POLICY
    text = _issue_rationale_for_outcome(item)
    converted["reason"] = text
    converted["conclusion"] = text
    if not str(converted.get("recommendation") or "").strip():
        converted["recommendation"] = "请补充或复核上述缺失的病历依据。"
    return converted


def _convert_0519_finding(item: Any, checkpoint_ids: set[str]) -> Any:
    if not isinstance(item, dict):
        return item
    finding_type = _status(item.get("finding_type"))
    if finding_type not in _INSUFFICIENT_STATUSES:
        return item
    if not _finding_matches_0519(item, checkpoint_ids):
        return item
    if item.get("conversion_policy") == CHART_QC_0519_PUBLIC_POLICY:
        return item
    converted = dict(item)
    converted["original_finding_type"] = finding_type
    converted["finding_type"] = "issue"
    converted["conversion_policy"] = CHART_QC_0519_PUBLIC_POLICY
    converted["risk_level"] = converted.get("risk_level") or "low"
    text = _issue_rationale_for_outcome(item)
    converted["conclusion_text"] = text
    converted["reasoning_path"] = text
    if not str(converted.get("recommendation") or "").strip():
        converted["recommendation"] = "请补充或复核上述缺失的病历依据。"
    return converted


def _convert_0519_doctor_report(report: dict[str, Any]) -> dict[str, Any]:
    converted = dict(report)
    items = []
    issue_count = 0
    needs_plan_count = 0
    ok_count = 0
    for item in converted.get("items") or []:
        if not isinstance(item, dict):
            continue
        next_item = dict(item)
        if _status(next_item.get("finding_type")) in _INSUFFICIENT_STATUSES:
            next_item["original_finding_type"] = next_item.get("finding_type")
            next_item["finding_type"] = "issue"
            next_item["conversion_policy"] = CHART_QC_0519_PUBLIC_POLICY
            next_item["reason"] = _issue_rationale_for_outcome(next_item)
            if not str(next_item.get("recommendation") or "").strip():
                next_item["recommendation"] = "请补充或复核上述缺失的病历依据。"
        finding_type = str(next_item.get("finding_type") or "").strip().lower()
        if finding_type in {"issue", "unreasonable"}:
            issue_count += 1
        elif finding_type == "needs_plan":
            needs_plan_count += 1
        elif finding_type in {"ok", "reasonable"}:
            ok_count += 1
        items.append(next_item)
    converted["items"] = items
    counts = dict(converted.get("counts") or {})
    counts.update({"issue": issue_count, "needs_plan": needs_plan_count, "ok": ok_count, "insufficient": 0})
    converted["counts"] = counts
    return converted


def _finding_matches_0519(finding: Mapping[str, Any], checkpoint_ids: set[str]) -> bool:
    if _mapping_has_0519_value(finding):
        return True
    for key in ("checkpoint_id", "_checkpoint_id", "rule_code", "standardId"):
        value = str(finding.get(key) or "").strip()
        if value and value in checkpoint_ids:
            return True
    conditions = finding.get("trigger_conditions")
    if isinstance(conditions, Mapping):
        return any(str(conditions.get(key) or "").strip() in checkpoint_ids for key in ("checkpoint_id", "rule_code"))
    if isinstance(conditions, list):
        for condition in conditions:
            if isinstance(condition, Mapping) and any(
                str(condition.get(key) or "").strip() in checkpoint_ids
                for key in ("checkpoint_id", "rule_code")
            ):
                return True
    return False


def _checkpoint_keys(item: Mapping[str, Any]) -> set[str]:
    keys: set[str] = set()
    for key in ("checkpoint_id", "_checkpoint_id", "rule_code", "standardId"):
        value = str(item.get(key) or "").strip()
        if value:
            keys.add(value)
    metadata = item.get("checkpoint_metadata")
    if isinstance(metadata, Mapping):
        for key in ("rule_code", "standard_id"):
            value = str(metadata.get(key) or "").strip()
            if value:
                keys.add(value)
    return keys


def _chart_qc_0519_checkpoint_ids_from_rule_results(rule_results: Any) -> set[str]:
    if not isinstance(rule_results, list):
        return set()
    checkpoint_ids: set[str] = set()
    for item in rule_results:
        if isinstance(item, Mapping) and _mapping_has_0519_value(item):
            checkpoint_ids.update(_checkpoint_keys(item))
    return checkpoint_ids


def _convert_aggregated_findings_json(raw: Any, checkpoint_ids: set[str]) -> str | None:
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return None
    if not isinstance(parsed, list):
        return None
    converted = [_convert_0519_finding(item, checkpoint_ids) for item in parsed]
    return json.dumps(converted, ensure_ascii=False)


def _build_outcome_summary(outcomes: list[Any]) -> dict[str, Any]:
    counter: dict[str, int] = {}
    unit_ids: set[str] = set()
    for outcome in outcomes:
        if not isinstance(outcome, Mapping):
            continue
        status = str(outcome.get("status") or "unknown")
        counter[status] = counter.get(status, 0) + 1
        unit_id = str(outcome.get("unit_id") or "")
        if unit_id:
            unit_ids.add(unit_id)
    return {
        "total_units": len(unit_ids),
        "total_checkpoints": sum(counter.values()),
        **{
            key: counter.get(key, 0)
            for key in ("pass", "na", "issue", "needs_plan", "insufficient", "skipped", "error")
        },
    }


def _missing_labels(outcome: Mapping[str, Any]) -> list[str]:
    labels: list[str] = []
    for raw in outcome.get("missing_required_inputs") or []:
        text = str(raw or "").strip()
        if not text:
            continue
        match = _SECTION_MISSING_RE.match(text)
        if match:
            role = match.group(1).strip()
            display_name = match.group(2).strip()
            labels.append(_SECTION_ROLE_LABELS.get(role) or display_name or role)
            continue
        if text.startswith("formal_rule:"):
            labels.append("形式质控代码规则")
            continue
        if _EXTRACTION_GAP_RE.match(text):
            continue
        labels.append(text)
    deduped: list[str] = []
    seen: set[str] = set()
    for label in labels:
        if label not in seen:
            seen.add(label)
            deduped.append(label)
    return deduped


def _extraction_gap_reasons(outcome: Mapping[str, Any]) -> list[str]:
    reasons: list[str] = []
    for raw in outcome.get("missing_required_inputs") or []:
        text = str(raw or "").strip()
        match = _EXTRACTION_GAP_RE.match(text)
        if match:
            reasons.append(match.group(2).strip())
    deduped: list[str] = []
    seen: set[str] = set()
    for reason in reasons:
        if reason and reason not in seen:
            seen.add(reason)
            deduped.append(reason)
    return deduped


def _issue_rationale_for_outcome(outcome: Mapping[str, Any]) -> str:
    extraction_gaps = _extraction_gap_reasons(outcome)
    if extraction_gaps:
        lines = ["结论：[issue] 自动质控抽取缺口：系统未能抽取该质控项所需字段，不能证明该项符合要求。", "抽取缺口："]
        lines.extend(f"- {label}" for label in extraction_gaps[:12])
        if len(extraction_gaps) > 12:
            lines.append(f"- 另有 {len(extraction_gaps) - 12} 项抽取缺口")
        lines.append("说明：这表示 OCR/文书识别/字段抽取需要复核，不应解读为病历原文一定缺少上述内容。")
        return "\n".join(lines)

    missing = _missing_labels(outcome)
    if missing:
        lines = ["结论：[issue] 不符合：缺少必需病历内容，无法证明该质控项符合要求。", "缺失内容："]
        lines.extend(f"- {label}" for label in missing[:12])
        if len(missing) > 12:
            lines.append(f"- 另有 {len(missing) - 12} 项缺失")
        return "\n".join(lines)

    rule_name = str(
        outcome.get("rule_name")
        or outcome.get("standardName")
        or outcome.get("checkpoint_text")
        or outcome.get("problem")
        or "该质控项"
    ).strip()
    return (
        f"结论：[issue] 不符合：病历中未找到可支持“{rule_name}”通过的依据，"
        "按 0519 病历质控规则应作为问题项处理。"
    )
