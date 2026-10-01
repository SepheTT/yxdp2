from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional

from app.core.database import fetch_one, loads_json

from .fake_sandbox_blocklist import sandbox_response_is_fake


@dataclass
class PublishReadiness:
    kind: Literal["sandbox_required", "dryrun_required", "encounter_trial_required", "general_skip", "rejected"]
    approved: bool
    source_run_id: Optional[str]
    reason: Optional[str] = None


def resolve_publish_readiness(
    conn,
    skill_id: str,
    version_id: str,
    *,
    prefetched_skill: dict[str, Any] | None = None,
    prefetched_version: dict[str, Any] | None = None,
) -> PublishReadiness:
    skill = prefetched_skill or fetch_one(
        conn,
        "SELECT execution_profile FROM skills WHERE skill_id = %s",
        (skill_id,),
    ) or {}
    version = prefetched_version or fetch_one(
        conn,
        """
        SELECT authoring_source, runtime_adapter, package_id, method_compile_hash,
               last_dryrun_run_id, dryrun_approved_at, input_schema_json, authoring_meta_json
          FROM skill_versions WHERE skill_version_id = %s
        """,
        (version_id,),
    ) or {}

    from app.services.patient_record_publish_service import has_encounter_input, encounter_publish_readiness
    if prefetched_version is not None and "input_schema_json" not in version:
        version = {**version, **(fetch_one(conn, "SELECT * FROM skill_versions WHERE skill_version_id=%s", (version_id,)) or {})}
    if has_encounter_input(version):
        reason = encounter_publish_readiness(conn, skill_id, version_id, version)
        return PublishReadiness(kind="encounter_trial_required", approved=reason is None,
            source_run_id=version.get("last_dryrun_run_id"), reason=reason)

    if str(skill.get("execution_profile") or "").strip() == "general_flexible":
        return PublishReadiness(kind="general_skip", approved=True, source_run_id=None)

    authoring_source = str(version.get("authoring_source") or "manual").strip() or "manual"
    if (
        str(version.get("runtime_adapter") or "").strip() == "clinical_table_batch"
        and str(version.get("package_id") or "").strip()
    ):
        run_id = str(version.get("last_dryrun_run_id") or "").strip() or None
        dryrun = None
        if run_id:
            dryrun = fetch_one(
                conn,
                """
                SELECT run_id, skill_version_id, method_compile_hash, fixture_set_hash,
                       dryrun_status, approved_at
                  FROM method_dryrun_runs
                 WHERE run_id = %s
                """,
                (run_id,),
            )
        approved = bool(
            dryrun
            and str(dryrun.get("skill_version_id") or "") == str(version_id)
            and str(dryrun.get("method_compile_hash") or "") == str(version.get("method_compile_hash") or "")
            and str(dryrun.get("dryrun_status") or "") == "approved"
            and dryrun.get("approved_at")
            and str(dryrun.get("fixture_set_hash") or "").strip()
        )
        return PublishReadiness(kind="dryrun_required", approved=approved, source_run_id=run_id)

    if authoring_source == "nl_clinical_method_authoring_v1":
        run_id = str(version.get("last_dryrun_run_id") or "").strip() or None
        approved = bool(run_id) and bool(version.get("dryrun_approved_at"))
        if approved and run_id:
            run = fetch_one(
                conn,
                "SELECT run_purpose FROM review_runs WHERE run_id = %s",
                (run_id,),
            )
            approved = str((run or {}).get("run_purpose") or "") == "authoring_dryrun"
        return PublishReadiness(kind="dryrun_required", approved=approved, source_run_id=run_id)
    if authoring_source not in {"manual"}:
        return PublishReadiness(
            kind="rejected",
            approved=False,
            source_run_id=None,
            reason="authoring_source_readiness_not_supported",
        )

    sandbox = fetch_one(
        conn,
        """
        SELECT sandbox_run_id, passed, response_json
          FROM sandbox_runs
         WHERE skill_version_id = %s
         ORDER BY created_at DESC
         LIMIT 1
        """,
        (version_id,),
    )
    response = loads_json((sandbox or {}).get("response_json"), {}) if sandbox else {}
    is_fake = sandbox_response_is_fake(response if isinstance(response, dict) else {})
    approved = bool(sandbox) and int(sandbox.get("passed") or 0) == 1 and not is_fake
    return PublishReadiness(
        kind="sandbox_required",
        approved=approved,
        source_run_id=(sandbox or {}).get("sandbox_run_id"),
        reason="fake_sandbox_ignored" if sandbox and is_fake else None,
    )


__all__ = ["PublishReadiness", "resolve_publish_readiness"]
