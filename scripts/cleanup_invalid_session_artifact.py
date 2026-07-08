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

from app.core.database import fetch_all, fetch_one, get_conn


DEFAULT_ARTIFACT_ID = "art_f4ca615e81184b4d"
DEFAULT_SESSION_ID = "cc0c44a6-a072-4f19-9e2b-75f57a175023"
DEFAULT_SOURCE_RUN_ID = "f1bc1ff9-c4d1-4e5d-afa9-e3392a6061a4"
DEFAULT_SOURCE_ARTIFACT_PATH = "2026Q1_PPI处方点评汇报.pptx"
DEFAULT_SIZE_BYTES = 236


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Remove a verified invalid session_artifacts index row without deleting the underlying file."
    )
    parser.add_argument("--artifact-id", default=DEFAULT_ARTIFACT_ID)
    parser.add_argument("--session-id", default=DEFAULT_SESSION_ID)
    parser.add_argument("--source-run-id", default=DEFAULT_SOURCE_RUN_ID)
    parser.add_argument("--source-artifact-path", default=DEFAULT_SOURCE_ARTIFACT_PATH)
    parser.add_argument("--size-bytes", type=int, default=DEFAULT_SIZE_BYTES)
    parser.add_argument("--execute", action="store_true", help="Apply the deletion. Default is dry-run.")
    args = parser.parse_args()

    receipt: dict[str, Any] = {
        "ok": False,
        "dry_run": not args.execute,
        "artifact_id": args.artifact_id,
        "session_id": args.session_id,
        "source_run_id": args.source_run_id,
        "source_artifact_path": args.source_artifact_path,
        "expected_size_bytes": args.size_bytes,
        "messages_referencing_artifact": [],
        "messages_updated": 0,
        "artifact_versions_deleted": 0,
        "session_artifact_deleted": False,
        "errors": [],
    }

    with get_conn() as conn:
        row = fetch_one(
            conn,
            """
            SELECT artifact_id, session_id, source_run_id, source_artifact_path,
                   size_bytes, title, source_type
            FROM session_artifacts
            WHERE artifact_id = %s
            """,
            (args.artifact_id,),
        )
        if not row:
            receipt["errors"].append("artifact_not_found")
            print(json.dumps(receipt, ensure_ascii=False, indent=2))
            return 1

        expected = {
            "session_id": args.session_id,
            "source_run_id": args.source_run_id,
            "source_artifact_path": args.source_artifact_path,
            "size_bytes": args.size_bytes,
            "source_type": "job_run",
        }
        mismatches = {
            key: {"expected": value, "actual": row.get(key)}
            for key, value in expected.items()
            if row.get(key) != value
        }
        receipt["actual_row"] = dict(row)
        if mismatches:
            receipt["errors"].append({"artifact_row_mismatch": mismatches})
            print(json.dumps(receipt, ensure_ascii=False, indent=2))
            return 1

        version_count_row = fetch_one(
            conn,
            "SELECT COUNT(1) AS cnt FROM artifact_versions WHERE artifact_id = %s",
            (args.artifact_id,),
        )
        receipt["artifact_versions_deleted"] = int((version_count_row or {}).get("cnt") or 0)

        message_rows = fetch_all(
            conn,
            """
            SELECT message_id, artifact_ids_json
            FROM chat_messages
            WHERE session_id = %s
              AND artifact_ids_json LIKE %s
            ORDER BY seq ASC
            """,
            (args.session_id, f"%{args.artifact_id}%"),
        )
        updates: list[tuple[str, str | None]] = []
        for message in message_rows:
            raw = message.get("artifact_ids_json")
            try:
                parsed = json.loads(raw) if isinstance(raw, str) and raw.strip() else []
            except json.JSONDecodeError:
                parsed = []
            if not isinstance(parsed, list) or args.artifact_id not in parsed:
                continue
            filtered = [item for item in parsed if item != args.artifact_id]
            new_value = json.dumps(filtered, ensure_ascii=False) if filtered else None
            updates.append((str(message["message_id"]), new_value))
            receipt["messages_referencing_artifact"].append(str(message["message_id"]))

        if args.execute:
            for message_id, new_value in updates:
                conn.execute(
                    "UPDATE chat_messages SET artifact_ids_json = %s WHERE message_id = %s",
                    (new_value, message_id),
                )
            deleted = conn.execute(
                "DELETE FROM session_artifacts WHERE artifact_id = %s",
                (args.artifact_id,),
            )
            receipt["messages_updated"] = len(updates)
            receipt["session_artifact_deleted"] = bool(deleted.rowcount)
            conn.commit()
        else:
            receipt["messages_updated"] = len(updates)

    receipt["ok"] = True
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
