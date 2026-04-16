#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.services.document_runtime_service import build_document_scan_bundle
from app.services.document_section_service import load_section_preset
from app.services.skill_authoring_service import load_facts_contract_preset

_DEFAULT_MANIFEST_PATH = _BACKEND_DIR / "tests" / "fixtures" / "chart_qc_field_eval" / "sample_manifest.json"


def _load_manifest(path: str | Path | None = None) -> dict[str, Any]:
    manifest_path = Path(path) if path else _DEFAULT_MANIFEST_PATH
    with manifest_path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"invalid manifest: {manifest_path}")
    payload["_manifest_path"] = str(manifest_path)
    return payload


def run_evaluation(path: str | Path | None = None) -> dict[str, Any]:
    manifest = _load_manifest(path)
    manifest_path = Path(str(manifest.pop("_manifest_path")))
    fixture_root = manifest_path.parent

    section_schema = load_section_preset("inpatient_cn_base_v1")
    facts_contract = load_facts_contract_preset("chart_qc_inpatient_v1")

    samples: list[dict[str, Any]] = []
    passed_count = 0

    for sample in manifest.get("samples") or []:
        parsed_text_path = (fixture_root / str(sample.get("parsed_text") or "")).resolve()
        parsed_text = parsed_text_path.read_text(encoding="utf-8")
        scan_bundle = build_document_scan_bundle(
            parsed_text=parsed_text,
            section_schema=section_schema,
            facts_contract=facts_contract,
            source_file=parsed_text_path.name,
        )
        field_check_summary = scan_bundle.get("field_check_summary") or {}
        actual_fail_ids = sorted(str(item) for item in (field_check_summary.get("suggested_fail_item_ids") or []))
        expected_fail_ids = sorted(str(item) for item in (sample.get("expected_high_confidence_fail_ids") or []))

        # Compute total_items and counts from hints
        total_items = 0
        high_confidence_fails = 0
        review_count = 0
        pass_count = 0
        for section in field_check_summary.get("sections") or []:
            for hint in section.get("field_hints") or []:
                total_items += 1
                suggested = str(hint.get("suggested_result") or "")
                confidence = str(hint.get("confidence") or "")
                if suggested == "fail" and confidence == "high":
                    high_confidence_fails += 1
                elif suggested == "review":
                    review_count += 1
                elif suggested == "pass":
                    pass_count += 1

        sample_pass = actual_fail_ids == expected_fail_ids
        failures: list[str] = []
        if not sample_pass:
            failures.append(f"high_confidence_fail_ids={actual_fail_ids}, expected {expected_fail_ids}")
        else:
            passed_count += 1

        # Compute match_rate: how well expected matches actual
        expected_set = set(expected_fail_ids)
        actual_set = set(actual_fail_ids)
        if expected_set or actual_set:
            intersection = expected_set & actual_set
            union = expected_set | actual_set
            match_rate = f"{len(intersection)}/{len(union)}"
        else:
            match_rate = "0/0"

        samples.append(
            {
                "sample_id": str(sample.get("sample_id") or ""),
                "passed": sample_pass,
                "total_items": total_items,
                "high_confidence_fails": high_confidence_fails,
                "expected_fails": len(expected_fail_ids),
                "review_count": review_count,
                "pass_count": pass_count,
                "match_rate": match_rate,
                "high_confidence_fail_ids": actual_fail_ids,
                "failures": failures,
            }
        )

    return {
        "manifest": str(manifest_path),
        "sample_count": len(samples),
        "passed_count": passed_count,
        "failed_count": len(samples) - passed_count,
        "samples": samples,
    }


def _print_structured_report(report: dict[str, Any]) -> None:
    samples = report.get("samples") or []
    print("=" * 60)
    print("  Chart QC Field Hints Eval Report")
    print("=" * 60)
    for s in samples:
        status = "PASS" if s.get("passed") else "FAIL"
        print(f"\n  Sample: {s.get('sample_id')}")
        print(f"    status: {status}")
        print(f"    total_items: {s.get('total_items', 0)}")
        print(f"    high_confidence_fails: {s.get('high_confidence_fails', 0)}")
        print(f"    expected_fails: {s.get('expected_fails', 0)}")
        print(f"    review_count: {s.get('review_count', 0)}")
        print(f"    pass_count: {s.get('pass_count', 0)}")
        print(f"    match_rate: {s.get('match_rate', '0/0')}")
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
