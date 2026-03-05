# AI Create 增强：结构化技能创建流程

## Context

当前 Skill Studio 的 "AI 对话创建技能" 功能（`/skill-studio/ai-create`）只有一个工具 `create_skill_from_chat`，LLM 收集信息后一次性创建技能。用户希望参考 Anthropic skill-creator 的方法论，让 AI 引导流程更加结构化：先预览 → 创建 → 测试 → 迭代优化，而不是一步到位。

核心思路：给 LLM 更多工具和更好的 system prompt，让它能分阶段引导用户完成技能创建，包括预览确认、实际测试、根据测试结果迭代优化 prompt。

## 约束

- **仅支持 `general_flexible` 执行配置**的技能。执行器须硬校验 `execution_profile`。
- **`update_skill_prompt` 仅限通过 `create_skill_from_chat` 创建且持有有效 `creation_token` 的 `general_flexible` 技能**。LLM 不接触 skill_id，只能通过签名 token 间接获取目标 skill。
- **跨请求 skill_id 传递**：`create_skill_from_chat` 成功后返回签名 `creation_token`（HMAC-SHA256），payload 含 `skill_id + user_id + exp`。前端保存并在后续请求中回传，后端校验签名 + TTL + user_id 后提取 skill_id。
- **威胁模型**：token 防止 (a) LLM 意外修改错误 skill，(b) 其他用户伪造 token 修改他人 skill。不防止用户在 TTL 内重放自己的 token（等价于编辑器手动修改，不构成威胁）。
- **签名密钥**：从 `STUDIO_TOKEN_SECRET` 环境变量读取（`config.py` 新增），未配置时回退到 `MCP_HMAC_SECRET`。两者均为空时 **启动期报错**（`main.py` 中 `FEATURE_SKILL_STUDIO=true` 时校验），不使用硬编码默认值。多 worker 部署共享同一密钥。

## 改动范围

### 修改文件（5 个）

| 文件 | 改动 |
|------|------|
| `backend/app/api/v1/skill_studio.py` | 新增 3 个工具 + 更新 system prompt + max_rounds 3→6 + creation_token 签发/验证 |
| `backend/app/schemas/skill_studio.py` | `StudioAICreateRequest` 新增可选字段 `creation_token` |
| `backend/app/core/config.py` | 新增 `studio_token_secret` 配置项 |
| `backend/app/main.py` | `FEATURE_SKILL_STUDIO=true` 时启动期校验 token secret 非空 |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | ToolResultCard 新增预览/测试/更新卡片 + creation_token 回传 |

## 实施步骤

### Step 1: 新增 3 个工具定义

在 `STUDIO_TOOLS` 列表中添加：

**1. `preview_skill`** — 预览技能配置（创建前确认）
```json
{
  "skill_name": "string (required)",
  "clinical_intent": "string",
  "prompt_template": "string (required)",
  "input_fields": [...],
  "sample_inputs": {"field": "示例值"}
}
```
- 纯计算工具，不写数据库
- 返回格式化的预览摘要（名称、用途、字段列表、prompt 片段、示例输入）
- LLM 展示预览后等用户确认再调用 `create_skill_from_chat`

**2. `test_skill_prompt`** — 测试 prompt 效果
```json
{
  "prompt_template": "string (required)",
  "inputs": {"field": "value"},
  "model_name": "string (optional)"
}
```
- 复用 `skill_test.py:80-84` 的 `{{field}}` → 值替换逻辑
- `model_name` 校验：按 `settings.chat_available_models` 白名单校验，不在列表中返回 `{"ok": false, "error": "不支持的模型: xxx"}`；为空时回退到 `settings.llm_model_name`
- 调用 LLM 获取完整响应（详见 Step 2 中的调用路径）
- 返回 `{"ok": true, "output": "...", "usage": {"total_tokens": N} | null}`
  - `usage` 为可选字段，provider 不返回时为 `null`，前端按有无决定是否展示

**3. `update_skill_prompt`** — 更新用户自己创建的技能（通过 creation_token 定位）
```json
{
  "prompt_template": "string (optional)",
  "input_fields": [...] (optional),
  "clinical_intent": "string (optional)"
}
```
- **无 `skill_id` 参数**，从 `tool_context["created_skill_id"]` 获取（由 creation_token 跨请求传递，详见 Step 3）
- 查最新版本（`fetch_one ... ORDER BY created_at DESC LIMIT 1`），复制其 schema，覆盖传入字段
- 新建 `version_label: "ai-revision-{iso_timestamp}"`（与现有 `version_label` 语义一致，**不引入 version_number**）
- 调用 `create_skill_version` + `publish_version`（`general_flexible` 跳过 sandbox）
- 返回 `{"ok": true, "version_id": "...", "version_label": "ai-revision-..."}`

