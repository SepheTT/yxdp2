#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.services.portable_method_package_contract import (
    build_checksums_manifest,
    compute_package_hash,
    sha256_uri,
)

from build_chart_qc_0519_package import (
    SHEET_NAME,
    _classify_rule,
    _group_code,
    _json_bytes,
    _read_xlsx_rows,
    _safe_id,
)


ROOT = Path(__file__).resolve().parents[1]
BASE_PACKAGE_ROOT = ROOT / "backend" / "app" / "chart_platform" / "method_packages" / "chart_qc_0519_v1"
PACKAGE_ROOT = ROOT / "backend" / "app" / "chart_platform" / "method_packages" / "chart_qc_0603_v1"

DEFAULT_SOURCE_XLSX = Path(
    os.environ.get(
        "CHART_QC_0603_SOURCE_XLSX",
        "/Users/ryan/Downloads/重点病案质量评价系统-质控规则表(1).xlsx",
    )
)
SOURCE_WORKBOOK_NAME = DEFAULT_SOURCE_XLSX.name
PACKAGE_ID = "canonical-chart-qc-0603-package"
SKILL_CODE = "chart_qc_0603"
SKILL_NAME = "病历质控0603"
METHOD_VERSION = "chart-qc-0603-llm-first/v1.0.0"
FACTS_CONTRACT_ID = "chart_qc_0603_v1"
SECTION_SCHEMA_ID = "chart_qc_0603_inpatient_cn_v1"
EXPECTED_RULE_COUNT = 68
EXPECTED_CHECK_RULE_COUNT = 42
EXPECTED_DEFAULT_PASS_COUNT = 26

STATUS_ENUM = ["pass", "issue", "na", "review_needed"]


def _load_base_json(rel_path: str) -> Any:
    return json.loads((BASE_PACKAGE_ROOT / rel_path).read_text(encoding="utf-8"))


def _write_package_files(files: dict[str, bytes], package_root: Path) -> None:
    if package_root.exists():
        shutil.rmtree(package_root)
    for rel_path, payload in files.items():
        target = package_root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)


