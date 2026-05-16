"""Admin-only inspection and repair helpers for External Skill Facade V0."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from app.core.database import dumps_json, execute, fetch_all, fetch_one, utc_now_iso
from app.core.storage import StorageKeyError, normalize_storage_key
from app.services.external_skill_facade_service import _external_artifact_root

logger = logging.getLogger(__name__)


class ExternalFacadeAdminError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def _loads_json(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except (json.JSONDecodeError, TypeError):
        return default


def _fetch_external_run(conn: Any, external_run_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT r.external_run_id, r.tenant_id, t.tenant_name,
               r.api_key_id, k.key_prefix,
               r.exposure_id, r.external_skill_id, e.adapter_kind, e.skill_id, e.skill_version_id,
               r.mode, r.status, r.result_json, r.error_json, r.internal_run_ref_json,
               r.adapter_trace_json, r.request_fingerprint_json,
               r.worker_id, r.worker_claimed_at, r.worker_heartbeat_at, r.worker_attempts,
               r.cancel_requested_at, r.cancel_reason,
               r.created_at, r.started_at, r.completed_at, r.facade_user_id
        FROM external_skill_runs r
        LEFT JOIN external_tenants t ON t.tenant_id = r.tenant_id
        LEFT JOIN external_api_keys k ON k.api_key_id = r.api_key_id
        LEFT JOIN external_skill_exposures e ON e.exposure_id = r.exposure_id
        WHERE r.external_run_id = %s
        """,
        (external_run_id,),
    )
    if not row:
        raise ExternalFacadeAdminError(404, "external run not found")
    return dict(row)


def _load_internal_summary(conn: Any, ref: dict[str, Any]) -> dict[str, Any] | None:
    kind = str(ref.get("kind") or "")
    run_id = str(ref.get("run_id") or "")
    if kind == "general_run" and run_id:
        row = fetch_one(
            conn,
            """
            SELECT run_id, user_id, status, external_run_id, created_at, started_at, ended_at,
                   cancel_requested_at, error_text, output_file_id, output_file_name
            FROM general_runs
            WHERE run_id = %s
            """,
            (run_id,),
        )
        if not row:
            return {"kind": kind, "run_id": run_id, "found": False}
        data = dict(row)
        data["kind"] = kind
        data["found"] = True
        return data
    if kind == "review_run" and run_id:
        row = fetch_one(
            conn,
            """
            SELECT run_id, owner_user_id, status, final_outcome, external_run_id, created_at,
                   started_at, enqueued_at, ended_at, cancel_requested_at, error_text,
                   overall_risk_level, overall_summary
            FROM review_runs
            WHERE run_id = %s
            """,
            (run_id,),
        )
        if not row:
            return {"kind": kind, "run_id": run_id, "found": False}
        data = dict(row)
        data["kind"] = kind
        data["found"] = True
        return data
    return None


def inspect_external_skill_run(conn: Any, external_run_id: str) -> dict[str, Any]:
    run = _fetch_external_run(conn, external_run_id)
    artifacts = fetch_all(
        conn,
        """
        SELECT artifact_id, client_file_id, original_name, storage_key, content_type,
               sha256, size_bytes, created_at
        FROM external_run_artifacts
        WHERE external_run_id = %s
        ORDER BY created_at, artifact_id
        """,
        (external_run_id,),
    )
    ref = _loads_json(run.get("internal_run_ref_json"), {})
    internal = _load_internal_summary(conn, ref if isinstance(ref, dict) else {})
    return {
        "run": {
            "external_run_id": run.get("external_run_id"),
            "tenant_id": run.get("tenant_id"),
            "tenant_name": run.get("tenant_name"),
            "api_key_id": run.get("api_key_id"),
            "key_prefix": run.get("key_prefix"),
            "exposure_id": run.get("exposure_id"),
            "external_skill_id": run.get("external_skill_id"),
            "adapter_kind": run.get("adapter_kind"),
            "skill_id": run.get("skill_id"),
            "skill_version_id": run.get("skill_version_id"),
            "mode": run.get("mode"),
            "status": run.get("status"),
            "error_json": _loads_json(run.get("error_json"), None),
            "result_present": bool(str(run.get("result_json") or "").strip()),
            "internal_run_ref": ref if isinstance(ref, dict) else {},
            "facade_user_id": run.get("facade_user_id"),
            "worker_id": run.get("worker_id"),
            "worker_claimed_at": run.get("worker_claimed_at"),
            "worker_heartbeat_at": run.get("worker_heartbeat_at"),
            "worker_attempts": run.get("worker_attempts"),
            "cancel_requested_at": run.get("cancel_requested_at"),
            "cancel_reason": run.get("cancel_reason"),
            "created_at": run.get("created_at"),
            "started_at": run.get("started_at"),
            "completed_at": run.get("completed_at"),
        },
        "artifacts": [dict(row) for row in artifacts],
        "internal": internal,
    }