### Step 2: 实现工具执行器

在 `skill_studio.py` 中添加 3 个执行函数：

```python
def _execute_preview_skill(args, *, context=None) -> str:
    """纯计算：格式化预览，不写 DB"""
    # 校验 required 字段，返回结构化摘要

def _execute_test_skill_prompt(args, *, context=None) -> str:
    """同步调用 LLM 测试 prompt"""

def _execute_update_skill_prompt(args, *, context=None) -> str:
    """创建新版本 + 自动发布（仅限用户自己创建的 general_flexible skill）"""
```

**`_execute_test_skill_prompt` LLM 调用路径（唯一路径）：**

新增一个专用同步 helper `_call_completion_sync()`，直接走 OpenAI-compatible chat completion：

```python
def _call_completion_sync(
    prompt: str,
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int = 4096,
) -> tuple[str, dict | None]:
    """同步调用 OpenAI-compatible chat completion，返回 (text, usage_or_none)。

    - Mock 模式：返回固定文本 + usage=None
    - 真实调用：httpx.post stream=False，解析 choices[0].message.content + usage
    - 超时：复用 settings.llm_timeout_seconds
    """
    settings = get_settings()

    if settings.llm_mock_mode or not settings.llm_enabled:
        return "这是模拟测试输出。", None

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
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}

    with httpx.Client(timeout=httpx.Timeout(settings.llm_timeout_seconds, connect=10.0)) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()

    data = resp.json()
    content = data["choices"][0]["message"]["content"] or ""
    usage = data.get("usage")  # 可能为 None
    return content, usage
```

不复用 `LLMClient._remote_response`（那是结构化任务路径，返回 parsed dict）。
不复用 `stream_chat_completion`（那是异步流式接口）。
这是唯一的调用路径，不存在歧义。

**`_execute_test_skill_prompt` 实现：**

```python
def _execute_test_skill_prompt(args, *, context=None) -> str:
    settings = get_settings()
    prompt_template = args.get("prompt_template", "")
    inputs = args.get("inputs") or {}
    model_name = args.get("model_name")

    # 1. model_name 白名单校验
    if model_name:
        allowed = [m.strip() for m in settings.chat_available_models.split(",") if m.strip()]
        if allowed and model_name not in allowed:
            return json.dumps({"ok": False, "error": f"不支持的模型: {model_name}"}, ensure_ascii=False)

    # 2. {{var}} 替换（复用 skill_test.py 的 re.sub 模式）
    resolved = re.sub(r"\{\{(\w+)\}\}", lambda m: inputs.get(m.group(1), ""), prompt_template)

    # 3. 调用 LLM
    try:
        content, usage = _call_completion_sync(resolved, model=model_name)
    except Exception as exc:
        return json.dumps({"ok": False, "error": f"LLM 调用失败: {type(exc).__name__}"}, ensure_ascii=False)

    return json.dumps({
        "ok": True,
        "output": content,
        "usage": {"total_tokens": usage.get("total_tokens")} if usage else None,
    }, ensure_ascii=False)
```

**`_execute_update_skill_prompt` 实现：**

```python
def _execute_update_skill_prompt(args, *, context=None) -> str:
    skill_id = (context or {}).get("created_skill_id")
    if not skill_id:
        return json.dumps({"ok": False, "error": "请先创建技能"}, ensure_ascii=False)

    # 硬校验 execution_profile
    with get_conn() as conn:
        skill_row = fetch_one(conn, "SELECT execution_profile FROM skills WHERE skill_id = %s", (skill_id,))
        if not skill_row or skill_row.get("execution_profile") != "general_flexible":
            return json.dumps({"ok": False, "error": "仅支持 general_flexible 类型技能的更新"}, ensure_ascii=False)

        # 查最新版本
        latest = fetch_one(conn,
            "SELECT * FROM skill_versions WHERE skill_id = %s ORDER BY created_at DESC LIMIT 1",
            (skill_id,))
        if not latest:
            return json.dumps({"ok": False, "error": "未找到技能版本"}, ensure_ascii=False)

        # 构造新版本 payload，复制旧版本 schema，覆盖传入字段
        new_payload = {
            "version_label": f"ai-revision-{utc_now_iso()}",
            "clinical_intent": args.get("clinical_intent") or latest.get("clinical_intent"),
            "logic_notes": args.get("prompt_template") or latest.get("logic_notes"),
            "input_schema": ...,  # 覆盖逻辑
            "output_schema": json.loads(latest.get("output_schema_json") or "{}"),
            "rule_templates": [],
            "risk_mapping_rules": [],
        }
        version_id = create_skill_version(conn, skill_id, new_payload)
        publish_version(conn, skill_id, version_id, release_note="AI 对话迭代优化")
        conn.commit()

    return json.dumps({
        "ok": True,
        "version_id": version_id,
        "version_label": new_payload["version_label"],
    }, ensure_ascii=False)
```

