from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.deps import get_db, require_clinical_reviewer, require_role
from app.core.database import fetch_one
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.skill_normalizer.dryrun_service import approve_dryrun, get_dryrun_assertion, run_dryrun
from app.services.skill_normalizer.capability_catalog import catalog_manifest_errors, list_capability_catalog_entries
from app.services.skill_normalizer.fixtures_registry import list_available_fixtures
from app.services.skill_normalizer.hybrid_contract import (
    hybrid_contract_payload_for_method,
    hybrid_gate_readiness_payload_for_method,
)
from app.services.skill_normalizer.models import ALLOWED_REVIEW_TYPES, SourceSpec
from app.services.skill_normalizer.pipeline import preview_draft, publish_draft, revise_draft, validate_hash_echo
from app.services.skill_normalizer.registry import (
    available_catalogs_for_review_type,
    available_facts_contracts_for_review_type,
    default_facts_contract_for_review_type,
    list_method_type_registry_entries,
)
from app.services.skill_normalizer.restriction import resolve_alert

router = APIRouter(prefix="/skill-normalize", tags=["skill-normalize"])


class PreviewRequest(BaseModel):
    nl_description: str
    source: SourceSpec
    skill_scope_hint: str = "case"
    applicable_review_type_hint: Optional[str] = None
    catalog_id_hint: Optional[str] = None
    facts_contract_id_hint: Optional[str] = None
    report_template_id_hint: Optional[str] = None


class ReviseRequest(BaseModel):
    draft_id: str
    revised_nl: str
    keep_source: bool = True
    applicable_review_type_hint: Optional[str] = None


class PublishRequest(BaseModel):
    draft_id: str
    method_version: str
    release_note: Optional[str] = None
    approval_token_id: Optional[str] = None
    catalog_hash_at_preview: Optional[str] = None
    facts_contract_id_at_preview: Optional[str] = None
    report_template_id_at_preview: Optional[str] = None
    method_compile_hash_at_preview: Optional[str] = None


class DryRunRequest(BaseModel):
    draft_version_id: str
    fixture_id: str
    stream: bool = False
    catalog_hash_at_preview: Optional[str] = None
    facts_contract_id_at_preview: Optional[str] = None
    report_template_id_at_preview: Optional[str] = None
    method_compile_hash_at_preview: Optional[str] = None


class DryRunApproveRequest(BaseModel):
    draft_version_id: str
    run_id: str


class DryRunAssertionRequest(BaseModel):
    draft_version_id: str
    run_id: str


class AlertResolveRequest(BaseModel):
    action: str
    note: Optional[str] = None


def _raise_normalizer_error(exc: Exception) -> None:
    msg = str(exc)
    if msg in {
        "draft_not_found",
        "version_not_found",
        "draft_version_not_found",
        "fixture_not_found",
        "dryrun_run_not_found",
    } or "not found" in msg.lower():
        raise HTTPException(status_code=404, detail=msg) from exc
    if msg in {"draft_not_accessible", "not_authorized_for_draft"}:
        raise HTTPException(status_code=403, detail=msg) from exc
    if msg == "publish_restricted_requires_approval_token":
        raise HTTPException(status_code=403, detail=msg) from exc
    if msg == "alert_already_resolved":
        raise HTTPException(status_code=409, detail=msg) from exc
    if msg in {
        "dryrun_not_approved",
        "source_type_invalid",
        "draft_version_already_published",
        "dryrun_run_not_completed",
        "dryrun_run_purpose_invalid",
        "dryrun_run_mismatch",
        "dryrun_run_version_mismatch",
        "dryrun_run_review_type_mismatch",
        "dryrun_run_outcome_not_approvable",
        "dryrun_run_qc_row_missing",
        "dryrun_run_not_v2_declarative",
        "dryrun_run_qc_not_succeeded",
        "dryrun_run_fallback_only",
        "applicable_review_type_not_supported_by_nl_authoring",
        "draft_not_nl_authored",
    }:
        raise HTTPException(status_code=409, detail=msg) from exc
    if msg.startswith("method_run_assertion_failed"):
        raise HTTPException(status_code=409, detail=msg) from exc
    if msg == "fixture_content_not_populated":
        raise HTTPException(status_code=422, detail=msg) from exc
    raise HTTPException(status_code=422, detail=msg) from exc


