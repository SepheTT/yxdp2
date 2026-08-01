"""Live identity receipts for the canonical backend and document worker.

A queue namespace only isolates anything if the *running* producer and the
*running* worker actually resolved the same one. A start script's intent, an
open port and ARQ's own ``<queue>:health-check`` key all fail to prove that: the
health key carries no pid, cwd or commit, and a process started before a config
change keeps serving on the old namespace while every script still reports the
new one.

So each managed process writes what it itself resolved, after resolution, and
``status``/``doctor`` compare those receipts against the live processes. Purely
non-sensitive provenance — never environment dumps, never secrets.

Import-light on purpose (stdlib plus the pure queue-identity resolver) so plain
``python3 -m app.services.document_distillation_process_identity`` can verify a
receipt without the backend virtualenv.
"""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path
from typing import Any

from app.services.document_distillation_queue_identity import QueueIdentity

PROCESS_IDENTITY_SCHEMA_VERSION = "document_distillation_process_identity/v1"
RECEIPT_DIR_ENV_VAR = "DOCUMENT_DISTILLATION_PROCESS_IDENTITY_DIR"
BACKEND_ROLE = "backend"
WORKER_ROLE = "document-distillation-worker"
_REPO_ROOT = Path(__file__).resolve().parents[3]


def default_receipt_dir() -> Path:
    override = str(os.getenv(RECEIPT_DIR_ENV_VAR, "") or "").strip()
    if override:
        return Path(override)
    return _REPO_ROOT / "storage" / "dev-processes"


def receipt_path(role: str, *, receipt_dir: Path | None = None) -> Path:
    return (receipt_dir or default_receipt_dir()) / f"{role}.identity.json"


def _run_readonly(args: list[str], *, timeout: float = 5.0) -> str:
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if completed.returncode != 0:
        return ""
    return completed.stdout.strip()


def process_started_at(pid: int) -> str:
    """Process start time as reported by ``ps``; empty when unknown.

    Pinning the start time is what makes a receipt survive pid reuse: a recycled
    pid that happens to match will not have the same start time.
    """
    return _run_readonly(["ps", "-p", str(int(pid)), "-o", "lstart="])


def process_cwd(pid: int) -> str:
    """Working directory of a live process; empty when it cannot be read."""
    out = _run_readonly(["lsof", "-a", "-p", str(int(pid)), "-d", "cwd", "-Fn"])
    for line in out.splitlines():
        if line.startswith("n"):
            return line[1:].strip()
    return ""


def process_is_alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError):
        return False
    return True


def git_provenance(cwd: str | Path) -> dict[str, Any]:
    """Commit and dirtiness of the checkout a process is running from."""
    root = str(cwd)
    commit = _run_readonly(["git", "-C", root, "rev-parse", "HEAD"])
    if not commit:
        return {"git_commit": "", "worktree_dirty": None}
    porcelain = _run_readonly(["git", "-C", root, "status", "--porcelain"])
    return {"git_commit": commit, "worktree_dirty": bool(porcelain)}


def build_process_identity(
    role: str,
    *,
    identity: QueueIdentity,
    queue_name: str | None = None,
    pid: int | None = None,
    cwd: str | None = None,
) -> dict[str, Any]:
    """The frozen, non-sensitive receipt schema.

    ``queue_name`` is passed in by the worker so the receipt records the queue
    the ARQ settings class actually exposes, not merely what the resolver would
    return if asked again.
    """
    effective_pid = int(pid if pid is not None else os.getpid())
    effective_cwd = str(cwd if cwd is not None else os.getcwd())
    return {
        "schema_version": PROCESS_IDENTITY_SCHEMA_VERSION,
        "role": role,
        "pid": effective_pid,
        "process_started_at": process_started_at(effective_pid),
        "cwd": effective_cwd,
        "mode": identity.mode,
        "runtime_id": identity.runtime_id,
        "queue_name": queue_name or identity.queue_name,
        "job_prefix": identity.job_id_prefix,
        **git_provenance(effective_cwd),
    }


