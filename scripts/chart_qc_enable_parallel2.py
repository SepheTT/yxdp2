#!/usr/bin/env python3
"""Clone and publish the chart-QC skill with Accel-1 parallelism enabled.

This operator script is intentionally narrow:

- it only targets the chart-QC skill by default
- it clones the current published skill_version row
- it sets reasoning_schema.max_parallel to 2 in persisted bundle fields
- it publishes through skill_service.publish_version so existing gates still run

The script is dry-run by default. Pass --execute to mutate the local database.
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import close_pool, dumps_json, fetch_all, fetch_one, get_conn, loads_json, utc_now_iso
from app.services.skill_service import publish_version


DEFAULT_SKILL_ID = "6be6d766-3256-4128-9749-39808aaddf08"
DEFAULT_MAX_PARALLEL = 2


def _default_report_path() -> Path:
    today = date.today().isoformat()
    return REPO_ROOT / "tasks" / f"chart-qc-accel1-enable-parallel2-{today}.json"


def _default_version_label() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"0514-complete-accel1-parallel2-{stamp}"


def _quote_identifier(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        raise ValueError(f"unsafe SQL identifier: {name!r}")
    return f'"{name}"'


def _load_json_field(row: dict[str, Any], key: str, default: Any) -> Any:
    return loads_json(row.get(key), copy.deepcopy(default))


def _set_reasoning_max_parallel(payload: Any, max_parallel: int) -> tuple[Any, bool]:
    if not isinstance(payload, dict):
        return payload, False
    out = copy.deepcopy(payload)
    changed = out.get("max_parallel") != max_parallel
    out["max_parallel"] = max_parallel
    return out, changed


def _set_nested_reasoning_max_parallel(payload: Any, max_parallel: int) -> tuple[Any, list[str]]:
    if not isinstance(payload, dict):
        return payload, []
    out = copy.deepcopy(payload)
    changed_paths: list[str] = []
    for path in (
        ("reasoning_schema",),
        ("authoring_bundle", "reasoning_schema"),
        ("skill_meta_bundle", "chart_qc_case_review", "reasoning_schema"),
    ):
        cursor: Any = out
        for part in path[:-1]:
            if not isinstance(cursor, dict):
                cursor = None
                break
            cursor = cursor.get(part)
        if not isinstance(cursor, dict):
            continue
        leaf = cursor.get(path[-1])
        if not isinstance(leaf, dict):
            continue
        updated, changed = _set_reasoning_max_parallel(leaf, max_parallel)
        if changed:
            changed_paths.append(".".join(path + ("max_parallel",)))
        cursor[path[-1]] = updated
    return out, changed_paths


def _fetch_columns(conn: Any) -> list[str]:
    rows = fetch_all(
        conn,
        """
        SELECT column_name
          FROM information_schema.columns
         WHERE table_name = 'skill_versions'
         ORDER BY ordinal_position
        """,
    )
    return [str(row.get("column_name")) for row in rows if row.get("column_name")]


def _fetch_published_version(conn: Any, skill_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT *
          FROM skill_versions
         WHERE skill_id = %s AND is_published = 1
         ORDER BY created_at DESC
         LIMIT 1
        """,
        (skill_id,),
    )
    if not row:
        raise RuntimeError(f"published chart-QC skill version not found: {skill_id}")
    return dict(row)


def _current_reasoning_max_parallel(row: dict[str, Any]) -> Any:
    reasoning_schema = loads_json(row.get("reasoning_schema_json"), {})
    if not isinstance(reasoning_schema, dict):
        return None
    return reasoning_schema.get("max_parallel")


