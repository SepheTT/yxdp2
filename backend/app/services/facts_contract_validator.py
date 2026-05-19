"""Validate facts_contract structure for publish readiness."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from app.blueprint.validator import PHARMACY_L1_CORE_V0_CONTRACT_ID, is_valid_fact_path

_FACTS_REGISTRY_PATH = (
    Path(__file__).resolve().parents[1] / "chart_platform" / "presets" / "facts" / "registry.json"
)

_RUNTIME_FACT_ROOTS = frozenset({"patient_facts", "clinical_facts", "clinical_decision_facts"})


def _contract_ids_for_validation(
    facts_contract: dict[str, Any],
    active_contract_ids: Iterable[str] | str | None = None,
) -> frozenset[str]:
    ids: set[str] = set()
    contract_id = str(facts_contract.get("contract_id") or "").strip()
    if contract_id:
        ids.add(contract_id)
    if isinstance(active_contract_ids, str):
        if active_contract_ids.strip():
            ids.add(active_contract_ids.strip())
    elif active_contract_ids is not None:
        ids.update(str(item or "").strip() for item in active_contract_ids if str(item or "").strip())
    return frozenset(ids)


def _runtime_fact_path_blocker(
    path: str,
    *,
    code: str,
    active_contract_ids: Iterable[str] | str | None = None,
) -> dict[str, str] | None:
    """Validate fact-like paths while leaving non-runtime bundle refs alone."""
    fact = str(path or "").strip()
    if not fact:
        return None
    root = fact.split(".", 1)[0]
    if root not in _RUNTIME_FACT_ROOTS:
        return None
    if is_valid_fact_path(fact, active_contract_ids=active_contract_ids):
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
    *,
    active_contract_ids: Iterable[str] | str | None = None,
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
    contract_ids = _contract_ids_for_validation(facts_contract, active_contract_ids)
    contract_id = str(facts_contract.get("contract_id") or "").strip()
    is_pharmacy_contract = contract_id == PHARMACY_L1_CORE_V0_CONTRACT_ID

    def _append_runtime_blocker(path: str, *, code: str, prefix: str = "") -> None:
        fact = str(path or "").strip()
        if fact.startswith("patient_facts.pharmacy_core.") and not is_pharmacy_contract:
            blockers.append({
                "code": code,
                "message": f"{prefix}只有 {PHARMACY_L1_CORE_V0_CONTRACT_ID} 可以声明药学 L1 v0 路径: {fact}",
            })
            return
        if is_pharmacy_contract and fact.split(".", 1)[0] in _RUNTIME_FACT_ROOTS and not fact.startswith("patient_facts.pharmacy_core."):
            blockers.append({
                "code": code,
                "message": f"{prefix}药学 L1 v0 契约只能声明 patient_facts.pharmacy_core.* 路径: {fact}",
            })
            return
        blocker = _runtime_fact_path_blocker(fact, code=code, active_contract_ids=contract_ids)
        if blocker:
            blockers.append({
                "code": blocker["code"],
                "message": f"{prefix}{blocker['message']}",
            })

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
            _append_runtime_blocker(fact, code="invalid_required_fact_path")

    for group_idx, group in enumerate(facts_contract.get("fact_groups") or []):
        if not isinstance(group, dict):
            continue
        for output in group.get("required_outputs") or []:
            if not isinstance(output, str) or not output.strip():
                continue
            _append_runtime_blocker(
                output,
                code="invalid_fact_group_output_path",
                prefix=f"fact_groups[{group_idx}] ",
            )

    return blockers, warnings