### Step 3: 跨请求 creation_token 传递（签名方案）

**问题**：AI Create 是无状态多请求，前端仅回传 `role/content`，`tool_context` 只在单次 HTTP 请求生命周期存在。跨轮次优化时 `created_skill_id` 会丢失。且前端直传 skill_id 无法防止客户端伪造。

**方案**：签名 creation_token（HMAC-SHA256），payload 含 `skill_id + user_id + exp`。密钥从配置读取，多 worker 安全。

**后端改动（config.py）：**

`backend/app/core/config.py` 新增：
```python
studio_token_secret: str
# ...
studio_token_secret=os.getenv("STUDIO_TOKEN_SECRET", "").strip() or os.getenv("MCP_HMAC_SECRET", "").strip(),
```

**后端改动（main.py 启动期校验）：**

`backend/app/main.py` 在 startup 中，`FEATURE_SKILL_STUDIO=true` 时校验：
```python
if settings.feature_skill_studio and not settings.studio_token_secret:
    raise RuntimeError(
        "STUDIO_TOKEN_SECRET or MCP_HMAC_SECRET must be set when FEATURE_SKILL_STUDIO is enabled"
    )
```

**后端改动（schemas）：**

`backend/app/schemas/skill_studio.py`：
```python
class StudioAICreateRequest(BaseModel):
    messages: list[StudioMessage]
    creation_token: str | None = None   # 签名 token，前端回传
```

**后端改动（skill_studio.py）：**

新增 token 签发/验证 helper（唯一实现，无重复）：
```python
import hashlib, hmac, time, json, base64

_TOKEN_TTL = 3600  # 1 小时有效

def _get_token_secret() -> str:
    """获取签名密钥。启动期已校验非空，此处直接返回。"""
    return get_settings().studio_token_secret

def _sign_creation_token(skill_id: str, user_id: str) -> str:
    """签发 creation_token：base64(payload) + '.' + hmac_signature"""
    secret = _get_token_secret()
    payload = json.dumps({
        "skill_id": skill_id,
        "user_id": user_id,
        "exp": int(time.time()) + _TOKEN_TTL,
    })
    payload_b64 = base64.urlsafe_b64encode(payload.encode()).decode()
    sig = hmac.new(secret.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"

def _verify_creation_token(token: str, user_id: str) -> str | None:
    """验证 token，返回 skill_id 或 None。校验签名+TTL+user_id。"""
    secret = _get_token_secret()
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    payload_b64, sig = parts
    expected = hmac.new(secret.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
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
```

`_execute_create_skill` 返回值新增 `creation_token` 字段：
```python
# 在 create 成功后
token = _sign_creation_token(skill_id, user_id)
return json.dumps({
    "ok": True,
    "skill_id": skill_id,
    "creation_token": token,  # 新增
    ...
}, ensure_ascii=False)
```

端点入口解析 token：
```python
tool_context = {"user_id": user_id}
if req.creation_token:
    verified_skill_id = _verify_creation_token(req.creation_token, user_id)
    if verified_skill_id:
        tool_context["created_skill_id"] = verified_skill_id
```

在 `generate()` 中，`create_skill_from_chat` 成功后同样更新 `tool_context`（同请求内后续工具可用）。

**前端改动：**

`frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`：

```typescript
const [creationToken, setCreationToken] = useState<string | null>(null);

// useChat 的 experimental_prepareRequestBody 中带上
experimental_prepareRequestBody: ({ messages: msgs }) => {
  const normalized = msgs.map((m) => ({
    role: m.role as "user" | "assistant",
    content: m.content,
  }));
  return {
    messages: normalized,
    ...(creationToken ? { creation_token: creationToken } : {}),
  };
},
```

检测 `create_skill_from_chat` 工具首次成功，**用 useEffect 而非渲染分支**提取 token：

