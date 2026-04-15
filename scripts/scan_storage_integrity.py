#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.core.advisory_locks import LOCK_BUSY_EXIT_CODE, StorageMaintenanceLocked


def main() -> int:
    parser = argparse.ArgumentParser(description="Run storage integrity scan and record an audit row")
    parser.add_argument(
        "--mode",
        default="manual",
        choices=["manual", "scheduled", "pre_cutover"],
        help="Scan mode recorded in storage_integrity_scan_runs",
    )
    parser.add_argument(
        "--phase",
        choices=["baseline", "cutover"],
        help="Optional pre_cutover phase marker stored in notes_json",
    )
    parser.add_argument(
        "--allowed-residual-missing",
        type=int,
        help="Optional baseline residual allowance stored in notes_json.allowed_residual_missing",
    )
    parser.add_argument(
        "--notes-json",
        help="Optional extra JSON object merged into notes_json",
    )
    parser.add_argument(
        "--recent-grace-minutes",
        type=int,
        default=5,
        help="Skip files created within the last N minutes",
    )
    args = parser.parse_args()

    if args.recent_grace_minutes < 0 or args.recent_grace_minutes > 10080:
        print("ERROR: --recent-grace-minutes must be between 0 and 10080", file=sys.stderr)
        return 2

    raw_notes: dict[str, object] = {}
    if args.notes_json:
        try:
            parsed = json.loads(args.notes_json)
        except json.JSONDecodeError as exc:
            print(f"ERROR: invalid --notes-json: {exc}", file=sys.stderr)
            return 2
        if not isinstance(parsed, dict):
            print("ERROR: --notes-json must decode to a JSON object", file=sys.stderr)
            return 2
        raw_notes.update(parsed)
    from app.core.database import get_conn
    from app.services.storage_integrity_service import (
        build_storage_scan_notes,
        scan_storage_integrity,
        StorageIntegrityScanNotesError,
    )

    try:
        notes = build_storage_scan_notes(
            scan_mode=args.mode,
            phase=args.phase,
            allowed_residual_missing=args.allowed_residual_missing,
            notes=raw_notes or None,
        )
    except StorageIntegrityScanNotesError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    with get_conn() as conn:
        try:
            result = scan_storage_integrity(
                conn,
                scan_mode=args.mode,
                notes=notes or None,
                recent_grace_minutes=args.recent_grace_minutes,
            )
            conn.commit()
        except StorageMaintenanceLocked as exc:
            conn.rollback()
            print(f"ERROR: {exc}", file=sys.stderr)
            return LOCK_BUSY_EXIT_CODE
        except Exception:
            conn.rollback()
            raise

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("scan_run_recorded") is False:
        record_error = str(result.get("scan_run_record_error") or "UNKNOWN")
        print(
            f"WARNING: scan changes were applied, but audit row insert failed ({record_error})",
            file=sys.stderr,
        )
    if args.mode == "pre_cutover" and str(notes.get("phase") or "").strip().lower() == "cutover":
        gate = result.get("gate") or {}
        return 0 if gate.get("passes") else 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
