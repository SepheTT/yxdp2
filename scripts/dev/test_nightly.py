#!/usr/bin/env python3
"""Fetch origin/main; execute its exact revision in a disposable clone.

Installed beside test-nightly.sh, outside the source checkout. Fetch updates Git
metadata only; never checkout, build, write bytecode, or refresh the source index.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import signal
import subprocess
import tempfile
import time
from pathlib import Path


def source_revision(repo: Path, log) -> str:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    subprocess.run(["git", "fetch", "origin", "+refs/heads/main:refs/remotes/origin/main"], cwd=repo, env=env,
                   stdout=log, stderr=subprocess.STDOUT, check=True)
    return subprocess.check_output(["git", "rev-parse", "--verify", "refs/remotes/origin/main^{commit}"],
                                   cwd=repo, env=env, stderr=log, text=True).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.home() / "Documents/dev/vscodeprjs/yxdp2")
    parser.add_argument("--logs", type=Path, default=Path.home() / ".yxdp2/logs/nightly-tests")
    parser.add_argument("--purpose", choices=("nightly", "predeploy"), default="nightly")
    parser.add_argument("--revision", help="predeploy requires the full SHA of fetched origin/main")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    args.logs.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + args.purpose
    output = args.logs / stamp
    output.mkdir(exist_ok=True)
    receipt = dict(purpose=args.purpose, time=time.strftime("%Y-%m-%d %H:%M:%S"), repo=str(args.repo),
                   status="error", reason="not_started", dry_run=args.dry_run)
    def finish(status, reason, code):
        receipt.update(status=status, reason=reason)
        (output / "receipt.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
        print(f"{args.purpose}: {status}: {reason}; {output}", flush=True)
        return code
    def skip(reason):
        return finish("skipped", reason, 0 if args.purpose == "nightly" else 1)
    with (args.logs / "runner.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return skip("another_full_run_is_active")
        try:
            with (output / "fetch.log").open("w") as log:
                revision = source_revision(args.repo, log)
                receipt["revision"] = revision
                if args.purpose == "predeploy" and (
                        not re.fullmatch(r"[0-9a-f]{40}", args.revision or "") or args.revision != revision):
                    return finish("failed", "predeploy_requires_exact_origin_main_SHA", 1)
                available = subprocess.run(["git", "cat-file", "-e", revision + ":scripts/dev/test-full.sh"],
                    cwd=args.repo, stdout=log, stderr=subprocess.STDOUT)
                if available.returncode:
                    return finish("failed", "test_speedup_not_merged_into_main_yet", 1)
            dependencies = receipt["dependencies"] = {}
            for relative in ("backend/.venv", "frontend/node_modules", "agent-runtime/node_modules"):
                target = (args.repo / relative).resolve()
                if not target.is_dir():
                    return finish("failed", "missing_dependency: " + relative, 1)
                dependencies[relative] = dict(path=str(target), mtime_ns=target.stat().st_mtime_ns)
            if args.dry_run:
                return finish("dry_run", "origin_main_ready_no_tests_executed", 0 if args.purpose == "nightly" else 1)
            with tempfile.TemporaryDirectory(prefix="yxdp2-nightly-") as temporary:
                snapshot = Path(temporary) / "source"
                clone_log = output / "snapshot.log"
                with clone_log.open("w") as log:
                    subprocess.run(["git", "clone", "--shared", "--no-checkout", str(args.repo), str(snapshot)],
                                   stdout=log, stderr=subprocess.STDOUT, check=True)
                    subprocess.run(["git", "-C", str(snapshot), "checkout", "--detach", revision],
                                   stdout=log, stderr=subprocess.STDOUT, check=True)
                for relative, dependency in dependencies.items():
                    (snapshot / relative).symlink_to(dependency["path"], target_is_directory=True)
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GIT_OPTIONAL_LOCKS="0",
                           PYTHON_BIN=str(snapshot / "backend/.venv/bin/python"))
                with (output / "full.log").open("w") as log:
                    proc = subprocess.Popen(["/bin/bash", str(snapshot / "scripts/dev/test-full.sh"),
                        "--workers", str(args.workers), "--report-dir", str(output / "tests")],
                        cwd=snapshot, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                    try:
                        proc.wait()
                    finally:
                        if proc.poll() is None:
                            os.killpg(proc.pid, signal.SIGKILL)
                            proc.wait()
                if proc.returncode != 0:
                    return finish("failed", "full_suite_failed_see_tests_summary", 1)
                summary = json.loads((output / "tests/summary.json").read_text())
                if (summary["revision"] != revision or summary.get("backend_only") is not False
                        or summary.get("successful") is not True):
                    return finish("failed", "invalid_full_suite_receipt", 1)
                return finish("passed", "exact_main_revision_full_suite_passed", 0)
        except Exception as exc:
            # Avoid leaking subprocess environment/credentials into launchd output.
            return finish("failed", type(exc).__name__, 1)


if __name__ == "__main__":
    raise SystemExit(main())
