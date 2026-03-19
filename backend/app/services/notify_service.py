"""Notification service for scheduled task results.

V1: Chat notification only (writes to a dedicated notification session).
Webhook support deferred to future version.
"""
from __future__ import annotations

import logging

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, utc_now_iso

logger = logging.getLogger(__name__)

_NOTIFY_SESSION_TITLE = "📋 定时任务通知"
_NOTIFY_SESSION_TYPE = "scheduled_notify"


def notify_via_chat(user_id: str, task_name: str, result: dict) -> None:
    """Send task result as a message in the user's notification session.

    Creates the notification session if it doesn't exist.
    Skips silently if FEATURE_CHAT is disabled.
    """
    settings = get_settings()
    if not settings.feature_chat:
        logger.warning("FEATURE_CHAT disabled, skipping notification for task '%s'", task_name)
        return

    try:
        with get_conn() as conn:
            session_id = _get_or_create_notify_session(conn, user_id)

            status = result.get("status", "unknown")
            if status == "success":
                output = result.get("output", "")
                content = f"定时任务「{task_name}」执行完成\n\n{output[:2000]}"
            else:
                error = result.get("error", "unknown")
                content = f"定时任务「{task_name}」执行失败\n\n错误：{error}"

            from app.services.chat_service import append_message
            append_message(conn, session_id, "assistant", content)

    except Exception:
        logger.exception("Failed to send chat notification for task '%s'", task_name)


def _get_or_create_notify_session(conn, user_id: str) -> str:
    """Get or create the user's notification session."""
    row = fetch_one(
        conn,
        """SELECT session_id FROM chat_sessions
           WHERE user_id = %s AND session_type = %s AND status = 'active'
           ORDER BY created_at DESC LIMIT 1""",
        (user_id, _NOTIFY_SESSION_TYPE),
    )
    if row:
        return row["session_id"]

    # Create new notification session
    import uuid
    session_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO chat_sessions(
            session_id, title, user_id, session_type,
            status, message_count, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, 'active', 0, %s, %s)""",
        (session_id, _NOTIFY_SESSION_TITLE, user_id, _NOTIFY_SESSION_TYPE, now, now),
    )
    conn.commit()
    logger.info("Created notification session %s for user %s", session_id, user_id)
    return session_id
