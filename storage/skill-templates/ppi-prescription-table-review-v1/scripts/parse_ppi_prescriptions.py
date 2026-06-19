#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


RX_FIELDS = ["序号", "处方日期", "处方号", "患者ID", "性别", "年龄", "科室", "医生工号", "诊断"]
DRUG_FIELDS = ["通用名称", "抗菌药等级", "规格", "数量", "包装", "剂量", "给药频次", "给药途径", "金额（元）"]

REQUIRED_RX_FIELDS = ["处方日期", "处方号", "性别", "年龄", "科室", "诊断"]
REQUIRED_DRUG_FIELDS = ["通用名称", "规格", "剂量", "给药频次", "给药途径"]
CLINICAL_DISCLAIMER = (
    "This output is a structural screening result only. Status values are not "
    "clinical appropriateness judgments and must not be reported as prescription "
    "reasonableness conclusions."
)
STATUS_LEGEND = {
    "passed": "No structural review flag was raised by this parser; this is not a clinical approval.",
    "needs_review": "A parser heuristic or field check indicates that human review is needed.",
    "insufficient_info": "The uploaded table lacks enough structure or required fields for this parser.",
}

PPI_PATTERN = re.compile(r"奥美拉唑|雷贝拉唑|泮托拉唑|兰索拉唑|艾司奥美拉唑|埃索美拉唑|PPI", re.I)
GI_INDICATION_PATTERN = re.compile(r"胃|食管|反流|溃疡|消化|腹痛|上消化道|幽门螺杆菌|HP", re.I)
ANTITHROMBOTIC_PATTERN = re.compile(
    r"阿司匹林|氯吡格雷|替格瑞洛|华法林|利伐沙班|达比加群|阿哌沙班|低分子肝素|肝素|NSAID|布洛芬|双氯芬酸|塞来昔布",
    re.I,
)


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _status_rank(status: str) -> int:
    return {"passed": 0, "needs_review": 1, "insufficient_info": 2}.get(status, 1)


def _max_status(statuses: list[str]) -> str:
    return max(statuses or ["passed"], key=_status_rank)


def _load_xlsx(path: Path) -> tuple[list[dict[str, Any]], list[str], str]:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True, read_only=True)
    sheet = wb.worksheets[0]
    records: list[dict[str, Any]] = []
    warnings: list[str] = []
    current_rx: dict[str, str] = {}

    header_rows = list(sheet.iter_rows(min_row=2, max_row=3, max_col=18, values_only=True))
    expected_headers = [(2, idx + 1, field) for idx, field in enumerate(RX_FIELDS)]
    expected_headers.extend((3, 10 + idx, field) for idx, field in enumerate(DRUG_FIELDS))
    for row_no, col_no, expected in expected_headers:
        actual = _clean(header_rows[row_no - 2][col_no - 1]) if len(header_rows) >= row_no - 1 else ""
        if actual != expected:
            warnings.append(
                f"Unexpected header at row {row_no} column {col_no}: expected {expected!r}, got {actual!r}."
            )
    if warnings:
        return records, warnings, sheet.title

    for row_no, values in enumerate(sheet.iter_rows(min_row=4, max_col=18, values_only=True), start=4):
        rx_values = {field: _clean(values[idx]) for idx, field in enumerate(RX_FIELDS)}
        if any(rx_values.values()):
            current_rx = rx_values
        if not current_rx:
            continue

        drug_values = {field: _clean(values[9 + idx]) for idx, field in enumerate(DRUG_FIELDS)}
        if not any(drug_values.values()):
            continue

        record = {**current_rx, **drug_values, "_row": row_no}
        records.append(record)

    if not records:
        warnings.append("No medication rows were parsed from the first worksheet.")
    return records, warnings, sheet.title


def _load_csv(path: Path) -> tuple[list[dict[str, Any]], list[str], str | None]:
    warnings: list[str] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing_headers = [field for field in [*RX_FIELDS, *DRUG_FIELDS] if field not in (reader.fieldnames or [])]
        if missing_headers:
            warnings.append(f"CSV is missing required header(s): {', '.join(missing_headers)}.")
            return [], warnings, None
        rows = list(reader)
    records = []
    current_rx: dict[str, str] = {}
    for idx, row in enumerate(rows, start=2):
        rx_values = {field: _clean(row.get(field)) for field in RX_FIELDS}
        if any(rx_values.values()):
            current_rx = rx_values
        drug_values = {field: _clean(row.get(field)) for field in DRUG_FIELDS}
        if not current_rx or not any(drug_values.values()):
            continue
        records.append({**current_rx, **drug_values, "_row": idx})
    if not records:
        warnings.append("No medication rows were parsed from the CSV.")
    return records, warnings, None


def _load_records(path: Path) -> tuple[list[dict[str, Any]], list[str], str | None]:
    suffix = path.suffix.lower()
    if suffix == ".xlsx":
        return _load_xlsx(path)
    if suffix == ".csv":
        return _load_csv(path)
    return [], [f"Unsupported file type: {suffix or '(none)'}."], None


