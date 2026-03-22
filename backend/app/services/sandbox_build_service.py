"""Sandbox build service — manages sandbox image builds and rollbacks.

Handles: trigger_rebuild, _build_sync, rollback, status queries, and
a TTL-cached accessor for LLM instructions / scanner usage.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.services.sandbox_package_metadata import (
    DEFAULT_NPM_PACKAGES,
    DEFAULT_PYTHON_PACKAGES,
    active_packages_to_import_names,
    build_manifest_hash,
    normalize_python_name,
    extract_python_name,
)

logger = logging.getLogger(__name__)

# Advisory lock ID for sandbox build operations (arbitrary large int)
_SANDBOX_BUILD_LOCK_ID = 294739201

# Subprocess timeout for docker build (must be < ARQ job_timeout=1800)
_DOCKER_BUILD_TIMEOUT = 1500

# Build log storage
_BUILD_LOG_DIR = "sandbox_builds"


# ─── Build trigger (called from API) ─────────────────────────────


def trigger_rebuild(conn, *, updated_by: str) -> dict:
    """Create a build job and enqueue it.

    Must be called within a transaction. Uses advisory lock for concurrency.

    Returns:
        dict with build_id, status, etc.

    Raises:
        ValueError: if build already in progress or backend unsupported.
    """
    from app.services.sandbox_backend_adapter import resolve_effective_backend
    if resolve_effective_backend() != "docker":
        raise ValueError("sandbox_backend_unsupported")

    # Advisory lock (session-level, released on commit/rollback)
    execute(conn, "SELECT pg_advisory_xact_lock(%s)", (_SANDBOX_BUILD_LOCK_ID,))

    # Check for in-progress builds
    active_job = fetch_one(conn,
        "SELECT build_id FROM sandbox_build_jobs WHERE status IN ('queued', 'building') LIMIT 1")
    if active_job:
        raise ValueError(f"build_in_progress:{active_job['build_id']}")

    # Snapshot desired packages
    from app.services.system_settings_service import get_sandbox_desired_packages
    desired = get_sandbox_desired_packages(conn)
    if not desired:
        raise ValueError("no_desired_packages")

    build_id = f"b-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    now = utc_now_iso()

    execute(conn, """
        INSERT INTO sandbox_build_jobs
        (build_id, job_id, action_type, status,
         snapshot_python_json, snapshot_npm_json, snapshot_manifest_hash,
         image_tag, requested_by, created_at)
        VALUES (%s, %s, 'build', 'queued', %s, %s, %s, %s, %s, %s)
    """, (
        build_id, build_id,
        json.dumps(desired["python"]), json.dumps(desired["npm"]),
        desired["manifest_hash"],
        f"skill-runtime:build-{build_id}",
        updated_by, now,
    ))

    # Commit so worker can see the job, then enqueue
    conn.commit()

    try:
        _enqueue_build(build_id)
    except Exception as enq_exc:
        # If enqueue fails, mark queued job as failed so it doesn't block forever
        logger.exception("Failed to enqueue sandbox build %s, marking as failed", build_id)
        execute(conn, """
            UPDATE sandbox_build_jobs SET status = 'failed', error_text = 'enqueue_failed',
                   finished_at = %s WHERE build_id = %s AND status = 'queued'
        """, (utc_now_iso(), build_id))
        conn.commit()
        raise RuntimeError(f"构建任务入队失败: {enq_exc}") from enq_exc

    return {
        "build_id": build_id,
        "status": "queued",
        "snapshot_manifest_hash": desired["manifest_hash"],
    }


def _enqueue_build(build_id: str) -> None:
    """Enqueue build job to ARQ sandbox_build queue."""
    import asyncio
    from arq.connections import create_pool

    async def _do_enqueue():
        from app.services.sandbox_arq_utils import get_arq_redis_settings
        redis = await create_pool(get_arq_redis_settings())
        try:
            await redis.enqueue_job(
                "build_sandbox_image",
                build_id,
                _job_id=build_id,
                _queue_name="arq:sandbox_build",
            )
        finally:
            await redis.close()

    # Run in a new event loop if we're not already in one
    try:
        loop = asyncio.get_running_loop()
        # Already in async context — schedule as task
        asyncio.ensure_future(_do_enqueue())
    except RuntimeError:
        asyncio.run(_do_enqueue())


# ─── Build execution (called from worker) ────────────────────────


def build_sync(build_id: str) -> dict:
    """Execute a sandbox image build synchronously.

    Called from ARQ worker via run_in_executor. Uses its own DB connection.
    """
    settings = get_settings()
    with get_conn() as conn:
        job = fetch_one(conn,
            "SELECT * FROM sandbox_build_jobs WHERE build_id = %s", (build_id,))
        if not job:
            raise RuntimeError(f"Build job {build_id} not found")

        # Update status to building
        execute(conn, """
            UPDATE sandbox_build_jobs SET status = 'building', started_at = %s
            WHERE build_id = %s
        """, (utc_now_iso(), build_id))
        conn.commit()

    python_packages = json.loads(job["snapshot_python_json"])
    npm_packages = json.loads(job["snapshot_npm_json"])
    image_tag = job["image_tag"]

    # Ensure log directory exists
    log_dir = Path(settings.storage_root) / _BUILD_LOG_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = str(log_dir / f"{build_id}.log")

    tmp_dir = None
    try:
        # Create temp build context
        tmp_dir = tempfile.mkdtemp(prefix=f"sandbox-build-{build_id}-")
        # __file__ = backend/app/services/sandbox_build_service.py → parents[2] = backend/
        dockerfile_src = Path(__file__).resolve().parents[2] / "Dockerfile.sandbox"
        shutil.copy2(str(dockerfile_src), os.path.join(tmp_dir, "Dockerfile.sandbox"))

        # Generate requirements files (empty list → truly empty file)
        with open(os.path.join(tmp_dir, "sandbox-requirements.txt"), "w") as f:
            if python_packages:
                f.write("\n".join(python_packages) + "\n")
        with open(os.path.join(tmp_dir, "sandbox-npm-packages.txt"), "w") as f:
            if npm_packages:
                f.write("\n".join(npm_packages) + "\n")

        # Docker build
        cmd = [
            "docker", "build",
            "-f", "Dockerfile.sandbox",
            "-t", image_tag,
            "-t", "skill-runtime:latest",
            ".",
        ]
        logger.info("Building sandbox image: %s (build_id=%s)", image_tag, build_id)
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            cwd=tmp_dir,
            timeout=_DOCKER_BUILD_TIMEOUT,
        )

        # Write full log
        full_log = result.stdout + "\n" + result.stderr
        with open(log_path, "w") as f:
            f.write(full_log)

        log_tail = full_log[-4000:] if len(full_log) > 4000 else full_log

        if result.returncode != 0:
            _finalize_build(build_id, success=False,
                            error_text=f"docker build failed (exit={result.returncode})",
                            log_tail=log_tail, log_path=log_path)
            return {"build_id": build_id, "status": "failed"}

        # Get image digest
        digest_result = subprocess.run(
            ["docker", "inspect", "--format", "{{.Id}}", image_tag],
            capture_output=True, text=True, timeout=30,
        )
        image_digest = digest_result.stdout.strip() if digest_result.returncode == 0 else ""

        # Success — update active manifest
        _finalize_build(
            build_id, success=True,
            log_tail=log_tail, log_path=log_path,
            image_digest=image_digest,
            python_packages=python_packages,
            npm_packages=npm_packages,
        )

        # Invalidate runtime cache
        _invalidate_runtime_cache()

        logger.info("Sandbox build %s succeeded: %s", build_id, image_digest[:20])
        return {"build_id": build_id, "status": "ready", "image_digest": image_digest}

    except subprocess.TimeoutExpired as te:
        timeout_msg = f"docker build timed out after {_DOCKER_BUILD_TIMEOUT}s"
        # Write whatever partial output we have to the log file
        # te.stdout/stderr may be bytes or str depending on subprocess settings
        def _to_str(v):
            if v is None:
                return ""
            return v.decode("utf-8", errors="replace") if isinstance(v, bytes) else str(v)
        partial_log = ""
        if te.stdout or te.stderr:
            partial_log = _to_str(te.stdout) + "\n" + _to_str(te.stderr) + f"\n\n[TIMEOUT] {timeout_msg}"
        else:
            partial_log = f"[TIMEOUT] {timeout_msg}"
        _write_log_file(log_path, partial_log)
        log_tail = partial_log[-4000:]
        _finalize_build(build_id, success=False,
                        error_text=timeout_msg,
                        log_tail=log_tail, log_path=log_path)
        return {"build_id": build_id, "status": "failed"}
    except Exception as exc:
        logger.exception("Sandbox build %s failed", build_id)
        error_msg = str(exc)[:500]
        _write_log_file(log_path, f"[ERROR] {error_msg}\n\n{__import__('traceback').format_exc()}")
        _finalize_build(build_id, success=False,
                        error_text=error_msg,
                        log_tail=error_msg, log_path=log_path)
        return {"build_id": build_id, "status": "failed"}
    finally:
        if tmp_dir and os.path.exists(tmp_dir):
            shutil.rmtree(tmp_dir, ignore_errors=True)


def _write_log_file(log_path: str, content: str) -> None:
    """Write build log to file, creating parent dirs if needed. Never raises."""
    try:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "w") as f:
            f.write(content)
    except Exception:
        logger.warning("Failed to write build log to %s", log_path)


def _finalize_build(
    build_id: str,
    *,
    success: bool,
    log_tail: str = "",
    log_path: str = "",
    error_text: str = "",
    image_digest: str = "",
    python_packages: list[str] | None = None,
    npm_packages: list[str] | None = None,
) -> None:
    """Update build job and optionally active manifest."""
    now = utc_now_iso()
    with get_conn() as conn:
        if success:
            execute(conn, """
                UPDATE sandbox_build_jobs
                SET status = 'ready', finished_at = %s, image_digest = %s,
                    log_tail = %s, log_path = %s
                WHERE build_id = %s
            """, (now, image_digest, log_tail, log_path, build_id))

            # Update active manifest
            if python_packages is not None and npm_packages is not None:
                from app.services.system_settings_service import set_sandbox_active_manifest
                job = fetch_one(conn,
                    "SELECT image_tag, requested_by FROM sandbox_build_jobs WHERE build_id = %s",
                    (build_id,))
                set_sandbox_active_manifest(
                    conn,
                    python_packages=python_packages,
                    npm_packages=npm_packages,
                    image_tag=job["image_tag"] if job else f"skill-runtime:build-{build_id}",
                    image_digest=image_digest,
                    build_id=build_id,
                    updated_by=job["requested_by"] if job else "system",
                )
        else:
            execute(conn, """
                UPDATE sandbox_build_jobs
                SET status = 'failed', finished_at = %s, error_text = %s,
                    log_tail = %s, log_path = %s
                WHERE build_id = %s
            """, (now, error_text, log_tail, log_path, build_id))

        conn.commit()


# ─── Rollback (synchronous, no ARQ) ──────────────────────────────


def rollback_to_build(conn, *, target_build_id: str, updated_by: str) -> dict:
    """Rollback to a previous successful build by re-tagging the image.

    Synchronous operation. Uses advisory lock.
    """
    from app.services.sandbox_backend_adapter import resolve_effective_backend
    if resolve_effective_backend() != "docker":
        raise ValueError("sandbox_backend_unsupported")

    execute(conn, "SELECT pg_advisory_xact_lock(%s)", (_SANDBOX_BUILD_LOCK_ID,))

    # Check no build in progress
    active_job = fetch_one(conn,
        "SELECT build_id FROM sandbox_build_jobs WHERE status IN ('queued', 'building') LIMIT 1")
    if active_job:
        raise ValueError(f"build_in_progress:{active_job['build_id']}")

    # Load target build
    target = fetch_one(conn,
        "SELECT * FROM sandbox_build_jobs WHERE build_id = %s AND status = 'ready'",
        (target_build_id,))
    if not target:
        raise ValueError("build_not_found")

    # Verify image exists locally
    image_tag = target["image_tag"]
    probe = subprocess.run(
        ["docker", "image", "inspect", image_tag],
        capture_output=True, timeout=10,
    )
    if probe.returncode != 0:
        raise ValueError("build_image_missing")

    # Re-tag to latest
    tag_result = subprocess.run(
        ["docker", "tag", image_tag, "skill-runtime:latest"],
        capture_output=True, text=True, timeout=10,
    )
    if tag_result.returncode != 0:
        raise RuntimeError(f"docker tag failed: {tag_result.stderr}")

    # Record rollback job
    rollback_id = f"r-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    now = utc_now_iso()
    python_packages = json.loads(target["snapshot_python_json"])
    npm_packages = json.loads(target["snapshot_npm_json"])

    execute(conn, """
        INSERT INTO sandbox_build_jobs
        (build_id, job_id, action_type, status,
         snapshot_python_json, snapshot_npm_json, snapshot_manifest_hash,
         image_tag, image_digest, requested_by, created_at, started_at, finished_at)
        VALUES (%s, %s, 'rollback', 'ready', %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (
        rollback_id, rollback_id,
        target["snapshot_python_json"], target["snapshot_npm_json"],
        target["snapshot_manifest_hash"],
        image_tag, target.get("image_digest", ""),
        updated_by, now, now, now,
    ))

    # Update active manifest
    from app.services.system_settings_service import set_sandbox_active_manifest
    set_sandbox_active_manifest(
        conn,
        python_packages=python_packages,
        npm_packages=npm_packages,
        image_tag=image_tag,
        image_digest=target.get("image_digest", ""),
        build_id=rollback_id,
        updated_by=updated_by,
    )

    conn.commit()
    _invalidate_runtime_cache()

    return {
        "rollback_id": rollback_id,
        "target_build_id": target_build_id,
        "status": "ready",
    }


