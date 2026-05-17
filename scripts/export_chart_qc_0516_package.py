#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = ROOT / "backend"
PACKAGE_ROOT = BACKEND_ROOT / "app" / "chart_platform" / "method_packages" / "chart_qc_0516_v1"
REPORT_PATH = ROOT / "tasks" / "chart-qc-0516-package-equivalence-2026-05-16.json"

SOURCE_SKILL_ID = "6be6d766-3256-4128-9749-39808aaddf08"
SOURCE_VERSION_ID = "7ff2b03e-430f-4977-b6a4-20e56aafb7ae"
SOURCE_METHOD_HASH = "fed9007e2aa880559a7169685e184fee156425bb01955a498959a183d94da14d"
TARGET_PACKAGE_ID = "canonical-chart-qc-0516-package"
TARGET_PACKAGE_VERSION_ID = "canonical-chart-qc-0516-package-v1"


def _json_load(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return default


def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _text_bytes(value: str) -> bytes:
    return value.encode("utf-8")


def _sha256_uri(payload: bytes) -> str:
    from app.services.portable_method_package_contract import sha256_uri

    return sha256_uri(payload)


def _package_hash(files: dict[str, bytes]) -> str:
    from app.services.portable_method_package_contract import compute_package_hash

    return compute_package_hash(files)


def _checksums(files: dict[str, bytes]) -> dict[str, Any]:
    from app.services.portable_method_package_contract import build_checksums_manifest

    return build_checksums_manifest(files)


def _validate(files: dict[str, bytes]) -> list[dict[str, Any]]:
    from app.services.portable_method_package_contract import validate_portable_package_files

    return [issue.to_payload() for issue in validate_portable_package_files(files)]


def _fetch_source(conn: Any) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT
          sv.skill_version_id, sv.skill_id, sv.version_label, sv.method_version,
          sv.method_compile_hash, sv.runtime_adapter, sv.runtime_mode, sv.package_id,
          sv.bundle_root_path, sv.reasoning_schema_json, sv.runtime_bundle_json,
          sv.authoring_bundle_json, sv.compiled_dsl_json, sv.launch_contract_json,
          sv.skill_config_json, sv.section_schema_json, sv.facts_contract_json,
          sv.report_template_json, sv.authoring_meta_json, sv.logic_notes,
          s.skill_name, s.capability_type, s.skill_scope, s.execution_profile
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_version_id = %s
        """,
        (SOURCE_VERSION_ID,),
    ).fetchone()
    if not row:
        raise RuntimeError(f"source skill version not found: {SOURCE_VERSION_ID}")
    return dict(row)


def _fetch_kb_visibility(conn: Any, titles: list[str]) -> list[dict[str, Any]]:
    if not titles:
        return []
    rows = conn.execute(
        """
        SELECT doc_id, doc_title, visibility_scope, is_searchable
        FROM kb_documents
        WHERE doc_title = ANY(%s)
        ORDER BY doc_title, doc_id
        """,
        (titles,),
    ).fetchall()
    return [dict(row) for row in rows]


def _source_rule_pack(compiled_dsl: dict[str, Any]) -> dict[str, Any]:
    rules: list[dict[str, Any]] = []
    for raw in compiled_dsl.get("rules") or []:
        if not isinstance(raw, dict):
            continue
        rule_id = str(raw.get("rule_id") or raw.get("source_rule_id") or "").strip()
        if not rule_id:
            continue
        rules.append({
            "rule_id": rule_id,
            "rule_name": raw.get("checkpoint") or rule_id,
            "checker_type": "compiled_dsl_snapshot",
            "dimension": raw.get("rule_type") or "compiled_gate",
            "emits_finding": raw.get("emits_finding") is not False,
            "runtime_enabled": False,
            "severity": raw.get("severity") or "info",
            "source_compiled_rule": {
                "checkpoint": raw.get("checkpoint"),
                "condition": raw.get("condition"),
                "source_rule_id": raw.get("source_rule_id"),
                "rule_type": raw.get("rule_type"),
            },
        })
    return {
        "schema_version": "clinical-rule-pack/v1",
        "rule_pack_id": "chart_qc_0516_snapshot_v1",
        "review_type": "chart_qc_case_review",
        "product_id": "chart_qc_case_review",
        "coverage_status": "compiled_snapshot_equivalence_pr1",
        "dimensions": sorted({str(rule.get("dimension") or "compiled_gate") for rule in rules}),
        "rule_pack_schema": {
            "arbitrary_code_allowed": False,
            "evaluation_model": "compiled_dsl_snapshot_v1",
            "allowed_ops": ["catalog_checker"],
        },
        "rules": rules,
        "notes": [
            "PR1 is an equivalence snapshot. These source rules are not a deterministic execution engine.",
            "Runtime behavior is preserved by compiled/compiled_dsl.json and the copied runtime bundle.",
        ],
    }


def _input_contract() -> dict[str, Any]:
    return {
        "schema_version": "clinical-input-contract/v1",
        "input_kind": "case_pdf",
        "requires_upload": True,
        "accepted_file_types": ["pdf"],
        "disallowed_file_types": ["xlsx", "xls", "csv"],
        "max_files_per_run": 1,
        "case_document": {
            "required": True,
            "semantic": "inpatient_medical_record_pdf",
            "deidentified_examples_only": True,
        },
    }


def _parser_preset(section_schema: dict[str, Any]) -> dict[str, Any]:
    schema_id = str(section_schema.get("schema_id") or "shandong_inpatient_cn_v1")
    return {
        "schema_version": "chart-section-parser-preset/v1",
        "parser_id": "chart_qc_section_parser_0516_v1",
        "section_schema_preset_id": schema_id,
        "source_schema_id": schema_id,
        "document_role_strategy": "section_heading_and_synonym_match",
        "required_section_roles": [
            "admission_record",
            "initial_progress_note",
            "discharge_record",
        ],
        "fallback_strategy": "preserve_unclassified_sections_with_quotes",
    }


def _authoring_meta(source: dict[str, Any], source_authoring_meta: dict[str, Any]) -> dict[str, Any]:
    meta = dict(source_authoring_meta)
    meta["schema_version"] = "clinical-authoring-meta/v1"
    meta["authoring_source"] = "db_published_snapshot"
    meta["method_owner"] = meta.get("method_owner") or "clinical-platform"
    meta["pilot_status"] = meta.get("pilot_status") or "pilot"
    meta["source_skill_id"] = source["skill_id"]
    meta["source_skill_version_id"] = source["skill_version_id"]
    meta["source_skill_name"] = source["skill_name"]
    meta["target_skill_name"] = "病历质控0516"
    meta["target_package_id"] = TARGET_PACKAGE_ID
    meta["pr1_equivalence_snapshot"] = True
    return meta


def _skill_md() -> str:
    return """---
name: "病历质控0516"
description: "基于当前 published 病历质控0514 等价快照生成的 package-backed 住院病历 PDF 质控方法包。"
execution_profile: "medical_strict"
category: "record"
review_type: "chart_qc_case_review"
capability_type: "chart_qc"
skill_scope: "case"
runtime_adapter: "clinical_case"
portable_package: true
---

# 病历质控0516

本 Method Package 是 `病历质控0514` 当前 published runtime payload 的 package-backed 等价快照。PR1 不改变临床语义、不新增 deterministic 规则、不调整 max_parallel。

## 输入

- 单份住院病历 PDF。
- 不接受 Excel、CSV 或多文件批量输入。

## 方法边界

- 当前版本保留 0514 的 35 个 reasoning units、`max_parallel = 2`、JSON stability contracts、retry/audit/progress/cancel 相关元数据。
- PR1 的 examples/expected_outputs 是 PHI-free stubs，仅用于 package schema validation；真实 PHI 样例与 clinical signoff 留到后续受控验证。
- 形式质控 deterministic 子集将在 PR2 之后通过独立 architecture note 设计；本 package 现在仍以 0514 runtime 等价为唯一目标。
"""


def _known_limits() -> str:
    return """# 病历质控0516 Known Limits

- PR1 is an equivalence snapshot of the current published `病历质控0514` runtime payload.
- The package is not yet a deterministic formal-QC engine.
- The source `rule_pack.json` is a compiled-rule snapshot projection; executable behavior remains in the copied compiled/runtime artifacts.
- JSON stability contract version `2026-05-15-v1` is preserved, not upgraded, in PR1.
- Examples and expected outputs are PHI-free stubs.
"""


def _example_input() -> dict[str, Any]:
    return {
        "schema_version": "clinical-example-input/v1",
        "example_id": "chart_qc_0516_sample_001",
        "input_kind": "case_pdf",
        "deidentified": True,
        "source_file_ref": "external_deidentified_inpatient_record.pdf",
        "privacy_note": "Metadata-only package validation stub; no patient row values or PDF text are included.",
        "accepted_file_types": ["pdf"],
        "max_files_per_run": 1,
    }


def _expected_output() -> dict[str, Any]:
    return {
        "schema_version": "clinical-expected-output/v1",
        "example_id": "chart_qc_0516_sample_001",
        "assertions": [
            {
                "assertion_id": "report_section_present_summary",
                "kind": "report_section_present",
                "args": {"section": "summary"},
                "expected": True,
            },
            {
                "assertion_id": "finding_count_at_least_zero",
                "kind": "finding_count_at_least",
                "args": {"minimum": 0},
                "expected": True,
            },
        ],
    }


def _signoff() -> dict[str, Any]:
    return {
        "schema_version": "clinical-signoff/v1",
        "product_validation_status": "pending",
        "clinical_decision_status": "pending",
        "signed_by": None,
        "signed_at": None,
        "notes": "PR1 package snapshot only; clinical deterministic-subset signoff is deferred.",
    }


def _dependencies(source: dict[str, Any], kb_rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    reference_titles = sorted(set(_json_load(source["reasoning_schema_json"], {}).get("reference_kb_titles") or []))
    kb_dependencies = {
        "schema_version": "kb-dependencies/v1",
        "freeze_status": "not_frozen_pr1",
        "reason": "Current published 0514 stores reference KB titles in reasoning_schema, not immutable doc_id pins. PR4/exposure must freeze doc_ids before live API exposure.",
        "reference_kb_titles": reference_titles,
        "db_visible_title_matches": kb_rows,
        "dependencies": [],
    }
    return {
        "capabilities": {
            "schema_version": "package-capabilities/v1",
            "capabilities": ["chart_qc", "clinical_case", "case_pdf", "llm_reasoning"],
            "non_capabilities": ["clinical_table_batch", "spreadsheet_input", "max_parallel_3_or_4"],
        },
        "runtime_dependencies": {
            "schema_version": "runtime-dependencies/v1",
            "runtime_adapter": "clinical_case",
            "execution_profile": "medical_strict",
            "requires": ["postgres", "redis_worker", "llm_provider", "pdf_parser"],
            "preserved_from_source_version": SOURCE_VERSION_ID,
        },
        "kb_dependencies": kb_dependencies,
        "package_dependency_report": {
            "schema_version": "package-dependency-report/v1",
            "status": "pr1_snapshot",
            "notes": [
                "No immutable production kb_doc_ids are frozen in PR1.",
                "External exposure must pin kb_doc_ids before go-live.",
            ],
        },
    }


def _artifact_files(source: dict[str, Any], kb_rows: list[dict[str, Any]]) -> dict[str, bytes]:
    reasoning_schema = _json_load(source["reasoning_schema_json"], {})
    compiled_dsl = _json_load(source["compiled_dsl_json"], {})
    runtime_bundle = _json_load(source["runtime_bundle_json"], {})
    authoring_bundle = _json_load(source["authoring_bundle_json"], {})
    launch_contract = _json_load(source["launch_contract_json"], {})
    skill_config = _json_load(source["skill_config_json"], {})
    section_schema = _json_load(source["section_schema_json"], {})
    facts_contract = _json_load(source["facts_contract_json"], {})
    report_template = _json_load(source["report_template_json"], {})
    source_authoring_meta = _json_load(source["authoring_meta_json"], {})
    deps = _dependencies(source, kb_rows)

    files: dict[str, bytes] = {
        "SKILL.md": _text_bytes(_skill_md()),
        "compiled/authoring_bundle.json": _json_bytes(authoring_bundle),
        "compiled/compiled_dsl.json": _json_bytes(compiled_dsl),
        "compiled/launch_contract.json": _json_bytes(launch_contract),
        "compiled/runtime_bundle.json": _json_bytes(runtime_bundle),
        "dependencies/capabilities.json": _json_bytes(deps["capabilities"]),
        "dependencies/kb_dependencies.json": _json_bytes(deps["kb_dependencies"]),
        "dependencies/package_dependency_report.json": _json_bytes(deps["package_dependency_report"]),
        "dependencies/runtime_dependencies.json": _json_bytes(deps["runtime_dependencies"]),
        "examples/chart_qc_0516_sample_001.input.json": _json_bytes(_example_input()),
        "expected_outputs/chart_qc_0516_sample_001.expected.json": _json_bytes(_expected_output()),
        "signoff/clinical_signoff.json": _json_bytes(_signoff()),
        "source/authoring_meta.json": _json_bytes(_authoring_meta(source, source_authoring_meta)),
        "source/facts_contract.json": _json_bytes(facts_contract),
        "source/input_contract.json": _json_bytes(_input_contract()),
        "source/known_limits.md": _text_bytes(_known_limits()),
        "source/parser_preset.json": _json_bytes(_parser_preset(section_schema)),
        "source/reasoning_schema.json": _json_bytes(reasoning_schema),
        "source/report_template.json": _json_bytes(report_template),
        "source/rule_pack.json": _json_bytes(_source_rule_pack(compiled_dsl)),
        "source/section_schema.json": _json_bytes(section_schema),
        "source/skill_config.json": _json_bytes(skill_config),
    }
    manifest = _manifest(source, files, package_hash="sha256:pending")
    files["skill.pkg.json"] = _json_bytes(manifest)
    checksums = _checksums(files)
    files["checksums.json"] = _json_bytes(checksums)
    manifest["package_hash"] = _package_hash(files)
    files["skill.pkg.json"] = _json_bytes(manifest)
    return files


def _manifest(source: dict[str, Any], files: dict[str, bytes], *, package_hash: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    file_entries = [
        {"path": path, "sha256": _sha256_uri(payload)}
        for path, payload in sorted(files.items())
        if path != "checksums.json"
    ]
    source_hash = str(source.get("method_compile_hash") or SOURCE_METHOD_HASH).strip()
    if not source_hash.startswith("sha256:"):
        source_hash = f"sha256:{source_hash}"
    return {
        "schema_version": "portable-skill-package/v2",
        "export_kind": "portable_method_package",
        "export_mode": "portable",
        "pack_format": "clinical_method_bundle",
        "exported_at": now,
        "package_hash": package_hash,
        "method": {
            "product_id": "chart_qc_case_review",
            "method_type": "chart_qc_case_review",
            "runtime_adapter": "clinical_case",
            "capability_type": "chart_qc",
            "human_review_required": True,
        },
        "source_skill": {
            "skill_id": TARGET_PACKAGE_ID,
            "skill_kind": "package",
            "skill_code": "platform-chart-qc-0516-v1",
            "skill_name": "病历质控0516",
            "domain_engine": "clinical",
            "execution_profile": "medical_strict",
            "source_of_truth": "published_db_snapshot",
            "source_skill_id": source["skill_id"],
            "source_skill_name": source["skill_name"],
        },
        "source_version": {
            "skill_version_id": TARGET_PACKAGE_VERSION_ID,
            "version_label": "v1.0.0-package-snapshot",
            "method_version": "chart-qc-0516-package-snapshot/v1.0.0",
            "method_compile_hash": source_hash,
            "is_published": False,
            "source_skill_version_id": source["skill_version_id"],
            "source_version_label": source["version_label"],
        },
        "source_environment": {
            "app": "yxdp2",
            "runtime_contract_version": "v2",
            "generated_by": "scripts/export_chart_qc_0516_package.py",
        },
        "dependencies": {
            "capabilities_file": "dependencies/capabilities.json",
            "kb_dependencies_file": "dependencies/kb_dependencies.json",
            "package_dependency_report_file": "dependencies/package_dependency_report.json",
            "runtime_dependencies_file": "dependencies/runtime_dependencies.json",
        },
        "files": file_entries,
        "pr1_equivalence": {
            "source_skill_id": source["skill_id"],
            "source_skill_version_id": source["skill_version_id"],
            "behavior_change_intent": "none",
        },
    }


def _write_files(files: dict[str, bytes], root: Path) -> None:
    if root.exists():
        shutil.rmtree(root)
    for rel_path, payload in files.items():
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)


def _unit_ids(schema: dict[str, Any]) -> list[str]:
    return [str(unit.get("unit_id")) for unit in schema.get("reasoning_units") or [] if isinstance(unit, dict)]


def _json_contract_units(schema: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for unit in schema.get("reasoning_units") or []:
        if not isinstance(unit, dict):
            continue
        contract = unit.get("json_stability_contract")
        if contract:
            result[str(unit.get("unit_id"))] = contract
    return result


def _rule_signature(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "rule_id": rule.get("rule_id"),
        "emits_finding": rule.get("emits_finding"),
        "severity": rule.get("severity"),
        "rule_type": rule.get("rule_type"),
        "source_rule_id": rule.get("source_rule_id"),
    }


def _sha_file_payload(payload: bytes) -> str:
    from app.services.portable_method_package_contract import sha256_uri

    return sha256_uri(payload)


def _equivalence_report(
    source: dict[str, Any],
    files: dict[str, bytes],
    validation_issues: list[dict[str, Any]],
    *,
    registered_package: dict[str, Any] | None,
) -> dict[str, Any]:
    source_reasoning = _json_load(source["reasoning_schema_json"], {})
    package_reasoning = json.loads(files["source/reasoning_schema.json"].decode("utf-8"))
    source_compiled = _json_load(source["compiled_dsl_json"], {})
    package_compiled = json.loads(files["compiled/compiled_dsl.json"].decode("utf-8"))
    source_rules = [_rule_signature(rule) for rule in source_compiled.get("rules") or [] if isinstance(rule, dict)]
    package_rules = [_rule_signature(rule) for rule in package_compiled.get("rules") or [] if isinstance(rule, dict)]

    exact_copy_paths = {
        "reasoning_schema": ("reasoning_schema_json", "source/reasoning_schema.json"),
        "compiled_dsl": ("compiled_dsl_json", "compiled/compiled_dsl.json"),
        "runtime_bundle": ("runtime_bundle_json", "compiled/runtime_bundle.json"),
        "authoring_bundle": ("authoring_bundle_json", "compiled/authoring_bundle.json"),
        "launch_contract": ("launch_contract_json", "compiled/launch_contract.json"),
        "section_schema": ("section_schema_json", "source/section_schema.json"),
        "facts_contract": ("facts_contract_json", "source/facts_contract.json"),
        "report_template": ("report_template_json", "source/report_template.json"),
        "skill_config": ("skill_config_json", "source/skill_config.json"),
    }
    copy_checks: dict[str, Any] = {}
    for label, (column, path) in exact_copy_paths.items():
        source_payload = _json_bytes(_json_load(source[column], {}))
        package_payload = files[path]
        copy_checks[label] = {
            "source_sha256": _sha_file_payload(source_payload),
            "package_sha256": _sha_file_payload(package_payload),
            "matches": source_payload == package_payload,
            "package_path": path,
        }

    source_contracts = _json_contract_units(source_reasoning)
    package_contracts = _json_contract_units(package_reasoning)
    report = {
        "schema_version": "chart-qc-0516-package-equivalence/v1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "source": {
            "skill_id": source["skill_id"],
            "skill_name": source["skill_name"],
            "skill_version_id": source["skill_version_id"],
            "version_label": source["version_label"],
            "method_version": source["method_version"],
            "method_compile_hash": source["method_compile_hash"],
            "runtime_adapter": source["runtime_adapter"],
            "runtime_mode": source["runtime_mode"],
            "package_id": source["package_id"],
        },
        "target": {
            "package_id": TARGET_PACKAGE_ID,
            "package_root": str(PACKAGE_ROOT.relative_to(ROOT)),
            "manifest_package_hash": json.loads(files["skill.pkg.json"].decode("utf-8"))["package_hash"],
        },
        "checks": {
            "package_contract_validation": {
                "passed": not validation_issues,
                "issues": validation_issues,
            },
            "reasoning_unit_count": {
                "source": len(_unit_ids(source_reasoning)),
                "package": len(_unit_ids(package_reasoning)),
                "matches": len(_unit_ids(source_reasoning)) == len(_unit_ids(package_reasoning)) == 35,
            },
            "reasoning_unit_ids": {
                "matches": sorted(_unit_ids(source_reasoning)) == sorted(_unit_ids(package_reasoning)),
                "missing_from_package": sorted(set(_unit_ids(source_reasoning)) - set(_unit_ids(package_reasoning))),
                "extra_in_package": sorted(set(_unit_ids(package_reasoning)) - set(_unit_ids(source_reasoning))),
            },
            "max_parallel": {
                "source": source_reasoning.get("max_parallel"),
                "package": package_reasoning.get("max_parallel"),
                "matches": source_reasoning.get("max_parallel") == package_reasoning.get("max_parallel") == 2,
            },
            "json_stability_contracts": {
                "source_count": len(source_contracts),
                "package_count": len(package_contracts),
                "unit_ids_match": sorted(source_contracts) == sorted(package_contracts),
                "payloads_match": source_contracts == package_contracts,
                "unit_ids": sorted(package_contracts),
            },
            "compiled_rule_signatures": {
                "source_count": len(source_rules),
                "package_count": len(package_rules),
                "matches": source_rules == package_rules,
                "source": source_rules,
                "package": package_rules,
            },
            "exact_copy_artifacts": copy_checks,
            "method_hash_policy": {
                "source_bare_hash": source["method_compile_hash"],
                "manifest_method_compile_hash": json.loads(files["skill.pkg.json"].decode("utf-8"))["source_version"]["method_compile_hash"],
                "note": "PR1 preserves the published semantic hash with sha256: prefix; package_hash records package file contents separately.",
            },
            "db_package_registration": registered_package or {"registered": False},
        },
    }
    blocking = []
    for key in ("reasoning_unit_count", "reasoning_unit_ids", "max_parallel"):
        if not report["checks"][key]["matches"]:
            blocking.append(key)
    if not report["checks"]["json_stability_contracts"]["unit_ids_match"] or not report["checks"]["json_stability_contracts"]["payloads_match"]:
        blocking.append("json_stability_contracts")
    if not report["checks"]["compiled_rule_signatures"]["matches"]:
        blocking.append("compiled_rule_signatures")
    if validation_issues:
        blocking.append("package_contract_validation")
    report["verdict"] = {
        "status": "pass" if not blocking else "fail",
        "blocking": blocking,
    }
    return report


def _register_package(conn: Any, files: dict[str, bytes]) -> dict[str, Any]:
    from app.core.database import dumps_json, execute, utc_now_iso

    manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
    checksums = json.loads(files["checksums.json"].decode("utf-8"))
    now = utc_now_iso()
    existing = conn.execute(
        "SELECT package_id FROM skill_packages WHERE package_id = %s",
        (TARGET_PACKAGE_ID,),
    ).fetchone()
    params = (
        "system",
        "repo_canonical_method_package",
        "chart_qc_case_review",
        "chart_platform/method_packages/chart_qc_0516_v1",
        "clinical_method_bundle",
        str(PACKAGE_ROOT),
        dumps_json(manifest),
        dumps_json(checksums.get("files") or []),
        "compatible",
        dumps_json({"portable_package": {"status": "compatible", "schema_version": manifest.get("schema_version")}}),
        "staged",
        now,
        TARGET_PACKAGE_ID,
    )
    if existing:
        execute(
            conn,
            """
            UPDATE skill_packages
            SET owner_user_id = %s,
                source_type = %s,
                source_ref = %s,
                source_path = %s,
                pack_format = %s,
                bundle_root_path = %s,
                manifest_json = %s,
                file_manifest_json = %s,
                compatibility_status = %s,
                compatibility_report_json = %s,
                import_status = %s,
                updated_at = %s
            WHERE package_id = %s
            """,
            params,
        )
        action = "updated"
    else:
        execute(
            conn,
            """
            INSERT INTO skill_packages(
              owner_user_id, source_type, source_ref, source_path, pack_format,
              bundle_root_path, manifest_json, file_manifest_json, compatibility_status,
              compatibility_report_json, import_status, updated_at, package_id, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            params + (now,),
        )
        action = "inserted"
    conn.commit()
    return {
        "registered": True,
        "action": action,
        "package_id": TARGET_PACKAGE_ID,
        "bundle_root_path": str(PACKAGE_ROOT),
        "import_status": "staged",
        "compatibility_status": "compatible",
    }


def build_package(*, dsn: str, write: bool, register_package: bool) -> dict[str, Any]:
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        source = _fetch_source(conn)
        source_reasoning = _json_load(source["reasoning_schema_json"], {})
        kb_titles = sorted(set(source_reasoning.get("reference_kb_titles") or []))
        kb_rows = _fetch_kb_visibility(conn, kb_titles)
        files = _artifact_files(source, kb_rows)
        validation_issues = _validate(files)
        if write:
            _write_files(files, PACKAGE_ROOT)
        registered_package = _register_package(conn, files) if register_package else None
        report = _equivalence_report(
            source,
            files,
            validation_issues,
            registered_package=registered_package,
        )
        if write:
            REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
            REPORT_PATH.write_bytes(_json_bytes(report))
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Export 病历质控0516 package from the current published 病历质控0514 DB payload.")
    parser.add_argument("--dsn", default="postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review")
    parser.add_argument("--check", action="store_true", help="Build and validate in memory without writing files.")
    parser.add_argument("--register-package", action="store_true", help="Upsert canonical-chart-qc-0516-package into local skill_packages.")
    args = parser.parse_args()
    report = build_package(dsn=args.dsn, write=not args.check, register_package=args.register_package)
    print(json.dumps({
        "status": report["verdict"]["status"],
        "blocking": report["verdict"]["blocking"],
        "package_root": str(PACKAGE_ROOT),
        "report_path": str(REPORT_PATH),
        "registered": bool(report["checks"]["db_package_registration"].get("registered")),
    }, ensure_ascii=False, indent=2))
    return 0 if report["verdict"]["status"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
