#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "backend" / "app" / "chart_platform" / "method_packages" / "chart_qc_0516_v1"
REPORT_PATH = ROOT / "tasks" / "chart-qc-0516-formal-rules-engine-2026-05-17.json"

TARGET_PACKAGE_ID = "canonical-chart-qc-0516-package"
RULE_SET_ID = "chart_qc_0516_formal_rules_v1"
MARKER_VERSION = "2026-05-16-v1"
FORMAL_RULES_SOURCE_PATH = "source/formal_rules.json"
FORMAL_RULES_COMPILED_PATH = "compiled/formal_rules.json"
REASONING_SCHEMA_PATHS = (
    "source/reasoning_schema.json",
    "compiled/runtime_bundle.json",
    "compiled/authoring_bundle.json",
)
FORMAL_ENGINE = "document_field_hints_v1"
FORMAL_FAIL_REASONS = [
    "empty_value",
    "placeholder_value",
    "invalid_placeholder",
    "missing_time_component",
    "all_care_days_empty",
    "rescue_counts_empty",
    "success_count_exceeds_total",
]
UNSAFE_PASS_REASONS = ["value_present"]


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _load_json(path: str) -> Any:
    return json.loads((PACKAGE_ROOT / path).read_text(encoding="utf-8"))


def _write_json(path: str, value: Any) -> None:
    target = PACKAGE_ROOT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(_json_bytes(value))


def _reasoning_schema_from_payload(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    if path == "source/reasoning_schema.json":
        return payload
    reasoning_schema = payload.get("reasoning_schema")
    if not isinstance(reasoning_schema, dict):
        raise RuntimeError(f"{path} does not contain a reasoning_schema object")
    return reasoning_schema


def _formal_marker(rule_id: str) -> dict[str, Any]:
    return {
        "enabled": True,
        "version": MARKER_VERSION,
        "checker_type": "formal_qc",
        "engine": FORMAL_ENGINE,
        "hint_source": "document_field_hints",
        "unresolved_action": "fallback_to_llm",
        "evidence_required": True,
        "clinical_meaning_inference_allowed": False,
        "formal_rule_id": rule_id,
        "formal_rules_ref": f"{FORMAL_RULES_SOURCE_PATH}#{rule_id}",
    }


def _stub_marker(rule_id: str) -> dict[str, Any]:
    return {
        "enabled": True,
        "engine": FORMAL_ENGINE,
        "formal_rule_id": rule_id,
    }


def _short_check(value: str, *, limit: int = 42) -> str:
    text = str(value or "").replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip("；，。 ") + "..."


def _formal_rule_id(checkpoint_id: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in checkpoint_id)
    return f"chart_qc_0516_formal_{safe}"


def _extract_formal_rules(reasoning_schema: dict[str, Any]) -> dict[str, Any]:
    existing = reasoning_schema.get("formal_rules")
    if isinstance(existing, dict) and isinstance(existing.get("rules"), list) and existing.get("rules"):
        return existing

    rules: list[dict[str, Any]] = []
    units: dict[str, dict[str, Any]] = {}
    for unit in reasoning_schema.get("reasoning_units") or []:
        if not isinstance(unit, dict):
            continue
        unit_id = str(unit.get("unit_id") or "").strip()
        unit_name = str(unit.get("unit_name") or "").strip()
        for checkpoint in unit.get("checkpoints") or []:
            if not isinstance(checkpoint, dict):
                continue
            marker = checkpoint.get("deterministic_formal_qc")
            if not isinstance(marker, dict) or marker.get("enabled") is not True:
                continue
            checkpoint_id = str(checkpoint.get("id") or "").strip()
            if not checkpoint_id:
                continue
            rule_id = _formal_rule_id(checkpoint_id)
            checkpoint_copy = dict(checkpoint)
            checkpoint_copy["formal_rule_id"] = rule_id
            checkpoint_copy["deterministic_formal_qc"] = _formal_marker(rule_id)
            rules.append({
                "formal_rule_id": rule_id,
                "checkpoint_id": checkpoint_id,
                "unit_id": unit_id,
                "unit_name": unit_name,
                "check": str(checkpoint.get("check") or ""),
                "field": str(checkpoint.get("field") or ""),
                "severity": str(checkpoint.get("severity") or ""),
                "source": str(checkpoint.get("source") or ""),
                "rule_ref": str(checkpoint.get("rule_ref") or ""),
                "reference": str(checkpoint.get("reference") or ""),
                "suggestion": str(checkpoint.get("suggestion") or ""),
                "single_reject": bool(checkpoint.get("single_reject")),
                "marker_version": MARKER_VERSION,
                "checkpoint": checkpoint_copy,
                "execution": {
                    "engine": FORMAL_ENGINE,
                    "hint_source": "document_field_hints",
                    "item_id": checkpoint_id,
                    "review_to_fail_reasons": FORMAL_FAIL_REASONS,
                    "review_to_fail_min_confidence": "medium",
                    "unsafe_pass_reasons": UNSAFE_PASS_REASONS,
                    "evidence_required": True,
                    "unresolved_action": "fallback_to_llm",
                },
            })
            unit_entry = units.setdefault(unit_id, {
                "unit_id": unit_id,
                "unit_name": unit_name,
                "formal_rule_ids": [],
            })
            unit_entry["formal_rule_ids"].append(rule_id)

    return {
        "schema_version": "chart-qc-formal-rules/v1",
        "package_id": TARGET_PACKAGE_ID,
        "rule_set_id": RULE_SET_ID,
        "compiled_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "source": {
            "kind": "reasoning_schema.deterministic_formal_qc",
            "marker_version": MARKER_VERSION,
        },
        "runtime": {
            "execution_point": "run_reasoning_units.formal_rules_engine",
            "engine": FORMAL_ENGINE,
            "fallback": "expand_formal_rule_checkpoint_then_llm",
            "evidence_policy": "deterministic issues require a case evidence quote",
            "clinical_meaning_inference_allowed": False,
        },
        "rules": rules,
        "units": list(units.values()),
    }


