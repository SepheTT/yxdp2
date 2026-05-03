from __future__ import annotations

from typing import Any, Optional

from app.core.database import fetch_one, loads_json
from app.services.library_access_service import check_user_can_read_doc

from .models import ALLOWED_REVIEW_TYPES
from .registry import get_review_type_entry, method_run_assertion_review_types

_NL_AUTHORING_SOURCE = "nl_clinical_method_authoring_v1"
_ALLOWED_SOURCE_TYPES = {"guideline_doc", "hospital_protocol", "clinical_experience"}
_METHOD_RUN_ASSERTION_REVIEW_TYPES = set(method_run_assertion_review_types())


def _load_publish_version(
    conn,
    skill_id: str,
    version_id: str,
    *,
    prefetched_version: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    version = prefetched_version or fetch_one(
        conn,
        """
        SELECT skill_version_id, skill_id, authoring_source, source_type, method_source_doc_id, source_doc_ids_json,
               method_version, method_compile_hash, last_dryrun_run_id, dryrun_approved_at,
               reasoning_schema_json, runtime_adapter, section_schema_json, facts_contract_json
          FROM skill_versions
         WHERE skill_version_id = %s AND skill_id = %s
        """,
        (version_id, skill_id),
    )
    if not version:
        raise ValueError("version_not_found")
    return dict(version)

def _load_publish_skill(
    conn,
    skill_id: str,
    *,
    prefetched_skill: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    skill = prefetched_skill or fetch_one(
        conn,
        """
        SELECT skill_id, applicable_review_type
          FROM skills
         WHERE skill_id = %s
        """,
        (skill_id,),
    ) or {}
    return dict(skill)


def _check_production_doc_policy(row: dict[str, Any]) -> bool:
    kb_tier = row.get("kb_tier")
    visibility_scope = row.get("visibility_scope")
    if kb_tier == "personal":
        return False
    if kb_tier is None and visibility_scope == "user":
        return False
    return True


def _validate_nl_publish_context(
    conn,
    version: dict[str, Any],
    skill: dict[str, Any],
    *,
    user_id: str,
    is_admin: bool,
    allow_clinical_experience_draft_only: bool = False,
) -> None:
    authoring_source = str(version.get("authoring_source") or "manual").strip() or "manual"
    if authoring_source != _NL_AUTHORING_SOURCE:
        return

    # Lazy import: pipeline.py imports publish_gate at module load, importing
    # NL_AUTHORING_SUPPORTED_REVIEW_TYPES at the top of this file would create
    # a circular import.
    from .pipeline import NL_AUTHORING_SUPPORTED_REVIEW_TYPES

    review_type = str(skill.get("applicable_review_type") or "").strip()
    if review_type not in ALLOWED_REVIEW_TYPES:
        raise ValueError("applicable_review_type_not_allowed")
    if review_type not in NL_AUTHORING_SUPPORTED_REVIEW_TYPES:
        raise ValueError("applicable_review_type_not_supported_by_nl_authoring")
    registry_entry = get_review_type_entry(review_type)
    if registry_entry and registry_entry.publish_gate == "never":
        raise ValueError("method_type_not_publishable")

    if str(version.get("runtime_adapter") or "") != "clinical_case":
        raise ValueError("canonical_contract_violation: runtime_adapter must be clinical_case")
    if not version.get("method_version"):
        raise ValueError("audit_field_missing: method_version")
    if not version.get("method_compile_hash"):
        raise ValueError("audit_field_missing: method_compile_hash")

    source_type = str(version.get("source_type") or "").strip()
    if source_type not in _ALLOWED_SOURCE_TYPES:
        raise ValueError("source_type_invalid")

    doc_ids = loads_json(version.get("source_doc_ids_json"), [])
    if source_type != "clinical_experience":
        primary_doc_id = str(version.get("method_source_doc_id") or "").strip()
        if not primary_doc_id:
            raise ValueError("audit_field_missing: method_source_doc_id")
        if not doc_ids:
            raise ValueError("audit_field_missing: source_doc_ids")
        if primary_doc_id not in doc_ids:
            raise ValueError("audit_invariant_violation: method_source_doc_id not in source_doc_ids_json")
        for doc_id in doc_ids:
            row = fetch_one(
                conn,
                """
                SELECT doc_id, kb_tier, visibility_scope
                  FROM kb_documents WHERE doc_id = %s
                """,
                (doc_id,),
            )
            if not row or not check_user_can_read_doc(conn, user_id=user_id, is_admin=is_admin, doc_id=doc_id):
                raise ValueError("audit_invariant_violation: source_doc_access_changed")
            if not _check_production_doc_policy(row):
                raise ValueError("audit_invariant_violation: source_doc_access_changed")
    else:
        if version.get("method_source_doc_id") or doc_ids:
            raise ValueError("audit_invariant_violation: clinical_experience must have empty doc fields")

    if not version.get("last_dryrun_run_id") or not version.get("dryrun_approved_at"):
        raise ValueError("dryrun_not_approved")

    if review_type in _METHOD_RUN_ASSERTION_REVIEW_TYPES:
        from .dryrun_service import build_method_run_assertion

        # Recompute at publish time so finding/evidence edits after approve
        # cannot ship on a stale dryrun_approved_at stamp.
        assertion = build_method_run_assertion(conn, run_id=str(version.get("last_dryrun_run_id") or ""))
        if str(assertion.get("skill_id") or "") != str(skill.get("skill_id") or ""):
            raise ValueError("dryrun_run_mismatch")
        if str(assertion.get("skill_version_id") or "") != str(version.get("skill_version_id") or ""):
            raise ValueError("dryrun_run_version_mismatch")
        if assertion.get("status") != "succeeded":
            reasons = ",".join(str(item) for item in (assertion.get("blocking_reasons") or []))
            raise ValueError(f"method_run_assertion_failed:{reasons or 'unknown'}")

    if source_type == "clinical_experience" and not allow_clinical_experience_draft_only:
        raise ValueError("clinical_experience_production_forbidden")


def validate_nl_authored_publish(
    conn,
    skill_id: str,
    version_id: str,
    *,
    user_id: str,
    is_admin: bool,
    prefetched_version: Optional[dict[str, Any]] = None,
    prefetched_skill: Optional[dict[str, Any]] = None,
) -> None:
    version = _load_publish_version(
        conn,
        skill_id,
        version_id,
        prefetched_version=prefetched_version,
    )
    authoring_source = str(version.get("authoring_source") or "manual").strip() or "manual"
    if authoring_source != _NL_AUTHORING_SOURCE:
        return
    skill = _load_publish_skill(conn, skill_id, prefetched_skill=prefetched_skill)
    _validate_nl_publish_context(
        conn,
        version,
        skill,
        user_id=user_id,
        is_admin=is_admin,
        allow_clinical_experience_draft_only=False,
    )


__all__ = ["validate_nl_authored_publish", "_load_publish_skill", "_load_publish_version", "_validate_nl_publish_context"]
