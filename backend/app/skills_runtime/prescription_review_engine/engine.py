from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.services.terminology_vocabulary import load_seed, match_term, project_per_day

from app.skills_runtime.prescription_review_engine.asset_loader import evidence_candidates_from_rule_source_refs
from app.skills_runtime.prescription_review_engine.facts import (
    canonical_drug_name,
    drug_class,
    load_builtin_clinical_dictionaries,
)
from app.skills_runtime.prescription_review_engine.dimensions import RULE_GROUP_BY_DIMENSION
from app.skills_runtime.structured_asset_provenance import (
    evidence_candidates_from_matched_assets,
    matched_asset,
)

REVIEW_TYPE = "ppi_medication_review"
PRODUCT_ID = "clinical_table_batch_review"
ALLOWED_RULE_OPS = frozenset({
    "has_drug_class",
    "count_drug_class_at_least",
    "has_drug_pair",
    "missing_indication_tag",
    "dose_outside_range",
    "daily_dose_outside_range",
    "duration_outside_range",
    "administration_constraint_violation",
    "hp_regimen_incomplete",
    "route_not_allowed",
    "frequency_not_allowed",
    "special_population_flag",
    "ddi_pair_in_catalog",
})
_BROAD_REGIMEN_TAGS = frozenset({"GERD", "peptic_ulcer"})
_SYMPTOM_ONLY_INDICATION_TAGS = frozenset({"symptomatic_gerd"})
_ROUTE_DISPLAY_LABELS = {
    "oral": "口服",
    "po": "口服",
    "iv_drip": "静脉滴注",
    "ivdrip": "静脉滴注",
    "iv": "静脉注射",
}


def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()


def _lower(value: Any) -> str:
    return _text(value).lower()


