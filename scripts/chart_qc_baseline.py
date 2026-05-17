#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import close_pool, get_conn
from app.services.chart_qc_baseline_service import (
    DEFAULT_CHART_QC_SKILL_ID,
    build_chart_qc_stabilization_baseline,
    render_chart_qc_stabilization_baseline_markdown,
)


def _default_output_path() -> Path:
    today = date.today().isoformat()
    return REPO_ROOT / "tasks" / f"chart-qc-v2-stabilization-baseline-{today}.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate a read-only chart-QC stabilization baseline report",
    )
    parser.add_argument(
        "--skill-id",
        default=DEFAULT_CHART_QC_SKILL_ID,
        help="Chart-QC skill_id to inspect",
    )
    parser.add_argument(
        "--run-id",
        action="append",
        default=[],
        help="Explicit review run id to include. Can be repeated.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=10,
        help="Recent chart-QC run limit when --run-id is not provided",
    )
    parser.add_argument(
        "--output",
        default=str(_default_output_path()),
        help="Markdown report path",
    )
    parser.add_argument(
        "--json-output",
        help="Optional JSON snapshot path",
    )
    parser.add_argument(
        "--stdout",
        action="store_true",
        help="Print markdown report to stdout instead of only writing --output",
    )
    args = parser.parse_args(argv)

    if args.limit <= 0 or args.limit > 200:
        print("ERROR: --limit must be between 1 and 200", file=sys.stderr)
        return 2

    output_path = Path(args.output).expanduser().resolve(strict=False)
    json_output_path = Path(args.json_output).expanduser().resolve(strict=False) if args.json_output else None

    with get_conn() as conn:
        snapshot = build_chart_qc_stabilization_baseline(
            conn,
            skill_id=str(args.skill_id).strip(),
            run_ids=list(args.run_id or []),
            limit=int(args.limit),
        )

    markdown = render_chart_qc_stabilization_baseline_markdown(snapshot)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(markdown, encoding="utf-8")

    if json_output_path:
        json_output_path.parent.mkdir(parents=True, exist_ok=True)
        json_output_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    if args.stdout:
        print(markdown)
    else:
        print(f"Wrote {output_path}")
        if json_output_path:
            print(f"Wrote {json_output_path}")
        sample = snapshot.get("sample") or {}
        if sample.get("sample_too_small"):
            print(
                f"WARNING: selected N={sample.get('run_count')} < {sample.get('preferred_minimum_run_count')}; performance conclusions are provisional",
                file=sys.stderr,
            )
        gaps = snapshot.get("instrumentation_gaps") or []
        for gap in gaps:
            print(f"NOTE: {gap}", file=sys.stderr)

    close_pool()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
