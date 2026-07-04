#!/usr/bin/env python3
"""Read-only PR 1C runtime policy drift audit."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import get_conn  # noqa: E402
from app.services.skill_runtime_drift_audit_service import build_skill_runtime_drift_audit  # noqa: E402


def _cell(value: Any) -> str:
    return str(value or "").replace("|", "\\|")[:240]


def _write_markdown(path: Path, report: dict[str, Any]) -> None:
    summary = report.get("summary") or {}
    lines = [
        "# Skill Runtime Policy Drift Audit",
        "",
        f"- Schema: `{report.get('schema_version')}`",
        f"- Generated at: `{report.get('generated_at')}`",
        f"- Ignored system/default installs: `{summary.get('ignored_system_install_count', 0)}`",
        f"- System visibility grandfather candidates: `{summary.get('system_visibility_grandfather_count', 0)}`",
        f"- Missing visibility values: `{summary.get('missing_visibility_count', 0)}`",
        f"- Invalid runtime pins: `{summary.get('invalid_runtime_pin_count', 0)}`",
        "",
        "## Ignored System/Default Installs",
        "",
        "| skill_id | skill | visibility | install_user | version | listing_status |",
        "|---|---|---|---|---|---|",
    ]
    for row in report.get("ignored_system_installs") or []:
        lines.append(
            "| {skill_id} | {skill} | {visibility} | {install_user} | {version} | {listing_status} |".format(
                skill_id=_cell(row.get("skill_id")),
                skill=_cell(row.get("skill_name")),
                visibility=_cell(row.get("visibility_scope")),
                install_user=_cell(row.get("install_user_id")),
                version=_cell(row.get("installed_version_id")),
                listing_status=_cell(row.get("listing_status")),
            )
        )
    lines.extend(
        [
            "",
            "## System Visibility Grandfather",
            "",
            "| skill_id | skill | status | owner | system_installs | published_listings |",
            "|---|---|---|---|---:|---:|",
        ]
    )
    for row in report.get("system_visibility_grandfather") or []:
        lines.append(
            "| {skill_id} | {skill} | {status} | {owner} | {installs} | {listings} |".format(
                skill_id=_cell(row.get("skill_id")),
                skill=_cell(row.get("skill_name")),
                status=_cell(row.get("skill_status")),
                owner=_cell(row.get("owner_user_id") or row.get("updated_by")),
                installs=_cell(row.get("system_install_count")),
                listings=_cell(row.get("published_listing_count")),
            )
        )
    lines.extend(
        [
            "",
            "## Missing Visibility Values",
            "",
            "| skill_id | skill | status | owner |",
            "|---|---|---|---|",
        ]
    )
    for row in report.get("missing_visibility_values") or []:
        lines.append(
            "| {skill_id} | {skill} | {status} | {owner} |".format(
                skill_id=_cell(row.get("skill_id")),
                skill=_cell(row.get("skill_name")),
                status=_cell(row.get("skill_status")),
                owner=_cell(row.get("owner_user_id") or row.get("updated_by")),
            )
        )
    lines.extend(
        [
            "",
            "## Invalid Runtime Pins",
            "",
            "| skill_id | skill | visibility | install_user | pinned_version | is_published | bundle_status |",
            "|---|---|---|---|---|---:|---|",
        ]
    )
    for row in report.get("invalid_runtime_pins") or []:
        lines.append(
            "| {skill_id} | {skill} | {visibility} | {install_user} | {version} | {published} | {bundle_status} |".format(
                skill_id=_cell(row.get("skill_id")),
                skill=_cell(row.get("skill_name")),
                visibility=_cell(row.get("visibility_scope")),
                install_user=_cell(row.get("install_user_id")),
                version=_cell(row.get("installed_version_id")),
                published=_cell(row.get("is_published")),
                bundle_status=_cell(row.get("bundle_status")),
            )
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only audit for PR 1C skill runtime policy drift.")
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--output-json")
    parser.add_argument("--output-md")
    args = parser.parse_args(argv)

    with get_conn() as conn:
        report = build_skill_runtime_drift_audit(conn, limit=args.limit)

    payload = json.dumps(report, ensure_ascii=False, indent=2, default=str)
    if args.output_json:
        Path(args.output_json).write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)
    if args.output_md:
        _write_markdown(Path(args.output_md), report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
