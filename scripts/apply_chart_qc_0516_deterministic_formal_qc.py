#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = ROOT / "backend" / "app" / "chart_platform" / "method_packages" / "chart_qc_0516_v1"
REPORT_PATH = ROOT / "tasks" / "chart-qc-0516-deterministic-formal-qc-2026-05-16.json"

TARGET_PACKAGE_ID = "canonical-chart-qc-0516-package"
SUBSET_ID = "chart_qc_0516_formal_qc_pr2_v1"
MARKER_VERSION = "2026-05-16-v1"
DETERMINISTIC_SOURCE = "shandong_checklist"
REASONING_SCHEMA_PATHS = (
    "source/reasoning_schema.json",
    "compiled/runtime_bundle.json",
    "compiled/authoring_bundle.json",
)


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _load_json(path: str) -> Any:
    return json.loads((PACKAGE_ROOT / path).read_text(encoding="utf-8"))


def _write_json(path: str, value: Any) -> None:
    (PACKAGE_ROOT / path).write_bytes(_json_bytes(value))


def _reasoning_schema_from_payload(path: str, payload: dict[str, Any]) -> dict[str, Any]:
    if path == "source/reasoning_schema.json":
        return payload
    reasoning_schema = payload.get("reasoning_schema")
    if not isinstance(reasoning_schema, dict):
        raise RuntimeError(f"{path} does not contain a reasoning_schema object")
    return reasoning_schema


def _formal_marker() -> dict[str, Any]:
    return {
        "enabled": True,
        "version": MARKER_VERSION,
        "checker_type": "formal_qc",
        "engine": "document_field_hints_v1",
        "hint_source": "document_field_hints",
        "unresolved_action": "fallback_to_llm",
        "evidence_required": True,
        "clinical_meaning_inference_allowed": False,
    }


def _subset_summary(reasoning_schema: dict[str, Any]) -> dict[str, Any]:
    units: list[dict[str, Any]] = []
    checkpoint_ids: list[str] = []
    for unit in reasoning_schema.get("reasoning_units") or []:
        if not isinstance(unit, dict):
            continue
        ids = [
            str(cp.get("id") or "").strip()
            for cp in unit.get("checkpoints") or []
            if isinstance(cp, dict)
            and str(cp.get("source") or "").strip() == DETERMINISTIC_SOURCE
            and str(cp.get("id") or "").strip()
        ]
        if ids:
            units.append({
                "unit_id": unit.get("unit_id"),
                "unit_name": unit.get("unit_name"),
                "checkpoint_ids": ids,
                "checkpoint_count": len(ids),
            })
            checkpoint_ids.extend(ids)
    return {
        "schema_version": "chart-qc-formal-deterministic-subset/v1",
        "subset_id": SUBSET_ID,
        "marker_version": MARKER_VERSION,
        "execution_point": "run_reasoning_units.deterministic_hint_short_circuit",
        "checkpoint_source_filter": DETERMINISTIC_SOURCE,
        "engine": "document_field_hints_v1",
        "checker_type": "formal_qc",
        "hint_source": "document_field_hints",
        "deterministic_when": "A matching document field hint satisfies the configured confidence threshold.",
        "unresolved_action": "fallback_to_llm",
        "evidence_policy": "Deterministic findings must carry field-hint evidence; unresolved or unsupported checkpoints remain in the LLM batch.",
        "clinical_meaning_inference_allowed": False,
        "checkpoint_count": len(checkpoint_ids),
        "unit_count": len(units),
        "checkpoint_ids": checkpoint_ids,
        "units": units,
        "owned_compiled_rule_ids": [
            "chart_qc_0514_sd_required_sections_gate",
            "chart_qc_0514_sd_homepage_priority_rules",
            "chart_qc_0514_sd_timeliness_chain",
            "chart_qc_0514_sd_surgery_anesthesia_chain",
            "chart_qc_0514_sd_consent_chain",
            "chart_qc_0514_sd_orders_reports_nursing",
        ],
        "non_goals": [
            "Does not deterministically resolve semantic clinical-judgment checkpoints without field hints.",
            "Does not enable max_parallel=3 or max_parallel=4.",
        ],
    }


def _mark_reasoning_schema(reasoning_schema: dict[str, Any]) -> dict[str, Any]:
    marker = _formal_marker()
    marked_count = 0
    marked_units: set[str] = set()
    for unit in reasoning_schema.get("reasoning_units") or []:
        if not isinstance(unit, dict):
            continue
        for checkpoint in unit.get("checkpoints") or []:
            if not isinstance(checkpoint, dict):
                continue
            if str(checkpoint.get("source") or "").strip() != DETERMINISTIC_SOURCE:
                continue
            checkpoint["deterministic_formal_qc"] = dict(marker)
            marked_count += 1
            marked_units.add(str(unit.get("unit_id") or ""))

    reasoning_schema["formal_qc_deterministic_subset"] = _subset_summary(reasoning_schema)
    reasoning_schema.setdefault("deterministic_hint_policy", {})
    if isinstance(reasoning_schema["deterministic_hint_policy"], dict):
        reasoning_schema["deterministic_hint_policy"]["formal_qc_subset_id"] = SUBSET_ID
    return {
        "marked_checkpoint_count": marked_count,
        "marked_unit_count": len({unit_id for unit_id in marked_units if unit_id}),
    }