```typescript
// 页面级：监听 messages 变化，提取 creation_token
useEffect(() => {
  if (creationToken) return; // 已有，不再覆盖
  for (const msg of messages) {
    if (!msg.parts) continue;
    for (const part of msg.parts) {
      if (part.type !== "tool-invocation" || !("toolInvocation" in part)) continue;
      const inv = part.toolInvocation;
      if (inv.toolName !== "create_skill_from_chat" || inv.state !== "result") continue;
      try {
        const result = typeof inv.result === "string" ? JSON.parse(inv.result) : inv.result;
        if (result?.ok && result?.creation_token) {
          setCreationToken(result.creation_token);
          return;
        }
      } catch { /* ignore parse errors */ }
    }
  }
}, [messages, creationToken]);
```

这样避免了在渲染分支中触发状态更新（React render-phase side effect）。

### Step 4: 更新 System Prompt

替换 `_STUDIO_SYSTEM_PROMPT` 为结构化的 4 阶段引导：

```
你是 Skill Studio 助手，帮助用户通过对话创建和优化技能（Skill）。

## 工作流程

### 阶段 1 — 理解意图
- 引导用户描述技能的名称、用途、需要的输入字段
- 不要一次问太多，分步引导
- 主动建议 prompt 模板结构

### 阶段 2 — 预览确认
- 收集到足够信息后，调用 preview_skill 展示技能配置
- 等待用户确认后再创建（用户可能要求修改）

### 阶段 3 — 创建并测试
- 用户确认后调用 create_skill_from_chat 创建技能
- 创建成功后，主动用 sample_inputs 调用 test_skill_prompt 测试一次
- 展示测试结果，说明效果

### 阶段 4 — 迭代优化
- 如果测试结果不理想，分析问题并建议优化方向
- 用 update_skill_prompt 更新 prompt，再用 test_skill_prompt 验证
- 可多轮迭代，直到用户满意

## 注意事项
- 用中文交流
- prompt_template 使用 {{field_name}} 表示变量
- input_fields 中每个字段包含 name、label、type（text/textarea/select）、required
- 一次对话只创建一个技能
- update_skill_prompt 只能更新通过 create_skill_from_chat 创建的技能（需要 creation_token）
```

### Step 5: 调整 max_rounds

`max_rounds` 从 3 增加到 6，因为新流程需要更多轮次：
preview(1) + create(1) + test(1) + 可能的 update+test(2) = 5 轮

### Step 6: 前端 ToolResultCard 增强

在 `ai-create/page.tsx` 的 `ToolResultCard` 中新增条件渲染：

**preview_skill 结果卡片：**
- 蓝色边框卡片（`border-blue-200 bg-blue-50`）
- 展示技能名称、用途、字段列表
- prompt 片段（截断显示，可在 Artifact 面板中查看完整内容）

**test_skill_prompt 结果卡片：**
- 绿色/黄色边框（根据 ok 字段）
- 展示 LLM 输出（用 MarkdownRenderer 渲染）
- `usage` 存在时显示 token 用量，不存在时不显示

**update_skill_prompt 结果卡片：**
- 绿色边框，显示"版本已更新"
- 显示 `version_label`

### Step 7: 注册工具到 STUDIO_TOOL_EXECUTORS

```python
STUDIO_TOOL_EXECUTORS = {
    "create_skill_from_chat": _execute_create_skill,
    "preview_skill": _execute_preview_skill,
    "test_skill_prompt": _execute_test_skill_prompt,
    "update_skill_prompt": _execute_update_skill_prompt,
}
```

## 关键文件路径

- `backend/app/api/v1/skill_studio.py` — 主要改动文件（工具 + prompt + 执行器 + token 签发/验证 + _call_completion_sync）
- `backend/app/schemas/skill_studio.py` — 请求体新增 `creation_token` 字段
- `backend/app/core/config.py` — 新增 `studio_token_secret` 配置项
- `backend/app/main.py` — 启动期校验 `studio_token_secret` 非空（`FEATURE_SKILL_STUDIO=true` 时）
- `backend/app/api/v1/skill_test.py:80-100` — 参考 `{{var}}` 替换 + model 白名单校验模式
- `backend/app/services/skill_service.py:609` — `create_skill_version` 使用 `version_label`（非 version_number）
- `backend/app/services/skill_service.py:1016` — `publish_version` 含 general_flexible 跳过 sandbox
- `backend/app/llm/client.py:18-24` — `_chat_completions_url` helper（复用）
- `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` — 前端结果卡片 + creation_token 回传

## Codex Review 修复记录

