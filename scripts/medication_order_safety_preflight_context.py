#!/usr/bin/env python3
"""Shared sanitized preflight context helpers for Medication Order Safety v0."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from scripts.measure_pharmacy_l1_v0_proxy import UNKNOWN_VALUES

MANUAL_CONTEXT_ALLOWED_KEYS = {"manual_weight_kg"}


def has_known_value(value: Any) -> bool:
    return str(value or "").strip().lower() not in UNKNOWN_VALUES


def validated_manual_weight_kg(value: float | int | str | None) -> float | None:
    if value is None:
        return None
    try:
        weight = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("--manual-weight-kg must be a positive number") from exc
    if weight <= 0 or weight >= 1000:
        raise ValueError("--manual-weight-kg must be greater than 0 and less than 1000")
    return weight


def manual_renal_context(manual_weight_kg: float | int | str | None) -> dict[str, Any]:
    manual_weight = validated_manual_weight_kg(manual_weight_kg)
    return {
        "schema_version": "manual_renal_context/v1",
        "manual_weight_provided": manual_weight is not None,
        "manual_weight_value_omitted": True,
        "applied_to_pilot_preflight_only": manual_weight is not None,
        "not_persisted": True,
        "does_not_change_extracted_patient_facts": True,
    }


def load_manual_context_sidecar(path: Path | str | None) -> float | None:
    if path is None:
        return None
    sidecar_path = Path(path)
    value = json.loads(sidecar_path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("--manual-context-json must contain a JSON object")
    extra_keys = sorted(str(key) for key in value if str(key) not in MANUAL_CONTEXT_ALLOWED_KEYS)
    if extra_keys:
        raise ValueError("--manual-context-json may only contain manual_weight_kg")
    return validated_manual_weight_kg(value.get("manual_weight_kg"))


def resolve_manual_weight_kg(
    *,
    manual_weight_kg: float | int | str | None = None,
    manual_context_json: Path | str | None = None,
) -> float | None:
    if manual_weight_kg is not None and manual_context_json is not None:
        raise ValueError("Use either --manual-weight-kg or --manual-context-json, not both")
    cli_weight = validated_manual_weight_kg(manual_weight_kg)
    sidecar_weight = load_manual_context_sidecar(manual_context_json)
    return cli_weight if cli_weight is not None else sidecar_weight


def patient_facts_with_manual_weight(patient_facts: dict[str, Any], manual_weight_kg: float | None) -> dict[str, Any]:
    if manual_weight_kg is None or not patient_facts:
        return patient_facts
    effective = copy.deepcopy(patient_facts)
    pharmacy_core = effective.setdefault("pharmacy_core", {})
    if not isinstance(pharmacy_core, dict):
        effective["pharmacy_core"] = {}
        pharmacy_core = effective["pharmacy_core"]
    patient_basics = pharmacy_core.setdefault("patient_basics", {})
    if not isinstance(patient_basics, dict):
        pharmacy_core["patient_basics"] = {}
        patient_basics = pharmacy_core["patient_basics"]
    patient_basics["weight_kg"] = manual_weight_kg

    missingness = pharmacy_core.get("missingness")
    if isinstance(missingness, list):
        filtered_missingness: list[Any] = []
        for item in missingness:
            if isinstance(item, dict) and str(item.get("key") or "").strip() == "missing_weight":
                continue
            if isinstance(item, str) and item.strip() == "missing_weight":
                continue
            filtered_missingness.append(item)
        pharmacy_core["missingness"] = filtered_missingness
    return effective
