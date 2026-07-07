#!/usr/bin/env python3
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.database import get_conn, init_db  # noqa: E402
from app.services.knowledge_item_service import (  # noqa: E402
    apply_knowledge_item_review_decisions,
    dumps_json,
    load_json,
)


DEFAULT_OUT_JSON = ROOT / "tasks/knowledge-asset-v3a1b2-review-decisions-report-2026-07-08.json"


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply v3a-1b2 knowledge item review decisions.")
    parser.add_argument("--decisions-json", type=Path, required=True)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_OUT_JSON)
    parser.add_argument("--apply", action="store_true", help="Actually write DB updates. Default is dry-run.")
    args = parser.parse_args()

    init_db()
    decision_pack = load_json(args.decisions_json)
    with get_conn() as conn:
        try:
            report = apply_knowledge_item_review_decisions(conn, decision_pack, dry_run=not args.apply)
            if args.apply:
                conn.commit()
                report["committed"] = True
            else:
                conn.rollback()
                report["rolled_back"] = True
                report["committed"] = False
        except Exception:
            conn.rollback()
            raise
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(dumps_json(report) + "\n", encoding="utf-8")
    print(f"wrote {args.out_json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
