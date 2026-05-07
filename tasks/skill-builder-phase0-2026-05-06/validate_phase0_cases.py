#!/usr/bin/env python3
"""Throwaway Phase 0 validator for archetype paper JSON.

This is not product code. It validates the Phase 0 contract examples enough to
catch the specific schema mistakes that triggered the redesign discussion:
dangling decision criteria, scoring leaves without rules, diff without matching
strategy, multi-axis free-form summaries, and iterative triggers without
baseline semantics.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parent
CASES_DIR = ROOT / "cases"
DRAFTS_DIR = ROOT / "drafts"


APPLIES_TO: dict[str, set[str]] = {
    "linear_artifact": {"sections", "template_parameters"},
    "decision_tree": {"top_level_criteria", "evidence_groups", "branches", "actions", "reassessment"},
    "weighted_scoring": {"indicators", "scoring_rules", "normalization"},
    "diff_engine": {"dimensions", "equivalence_rules", "diff_rules"},
    "multi_axis_analysis": {"axes", "sections_per_axis", "cross_axis_summary", "missing_action_detection"},
    "iterative_loop": {"state_variables", "triggers", "repeated_actions", "exit_conditions"},
    "composite_clinical_workflow": {"modules", "module_order", "shared_context", "output"},
}

BASELINES = {"previous_time_slot", "admission_baseline", "rolling_window"}
AVAILABILITY = {"direct", "derived", "requires_text_scan", "missing_structured"}


class ValidationError(Exception):
    pass


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ValidationError(message)


def _walk_expr(expr: Any) -> list[Any]:
    values: list[Any] = [expr]
    if isinstance(expr, dict):
        for value in expr.values():
            values.extend(_walk_expr(value))
    elif isinstance(expr, list):
        for item in expr:
            values.extend(_walk_expr(item))
    return values


def _validate_value_descriptor(item: dict[str, Any], *, id_key: str) -> None:
    identifier = item.get(id_key)
    _require(str(identifier or "").strip(), f"value descriptor missing {id_key}")
    required_keys = ["data_source", "data_path", "resolution_note"]
    if id_key == "source_id":
        required_keys.insert(0, "label")
    for key in required_keys:
        _require(str(item.get(key) or "").strip(), f"value descriptor {identifier} missing {key}")
    _require(item.get("availability") in AVAILABILITY, f"value descriptor {identifier} missing valid availability")
    if item.get("data_source") == "patient_facts":
        _require(
            str(item.get("data_path") or "").startswith("patient_facts."),
            f"patient_facts descriptor must use patient_facts data_path: {identifier}",
        )


def _validate_common(doc: dict[str, Any]) -> None:
    for key in (
        "builder_version",
        "archetype",
        "archetype_version",
        "artifact_kind",
        "title",
        "input_contract",
        "archetype_config",
    ):
        _require(key in doc, f"missing root field: {key}")
    _require(doc["builder_version"] == "archetype_v1", "builder_version must be archetype_v1")
    archetype = doc["archetype"]
    _require(archetype in APPLIES_TO, f"unknown archetype: {archetype}")
    for ext in doc.get("local_extensions") or []:
        applies_to = ext.get("applies_to")
        _require(
            applies_to in APPLIES_TO[archetype],
            f"invalid local_extensions.applies_to for {archetype}: {applies_to}",
        )


def _validate_linear_artifact(config: dict[str, Any]) -> None:
    sections = config.get("sections") or []
    _require(sections, "linear_artifact.sections must not be empty")
    for section in sections:
        for key in ("section_id", "title", "block_type"):
            _require(str(section.get(key) or "").strip(), f"linear_artifact section missing {key}")


def _validate_decision_tree(config: dict[str, Any]) -> None:
    criteria_ids = {item["id"] for item in config.get("criteria") or []}
    _require(criteria_ids, "decision_tree.criteria must not be empty")
    for item in config.get("criteria") or []:
        _require(str(item.get("data_path") or "").startswith("patient_facts."), f"criterion data_path must use V0 patient_facts root: {item.get('id')}")
        _require(
            item.get("availability") in AVAILABILITY,
            f"criterion missing valid availability: {item.get('id')}",
        )
    for group in config.get("evidence_groups") or []:
        for criterion_id in group.get("criterion_ids") or []:
            _require(criterion_id in criteria_ids, f"dangling criterion_id: {criterion_id}")
    condition_ids = {item["id"] for item in config.get("conditions") or []}
    _require(condition_ids, "decision_tree.conditions must not be empty")
    for branch in config.get("branches") or []:
        for node in _walk_expr(branch.get("when")):
            if isinstance(node, dict) and "condition" in node:
                condition_id = node["condition"]
                _require(condition_id in condition_ids, f"dangling branch condition: {condition_id}")


def _indicator_weight_sum(indicators: list[dict[str, Any]], expected: float) -> None:
    total = sum(float(item.get("weight") or 0) for item in indicators)
    _require(abs(total - expected) < 0.0001, f"indicator weights sum {total}, expected {expected}")
    for item in indicators:
        children = item.get("children") or []
        if children:
            _indicator_weight_sum(children, float(item["weight"]))
        else:
            _require("scoring_rule" in item, f"leaf indicator missing scoring_rule: {item.get('id')}")


def _validate_weighted_scoring(config: dict[str, Any]) -> None:
    value_sources = config.get("value_sources") or []
    _require(value_sources, "weighted_scoring.value_sources must not be empty")
    source_ids: set[str] = set()
    for source in value_sources:
        _validate_value_descriptor(source, id_key="source_id")
        source_id = str(source.get("source_id"))
        _require(source_id not in source_ids, f"duplicate value source: {source_id}")
        source_ids.add(source_id)
    indicators = config.get("indicators") or []
    _require(indicators, "weighted_scoring.indicators must not be empty")
    for node in _walk_expr(indicators):
        if isinstance(node, dict) and "scoring_rule" in node:
            rule = node.get("scoring_rule") or {}
            if "field" in rule:
                _require(rule["field"] in source_ids, f"scoring_rule references unknown value source: {rule['field']}")
            for item in rule.get("rules") or []:
                field = (item.get("when") or {}).get("field")
                if field:
                    _require(field in source_ids, f"scoring_rule.when references unknown value source: {field}")
    _indicator_weight_sum(indicators, 100.0)
    _require("normalization" in config, "weighted_scoring.normalization is required")


def _validate_diff_engine(config: dict[str, Any]) -> None:
    _require(len(config.get("data_sources") or []) >= 2, "diff_engine requires at least two data_sources")
    _require(config.get("match_strategy", {}).get("primary_key"), "diff_engine.match_strategy.primary_key is required")
    _require(config.get("match_strategy", {}).get("equivalence_rules"), "diff_engine.equivalence_rules are required")
    _require(config.get("rules"), "diff_engine.rules must not be empty")


def _validate_multi_axis(config: dict[str, Any]) -> None:
    axes = config.get("axes") or []
    _require(len(axes) >= 2, "multi_axis_analysis requires at least two axes")
    field_keys: set[str] = set()
    for axis in axes:
        _require(axis.get("sections_per_axis"), f"axis missing sections_per_axis: {axis.get('id')}")
        for section in axis.get("sections_per_axis") or []:
            for field in section.get("fields") or []:
                field_keys.add(str(field.get("key") or ""))
    source_bindings = config.get("source_bindings") or []
    _require(source_bindings, "multi_axis_analysis.source_bindings must not be empty")
    bound_keys: set[str] = set()
    for binding in source_bindings:
        _validate_value_descriptor(binding, id_key="field_key")
        field_key = str(binding.get("field_key"))
        _require(field_key in field_keys, f"source_binding references unknown field_key: {field_key}")
        bound_keys.add(field_key)
    missing_bindings = sorted(key for key in field_keys if key and key not in bound_keys)
    _require(not missing_bindings, f"multi_axis fields missing source_bindings: {', '.join(missing_bindings)}")
    summary = config.get("cross_axis_summary") or {}
    _require(summary.get("output_schema"), "cross_axis_summary.output_schema is required")
    _require(config.get("missing_action_detection", {}).get("targets"), "missing_action_detection.targets is required")


def _validate_iterative_loop(config: dict[str, Any]) -> None:
    variable_items = config.get("state_variables") or []
    variables = {str(item.get("id") or "") for item in variable_items if isinstance(item, dict)}
    _require(len(config.get("time_slots") or []) >= 2, "iterative_loop requires at least two time_slots")
    _require(variables, "iterative_loop.state_variables must not be empty")
    for item in variable_items:
        _require(isinstance(item, dict), "iterative_loop.state_variables items must be objects")
        _require(str(item.get("data_path") or "").startswith("patient_facts."), f"state variable data_path must use V0 patient_facts root: {item.get('id')}")
        _require(
            item.get("availability") in AVAILABILITY,
            f"state variable missing valid availability: {item.get('id')}",
        )
    for trigger in config.get("triggers") or []:
        for node in _walk_expr(trigger.get("condition")):
            if isinstance(node, dict) and "var" in node:
                _require(node["var"] in variables, f"trigger references unknown variable: {node['var']}")
            if isinstance(node, dict) and "delta" in node:
                delta = node["delta"]
                _require(isinstance(delta, dict), "delta must be object with variable and baseline")
                _require(delta.get("variable") in variables, f"delta references unknown variable: {delta.get('variable')}")
                _require(delta.get("baseline") in BASELINES, f"invalid delta baseline: {delta.get('baseline')}")


def _validate_composite(config: dict[str, Any]) -> None:
    modules = config.get("modules") or []
    module_ids = {str(item.get("id") or "") for item in modules if isinstance(item, dict)}
    order = [str(item) for item in (config.get("module_order") or [])]
    _require(len(modules) >= 2, "composite requires at least two modules")
    _require(set(order) == module_ids, "composite module_order must match module ids")
    _require(config.get("shared_context") is not None, "composite.shared_context is required")
    _require(config.get("output", {}).get("artifact_kind"), "composite.output.artifact_kind is required")


VALIDATORS = {
    "linear_artifact": _validate_linear_artifact,
    "decision_tree": _validate_decision_tree,
    "weighted_scoring": _validate_weighted_scoring,
    "diff_engine": _validate_diff_engine,
    "multi_axis_analysis": _validate_multi_axis,
    "iterative_loop": _validate_iterative_loop,
    "composite_clinical_workflow": _validate_composite,
}


def validate_file(path: Path) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    _require(isinstance(doc, dict), "case file root must be object")
    _validate_common(doc)
    validator = VALIDATORS.get(doc["archetype"])
    if validator:
        validator(doc["archetype_config"])


def main() -> int:
    failures: list[str] = []
    for path in sorted(CASES_DIR.glob("*.json")) + sorted(DRAFTS_DIR.glob("*.json")):
        try:
            validate_file(path)
        except Exception as exc:  # noqa: BLE001 - throwaway validator reports all failures.
            failures.append(f"{path.name}: {exc}")
        else:
            print(f"OK {path.name}")
    try:
        backlog = json.loads((ROOT / "composite-backlog-template.json").read_text(encoding="utf-8"))
        _require(len(backlog.get("required_archetypes") or []) >= 2, "composite backlog requires at least two archetypes")
        _require(backlog.get("evidence_link"), "composite backlog evidence_link is required")
        _require(backlog.get("product_owner_decision") in {"backlog", "start_phase_8", "reject"}, "invalid product_owner_decision")
    except Exception as exc:  # noqa: BLE001
        failures.append(f"composite-backlog-template.json: {exc}")
    else:
        print("OK composite-backlog-template.json")
    if failures:
        for failure in failures:
            print(f"FAIL {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
