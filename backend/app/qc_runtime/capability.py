from __future__ import annotations

from typing import Any


def is_chart_qc_skill(skill: Any) -> bool:
    if isinstance(skill, dict):
        value = skill.get("capability_type")
    else:
        value = getattr(skill, "capability_type", None)
    return str(value or "").strip().lower() == "chart_qc"
