"""Skill editor endpoints: test-prompt, models, metadata update."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import AsyncGenerator, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import get_user_id
from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn, utc_now_iso
from app.llm.chat_stream import stream_chat_completion
from app.llm.data_stream_format import (
    data_stream_headers,
    format_finish,
    format_text_delta,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/skill-editor", tags=["skill-editor"])

# ─── Rate limiting (in-memory, per-user) ─────────────────────────────
_active_tests: dict[str, float] = {}  # user_id -> start_time
_TEST_TIMEOUT = 120  # seconds, auto-expire stale entries


def _acquire_test_slot(user_id: str) -> bool:
    now = time.time()
    # Clean expired
    expired = [k for k, v in _active_tests.items() if now - v > _TEST_TIMEOUT]
    for k in expired:
        _active_tests.pop(k, None)
    if user_id in _active_tests:
        return False
    _active_tests[user_id] = now
    return True


def _release_test_slot(user_id: str) -> None:
    _active_tests.pop(user_id, None)


# ─── Schemas ──────────────────────────────────────────────────────────

class TestPromptRequest(BaseModel):
    prompt_template: str = Field(..., max_length=8000)
    inputs: dict[str, str] = Field(default_factory=dict)
    model_config_override: Optional[dict] = Field(None, alias="model_config")

    model_config = {"populate_by_name": True}


class UpdateSkillRequest(BaseModel):
    skill_name: Optional[str] = None
    skill_category: Optional[str] = None


# ─── POST /skill-editor/test-prompt ──────────────────────────────────

@router.post("/test-prompt")
async def api_test_prompt(req: TestPromptRequest, user_id: str = Depends(get_user_id)):
    settings = get_settings()

    # Rate limit
    if not _acquire_test_slot(user_id):
        raise HTTPException(429, "已有测试运行中，请稍后再试")

    try:
        # Validate input lengths
        for k, v in req.inputs.items():
            if len(v) > 2000:
                _release_test_slot(user_id)
                raise HTTPException(422, f"输入字段 '{k}' 超过 2000 字符限制")

        # Server-side variable substitution
        resolved = re.sub(
            r"\{\{(\w+)\}\}",
            lambda m: req.inputs.get(m.group(1), ""),
            req.prompt_template,
        )
        if len(resolved) > 12000:
            _release_test_slot(user_id)
            raise HTTPException(422, "替换后的 Prompt 超过 12000 字符限制")

        # Model config
        mc = req.model_config_override or {}
        model = mc.get("model") or settings.llm_model_name
        temperature = mc.get("temperature", settings.llm_temperature)
        max_tokens = min(mc.get("max_tokens", settings.llm_max_tokens), 4096)

        # Validate model whitelist
        allowed = [m.strip() for m in settings.chat_available_models.split(",") if m.strip()]
        if allowed and model not in allowed:
            _release_test_slot(user_id)
            raise HTTPException(422, f"不支持的模型: {model}")

    except HTTPException:
        raise
    except Exception as exc:
        _release_test_slot(user_id)
        raise HTTPException(500, str(exc))

    async def generate() -> AsyncGenerator[str, None]:
        try:
            async for event in stream_chat_completion(
                messages=[
                    {"role": "system", "content": "你是一个 AI 助手。请根据用户的指令完成任务。"},
                    {"role": "user", "content": resolved},
                ],
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=None,
            ):
                if event.type == "text":
                    yield format_text_delta(event.data)
            yield format_finish(finish_reason="stop")
        except Exception as exc:
            logger.exception("test-prompt stream error for user %s", user_id)
            yield format_finish(finish_reason="error")
        finally:
            _release_test_slot(user_id)

    return StreamingResponse(generate(), headers=data_stream_headers())


# ─── GET /skill-editor/models ────────────────────────────────────────

@router.get("/models")
def api_list_models(user_id: str = Depends(get_user_id)):
    settings = get_settings()
    models = [m.strip() for m in settings.chat_available_models.split(",") if m.strip()]
    default_model = settings.llm_model_name
    return [{"id": m, "name": m, "default": m == default_model} for m in models]


# ─── PATCH /skill-editor/{skill_id} ──────────────────────────────────

@router.patch("/{skill_id}")
def api_update_skill(skill_id: str, req: UpdateSkillRequest, user_id: str = Depends(get_user_id)):
    with get_conn() as conn:
        existing = fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,))
        if not existing:
            raise HTTPException(404, "Skill not found")

        updates = []
        params = []
        if req.skill_name is not None:
            updates.append("skill_name = %s")
            params.append(req.skill_name.strip())
        if req.skill_category is not None:
            updates.append("skill_category = %s")
            params.append(req.skill_category.strip())

        if not updates:
            raise HTTPException(422, "没有可更新的字段")

        updates.append("updated_at = %s")
        params.append(utc_now_iso())
        params.append(skill_id)

        execute(conn, f"UPDATE skills SET {', '.join(updates)} WHERE skill_id = %s", tuple(params))
        conn.commit()

    return {"skill_id": skill_id, "updated": True}
