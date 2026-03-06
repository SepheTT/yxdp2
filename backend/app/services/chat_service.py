from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso

logger = logging.getLogger(__name__)


def create_session(
    conn,
    user_id: str = "default",
    title: str = "",
    model_name: Optional[str] = None,
) -> dict[str, Any]:
    session_id = str(uuid.uuid4())
    now = utc_now_iso()
    display_title = title or "新对话"
    execute(
        conn,
        """
        INSERT INTO chat_sessions(session_id, title, user_id, model_name, status, message_count, created_at, updated_at)
        VALUES (%s, %s, %s, %s, 'active', 0, %s, %s)
        """,
        (session_id, display_title, user_id, model_name, now, now),
    )
    conn.commit()
    return {
        "session_id": session_id,
        "title": display_title,
        "user_id": user_id,
        "model_name": model_name,
        "status": "active",
        "message_count": 0,
        "last_message_at": None,
        "created_at": now,
        "updated_at": now,
    }


def list_sessions(
    conn,
    user_id: str = "default",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    total_row = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM chat_sessions WHERE user_id = %s AND status = 'active'",
        (user_id,),
    )
    total = (total_row or {}).get("cnt", 0)
    items = fetch_all(
        conn,
        """
        SELECT session_id, title, user_id, model_name, status,
               message_count, last_message_at, created_at, updated_at
        FROM chat_sessions
        WHERE user_id = %s AND status = 'active'
        ORDER BY updated_at DESC
        LIMIT %s OFFSET %s
        """,
        (user_id, limit, offset),
    )
    return {"items": items, "total": total}


def get_session(conn, session_id: str) -> Optional[dict[str, Any]]:
    return fetch_one(
        conn,
        """
        SELECT session_id, title, user_id, model_name, status,
               message_count, last_message_at, created_at, updated_at
        FROM chat_sessions
        WHERE session_id = %s
        """,
        (session_id,),
    )


def get_session_messages_core(
    conn,
    session_id: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    # Subquery: fetch the most recent N messages (DESC), then re-sort ASC
    # so the caller always gets chronological order with the newest context.
    return fetch_all(
        conn,
        """
        SELECT * FROM (
            SELECT message_id, session_id, seq, role, message_type, content,
                   tool_call_id, tool_name, tool_args_json, tool_result_json,
                   attachment_ids_json, attachment_snapshot_json, referenced_ids_json,
                   token_count, duration_ms, model_name, created_at
            FROM chat_messages
            WHERE session_id = %s
            ORDER BY seq DESC
            LIMIT %s
        ) recent
        ORDER BY recent.seq ASC
        """,
        (session_id, limit),
    )


def update_session(conn, session_id: str, **fields: Any) -> Optional[dict[str, Any]]:
    allowed = {"title", "status", "model_name"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if not updates:
        return get_session(conn, session_id)

    updates["updated_at"] = utc_now_iso()
    set_clauses = ", ".join(f"{k} = %s" for k in updates)
    params = tuple(updates.values()) + (session_id,)
    execute(
        conn,
        f"UPDATE chat_sessions SET {set_clauses} WHERE session_id = %s",
        params,
    )
    conn.commit()
    return get_session(conn, session_id)


def delete_session(conn, session_id: str) -> None:
    execute(conn, "DELETE FROM chat_messages WHERE session_id = %s", (session_id,))
    execute(conn, "DELETE FROM chat_sessions WHERE session_id = %s", (session_id,))
    conn.commit()


def append_message(
    conn,
    session_id: str,
    role: str,
    content: str,
    message_type: str = "text",
    **meta: Any,
) -> dict[str, Any]:
    """Append a message with atomic seq assignment using FOR UPDATE row lock."""
    message_id = str(uuid.uuid4())
    now = utc_now_iso()

    # 1. Lock session row
    fetch_one(
        conn,
        "SELECT session_id FROM chat_sessions WHERE session_id = %s FOR UPDATE",
        (session_id,),
    )

    # 2. Assign seq
    seq_row = fetch_one(
        conn,
        "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM chat_messages WHERE session_id = %s",
        (session_id,),
    )
    next_seq = (seq_row or {}).get("next_seq", 1)

    # 3. Insert message
    execute(
        conn,
        """
        INSERT INTO chat_messages(
            message_id, session_id, seq, role, message_type, content,
            tool_call_id, tool_name, tool_args_json, tool_result_json,
            attachment_ids_json, attachment_snapshot_json, referenced_ids_json,
            token_count, duration_ms, model_name, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            message_id, session_id, next_seq, role, message_type, content,
            meta.get("tool_call_id"), meta.get("tool_name"), meta.get("tool_args_json"), meta.get("tool_result_json"),
            meta.get("attachment_ids_json"), meta.get("attachment_snapshot_json"), meta.get("referenced_ids_json"),
            meta.get("token_count"), meta.get("duration_ms"), meta.get("model_name"), now,
        ),
    )

    # 4. Update session counters
    execute(
        conn,
        """
        UPDATE chat_sessions
        SET message_count = message_count + 1,
            last_message_at = %s,
            updated_at = %s
        WHERE session_id = %s
        """,
        (now, now, session_id),
    )
    conn.commit()

    return {
        "message_id": message_id,
        "session_id": session_id,
        "seq": next_seq,
        "role": role,
        "message_type": message_type,
        "content": content,
        "created_at": now,
    }
