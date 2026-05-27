#!/usr/bin/env python3
"""Cleanup utility: list / delete skills whose skill_name matches a pattern.

Default mode is **dry-run** — it prints what would be deleted and the row counts
of every related table, without touching the database.

Examples
--------
# Dry-run, default pattern "test-%"
python scripts/cleanup_test_skills.py

# Dry-run with a custom pattern
python scripts/cleanup_test_skills.py --pattern 'test-%'

# Real delete (will refuse if any matched skill has an active external exposure)
python scripts/cleanup_test_skills.py --apply --yes

# Real delete including skills that have active external exposures
python scripts/cleanup_test_skills.py --apply --yes --include-exposed
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import get_settings  # noqa: E402
from app.core.database import execute, fetch_all, fetch_one  # noqa: E402
from app.services.skill_service import delete_skill  # noqa: E402

import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402


# Related tables we want to report on for each matched skill.
# Each entry: (table, column, where_predicate_template)
# %s placeholder is bound to skill_id.
RELATED_COUNT_QUERIES: list[tuple[str, str]] = [
    ("skill_versions",                  "SELECT COUNT(*) AS n FROM skill_versions WHERE skill_id = %s"),
    ("skill_installs",                  "SELECT COUNT(*) AS n FROM skill_installs WHERE installed_skill_id = %s"),
    ("skill_market_listings",           "SELECT COUNT(*) AS n FROM skill_market_listings WHERE skill_id = %s"),
    ("skill_kb_bindings",               "SELECT COUNT(*) AS n FROM skill_kb_bindings WHERE skill_id = %s"),
    ("skill_data_tables",               "SELECT COUNT(*) AS n FROM skill_data_tables WHERE skill_id = %s"),
    ("skill_eval_iterations",           "SELECT COUNT(*) AS n FROM skill_eval_iterations WHERE skill_id = %s"),
    ("skill_eval_cases",                "SELECT COUNT(*) AS n FROM skill_eval_cases WHERE skill_id = %s"),
    ("general_runs",                    "SELECT COUNT(*) AS n FROM general_runs WHERE skill_id = %s"),
    ("external_skill_exposures",        "SELECT COUNT(*) AS n FROM external_skill_exposures WHERE skill_id = %s"),
    ("skill_version_external_interfaces","SELECT COUNT(*) AS n FROM skill_version_external_interfaces WHERE skill_id = %s"),
    ("skill_publish_approval_tokens",   "SELECT COUNT(*) AS n FROM skill_publish_approval_tokens WHERE skill_id = %s"),
    ("publish_attempt_audit",           "SELECT COUNT(*) AS n FROM publish_attempt_audit WHERE skill_id = %s"),
    ("qc_run",                          "SELECT COUNT(*) AS n FROM qc_run WHERE skill_id = %s"),
]


def find_skills(conn: Any, pattern: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT skill_id, skill_code, skill_name, owner_user_id,
               status, capability_type, skill_kind, created_at, updated_at
        FROM skills
        WHERE skill_name ILIKE %s
        ORDER BY created_at DESC, skill_id
        """,
        (pattern,),
    )


