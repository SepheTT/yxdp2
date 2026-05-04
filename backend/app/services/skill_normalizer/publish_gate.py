from __future__ import annotations

import json
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from app.core.database import execute, fetch_one, loads_json
from app.services.chart_qc_cache_service import load_valid_consistency_gate
from app.services.library_access_service import check_user_can_read_doc

from .chart_qc_catalog_library import load_catalog_metadata
from .models import ALLOWED_REVIEW_TYPES
from .registry import (
    LEGACY_NO_CATALOG,
    default_facts_contract_for_review_type,
    get_review_type_entry,
    is_chart_qc_compatible,
    method_run_assertion_review_types,
)

_NL_AUTHORING_SOURCE = "nl_clinical_method_authoring_v1"
_ALLOWED_SOURCE_TYPES = {"guideline_doc", "hospital_protocol", "clinical_experience"}
_METHOD_RUN_ASSERTION_REVIEW_TYPES = set(method_run_assertion_review_types())
_CHART_QC_REVIEW_TYPE = "chart_qc_case_review"
_CHART_QC_CAPABILITY = "chart_qc"
_CHART_QC_V2_CONTRACT = "chart_qc_inpatient_v2"
_FUTURE_AUTHORING_SOURCE = "medical_method_creator_v1"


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
               reasoning_schema_json, runtime_adapter, section_schema_json, facts_contract_json,
               report_template_json, facts_contract_id, catalog_id, catalog_version, catalog_hash,
               report_template_id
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
        SELECT skill_id, skill_code, applicable_review_type, capability_type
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
        raise ValueError("authoring_source_not_nl")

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