def _build_response_payload(result) -> dict:
    return {
        "draft_id": result.draft_id,
        "preview": result.preview.model_dump(),
        "method_readiness": result.method_readiness,
        "warnings": result.warnings,
        "mapping_coverage": result.mapping_coverage.model_dump(),
        "publishable": result.publishable,
        "applicable_review_type": result.applicable_review_type,
        "review_type_source": result.review_type_source,
        "candidate_review_types": result.candidate_review_types,
        "needs_review_type_confirmation": result.needs_review_type_confirmation,
        "skill_id": result.skill_id,
        "catalog_selection": result.catalog_selection or {},
        "hash_echo": result.hash_echo or {},
    }


@router.post("/preview")
def preview_skill_normalization(
    payload: PreviewRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = preview_draft(
            conn,
            nl_description=payload.nl_description,
            source=payload.source,
            skill_scope_hint=payload.skill_scope_hint,
            applicable_review_type_hint=payload.applicable_review_type_hint,
            catalog_id_hint=payload.catalog_id_hint,
            facts_contract_id_hint=payload.facts_contract_id_hint,
            report_template_id_hint=payload.report_template_id_hint,
            updated_by=current_user.user_id,
            owner_user_id=current_user.user_id,
            visibility_scope="user",
            department_id=current_user.department,
            user_id=current_user.user_id,
            is_admin=current_user.is_admin,
        )
    except ValueError as exc:
        _raise_normalizer_error(exc)
    return ok(_build_response_payload(result))


@router.get("/fixtures")
def list_skill_normalizer_fixtures(
    current_user: CurrentUser = Depends(require_role("member")),
):
    _ = current_user
    return ok([fixture.model_dump() for fixture in list_available_fixtures()])


@router.get("/method-types")
def list_skill_normalizer_method_types(
    include_legacy: bool = False,
    current_user: CurrentUser = Depends(require_role("member")),
):
    include_legacy_options = bool(include_legacy and current_user.is_admin)
    return ok([
        {
            "review_type": entry.review_type,
            "label": entry.label,
            "method_type": entry.method_type,
            "method_type_label": entry.method_type_label,
            "domain_variant": entry.domain_variant,
            "domain_variant_label": entry.domain_variant_label,
            "support_status": entry.support_status,
            "publish_gate": entry.publish_gate,
            "publish_blocked_reason": entry.publish_blocked_reason,
            "next_action": {
                "code": entry.next_action_code,
                "label": entry.next_action_label,
            },
            "capability_type": entry.capability_type,
            "facts_contract_id": entry.facts_contract_id,
            "facts_contract_label": entry.facts_contract_label,
            "available_catalogs": list(
                available_catalogs_for_review_type(entry.review_type, include_legacy=include_legacy_options)
            ),
            "available_facts_contracts": list(
                available_facts_contracts_for_review_type(entry.review_type, include_legacy=include_legacy_options)
            ),
            "default_facts_contract": default_facts_contract_for_review_type(entry.review_type),
            "hybrid_contract": hybrid_contract_payload_for_method(entry.method_type),
            "hybrid_gate_readiness": hybrid_gate_readiness_payload_for_method(entry.method_type),
            "authoring_hint_allowed": entry.authoring_hint_allowed,
            "nl_authoring_persist_supported": entry.nl_authoring_persist_supported,
            "method_run_assertion_required": entry.method_run_assertion_required,
            "knowledge_evidence_required": entry.knowledge_evidence_required,
            "phase": entry.phase,
        }
        for entry in list_method_type_registry_entries()
    ])


@router.get("/capabilities")
def list_skill_normalizer_capabilities(
    current_user: CurrentUser = Depends(require_role("member")),
):
    _ = current_user
    issues_by_capability: dict[str, list[str]] = {}
    for issue in catalog_manifest_errors():
        capability_id, _, detail = issue.partition(": ")
        if capability_id:
            issues_by_capability.setdefault(capability_id, []).append(detail or issue)

    payload = []
    for entry in list_capability_catalog_entries():
        validation_issues = issues_by_capability.get(entry.capability_id, [])
        item = entry.to_payload()
        item["validation_issues"] = validation_issues
        item["validation_status"] = "warning" if validation_issues else "ready"
        payload.append(item)
    return ok(payload)


@router.post("/revise")
def revise_skill_normalization(
    payload: ReviseRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = revise_draft(
            conn,
            draft_id=payload.draft_id,
            revised_nl=payload.revised_nl,
            keep_source=payload.keep_source,
            applicable_review_type_hint=payload.applicable_review_type_hint,
            current_user_id=current_user.user_id,
            is_admin=current_user.is_admin,
        )
    except ValueError as exc:
        _raise_normalizer_error(exc)
    return ok(_build_response_payload(result))


@router.post("/publish")
def publish_skill_normalization(
    payload: PublishRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = publish_draft(
            conn,
            draft_id=payload.draft_id,
            method_version=payload.method_version,
            release_note=payload.release_note,
            current_user_id=current_user.user_id,
            is_admin=current_user.is_admin,
            approval_token_id=payload.approval_token_id,
            catalog_hash_at_preview=payload.catalog_hash_at_preview,
            facts_contract_id_at_preview=payload.facts_contract_id_at_preview,
            report_template_id_at_preview=payload.report_template_id_at_preview,
            method_compile_hash_at_preview=payload.method_compile_hash_at_preview,
        )
    except ValueError as exc:
        _raise_normalizer_error(exc)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=f"publish_failed: {type(exc).__name__}") from exc
    return ok(
        {
            "skill_id": result.skill_id,
            "skill_version_id": result.skill_version_id,
            "status": result.status,
            "reason": result.reason,
        }
    )


@router.post("/dryrun")
def dryrun_skill_normalization(
    payload: DryRunRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        validate_hash_echo(
            conn,
            draft_id=payload.draft_version_id,
            catalog_hash_at_preview=payload.catalog_hash_at_preview,
            facts_contract_id_at_preview=payload.facts_contract_id_at_preview,
            report_template_id_at_preview=payload.report_template_id_at_preview,
            method_compile_hash_at_preview=payload.method_compile_hash_at_preview,
        )
        result = run_dryrun(
            conn,
            draft_version_id=payload.draft_version_id,
            fixture_id=payload.fixture_id,
            current_user_id=current_user.user_id,
            is_admin=current_user.is_admin,
        )
    except ValueError as exc:
        _raise_normalizer_error(exc)
    return ok(
        {
            "run_id": result.run_id,
            "run_purpose": result.run_purpose,
            "status": result.status,
            "findings_count": result.findings_count,
            "method_run_assertion": result.method_run_assertion,
        }
    )


@router.post("/dryrun-assertion")
def get_skill_normalization_dryrun_assertion(
    payload: DryRunAssertionRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = get_dryrun_assertion(
            conn,
            draft_version_id=payload.draft_version_id,
            run_id=payload.run_id,
            current_user_id=current_user.user_id,
            is_admin=current_user.is_admin,
        )
    except ValueError as exc:
        _raise_normalizer_error(exc)
    return ok(result)


@router.post("/dryrun-approve")
def approve_skill_normalization_dryrun(
    payload: DryRunApproveRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_clinical_reviewer),
):
    try:
        result = approve_dryrun(
            conn,
            draft_version_id=payload.draft_version_id,
            run_id=payload.run_id,
            current_user_id=current_user.user_id,
            is_admin=current_user.is_admin,
        )
    except ValueError as exc:
        _raise_normalizer_error(exc)
    return ok(
        {
            "draft_id": result.draft_id,
            "run_id": result.run_id,
            "approved_at": result.approved_at,
        }
    )


@router.post("/alerts/{alert_id}/resolve")
def resolve_skill_normalizer_alert(
    alert_id: str,
    payload: AlertResolveRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    alert_row = fetch_one(
        conn,
        """
        SELECT s.owner_user_id, s.updated_by
        FROM nl_authoring_alerts a
        JOIN skill_versions sv ON sv.skill_version_id = a.skill_version_id
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE a.alert_id = %s
        """,
        (alert_id,),
    )
    if not alert_row:
        raise HTTPException(status_code=404, detail="alert_not_found")
    owner_user_id = str(alert_row.get("owner_user_id") or alert_row.get("updated_by") or "").strip()
    if (
        current_user.role != "admin"
        and not current_user.is_department_head
        and owner_user_id != current_user.user_id
    ):
        raise HTTPException(status_code=403, detail="alert_resolve_forbidden")
    try:
        result = resolve_alert(
            conn,
            alert_id=alert_id,
            action=payload.action,
            note=payload.note or "",
            resolved_by=current_user.user_id,
        )
    except ValueError as exc:
        if str(exc) == "alert_not_found":
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        _raise_normalizer_error(exc)
    return ok(result)
