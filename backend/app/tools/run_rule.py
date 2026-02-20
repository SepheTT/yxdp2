from __future__ import annotations

from typing import Any

from app.skills_runtime.rule_engine import run_rules


def run_rule(
    review_types: list[str],
    patient_facts: dict[str, Any],
    strict_mode: bool,
    *,
    skill_dsl_bundle: dict[str, dict[str, Any]] | None = None,
) -> list[dict]:
    return run_rules(review_types, patient_facts, strict_mode, skill_dsl_bundle=skill_dsl_bundle)
