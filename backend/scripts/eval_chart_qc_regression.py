#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.document_report_service import assemble_document_report
from app.services.document_rule_citation_service import build_rule_citation_registry_from_directory
from app.services.document_runtime_service import build_document_scan_bundle
from app.services.document_section_service import load_section_preset
from app.services.skill_authoring_service import load_facts_contract_preset, load_report_template_preset

_DEFAULT_MANIFEST_PATH = _BACKEND_DIR / "tests" / "fixtures" / "chart_qc_eval" / "sample_manifest.json"


def _load_manifest(path: str | Path | None = None) -> dict[str, Any]:
    manifest_path = Path(path) if path else _DEFAULT_MANIFEST_PATH
    with manifest_path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"invalid manifest: {manifest_path}")
    payload["_manifest_path"] = str(manifest_path)
    return payload


def _build_result_files(
    scan_bundle: dict[str, Any],
    expectations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    expectation_map = {
        (str(item.get("checklist_category") or "").strip(), int(item.get("section_index") or 0)): item
        for item in expectations
        if isinstance(item, dict) and str(item.get("checklist_category") or "").strip()
    }
    result_files: list[dict[str, Any]] = []
    for batch in scan_bundle.get("batch_files") or []:
        checklist_category = str(batch.get("checklist_category") or "").strip()
        checklist_items = [
            str(item.get("id") or "").strip()
            for item in ((batch.get("checklist") or {}).get("items") or [])
            if isinstance(item, dict) and str(item.get("id") or "").strip()
        ]
        section_results: list[dict[str, Any]] = []
        for section in batch.get("sections") or []:
            if not isinstance(section, dict):
                continue
            section_index = int(section.get("section_index") or 0)
            expectation = expectation_map.get((checklist_category, section_index), {})
            fail_items = [
                dict(item)
                for item in (expectation.get("fail_items") or [])
                if isinstance(item, dict) and str(item.get("id") or "").strip()
            ]
            fail_ids = {str(item.get("id") or "").strip() for item in fail_items}
            na_ids = [
                str(item).strip()
                for item in (expectation.get("na_ids") or [])
                if str(item).strip()
            ]
            na_set = set(na_ids)
            pass_ids = [item_id for item_id in checklist_items if item_id not in fail_ids and item_id not in na_set]
            section_results.append(
                {
                    "section_index": section_index,
                    "instance_name": str(section.get("instance_name") or f"section_{section_index}"),
                    "total": len(checklist_items),
                    "pass_ids": pass_ids,
                    "na_ids": na_ids,
                    "fails": fail_items,
                }
            )
        if section_results:
            result_files.append(
                {
                    "checklist_category": checklist_category,
                    "section_results": section_results,
                }
            )
    return result_files


def run_evaluation(path: str | Path | None = None) -> dict[str, Any]:
    manifest = _load_manifest(path)
    manifest_path = Path(str(manifest.pop("_manifest_path")))
    fixture_root = manifest_path.parent

    section_schema = load_section_preset("inpatient_cn_base_v1")
    facts_contract = load_facts_contract_preset("chart_qc_inpatient_v1")
    report_template = load_report_template_preset("chart_qc_inpatient_v1")
    citation_registry = build_rule_citation_registry_from_directory(fixture_root)

    samples_report: list[dict[str, Any]] = []
    passed = 0

    for sample in manifest.get("samples") or []:
        parsed_text_path = (fixture_root / str(sample.get("parsed_text") or "")).resolve()
        parsed_text = parsed_text_path.read_text(encoding="utf-8")
        scan_bundle = build_document_scan_bundle(
            parsed_text=parsed_text,
            section_schema=section_schema,
            facts_contract=facts_contract,
            source_file=parsed_text_path.name,
        )
        result_files = _build_result_files(
            scan_bundle,
            expectations=sample.get("section_expectations") or [],
        )
        assembled = assemble_document_report(
            scan_bundle=scan_bundle,
            result_files=result_files,
            report_template=report_template,
            citation_registry=citation_registry,
            patient_name=str(sample.get("patient_name") or ""),
        )
        report_markdown = str(assembled.get("report_markdown") or "")
        fail_ids = [
            str(item.get("id") or "")
            for section in assembled.get("merged_results") or []
            for item in section.get("items") or []
            if item.get("result") == "fail"
        ]
        sample_pass = True
        failures: list[str] = []

        expected_missing_count = int(sample.get("expected_missing_required_count") or 0)
        actual_missing_count = len((scan_bundle.get("scan_summary") or {}).get("not_identified_in_file") or [])
        if actual_missing_count != expected_missing_count:
            sample_pass = False
            failures.append(
                f"missing_required_count={actual_missing_count}, expected {expected_missing_count}"
            )

        expected_fail_count = int(sample.get("expected_fail_count") or 0)
        if len(fail_ids) != expected_fail_count:
            sample_pass = False
            failures.append(f"fail_count={len(fail_ids)}, expected {expected_fail_count}")

        expected_fail_ids = [str(item) for item in sample.get("expected_fail_ids") or []]
        if sorted(fail_ids) != sorted(expected_fail_ids):
            sample_pass = False
            failures.append(f"fail_ids={sorted(fail_ids)}, expected {sorted(expected_fail_ids)}")

        contract_errors = assembled.get("contract_validation", {}).get("errors") or []
        if contract_errors:
            sample_pass = False
            failures.append("contract_validation has errors")

        citation_expected = sample.get("expected_report_contains") or []
        citation_hits = 0
        for text in citation_expected:
            if str(text) in report_markdown:
                citation_hits += 1
            else:
                sample_pass = False
                failures.append(f"report missing snippet: {text}")

        fallback_used = bool(scan_bundle.get("scan_summary", {}).get("fallback_used"))

        if sample_pass:
            passed += 1

        samples_report.append(
            {
                "sample_id": str(sample.get("sample_id") or ""),
                "passed": sample_pass,
                "findings": len(fail_ids) + actual_missing_count,
                "missing_required_count": actual_missing_count,
                "expected_fails": expected_fail_count,
                "actual_fails": len(fail_ids),
                "fail_ids": fail_ids,
                "contract_error_count": len(contract_errors),
                "citation_hits": f"{citation_hits}/{len(citation_expected)}",
                "fallback_used": fallback_used,
                "failures": failures,
            }
        )

    return {
        "manifest": str(manifest_path),
        "sample_count": len(samples_report),
        "passed_count": passed,
        "failed_count": len(samples_report) - passed,
        "citation_rule_count": len(citation_registry),
        "samples": samples_report,
    }


def _print_structured_report(report: dict[str, Any]) -> None:
    samples = report.get("samples") or []
    print("=" * 60)
    print("  Chart QC Regression Eval Report")
    print("=" * 60)
    for s in samples:
        status = "PASS" if s.get("passed") else "FAIL"
        print(f"\n  Sample: {s.get('sample_id')}")
        print(f"    status: {status}")
        print(f"    findings: {s.get('findings', 0)}")
        print(f"    expected_fails: {s.get('expected_fails', 0)}, actual_fails: {s.get('actual_fails', 0)}")
        print(f"    contract_errors: {s.get('contract_error_count', 0)}")
        print(f"    citation_hits: {s.get('citation_hits', '0/0')}")
        print(f"    fallback_used: {s.get('fallback_used', False)}")
        if s.get("failures"):
            for failure in s["failures"]:
                print(f"    [!] {failure}")

    print("\n" + "-" * 60)
    total = len(samples)
    passed = sum(1 for s in samples if s.get("passed"))
    failed = total - passed
    print(f"  TOTAL: {total}  |  PASSED: {passed}  |  FAILED: {failed}")
    print("-" * 60)


def main(argv: list[str] | None = None) -> int:
    args = list(argv or sys.argv[1:])
    report = run_evaluation(args[0] if args else None)
    _print_structured_report(report)
    print("\n--- raw json ---")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if int(report.get("failed_count") or 0) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
