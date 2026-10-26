"""Rule-asset structural validation used by library ingestion; no review executor."""
from typing import Any

ALLOWED_RULE_OPS = frozenset({
    "has_drug_class",
    "count_drug_class_at_least",
    "has_drug_pair",
    "missing_indication_tag",
    "dose_outside_range",
    "daily_dose_outside_range",
    "duration_outside_range",
    "administration_constraint_violation",
    "hp_regimen_incomplete",
    "route_not_allowed",
    "frequency_not_allowed",
    "special_population_flag",
    "ddi_pair_in_catalog",
})

def _text(value: Any) -> str:
    return " ".join(str(value or "").split()).strip()

def _rule_evaluation(rule: dict[str, Any]) -> dict[str, Any] | None:
    evaluation = rule.get("evaluation")
    return evaluation if isinstance(evaluation, dict) else None

def _rule_conditions(rule: dict[str, Any]) -> list[dict[str, Any]]:
    evaluation = _rule_evaluation(rule)
    conditions = evaluation.get("conditions") if isinstance(evaluation, dict) else None
    return [item for item in conditions if isinstance(item, dict)] if isinstance(conditions, list) else []

def validate_rule_pack_operator_specs(rules: dict[str, dict[str, Any]]) -> None:
    for rule in rules.values():
        rule_id = _text(rule.get("rule_id") or rule.get("id"))
        evaluation = _rule_evaluation(rule)
        if evaluation is None:
            if rule.get("runtime_enabled") is True and rule.get("emits_finding") is not False:
                raise ValueError(f"rule_pack_evaluation_missing:{rule_id}")
            continue
        logic = _text(evaluation.get("logic") or "all")
        if logic not in {"all", "any"}:
            raise ValueError(f"unsupported_rule_pack_logic:{rule_id}:{logic}")
        conditions = _rule_conditions(rule)
        if not conditions:
            raise ValueError(f"rule_pack_conditions_invalid:{rule_id}")
        for condition in conditions:
            op = _text(condition.get("op"))
            if op not in ALLOWED_RULE_OPS:
                raise ValueError(f"unsupported_rule_pack_operator:{rule_id}:{op}")
            args = condition.get("args")
            if not isinstance(args, dict):
                raise ValueError(f"rule_pack_operator_args_invalid:{rule_id}:{op}")
