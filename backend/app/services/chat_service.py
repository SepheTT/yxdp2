from __future__ import annotations

import logging
import json
import uuid
from typing import Any, Dict, List, Optional

from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso

logger = logging.getLogger(__name__)

_VISIBLE_SESSION_TYPE_FILTER = (
    "AND (cs.session_type IS NULL "
    "OR cs.session_type IN ('chat', 'knowledge_query', 'scheduled_notify', 'pinned_skill', 'patient_record'))"
)

# 删除会话是异步生命周期操作（accepted → deleting_runtime → clearing_projection →
# succeeded，每个状态占一个 reconciler 周期，实测往返 20~40 秒），因此在用户点完
# 删除之后的这段窗口里，Chat 行其实还在。此时任何一次列表刷新——侧边栏会在每次
# 会话列表失效事件时重新拉取——都会把这条会话又显示回来，表现为
# "删除是假删除、刷新又出现"。
# 所以：**有在途删除操作（action='delete' 且尚未终态）的会话不进列表**；
# 万一该操作最终判为 lifecycle_failed，它又会重新可见，用户可以再删一次。
_PENDING_DELETE_FILTER = (
    "AND NOT EXISTS ("
    "SELECT 1 FROM agent_session_lifecycle_operations o "
    "WHERE o.resource_session_id = cs.session_id "
    "AND o.action = 'delete' "
    "AND o.state NOT IN ('succeeded', 'lifecycle_failed'))"
)

_LOCAL_CHAT_TITLE_EDGE_PUNCTUATION = (
    " \t\r\n.,!?;:，。！？；：、…—-_~～·`'\"“”‘’"
    "（）()[]【】{}《》<>「」『』"
)


def derive_local_chat_title(question: Any) -> str:
    """Derive a bounded deterministic title without any model or logging."""
    normalized = " ".join(str(question or "").split())
    normalized = normalized.strip(_LOCAL_CHAT_TITLE_EDGE_PUNCTUATION)
    return normalized[:20] or "新对话"


def update_fast_chat_title_if_default(session_id: str, question: str) -> None:
    """Best-effort atomic local title update for the first Fast turn."""
    try:
        title = derive_local_chat_title(question)
        with get_conn() as conn:
            execute(
                conn,
                """
                UPDATE chat_sessions
                   SET title = %s, updated_at = %s
                 WHERE session_id = %s
                   AND message_count <= 1
                   AND (title IS NULL OR BTRIM(title) IN ('', '新对话'))
                """,
                (title, utc_now_iso(), session_id),
            )
            conn.commit()
        logger.info("Updated local Fast title for session %s", session_id)
    except Exception:
        logger.debug(
            "Failed to update local Fast title for session %s",
            session_id,
            exc_info=True,
        )


