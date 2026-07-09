#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import get_conn  # noqa: E402
from app.services.knowledge_item_service import import_workbench_run_to_knowledge_staging  # noqa: E402


def _resolve(path_text: str) -> Path:
    path = Path(path_text)
    return path if path.is_absolute() else ROOT / path


def _redacted_report(report: dict[str, Any], *, committed: bool, rolled_back: bool) -> dict[str, Any]:
    return {
        "writes_db": report.get("writes_db"),
        "committed": committed,
        "rolled_back": rolled_back,
        "collection_id": report.get("collection_id"),
        "source_manifest_id": report.get("source_manifest_id"),
        "source_id": report.get("source_id"),
        "source_doc_type": report.get("source_doc_type"),
        "workbench_source_doc_type": report.get("workbench_source_doc_type"),
        "canonical_item_count": report.get("canonical_item_count"),
        "importable_item_count": report.get("importable_item_count"),
        "skipped_workbench_rejected_count": report.get("skipped_workbench_rejected_count"),
        "skipped_workbench_merge_count": report.get("skipped_workbench_merge_count"),
        "skipped_missing_decision_count": report.get("skipped_missing_decision_count"),
        "item_count": report.get("item_count"),
        "capsule_count": report.get("capsule_count"),
        "items_by_execution_class": report.get("items_by_execution_class"),
        "items_by_review_status": report.get("items_by_review_status"),
        "items_by_type": report.get("items_by_type"),
        "capsules_by_review_status": report.get("capsules_by_review_status"),
        "rule_assets_inserted": report.get("rule_assets_inserted"),
        "rule_collections_inserted": report.get("rule_collections_inserted"),
        "content_hash": report.get("content_hash"),
        "skipped_workbench_rejected": report.get("skipped_workbench_rejected"),
        "skipped_workbench_merge": report.get("skipped_workbench_merge"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Import a go-qualified workbench run into knowledge staging tables")
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--collection-id")
    parser.add_argument("--owner-user-id", default="system")
    parser.add_argument("--expected-source-manifest-id")
    parser.add_argument("--apply", action="store_true", help="Commit writes. Default is dry-run with rollback.")
    parser.add_argument("--out-json")
    args = parser.parse_args()

    run_dir = _resolve(args.run_dir)
    committed = False
    rolled_back = False
    with get_conn() as conn:
        try:
            report = import_workbench_run_to_knowledge_staging(
                conn,
                run_dir,
                collection_id=args.collection_id,
                owner_user_id=args.owner_user_id,
                dry_run=False,
                expected_source_manifest_id=args.expected_source_manifest_id,
            )
            if args.apply:
                conn.commit()
                committed = True
            else:
                conn.rollback()
                rolled_back = True
                report["writes_db"] = False
        except Exception:
            conn.rollback()
            raise

    payload = _redacted_report(report, committed=committed, rolled_back=rolled_back)
    if args.out_json:
        out_path = _resolve(args.out_json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
