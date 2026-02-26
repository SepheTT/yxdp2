from __future__ import annotations

from app.skills_runtime.validator import validate_compiled_skill


def validate_skill_dsl(dsl: dict, review_type: str = "") -> tuple[str, list[str]]:
    return validate_compiled_skill(dsl, review_type=review_type)