def _default_skill_status_sql(session_alias: str = "cs") -> str:
    """Shared CASE expression for default_skill_status.

    A default skill is only "active" when the session owner can still resolve it
    through the same access rules used by execute_run_skill():
    - published general_flexible skill
    - visible via owner/system distribution/current-user install predicates
    """
    return f"""
        CASE
            WHEN {session_alias}.default_skill_id IS NULL THEN NULL
            WHEN s.skill_id IS NULL
                 OR s.status != 'published'
                 OR NULLIF(BTRIM(s.archived_at), '') IS NOT NULL
                 OR s.execution_profile != 'general_flexible' THEN 'unavailable'
            WHEN (
                COALESCE(s.owner_user_id, s.updated_by, '') = {session_alias}.user_id
                OR s.visibility_scope = 'system'
                OR EXISTS (
                    SELECT 1
                    FROM skill_installs si
                    WHERE si.installed_skill_id = {session_alias}.default_skill_id
                      AND si.user_id = {session_alias}.user_id
                      AND si.status = 'active'
                )
            ) THEN 'active'
            ELSE 'unavailable'
        END
    """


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
            from app.llm.registry_runtime import (
                post_chat_completion,
                visible_output_recovery_budget_from_response,
            )

            initial_max_tokens = 128
            data = post_chat_completion(
                task_name="chat_title",
                source_context={"source_kind": "chat_session", "source_id": session_id, "session_id": session_id},
                messages=[{"role": "user", "content": prompt}],
                max_tokens=initial_max_tokens,
                temperature=0.3,
                timeout=15.0,
            )
            recovery_budget = visible_output_recovery_budget_from_response(
                data,
                requested_max_tokens=initial_max_tokens,
            )
            if recovery_budget is not None:
                data = post_chat_completion(
                    task_name="chat_title",
                    source_context={"source_kind": "chat_session", "source_id": session_id, "session_id": session_id},
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=recovery_budget,
                    temperature=0.3,
                    timeout=15.0,
                )
            title = data["choices"][0]["message"]["content"].strip()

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
    default_skill_id: Optional[str] = None,
    document_context: Optional[dict[str, Any]] = None,
    runtime_kind: str = "legacy",
    session_type: str = "chat",
) -> dict[str, Any]:
    if session_type not in {"chat", "knowledge_query", "patient_record"}:
        raise ValueError("chat_session_type_invalid")
    session_id = str(uuid.uuid4())
    now = utc_now_iso()
    display_title = title or "新对话"
    execute(
        conn,
        """
        INSERT INTO chat_sessions(
            session_id, title, user_id, model_name, status,
            message_count, default_skill_id, document_context_json,
            runtime_kind,runtime_lifecycle_state,runtime_assigned_at,session_type,created_at, updated_at
        )
        VALUES (%s, %s, %s, %s, 'active', 0, %s, %s, %s, 'open', %s, %s, %s, %s)
        """,
        (
            session_id, display_title, user_id, model_name, default_skill_id,
            json.dumps(document_context, ensure_ascii=False) if document_context else None,
            runtime_kind, now if runtime_kind == "pi_v1" else None,
            session_type, now, now,
        ),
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
        "default_skill_id": default_skill_id,
        "default_skill_name": None,
        "default_skill_status": "active" if default_skill_id else None,
        "document_context_json": json.dumps(document_context, ensure_ascii=False) if document_context else None,
        "session_type": session_type,
        "runtime_kind": runtime_kind,
        "runtime_lifecycle_state": "open",
        "runtime_assigned_at": now if runtime_kind == "pi_v1" else None,
        "created_at": now,
        "updated_at": now,
    }


def patient_record_session_titles(conn, items):
    """Display legacy default titles without rewriting history or custom titles."""
    import re
    from app.services.patient_record_chat import patient_record_chat_title
    ids = [item['session_id'] for item in items if item.get('session_type') == 'patient_record'
           and re.fullmatch(r'病历 · 第 \d+ 版', item.get('title') or '')]
    if not ids:
        return items
    rows = fetch_all(conn, """SELECT b.session_id,e.encounter_id,e.encounter_time,v.upload_sequence
        FROM chat_patient_record_bindings b JOIN encounters e ON e.encounter_id=b.encounter_id
        JOIN encounter_versions v ON v.version_id=b.version_id
        WHERE b.session_id=ANY(%s) AND b.is_bound IS TRUE""", (ids,))
    titles = {row['session_id']: patient_record_chat_title(row, row) for row in rows}
    return [{**item, 'title': titles.get(item['session_id'], item['title'])} for item in items]


def list_sessions(
    conn,
    user_id: str = "default",
    limit: int = 50,
    offset: int = 0,
    q: str | None = None,
    current_user: Any = None,
) -> dict[str, Any]:
    if q is not None:
        return _search_sessions(conn, user_id=user_id, q=q, limit=limit, current_user=current_user)
    # Include pinned_skill sessions now that they share the /chat URL with regular chats.
    total_row = fetch_one(
        conn,
        f"""
        SELECT COUNT(*) AS cnt FROM chat_sessions cs
        WHERE cs.user_id = %s AND cs.status IN ('active', 'idle') {_VISIBLE_SESSION_TYPE_FILTER} {_PENDING_DELETE_FILTER}
        """,
        (user_id,),
    )
    total = (total_row or {}).get("cnt", 0)
    items = fetch_all(
        conn,
        f"""
        SELECT cs.session_id, cs.title, cs.user_id, cs.model_name, cs.session_type, cs.status,
               cs.message_count, cs.last_message_at, cs.created_at, cs.updated_at,
               cs.runtime_kind,cs.runtime_lifecycle_state,cs.runtime_assigned_at::text AS runtime_assigned_at,
               cs.default_skill_id,
               s.skill_name AS default_skill_name,
               {_default_skill_status_sql("cs")} AS default_skill_status
        FROM chat_sessions cs
        LEFT JOIN skills s ON s.skill_id = cs.default_skill_id
        WHERE cs.user_id = %s AND cs.status IN ('active', 'idle') {_VISIBLE_SESSION_TYPE_FILTER} {_PENDING_DELETE_FILTER}
        ORDER BY cs.updated_at DESC
        LIMIT %s OFFSET %s
        """,
        (user_id, limit, offset),
    )
    return {"items": patient_record_session_titles(conn, items), "total": total}


