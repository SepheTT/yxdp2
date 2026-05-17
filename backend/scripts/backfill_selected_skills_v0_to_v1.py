from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.core.database import dumps_json, execute, fetch_all, get_conn, loads_json  # noqa: E402
from app.services.review_service import (  # noqa: E402
    SnapshotSchemaError,
    _resolve_selected_skill_snapshots,
    _selected_skill_snapshot_from_row,
    _validate_selected_skill_snapshot_v1,
)


def _skill_ids_for_backfill(row: dict[str, Any]) -> list[str]:
    skill_ids = loads_json(row.get("skill_ids_json"), [])
    if isinstance(skill_ids, list):
        normalized = [str(item or "").strip() for item in skill_ids if str(item or "").strip()]
        if normalized:
            return normalized
    selected = loads_json(row.get("selected_skills_json"), [])
    if isinstance(selected, list):
        return [
            str(item.get("skill_id") or "").strip()
            for item in selected
            if isinstance(item, dict) and str(item.get("skill_id") or "").strip()
        ]
    return []


def _legacy_selected_entries(row: dict[str, Any]) -> list[dict[str, str]]:
    selected = loads_json(row.get("selected_skills_json"), [])
    entries: list[dict[str, str]] = []
    if isinstance(selected, list):
        for item in selected:
            if not isinstance(item, dict):
                continue
            skill_id = str(item.get("skill_id") or "").strip()
            skill_version_id = str(item.get("skill_version_id") or "").strip()
            if skill_id:
                entries.append({"skill_id": skill_id, "skill_version_id": skill_version_id})
    if entries:
        return entries
    return [{"skill_id": skill_id, "skill_version_id": ""} for skill_id in _skill_ids_for_backfill(row)]


def _exact_version_snapshot(conn: Any, *, skill_id: str, skill_version_id: str, sequence_no: int) -> dict[str, Any]:
    row = fetch_all(
        conn,
        """
        SELECT s.skill_id,
               s.skill_code,
               s.applicable_review_type,
               s.execution_profile,
               s.skill_scope,
               s.domain_engine,
               s.default_launch_contract_json,
               COALESCE(s.capability_type, 'legacy_case_review') AS capability_type,
               sv.skill_version_id,
               sv.version_label,
               sv.runtime_mode,
               sv.runtime_adapter,
               sv.authoring_bundle_json,
               sv.authoring_meta_json,
               sv.runtime_bundle_json,
               sv.launch_contract_json
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_version_id = %s
          AND s.skill_id = %s
        LIMIT 1
        """,
        (skill_version_id, skill_id),
    )
    if not row:
        raise ValueError(f"pinned skill_version_id not found for {skill_id}: {skill_version_id}")
    return _selected_skill_snapshot_from_row(
        dict(row[0]),
        skill_id=skill_id,
        sequence_no=sequence_no,
        attempt_no=1,
    )


def _snapshot_for_backfill(conn: Any, row: dict[str, Any]) -> list[dict[str, Any]]:
    entries = _legacy_selected_entries(row)
    if not entries:
        raise ValueError("no skill_ids available")
    if not any(entry.get("skill_version_id") for entry in entries):
        return _resolve_selected_skill_snapshots(
            conn,
            [entry["skill_id"] for entry in entries],
            force_v1=True,
        )

    snapshots: list[dict[str, Any]] = []
    for sequence_no, entry in enumerate(entries):
        skill_version_id = entry.get("skill_version_id") or ""
        if skill_version_id:
            snapshots.append(
                _exact_version_snapshot(
                    conn,
                    skill_id=entry["skill_id"],
                    skill_version_id=skill_version_id,
                    sequence_no=sequence_no,
                )
            )
            continue
        latest = _resolve_selected_skill_snapshots(conn, [entry["skill_id"]], force_v1=True)
        if not latest:
            raise ValueError(f"latest skill version not found for {entry['skill_id']}")
        snapshot = dict(latest[0])
        snapshot["sequence_no"] = sequence_no
        snapshots.append(snapshot)
    return snapshots


def run_backfill(*, apply: bool = False, limit: int | None = None) -> dict[str, int]:
    summary = {"scanned": 0, "skipped_v1": 0, "updated": 0, "blocked": 0}
    sql = """
        SELECT run_id, skill_ids_json, selected_skills_json
        FROM review_runs
        WHERE selected_skills_json IS NOT NULL
        ORDER BY created_at ASC, run_id ASC
    """
    params: tuple[Any, ...] = ()
    if limit is not None and limit > 0:
        sql += " LIMIT %s"
        params = (limit,)

    with get_conn() as conn:
        rows = fetch_all(conn, sql, params)
        for row in rows:
            summary["scanned"] += 1
            current = loads_json(row.get("selected_skills_json"), [])
            try:
                _validate_selected_skill_snapshot_v1(current)
                summary["skipped_v1"] += 1
                continue
            except SnapshotSchemaError:
                pass

            try:
                snapshot = _snapshot_for_backfill(conn, row)
                _validate_selected_skill_snapshot_v1(snapshot)
            except (SnapshotSchemaError, ValueError) as exc:
                summary["blocked"] += 1
                print(f"blocked {row.get('run_id')}: {exc}")
                continue

            summary["updated"] += 1
            if apply:
                execute(
                    conn,
                    "UPDATE review_runs SET selected_skills_json = %s WHERE run_id = %s",
                    (dumps_json(snapshot), row.get("run_id")),
                )
        if apply:
            conn.commit()
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill review_runs.selected_skills_json from v0 to v1.")
    parser.add_argument("--apply", action="store_true", help="Write updates. Without this flag the script is dry-run.")
    parser.add_argument("--limit", type=int, default=None, help="Optional max rows to scan.")
    args = parser.parse_args()
    summary = run_backfill(apply=args.apply, limit=args.limit)
    mode = "apply" if args.apply else "dry-run"
    print(f"selected_skills v0->v1 backfill ({mode}): {summary}")


if __name__ == "__main__":
    main()
