from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from pydantic import ValidationError

from app.core.database import fetch_all, fetch_one
from app.external.adapters import get_adapter
from app.schemas.external_interface import ExternalInterfaceV1
from app.services.external_interface_profile_service import match_external_interface_profile
from app.services.external_skill_facade_admin_service import (
    EXTERNAL_FACADE_ADAPTER_KINDS,
    facade_user_id_for_tenant,
    validate_facade_user,
    validate_general_skill_install_gate,
)
from app.services import library_access_service


READY_STATUS = "ready"
SETUP_REQUIRED_STATUS = "setup_required"
BLOCKED_STATUS = "blocked"
UNSUPPORTED_STATUS = "unsupported"
MAX_BATCH_READINESS_ITEMS = 100


class ExternalExposureReadinessError(Exception):
    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def resolve_external_exposure_readiness(
    conn: Any,
    *,
    skill_id: str,
    skill_version_id: str,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    row = _load_skill_version_interface(conn, skill_id=skill_id, skill_version_id=skill_version_id)
    if not row:
        raise ExternalExposureReadinessError(
            404,
            "SKILL_VERSION_NOT_FOUND",
            "skill version not found for this skill",
        )
    response = _resolve_external_exposure_readiness_from_row(conn, row, tenant_id=tenant_id)
    if tenant_id:
        _attach_existing_exposures(conn, tenant_id=tenant_id, responses=[response])
    return response


def resolve_external_exposure_readiness_batch(
    conn: Any,
    *,
    items: list[dict[str, str]],
    tenant_id: str | None = None,
) -> dict[str, Any]:
    normalized_items = [
        {
            "skill_id": str(item.get("skill_id") or "").strip(),
            "skill_version_id": str(item.get("skill_version_id") or "").strip(),
        }
        for item in items
    ]
    if len(normalized_items) > MAX_BATCH_READINESS_ITEMS:
        raise ExternalExposureReadinessError(
            400,
            "READINESS_BATCH_TOO_LARGE",
            f"readiness batch is limited to {MAX_BATCH_READINESS_ITEMS} items",
        )
    rows = _load_skill_version_interfaces(conn, items=normalized_items)
    row_by_key = {
        (str(row.get("skill_id") or ""), str(row.get("skill_version_id") or "")): row
        for row in rows
    }
    responses: list[dict[str, Any]] = []
    descriptors: list[dict[str, Any]] = []
    for index, item in enumerate(normalized_items):
        key = (item["skill_id"], item["skill_version_id"])
        row = row_by_key.get(key)
        if not row:
            responses.append(
                {
                    "skill_id": item["skill_id"],
                    "skill_version_id": item["skill_version_id"],
                    "status": UNSUPPORTED_STATUS,
                    "interface": None,
                    "contract": None,
                    "contract_source": "not_found",
                    "profile": None,
                    "blockers": [
                        _blocker(
                            "SKILL_VERSION_NOT_FOUND",
                            "skill version not found for this skill",
                        )
                    ],
                    "suggested_file_policy": None,
                    "setup_options": None,
                }
            )
            continue
        response = _resolve_external_exposure_readiness_from_row(conn, row, tenant_id=None)
        responses.append(response)
        interface = response.get("interface") or {}
        adapter_kind = str(interface.get("adapter_kind") or "")
        if tenant_id and response.get("status") == READY_STATUS and interface.get("implemented"):
            descriptors.append(
                {
                    "index": index,
                    "skill_id": str(row.get("skill_id") or ""),
                    "adapter_kind": adapter_kind,
                    "suggested_external_skill_id": str(response.get("suggested_external_skill_id") or ""),
                    "kb_docs_required": _clinical_kb_docs_required(row, adapter_kind),
                }
            )

    if tenant_id and descriptors:
        tenant_blockers_by_index = _tenant_setup_blockers_batch(
            conn,
            tenant_id=tenant_id,
            descriptors=descriptors,
        )
        for index, blockers in tenant_blockers_by_index.items():
            if blockers:
                responses[index]["status"] = SETUP_REQUIRED_STATUS
                responses[index]["blockers"] = list(responses[index].get("blockers") or []) + blockers
    if tenant_id:
        _attach_existing_exposures(
            conn,
            tenant_id=tenant_id,
            responses=[response for response in responses if response.get("contract_source") != "not_found"],
        )
    return {"items": responses, "count": len(responses)}


def list_external_exposure_readiness(
    conn: Any,
    *,
    tenant_id: str | None = None,
    capability_type: str | None = None,
    status: str | None = None,
    profile: str | None = None,
    search: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    limit_value = max(1, min(int(limit or 100), MAX_BATCH_READINESS_ITEMS))
    rows = _load_published_skill_version_interfaces(
        conn,
        capability_type=capability_type,
        search=search,
        limit=limit_value,
    )
    responses = [
        _resolve_external_exposure_readiness_from_row(conn, row, tenant_id=None)
        for row in rows
    ]
    descriptors: list[dict[str, Any]] = []
    if tenant_id:
        for index, response in enumerate(responses):
            interface = response.get("interface") or {}
            if response.get("status") == READY_STATUS and interface.get("implemented"):
                descriptors.append(
                    {
                        "index": index,
                        "skill_id": str(response.get("skill_id") or ""),
                        "adapter_kind": str(interface.get("adapter_kind") or ""),
                        "suggested_external_skill_id": str(response.get("suggested_external_skill_id") or ""),
                        "kb_docs_required": bool(response.get("kb_docs_required", True)),
                    }
                )
        tenant_blockers_by_index = _tenant_setup_blockers_batch(
            conn,
            tenant_id=tenant_id,
            descriptors=descriptors,
        )
        for index, blockers in tenant_blockers_by_index.items():
            if blockers:
                responses[index]["status"] = SETUP_REQUIRED_STATUS
                responses[index]["blockers"] = list(responses[index].get("blockers") or []) + blockers
        _attach_existing_exposures(conn, tenant_id=tenant_id, responses=responses)

    filtered = []
    status_filter = str(status or "").strip().lower()
    profile_filter = str(profile or "").strip()
    for response in responses:
        if status_filter and str(response.get("status") or "").lower() != status_filter:
            continue
        response_profile = response.get("profile") or {}
        if profile_filter and str(response_profile.get("profile_id") or "") != profile_filter:
            continue
        filtered.append(response)
    return {"items": filtered, "count": len(filtered), "limit": limit_value}


def _resolve_external_exposure_readiness_from_row(
    conn: Any,
    row: dict[str, Any],
    *,
    tenant_id: str | None = None,
) -> dict[str, Any]:
    base = _base_response(row)
    lifecycle_blocker = _lifecycle_blocker(row)
    if lifecycle_blocker:
        base.update(
            {
                "status": UNSUPPORTED_STATUS,
                "contract_source": "not_checked",
                "interface": None,
                "contract": None,
                "blockers": [lifecycle_blocker],
            }
        )
        return base

    raw_interface = row.get("interface_json")
    if raw_interface is None:
        profile = match_external_interface_profile(row)
        if profile:
            contract = profile.contract()
            interface = _derive_interface(contract)
            if interface is not None:
                adapter_kind = interface["adapter_kind"]
                implemented = adapter_kind in EXTERNAL_FACADE_ADAPTER_KINDS and get_adapter(adapter_kind) is not None
                interface["implemented"] = implemented
                base.update(
                    {
                        "status": BLOCKED_STATUS,
                        "contract_source": "profile_candidate",
                        "profile": profile.readiness_payload(materialization_status="missing"),
                        "interface": interface,
                        "contract": contract.public_contract(),
                        "suggested_file_policy": _suggested_file_policy(contract),
                        "cancel_guarantee": _cancel_guarantee(adapter_kind),
                        "blockers": [
                            _blocker(
                                "EXTERNAL_PROFILE_NOT_MATERIALIZED",
                                "This skill version matches a certified external profile, but the version metadata row has not been materialized.",
                            )
                        ],
                    }
                )
                return base
        base.update(
            {
                "status": UNSUPPORTED_STATUS,
                "contract_source": "missing",
                "interface": None,
                "contract": None,
                "blockers": [
                    _blocker(
                        "EXTERNAL_INPUT_CONTRACT_MISSING",
                        "This skill version has no external interface metadata.",
                    )
                ],
            }
        )
        return base

    try:
        contract = ExternalInterfaceV1.model_validate(_loads_json(raw_interface, {}))
    except (ValidationError, TypeError, ValueError) as exc:
        base.update(
            {
                "status": BLOCKED_STATUS,
                "contract_source": "explicit",
                "interface": None,
                "contract": None,
                "blockers": [
                    _blocker(
                        "EXTERNAL_INPUT_CONTRACT_INVALID",
                        "This skill version has invalid external interface metadata.",
                    )
                ],
                "diagnostic": str(exc),
            }
        )
        return base

    interface = _derive_interface(contract)
    base["contract_source"] = "explicit"
    base["contract"] = contract.public_contract()
    base["suggested_file_policy"] = _suggested_file_policy(contract)
    profile = match_external_interface_profile(row)
    profile_blocker_from_drift: dict[str, str] | None = None
    if profile:
        materialization_status = "present"
        if _profile_contract_drifted(row, contract, profile):
            materialization_status = "drift"
            profile_blocker_from_drift = _blocker(
                "EXTERNAL_INTERFACE_PROFILE_DRIFT",
                "This materialized external interface no longer matches its certified profile. Run the profile drift report before changing exposure configuration.",
            )
        base["profile"] = profile.readiness_payload(materialization_status=materialization_status)
    else:
        base["profile"] = None

    if interface is None:
        base.update(
            {
                "status": UNSUPPORTED_STATUS,
                "interface": None,
                "blockers": [
                    _blocker(
                        "EXTERNAL_INTERFACE_UNSUPPORTED",
                        "This external interface shape is outside the V0 facade scope.",
                    )
                ],
            }
        )
        return base

    adapter_kind = interface["adapter_kind"]
    implemented = adapter_kind in EXTERNAL_FACADE_ADAPTER_KINDS and get_adapter(adapter_kind) is not None
    interface["implemented"] = implemented
    base["interface"] = interface
    base["cancel_guarantee"] = _cancel_guarantee(adapter_kind)

    blockers: list[dict[str, str]] = []
    status = READY_STATUS
    if not implemented:
        status = BLOCKED_STATUS
        blockers.append(
            _blocker(
                "ADAPTER_NOT_IMPLEMENTED",
                f"{interface['label']} is not available in this deployment.",
            )
        )
    profile_blocker = _interface_profile_blocker(row, adapter_kind)
    if profile_blocker:
        status = UNSUPPORTED_STATUS
        blockers.append(profile_blocker)
    if profile_blocker_from_drift:
        status = BLOCKED_STATUS
        blockers.append(profile_blocker_from_drift)

    kb_docs_required = _clinical_kb_docs_required(row, adapter_kind)
    base["kb_docs_required"] = kb_docs_required

    if tenant_id and implemented and not profile_blocker and not profile_blocker_from_drift:
        tenant_blockers = _tenant_setup_blockers(
            conn,
            tenant_id=tenant_id,
            skill_id=str(row.get("skill_id") or ""),
            suggested_external_skill_id=str(base.get("suggested_external_skill_id") or ""),
            adapter_kind=adapter_kind,
            kb_docs_required=kb_docs_required,
        )
        if tenant_blockers:
            status = SETUP_REQUIRED_STATUS
            blockers.extend(tenant_blockers)
        setup_options = (
            _case_review_setup_options(
                conn,
                tenant_id=tenant_id,
                skill_id=str(row.get("skill_id") or ""),
                adapter_kind=adapter_kind,
            )
            if kb_docs_required
            else None
        )
        if setup_options is not None:
            base["setup_options"] = setup_options

    base["status"] = status
    base["blockers"] = blockers
    return base


def _load_skill_version_interface(conn: Any, *, skill_id: str, skill_version_id: str) -> dict[str, Any] | None:
    row = fetch_one(
        conn,
        """
        SELECT
            s.skill_id,
            s.skill_name,
            s.skill_code,
            s.capability_type,
            s.execution_profile,
            s.status AS skill_status,
            sv.skill_version_id,
            sv.version_label,
            sv.is_published,
            sv.runtime_mode,
            sv.runtime_adapter,
            sv.runtime_status,
            sv.bundle_status,
            sv.launch_contract_json,
            ei.schema_version AS external_interface_schema_version,
            ei.interface_json,
            ei.source AS external_interface_source,
            ei.updated_at AS external_interface_updated_at
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        LEFT JOIN skill_version_external_interfaces ei
          ON ei.skill_version_id = sv.skill_version_id
        WHERE s.skill_id = %s
          AND sv.skill_version_id = %s
        LIMIT 1
        """,
        (skill_id, skill_version_id),
    )
    return dict(row) if row else None


def _load_skill_version_interfaces(conn: Any, *, items: list[dict[str, str]]) -> list[dict[str, Any]]:
    valid_items = [
        item
        for item in items
        if str(item.get("skill_id") or "").strip()
        and str(item.get("skill_version_id") or "").strip()
    ]
    if not valid_items:
        return []
    values_sql = ", ".join(["(%s, %s)" for _ in valid_items])
    params: list[Any] = []
    for item in valid_items:
        params.extend([item["skill_id"], item["skill_version_id"]])
    rows = fetch_all(
        conn,
        f"""
        SELECT
            s.skill_id,
            s.skill_name,
            s.skill_code,
            s.capability_type,
            s.execution_profile,
            s.status AS skill_status,
            sv.skill_version_id,
            sv.version_label,
            sv.is_published,
            sv.runtime_mode,
            sv.runtime_adapter,
            sv.runtime_status,
            sv.bundle_status,
            sv.launch_contract_json,
            ei.schema_version AS external_interface_schema_version,
            ei.interface_json,
            ei.source AS external_interface_source,
            ei.updated_at AS external_interface_updated_at
        FROM (VALUES {values_sql}) AS requested(skill_id, skill_version_id)
        JOIN skills s ON s.skill_id = requested.skill_id
        JOIN skill_versions sv
          ON sv.skill_id = s.skill_id
         AND sv.skill_version_id = requested.skill_version_id
        LEFT JOIN skill_version_external_interfaces ei
          ON ei.skill_version_id = sv.skill_version_id
        """,
        tuple(params),
    )
    return [dict(row) for row in rows]


def _load_published_skill_version_interfaces(
    conn: Any,
    *,
    capability_type: str | None,
    search: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    clauses = ["latest.rn = 1", "s.status IN ('published', 'active')"]
    params: list[Any] = []
    capability = str(capability_type or "").strip()
    if capability:
        clauses.append("s.capability_type = %s")
        params.append(capability)
    q = str(search or "").strip()
    if q:
        clauses.append(
            "(s.skill_name ILIKE %s OR s.skill_code ILIKE %s OR s.capability_type ILIKE %s)"
        )
        like = f"%{q}%"
        params.extend([like, like, like])
    params.append(limit)
    rows = fetch_all(
        conn,
        f"""
        WITH latest_published AS (
            SELECT
                sv.*,
                ROW_NUMBER() OVER (PARTITION BY sv.skill_id ORDER BY sv.created_at DESC) AS rn
            FROM skill_versions sv
            WHERE sv.is_published = 1
        )
        SELECT
            s.skill_id,
            s.skill_name,
            s.skill_code,
            s.capability_type,
            s.execution_profile,
            s.status AS skill_status,
            latest.skill_version_id,
            latest.version_label,
            latest.is_published,
            latest.runtime_mode,
            latest.runtime_adapter,
            latest.runtime_status,
            latest.bundle_status,
            latest.launch_contract_json,
            ei.schema_version AS external_interface_schema_version,
            ei.interface_json,
            ei.source AS external_interface_source,
            ei.updated_at AS external_interface_updated_at
        FROM skills s
        JOIN latest_published latest ON latest.skill_id = s.skill_id
        LEFT JOIN skill_version_external_interfaces ei
          ON ei.skill_version_id = latest.skill_version_id
        WHERE {" AND ".join(clauses)}
        ORDER BY s.updated_at DESC, s.skill_name ASC
        LIMIT %s
        """,
        tuple(params),
    )
    return [dict(row) for row in rows]


def _base_response(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "skill_id": row.get("skill_id"),
        "skill_version_id": row.get("skill_version_id"),
        "skill_name": row.get("skill_name"),
        "skill_code": row.get("skill_code"),
        "capability_type": row.get("capability_type"),
        "version_label": row.get("version_label"),
        "status": UNSUPPORTED_STATUS,
        "interface": None,
        "contract_source": "missing",
        "contract": None,
        "blockers": [],
        "profile": None,
        "suggested_external_skill_id": _suggested_external_skill_id(row),
        "suggested_file_policy": None,
        "setup_options": None,
        "kb_docs_required": None,
    }


def _lifecycle_blocker(row: dict[str, Any]) -> dict[str, str] | None:
    if not _is_published(row.get("is_published")):
        return _blocker("SKILL_VERSION_NOT_PUBLISHED", "This exact skill version is not published.")
    skill_status = str(row.get("skill_status") or "").strip().lower()
    if skill_status and skill_status not in {"published", "active"}:
        return _blocker("SKILL_NOT_PUBLISHED", "This skill is not published.")
    runtime_status = str(row.get("runtime_status") or "").strip().lower()
    if runtime_status and runtime_status != "ready":
        return _blocker("RUNTIME_NOT_READY", "This skill version runtime is not ready.")
    bundle_status = str(row.get("bundle_status") or "").strip().lower()
    if bundle_status and bundle_status != "ready":
        return _blocker("BUNDLE_NOT_READY", "This skill version bundle is not ready.")
    return None


def _profile_contract_drifted(row: dict[str, Any], contract: ExternalInterfaceV1, profile: Any) -> bool:
    if _canonical_contract(contract.public_contract()) != _canonical_contract(profile.contract().public_contract()):
        return True
    source_profile_id = _profile_id_from_source(row.get("external_interface_source"))
    return bool(source_profile_id and source_profile_id != profile.profile_id)


def _canonical_contract(value: dict[str, Any]) -> str:
    return json.dumps(_strip_none(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _strip_none(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _strip_none(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_strip_none(item) for item in value]
    return value


def _profile_id_from_source(source: Any) -> str | None:
    value = str(source or "").strip()
    if ":" not in value:
        return None
    _, profile_id = value.split(":", 1)
    return profile_id.strip() or None


def _derive_interface(contract: ExternalInterfaceV1) -> dict[str, Any] | None:
    if (
        contract.domain_shape == "general_task"
        and contract.accepts_text
        and not contract.accepts_files
        and contract.result_shape == "general_result"
    ):
        return {"label": "Text JSON API", "adapter_kind": "general_json_skill", "implemented": False}
    if (
        contract.domain_shape == "general_task"
        and contract.accepts_text
        and contract.accepts_files
        and contract.result_shape == "artifact_json"
    ):
        return {"label": "File Task Artifact JSON API", "adapter_kind": "general_file_skill", "implemented": False}
    if (
        contract.domain_shape == "general_task"
        and contract.accepts_text
        and contract.accepts_files
        and contract.result_shape == "general_result"
    ):
        return {"label": "File Task API", "adapter_kind": "general_file_skill", "implemented": False}
    if (
        contract.domain_shape == "case_review"
        and contract.accepts_files
        and contract.files_required
        and contract.file_count.min == 1
        and contract.file_count.max == 1
        and contract.result_shape == "case_review_report"
    ):
        return {"label": "Single PDF Case Review API", "adapter_kind": "case_review_pdf", "implemented": False}
    if (
        contract.domain_shape == "case_review"
        and contract.accepts_files
        and contract.files_required
        and contract.file_count.min == 1
        and contract.file_count.max == 1
        and contract.result_shape == "table_batch_report"
    ):
        return {"label": "Clinical Table Batch API", "adapter_kind": "clinical_table_batch", "implemented": False}
    if (
        contract.domain_shape == "case_review"
        and contract.accepts_text
        and not contract.accepts_files
        and not contract.files_required
        and contract.file_count.min == 0
        and contract.file_count.max == 0
        and contract.result_shape == "record_findings"
    ):
        return {"label": "Clinical Prescription JSON Review API", "adapter_kind": "clinical_prescription_review", "implemented": False}
    return None


def _interface_profile_blocker(row: dict[str, Any], adapter_kind: str) -> dict[str, str] | None:
    if adapter_kind not in {"case_review_pdf", "clinical_table_batch", "clinical_prescription_review"}:
        return None
    execution_profile = str(row.get("execution_profile") or "").strip().lower()
    if execution_profile != "medical_strict":
        return _blocker(
            "EXECUTION_PROFILE_MISMATCH",
            "Clinical external APIs require a medical_strict skill.",
        )
    if adapter_kind == "clinical_table_batch":
        runtime_adapter = str(row.get("runtime_adapter") or "").strip()
        if runtime_adapter != "clinical_table_batch":
            return _blocker(
                "RUNTIME_ADAPTER_MISMATCH",
                "Clinical Table Batch API requires a clinical_table_batch runtime adapter.",
            )
    if adapter_kind == "clinical_prescription_review":
        runtime_adapter = str(row.get("runtime_adapter") or "").strip()
        if runtime_adapter != "clinical_prescription_json":
            return _blocker(
                "RUNTIME_ADAPTER_MISMATCH",
                "Clinical Prescription JSON Review API requires a clinical_prescription_json runtime adapter.",
            )
    return None


def _clinical_kb_docs_required(row: dict[str, Any], adapter_kind: str) -> bool:
    if adapter_kind != "case_review_pdf":
        return adapter_kind in {"clinical_table_batch", "clinical_prescription_review"}
    launch_contract = _loads_json(row.get("launch_contract_json"), {})
    if isinstance(launch_contract, dict) and launch_contract.get("needs_kb_docs") is False:
        return False
    return True


def _suggested_file_policy(contract: ExternalInterfaceV1) -> dict[str, Any] | None:
    if not contract.accepts_files:
        return None
    return {
        "max_files": contract.file_count.max,
        "allowed_content_types": list(contract.file_policy.allowed_content_types),
        "max_file_size_bytes": contract.file_policy.max_file_size_bytes,
    }


def _tenant_setup_blockers(
    conn: Any,
    *,
    tenant_id: str,
    skill_id: str,
    suggested_external_skill_id: str,
    adapter_kind: str,
    kb_docs_required: bool = True,
) -> list[dict[str, str]]:
    blockers: list[dict[str, str]] = []
    facade_user_id = facade_user_id_for_tenant(tenant_id)
    try:
        user = validate_facade_user(conn, facade_user_id)
        if not user.get("is_active"):
            blockers.append(_blocker("FACADE_USER_INACTIVE", "The tenant facade user is inactive."))
    except ValueError as exc:
        blockers.append(
            _blocker(
                _validation_error_code(exc, "FACADE_USER_VALIDATION_FAILED"),
                "The tenant facade user is not ready.",
            )
        )

    if adapter_kind in {"general_json_skill", "general_file_skill"} and not blockers:
        try:
            validate_general_skill_install_gate(conn, skill_id=skill_id, facade_user_id=facade_user_id)
        except ValueError as exc:
            blockers.append(
                _blocker(
                    _validation_error_code(exc, "GENERAL_SKILL_INSTALL_VALIDATION_FAILED"),
                    "The tenant facade user cannot run this general skill yet.",
                )
            )

    if adapter_kind in {"case_review_pdf", "clinical_table_batch", "clinical_prescription_review"} and kb_docs_required:
        blocker = _blocker(
            "CASE_REVIEW_KB_ALLOWLIST_REQUIRED",
            "Configure a tenant KB allowlist before creating this clinical exposure.",
        )
        blocker["setup_fields"] = ["kb_doc_ids"]
        blockers.append(blocker)

    if suggested_external_skill_id:
        collision = fetch_one(
            conn,
            """
            SELECT exposure_id
            FROM external_skill_exposures
            WHERE tenant_id = %s
              AND external_skill_id = %s
              AND status = 'active'
            LIMIT 1
            """,
            (tenant_id, suggested_external_skill_id),
        )
        if collision:
            blockers.append(
                _blocker(
                    "EXTERNAL_SKILL_ID_ALREADY_EXPOSED",
                    "An active exposure already uses the suggested external skill id for this tenant.",
                )
            )
    return blockers


def _case_review_setup_options(
    conn: Any,
    *,
    tenant_id: str,
    skill_id: str,
    adapter_kind: str,
) -> dict[str, Any] | None:
    if adapter_kind not in {"case_review_pdf", "clinical_table_batch", "clinical_prescription_review"} or not tenant_id or not skill_id:
        return None
    facade_user_id = facade_user_id_for_tenant(tenant_id)
    try:
        user = validate_facade_user(conn, facade_user_id)
    except ValueError:
        return {"kb_doc_ids": []}
    if not user.get("is_active"):
        return {"kb_doc_ids": []}
    return {
        "kb_doc_ids": library_access_service.resolve_readable_reference_doc_options_for_skill(
            conn,
            user_id=facade_user_id,
            is_admin=False,
            skill_id=skill_id,
        )
    }


def _tenant_setup_blockers_batch(
    conn: Any,
    *,
    tenant_id: str,
    descriptors: list[dict[str, Any]],
) -> dict[int, list[dict[str, str]]]:
    blockers_by_index: dict[int, list[dict[str, str]]] = {
        int(descriptor["index"]): [] for descriptor in descriptors
    }
    if not descriptors:
        return blockers_by_index
    facade_user_id = facade_user_id_for_tenant(tenant_id)
    user_blocker: dict[str, str] | None = None
    facade_user_active = False
    try:
        user = validate_facade_user(conn, facade_user_id)
        facade_user_active = True
        if not user.get("is_active"):
            user_blocker = _blocker("FACADE_USER_INACTIVE", "The tenant facade user is inactive.")
    except ValueError as exc:
        user_blocker = _blocker(
            _validation_error_code(exc, "FACADE_USER_VALIDATION_FAILED"),
            "The tenant facade user is not ready.",
        )
    if user_blocker:
        for blockers in blockers_by_index.values():
            blockers.append(user_blocker)

    general_descriptors = [
        descriptor
        for descriptor in descriptors
        if descriptor.get("adapter_kind") in {"general_json_skill", "general_file_skill"}
    ]
    if facade_user_active and not user_blocker and general_descriptors:
        skill_ids = sorted({str(descriptor.get("skill_id") or "") for descriptor in general_descriptors})
        install_rows = fetch_all(
            conn,
            """
            SELECT installed_skill_id
            FROM skill_installs
            WHERE installed_skill_id = ANY(%s)
              AND user_id IN ('system', 'default', %s)
              AND status = 'active'
            """,
            (skill_ids, facade_user_id),
        )
        installed_skill_ids = {str(row.get("installed_skill_id") or "") for row in install_rows}
        for descriptor in general_descriptors:
            skill_id = str(descriptor.get("skill_id") or "")
            if skill_id not in installed_skill_ids:
                blockers_by_index[int(descriptor["index"])].append(
                    _blocker(
                        "SKILL_INSTALL_REQUIRED",
                        "The tenant facade user cannot run this general skill yet.",
                    )
                )

    for descriptor in descriptors:
        if (
            descriptor.get("adapter_kind") in {"case_review_pdf", "clinical_table_batch", "clinical_prescription_review"}
            and descriptor.get("kb_docs_required", True)
        ):
            blocker = _blocker(
                "CASE_REVIEW_KB_ALLOWLIST_REQUIRED",
                "Configure a tenant KB allowlist before creating this clinical exposure.",
            )
            blocker["setup_fields"] = ["kb_doc_ids"]
            blockers_by_index[int(descriptor["index"])].append(blocker)

    suggested_ids = sorted(
        {
            str(descriptor.get("suggested_external_skill_id") or "")
            for descriptor in descriptors
            if str(descriptor.get("suggested_external_skill_id") or "")
        }
    )
    if suggested_ids:
        collision_rows = fetch_all(
            conn,
            """
            SELECT external_skill_id, exposure_id
            FROM external_skill_exposures
            WHERE tenant_id = %s
              AND external_skill_id = ANY(%s)
              AND status = 'active'
            """,
            (tenant_id, suggested_ids),
        )
        collisions = {str(row.get("external_skill_id") or "") for row in collision_rows}
        for descriptor in descriptors:
            suggested_external_skill_id = str(descriptor.get("suggested_external_skill_id") or "")
            if suggested_external_skill_id in collisions:
                blockers_by_index[int(descriptor["index"])].append(
                    _blocker(
                        "EXTERNAL_SKILL_ID_ALREADY_EXPOSED",
                        "An active exposure already uses the suggested external skill id for this tenant.",
                    )
                )
    return blockers_by_index


def _attach_existing_exposures(
    conn: Any,
    *,
    tenant_id: str,
    responses: list[dict[str, Any]],
) -> None:
    version_ids = sorted(
        {
            str(response.get("skill_version_id") or "")
            for response in responses
            if str(response.get("skill_version_id") or "")
        }
    )
    if not version_ids:
        return
    rows = fetch_all(
        conn,
        """
        SELECT e.exposure_id, e.tenant_id, e.external_skill_id, e.display_name,
               e.skill_id, e.skill_version_id, e.adapter_kind, e.status,
               e.updated_at,
               (
                   SELECT k.key_prefix
                   FROM external_api_keys k
                   WHERE k.tenant_id = e.tenant_id
                     AND k.status = 'active'
                   ORDER BY k.created_at DESC
                   LIMIT 1
               ) AS active_key_prefix
        FROM external_skill_exposures e
        WHERE e.tenant_id = %s
          AND e.skill_version_id = ANY(%s)
          AND e.status IN ('active', 'suspended')
        ORDER BY CASE e.status WHEN 'active' THEN 0 WHEN 'suspended' THEN 1 ELSE 2 END,
                 e.updated_at DESC
        """,
        (tenant_id, version_ids),
    )
    by_version: dict[str, dict[str, Any]] = {}
    for row in rows:
        version_id = str(row.get("skill_version_id") or "")
        by_version.setdefault(version_id, dict(row))
    for response in responses:
        existing = by_version.get(str(response.get("skill_version_id") or ""))
        if existing:
            response["existing_exposure"] = {
                "exposure_id": existing.get("exposure_id"),
                "external_skill_id": existing.get("external_skill_id"),
                "display_name": existing.get("display_name"),
                "adapter_kind": existing.get("adapter_kind"),
                "status": existing.get("status"),
                "active_key_prefix": existing.get("active_key_prefix"),
                "updated_at": existing.get("updated_at"),
            }


def _suggested_external_skill_id(row: dict[str, Any]) -> str:
    capability = str(row.get("capability_type") or "").strip().lower()
    skill_code = str(row.get("skill_code") or "").strip().lower()
    if capability == "chart_qc" and skill_code:
        slug = re.sub(r"[^a-z0-9_]+", "_", skill_code).strip("_")
    elif capability:
        slug = capability
    else:
        slug = skill_code or "skill"
        slug = re.sub(r"[^a-z0-9_]+", "_", slug).strip("_")
        if not slug:
            digest = hashlib.sha256(str(row.get("skill_id") or "skill").encode("utf-8")).hexdigest()[:8]
            slug = f"skill_{digest}"
    return f"{slug}.v1"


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


def _is_published(value: Any) -> bool:
    if value is True:
        return True
    return str(value).strip().lower() in {"1", "true", "t", "yes", "published"}


def _loads_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return default


def _validation_error_code(exc: ValueError, fallback: str) -> str:
    code = str(exc or "").strip()
    if re.fullmatch(r"[A-Z][A-Z0-9_]*", code):
        return code
    return fallback


def _blocker(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}