def _search_sessions(conn, *, user_id: str, q: str, limit: int, current_user: Any) -> dict[str, Any]:
    """Literal substring search of the existing owner's visible conversation list.

    No global COUNT: return a bounded page and an explicit has_more signal.
    The existing (session_id, seq) index bounds message work to each owner session.
    """
    query = q.strip()
    if not query:
        return {"items": [], "total": 0, "has_more": False}
    if len(query) > 200:
        raise ValueError("搜索词最多 200 个字")
    limit = max(1, min(int(limit), 100))
    pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    # Transaction local: a large history cannot occupy a request indefinitely.
    execute(conn, "SET LOCAL statement_timeout = '3s'")
    items = []
    offset = 0
    while len(items) <= limit:
        rows = fetch_all(conn, f"""
            SELECT cs.session_id, cs.title, cs.user_id, cs.model_name, cs.session_type,
                   cs.status, cs.message_count, cs.last_message_at, cs.created_at, cs.updated_at,
                   hit.message_id AS matched_message_id, hit.created_at AS matched_at,
                   CASE WHEN hit.message_id IS NULL THEN left(cs.title, 200)
                        ELSE hit.snippet END AS match_snippet
            FROM chat_sessions cs
            LEFT JOIN LATERAL (
                SELECT m.message_id, m.created_at,
                       substr(m.content, greatest(1, strpos(lower(m.content), lower(%s)) - %s), 200) AS snippet
                FROM chat_messages m
                WHERE m.session_id = cs.session_id AND m.role IN ('user', 'assistant')
                  AND m.message_type = 'text' AND m.content ILIKE %s
                ORDER BY m.seq DESC LIMIT 1
            ) hit ON TRUE
            WHERE cs.user_id = %s AND cs.status IN ('active', 'idle')
              AND cs.message_count > 0 {_VISIBLE_SESSION_TYPE_FILTER}
              AND (cs.title ILIKE %s OR hit.message_id IS NOT NULL)
            ORDER BY cs.updated_at DESC, cs.session_id
            LIMIT %s OFFSET %s
        """, (query, min(60, 200 - len(query)), pattern, user_id, pattern, limit + 1, offset))
        for row in rows:
            if row.get("session_type") == "patient_record":
                # History uses this same per-call authorization, including revoked scopes.
                from fastapi import HTTPException
                from app.services.patient_record_chat import binding
                if current_user is None:
                    continue
                try:
                    binding(conn, row["session_id"], current_user)
                except HTTPException as exc:
                    if exc.status_code in (403, 404, 409):
                        continue
                    raise
            items.append(row)
            if len(items) > limit:
                break
        if len(rows) < limit + 1:
            break
        offset += len(rows)
    return {"items": patient_record_session_titles(conn, items[:limit]), "total": min(len(items), limit), "has_more": len(items) > limit}


def get_session(conn, session_id: str) -> Optional[dict[str, Any]]:
    return fetch_one(
        conn,
        f"""
        SELECT cs.session_id, cs.title, cs.user_id, cs.model_name, cs.status,
               cs.message_count, cs.last_message_at, cs.metrics_json,
               cs.runtime_kind,cs.runtime_lifecycle_state,cs.runtime_assigned_at::text AS runtime_assigned_at,
               cs.session_type, cs.pinned_skill_id, cs.pinned_inputs_json,
               cs.document_context_json, cs.source_qa_preferences,
               cs.controlled_publication_contract_json,
               cs.controlled_publication_contract_hash,
               cs.controlled_publication_enrolled_at::text AS controlled_publication_enrolled_at,
               cs.default_skill_id,
               s.skill_name AS default_skill_name,
               {_default_skill_status_sql("cs")} AS default_skill_status,
               cs.created_at, cs.updated_at
        FROM chat_sessions cs
        LEFT JOIN skills s ON s.skill_id = cs.default_skill_id
        WHERE cs.session_id = %s
        """,
        (session_id,),
    )


def set_session_default_skill(
    conn,
    session_id: str,
    skill_id: Optional[str],
) -> Optional[dict[str, Any]]:
    """Update chat_sessions.default_skill_id. Use None to clear."""
    execute(
        conn,
        """
        UPDATE chat_sessions
        SET default_skill_id = %s,
            updated_at = %s
        WHERE session_id = %s
        """,
        (skill_id, utc_now_iso(), session_id),
    )
    conn.commit()
    return get_session(conn, session_id)


