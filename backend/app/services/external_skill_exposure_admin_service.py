from __future__ import annotations

import json
import uuid
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.external.record_findings_projection import validate_prescription_review_input
from app.external.projection import (
    EXTERNAL_RESULT_ENVELOPE_VERSION,
    external_output_schema_for_result_shape,
    normalize_external_output_schema,
)
from app.services.external_skill_exposure_readiness_service import resolve_external_exposure_readiness
from app.services.external_skill_facade_admin_service import (
    facade_user_id_for_tenant,
    generate_external_api_key,
    validate_facade_user,
    validate_external_skill_id,
    validate_runtime_options_no_internal_keys,
)
from app.services.general_task_service import EXTERNAL_GENERAL_SKILL_OPTION_DENYLIST


DEFAULT_ALLOWED_MODES = ["production", "sandbox"]
MUTABLE_EXPOSURE_STATUSES = {"active", "suspended", "archived"}
ADMIN_VALIDATE_ALLOWED_MODES = {"production", "sandbox"}
ADMIN_VALIDATE_PUBLIC_OPTION_FIELDS = {"mode", "client_reference_id"}
ADMIN_VALIDATE_FORBIDDEN_REQUEST_FIELDS = (
    EXTERNAL_GENERAL_SKILL_OPTION_DENYLIST - ADMIN_VALIDATE_PUBLIC_OPTION_FIELDS
)
SETUP_RESOLVABLE_BLOCKERS = frozenset({"CASE_REVIEW_KB_ALLOWLIST_REQUIRED"})
_CLINICAL_REVIEW_ADAPTERS = {"case_review_pdf", "clinical_table_batch", "clinical_prescription_review"}


class ExternalExposureAdminError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


