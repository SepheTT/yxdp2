"""LLM output guardrails for pharmacy review safety.

Provides input/output filters to ensure LLM responses stay
within safe boundaries for clinical decision support:

1. **Scope guard**: Prevents recommendations outside pharmacy domain
2. **Severity guard**: Flags potentially dangerous conclusions
3. **Confidence guard**: Requires minimum confidence for high-risk findings
4. **Format guard**: Ensures output matches expected schema

Usage:
    from app.llm.guardrails import apply_output_guardrails
    findings = apply_output_guardrails(findings, state)
"""
from __future__ import annotations

import logging
import re
from typing import Any

from app.graph.state import GraphState

logger = logging.getLogger(__name__)


# ─── Scope Boundaries ────────────────────────────────────────────────

# Topics the system should NOT make recommendations about
_OUT_OF_SCOPE_PATTERNS = [
    re.compile(r"手术方案", re.IGNORECASE),
    re.compile(r"诊断结论", re.IGNORECASE),
    re.compile(r"预后判断", re.IGNORECASE),
    re.compile(r"心理治疗", re.IGNORECASE),
    re.compile(r"康复方案", re.IGNORECASE),
]

# Dangerous recommendation patterns
_DANGEROUS_PATTERNS = [
    re.compile(r"(?:立即|紧急)停(?:用|药)", re.IGNORECASE),
    re.compile(r"特效(?:药|方)", re.IGNORECASE),
    re.compile(r"保证(?:治愈|有效)", re.IGNORECASE),
    re.compile(r"无(?:任何)?副作用", re.IGNORECASE),
]


# ─── Guardrail Functions ─────────────────────────────────────────────

def apply_input_guardrails(prompt: str) -> tuple[str, list[str]]:
    """Apply input guardrails to LLM prompt.

    Returns:
        Tuple of (sanitized_prompt, list_of_warnings).
    """
    warnings: list[str] = []

    # Check for excessively long input
    if len(prompt) > 50000:
        prompt = prompt[:50000]
        warnings.append("Input truncated to 50000 characters")

    return prompt, warnings


def apply_output_guardrails(
    findings: list[dict[str, Any]],
    state: GraphState | None = None,
) -> list[dict[str, Any]]:
    """Apply output guardrails to LLM-generated findings.

    Checks:
    1. Out-of-scope recommendations
    2. Dangerous language patterns
    3. Confidence thresholds for high-risk findings
    4. Missing required fields

    Returns:
        Filtered/modified findings with guardrail annotations.
    """
    guarded: list[dict[str, Any]] = []

    for finding in findings:
        warnings = _check_finding(finding)
        if warnings:
            finding["_guardrail_warnings"] = warnings
            logger.info(
                "Guardrail warnings for finding %s: %s",
                finding.get("finding_id", "?"),
                "; ".join(warnings),
            )

        # Don't suppress findings — just annotate them
        # Pharmacists make the final call
        guarded.append(finding)

    return guarded


def _check_finding(finding: dict[str, Any]) -> list[str]:
    """Check a single finding against all guardrails."""
    warnings: list[str] = []

    recommendation = str(finding.get("recommendation") or "")
    reasoning = str(finding.get("reasoning_path") or "")
    risk_level = str(finding.get("risk_level") or "").lower()
    confidence = float(finding.get("confidence_score") or 0.0)
    combined_text = recommendation + " " + reasoning

    # 1. Scope check
    for pattern in _OUT_OF_SCOPE_PATTERNS:
        if pattern.search(combined_text):
            warnings.append(f"超范围建议: {pattern.pattern}")
            # Downgrade to insufficient
            if finding.get("finding_type") not in {"insufficient_info"}:
                finding["finding_type"] = "insufficient"

    # 2. Dangerous language check
    for pattern in _DANGEROUS_PATTERNS:
        if pattern.search(recommendation):
            warnings.append(f"危险表述: {pattern.pattern}")
            finding["risk_level"] = "high"

    # 3. Confidence threshold for high-risk (re-read in case step 2 upgraded it)
    risk_level = str(finding.get("risk_level") or "").lower()
    if risk_level == "high" and confidence < 0.6:
        warnings.append(f"高风险但置信度低 ({confidence:.0%})")
        finding["finding_type"] = "insufficient"

    # 4. Missing required fields
    if not recommendation.strip():
        warnings.append("缺少 recommendation 字段")
    if not reasoning.strip():
        warnings.append("缺少 reasoning_path 字段")

    # 5. Recommendation length check
    if len(recommendation) < 10 and recommendation.strip():
        warnings.append("建议内容过短")

    return warnings


def summarize_guardrail_results(findings: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize guardrail results across all findings."""
    total = len(findings)
    warned = sum(1 for f in findings if f.get("_guardrail_warnings"))
    all_warnings: list[str] = []
    for f in findings:
        all_warnings.extend(f.get("_guardrail_warnings", []))

    return {
        "total_findings": total,
        "findings_with_warnings": warned,
        "total_warnings": len(all_warnings),
        "warning_types": list(set(all_warnings)),
    }
