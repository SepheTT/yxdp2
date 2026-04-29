from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional

from app.core.database import fetch_one


@dataclass
class PublishReadiness:
    kind: Literal["sandbox_required", "dryrun_required", "general_skip"]
    approved: bool
    source_run_id: Optional[str]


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
        SELECT authoring_source, last_dryrun_run_id, dryrun_approved_at
          FROM skill_versions WHERE skill_version_id = %s
        """,
        (version_id,),
    ) or {}

    if str(skill.get("execution_profile") or "").strip() == "general_flexible":
        return PublishReadiness(kind="general_skip", approved=True, source_run_id=None)

    authoring_source = str(version.get("authoring_source") or "manual").strip() or "manual"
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

    sandbox = fetch_one(
        conn,
        """
        SELECT sandbox_run_id, passed
          FROM sandbox_runs
         WHERE skill_version_id = %s
         ORDER BY created_at DESC
         LIMIT 1
        """,
        (version_id,),
    )
    approved = bool(sandbox) and int(sandbox.get("passed") or 0) == 1
    return PublishReadiness(
        kind="sandbox_required",
        approved=approved,
        source_run_id=(sandbox or {}).get("sandbox_run_id"),
    )


__all__ = ["PublishReadiness", "resolve_publish_readiness"]
