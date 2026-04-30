"""Phase 3: Strategy-level review node (second-round LLM).

After run_skill_reasoning generates per-rule findings, this node performs
a cross-finding review to detect contradictions, assess cumulative risks,
check timeline consistency, and generate a strategy summary.

If severe issues are found (needs_revision=true), the workflow can loop
back to run_skill_reasoning with revision instructions.
"""
from __future__ import annotations

from typing import Any

from app.graph.state import GraphState
from app.llm.integration import llm_strategy_review
from app.graph.nodes.run_skill_reasoning import (
    _build_patient_summary,
    _detect_clinical_conflicts,
)


_MAX_REVISION_ROUNDS = 2


def strategy_review(state: GraphState) -> GraphState:
    """Review all findings for cross-rule contradictions and strategy-level gaps.

    Reads findings from state, calls the strategy_review LLM, and applies
    any revisions or additions to the findings.
    """
    findings: list[dict[str, Any]] = state.get("findings") or []
    if not findings:
        return state

    patient_facts: dict[str, Any] = state.get("patient_facts") or {}
    patient_summary = _build_patient_summary(patient_facts)
    clinical_alerts = _detect_clinical_conflicts(patient_facts, patient_summary)

    # Get skill guidance (from first review_type)
    skill_meta_bundle: dict[str, dict[str, Any]] = state.get("skill_meta_bundle") or {}
    review_types: list[str] = state.get("review_types") or []
    skill_guidance = ""
    for rt in review_types:
        meta = skill_meta_bundle.get(rt) or {}
        guidance = str(meta.get("logic_notes") or "")
        if guidance:
            skill_guidance = guidance
            break

    # Track revision rounds
    revision_round = state.get("_strategy_revision_round", 0)

    # Serialize findings for LLM (only relevant fields)
    findings_for_review = [
        {
            "rule_id": f.get("rule_id", ""),
            "finding_type": f.get("finding_type", ""),
            "risk_level": f.get("risk_level", ""),
            "target_medication": f.get("target_medication", ""),
            "reasoning_path": f.get("reasoning_path", ""),
            "recommendation": f.get("recommendation", ""),
            "confidence_score": f.get("confidence_score", 0.65),
        }
        for f in findings
    ]

    context = {
        "run_id": state.get("run_id"),
        "llm_config_version": state.get("llm_config_version"),
        "findings": findings_for_review,
        "patient_facts": patient_summary,
        "clinical_alerts": clinical_alerts,
        "skill_guidance": skill_guidance,
    }

    try:
        result, meta = llm_strategy_review(context)
        state.setdefault("llm_events", []).append(meta)

        # Store strategy summary
        strategy_summary = result.get("strategy_summary", "")
        if strategy_summary:
            state["strategy_summary"] = strategy_summary

        # Apply revisions to findings
        revisions = result.get("revisions") or []
        if revisions:
            _apply_revisions(findings, revisions)

        # Record missing findings as notes (don't generate new findings —
        # that's the first round's job; just flag them)
        missing = result.get("missing_findings") or []
        if missing:
            state["strategy_missing_findings"] = missing

        # Store quality score
        quality_score = result.get("quality_score", 0.7)
        state["strategy_quality_score"] = quality_score

        # Multi-round: if needs_revision and we haven't exceeded max rounds
        needs_revision = result.get("needs_revision", False)
        if needs_revision and revision_round < _MAX_REVISION_ROUNDS:
            state["_strategy_revision_round"] = revision_round + 1
            state["_strategy_needs_revision"] = True
            # Store revision instructions for run_skill_reasoning
            state["_revision_instructions"] = _build_revision_instructions(
                revisions, missing
            )
        else:
            state["_strategy_needs_revision"] = False

    except Exception as exc:
        state.setdefault("errors", []).append(
            f"strategy_review failed: {type(exc).__name__}: {str(exc)[:200]}"
        )
        state["_strategy_needs_revision"] = False

    return state


def _apply_revisions(
    findings: list[dict[str, Any]],
    revisions: list[dict[str, Any]],
) -> None:
    """Apply strategy-level revisions to the findings list in place."""
    # Build lookup by rule_id
    finding_map: dict[str, dict[str, Any]] = {}
    for f in findings:
        rid = f.get("rule_id", "")
        if rid:
            finding_map[rid] = f

    for rev in revisions:
        if not isinstance(rev, dict):
            continue
        fid = rev.get("finding_id", "")
        target = finding_map.get(fid)
        if not target:
            continue

        # Apply type/risk adjustments
        if rev.get("suggested_finding_type"):
            target["finding_type"] = rev["suggested_finding_type"]
        if rev.get("suggested_risk_level"):
            target["risk_level"] = rev["suggested_risk_level"]

        # Append note to reasoning_path
        note = rev.get("additional_note", "")
        if note:
            existing = target.get("reasoning_path", "")
            suffix = f"\n策略审视补充：{note}"
            target["reasoning_path"] = (existing + suffix).strip()

        # Lower confidence if there's a conflict
        if rev.get("revision_type") == "merge_conflict":
            target["confidence_score"] = min(
                target.get("confidence_score", 0.65), 0.55
            )


def _build_revision_instructions(
    revisions: list[dict[str, Any]],
    missing: list[dict[str, Any]],
) -> str:
    """Build human-readable revision instructions for a potential re-run."""
    parts: list[str] = []

    if revisions:
        parts.append("以下findings存在问题，请在重新评估时修正：")
        for rev in revisions[:5]:
            parts.append(
                f"  - 规则 {rev.get('finding_id', '?')}: "
                f"{rev.get('reason', '需要修正')}"
            )

    if missing:
        parts.append("以下评估主题被遗漏，请补充：")
        for m in missing[:3]:
            parts.append(
                f"  - {m.get('topic', '?')}: {m.get('description', '')}"
            )

    return "\n".join(parts) if parts else ""
