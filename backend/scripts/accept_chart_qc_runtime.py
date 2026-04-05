#!/usr/bin/env python3
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.deep_agent_tool_runtime_service import _build_document_runtime_prewarm as build_tool_runtime_prewarm
from app.services.document_report_service import assemble_document_report
from app.services.document_rule_citation_service import build_rule_citation_registry_from_rule_asset_rows
from app.services.general_agent_runtime_service import _build_document_runtime_prewarm as build_code_block_prewarm
from app.services.skill_authoring_service import resolve_skill_authoring_bundle
from scripts.eval_chart_qc_regression import _build_result_files, _load_manifest

_DEFAULT_MANIFEST_PATH = _BACKEND_DIR / "tests" / "fixtures" / "chart_qc_eval" / "sample_manifest.json"


def _build_formal_rule_asset_registry() -> dict[str, list[dict[str, Any]]]:
    return build_rule_citation_registry_from_rule_asset_rows(
        [
            {
                "rule_id": "rule-0038",
                "collection_id": "chart-qc-official",
                "collection_name": "病历质控正式规则源",
                "rule_code": "规则 0038",
                "rule_name": "时间逻辑检查",
                "source_file_id": "file-rule-0038",
                "kb_doc_id": "kb-rule-0038",
                "source_sheet_name": "规则总表",
                "source_row_number": 12,
                "source_text": "正式规则源：出院时间不能早于入院时间。",
                "source_trace_json": '{"raw_row":{"规则编码":"规则0038","要求":"出院时间不能早于入院时间"}}',
                "kb_doc_title": "chart_qc_rule_asset_sources.xlsx",
                "source_original_name": "chart_qc_rule_asset_sources.xlsx",
            },
            {
                "rule_id": "rule-0063",
                "collection_id": "chart-qc-official",
                "collection_name": "病历质控正式规则源",
                "rule_code": "规则 0063",
                "rule_name": "手术与麻醉信息完整性检查",
                "source_file_id": "file-rule-0063",
                "kb_doc_id": "kb-rule-0063",
                "source_sheet_name": "规则总表",
                "source_row_number": 18,
                "source_text": "正式规则源：麻醉医师、助手等手术相关字段应完整填写。",
                "source_trace_json": '{"raw_row":{"规则编码":"规则0063","要求":"麻醉医师和助手信息应完整"}}',
                "kb_doc_title": "chart_qc_rule_asset_sources.xlsx",
                "source_original_name": "chart_qc_rule_asset_sources.xlsx",
            },
            {
                "rule_id": "rule-0100",
                "collection_id": "chart-qc-official",
                "collection_name": "病历质控正式规则源",
                "rule_code": "规则 0100",
                "rule_name": "过敏信息规范性检查",
                "source_file_id": "file-rule-0100",
                "kb_doc_id": "kb-rule-0100",
                "source_sheet_name": "规则总表",
                "source_row_number": 31,
                "source_text": "正式规则源：过敏药物字段须填写规范，不得使用占位符。",
                "source_trace_json": '{"raw_row":{"规则编码":"规则0100","要求":"过敏药物字段须填写规范"}}',
                "kb_doc_title": "chart_qc_rule_asset_sources.xlsx",
                "source_original_name": "chart_qc_rule_asset_sources.xlsx",
            },
            {
                "rule_id": "indicator-13",
                "collection_id": "chart-qc-official",
                "collection_name": "病历质控正式规则源",
                "rule_code": "指标名称 13",
                "rule_name": "二级护理/三级护理出院率",
                "source_file_id": "file-indicator-13",
                "kb_doc_id": "kb-indicator-13",
                "source_sheet_name": "指标总表",
                "source_row_number": 27,
                "source_text": "正式规则源：二级护理/三级护理出院率需按护理级别和出院情况校验。",
                "source_trace_json": '{"raw_row":{"指标编号":"指标13","名称":"二级护理/三级护理出院率"}}',
                "kb_doc_title": "chart_qc_rule_asset_sources.xlsx",
                "source_original_name": "chart_qc_rule_asset_sources.xlsx",
            },
            {
                "rule_id": "indicator-22",
                "collection_id": "chart-qc-official",
                "collection_name": "病历质控正式规则源",
                "rule_code": "指标名称 22",
                "rule_name": "护理天数完整性",
                "source_file_id": "file-indicator-22",
                "kb_doc_id": "kb-indicator-22",
                "source_sheet_name": "指标总表",
                "source_row_number": 42,
                "source_text": "正式规则源：护理等级对应天数应完整填写。",
                "source_trace_json": '{"raw_row":{"指标编号":"指标22","名称":"护理天数完整性"}}',
                "kb_doc_title": "chart_qc_rule_asset_sources.xlsx",
                "source_original_name": "chart_qc_rule_asset_sources.xlsx",
            },
            {
                "rule_id": "indicator-40",
                "collection_id": "chart-qc-official",
                "collection_name": "病历质控正式规则源",
                "rule_code": "指标名称 40",
                "rule_name": "麻醉信息完整性",
                "source_file_id": "file-indicator-40",
                "kb_doc_id": "kb-indicator-40",
                "source_sheet_name": "指标总表",
                "source_row_number": 56,
                "source_text": "正式规则源：麻醉相关字段应完整填写。",
                "source_trace_json": '{"raw_row":{"指标编号":"指标40","名称":"麻醉信息完整性"}}',
                "kb_doc_title": "chart_qc_rule_asset_sources.xlsx",
                "source_original_name": "chart_qc_rule_asset_sources.xlsx",
            },
        ]
    )


