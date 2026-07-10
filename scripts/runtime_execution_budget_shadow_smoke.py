#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.config import get_settings  # noqa: E402
from app.core.database import fetch_one, get_conn  # noqa: E402
from app.services.general_task_service import run_skill_sync  # noqa: E402


RUN_PURPOSE = "execution_budget_shadow_smoke"


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one synthetic A1a execution-budget shadow smoke.")
    parser.add_argument("--skill-id", required=True)
    parser.add_argument("--version-id")
    parser.add_argument("--input-text", required=True)
    parser.add_argument("--user-id", default="system")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)

    if not get_settings().execution_budget_shadow_enabled:
        raise SystemExit("EXECUTION_BUDGET_SHADOW_ENABLED=true is required")

    with get_conn() as conn:
        version_filter = "AND sv.skill_version_id = %s" if args.version_id else ""
        version_params = (args.skill_id, args.version_id) if args.version_id else (args.skill_id,)
        version = fetch_one(
            conn,
            f"""
            SELECT sv.*, s.skill_name
            FROM skill_versions sv
            JOIN skills s ON s.skill_id = sv.skill_id
            WHERE sv.skill_id = %s
              {version_filter}
              AND sv.is_published = 1
              AND (sv.bundle_status IS NULL OR sv.bundle_status = 'ready')
              AND (COALESCE(sv.runtime_mode, 'default') <> 'deep_agent' OR sv.runtime_status = 'ready')
            ORDER BY sv.created_at DESC, sv.skill_version_id DESC
            LIMIT 1
            """,
            version_params,
        )
        if not version:
            raise SystemExit(f"no runnable published version for skill_id={args.skill_id}")

        caught_error = ""
        try:
            result = run_skill_sync(
                conn,
                skill_id=args.skill_id,
                version=dict(version),
                input_text=args.input_text,
                user_id=args.user_id,
                is_admin=True,
                safe_mode=False,
                lifecycle_enforcement="active_published",
                run_purpose=RUN_PURPOSE,
            )
            run_id = str(result.get("run_id") or "")
        except Exception as exc:  # noqa: BLE001 - the failed run is part of the smoke receipt.
            caught_error = f"{type(exc).__name__}: {exc}"
            run_id = str(getattr(exc, "run_id", "") or "")
            if not run_id:
                raise
        row = fetch_one(
            conn,
            """
            SELECT status, error_text, agent_trace_json, output_artifacts_json, duration_ms
            FROM general_runs
            WHERE run_id = %s
            """,
            (run_id,),
        ) or {}
        conn.commit()

    trace = _json_object(row.get("agent_trace_json"))
    payload = {
        "run_purpose": RUN_PURPOSE,
        "run_id": run_id,
        "skill_id": args.skill_id,
        "skill_name": version.get("skill_name"),
        "skill_version_id": version.get("skill_version_id"),
        "runtime_mode": version.get("runtime_mode"),
        "execution_protocol": version.get("execution_protocol"),
        "status": row.get("status"),
        "error_text": row.get("error_text"),
        "raised_error": caught_error or None,
        "duration_ms": row.get("duration_ms"),
        "artifact_count": len(json.loads(row.get("output_artifacts_json") or "[]")),
        "execution_budget_shadow": trace.get("execution_budget_shadow"),
    }
    encoded = json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
    print(encoded, end="")

    if row.get("status") != "success":
        return 2
    if not isinstance(payload["execution_budget_shadow"], dict):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
