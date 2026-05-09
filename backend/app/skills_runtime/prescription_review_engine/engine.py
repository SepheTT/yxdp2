from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.skills_runtime.prescription_review_engine.facts import (
    canonical_drug_name,
    drug_class,
)

REVIEW_TYPE = "ppi_medication_review"
PRODUCT_ID = "clinical_table_batch_review"

RULE_GROUP_BY_DIMENSION = {
    "duplicate_medication": "duplicate_medication",
    "ddi": "ddi_pair_hit",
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


def _rx_drug_class(rx: dict[str, Any]) -> str:
    normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
    return _text(normalized.get("drug_class_normalized")) or drug_class(_raw_name(rx))


def _raw_name(rx: dict[str, Any]) -> str:
    raw = rx.get("raw_columns") if isinstance(rx.get("raw_columns"), dict) else {}
    return _text(raw.get("raw_name") or rx.get("raw_name"))


def _normalized_name(rx: dict[str, Any]) -> str:
    normalized = rx.get("normalized") if isinstance(rx.get("normalized"), dict) else {}
    return _text(normalized.get("drug_name_normalized")) or canonical_drug_name(_raw_name(rx))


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
        "risk_level": _severity(rule),
        "severity": _severity(rule),
        "title": f"rule_id={rule_id} 触发",
        "trigger_description": f"rule_id={rule_id} 触发",
        "reasoning_path": "deterministic_table_rule_screening",
        "recommendation": None,
        "confidence_score": 1.0,
        "target_medication": ", ".join(_normalized_name(rx) for rx in involved_rx if _normalized_name(rx))[:120],
        "focus_terms": focus_terms + [rule_id, _text(rule.get("rule_name"))],
        "evidence_queries": [rule_id, _text(rule.get("rule_name")), *_as_query_terms(focus_terms)],
        "trigger_conditions": [
            {"rule_ref": rule_id, "check": "deterministic_table_rule_hit"},
        ],
        "involved_prescription_ids": prescription_ids,
        "involved_source_rows": source_rows,
        "_evidence_candidates": candidates,
        "payload": {
            "product_id": PRODUCT_ID,
            "rule_dimension": _text(rule.get("dimension")),
            "needs_pharmacist_review": True,
        },
    }


def _as_query_terms(values: list[str]) -> list[str]:
    return [_text(value) for value in values if _text(value)]


def _is_clopidogrel(rx: dict[str, Any]) -> bool:
    text = _lower(f"{_raw_name(rx)} {_normalized_name(rx)}")
    return "氯吡格雷" in text or "clopidogrel" in text


def _is_omeprazole_or_esomeprazole(rx: dict[str, Any]) -> bool:
    text = _lower(f"{_raw_name(rx)} {_normalized_name(rx)}")
    return any(token in text for token in ["奥美拉唑", "艾司奥美拉唑", "埃索美拉唑", "omeprazole", "esomeprazole"])


def _is_watchlist(rx: dict[str, Any]) -> bool:
    text = _lower(f"{_raw_name(rx)} {_normalized_name(rx)}")
    return any(token in text for token in ["华法林", "warfarin", "地高辛", "digoxin"])


def _mark_triggered(patient: dict[str, Any], finding: dict[str, Any]) -> None:
    finding_id = _text(finding.get("finding_id"))
    ids = set(finding.get("involved_prescription_ids") or [])
    for rx in _as_records(patient.get("prescriptions") or []):
        if _text(rx.get("prescription_id")) in ids:
            rx.setdefault("triggered_rule_finding_ids", []).append(finding_id)


def run_ppi_rule_engine(state: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    rules = _state_rule_specs(state)
    patients = _as_records(state.get("table_patient_facts") or [])
    findings: list[dict[str, Any]] = []
    for patient in patients:
        prescriptions = _as_records(patient.get("prescriptions") or [])
        acid_suppressants = [rx for rx in prescriptions if _rx_drug_class(rx) in {"PPI", "P-CAB"}]
        ppis = [rx for rx in prescriptions if _rx_drug_class(rx) == "PPI"]
        pcabs = [rx for rx in prescriptions if _rx_drug_class(rx) == "P-CAB"]
        if len(ppis) >= 2 or (ppis and pcabs):
            finding = _finding(
                patient=patient,
                rule=rules.get("ppi_duplicate_ppi_or_pcab_v1", {"rule_id": "ppi_duplicate_ppi_or_pcab_v1"}),
                rule_group="duplicate_medication",
                involved_rx=acid_suppressants,
                focus_terms=["PPI", "P-CAB", "duplicate acid suppression"],
                fields=["medications.raw_name", "medications.dose", "medications.frequency"],
                suffix="duplicate",
            )
            if finding:
                findings.append(finding)
                _mark_triggered(patient, finding)

        clopidogrels = [rx for rx in prescriptions if _is_clopidogrel(rx)]
        omeprazoles = [rx for rx in prescriptions if _is_omeprazole_or_esomeprazole(rx)]
        if clopidogrels and omeprazoles:
            involved = clopidogrels[:1] + omeprazoles[:1]
            finding = _finding(
                patient=patient,
                rule=rules.get("ppi_omeprazole_clopidogrel_ddi_v1", {"rule_id": "ppi_omeprazole_clopidogrel_ddi_v1"}),
                rule_group="ddi_pair_hit",
                involved_rx=involved,
                focus_terms=["clopidogrel", "omeprazole", "PPI DDI"],
                fields=["medications.raw_name", "diagnoses"],
                suffix="clopidogrel_omeprazole",
            )
            if finding:
                findings.append(finding)
                _mark_triggered(patient, finding)

        watchlist = [rx for rx in prescriptions if _is_watchlist(rx)]
        if ppis and watchlist:
            involved = ppis[:1] + watchlist[:1]
            finding = _finding(
                patient=patient,
                rule=rules.get("ppi_high_risk_ddi_watchlist_v1", {"rule_id": "ppi_high_risk_ddi_watchlist_v1"}),
                rule_group="ddi_pair_hit",
                involved_rx=involved,
                focus_terms=["PPI", "interaction watchlist"],
                fields=["medications.raw_name", "diagnoses"],
                suffix="watchlist",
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
