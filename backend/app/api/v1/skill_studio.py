"""Skill Studio API: AI-guided skill creation endpoint.

Stateless multi-turn conversation — frontend sends full message history each request.
Backend streams LLM response using the same Data Stream format as chat.py.
LLM can call tools: preview_skill, create_skill_from_chat, test_skill_prompt, update_skill_prompt.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac as hmac_mod
import json
import logging
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, AsyncGenerator, Dict, List

import httpx
from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.api.deps import get_user_id
from app.core.config import get_settings
from app.core.database import get_conn
from app.llm.chat_stream import stream_chat_completion
from app.llm.client import _chat_completions_url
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
from app.schemas.skill_studio import (
    StudioAICreateRequest,
    StudioMessage,
    StudioTextPart,
    StudioToolInvocationPart,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skill-studio", tags=["skill-studio"])

# Bounded thread pool for tool execution (shared across requests)
_TOOL_EXECUTOR_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="studio-tool")

# Per-tool timeout overrides (seconds). None = derive at runtime.
TOOL_TIMEOUTS: dict[str, int | None] = {
    "preview_skill": 5,           # Pure computation, no I/O
    "create_skill_from_chat": 30, # DB operations
    "update_skill_prompt": 30,    # DB operations
    "test_skill_prompt": None,    # Derived from settings.llm_timeout_seconds + margin
}

# ─── System prompt ──────────────────────────────────────────────────

_STUDIO_SYSTEM_PROMPT = (
    "你是 Skill Studio 助手，帮助用户通过对话创建和优化技能（Skill）。\n\n"

    "## 工作流程\n\n"

    "### 阶段 1 — 理解意图（结构化采集）\n"
    "通过以下 4 个核心问题引导用户，不要一次全问，分步引导：\n"
    "1. **这个技能要做什么？** — 核心功能描述\n"
    "2. **什么时候应该触发？** — 用户会怎么说来触发它（哪些关键词、场景）\n"
    "3. **期望的输出格式？** — 表格、列表、JSON、自然语言段落等\n"
    "4. **需要处理文件吗？** — 如果需要读取 CSV/文本/PDF 等文件，应使用 deep_agent 模式\n"
    "主动追问边界情况：多个文件怎么处理？搜索无结果怎么办？数据量很大时怎么办？\n\n"

    "### 阶段 2 — 预览确认\n"
    "- 收集到足够信息后，调用 preview_skill 展示技能配置\n"
    "- 等待用户确认后再创建（用户可能要求修改）\n\n"

    "### 阶段 3 — 创建\n"
    "- 用户确认后调用 create_skill_from_chat 创建技能\n"
    "- 创建成功后告知用户：技能已创建，可以在右侧编辑器中修改和测试\n"
    "- 不要自动调用 test_skill_prompt，让用户自行在右侧面板测试\n\n"

    "### 阶段 4 — 迭代优化\n"
    "- 如果测试结果不理想，分析问题并建议优化方向\n"
    "- 用 update_skill_prompt 更新 prompt，再用 test_skill_prompt 验证\n"
    "- 可多轮迭代，直到用户满意\n"
    "- 迭代时关注：从失败案例中概括通用规律，而不是只修特例\n\n"

    "## Prompt 编写哲学\n\n"
    "### 解释 why，而不是堆 MUST\n"
    "LLM 有很强的理解力。解释原因比强制规则更有效、更灵活。\n\n"
    "### 保持精简\n"
    "prompt 应该简洁明了。描述清楚环境、数据、任务即可，不要写冗长的脚本。\n\n"
    "### 声明式优于命令式\n"
    "告诉内层 LLM \"有什么\" 和 \"要什么\"，不要告诉它 \"怎么做\"。\n"
    "它会根据具体问题自行选择最合适的方案。\n\n"

    "## 技能描述（display_description）编写指南\n\n"
    "技能描述是 Chat 中自动匹配技能的核心依据。好的描述能让用户自然说话就触发技能。\n\n"
    "### 积极描述策略\n"
    "描述要稍微\"主动\"一些，覆盖用户可能的多种说法，减少漏匹配。\n"
    "- 差：\"查询处室联系人信息\"\n"
    "- 好：\"查询处室联系人的电话、地址、办事流程等信息。当用户提到查电话、找联系方式、"
    "查地址、查处室、查科室、找人时使用此技能\"\n\n"
    "### 包含触发关键词\n"
    "在描述中自然地包含用户可能使用的关键词和同义词，让匹配更准确。\n\n"

    "## 注意事项\n"
    "- 技能主题不限，用户可以创建任何领域的技能（翻译、写作、编程、数据分析、医学等），不要拒绝或限制非医学类需求\n"
    "- 用中文交流\n"
    "- 如果用户描述比较模糊，主动追问细节\n"
    "- prompt_template 使用 {{field_name}} 表示变量\n"
    "- input_fields 中每个字段包含 name、label、type（text/textarea/select）、required\n"
    "- 如果技能需要代码执行、文件处理或沙箱操作，应使用 runtime_mode=deep_agent\n"
    "- deep_agent 的 agent_policy 至少要包含 sandbox_image、allow_code_execution、max_steps\n"
    "- 一次对话只创建一个技能\n"
    "- update_skill_prompt 只能更新通过 create_skill_from_chat 创建的技能\n\n"

    "## deep_agent 技能的 prompt 编写规范\n\n"
    "deep_agent 模式下有两层 LLM：\n"
    "- **外层 LLM**（就是你）：生成 prompt_template，这是内层 LLM 的 system prompt\n"
    "- **内层 LLM**（沙箱里执行）：读取你写的 prompt，根据用户输入自行编写代码并执行\n\n"
    "你的任务是写好 prompt，让内层 LLM 知道环境里有什么、数据长什么样、任务目标是什么。\n"
    "**不要替内层 LLM 写代码**——它会根据你的描述和用户的具体问题自己写。\n\n"

    "### 1. prompt_template 的标准结构\n"
    "好的 deep_agent prompt 包含以下部分：\n\n"
    "```\n"
    "你是一个 XXX 助手。（角色定位）\n\n"
    "## 沙箱环境\n"
    "已预装：Python 3.11 标准库、duckdb（SQL 查 CSV/Parquet）、openpyxl（读写 Excel）、pandas + numpy\n"
    "- /input — 绑定文件（只读）\n"
    "- /work — 工作目录\n"
    "- /output — 结果文件\n"
    "- 无网络，不能额外安装包\n\n"
    "## 数据文件（如果已知文件结构）\n"
    "- /input/xxx.csv — 列: col1, col2, col3\n"
    "- /input/yyy.xlsx — Sheet1 包含: ...\n\n"
    "## 关联关系（如果有多表）\n"
    "xxx.col1 = yyy.col2\n\n"
    "## 任务说明\n"
    "根据用户输入做 XXX，返回 YYY 格式的结果。\n\n"
    "## 规则\n"
    "- 文件读取失败时如实报告错误，禁止编造数据\n"
    "- 结果通过 print 输出到 stdout\n"
    "```\n\n"

    "### 2. 关键原则\n"
    "- **声明环境能力，不写具体代码**：告诉内层 LLM 有 duckdb/openpyxl 可用，让它自己选择工具\n"
    "- **描述数据结构**：列出文件路径、列名、关联关系，内层 LLM 据此写 SQL 或 Python\n"
    "- **说明任务目标**：描述需要完成什么，以什么格式输出\n"
    "- **不要嵌入完整脚本**：内层 LLM 能力很强，给它明确的指令比给它代码模板更灵活\n"
    "- **禁止 {{变量名}} 语法**：deep_agent 不做变量替换，用户输入通过对话传入\n"
    "- **防幻觉**：在 prompt 中要求内层 LLM 遇到错误如实报告，禁止编造数据\n\n"

    "### 3. 常见场景的工具选择（写在 prompt 里供内层 LLM 参考）\n"
    "- 查询 CSV/Parquet 文件 → duckdb SQL（`import duckdb; duckdb.sql(\"SELECT ... FROM '/input/xxx.csv'\")`）\n"
    "- duckdb 结果转字符串 → `.fetchdf().to_string()`（pandas 已预装）或 `.fetchall()` 纯 Python\n"
    "- 读写 Excel 文件 → openpyxl（`from openpyxl import load_workbook`）\n"
    "- 数据分析和聚合 → pandas（`import pandas as pd`）\n"
    "- 文本处理、正则提取、文件格式转换 → Python 标准库\n"
    "- 多表关联查询 → duckdb SQL JOIN，比 Python 循环更准确\n"
    "内层 LLM 会根据场景自行选择，你不需要替它决定。\n\n"

    "### 5. agent_policy 标准配置\n"
    "```json\n"
    "{\"sandbox_image\": \"skill-runtime:latest\", \"allow_code_execution\": true, "
    "\"allowed_paths\": [\"/input\", \"/work\", \"/output\"], \"max_steps\": 10, \"timeout_seconds\": 120}\n"
    "```\n"
)

# ─── Tool definitions ──────────────────────────────────────────────

STUDIO_TOOLS: List[Dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "preview_skill",
            "description": "在创建技能之前，先展示技能配置摘要让用户确认。纯预览，不会写入数据库。",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {
                        "type": "string",
                        "description": "技能名称",
                    },
                    "clinical_intent": {
                        "type": "string",
                        "description": "技能用途说明",
                    },
                    "prompt_template": {
                        "type": "string",
                        "description": "完整的 Prompt 模板，使用 {{field_name}} 表示变量",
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
                                },
                            },
                            "required": ["name", "label", "type"],
                        },
                        "description": "输入字段定义列表",
                    },
                    "sample_inputs": {
                        "type": "object",
                        "description": "示例输入值，key 对应 input_fields 中的 name",
                    },
                },
                "required": ["skill_name", "prompt_template"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_skill_from_chat",
            "description": "当用户确认预览后，调用此工具正式创建技能。",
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
                    "runtime_mode": {
                        "type": "string",
                        "enum": ["default", "deep_agent"],
                        "description": "运行模式；需要代码执行或沙箱时使用 deep_agent",
                    },
                    "agent_policy": {
                        "type": "object",
                        "description": "deep_agent 运行策略，至少包含 sandbox_image、allow_code_execution、max_steps",
                    },
                },
                "required": ["skill_name", "prompt_template"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "test_skill_prompt",
            "description": "测试 Prompt 模板的效果。替换变量后调用 LLM，返回完整输出。可在创建前后使用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt_template": {
                        "type": "string",
                        "description": "Prompt 模板，使用 {{field_name}} 表示变量",
                    },
                    "inputs": {
                        "type": "object",
                        "description": "变量值，key 对应模板中的 {{field_name}}",
                    },
                    "model_name": {
                        "type": "string",
                        "description": "使用的模型名称（可选，默认使用系统配置）",
                    },
                },
                "required": ["prompt_template", "inputs"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_skill_prompt",
            "description": "更新已创建技能的 Prompt 模板或配置。只能更新当前对话中通过 create_skill_from_chat 创建的技能。",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt_template": {
                        "type": "string",
                        "description": "新的 Prompt 模板（可选，不传则保留原有）",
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
                                },
                            },
                            "required": ["name", "label", "type"],
                        },
                        "description": "新的输入字段定义（可选，不传则保留原有）",
                    },
                    "clinical_intent": {
                        "type": "string",
                        "description": "新的技能用途说明（可选）",
                    },
                    "runtime_mode": {
                        "type": "string",
                        "enum": ["default", "deep_agent"],
                        "description": "新的运行模式（可选，不传则保留原有）",
                    },
                    "agent_policy": {
                        "type": "object",
                        "description": "新的 deep_agent 运行策略（可选，不传则保留原有）",
                    },
                },
            },
        },
    },
]


# ─── Creation token (HMAC-SHA256) ──────────────────────────────────

_TOKEN_TTL = 3600  # 1 hour

def _get_token_secret() -> str:
    """Get signing secret. Validated non-empty at startup (main.py)."""
    return get_settings().studio_token_secret


def _sign_creation_token(skill_id: str, user_id: str) -> str:
    """Sign a creation_token: base64(payload) + '.' + hmac_signature."""
    secret = _get_token_secret()
    payload = json.dumps({
        "skill_id": skill_id,
        "user_id": user_id,
        "exp": int(time.time()) + _TOKEN_TTL,
    })
    payload_b64 = base64.urlsafe_b64encode(payload.encode()).decode()
    sig = hmac_mod.new(secret.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def _verify_creation_token(token: str, user_id: str) -> str | None:
    """Verify token signature + TTL + user_id. Returns skill_id or None."""
    secret = _get_token_secret()
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    payload_b64, sig = parts
    expected = hmac_mod.new(secret.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()
    if not hmac_mod.compare_digest(sig, expected):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(payload_b64))
    except Exception:
        return None
    if data.get("user_id") != user_id:
        return None
    if data.get("exp", 0) < time.time():
        return None
    return data.get("skill_id")


# ─── Sync LLM call for test_skill_prompt ───────────────────────────

def _call_completion_sync(
    prompt: str,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int = 4096,
) -> tuple[str, dict | None]:
    """Synchronous OpenAI-compatible chat completion. Returns (text, usage_or_none).

    - Mock mode: returns fixed text + usage=None
    - Real call: httpx.post stream=False
    """
    settings = get_settings()

    if settings.llm_mock_mode or not settings.llm_enabled:
        return "这是模拟测试输出。实际使用时将由 LLM 生成真实回复。", None

    url = _chat_completions_url(settings.llm_api_base)
    payload = {
        "model": model or settings.llm_model_name,
        "messages": [
            {"role": "system", "content": "你是一个 AI 助手。请根据用户的指令完成任务。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": temperature if temperature is not None else settings.llm_temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    headers = {}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"

    with httpx.Client(timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=10.0)) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()

    data = resp.json()
    content = data["choices"][0]["message"]["content"] or ""
    # Strip <think> blocks if reasoning split enabled
    if settings.llm_reasoning_split and "<think>" in content:
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL).strip()
    usage = data.get("usage")
    return content, usage


# ─── skill_code generation ──────────────────────────────────────────

def _slugify(text: str) -> str:
    """Convert text to a URL-safe slug. Supports Chinese by transliterating."""
    slug = re.sub(r"[^\w\s-]", "", text.lower().strip())
    slug = re.sub(r"[-\s_]+", "-", slug).strip("-")
    if not slug or not re.search(r"[a-z0-9]", slug):
        slug = "skill"
    return slug[:50]


def _generate_skill_code(skill_name: str) -> str:
    """Generate a skill_code from skill_name + short UUID suffix."""
    slug = _slugify(skill_name)
    suffix = uuid.uuid4().hex[:6]
    return f"{slug}-{suffix}"


# ─── Tool executors ────────────────────────────────────────────────

def _normalize_input_fields(raw_fields: list) -> list:
    """Normalize LLM-generated input_fields to FieldSchema format."""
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
    """Normalize LLM-generated model_config to editor-compatible format."""
    return {
        "model": raw.get("model") or raw.get("model_name", ""),
        "temperature": raw.get("temperature", 0.7),
        "max_tokens": raw.get("max_tokens", 4096),
    }


def _tool_result_to_content(result: Any) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    return json.dumps(result, ensure_ascii=False)


def _build_llm_messages(messages: list[StudioMessage]) -> list[dict[str, Any]]:
    """Rebuild OpenAI-compatible chat history from UI messages + tool results."""
    llm_messages: list[dict[str, Any]] = []

    for message in messages:
        if message.role == "user":
            text = "".join(
                part.text for part in message.parts if isinstance(part, StudioTextPart)
            ) or message.content
            if text:
                llm_messages.append({"role": "user", "content": text})
            continue

        if not message.parts:
            if message.content:
                llm_messages.append({"role": "assistant", "content": message.content})
            continue

        pending_text: list[str] = []
        replayed_parts = False
        for part in message.parts:
            if isinstance(part, StudioTextPart):
                replayed_parts = True
                pending_text.append(part.text)
                continue
            if not isinstance(part, StudioToolInvocationPart):
                continue

            replayed_parts = True
            if pending_text:
                llm_messages.append({
                    "role": "assistant",
                    "content": "".join(pending_text),
                })
                pending_text = []

            inv = part.toolInvocation
            llm_messages.append({
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": inv.toolCallId,
                    "type": "function",
                    "function": {
                        "name": inv.toolName,
                        "arguments": json.dumps(inv.args or {}, ensure_ascii=False),
                    },
                }],
            })
            if inv.state == "result":
                llm_messages.append({
                    "role": "tool",
                    "tool_call_id": inv.toolCallId,
                    "content": _tool_result_to_content(inv.result),
                })

        if pending_text:
            llm_messages.append({
                "role": "assistant",
                "content": "".join(pending_text),
            })
        elif not replayed_parts and message.content:
            llm_messages.append({"role": "assistant", "content": message.content})

    return llm_messages


def _execute_preview_skill(args: Dict[str, Any], *, context: Any = None) -> str:
    """Pure computation: format a preview summary, no DB writes."""
    skill_name = args.get("skill_name", "").strip()
    if not skill_name:
        return json.dumps({"ok": False, "error": "skill_name 不能为空"}, ensure_ascii=False)

    prompt_template = args.get("prompt_template", "").strip()
    if not prompt_template:
        return json.dumps({"ok": False, "error": "prompt_template 不能为空"}, ensure_ascii=False)

    clinical_intent = args.get("clinical_intent", "")
    input_fields = args.get("input_fields") or []
    sample_inputs = args.get("sample_inputs") or {}

    # Extract variable names from prompt template
    variables = re.findall(r"\{\{(\w+)\}\}", prompt_template)

    # Truncate prompt for preview
    prompt_preview = prompt_template[:200] + ("..." if len(prompt_template) > 200 else "")

    fields_summary = []
    for f in input_fields:
        if not isinstance(f, dict):
            continue
        req = "必填" if f.get("required") else "选填"
        fields_summary.append(f"  - {f.get('name', '?')}: {f.get('label', '')} ({f.get('type', 'text')}, {req})")

    return json.dumps({
        "ok": True,
        "preview": {
            "skill_name": skill_name,
            "clinical_intent": clinical_intent,
            "input_fields": input_fields,
            "fields_summary": "\n".join(fields_summary) if fields_summary else "（无输入字段）",
            "prompt_preview": prompt_preview,
            "variables": variables,
            "sample_inputs": sample_inputs,
        },
    }, ensure_ascii=False)


def _resolve_file_for_preview(conn: Any, *, file_id: str, user_id: str) -> dict:
    """Resolve a file_id to stored_path + original_name with visibility check."""
    from app.core.database import fetch_one
    row = fetch_one(conn, """
        SELECT f.file_id, f.stored_path, f.original_name, f.lifecycle_status,
               f.visibility_scope, f.owner_user_id
        FROM files f
        WHERE f.file_id = %s AND f.lifecycle_status = 'active'
    """, (file_id,))
    if not row:
        raise ValueError(f"File not found: {file_id}")
    # Visibility check: system files visible to all, user/default files visible to all, others only to owner
    if row["visibility_scope"] == "user" and row["owner_user_id"] not in (user_id, "default"):
        raise ValueError(f"No access to file: {file_id}")
    from app.core.config import normalize_stored_path
    d = dict(row)
    d["stored_path"] = normalize_stored_path(d.get("stored_path", ""))
    return d


def _execute_create_skill(args: Dict[str, Any], *, context: Any = None) -> str:
    """Create a skill + initial version. Returns JSON with skill_id, creation_token, etc."""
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
    user_id = (context or {}).get("user_id", "system")

    max_retries = 5
    skill_id = version_id = None
    warnings: list[str] = []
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
                version_payload: Dict[str, Any] = {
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
                }
                # Pass through runtime config if provided
                if "runtime_mode" in args:
                    version_payload["runtime_mode"] = args["runtime_mode"]
                if "agent_policy" in args:
                    version_payload["agent_policy"] = args["agent_policy"]
                version_id = create_skill_version(conn, skill_id, version_payload)
                warnings = publish_version(conn, skill_id, version_id, release_note="AI 对话创建")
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

                # Auto-bind attached files
                auto_file_ids = (context or {}).get("file_ids", [])
                if auto_file_ids:
                    from app.services.file_binding_service import create_file_binding
                    for fid in auto_file_ids:
                        try:
                            create_file_binding(
                                conn,
                                skill_id=skill_id,
                                file_id=fid,
                                user_id=user_id,
                                is_admin=False,
                            )
                        except (ValueError, Exception) as bind_exc:
                            logger.warning("Auto-bind file %s to skill %s failed: %s", fid, skill_id, bind_exc)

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

    # Sign creation_token for cross-request skill reference
    creation_token = _sign_creation_token(skill_id, user_id)

    return json.dumps(
        {
            "ok": True,
            "skill_id": skill_id,
            "version_id": version_id,
            "skill_name": skill_name,
            "creation_token": creation_token,
            "editor_url": f"/skill-studio/prompt/{skill_id}",
            "activation_hint": "技能已创建、发布并激活，可在 Chat 中通过 run_skill 直接调用。",
            "warnings": warnings,
        },
        ensure_ascii=False,
    )


def _execute_test_skill_prompt(args: Dict[str, Any], *, context: Any = None) -> str:
    """Test a prompt template by calling LLM with substituted variables."""
    settings = get_settings()
    prompt_template = args.get("prompt_template", "")
    inputs = args.get("inputs") or {}
    model_name = args.get("model_name")

    if not prompt_template.strip():
        return json.dumps({"ok": False, "error": "prompt_template 不能为空"}, ensure_ascii=False)

    # Model whitelist validation
    if model_name:
        allowed = [m.strip() for m in settings.chat_available_models.split(",") if m.strip()]
        if allowed and model_name not in allowed:
            return json.dumps(
                {"ok": False, "error": f"不支持的模型: {model_name}"},
                ensure_ascii=False,
            )

    # {{var}} substitution
    resolved = re.sub(r"\{\{(\w+)\}\}", lambda m: str(inputs.get(m.group(1), "")), prompt_template)

    try:
        content, usage = _call_completion_sync(resolved, model=model_name)
    except Exception as exc:
        logger.exception("test_skill_prompt LLM call failed")
        return json.dumps(
            {"ok": False, "error": f"LLM 调用失败: {type(exc).__name__}"},
            ensure_ascii=False,
        )

    return json.dumps({
        "ok": True,
        "output": content,
        "usage": {"total_tokens": usage.get("total_tokens")} if usage else None,
    }, ensure_ascii=False)


def _execute_update_skill_prompt(args: Dict[str, Any], *, context: Any = None) -> str:
    """Update a skill's prompt by creating a new version. Requires creation_token."""
    from app.core.database import fetch_one, utc_now_iso
    from app.services.skill_service import create_skill_version, publish_version

    skill_id = (context or {}).get("created_skill_id")
    if not skill_id:
        return json.dumps({"ok": False, "error": "请先创建技能"}, ensure_ascii=False)

    with get_conn() as conn:
        # Hard-check execution_profile
        skill_row = fetch_one(
            conn, "SELECT execution_profile FROM skills WHERE skill_id = %s", (skill_id,)
        )
        if not skill_row or skill_row.get("execution_profile") != "general_flexible":
            return json.dumps(
                {"ok": False, "error": "仅支持 general_flexible 类型技能的更新"},
                ensure_ascii=False,
            )

        # Get latest version to copy schema from
        latest = fetch_one(
            conn,
            "SELECT * FROM skill_versions WHERE skill_id = %s ORDER BY created_at DESC LIMIT 1",
            (skill_id,),
        )
        if not latest:
            return json.dumps({"ok": False, "error": "未找到技能版本"}, ensure_ascii=False)

        # Build new version payload, copying from latest and overriding provided fields
        new_prompt = args.get("prompt_template") or latest.get("logic_notes", "")
        new_intent = args.get("clinical_intent") or latest.get("clinical_intent", "")

        # Parse existing schemas
        existing_input_schema = json.loads(latest.get("input_schema_json") or "{}")
        existing_output_schema = json.loads(latest.get("output_schema_json") or "{}")

        # Override input_fields if provided
        if args.get("input_fields"):
            new_input_fields = _normalize_input_fields(args["input_fields"])
            existing_input_schema["fields"] = new_input_fields

        version_label = f"ai-revision-{utc_now_iso()}"

        # Preserve runtime config from latest version
        existing_runtime_mode = latest.get("runtime_mode") or "default"
        existing_agent_policy = json.loads(latest.get("agent_policy_json") or "null")
        new_runtime_mode = args.get("runtime_mode") or existing_runtime_mode
        new_agent_policy = (
            args["agent_policy"]
            if "agent_policy" in args
            else (None if new_runtime_mode == "default" else existing_agent_policy)
        )

        version_id = create_skill_version(conn, skill_id, {
            "version_label": version_label,
            "clinical_intent": new_intent,
            "logic_notes": new_prompt,
            "input_schema": existing_input_schema,
            "output_schema": existing_output_schema,
            "rule_templates": json.loads(latest.get("rule_templates_json") or "[]"),
            "risk_mapping_rules": json.loads(latest.get("risk_mapping_rules_json") or "[]"),
            "runtime_mode": new_runtime_mode,
            "agent_policy": new_agent_policy,
        })
        warnings = publish_version(conn, skill_id, version_id, release_note="AI 对话迭代优化")
        conn.commit()

    return json.dumps({
        "ok": True,
        "version_id": version_id,
        "version_label": version_label,
        "warnings": warnings,
    }, ensure_ascii=False)


