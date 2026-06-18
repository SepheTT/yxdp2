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
TENANT_SCOPED_EXPOSURE_ADAPTERS = {"case_review_pdf", "clinical_table_batch", "clinical_prescription_review"}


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


def resolve_external_api_readiness_for_profile(
    conn: Any,
    *,
    deployment_profile: dict[str, Any],
) -> dict[str, Any]:
    """Resolve external API readiness for a Phase 2 deployment profile.

    This is the profile-level adapter over the existing version readiness
    resolver. General APIs still prefer tenant_id=NULL exposures as the offline
    deployment truth. Clinical review APIs use tenant-scoped exposures because
    the admin service requires a tenant facade user for those adapters.
    """
    profile_items = _profile_items(deployment_profile)
    external_ids = sorted({item["external_skill_id"] for item in profile_items})
    skill_codes = sorted({item["skill_code"] for item in profile_items})
    exposure_rows = _load_exposures_by_external_ids(conn, external_ids)
    exposure_rows_by_ext: dict[str, list[dict[str, Any]]] = {}
    exposure_skill_ids: set[str] = set()
    exact_version_requests: list[dict[str, str]] = []
    for row in exposure_rows:
        ext_id = str(row.get("external_skill_id") or "")
        exposure_rows_by_ext.setdefault(ext_id, []).append(row)
        skill_id = str(row.get("skill_id") or "")
        version_id = str(row.get("skill_version_id") or "")
        if skill_id:
            exposure_skill_ids.add(skill_id)
        if skill_id and version_id:
            exact_version_requests.append({"skill_id": skill_id, "skill_version_id": version_id})

    latest_rows = _load_latest_published_skill_rows(
        conn,
        skill_codes=skill_codes,
        skill_ids=sorted(exposure_skill_ids),
    )
    latest_by_code = {str(row.get("skill_code") or ""): row for row in latest_rows if row.get("skill_code")}
    latest_by_id = {str(row.get("skill_id") or ""): row for row in latest_rows if row.get("skill_id")}
    exact_rows = {
        (str(row.get("skill_id") or ""), str(row.get("skill_version_id") or "")): row
        for row in _load_skill_version_interfaces(conn, items=exact_version_requests)
    }
    token_summary_by_ext = _token_scope_summary_by_external_id(conn, external_ids)

    items: list[dict[str, Any]] = []
    blockers: list[str] = []
    warnings: list[str] = []
    for profile_item in profile_items:
        ext_id = profile_item["external_skill_id"]
        skill_code = profile_item["skill_code"]
        requiredness = profile_item["requiredness"]
        rows_for_ext = exposure_rows_by_ext.get(ext_id, [])
        global_rows = [row for row in rows_for_ext if row.get("tenant_id") is None]
        active_global_rows = [row for row in global_rows if row.get("status") == "active"]
        tenant_rows = [row for row in rows_for_ext if row.get("tenant_id") is not None]
        active_tenant_rows = [row for row in tenant_rows if row.get("status") == "active"]
        tenant_exposure_count = len(tenant_rows)
        active_tenant_exposure_count = len(active_tenant_rows)
        adapter_kind_hint = _first_adapter_kind(active_global_rows, active_tenant_rows, global_rows, tenant_rows)
        tenant_scoped_required = _requires_tenant_scoped_exposure(adapter_kind_hint)
        selected_exposure = _select_profile_exposure(
            active_global_rows=active_global_rows,
            global_rows=global_rows,
            active_tenant_rows=active_tenant_rows,
            tenant_rows=tenant_rows,
            tenant_scoped_required=tenant_scoped_required,
        )
        selected_row: dict[str, Any] | None = None
        if selected_exposure:
            exp_skill_id = str(selected_exposure.get("skill_id") or "")
            exp_version_id = str(selected_exposure.get("skill_version_id") or "")
            if exp_skill_id and exp_version_id:
                selected_row = exact_rows.get((exp_skill_id, exp_version_id))
            if selected_row is None and exp_skill_id:
                selected_row = latest_by_id.get(exp_skill_id)
        if selected_row is None:
            selected_row = latest_by_code.get(skill_code)
        if not tenant_scoped_required and selected_row is not None and not adapter_kind_hint:
            tenant_scoped_required = _requires_tenant_scoped_exposure(_adapter_kind_from_skill_row(selected_row))
            if tenant_scoped_required:
                selected_exposure = _select_profile_exposure(
                    active_global_rows=active_global_rows,
                    global_rows=global_rows,
                    active_tenant_rows=active_tenant_rows,
                    tenant_rows=tenant_rows,
                    tenant_scoped_required=True,
                )

        item_warnings: list[str] = []
        item_blockers: list[str] = []
        if tenant_scoped_required and active_tenant_rows and global_rows:
            item_warnings.append("global exposure also exists; tenant-scoped exposure used for clinical readiness")
        elif tenant_scoped_required and active_global_rows and not active_tenant_rows:
            item_warnings.append("clinical adapter is using a global exposure; admin-created exposures should be tenant-scoped")
        elif tenant_exposure_count:
            item_warnings.append("per-tenant exposures also exist; global exposure used for offline readiness")
        if selected_row is None:
            item = {
                **profile_item,
                "status": "blocker" if requiredness == "required" else "skipped",
                "readiness_status": UNSUPPORTED_STATUS,
                "published": False,
                "published_version_id": None,
                "runtime_adapter": None,
                "runtime_status": None,
                "bundle_status": None,
                "exposure_status": "absent",
                "contract_status": "missing",
                "token_visibility": token_summary_by_ext.get(ext_id, _empty_token_summary()),
                "warnings": item_warnings,
                "blockers": ["missing published skill version"],
                "next_actions": [f"publish skill_code={skill_code} and activate exposure {ext_id}"],
            }
            items.append(item)
            if requiredness == "required":
                blockers.append(f"{ext_id}: missing published skill version")
            continue

        readiness = _resolve_external_exposure_readiness_from_row(conn, selected_row, tenant_id=None)
        exposure_status = "absent"
        selected_exposure_scope = None
        if selected_exposure:
            selected_exposure_scope = "tenant" if selected_exposure.get("tenant_id") is not None else "global"
        if tenant_scoped_required:
            if active_tenant_rows or active_global_rows:
                exposure_status = "active"
            elif tenant_rows or global_rows:
                exposure_status = "inactive"
        else:
            if active_global_rows:
                exposure_status = "active"
            elif global_rows:
                exposure_status = "inactive"
        if exposure_status != "active":
            exposure_label = "tenant exposure" if tenant_scoped_required else "global exposure"
            item_blockers.append(f"{exposure_label} {exposure_status}")
        if readiness.get("status") != READY_STATUS:
            item_blockers.extend(
                f"{blocker.get('code')}: {blocker.get('message')}"
                for blocker in (readiness.get("blockers") or [])
                if isinstance(blocker, dict)
            )
            if not item_blockers:
                item_blockers.append(f"readiness_status={readiness.get('status')}")

        overall_status = "ready"
        if item_blockers:
            overall_status = "blocker" if requiredness == "required" else "warning"
        if requiredness == "optional" and exposure_status == "absent":
            overall_status = "skipped"

        item = {
            **profile_item,
            "status": overall_status,
            "readiness_status": readiness.get("status"),
            "skill_id": readiness.get("skill_id"),
            "skill_version_id": readiness.get("skill_version_id"),
            "skill_name": readiness.get("skill_name"),
            "published": readiness.get("published"),
            "published_version_id": readiness.get("published_version_id"),
            "runtime_adapter": readiness.get("runtime_adapter"),
            "runtime_status": readiness.get("runtime_status"),
            "bundle_status": readiness.get("bundle_status"),
            "exposure_status": exposure_status,
            "exposure_id": selected_exposure.get("exposure_id") if selected_exposure else None,
            "selected_exposure_scope": selected_exposure_scope,
            "exposure_skill_version_id": selected_exposure.get("skill_version_id") if selected_exposure else None,
            "tenant_exposure_count": tenant_exposure_count,
            "active_tenant_exposure_count": active_tenant_exposure_count,
            "contract_status": readiness.get("contract_status"),
            "contract_source": readiness.get("contract_source"),
            "interface": readiness.get("interface"),
            "contract": readiness.get("contract"),
            "token_visibility": token_summary_by_ext.get(ext_id, _empty_token_summary()),
            "warnings": item_warnings,
            "blockers": item_blockers,
            "next_actions": _next_actions_for_readiness(ext_id, skill_code, requiredness, item_blockers),
        }
        items.append(item)
        if item_warnings:
            warnings.extend(f"{ext_id}: {warning}" for warning in item_warnings)
        if item_blockers and requiredness == "required":
            blockers.extend(f"{ext_id}: {blocker}" for blocker in item_blockers)

    return {
        "profile_id": deployment_profile.get("profile_id") or "",
        "items": items,
        "count": len(items),
        "required_count": sum(1 for item in profile_items if item["requiredness"] == "required"),
        "optional_count": sum(1 for item in profile_items if item["requiredness"] == "optional"),
        "ok": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "next_actions": sorted(
            {
                action
                for item in items
                for action in (item.get("next_actions") or [])
                if action
            }
        ),
    }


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
                        "contract_status": "profile_candidate_missing_materialization",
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
                "contract_status": "missing",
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
                "contract_status": "invalid",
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
    base["contract_status"] = "materialized"
    base["contract"] = contract.public_contract()
    base["suggested_file_policy"] = _suggested_file_policy(contract)
    profile = match_external_interface_profile(row)
    profile_blocker_from_drift: dict[str, str] | None = None
    if profile:
        materialization_status = "present"
        if _profile_contract_drifted(row, contract, profile):
            materialization_status = "drift"
            base["contract_status"] = "profile_drift"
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
                "contract_status": "unsupported_shape",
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


