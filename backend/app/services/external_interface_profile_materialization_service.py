from __future__ import annotations

from typing import Any

from app.core.database import dumps_json, fetch_all, fetch_one, utc_now_iso
from app.schemas.external_interface import EXTERNAL_INTERFACE_SCHEMA_VERSION
from app.services.external_interface_profile_service import (
    ExternalInterfaceProfile,
    match_external_interface_profile,
    profile_by_id,
)


PROFILE_BACKFILL_CREATED_BY = "external_facade_profile_backfill"
PROFILE_BACKFILL_SOURCE_PREFIX = "profile_backfill_script"
PROFILE_PUBLISH_CREATED_BY = "external_facade_profile_publish_hook"
PROFILE_PUBLISH_SOURCE_PREFIX = "profile_publish_hook"


class ExternalInterfaceProfileMaterializationError(ValueError):
    pass


def source_for_profile_backfill(profile_id: str) -> str:
    return f"{PROFILE_BACKFILL_SOURCE_PREFIX}:{profile_id}"


def source_for_profile_publish(profile_id: str) -> str:
    return f"{PROFILE_PUBLISH_SOURCE_PREFIX}:{profile_id}"


def materialize_external_interface_profile(
    conn: Any,
    *,
    profile_id: str,
    skill_id: str | None = None,
    skill_version_id: str | None = None,
    all_matching: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    profile = profile_by_id(profile_id)
    if profile is None:
        raise ExternalInterfaceProfileMaterializationError(f"unknown external interface profile: {profile_id}")
    if not all_matching and not _present(skill_id) and not _present(skill_version_id):
        raise ExternalInterfaceProfileMaterializationError(
            "materialization requires --skill-id, --skill-version-id, or --all"
        )

    rows = _load_candidate_rows(conn, skill_id=skill_id, skill_version_id=skill_version_id)
    inserted: list[dict[str, Any]] = []
    existing: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    for row in rows:
        item = _candidate_item(row)
        skip_reason = _skip_reason(row, profile)
        if skip_reason:
            skipped.append({**item, "reason": skip_reason})
            continue
        if row.get("has_external_interface"):
            existing.append(item)
            continue
        if dry_run:
            inserted.append({**item, "dry_run": True})
            continue
        materialized = _insert_interface_row(
            conn,
            row,
            profile,
            source=source_for_profile_backfill(profile.profile_id),
            created_by=PROFILE_BACKFILL_CREATED_BY,
        )
        if materialized:
            inserted.append({**item, "dry_run": False})
        else:
            existing.append(item)

    return {
        "schema_version": EXTERNAL_INTERFACE_SCHEMA_VERSION,
        "profile_id": profile.profile_id,
        "source": source_for_profile_backfill(profile.profile_id),
        "dry_run": dry_run,
        "scope": {
            "skill_id": skill_id,
            "skill_version_id": skill_version_id,
            "all": all_matching,
        },
        "candidate_count": len(rows),
        "inserted": inserted,
        "existing": existing,
        "skipped": skipped,
    }


def materialize_matching_external_interface_profile_for_version(
    conn: Any,
    *,
    skill_id: str,
    skill_version_id: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    rows = _load_candidate_rows(conn, skill_id=skill_id, skill_version_id=skill_version_id)
    if not rows:
        return {
            "schema_version": EXTERNAL_INTERFACE_SCHEMA_VERSION,
            "source": None,
            "dry_run": dry_run,
            "candidate_count": 0,
            "inserted": [],
            "existing": [],
            "skipped": [{"skill_id": skill_id, "skill_version_id": skill_version_id, "reason": "version_not_found"}],
        }
    row = rows[0]
    matched = match_external_interface_profile(row)
    if matched is None:
        return {
            "schema_version": EXTERNAL_INTERFACE_SCHEMA_VERSION,
            "source": None,
            "dry_run": dry_run,
            "candidate_count": 1,
            "inserted": [],
            "existing": [],
            "skipped": [{**_candidate_item(row), "reason": "profile_not_matched"}],
        }
    report = {
        "schema_version": EXTERNAL_INTERFACE_SCHEMA_VERSION,
        "profile_id": matched.profile_id,
        "source": source_for_profile_publish(matched.profile_id),
        "dry_run": dry_run,
        "scope": {"skill_id": skill_id, "skill_version_id": skill_version_id, "all": False},
        "candidate_count": 1,
        "inserted": [],
        "existing": [],
        "skipped": [],
    }
    skip_reason = _skip_reason(row, matched)
    if skip_reason:
        report["skipped"].append({**_candidate_item(row), "reason": skip_reason})
        return report
    item = _candidate_item(row)
    if row.get("has_external_interface"):
        report["existing"].append(item)
        return report
    if dry_run:
        report["inserted"].append({**item, "dry_run": True})
        return report
    materialized = _insert_interface_row(
        conn,
        row,
        matched,
        source=source_for_profile_publish(matched.profile_id),
        created_by=PROFILE_PUBLISH_CREATED_BY,
    )
    if materialized:
        report["inserted"].append({**item, "dry_run": False})
    else:
        report["existing"].append(item)
    return report


def _load_candidate_rows(conn: Any, *, skill_id: str | None, skill_version_id: str | None) -> list[dict[str, Any]]:
    clauses = ["1 = 1"]
    params: list[Any] = []
    if _present(skill_id):
        clauses.append("s.skill_id = %s")
        params.append(str(skill_id).strip())
    if _present(skill_version_id):
        clauses.append("sv.skill_version_id = %s")
        params.append(str(skill_version_id).strip())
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
            sv.created_at,
            ei.source AS external_interface_source,
            ei.interface_json AS external_interface_json,
            EXISTS (
                SELECT 1
                FROM skill_version_external_interfaces eix
                WHERE eix.skill_version_id = sv.skill_version_id
            ) AS has_external_interface
        FROM skills s
        JOIN skill_versions sv ON sv.skill_id = s.skill_id
        LEFT JOIN skill_version_external_interfaces ei
          ON ei.skill_version_id = sv.skill_version_id
        WHERE {" AND ".join(clauses)}
        ORDER BY s.capability_type, s.skill_id, sv.is_published DESC, sv.created_at DESC, sv.skill_version_id DESC
        """,
        tuple(params),
    )
    return [dict(row) for row in rows]


def _skip_reason(row: dict[str, Any], profile: ExternalInterfaceProfile) -> str | None:
    if not _is_published(row.get("is_published")):
        return "skill_version_not_published"
    skill_status = str(row.get("skill_status") or "").strip().lower()
    if skill_status and skill_status not in {"published", "active"}:
        return "skill_not_published"
    if not _ready_or_blank(row.get("runtime_status")):
        return "runtime_not_ready"
    if not _ready_or_blank(row.get("bundle_status")):
        return "bundle_not_ready"
    matched = match_external_interface_profile(row)
    if matched is None:
        return "profile_not_matched"
    if matched.profile_id != profile.profile_id:
        return "different_profile_matched"
    return None


def _insert_interface_row(
    conn: Any,
    row: dict[str, Any],
    profile: ExternalInterfaceProfile,
    *,
    source: str,
    created_by: str,
) -> bool:
    payload = profile.contract().public_contract()
    now = utc_now_iso()
    inserted = fetch_one(
        conn,
        """
        INSERT INTO skill_version_external_interfaces(
            skill_version_id,
            skill_id,
            schema_version,
            interface_json,
            source,
            created_by,
            created_at,
            updated_at
        )
        VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s, %s)
        ON CONFLICT (skill_version_id) DO NOTHING
        RETURNING skill_version_id
        """,
        (
            row["skill_version_id"],
            row["skill_id"],
            EXTERNAL_INTERFACE_SCHEMA_VERSION,
            dumps_json(payload),
            source,
            created_by,
            now,
            now,
        ),
    )
    return bool(inserted)


def _candidate_item(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "skill_id": row.get("skill_id"),
        "skill_name": row.get("skill_name"),
        "skill_code": row.get("skill_code"),
        "skill_version_id": row.get("skill_version_id"),
        "version_label": row.get("version_label"),
        "capability_type": row.get("capability_type"),
        "runtime_adapter": row.get("runtime_adapter"),
    }


def _is_published(value: Any) -> bool:
    if value is True:
        return True
    return str(value).strip().lower() in {"1", "true", "t", "yes", "published"}


def _ready_or_blank(value: Any) -> bool:
    normalized = str(value or "").strip().lower()
    return normalized in {"", "ready"}


def _present(value: str | None) -> bool:
    return bool(str(value or "").strip())