def _project_run_summary(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "external_run_id": row.get("external_run_id"),
        "tenant_id": row.get("tenant_id"),
        "tenant_name": row.get("tenant_name"),
        "key_prefix": row.get("key_prefix"),
        "exposure_id": row.get("exposure_id"),
        "external_skill_id": row.get("external_skill_id"),
        "adapter_kind": row.get("adapter_kind"),
        "skill_id": row.get("skill_id"),
        "skill_version_id": row.get("skill_version_id"),
        "mode": row.get("mode"),
        "status": row.get("status"),
        "error_json": _loads_json(row.get("error_json"), None),
        "result_present": bool(str(row.get("result_json") or "").strip()),
        "internal_run_ref": _loads_json(row.get("internal_run_ref_json"), {}),
        "facade_user_id": row.get("facade_user_id"),
        "worker_id": row.get("worker_id"),
        "worker_claimed_at": row.get("worker_claimed_at"),
        "worker_heartbeat_at": row.get("worker_heartbeat_at"),
        "worker_attempts": row.get("worker_attempts"),
        "cancel_requested_at": row.get("cancel_requested_at"),
        "cancel_reason": row.get("cancel_reason"),
        "created_at": row.get("created_at"),
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
    }


def list_external_skill_runs(
    conn: Any,
    *,
    tenant_id: str | None = None,
    status: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    clauses = ["1 = 1"]
    params: list[Any] = []
    if tenant_id:
        clauses.append("r.tenant_id = %s")
        params.append(str(tenant_id).strip())
    if status:
        clauses.append("r.status = %s")
        params.append(str(status).strip())
    safe_limit = max(1, min(int(limit or 50), 100))
    rows = fetch_all(
        conn,
        f"""
        SELECT r.external_run_id, r.tenant_id, t.tenant_name,
               k.key_prefix, r.exposure_id, r.external_skill_id,
               e.adapter_kind, e.skill_id, e.skill_version_id,
               r.mode, r.status, r.result_json, r.error_json,
               r.internal_run_ref_json, r.worker_id, r.worker_claimed_at,
               r.worker_heartbeat_at, r.worker_attempts,
               r.cancel_requested_at, r.cancel_reason,
               r.created_at, r.started_at, r.completed_at, r.facade_user_id
        FROM external_skill_runs r
        LEFT JOIN external_tenants t ON t.tenant_id = r.tenant_id
        LEFT JOIN external_api_keys k ON k.api_key_id = r.api_key_id
        LEFT JOIN external_skill_exposures e ON e.exposure_id = r.exposure_id
        WHERE {" AND ".join(clauses)}
        ORDER BY r.created_at DESC, r.external_run_id DESC
        LIMIT %s
        """,
        tuple(params + [safe_limit]),
    )
    return {"runs": [_project_run_summary(dict(row)) for row in rows], "count": len(rows), "limit": safe_limit}


def _external_reverse_exists(conn: Any, external_run_id: str) -> bool:
    row = fetch_one(
        conn,
        """
        SELECT 1 AS exists_flag FROM general_runs WHERE external_run_id = %s
        UNION ALL
        SELECT 1 AS exists_flag FROM review_runs WHERE external_run_id = %s
        LIMIT 1
        """,
        (external_run_id, external_run_id),
    )
    return bool(row)


def admin_mark_external_run_failed(
    conn: Any,
    external_run_id: str,
    *,
    reason: str,
    actor_user_id: str,
) -> dict[str, Any]:
    run = _fetch_external_run(conn, external_run_id)
    status = str(run.get("status") or "")
    if status in {"succeeded", "failed", "cancelled"}:
        return inspect_external_skill_run(conn, external_run_id)
    now = utc_now_iso()
    error_json = dumps_json(
        {
            "code": "ADMIN_MARKED_FAILED",
            "message": str(reason or "marked failed by admin")[:500],
            "actor_user_id": actor_user_id,
        }
    )
    fetch_one(
        conn,
        """
        UPDATE external_skill_runs
        SET status = 'failed',
            error_json = %s,
            completed_at = COALESCE(completed_at, %s),
            worker_heartbeat_at = %s
        WHERE external_run_id = %s
          AND status NOT IN ('succeeded', 'failed', 'cancelled')
        RETURNING external_run_id
        """,
        (error_json, now, now, external_run_id),
    )
    return inspect_external_skill_run(conn, external_run_id)


def admin_retry_external_run(
    conn: Any,
    external_run_id: str,
    *,
    actor_user_id: str,
) -> dict[str, Any]:
    run = _fetch_external_run(conn, external_run_id)
    status = str(run.get("status") or "")
    if status not in {"failed", "cancelled"}:
        raise ExternalFacadeAdminError(409, "only failed or cancelled external runs can be retried")
    if str(run.get("internal_run_ref_json") or "").strip():
        raise ExternalFacadeAdminError(409, "cannot retry a run that already has an internal run reference")
    if _external_reverse_exists(conn, external_run_id):
        raise ExternalFacadeAdminError(409, "cannot retry a run that already has an internal reverse link")

    fetch_one(
        conn,
        """
        UPDATE external_skill_runs
        SET status = 'accepted',
            result_json = NULL,
            error_json = NULL,
            internal_run_ref_json = NULL,
            adapter_trace_json = NULL,
            worker_id = NULL,
            worker_claimed_at = NULL,
            worker_heartbeat_at = NULL,
            worker_attempts = 0,
            cancel_requested_at = NULL,
            cancel_reason = NULL,
            started_at = NULL,
            completed_at = NULL
        WHERE external_run_id = %s
          AND status IN ('failed', 'cancelled')
        RETURNING external_run_id
        """,
        (external_run_id,),
    )
    execute(
        conn,
        "DELETE FROM external_idempotency_keys WHERE external_run_id = %s",
        (external_run_id,),
    )
    logger.info("Admin retried external facade run", extra={"external_run_id": external_run_id, "actor_user_id": actor_user_id})
    return inspect_external_skill_run(conn, external_run_id)


def cleanup_external_artifact_orphans(
    conn: Any,
    *,
    part_max_age_seconds: int = 6 * 60 * 60,
    orphan_max_age_seconds: int = 24 * 60 * 60,
    dry_run: bool = False,
) -> dict[str, Any]:
    root = _external_artifact_root()
    now = time.time()
    db_rows = fetch_all(conn, "SELECT storage_key FROM external_run_artifacts", ())
    known_keys: set[str] = set()
    for row in db_rows:
        raw_key = row.get("storage_key")
        if not raw_key:
            continue
        try:
            known_keys.add(normalize_storage_key(str(raw_key)))
        except StorageKeyError:
            logger.warning("Skipping malformed external artifact storage_key from DB: %r", raw_key)
    deleted: list[str] = []
    candidates: list[dict[str, Any]] = []

    for path in root.rglob("*"):
        if not path.is_file():
            continue
        age_seconds = max(0, int(now - path.stat().st_mtime))
        try:
            rel_key = normalize_storage_key(path.relative_to(root).as_posix())
        except (StorageKeyError, ValueError):
            continue

        reason = ""
        if path.name.endswith(".part"):
            if age_seconds >= part_max_age_seconds:
                reason = "stale_part"
        elif age_seconds >= orphan_max_age_seconds and rel_key not in known_keys:
            reason = "orphan_final"

        if not reason:
            continue
        candidates.append({"storage_key": rel_key, "reason": reason, "age_seconds": age_seconds})
        if dry_run:
            continue
        try:
            path.unlink()
            deleted.append(rel_key)
        except Exception:
            logger.warning("failed to delete external artifact orphan %s", rel_key, exc_info=True)

    return {
        "dry_run": dry_run,
        "candidate_count": len(candidates),
        "deleted_count": len(deleted),
        "candidates": candidates[:200],
        "deleted": deleted[:200],
    }