# ─── Status queries ──────────────────────────────────────────────


def get_current_build_job(conn) -> dict | None:
    """Get the latest queued/building job, or None."""
    return fetch_one(conn, """
        SELECT * FROM sandbox_build_jobs
        WHERE status IN ('queued', 'building')
        ORDER BY created_at DESC LIMIT 1
    """)


def get_build_history(conn, limit: int = 10) -> list[dict]:
    """Get recent build/rollback records."""
    rows = fetch_all(conn, """
        SELECT build_id, action_type, status, snapshot_manifest_hash,
               image_tag, image_digest, error_text, requested_by,
               created_at, started_at, finished_at
        FROM sandbox_build_jobs
        ORDER BY created_at DESC
        LIMIT %s
    """, (limit,))
    return rows or []


def get_build_log(build_id: str) -> str | None:
    """Read full build log from filesystem."""
    settings = get_settings()
    log_path = Path(settings.storage_root) / _BUILD_LOG_DIR / f"{build_id}.log"
    if log_path.exists():
        return log_path.read_text(errors="replace")
    return None


# ─── Recovery (called on worker startup) ─────────────────────────


async def recover_orphaned_builds() -> int:
    """Mark abandoned building/queued jobs as failed.

    Called once on sandbox-build-worker startup (async context).
    Covers both 'building' (worker crashed) and 'queued' (enqueue succeeded
    but worker never picked it up, or previous worker restarted).
    """
    count = 0
    with get_conn() as conn:
        orphans = fetch_all(conn, """
            SELECT build_id, job_id, status FROM sandbox_build_jobs
            WHERE status IN ('building', 'queued') AND action_type = 'build'
        """)
        if not orphans:
            return 0

        for orphan in orphans:
            # Check if ARQ job is still alive (async — we're in startup coroutine)
            if await _is_arq_job_alive_async(orphan["job_id"]):
                continue
            reason = "worker lost" if orphan["status"] == "building" else "enqueue lost"
            execute(conn, """
                UPDATE sandbox_build_jobs
                SET status = 'failed', error_text = %s, finished_at = %s
                WHERE build_id = %s AND status IN ('building', 'queued')
            """, (reason, utc_now_iso(), orphan["build_id"]))
            count += 1
            logger.warning("Recovered orphaned build job: %s (%s)", orphan["build_id"], reason)

        if count:
            conn.commit()
    return count


