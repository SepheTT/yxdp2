from __future__ import annotations

from typing import Any

from app.llm.integration import llm_compile_skill


def compile_skill(payload: dict[str, Any]) -> dict[str, Any]:
    compiled, meta = llm_compile_skill(payload)
    return {
        "compiled_at": compiled.get("compiled_at", "phase1-bootstrap"),
        "intent": compiled.get("intent", payload.get("clinical_intent")),
        "rules": compiled.get("rules", payload.get("rule_templates", [])),
        "risk_mapping": compiled.get("risk_mapping", payload.get("risk_mapping_rules", [])),
        "llm_meta": meta,
    }
