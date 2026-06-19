#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path


ALIASES = {
    "drug_name": {"drug", "drug_name", "medication", "medicine", "name", "药品", "药品名称"},
    "dose_strength": {"dose", "strength", "dose_strength", "dosage", "剂量", "规格"},
    "frequency": {"frequency", "freq", "用药频次", "频次"},
    "route": {"route", "administration_route", "给药途径", "途径"},
    "start_or_duration": {"start_or_duration", "start_date", "duration", "course", "开始日期", "疗程"},
}

REQUIRED = ["drug_name", "dose_strength", "frequency", "route"]


def _norm_header(value: str) -> str:
    return (value or "").strip().lower().replace(" ", "_").replace("-", "_")


def _column_map(headers: list[str]) -> dict[str, str]:
    mapped: dict[str, str] = {}
    normalized = {_norm_header(header): header for header in headers}
    for canonical, aliases in ALIASES.items():
        for alias in aliases:
            hit = normalized.get(_norm_header(alias))
            if hit:
                mapped[canonical] = hit
                break
    return mapped


def _read_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = list(reader.fieldnames or [])
        rows = [{str(key or ""): str(value or "").strip() for key, value in row.items()} for row in reader]
    return headers, rows


def build_result(input_path: Path) -> dict:
    headers, rows = _read_rows(input_path)
    columns = _column_map(headers)
    missing_columns = [field for field in REQUIRED if field not in columns]
    normalized_rows: list[dict] = []
    row_issues: list[dict] = []

    for idx, raw in enumerate(rows, start=2):
        normalized = {"row_number": idx}
        for field in ["drug_name", "dose_strength", "frequency", "route", "start_or_duration"]:
            source = columns.get(field)
            normalized[field] = raw.get(source, "").strip() if source else ""
        normalized_rows.append(normalized)

        missing = [field for field in REQUIRED if not normalized.get(field)]
        if missing:
            row_issues.append(
                {
                    "row_number": idx,
                    "status": "insufficient_info",
                    "missing_fields": missing,
                    "message": f"Row {idx} is missing required field(s): {', '.join(missing)}.",
                    "row_reference": {
                        "source_type": "runtime_file_row",
                        "file_name": input_path.name,
                        "row_number": idx,
                    },
                }
            )

    file_warnings = []
    if missing_columns:
        file_warnings.append(
            {
                "code": "missing_expected_columns",
                "message": f"Missing expected column(s): {', '.join(missing_columns)}.",
                "missing_columns": missing_columns,
            }
        )
    if not rows:
        file_warnings.append({"code": "empty_file", "message": "The CSV contains no data rows."})

    if not rows or len(missing_columns) == len(REQUIRED):
        overall = "insufficient_info"
    elif row_issues or missing_columns:
        overall = "needs_review"
    else:
        overall = "passed"

    return {
        "schema_version": "medication_table_file_check_spike_v1",
        "input_file_summary": {
            "file_name": input_path.name,
            "row_count": len(rows),
            "recognized_columns": sorted(columns),
            "missing_expected_columns": missing_columns,
        },
        "normalized_rows": normalized_rows,
        "row_issues": row_issues,
        "file_warnings": file_warnings,
        "overall_status": overall,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize and check a synthetic medication CSV.")
    parser.add_argument("--input", required=True, help="Path to an uploaded CSV under /input")
    parser.add_argument("--output", required=True, help="Path for /output/result.json")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    result = build_result(input_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "output": str(output_path), "overall_status": result["overall_status"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
