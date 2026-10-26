#!/usr/bin/env python3
"""Generate a Phase 2 external API readiness report.

The report is read-only and contains no secrets. It can run inside the backend
container with PYTHONPATH=/app and DEPLOYMENT_PROFILE_JSON provided by
hospital-offline-verify.sh, or standalone from a repository checkout with
--manifest pointing at DEPLOYMENT_MANIFEST.json.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
BACKEND_DIR = REPO_ROOT / "backend"
LIB_DIR = SCRIPT_DIR / "lib"
for path in (BACKEND_DIR, SCRIPT_DIR, LIB_DIR):
    if path.exists() and str(path) not in sys.path:
        sys.path.insert(0, str(path))

REPORT_SCHEMA_VERSION = "external-api-readiness-report/v1"


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _load_profile(args: argparse.Namespace) -> dict[str, Any]:
    raw = os.environ.get("DEPLOYMENT_PROFILE_JSON")
    if raw:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("DEPLOYMENT_PROFILE_JSON must be a JSON object")
        return data

    if args.profile_json:
        data = json.loads(args.profile_json)
        if not isinstance(data, dict):
            raise ValueError("--profile-json must be a JSON object")
        return data

    manifest = Path(args.manifest)
    try:
        from deployment_profile import load_profile_from_manifest  # type: ignore
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            "deployment_profile.py is not importable; pass DEPLOYMENT_PROFILE_JSON "
            "when running inside the backend container"
        ) from exc
    return load_profile_from_manifest(manifest)


def _write_report(report: dict[str, Any], output: Path | None, report_dir: Path | None) -> Path | None:
    if output is None and report_dir is not None:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        output = report_dir / f"offline-external-api-readiness-report-{ts}.json"
    if output is None:
        return None
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return output


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    import psycopg
    from psycopg.rows import dict_row

    from app.services.external_skill_exposure_readiness_service import (
        resolve_external_api_readiness_for_profile,
    )

    profile = _load_profile(args)
    dsn = os.environ.get("PG_DSN") or args.pg_dsn
    if not dsn:
        raise RuntimeError("PG_DSN is required")
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        readiness = resolve_external_api_readiness_for_profile(conn, deployment_profile=profile)

    blockers = [str(item) for item in readiness.get("blockers") or []]
    warnings = [str(item) for item in readiness.get("warnings") or []]
    next_actions = [str(item) for item in readiness.get("next_actions") or []]
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "created_at": _now_iso(),
        "environment": args.environment,
        "deploy_dir": args.deploy_dir or os.environ.get("DEPLOY_DIR", ""),
        "delivery_dir": args.delivery_dir or os.environ.get("DELIVERY_DIR", ""),
        "ok": bool(readiness.get("ok")),
        "warnings": warnings,
        "blockers": blockers,
        "next_actions": next_actions,
        "deployment_profile": profile,
        "summary": {
            "profile_id": readiness.get("profile_id"),
            "count": readiness.get("count"),
            "required_count": readiness.get("required_count"),
            "optional_count": readiness.get("optional_count"),
            "ready_count": sum(1 for item in readiness.get("items") or [] if item.get("status") == "ready"),
            "blocker_count": len(blockers),
            "warning_count": len(warnings),
        },
        "items": readiness.get("items") or [],
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate an external API readiness report")
    parser.add_argument("--manifest", default="DEPLOYMENT_MANIFEST.json", help="DEPLOYMENT_MANIFEST.json path")
    parser.add_argument("--profile-json", default="", help="Deployment profile JSON object")
    parser.add_argument("--pg-dsn", default="", help="PostgreSQL DSN; defaults to PG_DSN env")
    parser.add_argument("--environment", default="hospital-offline")
    parser.add_argument("--deploy-dir", default="")
    parser.add_argument("--delivery-dir", default="")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--report-dir", type=Path, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        # stdout carries only the JSON report; library notices printed while
        # building it (e.g. PDF engine deprecation lines) go to stderr.
        with contextlib.redirect_stdout(sys.stderr):
            report = build_report(args)
    except Exception as exc:  # noqa: BLE001
        report = {
            "schema_version": REPORT_SCHEMA_VERSION,
            "created_at": _now_iso(),
            "environment": args.environment,
            "deploy_dir": args.deploy_dir or os.environ.get("DEPLOY_DIR", ""),
            "delivery_dir": args.delivery_dir or os.environ.get("DELIVERY_DIR", ""),
            "ok": False,
            "warnings": [],
            "blockers": [f"external API readiness report failed: {exc}"],
            "next_actions": ["确认 backend 容器内 PG_DSN、代码版本和 deployment_profile 后重跑 readiness 报告"],
            "deployment_profile": {},
            "summary": {"blocker_count": 1, "warning_count": 0},
            "items": [],
        }
        _write_report(report, args.output, args.report_dir)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 1

    _write_report(report, args.output, args.report_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("ok") else 2


if __name__ == "__main__":
    raise SystemExit(main())
