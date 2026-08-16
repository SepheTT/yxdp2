#!/usr/bin/env python3
"""Deterministic Phase-6 validation entrypoint.

Profiles intentionally invoke isolated fixtures; this script never changes the
product selector or creates a public canary assignment.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
REPORT_ROOT = ROOT / "tasks" / "validation-artifacts" / "agent-runtime-phase6"

PROFILE_TESTS = {
    "lifecycle": [
        "backend.tests.integration.test_agent_runtime_phase6_migration",
        "backend.tests.integration.test_agent_runtime_phase6_pg",
        "backend.tests.unit.test_agent_runtime_phase6_host_policy",
        "backend.tests.unit.test_default_agent_model_governance",
    ],
    "default-agent": [
        "backend.tests.unit.test_agent_runtime_phase6_host_policy",
        "backend.tests.unit.test_default_agent_model_governance",
    ],
    "chat-adapter": [
        "backend.tests.unit.test_agent_runtime_phase6_chat_adapter",
    ],
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=[*PROFILE_TESTS, "capacity"], required=True)
    parser.add_argument("--report-dir", type=Path, default=REPORT_ROOT)
    args = parser.parse_args()

    if args.profile == "capacity":
        raise SystemExit("capacity profile is unavailable until Phase 6A-6C functional gates pass")

    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(ROOT / "backend")
    environment["PYTHONPYCACHEPREFIX"] = "/tmp/pycache"
    command = [sys.executable, "-m", "unittest", *PROFILE_TESTS[args.profile], "-v"]
    completed = subprocess.run(command, cwd=ROOT, env=environment, text=True, capture_output=True)

    args.report_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "schema_version": "agent-runtime.phase6.validation/v1",
        "profile": args.profile,
        "status": "passed" if completed.returncode == 0 else "failed",
        "exit_code": completed.returncode,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "tests": PROFILE_TESTS[args.profile],
    }
    target = args.report_dir / f"{args.profile}.json"
    target.write_text(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    print(f"phase6_validation profile={args.profile} status={report['status']} report={target}")
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