def _build_new_version_row(
    source: dict[str, Any],
    columns: list[str],
    *,
    version_id: str,
    version_label: str,
    max_parallel: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    row = {column: source.get(column) for column in columns}
    now = utc_now_iso()
    row["skill_version_id"] = version_id
    row["version_label"] = version_label
    row["is_published"] = 0
    row["created_at"] = now
    if "release_note" in row:
        row["release_note"] = None

    for key in ("snapshot_digest", "snapshot_path"):
        if key in row:
            row[key] = None
    if "bundle_status" in row and row.get("bundle_root_path"):
        row["bundle_status"] = "ready"

    changed_paths: list[str] = []

    reasoning_schema = _load_json_field(source, "reasoning_schema_json", {})
    reasoning_schema, changed = _set_reasoning_max_parallel(reasoning_schema, max_parallel)
    if changed:
        changed_paths.append("reasoning_schema_json.max_parallel")
    row["reasoning_schema_json"] = dumps_json(reasoning_schema)

    runtime_bundle = _load_json_field(source, "runtime_bundle_json", None)
    runtime_bundle, runtime_changes = _set_nested_reasoning_max_parallel(runtime_bundle, max_parallel)
    if runtime_bundle is not None:
        row["runtime_bundle_json"] = dumps_json(runtime_bundle)
        changed_paths.extend(f"runtime_bundle_json.{path}" for path in runtime_changes)

    authoring_bundle = _load_json_field(source, "authoring_bundle_json", None)
    authoring_bundle, authoring_changes = _set_nested_reasoning_max_parallel(authoring_bundle, max_parallel)
    if authoring_bundle is not None:
        row["authoring_bundle_json"] = dumps_json(authoring_bundle)
        changed_paths.extend(f"authoring_bundle_json.{path}" for path in authoring_changes)

    summary = {
        "source_skill_version_id": source.get("skill_version_id"),
        "source_version_label": source.get("version_label"),
        "new_skill_version_id": version_id,
        "new_version_label": version_label,
        "max_parallel": max_parallel,
        "changed_paths": changed_paths,
        "method_compile_hash_preserved": source.get("method_compile_hash") == row.get("method_compile_hash"),
        "dryrun_approval_preserved": bool(row.get("last_dryrun_run_id") and row.get("dryrun_approved_at")),
        "created_at": now,
    }
    return row, summary


def _insert_version(conn: Any, row: dict[str, Any], columns: list[str]) -> None:
    quoted_columns = ", ".join(_quote_identifier(column) for column in columns)
    placeholders = ", ".join(["%s"] * len(columns))
    values = [row.get(column) for column in columns]
    conn.execute(
        f"INSERT INTO skill_versions ({quoted_columns}) VALUES ({placeholders})",
        values,
    )


def _verify_published(conn: Any, *, skill_id: str, version_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT skill_version_id, version_label, is_published, reasoning_schema_json, runtime_bundle_json
          FROM skill_versions
         WHERE skill_id = %s AND skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not row:
        raise RuntimeError("published verification row missing after publish")
    reasoning_schema = loads_json(row.get("reasoning_schema_json"), {})
    runtime_bundle = loads_json(row.get("runtime_bundle_json"), {})
    return {
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "is_published": bool(row.get("is_published")),
        "reasoning_schema_max_parallel": reasoning_schema.get("max_parallel") if isinstance(reasoning_schema, dict) else None,
        "runtime_bundle_reasoning_schema_max_parallel": (
            ((runtime_bundle or {}).get("reasoning_schema") or {}).get("max_parallel")
            if isinstance(runtime_bundle, dict)
            else None
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Publish chart-QC Accel-1 max_parallel=2 enablement")
    parser.add_argument("--skill-id", default=DEFAULT_SKILL_ID)
    parser.add_argument("--max-parallel", type=int, default=DEFAULT_MAX_PARALLEL)
    parser.add_argument("--version-label", help="Override the cloned version label")
    parser.add_argument("--execute", action="store_true", help="Actually insert and publish the cloned version")
    parser.add_argument("--output", default=str(_default_report_path()), help="JSON report path")
    args = parser.parse_args(argv)

    skill_id = str(args.skill_id).strip()
    if int(args.max_parallel) != DEFAULT_MAX_PARALLEL:
        print("ERROR: this enablement script is intentionally capped at --max-parallel 2", file=sys.stderr)
        return 2

    new_version_id = str(uuid.uuid4())
    new_version_label = str(args.version_label or _default_version_label()).strip()
    report: dict[str, Any] = {
        "schema_version": "chart-qc-accel1-enable-parallel2/v1",
        "mode": "execute" if args.execute else "dry_run",
        "skill_id": skill_id,
        "requested_max_parallel": DEFAULT_MAX_PARALLEL,
    }

    try:
        with get_conn() as conn:
            columns = _fetch_columns(conn)
            source = _fetch_published_version(conn, skill_id)
            if _current_reasoning_max_parallel(source) == DEFAULT_MAX_PARALLEL:
                report["already_enabled"] = True
                report["published"] = {
                    "skill_version_id": source.get("skill_version_id"),
                    "version_label": source.get("version_label"),
                    "is_published": True,
                    "reasoning_schema_max_parallel": DEFAULT_MAX_PARALLEL,
                }
                output_path = Path(args.output).expanduser().resolve(strict=False)
                output_path.parent.mkdir(parents=True, exist_ok=True)
                output_path.write_text(
                    json.dumps(report, ensure_ascii=False, indent=2, default=str, sort_keys=True),
                    encoding="utf-8",
                )
                print(json.dumps(report, ensure_ascii=False, indent=2, default=str, sort_keys=True))
                print(f"Wrote {output_path}", file=sys.stderr)
                return 0
            clone_row, clone_summary = _build_new_version_row(
                source,
                columns,
                version_id=new_version_id,
                version_label=new_version_label,
                max_parallel=DEFAULT_MAX_PARALLEL,
            )
            report["clone"] = clone_summary
            if args.execute:
                _insert_version(conn, clone_row, columns)
                warnings = publish_version(
                    conn,
                    skill_id,
                    new_version_id,
                    "Accel-1: enable chart-QC reasoning max_parallel=2 after provider smoke.",
                    user_id="system",
                    is_admin=True,
                    caller="chart_qc_accel1_enable_parallel2",
                )
                report["publish_warnings"] = warnings
                report["published"] = _verify_published(conn, skill_id=skill_id, version_id=new_version_id)
    finally:
        close_pool()

    output_path = Path(args.output).expanduser().resolve(strict=False)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str, sort_keys=True), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str, sort_keys=True))
    print(f"Wrote {output_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