def _stub_checkpoint(rule: dict[str, Any]) -> dict[str, Any]:
    rule_id = str(rule.get("formal_rule_id") or "").strip()
    checkpoint_id = str(rule.get("checkpoint_id") or "").strip()
    return {
        "id": checkpoint_id,
        "check": f"形式质控代码规则：{checkpoint_id}",
        "severity": str(rule.get("severity") or ""),
        "source": "formal_rules",
        "formal_rule_id": rule_id,
        "formal_rules_ref": f"{FORMAL_RULES_SOURCE_PATH}#{rule_id}",
        "deterministic_formal_qc": _stub_marker(rule_id),
    }


def _apply_formal_rules_to_schema(reasoning_schema: dict[str, Any], formal_rules: dict[str, Any]) -> dict[str, Any]:
    rules_by_checkpoint = {
        str(rule.get("checkpoint_id") or "").strip(): rule
        for rule in formal_rules.get("rules") or []
        if isinstance(rule, dict) and str(rule.get("checkpoint_id") or "").strip()
    }
    stubbed = 0
    stubbed_units: set[str] = set()
    for unit in reasoning_schema.get("reasoning_units") or []:
        if not isinstance(unit, dict):
            continue
        next_checkpoints: list[dict[str, Any]] = []
        for checkpoint in unit.get("checkpoints") or []:
            if not isinstance(checkpoint, dict):
                continue
            checkpoint_id = str(checkpoint.get("id") or "").strip()
            rule = rules_by_checkpoint.get(checkpoint_id)
            if rule is None:
                next_checkpoints.append(checkpoint)
                continue
            next_checkpoints.append(_stub_checkpoint(rule))
            stubbed += 1
            stubbed_units.add(str(unit.get("unit_id") or ""))
        unit["checkpoints"] = next_checkpoints

    reasoning_schema["formal_rules"] = formal_rules
    reasoning_schema["formal_qc_deterministic_subset"] = {
        "schema_version": "chart-qc-formal-deterministic-subset/v2",
        "subset_id": "chart_qc_0516_formal_qc_pr2_v1",
        "rule_set_id": RULE_SET_ID,
        "marker_version": MARKER_VERSION,
        "execution_point": "run_reasoning_units.formal_rules_engine",
        "checkpoint_source_filter": "formal_rules",
        "engine": FORMAL_ENGINE,
        "checker_type": "formal_qc",
        "hint_source": "document_field_hints",
        "deterministic_when": "A compiled formal rule matches an evidence-backed document field hint.",
        "unresolved_action": "fallback_to_llm",
        "evidence_policy": "Deterministic findings must carry field-hint evidence; unresolved formal rules are expanded from formal_rules and remain in the LLM batch.",
        "clinical_meaning_inference_allowed": False,
        "checkpoint_count": len(rules_by_checkpoint),
        "unit_count": len([item for item in formal_rules.get("units") or [] if isinstance(item, dict)]),
        "formal_rules_file": FORMAL_RULES_SOURCE_PATH,
        "compiled_formal_rules_file": FORMAL_RULES_COMPILED_PATH,
        "owned_compiled_rule_ids": [
            "chart_qc_0514_sd_required_sections_gate",
            "chart_qc_0514_sd_homepage_priority_rules",
            "chart_qc_0514_sd_timeliness_chain",
            "chart_qc_0514_sd_surgery_anesthesia_chain",
            "chart_qc_0514_sd_consent_chain",
            "chart_qc_0514_sd_orders_reports_nursing",
        ],
    }
    return {
        "formal_rule_count": len(rules_by_checkpoint),
        "stubbed_checkpoint_count": stubbed,
        "stubbed_unit_count": len({item for item in stubbed_units if item}),
    }


