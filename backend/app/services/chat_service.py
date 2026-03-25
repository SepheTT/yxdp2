from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, List, Optional

from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso

logger = logging.getLogger(__name__)


def auto_generate_title(session_id: str, first_message: str) -> None:
    """Fire-and-forget: generate a short title from the first user message via LLM.

    Runs in a background thread. Failures are silently logged — never blocks the main flow.
    """
    try:
        from app.llm.client import LLMClient

        client = LLMClient()
        prompt = (
            "根据用户的第一条消息，生成一个简短的对话标题（不超过10个字）。\n"
            "只输出标题文本，不要加引号、句号或其他格式。\n\n"
            f"用户消息：{first_message[:200]}"
        )

        if client.settings.llm_mock_mode or not client.settings.llm_enabled:
            title = first_message[:10].strip() or "新对话"
        else:
            import httpx
            from app.llm.client import _chat_completions_url

            url = _chat_completions_url(client.settings.llm_api_base)
            resp = httpx.post(
                url,
                json={
                    "model": client.settings.llm_model_name,
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 30,
                    "temperature": 0.3,
                },
                headers={"Authorization": f"Bearer {client.settings.llm_api_key}"},
                timeout=15.0,
            )
            resp.raise_for_status()
            title = resp.json()["choices"][0]["message"]["content"].strip()

        # Sanitize: strip quotes, limit length
        title = title.strip("\"'""''「」").strip()
        if not title:
            return
        if len(title) > 30:
            title = title[:30]

        with get_conn() as conn:
            update_session(conn, session_id, title=title)

        logger.info("Auto-generated title for session %s: %s", session_id, title)
    except Exception:
        logger.debug("Failed to auto-generate title for session %s", session_id, exc_info=True)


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
    # Exclude pinned_skill sessions from normal chat list
    type_filter = "AND (session_type IS NULL OR session_type IN ('chat', 'scheduled_notify'))"
    total_row = fetch_one(
        conn,
        f"SELECT COUNT(*) AS cnt FROM chat_sessions WHERE user_id = %s AND status = 'active' {type_filter}",
        (user_id,),
    )
    total = (total_row or {}).get("cnt", 0)
    items = fetch_all(
        conn,
        f"""
        SELECT session_id, title, user_id, model_name, session_type, status,
               message_count, last_message_at, created_at, updated_at
        FROM chat_sessions
        WHERE user_id = %s AND status = 'active' {type_filter}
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
               message_count, last_message_at, metrics_json,
               session_type, pinned_skill_id, pinned_inputs_json,
               created_at, updated_at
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
                   token_count, duration_ms, model_name, created_at,
                   artifact_json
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
            token_count, duration_ms, model_name, created_at,
            artifact_json
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            message_id, session_id, next_seq, role, message_type, content,
            meta.get("tool_call_id"), meta.get("tool_name"), meta.get("tool_args_json"), meta.get("tool_result_json"),
            meta.get("attachment_ids_json"), meta.get("attachment_snapshot_json"), meta.get("referenced_ids_json"),
            meta.get("token_count"), meta.get("duration_ms"), meta.get("model_name"), now,
            meta.get("artifact_json"),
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


def append_tool_result_if_absent(
    conn,
    session_id: str,
    role: str,
    content: str,
    **meta: Any,
) -> bool:
    """Idempotent tool_result writer. Returns True if actually inserted.

    Uses INSERT ... ON CONFLICT DO NOTHING against the partial unique index
    on (tool_call_id) WHERE message_type='tool_result'. If a tool_result
    already exists for this tool_call_id, the insert is silently skipped
    and session counters are not updated.
    """
    tool_call_id = meta.get("tool_call_id")
    if not tool_call_id:
        raise ValueError("tool_call_id is required for append_tool_result_if_absent")

    message_id = str(uuid.uuid4())
    now = utc_now_iso()

    # Lock session row for seq assignment
    fetch_one(
        conn,
        "SELECT session_id FROM chat_sessions WHERE session_id = %s FOR UPDATE",
        (session_id,),
    )

    seq_row = fetch_one(
        conn,
        "SELECT COALESCE(MAX(seq), 0) + 1 AS next_seq FROM chat_messages WHERE session_id = %s",
        (session_id,),
    )
    next_seq = (seq_row or {}).get("next_seq", 1)

    # ON CONFLICT DO NOTHING — idempotent against partial unique index
    cur = conn.execute(
        """
        INSERT INTO chat_messages(
            message_id, session_id, seq, role, message_type, content,
            tool_call_id, tool_name, tool_args_json, tool_result_json,
            token_count, duration_ms, model_name, created_at
        ) VALUES (%s, %s, %s, %s, 'tool_result', %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (session_id, tool_call_id) WHERE message_type = 'tool_result' DO NOTHING
        """,
        (
            message_id, session_id, next_seq, role, content,
            tool_call_id, meta.get("tool_name"), meta.get("tool_args_json"), meta.get("tool_result_json"),
            meta.get("token_count"), meta.get("duration_ms"), meta.get("model_name"), now,
        ),
    )
    inserted = cur.rowcount > 0

    if inserted:
        execute(
            conn,
            """
            UPDATE chat_sessions
            SET message_count = message_count + 1,
                last_message_at = %s, updated_at = %s
            WHERE session_id = %s
            """,
            (now, now, session_id),
        )

    conn.commit()
    return inserted


# ─── Pinned skill sessions ────────────────────────────────────────────


def create_pinned_session(
    conn,
    user_id: str,
    skill_id: str,
    *,
    model_name: Optional[str] = None,
) -> dict[str, Any]:
    """Create a new pinned_skill session for a specific skill."""
    session_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO chat_sessions(
            session_id, title, user_id, model_name, status,
            session_type, pinned_skill_id,
            message_count, created_at, updated_at
        )
        VALUES (%s, %s, %s, %s, 'active', 'pinned_skill', %s, 0, %s, %s)
        """,
        (session_id, "技能对话", user_id, model_name, skill_id, now, now),
    )
    conn.commit()
    return get_session(conn, session_id)  # type: ignore[return-value]


def resolve_pinned_session(
    conn,
    user_id: str,
    skill_id: str,
    *,
    model_name: Optional[str] = None,
) -> dict[str, Any]:
    """Find or create the active pinned session for a user + skill.

    Uses the unique index uq_chat_sessions_user_active_pinned_skill to
    guarantee at most one active pinned session per user per skill.
    On unique constraint violation (concurrent create), retries once.
    """
    existing = fetch_one(
        conn,
        """
        SELECT session_id FROM chat_sessions
        WHERE user_id = %s AND pinned_skill_id = %s
          AND session_type = 'pinned_skill' AND status = 'active'
        ORDER BY updated_at DESC LIMIT 1
        """,
        (user_id, skill_id),
    )
    if existing:
        return get_session(conn, existing["session_id"])  # type: ignore[return-value]

    try:
        return create_pinned_session(conn, user_id, skill_id, model_name=model_name)
    except Exception:
        # Unique index conflict — another request created it concurrently
        conn.rollback()
        existing = fetch_one(
            conn,
            """
            SELECT session_id FROM chat_sessions
            WHERE user_id = %s AND pinned_skill_id = %s
              AND session_type = 'pinned_skill' AND status = 'active'
            ORDER BY updated_at DESC LIMIT 1
            """,
            (user_id, skill_id),
        )
        if existing:
            return get_session(conn, existing["session_id"])  # type: ignore[return-value]
        raise


def archive_session(conn, session_id: str) -> None:
    """Archive a session (set status to 'archived')."""
    execute(
        conn,
        "UPDATE chat_sessions SET status = 'archived', updated_at = %s WHERE session_id = %s",
        (utc_now_iso(), session_id),
    )
    conn.commit()
