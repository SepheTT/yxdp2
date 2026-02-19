from __future__ import annotations

from typing import Any


def run_rules(review_types: list[str], patient_facts: dict[str, Any], strict_mode: bool) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    notes = (patient_facts.get("manual_notes") or "").strip()

    for idx, review_type in enumerate(review_types):
        if not notes:
            findings.append(
                {
                    "finding_id": f"finding_{idx}",
                    "finding_type": "insufficient_info",
                    "risk_level": "low",
                    "trigger_conditions": [f"{review_type}: no enough context"],
                    "reasoning_path": "Manual notes and parse facts are missing.",
                    "recommendation": "补充关键病历信息后重试。",
                    "confidence_score": 0.42,
                }
            )
            continue

        findings.append(
            {
                "finding_id": f"finding_{idx}",
                "finding_type": "to_verify" if strict_mode else "reasonable",
                "risk_level": "medium",
                "trigger_conditions": [f"{review_type}: manual context parsed"],
                "reasoning_path": "Rule engine generated from available patient facts.",
                "recommendation": "请结合检验与指南证据复核用药方案。",
                "confidence_score": 0.78,
            }
        )
    return findings
