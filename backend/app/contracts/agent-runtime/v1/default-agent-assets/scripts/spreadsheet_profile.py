#!/usr/bin/env python3
"""Profile uploaded spreadsheets before Default Agent analysis.

The output is intentionally compact and audit-oriented: it shows raw rows,
candidate header rows, continuation-row risk, and amount totals under both
"all detail rows" and "first row per record" interpretations.
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path


HEADER_TERMS = ("序号", "处方号", "患者ID", "科室", "医生工号", "医生", "医师", "诊断", "通用名称", "药品", "金额")
DRUG_TERMS = ("通用名称", "药品", "药品名称")
AMOUNT_TERMS = ("金额", "费用", "价格")


def norm(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def to_decimal(value) -> Decimal | None:
    text = norm(value).replace(",", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def cell(row: list, index: int | None) -> str:
    if index is None or index < 0 or index >= len(row):
        return ""
    return norm(row[index])


def find_column(rows: list[list], terms: tuple[str, ...], scan_rows: int = 20) -> int | None:
    best: tuple[int, int] | None = None
    for r_idx, row in enumerate(rows[:scan_rows], start=1):
        for c_idx, value in enumerate(row):
            text = norm(value)
            if any(term in text for term in terms):
                score = 100 - r_idx
                if best is None or score > best[0]:
                    best = (score, c_idx)
    return None if best is None else best[1]


def header_candidates(rows: list[list]) -> list[int]:
    hits: list[int] = []
    for idx, row in enumerate(rows[:20], start=1):
        text = "\t".join(norm(v) for v in row)
        score = sum(1 for term in HEADER_TERMS if term in text)
        if score >= 2:
            hits.append(idx)
    return hits


def print_rows(rows: list[list], limit: int = 10) -> None:
    for idx, row in enumerate(rows[:limit], start=1):
        trimmed = [norm(v) for v in row]
        while trimmed and trimmed[-1] == "":
            trimmed.pop()
        print(f"row {idx}: {trimmed}")


def profile_rows(sheet_name: str, rows: list[list], merged_ranges: list[str] | None = None) -> None:
    max_cols = max((len(row) for row in rows), default=0)
    print(f"\n## Sheet: {sheet_name}")
    print(f"shape: rows={len(rows)}, cols={max_cols}")
    if merged_ranges:
        print("merged_ranges:", merged_ranges[:20])
    print("raw_first_rows:")
    print_rows(rows)

    headers = header_candidates(rows)
    print("candidate_header_rows:", headers or "none")
    data_start = (max(headers) if headers else 1) + 1
    print("assumed_data_start_row:", data_start)

    seq_col = find_column(rows, ("序号",))
    rx_col = find_column(rows, ("处方号",))
    dept_col = find_column(rows, ("科室",))
    doctor_col = find_column(rows, ("医生工号", "医生", "医师"))
    drug_col = find_column(rows, DRUG_TERMS)
    amount_col = find_column(rows, AMOUNT_TERMS)
    print("detected_columns:", {
        "seq": seq_col + 1 if seq_col is not None else None,
        "prescription_no": rx_col + 1 if rx_col is not None else None,
        "department": dept_col + 1 if dept_col is not None else None,
        "doctor": doctor_col + 1 if doctor_col is not None else None,
        "drug": drug_col + 1 if drug_col is not None else None,
        "amount": amount_col + 1 if amount_col is not None else None,
    })

    if amount_col is None:
        print("amount_validation: no amount-like column detected")
        return

    current = {"seq": "", "rx": "", "dept": "", "doctor": ""}
    all_detail_total = Decimal("0")
    first_line_total = Decimal("0")
    all_detail_rows = 0
    first_line_rows = 0
    prescription_keys: set[tuple[str, str]] = set()
    continuation_amount_rows = 0
    by_doctor: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    by_dept: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))
    by_drug: dict[str, Decimal] = defaultdict(lambda: Decimal("0"))

    for raw_idx, row in enumerate(rows[data_start - 1 :], start=data_start):
        amount = to_decimal(cell(row, amount_col))
        seq = cell(row, seq_col)
        rx = cell(row, rx_col)
        dept = cell(row, dept_col)
        doctor = cell(row, doctor_col)
        drug = cell(row, drug_col)
        if seq:
            current["seq"] = seq
        if rx:
            current["rx"] = rx
        if dept:
            current["dept"] = dept
        if doctor:
            current["doctor"] = doctor
        if amount is None:
            continue
        all_detail_rows += 1
        all_detail_total += amount
        if not rx and (current["rx"] or current["seq"]):
            continuation_amount_rows += 1
        if rx or seq:
            first_line_rows += 1
            first_line_total += amount
        key = (current["seq"], current["rx"])
        if any(key):
            prescription_keys.add(key)
        by_doctor[current["doctor"] or "(blank)"] += amount
        by_dept[current["dept"] or "(blank)"] += amount
        by_drug[drug or "(blank)"] += amount

    print("amount_validation:", {
        "all_detail_amount_rows": all_detail_rows,
        "all_detail_total": f"{all_detail_total:.2f}",
        "first_line_amount_rows": first_line_rows,
        "first_line_total": f"{first_line_total:.2f}",
        "continuation_amount_rows": continuation_amount_rows,
        "distinct_prescriptions_after_fill_forward": len(prescription_keys),
    })
    if continuation_amount_rows and all_detail_total != first_line_total:
        print(
            "WARNING: continuation rows contain amounts. Do not drop blank prescription/sequence rows; "
            "forward-fill record-level columns before summing amounts."
        )
    for label, mapping in (("top_doctors", by_doctor), ("top_departments", by_dept), ("top_drugs", by_drug)):
        ranked = sorted(mapping.items(), key=lambda kv: kv[1], reverse=True)[:5]
        print(label + ":", [(k, f"{v:.2f}") for k, v in ranked])


def profile_xlsx(path: Path) -> None:
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True, read_only=False)
    print("workbook:", path.name)
    print("sheets:", wb.sheetnames)
    for ws in wb.worksheets:
        rows = [list(row) for row in ws.iter_rows(values_only=True)]
        profile_rows(ws.title, rows, [str(rng) for rng in ws.merged_cells.ranges])


def profile_csv(path: Path) -> None:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        rows = [row for row in csv.reader(f)]
    profile_rows(path.name, rows)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python3 /skill/scripts/spreadsheet_profile.py /input/file.xlsx", file=sys.stderr)
        return 2
    path = Path(argv[1])
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm"}:
        profile_xlsx(path)
        return 0
    if suffix in {".csv", ".tsv"}:
        profile_csv(path)
        return 0
    print(f"unsupported spreadsheet type: {suffix}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
