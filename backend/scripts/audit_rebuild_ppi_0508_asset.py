#!/usr/bin/env python3
"""Audit and optionally mark a legacy PPI 0508 asset as replaced.

Default mode is read-only.  Execute mode requires an explicit old skill id plus
--confirm-replacement, and uses the published canonical PPI table-batch demo
skill as the replacement target unless --replacement-skill-id is provided.

Run from the repo root:
    PYTHONPATH=backend backend/.venv/bin/python backend/scripts/audit_rebuild_ppi_0508_asset.py
    PYTHONPATH=backend backend/.venv/bin/python backend/scripts/audit_rebuild_ppi_0508_asset.py --old-skill-id <id>
    PYTHONPATH=backend backend/.venv/bin/python backend/scripts/audit_rebuild_ppi_0508_asset.py --old-skill-id <id> --execute --confirm-replacement --actor-user-id <admin-id>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.core.database import get_conn  # noqa: E402
from app.services.ppi_0508_asset_rebuild import (  # noqa: E402
    execute_ppi_0508_replacement,
    find_ppi_0508_candidates,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit and optionally mark a legacy PPI 0508 asset as replaced.",
        epilog=(
            "Examples:\n"
            "  PYTHONPATH=backend backend/.venv/bin/python backend/scripts/audit_rebuild_ppi_0508_asset.py\n"
            "  PYTHONPATH=backend backend/.venv/bin/python backend/scripts/audit_rebuild_ppi_0508_asset.py --old-skill-id <id>\n"
            "  PYTHONPATH=backend backend/.venv/bin/python backend/scripts/audit_rebuild_ppi_0508_asset.py --old-skill-id <id> --execute --confirm-replacement --actor-user-id <admin-id>"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--old-skill-id", help="Legacy PPI 0508 skill id to inspect or replace.")
    parser.add_argument("--replacement-skill-id", help="Published canonical replacement skill id.")
    parser.add_argument("--actor-user-id", default="system", help="User id recorded as archived_by in execute mode.")
    parser.add_argument("--execute", action="store_true", help="Archive the old skill and write replacement markers.")
    parser.add_argument("--confirm-replacement", action="store_true", help="Required with --execute to acknowledge the archive marker write.")
    return parser


def _dump(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def main() -> int:
    args = _parser().parse_args()
    if args.execute and not args.old_skill_id:
        raise SystemExit("--execute requires --old-skill-id")
    if args.execute and not args.confirm_replacement:
        raise SystemExit("--execute requires --confirm-replacement")

    with get_conn() as conn:
        if not args.old_skill_id:
            _dump(
                {
                    "mode": "audit",
                    "execute": False,
                    "candidates": find_ppi_0508_candidates(conn),
                    "next_step": "Pass --old-skill-id to build a replacement plan; add --execute only after review.",
                }
            )
            return 0

        result = execute_ppi_0508_replacement(
            conn,
            old_skill_id=args.old_skill_id,
            replacement_skill_id=args.replacement_skill_id,
            actor_user_id=args.actor_user_id,
            execute=bool(args.execute),
            confirm_replacement=bool(args.confirm_replacement),
        )
        _dump(result)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