def list_admin_exposures(
    conn: Any,
    *,
    tenant_id: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    clauses = ["1 = 1"]
    params: list[Any] = []
    if tenant_id:
        clauses.append("e.tenant_id = %s")
        params.append(str(tenant_id).strip())
    if status:
        clauses.append("e.status = %s")
        params.append(str(status).strip())
    rows = fetch_all(
        conn,
        f"""
        SELECT e.exposure_id, e.tenant_id, t.tenant_name, e.external_skill_id,
               e.display_name, e.skill_id, s.skill_name, e.skill_version_id,
               sv.version_label, e.adapter_kind, e.status, e.file_policy_json,
               e.input_schema_json, e.output_schema_json, e.runtime_options_json,
               e.created_by, e.created_at, e.updated_at,
               (
                   SELECT k.key_prefix
                   FROM external_api_keys k
                   WHERE k.tenant_id = e.tenant_id
                     AND k.status = 'active'
                   ORDER BY k.created_at DESC
                   LIMIT 1
               ) AS active_key_prefix
        FROM external_skill_exposures e
        LEFT JOIN external_tenants t ON t.tenant_id = e.tenant_id
        LEFT JOIN skills s ON s.skill_id = e.skill_id
        LEFT JOIN skill_versions sv ON sv.skill_version_id = e.skill_version_id
        WHERE {" AND ".join(clauses)}
        ORDER BY e.updated_at DESC, e.external_skill_id ASC
        """,
        tuple(params),
    )
    return {"exposures": [_project_exposure(row) for row in rows]}


def get_admin_exposure(conn: Any, exposure_id: str) -> dict[str, Any]:
    return {"exposure": _project_exposure(_load_exposure(conn, exposure_id))}


def create_admin_exposure(
    conn: Any,
    payload: dict[str, Any],
    *,
    actor_user_id: str,
) -> dict[str, Any]:
    _reject_adapter_override(payload)
    tenant_id = _optional_string(payload.get("tenant_id"))
    if tenant_id:
        _require_active_tenant(conn, tenant_id)
    skill_id = _required_string(payload.get("skill_id"), "skill_id")
    skill_version_id = _required_string(payload.get("skill_version_id"), "skill_version_id")
    external_skill_id = _validate_external_skill_id(payload.get("external_skill_id"))
    display_name = _required_string(payload.get("display_name"), "display_name")
    result_envelope_version = _optional_result_envelope_version(payload.get("result_envelope_version"))
    raw_runtime_options = validate_runtime_options_no_internal_keys(payload.get("runtime_options") or {})

    readiness = resolve_external_exposure_readiness(
        conn,
        skill_id=skill_id,
        skill_version_id=skill_version_id,
        tenant_id=tenant_id,
    )
    readiness = _readiness_for_requested_external_skill_id(readiness, external_skill_id)
    interface = readiness.get("interface") or {}
    adapter_kind = str(interface.get("adapter_kind") or "")
    _require_readiness_creatable(readiness, adapter_kind=adapter_kind, runtime_options=raw_runtime_options)
    runtime_options = _validated_runtime_options_for_adapter(
        conn,
        adapter_kind=adapter_kind,
        tenant_id=tenant_id,
        skill_id=skill_id,
        runtime_options=raw_runtime_options,
        readiness=readiness,
    )
    existing_exposure = _load_external_skill_collision(
        conn,
        tenant_id=tenant_id,
        external_skill_id=external_skill_id,
    )
    if existing_exposure and str(existing_exposure.get("status") or "") != "archived":
        _raise_external_skill_collision(existing_exposure)
    file_policy = _tightened_file_policy(readiness, payload.get("file_policy") or None)
    now = utc_now_iso()
    input_schema = {
        "schema_version": "external-input/v1",
        "interface": interface,
        "contract": readiness.get("contract"),
    }
    contract = readiness.get("contract") if isinstance(readiness.get("contract"), dict) else {}
    output_schema = external_output_schema_for_result_shape(
        contract.get("result_shape"),
        adapter_kind=adapter_kind,
        result_artifact_path=contract.get("result_artifact_path"),
        result_schema_version=contract.get("result_schema_version"),
        result_envelope_version=result_envelope_version,
    )
    if existing_exposure:
        exposure_id = str(existing_exposure["exposure_id"])
        row = fetch_one(
            conn,
            """
            UPDATE external_skill_exposures
               SET display_name = %s,
                   skill_id = %s,
                   skill_version_id = %s,
                   adapter_kind = %s,
                   status = 'active',
                   input_schema_json = %s,
                   output_schema_json = %s,
                   file_policy_json = %s,
                   runtime_options_json = %s,
                   updated_at = %s
             WHERE exposure_id = %s
             RETURNING exposure_id, tenant_id, external_skill_id, display_name,
                       skill_id, skill_version_id, adapter_kind, status,
                       input_schema_json, output_schema_json, file_policy_json,
                       runtime_options_json, created_by, created_at, updated_at
            """,
            (
                display_name,
                skill_id,
                skill_version_id,
                adapter_kind,
                _dumps_json(input_schema),
                _dumps_json(output_schema),
                _dumps_json(file_policy),
                _dumps_json(runtime_options),
                now,
                exposure_id,
            ),
        )
    else:
        exposure_id = str(uuid.uuid4())
        row = fetch_one(
            conn,
            """
            INSERT INTO external_skill_exposures(
                exposure_id, tenant_id, external_skill_id, display_name, skill_id,
                skill_version_id, adapter_kind, status, input_schema_json,
                output_schema_json, file_policy_json, runtime_options_json,
                created_by, created_at, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'active', %s, %s, %s, %s, %s, %s, %s)
            RETURNING exposure_id, tenant_id, external_skill_id, display_name,
                      skill_id, skill_version_id, adapter_kind, status,
                      input_schema_json, output_schema_json, file_policy_json,
                      runtime_options_json, created_by, created_at, updated_at
            """,
            (
                exposure_id,
                tenant_id,
                external_skill_id,
                display_name,
                skill_id,
                skill_version_id,
                adapter_kind,
                _dumps_json(input_schema),
                _dumps_json(output_schema),
                _dumps_json(file_policy),
                _dumps_json(runtime_options),
                actor_user_id,
                now,
                now,
            ),
        )
    response: dict[str, Any] = {"exposure": _project_exposure(row or {"exposure_id": exposure_id})}
    if tenant_id:
        response["api_key"] = _get_or_create_tenant_key(
            conn,
            tenant_id=tenant_id,
            display_name=f"{external_skill_id} API key",
        )
    return response


def update_admin_exposure(
    conn: Any,
    exposure_id: str,
    payload: dict[str, Any],
    *,
    actor_user_id: str,
) -> dict[str, Any]:
    _reject_adapter_override(payload)
    immutable = {"tenant_id", "skill_id", "skill_version_id", "external_skill_id"}
    attempted = sorted(key for key in immutable if key in payload)
    if attempted:
        raise ExternalExposureAdminError(
            400,
            "EXPOSURE_VERSION_PIN_IMMUTABLE",
            "Exposure tenant, skill, version, and external_skill_id are immutable in V0.",
            details={"fields": attempted},
        )
    existing = _load_exposure(conn, exposure_id)
    updates: list[str] = []
    params: list[Any] = []
    if "display_name" in payload:
        updates.append("display_name = %s")
        params.append(_required_string(payload.get("display_name"), "display_name"))
    if "status" in payload:
        status = _required_string(payload.get("status"), "status")
        if status not in MUTABLE_EXPOSURE_STATUSES:
            raise ExternalExposureAdminError(400, "INVALID_EXPOSURE_STATUS", "Exposure status is invalid.")
        updates.append("status = %s")
        params.append(status)
    if "file_policy" in payload:
        readiness = resolve_external_exposure_readiness(
            conn,
            skill_id=str(existing["skill_id"]),
            skill_version_id=str(existing["skill_version_id"]),
            tenant_id=_optional_string(existing.get("tenant_id")),
        )
        _require_readiness_creatable(
            readiness,
            adapter_kind=str(existing.get("adapter_kind") or ""),
            runtime_options=_loads_json(existing.get("runtime_options_json"), {}),
        )
        file_policy = _tightened_file_policy(readiness, payload.get("file_policy") or None)
        updates.append("file_policy_json = %s")
        params.append(_dumps_json(file_policy))
    if "runtime_options" in payload:
        raw_runtime_options = validate_runtime_options_no_internal_keys(payload.get("runtime_options") or {})
        readiness = resolve_external_exposure_readiness(
            conn,
            skill_id=str(existing["skill_id"]),
            skill_version_id=str(existing["skill_version_id"]),
            tenant_id=_optional_string(existing.get("tenant_id")),
        )
        runtime_options = _validated_runtime_options_for_adapter(
            conn,
            adapter_kind=str(existing.get("adapter_kind") or ""),
            tenant_id=_optional_string(existing.get("tenant_id")),
            skill_id=str(existing.get("skill_id") or ""),
            runtime_options=raw_runtime_options,
            readiness=readiness,
        )
        updates.append("runtime_options_json = %s")
        params.append(_dumps_json(runtime_options))
    if not updates:
        return {"exposure": _project_exposure(existing)}
    updates.append("updated_at = %s")
    params.append(utc_now_iso())
    params.append(exposure_id)
    row = fetch_one(
        conn,
        f"""
        UPDATE external_skill_exposures
        SET {", ".join(updates)}
        WHERE exposure_id = %s
        RETURNING exposure_id, tenant_id, external_skill_id, display_name,
                  skill_id, skill_version_id, adapter_kind, status,
                  input_schema_json, output_schema_json, file_policy_json,
                  runtime_options_json, created_by, created_at, updated_at
        """,
        tuple(params),
    )
    if not row:
        raise ExternalExposureAdminError(404, "EXPOSURE_NOT_FOUND", "external exposure not found")
    return {"exposure": _project_exposure(row)}


def rotate_admin_exposure_key(
    conn: Any,
    exposure_id: str,
    *,
    actor_user_id: str,
) -> dict[str, Any]:
    row = _load_exposure(conn, exposure_id)
    tenant_id = _optional_string(row.get("tenant_id"))
    if not tenant_id:
        raise ExternalExposureAdminError(
            400,
            "TENANT_KEY_NOT_AVAILABLE",
            "Global exposures do not own a tenant API key.",
        )
    now = utc_now_iso()
    execute(
        conn,
        """
        UPDATE external_api_keys
        SET status = 'revoked', revoked_at = %s
        WHERE tenant_id = %s AND status = 'active'
        """,
        (now, tenant_id),
    )
    key = _create_tenant_key(
        conn,
        tenant_id=tenant_id,
        display_name=f"{row.get('external_skill_id')} rotated by {actor_user_id}",
    )
    return {"exposure": _project_exposure(row), "api_key": key}


def validate_admin_exposure_request(
    conn: Any,
    exposure_id: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    exposure = _load_exposure(conn, exposure_id)
    readiness = resolve_external_exposure_readiness(
        conn,
        skill_id=str(exposure["skill_id"]),
        skill_version_id=str(exposure["skill_version_id"]),
        tenant_id=_optional_string(exposure.get("tenant_id")),
    )
    readiness = _readiness_for_existing_exposure(conn, readiness, exposure)
    errors: list[dict[str, str]] = []
    exposure_runtime_options = _loads_json(exposure.get("runtime_options_json"), {})
    readiness_accepted = False
    try:
        _require_readiness_creatable(
            readiness,
            adapter_kind=str(exposure.get("adapter_kind") or ""),
            runtime_options=exposure_runtime_options if isinstance(exposure_runtime_options, dict) else {},
        )
        readiness_accepted = True
    except ExternalExposureAdminError:
        readiness_accepted = False
    if not readiness_accepted:
        errors.append(
            {
                "code": "EXPOSURE_NOT_READY",
                "message": "The pinned skill version is not ready for this exposure.",
            }
        )
        errors.extend(readiness.get("blockers") or [])
    idempotency_key = str(payload.get("idempotency_key") or "").strip()
    if not idempotency_key:
        errors.append({"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key is required."})
    elif len(idempotency_key) > 200:
        errors.append({"code": "IDEMPOTENCY_KEY_TOO_LONG", "message": "Idempotency-Key is too long."})

    request_payload = payload.get("request") or {}
    if not isinstance(request_payload, dict):
        errors.append({"code": "REQUEST_BODY_INVALID", "message": "request must be a JSON object."})
        request_payload = {}
    request_skill_id = str(request_payload.get("external_skill_id") or "").strip()
    if request_skill_id != str(exposure.get("external_skill_id") or ""):
        errors.append(
            {
                "code": "EXTERNAL_SKILL_ID_MISMATCH",
                "message": "request.external_skill_id must match the exposure.",
            }
        )
    input_payload = request_payload.get("input") if isinstance(request_payload, dict) else None
    if input_payload is not None and not isinstance(input_payload, dict):
        errors.append({"code": "INPUT_INVALID", "message": "request.input must be a JSON object."})
    elif isinstance(input_payload, dict):
        _append_forbidden_request_field_errors(errors, "request.input", input_payload)
        if str(exposure.get("adapter_kind") or "") == "clinical_prescription_review":
            errors.extend(validate_prescription_review_input(input_payload))
    options = request_payload.get("options") if isinstance(request_payload, dict) else None
    if options is not None and not isinstance(options, dict):
        errors.append({"code": "OPTIONS_INVALID", "message": "request.options must be a JSON object."})
        options = {}
    elif isinstance(options, dict):
        _append_forbidden_request_field_errors(errors, "request.options", options)
    mode = str((options or {}).get("mode") or "production").strip() or "production"
    if mode not in ADMIN_VALIDATE_ALLOWED_MODES:
        errors.append({"code": "MODE_NOT_ALLOWED", "message": "request.options.mode is not allowed."})

    files = payload.get("files") or []
    if not isinstance(files, list):
        errors.append({"code": "FILES_INVALID", "message": "files must be a list."})
        files = []
    errors.extend(_validate_file_descriptors(exposure, files))

    return {
        "valid": not errors,
        "errors": errors,
        "exposure_id": exposure.get("exposure_id"),
        "external_skill_id": exposure.get("external_skill_id"),
        "checks": {
            "idempotency_key": bool(idempotency_key),
            "file_count": len(files),
            "readiness_status": readiness.get("status"),
        },
    }


def _load_exposure(conn: Any, exposure_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        """
        SELECT e.exposure_id, e.tenant_id, t.tenant_name, e.external_skill_id,
               e.display_name, e.skill_id, s.skill_name, e.skill_version_id,
               sv.version_label, e.adapter_kind, e.status, e.input_schema_json,
               e.output_schema_json, e.file_policy_json, e.runtime_options_json,
               e.created_by, e.created_at, e.updated_at,
               (
                   SELECT k.key_prefix
                   FROM external_api_keys k
                   WHERE k.tenant_id = e.tenant_id
                     AND k.status = 'active'
                   ORDER BY k.created_at DESC
                   LIMIT 1
               ) AS active_key_prefix
        FROM external_skill_exposures e
        LEFT JOIN external_tenants t ON t.tenant_id = e.tenant_id
        LEFT JOIN skills s ON s.skill_id = e.skill_id
        LEFT JOIN skill_versions sv ON sv.skill_version_id = e.skill_version_id
        WHERE e.exposure_id = %s
        LIMIT 1
        """,
        (exposure_id,),
    )
    if not row:
        raise ExternalExposureAdminError(404, "EXPOSURE_NOT_FOUND", "external exposure not found")
    return dict(row)


def _project_exposure(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "exposure_id": row.get("exposure_id"),
        "tenant_id": row.get("tenant_id"),
        "tenant_name": row.get("tenant_name"),
        "external_skill_id": row.get("external_skill_id"),
        "display_name": row.get("display_name"),
        "skill_id": row.get("skill_id"),
        "skill_name": row.get("skill_name"),
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "adapter_kind": row.get("adapter_kind"),
        "status": row.get("status"),
        "input_schema": _loads_json(row.get("input_schema_json"), {}),
        "output_schema": normalize_external_output_schema(
            _loads_json(row.get("output_schema_json"), {}),
            adapter_kind=str(row.get("adapter_kind") or ""),
        ),
        "file_policy": _loads_json(row.get("file_policy_json"), {}),
        "runtime_options": _loads_json(row.get("runtime_options_json"), {}),
        "active_key_prefix": row.get("active_key_prefix"),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _require_active_tenant(conn: Any, tenant_id: str) -> dict[str, Any]:
    row = fetch_one(
        conn,
        "SELECT tenant_id, tenant_name, status FROM external_tenants WHERE tenant_id = %s",
        (tenant_id,),
    )
    if not row:
        raise ExternalExposureAdminError(404, "TENANT_NOT_FOUND", "external tenant not found")
    if str(row.get("status") or "") != "active":
        raise ExternalExposureAdminError(409, "TENANT_NOT_ACTIVE", "external tenant is not active")
    return dict(row)


def _readiness_for_requested_external_skill_id(readiness: dict[str, Any], external_skill_id: str) -> dict[str, Any]:
    suggested_external_skill_id = str(readiness.get("suggested_external_skill_id") or "").strip()
    if not suggested_external_skill_id or external_skill_id == suggested_external_skill_id:
        return readiness

    return _readiness_without_blocker(readiness, "EXTERNAL_SKILL_ID_ALREADY_EXPOSED")


def _readiness_for_existing_exposure(
    conn: Any,
    readiness: dict[str, Any],
    exposure: dict[str, Any],
) -> dict[str, Any]:
    blocker_codes = {
        str((blocker or {}).get("code") or "").strip()
        for blocker in (readiness.get("blockers") or [])
        if isinstance(blocker, dict)
    }
    if "EXTERNAL_SKILL_ID_ALREADY_EXPOSED" not in blocker_codes:
        return readiness
    external_skill_id = str(exposure.get("external_skill_id") or "").strip()
    if not external_skill_id:
        return readiness
    collision = _load_external_skill_collision(
        conn,
        tenant_id=_optional_string(exposure.get("tenant_id")),
        external_skill_id=external_skill_id,
    )
    if str((collision or {}).get("exposure_id") or "") != str(exposure.get("exposure_id") or ""):
        return readiness
    return _readiness_without_blocker(readiness, "EXTERNAL_SKILL_ID_ALREADY_EXPOSED")


def _readiness_without_blocker(readiness: dict[str, Any], blocker_code: str) -> dict[str, Any]:
    blockers = [
        blocker
        for blocker in (readiness.get("blockers") or [])
        if str((blocker or {}).get("code") or "").strip() != blocker_code
    ]
    if len(blockers) == len(readiness.get("blockers") or []):
        return readiness

    normalized = dict(readiness)
    normalized["blockers"] = blockers
    blocker_codes = {
        str((blocker or {}).get("code") or "").strip()
        for blocker in blockers
        if isinstance(blocker, dict)
    }
    # The creatability gate uses status as a fast path when all blockers have been cleared.
    if not blockers:
        normalized["status"] = "ready"
    elif blocker_codes.issubset(SETUP_RESOLVABLE_BLOCKERS):
        normalized["status"] = "setup_required"
    return normalized


def _load_external_skill_collision(conn: Any, *, tenant_id: str | None, external_skill_id: str) -> dict[str, Any] | None:
    if tenant_id:
        row = fetch_one(
            conn,
            """
            SELECT exposure_id, status
            FROM external_skill_exposures
            WHERE tenant_id = %s
              AND external_skill_id = %s
            LIMIT 1
            """,
            (tenant_id, external_skill_id),
        )
    else:
        row = fetch_one(
            conn,
            """
            SELECT exposure_id, status
            FROM external_skill_exposures
            WHERE tenant_id IS NULL
              AND external_skill_id = %s
            LIMIT 1
            """,
            (external_skill_id,),
        )
    return dict(row) if row else None


def _raise_external_skill_collision(existing: dict[str, Any]) -> None:
    raise ExternalExposureAdminError(
        409,
        "EXTERNAL_SKILL_ID_COLLISION",
        "An exposure already uses this external_skill_id for the tenant.",
        details={
            "exposure_id": existing.get("exposure_id"),
            "status": existing.get("status"),
        },
    )


def _create_tenant_key(conn: Any, *, tenant_id: str, display_name: str) -> dict[str, Any]:
    plain_key, key_prefix, key_hash = generate_external_api_key()
    now = utc_now_iso()
    api_key_id = str(uuid.uuid4())
    fetch_one(
        conn,
        """
        INSERT INTO external_api_keys(
            api_key_id, tenant_id, key_prefix, key_hash, display_name,
            status, allowed_modes_json, scopes_json, created_at
        )
        VALUES (%s, %s, %s, %s, %s, 'active', %s, %s, %s)
        RETURNING api_key_id
        """,
        (
            api_key_id,
            tenant_id,
            key_prefix,
            key_hash,
            display_name,
            _dumps_json(DEFAULT_ALLOWED_MODES),
            _dumps_json(["runs:create", "runs:read", "runs:cancel"]),
            now,
        ),
    )
    return {
        "api_key_id": api_key_id,
        "key_prefix": key_prefix,
        "plain_key": plain_key,
        "display_once": True,
    }


def _get_or_create_tenant_key(conn: Any, *, tenant_id: str, display_name: str) -> dict[str, Any]:
    existing = _get_active_tenant_key(conn, tenant_id=tenant_id)
    if existing:
        return {
            "api_key_id": existing.get("api_key_id"),
            "key_prefix": existing.get("key_prefix"),
            "display_once": False,
            "reuse_existing": True,
            "message": "Tenant already has an active API key; rotate the tenant key to display a new plain key.",
        }
    return _create_tenant_key(conn, tenant_id=tenant_id, display_name=display_name)


def _get_active_tenant_key(conn: Any, *, tenant_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT api_key_id, key_prefix
        FROM external_api_keys
        WHERE tenant_id = %s
          AND status = 'active'
        ORDER BY created_at DESC
        LIMIT 1
        """,
        (tenant_id,),
    )
    return dict(row) if row else None


def _require_readiness_creatable(
    readiness: dict[str, Any],
    *,
    adapter_kind: str,
    runtime_options: dict[str, Any],
) -> None:
    if readiness.get("status") == "ready":
        return
    blocker_codes = {
        str(item.get("code") or "").strip()
        for item in (readiness.get("blockers") or [])
        if isinstance(item, dict)
    }
    if (
        adapter_kind in _CLINICAL_REVIEW_ADAPTERS
        and blocker_codes
        and blocker_codes.issubset(SETUP_RESOLVABLE_BLOCKERS)
        and _normalize_string_list(runtime_options.get("kb_doc_ids"))
    ):
        return
    raise ExternalExposureAdminError(
        409,
        "EXPOSURE_NOT_READY",
        "The selected skill version cannot be exposed yet.",
        details={
            "status": readiness.get("status"),
            "blockers": readiness.get("blockers") or [],
        },
    )


def _validated_runtime_options_for_adapter(
    conn: Any,
    *,
    adapter_kind: str,
    tenant_id: str | None,
    skill_id: str,
    runtime_options: dict[str, Any],
    readiness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if adapter_kind not in _CLINICAL_REVIEW_ADAPTERS:
        return runtime_options
    return _validate_case_review_runtime_options(
        conn,
        adapter_kind=adapter_kind,
        tenant_id=tenant_id,
        skill_id=skill_id,
        runtime_options=runtime_options,
        kb_docs_required=_readiness_requires_kb_docs(readiness),
    )


def _validate_case_review_runtime_options(
    conn: Any,
    *,
    tenant_id: str | None,
    skill_id: str,
    runtime_options: dict[str, Any],
    adapter_kind: str = "case_review_pdf",
    kb_docs_required: bool = True,
) -> dict[str, Any]:
    adapter_label = adapter_kind or "case_review_pdf"
    if not tenant_id:
        raise ExternalExposureAdminError(
            400,
            "TENANT_ID_REQUIRED",
            f"{adapter_label} exposures require a tenant facade user.",
        )
    facade_user_id = facade_user_id_for_tenant(tenant_id)
    selected_skill_ids = _normalize_string_list(runtime_options.get("selected_skill_ids")) or [skill_id]
    if selected_skill_ids != [skill_id]:
        raise ExternalExposureAdminError(
            400,
            "CASE_REVIEW_SKILL_PIN_INVALID",
            f"{adapter_label} selected_skill_ids must pin the exposed skill.",
        )
    kb_doc_ids = _normalize_string_list(runtime_options.get("kb_doc_ids"))
    if not kb_docs_required:
        user = validate_facade_user(conn, facade_user_id)
        if not user.get("is_active"):
            raise ExternalExposureAdminError(
                400,
                "FACADE_USER_INACTIVE",
                "The tenant facade user is inactive.",
            )
        sanitized = dict(runtime_options)
        sanitized["selected_skill_ids"] = selected_skill_ids
        sanitized["kb_doc_ids"] = []
        return sanitized

    if not kb_doc_ids:
        raise ExternalExposureAdminError(
            400,
            "CASE_REVIEW_KB_ALLOWLIST_REQUIRED",
            f"{adapter_label} requires kb_doc_ids.",
        )

    try:
        from app.services.library_access_service import resolve_readable_doc_ids
        from app.services.review_service import assert_kb_bindings_ready, validate_and_prepare_graph_input

        review_types, validated_skill_ids = validate_and_prepare_graph_input(
            conn,
            selected_skill_ids,
            user_id=facade_user_id,
            role="member",
        )
        assert_kb_bindings_ready(
            conn,
            validated_skill_ids,
            review_types,
            strict_mode=True,
            allow_case_only=False,
        )
        readable_doc_ids = {
            str(doc_id)
            for doc_id in resolve_readable_doc_ids(conn, user_id=facade_user_id, is_admin=False)
        }
    except ValueError as exc:
        raise ExternalExposureAdminError(
            400,
            "CASE_REVIEW_SETUP_INVALID",
            str(exc),
        ) from exc

    missing_readable = [doc_id for doc_id in kb_doc_ids if doc_id not in readable_doc_ids]
    if missing_readable:
        raise ExternalExposureAdminError(
            400,
            "CASE_REVIEW_KB_DOC_NOT_READABLE",
            f"{adapter_label} kb_doc_ids must be readable by the tenant facade user.",
            details={"kb_doc_ids": missing_readable},
        )

    bound_doc_ids = _load_bound_reference_doc_ids(conn, selected_skill_ids)
    allowed_doc_ids = [doc_id for doc_id in kb_doc_ids if doc_id in readable_doc_ids and doc_id in bound_doc_ids]
    if not allowed_doc_ids:
        raise ExternalExposureAdminError(
            400,
            "CASE_REVIEW_KB_SCOPE_EMPTY",
            f"{adapter_label} kb_doc_ids must intersect readable reference bindings for the selected skill.",
        )

    sanitized = dict(runtime_options)
    sanitized["selected_skill_ids"] = selected_skill_ids
    sanitized["kb_doc_ids"] = kb_doc_ids
    return sanitized


def _readiness_requires_kb_docs(readiness: dict[str, Any] | None) -> bool:
    if isinstance(readiness, dict) and readiness.get("kb_docs_required") is False:
        return False
    return True


def _load_bound_reference_doc_ids(conn: Any, skill_ids: list[str]) -> set[str]:
    normalized = [str(skill_id or "").strip() for skill_id in skill_ids if str(skill_id or "").strip()]
    if not normalized:
        return set()
    placeholders = ",".join("%s" for _ in normalized)
    rows = fetch_all(
        conn,
        f"""
        SELECT DISTINCT doc_id
        FROM skill_kb_bindings
        WHERE skill_id IN ({placeholders})
          AND enabled IS TRUE
          AND (binding_role IS NULL OR binding_role = 'reference')
        """,
        tuple(normalized),
    )
    return {str(row.get("doc_id") or "").strip() for row in rows if str(row.get("doc_id") or "").strip()}


def _normalize_string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        return []
    normalized: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = str(item or "").strip()
        if not text or text in seen:
            continue
        seen.add(text)
        normalized.append(text)
    return normalized


def _tightened_file_policy(readiness: dict[str, Any], requested: Any) -> dict[str, Any]:
    version_policy = readiness.get("suggested_file_policy")
    if not version_policy:
        if requested:
            if not isinstance(requested, dict):
                raise ExternalExposureAdminError(400, "FILE_POLICY_INVALID", "file_policy must be a JSON object")
            max_files = int(requested.get("max_files") or 0)
            allowed_types = requested.get("allowed_content_types") or []
            if max_files == 0 and isinstance(allowed_types, list) and not allowed_types:
                return {"max_files": 0, "allowed_content_types": []}
            raise ExternalExposureAdminError(
                400,
                "FILE_POLICY_WIDENS_VERSION_CONTRACT",
                "This skill version does not accept external files.",
            )
        return {}
    if requested is None:
        requested = {}
    if not isinstance(requested, dict):
        raise ExternalExposureAdminError(400, "FILE_POLICY_INVALID", "file_policy must be a JSON object")
    contract = readiness.get("contract") or {}
    file_count = contract.get("file_count") or {}
    min_files = int(file_count.get("min") or 0)
    version_max_files = int(version_policy.get("max_files") or 0)
    version_max_size = int(version_policy.get("max_file_size_bytes") or 0)
    version_types = {
        str(item or "").strip().lower()
        for item in (version_policy.get("allowed_content_types") or [])
        if str(item or "").strip()
    }
    max_files = int(requested.get("max_files") or version_max_files)
    if max_files < min_files:
        raise ExternalExposureAdminError(
            400,
            "FILE_POLICY_TOO_STRICT",
            "file_policy.max_files is below the version's required minimum.",
        )
    if version_max_files and max_files > version_max_files:
        raise ExternalExposureAdminError(
            400,
            "FILE_POLICY_WIDENS_VERSION_CONTRACT",
            "file_policy.max_files widens the version contract.",
        )
    requested_types = requested.get("allowed_content_types")
    if requested_types is None:
        allowed_types = sorted(version_types)
    elif not isinstance(requested_types, list):
        raise ExternalExposureAdminError(
            400,
            "FILE_POLICY_INVALID",
            "file_policy.allowed_content_types must be a list.",
        )
    else:
        allowed_types = sorted(
            {
                str(item or "").strip().lower()
                for item in requested_types
                if str(item or "").strip()
            }
        )
        if not allowed_types or not set(allowed_types).issubset(version_types):
            raise ExternalExposureAdminError(
                400,
                "FILE_POLICY_WIDENS_VERSION_CONTRACT",
                "file_policy.allowed_content_types widens the version contract.",
            )
    max_size = int(requested.get("max_file_size_bytes") or version_max_size)
    if max_size <= 0:
        raise ExternalExposureAdminError(400, "FILE_POLICY_INVALID", "file_policy.max_file_size_bytes is invalid.")
    if version_max_size and max_size > version_max_size:
        raise ExternalExposureAdminError(
            400,
            "FILE_POLICY_WIDENS_VERSION_CONTRACT",
            "file_policy.max_file_size_bytes widens the version contract.",
        )
    return {
        "max_files": max_files,
        "allowed_content_types": allowed_types,
        "max_file_size_bytes": max_size,
    }


def _validate_file_descriptors(exposure: dict[str, Any], files: list[Any]) -> list[dict[str, str]]:
    errors: list[dict[str, str]] = []
    adapter_kind = str(exposure.get("adapter_kind") or "")
    policy = _loads_json(exposure.get("file_policy_json"), {})
    max_files = int((policy or {}).get("max_files") or 0)
    max_file_size = int((policy or {}).get("max_file_size_bytes") or 0)
    allowed_types = {
        str(item or "").strip().lower()
        for item in ((policy or {}).get("allowed_content_types") or [])
        if str(item or "").strip()
    }
    if adapter_kind == "general_json_skill" and files:
        errors.append({"code": "FILES_NOT_ALLOWED", "message": "This exposure does not accept files."})
    if adapter_kind == "clinical_prescription_review" and files:
        errors.append({"code": "FILES_NOT_ALLOWED", "message": "This exposure does not accept files."})
    if adapter_kind == "case_review_pdf" and len(files) != 1:
        errors.append({"code": "FILE_COUNT_INVALID", "message": "This exposure requires exactly one PDF file."})
    if adapter_kind == "clinical_table_batch" and len(files) != 1:
        errors.append({"code": "FILE_COUNT_INVALID", "message": "This exposure requires exactly one Excel/CSV file."})
    if adapter_kind == "general_file_skill" and not 1 <= len(files) <= 5:
        errors.append({"code": "FILE_COUNT_INVALID", "message": "This exposure requires 1-5 files."})
    if max_files and len(files) > max_files:
        errors.append({"code": "FILE_COUNT_INVALID", "message": "Too many files for this exposure policy."})
    seen: set[str] = set()
    for item in files:
        if not isinstance(item, dict):
            errors.append({"code": "FILE_DESCRIPTOR_INVALID", "message": "Each file descriptor must be an object."})
            continue
        client_file_id = str(item.get("client_file_id") or "").strip()
        if not client_file_id:
            errors.append({"code": "CLIENT_FILE_ID_REQUIRED", "message": "client_file_id is required."})
        elif client_file_id in seen:
            errors.append({"code": "CLIENT_FILE_ID_DUPLICATE", "message": "client_file_id must be unique."})
        seen.add(client_file_id)
        content_type = str(item.get("content_type") or "").strip().lower()
        if allowed_types and content_type not in allowed_types:
            errors.append({"code": "CONTENT_TYPE_NOT_ALLOWED", "message": "file content_type is not allowed."})
        try:
            size_bytes = int(item.get("size_bytes") or 0)
        except (TypeError, ValueError):
            size_bytes = 0
        if size_bytes <= 0:
            errors.append({"code": "FILE_SIZE_INVALID", "message": "file size_bytes must be greater than zero."})
        elif max_file_size and size_bytes > max_file_size:
            errors.append({"code": "FILE_TOO_LARGE", "message": "file exceeds max_file_size_bytes."})
    return errors


def _append_forbidden_request_field_errors(
    errors: list[dict[str, str]],
    path: str,
    payload: dict[str, Any],
) -> None:
    for key in payload:
        key_text = str(key)
        if key_text.startswith("_") or key_text in ADMIN_VALIDATE_FORBIDDEN_REQUEST_FIELDS:
            errors.append(
                {
                    "code": "FORBIDDEN_REQUEST_FIELD",
                    "message": f"{path}.{key_text} is not accepted by the external facade.",
                }
            )


def _reject_adapter_override(payload: dict[str, Any]) -> None:
    if "adapter_kind" in payload:
        raise ExternalExposureAdminError(
            400,
            "ADAPTER_OVERRIDE_FORBIDDEN",
            "adapter_kind is derived by the readiness resolver and cannot be set by admin.",
        )


def _validate_external_skill_id(raw: Any) -> str:
    try:
        return validate_external_skill_id(str(raw or ""))
    except ValueError as exc:
        raise ExternalExposureAdminError(400, "INVALID_EXTERNAL_SKILL_ID", "external_skill_id is invalid") from exc


def _optional_result_envelope_version(raw: Any) -> str | None:
    if raw is None:
        return None
    value = str(raw or "").strip()
    if not value:
        return None
    if value != EXTERNAL_RESULT_ENVELOPE_VERSION:
        raise ExternalExposureAdminError(
            400,
            "INVALID_RESULT_ENVELOPE_VERSION",
            "result_envelope_version is invalid",
        )
    return value


def _required_string(raw: Any, field_name: str) -> str:
    value = str(raw or "").strip()
    if not value:
        raise ExternalExposureAdminError(400, "REQUEST_VALIDATION_FAILED", f"{field_name} is required")
    return value


def _optional_string(raw: Any) -> str | None:
    value = str(raw or "").strip()
    return value or None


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