def _group_prescriptions(records: list[dict[str, Any]]) -> list[tuple[str, list[dict[str, Any]]]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    order: list[str] = []
    for record in records:
        key = record.get("处方号") or f"row-{record['_row']}"
        if key not in grouped:
            order.append(key)
        grouped[key].append(record)
    return [(key, grouped[key]) for key in order]


def _flag(code: str, severity: str, message: str, *, row_number: int | None = None) -> dict[str, Any]:
    item = {"code": code, "severity": severity, "message": message}
    if row_number is not None:
        item["row_reference"] = {"source_type": "runtime_file_row", "row_number": row_number}
    return item


def _review_prescription(rows: list[dict[str, Any]]) -> dict[str, Any]:
    first = rows[0]
    flags: list[dict[str, Any]] = []

    missing_rx = [field for field in REQUIRED_RX_FIELDS if not first.get(field)]
    if missing_rx:
        flags.append(
            _flag(
                "missing_required_prescription_field",
                "insufficient_info",
                f"Prescription is missing required field(s): {', '.join(missing_rx)}.",
                row_number=int(first["_row"]),
            )
        )

    ppi_rows = [row for row in rows if PPI_PATTERN.search(row.get("通用名称", ""))]
    if not ppi_rows:
        flags.append(
            _flag(
                "no_ppi_drug_detected",
                "insufficient_info",
                "No PPI drug name was detected in this prescription table row group.",
                row_number=int(first["_row"]),
            )
        )
    elif len(ppi_rows) > 1:
        flags.append(
            _flag(
                "multiple_ppi_drugs_detected",
                "needs_review",
                f"Detected {len(ppi_rows)} PPI medication rows in one prescription.",
                row_number=int(ppi_rows[0]["_row"]),
            )
        )

    for row in rows:
        missing_drug = [field for field in REQUIRED_DRUG_FIELDS if not row.get(field)]
        if missing_drug:
            flags.append(
                _flag(
                    "missing_required_drug_field",
                    "needs_review",
                    f"Medication row {row['_row']} is missing field(s): {', '.join(missing_drug)}.",
                    row_number=int(row["_row"]),
                )
            )

    diagnosis = first.get("诊断", "")
    med_names = "；".join(row.get("通用名称", "") for row in rows)
    if GI_INDICATION_PATTERN.search(diagnosis):
        indication_hint = "gi_diagnosis"
    elif ANTITHROMBOTIC_PATTERN.search(med_names):
        indication_hint = "antithrombotic_or_nsaid_co_medication"
    else:
        indication_hint = "no_obvious_ppi_indication_hint"
        flags.append(
            _flag(
                "no_obvious_ppi_indication_hint",
                "needs_review",
                "Diagnosis and co-medications do not contain a simple PPI indication hint; manual review is needed.",
                row_number=int(first["_row"]),
            )
        )

    status = _max_status([flag["severity"] for flag in flags])
    return {
        "serial_no": first.get("序号", ""),
        "prescription_no": first.get("处方号", ""),
        "prescription_date": first.get("处方日期", ""),
        "gender": first.get("性别", ""),
        "age_text": first.get("年龄", ""),
        "department": first.get("科室", ""),
        "diagnosis": diagnosis,
        "medication_count": len(rows),
        "ppi_drugs": [row.get("通用名称", "") for row in ppi_rows],
        "indication_hint": indication_hint,
        "flags": flags,
        "status": status,
        "row_reference": {
            "source_type": "runtime_file_row",
            "first_row": min(int(row["_row"]) for row in rows),
            "last_row": max(int(row["_row"]) for row in rows),
        },
    }


def build_result(input_path: Path) -> dict[str, Any]:
    records, load_warnings, sheet_name = _load_records(input_path)
    prescriptions = [_review_prescription(rows) for _, rows in _group_prescriptions(records)]
    status_counts = Counter(item["status"] for item in prescriptions)
    flag_counts = Counter(flag["code"] for item in prescriptions for flag in item["flags"])
    ppi_rows = [record for record in records if PPI_PATTERN.search(record.get("通用名称", ""))]
    ppi_prescriptions = {
        record.get("处方号") or f"row-{record['_row']}"
        for record in ppi_rows
    }

    if not prescriptions:
        overall = "insufficient_info"
    else:
        overall = _max_status([item["status"] for item in prescriptions])

    return {
        "schema_version": "ppi_prescription_table_review_v1",
        "clinical_disclaimer": CLINICAL_DISCLAIMER,
        "status_legend": STATUS_LEGEND,
        "input_file_summary": {
            "file_name": input_path.name,
            "sheet_name": sheet_name,
            "medication_row_count": len(records),
            "prescription_count": len(prescriptions),
            "ppi_medication_row_count": len(ppi_rows),
            "ppi_prescription_count": len(ppi_prescriptions),
        },
        "aggregate_counts": {
            "status_counts": dict(sorted(status_counts.items())),
            "flag_counts": dict(sorted(flag_counts.items())),
        },
        "prescriptions": prescriptions,
        "file_warnings": [{"code": "parse_warning", "message": warning} for warning in load_warnings],
        "overall_status": overall,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Parse and review a PPI prescription table.")
    parser.add_argument("--input", required=True, help="Path to an uploaded .xlsx or .csv file under /input")
    parser.add_argument("--output", required=True, help="Path for /output/result.json")
    args = parser.parse_args()

    input_path = Path(args.input)
    output_path = Path(args.output)
    result = build_result(input_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "ok": True,
                "output": str(output_path),
                "overall_status": result["overall_status"],
                "prescription_count": result["input_file_summary"]["prescription_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
