from __future__ import annotations

import uuid
from typing import Optional

from app.core.database import dumps_json, execute, fetch_all, fetch_one, utc_now_iso


def _load_skill_row(conn, *, skill_id: str) -> dict:
    row = fetch_one(
        conn,
        """
        SELECT skill_id, skill_name, owner_user_id, updated_by, publish_restricted, status
        FROM skills
        WHERE skill_id = %s
        """,
        (skill_id,),
    )
    if not row:
        raise ValueError("skill not found")
    return row


def _emit_event(
    conn,
    *,
    event_type: str,
    skill_id: str,
    payload: dict,
) -> None:
    version_row = fetch_one(
        conn,
        """
        SELECT skill_version_id
        FROM skill_versions
        WHERE skill_id = %s
        ORDER BY is_published DESC, created_at DESC, skill_version_id DESC
        LIMIT 1
        """,
        (skill_id,),
    )
    execute(
        conn,
        """
        INSERT INTO nl_authoring_events(
          event_id, event_type, skill_version_id, payload_json, success, created_at
        ) VALUES (%s, %s, %s, %s, TRUE, %s)
        """,
        (
            str(uuid.uuid4()),
            event_type,
            None if not version_row else version_row.get("skill_version_id"),
            dumps_json(payload),
            utc_now_iso(),
        ),
    )


def grant_approval_token(
    conn,
    *,
    skill_id: str,
    granted_by: str,
    expires_at: Optional[str] = None,
) -> dict:
    skill = _load_skill_row(conn, skill_id=skill_id)
    token_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO skill_publish_approval_tokens(
          token_id, skill_id, granted_by, granted_at, consumed_at, expires_at
        ) VALUES (%s, %s, %s, %s, NULL, %s)
        """,
        (token_id, skill_id, granted_by, now, expires_at),
    )
    _emit_event(
        conn,
        event_type="approval_token_granted",
        skill_id=skill_id,
        payload={"skill_id": skill_id, "token_id": token_id, "granted_by": granted_by, "expires_at": expires_at},
    )
    return {
        "skill_id": skill_id,
        "skill_name": skill["skill_name"],
        "token_id": token_id,
        "granted_by": granted_by,
        "granted_at": now,
        "expires_at": expires_at,
    }


def consume_approval_token(
    conn,
    *,
    skill_id: str,
    token_id: Optional[str],
    consumed_by: Optional[str] = None,
) -> bool:
    token = str(token_id or "").strip()
    if not token:
        return False
    row = fetch_one(
        conn,
        """
        SELECT token_id, expires_at
        FROM skill_publish_approval_tokens
        WHERE token_id = %s
          AND skill_id = %s
          AND consumed_at IS NULL
          AND (
            expires_at IS NULL
            OR expires_at::timestamptz > now()
          )
        FOR UPDATE
        """,
        (token, skill_id),
    )
    if not row:
        return False
    consumed_at = utc_now_iso()
    execute(
        conn,
        """
        UPDATE skill_publish_approval_tokens
        SET consumed_at = %s
        WHERE token_id = %s
        """,
        (consumed_at, token),
    )
    _emit_event(
        conn,
        event_type="approval_token_consumed",
        skill_id=skill_id,
        payload={"skill_id": skill_id, "token_id": token, "consumed_by": consumed_by, "consumed_at": consumed_at},
    )
    return True


def lift_restriction(
    conn,
    *,
    skill_id: str,
    approver_user_id: str,
    approver_note: str,
) -> dict:
    _load_skill_row(conn, skill_id=skill_id)
    now = utc_now_iso()
    execute(
        conn,
        "UPDATE skills SET publish_restricted = FALSE, updated_at = %s WHERE skill_id = %s",
        (now, skill_id),
    )
    _emit_event(
        conn,
        event_type="publish_restricted_lifted",
        skill_id=skill_id,
        payload={
            "skill_id": skill_id,
            "approver_user_id": approver_user_id,
            "approver_note": approver_note,
            "lifted_at": now,
        },
    )
    return {
        "skill_id": skill_id,
        "publish_restricted": False,
        "lifted_at": now,
        "approver_user_id": approver_user_id,
        "approver_note": approver_note,
    }