def get_session_messages_core(
    conn,
    session_id: str,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Return CoreMessage rows (chat_messages raw rows). Behavior contract unchanged.

    Used by both:
    - LLM main loop (POST /chat), via build_core_messages_for_llm()
    - GET /sessions/{id}, via build_session_ui_messages()

    The SELECT list may be extended with non-breaking columns (e.g. artifact_ids_json)
    so long as the LLM path doesn't consume those columns. LLM path must remain
    untouched in its semantics.
    """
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
                   artifact_json, artifact_ids_json
            FROM chat_messages
            WHERE session_id = %s
            ORDER BY seq DESC
            LIMIT %s
        ) recent
        ORDER BY recent.seq ASC
        """,
        (session_id, limit),
    )


def build_session_ui_messages(
    conn,
    session_id: str,
    *,
    limit: int = 200,
    artifacts_enabled: bool = False,
    document_feedback_user_id: str | None = None,
    evidence_display_is_admin: bool = False,
) -> list[dict[str, Any]]:
    """Unified entry point for GET /sessions/{id} messages.

    1. Fetch CoreMessage rows via get_session_messages_core() (contract unchanged).
    2. When artifacts_enabled, batch-lookup session_artifacts for both message-based
       (AI-generated, by source_message_id) and run-based (run_skill, by source_run_id) sources.
    3. Delegate conversion + row-level injection to the (pure) adapter.

    The LLM main loop does NOT call this function — it continues to call
    get_session_messages_core() directly and feed CoreMessage rows into
    build_core_messages_for_llm().
    """
    from app.services.chat_message_adapter import core_to_ui_messages

    core_msgs = get_session_messages_core(conn, session_id, limit=limit)

    artifact_lookup: dict[str, dict[str, list[dict]]] = {"by_msg": {}, "by_run": {}}
    if artifacts_enabled and core_msgs:
        from app.services import session_artifact_service as sas
        from app.services.chat_artifact_metrics import emit_artifact_metric

        msg_ids = [r["message_id"] for r in core_msgs if r.get("message_id")]
        run_ids = _extract_run_ids_from_tool_results(core_msgs)

        if msg_ids:
            artifact_lookup["by_msg"] = sas.batch_lookup_metas_by_message_ids(
                conn, msg_ids
            )
        if run_ids:
            artifact_lookup["by_run"] = sas.batch_lookup_metas_by_run_ids(
                conn, run_ids
            )
        # A Default Agent final message owns validated child artifact references,
        # not the child's source_run_id. Hydrate those references from this
        # session's durable rows; never trust copied titles or cross-session IDs.
        projected_ids_by_msg: dict[str, list[str]] = {}
        for row in core_msgs:
            if row.get("role") != "assistant" or not row.get("message_id"):
                continue
            raw = row.get("artifact_json")
            try:
                payload = json.loads(raw) if isinstance(raw, str) else raw
            except (ValueError, TypeError):
                continue
            if not isinstance(payload, dict):
                continue
            metas = payload.get("artifact_metas")
            if not isinstance(metas, list):
                continue
            ids = [
                meta["artifact_id"] for meta in metas
                if isinstance(meta, dict)
                and isinstance(meta.get("artifact_id"), str) and meta["artifact_id"]
            ]
            if ids:
                projected_ids_by_msg[row["message_id"]] = ids
        if projected_ids_by_msg:
            durable = fetch_all(
                conn,
                "SELECT * FROM session_artifacts WHERE session_id=%s AND artifact_id=ANY(%s)",
                (session_id, list({aid for ids in projected_ids_by_msg.values() for aid in ids})),
            )
            by_id = {row["artifact_id"]: sas._artifact_row_to_meta(row) for row in durable}
            for message_id, ids in projected_ids_by_msg.items():
                existing = artifact_lookup["by_msg"].setdefault(message_id, [])
                seen = {meta["artifact_id"] for meta in existing}
                for aid in ids:
                    if aid in by_id and aid not in seen:
                        existing.append(by_id[aid])
                        seen.add(aid)
        synthesized_total = sum(len(v) for v in artifact_lookup["by_msg"].values()) + sum(
            len(v) for v in artifact_lookup["by_run"].values()
        )
        if synthesized_total:
            emit_artifact_metric(
                "artifact_adapter_synthesis_total",
                value=synthesized_total,
                tags={
                    "message_sources": len(artifact_lookup["by_msg"]),
                    "run_sources": len(artifact_lookup["by_run"]),
                },
                session_id=session_id,
            )

    document_feedback_lookup: dict[str, dict[str, Any]] = {}
    if document_feedback_user_id:
        from app.services.document_grounded_chat_service import list_document_message_feedback

        document_feedback_lookup = list_document_message_feedback(
            conn,
            session_id=session_id,
            reported_by=document_feedback_user_id,
        )

    evidence_display_lookup = {}
    if document_feedback_user_id:
        from app.services.chat_evidence_display_service import build_evidence_display_lookup

        evidence_display_lookup = build_evidence_display_lookup(
            conn, core_msgs, session_id=session_id, user_id=document_feedback_user_id,
            is_admin=evidence_display_is_admin,
        )
    return core_to_ui_messages(
        core_msgs,
        artifacts_enabled=artifacts_enabled,
        artifact_lookup=artifact_lookup,
        document_feedback_lookup=document_feedback_lookup,
        evidence_display_lookup=evidence_display_lookup,
    )