async def _is_arq_job_alive_async(job_id: str) -> bool:
    """Check if an ARQ job is still queued or running on the sandbox_build queue.

    Uses Job.status() which returns the real execution state, not just key existence.
    A job that has completed/failed will return JobStatus.not_found or .complete,
    not be mistaken for alive.
    """
    from arq.connections import create_pool
    from arq.jobs import Job, JobStatus
    from app.services.sandbox_arq_utils import get_arq_redis_settings

    redis = await create_pool(get_arq_redis_settings())
    try:
        job = Job(job_id, redis, _queue_name="arq:sandbox_build")
        status = await job.status()
        # Only queued/in_progress means the job is still alive
        return status in (JobStatus.queued, JobStatus.in_progress)
    finally:
        await redis.close()


def _is_arq_job_alive(job_id: str) -> bool:
    """Check if an ARQ job still exists in Redis (sync wrapper)."""
    import asyncio
    try:
        asyncio.get_running_loop()
        # In async context — can't use asyncio.run(). Caller should use async version.
        raise RuntimeError("Use _is_arq_job_alive_async in async context")
    except RuntimeError as e:
        if "Use _is_arq_job_alive_async" in str(e):
            raise
        return asyncio.run(_is_arq_job_alive_async(job_id))


# ─── Cached runtime accessors ────────────────────────────────────
#
# Cross-process safe: cache stores (data, activated_at). On each access
# after TTL, re-reads active_manifest and compares activated_at. If it
# changed (e.g. build worker updated it), cache is refreshed immediately.

