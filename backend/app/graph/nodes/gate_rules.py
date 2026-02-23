"""Phase 2: Rule Gating — pre-filter skill rules based on clinical decision facts.

Only rules whose trigger conditions are satisfied by the extracted facts
will proceed to LLM reasoning. Rules that don't apply are logged as
'not applicable' rather than generating false findings.
"""
from __future__ import annotations

import logging
from typing import Any

from app.graph.state import GraphState

logger = logging.getLogger(__name__)


def gate_rules(state: GraphState) -> GraphState:
    """Pre-filter skill rules based on clinical_decision_facts.

    Reads:
        state["skill_dsl_bundle"] — all rules from loaded skills
        state["clinical_decision_facts"] — deep facts including clinical_typing

    Writes:
        state["gated_rules"] — list of rules that passed gating (with review_type)
        state["gating_missing_info"] — critical info that is missing
    """
    skill_dsl_bundle: dict[str, dict[str, Any]] = state.get("skill_dsl_bundle") or {}
    review_types: list[str] = state.get("review_types") or []
    clinical_facts: dict[str, Any] = state.get("clinical_decision_facts") or {}

    clinical_typing = clinical_facts.get("clinical_typing") or {}
    if isinstance(clinical_typing, dict):
        typing_dict = clinical_typing
    else:
        # Pydantic model — convert to dict
        typing_dict = clinical_typing.dict() if hasattr(clinical_typing, "dict") else {}

    drug_timelines = clinical_facts.get("drug_timelines") or []
    risk_events = clinical_facts.get("risk_events") or []

    # Build lookup sets for gating
    active_drugs = set()
    drug_categories = set()
    for dt in drug_timelines:
        name = dt.get("drug_name", "") if isinstance(dt, dict) else ""
        if name:
            active_drugs.add(name.lower())
        cat = dt.get("category", "") if isinstance(dt, dict) else ""
        if cat:
            drug_categories.add(cat.lower())

    risk_event_types = set()
    for re_item in risk_events:
        etype = re_item.get("event_type", "") if isinstance(re_item, dict) else ""
        if etype:
            risk_event_types.add(etype.lower())

    gated_rules: list[dict[str, Any]] = []
    skipped_rules: list[dict[str, Any]] = []

    for review_type in review_types:
        dsl = skill_dsl_bundle.get(review_type) or {}
        rules = dsl.get("rules") or []

        for rule in rules:
            if not isinstance(rule, dict):
                continue

            trigger = rule.get("trigger_condition")
            rule_with_rt = {**rule, "review_type": review_type}

            if not trigger:
                # No trigger condition defined — always passes gating
                gated_rules.append(rule_with_rt)
                continue

            if _evaluate_trigger(trigger, typing_dict, active_drugs, drug_categories, risk_event_types):
                gated_rules.append(rule_with_rt)
            else:
                skipped_rules.append(rule_with_rt)

    # Collect missing critical info from clinical_decision_facts
    missing_info = list(clinical_facts.get("missing_critical_info") or [])

    logger.info(
        "Rule gating: %d rules passed, %d skipped, %d missing_info items",
        len(gated_rules), len(skipped_rules), len(missing_info),
    )

    state["gated_rules"] = gated_rules
    state["gating_missing_info"] = missing_info
    return state


def _evaluate_trigger(
    trigger: dict[str, Any],
    typing_dict: dict[str, Any],
    active_drugs: set[str],
    drug_categories: set[str],
    risk_event_types: set[str],
) -> bool:
    """Evaluate a trigger condition against extracted facts.

    Trigger condition format:
    {
        "require_any": ["stroke_type:ischemic", "drug:aspirin", "category:antiplatelet"],
        "require_all": ["gi_bleeding_event:yes", "drug:aspirin"],
        "exclude": ["stroke_type:hemorrhagic"]
    }

    Each condition string is "field:value" where:
    - field starting with "drug:" matches against active drug names
    - field starting with "category:" matches against drug categories
    - field starting with "risk:" matches against risk event types
    - other fields match against clinical_typing dict
    """
    # Exclusion check (if any exclusion matches, rule does not trigger)
    for exc in (trigger.get("exclude") or []):
        if _match_condition(exc, typing_dict, active_drugs, drug_categories, risk_event_types):
            return False

    # require_all: all conditions must match
    require_all = trigger.get("require_all")
    if require_all:
        for cond in require_all:
            if not _match_condition(cond, typing_dict, active_drugs, drug_categories, risk_event_types):
                return False
        return True

    # require_any: at least one condition must match
    require_any = trigger.get("require_any")
    if require_any:
        for cond in require_any:
            if _match_condition(cond, typing_dict, active_drugs, drug_categories, risk_event_types):
                return True
        return False

    # No require_any or require_all — passes by default
    return True


def _match_condition(
    condition: str,
    typing_dict: dict[str, Any],
    active_drugs: set[str],
    drug_categories: set[str],
    risk_event_types: set[str],
) -> bool:
    """Match a single condition string like 'stroke_type:ischemic' or 'drug:aspirin'."""
    if ":" not in condition:
        # Simple field presence check
        return bool(typing_dict.get(condition))

    field, value = condition.split(":", 1)
    field = field.strip().lower()
    value = value.strip().lower()

    if field == "drug":
        # Match against any active drug name (partial match)
        return any(value in d for d in active_drugs)

    if field == "category":
        return value in drug_categories

    if field == "risk":
        return value in risk_event_types

    # Clinical typing field match
    actual = typing_dict.get(field)
    if actual is None:
        return False
    return str(actual).lower() == value