def count_related(conn: Any, skill_id: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table, sql in RELATED_COUNT_QUERIES:
        try:
            row = fetch_one(conn, sql, (skill_id,))
            counts[table] = int(row["n"]) if row else 0
        except Exception as exc:
            counts[table] = -1
            print(f"  ! count failed for {table}: {exc}", file=sys.stderr)
    return counts


def active_exposures(conn: Any, skill_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT exposure_id, external_skill_id, tenant_id, status
        FROM external_skill_exposures
        WHERE skill_id = %s AND status <> 'draft'
        ORDER BY status, exposure_id
        """,
        (skill_id,),
    )


def cleanup_extra_restrict_refs(conn: Any, skill_id: str) -> None:
    """Delete RESTRICT-FK rows that the in-app delete_skill() does not handle."""
    execute(
        conn,
        """DELETE FROM external_skill_runs
           WHERE exposure_id IN (SELECT exposure_id FROM external_skill_exposures WHERE skill_id = %s)""",
        (skill_id,),
    )
    execute(conn, "DELETE FROM external_skill_exposures WHERE skill_id = %s", (skill_id,))
    execute(conn, "DELETE FROM skill_version_external_interfaces WHERE skill_id = %s", (skill_id,))
    execute(conn, "DELETE FROM skill_publish_approval_tokens WHERE skill_id = %s", (skill_id,))
    execute(conn, "DELETE FROM publish_attempt_audit WHERE skill_id = %s", (skill_id,))
    execute(
        conn,
        """DELETE FROM chart_qc_consistency_gate_runs
           WHERE skill_version_id IN (SELECT skill_version_id FROM skill_versions WHERE skill_id = %s)""",
        (skill_id,),
    )
    execute(
        conn,
        """DELETE FROM method_dryrun_runs
           WHERE skill_version_id IN (SELECT skill_version_id FROM skill_versions WHERE skill_id = %s)""",
        (skill_id,),
    )
    # qc_run.skill_id is nullable — NULL it instead of deleting historical runs
    execute(conn, "UPDATE qc_run SET skill_id = NULL WHERE skill_id = %s", (skill_id,))
    # skill_packages.materialized_skill_id is nullable — NULL it
    execute(conn, "UPDATE skill_packages SET materialized_skill_id = NULL WHERE materialized_skill_id = %s", (skill_id,))


def write_backup(skills_rows: list[dict[str, Any]], report: list[dict[str, Any]]) -> Path:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = ROOT / "tasks" / f"skill-cleanup-backup-{ts}.json"
    payload = {
        "timestamp_utc": ts,
        "pattern": "snapshot",
        "skills": [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()} for row in skills_rows],
        "related_counts": report,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="List / delete skills matching a name pattern.")
    parser.add_argument("--pattern", default="test-%", help="SQL ILIKE pattern for skill_name (default: 'test-%%').")
    parser.add_argument("--apply", action="store_true", help="Actually delete. Default is dry-run.")
    parser.add_argument("--yes", action="store_true", help="Skip confirmation prompt (only with --apply).")
    parser.add_argument(
        "--include-exposed",
        action="store_true",
        help="Allow deleting skills that have non-draft external exposures (risk: external API 404).",
    )
    args = parser.parse_args()

    settings = get_settings()
    conn = psycopg.connect(settings.pg_dsn, row_factory=dict_row, autocommit=False)
    try:
        skills = find_skills(conn, args.pattern)
        if not skills:
            print(f"No skills match pattern: {args.pattern!r}")
            return 0

        print(f"Matched {len(skills)} skills (pattern={args.pattern!r}):\n")
        report: list[dict[str, Any]] = []
        exposed_blockers: list[str] = []

        for skill in skills:
            sid = skill["skill_id"]
            sid_short = sid[:8]
            name = skill["skill_name"]
            owner = skill["owner_user_id"]
            print(f"- {sid_short}  name={name!r}  owner={owner}  status={skill['status']}")

            counts = count_related(conn, sid)
            for table, n in counts.items():
                if n != 0:
                    marker = " ⚠️" if table in {"external_skill_exposures", "general_runs"} and n > 0 else ""
                    print(f"    {table:40s} {n}{marker}")

            exposures = active_exposures(conn, sid)
            if exposures:
                exposed_blockers.append(sid_short)
                print(f"    !! ACTIVE EXTERNAL EXPOSURES (non-draft):")
                for exp in exposures:
                    print(f"       exposure_id={exp['exposure_id']}  external_skill_id={exp['external_skill_id']}  "
                          f"tenant={exp['tenant_id'] or '<global>'}  status={exp['status']}")

            report.append({"skill_id": sid, "skill_name": name, "owner_user_id": owner, "related": counts,
                           "active_exposures": exposures})
            print()

        backup_path = write_backup(skills, report)
        print(f"Backup snapshot written: {backup_path.relative_to(ROOT)}")

        if not args.apply:
            print("\nDry-run only. Re-run with --apply --yes to actually delete.")
            if exposed_blockers:
                print(f"NOTE: {len(exposed_blockers)} skill(s) have active external exposures. "
                      "Use --include-exposed to delete them anyway.")
            return 0

        if exposed_blockers and not args.include_exposed:
            print(f"\nABORT: {len(exposed_blockers)} skill(s) have active external exposures (see above).", file=sys.stderr)
            print("Re-run with --include-exposed to delete anyway, or remove those exposures first.", file=sys.stderr)
            return 2

        if not args.yes:
            print(f"\nAbout to permanently delete {len(skills)} skills and all related rows.")
            answer = input("Type YES to confirm: ").strip()
            if answer != "YES":
                print("Aborted.")
                return 1

        failures: list[tuple[str, str]] = []
        for skill in skills:
            sid = skill["skill_id"]
            try:
                cleanup_extra_restrict_refs(conn, sid)
                delete_skill(conn, sid)
                conn.commit()
                print(f"  deleted {sid[:8]}  {skill['skill_name']!r}")
            except Exception as exc:
                conn.rollback()
                failures.append((sid, str(exc)))
                print(f"  FAILED {sid[:8]}  {skill['skill_name']!r}: {exc}", file=sys.stderr)

        print(f"\nDone. deleted={len(skills) - len(failures)}  failed={len(failures)}")
        return 0 if not failures else 3

    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
