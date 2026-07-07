#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import get_conn, init_db  # noqa: E402
from app.services.knowledge_item_service import (  # noqa: E402
    dry_run_497_source,
    generate_collection_report,
    import_v3a0_fixtures_to_db,
    load_json,
    route_collection_for_consumer,
)


DEFAULT_FIXTURES_DIR = ROOT / "tasks" / "knowledge-asset-v3a0-fixtures"
DEFAULT_497_SOURCE = ROOT / "tasks" / "distilled-content-usage-and-issues-2026-07-06.md"
DEFAULT_REPORT_JSON = ROOT / "tasks" / "knowledge-asset-v3a1-import-report-2026-07-07.json"
DEFAULT_REPORT_MD = ROOT / "tasks" / "knowledge-asset-v3a1-import-report-2026-07-07.md"


def main() -> int:
    parser = argparse.ArgumentParser(description="Import v3a-1 knowledge-item fixtures and write a dry-run report.")
    parser.add_argument("--fixtures-dir", default=str(DEFAULT_FIXTURES_DIR))
    parser.add_argument("--consumer-inventory", default=str(DEFAULT_FIXTURES_DIR / "ppi_consumer_facts_inventory.json"))
    parser.add_argument("--dry-run-497-source", default=str(DEFAULT_497_SOURCE))
    parser.add_argument("--collection-id", default=None)
    parser.add_argument("--report-json", default=str(DEFAULT_REPORT_JSON))
    parser.add_argument("--report-md", default=str(DEFAULT_REPORT_MD))
    args = parser.parse_args()

    init_db()
    with get_conn() as conn:
        import_result = import_v3a0_fixtures_to_db(
            conn,
            args.fixtures_dir,
            collection_id=args.collection_id,
        )
        consumer_inventory = load_json(args.consumer_inventory)
        decisions = route_collection_for_consumer(conn, import_result.collection_id, consumer_inventory)
        dry_run = dry_run_497_source(args.dry_run_497_source)
        report = generate_collection_report(conn, import_result.collection_id, dry_run_497=dry_run)
        report["routing_decisions"] = decisions
        report["import_result"] = {
            "collection_id": import_result.collection_id,
            "item_count": import_result.item_count,
            "capsule_count": import_result.capsule_count,
            "content_hash": import_result.content_hash,
        }
        conn.commit()

    report_json = Path(args.report_json)
    report_json.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    Path(args.report_md).write_text(_markdown_report(report), encoding="utf-8")
    print(f"wrote {report_json}")
    return 0


def _markdown_report(report: dict) -> str:
    routing = report.get("routing_by_consumer_execution") or {}
    dry_run = report.get("dry_run_497") or {}
    return "\n".join(
        [
            "# Knowledge Asset v3a-1 Import Report",
            "",
            f"- collection_id: `{report.get('collection_id')}`",
            f"- collection_status: `{report.get('collection_status')}`",
            f"- content_hash: `{report.get('content_hash')}`",
            f"- item_count: `{report.get('item_count')}`",
            f"- capsule_count: `{report.get('capsule_count')}`",
            f"- routing_by_consumer_execution: `{json.dumps(routing, ensure_ascii=False, sort_keys=True)}`",
            f"- rule_assets_inserted: `{report.get('rule_assets_inserted')}`",
            f"- dry_run_497.status: `{dry_run.get('status')}`",
            f"- dry_run_497.writes_db: `{dry_run.get('writes_db')}`",
            "",
            "v3a-1 does not import the 497 distilled items into `knowledge_items` or `rule_assets`.",
            "",
        ]
    )


if __name__ == "__main__":
    raise SystemExit(main())
