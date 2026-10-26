from __future__ import annotations

import uuid
from typing import Callable, Optional

from app.core.database import dumps_json, execute, fetch_all, fetch_one, utc_now_iso
from app.services.notify_service import notify_via_chat
from app.services.skill_predicates import is_skill_drift

AlertNotifier = Callable[[str, str, dict], None]


def is_non_accept_action(action: str) -> bool:
    return str(action or "").strip() in {"rollback_to_prev", "downgrade_to_draft"}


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


def _notify_restriction(
    conn,
    *,
    skill: dict,
    task_name: str,
    output: str,
    notifier: AlertNotifier = notify_via_chat,
) -> None:
    recipients: list[str] = []
    owner = str(skill.get("owner_user_id") or skill.get("updated_by") or "").strip()
    if owner:
        recipients.append(owner)
    for row in fetch_all(
        conn,
        """
        SELECT user_id
        FROM users
        WHERE is_active IS TRUE
          AND (role = 'admin' OR COALESCE(is_department_head, FALSE) IS TRUE)
        ORDER BY user_id
        """,
    ):
        user_id = str(row.get("user_id") or "").strip()
        if user_id and user_id not in recipients:
            recipients.append(user_id)
    for user_id in recipients:
        notifier(user_id, task_name, {"status": "success", "output": output})


def check_restriction_trigger(
    conn,
    *,
    skill_id: str,
    notifier: AlertNotifier = notify_via_chat,
) -> bool:
    rows = fetch_all(
        conn,
        """
        SELECT a.alert_id, a.resolved_action, a.resolved_at
        FROM nl_authoring_alerts a
        JOIN skill_versions sv ON sv.skill_version_id = a.skill_version_id
        WHERE sv.skill_id = %s
          AND a.resolved_at IS NOT NULL
        ORDER BY a.resolved_at DESC, a.alert_id DESC
        LIMIT 2
        """,
        (skill_id,),
    )
    if len(rows) < 2 or not all(is_non_accept_action(str(row.get("resolved_action") or "")) for row in rows):
        skill = _load_skill_row(conn, skill_id=skill_id)
        return bool(skill.get("publish_restricted"))

    skill = _load_skill_row(conn, skill_id=skill_id)
    if not bool(skill.get("publish_restricted")):
        execute(
            conn,
            "UPDATE skills SET publish_restricted = TRUE, updated_at = %s WHERE skill_id = %s",
            (utc_now_iso(), skill_id),
        )
        _emit_event(
            conn,
            event_type="publish_restricted_enabled",
            skill_id=skill_id,
            payload={"skill_id": skill_id, "recent_alert_ids": [row["alert_id"] for row in rows]},
        )
        _notify_restriction(
            conn,
            skill=skill,
            task_name="NL Authoring Restriction",
            output=f"技能 {skill['skill_name']} 连续两次人工处置非 accept，已自动设置 publish_restricted=true。",
            notifier=notifier,
        )
    return True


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


def _set_skill_status_from_versions(conn, *, skill_id: str) -> str:
    skill = fetch_one(
        conn,
        "SELECT status, archived_at FROM skills WHERE skill_id = %s",
        (skill_id,),
    )
    if skill and (skill.get("status") == "archived" or is_skill_drift(skill)):
        return str(skill.get("status") or "archived")
    published = fetch_one(
        conn,
        "SELECT skill_version_id FROM skill_versions WHERE skill_id = %s AND is_published = 1 LIMIT 1",
        (skill_id,),
    )
    next_status = "published" if published else "draft"
    execute(
        conn,
        "UPDATE skills SET status = %s, updated_at = %s WHERE skill_id = %s",
        (next_status, utc_now_iso(), skill_id),
    )
    return next_status


