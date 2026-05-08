from __future__ import annotations

import json
import logging
import math
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from app.core.advisory_locks import (
    STORAGE_MAINTENANCE_LOCK_ID,
    StorageMaintenanceLocked,
    advisory_bigint_lock_parts,
)
from app.core.config import get_settings, normalize_stored_path
from app.core.database import dumps_json, execute, executemany, fetch_all, fetch_one, utc_now_iso
from app.core.storage import (
    FILE_RESOLVER_MODE_LEGACY,
    STORAGE_BACKEND_LOCAL,
    STORAGE_BACKEND_VIRTUAL,
    STORAGE_STATUS_AVAILABLE,
    STORAGE_STATUS_MISSING,
    STORAGE_STATUS_UNKNOWN,
    derive_storage_key_from_stored_path,
    get_storage,
)

_VALID_SCAN_MODES = {"manual", "scheduled", "pre_cutover"}
_VALID_PRE_CUTOVER_PHASES = {"baseline", "cutover"}
_ALLOWED_STORAGE_SCAN_NOTE_KEYS = {"ui_source"}
_UPDATE_FILES_SQL = """
    UPDATE files
    SET storage_status = %s,
        storage_last_checked_at = %s,
        storage_missing_detected_at = %s
    WHERE file_id = %s
"""
_HEAL_STORAGE_KEY_SQL = """
    UPDATE files
    SET storage_key = %s,
        storage_status = %s,
        storage_last_checked_at = %s,
        storage_missing_detected_at = %s
    WHERE file_id = %s
      AND storage_backend = %s
      AND lifecycle_status = 'active'
"""
_ARCHIVE_STRICT_INCOMPATIBLE_SQL = """
    UPDATE files
    SET lifecycle_status = 'archived',
        storage_backend = %s,
        storage_key = NULL,
        storage_status = %s,
        storage_last_checked_at = %s,
        storage_missing_detected_at = NULL
    WHERE file_id = %s
      AND storage_backend = %s
      AND lifecycle_status = 'active'
"""
_SCAN_RUN_RETENTION_DAYS = 90
_SCAN_RUN_KEEP_RECENT = 100
_BASELINE_LOOKBACK_LIMIT = 200
_WRITE_BATCH_SIZE = 500
_READ_BATCH_SIZE = 500
logger = logging.getLogger(__name__)


class StorageIntegrityScanNotesError(ValueError):
    """Raised when scan note payloads violate the shared API/CLI contract."""


