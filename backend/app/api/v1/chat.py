from __future__ import annotations

import logging
import time
from typing import AsyncGenerator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from app.core.config import get_settings
from app.core.database import get_conn
from app.llm.chat_stream import stream_chat_completion
from app.llm.data_stream_format import (
    data_stream_headers,
    format_data_part,
    format_finish,
    format_text_delta,
)
from app.schemas.chat import (
    ChatSessionResponse,
    CreateSessionRequest,
    SendMessageRequest,
    UpdateSessionRequest,
)
from app.services.chat_message_adapter import (
    build_core_messages_for_llm,
    core_to_ui_messages,
)
from app.services.chat_service import (
    append_message,
    create_session,
    delete_session,
    get_session,
    get_session_messages_core,
    list_sessions,
    update_session,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/chat", tags=["chat"])

_SYSTEM_PROMPT = (
    "你是药学点评系统的 AI 助手。你可以回答关于药物、临床指南、用药审查等问题。"
    "请用中文回复，回答时尽量简洁准确。"
)


@router.post("/sessions", response_model=ChatSessionResponse)
def api_create_session(req: CreateSessionRequest):
    with get_conn() as conn:
        session = create_session(conn, title=req.title, model_name=req.model_name)
    return session


@router.get("/sessions")
def api_list_sessions(limit: int = 50, offset: int = 0):
    with get_conn() as conn:
        return list_sessions(conn, limit=limit, offset=offset)


@router.get("/sessions/{session_id}")
def api_get_session(session_id: str):
    with get_conn() as conn:
        session = get_session(conn, session_id)
        if not session:
            raise HTTPException(404, "Session not found")
        core_msgs = get_session_messages_core(conn, session_id, limit=200)
    ui_msgs = core_to_ui_messages(core_msgs)
    return {**session, "messages": ui_msgs}


@router.patch("/sessions/{session_id}", response_model=ChatSessionResponse)
def api_update_session(session_id: str, req: UpdateSessionRequest):
    with get_conn() as conn:
        session = get_session(conn, session_id)
        if not session:
            raise HTTPException(404, "Session not found")
        updated = update_session(conn, session_id, title=req.title, status=req.status)
    return updated


@router.delete("/sessions/{session_id}", status_code=204)
def api_delete_session(session_id: str):
    with get_conn() as conn:
        session = get_session(conn, session_id)
        if not session:
            raise HTTPException(404, "Session not found")
        delete_session(conn, session_id)
    return None


@router.post("/sessions/{session_id}/messages")
async def api_send_message(session_id: str, req: SendMessageRequest):
    settings = get_settings()

    # Save user message
    with get_conn() as conn:
        session = get_session(conn, session_id)
        if not session:
            raise HTTPException(404, "Session not found")
        append_message(conn, session_id, "user", req.content)

    # Build LLM messages
    with get_conn() as conn:
        core_history = get_session_messages_core(
            conn, session_id, limit=settings.chat_max_history_messages
        )
    llm_messages = build_core_messages_for_llm(_SYSTEM_PROMPT, core_history, "")

    async def generate() -> AsyncGenerator[str, None]:
        full_text: list[str] = []
        t0 = time.time()
        stream_error = False
        try:
            async for token in stream_chat_completion(
                llm_messages,
                model=session.get("model_name"),
            ):
                full_text.append(token)
                yield format_text_delta(token)
        except Exception as exc:
            logger.exception("Stream error for session %s", session_id)
            stream_error = True
            # Send error as data part so frontend can display it
            yield format_data_part([{
                "type": "error",
                "message": f"生成回复时出错: {type(exc).__name__}",
            }])

        # Save assistant message (even partial content on error)
        assistant_content = "".join(full_text)
        duration_ms = int((time.time() - t0) * 1000)
        if assistant_content:
            with get_conn() as conn:
                append_message(
                    conn,
                    session_id,
                    "assistant",
                    assistant_content,
                    duration_ms=duration_ms,
                    model_name=settings.llm_model_name,
                )

        yield format_finish(
            finish_reason="error" if stream_error else "stop"
        )

    return StreamingResponse(
        generate(),
        headers=data_stream_headers(),
    )
