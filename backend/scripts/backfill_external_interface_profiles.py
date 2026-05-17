from __future__ import annotations

import argparse

from app.core.database import dumps_json, get_conn
from app.services.external_interface_profile_materialization_service import (
    ExternalInterfaceProfileMaterializationError,
    materialize_external_interface_profile,
)


def _format_markdown_report(report: dict) -> str:
    lines = [
        "# External Interface Profile Backfill Report",
        "",
        f"- schema_version: `{report.get('schema_version')}`",
        f"- profile_id: `{report.get('profile_id')}`",
        f"- source: `{report.get('source')}`",
        f"- dry_run: `{report.get('dry_run')}`",
        f"- candidate_count: `{report.get('candidate_count')}`",
        f"- inserted: `{len(report.get('inserted') or [])}`",
        f"- existing: `{len(report.get('existing') or [])}`",
        f"- skipped: `{len(report.get('skipped') or [])}`",
        "",
    ]
    for section in ("inserted", "existing", "skipped"):
        items = report.get(section) or []
        lines.append(f"## {section.title()}")
        lines.append("")
        if not items:
            lines.append("- none")
            lines.append("")
            continue
        for item in items:
            label = item.get("skill_name") or item.get("skill_id")
            reason = f" reason={item.get('reason')}" if item.get("reason") else ""
            dry_run = " dry_run=true" if item.get("dry_run") else ""
            lines.append(
                f"- `{label}` skill_id=`{item.get('skill_id')}` "
                f"skill_version_id=`{item.get('skill_version_id')}`{reason}{dry_run}"
            )
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Materialize profile-backed external interface metadata rows.")
    parser.add_argument("--profile", required=True, help="External interface profile id to materialize.")
    parser.add_argument("--skill-id", default=None)
    parser.add_argument("--skill-version-id", default=None)
    parser.add_argument("--all", action="store_true", help="Materialize all eligible versions for --profile.")
    parser.add_argument("--dry-run", action="store_true", help="Report actions without inserting rows.")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    args = parser.parse_args(argv)

    try:
        with get_conn() as conn:
            report = materialize_external_interface_profile(
                conn,
                profile_id=args.profile,
                skill_id=args.skill_id,
                skill_version_id=args.skill_version_id,
                all_matching=args.all,
                dry_run=args.dry_run,
            )
            if args.dry_run:
                conn.rollback()
            else:
                conn.commit()
    except ExternalInterfaceProfileMaterializationError as exc:
        raise SystemExit(str(exc)) from exc

    if args.format == "markdown":
        print(_format_markdown_report(report))
    else:
        print(dumps_json(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