def _json_mapping(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _resolve_contract_id(version: dict[str, Any], skill: dict[str, Any]) -> tuple[str | None, str]:
    column_value = str(version.get("facts_contract_id") or "").strip()
    if column_value:
        return column_value, "column"

    raw = version.get("facts_contract_json")
    parsed = _json_mapping(raw)
    if parsed.get("contract_id"):
        return str(parsed["contract_id"]), "json_fallback"

    review_type = str(skill.get("applicable_review_type") or "").strip()
    catalog_id = str(version.get("catalog_id") or "").strip()
    if catalog_id and catalog_id != LEGACY_NO_CATALOG:
        default_contract = default_facts_contract_for_review_type(review_type)
        if default_contract:
            return str(default_contract), "compatibility_default"
    entry = get_review_type_entry(review_type)
    default_contract = getattr(entry, "facts_contract_id", None)
    if default_contract:
        return str(default_contract), "registry_default"
    return None, "unknown"


def _validate_chart_qc_v2_consistency_gate(conn, version: dict[str, Any], *, contract_id: str | None) -> None:
    if contract_id != _CHART_QC_V2_CONTRACT:
        return
    if not str(version.get("catalog_hash") or "").strip():
        raise ValueError("rejected_v2_requires_catalog_hash")
    run_id = str(version.get("last_dryrun_run_id") or "").strip()
    if not run_id:
        raise ValueError("rejected_consistency_gate_missing")
    dryrun = fetch_one(
        conn,
        """
        SELECT run_id, skill_version_id, catalog_hash, facts_contract_id, report_template_id,
               method_compile_hash, fixture_set_hash, llm_seed_support, dryrun_status, approved_at
          FROM method_dryrun_runs
         WHERE run_id = %s
           AND dryrun_status = 'approved'
           AND approved_at IS NOT NULL
        """,
        (run_id,),
    )
    if not dryrun:
        raise ValueError("rejected_consistency_gate_missing")
    if str(dryrun.get("skill_version_id") or "") != str(version.get("skill_version_id") or ""):
        raise ValueError("rejected_dryrun_hash_mismatch")
    expected_pairs = (
        ("catalog_hash", version.get("catalog_hash")),
        ("facts_contract_id", contract_id),
        ("report_template_id", version.get("report_template_id")),
        ("method_compile_hash", version.get("method_compile_hash")),
    )
    for key, expected in expected_pairs:
        normalized_expected = str(expected or "").strip()
        if not normalized_expected:
            raise ValueError("rejected_v2_hash_field_missing")
        if str(dryrun.get(key) or "").strip() != normalized_expected:
            raise ValueError("rejected_dryrun_hash_mismatch")
    if str(dryrun.get("llm_seed_support") or "").strip() == "supported":
        return
    fixture_hash = str(dryrun.get("fixture_set_hash") or "").strip()
    if not fixture_hash:
        raise ValueError("rejected_consistency_gate_missing")
    gate = load_valid_consistency_gate(
        conn,
        skill_version_id=str(version.get("skill_version_id") or ""),
        catalog_hash=str(version.get("catalog_hash") or "").strip() or None,
        fixture_set_hash_value=fixture_hash,
    )
    if not gate:
        raise ValueError("rejected_consistency_gate_missing")


def _resolve_catalog_id(version: dict[str, Any], contract_id: str | None) -> str | None:
    catalog_id = str(version.get("catalog_id") or "").strip()
    if catalog_id:
        return catalog_id
    if contract_id in {"chart_qc_inpatient_v1", "shandong_chart_qc_v1"}:
        return LEGACY_NO_CATALOG
    return None


def _resolve_report_template_id(version: dict[str, Any], skill: dict[str, Any], contract_id: str | None) -> str | None:
    column_value = str(version.get("report_template_id") or "").strip()
    if column_value:
        return column_value
    parsed = _json_mapping(version.get("report_template_json"))
    for key in ("template_id", "report_template_id"):
        if parsed.get(key):
            return str(parsed[key])
    if _is_chart_qc(skill):
        if contract_id == "shandong_chart_qc_v1":
            return "shandong_chart_qc_v1"
        return "chart_qc_inpatient_v1"
    return None


def _validate_chart_qc_compatibility(version: dict[str, Any], skill: dict[str, Any], contract_id: str | None) -> None:
    review_type = str(skill.get("applicable_review_type") or "").strip()
    catalog_id = _resolve_catalog_id(version, contract_id)
    report_template_id = _resolve_report_template_id(version, skill, contract_id)
    if not contract_id or not report_template_id:
        raise ValueError("rejected_compatibility_matrix_violation")
    if not is_chart_qc_compatible(
        review_type=review_type,
        catalog_id=catalog_id,
        facts_contract_id=contract_id,
        report_template_id=report_template_id,
        include_legacy=True,
    ):
        raise ValueError("rejected_compatibility_matrix_violation")
    if contract_id == _CHART_QC_V2_CONTRACT and catalog_id and catalog_id != LEGACY_NO_CATALOG:
        metadata = load_catalog_metadata(catalog_id)
        production_status = str(metadata.summary.get("production_status") or "").strip()
        clinical_signoff = str(metadata.summary.get("clinical_signoff") or "").strip()
        if production_status != "published" or clinical_signoff not in {"signed", "approved"}:
            raise ValueError("rejected_catalog_not_production_ready")


def _is_chart_qc(skill: dict[str, Any]) -> bool:
    return (
        str(skill.get("applicable_review_type") or "").strip() == _CHART_QC_REVIEW_TYPE
        or str(skill.get("capability_type") or "").strip() == _CHART_QC_CAPABILITY
    )


@lru_cache(maxsize=1)
def _legacy_chart_qc_allowlist() -> list[dict[str, Any]]:
    path = Path(__file__).with_name("legacy_chart_qc_publish_allowlist.yaml")
    if not path.exists():
        return []
    try:
        import yaml

        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return []
    entries = payload.get("entries") if isinstance(payload, dict) else None
    return [entry for entry in entries or [] if isinstance(entry, dict)]


def _legacy_chart_qc_allowed(skill: dict[str, Any], contract_id: str | None) -> bool:
    skill_id = str(skill.get("skill_id") or "").strip()
    skill_code = str(skill.get("skill_code") or "").strip()
    contract_key = f"contract:{contract_id}" if contract_id else ""
    for entry in _legacy_chart_qc_allowlist():
        key = str(entry.get("skill_code_or_id") or "").strip()
        if key not in {skill_id, skill_code, contract_key}:
            continue
        entry_contract = str(entry.get("contract_id") or "").strip()
        if entry_contract and contract_id and entry_contract != contract_id:
            continue
        if "legacy_republish_only" not in set(entry.get("allowed_bypass") or []):
            continue
        return True
    return False


def record_publish_attempt(
    conn,
    *,
    skill_id: str,
    skill_version_id: str | None,
    caller: str,
    authoring_source: str | None,
    decision: str,
    contract_id_source: str | None,
    contract_id: str | None,
    reject_reason: str | None,
    attempted_by: str | None,
) -> None:
    if attempted_by:
        user = fetch_one(conn, "SELECT user_id FROM users WHERE user_id = %s", (attempted_by,))
        if not user:
            attempted_by = None
    execute(
        conn,
        """
        INSERT INTO publish_attempt_audit(
          attempt_id, skill_id, skill_version_id, caller, authoring_source,
          decision, contract_id_source, contract_id, reject_reason, attempted_by, ts
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
        """,
        (
            f"pa_{uuid.uuid4().hex}",
            skill_id,
            skill_version_id,
            caller,
            authoring_source,
            decision,
            contract_id_source,
            contract_id,
            reject_reason,
            attempted_by,
        ),
    )


def validate_skill_publish(
    conn,
    skill_id: str,
    version_id: str,
    *,
    caller: str = "publish_version_internal",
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
    skill = _load_publish_skill(conn, skill_id, prefetched_skill=prefetched_skill)
    authoring_source = str(version.get("authoring_source") or "manual").strip() or "manual"
    contract_id, contract_id_source = _resolve_contract_id(version, skill)
    decision = "allowed"
    reject_reason: str | None = None
    try:
        chart_qc = _is_chart_qc(skill)
        if caller == "publish_listing" and chart_qc:
            raise ValueError("rejected_chart_qc_listing_forbidden")
        if caller in {"rollback_skill", "alert_promote_to_published"} and chart_qc:
            raise ValueError("internal_transition_requires_explicit_review")
        if authoring_source == _NL_AUTHORING_SOURCE:
            _validate_nl_publish_context(
                conn,
                version,
                skill,
                user_id=user_id,
                is_admin=is_admin,
                allow_clinical_experience_draft_only=False,
            )
            if chart_qc:
                _validate_chart_qc_compatibility(version, skill, contract_id)
                _validate_chart_qc_v2_consistency_gate(conn, version, contract_id=contract_id)
        elif authoring_source == _FUTURE_AUTHORING_SOURCE:
            raise ValueError("rejected_authoring_source_not_implemented")
        elif authoring_source == "manual":
            if chart_qc and contract_id == _CHART_QC_V2_CONTRACT:
                raise ValueError("rejected_v2_requires_nl_authoring")
            if chart_qc:
                _validate_chart_qc_compatibility(version, skill, contract_id)
            if chart_qc and not _legacy_chart_qc_allowed(skill, contract_id):
                raise ValueError("rejected_chart_qc_manual_requires_legacy_allowlist")
        else:
            raise ValueError("rejected_authoring_source_unknown")
    except ValueError as exc:
        decision = "rejected"
        reject_reason = str(exc)
        raise
    finally:
        record_publish_attempt(
            conn,
            skill_id=skill_id,
            skill_version_id=version_id,
            caller=caller,
            authoring_source=authoring_source,
            decision=decision,
            contract_id_source=contract_id_source,
            contract_id=contract_id,
            reject_reason=reject_reason,
            attempted_by=user_id,
        )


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
        raise ValueError("authoring_source_not_nl")
    validate_skill_publish(
        conn,
        skill_id,
        version_id,
        caller="publish_version_internal",
        user_id=user_id,
        is_admin=is_admin,
        prefetched_version=version,
        prefetched_skill=prefetched_skill,
    )


__all__ = [
    "record_publish_attempt",
    "validate_skill_publish",
    "validate_nl_authored_publish",
    "_load_publish_skill",
    "_load_publish_version",
    "_validate_nl_publish_context",
]
