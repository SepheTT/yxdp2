#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import get_conn
from app.services.session_artifact_backfill import (
    backfill_ai_message_batch,
    backfill_run_batch,
    generate_backfill_batch_id,
    rollback_backfill_batch,
)


def _run_backfill(batch_id: str, batch_size: int, dry_run: bool) -> dict:
    offset_messages = 0
    offset_runs = 0
    summary = {
        "batch_id": batch_id,
        "scanned_messages": 0,
        "scanned_runs": 0,
        "created_counts": {
            "from_artifact_json": 0,
            "from_run_file": 0,
            "from_run_output": 0,
        },
        "skipped_conflict": 0,
        "failed": 0,
        "artifact_ids_json_backfilled": 0,
        "failures": [],
        "dry_run": dry_run,
    }

    with get_conn() as conn:
        while True:
            report = backfill_ai_message_batch(
                conn,
                batch_id=batch_id,
                limit=batch_size,
                offset=offset_messages,
                dry_run=dry_run,
            )
            if report.scanned_messages == 0:
                break
            _merge_summary(summary, report.to_dict())
            if not dry_run:
                conn.commit()
            offset_messages += batch_size

        while True:
            report = backfill_run_batch(
                conn,
                batch_id=batch_id,
                limit=batch_size,
                offset=offset_runs,
                dry_run=dry_run,
            )
            if report.scanned_runs == 0:
                break
            _merge_summary(summary, report.to_dict())
            if not dry_run:
                conn.commit()
            offset_runs += batch_size

    return summary


def _merge_summary(summary: dict, report: dict) -> None:
    summary["scanned_messages"] += int(report.get("scanned_messages") or 0)
    summary["scanned_runs"] += int(report.get("scanned_runs") or 0)
    summary["skipped_conflict"] += int(report.get("skipped_conflict") or 0)
    summary["failed"] += int(report.get("failed") or 0)
    summary["artifact_ids_json_backfilled"] += int(report.get("artifact_ids_json_backfilled") or 0)
    for key, value in (report.get("created_counts") or {}).items():
        summary["created_counts"][key] = summary["created_counts"].get(key, 0) + int(value or 0)
    summary["failures"].extend(report.get("failures") or [])


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill unified chat session artifacts.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="Run the backfill job")
    run_parser.add_argument("--batch-id", default=generate_backfill_batch_id())
    run_parser.add_argument("--batch-size", type=int, default=100)
    run_parser.add_argument("--dry-run", action="store_true")

    rollback_parser = subparsers.add_parser("rollback", help="Rollback a previous backfill batch")
    rollback_parser.add_argument("--batch-id", required=True)

    args = parser.parse_args()

    if args.command == "run":
        report = _run_backfill(args.batch_id, args.batch_size, args.dry_run)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    with get_conn() as conn:
        result = rollback_backfill_batch(conn, args.batch_id)
        conn.commit()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
