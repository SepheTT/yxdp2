"""Runtime services for the External Skill Facade V0 HTTP surface.

This module owns auth, exposure lookup, idempotency, artifact staging, and
read/cancel projection over the facade tables. Worker and adapter execution live
under app.external.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.core.storage import StorageKeyError, build_storage_key
from app.external.projection import normalize_external_output_schema, wrap_external_result_if_requested
from app.external.record_findings_projection import (
    CLINICAL_PRESCRIPTION_REVIEW_ADAPTER_KIND,
    public_error_for_prescription_review,
    status_result_for_run_row,
    validate_prescription_review_input,
)
from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_external_result
from app.services.external_skill_facade_admin_service import (
    EXTERNAL_FACADE_ADAPTER_KINDS,
    facade_user_id_for_tenant,
    hash_external_api_key,
    validate_adapter_kind,
    validate_external_skill_id,
)

logger = logging.getLogger(__name__)

TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}
DEFAULT_ALLOWED_MODES = ["production", "sandbox"]
DEFAULT_MAX_FILE_SIZE_BYTES = 50 * 1024 * 1024
DEFAULT_GENERAL_FILE_SKILL_MAX_FILES = 5
DEFAULT_GENERAL_FILE_SKILL_ALLOWED_CONTENT_TYPES = {"application/pdf"}
PDF_ONLY_ADAPTER_KINDS = {"case_review_pdf"}
TABLE_BATCH_ALLOWED_CONTENT_TYPES = {
    "text/csv",
    "application/csv",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


class ExternalFacadeError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ExternalAuthContext:
    api_key_id: str
    tenant_id: str
    allowed_modes: list[str]
    # V0 parses scopes for audit/debug visibility only; enforcement is a V1 contract.
    scopes: list[str]


@dataclass(frozen=True)
class ExternalFilePayload:
    client_file_id: str
    original_name: str
    content_type: str
    data: bytes


def _loads_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return default


def _dumps_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _safe_int(value: Any, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        result = int(value)
    except (TypeError, ValueError):
        logger.warning("invalid external facade numeric policy value %r; using default %d", value, default)
        return default
    return result if result > 0 else default


def _utcnow() -> str:
    return utc_now_iso()


def _public_error(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _parse_allowed_modes(raw: Any) -> list[str]:
    value = _loads_json(raw, DEFAULT_ALLOWED_MODES)
    if not isinstance(value, list):
        return list(DEFAULT_ALLOWED_MODES)
    modes = [str(item or "").strip() for item in value if str(item or "").strip()]
    return modes or list(DEFAULT_ALLOWED_MODES)


def _parse_scopes(raw: Any) -> list[str]:
    value = _loads_json(raw, [])
    if not isinstance(value, list):
        return []
    return [str(item or "").strip() for item in value if str(item or "").strip()]


def authenticate_external_api_key(conn: Any, raw_key: str | None) -> ExternalAuthContext:
    token = str(raw_key or "").strip()
    if not token:
        raise ExternalFacadeError(401, "UNAUTHORIZED", "missing external API key")

    key_hash = hash_external_api_key(token)
    row = fetch_one(
        conn,
        """
        SELECT k.api_key_id, k.tenant_id, k.status AS key_status,
               k.allowed_modes_json, k.scopes_json, t.status AS tenant_status
        FROM external_api_keys k
        JOIN external_tenants t ON t.tenant_id = k.tenant_id
        WHERE k.key_hash = %s
        """,
        (key_hash,),
    )
    if not row or str(row.get("key_status") or "") != "active":
        raise ExternalFacadeError(401, "UNAUTHORIZED", "invalid external API key")
    if str(row.get("tenant_status") or "") != "active":
        raise ExternalFacadeError(403, "TENANT_SUSPENDED", "tenant is not active")

    execute(
        conn,
        "UPDATE external_api_keys SET last_used_at = %s WHERE api_key_id = %s",
        (_utcnow(), row["api_key_id"]),
    )
    return ExternalAuthContext(
        api_key_id=str(row["api_key_id"]),
        tenant_id=str(row["tenant_id"]),
        allowed_modes=_parse_allowed_modes(row.get("allowed_modes_json")),
        scopes=_parse_scopes(row.get("scopes_json")),
    )


def _cancel_guarantee(adapter_kind: str) -> dict[str, str]:
    if adapter_kind in {"general_json_skill", "general_file_skill"}:
        return {
            "accepted": "guaranteed",
            "running_db_state": "best_effort",
            "running_compute": "none",
        }
    return {
        "accepted": "guaranteed",
        "running_db_state": "best_effort",
        "running_compute": "best_effort",
    }


def _load_exposure(conn: Any, ctx: ExternalAuthContext, external_skill_id: str) -> dict[str, Any]:
    skill_id = validate_external_skill_id(external_skill_id)
    row = fetch_one(
        conn,
        """
        SELECT exposure_id, tenant_id, external_skill_id, display_name, skill_id,
               skill_version_id, adapter_kind, input_schema_json, output_schema_json,
               file_policy_json, runtime_options_json
        FROM external_skill_exposures
        WHERE external_skill_id = %s
          AND status = 'active'
          AND (tenant_id = %s OR tenant_id IS NULL)
        ORDER BY CASE WHEN tenant_id = %s THEN 0 ELSE 1 END
        LIMIT 1
        """,
        (skill_id, ctx.tenant_id, ctx.tenant_id),
    )
    if not row:
        raise ExternalFacadeError(404, "EXPOSURE_NOT_FOUND", "external skill is not available")
    adapter_kind = validate_adapter_kind(str(row.get("adapter_kind") or ""))
    if adapter_kind not in EXTERNAL_FACADE_ADAPTER_KINDS:
        raise ExternalFacadeError(404, "EXPOSURE_NOT_FOUND", "external skill is not available")
    return dict(row)


def _public_exposure(row: dict[str, Any], allowed_modes: list[str]) -> dict[str, Any]:
    adapter_kind = str(row.get("adapter_kind") or "")
    return {
        "external_skill_id": row.get("external_skill_id"),
        "display_name": row.get("display_name"),
        "adapter_kind": adapter_kind,
        "input_schema": _loads_json(row.get("input_schema_json"), {}),
        "output_schema": normalize_external_output_schema(
            _loads_json(row.get("output_schema_json"), {}),
            adapter_kind=adapter_kind,
        ),
        "file_policy": _loads_json(row.get("file_policy_json"), {}),
        "modes": allowed_modes,
        "cancel_guarantee": _cancel_guarantee(adapter_kind),
    }


def list_external_skills(conn: Any, ctx: ExternalAuthContext) -> dict[str, Any]:
    rows = fetch_all(
        conn,
        """
        SELECT exposure_id, tenant_id, external_skill_id, display_name, adapter_kind,
               input_schema_json, output_schema_json, file_policy_json
        FROM external_skill_exposures
        WHERE status = 'active'
          AND (tenant_id = %s OR tenant_id IS NULL)
        ORDER BY external_skill_id, CASE WHEN tenant_id = %s THEN 0 ELSE 1 END
        """,
        (ctx.tenant_id, ctx.tenant_id),
    )
    seen: set[str] = set()
    skills: list[dict[str, Any]] = []
    for row in rows:
        skill_id = str(row.get("external_skill_id") or "")
        if not skill_id or skill_id in seen:
            continue
        seen.add(skill_id)
        skills.append(_public_exposure(dict(row), ctx.allowed_modes))
    return {"skills": skills}


def _normalize_create_envelope(envelope: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
    if not isinstance(envelope, dict):
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "request body must be a JSON object")
    external_skill_id = str(envelope.get("external_skill_id") or "").strip()
    if not external_skill_id:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "external_skill_id is required")
    try:
        external_skill_id = validate_external_skill_id(external_skill_id)
    except ValueError as exc:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "external_skill_id is invalid") from exc
    input_payload = envelope.get("input")
    if input_payload is None:
        input_payload = {}
    if not isinstance(input_payload, dict):
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "input must be a JSON object")
    options = envelope.get("options") or {}
    if not isinstance(options, dict):
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "options must be a JSON object")
    return external_skill_id, dict(input_payload), dict(options)


def _validate_mode(ctx: ExternalAuthContext, options: dict[str, Any]) -> str:
    mode = str(options.get("mode") or "production").strip() or "production"
    if mode not in ctx.allowed_modes:
        raise ExternalFacadeError(403, "MODE_NOT_ALLOWED", "requested mode is not allowed")
    return mode


def _canonical_request_fingerprint(envelope: dict[str, Any], artifacts: list[dict[str, Any]]) -> str:
    payload = {
        "request": envelope,
        "files": [
            {
                "client_file_id": item.get("client_file_id"),
                "sha256": item.get("sha256"),
                "size_bytes": item.get("size_bytes"),
            }
            for item in artifacts
        ],
    }
    return hashlib.sha256(_dumps_json(payload).encode("utf-8")).hexdigest()


def _request_json_for_fingerprint(
    external_skill_id: str,
    input_payload: dict[str, Any],
    options: dict[str, Any],
    files: list[ExternalFilePayload],
) -> dict[str, Any]:
    return {
        "external_skill_id": external_skill_id,
        "input": input_payload,
        "options": options,
        "files": [
            {
                "client_file_id": item.client_file_id,
                "original_name": item.original_name,
                "content_type": item.content_type,
                "size_bytes": len(item.data),
            }
            for item in files
        ],
    }


def _fingerprint_artifacts_from_payloads(files: list[ExternalFilePayload]) -> list[dict[str, Any]]:
    return [
        {
            "client_file_id": item.client_file_id,
            "sha256": hashlib.sha256(item.data).hexdigest(),
            "size_bytes": len(item.data),
        }
        for item in files
    ]


def _fingerprint_sha(value: Any) -> str | None:
    data = _loads_json(value, {})
    if not isinstance(data, dict):
        return None
    sha = str(data.get("sha256") or "").strip()
    return sha or None


def _validate_file_policy(
    exposure: dict[str, Any],
    files: list[ExternalFilePayload],
) -> None:
    policy = _loads_json(exposure.get("file_policy_json"), {})
    if not isinstance(policy, dict):
        policy = {}
    adapter_kind = str(exposure.get("adapter_kind") or "")
    max_files = _safe_int(
        policy.get("max_files"),
        DEFAULT_GENERAL_FILE_SKILL_MAX_FILES if adapter_kind == "general_file_skill" else 0,
    )
    allowed_types = {
        str(item or "").strip().lower()
        for item in (policy.get("allowed_content_types") or [])
        if str(item or "").strip()
    }
    if adapter_kind == "general_file_skill" and not allowed_types:
        allowed_types = set(DEFAULT_GENERAL_FILE_SKILL_ALLOWED_CONTENT_TYPES)
    max_file_size = _safe_int(policy.get("max_file_size_bytes"), DEFAULT_MAX_FILE_SIZE_BYTES)
    if adapter_kind == "case_review_pdf" and not files:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "case_review_pdf requires a PDF file")
    if adapter_kind == "case_review_pdf" and len(files) != 1:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "case_review_pdf requires exactly one PDF file")
    if adapter_kind == "general_json_skill" and files:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "general_json_skill does not accept files in V0")
    if adapter_kind == CLINICAL_PRESCRIPTION_REVIEW_ADAPTER_KIND and files:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "clinical_prescription_review does not accept files")
    if adapter_kind == "general_file_skill" and not files:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "general_file_skill requires 1-5 files")
    if adapter_kind == "general_file_skill" and len(files) > DEFAULT_GENERAL_FILE_SKILL_MAX_FILES:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "general_file_skill accepts at most 5 files")
    if adapter_kind == "clinical_table_batch" and len(files) != 1:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "clinical_table_batch requires exactly one Excel/CSV file")
    if max_files and len(files) > max_files:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "too many files")
    for file_payload in files:
        content_type = file_payload.content_type.lower()
        if adapter_kind == "clinical_table_batch" and not allowed_types:
            allowed_types = set(TABLE_BATCH_ALLOWED_CONTENT_TYPES)
        if allowed_types and content_type not in allowed_types:
            raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "file content type is not allowed")
        if max_file_size and len(file_payload.data) > max_file_size:
            raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "file is too large")
        if adapter_kind in PDF_ONLY_ADAPTER_KINDS and not file_payload.data.startswith(b"%PDF"):
            raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "PDF magic bytes are invalid")


def _validate_input_policy(exposure: dict[str, Any], input_payload: dict[str, Any]) -> None:
    adapter_kind = str(exposure.get("adapter_kind") or "")
    if adapter_kind != CLINICAL_PRESCRIPTION_REVIEW_ADAPTER_KIND:
        return
    errors = validate_prescription_review_input(input_payload)
    if errors:
        first = errors[0]
        raise ExternalFacadeError(
            400,
            str(first.get("code") or "INVALID_JSON_SCHEMA"),
            str(first.get("message") or "input.records is invalid"),
        )


def _enforce_global_active_run_cap(conn: Any) -> None:
    settings = get_settings()
    limit = int(getattr(settings, "external_facade_global_active_run_limit", 0) or 0)
    if limit <= 0:
        return
    freshness_minutes = int(getattr(settings, "external_facade_active_freshness_minutes", 30) or 30)
    row = fetch_one(
        conn,
        """
        SELECT COUNT(*) AS active_count
        FROM external_skill_runs
        WHERE status IN ('accepted', 'running')
          AND COALESCE(worker_heartbeat_at, started_at, created_at)::timestamptz
              > now() - (%s * interval '1 minute')
        """,
        (freshness_minutes,),
    )
    active_count = int((row or {}).get("active_count") or 0)
    if active_count >= limit:
        raise ExternalFacadeError(
            429,
            "EXTERNAL_CAPACITY_EXCEEDED",
            "External run capacity is temporarily full. Retry later.",
        )


def _external_artifact_root() -> Path:
    root = Path(get_settings().external_artifact_root).resolve(strict=False)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _resolve_artifact_path(root: Path, storage_key: str) -> Path:
    try:
        normalized = build_storage_key(storage_key)
    except StorageKeyError as exc:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "artifact path is invalid") from exc
    resolved = (root / normalized).resolve(strict=False)
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "artifact path escapes storage root") from exc
    return resolved


def _write_artifact_file(root: Path, storage_key: str, data: bytes) -> Path:
    path = _resolve_artifact_path(root, storage_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    part_path = path.with_name(f"{path.name}.part")
    part_path.write_bytes(data)
    os.replace(part_path, path)
    return path


def _delete_storage_keys(storage_keys: list[str]) -> None:
    root = _external_artifact_root()
    for storage_key in storage_keys:
        try:
            path = _resolve_artifact_path(root, storage_key)
            part_path = path.with_name(f"{path.name}.part")
            if path.exists():
                path.unlink()
            if part_path.exists():
                part_path.unlink()
        except Exception:
            logger.warning("failed to cleanup external artifact %s", storage_key, exc_info=True)


def _stage_artifacts(
    conn: Any,
    *,
    tenant_id: str,
    external_run_id: str,
    files: list[ExternalFilePayload],
) -> list[dict[str, Any]]:
    root = _external_artifact_root()
    artifacts: list[dict[str, Any]] = []
    written_keys: list[str] = []
    try:
        for file_payload in files:
            artifact_id = str(uuid.uuid4())
            storage_key = build_storage_key("runs", tenant_id, external_run_id, artifact_id)
            _write_artifact_file(root, storage_key, file_payload.data)
            written_keys.append(storage_key)
            sha256 = hashlib.sha256(file_payload.data).hexdigest()
            artifacts.append(
                {
                    "artifact_id": artifact_id,
                    "external_run_id": external_run_id,
                    "tenant_id": tenant_id,
                    "client_file_id": file_payload.client_file_id,
                    "original_name": file_payload.original_name,
                    "storage_key": storage_key,
                    "content_type": file_payload.content_type,
                    "sha256": sha256,
                    "size_bytes": len(file_payload.data),
                }
            )
        for artifact in artifacts:
            execute(
                conn,
                """
                INSERT INTO external_run_artifacts(
                    artifact_id, external_run_id, tenant_id, client_file_id,
                    original_name, storage_key, content_type, sha256, size_bytes, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    artifact["artifact_id"],
                    artifact["external_run_id"],
                    artifact["tenant_id"],
                    artifact["client_file_id"],
                    artifact["original_name"],
                    artifact["storage_key"],
                    artifact["content_type"],
                    artifact["sha256"],
                    artifact["size_bytes"],
                    _utcnow(),
                ),
            )
    except Exception:
        _delete_storage_keys(written_keys)
        raise
    return artifacts


