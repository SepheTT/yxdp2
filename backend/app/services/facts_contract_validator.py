"""Validate facts_contract structure for publish readiness."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.blueprint.validator import is_valid_fact_path

_FACTS_REGISTRY_PATH = (
    Path(__file__).resolve().parents[1] / "chart_platform" / "presets" / "facts" / "registry.json"
)

_RUNTIME_FACT_ROOTS = frozenset({"patient_facts", "clinical_facts", "clinical_decision_facts"})


def _runtime_fact_path_blocker(path: str, *, code: str) -> dict[str, str] | None:
    """Validate fact-like paths while leaving non-runtime bundle refs alone."""
    fact = str(path or "").strip()
    if not fact:
        return None
    root = fact.split(".", 1)[0]
    if root not in _RUNTIME_FACT_ROOTS:
        return None
    if is_valid_fact_path(fact):
        return None
    hint = "；clinical_decision_facts 在契约/规则选择器中应写为 clinical_facts" if root == "clinical_decision_facts" else ""
    return {
        "code": code,
        "message": f"事实契约声明了当前运行时不支持的事实路径: {fact}{hint}",
    }


def _load_known_extension_ids() -> set[str]:
    try:
        with _FACTS_REGISTRY_PATH.open("r", encoding="utf-8") as fp:
            registry = json.load(fp)
        return {
            str(ext.get("extension_id") or "")
            for ext in registry.get("extensions") or []
            if ext.get("extension_id")
        }
    except Exception:
        return set()


def validate_facts_contract(
    facts_contract: dict[str, Any] | None,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Validate a facts_contract and return (blockers, warnings).

    Returns:
        (blockers, warnings) — lists of {"code": ..., "message": ...} dicts.
    """
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    if not isinstance(facts_contract, dict):
        warnings.append({
            "code": "missing_facts_contract",
            "message": "缺少事实契约定义",
        })
        return blockers, warnings

    # Check outputs (checklist definitions)
    outputs = facts_contract.get("outputs")
    if isinstance(outputs, list) and outputs:
        for idx, output in enumerate(outputs):
            if not isinstance(output, dict):
                continue
            category = str(output.get("checklist_category") or "").strip()
            checklist = output.get("checklist")
            if not category:
                warnings.append({
                    "code": f"output_{idx}_no_category",
                    "message": f"outputs[{idx}] 缺少 checklist_category",
                })
            if not isinstance(checklist, dict):
                warnings.append({
                    "code": f"output_{idx}_no_checklist",
                    "message": f"outputs[{idx}] 缺少 checklist 定义",
                })
            elif not checklist.get("items"):
                warnings.append({
                    "code": f"output_{idx}_empty_checklist",
                    "message": f"outputs[{idx}] checklist 没有检查项",
                })

    # Check enabled_extensions
    enabled = facts_contract.get("enabled_extensions")
    if isinstance(enabled, list) and enabled:
        known = _load_known_extension_ids()
        for ext_id in enabled:
            ext_str = str(ext_id).strip()
            if ext_str and known and ext_str not in known:
                warnings.append({
                    "code": f"unknown_extension_{ext_str}",
                    "message": f"未知的扩展事实包: {ext_str}",
                })

    # Check required_facts
    required = facts_contract.get("required_facts")
    if isinstance(required, list):
        for fact in required:
            if not isinstance(fact, str) or not fact.strip():
                warnings.append({
                    "code": "empty_required_fact",
                    "message": "required_facts 中存在空值",
                })
                continue
            blocker = _runtime_fact_path_blocker(fact, code="invalid_required_fact_path")
            if blocker:
                blockers.append(blocker)

    for group_idx, group in enumerate(facts_contract.get("fact_groups") or []):
        if not isinstance(group, dict):
            continue
        for output in group.get("required_outputs") or []:
            if not isinstance(output, str) or not output.strip():
                continue
            blocker = _runtime_fact_path_blocker(output, code="invalid_fact_group_output_path")
            if blocker:
                blockers.append({
                    "code": blocker["code"],
                    "message": f"fact_groups[{group_idx}] {blocker['message']}",
                })

    return blockers, warnings
