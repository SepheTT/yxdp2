#!/usr/bin/env python3
"""Read a clean main checkout; execute its exact revision in a disposable clone.

Installed beside test-nightly.sh, outside the source checkout. Never fetch,
checkout, build, write bytecode, or refresh the index in the source repository.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path


def source_state(repo: Path) -> tuple[str, str, str]:
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0")
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, env=env, text=True).strip()
    return git("branch", "--show-current"), git("rev-parse", "HEAD"), git("status", "--porcelain", "--untracked-files=normal")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.home() / "Documents/dev/vscodeprjs/yxdp2")
    parser.add_argument("--logs", type=Path, default=Path.home() / ".yxdp2/logs/nightly-tests")
    parser.add_argument("--purpose", choices=("nightly", "predeploy"), default="nightly")
    parser.add_argument("--revision", help="predeploy requires this exact main HEAD")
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
            initial = source_state(args.repo)
            receipt["revision"] = initial[1]
            if initial[0] != "main":
                return skip("source_is_not_on_main")
            if initial[2]:
                return skip("source_has_changes")
            if args.purpose == "predeploy" and (not args.revision or args.revision != initial[1]):
                return finish("failed", "predeploy_requires_exact_main_HEAD_SHA", 1)
            if not (args.repo / "scripts/dev/test-full.sh").is_file():
                return finish("failed", "test_speedup_not_merged_into_main_yet", 1)
            if args.dry_run:
                return finish("dry_run", "clean_main_ready_no_tests_executed", 0 if args.purpose == "nightly" else 1)
            with tempfile.TemporaryDirectory(prefix="yxdp2-nightly-") as temporary:
                snapshot = Path(temporary) / "source"
                clone_log = output / "snapshot.log"
                with clone_log.open("w") as log:
                    subprocess.run(["git", "clone", "--shared", "--no-checkout", str(args.repo), str(snapshot)],
                                   stdout=log, stderr=subprocess.STDOUT, check=True)
                    subprocess.run(["git", "-C", str(snapshot), "checkout", "--detach", initial[1]],
                                   stdout=log, stderr=subprocess.STDOUT, check=True)
                for relative in ("backend/.venv", "frontend/node_modules", "agent-runtime/node_modules"):
                    target = args.repo / relative
                    if not target.exists():
                        return finish("failed", "missing_dependency: " + relative, 1)
                    (snapshot / relative).symlink_to(target.resolve(), target_is_directory=True)
                if source_state(args.repo) != initial:
                    return skip("source_changed_while_creating_snapshot")
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", GIT_OPTIONAL_LOCKS="0",
                           PYTHON_BIN=str(snapshot / "backend/.venv/bin/python"))
                with (output / "full.log").open("w") as log:
                    proc = subprocess.Popen(["/bin/bash", str(snapshot / "scripts/dev/test-full.sh"),
                        "--workers", str(args.workers), "--report-dir", str(output / "tests")],
                        cwd=snapshot, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                    changed = False
                    try:
                        while proc.poll() is None:
                            if source_state(args.repo) != initial:
                                changed = True
                                os.killpg(proc.pid, signal.SIGTERM)
                                break
                            time.sleep(2)
                        proc.wait(timeout=30)
                    finally:
                        if proc.poll() is None:
                            os.killpg(proc.pid, signal.SIGKILL)
                            proc.wait()
                if changed or source_state(args.repo) != initial:
                    return skip("source_changed_during_tests_result_invalidated")
                if proc.returncode != 0:
                    return finish("failed", "full_suite_failed_see_tests_summary", 1)
                summary = json.loads((output / "tests/summary.json").read_text())
                if summary["revision"] != initial[1] or summary.get("backend_only") or not summary["successful"]:
                    return finish("failed", "invalid_full_suite_receipt", 1)
                return finish("passed", "exact_main_revision_full_suite_passed", 0)
        except Exception as exc:
            # Avoid leaking subprocess environment/credentials into launchd output.
            return finish("failed", type(exc).__name__, 1)


if __name__ == "__main__":
    raise SystemExit(main())