def _update_reasoning_schema_file(path: str) -> dict[str, Any]:
    payload = _load_json(path)
    if not isinstance(payload, dict):
        raise RuntimeError(f"{path} is not a JSON object")
    schema = _reasoning_schema_from_payload(path, payload)
    stats = _mark_reasoning_schema(schema)
    _write_json(path, payload)
    return stats


def _update_rule_pack() -> dict[str, Any]:
    rule_pack = _load_json("source/rule_pack.json")
    if not isinstance(rule_pack, dict):
        raise RuntimeError("source/rule_pack.json is not a JSON object")
    rule_pack["coverage_status"] = "compiled_snapshot_plus_formal_qc_marker_pr2"
    rule_pack["formal_qc_deterministic_subset"] = {
        "subset_id": SUBSET_ID,
        "execution_point": "run_reasoning_units.deterministic_hint_short_circuit",
        "runtime_source_of_truth": "source/reasoning_schema.json checkpoint deterministic_formal_qc markers",
        "rule_pack_runtime_enabled": False,
        "note": "This rule_pack remains metadata. Runtime short-circuiting is driven by checkpoint markers in reasoning_schema and field_hints.",
    }
    notes = list(rule_pack.get("notes") or [])
    pr2_note = "PR2 adds explicit formal-QC checkpoint markers; this rule pack documents ownership but is not the execution engine."
    if pr2_note not in notes:
        notes.append(pr2_note)
    rule_pack["notes"] = notes
    _write_json("source/rule_pack.json", rule_pack)
    return {"rule_count": len(rule_pack.get("rules") or [])}


def _package_files() -> dict[str, bytes]:
    return {
        path.relative_to(PACKAGE_ROOT).as_posix(): path.read_bytes()
        for path in sorted(PACKAGE_ROOT.rglob("*"))
        if path.is_file() and path.name not in {"checksums.json"}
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
    manifest["pr2_deterministic_formal_qc"] = {
        "subset_id": SUBSET_ID,
        "marker_version": MARKER_VERSION,
        "behavior_change_intent": "formal checkpoints may short-circuit LLM only when high-confidence field hints provide evidence; otherwise they fall back to LLM.",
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
    path_stats = {path: _update_reasoning_schema_file(path) for path in REASONING_SCHEMA_PATHS}
    rule_pack_stats = _update_rule_pack()
    manifest_stats = _rebuild_manifest_and_checksums()
    reasoning_schema = _load_json("source/reasoning_schema.json")
    subset = reasoning_schema.get("formal_qc_deterministic_subset") or {}
    report = {
        "schema_version": "chart-qc-0516-deterministic-formal-qc/v1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "package_id": TARGET_PACKAGE_ID,
        "subset_id": SUBSET_ID,
        "marker_version": MARKER_VERSION,
        "execution_point": subset.get("execution_point"),
        "checkpoint_source_filter": DETERMINISTIC_SOURCE,
        "path_stats": path_stats,
        "rule_pack": rule_pack_stats,
        "subset": {
            "checkpoint_count": subset.get("checkpoint_count"),
            "unit_count": subset.get("unit_count"),
            "owned_compiled_rule_ids": subset.get("owned_compiled_rule_ids"),
        },
        "package": manifest_stats,
        "safety": {
            "unresolved_action": subset.get("unresolved_action"),
            "evidence_policy": subset.get("evidence_policy"),
            "clinical_meaning_inference_allowed": subset.get("clinical_meaning_inference_allowed"),
            "max_parallel_unchanged": reasoning_schema.get("max_parallel") == 2,
        },
    }
    blocking: list[str] = []
    expected = int(subset.get("checkpoint_count") or 0)
    for path, stats in path_stats.items():
        if stats.get("marked_checkpoint_count") != expected:
            blocking.append(f"{path}:marked_checkpoint_count")
    if expected <= 0:
        blocking.append("subset_checkpoint_count")
    if manifest_stats["validation_issues"]:
        blocking.append("package_contract_validation")
    if reasoning_schema.get("max_parallel") != 2:
        blocking.append("max_parallel")
    report["verdict"] = {"status": "pass" if not blocking else "fail", "blocking": blocking}
    if write:
        REPORT_PATH.write_bytes(_json_bytes(report))
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply explicit deterministic formal-QC markers to the Chart-QC 0516 package.")
    parser.add_argument("--check", action="store_true", help="Apply in memory is not supported; use this to validate after a prior write.")
    args = parser.parse_args()
    if args.check:
        report = json.loads(REPORT_PATH.read_text(encoding="utf-8"))
    else:
        report = build_report(write=True)
    print(json.dumps({
        "status": report["verdict"]["status"],
        "blocking": report["verdict"]["blocking"],
        "subset_id": report["subset_id"],
        "checkpoint_count": report["subset"]["checkpoint_count"],
        "package_hash": report["package"]["package_hash"],
        "report_path": str(REPORT_PATH),
    }, ensure_ascii=False, indent=2))
    return 0 if report["verdict"]["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