def _normalize_rows(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    for row in rows:
        row_id = str(row.get("ID") or "").strip()
        code = str(row.get("CODE") or "").strip()
        source_name = str(row.get("NAME") or "").strip()
        if not row_id.isdigit() or not code or not source_name:
            continue
        if code in seen_codes:
            raise RuntimeError(f"duplicate CODE in source workbook: {code}")
        seen_codes.add(code)
        group_code = _group_code(code)
        group_name = str(row.get("STD_EVALUATION_NAME") or "").strip()
        check_rule = str(row.get("检查规则") or "").strip()
        default_pass = not bool(check_rule)
        qc_category, qc_lane = _classify_rule(code)
        rule_requirement = check_rule
        rules.append(
            {
                "source_row_id": row_id,
                "source_workbook": SOURCE_WORKBOOK_NAME,
                "source_sheet": SHEET_NAME,
                "source_columns": {
                    "ID": row_id,
                    "STD_EVALUATION_CODE": str(row.get("STD_EVALUATION_CODE") or "").strip(),
                    "STD_EVALUATION_NAME": group_name,
                    "CODE": code,
                    "NAME": source_name,
                    "检查字段": str(row.get("检查字段") or "").strip(),
                    "检查规则": check_rule,
                },
                "rule_id": f"chart_qc_0603_rule_{_safe_id(code)}",
                "rule_code": code,
                "rule_name": rule_requirement or "默认符合（检查规则为空，未实际核查）",
                "rule_title": source_name,
                "source_name": source_name,
                "rule_requirement": rule_requirement,
                "rule_group_code": group_code,
                "rule_group_name": group_name,
                "parent_number": str(row.get("PARENT_NUMBER") or "").strip(),
                "qc_category": qc_category,
                "qc_lane": qc_lane,
                "severity": "一般缺陷",
                "risk_level": "medium",
                "deduct_points": 0,
                "single_reject": False,
                "check_rule": check_rule,
                "default_pass": default_pass,
                "result_status_enum": STATUS_ENUM,
                "reference": f"{SOURCE_WORKBOOK_NAME} / {group_code} {group_name}",
                "rule_ref": f"0603规则{code}",
                "suggestion": "请按检查规则和病历原文补充、修正或人工复核。",
                "default_outcome": {
                    "enabled": True,
                    "status": "pass",
                    "source": "xlsx_blank_check_rule_default_pass_v1",
                    "conclusion": "默认符合（检查规则为空，未实际核查）",
                    "reason": "规则表“检查规则”为空，0603 直接判定符合；本项未进行病历内容核查。",
                } if default_pass else None,
            }
        )
    return rules


def _sort_key(code: str) -> list[int]:
    return [int(part) for part in str(code).split(".") if part.isdigit()]


def _group_rules(rules: list[dict[str, Any]]) -> list[tuple[str, str, list[dict[str, Any]]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    names: dict[str, str] = {}
    for rule in rules:
        grouped.setdefault(str(rule["rule_group_code"]), []).append(rule)
        names[str(rule["rule_group_code"])] = str(rule["rule_group_name"])
    return [(code, names[code], grouped[code]) for code in sorted(grouped, key=_sort_key)]


def _section_schema() -> dict[str, Any]:
    source_schema_path = PACKAGE_ROOT / "source" / "section_schema.json"
    if source_schema_path.exists():
        schema = json.loads(source_schema_path.read_text(encoding="utf-8"))
    else:
        schema = _load_base_json("source/section_schema.json")
    schema["schema_id"] = SECTION_SCHEMA_ID
    schema["schema_name"] = "病历质控0603住院病历文书切分方案 V1"
    schema["description"] = "0603 使用独立 schema_id 形成独立 section cache；规则判断不复用 0519 reasoning 后段。"
    return schema


def _facts_contract() -> dict[str, Any]:
    contract = _load_base_json("source/facts_contract.json")
    contract["contract_id"] = FACTS_CONTRACT_ID
    contract["contract_name"] = "病历质控0603病历地图事实契约 V1"
    contract["enabled_extensions"] = ["medical_record_map_v1"]
    return contract


def _rules_payload(rules: list[dict[str, Any]]) -> dict[str, Any]:
    groups = [
        {
            "rule_group_code": code,
            "rule_group_name": name,
            "rule_count": len(group_rules),
            "rule_codes": [rule["rule_code"] for rule in group_rules],
        }
        for code, name, group_rules in _group_rules(rules)
    ]
    return {
        "schema_version": "chart-qc-0603-rule-catalog/v1",
        "catalog_id": "chart_qc_0603_rules_v1",
        "source": {
            "kind": "xlsx",
            "workbook": SOURCE_WORKBOOK_NAME,
            "sheet": SHEET_NAME,
            "effective_rule_rows": len(rules),
            "default_pass_rows": sum(1 for rule in rules if rule.get("default_pass")),
            "check_rule_rows": sum(1 for rule in rules if str(rule.get("check_rule") or "").strip()),
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
        "contract": {
            "code_is_authoritative": True,
            "name_is_display_only": True,
            "check_rule_is_executable": True,
            "blank_check_rule_default_pass": True,
        },
        "defaults": {
            "severity": "一般缺陷",
            "deduct_points": 0,
            "single_reject": False,
            "result_status_enum": STATUS_ENUM,
        },
        "groups": groups,
        "rules": rules,
    }


def _compiled_dsl(rules: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": "compiled-dsl/v1",
        "compiled_from": "source/rules_0603.json",
        "review_type": "chart_qc_case_review",
        "rules": rules,
    }


def _output_contract() -> dict[str, Any]:
    return {
        "schema_version": "chart-qc-0603-output-contract/v1",
        "result_schema_version": "chart_qc_0603_v1",
        "result_shape": "chart_qc_0603_result",
        "statuses": STATUS_ENUM,
        "summary": "0603 独立输出 pass/issue/na/review_needed；不把未确认伪装为明确 issue。",
        "rule_contract": {
            "CODE": "质控编号，唯一主键。",
            "NAME": "展示标题，不作为可执行质控要求。",
            "检查规则": "唯一可执行质控要求；为空则默认 pass。",
        },
    }


def _rule_pack(rules: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema_version": "clinical-rule-pack/v1",
        "rule_pack_id": "chart_qc_0603_v1",
        "review_type": "chart_qc_case_review",
        "dimensions": ["llm_first_chart_qc"],
        "coverage_status": "xlsx_rule_catalog_plus_medical_record_map",
        "rule_schema": {
            "rule_code_source": "CODE",
            "rule_code_is_authoritative": True,
            "name_is_display_only": True,
            "check_rule_is_executable": True,
        },
        "rules": [
            {
                "rule_id": rule["rule_id"],
                "rule_code": rule["rule_code"],
                "rule_name": rule["rule_name"],
                "rule_title": rule["rule_title"],
                "rule_group_code": rule["rule_group_code"],
                "rule_group_name": rule["rule_group_name"],
                "runtime_source": "chart_qc_0603_runner",
                "runtime_enabled": False,
                "default_pass": bool(rule.get("default_pass")),
            }
            for rule in rules
        ],
        "notes": [
            "0603 uses source/rules_0603.json and the dedicated chart_qc_0603 runner.",
            "Rules with blank 检查规则 emit pass without LLM.",
            "Issue results require landed evidence; otherwise the runner returns review_needed.",
        ],
    }


def _skill_config() -> dict[str, Any]:
    config = _load_base_json("source/skill_config.json")
    # 0603 is routed by facts_contract_id to the dedicated Graph runner.  The
    # source file was initially forked from 0519, whose declarative V2 pipeline
    # and reference KB requirement would intercept UI runs before 0603 logic.
    for key in (
        "pipeline",
        "pipeline_plan",
        "pipeline_plan_status",
        "required_assets",
        "rule_asset_collection_id",
    ):
        config.pop(key, None)
    config["evidence_policy"] = {"priority": ["case_chunk"]}
    config["ui_manifest"] = {
        "display_name": SKILL_NAME,
        "short_description": "LLM-first 病历质控：先生成当前病历地图，再按 Excel 检查规则输出 pass/issue/na/review_needed。",
        "empty_state_hint": "上传或选择住院病历后运行。可选择重新生成病历地图。",
        "badges": ["病历质控", "0603", "LLM-first", "review_needed"],
    }
    config["required_case_views"] = []
    config["run_contract"] = {
        **(config.get("run_contract") or {}),
        "needs_case": True,
        "supports_case_upload": True,
        "needs_data_source": False,
        "needs_kb_selector": False,
        "needs_rule_selector": False,
    }
    config["execution_model"] = {
        "runner": "graph_chart_qc_0603",
        "uses_declarative_v2": False,
        "notes": "UI case runs must fall through V2 dispatch and enter the Graph 0603 branch.",
    }
    return config


def _reasoning_schema() -> dict[str, Any]:
    return {
        "schema_version": "reasoning_schema_v0",
        "schema_id": "chart_qc_0603_v1",
        "review_type": "chart_qc_case_review",
        "method_version": METHOD_VERSION,
        "reasoning_units": [],
        "notes": "0603 does not use platform reasoning_schema; workflow routes by facts_contract_id to the dedicated 0603 runner.",
    }


def _report_template() -> dict[str, Any]:
    template = _load_base_json("source/report_template.json")
    template["template_id"] = "chart_qc_0603_v1"
    template["template_name"] = "病历质控0603结果视图"
    template["header"]["title"] = "病历质控0603结果"
    template["footer_note"] = "0603 第一版结果以 chart_qc_0603_result 为准；未自动确认的项目展示为需复核。"
    return template


def _runtime_bundle(rules_payload: dict[str, Any], output_contract: dict[str, Any]) -> dict[str, Any]:
    return {
        "bundle_type": "clinical_method_bundle",
        "schema_version": "clinical-method-runtime-bundle/v1",
        "clinical_intent": "基于当前病历地图和 Excel 检查规则，对住院病历执行 LLM-first 质控。",
        "logic_notes": "0603 不复用 0519 的 reasoning_schema/formal_qc/insufficient 投影链路；无可落地证据的结论返回 review_needed。",
        "reasoning_mode": "chart_qc_0603_llm_first",
        "chart_qc_0603": {
            "enabled": True,
            "result_schema_version": "chart_qc_0603_v1",
            "llm_task_name": "chart_qc_0603_review",
            "issue_requires_landed_evidence": True,
        },
        "rules_catalog": rules_payload,
        "output_contract": output_contract,
        "section_schema": _section_schema(),
        "facts_contract": _facts_contract(),
        "report_template": _report_template(),
        "skill_config": _skill_config(),
    }


def _authoring_bundle(rules_payload: dict[str, Any], output_contract: dict[str, Any]) -> dict[str, Any]:
    return {
        "bundle_type": "clinical_method_authoring_bundle",
        "schema_version": "clinical-method-authoring-bundle/v1",
        "source": "method_package",
        "authoring_status": "pilot",
        "rules_catalog": rules_payload,
        "output_contract": output_contract,
        "section_schema": _section_schema(),
        "facts_contract": _facts_contract(),
        "report_template": _report_template(),
    }


def _input_contract() -> dict[str, Any]:
    return {
        "schema_version": "clinical-input-contract/v1",
        "input_kind": "case_pdf",
        "accepted_file_types": ["pdf"],
        "max_files_per_run": 1,
        "requires_upload": True,
        "case_document": {
            "required": True,
            "semantic": "inpatient_medical_record_pdf",
            "deidentified_examples_only": True,
        },
        "runtime_options": {
            "rebuild_medical_record_map": {
                "type": "boolean",
                "default": False,
                "description": "true 时重新生成当前病历地图并覆盖旧地图；false 时优先复用当前地图。",
            }
        },
    }


def _launch_contract() -> dict[str, Any]:
    return {
        "schema_version": "clinical-launch-contract/v1",
        "mode": "case_review",
        "runner_scope": "case",
        "result_surface": "chart_qc_0603_result",
        "needs_case_pdf": True,
        "accepts_file_types": ["pdf"],
        "max_files_per_run": 1,
        "needs_table_file": False,
        "supports_case_upload": True,
        "runtime_options": {
            "rebuild_medical_record_map": True,
        },
    }


def _authoring_meta(source_path: Path) -> dict[str, Any]:
    return {
        "schema_version": "clinical-authoring-meta/v1",
        "authoring_source": "method_package",
        "method_owner": "clinical-platform",
        "pilot_status": "pilot",
        "source_rule_workbook": {
            "path_hint": str(source_path),
            "workbook": SOURCE_WORKBOOK_NAME,
            "sheet": SHEET_NAME,
        },
        "materialized_skill_name": SKILL_NAME,
        "materialized_package_id": PACKAGE_ID,
    }


def _source_compile_hash(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for path in ("source/rules_0603.json", "source/output_contract.json", "source/facts_contract.json", "source/section_schema.json"):
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(files[path])
        digest.update(b"\0")
    return f"sha256:{digest.hexdigest()}"


def _skill_manifest(
    files: dict[str, bytes],
    *,
    package_hash: str = "sha256:pending",
    source_compile_hash: str = "sha256:pending",
) -> dict[str, Any]:
    return {
        "schema_version": "portable-skill-package/v2",
        "export_kind": "portable_method_package",
        "pack_format": "clinical_method_bundle",
        "export_mode": "portable",
        "exported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "source_environment": {"app": "yxdp2", "runtime_contract_version": "v1"},
        "source_skill": {
            "skill_id": PACKAGE_ID,
            "skill_name": SKILL_NAME,
            "skill_code": SKILL_CODE,
            "skill_kind": "package",
            "domain_engine": "clinical",
            "capability_type": "chart_qc",
            "capability_family": "chart_qc",
            "execution_profile": "medical_strict",
            "source_of_truth": "xlsx_rule_workbook",
            "source_workbook": SOURCE_WORKBOOK_NAME,
        },
        "source_version": {
            "skill_version_id": "canonical-chart-qc-0603-package-v1",
            "version_label": "v1.0.0-llm-first",
            "method_version": METHOD_VERSION,
            "method_compile_hash": source_compile_hash,
            "is_published": False,
            "source_version_label": "重点病案质量评价系统-质控规则表-0603",
        },
        "method": {
            "method_type": "chart_qc_case_review",
            "review_type": "chart_qc_case_review",
            "product_id": "chart_qc_case_review",
            "runtime_adapter": "clinical_case",
            "capability_type": "chart_qc",
            "human_review_required": True,
        },
        "dependencies": {
            "capabilities_file": "dependencies/capabilities.json",
            "kb_dependencies_file": "dependencies/kb_dependencies.json",
            "runtime_dependencies_file": "dependencies/runtime_dependencies.json",
            "package_dependency_report_file": "dependencies/package_dependency_report.json",
        },
        "files": [
            {"path": path, "sha256": sha256_uri(payload)}
            for path, payload in sorted(files.items())
            if path not in {"checksums.json", "skill.pkg.json"}
        ],
        "package_hash": package_hash,
    }


def _build_files(source_path: Path) -> dict[str, bytes]:
    rows = _read_xlsx_rows(source_path)
    rules = _normalize_rows(rows)
    if len(rules) != EXPECTED_RULE_COUNT:
        raise RuntimeError(f"expected {EXPECTED_RULE_COUNT} effective rules, got {len(rules)}")
    check_rule_count = sum(1 for rule in rules if str(rule.get("check_rule") or "").strip())
    default_pass_count = sum(1 for rule in rules if rule.get("default_pass"))
    if check_rule_count != EXPECTED_CHECK_RULE_COUNT:
        raise RuntimeError(
            f"expected {EXPECTED_CHECK_RULE_COUNT} rules with 检查规则 from {source_path}, got {check_rule_count}"
        )
    if default_pass_count != EXPECTED_DEFAULT_PASS_COUNT:
        raise RuntimeError(
            f"expected {EXPECTED_DEFAULT_PASS_COUNT} default-pass rules from {source_path}, got {default_pass_count}"
        )
    rules_payload = _rules_payload(rules)
    output_contract = _output_contract()
    files: dict[str, bytes] = {
        "SKILL.md": (
            f"# {SKILL_NAME}\n\n"
            "病历质控0603是 LLM-first 的住院病历质控技能。规则来源为 Excel `CODE`/`NAME`/`检查规则`，"
            "`CODE` 是编号，`NAME` 仅展示，`检查规则` 是唯一可执行要求；检查规则为空时默认符合。\n\n"
            "运行时先生成当前病历地图，再按结构化 LLM 输出 pass/issue/na/review_needed。"
            "明确 issue 必须有可落地证据，否则转为 review_needed。\n"
        ).encode("utf-8"),
        "source/rules_0603.json": _json_bytes(rules_payload),
        "source/output_contract.json": _json_bytes(output_contract),
        "source/rule_pack.json": _json_bytes(_rule_pack(rules)),
        "source/input_contract.json": _json_bytes(_input_contract()),
        "source/parser_preset.json": _json_bytes(_load_base_json("source/parser_preset.json")),
        "source/reasoning_schema.json": _json_bytes(_reasoning_schema()),
        "source/report_template.json": _json_bytes(_report_template()),
        "source/section_schema.json": _json_bytes(_section_schema()),
        "source/facts_contract.json": _json_bytes(_facts_contract()),
        "source/skill_config.json": _json_bytes(_skill_config()),
        "source/authoring_meta.json": _json_bytes(_authoring_meta(source_path)),
        "source/known_limits.md": (
            "# Known Limits\n\n"
            "- 0603 第一版 LLM-first；无可落地证据的结论会返回 `review_needed`。\n"
            "- 病历地图是每病例当前态，重新生成会覆盖旧地图；用户不需要理解内部 schema/hash。\n"
            "- 疑似文书锚词只用于把缺失降级为需复核，不用于判定文书存在或规则不符合。\n"
            "- 病案首页缺失判定较敏感；若首页字段锚词存在但标题未稳定识别，会降级为需复核。\n"
            "- 若病例要求 VLM OCR 而环境未启用，run 会在 parse 阶段 blocked；启用 OCR 后重跑即可。\n"
            "- 第一版不提供导出和外部 facade 暴露。\n"
        ).encode("utf-8"),
        "compiled/runtime_bundle.json": _json_bytes(_runtime_bundle(rules_payload, output_contract)),
        "compiled/authoring_bundle.json": _json_bytes(_authoring_bundle(rules_payload, output_contract)),
        "compiled/compiled_dsl.json": _json_bytes(_compiled_dsl(rules)),
        "compiled/launch_contract.json": _json_bytes(_launch_contract()),
        "dependencies/capabilities.json": _json_bytes(
            {
                "schema_version": "package-capabilities/v1",
                "capabilities": ["chart_qc", "clinical_case", "case_pdf", "medical_record_map", "llm_structured_output"],
                "non_capabilities": ["clinical_table_batch", "external_facade_v1", "export_report_v1"],
            }
        ),
        "dependencies/kb_dependencies.json": _json_bytes(
            {
                **_load_base_json("dependencies/kb_dependencies.json"),
                "source_rule_workbook": SOURCE_WORKBOOK_NAME,
                "reason": "0603 is LLM-first and does not require KB evidence for MVP; retained for portable package compatibility.",
            }
        ),
        "dependencies/runtime_dependencies.json": _json_bytes(_load_base_json("dependencies/runtime_dependencies.json")),
        "dependencies/package_dependency_report.json": _json_bytes(
            {
                "schema_version": "package-dependency-report/v1",
                "status": "ready",
                "blocking": [],
                "warnings": ["0603 第一版不导出、不走外部 facade；质控结果请在运行详情查看。"],
            }
        ),
        "examples/chart_qc_0603_sample_001.input.json": _json_bytes(
            {
                "schema_version": "clinical-example-input/v1",
                "example_id": "chart_qc_0603_sample_001",
                "input_kind": "case_pdf",
                "source_file_ref": "deidentified-inpatient-record.pdf",
                "deidentified": True,
                "expected_rule_count": len(rules),
            }
        ),
        "expected_outputs/chart_qc_0603_sample_001.expected.json": _json_bytes(
            {
                "schema_version": "clinical-expected-output/v1",
                "example_id": "chart_qc_0603_sample_001",
                "assertions": [
                    {
                        "assertion_id": "finding_count_non_negative",
                        "kind": "finding_count_at_least",
                        "args": {"finding_type": "issue"},
                        "expected": 0,
                    }
                ],
            }
        ),
        "signoff/clinical_signoff.json": _json_bytes(
            {
                "schema_version": "clinical-signoff/v1",
                "product_validation_status": "pending",
                "clinical_decision_status": "pending",
                "signed_by": None,
                "signed_at": None,
                "notes": "0603 为 LLM-first 试点技能，正式评分前需要临床和质控管理方 signoff。",
            }
        ),
    }
    source_compile_hash = _source_compile_hash(files)
    manifest = _skill_manifest(files, source_compile_hash=source_compile_hash)
    files["skill.pkg.json"] = _json_bytes(manifest)
    files["checksums.json"] = _json_bytes(build_checksums_manifest(files))
    package_hash = compute_package_hash(files)
    manifest = _skill_manifest(files, package_hash=package_hash, source_compile_hash=source_compile_hash)
    files["skill.pkg.json"] = _json_bytes(manifest)
    files["checksums.json"] = _json_bytes(build_checksums_manifest(files))
    return files


def write_package(source_path: Path, package_root: Path = PACKAGE_ROOT) -> dict[str, Any]:
    files = _build_files(source_path)
    _write_package_files(files, package_root)
    rules_payload = json.loads(files["source/rules_0603.json"].decode("utf-8"))
    manifest = json.loads(files["skill.pkg.json"].decode("utf-8"))
    return {
        "package_root": str(package_root),
        "rule_count": len(rules_payload["rules"]),
        "group_count": len(rules_payload["groups"]),
        "default_pass_count": sum(1 for rule in rules_payload["rules"] if rule.get("default_pass")),
        "check_rule_count": sum(1 for rule in rules_payload["rules"] if str(rule.get("check_rule") or "").strip()),
        "package_hash": manifest["package_hash"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Chart-QC 0603 LLM-first method package")
    parser.add_argument("--source-xlsx", type=Path, default=DEFAULT_SOURCE_XLSX)
    parser.add_argument("--package-root", type=Path, default=PACKAGE_ROOT)
    args = parser.parse_args()
    if not args.source_xlsx.exists():
        raise SystemExit(f"source workbook not found: {args.source_xlsx}")
    result = write_package(args.source_xlsx, args.package_root)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
