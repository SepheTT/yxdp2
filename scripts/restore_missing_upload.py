#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
sys.path.insert(0, str(BACKEND_ROOT))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Restore one missing uploaded file into the configured STORAGE_ROOT."
    )
    parser.add_argument("--file-id", required=True, help="files.file_id to restore")
    parser.add_argument("--source", required=True, help="path to the original file")
    parser.add_argument("--dry-run", action="store_true", help="validate and print destination only")
    parser.add_argument("--overwrite", action="store_true", help="replace an existing destination object")
    args = parser.parse_args()

    from app.core.database import execute, fetch_one, get_conn, utc_now_iso
    from app.core.storage import build_file_storage_key, get_storage

    file_id = str(args.file_id).strip()
    source = Path(args.source).expanduser().resolve(strict=False)
    if not source.is_file():
        print(f"source file does not exist: {source}", file=sys.stderr)
        return 1

    with get_conn() as conn:
        row = fetch_one(conn, "SELECT * FROM files WHERE file_id = %s", (file_id,))
        if not row:
            print(f"file_id not found: {file_id}", file=sys.stderr)
            return 1
        if str(row.get("lifecycle_status") or "active").strip().lower() != "active":
            print(
                f"file_id is not active and will not be restored without a separate undelete flow: {file_id}",
                file=sys.stderr,
            )
            return 1

        actual_sha = _sha256(source)
        expected_sha = str(row.get("file_sha256") or "").strip()
        if expected_sha and actual_sha.lower() != expected_sha.lower():
            print(
                "sha256 mismatch: "
                f"expected={expected_sha} actual={actual_sha} source={source}",
                file=sys.stderr,
            )
            return 1
        try:
            expected_size = int(row.get("file_size_bytes"))
        except (TypeError, ValueError):
            expected_size = -1
        actual_size = source.stat().st_size
        if expected_size >= 0 and actual_size != expected_size:
            print(
                f"file size mismatch: expected={expected_size} actual={actual_size} source={source}",
                file=sys.stderr,
            )
            return 1
        if not expected_sha and expected_size < 0:
            print(
                "cannot verify source file: files row has neither file_sha256 nor file_size_bytes",
                file=sys.stderr,
            )
            return 1

        storage_key = str(row.get("storage_key") or "").strip()
        if not storage_key:
            storage_key = build_file_storage_key(
                "uploads",
                file_id,
                str(row.get("original_name") or source.name),
            )
        destination = get_storage().local_path(storage_key)

        if destination.exists() and not args.overwrite:
            existing_sha = _sha256(destination)
            if existing_sha.lower() != actual_sha.lower():
                print(
                    f"destination already exists with different content: {destination}",
                    file=sys.stderr,
                )
                return 1

        print(f"restore target: {destination}")
        if args.dry_run:
            return 0

        destination.parent.mkdir(parents=True, exist_ok=True)
        if not destination.exists() or args.overwrite:
            shutil.copy2(source, destination)

        now = utc_now_iso()
        execute(
            conn,
            """
            UPDATE files
            SET stored_path = %s,
                storage_backend = 'local',
                storage_key = %s,
                storage_status = 'available',
                storage_missing_detected_at = NULL,
                storage_last_checked_at = %s
            WHERE file_id = %s
              AND lifecycle_status = 'active'
            """,
            (str(destination), storage_key, now, file_id),
        )
        conn.commit()
        print(f"restored file_id={file_id} sha256={actual_sha}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
