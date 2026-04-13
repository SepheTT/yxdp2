"""Validate compiled reasoning_schema structure."""
from __future__ import annotations

_VALID_FACT_ROOTS = {"patient_facts", "clinical_facts"}

_KNOWN_SEMANTIC_ROLES = frozenset({
    "orders", "daily_progress_note", "medication_adjustment",
    "discharge_summary", "nursing_note", "stroke_assessment",
    "imaging_report", "consultation_note", "adverse_event_summary",
    "lab_report", "diagnostic_report", "admission_record",
    "attending_round_note",
})


def validate_compiled_schema(schema: dict) -> list[str]:
    """Validate a compiled reasoning_schema. Returns list of error messages."""
    errors: list[str] = []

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

        # Validate fact_selectors roots
        for sel in (unit.get("fact_selectors") or []):
            path = sel.get("path", "")
            root = path.split(".")[0] if path else ""
            if root not in _VALID_FACT_ROOTS:
                errors.append(f"unit '{uid}': invalid fact root '{root}' in path '{path}'")

    return errors
