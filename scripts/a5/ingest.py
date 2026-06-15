#!/usr/bin/env python3
"""A5 Phase 1: ingest the real PPI 处方点评 xlsx → de-identified corpus.

Reads the user's 2026 Q1 PPI prescription-review xlsx (sheet 处方点评工作表),
groups rows by 序号 (a prescription = one patient row + its drug rows), maps the
columns onto the v2 skill's input contract (the keys ppi_review_tools.normalize-
prescription actually parses), DROPS direct identifiers (患者ID / 姓名 / 处方号 /
医生工号), and keeps only prescriptions containing a PPI.

Outputs (both gitignored, under storage/a5-runs/):
  corpus.jsonl   one de-identified prescription per line (the skill input)
  mapping.jsonl  internal record_id ↔ xlsx 序号 (LOCAL ONLY, for clinical cross-check;
                 keyed on 序号, never 处方号)

This is LOCAL de-identification only — it does NOT call the LLM. No PHI is printed
(only counts).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

SHEET = "处方点评工作表"

# 0-based column layout of the 18-wide data rows (2-row header: row2 cols 1-9,
# row3 cols 10-18). Confirmed against the real file.
COL_SEQ = 0       # 序号
COL_RX_NO = 2     # 处方号        — DROP (identifier)
COL_PID = 3       # 患者ID        — DROP (identifier)
COL_SEX = 4       # 性别
COL_AGE = 5       # 年龄
COL_DEPT = 6      # 科室
COL_DOC = 7       # 医生工号      — DROP (identifier)
COL_DX = 8        # 诊断
COL_DRUG = 9      # 通用名称
COL_SPEC = 11     # 规格
COL_DOSE = 14     # 剂量
COL_FREQ = 15     # 给药频次
COL_ROUTE = 16    # 给药途径

# PPI generic-name markers (艾司奥美拉唑 matched by 奥美拉唑).
PPI_MARKERS = ("奥美拉唑", "雷贝拉唑", "泮托拉唑", "兰索拉唑", "艾普拉唑")


def _cell(row: list, idx: int) -> str:
    if idx >= len(row):
        return ""
    v = row[idx]
    return "" if v is None else str(v).strip()


def _drug_from_row(row: list) -> dict | None:
    name = _cell(row, COL_DRUG)
    if not name:
        return None
    return {
        "drug_name": name,
        "spec": _cell(row, COL_SPEC),
        "dose": _cell(row, COL_DOSE),
        "frequency": _cell(row, COL_FREQ),
        "route": _cell(row, COL_ROUTE),
    }


def _is_ppi(drug: dict) -> bool:
    return any(m in (drug.get("drug_name") or "") for m in PPI_MARKERS)


def parse_rows(rows: list[list]) -> list[dict]:
    """Pure: data rows (no header) → de-identified prescription records.

    Each record carries an internal `_seq` (xlsx 序号) for the local mapping; the
    corpus writer strips it. NO direct identifier is ever placed on a record.
    """
    records: list[dict] = []
    current: dict | None = None
    counter = 0
    for row in rows:
        seq = _cell(row, COL_SEQ)
        drug = _drug_from_row(row)
        if seq:  # new prescription starts
            counter += 1
            current = {
                "record_id": f"a5_{counter:04d}",
                "_seq": seq,
                "patient": {
                    "sex": _cell(row, COL_SEX),
                    "age": _cell(row, COL_AGE),
                    "department": _cell(row, COL_DEPT),
                    "diagnosis": _cell(row, COL_DX),
                },
                "drugs": [],
            }
            records.append(current)
        if current is not None and drug is not None:
            current["drugs"].append(drug)
    return records


def filter_ppi(records: list[dict]) -> list[dict]:
    return [r for r in records if any(_is_ppi(d) for d in r["drugs"])]


def to_corpus_record(record: dict) -> dict:
    """Drop the internal _seq → the de-identified skill input."""
    return {"record_id": record["record_id"], "patient": record["patient"], "drugs": record["drugs"]}


def read_xlsx_rows(path: Path) -> list[list]:
    import openpyxl  # local import so unit tests of parse_rows need no xlsx
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=True)
    ws = wb[SHEET]
    rows = list(ws.iter_rows(values_only=True))
    # drop the title row (row1) + the 2-row header (rows 2-3): data starts row 4.
    return [list(r) for r in rows[3:]]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="A5 ingest: xlsx → de-identified PPI corpus")
    ap.add_argument("--xlsx", required=True, help="path to the 处方点评 xlsx")
    ap.add_argument("--out-dir", default="storage/a5-runs", help="gitignored output dir")
    args = ap.parse_args(argv)

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = read_xlsx_rows(Path(args.xlsx))
    all_records = parse_rows(rows)
    ppi_records = filter_ppi(all_records)

    with (out / "corpus.jsonl").open("w", encoding="utf-8") as f:
        for r in ppi_records:
            f.write(json.dumps(to_corpus_record(r), ensure_ascii=False) + "\n")
    with (out / "mapping.jsonl").open("w", encoding="utf-8") as f:
        for r in ppi_records:
            f.write(json.dumps({"record_id": r["record_id"], "seq": r["_seq"]}, ensure_ascii=False) + "\n")

    # counts only — never print PHI
    drug_counts = [len(r["drugs"]) for r in ppi_records]
    print(f"[a5 ingest] total prescriptions parsed: {len(all_records)}")
    print(f"[a5 ingest] PPI-containing prescriptions: {len(ppi_records)}")
    print(f"[a5 ingest] drugs/prescription: min={min(drug_counts, default=0)} "
          f"max={max(drug_counts, default=0)} avg={sum(drug_counts)/len(drug_counts):.1f}" if drug_counts else "[a5 ingest] no PPI prescriptions")
    print(f"[a5 ingest] wrote {out/'corpus.jsonl'} + {out/'mapping.jsonl'} (gitignored, de-identified)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
