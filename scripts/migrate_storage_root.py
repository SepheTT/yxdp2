#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = REPO_ROOT / "storage"
DEFAULT_TARGET = Path.home() / ".yxdp2" / "storage"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_tree(source: Path, target: Path, *, dry_run: bool) -> dict[str, int]:
    stats = {"scanned": 0, "copied": 0, "skipped": 0, "conflicts": 0}
    for source_path in source.rglob("*"):
        if not source_path.is_file():
            continue
        stats["scanned"] += 1
        rel = source_path.relative_to(source)
        target_path = target / rel
        if target_path.exists():
            if target_path.stat().st_size != source_path.stat().st_size:
                stats["conflicts"] += 1
                print(f"CONFLICT {rel}: target exists with different size", file=sys.stderr)
                continue
            if _sha256(target_path) == _sha256(source_path):
                stats["skipped"] += 1
                continue
            stats["conflicts"] += 1
            print(f"CONFLICT {rel}: target exists with different content", file=sys.stderr)
            continue
        if dry_run:
            print(f"WOULD COPY {rel}")
        else:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_path, target_path)
        stats["copied"] += 1
    return stats


def _legacy_storage_key_candidates(source: Path, target: Path, *, dry_run: bool) -> list[dict[str, Any]]:
    backend_root = REPO_ROOT / "backend"
    if str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))

    from app.core.database import fetch_all, get_conn

    candidates: list[dict[str, Any]] = []
    with get_conn() as conn:
        rows = fetch_all(
            conn,
            """
            SELECT file_id, original_name, stored_path, storage_key, storage_status
            FROM files
            WHERE storage_backend = 'local'
              AND lifecycle_status = 'active'
              AND (storage_key IS NULL OR storage_key = '')
              AND stored_path IS NOT NULL
            ORDER BY created_at ASC
            """,
            (),
        )
    for row in rows:
        raw_path = str(row.get("stored_path") or "").strip()
        if not raw_path:
            continue
        try:
            old_raw_path = Path(raw_path).expanduser()
            if not old_raw_path.is_absolute():
                old_raw_path = REPO_ROOT / old_raw_path
            old_path = old_raw_path.resolve(strict=False)
            rel = old_path.relative_to(source)
        except (ValueError, OSError):
            continue
        migrated_path = target / rel
        if dry_run:
            if not old_path.is_file():
                continue
        elif not migrated_path.is_file():
            continue
        candidates.append({
            "file_id": row.get("file_id"),
            "original_name": row.get("original_name"),
            "storage_key": rel.as_posix(),
            "stored_path": str(migrated_path),
            "storage_status": row.get("storage_status"),
        })
    return candidates


def _maybe_report_or_backfill_db(source: Path, target: Path, *, backfill_db: bool, dry_run: bool) -> int:
    try:
        candidates = _legacy_storage_key_candidates(source, target, dry_run=dry_run)
    except Exception as exc:
        print(f"DB legacy storage_key scan skipped: {exc}", file=sys.stderr)
        return 0

    if not candidates:
        print("legacy DB scan: no active local files without storage_key need migration")
        return 0

    print(
        "legacy DB scan: "
        f"{len(candidates)} active local file rows have no storage_key but can be backfilled"
    )
    for item in candidates[:10]:
        print(
            "  "
            f"{item['file_id']} {item.get('original_name') or ''} -> {item['storage_key']}"
        )
    if len(candidates) > 10:
        print(f"  ... +{len(candidates) - 10} more")

    if not backfill_db:
        print("legacy DB scan: rerun with --backfill-db to update storage_key/stored_path")
        return len(candidates)
    if dry_run:
        print("legacy DB scan: --dry-run set, DB backfill not applied")
        return len(candidates)

    from app.core.database import execute, get_conn, utc_now_iso

    now = utc_now_iso()
    with get_conn() as conn:
        for item in candidates:
            execute(
                conn,
                """
                UPDATE files
                SET storage_key = %s,
                    stored_path = %s,
                    storage_status = 'available',
                    storage_missing_detected_at = NULL,
                    storage_last_checked_at = %s
                WHERE file_id = %s
                  AND storage_backend = 'local'
                  AND lifecycle_status = 'active'
                  AND (storage_key IS NULL OR storage_key = '')
                """,
                (item["storage_key"], item["stored_path"], now, item["file_id"]),
            )
        conn.commit()
    print(f"legacy DB scan: backfilled {len(candidates)} file rows")
    return len(candidates)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Copy legacy repo-local storage into the safe out-of-repo STORAGE_ROOT."
    )
    parser.add_argument("--from", dest="source", default=str(DEFAULT_SOURCE), help="legacy storage root")
    parser.add_argument("--to", dest="target", default=str(DEFAULT_TARGET), help="new storage root")
    parser.add_argument("--dry-run", action="store_true", help="show files that would be copied")
    parser.add_argument(
        "--skip-db-scan",
        action="store_true",
        help="do not scan the local DB for legacy files rows without storage_key",
    )
    parser.add_argument(
        "--backfill-db",
        action="store_true",
        help="backfill storage_key/stored_path for legacy local files rows after copying",
    )
    args = parser.parse_args()

    source = Path(args.source).expanduser().resolve(strict=False)
    target = Path(args.target).expanduser().resolve(strict=False)
    repo_root = REPO_ROOT.resolve(strict=False)

    if not source.exists():
        print(f"source storage root does not exist: {source}", file=sys.stderr)
        return 1
    if source == target:
        print("source and target storage roots are the same", file=sys.stderr)
        return 1
    try:
        target.relative_to(repo_root)
        print(
            f"target storage root is inside the git worktree and is unsafe: {target}",
            file=sys.stderr,
        )
        return 1
    except ValueError:
        pass

    stats = _copy_tree(source, target, dry_run=args.dry_run)
    if stats["conflicts"] and args.backfill_db and not args.dry_run:
        print("storage conflicts found; refusing --backfill-db until conflicts are resolved", file=sys.stderr)
        return 2
    pending_db_rows = 0
    if not args.skip_db_scan:
        pending_db_rows = _maybe_report_or_backfill_db(
            source,
            target,
            backfill_db=args.backfill_db,
            dry_run=args.dry_run,
        )
    print(
        "storage migration complete: "
        f"scanned={stats['scanned']} copied={stats['copied']} "
        f"skipped={stats['skipped']} conflicts={stats['conflicts']} "
        f"legacy_db_rows_without_storage_key={pending_db_rows} "
        f"source={source} target={target}"
    )
    return 2 if stats["conflicts"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