def _idempotent_replay_response(row: dict[str, Any], *, mismatch: bool = False) -> dict[str, Any]:
    """Return the original create-time response; callers GET the run for current state."""
    response = _loads_json(row.get("response_json"), {})
    if not isinstance(response, dict):
        response = {}
    response["idempotent_replay"] = True
    if mismatch:
        response["_idempotency_mismatch"] = True
    return response


def create_external_run(
    conn: Any,
    ctx: ExternalAuthContext,
    *,
    idempotency_key: str,
    envelope: dict[str, Any],
    files: list[ExternalFilePayload] | None = None,
) -> dict[str, Any]:
    idem_key = str(idempotency_key or "").strip()
    if not idem_key:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "Idempotency-Key header is required")
    if len(idem_key) > 200:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "Idempotency-Key is too long")

    external_skill_id, input_payload, options = _normalize_create_envelope(envelope)
    file_payloads = list(files or [])
    request_json = _request_json_for_fingerprint(external_skill_id, input_payload, options, file_payloads)
    current_fingerprint = _canonical_request_fingerprint(
        request_json,
        _fingerprint_artifacts_from_payloads(file_payloads),
    )
    execute(
        conn,
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        (f"external_idem:{ctx.api_key_id}:{idem_key}",),
    )
    existing = fetch_one(
        conn,
        """
        SELECT external_skill_id, response_json, first_request_fingerprint_json
        FROM external_idempotency_keys
        WHERE api_key_id = %s AND idempotency_key = %s
        """,
        (ctx.api_key_id, idem_key),
    )
    if existing:
        if str(existing.get("external_skill_id") or "") != external_skill_id:
            raise ExternalFacadeError(409, "CONFLICT_SKILL_MISMATCH", "Idempotency-Key was used for another skill")
        mismatch = (
            _fingerprint_sha(existing.get("first_request_fingerprint_json")) is not None
            and _fingerprint_sha(existing.get("first_request_fingerprint_json")) != current_fingerprint
        )
        if mismatch:
            execute(
                conn,
                """
                UPDATE external_idempotency_keys
                SET replay_warning_json = %s
                WHERE api_key_id = %s AND idempotency_key = %s
                """,
                (
                    _dumps_json(
                        {
                            "code": "IDEMPOTENCY_REPLAY_BODY_MISMATCH",
                            "message": "Replay body differs from the first request; returning the first response.",
                            "observed_request_fingerprint": {"sha256": current_fingerprint},
                            "recorded_at": _utcnow(),
                        }
                    ),
                    ctx.api_key_id,
                    idem_key,
                ),
            )
        return _idempotent_replay_response(existing, mismatch=mismatch)

    exposure = _load_exposure(conn, ctx, external_skill_id)
    mode = _validate_mode(ctx, options)
    _validate_file_policy(exposure, file_payloads)
    _validate_input_policy(exposure, input_payload)
    _enforce_global_active_run_cap(conn)

    external_run_id = str(uuid.uuid4())
    now = _utcnow()
    storage_keys: list[str] = []
    try:
        execute(
            conn,
            """
            INSERT INTO external_skill_runs(
                external_run_id, tenant_id, api_key_id, exposure_id, external_skill_id,
                mode, status, idempotency_key, facade_user_id, request_json,
                request_fingerprint_json, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, 'accepted', %s, %s, %s, %s, %s)
            """,
            (
                external_run_id,
                ctx.tenant_id,
                ctx.api_key_id,
                exposure["exposure_id"],
                external_skill_id,
                mode,
                idem_key,
                facade_user_id_for_tenant(ctx.tenant_id),
                _dumps_json(request_json),
                "{}",  # replaced after artifact hashes are known
                now,
            ),
        )
        artifacts = _stage_artifacts(
            conn,
            tenant_id=ctx.tenant_id,
            external_run_id=external_run_id,
            files=file_payloads,
        )
        storage_keys = [str(item["storage_key"]) for item in artifacts]
        # Audit-only in V0; replay remains key-only and does not compare body hashes.
        fingerprint = {"sha256": _canonical_request_fingerprint(request_json, artifacts)}
        execute(
            conn,
            "UPDATE external_skill_runs SET request_fingerprint_json = %s WHERE external_run_id = %s",
            (_dumps_json(fingerprint), external_run_id),
        )
        response = {
            "external_run_id": external_run_id,
            "external_skill_id": external_skill_id,
            "status": "accepted",
            "idempotent_replay": False,
            "created_at": now,
        }
        execute(
            conn,
            """
            INSERT INTO external_idempotency_keys(
                api_key_id, idempotency_key, tenant_id, external_skill_id,
                external_run_id, response_json, first_request_fingerprint_json, created_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                ctx.api_key_id,
                idem_key,
                ctx.tenant_id,
                external_skill_id,
                external_run_id,
                _dumps_json(response),
                _dumps_json(fingerprint),
                now,
            ),
        )
        return response
    except Exception:
        if storage_keys:
            _delete_storage_keys(storage_keys)
        raise


def _validate_run_id(external_run_id: str) -> str:
    try:
        return str(uuid.UUID(str(external_run_id or "")))
    except (ValueError, TypeError, AttributeError) as exc:
        raise ExternalFacadeError(400, "REQUEST_VALIDATION_FAILED", "external_run_id must be a UUID") from exc


def _load_run(conn: Any, ctx: ExternalAuthContext, external_run_id: str) -> dict[str, Any]:
    run_id = _validate_run_id(external_run_id)
    row = fetch_one(
        conn,
        """
        SELECT r.external_run_id, r.tenant_id, r.external_skill_id, r.status,
               r.request_json, r.result_json, r.error_json, r.created_at, r.started_at, r.completed_at,
               r.cancel_requested_at, r.mode, e.adapter_kind, e.output_schema_json
        FROM external_skill_runs r
        JOIN external_skill_exposures e ON e.exposure_id = r.exposure_id
        WHERE r.external_run_id = %s AND r.tenant_id = %s
        """,
        (run_id, ctx.tenant_id),
    )
    if not row:
        raise ExternalFacadeError(404, "RUN_NOT_FOUND", "external run not found")
    return dict(row)


def project_external_run(row: dict[str, Any]) -> dict[str, Any]:
    adapter_kind = str(row.get("adapter_kind") or "")
    result = _loads_json(row.get("result_json"), None)
    error = _loads_json(row.get("error_json"), None)
    if adapter_kind == CLINICAL_PRESCRIPTION_REVIEW_ADAPTER_KIND:
        if result is None:
            result = status_result_for_run_row(row)
        if error is not None:
            error = public_error_for_prescription_review(row) or error
    result = normalize_chart_qc_0519_external_result(result)
    try:
        result = wrap_external_result_if_requested(result, row.get("output_schema_json"))
    except ValueError as exc:
        logger.exception("External facade result envelope projection failed", extra={"external_run_id": row.get("external_run_id")})
        result = None
        error = error or {
            "code": "RESULT_ENVELOPE_INVALID_RESULT",
            "message": str(exc) or "external result envelope projection failed",
        }
    return {
        "external_run_id": row.get("external_run_id"),
        "external_skill_id": row.get("external_skill_id"),
        "status": row.get("status"),
        "result": result,
        "error": error,
        "cancel_guarantee": _cancel_guarantee(adapter_kind),
        "created_at": row.get("created_at"),
        "started_at": row.get("started_at"),
        "completed_at": row.get("completed_at"),
    }


def get_external_run(conn: Any, ctx: ExternalAuthContext, external_run_id: str) -> dict[str, Any]:
    return project_external_run(_load_run(conn, ctx, external_run_id))


def cancel_external_run(conn: Any, ctx: ExternalAuthContext, external_run_id: str) -> dict[str, Any]:
    row = _load_run(conn, ctx, external_run_id)
    status = str(row.get("status") or "")
    now = _utcnow()
    if status == "accepted":
        updated = fetch_one(
            conn,
            """
            UPDATE external_skill_runs
            SET status = 'cancelled',
                cancel_requested_at = %s,
                completed_at = %s
            WHERE external_run_id = %s
              AND tenant_id = %s
              AND status = 'accepted'
            RETURNING status, cancel_requested_at, completed_at
            """,
            (now, now, row["external_run_id"], ctx.tenant_id),
        )
        if updated:
            row.update(updated)
            status = str(row.get("status") or "")
        else:
            row = _load_run(conn, ctx, external_run_id)
            status = str(row.get("status") or "")
    # Intentionally a second if, not elif: accepted CAS may miss and reload a running row.
    if status not in TERMINAL_STATUSES and status != "accepted":
        execute(
            conn,
            """
            UPDATE external_skill_runs
            SET cancel_requested_at = COALESCE(cancel_requested_at, %s)
            WHERE external_run_id = %s AND tenant_id = %s
            """,
            (now, row["external_run_id"], ctx.tenant_id),
        )
        row["cancel_requested_at"] = row.get("cancel_requested_at") or now
        try:
            from app.external.worker import request_adapter_cancel

            if request_adapter_cancel(conn, str(row["external_run_id"])):
                row = _load_run(conn, ctx, external_run_id)
        except Exception:
            logger.exception(
                "External facade adapter cancel failed",
                extra={"external_run_id": row.get("external_run_id")},
            )
    return project_external_run(row)
