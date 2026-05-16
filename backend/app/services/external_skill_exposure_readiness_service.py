from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from pydantic import ValidationError

from app.core.database import fetch_one
from app.external.adapters import get_adapter
from app.schemas.external_interface import ExternalInterfaceV1
from app.services.external_interface_profile_service import match_external_interface_profile
from app.services.external_skill_facade_admin_service import (
    EXTERNAL_FACADE_ADAPTER_KINDS,
    facade_user_id_for_tenant,
    validate_facade_user,
    validate_general_skill_install_gate,
)


READY_STATUS = "ready"
SETUP_REQUIRED_STATUS = "setup_required"
BLOCKED_STATUS = "blocked"
UNSUPPORTED_STATUS = "unsupported"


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

    if tenant_id and implemented and not profile_blocker:
        tenant_blockers = _tenant_setup_blockers(
            conn,
            tenant_id=tenant_id,
            skill_id=str(row.get("skill_id") or ""),
            suggested_external_skill_id=str(base.get("suggested_external_skill_id") or ""),
            adapter_kind=adapter_kind,
        )
        if tenant_blockers:
            status = SETUP_REQUIRED_STATUS
            blockers.extend(tenant_blockers)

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


def _base_response(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "skill_id": row.get("skill_id"),
        "skill_version_id": row.get("skill_version_id"),
        "skill_name": row.get("skill_name"),
        "skill_code": row.get("skill_code"),
        "version_label": row.get("version_label"),
        "status": UNSUPPORTED_STATUS,
        "interface": None,
        "contract_source": "missing",
        "contract": None,
        "blockers": [],
        "profile": None,
        "suggested_external_skill_id": _suggested_external_skill_id(row),
        "suggested_file_policy": None,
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
    return None


def _interface_profile_blocker(row: dict[str, Any], adapter_kind: str) -> dict[str, str] | None:
    if adapter_kind != "case_review_pdf":
        return None
    execution_profile = str(row.get("execution_profile") or "").strip().lower()
    if execution_profile != "medical_strict":
        return _blocker(
            "EXECUTION_PROFILE_MISMATCH",
            "Single PDF Case Review API requires a medical_strict skill.",
        )
    return None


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

    if adapter_kind == "case_review_pdf":
        blocker = _blocker(
            "CASE_REVIEW_KB_ALLOWLIST_REQUIRED",
            "Configure a tenant KB allowlist before creating this case review exposure.",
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


def _suggested_external_skill_id(row: dict[str, Any]) -> str:
    capability = str(row.get("capability_type") or "").strip().lower()
    if capability:
        slug = capability
    else:
        slug = str(row.get("skill_code") or "skill").strip().lower()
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
