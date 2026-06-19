#!/usr/bin/env python3
"""Static artifact-presence checks for weak-model authoring scaffolding.

This module does not call a weak model and does not certify runtime execution
quality. It only checks whether a skill package contains the files and
instructions that make a weak-model smoke plausible.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from validate_skill_package import validate_skill_package


def _issue(code: str, path: str, message: str) -> dict[str, str]:
    return {"code": code, "path": path, "message": message}


def _load_json(path: Path) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def evaluate_weak_llm_readiness(skill_dir: str | Path) -> dict[str, Any]:
    root = Path(skill_dir).resolve()
    base = validate_skill_package(root)
    errors: list[dict[str, str]] = list(base.get("errors") or [])
    warnings: list[dict[str, str]] = list(base.get("warnings") or [])
    facts: dict[str, Any] = dict(base.get("facts") or {})

    manifest_path = root / "skill.pkg.json"
    manifest = _load_json(manifest_path)
    if not isinstance(manifest, dict):
        return {"ok": False, "errors": errors, "warnings": warnings, "facts": facts}

    entry = str(manifest.get("entry") or "SKILL.md")
    skill_text = (root / entry).read_text(encoding="utf-8", errors="ignore") if (root / entry).exists() else ""
    output_contract_path = root / "references" / "output_contract.md"
    output_contract = output_contract_path.read_text(encoding="utf-8", errors="ignore") if output_contract_path.exists() else ""
    combined = f"{skill_text}\n{output_contract}"
    launch_contract = manifest.get("launch_contract") if isinstance(manifest.get("launch_contract"), dict) else {}
    agent_policy = manifest.get("agent_policy") if isinstance(manifest.get("agent_policy"), dict) else {}
    tool_runtime_tools = facts.get("tool_runtime_tools") or {}
    enabled_tools = set(tool_runtime_tools.get("enabled_tools") or [])

    has_output_result_path = "/output/result.json" in combined
    has_output_contract = output_contract_path.exists()
    has_required_checks = (root / "references" / "required_checks.json").exists()
    has_input_path_guidance = "/input/" in combined or "/input" in combined
    has_script_guidance = "/skill/scripts" in combined or "execute_command" in combined
    max_steps = agent_policy.get("max_steps")

    facts["weak_llm_readiness"] = {
        "check_type": "static_artifact_presence",
        "has_output_result_path": has_output_result_path,
        "has_output_contract": has_output_contract,
        "has_required_checks": has_required_checks,
        "has_input_path_guidance": has_input_path_guidance,
        "has_script_guidance": has_script_guidance,
        "uses_search_skill_kb": "search_skill_kb" in enabled_tools,
        "max_steps": max_steps,
    }

    if not has_output_contract:
        errors.append(_issue("weak_missing_output_contract", "references/output_contract.md", "static weak-model authoring check requires an explicit output contract"))
    if not has_output_result_path:
        errors.append(_issue("weak_missing_output_result_path", entry, "static weak-model authoring check requires an explicit /output/result.json target"))

    accepts_upload = bool(launch_contract.get("requires_upload")) or bool(launch_contract.get("accepts_file_types"))
    if accepts_upload and not has_input_path_guidance:
        errors.append(_issue("weak_missing_input_path_guidance", entry, "skills that accept files must explain /input paths"))

    if "search_skill_kb" in enabled_tools:
        if "evidence_token_id" not in combined:
            errors.append(_issue("weak_missing_evidence_token_contract", entry, "search_skill_kb skills must document evidence_token_id usage"))
        if "insufficient_info" not in combined:
            warnings.append(_issue("weak_missing_token_absent_fallback", entry, "document what to do when no evidence_token_id is available"))

    if has_script_guidance and not has_required_checks:
        warnings.append(_issue("weak_script_flow_without_required_checks", "references/required_checks.json", "script-heavy skills should consider required_checks observe coverage"))

    try:
        if max_steps is not None and int(max_steps) > 60:
            warnings.append(_issue("weak_high_step_budget", "skill.pkg.json#/agent_policy/max_steps", "high step budgets can hide weak-model wandering; keep deterministic workflows tight where possible"))
    except (TypeError, ValueError):
        warnings.append(_issue("weak_invalid_step_budget", "skill.pkg.json#/agent_policy/max_steps", "max_steps should be numeric"))

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "facts": facts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate static weak-LLM readiness for a yxdp2 skill package.")
    parser.add_argument("skill_dir", help="Path to a skill package directory")
    args = parser.parse_args(argv)
    result = evaluate_weak_llm_readiness(args.skill_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