def _package_files() -> dict[str, bytes]:
    return {
        path.relative_to(PACKAGE_ROOT).as_posix(): path.read_bytes()
        for path in sorted(PACKAGE_ROOT.rglob("*"))
        if path.is_file() and path.name != "checksums.json"
    }


def _rebuild_manifest_and_checksums() -> dict[str, Any]:
    from app.services.portable_method_package_contract import (
        build_checksums_manifest,
        compute_package_hash,
        sha256_uri,
        validate_portable_package_files,
    )

    manifest = _load_json("skill.pkg.json")
    if not isinstance(manifest, dict):
        raise RuntimeError("skill.pkg.json is not a JSON object")
    files = _package_files()
    manifest["files"] = [
        {"path": path, "sha256": sha256_uri(payload)}
        for path, payload in sorted(files.items())
        if path != "skill.pkg.json"
    ]
    manifest["pr3_formal_rules_engine"] = {
        "rule_set_id": RULE_SET_ID,
        "source_file": FORMAL_RULES_SOURCE_PATH,
        "compiled_file": FORMAL_RULES_COMPILED_PATH,
        "behavior_change_intent": "formal QC checkpoints are stored as package formal rules and expanded only for deterministic execution or LLM fallback.",
    }
    manifest["package_hash"] = "sha256:pending"
    files["skill.pkg.json"] = _json_bytes(manifest)
    checksums = build_checksums_manifest(files)
    (PACKAGE_ROOT / "checksums.json").write_bytes(_json_bytes(checksums))
    files["checksums.json"] = _json_bytes(checksums)
    manifest["package_hash"] = compute_package_hash(files)
    (PACKAGE_ROOT / "skill.pkg.json").write_bytes(_json_bytes(manifest))
    files["skill.pkg.json"] = _json_bytes(manifest)
    issues = [issue.to_payload() for issue in validate_portable_package_files(files)]
    return {
        "package_hash": manifest["package_hash"],
        "validation_issues": issues,
        "file_count": len(files),
    }


