from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

from app.core.config import get_settings
from app.core.database import dumps_json, get_conn
from app.services.external_interface_profile_drift_service import (
    build_external_interface_profile_drift_report,
    format_external_interface_profile_drift_markdown,
)


def _default_output_path() -> Path:
    today = datetime.now().strftime("%Y-%m-%d")
    return get_settings().repo_root / "tasks" / f"external-interface-profile-drift-{today}.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Report drift between materialized external interfaces and profiles.")
    parser.add_argument("--format", choices=("json", "markdown"), default="markdown")
    parser.add_argument("--output", default=None, help="Markdown output path. Defaults to tasks/external-interface-profile-drift-YYYY-MM-DD.md.")
    parser.add_argument("--no-write", action="store_true", help="Print the report without writing a markdown file.")
    args = parser.parse_args(argv)

    with get_conn() as conn:
        report = build_external_interface_profile_drift_report(conn)
        conn.rollback()

    if args.format == "json":
        print(dumps_json(report))
        return 0

    markdown = format_external_interface_profile_drift_markdown(report)
    if args.no_write:
        print(markdown)
        return 0

    output_path = Path(args.output).expanduser() if args.output else _default_output_path()
    if not output_path.is_absolute():
        output_path = get_settings().repo_root / output_path
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(markdown + "\n", encoding="utf-8")
    print(str(output_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
