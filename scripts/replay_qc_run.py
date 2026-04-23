#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


REQUIRED_MANIFEST_FIELDS = {
    "schema_version",
    "qc_run_id",
    "review_run_id",
    "run_type",
}


def _validate_manifest(path: Path) -> tuple[bool, str]:
    if not path.exists():
        return False, f"missing required file: {path}"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"invalid json for {path}: {exc}"
    missing = sorted(REQUIRED_MANIFEST_FIELDS - set(payload.keys()))
    if missing:
        return False, f"run_manifest schema invalid; missing fields: {', '.join(missing)}"
    if payload.get("schema_version") != "v1":
        return False, "run_manifest schema invalid; schema_version must be v1"
    return True, "run_manifest schema ok"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate chart-qc qc_run replay artifacts")
    parser.add_argument("--run-dir", required=True, help="Path to storage/qc_runs/<qc_run_id>")
    args = parser.parse_args(argv)

    run_dir = Path(args.run_dir).resolve(strict=False)
    manifest_ok, message = _validate_manifest(run_dir / "run_manifest.json")
    if not manifest_ok:
        print(message, file=sys.stderr)
        return 1
    print(message)

    optional_artifacts = ["findings.jsonl", "evidence.jsonl", "report.json"]
    missing_optional = [name for name in optional_artifacts if not (run_dir / name).exists()]
    if missing_optional:
        print(
            "pending P1: optional replay artifacts not present yet: " + ", ".join(missing_optional),
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
