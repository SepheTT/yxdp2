from __future__ import annotations

from typing import Any


_HARD_THRESHOLDS: dict[str, int] = {
    "stroke_medication_review": 8,
    "pneumonia_medication_review": 5,
}


def _to_float(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def validate_compiled_skill(
    dsl: dict[str, Any],
    review_type: str = "",
    execution_profile: str = "medical_strict",
) -> tuple[str, list[str]]:
    rules = dsl.get("rules", [])

    # General skills with general_skill marker: empty rules are valid
    if execution_profile == "general_flexible":
        compile_meta = dsl.get("compile_meta") if isinstance(dsl.get("compile_meta"), dict) else {}
        if compile_meta.get("general_skill"):
            return "pass", []

    if not isinstance(rules, list):
        return "error", ["rules must be an array"]
    if not rules:
        return "error", ["validation_error_decision_count: no rules provided"]

    errors: list[str] = []
    warnings: list[str] = []

    decision_count = sum(
        1
        for rule in rules
        if rule.get("rule_type") != "info_check" and rule.get("emits_finding") is not False
    )
    if decision_count < 3:
        errors.append(f"validation_error_decision_count: decision_rule_count={decision_count} < 3")

    threshold = _HARD_THRESHOLDS.get(str(review_type or "").strip())
    if threshold is not None and decision_count < threshold:
        errors.append(
            f"validation_error_decision_count: decision_rule_count={decision_count} < {threshold} for {review_type}"
        )

    placeholder_count = 0
    for rule in rules:
        check = str(rule.get("check") or rule.get("checkpoint") or "").strip().lower()
        if check == "md_import_rule":
            placeholder_count += 1
    if placeholder_count == len(rules):
        errors.append("validation_error_placeholder: all rules are md_import_rule placeholders")
    elif len(rules) > 0 and placeholder_count / len(rules) > 0.3:
        ratio = placeholder_count / len(rules)
        errors.append(f"validation_error_placeholder: placeholder_ratio={ratio:.3f} > 0.300")

    compile_meta = dsl.get("compile_meta") if isinstance(dsl.get("compile_meta"), dict) else {}
    merge_coverage = _to_float(compile_meta.get("merge_coverage"))
    if merge_coverage is not None:
        if merge_coverage < 0.70:
            errors.append(f"validation_error_merge_coverage: merge_coverage={merge_coverage:.3f} < 0.700")
        elif merge_coverage < 0.90:
            warnings.append(f"validation_warn_merge_coverage: merge_coverage={merge_coverage:.3f} < 0.900")

    if errors:
        return "error", errors
    if warnings:
        return "warn", warnings
    return "pass", []