def write_process_identity_receipt(
    role: str,
    *,
    identity: QueueIdentity,
    queue_name: str | None = None,
    receipt_dir: Path | None = None,
) -> Path:
    """Atomically publish this process's receipt (temp file + rename).

    A partially written receipt would be read as a mismatch and reported as an
    unhealthy stack, so the swap has to be atomic.
    """
    target = receipt_path(role, receipt_dir=receipt_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = build_process_identity(role, identity=identity, queue_name=queue_name)
    temp = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    temp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(temp, target)
    return target


def write_worker_process_identity_receipt(
    *, queue_name: str, identity: QueueIdentity, receipt_dir: Path | None = None
) -> Path:
    return write_process_identity_receipt(
        WORKER_ROLE, identity=identity, queue_name=queue_name, receipt_dir=receipt_dir
    )


def write_backend_process_identity_receipt(
    *, identity: QueueIdentity, receipt_dir: Path | None = None
) -> Path:
    return write_process_identity_receipt(
        BACKEND_ROLE, identity=identity, receipt_dir=receipt_dir
    )


def read_process_identity_receipt(
    role: str, *, receipt_dir: Path | None = None
) -> dict[str, Any] | None:
    path = receipt_path(role, receipt_dir=receipt_dir)
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def verify_process_identity_receipt(
    role: str,
    *,
    expected_pid: int | None,
    expected_runtime_id: str | None,
    expected_queue_name: str | None,
    expected_cwd: str | None = None,
    expected_git_commit: str | None = None,
    receipt_dir: Path | None = None,
) -> dict[str, Any]:
    """Is the published receipt actually this live process's identity?

    Every listed condition is a hard failure: a receipt that does not bind to a
    live pid with a matching start time, cwd and namespace proves nothing, and
    "probably the right worker" is precisely the assumption that let a foreign
    worktree drain the queue.
    """
    path = receipt_path(role, receipt_dir=receipt_dir)
    problems: list[str] = []
    receipt = read_process_identity_receipt(role, receipt_dir=receipt_dir)
    if receipt is None:
        return {
            "ok": False,
            "role": role,
            "path": str(path),
            "problems": ["receipt_missing_or_unreadable"],
            "receipt": None,
        }
    if str(receipt.get("schema_version") or "") != PROCESS_IDENTITY_SCHEMA_VERSION:
        problems.append("receipt_schema_unknown")
    if str(receipt.get("role") or "") != role:
        problems.append("receipt_role_mismatch")

    receipt_pid = receipt.get("pid")
    try:
        receipt_pid = int(receipt_pid)
    except (TypeError, ValueError):
        receipt_pid = None
        problems.append("receipt_pid_invalid")

    if expected_pid is not None and receipt_pid is not None and receipt_pid != int(expected_pid):
        problems.append("receipt_pid_not_the_live_process")
    if receipt_pid is not None:
        if not process_is_alive(receipt_pid):
            problems.append("receipt_pid_not_running")
        else:
            live_started_at = process_started_at(receipt_pid)
            recorded = str(receipt.get("process_started_at") or "")
            if live_started_at and recorded and live_started_at != recorded:
                # Same number, different process: the receipt outlived its owner.
                problems.append("receipt_pid_reused")
            elif not recorded:
                problems.append("receipt_start_time_missing")
            live_cwd = process_cwd(receipt_pid)
            if live_cwd and str(receipt.get("cwd") or "") != live_cwd:
                problems.append("receipt_cwd_mismatch")
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = None
            problems.append("receipt_stat_failed")
        if mtime is not None and _receipt_predates_process(receipt_pid, mtime):
            problems.append("receipt_older_than_process")

    if expected_cwd is not None and str(receipt.get("cwd") or "") != str(expected_cwd):
        problems.append("receipt_cwd_not_expected_worktree")
    if expected_runtime_id is not None and (receipt.get("runtime_id") or None) != (
        expected_runtime_id or None
    ):
        problems.append("receipt_runtime_id_mismatch")
    if expected_queue_name is not None and str(receipt.get("queue_name") or "") != str(
        expected_queue_name
    ):
        problems.append("receipt_queue_name_mismatch")
    if expected_git_commit and str(receipt.get("git_commit") or "") != str(expected_git_commit):
        problems.append("receipt_git_commit_mismatch")

    return {
        "ok": not problems,
        "role": role,
        "path": str(path),
        "problems": problems,
        "receipt": receipt,
    }


def process_elapsed_seconds(pid: int) -> int | None:
    """How long a process has been running, or ``None`` when unknown.

    ``etimes`` (whole seconds) is a procps extension and does not exist on
    macOS's ``ps``, so the portable ``etime`` form ``[[dd-]hh:]mm:ss`` is parsed
    as a fallback. Both are read-only.
    """
    etimes = _run_readonly(["ps", "-p", str(int(pid)), "-o", "etimes="])
    if etimes.isdigit():
        return int(etimes)
    etime = _run_readonly(["ps", "-p", str(int(pid)), "-o", "etime="])
    if not etime:
        return None
    days = 0
    if "-" in etime:
        day_part, _, etime = etime.partition("-")
        if not day_part.strip().isdigit():
            return None
        days = int(day_part)
    parts = etime.strip().split(":")
    if not parts or not all(part.strip().isdigit() for part in parts):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return days * 86_400 + seconds


def _receipt_predates_process(pid: int, receipt_mtime: float) -> bool:
    """True when the receipt file is older than the process that claims it.

    ``now - elapsed`` is the process start instant; a receipt written before that
    instant was published by a previous generation of this pid, however plausible
    its contents look.
    """
    elapsed = process_elapsed_seconds(pid)
    if elapsed is None:
        return False
    import time

    process_start = time.time() - elapsed
    # Two seconds of slack: ps reports whole seconds and rounds down.
    return receipt_mtime < process_start - 2


def _cli(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="document_distillation_process_identity")
    sub = parser.add_subparsers(dest="command", required=True)
    verify = sub.add_parser("verify", help="verify a live identity receipt (read-only)")
    verify.add_argument("--role", required=True)
    verify.add_argument("--pid", type=int, default=None)
    verify.add_argument("--runtime-id", default=None)
    verify.add_argument("--queue-name", default=None)
    verify.add_argument("--cwd", default=None)
    verify.add_argument("--git-commit", default=None)
    verify.add_argument("--receipt-dir", default=None)
    args = parser.parse_args(argv)

    result = verify_process_identity_receipt(
        args.role,
        expected_pid=args.pid,
        expected_runtime_id=args.runtime_id,
        expected_queue_name=args.queue_name,
        expected_cwd=args.cwd,
        expected_git_commit=args.git_commit,
        receipt_dir=Path(args.receipt_dir) if args.receipt_dir else None,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":  # pragma: no cover - thin CLI wrapper
    import sys

    raise SystemExit(_cli(sys.argv[1:]))
