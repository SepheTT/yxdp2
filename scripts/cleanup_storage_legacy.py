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
    parser = argparse.ArgumentParser(description="Dry-run or apply cleanup for legacy KB/library storage records")
    parser.add_argument("--env", required=True, help="Execution environment: local or staging")
    parser.add_argument("--apply", action="store_true", help="Actually delete the targeted rows")
    parser.add_argument(
        "--confirm-maintenance-window",
        action="store_true",
        help="Required with --apply to acknowledge this must run with no concurrent writes",
    )
    parser.add_argument("--sample-limit", type=int, default=5, help="Number of sample rows to print")
    args = parser.parse_args()

    from app.core.database import get_conn
    from app.services.storage_cleanup_service import (
        apply_legacy_storage_cleanup,
        plan_legacy_storage_cleanup,
        validate_cleanup_environment,
    )

    try:
        normalized_env = validate_cleanup_environment(args.env)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    with get_conn() as conn:
        try:
            if args.apply:
                if not args.confirm_maintenance_window:
                    print(
                        "ERROR: --apply requires --confirm-maintenance-window",
                        file=sys.stderr,
                    )
                    return 2
                print(
                    "WARNING: apply mode will lock files/kb_documents/kb_chunks and related reference tables; "
                    "run only in a maintenance window with no concurrent writes or workers.",
                    file=sys.stderr,
                )
                result = apply_legacy_storage_cleanup(
                    conn,
                    env=normalized_env,
                    sample_limit=args.sample_limit,
                    maintenance_window=True,
                )
                conn.commit()
            else:
                result = plan_legacy_storage_cleanup(conn, sample_limit=args.sample_limit)
        except Exception:
            conn.rollback()
            raise

    result.pop("target_file_ids", None)
    result.pop("target_doc_ids", None)
    result["environment"] = normalized_env
    result["mode"] = "apply" if args.apply else "dry-run"
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def _run_main() -> int:
    try:
        return main()
    except StorageMaintenanceLocked as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return LOCK_BUSY_EXIT_CODE

if __name__ == "__main__":
    raise SystemExit(_run_main())