| Round | Issue | Fix |
|-------|-------|-----|
| R1 P1 | version_number 与数据模型不一致 | 改用 `version_label: "ai-revision-{ts}"`，不引入 version_number |
| R1 P1 | update_skill_prompt 跨轮次 skill_id 丢失 | 去掉 skill_id 参数，从 tool_context 获取 |
| R1 P2 | call_chat_completion_sync 不存在 | 改用专用 `_call_completion_sync` helper |
| R1 P2 | 缺少授权与 execution_profile 校验 | 硬校验 general_flexible + token 绑定 user_id |
| R1 P3 | tokens_used 无兜底 | 改为 `usage: {...} \| null`，前端按有无显示 |
| R2 P1 | created_skill_id 仅存请求级上下文，跨请求丢失 | 改为签名 creation_token 方案 |
| R2 P2 | test LLM 调用路径前后矛盾 | 明确唯一路径：新增 `_call_completion_sync()` 直接 httpx.post OpenAI-compatible |
| R2 P2 | model_name 缺白名单校验 | 复用 `settings.chat_available_models` 校验，不合法返回错误 |
| R3 P1 | 仅校验 skill 存在，客户端可伪造任意 skill_id | 改为 HMAC-SHA256 签名 creation_token，客户端不可伪造 |
| R3 P2 | 归属校验 SQL 缺 user 维度 | token 内嵌 user_id，验证时比对请求 user_id |
| R3 P2 | onSkillCreated 放在渲染分支引发 render-phase side effect | 改为页面级 `useEffect` 监听 messages 变化提取 token |
| R4 P1 | 进程级随机密钥在多 worker 下不一致 | 改为配置化 `studio_token_secret`（env 读取），多 worker 共享 |
| R4 P2 | 文档残留 created_skill_id 术语 | 全篇统一为 creation_token |
| R4 P2 | token 未绑定会话，可跨会话复用 | payload 加入 `session_id`（前端生成 UUID），验证时比对 |
| R5 P1 | session_id 仍可被客户端重放 | 明确威胁模型：token 防 LLM 误操作，非防用户重放自己的 skill。用户重放 ≈ 编辑器手动修改，不构成威胁 |
| R5 P2 | 默认密钥回退到固定常量可伪造 | 去掉硬编码默认值，`_get_token_secret()` fail-fast：两个 env 都为空时 raise RuntimeError |
| R6 P1 | 约束"仅当前会话"与威胁模型"不防重放"冲突 | 统一约束为"仅限用户自己创建的 general_flexible 技能"，去掉 session_id 绑定，验证项去掉"跨会话被拒"改为伪造/过期测试 |
| R6 P2 | `_get_token_secret` 出现两套互斥实现 | 合并为唯一实现：启动期（main.py）校验非空，运行时直接返回 |
| R6 P2 | "启动报错"实际是运行时失败 | 新增 `main.py` startup 期显式校验，`FEATURE_SKILL_STUDIO=true` 时 secret 为空则 raise |
| R7 P1 | 约束"用户自己创建"与后文"当前会话/本次对话"冲突 | 全篇统一为"用户自己创建的 general_flexible 技能（通过 creation_token 定位）" |
| R7 P3 | 修改文件数量与表格行数不一致 | 修正为"5 个"，去掉前端条目中残留的 session_id |

## 验证

1. 发送"帮我创建一个翻译技能" → AI 应分步引导（追问 → 预览 → 确认 → 创建）
2. 预览卡片正确展示技能配置
3. 创建后自动测试，测试结果用 Markdown 渲染
4. **跨请求优化**：手动要求"优化 prompt" → AI 调用 update_skill_prompt → 再次测试（验证 creation_token 跨请求传递）
5. 检查数据库：技能有多个版本（`version_label` 为 `ai-revision-*`），最新已发布
6. 未创建 skill 时调用 update → 返回错误提示"请先创建技能"
7. test_skill_prompt 传入不在白名单的 model_name → 返回"不支持的模型"错误
8. **伪造 token 测试**：手动篡改 creation_token 的 payload 部分 → 签名校验失败，update 被拒
9. **过期 token 测试**：等待 token TTL 过期（或手动构造 exp 在过去的 token）→ 验证被拒
10. **多 worker 测试**：`uvicorn --workers 2` 启动 → 跨请求优化仍正常（共享密钥）
11. **启动校验测试**：`FEATURE_SKILL_STUDIO=true` 且 `STUDIO_TOKEN_SECRET`/`MCP_HMAC_SECRET` 均为空 → 启动报错
12. `tsc --noEmit` + `npm run build` 无错误
13. 后端 `python -m unittest` 无回归
