from __future__ import annotations

from typing import Any


def compile_skill(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "compiled_at": "phase1-bootstrap",
        "intent": payload.get("clinical_intent"),
        "rules": payload.get("rule_templates", []),
        "risk_mapping": payload.get("risk_mapping_rules", []),
    }