def _as_records(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _safe_id(value: Any) -> str:
    text = re.sub(r"[^A-Za-z0-9_.:-]+", "_", _text(value))
    return text.strip("_")[:120] or "item"


@lru_cache(maxsize=1)
def load_builtin_ppi_rules() -> dict[str, dict[str, Any]]:
    data_dir = Path(__file__).with_name("data")
    rules: dict[str, dict[str, Any]] = {}
    for path in sorted(data_dir.glob("ppi_*.yaml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for rule in payload.get("rules") or []:
            if not isinstance(rule, dict):
                continue
            rule_id = _text(rule.get("rule_id"))
            if rule_id:
                rules[rule_id] = dict(rule, _source_file=path.name)
    return rules


def _state_rule_specs(state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Prefer frozen skill_dsl_bundle rules, fallback to built-in PR2 YAML."""
    result = dict(load_builtin_ppi_rules())
    bundle = state.get("skill_dsl_bundle") or {}
    if isinstance(bundle, dict):
        for review_type, dsl in bundle.items():
            if review_type != REVIEW_TYPE or not isinstance(dsl, dict):
                continue
            for rule in dsl.get("rules") or []:
                if not isinstance(rule, dict):
                    continue
                rule_id = _text(rule.get("rule_id") or rule.get("id"))
                if rule_id:
                    result[rule_id] = {**result.get(rule_id, {}), **rule}
    return result


def _severity(rule: dict[str, Any]) -> str:
    value = _lower(rule.get("severity"))
    return value if value in {"low", "medium", "high", "critical"} else "medium"


def _rx_drug_class(rx: dict[str, Any], clinical_dictionaries: dict[str, Any] | None = None) -> str:
    normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
    return _text(normalized.get("drug_class_normalized")) or drug_class(
        _raw_name(rx),
        clinical_dictionaries=clinical_dictionaries,
    )


def _raw_name(rx: dict[str, Any]) -> str:
    raw = rx.get("raw_columns") if isinstance(rx.get("raw_columns"), dict) else {}
    return _text(raw.get("raw_name") or rx.get("raw_name"))


def _normalized_name(rx: dict[str, Any], clinical_dictionaries: dict[str, Any] | None = None) -> str:
    normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
    return _text(normalized.get("drug_name_normalized")) or canonical_drug_name(
        _raw_name(rx),
        clinical_dictionaries=clinical_dictionaries,
    )


def _normalized_value(rx: dict[str, Any], key: str) -> str:
    normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
    return _text(normalized.get(key))


def _source_row(rx: dict[str, Any]) -> int:
    try:
        return int(rx.get("source_row_idx") or 0)
    except (TypeError, ValueError):
        return 0


def _cell_candidates(rx_items: list[dict[str, Any]], fields: list[str]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rx in rx_items:
        cells = rx.get("cell_evidence") if isinstance(rx.get("cell_evidence"), dict) else {}
        for field in fields:
            evidence = cells.get(field)
            if not isinstance(evidence, dict):
                continue
            source_id = _text(evidence.get("source_id"))
            if not source_id or source_id in seen:
                continue
            seen.add(source_id)
            candidates.append(evidence)
    return candidates


def _number_text(value: Any, unit: str = "") -> str:
    if isinstance(value, (int, float)):
        return f"{float(value):g}{unit}"
    return ""


def _recommended_value_text(field_label: str, min_value: Any, max_value: Any, unit: str = "") -> str:
    value = _range_text(min_value, max_value, unit)
    if not value:
        return f"推荐{field_label}"
    if isinstance(min_value, (int, float)) and isinstance(max_value, (int, float)) and float(min_value) == float(max_value):
        return f"推荐{field_label}{value}"
    return f"推荐{field_label}范围{value}"


def _comparison_reason(
    field_label: str,
    actual_value: Any,
    min_value: Any,
    max_value: Any,
    unit: str = "",
    *,
    below_word: str = "低于",
    above_word: str = "高于",
) -> str:
    actual_text = _number_text(actual_value, unit) or "缺失"
    recommended_text = _recommended_value_text(field_label, min_value, max_value, unit)
    if not isinstance(actual_value, (int, float)):
        return f"实际{field_label}{actual_text}，无法与{recommended_text}核对"
    if isinstance(min_value, (int, float)) and actual_value < min_value:
        return f"实际{field_label}{actual_text}，{below_word}{recommended_text}"
    if isinstance(max_value, (int, float)) and actual_value > max_value:
        return f"实际{field_label}{actual_text}，{above_word}{recommended_text}"
    return f"实际{field_label}{actual_text}，不在{recommended_text}内"


def _route_display_text(value: Any) -> str:
    text = _text(value)
    if not text:
        return ""
    parts = [part.strip() for part in re.split(r"\s*/\s*", text) if part.strip()]
    if len(parts) > 1:
        return " / ".join(_ROUTE_DISPLAY_LABELS.get(part.lower(), part) for part in parts)
    return _ROUTE_DISPLAY_LABELS.get(text.lower(), text)


def _rx_actual_summary(rx: dict[str, Any]) -> dict[str, Any]:
    normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
    dose = normalized.get("dose_value")
    unit = _text(normalized.get("dose_unit"))
    frequency = _text(normalized.get("frequency_normalized"))
    route = _text(normalized.get("route_normalized"))
    duration = normalized.get("duration_days")
    return {
        "drug": _raw_name(rx),
        "normalized_drug": _text(normalized.get("drug_name_normalized")),
        "dose": _number_text(dose, unit),
        "frequency": frequency,
        "route": route,
        "duration": _number_text(duration, "天"),
        "diluent": _text(normalized.get("diluent")),
        "infusion_minutes": _number_text(normalized.get("infusion_minutes"), "分钟"),
        "reconstitution_elapsed_hours": _number_text(normalized.get("reconstitution_elapsed_hours"), "小时"),
    }


def _unique_texts(values: list[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        text = _text(value)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _diagnoses_text(patient: dict[str, Any], prescriptions: list[dict[str, Any]]) -> str:
    diagnoses = [
        (rx.get("raw_columns") or {}).get("diagnoses")
        for rx in prescriptions
        if isinstance(rx.get("raw_columns"), dict)
    ]
    # Use "、" (中文顿号) so the downstream record_findings projection ('_record_diagnosis_text'
    # joins with "、") and engine output stay consistent. Switching from "；" to "、" matches the
    # natural Chinese list separator used in PPI-Single conclusion templates.
    text = "、".join(_unique_texts(diagnoses))
    if text:
        return text
    meta = patient.get("patient_meta") if isinstance(patient.get("patient_meta"), dict) else {}
    return _text(meta.get("diagnoses") or meta.get("diagnosis"))


def _patient_age_text(patient: dict[str, Any]) -> str:
    meta = patient.get("patient_meta") if isinstance(patient.get("patient_meta"), dict) else {}
    age = _text(meta.get("age_group") or meta.get("age"))
    if age and age.endswith("岁"):
        return age
    return f"{age}岁" if age else ""


def _range_text(min_value: Any, max_value: Any, unit: str = "") -> str:
    left = _number_text(min_value, unit)
    right = _number_text(max_value, unit)
    if left and right and left == right:
        return left
    if left and right:
        return f"{left}-{right}"
    if left:
        return f">={left}"
    if right:
        return f"<={right}"
    return "未限定"


def _regimen_asset(regimen: dict[str, Any]) -> dict[str, Any]:
    drug = regimen.get("drug") if isinstance(regimen.get("drug"), dict) else {}
    single = regimen.get("single_dose") if isinstance(regimen.get("single_dose"), dict) else {}
    frequency = regimen.get("frequency") if isinstance(regimen.get("frequency"), dict) else {}
    duration = regimen.get("duration") if isinstance(regimen.get("duration"), dict) else {}
    summary = (
        f"{_text(drug.get('canonical_name'))} {_text(regimen.get('indication_text'))}："
        f"单次剂量{_range_text(single.get('min'), single.get('max'), _text(single.get('unit')))}，"
        f"频次{_text(frequency.get('text')) or '/'.join(_text(item) for item in frequency.get('normalized') or [])}，"
        f"途径{_text(regimen.get('route'))}，疗程{_text(duration.get('text')) or _range_text(duration.get('min_days'), duration.get('max_days'), '天')}"
    )
    return matched_asset(
        asset_type="dose_regimen",
        asset_id=_text(regimen.get("regimen_id")),
        label=_text(regimen.get("indication_text")),
        asset=regimen,
        summary=summary,
        extra={
            "drug": _text(drug.get("canonical_name")),
            "indication_tags": [_text(item) for item in regimen.get("indication_tags") or [] if _text(item)],
        },
    )


def _constraint_asset(constraint: dict[str, Any]) -> dict[str, Any]:
    drug = constraint.get("drug") if isinstance(constraint.get("drug"), dict) else {}
    summary_parts = [
        f"{_text(drug.get('canonical_name'))}给药约束",
        f"要求途径={_text(constraint.get('required_route')) or '未限定'}",
    ]
    if isinstance(constraint.get("max_duration_days"), (int, float)):
        summary_parts.append(f"最长疗程={float(constraint['max_duration_days']):g}天")
    if constraint.get("diluents"):
        summary_parts.append("允许溶媒=" + "、".join(_text(item) for item in constraint.get("diluents") or [] if _text(item)))
    if isinstance(constraint.get("min_infusion_minutes"), (int, float)) or isinstance(constraint.get("max_infusion_minutes"), (int, float)):
        summary_parts.append(
            "滴注时间="
            + _range_text(constraint.get("min_infusion_minutes"), constraint.get("max_infusion_minutes"), "分钟")
        )
    if isinstance(constraint.get("max_reconstituted_solution_hours"), (int, float)):
        summary_parts.append(f"复溶后最长={float(constraint['max_reconstituted_solution_hours']):g}小时")
    return matched_asset(
        asset_type="administration_constraint",
        asset_id=_text(constraint.get("constraint_id")),
        label=_text(drug.get("canonical_name")),
        asset=constraint,
        summary="；".join(summary_parts),
    )


def _ddi_catalog_entries(clinical_dictionaries: dict[str, Any]) -> list[dict[str, Any]]:
    payload = clinical_dictionaries.get("ddi_catalog") if isinstance(clinical_dictionaries, dict) else None
    entries = payload.get("interacting_drugs") if isinstance(payload, dict) else None
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _ddi_target_drugs_from_condition(op: str, args: dict[str, Any]) -> set[str]:
    if op == "ddi_pair_in_catalog":
        return {_text(item) for item in args.get("interacting_drugs") or [] if _text(item)}
    if op != "has_drug_pair":
        return set()
    targets: set[str] = set()
    for side in ("left", "right"):
        payload = args.get(side)
        if not isinstance(payload, dict):
            continue
        for value in payload.get("aliases") or []:
            text = _text(value)
            if text:
                targets.add(text)
        drug = _text(payload.get("drug") or payload.get("drug_name") or payload.get("canonical_name"))
        if drug:
            targets.add(drug)
    return targets


_DDI_SEVERITY_RANK = {"critical": 4, "high": 3, "medium": 2, "low": 1, "undetermined": 0, "": 0}


def _ddi_severity_rank(value: Any) -> int:
    return _DDI_SEVERITY_RANK.get(_text(value).lower(), 0)


def _rx_canonical_ppi_names(
    prescriptions: list[dict[str, Any]],
    *,
    clinical_dictionaries: dict[str, Any],
) -> set[str]:
    """Canonical PPI names actually present in the prescriptions."""
    names: set[str] = set()
    for rx in prescriptions:
        if _rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries) != "PPI":
            continue
        canonical = _normalized_name(rx, clinical_dictionaries=clinical_dictionaries)
        if canonical:
            names.add(canonical)
    return names


def _entry_anchor_applies(entry: dict[str, Any], rx_ppi_canonicals: set[str] | None) -> bool:
    """Return True if the catalog entry applies to the actual PPI(s) in the prescription.

    Class-wide entries (`applies_class_wide=True` or missing anchor metadata) always apply.
    Per-PPI entries require at least one of their `anchor_ppis` to be present in the
    prescription's PPI set; this prevents per-PPI evidence from being broadcast to other
    PPI subtypes.
    """
    if rx_ppi_canonicals is None:
        return True
    if entry.get("applies_class_wide") is True:
        return True
    anchor_ppis = entry.get("anchor_ppis")
    if not anchor_ppis:
        # Back-compat: legacy catalog entry with no anchor metadata → class-wide.
        return True
    entry_anchors = {_text(item) for item in anchor_ppis if _text(item)}
    return bool(entry_anchors & rx_ppi_canonicals)


def _matching_ddi_entries(
    prescriptions: list[dict[str, Any]],
    *,
    clinical_dictionaries: dict[str, Any],
    target_drugs: set[str] | None = None,
    rx_ppi_canonicals: set[str] | None = None,
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for entry in _ddi_catalog_entries(clinical_dictionaries):
        drug = _text(entry.get("drug"))
        aliases = [drug, *list(entry.get("aliases") or [])]
        if target_drugs and not any(_text(alias) in target_drugs for alias in aliases):
            continue
        if not _entry_anchor_applies(entry, rx_ppi_canonicals):
            continue
        if any(_rx_matches_alias(rx, aliases, clinical_dictionaries=clinical_dictionaries) for rx in prescriptions):
            matches.append(entry)
    return matches


def _ddi_asset(entry: dict[str, Any]) -> dict[str, Any]:
    return matched_asset(
        asset_type="ddi_catalog_entry",
        asset_id=_text(entry.get("drug")),
        label=_text(entry.get("drug")),
        asset=entry,
        summary=(
            f"{_text(entry.get('drug'))}：{_text(entry.get('severity')) or 'severity未分级'}；"
            f"{_text(entry.get('mechanism'))}；{_text(entry.get('ppi_management'))}"
        ),
        extra={
            "severity": _text(entry.get("severity")),
            "mechanism": _text(entry.get("mechanism")),
            "management": _text(entry.get("ppi_management")),
            "monitoring": _text(entry.get("monitoring")),
        },
    )


def _hp_regimen_entries(clinical_dictionaries: dict[str, Any]) -> list[dict[str, Any]]:
    payload = clinical_dictionaries.get("hp_eradication_regimens") if isinstance(clinical_dictionaries, dict) else None
    entries = payload.get("entries") if isinstance(payload, dict) else None
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _hp_reference_asset(clinical_dictionaries: dict[str, Any]) -> dict[str, Any] | None:
    entries = _hp_regimen_entries(clinical_dictionaries)
    if not entries:
        return None
    entry = entries[-1]
    return matched_asset(
        asset_type="hp_eradication_regimen",
        asset_id=_text(entry.get("regimen_id")),
        label="Hp根除方案完整性参考",
        asset=entry,
        summary="Hp根除通常需抑酸药联合铋剂及两种抗菌药，具体方案需结合本院规范和耐药情况。",
    )


def _clinical_action_from_assets(assets: list[dict[str, Any]]) -> dict[str, Any] | None:
    ddi_assets = [asset for asset in assets if asset.get("asset_type") == "ddi_catalog_entry"]
    if not ddi_assets:
        return None
    severities = [_text(asset.get("severity")) for asset in ddi_assets if _text(asset.get("severity"))]
    max_severity = max(severities, key=_ddi_severity_rank, default="") if severities else ""
    return {
        "severity": max_severity or "medium",
        "mechanism": "；".join(_text(asset.get("mechanism")) for asset in ddi_assets if _text(asset.get("mechanism"))),
        "management": "；".join(_text(asset.get("management")) for asset in ddi_assets if _text(asset.get("management"))),
        "monitoring": "；".join(_text(asset.get("monitoring")) for asset in ddi_assets if _text(asset.get("monitoring"))),
        "per_asset_severity": {
            _text(asset.get("asset_id")): _text(asset.get("severity"))
            for asset in ddi_assets
            if _text(asset.get("asset_id"))
        },
    }


def _rule_recommendation(rule: dict[str, Any]) -> dict[str, Any] | str | None:
    recommendation = rule.get("recommendation")
    return recommendation if isinstance(recommendation, (dict, str)) else None


def _recommendation_text(recommendation: dict[str, Any] | str | None) -> str:
    if isinstance(recommendation, dict):
        return _text(recommendation.get("text") or recommendation.get("action"))
    return _text(recommendation)


def _finding_type_for_rule_group(rule_group: str, *, product_id: str) -> str:
    """Only dose/route/frequency violations are hard findings in the pilot.

    The remaining PPI dimensions either require missing clinical context or
    have unresolved evidence boundaries, so a deterministic hit is a review
    trigger rather than a final inappropriate-use conclusion.
    """
    if _text(product_id) != PRODUCT_ID:
        return "issue"
    return "issue" if _text(rule_group) == "dose_out_of_range" else "needs_plan"


def _requires_structured_kb_evidence(product_id: str) -> bool:
    return _text(product_id) == PRODUCT_ID


def _finding(
    *,
    patient: dict[str, Any],
    rule: dict[str, Any],
    rule_group: str,
    involved_rx: list[dict[str, Any]],
    focus_terms: list[str],
    fields: list[str],
    suffix: str,
    clinical_dictionaries: dict[str, Any] | None = None,
    condition_results: list[dict[str, Any]] | None = None,
    expected_vs_actual: dict[str, Any] | None = None,
    trigger_explanation: str = "",
    matched_assets: list[dict[str, Any]] | None = None,
    product_id: str = PRODUCT_ID,
) -> dict[str, Any] | None:
    candidates = _cell_candidates(involved_rx, fields)
    structured_candidates = evidence_candidates_from_matched_assets(
        matched_assets or [],
        rule_ref=_text(rule.get("rule_id")),
    )
    candidates.extend(structured_candidates)
    if not candidates:
        return None
    rule_id = _text(rule.get("rule_id"))
    patient_id = _text(patient.get("patient_id") or patient.get("patient_key"))
    finding_id = f"{_safe_id(patient_id)}::{_safe_id(rule_id)}::{_safe_id(suffix)}"
    source_rows = [_source_row(rx) for rx in involved_rx if _source_row(rx) > 0]
    prescription_ids = [_text(rx.get("prescription_id")) for rx in involved_rx if _text(rx.get("prescription_id"))]
    clinical_action = _clinical_action_from_assets(matched_assets or [])
    recommendation = _rule_recommendation(rule)
    # For DDI findings, escalate finding severity to the max severity among matched assets so
    # downstream projection surfaces critical/contraindicated DDI without being clamped by the
    # watchlist rule's medium default. Use the rule's own rule_group ("ddi_pair_hit") rather
    # than the caller-supplied rule_group parameter (which may be a fallback dimension code).
    base_severity = _severity(rule)
    severity = base_severity
    rule_group_self = _text(rule.get("rule_group"))
    if rule_group_self == "ddi_pair_hit" and isinstance(clinical_action, dict):
        asset_severity = _text(clinical_action.get("severity"))
        if asset_severity and _ddi_severity_rank(asset_severity) > _ddi_severity_rank(base_severity):
            severity = asset_severity
    return {
        "finding_id": finding_id,
        "finding_type": _finding_type_for_rule_group(rule_group, product_id=product_id or PRODUCT_ID),
        "review_type": REVIEW_TYPE,
        "patient_id": patient_id,
        "rule_id": rule_id,
        "rule_ref": rule_id,
        "source_rule_ref": rule_id,
        "_rule_refs": [rule_id],
        "rule_group": rule_group,
        "dimension": _text(rule.get("dimension")),
        "risk_level": severity,
        "severity": severity,
        "title": f"rule_id={rule_id} 触发",
        "trigger_description": trigger_explanation or f"rule_id={rule_id} 触发",
        "reasoning_path": "deterministic_table_rule_screening",
        "recommendation": _recommendation_text(recommendation),
        "confidence_score": 1.0,
        "target_medication": ", ".join(
            _normalized_name(rx, clinical_dictionaries=clinical_dictionaries)
            for rx in involved_rx
            if _normalized_name(rx, clinical_dictionaries=clinical_dictionaries)
        )[:120],
        "focus_terms": focus_terms + [rule_id, _text(rule.get("rule_name"))],
        "evidence_queries": [rule_id, _text(rule.get("rule_name")), *_as_query_terms(focus_terms)],
        "trigger_conditions": [
            {
                "rule_ref": rule_id,
                "check": "deterministic_table_rule_hit",
                "evaluation": rule.get("evaluation") if isinstance(rule.get("evaluation"), dict) else None,
            },
        ],
        "involved_prescription_ids": prescription_ids,
        "involved_source_rows": source_rows,
        "evidence_status": "needs_evidence",
        "requires_structured_kb_evidence": _requires_structured_kb_evidence(product_id or PRODUCT_ID),
        "_evidence_candidates": candidates,
        "payload": {
            "product_id": product_id or PRODUCT_ID,
            "rule_dimension": _text(rule.get("dimension")),
            "needs_pharmacist_review": True,
            "trigger_explanation": trigger_explanation or f"rule_id={rule_id} 触发",
            "condition_results": condition_results or [],
            "expected_vs_actual": expected_vs_actual or {},
            "matched_assets": matched_assets or [],
            "clinical_action": clinical_action,
            "recommendation": recommendation,
        },
    }


def _as_query_terms(values: list[str]) -> list[str]:
    return [_text(value) for value in values if _text(value)]


def _mark_triggered(patient: dict[str, Any], finding: dict[str, Any]) -> None:
    finding_id = _text(finding.get("finding_id"))
    ids = set(finding.get("involved_prescription_ids") or [])
    for rx in _as_records(patient.get("prescriptions") or []):
        if _text(rx.get("prescription_id")) in ids:
            rx.setdefault("triggered_rule_finding_ids", []).append(finding_id)


def _clinical_dictionaries_from_state(state: dict[str, Any]) -> dict[str, Any]:
    authoring_bundle = state.get("skill_authoring_bundle")
    if isinstance(authoring_bundle, dict):
        review_bundle = authoring_bundle.get(REVIEW_TYPE)
        if isinstance(review_bundle, dict) and isinstance(review_bundle.get("clinical_dictionaries"), dict):
            return review_bundle["clinical_dictionaries"]
    return load_builtin_clinical_dictionaries()


def _asset_rule_source_from_state(state: dict[str, Any]) -> dict[str, Any] | None:
    asset_source = state.get("asset_rule_source")
    if not isinstance(asset_source, dict):
        return None
    rules = asset_source.get("rules")
    dictionaries = asset_source.get("dictionaries")
    if not isinstance(rules, dict) or not isinstance(dictionaries, dict):
        return None
    return asset_source


def _has_ppi_dsl_rule_overrides(state: dict[str, Any]) -> bool:
    bundle = state.get("skill_dsl_bundle") or {}
    if not isinstance(bundle, dict):
        return False
    dsl = bundle.get(REVIEW_TYPE)
    return isinstance(dsl, dict) and bool(dsl.get("rules"))


def _has_ppi_authoring_overrides(state: dict[str, Any]) -> bool:
    authoring_bundle = state.get("skill_authoring_bundle")
    if not isinstance(authoring_bundle, dict):
        return False
    review_bundle = authoring_bundle.get(REVIEW_TYPE)
    return isinstance(review_bundle, dict) and bool(review_bundle.get("clinical_dictionaries"))


def _append_asset_mode_warning(state: dict[str, Any], warning_type: str) -> None:
    warnings = state.setdefault("warnings", [])
    if any(isinstance(item, dict) and item.get("type") == warning_type for item in warnings):
        return
    warnings.append(
        {
            "type": warning_type,
            "review_type": REVIEW_TYPE,
        }
    )


def _rule_evaluation(rule: dict[str, Any]) -> dict[str, Any] | None:
    evaluation = rule.get("evaluation")
    return evaluation if isinstance(evaluation, dict) else None


def _rule_conditions(rule: dict[str, Any]) -> list[dict[str, Any]]:
    evaluation = _rule_evaluation(rule)
    conditions = evaluation.get("conditions") if isinstance(evaluation, dict) else None
    return [item for item in conditions if isinstance(item, dict)] if isinstance(conditions, list) else []


def validate_rule_pack_operator_specs(rules: dict[str, dict[str, Any]]) -> None:
    for rule in rules.values():
        rule_id = _text(rule.get("rule_id") or rule.get("id"))
        evaluation = _rule_evaluation(rule)
        if evaluation is None:
            if rule.get("runtime_enabled") is True and rule.get("emits_finding") is not False:
                raise ValueError(f"rule_pack_evaluation_missing:{rule_id}")
            continue
        logic = _text(evaluation.get("logic") or "all")
        if logic not in {"all", "any"}:
            raise ValueError(f"unsupported_rule_pack_logic:{rule_id}:{logic}")
        conditions = _rule_conditions(rule)
        if not conditions:
            raise ValueError(f"rule_pack_conditions_invalid:{rule_id}")
        for condition in conditions:
            op = _text(condition.get("op"))
            if op not in ALLOWED_RULE_OPS:
                raise ValueError(f"unsupported_rule_pack_operator:{rule_id}:{op}")
            args = condition.get("args")
            if not isinstance(args, dict):
                raise ValueError(f"rule_pack_operator_args_invalid:{rule_id}:{op}")


def _merge_rx_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[int] = set()
    for item in items:
        marker = id(item)
        if marker in seen:
            continue
        seen.add(marker)
        merged.append(item)
    return merged


def _rx_matches_alias(rx: dict[str, Any], aliases: list[Any], *, clinical_dictionaries: dict[str, Any]) -> bool:
    text = _lower(f"{_raw_name(rx)} {_normalized_name(rx, clinical_dictionaries=clinical_dictionaries)}")
    return any(_lower(alias) and _lower(alias) in text for alias in aliases)


def _rx_matches_selector(
    rx: dict[str, Any],
    selector: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
) -> bool:
    drug_class_value = _rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries)
    if selector.get("drug_class") and drug_class_value != _text(selector.get("drug_class")):
        return False
    drug_classes = selector.get("drug_classes")
    if isinstance(drug_classes, list) and drug_classes and drug_class_value not in {_text(item) for item in drug_classes}:
        return False
    aliases: list[Any] = []
    for key in ("aliases", "canonical_names", "drug_names"):
        value = selector.get(key)
        if isinstance(value, list):
            aliases.extend(value)
    if aliases and not _rx_matches_alias(rx, aliases, clinical_dictionaries=clinical_dictionaries):
        return False
    return True


def _select_rx(
    prescriptions: list[dict[str, Any]],
    selector: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
) -> list[dict[str, Any]]:
    return [
        rx for rx in prescriptions
        if _rx_matches_selector(rx, selector, clinical_dictionaries=clinical_dictionaries)
    ]


def _ddi_aliases_for_drugs(clinical_dictionaries: dict[str, Any], drugs: set[str]) -> list[str]:
    ddi_catalog = clinical_dictionaries.get("ddi_catalog") if isinstance(clinical_dictionaries, dict) else None
    entries = ddi_catalog.get("interacting_drugs") if isinstance(ddi_catalog, dict) else None
    aliases: list[str] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        drug = _text(entry.get("drug"))
        if drugs and drug not in drugs:
            continue
        aliases.append(drug)
        raw_aliases = entry.get("aliases")
        if isinstance(raw_aliases, list):
            aliases.extend(_text(item) for item in raw_aliases if _text(item))
    return aliases


def _legacy_frequency_multiplier(value: str) -> float | None:
    return {
        "qd": 1.0,
        "qn": 1.0,
        "bid": 2.0,
        "q12h": 2.0,
        "tid": 3.0,
        "qod": 0.5,
    }.get(_text(value))


def _frequency_multiplier(value: str) -> float | None:
    # Clinical recommendations are canonical asset values, never hospital aliases.
    projection = project_per_day(match_term(value, "frequency", load_seed()))
    return float(projection["doses_per_day"]) if projection["status"] == "computed" else None


def _patient_frequency_multiplier(rx: dict[str, Any]) -> float | None:
    terminology = rx.get("terminology")
    if not isinstance(terminology, dict):
        return _legacy_frequency_multiplier(_normalized_value(rx, "frequency_normalized"))
    projection = project_per_day(terminology["frequency"])
    return float(projection["doses_per_day"]) if projection["status"] == "computed" else None


def _condition_terminology_gaps(condition, prescriptions, clinical_dictionaries):
    """Gate only consumers of uncertain semantics; retain per-rule gaps."""
    op = _text(condition.get("op"))
    args = condition.get("args") or {}
    dependencies = {
        "dose_outside_range": ("route",),
        "daily_dose_outside_range": ("route", "frequency"),
        "duration_outside_range": ("route",),
        "administration_constraint_violation": ("route",),
        "route_not_allowed": ("route",),
        "frequency_not_allowed": ("frequency",),
    }.get(op, ())
    if op == "dose_outside_range" and any(isinstance(args.get(k), (int, float)) for k in ("min", "max")):
        dependencies = ()
    if not dependencies:
        return []
    selected = _select_rx(prescriptions, {"drug_class": args.get("drug_class") or "PPI"},
                          clinical_dictionaries=clinical_dictionaries)
    gaps = []
    for rx in selected:
        terms = rx.get("terminology")
        if not isinstance(terms, dict):
            continue  # Explicit pre-S6 facts retain historical interpretation.
        for dimension in dependencies:
            term = terms[dimension]
            reason = None
            if term["status"] != "matched":
                reason = term["status"]
            elif dimension == "frequency" and op == "daily_dose_outside_range":
                projection = project_per_day(term)
                if projection["status"] != "computed":
                    reason = projection.get("basis") or "no_fixed_daily_dose"
            elif dimension == "frequency" and op == "frequency_not_allowed":
                # Interval/count grammars must have an actual clinical code;
                # equal arithmetic rates do not grant q24h the qd allowance.
                code = term.get("concept_id")
                if (term.get("timing") or {}).get("kind") == "interval_hours" or code == "count_per_day":
                    codes = set(args.get("allowed") or [])
                    for regimen in _dose_regimen_entries(clinical_dictionaries):
                        codes.update((regimen.get("frequency") or {}).get("normalized") or [])
                    if code not in codes:
                        reason = "clinical_code_unsupported"
            if reason:
                gaps.append({"prescription_id": rx.get("prescription_id"), "source_row_idx": rx.get("source_row_idx"),
                             "op": op, "field": f"medications.{dimension}", "status": "not_judged",
                             "match_status": term["status"], "reason": reason, "raw_text": term["raw_text"],
                             "terminology_ref": term["terminology_ref"]})
    return gaps


def _dose_regimen_entries(clinical_dictionaries: dict[str, Any]) -> list[dict[str, Any]]:
    payload = clinical_dictionaries.get("dose_regimens") if isinstance(clinical_dictionaries, dict) else None
    entries = payload.get("entries") if isinstance(payload, dict) else None
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _patient_indication_tags(patient: dict[str, Any], rx: dict[str, Any]) -> set[str]:
    tags = {_text(item) for item in patient.get("indication_tags") or [] if _text(item)}
    normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
    tags.update(_text(item) for item in normalized.get("indication_tags") or [] if _text(item))
    return tags


def _patient_supporting_indication_tags(patient: dict[str, Any]) -> set[str]:
    tags = {_text(item) for item in patient.get("indication_tags") or [] if _text(item)}
    return tags - _SYMPTOM_ONLY_INDICATION_TAGS


def _patient_symptom_only_indication_tags(patient: dict[str, Any]) -> set[str]:
    tags = {_text(item) for item in patient.get("indication_tags") or [] if _text(item)}
    return tags & _SYMPTOM_ONLY_INDICATION_TAGS


def _symptom_only_indication_summary(patient: dict[str, Any]) -> str:
    symptom_tags = _patient_symptom_only_indication_tags(patient)
    if not symptom_tags:
        return ""
    parts: list[str] = []
    for decision in patient.get("indication_decisions") or []:
        if not isinstance(decision, dict) or _text(decision.get("tag")) not in symptom_tags:
            continue
        hits = [_text(item) for item in decision.get("matched_keywords") or [] if _text(item)]
        tag = _text(decision.get("tag"))
        parts.append(f"{tag}（{'、'.join(hits)}）" if hits else tag)
    if parts:
        return "、".join(_unique_texts(parts))
    return "、".join(sorted(symptom_tags))


def _regimen_drug_matches(
    entry: dict[str, Any],
    rx: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
) -> bool:
    drug = entry.get("drug") if isinstance(entry.get("drug"), dict) else {}
    canonical = _text(drug.get("canonical_name") or entry.get("canonical_name"))
    if canonical and canonical != _normalized_name(rx, clinical_dictionaries=clinical_dictionaries):
        return False
    class_id = _text(drug.get("class_id") or entry.get("class_id"))
    if class_id and class_id != _rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries):
        return False
    aliases = drug.get("aliases") if isinstance(drug.get("aliases"), list) else []
    if aliases and not _rx_matches_alias(rx, aliases, clinical_dictionaries=clinical_dictionaries):
        return False
    return bool(canonical or class_id or aliases)


def _matching_dose_regimens(
    rx: dict[str, Any],
    patient: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
    require_indication_match: bool = False,
    require_route_match: bool = False,
) -> list[dict[str, Any]]:
    tags = _patient_indication_tags(patient, rx)
    route = _normalized_value(rx, "route_normalized")
    matched: list[dict[str, Any]] = []
    for entry in _dose_regimen_entries(clinical_dictionaries):
        if not _regimen_drug_matches(entry, rx, clinical_dictionaries=clinical_dictionaries):
            continue
        entry_tags = {_text(item) for item in entry.get("indication_tags") or [] if _text(item)}
        if entry_tags:
            if not tags:
                if require_indication_match:
                    continue
            elif not (entry_tags & tags):
                continue
        elif require_indication_match:
            continue
        entry_route = _text(entry.get("route"))
        if require_route_match and route and entry_route and route != entry_route:
            continue
        matched.append(entry)
    specific_tags = tags - _BROAD_REGIMEN_TAGS
    if specific_tags:
        specific_matched = [
            entry for entry in matched
            if ({_text(item) for item in entry.get("indication_tags") or [] if _text(item)} & specific_tags)
        ]
        if specific_matched:
            return specific_matched
    return matched


def _drug_route_dose_regimens(
    rx: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
    require_route_match: bool = True,
) -> list[dict[str, Any]]:
    route = _normalized_value(rx, "route_normalized")
    matched: list[dict[str, Any]] = []
    for entry in _dose_regimen_entries(clinical_dictionaries):
        if not _regimen_drug_matches(entry, rx, clinical_dictionaries=clinical_dictionaries):
            continue
        entry_route = _text(entry.get("route"))
        if require_route_match and route and entry_route and route != entry_route:
            continue
        matched.append(entry)
    return matched


def _regimen_dose_limits_for_rx(
    rx: dict[str, Any],
    patient: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
) -> tuple[float | None, float | None]:
    regimens = _matching_dose_regimens(
        rx,
        patient,
        clinical_dictionaries=clinical_dictionaries,
        require_route_match=True,
    )
    mins: list[float] = []
    maxes: list[float] = []
    for regimen in regimens:
        dose = regimen.get("single_dose") if isinstance(regimen.get("single_dose"), dict) else {}
        min_value = dose.get("min")
        max_value = dose.get("max")
        if isinstance(min_value, (int, float)):
            mins.append(float(min_value))
        if isinstance(max_value, (int, float)):
            maxes.append(float(max_value))
    return (min(mins) if mins else None, max(maxes) if maxes else None)


def _regimen_daily_dose_limits_for_rx(
    rx: dict[str, Any],
    patient: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
) -> tuple[float | None, float | None]:
    regimens = _matching_dose_regimens(
        rx,
        patient,
        clinical_dictionaries=clinical_dictionaries,
        require_indication_match=True,
        require_route_match=True,
    )
    mins: list[float] = []
    maxes: list[float] = []
    for regimen in regimens:
        daily = regimen.get("daily_dose") if isinstance(regimen.get("daily_dose"), dict) else {}
        min_value = daily.get("min")
        max_value = daily.get("max")
        if isinstance(min_value, (int, float)):
            mins.append(float(min_value))
        if isinstance(max_value, (int, float)):
            maxes.append(float(max_value))
        if isinstance(min_value, (int, float)) or isinstance(max_value, (int, float)):
            continue
        dose = regimen.get("single_dose") if isinstance(regimen.get("single_dose"), dict) else {}
        frequencies = regimen.get("frequency") if isinstance(regimen.get("frequency"), dict) else {}
        recommendation_multiplier = (_frequency_multiplier if isinstance(rx.get("terminology"), dict)
                                     else _legacy_frequency_multiplier)
        multipliers = [
            multiplier
            for item in frequencies.get("normalized") or []
            if isinstance((multiplier := recommendation_multiplier(_text(item))), (int, float))
        ]
        dose_min = dose.get("min")
        dose_max = dose.get("max")
        if isinstance(dose_min, (int, float)) and multipliers:
            mins.append(float(dose_min) * min(multipliers))
        if isinstance(dose_max, (int, float)) and multipliers:
            maxes.append(float(dose_max) * max(multipliers))
    return (min(mins) if mins else None, max(maxes) if maxes else None)


def _regimen_allowed_values(
    rx: dict[str, Any],
    patient: dict[str, Any],
    *,
    key: str,
    clinical_dictionaries: dict[str, Any],
) -> set[str]:
    regimens = _matching_dose_regimens(
        rx,
        patient,
        clinical_dictionaries=clinical_dictionaries,
        require_indication_match=True,
    )
    values: set[str] = set()
    for regimen in regimens:
        if key == "route":
            values.add(_text(regimen.get("route")))
            continue
        field = regimen.get(key) if isinstance(regimen.get(key), dict) else {}
        raw_values = field.get("normalized")
        if isinstance(raw_values, list):
            values.update(_text(item) for item in raw_values if _text(item))
    return {value for value in values if value}


def _regimens_have_numeric_duration_limit(regimens: list[dict[str, Any]]) -> bool:
    for regimen in regimens:
        duration = regimen.get("duration") if isinstance(regimen.get("duration"), dict) else {}
        if isinstance(duration.get("min_days"), (int, float)) or isinstance(duration.get("max_days"), (int, float)):
            return True
    return False


def _duration_regimens_for_rx(
    rx: dict[str, Any],
    patient: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
    allow_route_mismatch_fallback: bool = False,
) -> list[dict[str, Any]]:
    exact = _matching_dose_regimens(
        rx,
        patient,
        clinical_dictionaries=clinical_dictionaries,
        require_indication_match=True,
        require_route_match=True,
    )
    if _regimens_have_numeric_duration_limit(exact):
        return exact

    has_indication_context = bool(_patient_indication_tags(patient, rx))
    broad_same_route = (
        _drug_route_dose_regimens(
            rx,
            clinical_dictionaries=clinical_dictionaries,
            require_route_match=True,
        )
        if has_indication_context
        else []
    )
    if _regimens_have_numeric_duration_limit(broad_same_route):
        return broad_same_route

    if allow_route_mismatch_fallback:
        route_mismatch = _matching_dose_regimens(
            rx,
            patient,
            clinical_dictionaries=clinical_dictionaries,
            require_indication_match=True,
            require_route_match=False,
        )
        if _regimens_have_numeric_duration_limit(route_mismatch):
            return route_mismatch

        broad_any_route = (
            _drug_route_dose_regimens(
                rx,
                clinical_dictionaries=clinical_dictionaries,
                require_route_match=False,
            )
            if has_indication_context
            else []
        )
        if _regimens_have_numeric_duration_limit(broad_any_route):
            return broad_any_route

    return exact or broad_same_route


def _regimen_duration_limits_for_rx(
    rx: dict[str, Any],
    patient: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
    allow_route_mismatch_fallback: bool = False,
) -> tuple[float | None, float | None]:
    regimens = _duration_regimens_for_rx(
        rx,
        patient,
        clinical_dictionaries=clinical_dictionaries,
        allow_route_mismatch_fallback=allow_route_mismatch_fallback,
    )
    mins: list[float] = []
    maxes: list[float] = []
    for regimen in regimens:
        duration = regimen.get("duration") if isinstance(regimen.get("duration"), dict) else {}
        min_days = duration.get("min_days")
        max_days = duration.get("max_days")
        if isinstance(min_days, (int, float)):
            mins.append(float(min_days))
        if isinstance(max_days, (int, float)):
            maxes.append(float(max_days))
    return (min(mins) if mins else None, max(maxes) if maxes else None)


def _administration_constraint_entries(clinical_dictionaries: dict[str, Any]) -> list[dict[str, Any]]:
    payload = clinical_dictionaries.get("administration_constraints") if isinstance(clinical_dictionaries, dict) else None
    entries = payload.get("entries") if isinstance(payload, dict) else None
    return [entry for entry in entries if isinstance(entry, dict)] if isinstance(entries, list) else []


def _matching_administration_constraints(
    rx: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    rx_name = _normalized_name(rx, clinical_dictionaries=clinical_dictionaries)
    rx_route = _normalized_value(rx, "route_normalized")
    raw_name = _raw_name(rx)
    for entry in _administration_constraint_entries(clinical_dictionaries):
        drug = entry.get("drug") if isinstance(entry.get("drug"), dict) else {}
        canonical = _text(drug.get("canonical_name"))
        if canonical and canonical != rx_name:
            continue
        route_scope = {_text(item) for item in entry.get("route_scope") or [] if _text(item)}
        injectable_name = any(token in raw_name for token in ("注射用", "注射液", "冻干粉针", "粉针剂"))
        if route_scope and rx_route not in route_scope and not injectable_name:
            continue
        matches.append(entry)
    return matches


def _administration_constraint_violations(
    rx: dict[str, Any],
    constraint: dict[str, Any],
) -> list[dict[str, str]]:
    normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
    route = _text(normalized.get("route_normalized"))
    duration = normalized.get("duration_days")
    diluent = _text(normalized.get("diluent"))
    infusion_minutes = normalized.get("infusion_minutes")
    reconstitution_elapsed_hours = normalized.get("reconstitution_elapsed_hours")
    violations: list[dict[str, str]] = []

    required_route = _text(constraint.get("required_route"))
    if required_route and route and route != required_route:
        violations.append({
            "field": "route",
            "actual": route,
            "expected": required_route,
            "reason": f"实际给药途径为{_route_display_text(route)}，不符合推荐途径{_route_display_text(required_route)}",
        })

    max_duration_days = constraint.get("max_duration_days")
    if isinstance(duration, (int, float)) and isinstance(max_duration_days, (int, float)) and duration > max_duration_days:
        violations.append({
            "field": "duration",
            "actual": _number_text(duration, "天"),
            "expected": _number_text(max_duration_days, "天"),
            "reason": _comparison_reason(
                "注射疗程",
                duration,
                None,
                max_duration_days,
                "天",
                below_word="短于",
                above_word="长于",
            ),
        })

    diluents = [_text(item) for item in constraint.get("diluents") or [] if _text(item)]
    if diluent and diluents and not any(item in diluent or diluent in item for item in diluents):
        expected = " / ".join(diluents)
        violations.append({
            "field": "diluent",
            "actual": diluent,
            "expected": expected,
            "reason": f"实际溶媒为{diluent}，不在推荐溶媒范围{expected}内",
        })

    min_infusion = constraint.get("min_infusion_minutes")
    max_infusion = constraint.get("max_infusion_minutes")
    if isinstance(infusion_minutes, (int, float)) and isinstance(min_infusion, (int, float)) and infusion_minutes < min_infusion:
        violations.append({
            "field": "infusion_minutes",
            "actual": _number_text(infusion_minutes, "分钟"),
            "expected": _range_text(min_infusion, max_infusion, "分钟"),
            "reason": _comparison_reason(
                "滴注时间",
                infusion_minutes,
                min_infusion,
                max_infusion,
                "分钟",
                below_word="短于",
                above_word="长于",
            ),
        })
    if isinstance(infusion_minutes, (int, float)) and isinstance(max_infusion, (int, float)) and infusion_minutes > max_infusion:
        violations.append({
            "field": "infusion_minutes",
            "actual": _number_text(infusion_minutes, "分钟"),
            "expected": _range_text(min_infusion, max_infusion, "分钟"),
            "reason": _comparison_reason(
                "滴注时间",
                infusion_minutes,
                min_infusion,
                max_infusion,
                "分钟",
                below_word="短于",
                above_word="长于",
            ),
        })

    max_reconstitution = constraint.get("max_reconstituted_solution_hours")
    if (
        isinstance(reconstitution_elapsed_hours, (int, float))
        and isinstance(max_reconstitution, (int, float))
        and reconstitution_elapsed_hours > max_reconstitution
    ):
        violations.append({
            "field": "reconstitution_elapsed_hours",
            "actual": _number_text(reconstitution_elapsed_hours, "小时"),
            "expected": _number_text(max_reconstitution, "小时"),
            "reason": _comparison_reason(
                "复溶/配制后时间",
                reconstitution_elapsed_hours,
                None,
                max_reconstitution,
                "小时",
                below_word="短于",
                above_word="长于",
            ),
        })

    return violations


def _dose_limits_for_rx(
    rx: dict[str, Any],
    *,
    patient: dict[str, Any],
    args: dict[str, Any],
    clinical_dictionaries: dict[str, Any],
) -> tuple[float | None, float | None]:
    min_value = args.get("min")
    max_value = args.get("max")
    if isinstance(min_value, (int, float)) or isinstance(max_value, (int, float)):
        return (
            float(min_value) if isinstance(min_value, (int, float)) else None,
            float(max_value) if isinstance(max_value, (int, float)) else None,
        )

    regimen_min, regimen_max = _regimen_dose_limits_for_rx(
        rx,
        patient,
        clinical_dictionaries=clinical_dictionaries,
    )
    if isinstance(regimen_min, (int, float)) or isinstance(regimen_max, (int, float)):
        return regimen_min, regimen_max

    dose_table = clinical_dictionaries.get("dose_table") if isinstance(clinical_dictionaries, dict) else None
    entries = dose_table.get("entries") if isinstance(dose_table, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        match = entry.get("match") if isinstance(entry.get("match"), dict) else {}
        if match and not _rx_matches_selector(rx, match, clinical_dictionaries=clinical_dictionaries):
            continue
        entry_min = entry.get("single_dose_min")
        entry_max = entry.get("single_dose_max")
        return (
            float(entry_min) if isinstance(entry_min, (int, float)) else None,
            float(entry_max) if isinstance(entry_max, (int, float)) else None,
        )
    return None, None


def _source_regimens_for_rx(
    rx: dict[str, Any],
    patient: dict[str, Any],
    *,
    clinical_dictionaries: dict[str, Any],
    require_indication_match: bool = True,
    require_route_match: bool = True,
    allow_route_mismatch_fallback: bool = False,
) -> list[dict[str, Any]]:
    if allow_route_mismatch_fallback and require_indication_match:
        return _duration_regimens_for_rx(
            rx,
            patient,
            clinical_dictionaries=clinical_dictionaries,
            allow_route_mismatch_fallback=True,
        )[:3]

    regimens = _matching_dose_regimens(
        rx,
        patient,
        clinical_dictionaries=clinical_dictionaries,
        require_indication_match=require_indication_match,
        require_route_match=require_route_match,
    )
    if allow_route_mismatch_fallback and require_route_match:
        if not _regimens_have_numeric_duration_limit(regimens):
            regimens = _matching_dose_regimens(
                rx,
                patient,
                clinical_dictionaries=clinical_dictionaries,
                require_indication_match=require_indication_match,
                require_route_match=False,
            )
    return regimens[:3]


def _condition_detail(
    condition: dict[str, Any],
    *,
    patient: dict[str, Any],
    prescriptions: list[dict[str, Any]],
    clinical_dictionaries: dict[str, Any],
) -> dict[str, Any]:
    op = _text(condition.get("op"))
    args = condition.get("args") if isinstance(condition.get("args"), dict) else {}
    matched = _condition_match(
        condition,
        patient=patient,
        prescriptions=prescriptions,
        clinical_dictionaries=clinical_dictionaries,
    )
    detail: dict[str, Any] = {
        "op": op,
        "matched": bool(matched),
        "matched_prescription_ids": [_text(rx.get("prescription_id")) for rx in matched if _text(rx.get("prescription_id"))],
    }
    gaps = _condition_terminology_gaps(condition, prescriptions, clinical_dictionaries)
    if gaps:
        detail["status"] = "partially_judged" if matched else "not_judged"
        detail["not_judged"] = gaps
    if not matched:
        return detail

    assets: list[dict[str, Any]] = []
    expected: dict[str, Any] = {}
    actual: dict[str, Any] = {}
    reason_parts: list[str] = []

    if op == "has_drug_class":
        drug_class_name = _text(args.get("drug_class")) or "PPI"
        actual = {
            "drug_class": drug_class_name,
            "drugs": _unique_texts([_raw_name(rx) for rx in matched]),
        }
        expected = {"drug_class": drug_class_name}
        reason_parts.append(f"处方含{drug_class_name}类药品「{'、'.join(actual['drugs'])}」")

    elif op == "count_drug_class_at_least":
        drug_class_name = _text(args.get("drug_class")) or "PPI"
        try:
            minimum = int(args.get("min_count") or 1)
        except (TypeError, ValueError):
            minimum = 1
        drugs = _unique_texts([_raw_name(rx) for rx in matched])
        actual = {
            "drug_class": drug_class_name,
            "drug_count": len(drugs),
            "drugs": drugs,
        }
        expected = {"drug_class": drug_class_name, "min_count": minimum}
        reason_parts.append(f"处方含{len(drugs)}种{drug_class_name}类药品「{'、'.join(drugs)}」，达到重复用药复核阈值{minimum}种")

    elif op == "missing_indication_tag":
        rx = matched[0]
        indication_tags = [_text(item) for item in patient.get("indication_tags") or [] if _text(item)]
        supporting_tags = sorted(_patient_supporting_indication_tags(patient))
        symptom_only_tags = sorted(_patient_symptom_only_indication_tags(patient))
        actual = _rx_actual_summary(rx)
        actual.update({
            "diagnoses": _diagnoses_text(patient, prescriptions),
            "indication_tags": indication_tags,
            "supporting_indication_tags": supporting_tags,
            "symptom_only_indication_tags": symptom_only_tags,
            "indication_decisions": [
                d for d in (patient.get("indication_decisions") or []) if isinstance(d, dict)
            ],
        })
        expected = {
            "supported_indications": "GERD/反流性食管炎、消化性溃疡、Hp 根除、上消化道出血、应激性溃疡预防等 PPI 支持适应证",
            "symptom_only_tags_not_sufficient": sorted(_SYMPTOM_ONLY_INDICATION_TAGS),
        }
        diagnosis_part = f"当前诊断「{actual['diagnoses']}」" if actual.get("diagnoses") else "当前诊断/医嘱"
        symptom_part = ""
        if symptom_only_tags and not supporting_tags:
            symptom_summary = _symptom_only_indication_summary(patient)
            symptom_part = f"仅命中症状线索「{symptom_summary}」，"
        reason_parts.append(
            f"处方含PPI「{actual.get('drug') or actual.get('normalized_drug') or '未命名药品'}」，"
            f"{diagnosis_part}{symptom_part}未识别到{expected['supported_indications']}"
        )
        # If indication_decisions captured a negative_blocked boundary (e.g. routine chemo
        # prophylaxis), surface it as part of the explanation so reviewers see the explicit
        # guideline rationale rather than just "no positive indication".
        for decision in actual.get("indication_decisions") or []:
            if decision.get("kind") != "negative_blocked":
                continue
            display = _text(decision.get("display_name"))
            note = _text(decision.get("notes"))
            tag_label = display or _text(decision.get("boundary_id"))
            extra = note or "见 PPI 临床应用指导原则。"
            reason_parts.append(f"指南负向边界：{tag_label}；{extra}")

    elif op == "special_population_flag":
        rx = matched[0]
        actual = _rx_actual_summary(rx)
        actual.update({
            "age": _patient_age_text(patient),
            "diagnoses": _diagnoses_text(patient, prescriptions),
            "special_population_or_organ_dysfunction_present": True,
        })
        expected = {
            "review_requirement": "特殊人群或器官功能异常信号存在时，需复核 PPI 品种、剂量、疗程和监测要求"
        }
        context = "、".join(part for part in [actual.get("age"), actual.get("diagnoses")] if part)
        reason_parts.append(
            f"患者{context or '信息'}命中特殊人群/器官功能复核信号，处方含PPI「{actual.get('drug') or actual.get('normalized_drug') or '未命名药品'}」"
        )

    elif op in {"dose_outside_range", "daily_dose_outside_range", "duration_outside_range", "route_not_allowed", "frequency_not_allowed"}:
        rx = matched[0]
        actual = _rx_actual_summary(rx)
        regimens = _source_regimens_for_rx(
            rx,
            patient,
            clinical_dictionaries=clinical_dictionaries,
            require_indication_match=op != "dose_outside_range",
            require_route_match=op not in {"route_not_allowed", "frequency_not_allowed"},
            allow_route_mismatch_fallback=op == "duration_outside_range",
        )
        assets.extend(_regimen_asset(item) for item in regimens)
        normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
        if op == "dose_outside_range":
            min_value, max_value = _dose_limits_for_rx(rx, patient=patient, args=args, clinical_dictionaries=clinical_dictionaries)
            dose_unit = _text(normalized.get("dose_unit"))
            expected = {"single_dose": _range_text(min_value, max_value, dose_unit)}
            reason_parts.append(
                _comparison_reason(
                    "单次剂量",
                    normalized.get("dose_value"),
                    min_value,
                    max_value,
                    dose_unit,
                )
            )
        elif op == "daily_dose_outside_range":
            dose = normalized.get("dose_value")
            multiplier = _patient_frequency_multiplier(rx)
            daily = float(dose) * float(multiplier) if isinstance(dose, (int, float)) and isinstance(multiplier, (int, float)) else None
            min_value, max_value = _regimen_daily_dose_limits_for_rx(rx, patient, clinical_dictionaries=clinical_dictionaries)
            expected = {"daily_dose": _range_text(min_value, max_value, _text(normalized.get("dose_unit")))}
            actual["daily_dose"] = _number_text(daily, _text(normalized.get("dose_unit")))
            reason_parts.append(
                _comparison_reason(
                    "日剂量",
                    daily,
                    min_value,
                    max_value,
                    _text(normalized.get("dose_unit")),
                )
            )
        elif op == "duration_outside_range":
            min_days, max_days = _regimen_duration_limits_for_rx(
                rx,
                patient,
                clinical_dictionaries=clinical_dictionaries,
                allow_route_mismatch_fallback=True,
            )
            expected = {"duration": _range_text(min_days, max_days, "天")}
            reason_parts.append(
                _comparison_reason(
                    "疗程",
                    normalized.get("duration_days"),
                    min_days,
                    max_days,
                    "天",
                    below_word="短于",
                    above_word="长于",
                )
            )
        elif op == "route_not_allowed":
            regimen_allowed = _regimen_allowed_values(rx, patient, key="route", clinical_dictionaries=clinical_dictionaries)
            allowed = regimen_allowed or {_text(item) for item in args.get("allowed") or [] if _text(item)}
            expected = {"route": " / ".join(sorted(allowed))}
            reason_parts.append(
                f"实际给药途径为{_route_display_text(actual.get('route')) or '缺失'}，"
                f"不在推荐途径范围{_route_display_text(expected['route'])}内"
            )
        elif op == "frequency_not_allowed":
            regimen_allowed = _regimen_allowed_values(rx, patient, key="frequency", clinical_dictionaries=clinical_dictionaries)
            allowed = regimen_allowed or {_text(item) for item in args.get("allowed") or [] if _text(item)}
            expected = {"frequency": " / ".join(sorted(allowed))}
            reason_parts.append(f"实际频次为{actual.get('frequency') or '缺失'}，不在推荐频次范围{expected['frequency']}内")

    elif op == "administration_constraint_violation":
        rx = matched[0]
        actual = _rx_actual_summary(rx)
        constraints = _matching_administration_constraints(rx, clinical_dictionaries=clinical_dictionaries)
        assets.extend(_constraint_asset(item) for item in constraints)
        if constraints:
            constraint = constraints[0]
            violations: list[dict[str, str]] = []
            for item in constraints:
                item_violations = _administration_constraint_violations(rx, item)
                if item_violations:
                    constraint = item
                    violations = item_violations
                    break
            expected = {
                "route": _text(constraint.get("required_route")),
                "max_duration": _number_text(constraint.get("max_duration_days"), "天"),
                "diluents": " / ".join(_text(item) for item in constraint.get("diluents") or [] if _text(item)),
                "infusion_minutes": _range_text(constraint.get("min_infusion_minutes"), constraint.get("max_infusion_minutes"), "分钟"),
                "max_reconstitution_elapsed": _number_text(constraint.get("max_reconstituted_solution_hours"), "小时"),
                "violations": violations,
            }
            reason_parts.extend(_text(item.get("reason")) for item in violations if _text(item.get("reason")))
            if not reason_parts:
                reason_parts.append("注射给药字段与说明书约束不一致或超过约束")

    elif op in {"ddi_pair_in_catalog", "has_drug_pair"}:
        target_drugs = _ddi_target_drugs_from_condition(op, args)
        rx_ppi_canonicals = _rx_canonical_ppi_names(prescriptions, clinical_dictionaries=clinical_dictionaries)
        entries = _matching_ddi_entries(
            prescriptions,
            clinical_dictionaries=clinical_dictionaries,
            target_drugs=target_drugs or None,
            rx_ppi_canonicals=rx_ppi_canonicals,
        )
        # Sort applicable entries by severity (max first) so high/critical pairs surface first in actual + assets.
        entries.sort(key=lambda e: _ddi_severity_rank(e.get("severity")), reverse=True)
        assets.extend(_ddi_asset(item) for item in entries[:6])
        ppi_names = [name for name in sorted(rx_ppi_canonicals)] if rx_ppi_canonicals else [
            _normalized_name(rx, clinical_dictionaries=clinical_dictionaries)
            for rx in matched
            if _rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries) == "PPI"
        ]
        target_names = [
            _normalized_name(rx, clinical_dictionaries=clinical_dictionaries) or _raw_name(rx)
            for rx in matched
            if _rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries) != "PPI"
        ]
        primary_anchor = ppi_names[0] if ppi_names else ""
        pair_strings: list[str] = []
        for target in target_names:
            if not target:
                continue
            if primary_anchor:
                pair_strings.append(f"{primary_anchor} + {target}")
            else:
                pair_strings.append(target)
        if not pair_strings and ppi_names and target_names:
            pair_strings.append(" + ".join(filter(None, [primary_anchor, target_names[0]])))
        actual = {
            "drug_pair": "；".join(pair_strings) or " + ".join(
                _normalized_name(rx, clinical_dictionaries=clinical_dictionaries) for rx in matched
            ),
            "anchor_ppi": primary_anchor,
            "ppis_in_prescription": sorted(ppi_names),
            "ddi_targets": [
                {
                    "drug": _text(entry.get("drug")),
                    "severity": _text(entry.get("severity")),
                    "anchor_ppis": list(entry.get("anchor_ppis") or []),
                    "applies_class_wide": bool(entry.get("applies_class_wide")),
                }
                for entry in entries[:6]
            ],
        }
        if assets:
            asset_severities = [_text(asset.get("severity")) for asset in assets if _text(asset.get("severity"))]
            severity_max = max(asset_severities, key=_ddi_severity_rank, default="") if asset_severities else ""
            expected = {
                "management": "；".join(
                    _text(asset.get("management"))
                    for asset in assets
                    if _text(asset.get("management"))
                ),
                "mechanism": "；".join(
                    _text(asset.get("mechanism"))
                    for asset in assets
                    if _text(asset.get("mechanism"))
                ),
                "monitoring": "；".join(
                    _text(asset.get("monitoring"))
                    for asset in assets
                    if _text(asset.get("monitoring"))
                ),
                "severity": severity_max,
            }
            reason_parts.append("药物组合命中 PPI DDI 结构化目录")

    elif op == "hp_regimen_incomplete":
        asset = _hp_reference_asset(clinical_dictionaries)
        if asset:
            assets.append(asset)
        classes = [_rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries) for rx in prescriptions]
        antibiotic_names = {
            _normalized_name(rx, clinical_dictionaries=clinical_dictionaries)
            for rx in prescriptions
            if _rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries) == "antibiotic_hp"
        }
        actual = {
            "has_acid_suppressor": any(item in {"PPI", "P-CAB"} for item in classes),
            "has_bismuth": "bismuth" in classes,
            "hp_antibiotic_count": len(antibiotic_names),
        }
        expected = {"components": "PPI/P-CAB + 铋剂 + 两种 Hp 抗菌药"}
        reason_parts.append("Hp 根除适应证下，上传医嘱未构成完整根除方案")

    detail.update({
        "actual": actual,
        "expected": expected,
        "matched_assets": assets,
        "reason": "；".join(part for part in reason_parts if part),
    })
    return detail


def _rule_hit_context(
    rule: dict[str, Any],
    *,
    patient: dict[str, Any],
    prescriptions: list[dict[str, Any]],
    clinical_dictionaries: dict[str, Any],
) -> dict[str, Any]:
    condition_results = [
        _condition_detail(
            condition,
            patient=patient,
            prescriptions=prescriptions,
            clinical_dictionaries=clinical_dictionaries,
        )
        for condition in _rule_conditions(rule)
    ]
    matched_results = [item for item in condition_results if item.get("matched")]
    assets: list[dict[str, Any]] = []
    seen_assets: set[tuple[str, str]] = set()
    for result in matched_results:
        for asset in result.get("matched_assets") or []:
            if not isinstance(asset, dict):
                continue
            key = (_text(asset.get("asset_type")), _text(asset.get("asset_id")))
            if key in seen_assets:
                continue
            seen_assets.add(key)
            assets.append(asset)
    first = matched_results[0] if matched_results else {}
    violations = [
        {
            "op": _text(item.get("op")),
            "actual": item.get("actual") or {},
            "expected": item.get("expected") or {},
            "reason": item.get("reason") or "",
            "matched_prescription_ids": item.get("matched_prescription_ids") or [],
        }
        for item in matched_results
    ]
    reasons = [_text(item.get("reason")) for item in matched_results if _text(item.get("reason"))]
    # Merge actual/expected across all matched conditions so audit-only fields surfaced by
    # one condition (e.g., `indication_decisions` from missing_indication_tag) are not hidden
    # by an earlier guard condition (e.g., has_drug_class) becoming `first`. Later conditions
    # win for keys they explicitly set; absent keys keep the earlier value.
    merged_actual: dict[str, Any] = {}
    merged_expected: dict[str, Any] = {}
    for item in matched_results:
        if isinstance(item.get("actual"), dict):
            merged_actual.update(item["actual"])
        if isinstance(item.get("expected"), dict):
            merged_expected.update(item["expected"])
    expected_vs_actual = {
        "actual": merged_actual or first.get("actual") or {},
        "expected": merged_expected or first.get("expected") or {},
        "reason": "；".join(reasons),
        "violations": violations,
    }
    reason = _text(expected_vs_actual.get("reason"))
    rule_name = _text(rule.get("rule_name")) or _text(rule.get("rule_id"))
    return {
        "condition_results": condition_results,
        "matched_assets": assets,
        "expected_vs_actual": expected_vs_actual,
        "trigger_explanation": f"{rule_name}：{reason}" if reason else f"{rule_name}：命中确定性规则",
    }


def _condition_match(
    condition: dict[str, Any],
    *,
    patient: dict[str, Any],
    prescriptions: list[dict[str, Any]],
    clinical_dictionaries: dict[str, Any],
) -> list[dict[str, Any]]:
    gaps = _condition_terminology_gaps(condition, prescriptions, clinical_dictionaries)
    if gaps:
        excluded = {(gap["prescription_id"], gap["source_row_idx"]) for gap in gaps}
        prescriptions = [rx for rx in prescriptions
                         if (rx.get("prescription_id"), rx.get("source_row_idx")) not in excluded]
    op = _text(condition.get("op"))
    args = condition.get("args") if isinstance(condition.get("args"), dict) else {}
    if op == "has_drug_class":
        return _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class")},
            clinical_dictionaries=clinical_dictionaries,
        )[:1]
    if op == "count_drug_class_at_least":
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class")},
            clinical_dictionaries=clinical_dictionaries,
        )
        try:
            minimum = int(args.get("min_count") or 1)
        except (TypeError, ValueError):
            minimum = 1
        return selected if len(selected) >= minimum else []
    if op == "has_drug_pair":
        left = args.get("left") if isinstance(args.get("left"), dict) else {}
        right = args.get("right") if isinstance(args.get("right"), dict) else {}
        left_items = _select_rx(prescriptions, left, clinical_dictionaries=clinical_dictionaries)
        right_items = _select_rx(prescriptions, right, clinical_dictionaries=clinical_dictionaries)
        if not left_items or not right_items:
            return []
        return _merge_rx_items(left_items[:1] + right_items[:1])
    if op == "missing_indication_tag":
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class") or "PPI"},
            clinical_dictionaries=clinical_dictionaries,
        )
        return selected if selected and not _patient_supporting_indication_tags(patient) else []
    if op == "dose_outside_range":
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class") or "PPI"},
            clinical_dictionaries=clinical_dictionaries,
        )
        matched: list[dict[str, Any]] = []
        for rx in selected:
            normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
            dose = normalized.get("dose_value")
            if not isinstance(dose, (int, float)):
                if args.get("missing_is_outside") is True:
                    matched.append(rx)
                continue
            min_value, max_value = _dose_limits_for_rx(
                rx,
                patient=patient,
                args=args,
                clinical_dictionaries=clinical_dictionaries,
            )
            if (isinstance(min_value, (int, float)) and dose < min_value) or (
                isinstance(max_value, (int, float)) and dose > max_value
            ):
                matched.append(rx)
        return matched
    if op == "daily_dose_outside_range":
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class") or "PPI"},
            clinical_dictionaries=clinical_dictionaries,
        )
        matched = []
        for rx in selected:
            normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
            dose = normalized.get("dose_value")
            multiplier = _patient_frequency_multiplier(rx)
            if not isinstance(dose, (int, float)) or not isinstance(multiplier, (int, float)):
                continue
            min_value, max_value = _regimen_daily_dose_limits_for_rx(
                rx,
                patient,
                clinical_dictionaries=clinical_dictionaries,
            )
            daily_dose = float(dose) * float(multiplier)
            if (isinstance(min_value, (int, float)) and daily_dose < min_value) or (
                isinstance(max_value, (int, float)) and daily_dose > max_value
            ):
                matched.append(rx)
        return matched
    if op == "administration_constraint_violation":
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class") or "PPI"},
            clinical_dictionaries=clinical_dictionaries,
        )
        matched = []
        for rx in selected:
            constraints = _matching_administration_constraints(rx, clinical_dictionaries=clinical_dictionaries)
            if not constraints:
                continue
            for constraint in constraints:
                if _administration_constraint_violations(rx, constraint):
                    matched.append(rx)
                    break
        return matched
    if op == "hp_regimen_incomplete":
        if "hp_eradication" not in {_text(item) for item in patient.get("indication_tags") or [] if _text(item)}:
            return []
        acid_suppressors = [
            rx for rx in prescriptions
            if _rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries) in {"PPI", "P-CAB"}
        ]
        bismuth_items = [
            rx for rx in prescriptions
            if _rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries) == "bismuth"
        ]
        antibiotic_items = [
            rx for rx in prescriptions
            if _rx_drug_class(rx, clinical_dictionaries=clinical_dictionaries) == "antibiotic_hp"
        ]
        antibiotic_names = {
            _normalized_name(rx, clinical_dictionaries=clinical_dictionaries)
            for rx in antibiotic_items
        }
        if acid_suppressors and (not bismuth_items or len(antibiotic_names) < 2):
            return _merge_rx_items(acid_suppressors[:1] + bismuth_items[:1] + antibiotic_items[:2])
        if not acid_suppressors and (bismuth_items or antibiotic_items):
            return _merge_rx_items(bismuth_items[:1] + antibiotic_items[:2])
        return []
    if op == "route_not_allowed":
        allowed = {_text(item) for item in args.get("allowed") or [] if _text(item)}
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class") or "PPI"},
            clinical_dictionaries=clinical_dictionaries,
        )
        matched: list[dict[str, Any]] = []
        for rx in selected:
            regimen_allowed = _regimen_allowed_values(
                rx,
                patient,
                key="route",
                clinical_dictionaries=clinical_dictionaries,
            )
            route_allowed = regimen_allowed or allowed
            if route_allowed and _normalized_value(rx, "route_normalized") not in route_allowed:
                matched.append(rx)
        return matched
    if op == "frequency_not_allowed":
        allowed = {_text(item) for item in args.get("allowed") or [] if _text(item)}
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class") or "PPI"},
            clinical_dictionaries=clinical_dictionaries,
        )
        matched: list[dict[str, Any]] = []
        for rx in selected:
            regimen_allowed = _regimen_allowed_values(
                rx,
                patient,
                key="frequency",
                clinical_dictionaries=clinical_dictionaries,
            )
            frequency_allowed = regimen_allowed or allowed
            if frequency_allowed and _normalized_value(rx, "frequency_normalized") not in frequency_allowed:
                matched.append(rx)
        return matched
    if op == "duration_outside_range":
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class") or "PPI"},
            clinical_dictionaries=clinical_dictionaries,
        )
        matched = []
        for rx in selected:
            normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
            duration = normalized.get("duration_days")
            if not isinstance(duration, (int, float)):
                if args.get("missing_is_outside") is True:
                    matched.append(rx)
                continue
            min_days, max_days = _regimen_duration_limits_for_rx(
                rx,
                patient,
                clinical_dictionaries=clinical_dictionaries,
                allow_route_mismatch_fallback=True,
            )
            if (isinstance(min_days, (int, float)) and duration < min_days) or (
                isinstance(max_days, (int, float)) and duration > max_days
            ):
                matched.append(rx)
        return matched
    if op == "special_population_flag":
        if not bool(patient.get("special_population_or_organ_dysfunction_present")):
            return []
        selector = {"drug_class": args.get("drug_class")} if args.get("drug_class") else {}
        selected = _select_rx(prescriptions, selector, clinical_dictionaries=clinical_dictionaries)
        return selected[:1]
    if op == "ddi_pair_in_catalog":
        anchor_class = _text(args.get("anchor_drug_class") or "PPI")
        anchor_items = _select_rx(
            prescriptions,
            {"drug_class": anchor_class},
            clinical_dictionaries=clinical_dictionaries,
        )
        target_drugs = {_text(item) for item in args.get("interacting_drugs") or [] if _text(item)}
        rx_ppi_canonicals = _rx_canonical_ppi_names(prescriptions, clinical_dictionaries=clinical_dictionaries)
        applicable_entries = _matching_ddi_entries(
            prescriptions,
            clinical_dictionaries=clinical_dictionaries,
            target_drugs=target_drugs or None,
            rx_ppi_canonicals=rx_ppi_canonicals,
        )
        if not anchor_items or not applicable_entries:
            return []
        # Collect all prescription items that match at least one applicable catalog entry's aliases.
        target_items: list[dict[str, Any]] = []
        seen_ids: set[int] = set()
        for entry in applicable_entries:
            drug = _text(entry.get("drug"))
            entry_aliases = [drug, *list(entry.get("aliases") or [])]
            for rx in prescriptions:
                if id(rx) in seen_ids:
                    continue
                if _rx_matches_alias(rx, entry_aliases, clinical_dictionaries=clinical_dictionaries):
                    seen_ids.add(id(rx))
                    target_items.append(rx)
        if not target_items:
            return []
        return _merge_rx_items(anchor_items[:1] + target_items)
    return []


def _evaluate_rule(
    rule: dict[str, Any],
    *,
    patient: dict[str, Any],
    prescriptions: list[dict[str, Any]],
    clinical_dictionaries: dict[str, Any],
) -> list[dict[str, Any]]:
    evaluation = _rule_evaluation(rule)
    if evaluation is None or rule.get("runtime_enabled") is False or rule.get("emits_finding") is False:
        return []
    conditions = _rule_conditions(rule)
    if not conditions:
        return []
    logic = _text(evaluation.get("logic") or "all")
    matched_by_condition = [
        _condition_match(
            condition,
            patient=patient,
            prescriptions=prescriptions,
            clinical_dictionaries=clinical_dictionaries,
        )
        for condition in conditions
    ]
    if logic == "all" and all(matched_by_condition):
        return _merge_rx_items([rx for items in matched_by_condition for rx in items])
    if logic == "any":
        matched = [rx for items in matched_by_condition for rx in items]
        return _merge_rx_items(matched) if matched else []
    return []


def _rule_evidence_fields(rule: dict[str, Any]) -> list[str]:
    fields = rule.get("evidence_fields")
    if isinstance(fields, list) and all(_text(item) for item in fields):
        return [_text(item) for item in fields]
    return ["medications.raw_name", "diagnoses"]


def run_ppi_rule_engine(state: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    asset_source = _asset_rule_source_from_state(state)
    if asset_source is not None:
        rules = {
            str(rule_id): dict(rule)
            for rule_id, rule in asset_source["rules"].items()
            if isinstance(rule, dict)
        }
        clinical_dictionaries = asset_source["dictionaries"]
        if _has_ppi_dsl_rule_overrides(state):
            _append_asset_mode_warning(state, "asset_mode_ignored_dsl_overrides")
        if _has_ppi_authoring_overrides(state):
            _append_asset_mode_warning(state, "asset_mode_ignored_authoring_overrides")
    else:
        rules = _state_rule_specs(state)
        clinical_dictionaries = _clinical_dictionaries_from_state(state)
    validate_rule_pack_operator_specs(rules)
    product_id = _text(state.get("product_id")) or PRODUCT_ID
    patients = _as_records(state.get("table_patient_facts") or [])
    findings: list[dict[str, Any]] = []
    for patient in patients:
        prescriptions = _as_records(patient.get("prescriptions") or [])
        patient["not_judged"] = []
        for rule_id in sorted(rules):
            rule = rules[rule_id]
            if _rule_evaluation(rule) is not None and rule.get("runtime_enabled") is not False and rule.get("emits_finding") is not False:
                for condition in _rule_conditions(rule):
                    patient["not_judged"].extend(
                        {"rule_id": rule_id, **gap}
                        for gap in _condition_terminology_gaps(condition, prescriptions, clinical_dictionaries)
                    )
            involved = _evaluate_rule(
                rule,
                patient=patient,
                prescriptions=prescriptions,
                clinical_dictionaries=clinical_dictionaries,
            )
            if not involved:
                continue
            hit_context = _rule_hit_context(
                rule,
                patient=patient,
                prescriptions=prescriptions,
                clinical_dictionaries=clinical_dictionaries,
            )
            finding = _finding(
                patient=patient,
                rule=rule,
                rule_group=_text(rule.get("rule_group")) or RULE_GROUP_BY_DIMENSION.get(_text(rule.get("dimension")), _text(rule.get("dimension"))),
                involved_rx=involved,
                focus_terms=[_text(item) for item in rule.get("focus_terms") or [] if _text(item)],
                fields=_rule_evidence_fields(rule),
                suffix=_text(rule.get("finding_suffix") or rule_id),
                clinical_dictionaries=clinical_dictionaries,
                condition_results=hit_context["condition_results"],
                expected_vs_actual=hit_context["expected_vs_actual"],
                trigger_explanation=hit_context["trigger_explanation"],
                matched_assets=hit_context["matched_assets"],
                product_id=product_id,
            )
            if finding:
                if asset_source is not None:
                    finding.setdefault("_evidence_candidates", []).extend(
                        evidence_candidates_from_rule_source_refs(rule, asset_source)
                    )
                findings.append(finding)
                _mark_triggered(patient, finding)

        patient["insufficient_facts"] = sorted(set(patient.get("insufficient_facts") or []) |
                                               {gap["field"] for gap in patient["not_judged"]})

    summary = {
        "schema_version": "per_patient_summary_v1",
        "patient_count": len(patients),
        "finding_count": len(findings),
        "patients": [
            {
                "patient_key": _text(patient.get("patient_key") or patient.get("patient_id")),
                "rule_hit_count": sum(
                    1 for finding in findings if finding.get("patient_id") == (patient.get("patient_id") or patient.get("patient_key"))
                ),
                "summary_status": "insufficient_info" if patient.get("insufficient_facts") else "deterministic_screened",
                "insufficient_facts": patient.get("insufficient_facts") or [],
                "not_judged": patient.get("not_judged") or [],
                "indication_tags": [_text(item) for item in patient.get("indication_tags") or [] if _text(item)],
                # Internal audit-only payload — explains WHY each indication tag was added or
                # withheld (including negative_blocked boundaries surfaced by the guideline).
                # Not exposed via the external record_findings projection unless callers opt in.
                "indication_decisions": [
                    decision
                    for decision in (patient.get("indication_decisions") or [])
                    if isinstance(decision, dict)
                ],
            }
            for patient in patients
        ],
    }
    return findings, summary
