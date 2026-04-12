#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database_pg import get_engine, init_pg_tables  # noqa: E402
from app.services.phase1_skill_backfill_service import (  # noqa: E402
    infer_skill_canonical_patch,
    infer_skill_version_canonical_patch,
)


def _build_update_sql(table_name: str, id_column: str, patch: dict[str, object]) -> tuple[str, dict[str, object]]:
    sets: list[str] = []
    params: dict[str, object] = {"record_id": record_id}
    for index, (field, value) in enumerate(patch.items()):
        key = f"value_{index}"
        sets.append(f"{field} = :{key}")
        params[key] = value
    sql = f"UPDATE {table_name} SET {', '.join(sets)} WHERE {id_column} = :record_id"
    return sql, params


def run_backfill(*, dry_run: bool, overwrite: bool, skill_id: str | None = None) -> dict[str, int]:
    init_pg_tables()
    engine = get_engine()
    summary = {
        "skills_scanned": 0,
        "skills_updated": 0,
        "versions_scanned": 0,
        "versions_updated": 0,
    }
    with engine.begin() as conn:
        skill_rows = conn.execute(
            text(
                """
                SELECT s.*
                FROM skills s
                WHERE (:skill_id IS NULL OR s.skill_id = :skill_id)
                ORDER BY s.created_at ASC
                """
            ),
            {"skill_id": skill_id},
        ).mappings().all()

        for skill in skill_rows:
            summary["skills_scanned"] += 1
            latest_version = conn.execute(
                text(
                    """
                    SELECT skill_version_id, runtime_mode, created_at
                    FROM skill_versions
                    WHERE skill_id = :skill_id
                    ORDER BY (CASE WHEN is_published = 1 THEN 1 ELSE 0 END) DESC,
                             created_at DESC
                    LIMIT 1
                    """
                ),
                {"skill_id": skill["skill_id"]},
            ).mappings().first()

            skill_patch = infer_skill_canonical_patch(dict(skill), latest_version=dict(latest_version) if latest_version else None)
            skill_updates: dict[str, object] = {}
            for field, value in skill_patch.items():
                if overwrite or skill.get(field) in (None, ""):
                    skill_updates[field] = value
            if skill_updates:
                summary["skills_updated"] += 1
                if not dry_run:
                    sql, params = _build_update_sql("skills", "skill_id", skill_updates)
                    conn.execute(text(sql), params | {"record_id": skill["skill_id"]})

            version_rows = conn.execute(
                text(
                    """
                    SELECT *
                    FROM skill_versions
                    WHERE skill_id = :skill_id
                    ORDER BY created_at ASC
                    """
                ),
                {"skill_id": skill["skill_id"]},
            ).mappings().all()
            for version in version_rows:
                summary["versions_scanned"] += 1
                version_patch = infer_skill_version_canonical_patch(dict(skill), dict(version))
                version_updates: dict[str, object] = {}
                for field, value in version_patch.items():
                    if overwrite or version.get(field) in (None, ""):
                        version_updates[field] = value
                if version_updates:
                    summary["versions_updated"] += 1
                    if not dry_run:
                        sql, params = _build_update_sql("skill_versions", "skill_version_id", version_updates)
                        conn.execute(text(sql), params | {"record_id": version["skill_version_id"]})

    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Backfill Phase 1 canonical skill/version fields")
    parser.add_argument("--dry-run", action="store_true", help="Inspect updates without writing them")
    parser.add_argument("--overwrite", action="store_true", help="Also rewrite existing canonical fields")
    parser.add_argument("--skill-id", help="Restrict backfill to a single skill")
    args = parser.parse_args()

    summary = run_backfill(dry_run=args.dry_run, overwrite=args.overwrite, skill_id=args.skill_id)
    print("=== Phase 1 Canonical Backfill ===")
    for key, value in summary.items():
        print(f"{key}: {value}")
    if args.dry_run:
        print("(dry-run only; no rows updated)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