STUDIO_TOOL_EXECUTORS = {
    "create_skill_from_chat": _execute_create_skill,
    "preview_skill": _execute_preview_skill,
    "test_skill_prompt": _execute_test_skill_prompt,
    "update_skill_prompt": _execute_update_skill_prompt,
}


# ─── Streaming endpoint ────────────────────────────────────────────

@router.post("/ai-create/messages")
async def api_studio_ai_create(
    req: StudioAICreateRequest,
    user_id: str = Depends(get_user_id),
):
    """Stateless AI-guided skill creation. Streams Data Stream format."""
    settings = get_settings()

    # ── Resolve attached file structures for context injection ──
    system_prompt = _STUDIO_SYSTEM_PROMPT
    file_structures: list[dict] = []
    if req.file_ids:
        from app.services.file_preview_service import format_file_context, read_file_structure
        with get_conn() as conn:
            for fid in req.file_ids[:8]:
                try:
                    file_info = _resolve_file_for_preview(conn, file_id=fid, user_id=user_id)
                    structure = read_file_structure(file_info["stored_path"])
                    structure["file_id"] = fid
                    structure["original_name"] = file_info["original_name"]
                    file_structures.append(structure)
                except (ValueError, FileNotFoundError):
                    logger.warning("Skipping inaccessible file %s for AI Create preview", fid)
        if file_structures:
            system_prompt += "\n\n" + format_file_context(file_structures)

    llm_messages: List[Dict[str, Any]] = [
        {"role": "system", "content": system_prompt},
        *_build_llm_messages(req.messages),
    ]

    tool_timeout = settings.llm_timeout_seconds + 10
    tool_context: Dict[str, Any] = {"user_id": user_id}
    if req.file_ids:
        tool_context["file_ids"] = req.file_ids

    # Restore created_skill_id from creation_token if present
    if req.creation_token:
        verified_skill_id = _verify_creation_token(req.creation_token, user_id)
        if verified_skill_id:
            tool_context["created_skill_id"] = verified_skill_id

    async def generate() -> AsyncGenerator[str, None]:
        nonlocal llm_messages
        max_rounds = 6
        stream_error = False

        try:
            for round_idx in range(max_rounds + 1):
                full_text: list[str] = []
                tool_calls_collected: list[dict] = []

                async for event in stream_chat_completion(
                    llm_messages,
                    tools=STUDIO_TOOLS,
                    max_tokens=8000,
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
                        configured = TOOL_TIMEOUTS.get(tc["name"], tool_timeout)
                        # None means derive from LLM timeout (for LLM-bound tools)
                        per_tool_timeout = (settings.llm_timeout_seconds + 10) if configured is None else configured
                        t0 = time.monotonic()
                        try:
                            result = await asyncio.wait_for(
                                loop.run_in_executor(
                                    _TOOL_EXECUTOR_POOL,
                                    partial(executor, tc["args"], context=tool_context),
                                ),
                                timeout=per_tool_timeout,
                            )
                        except asyncio.TimeoutError:
                            elapsed = time.monotonic() - t0
                            result = json.dumps(
                                {"error": "工具执行超时"},
                                ensure_ascii=False,
                            )
                            logger.warning(
                                "Studio tool %s timed out after %.1fs (limit=%ds)",
                                tc["name"], elapsed, per_tool_timeout,
                            )
                        except Exception as exc:
                            result = json.dumps(
                                {"error": f"工具执行失败: {type(exc).__name__}"},
                                ensure_ascii=False,
                            )
                            logger.exception("Studio tool %s failed", tc["name"])

                    yield format_tool_result(tc["id"], result)

                    # If create_skill succeeded, update tool_context for same-request follow-up tools
                    if tc["name"] == "create_skill_from_chat":
                        try:
                            create_result = json.loads(result)
                            if create_result.get("ok") and create_result.get("skill_id"):
                                tool_context["created_skill_id"] = create_result["skill_id"]
                        except (json.JSONDecodeError, TypeError):
                            pass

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
