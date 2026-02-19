from __future__ import annotations

from app.skills_runtime.rule_engine import run_rules


def run_rule(review_types: list[str], patient_facts: dict, strict_mode: bool) -> list[dict]:
    return run_rules(review_types, patient_facts, strict_mode)
