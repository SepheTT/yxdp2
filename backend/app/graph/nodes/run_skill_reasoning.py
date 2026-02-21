"""Phase 2: Skill-driven LLM reasoning node.

Replaces the old run_rule_engine.py for the primary review path.
Falls back to the legacy rule_engine when LLM is unavailable.
"""
from __future__ import annotations

from typing import Any

from app.graph.state import GraphState
from app.llm.integration import llm_skill_reasoning


def run_skill_reasoning(state: GraphState) -> GraphState:
    """Evaluate patient facts against Skill rules using LLM reasoning.

    The LLM receives:
    1. The Skill's compiled DSL rules (from load_skill_version)
    2. The patient's full structured facts (from extract_patient_facts)
    3. The review type context

    It returns structured findings with evidence_queries for downstream retrieval.
    """
    skill_dsl_bundle: dict[str, dict[str, Any]] = state.get("skill_dsl_bundle") or {}
    patient_facts: dict[str, Any] = state.get("patient_facts") or {}
    review_types: list[str] = state.get("review_types") or []

    if not review_types:
        return state

    all_findings: list[dict[str, Any]] = []

    for review_type in review_types:
        dsl = skill_dsl_bundle.get(review_type) or {}
        rules = dsl.get("rules")
        if not isinstance(rules, list) or not rules:
            # No Skill rules for this review type — skip LLM reasoning
            continue

        # Build a concise patient summary for the LLM context
        patient_summary = _build_patient_summary(patient_facts)

        context = {
            "review_type": review_type,
            "skill_rules": rules,
            "patient_facts": patient_summary,
            "review_label": _review_type_label(review_type),
        }

        try:
            result, meta = llm_skill_reasoning(context)
            state.setdefault("llm_events", []).append(meta)

            findings = result.get("findings") or []
            for finding in findings:
                finding["review_type"] = review_type
                # Ensure required fields exist
                finding.setdefault("finding_type", "to_verify")
                finding.setdefault("risk_level", "medium")
                finding.setdefault("reasoning_path", "")
                finding.setdefault("recommendation", "")
                finding.setdefault("evidence_queries", [])
                finding.setdefault("confidence_score", 0.65)
                # Generate trigger_conditions for backward compatibility
                finding["trigger_conditions"] = _build_trigger_conditions(
                    review_type, finding
                )
                all_findings.append(finding)
        except Exception as exc:
            state.setdefault("errors", []).append(
                f"skill_reasoning failed for {review_type}: {type(exc).__name__}: {str(exc)[:200]}"
            )
            # Fallback to legacy rule engine
            _run_legacy_fallback(state, review_type, patient_facts)

    if all_findings:
        state["findings"] = all_findings
    elif not state.get("findings"):
        # Neither LLM nor fallback produced findings
        _run_legacy_fallback_all(state, review_types, patient_facts)

    return state


def _run_legacy_fallback(
    state: GraphState, review_type: str, patient_facts: dict[str, Any]
) -> None:
    """Fall back to the hardcoded rule engine for a single review_type."""
    try:
        from app.skills_runtime.rule_engine import run_rules

        skill_dsl_bundle = state.get("skill_dsl_bundle") or {}
        findings = run_rules(
            [review_type],
            patient_facts,
            False,
            skill_dsl_bundle=skill_dsl_bundle,
        )
        existing = state.get("findings") or []
        state["findings"] = existing + findings
    except Exception:
        pass


def _run_legacy_fallback_all(
    state: GraphState, review_types: list[str], patient_facts: dict[str, Any]
) -> None:
    """Fall back to the hardcoded rule engine for all review_types."""
    try:
        from app.skills_runtime.rule_engine import run_rules

        skill_dsl_bundle = state.get("skill_dsl_bundle") or {}
        findings = run_rules(
            review_types,
            patient_facts,
            False,
            skill_dsl_bundle=skill_dsl_bundle,
        )
        state["findings"] = findings
    except Exception:
        pass


def _build_patient_summary(patient_facts: dict[str, Any]) -> dict[str, Any]:
    """Build a concise patient summary for LLM context, keeping it within token budget."""
    profile = patient_facts.get("document_profile") or {}
    return {
        "chief_complaint": patient_facts.get("chief_complaint") or "",
        "known_allergies": patient_facts.get("known_allergies") or "",
        "comorbidities": patient_facts.get("comorbidities") or [],
        "diagnoses": (profile.get("diagnoses") or [])[:20],
        "medication_names": (profile.get("medication_names") or [])[:20],
        "medication_lines": (profile.get("medication_lines") or [])[:30],
        "lab_lines": (profile.get("lab_lines") or [])[:20],
        "vital_lines": (profile.get("vital_lines") or [])[:10],
        "imaging_lines": (profile.get("imaging_lines") or [])[:10],
        "course_events": (profile.get("course_events") or [])[:15],
        "clinical_flags": patient_facts.get("clinical_flags") or {},
    }


def _review_type_label(review_type: str) -> str:
    labels = {
        "stroke_medication_review": "脑卒中用药点评",
        "pneumonia_medication_review": "肺炎用药点评",
        "ppi_medication_review": "PPI 用药点评",
        "antibiotic_medication_review": "抗菌药用药点评",
    }
    return labels.get(review_type, review_type)


def _build_trigger_conditions(review_type: str, finding: dict[str, Any]) -> list[str]:
    """Generate trigger_conditions list for backward compat with reporting."""
    label = _review_type_label(review_type)
    conditions = [f"{label}: skill_rule={finding.get('rule_id', '')}"]
    med = finding.get("target_medication")
    if med:
        conditions.append(f"{label}: 病历用药={med}")
    return conditions