def _extract_run_ids_from_tool_results(
    core_messages: list[dict[str, Any]],
) -> list[str]:
    """Pull run_id values out of stored run_skill tool_result_json payloads."""
    import json as _json

    run_ids: list[str] = []
    seen: set[str] = set()
    for row in core_messages:
        if row.get("message_type") != "tool_result":
            continue
        raw = row.get("tool_result_json") or row.get("content")
        if not raw:
            continue
        try:
            payload = _json.loads(raw) if isinstance(raw, str) else raw
        except (ValueError, TypeError):
            continue
        if not isinstance(payload, dict):
            continue
        rid = payload.get("run_id")
        if rid and isinstance(rid, str) and rid not in seen:
            seen.add(rid)
            run_ids.append(rid)
    return run_ids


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


def delete_visible_sessions(conn, user_id: str) -> int:
    deleted = fetch_all(
        conn,
        f"""
        DELETE FROM chat_sessions AS cs
        WHERE cs.user_id = %s
          AND cs.status IN ('active', 'idle')
          {_VISIBLE_SESSION_TYPE_FILTER}
        RETURNING cs.session_id
        """,
        (user_id,),
    )
    conn.commit()
    return len(deleted)


def append_message(
    conn,
    session_id: str,
    role: str,
    content: str,
    message_type: str = "text",
    commit: bool = True,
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

    client_message_id = meta.get("client_message_id")
    if client_message_id:
        existing = fetch_one(
            conn,
            """SELECT * FROM chat_messages
                 WHERE session_id=%s AND client_message_id=%s""",
            (session_id, client_message_id),
        )
        if existing is not None:
            if existing.get("role") != role or str(existing.get("content") or "") != content:
                raise ValueError("client_message_id_conflict")
            if commit: conn.commit()
            return {**existing, "_deduplicated": True}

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
            token_count, duration_ms, model_name, client_message_id,
            runtime_session_id,runtime_ref_id,runtime_cursor_epoch,runtime_event_seq,created_at,
            artifact_json
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            message_id, session_id, next_seq, role, message_type, content,
            meta.get("tool_call_id"), meta.get("tool_name"), meta.get("tool_args_json"), meta.get("tool_result_json"),
            meta.get("attachment_ids_json"), meta.get("attachment_snapshot_json"), meta.get("referenced_ids_json"),
            meta.get("token_count"), meta.get("duration_ms"), meta.get("model_name"), client_message_id,
            meta.get("runtime_session_id"),meta.get("runtime_ref_id"),meta.get("runtime_cursor_epoch"),meta.get("runtime_event_seq"),now,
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
    if commit: conn.commit()

    return {
        "message_id": message_id,
        "session_id": session_id,
        "seq": next_seq,
        "role": role,
        "message_type": message_type,
        "content": content,
        "created_at": now,
        "_deduplicated": False,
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
        ON CONFLICT DO NOTHING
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
    skill_row = fetch_one(conn, "SELECT skill_name FROM skills WHERE skill_id = %s", (skill_id,))
    initial_title = (skill_row or {}).get("skill_name") or "技能对话"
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
        (session_id, initial_title, user_id, model_name, skill_id, now, now),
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
          AND session_type = 'pinned_skill' AND status IN ('active', 'idle')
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
              AND session_type = 'pinned_skill' AND status IN ('active', 'idle')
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