_runtime_cache: dict[str, Any] = {}
_runtime_cache_activated_at: str = ""
_runtime_cache_ts: float = 0.0
_CACHE_TTL = 30  # seconds — short TTL since cross-process staleness is the concern


def _invalidate_runtime_cache() -> None:
    """Invalidate in-process cache (called after build/rollback in same process)."""
    global _runtime_cache_ts, _runtime_cache_activated_at
    _runtime_cache_ts = 0.0
    _runtime_cache_activated_at = ""
    _runtime_cache.clear()


def get_active_packages_for_prompt() -> dict:
    """Get packages for LLM instructions. Cached with cross-process awareness.

    Returns {python: [...], npm: [...]}.
    Falls back to static defaults during bootstrap.
    """
    global _runtime_cache, _runtime_cache_ts, _runtime_cache_activated_at
    now = time.monotonic()
    if _runtime_cache and (now - _runtime_cache_ts) < _CACHE_TTL:
        return _runtime_cache

    try:
        with get_conn() as conn:
            from app.services.system_settings_service import (
                get_sandbox_active_manifest,
                get_sandbox_packages_for_runtime,
            )
            active = get_sandbox_active_manifest(conn)
            new_activated_at = (active or {}).get("activated_at", "")

            # If activated_at hasn't changed and we have cached data, keep it
            if (_runtime_cache
                    and new_activated_at
                    and new_activated_at == _runtime_cache_activated_at):
                _runtime_cache_ts = now
                return _runtime_cache

            result = get_sandbox_packages_for_runtime(conn)
            _runtime_cache_activated_at = new_activated_at
    except Exception:
        result = {"python": DEFAULT_PYTHON_PACKAGES, "npm": DEFAULT_NPM_PACKAGES}

    _runtime_cache = result
    _runtime_cache_ts = now
    return result


def get_active_import_names() -> frozenset[str]:
    """Get import names from active manifest for scanner. Cached."""
    pkgs = get_active_packages_for_prompt()
    return active_packages_to_import_names(pkgs.get("python", []))


def get_active_packages_normalized() -> tuple[frozenset[str], frozenset[str]]:
    """Get normalized package names for missing-dependency checks. Cached.

    Both Python and npm names have version specs stripped before normalizing.
    """
    from app.services.sandbox_package_metadata import normalize_npm_name
    pkgs = get_active_packages_for_prompt()
    py = frozenset(normalize_python_name(extract_python_name(p)) for p in pkgs.get("python", []))
    npm = frozenset(normalize_npm_name(p) for p in pkgs.get("npm", []))
    return py, npm