def build_storage_scan_notes(
    *,
    scan_mode: str,
    phase: str | None = None,
    allowed_residual_missing: int | None = None,
    notes: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_mode = _validate_scan_mode(scan_mode)
    normalized_phase = str(phase or "").strip().lower()
    payload = dict(notes or {})

    unsupported_note_keys = sorted(key for key in payload if key not in _ALLOWED_STORAGE_SCAN_NOTE_KEYS)
    if unsupported_note_keys:
        raise StorageIntegrityScanNotesError("UNSUPPORTED_SCAN_NOTE_KEYS")

    if "ui_source" in payload:
        ui_source = payload.get("ui_source")
        if not isinstance(ui_source, str) or not ui_source.strip() or len(ui_source) > 128:
            raise StorageIntegrityScanNotesError("INVALID_SCAN_UI_SOURCE")
        payload["ui_source"] = ui_source.strip()

    if normalized_mode == "pre_cutover" and not normalized_phase:
        raise StorageIntegrityScanNotesError("PRE_CUTOVER_SCAN_REQUIRES_PHASE")

    if normalized_phase:
        if normalized_mode != "pre_cutover":
            raise StorageIntegrityScanNotesError("SCAN_PHASE_REQUIRES_PRE_CUTOVER_MODE")
        if normalized_phase not in _VALID_PRE_CUTOVER_PHASES:
            raise StorageIntegrityScanNotesError("INVALID_SCAN_PHASE")
        payload["phase"] = normalized_phase

    if allowed_residual_missing is not None:
        if normalized_mode != "pre_cutover":
            raise StorageIntegrityScanNotesError("ALLOWED_RESIDUAL_REQUIRES_PRE_CUTOVER_MODE")
        if int(allowed_residual_missing) < 0:
            raise StorageIntegrityScanNotesError("INVALID_ALLOWED_RESIDUAL_MISSING")
        payload["allowed_residual_missing"] = int(allowed_residual_missing)

    return payload


def _pre_cutover_tolerance(expected_missing: int) -> int:
    value = int(expected_missing or 0)
    if value <= 0:
        return 0
    return max(1, int(math.ceil(value * 0.1)))


def _iter_write_batches(items: list[tuple[Any, ...]], *, size: int = _WRITE_BATCH_SIZE) -> list[list[tuple[Any, ...]]]:
    return [items[idx:idx + size] for idx in range(0, len(items), size)]


def _run_batched_executemany(conn: Any, sql: str, items: list[tuple[Any, ...]]) -> int:
    affected_total = 0
    for batch in _iter_write_batches(items):
        affected = executemany(conn, sql, batch)
        if isinstance(affected, int):
            affected_total += max(affected, 0)
        else:
            affected_total += len(batch)
    return affected_total


def _iter_active_local_file_rows(
    conn: Any,
    *,
    columns_sql: str,
    batch_size: int | None = None,
) -> Any:
    effective_batch_size = int(batch_size or _READ_BATCH_SIZE)
    last_file_id = ""
    while True:
        if last_file_id:
            rows = fetch_all(
                conn,
                f"""
                SELECT {columns_sql}
                FROM files
                WHERE storage_backend = %s
                  AND lifecycle_status = 'active'
                  AND COALESCE(source_channel, '') <> 'external_facade'
                  AND file_id > %s
                ORDER BY file_id
                LIMIT %s
                """,
                (STORAGE_BACKEND_LOCAL, last_file_id, effective_batch_size),
            )
        else:
            rows = fetch_all(
                conn,
                f"""
                SELECT {columns_sql}
                FROM files
                WHERE storage_backend = %s
                  AND lifecycle_status = 'active'
                  AND COALESCE(source_channel, '') <> 'external_facade'
                ORDER BY file_id
                LIMIT %s
                """,
                (STORAGE_BACKEND_LOCAL, effective_batch_size),
            )
        if not rows:
            break
        for row in rows:
            yield row
        if len(rows) < effective_batch_size:
            break
        next_last_file_id = str(rows[-1].get("file_id") or "").strip()
        if not next_last_file_id or next_last_file_id == last_file_id:
            break
        last_file_id = next_last_file_id


def _storage_key_exists(storage: Any, key: str) -> bool:
    try:
        return bool(storage.exists(key))
    except Exception:
        return False


def purge_storage_integrity_scan_runs(
    conn: Any,
    *,
    now_iso: str | None = None,
    keep_recent: int = _SCAN_RUN_KEEP_RECENT,
    max_age_days: int = _SCAN_RUN_RETENTION_DAYS,
) -> int:
    reference_dt = _parse_iso_datetime(now_iso) or datetime.now(timezone.utc)
    cutoff_iso = (reference_dt - timedelta(days=max_age_days)).isoformat()
    doomed_rows = fetch_all(
        conn,
        """
        SELECT scan_run_id
        FROM storage_integrity_scan_runs
        WHERE started_at < %s
          AND scan_mode <> 'pre_cutover'
          AND scan_run_id NOT IN (
            SELECT scan_run_id
            FROM storage_integrity_scan_runs
            WHERE scan_mode <> 'pre_cutover'
            ORDER BY started_at DESC
            LIMIT %s
          )
        ORDER BY started_at ASC
        """,
        (cutoff_iso, int(keep_recent)),
    )
    doomed_ids = [str(row.get("scan_run_id") or "").strip() for row in doomed_rows if str(row.get("scan_run_id") or "").strip()]
    if not doomed_ids:
        return 0
    execute(
        conn,
        "DELETE FROM storage_integrity_scan_runs WHERE scan_run_id = ANY(%s)",
        (doomed_ids,),
    )
    return len(doomed_ids)


def _parse_iso_datetime(value: str | None) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_scan_mode(scan_mode: str) -> str:
    normalized = str(scan_mode or "").strip().lower()
    if normalized not in _VALID_SCAN_MODES:
        raise ValueError(f"invalid scan_mode: {scan_mode}")
    return normalized


def _decode_notes(raw: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _serialize_scan_run(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row:
        return None
    payload = dict(row)
    payload["notes"] = _decode_notes(payload.pop("notes_json", None))
    return payload


def _legacy_path_exists(file_row: dict[str, Any]) -> bool:
    raw = str(file_row.get("stored_path") or "").strip()
    if not raw:
        return False
    try:
        resolved = Path(normalize_stored_path(raw))
        return resolved.is_absolute() and resolved.is_file()
    except Exception:
        return False


def _safe_purge_storage_integrity_scan_runs(
    conn: Any,
    *,
    now_iso: str | None = None,
) -> tuple[int, str | None]:
    savepoint_name = f"storage_integrity_purge_{uuid.uuid4().hex[:8]}"
    execute(conn, f"SAVEPOINT {savepoint_name}")
    try:
        deleted = purge_storage_integrity_scan_runs(conn, now_iso=now_iso)
    except Exception as exc:
        try:
            execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint_name}")
            execute(conn, f"RELEASE SAVEPOINT {savepoint_name}")
        except Exception:
            logger.exception("Failed to recover storage integrity transaction after purge error")
        logger.warning("Failed to purge old storage integrity scan runs", exc_info=exc)
        return 0, exc.__class__.__name__
    execute(conn, f"RELEASE SAVEPOINT {savepoint_name}")
    return deleted, None


def _safe_record_scan_run(
    conn: Any,
    *,
    scan_run_id: str,
    scan_mode: str,
    started_at: str,
    ended_at: str,
    total_files: int,
    missing_count: int,
    newly_missing_count: int,
    notes_payload: Mapping[str, Any],
) -> tuple[bool, str | None]:
    savepoint_name = f"storage_integrity_record_{uuid.uuid4().hex[:8]}"
    execute(conn, f"SAVEPOINT {savepoint_name}")
    try:
        execute(
            conn,
            """
            INSERT INTO storage_integrity_scan_runs(
              scan_run_id, scan_mode, started_at, ended_at,
              total_files, missing_count, newly_missing_count, notes_json
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                scan_run_id,
                scan_mode,
                started_at,
                ended_at,
                total_files,
                missing_count,
                newly_missing_count,
                dumps_json(dict(notes_payload)),
            ),
        )
    except Exception as exc:
        try:
            execute(conn, f"ROLLBACK TO SAVEPOINT {savepoint_name}")
            execute(conn, f"RELEASE SAVEPOINT {savepoint_name}")
        except Exception:
            logger.exception("Failed to recover storage integrity transaction after scan run insert error")
        logger.warning("Failed to record storage integrity scan run", exc_info=exc)
        return False, exc.__class__.__name__
    execute(conn, f"RELEASE SAVEPOINT {savepoint_name}")
    return True, None


def _acquire_storage_maintenance_lock(conn: Any) -> None:
    row = fetch_one(
        conn,
        "SELECT pg_try_advisory_xact_lock(%s) AS locked",
        (STORAGE_MAINTENANCE_LOCK_ID,),
    ) or {}
    if not bool(row.get("locked")):
        raise StorageMaintenanceLocked("storage maintenance already running")


def _storage_maintenance_in_progress(conn: Any) -> bool:
    classid, objid, objsubid = advisory_bigint_lock_parts(STORAGE_MAINTENANCE_LOCK_ID)
    row = fetch_one(
        conn,
        """
        SELECT EXISTS (
          SELECT 1
          FROM pg_locks
          WHERE locktype = 'advisory'
            AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
            AND classid = %s
            AND objid = %s
            AND objsubid = %s
            AND granted = true
        ) AS in_progress
        """,
        (classid, objid, objsubid),
    ) or {}
    return bool(row.get("in_progress"))


def _load_latest_pre_cutover_baseline(conn: Any) -> dict[str, Any] | None:
    rows = fetch_all(
        conn,
        """
        SELECT scan_run_id, started_at, missing_count, notes_json
        FROM storage_integrity_scan_runs
        WHERE scan_mode = 'pre_cutover'
        ORDER BY started_at DESC
        LIMIT %s
        """,
        (_BASELINE_LOOKBACK_LIMIT,),
    )
    for row in rows:
        try:
            notes = json.loads(row.get("notes_json") or "{}")
        except json.JSONDecodeError:
            continue
        if str((notes or {}).get("phase") or "").strip().lower() == "baseline":
            return {**dict(row), "notes": notes}
    return None


def evaluate_pre_cutover_gate(
    conn: Any,
    *,
    missing_count: int,
    strict_incompatible_rows: int = 0,
) -> dict[str, Any]:
    if strict_incompatible_rows > 0:
        return {
            "passes": False,
            "expected_missing": None,
            "tolerance": None,
            "baseline_scan_run_id": None,
            "reason": (
                f"strict_incompatible_rows={strict_incompatible_rows} must be 0 before strict cutover; "
                "heal or migrate these rows first"
            ),
        }
    baseline = _load_latest_pre_cutover_baseline(conn)
    if not baseline:
        passes = missing_count == 0
        return {
            "passes": passes,
            "expected_missing": 0,
            "tolerance": 0,
            "baseline_scan_run_id": None,
            "reason": "missing_count must be 0 before strict cutover when no baseline is registered",
        }

    notes = baseline.get("notes") or {}
    expected_missing = int(notes.get("allowed_residual_missing") or 0)
    tolerance = _pre_cutover_tolerance(expected_missing)
    diff = abs(int(missing_count) - expected_missing)
    passes = diff <= tolerance
    return {
        "passes": passes,
        "expected_missing": expected_missing,
        "tolerance": tolerance,
        "baseline_scan_run_id": baseline.get("scan_run_id"),
        "reason": (
            f"missing_count={missing_count} is within expected_missing={expected_missing} +/- {tolerance}"
            if passes
            else f"missing_count={missing_count} deviates from expected_missing={expected_missing} by {diff}, exceeding tolerance={tolerance}"
        ),
    }


def archive_strict_incompatible_files(
    conn: Any,
    *,
    now_iso: str | None = None,
    sample_limit: int = 20,
) -> dict[str, Any]:
    started_at = str(now_iso or utc_now_iso())
    _acquire_storage_maintenance_lock(conn)
    storage = get_storage()

    healed_updates: list[tuple[Any, ...]] = []
    healed_samples: list[dict[str, Any]] = []
    archived_updates: list[tuple[Any, ...]] = []
    archived_samples: list[dict[str, Any]] = []
    reason_counts = {
        "missing_storage_key": 0,
        "stale_storage_key": 0,
    }
    for row in _iter_active_local_file_rows(
        conn,
        columns_sql="file_id, original_name, source_channel, storage_key, stored_path",
    ):
        storage_key = str(row.get("storage_key") or "").strip()
        healed_key = derive_storage_key_from_stored_path(str(row.get("stored_path") or ""))
        reason: str | None = None
        if not storage_key:
            if healed_key and _storage_key_exists(storage, healed_key):
                healed_updates.append((healed_key, STORAGE_STATUS_AVAILABLE, started_at, None, row["file_id"], STORAGE_BACKEND_LOCAL))
                if len(healed_samples) < sample_limit:
                    healed_samples.append(
                        {
                            "file_id": row.get("file_id"),
                            "original_name": row.get("original_name"),
                            "source_channel": row.get("source_channel"),
                            "healed_storage_key": healed_key,
                        }
                )
                continue
            reason = "missing_storage_key"
        elif healed_key and healed_key != storage_key and not _storage_key_exists(storage, storage_key):
            healed_updates.append((healed_key, STORAGE_STATUS_AVAILABLE, started_at, None, row["file_id"], STORAGE_BACKEND_LOCAL))
            if len(healed_samples) < sample_limit:
                healed_samples.append(
                    {
                        "file_id": row.get("file_id"),
                        "original_name": row.get("original_name"),
                        "source_channel": row.get("source_channel"),
                        "healed_storage_key": healed_key,
                    }
                )
            continue
        elif not healed_key and _legacy_path_exists(dict(row)):
            reason = "stale_storage_key"
        if not reason:
            continue

        reason_counts[reason] += 1
        archived_updates.append((STORAGE_BACKEND_VIRTUAL, STORAGE_STATUS_UNKNOWN, started_at, row["file_id"], STORAGE_BACKEND_LOCAL))
        if len(archived_samples) < sample_limit:
            archived_samples.append(
                {
                    "file_id": row.get("file_id"),
                    "original_name": row.get("original_name"),
                    "source_channel": row.get("source_channel"),
                    "reason": reason,
                }
            )

    actual_healed_count = _run_batched_executemany(conn, _HEAL_STORAGE_KEY_SQL, healed_updates) if healed_updates else 0
    actual_archived_count = _run_batched_executemany(conn, _ARCHIVE_STRICT_INCOMPATIBLE_SQL, archived_updates) if archived_updates else 0

    return {
        "archived_count": actual_archived_count,
        "healed_count": actual_healed_count,
        "reason_counts": reason_counts,
        "healed_files_sample": healed_samples,
        "archived_files_sample": archived_samples,
        "archived_at": started_at,
    }


def scan_storage_integrity(
    conn: Any,
    *,
    scan_mode: str = "manual",
    notes: dict[str, Any] | None = None,
    now_iso: str | None = None,
    recent_grace_minutes: int = 5,
) -> dict[str, Any]:
    normalized_mode = _validate_scan_mode(scan_mode)
    started_at = str(now_iso or utc_now_iso())
    now_dt = _parse_iso_datetime(started_at) or datetime.now(timezone.utc)
    cutoff_dt = now_dt - timedelta(minutes=recent_grace_minutes)
    _acquire_storage_maintenance_lock(conn)
    storage = get_storage()

    checked_files = 0
    missing_count = 0
    newly_missing_count = 0
    skipped_recent_files = 0
    missing_storage_key_count = 0
    missing_on_disk_count = 0
    legacy_available_without_key_count = 0
    legacy_available_with_stale_key_count = 0
    healed_storage_key_count = 0
    unknown_without_key_count = 0
    strict_incompatible_rows = 0
    resolver_mode = get_settings().file_resolver_mode
    file_updates: list[tuple[Any, ...]] = []
    healed_storage_key_updates: list[tuple[Any, ...]] = []

    for row in _iter_active_local_file_rows(
        conn,
        columns_sql=(
            "file_id, storage_backend, storage_key, stored_path, "
            "storage_status, storage_missing_detected_at, created_at"
        ),
    ):
        created_at = _parse_iso_datetime(row.get("created_at"))
        if created_at and created_at >= cutoff_dt:
            skipped_recent_files += 1
            continue

        checked_files += 1
        file_id = str(row.get("file_id") or "")
        storage_key = str(row.get("storage_key") or "").strip()
        previous_status = str(row.get("storage_status") or "").strip().lower()
        healed_key = derive_storage_key_from_stored_path(str(row.get("stored_path") or ""))

        exists = False
        if storage_key:
            exists = _storage_key_exists(storage, storage_key)
        else:
            if healed_key and _storage_key_exists(storage, healed_key):
                healed_storage_key_count += 1
                healed_storage_key_updates.append((healed_key, STORAGE_STATUS_AVAILABLE, started_at, None, file_id, STORAGE_BACKEND_LOCAL))
                continue
            missing_storage_key_count += 1
            if resolver_mode == FILE_RESOLVER_MODE_LEGACY and _legacy_path_exists(dict(row)):
                legacy_available_without_key_count += 1
                strict_incompatible_rows += 1
                file_updates.append((STORAGE_STATUS_AVAILABLE, started_at, None, file_id))
                continue
            unknown_without_key_count += 1
            strict_incompatible_rows += 1
            file_updates.append((STORAGE_STATUS_UNKNOWN, started_at, None, file_id))
            continue

        if exists:
            file_updates.append((STORAGE_STATUS_AVAILABLE, started_at, None, file_id))
            continue

        legacy_exists = _legacy_path_exists(dict(row))
        if healed_key and healed_key != storage_key and _storage_key_exists(storage, healed_key):
            healed_storage_key_count += 1
            healed_storage_key_updates.append((healed_key, STORAGE_STATUS_AVAILABLE, started_at, None, file_id, STORAGE_BACKEND_LOCAL))
            continue

        if resolver_mode == FILE_RESOLVER_MODE_LEGACY and legacy_exists:
            legacy_available_with_stale_key_count += 1
            strict_incompatible_rows += 1
            file_updates.append((STORAGE_STATUS_AVAILABLE, started_at, None, file_id))
            continue

        missing_count += 1
        missing_on_disk_count += 1 if storage_key else 0
        if previous_status != STORAGE_STATUS_MISSING:
            newly_missing_count += 1
        detected_at = str(row.get("storage_missing_detected_at") or "").strip() or started_at
        file_updates.append((STORAGE_STATUS_MISSING, started_at, detected_at, file_id))

    ended_at = utc_now_iso()
    notes_payload = dict(notes or {})
    notes_payload.update(
        {
            "skipped_recent_files": skipped_recent_files,
            "missing_storage_key_count": missing_storage_key_count,
            "missing_on_disk_count": missing_on_disk_count,
            "legacy_available_without_key_count": legacy_available_without_key_count,
            "legacy_available_with_stale_key_count": legacy_available_with_stale_key_count,
            "healed_storage_key_count": healed_storage_key_count,
            "unknown_without_key_count": unknown_without_key_count,
            "strict_incompatible_rows": strict_incompatible_rows,
        }
    )
    if normalized_mode == "pre_cutover" and str(notes_payload.get("phase") or "").strip().lower() == "baseline":
        notes_payload.setdefault("allowed_residual_missing", missing_count)
    purged_old_scan_runs, purge_error = _safe_purge_storage_integrity_scan_runs(conn, now_iso=started_at)
    notes_payload["purged_old_scan_runs"] = purged_old_scan_runs
    if purge_error:
        notes_payload["purge_error"] = purge_error

    if healed_storage_key_updates:
        _run_batched_executemany(conn, _HEAL_STORAGE_KEY_SQL, healed_storage_key_updates)

    if file_updates:
        _run_batched_executemany(conn, _UPDATE_FILES_SQL, file_updates)

    scan_run_recorded, scan_run_record_error = _safe_record_scan_run(
        conn,
        scan_run_id=str(uuid.uuid4()),
        scan_mode=normalized_mode,
        started_at=started_at,
        ended_at=ended_at,
        total_files=checked_files,
        missing_count=missing_count,
        newly_missing_count=newly_missing_count,
        notes_payload=notes_payload,
    )

    result = {
        "scan_mode": normalized_mode,
        "started_at": started_at,
        "ended_at": ended_at,
        "total_files": checked_files,
        "missing_count": missing_count,
        "newly_missing_count": newly_missing_count,
        "notes": notes_payload,
        "scan_run_recorded": scan_run_recorded,
    }
    if scan_run_record_error:
        result["scan_run_record_error"] = scan_run_record_error
    if normalized_mode == "pre_cutover" and str(notes_payload.get("phase") or "").strip().lower() == "cutover":
        result["gate"] = evaluate_pre_cutover_gate(
            conn,
            missing_count=missing_count,
            strict_incompatible_rows=strict_incompatible_rows,
        )
    return result


def get_storage_integrity_overview(
    conn: Any,
    *,
    recent_limit: int = 5,
) -> dict[str, Any]:
    counts = fetch_one(
        conn,
        """
        SELECT
          SUM(CASE WHEN lifecycle_status = 'active' AND storage_backend = %s THEN 1 ELSE 0 END) AS active_local_files,
          SUM(CASE WHEN lifecycle_status = 'active' AND storage_backend = %s AND storage_status = %s THEN 1 ELSE 0 END) AS available_files,
          SUM(CASE WHEN lifecycle_status = 'active' AND storage_backend = %s AND storage_status = %s THEN 1 ELSE 0 END) AS missing_files,
          SUM(CASE WHEN lifecycle_status = 'active' AND storage_backend = %s AND storage_status = %s THEN 1 ELSE 0 END) AS unknown_files,
          SUM(CASE WHEN lifecycle_status = 'active' AND storage_backend = %s THEN 1 ELSE 0 END) AS virtual_files
        FROM files
        WHERE COALESCE(source_channel, '') <> 'external_facade'
        """,
        (
            STORAGE_BACKEND_LOCAL,
            STORAGE_BACKEND_LOCAL,
            STORAGE_STATUS_AVAILABLE,
            STORAGE_BACKEND_LOCAL,
            STORAGE_STATUS_MISSING,
            STORAGE_BACKEND_LOCAL,
            STORAGE_STATUS_UNKNOWN,
            STORAGE_BACKEND_VIRTUAL,
        ),
    ) or {}

    run_rows = fetch_all(
        conn,
        """
        SELECT
          scan_run_id,
          scan_mode,
          started_at,
          ended_at,
          total_files,
          missing_count,
          newly_missing_count,
          notes_json
        FROM storage_integrity_scan_runs
        ORDER BY started_at DESC
        LIMIT %s
        """,
        (recent_limit,),
    )
    recent_runs = [_serialize_scan_run(dict(row)) for row in run_rows]
    baseline = _load_latest_pre_cutover_baseline(conn)
    maintenance_in_progress = _storage_maintenance_in_progress(conn)

    return {
        "summary": {
            "active_local_files": int(counts.get("active_local_files") or 0),
            "available_files": int(counts.get("available_files") or 0),
            "missing_files": int(counts.get("missing_files") or 0),
            "unknown_files": int(counts.get("unknown_files") or 0),
            "virtual_files": int(counts.get("virtual_files") or 0),
        },
        "latest_scan": recent_runs[0] if recent_runs else None,
        "recent_runs": recent_runs,
        "baseline_scan": _serialize_scan_run(dict(baseline)) if baseline else None,
        "maintenance_in_progress": maintenance_in_progress,
    }
