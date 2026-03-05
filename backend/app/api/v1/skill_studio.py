"""Skill Studio API: AI-guided skill creation endpoint.

Stateless multi-turn conversation — frontend sends full message history each request.
Backend streams LLM response using the same Data Stream format as chat.py.
When the LLM calls `create_skill_from_chat`, we create a skill + version via skill_service.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, AsyncGenerator, Dict, List

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.api.deps import get_user_id
from app.core.config import get_settings
from app.core.database import get_conn
from app.llm.chat_stream import stream_chat_completion
from app.llm.data_stream_format import (
    data_stream_headers,
    format_data_part,
    format_finish,
    format_text_delta,
    format_tool_call,
    format_tool_call_delta,
    format_tool_call_streaming_start,
    format_tool_result,
)
from app.schemas.skill_studio import StudioAICreateRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skill-studio", tags=["skill-studio"])

# Bounded thread pool for tool execution (shared across requests)
_TOOL_EXECUTOR_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="studio-tool")

# ─── System prompt ──────────────────────────────────────────────────

_STUDIO_SYSTEM_PROMPT = (
    "你是 Skill Studio 助手，帮助用户通过对话创建技能（Skill）。\n\n"
    "你的工作流程：\n"
    "1. 引导用户描述他们想要创建的技能，包括：\n"
    "   - 技能名称和用途\n"
    "   - 需要哪些输入字段（用户填写的表单）\n"
    "   - Prompt 模板（LLM 将使用的提示词）\n"
    "   - 模型偏好（可选）\n"
    "2. 收集到足够信息后，调用 create_skill_from_chat 工具创建技能\n"
    "3. 创建成功后告知用户，并提示可以跳转到编辑器进一步调整\n\n"
    "注意事项：\n"
    "- 用中文交流\n"
    "- 如果用户描述比较模糊，主动追问细节\n"
    "- prompt_template 应该是完整的、可用的提示词模板，使用 {{field_name}} 表示变量\n"
    "- input_fields 中每个字段包含 name、label、type（text/textarea/select）、required\n"
    "- 一次对话只创建一个技能\n"
)

# ─── Tool definition ────────────────────────────────────────────────

STUDIO_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "create_skill_from_chat",
            "description": "当收集到足够信息后，调用此工具创建一个新的技能。",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {
                        "type": "string",
                        "description": "技能名称，简洁明了",
                    },
                    "prompt_template": {
                        "type": "string",
                        "description": "完整的 Prompt 模板，使用 {{field_name}} 表示变量",
                    },
                    "clinical_intent": {
                        "type": "string",
                        "description": "技能用途说明",
                    },
                    "input_fields": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "label": {"type": "string"},
                                "type": {
                                    "type": "string",
                                    "enum": ["text", "textarea", "select"],
                                },
                                "required": {"type": "boolean"},
                                "options": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "select 类型的选项列表",
                                },
                            },
                            "required": ["name", "label", "type"],
                        },
                        "description": "输入字段定义列表",
                    },
                    "model_config": {
                        "type": "object",
                        "properties": {
                            "model_name": {"type": "string"},
                            "temperature": {"type": "number"},
                            "max_tokens": {"type": "integer"},
                        },
                        "description": "模型配置（可选）",
                    },
                    "skill_category": {
                        "type": "string",
                        "description": "技能分类，默认 general",
                    },
                    "applicable_review_type": {
                        "type": "string",
                        "description": "适用的审查类型，默认 general_task",
                    },
                },
                "required": ["skill_name", "prompt_template"],
            },
        },
    }
]


# ─── skill_code generation ──────────────────────────────────────────

def _slugify(text: str) -> str:
    """Convert text to a URL-safe slug. Supports Chinese by transliterating."""
    # Keep alphanumeric and hyphens; replace spaces/underscores with hyphens
    slug = re.sub(r"[^\w\s-]", "", text.lower().strip())
    slug = re.sub(r"[-\s_]+", "-", slug).strip("-")
    # If empty (e.g. pure Chinese that regex removed), use generic prefix
    if not slug or not re.search(r"[a-z0-9]", slug):
        slug = "skill"
    return slug[:50]


def _generate_skill_code(skill_name: str) -> str:
    """Generate a skill_code from skill_name + short UUID suffix."""
    slug = _slugify(skill_name)
    suffix = uuid.uuid4().hex[:6]
    return f"{slug}-{suffix}"


# ─── Tool executor ──────────────────────────────────────────────────

def _normalize_input_fields(raw_fields: list) -> list:
    """Normalize LLM-generated input_fields to FieldSchema format.

    Maps: name -> key, string[] options -> {label, value}[] options.
    """
    normalized = []
    for f in raw_fields:
        if not isinstance(f, dict):
            continue
        field: Dict[str, Any] = {
            "key": f.get("key") or f.get("name", f"field_{len(normalized) + 1}"),
            "label": f.get("label", ""),
            "type": f.get("type", "text"),
        }
        if f.get("required") is not None:
            field["required"] = bool(f["required"])
        # Normalize options: string[] -> {label, value}[]
        raw_opts = f.get("options")
        if raw_opts and isinstance(raw_opts, list):
            field["options"] = [
                {"label": str(o), "value": str(o)} if isinstance(o, str)
                else o
                for o in raw_opts
            ]
        normalized.append(field)
    return normalized


def _normalize_model_config(raw: dict) -> dict:
    """Normalize LLM-generated model_config to editor-compatible format.

    Maps: model_name -> model (editor uses 'model' key).
    """
    return {
        "model": raw.get("model") or raw.get("model_name", ""),
        "temperature": raw.get("temperature", 0.7),
        "max_tokens": raw.get("max_tokens", 4096),
    }


def _execute_create_skill(args: Dict[str, Any], *, context: Any = None) -> str:
    """Execute the create_skill_from_chat tool.

    Creates a skill + initial version in a single transaction.
    Returns JSON with skill_id, version_id, editor_url, etc.
    """
    from app.core.database import execute, utc_now_iso
    from app.services.skill_service import create_skill, create_skill_version, publish_version

    skill_name = args.get("skill_name", "").strip()
    if not skill_name:
        return json.dumps({"ok": False, "error": "skill_name 不能为空"}, ensure_ascii=False)

    prompt_template = args.get("prompt_template", "").strip()
    if not prompt_template:
        return json.dumps({"ok": False, "error": "prompt_template 不能为空"}, ensure_ascii=False)

    clinical_intent = args.get("clinical_intent", "")
    input_fields = _normalize_input_fields(args.get("input_fields") or [])
    model_config = _normalize_model_config(args.get("model_config") or {})
    skill_category = args.get("skill_category") or "general"
    applicable_review_type = args.get("applicable_review_type") or "general_task"

    # Atomic: create skill + version in one transaction, retry on skill_code conflict
    max_retries = 5
    for attempt in range(max_retries):
        skill_code = _generate_skill_code(skill_name)
        try:
            with get_conn() as conn:
                skill_id = create_skill(conn, {
                    "skill_name": skill_name,
                    "skill_code": skill_code,
                    "skill_category": skill_category,
                    "applicable_review_type": applicable_review_type,
                    "execution_profile": "general_flexible",
                })
                version_id = create_skill_version(conn, skill_id, {
                    "clinical_intent": clinical_intent,
                    "logic_notes": prompt_template,
                    "input_schema": {
                        "source": "prompt_editor",
                        "fields": input_fields,
                    },
                    "output_schema": {
                        "source": "prompt_editor",
                        "model_config": model_config,
                    },
                    "rule_templates": [],
                    "risk_mapping_rules": [],
                })
                # Auto-publish the version (general_flexible skips sandbox)
                publish_version(conn, skill_id, version_id, release_note="AI 对话创建")
                # Create a stub listing so install can reference it
                user_id = (context or {}).get("user_id", "system")
                now = utc_now_iso()
                listing_id = uuid.uuid4().hex
                execute(
                    conn,
                    """INSERT INTO skill_market_listings
                       (listing_id, skill_id, version_id, publisher_id,
                        source_type, status, created_at, updated_at)
                       VALUES (%s, %s, %s, %s, 'studio', 'published', %s, %s)
                    """,
                    (listing_id, skill_id, version_id, user_id, now, now),
                )
                # Auto-install for the creator (makes it runnable in chat)
                install_id = uuid.uuid4().hex
                execute(
                    conn,
                    """INSERT INTO skill_installs
                       (install_id, user_id, listing_id, installed_skill_id,
                        installed_version_id, pin_version, status, installed_at, updated_at)
                       VALUES (%s, %s, %s, %s, %s, %s, 'active', %s, %s)
                       ON CONFLICT ON CONSTRAINT uq_installs_user_listing
                       DO UPDATE SET status = 'active', updated_at = EXCLUDED.updated_at
                    """,
                    (install_id, user_id, listing_id, skill_id, version_id, False, now, now),
                )
                conn.commit()
            break
        except Exception as exc:
            if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
                logger.warning(
                    "skill_code conflict '%s', retrying (%d/%d)",
                    skill_code, attempt + 1, max_retries,
                )
                continue
            logger.exception("Failed to create skill from chat")
            return json.dumps(
                {"ok": False, "error": f"创建失败: {type(exc).__name__}"},
                ensure_ascii=False,
            )
    else:
        return json.dumps(
            {"ok": False, "error": "生成唯一 skill_code 失败，请重试"},
            ensure_ascii=False,
        )

    return json.dumps(
        {
            "ok": True,
            "skill_id": skill_id,
            "version_id": version_id,
            "skill_name": skill_name,
            "editor_url": f"/skill-studio/prompt/{skill_id}",
            "activation_hint": "技能已创建、发布并激活，可在 Chat 中通过 run_skill 直接调用。",
        },
        ensure_ascii=False,
    )


STUDIO_TOOL_EXECUTORS = {
    "create_skill_from_chat": _execute_create_skill,
}


# ─── Streaming endpoint ────────────────────────────────────────────

@router.post("/ai-create/messages")
async def api_studio_ai_create(
    req: StudioAICreateRequest,
    user_id: str = Depends(get_user_id),
):
    """Stateless AI-guided skill creation. Streams Data Stream format."""
    settings = get_settings()

    # Build LLM messages from frontend history
    llm_messages: List[Dict[str, Any]] = [
        {"role": "system", "content": _STUDIO_SYSTEM_PROMPT},
    ]
    for msg in req.messages:
        llm_messages.append({"role": msg.role, "content": msg.content})

    tool_timeout = settings.llm_timeout_seconds + 10
    tool_context = {"user_id": user_id}

    async def generate() -> AsyncGenerator[str, None]:
        nonlocal llm_messages
        max_rounds = 3  # AI create rarely needs more than 1 tool round
        stream_error = False

        try:
            for round_idx in range(max_rounds + 1):
                full_text: list[str] = []
                tool_calls_collected: list[dict] = []

                async for event in stream_chat_completion(
                    llm_messages,
                    tools=STUDIO_TOOLS,
                ):
                    if event.type == "text":
                        full_text.append(event.data)
                        yield format_text_delta(event.data)
                    elif event.type == "tool_call_start":
                        yield format_tool_call_streaming_start(
                            event.data["id"], event.data["name"]
                        )
                    elif event.type == "tool_call_delta":
                        yield format_tool_call_delta(
                            event.data["id"], event.data["delta"]
                        )
                    elif event.type == "tool_call_done":
                        tool_calls_collected.append(event.data)
                        yield format_tool_call(
                            event.data["id"], event.data["name"], event.data["args"]
                        )

                if not tool_calls_collected:
                    break

                # Execute tools
                loop = asyncio.get_running_loop()
                for tc in tool_calls_collected:
                    executor = STUDIO_TOOL_EXECUTORS.get(tc["name"])
                    if executor is None:
                        result = json.dumps(
                            {"error": f"未知工具: {tc['name']}"},
                            ensure_ascii=False,
                        )
                    else:
                        try:
                            result = await asyncio.wait_for(
                                loop.run_in_executor(
                                    _TOOL_EXECUTOR_POOL,
                                    partial(executor, tc["args"], context=tool_context),
                                ),
                                timeout=tool_timeout,
                            )
                        except asyncio.TimeoutError:
                            result = json.dumps(
                                {"error": "工具执行超时"},
                                ensure_ascii=False,
                            )
                            logger.warning("Studio tool %s timed out", tc["name"])
                        except Exception as exc:
                            result = json.dumps(
                                {"error": f"工具执行失败: {type(exc).__name__}"},
                                ensure_ascii=False,
                            )
                            logger.exception("Studio tool %s failed", tc["name"])

                    yield format_tool_result(tc["id"], result)

                    # Append to messages for next round
                    llm_messages.append({
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc["args"], ensure_ascii=False),
                            },
                        }],
                    })
                    llm_messages.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": result,
                    })

        except Exception as exc:
            logger.exception("Studio stream error")
            stream_error = True
            yield format_data_part([{
                "type": "error",
                "message": f"生成回复时出错: {type(exc).__name__}",
            }])

        yield format_finish(finish_reason="error" if stream_error else "stop")

    return StreamingResponse(generate(), headers=data_stream_headers())
