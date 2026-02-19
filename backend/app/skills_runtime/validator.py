from __future__ import annotations

from typing import Any


def validate_compiled_skill(dsl: dict[str, Any]) -> tuple[str, list[str]]:
    rules = dsl.get("rules", [])
    if not isinstance(rules, list):
        return "error", ["rules must be an array"]
    if not rules:
        return "warn", ["no rule_templates provided"]
    return "pass", []
