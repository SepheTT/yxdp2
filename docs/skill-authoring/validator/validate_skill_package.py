#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools  # noqa: E402
from app.services.output_artifact_contract_service import normalize_output_artifact_contract  # noqa: E402


def _issue(code: str, path: str, message: str) -> dict[str, str]:
    return {"code": code, "path": path, "message": message}


def _load_json(path: Path, *, errors: list[dict[str, str]], label: str) -> Any | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        errors.append(_issue("missing_file", str(path.relative_to(ROOT)), f"{label} is required"))
    except json.JSONDecodeError as exc:
        errors.append(_issue("invalid_json", str(path.relative_to(ROOT)), f"{label} is invalid JSON: {exc}"))
    return None


def _load_required_checks(path: Path, *, errors: list[dict[str, str]]) -> None:
    if not path.exists():
        return
    payload = _load_json(path, errors=errors, label="required_checks.json")
    if not isinstance(payload, dict):
        return
    config = payload.get("required_checks", payload)
    if not isinstance(config, dict):
        errors.append(_issue("required_checks_not_object", str(path.relative_to(ROOT)), "required checks must be an object"))
        return
    if config.get("schema_version") != "required_checks_v1":
        errors.append(_issue("required_checks_schema", str(path.relative_to(ROOT)), "required checks schema_version must be required_checks_v1"))
    if config.get("mode") != "observe":
        errors.append(_issue("required_checks_mode", str(path.relative_to(ROOT)), "required checks mode must be observe"))
    checks = config.get("checks")
    if not isinstance(checks, list):
        errors.append(_issue("required_checks_missing_checks", str(path.relative_to(ROOT)), "required checks must include checks[]"))


def validate_skill_package(skill_dir: str | Path) -> dict[str, Any]:
    root = Path(skill_dir).resolve()
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    facts: dict[str, Any] = {}

    if not root.exists() or not root.is_dir():
        return {
            "ok": False,
            "errors": [_issue("missing_package_dir", str(skill_dir), "skill package directory does not exist")],
            "warnings": [],
            "facts": {},
        }

    manifest_path = root / "skill.pkg.json"
    manifest = _load_json(manifest_path, errors=errors, label="skill.pkg.json")
    if not isinstance(manifest, dict):
        return {"ok": False, "errors": errors, "warnings": warnings, "facts": facts}

    facts["skill_code"] = (manifest.get("skill") or {}).get("skill_code")
    facts["pack_format"] = manifest.get("pack_format")
    facts["suggested_runtime_mode"] = manifest.get("suggested_runtime_mode")
    facts["suggested_execution_protocol"] = manifest.get("suggested_execution_protocol")

    if manifest.get("pack_format") != "deep_agent_bundle":
        errors.append(_issue("unsupported_pack_format", "skill.pkg.json#/pack_format", "v0 sanity checker supports deep_agent_bundle only"))
    if manifest.get("suggested_runtime_mode") != "deep_agent":
        errors.append(_issue("unsupported_runtime_mode", "skill.pkg.json#/suggested_runtime_mode", "expected deep_agent"))
    if manifest.get("suggested_execution_protocol") != "tool_runtime_v1":
        errors.append(_issue("unsupported_execution_protocol", "skill.pkg.json#/suggested_execution_protocol", "expected tool_runtime_v1"))

    entry = str(manifest.get("entry") or "SKILL.md")
    if not (root / entry).exists():
        errors.append(_issue("missing_entry", f"skill.pkg.json#/entry", f"entry file missing: {entry}"))

    output_contract = root / "references" / "output_contract.md"
    if not output_contract.exists():
        errors.append(_issue("missing_output_contract", "references/output_contract.md", "output contract is required"))

    _load_required_checks(root / "references" / "required_checks.json", errors=errors)

    if "tool_runtime_tools" in manifest:
        try:
            normalized = normalize_tool_runtime_tools(
                manifest.get("tool_runtime_tools"),
                runtime_mode=str(manifest.get("suggested_runtime_mode") or ""),
                execution_protocol=str(manifest.get("suggested_execution_protocol") or ""),
            )
        except ValueError as exc:
            errors.append(_issue("invalid_tool_runtime_tools", "skill.pkg.json#/tool_runtime_tools", str(exc)))
            normalized = None
        facts["tool_runtime_tools"] = normalized
    else:
        facts["tool_runtime_tools"] = None

    if "output_artifact_contract" in manifest:
        try:
            normalized_output_artifact_contract = normalize_output_artifact_contract(
                manifest.get("output_artifact_contract")
            )
        except ValueError as exc:
            errors.append(_issue("invalid_output_artifact_contract", "skill.pkg.json#/output_artifact_contract", str(exc)))
            normalized_output_artifact_contract = None
        facts["output_artifact_contract"] = normalized_output_artifact_contract
    else:
        facts["output_artifact_contract"] = None

    if facts["tool_runtime_tools"] and "search_skill_kb" in facts["tool_runtime_tools"].get("enabled_tools", []):
        skill_md = (root / entry).read_text(encoding="utf-8", errors="ignore") if (root / entry).exists() else ""
        contract_text = output_contract.read_text(encoding="utf-8", errors="ignore") if output_contract.exists() else ""
        combined = f"{skill_md}\n{contract_text}"
        if "evidence_token_id" not in combined:
            warnings.append(_issue("token_contract_not_documented", "SKILL.md", "search_skill_kb skills should document token-only evidence"))
        if "quote_text" in combined and not ("Do not" in combined or "must not" in combined):
            warnings.append(_issue("source_field_warning_weak", "references/output_contract.md", "quote_text is mentioned without a clear prohibition"))

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "facts": facts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a yxdp2 skill package against authoring sanity rules.")
    parser.add_argument("skill_dir", help="Path to a skill package directory")
    args = parser.parse_args(argv)
    result = validate_skill_package(args.skill_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
