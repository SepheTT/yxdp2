#!/usr/bin/env python3
"""Backfill snapshots for all published skill versions."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.database_pg import get_engine
from app.core.database import fetch_all
from app.services.skill_snapshot_service import create_version_snapshot


def main():
    engine = get_engine()
    with engine.connect() as conn:
        rows = fetch_all(conn, """
            SELECT sv.skill_version_id, sv.skill_id, sv.version_label, sv.snapshot_digest
            FROM skill_versions sv
            WHERE sv.is_published = 1
            ORDER BY sv.created_at
        """)

        total = len(rows)
        created = 0
        skipped = 0
        failed = 0

        for row in rows:
            vid = row["skill_version_id"]
            sid = row["skill_id"]
            label = row["version_label"]

            if row.get("snapshot_digest"):
                print(f"  skip {vid[:12]}... ({label}) — already has snapshot")
                skipped += 1
                continue

            try:
                manifest = create_version_snapshot(conn, sid, vid)
                print(f"  ✓ {vid[:12]}... ({label}) — {manifest['content_digest'][:24]}")
                created += 1
            except Exception as exc:
                print(f"  ✗ {vid[:12]}... ({label}) — {exc}")
                failed += 1

        conn.commit()
        print(f"\nDone: {total} published versions, {created} snapshots created, {skipped} skipped, {failed} failed")


if __name__ == "__main__":
    main()