def build_report(*, write: bool) -> dict[str, Any]:
    source_schema = _load_json("source/reasoning_schema.json")
    if not isinstance(source_schema, dict):
        raise RuntimeError("source/reasoning_schema.json is not a JSON object")
    formal_rules = _extract_formal_rules(source_schema)
    _write_json(FORMAL_RULES_SOURCE_PATH, formal_rules)
    compiled_formal_rules = dict(formal_rules)
    compiled_formal_rules["schema_version"] = "chart-qc-compiled-formal-rules/v1"
    compiled_formal_rules["compiled_from"] = FORMAL_RULES_SOURCE_PATH
    _write_json(FORMAL_RULES_COMPILED_PATH, compiled_formal_rules)

    path_stats: dict[str, dict[str, Any]] = {}
    for path in REASONING_SCHEMA_PATHS:
        payload = _load_json(path)
        if not isinstance(payload, dict):
            raise RuntimeError(f"{path} is not a JSON object")
        schema = _reasoning_schema_from_payload(path, payload)
        path_stats[path] = _apply_formal_rules_to_schema(schema, formal_rules)
        if path == "compiled/runtime_bundle.json":
            payload["formal_rules"] = compiled_formal_rules
        if path == "compiled/authoring_bundle.json":
            payload["formal_rules"] = formal_rules
        _write_json(path, payload)

    rule_pack = _load_json("source/rule_pack.json")
    if isinstance(rule_pack, dict):
        rule_pack["coverage_status"] = "compiled_snapshot_plus_formal_rules_engine"
        rule_pack["formal_qc_deterministic_subset"] = {
            "subset_id": "chart_qc_0516_formal_qc_pr2_v1",
            "rule_set_id": RULE_SET_ID,
            "execution_point": "run_reasoning_units.formal_rules_engine",
            "runtime_source_of_truth": FORMAL_RULES_SOURCE_PATH,
            "rule_pack_runtime_enabled": True,
            "note": "Formal checkpoints are stored in source/formal_rules.json; reasoning units keep lightweight stubs and expand only when runtime fallback needs LLM context.",
        }
        notes = list(rule_pack.get("notes") or [])
        notes = [item for item in notes if "not the execution engine" not in str(item)]
        new_note = "PR3 extracts formal-QC checkpoints into source/formal_rules.json and enables the runtime formal_rules_engine path."
        if new_note not in notes:
            notes.append(new_note)
        rule_pack["notes"] = notes
        _write_json("source/rule_pack.json", rule_pack)

    manifest_stats = _rebuild_manifest_and_checksums()
    report = {
        "schema_version": "chart-qc-0516-formal-rules-engine/v1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "package_id": TARGET_PACKAGE_ID,
        "rule_set_id": RULE_SET_ID,
        "formal_rule_count": len(formal_rules.get("rules") or []),
        "formal_unit_count": len(formal_rules.get("units") or []),
        "path_stats": path_stats,
        "package": manifest_stats,
        "runtime_behavior": {
            "benefit_scope": "explicit deterministic_formal_qc markers; current package beneficiary is Chart-QC 0516",
            "other_skills": "unchanged unless they add formal_rules plus explicit formal-rule checkpoint stubs",
            "llm_prompt_effect": "formal rule stubs are expanded only for unresolved fallback, not for deterministic resolved checkpoints",
        },
    }
    blocking: list[str] = []
    if report["formal_rule_count"] != 67:
        blocking.append("formal_rule_count")
    for path, stats in path_stats.items():
        if stats.get("formal_rule_count") != stats.get("stubbed_checkpoint_count"):
            blocking.append(f"{path}:stubbed_checkpoint_count")
    if manifest_stats["validation_issues"]:
        blocking.append("package_validation")
    report["verdict"] = {"status": "pass" if not blocking else "fail", "blocking": blocking}
    if write:
        REPORT_PATH.write_bytes(_json_bytes(report))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Compile Chart-QC 0516 formal-QC checkpoints into package formal_rules.")
    parser.add_argument("--check", action="store_true", help="Read the existing report instead of regenerating files.")
    args = parser.parse_args()
    report = json.loads(REPORT_PATH.read_text(encoding="utf-8")) if args.check else build_report(write=True)
    print(json.dumps({
        "status": report["verdict"]["status"],
        "blocking": report["verdict"]["blocking"],
        "formal_rule_count": report["formal_rule_count"],
        "package_hash": report["package"]["package_hash"],
        "report_path": str(REPORT_PATH),
    }, ensure_ascii=False, indent=2))
    return 0 if report["verdict"]["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
