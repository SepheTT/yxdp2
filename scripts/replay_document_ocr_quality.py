#!/usr/bin/env python3
"""Offline replay of exported OCR units. Emits only metadata and quality receipts."""
from __future__ import annotations

import argparse
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path

from app.services.document_ocr_quality import SourceUnit, check_source_units, unreliable_pages


def classify(row: dict) -> str:
    # The platform's doc_type is coarse. Folder/title metadata refine the
    # review strata only, and are never passed to the detector.
    doc_type = row["doc_type"]
    label = " ".join(row.get(key) or "" for key in ("folder_name", "doc_title"))
    if doc_type == "drug_label":
        return "说明书"
    if any(value in label for value in ("医保", "收费", "价格项目", "医疗服务价格")):
        return "医保/收费"
    if any(value in label for value in ("检查", "检验", "参考范围")):
        return "检查检验"
    if doc_type in {"guideline", "consensus"}:
        return "指南/共识"
    return "其他"


def replay(row: dict) -> dict:
    snapshot = row["snapshot"]
    if snapshot["lifecycle_status"] == "archived":
        disposition = "archived"
    elif snapshot["bindings"]:
        disposition = "bound"
    else:
        disposition = "not_archived_unbound"
    quality = None
    if row["coverage"] == "available":
        quality = check_source_units(
            SourceUnit(**{**unit, "cells": tuple(unit["cells"])}) for unit in row["units"]
        )
    pages = unreliable_pages(quality)
    remaining = sorted({unit["page"] for unit in row["units"] if unit["page"] not in pages
                        and (unit["text"].strip() or any(cell.strip() for cell in unit["cells"]))})
    evidence = ("partial" if remaining else "unavailable") if pages else (quality or {}).get("outcome", row["coverage"])
    return dict(snapshot=snapshot, category=classify(row), disposition=disposition,
                coverage=row["coverage"], quality=quality, evidence=evidence,
                excluded_pages=pages, remaining_unit_pages=remaining)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    open_snapshot = gzip.open if args.snapshot.suffix == ".gz" else open
    counts = defaultdict(Counter)
    entries = {key: [] for key in ("archived", "bound", "not_archived_unbound")}
    with open_snapshot(args.snapshot, "rt", encoding="utf-8") as stream:
        for line in stream:
            result = replay(json.loads(line))
            entries[result["disposition"]].append(result)
            counts[result["category"]][result["evidence"]] += 1
            counts[result["category"]]["excluded_pages"] += len(result["excluded_pages"])
    print(json.dumps(dict(counts=counts, entries=entries), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
