"""Single-process worker for External Skill Facade V0 runs."""
from __future__ import annotations

import json
import logging
import os
import socket
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.database import dumps_json, fetch_all, fetch_one, get_conn, utc_now_iso
from app.external.adapters import AdapterRunRef, AdapterSyncResult, get_adapter
from app.external.projection import wrap_external_result_if_requested

logger = logging.getLogger(__name__)

DEFAULT_SCAN_INTERVAL_SECONDS = 5
DEFAULT_SYNC_LIMIT = 20
DEFAULT_STALE_SECONDS = 2 * 60 * 60


def _worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def _error_json(code: str, message: str) -> str:
    return dumps_json({"code": code, "message": message})


def load_external_run_for_worker(conn: Any, external_run_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT r.external_run_id, r.tenant_id, r.external_skill_id, r.exposure_id,
               r.status, r.request_json, r.result_json, r.error_json,
               r.internal_run_ref_json, r.facade_user_id, r.created_at,
               r.started_at, r.completed_at, r.cancel_requested_at,
               r.worker_id, r.worker_claimed_at, r.worker_heartbeat_at,
               e.adapter_kind, e.skill_id, e.skill_version_id, e.runtime_options_json,
               e.output_schema_json
        FROM external_skill_runs r
        JOIN external_skill_exposures e ON e.exposure_id = r.exposure_id
        WHERE r.external_run_id = %s
        """,
        (external_run_id,),
    )
    return dict(row) if row else None


def _load_artifacts(conn: Any, external_run_id: str) -> list[dict[str, Any]]:
    rows = fetch_all(
        conn,
        """
        SELECT artifact_id, client_file_id, original_name, content_type,
               storage_key, size_bytes, sha256, imported_file_id
        FROM external_run_artifacts
        WHERE external_run_id = %s
        ORDER BY artifact_id
        """,
        (external_run_id,),
    )
    return [dict(row) for row in rows]


def claim_one_external_run(conn: Any, worker_id: str) -> dict[str, Any] | None:
    now = utc_now_iso()
    claimed = fetch_one(
        conn,
        """
        WITH candidate_pool AS (
            SELECT r.external_run_id,
                   r.tenant_id,
                   r.external_skill_id,
                   r.created_at,
                   NULLIF(
                       COALESCE(
                           NULLIF(NULLIF(e.runtime_options_json, '')::jsonb ->> 'external_concurrency_limit', ''),
                           NULLIF(NULLIF(e.runtime_options_json, '')::jsonb ->> 'max_concurrent_runs', '')
                       ),
                       ''
                   ) AS raw_concurrency_limit
            FROM external_skill_runs r
            JOIN external_skill_exposures e ON e.exposure_id = r.exposure_id
            WHERE r.status = 'accepted'
            ORDER BY r.created_at, r.external_run_id
            LIMIT 50
            FOR UPDATE OF r SKIP LOCKED
        ),
        limited_candidate_pool AS (
            SELECT external_run_id,
                   tenant_id,
                   external_skill_id,
                   created_at,
                   CASE
                     WHEN raw_concurrency_limit ~ '^[0-9]+$'
                       THEN GREATEST(1, LEAST(100, raw_concurrency_limit::integer))
                     ELSE NULL
                   END AS concurrency_limit
            FROM candidate_pool
        ),
        candidate AS (
            SELECT p.external_run_id
            FROM limited_candidate_pool p
            WHERE p.concurrency_limit IS NULL
               OR (
                    SELECT COUNT(1)
                    FROM external_skill_runs active
                    WHERE active.status = 'running'
                      AND active.tenant_id IS NOT DISTINCT FROM p.tenant_id
                      AND active.external_skill_id = p.external_skill_id
                  ) < p.concurrency_limit
            ORDER BY p.created_at, p.external_run_id
            LIMIT 1
        )
        UPDATE external_skill_runs r
        SET status = 'running',
            started_at = COALESCE(started_at, %s),
            worker_id = %s,
            worker_claimed_at = %s,
            worker_heartbeat_at = %s,
            worker_attempts = COALESCE(worker_attempts, 0) + 1
        FROM candidate
        WHERE r.external_run_id = candidate.external_run_id
        RETURNING r.external_run_id
        """,
        (now, worker_id, now, now),
    )
    if not claimed:
        return None
    return load_external_run_for_worker(conn, str(claimed["external_run_id"]))


def _mark_external_failed(conn: Any, external_run_id: str, code: str, message: str) -> None:
    now = utc_now_iso()
    fetch_one(
        conn,
        """
        UPDATE external_skill_runs
        SET status = 'failed',
            error_json = %s,
            completed_at = COALESCE(completed_at, %s),
            worker_heartbeat_at = %s
        WHERE external_run_id = %s
          AND status IN ('accepted', 'running')
        RETURNING external_run_id
        """,
        (_error_json(code, message), now, now, external_run_id),
    )


def _store_internal_ref(conn: Any, external_run_id: str, ref: AdapterRunRef) -> None:
    fetch_one(
        conn,
        """
        UPDATE external_skill_runs
        SET internal_run_ref_json = %s,
            worker_heartbeat_at = %s
        WHERE external_run_id = %s AND status = 'running'
        RETURNING external_run_id
        """,
        (ref.to_json(), utc_now_iso(), external_run_id),
    )


def submit_claimed_run(conn: Any, run_row: dict[str, Any]) -> bool:
    adapter_kind = str(run_row.get("adapter_kind") or "")
    adapter = get_adapter(adapter_kind)
    external_run_id = str(run_row.get("external_run_id") or "")
    if not adapter:
        _mark_external_failed(conn, external_run_id, "UNKNOWN_ADAPTER_KIND", "unknown adapter kind")
        return False
    try:
        ref = adapter.submit_or_run(conn, run_row, _load_artifacts(conn, external_run_id))
        _store_internal_ref(conn, external_run_id, ref)
        return True
    except Exception as exc:
        logger.exception("External facade adapter submit failed", extra={"external_run_id": external_run_id})
        try:
            conn.rollback()
        except Exception:
            logger.exception("External facade worker rollback after submit failure failed", extra={"external_run_id": external_run_id})
        _mark_external_failed(conn, external_run_id, "INTERNAL_SUBMIT_FAILED", str(exc) or "internal submit failed")
        return False


def _project_sync_result(
    conn: Any,
    external_run_id: str,
    sync_result: AdapterSyncResult,
    output_schema_json: Any = None,
) -> None:
    now = utc_now_iso()
    status = sync_result.status
    if status == "running":
        fetch_one(
            conn,
            """
            UPDATE external_skill_runs
            SET worker_heartbeat_at = %s
            WHERE external_run_id = %s AND status = 'running'
            RETURNING external_run_id
            """,
            (now, external_run_id),
        )
        return
    result_json = sync_result.result_json
    error_json = sync_result.error_json
    if result_json is not None:
        try:
            result_json = wrap_external_result_if_requested(result_json, output_schema_json)
        except ValueError as exc:
            status = "failed"
            result_json = None
            error_json = {
                "code": "RESULT_ENVELOPE_INVALID_RESULT",
                "message": str(exc) or "external result envelope projection failed",
            }
    fetch_one(
        conn,
        """
        UPDATE external_skill_runs
        SET status = %s,
            result_json = %s,
            error_json = %s,
            completed_at = COALESCE(completed_at, %s),
            worker_heartbeat_at = %s
        WHERE external_run_id = %s AND status = 'running'
        RETURNING external_run_id
        """,
        (
            status,
            dumps_json(result_json) if result_json is not None else None,
            dumps_json(error_json) if error_json is not None else None,
            sync_result.completed_at or now,
            now,
            external_run_id,
        ),
    )


def sync_one_external_run(conn: Any, run_row: dict[str, Any]) -> bool:
    external_run_id = str(run_row.get("external_run_id") or "")
    adapter = get_adapter(str(run_row.get("adapter_kind") or ""))
    if not adapter:
        _mark_external_failed(conn, external_run_id, "UNKNOWN_ADAPTER_KIND", "unknown adapter kind")
        return False
    try:
        _project_sync_result(conn, external_run_id, adapter.sync_status(conn, run_row), run_row.get("output_schema_json"))
        return True
    except Exception:
        logger.exception("External facade status sync failed", extra={"external_run_id": external_run_id})
        return False


def sync_running_runs(conn: Any, *, limit: int = DEFAULT_SYNC_LIMIT) -> int:
    rows = fetch_all(
        conn,
        """
        SELECT r.external_run_id
        FROM external_skill_runs r
        WHERE r.status = 'running'
          AND r.internal_run_ref_json IS NOT NULL
        ORDER BY r.started_at, r.external_run_id
        LIMIT %s
        """,
        (limit,),
    )
    count = 0
    for row in rows:
        run_row = load_external_run_for_worker(conn, str(row["external_run_id"]))
        if run_row and sync_one_external_run(conn, run_row):
            count += 1
    return count


def request_adapter_cancel(conn: Any, external_run_id: str) -> bool:
    run_row = load_external_run_for_worker(conn, external_run_id)
    if not run_row or not run_row.get("internal_run_ref_json"):
        return False
    adapter = get_adapter(str(run_row.get("adapter_kind") or ""))
    if not adapter:
        return False
    try:
        result = adapter.request_cancel(conn, run_row)
        if result.cancelled:
            refreshed = load_external_run_for_worker(conn, external_run_id)
            if refreshed:
                sync_one_external_run(conn, refreshed)
        return result.cancelled
    except Exception:
        logger.exception("External facade adapter cancel failed", extra={"external_run_id": external_run_id})
        return False


def janitor_cleanup_stale_external_runs(conn: Any, *, stale_after_seconds: int = DEFAULT_STALE_SECONDS) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=stale_after_seconds)
    rows = fetch_all(
        conn,
        """
        UPDATE external_skill_runs
        SET status = 'failed',
            error_json = %s,
            completed_at = COALESCE(completed_at, %s)
        WHERE status = 'running'
          AND (worker_heartbeat_at IS NULL OR worker_heartbeat_at < %s)
        RETURNING external_run_id
        """,
        (_error_json("EXTERNAL_WORKER_LOST", "external facade worker heartbeat timed out"), utc_now_iso(), cutoff),
    )
    return len(rows)


def reconcile_external_run_refs(conn: Any, *, limit: int = 100) -> int:
    repaired = 0
    forward_missing = fetch_all(
        conn,
        """
        SELECT r.external_run_id, 'general_run' AS kind, gr.run_id
        FROM external_skill_runs r
        JOIN general_runs gr ON gr.external_run_id = r.external_run_id
        WHERE r.status = 'running'
          AND r.internal_run_ref_json IS NULL
        UNION ALL
        SELECT r.external_run_id, 'review_run' AS kind, rr.run_id
        FROM external_skill_runs r
        JOIN review_runs rr ON rr.external_run_id = r.external_run_id
        WHERE r.status = 'running'
          AND r.internal_run_ref_json IS NULL
        LIMIT %s
        """,
        (limit,),
    )
    for row in forward_missing:
        _store_internal_ref(
            conn,
            str(row["external_run_id"]),
            AdapterRunRef(kind=str(row.get("kind") or "general_run"), run_id=str(row["run_id"])),
        )
        repaired += 1

    running_refs = fetch_all(
        conn,
        """
        SELECT external_run_id, internal_run_ref_json, facade_user_id
        FROM external_skill_runs
        WHERE status = 'running'
          AND internal_run_ref_json IS NOT NULL
        LIMIT %s
        """,
        (limit,),
    )
    for row in running_refs:
        try:
            ref = json.loads(str(row.get("internal_run_ref_json") or "{}"))
        except Exception:
            ref = {}
        kind = str(ref.get("kind") or "")
        if kind not in {"general_run", "review_run"} or not ref.get("run_id"):
            continue
        if kind == "general_run":
            internal = fetch_one(
                conn,
                "SELECT run_id, external_run_id, user_id AS owner_user_id FROM general_runs WHERE run_id = %s",
                (ref["run_id"],),
            )
            update_sql = "UPDATE general_runs SET external_run_id = %s WHERE run_id = %s AND external_run_id IS NULL RETURNING run_id"
        else:
            internal = fetch_one(
                conn,
                "SELECT run_id, external_run_id, owner_user_id FROM review_runs WHERE run_id = %s",
                (ref["run_id"],),
            )
            update_sql = "UPDATE review_runs SET external_run_id = %s WHERE run_id = %s AND external_run_id IS NULL RETURNING run_id"
        if not internal:
            _mark_external_failed(conn, str(row["external_run_id"]), "INCONSISTENT_INTERNAL_REF", "internal run reference not found")
            repaired += 1
            continue
        if not internal.get("external_run_id") and internal.get("owner_user_id") == row.get("facade_user_id"):
            fetch_one(
                conn,
                update_sql,
                (row["external_run_id"], ref["run_id"]),
            )
            repaired += 1
        elif str(internal.get("external_run_id") or "") != str(row["external_run_id"]):
            _mark_external_failed(conn, str(row["external_run_id"]), "INCONSISTENT_INTERNAL_REF", "internal run reverse link mismatch")
            repaired += 1

    unexpected_reverse = fetch_all(
        conn,
        """
        SELECT r.external_run_id
        FROM external_skill_runs r
        JOIN general_runs gr ON gr.external_run_id = r.external_run_id
        WHERE r.status = 'accepted'
        UNION
        SELECT r.external_run_id
        FROM external_skill_runs r
        JOIN review_runs rr ON rr.external_run_id = r.external_run_id
        WHERE r.status = 'accepted'
        LIMIT %s
        """,
        (limit,),
    )
    for row in unexpected_reverse:
        _mark_external_failed(conn, str(row["external_run_id"]), "INCONSISTENT_INTERNAL_REF", "internal run exists before facade claim")
        repaired += 1
    return repaired


def run_once(conn: Any, *, worker_id: str, iteration: int = 0, reconcile_every: int = 60) -> dict[str, int | bool]:
    claimed = claim_one_external_run(conn, worker_id)
    conn.commit()
    submitted = False
    if claimed:
        submitted = submit_claimed_run(conn, claimed)
        conn.commit()
    reconciled = 0
    if reconcile_every > 0 and iteration % reconcile_every == 0:
        reconciled = reconcile_external_run_refs(conn)
        conn.commit()
    synced = sync_running_runs(conn)
    stale = janitor_cleanup_stale_external_runs(conn)
    conn.commit()
    return {"claimed": bool(claimed), "submitted": submitted, "reconciled": reconciled, "synced": synced, "stale": stale}


def run_forever() -> None:
    worker_id = _worker_id()
    logger.info("Starting external facade worker", extra={"worker_id": worker_id})
    with get_conn() as conn:
        reconcile_external_run_refs(conn)
        conn.commit()
    iteration = 1
    while True:
        with get_conn() as conn:
            run_once(conn, worker_id=worker_id, iteration=iteration)
        iteration += 1
        time.sleep(DEFAULT_SCAN_INTERVAL_SECONDS)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    run_forever()


if __name__ == "__main__":
    main()
