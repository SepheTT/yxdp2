#!/usr/bin/env python3
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.services.knowledge_item_source_adapters import build_source_audit, canonical_json  # noqa: E402


OUT_JSON = ROOT / "tasks/knowledge-asset-v3a1b-source-audit-2026-07-07.json"
OUT_MD = ROOT / "tasks/knowledge-asset-v3a1b-source-audit-2026-07-07.md"


def main() -> int:
    report = build_source_audit(ROOT)
    _write_json(OUT_JSON, report)
    OUT_MD.write_text(_render_markdown(report), encoding="utf-8")
    print(f"wrote {OUT_JSON}")
    print(f"wrote {OUT_MD}")
    return 0


def _write_json(path: Path, value: Any) -> None:
    path.write_text(canonical_json(value) + "\n", encoding="utf-8")


def _render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# Knowledge Asset v3a-1b0 Source Audit",
        "",
        f"- status: `{report['status']}`",
        "- writes_db: `false`",
        "",
        "## Candidates",
        "",
        "| candidate | exists | kind | target | raw_count | unit | authoritative | notes |",
        "| --- | --- | --- | --- | ---: | --- | --- | --- |",
    ]
    for row in report["candidates"]:
        notes = ", ".join(row.get("notes") or [])
        lines.append(
            "| {candidate_id} | {exists} | {source_kind} | {target_kind} | {raw_record_count} | {raw_record_count_unit} | {auth} | {notes} |".format(
                candidate_id=row["candidate_id"],
                exists=str(row["exists"]).lower(),
                source_kind=row["source_kind"],
                target_kind=row["target_kind"],
                raw_record_count=row["raw_record_count"],
                raw_record_count_unit=row["raw_record_count_unit"],
                auth=str(row["is_authoritative_candidate"]).lower(),
                notes=notes.replace("|", "/"),
            )
        )
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "- T0 reports raw record counts only. Canonical record counts are produced by T1 adapter probe.",
            "- PostgreSQL writes are out of scope for v3a-1b0.",
        ]
    )
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())