def resolve_alert(
    conn,
    *,
    alert_id: str,
    action: str,
    note: str,
    resolved_by: str,
    notifier: AlertNotifier = notify_via_chat,
) -> dict:
    alert_probe = fetch_one(
        conn,
        """
        SELECT
          a.alert_id,
          a.skill_version_id,
          a.metric_name,
          a.created_at,
          a.resolved_at,
          sv.skill_id,
          sv.version_label
        FROM nl_authoring_alerts a
        JOIN skill_versions sv ON sv.skill_version_id = a.skill_version_id
        WHERE a.alert_id = %s
        """,
        (alert_id,),
    )
    if not alert_probe:
        raise ValueError("alert_not_found")

    # Align every publish-state mutation on Skill -> Version. Re-read and lock
    # the alert/version after the Skill lock so concurrent resolution remains
    # fail-closed without creating a toggle deadlock.
    skill_id = str(alert_probe["skill_id"])
    locked_skill = fetch_one(
        conn,
        "SELECT skill_id FROM skills WHERE skill_id = %s FOR UPDATE",
        (skill_id,),
    )
    if not locked_skill:
        raise ValueError("skill_not_found")
    alert = fetch_one(
        conn,
        """
        SELECT
          a.alert_id,
          a.skill_version_id,
          a.metric_name,
          a.created_at,
          a.resolved_at,
          sv.skill_id,
          sv.version_label
        FROM nl_authoring_alerts a
        JOIN skill_versions sv ON sv.skill_version_id = a.skill_version_id
        WHERE a.alert_id = %s
        FOR UPDATE OF a, sv
        """,
        (alert_id,),
    )
    if not alert or str(alert.get("skill_id") or "") != skill_id:
        raise ValueError("alert_target_changed")
    if alert.get("resolved_at"):
        raise ValueError("alert_already_resolved")

    action = str(action or "").strip()
    if action not in {"rollback_to_prev", "downgrade_to_draft", "accept_no_action"}:
        raise ValueError("alert_action_invalid")
    note = str(note or "").strip()
    if action == "accept_no_action" and not note:
        raise ValueError("accept_no_action_note_required")

    current_version_id = str(alert["skill_version_id"])
    switched_to_version_id: Optional[str] = None
    next_status: Optional[str] = None
    if action == "rollback_to_prev":
        # Lock the current version row and read its created_at so we can pick
        # a strictly older candidate. Without this, the next query picks the
        # newest sibling by created_at — which may be a *future* unpublished
        # draft v3, causing the rollback to publish an unapproved newer
        # version. Bound rollback to versions with created_at < current.
        current_version_row = fetch_one(
            conn,
            """
            SELECT skill_version_id, created_at
            FROM skill_versions
            WHERE skill_version_id = %s
            FOR UPDATE
            """,
            (current_version_id,),
        )
        if not current_version_row:
            raise ValueError("alert_target_version_not_found")
        current_created_at = current_version_row.get("created_at")

        execute(
            conn,
            "UPDATE skill_versions SET is_published = 0 WHERE skill_version_id = %s",
            (current_version_id,),
        )
        # Prefer a version that was actually published before (method_version
        # is set on publish_version, so a non-null method_version is the
        # strongest signal that this lineage was production-vetted at some
        # point). Fall back to the newest strictly-older sibling only if no
        # previously-published version exists. Either way the candidate must
        # have created_at < current — never roll forward to a newer draft.
        previous = fetch_one(
            conn,
            """
            SELECT skill_version_id
            FROM skill_versions
            WHERE skill_id = %s
              AND skill_version_id <> %s
              AND created_at < %s
              AND method_version IS NOT NULL
            ORDER BY created_at DESC, skill_version_id DESC
            LIMIT 1
            """,
            (skill_id, current_version_id, current_created_at),
        )
        if not previous:
            previous = fetch_one(
                conn,
                """
                SELECT skill_version_id
                FROM skill_versions
                WHERE skill_id = %s
                  AND skill_version_id <> %s
                  AND created_at < %s
                ORDER BY created_at DESC, skill_version_id DESC
                LIMIT 1
                """,
                (skill_id, current_version_id, current_created_at),
            )
        if previous:
            switched_to_version_id = str(previous["skill_version_id"])
            from app.services.skill_normalizer.publish_gate import validate_skill_publish

            validate_skill_publish(
                conn,
                skill_id,
                switched_to_version_id,
                caller="alert_promote_to_published",
                user_id=resolved_by,
                is_admin=True,
            )
            from app.services.skill_service import assert_workflow_v2_publish_route

            # Promotion sets is_published directly, so a V2 Workflow must still
            # satisfy the same saved-version test proof here.
            assert_workflow_v2_publish_route(
                conn,
                skill_id=skill_id,
                version_id=switched_to_version_id,
                caller="alert_promote_to_published",
            )
            execute(
                conn,
                "UPDATE skill_versions SET is_published = 1 WHERE skill_version_id = %s",
                (switched_to_version_id,),
            )
        next_status = _set_skill_status_from_versions(conn, skill_id=skill_id)
    elif action == "downgrade_to_draft":
        execute(
            conn,
            "UPDATE skill_versions SET is_published = 0 WHERE skill_version_id = %s",
            (current_version_id,),
        )
        next_status = _set_skill_status_from_versions(conn, skill_id=skill_id)

    resolved_at = utc_now_iso()
    execute(
        conn,
        """
        UPDATE nl_authoring_alerts
        SET resolved_at = %s,
            resolved_by = %s,
            resolved_action = %s,
            resolve_note = %s
        WHERE alert_id = %s
        """,
        (resolved_at, resolved_by, action, note or None, alert_id),
    )
    restriction_active = check_restriction_trigger(conn, skill_id=skill_id, notifier=notifier)
    _emit_event(
        conn,
        event_type="alert_resolved",
        skill_id=skill_id,
        payload={
            "alert_id": alert_id,
            "action": action,
            "resolved_by": resolved_by,
            "note": note,
            "next_status": next_status,
            "switched_to_version_id": switched_to_version_id,
            "restriction_active": restriction_active,
        },
    )
    return {
        "alert_id": alert_id,
        "skill_id": skill_id,
        "skill_version_id": current_version_id,
        "resolved_at": resolved_at,
        "resolved_by": resolved_by,
        "resolved_action": action,
        "resolve_note": note or None,
        "switched_to_version_id": switched_to_version_id,
        "skill_status": next_status,
        "publish_restricted": restriction_active,
    }


__all__ = [
    "check_restriction_trigger",
    "consume_approval_token",
    "grant_approval_token",
    "lift_restriction",
    "resolve_alert",
]
