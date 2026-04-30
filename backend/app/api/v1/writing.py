"""AI Writing workbench — single-draft-per-user endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.api.deps import get_db, require_role
from app.core.database import execute, get_conn, utc_now_iso
from app.llm.chat_stream import stream_chat_completion
from app.schemas.auth import CurrentUser
from app.schemas.writing import (
    ClearWritingDraftResponse,
    UpdateWritingDraftRequest,
    WritingComposeRequest,
    WritingDraftResponse,
)
from app.services.writing_service import get_or_create_draft, update_draft, clear_draft
from app.services.writing_service import DraftConflictError

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/writing", tags=["writing"])

# ── Rate limiting (shared with ai-edit pattern) ──────────────────────

_compose_timestamps: dict[str, list[float]] = {}
_COMPOSE_RATE_LIMIT = 10
_COMPOSE_RATE_WINDOW = 60.0


def _check_compose_rate_limit(user_id: str) -> bool:
    now = time.time()
    timestamps = _compose_timestamps.setdefault(user_id, [])
    _compose_timestamps[user_id] = [t for t in timestamps if now - t < _COMPOSE_RATE_WINDOW]
    if len(_compose_timestamps[user_id]) >= _COMPOSE_RATE_LIMIT:
        return False
    _compose_timestamps[user_id].append(now)
    return True


# ── CRUD endpoints ───────────────────────────────────────────────────


@router.get("/draft", response_model=WritingDraftResponse)
def api_get_draft(
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    """Get the current user's draft, auto-creating if none exists."""
    return get_or_create_draft(conn, current_user.user_id)


@router.patch("/draft", response_model=WritingDraftResponse)
def api_update_draft(
    req: UpdateWritingDraftRequest,
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    """Partially update draft title and/or content."""
    if req.title is None and req.content is None:
        raise HTTPException(400, "至少需要提供 title 或 content")
    try:
        return update_draft(
            conn,
            current_user.user_id,
            title=req.title,
            content=req.content,
            expected_generation=req.expected_generation,
        )
    except DraftConflictError as exc:
        raise HTTPException(409, "草稿已发生变化，请刷新后重试") from exc


@router.delete("/draft", response_model=ClearWritingDraftResponse)
def api_clear_draft(
    current_user: CurrentUser = Depends(require_role("member")),
    conn=Depends(get_db),
):
    """Reset the current user's draft to a fresh blank state."""
    clear_draft(conn, current_user.user_id)
    return ClearWritingDraftResponse()


# ── AI Compose (streaming) ───────────────────────────────────────────

_COMPOSE_TIMEOUT = 60  # seconds


@router.post("/ai-compose")
async def api_ai_compose(
    req: WritingComposeRequest,
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Stream AI-generated Markdown for initial draft or continuation."""
    if not req.prompt.strip():
        raise HTTPException(400, "prompt 不能为空")

    if not _check_compose_rate_limit(current_user.user_id):
        raise HTTPException(429, "请求过于频繁，请稍后再试")

    # Build messages
    system_content = (
        "你是一个专业写作助手。根据用户的要求生成 Markdown 格式的正文内容。\n"
        "重要规则：\n"
        "- 只输出 Markdown 正文，不要输出任何解释、前缀说明、代码块围栏\n"
        "- 不要用 ```markdown 包裹输出\n"
        "- 保持专业、条理清晰的写作风格\n"
        "- 使用合适的 Markdown 标题层级、列表、段落等结构"
    )

    if req.mode == "continue":
        user_content_parts = []
        if req.title:
            user_content_parts.append(f"文章标题：{req.title}")
        if req.current_content:
            user_content_parts.append(f"已有正文：\n{req.current_content}")
        user_content_parts.append(f"续写要求：{req.prompt}")
        user_content_parts.append("请从已有正文末尾继续往下写，不要重复已有内容。只输出新增部分。")
        user_content = "\n\n".join(user_content_parts)
    else:
        user_content_parts = []
        if req.title:
            user_content_parts.append(f"文章标题：{req.title}")
        user_content_parts.append(f"写作要求：{req.prompt}")
        user_content = "\n\n".join(user_content_parts)

    messages = [
        {"role": "system", "content": system_content},
        {"role": "user", "content": user_content},
    ]

    # Error sentinel prefix — client detects this to avoid persisting error text
    ERROR_SENTINEL = "\n\n[__COMPOSE_ERROR__]"

    async def generate():
        try:
            async with asyncio.timeout(_COMPOSE_TIMEOUT):
                async for event in stream_chat_completion(
                    messages,
                    max_tokens=8000,
                    task_name="writing_compose",
                    source_context={
                        "source_kind": "unknown",
                        "source_id": f"writing:{current_user.user_id}",
                        "user_id": current_user.user_id,
                    },
                ):
                    if event.type == "text":
                        yield event.data
        except asyncio.TimeoutError:
            logger.warning("ai-compose timeout for user=%s", current_user.user_id)
            yield f"{ERROR_SENTINEL} 请求超时"
        except Exception as exc:
            logger.exception("ai-compose stream error for user=%s", current_user.user_id)
            yield f"{ERROR_SENTINEL} {type(exc).__name__}"

    # Audit log (best-effort)
    try:
        with get_conn() as conn:
            execute(
                conn,
                """INSERT INTO mcp_audit_log (log_id, tool_name, user_id, input_json, created_at)
                   VALUES (%s, 'ai_compose', %s, %s, %s)""",
                (str(uuid.uuid4()), current_user.user_id, json.dumps({
                    "prompt": req.prompt,
                    "mode": req.mode,
                    "has_content": bool(req.current_content),
                }, ensure_ascii=False), utc_now_iso()),
            )
            conn.commit()
    except Exception:
        pass

    return StreamingResponse(
        generate(),
        media_type="text/plain; charset=utf-8",
    )
