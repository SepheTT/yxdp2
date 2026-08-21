#!/usr/bin/env python3
"""Build an auditable strict-isolation benchmark from real persisted MinerU regions.

The benchmark is read-only.  It verifies exact parse/raw identities, measures
strict false positives on at least 50 non-code regions, and proves that the
known MinerU-as-code missed table is still recalled by the strict detector.
Only a passing report hash is suitable for the activation receipt setting.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import fetch_all, get_conn  # noqa: E402
from app.services.document_distillation_scope import canonical_hash  # noqa: E402
from app.services.document_ir_repository_service import load_document_ir  # noqa: E402
from app.services.document_mineru_ir_service import (  # noqa: E402
    MINERU_STRUCTURED_SCHEMA_VERSION,
    SUSPECTED_TABLE_DETECTOR_VERSION,
    detect_suspected_table_candidates,
    strict_table_candidate_source_item_ids,
)


NEGATIVE_TYPES = (
    "paragraph",
    "list",
    "title",
    "page_header",
    "page_footer",
    "page_number",
    "table",
    "image",
)


def _regions(raw: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for page in raw.get("pages") or []:
        if not isinstance(page, dict):
            continue
        page_idx = page.get("page_idx")
        page_no = int(page_idx) + 1 if isinstance(page_idx, int) and not isinstance(page_idx, bool) else None
        for item in page.get("items") or []:
            if not isinstance(item, dict):
                continue
            item_id = str(item.get("item_id") or "").strip()
            item_type = str(item.get("type") or "unknown").strip().lower()
            content = item.get("content") if isinstance(item.get("content"), dict) else {}
            if item_id and item_type in NEGATIVE_TYPES:
                result.append(
                    {
                        "source_item_id": item_id,
                        "source_item_type": item_type,
                        "source_item_content_hash": canonical_hash(content),
                        "page_no": page_no,
                    }
                )
    return result


def _round_robin(regions_by_type: dict[str, list[dict[str, Any]]], count: int) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    offsets = defaultdict(int)
    while len(selected) < count:
        progressed = False
        for item_type in NEGATIVE_TYPES:
            values = regions_by_type.get(item_type) or []
            index = offsets[item_type]
            if index >= len(values):
                continue
            selected.append(values[index])
            offsets[item_type] += 1
            progressed = True
            if len(selected) == count:
                break
        if not progressed:
            break
    return selected


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    all_regions: list[dict[str, Any]] = []
    strict_by_parse: dict[str, set[str]] = {}
    hints_by_parse: dict[str, set[str]] = {}
    with get_conn() as conn:
        documents = fetch_all(
            conn,
            """SELECT doc_id,doc_title,active_parse_run_id
                 FROM kb_documents
                WHERE active_parse_run_id IS NOT NULL
                ORDER BY doc_id""",
        )
        for document in documents:
            parse_run_id = str(document.get("active_parse_run_id") or "")
            loaded = load_document_ir(conn, parse_run_id)
            document_ir = loaded.get("document_ir") or {}
            raw = loaded.get("raw_ocr_payload") or {}
            if raw.get("schema_version") != MINERU_STRUCTURED_SCHEMA_VERSION:
                continue
            raw_hash = str(loaded.get("raw_artifact_hash") or "")
            strict = strict_table_candidate_source_item_ids(
                document_ir=document_ir,
                structured_content=raw,
                raw_artifact_hash=raw_hash,
            )
            hints = {
                str(item.get("source_item_id") or "")
                for item in detect_suspected_table_candidates(
                    document_ir=document_ir,
                    structured_content=raw,
                    raw_artifact_hash=raw_hash,
                )
            }
            strict_by_parse[parse_run_id] = strict
            hints_by_parse[parse_run_id] = hints
            for region in _regions(raw):
                all_regions.append(
                    {
                        "source_document_id": str(document.get("doc_id") or ""),
                        "parse_run_id": parse_run_id,
                        "document_ir_hash": str(document_ir.get("ir_hash") or ""),
                        "raw_artifact_hash": raw_hash,
                        **region,
                    }
                )

        positive_loaded = load_document_ir(conn, args.positive_parse_run_id)
        positive_ir = positive_loaded.get("document_ir") or {}
        positive_raw = positive_loaded.get("raw_ocr_payload") or {}
        positive_raw_hash = str(positive_loaded.get("raw_artifact_hash") or "")
        positive_strict = strict_table_candidate_source_item_ids(
            document_ir=positive_ir,
            structured_content=positive_raw,
            raw_artifact_hash=positive_raw_hash,
        )

    # Deduplicate identical source regions across repeated historical uploads.
    unique: dict[tuple[str, str], dict[str, Any]] = {}
    for region in all_regions:
        key = (str(region["source_item_type"]), str(region["source_item_content_hash"]))
        unique.setdefault(key, region)
    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for region in sorted(
        unique.values(),
        key=lambda item: (
            str(item["source_item_type"]),
            str(item["source_document_id"]),
            int(item.get("page_no") or 0),
            str(item["source_item_id"]),
        ),
    ):
        by_type[str(region["source_item_type"])].append(region)
    selected = _round_robin(by_type, args.minimum_negative_regions)
    strict_false_positives = [
        region
        for region in selected
        if str(region["source_item_id"]) in strict_by_parse.get(str(region["parse_run_id"]), set())
    ]
    review_hints = [
        region
        for region in selected
        if str(region["source_item_id"]) in hints_by_parse.get(str(region["parse_run_id"]), set())
    ]
    positive_recalled = args.positive_source_item_id in positive_strict
    activation_eligible = (
        len(selected) >= args.minimum_negative_regions
        and not strict_false_positives
        and positive_recalled
    )
    evidence = {
        "schema_version": "document_visual_candidate_benchmark/v1",
        "detector_version": SUSPECTED_TABLE_DETECTOR_VERSION,
        "minimum_negative_regions": args.minimum_negative_regions,
        "negative_regions": selected,
        "negative_type_counts": dict(sorted(Counter(item["source_item_type"] for item in selected).items())),
        "strict_false_positive_count": len(strict_false_positives),
        "strict_false_positive_item_ids": [item["source_item_id"] for item in strict_false_positives],
        "review_hint_count": len(review_hints),
        "review_hint_item_ids": [item["source_item_id"] for item in review_hints],
        "positive_case": {
            "parse_run_id": args.positive_parse_run_id,
            "source_item_id": args.positive_source_item_id,
            "document_ir_hash": str(positive_ir.get("ir_hash") or ""),
            "raw_artifact_hash": positive_raw_hash,
            "strict_recalled": positive_recalled,
        },
        "activation_eligible": activation_eligible,
    }
    report = {
        **evidence,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "read_only_guarantees": {
            "database_writes": False,
            "active_document_changes": False,
            "vector_writes": False,
        },
        "activation_receipt": canonical_hash(evidence) if activation_eligible else None,
    }
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True)
    parser.add_argument("--minimum-negative-regions", type=int, default=50)
    parser.add_argument("--positive-parse-run-id", required=True)
    parser.add_argument("--positive-source-item-id", required=True)
    args = parser.parse_args()
    if args.minimum_negative_regions < 50:
        raise ValueError("minimum_negative_regions_must_be_at_least_50")
    report = build_report(args)
    output = Path(args.output).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                "activation_eligible": report["activation_eligible"],
                "negative_regions": len(report["negative_regions"]),
                "strict_false_positive_count": report["strict_false_positive_count"],
                "positive_recalled": report["positive_case"]["strict_recalled"],
                "activation_receipt": report["activation_receipt"],
                "output": str(output),
            },
            ensure_ascii=False,
        )
    )
    return 0 if report["activation_eligible"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