def _load_latest_published_skill_rows(
    conn: Any,
    *,
    skill_codes: list[str],
    skill_ids: list[str],
) -> list[dict[str, Any]]:
    if not skill_codes and not skill_ids:
        return []
    rows = fetch_all(
        conn,
        """
        WITH latest_published AS (
            SELECT
                sv.*,
                ROW_NUMBER() OVER (PARTITION BY sv.skill_id ORDER BY sv.created_at DESC, sv.skill_version_id DESC) AS rn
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
        JOIN latest_published latest ON latest.skill_id = s.skill_id AND latest.rn = 1
        LEFT JOIN skill_version_external_interfaces ei
          ON ei.skill_version_id = latest.skill_version_id
        WHERE s.skill_code = ANY(%s)
           OR s.skill_id = ANY(%s)
        """,
        (skill_codes, skill_ids),
    )
    return [dict(row) for row in rows]


def _load_exposures_by_external_ids(conn: Any, external_ids: list[str]) -> list[dict[str, Any]]:
    if not external_ids:
        return []
    rows = fetch_all(
        conn,
        """
        SELECT e.exposure_id, e.tenant_id, t.tenant_name, e.external_skill_id,
               e.display_name, e.skill_id, e.skill_version_id, e.adapter_kind,
               e.status, e.updated_at
        FROM external_skill_exposures e
        LEFT JOIN external_tenants t ON t.tenant_id = e.tenant_id
        WHERE e.external_skill_id = ANY(%s)
        ORDER BY e.external_skill_id,
                 CASE WHEN e.tenant_id IS NULL THEN 0 ELSE 1 END,
                 CASE e.status WHEN 'active' THEN 0 ELSE 1 END,
                 e.updated_at DESC
        """,
        (external_ids,),
    )
    return [dict(row) for row in rows]


