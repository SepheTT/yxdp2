"""Insert the hospital's default agent groups once (run by hand at deployment).

Moved out of startup bootstrap on purpose: startup never writes business data.
Each group is created empty (names only) and owned by ``--owner`` (default
``admin``). A name the owner already has, even a deleted one, is left alone, so
running the script again changes nothing.

    backend/.venv/bin/python scripts/hospital/seed_agent_groups.py [--owner admin] [--dry-run]
"""
from __future__ import annotations

import argparse
import sys
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import execute, fetch_one, get_conn  # noqa: E402

DEFAULT_AGENT_GROUPS: tuple[str, ...] = (
    "入院评估", "药物重整", "监护计划", "用药干预", "用药教育",
    "用药咨询", "查房备注", "药学服务记录", "TDM", "监护全过程",
)


def seed(conn, owner: str, *, dry_run: bool = False) -> list[str]:
    if not fetch_one(conn, "SELECT 1 AS ok FROM users WHERE user_id = %s", (owner,)):
        raise SystemExit(f"owner account not found: {owner}")
    created = []
    for name in DEFAULT_AGENT_GROUPS:
        if fetch_one(conn, """SELECT 1 AS ok FROM mda_agent_groups
                WHERE created_by = %s AND type = 0 AND name = %s""", (owner, name)):
            continue
        created.append(name)
        if dry_run:
            continue
        execute(conn, """INSERT INTO mda_agent_groups (id, name, description, status, type, level, sort_order, created_by)
            VALUES (%s, %s, '', 1, 0, 1,
                    (SELECT COALESCE(MAX(sort_order), 0) + 1 FROM mda_agent_groups WHERE created_by = %s AND type = 0),
                    %s)""", (str(uuid.uuid4()), name, owner, owner))
    return created


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--owner", default="admin", help="user_id that owns the groups (default: admin)")
    parser.add_argument("--dry-run", action="store_true", help="list what would be created, write nothing")
    args = parser.parse_args()
    with get_conn() as conn:
        created = seed(conn, args.owner, dry_run=args.dry_run)
        if args.dry_run:
            conn.rollback()
        else:
            conn.commit()
    verb = "would create" if args.dry_run else "created"
    print(f"{verb} {len(created)} group(s): {', '.join(created) or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
