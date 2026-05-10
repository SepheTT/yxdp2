from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.skills_runtime.prescription_review_engine.facts import (
    canonical_drug_name,
    drug_class,
    load_builtin_clinical_dictionaries,
)

REVIEW_TYPE = "ppi_medication_review"
PRODUCT_ID = "clinical_table_batch_review"

RULE_GROUP_BY_DIMENSION = {
    "indication": "indication_missing",
    "drug_selection": "drug_selection_review",
    "duplicate_medication": "duplicate_medication",
    "dose_route_frequency": "dose_out_of_range",
    "ddi": "ddi_pair_hit",
}
ALLOWED_RULE_OPS = frozenset({
    "has_drug_class",
    "count_drug_class_at_least",
    "has_drug_pair",
    "missing_indication_tag",
    "dose_outside_range",
    "route_not_allowed",
    "frequency_not_allowed",
    "special_population_flag",
    "ddi_pair_in_catalog",
})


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
) -> dict[str, Any] | None:
    candidates = _cell_candidates(involved_rx, fields)
    if not candidates:
        return None
    rule_id = _text(rule.get("rule_id"))
    patient_id = _text(patient.get("patient_id") or patient.get("patient_key"))
    finding_id = f"{_safe_id(patient_id)}::{_safe_id(rule_id)}::{_safe_id(suffix)}"
    source_rows = [_source_row(rx) for rx in involved_rx if _source_row(rx) > 0]
    prescription_ids = [_text(rx.get("prescription_id")) for rx in involved_rx if _text(rx.get("prescription_id"))]
    return {
        "finding_id": finding_id,
        "finding_type": "issue",
        "review_type": REVIEW_TYPE,
        "patient_id": patient_id,
        "rule_id": rule_id,
        "rule_ref": rule_id,
        "source_rule_ref": rule_id,
        "_rule_refs": [rule_id],
        "rule_group": rule_group,
        "dimension": _text(rule.get("dimension")),
        "risk_level": _severity(rule),
        "severity": _severity(rule),
        "title": f"rule_id={rule_id} 触发",
        "trigger_description": f"rule_id={rule_id} 触发",
        "reasoning_path": "deterministic_table_rule_screening",
        "recommendation": None,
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
        "_evidence_candidates": candidates,
        "payload": {
            "product_id": PRODUCT_ID,
            "rule_dimension": _text(rule.get("dimension")),
            "needs_pharmacist_review": True,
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


def _dose_limits_for_rx(
    rx: dict[str, Any],
    *,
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


def _condition_match(
    condition: dict[str, Any],
    *,
    patient: dict[str, Any],
    prescriptions: list[dict[str, Any]],
    clinical_dictionaries: dict[str, Any],
) -> list[dict[str, Any]]:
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
        return selected if selected and not (patient.get("indication_tags") or []) else []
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
                args=args,
                clinical_dictionaries=clinical_dictionaries,
            )
            if (isinstance(min_value, (int, float)) and dose < min_value) or (
                isinstance(max_value, (int, float)) and dose > max_value
            ):
                matched.append(rx)
        return matched
    if op == "route_not_allowed":
        allowed = {_text(item) for item in args.get("allowed") or [] if _text(item)}
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class") or "PPI"},
            clinical_dictionaries=clinical_dictionaries,
        )
        return [
            rx for rx in selected
            if _normalized_value(rx, "route_normalized") not in allowed
        ] if allowed else []
    if op == "frequency_not_allowed":
        allowed = {_text(item) for item in args.get("allowed") or [] if _text(item)}
        selected = _select_rx(
            prescriptions,
            {"drug_class": args.get("drug_class") or "PPI"},
            clinical_dictionaries=clinical_dictionaries,
        )
        return [
            rx for rx in selected
            if _normalized_value(rx, "frequency_normalized") not in allowed
        ] if allowed else []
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
        aliases = _ddi_aliases_for_drugs(clinical_dictionaries, target_drugs)
        target_items = [
            rx for rx in prescriptions
            if _rx_matches_alias(rx, aliases, clinical_dictionaries=clinical_dictionaries)
        ]
        if not anchor_items or not target_items:
            return []
        return _merge_rx_items(anchor_items[:1] + target_items[:1])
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
    rules = _state_rule_specs(state)
    validate_rule_pack_operator_specs(rules)
    clinical_dictionaries = _clinical_dictionaries_from_state(state)
    patients = _as_records(state.get("table_patient_facts") or [])
    findings: list[dict[str, Any]] = []
    for patient in patients:
        prescriptions = _as_records(patient.get("prescriptions") or [])
        for rule_id in sorted(rules):
            rule = rules[rule_id]
            involved = _evaluate_rule(
                rule,
                patient=patient,
                prescriptions=prescriptions,
                clinical_dictionaries=clinical_dictionaries,
            )
            if not involved:
                continue
            finding = _finding(
                patient=patient,
                rule=rule,
                rule_group=_text(rule.get("rule_group")) or RULE_GROUP_BY_DIMENSION.get(_text(rule.get("dimension")), _text(rule.get("dimension"))),
                involved_rx=involved,
                focus_terms=[_text(item) for item in rule.get("focus_terms") or [] if _text(item)],
                fields=_rule_evidence_fields(rule),
                suffix=_text(rule.get("finding_suffix") or rule_id),
                clinical_dictionaries=clinical_dictionaries,
            )
            if finding:
                findings.append(finding)
                _mark_triggered(patient, finding)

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
                "summary_status": "deterministic_screened",
            }
            for patient in patients
        ],
    }
    return findings, summary