def _materialize_input_dir(
    fixture_root: Path,
    *,
    parsed_text_path: Path,
) -> Path:
    runtime_root = Path(tempfile.mkdtemp(prefix="chart-qc-acceptance-"))
    input_dir = runtime_root / "input"
    input_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(parsed_text_path, input_dir / parsed_text_path.name)
    for path in fixture_root.glob("kb_*.*"):
        if path.is_file():
            shutil.copy2(path, input_dir / path.name)
    return input_dir


def run_acceptance(path: str | Path | None = None) -> dict[str, Any]:
    manifest = _load_manifest(path or _DEFAULT_MANIFEST_PATH)
    manifest_path = Path(str(manifest.pop("_manifest_path")))
    fixture_root = manifest_path.parent
    authoring_bundle = resolve_skill_authoring_bundle(
        review_type="chart_qc_case_review",
        capability_type="chart_qc",
        fill_missing=True,
    )
    formal_registry = _build_formal_rule_asset_registry()

    samples_report: list[dict[str, Any]] = []
    passed_count = 0

    for sample in manifest.get("samples") or []:
        parsed_text_path = (fixture_root / str(sample.get("parsed_text") or "")).resolve()
        input_dir = _materialize_input_dir(fixture_root, parsed_text_path=parsed_text_path)
        runtime_root = input_dir.parent
        base_version_meta = {
            "capability_type": "chart_qc",
            "applicable_review_type": "chart_qc_case_review",
            "authoring_bundle": authoring_bundle,
            "rule_citation_registry": formal_registry,
        }

        tool_prewarm = build_tool_runtime_prewarm(dict(base_version_meta), input_dir)
        code_block_prewarm = build_code_block_prewarm(dict(base_version_meta), input_dir)

        sample_failures: list[str] = []
        sample_pass = True

        if not tool_prewarm or not code_block_prewarm:
            sample_pass = False
            sample_failures.append("runtime prewarm returned empty bundle")
            samples_report.append(
                {
                    "sample_id": str(sample.get("sample_id") or ""),
                    "passed": False,
                    "failures": sample_failures,
                }
            )
            shutil.rmtree(runtime_root, ignore_errors=True)
            continue

        if tool_prewarm["scan_bundle"].get("scan_summary") != code_block_prewarm["scan_bundle"].get("scan_summary"):
            sample_pass = False
            sample_failures.append("tool_runtime and code_block prewarm scan summaries diverged")
        if tool_prewarm["scan_bundle"].get("field_check_summary") != code_block_prewarm["scan_bundle"].get("field_check_summary"):
            sample_pass = False
            sample_failures.append("tool_runtime and code_block prewarm field_check_summary diverged")
        if "/work/field_check_summary.json" not in set(tool_prewarm.get("paths") or []):
            sample_pass = False
            sample_failures.append("tool_runtime did not prewarm field_check_summary.json")
        if "/work/field_check_summary.json" not in set(code_block_prewarm.get("paths") or []):
            sample_pass = False
            sample_failures.append("code_block did not prewarm field_check_summary.json")

        result_files = _build_result_files(
            tool_prewarm["scan_bundle"],
            expectations=sample.get("section_expectations") or [],
        )
        assembled = assemble_document_report(
            scan_bundle=tool_prewarm["scan_bundle"],
            result_files=result_files,
            report_template=authoring_bundle["report_template"],
            citation_registry=tool_prewarm.get("rule_citation_registry"),
            patient_name=str(sample.get("patient_name") or ""),
        )
        report_markdown = str(assembled.get("report_markdown") or "")
        contract_errors = assembled.get("contract_validation", {}).get("errors") or []

        if contract_errors:
            sample_pass = False
            sample_failures.append(f"contract_error_count={len(contract_errors)}")

        required_rule_refs = sorted(
            {
                ref
                for text in sample.get("expected_report_contains") or []
                for ref in ["规则0038", "规则0063", "规则0100", "指标13", "指标22", "指标40"]
                if ref in str(text)
            }
        )
        for rule_ref in required_rule_refs:
            snippet = f"《chart_qc_rule_asset_sources.xlsx》 {rule_ref}"
            if snippet not in report_markdown:
                sample_pass = False
                sample_failures.append(f"formal rule_asset citation missing: {snippet}")

        # --- Phase D: platform_prewarm_fallback_zero gate ---
        # When prewarm files are present, no legacy_fallback_used warnings should
        # exist.  This is a hard failure: platform prewarm is the primary path and
        # legacy scripts are only a safety-net for when prewarm files are absent.
        prewarm_paths = set(tool_prewarm.get("paths") or [])
        has_prewarm = (
            any(p.endswith("/scan_summary.json") for p in prewarm_paths)
            and any("batch_" in p for p in prewarm_paths)
        )
        if has_prewarm:
            # In a real runtime, legacy_fallback_used warnings would appear in
            # the run's warning list.  Here we verify structurally that the
            # prewarm bundles are complete enough that the agent should never
            # need to invoke scan_structure.py or assemble_report.py.
            scan_summary = tool_prewarm["scan_bundle"].get("scan_summary") or {}
            prewarm_sections_found = int(scan_summary.get("sections_found") or 0)
            if prewarm_sections_found == 0:
                sample_pass = False
                sample_failures.append(
                    "platform_prewarm_fallback_zero: prewarm scan_summary has 0 sections — "
                    "legacy fallback would be needed, but prewarm is supposed to be complete"
                )
            if not any(p.endswith("/facts_contract_summary.json") for p in prewarm_paths):
                sample_pass = False
                sample_failures.append(
                    "platform_prewarm_fallback_zero: facts_contract_summary.json missing from prewarm — "
                    "legacy assemble_report.py would be needed as fallback"
                )

        if sample_pass:
            passed_count += 1

        samples_report.append(
            {
                "sample_id": str(sample.get("sample_id") or ""),
                "passed": sample_pass,
                "sections_found": int((tool_prewarm["scan_bundle"].get("scan_summary") or {}).get("sections_found") or 0),
                "work_file_count": len(tool_prewarm.get("paths") or []),
                "contract_error_count": len(contract_errors),
                "platform_prewarm_fallback_zero": has_prewarm,
                "failures": sample_failures,
            }
        )
        shutil.rmtree(runtime_root, ignore_errors=True)

    return {
        "manifest": str(manifest_path),
        "sample_count": len(samples_report),
        "passed_count": passed_count,
        "failed_count": len(samples_report) - passed_count,
        "formal_rule_asset_rule_count": len(formal_registry),
        "samples": samples_report,
    }


def main(argv: list[str] | None = None) -> int:
    args = list(argv or sys.argv[1:])
    report = run_acceptance(args[0] if args else None)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if int(report.get("failed_count") or 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
