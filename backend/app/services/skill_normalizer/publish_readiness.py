from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional

from app.core.database import fetch_one



@dataclass
class PublishReadiness:
    kind: Literal["encounter_trial_required", "general_skip", "rejected"]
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
        SELECT last_dryrun_run_id, input_schema_json, authoring_meta_json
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

    return PublishReadiness(kind="rejected", approved=False, source_run_id=None,
        reason="execution_profile_not_supported")


__all__ = ["PublishReadiness", "resolve_publish_readiness"]