def _profile_items(deployment_profile: dict[str, Any]) -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    for raw in deployment_profile.get("external_skills") or []:
        if not isinstance(raw, dict):
            continue
        external_skill_id = str(raw.get("external_skill_id") or "").strip()
        skill_code = str(raw.get("skill_code") or "").strip()
        display_name = str(raw.get("display_name") or external_skill_id or skill_code).strip()
        requiredness = str(raw.get("requiredness") or "optional").strip().lower()
        if not external_skill_id or not skill_code:
            continue
        if requiredness not in {"required", "optional"}:
            requiredness = "optional"
        items.append(
            {
                "external_skill_id": external_skill_id,
                "skill_code": skill_code,
                "display_name": display_name,
                "requiredness": requiredness,
            }
        )
    return items


def _empty_token_summary() -> dict[str, Any]:
    return {
        "visible": False,
        "active_key_count": 0,
        "matching_scope_key_count": 0,
        "tenant_count": 0,
        "key_prefixes": [],
        "note": "scope coverage only; real callability is proven by smoke",
    }


def _first_adapter_kind(*row_groups: list[dict[str, Any]]) -> str:
    for rows in row_groups:
        for row in rows:
            value = str(row.get("adapter_kind") or "").strip()
            if value:
                return value
    return ""


def _select_profile_exposure(
    *,
    active_global_rows: list[dict[str, Any]],
    global_rows: list[dict[str, Any]],
    active_tenant_rows: list[dict[str, Any]],
    tenant_rows: list[dict[str, Any]],
    tenant_scoped_required: bool,
) -> dict[str, Any] | None:
    if tenant_scoped_required:
        for rows in (active_tenant_rows, active_global_rows, tenant_rows, global_rows):
            if rows:
                return rows[0]
        return None
    if active_global_rows:
        return active_global_rows[0]
    if global_rows:
        return global_rows[0]
    return None


