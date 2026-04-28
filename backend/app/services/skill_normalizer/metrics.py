from __future__ import annotations

import uuid
from typing import Any, Optional

from app.core.database import dumps_json, execute, utc_now_iso


def _record_event(
    conn,
    *,
    event_type: str,
    skill_version_id: Optional[str],
    payload: dict[str, Any],
    success: bool,
    failure_kind: Optional[str] = None,
) -> None:
    execute(
        conn,
        """
        INSERT INTO nl_authoring_events(
          event_id, event_type, skill_version_id, payload_json, success, failure_kind, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(uuid.uuid4()),
            event_type,
            skill_version_id,
            dumps_json(payload),
            success,
            failure_kind,
            utc_now_iso(),
        ),
    )


def record_preview(
    conn,
    *,
    skill_version_id: Optional[str],
    skill_id: Optional[str],
    source_type: str,
    publishable: bool,
    warning_codes: list[str],
    review_type_source: str,
) -> None:
    _record_event(
        conn,
        event_type="preview",
        skill_version_id=skill_version_id,
        payload={
            "skill_id": skill_id,
            "source_type": source_type,
            "publishable": publishable,
            "warning_codes": list(warning_codes),
            "review_type_source": review_type_source,
        },
        success=True,
    )


def record_compile_failure(
    conn,
    *,
    skill_version_id: Optional[str],
    source_type: str,
    failure_kind: str,
    detail: Optional[str] = None,
) -> None:
    _record_event(
        conn,
        event_type="compile_failure",
        skill_version_id=skill_version_id,
        payload={
            "source_type": source_type,
            "detail": detail,
        },
        success=False,
        failure_kind=failure_kind,
    )


def record_dryrun(
    conn,
    *,
    skill_version_id: str,
    run_id: Optional[str],
    fixture_id: str,
    status: str,
    success: bool,
    findings_count: int,
) -> None:
    _record_event(
        conn,
        event_type="dryrun",
        skill_version_id=skill_version_id,
        payload={
            "run_id": run_id,
            "fixture_id": fixture_id,
            "status": status,
            "findings_count": findings_count,
        },
        success=success,
        failure_kind=None if success else status,
    )


def record_mapping_gap(
    conn,
    *,
    draft_id: str,
    gap_kind: str,
    missing_item: str,
) -> None:
    execute(
        conn,
        """
        INSERT INTO nl_authoring_mapping_gaps(
          id, gap_kind, missing_item, draft_id, created_at
        ) VALUES (%s, %s, %s, %s, %s)
        """,
        (
            str(uuid.uuid4()),
            gap_kind,
            missing_item,
            draft_id,
            utc_now_iso(),
        ),
    )


__all__ = [
    "record_compile_failure",
    "record_dryrun",
    "record_mapping_gap",
    "record_preview",
]
