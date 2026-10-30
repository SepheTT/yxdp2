from __future__ import annotations

import uuid
from typing import Any, Optional
from app.core.database import execute, fetch_one
from .publish_gate_errors import PublishGateError

_COMPLETION_GATE_METADATA_COLUMNS = ("output_object_types_json", "evidence_convergence_json")

def _completion_gate_version_meta(conn, version: dict[str, Any]) -> dict[str, Any]:
    """Version metadata the completion resolver needs, filling gaps from the row.

    Publish callers prefetch different column sets, so a column the caller did
    not select must be read rather than defaulted — defaulting it away would
    hide a mandatory family validator.
    """
    from app.services.launch_contract_service import build_completion_version_meta

    version = dict(version or {})
    missing = [column for column in _COMPLETION_GATE_METADATA_COLUMNS if column not in version]
    version_id = str(version.get("skill_version_id") or "").strip()
    if missing and conn is not None and version_id:
        row = fetch_one(
            conn,
            f"SELECT {', '.join(missing)} FROM skill_versions WHERE skill_version_id = %s",
            (version_id,),
        )
        for column in missing:
            version[column] = (row or {}).get(column)
    return build_completion_version_meta(version)


def assert_child_completion_contract(
    conn,
    version: dict[str, Any],
    *,
    caller: str = "",
) -> str:
    """Shared Default-Agent child completion gate. Returns the resolved status.

    Every path that flips a version to published/active calls this, so a package
    import or bootstrap cannot mint a delegatable Child that the publish API
    would have rejected.

    Boundary: a version that never declared a v3 contract stays publishable and
    keeps its existing manual/direct entry. It is simply not delegatable — the
    authoritative resolver reports ``legacy_v2``/``missing`` at read, run and
    delegate time. What is rejected here is a version that opts into v3 and then
    fails it: a malformed completion block, an artifact surface declared v3
    without an artifact completion, a format or validator with no deterministic
    host owner, or a structured JSON deliverable whose mandatory family
    validator is not connected.
    """
    from app.services.launch_contract_service import (
        COMPLETION_STATUS_INVALID,
        COMPLETION_STATUS_VALIDATOR_UNAVAILABLE,
        resolve_completion_contract,
    )

    from app.services.patient_record_publish_service import assert_encounter_publish_ready
    from app.services.skill_rule_basis_service import validate_rule_declaration
    rule_version = dict(version or {})
    # Imported/rollback callers may prefetch a subset. Never infer absent config.
    if 'skill_config_json' not in rule_version and 'skill_config' not in rule_version and conn is not None and rule_version.get('skill_version_id'):
        row = fetch_one(conn, 'SELECT skill_config_json,output_schema_json,logic_notes,bundle_root_path FROM skill_versions WHERE skill_version_id=%s',
            (rule_version['skill_version_id'],))
        rule_version.update(row or {})
    try:
        from app.services.decision_rules_lifecycle import assert_publish_ready
        # Every publication caller passes here, including import, rollback and promotion.
        if conn is not None and rule_version.get('skill_version_id'):
            full = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (rule_version['skill_version_id'],))
            if full:
                rule_version.update(full)
        assert_publish_ready(conn, rule_version)
        validate_rule_declaration(rule_version)
        assert_encounter_publish_ready(conn, version or {})
    except ValueError as exc:
        raise PublishGateError(str(exc), {"caller": caller}) from exc

    resolution = resolve_completion_contract(
        (version or {}).get("launch_contract_json"),
        version_meta=_completion_gate_version_meta(conn, version or {}),
    )
    if resolution.status == COMPLETION_STATUS_INVALID:
        raise PublishGateError(
            "rejected_completion_contract_invalid",
            {"detail": resolution.detail, "caller": caller},
            legacy_message=f"rejected_completion_contract_invalid: {resolution.detail}",
        )
    if resolution.status == COMPLETION_STATUS_VALIDATOR_UNAVAILABLE:
        raise PublishGateError(
            "rejected_completion_validator_unavailable",
            {"detail": resolution.detail, "caller": caller},
            legacy_message=f"rejected_completion_validator_unavailable: {resolution.detail}",
        )
    return resolution.status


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
               report_template_id, authoring_bundle_json, launch_contract_json,
               compiled_dsl_json, package_id
          FROM skill_versions
         WHERE skill_version_id = %s AND skill_id = %s
        """,
        (version_id, skill_id),
    )
    if not version:
        raise PublishGateError("version_not_found")
    return dict(version)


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


def validate_skill_publish(conn, skill_id: str, version_id: str, *,
    caller: str = "publish_version_internal", user_id: str, is_admin: bool,
    prefetched_version: Optional[dict[str, Any]] = None,
    prefetched_skill: Optional[dict[str, Any]] = None,
) -> None:
    version = _load_publish_version(conn, skill_id, version_id, prefetched_version=prefetched_version)
    decision, reject_reason = "allowed", None
    try:
        assert_child_completion_contract(conn, version, caller=caller)
    except ValueError as exc:
        decision, reject_reason = "rejected", str(exc)
        raise
    finally:
        record_publish_attempt(conn, skill_id=skill_id, skill_version_id=version_id,
            caller=caller, authoring_source=version.get("authoring_source") or "manual",
            decision=decision, contract_id_source=None, contract_id=None,
            reject_reason=reject_reason, attempted_by=user_id)