def _adapter_kind_from_skill_row(row: dict[str, Any]) -> str:
    raw_interface = row.get("interface_json")
    if raw_interface is None:
        profile = match_external_interface_profile(row)
        if profile:
            interface = _derive_interface(profile.contract())
            return str((interface or {}).get("adapter_kind") or "").strip()
        return ""
    try:
        contract = ExternalInterfaceV1.model_validate(_loads_json(raw_interface, {}))
    except (ValidationError, TypeError, ValueError):
        return ""
    interface = _derive_interface(contract)
    return str((interface or {}).get("adapter_kind") or "").strip()


def _requires_tenant_scoped_exposure(adapter_kind: str) -> bool:
    return str(adapter_kind or "").strip() in TENANT_SCOPED_EXPOSURE_ADAPTERS


def _scope_covers_external_skill(scopes: Any, external_skill_id: str) -> bool:
    values = _loads_json(scopes, [])
    if not isinstance(values, list):
        return False
    normalized = {str(value or "").strip() for value in values if str(value or "").strip()}
    return bool(
        "*"
        in normalized
        or "external:*" in normalized
        or external_skill_id in normalized
        or f"external_skill_id:{external_skill_id}" in normalized
        or f"external:{external_skill_id}" in normalized
    )


def _token_scope_summary_by_external_id(conn: Any, external_ids: list[str]) -> dict[str, dict[str, Any]]:
    summaries = {external_id: _empty_token_summary() for external_id in external_ids}
    rows = fetch_all(
        conn,
        """
        SELECT api_key_id, tenant_id, key_prefix, status, scopes_json
        FROM external_api_keys
        WHERE status = 'active'
        """,
        (),
    )
    active_rows = [dict(row) for row in rows]
    for external_id in external_ids:
        matching = [row for row in active_rows if _scope_covers_external_skill(row.get("scopes_json"), external_id)]
        summaries[external_id] = {
            "visible": bool(matching),
            "active_key_count": len(active_rows),
            "matching_scope_key_count": len(matching),
            "tenant_count": len({str(row.get("tenant_id") or "") for row in matching if row.get("tenant_id")}),
            "key_prefixes": sorted(
                {
                    str(row.get("key_prefix") or "")
                    for row in matching
                    if str(row.get("key_prefix") or "")
                }
            )[:5],
            "note": "scope coverage only; real callability is proven by smoke",
        }
    return summaries


def _next_actions_for_readiness(
    external_skill_id: str,
    skill_code: str,
    requiredness: str,
    blockers: list[str],
) -> list[str]:
    if not blockers:
        return []
    actions: list[str] = []
    if any("tenant exposure absent" in blocker for blocker in blockers):
        actions.append(f"publish and activate tenant-scoped exposure {external_skill_id} for skill_code={skill_code}")
    elif any("tenant exposure inactive" in blocker for blocker in blockers):
        actions.append(f"activate tenant-scoped exposure {external_skill_id}")
    elif any("exposure absent" in blocker or "global exposure absent" in blocker for blocker in blockers):
        actions.append(f"publish and activate global exposure {external_skill_id} for skill_code={skill_code}")
    elif any("exposure inactive" in blocker or "global exposure inactive" in blocker for blocker in blockers):
        actions.append(f"activate global exposure {external_skill_id}")
    if any("RUNTIME_NOT_READY" in blocker or "BUNDLE_NOT_READY" in blocker for blocker in blockers):
        actions.append(f"rebuild/publish runtime bundle for skill_code={skill_code}")
    if any("CONTRACT" in blocker or "interface" in blocker.lower() for blocker in blockers):
        actions.append(f"materialize external interface for skill_code={skill_code}")
    if not actions and requiredness == "required":
        actions.append(f"fix readiness blockers for required external skill {external_skill_id}")
    return actions


def _base_response(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "skill_id": row.get("skill_id"),
        "skill_version_id": row.get("skill_version_id"),
        "skill_name": row.get("skill_name"),
        "skill_code": row.get("skill_code"),
        "capability_type": row.get("capability_type"),
        "version_label": row.get("version_label"),
        "published": _is_published(row.get("is_published")),
        "published_version_id": row.get("skill_version_id") if _is_published(row.get("is_published")) else None,
        "runtime_adapter": row.get("runtime_adapter"),
        "runtime_status": row.get("runtime_status"),
        "bundle_status": row.get("bundle_status"),
        "status": UNSUPPORTED_STATUS,
        "interface": None,
        "contract_status": "missing",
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
