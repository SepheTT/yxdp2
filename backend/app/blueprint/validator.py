"""Validate compiled reasoning_schema structure.

Source of truth:
- `_KNOWN_SEMANTIC_ROLES`: the full union of semantic_roles declared in the
  active section preset(s). Currently mirrors `inpatient_cn_base_v1.json`.
- `_VALID_FACT_PATHS`: the full set of dotted paths the runtime extractor
  actually puts on state.patient_facts / clinical_decision_facts.

Drift between these sets and the real preset / extractor is caught by
`tests/unit/test_blueprint_compiler.py::TestMappingConsistency`.
"""
from __future__ import annotations

from collections.abc import Iterable

PHARMACY_L1_CORE_V0_CONTRACT_ID = "pharmacy_l1_core_v0_contract"

# Mirrors chart_platform/presets/sections/inpatient_cn_base_v1.json
_KNOWN_SEMANTIC_ROLES = frozenset({
    "cover_sheet", "administrative_summary",
    "admission_record", "history_and_physical",
    "initial_progress_note",
    "daily_progress_note",
    "attending_round_note",
    "discharge_summary",
    "procedure_note",
    "consent_form",
    "diagnostic_report",
    "identity_confirmation",
    "nursing_note",
    "orders",
})

# patient_facts keys produced by extract_patient_facts
_PATIENT_FACTS_KEYS = frozenset({
    "diagnoses", "medications", "medication_changes", "adverse_events",
    "lab_results", "vitals", "procedures", "course_events",
    "allergies", "comorbidities", "chief_complaint",
    "discharge_medications", "followup_plan",
    # Derived tail-of-extraction key, see extract_patient_facts.py end of node.
    "medication_timeline",
    "clinical_flags",
})

# clinical_facts.clinical_typing.* keys produced by _build_clinical_typing
_CLINICAL_TYPING_KEYS = frozenset({
    "primary_problem_tags", "acute_flags", "therapy_context",
    "stroke_type", "af_present", "gi_bleeding_event", "infection_event",
})

# Top-level clinical_decision_facts keys (besides clinical_typing.*)
_CLINICAL_FACTS_TOP_KEYS = frozenset({
    "clinical_typing", "missing_critical_info",
})


def _normalize_contract_ids(active_contract_ids: Iterable[str] | str | None = None) -> frozenset[str]:
    if active_contract_ids is None:
        return frozenset()
    if isinstance(active_contract_ids, str):
        return frozenset({active_contract_ids.strip()} if active_contract_ids.strip() else set())
    return frozenset(str(item or "").strip() for item in active_contract_ids if str(item or "").strip())


def _is_pharmacy_core_path(parts: list[str], active_contract_ids: frozenset[str]) -> bool:
    return (
        len(parts) >= 3
        and parts[0] == "patient_facts"
        and parts[1] == "pharmacy_core"
        and PHARMACY_L1_CORE_V0_CONTRACT_ID in active_contract_ids
    )


def _is_valid_fact_path(path: str, *, active_contract_ids: Iterable[str] | str | None = None) -> bool:
    if not path:
        return False
    parts = path.split(".")
    if not parts:
        return False
    contract_ids = _normalize_contract_ids(active_contract_ids)
    if _is_pharmacy_core_path(parts, contract_ids):
        return True
    root = parts[0]
    if root == "patient_facts":
        # Any path under a known patient_facts key is accepted — nested shapes
        # (e.g. medications[i].drug_name) are structured data, we only gate on
        # the top-level key to avoid schema-micromanagement.
        return len(parts) >= 2 and parts[1] in _PATIENT_FACTS_KEYS
    if root == "clinical_facts":
        if len(parts) < 2 or parts[1] not in _CLINICAL_FACTS_TOP_KEYS:
            return False
        if parts[1] == "clinical_typing":
            # clinical_facts.clinical_typing.<key>
            return len(parts) == 2 or (len(parts) >= 3 and parts[2] in _CLINICAL_TYPING_KEYS)
        return True
    return False


def is_valid_fact_path(path: str, *, active_contract_ids: Iterable[str] | str | None = None) -> bool:
    """Return whether a runtime fact selector path is recognized."""
    return _is_valid_fact_path(path, active_contract_ids=active_contract_ids)


def validate_compiled_schema(
    schema: dict,
    *,
    active_contract_ids: Iterable[str] | str | None = None,
) -> list[str]:
    """Validate a compiled reasoning_schema. Returns list of error messages."""
    errors: list[str] = []
    contract_ids = _normalize_contract_ids(active_contract_ids)

    units = schema.get("reasoning_units")
    if not units or not isinstance(units, list):
        errors.append("reasoning_schema must have a non-empty 'reasoning_units' list")
        return errors

    seen_ids: set[str] = set()
    for idx, unit in enumerate(units):
        uid = unit.get("unit_id", "")
        if not uid:
            errors.append(f"unit[{idx}] is missing 'unit_id'")
        elif uid in seen_ids:
            errors.append(f"duplicate unit_id: '{uid}'")
        seen_ids.add(uid)

        if not unit.get("unit_name"):
            errors.append(f"unit[{idx}] ('{uid}') is missing 'unit_name'")

        cps = unit.get("checkpoints")
        if not cps or not isinstance(cps, list):
            errors.append(f"unit '{uid}' must have at least one checkpoint")

        # Validate section_selectors roles
        for sel in (unit.get("section_selectors") or []):
            for role in (sel.get("values") or []):
                if role not in _KNOWN_SEMANTIC_ROLES:
                    errors.append(f"unit '{uid}': unknown semantic_role '{role}'")

        # Validate fact_selectors full paths
        for sel in (unit.get("fact_selectors") or []):
            path = sel.get("path", "")
            if not _is_valid_fact_path(path, active_contract_ids=contract_ids):
                errors.append(f"unit '{uid}': unknown fact path '{path}'")

    return errors
