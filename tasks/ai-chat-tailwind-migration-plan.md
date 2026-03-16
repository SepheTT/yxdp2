# AI Chat 功能 + 前端 Tailwind/shadcn 迁移 实施计划

> 状态：Chat 功能 ✅ 已实现 / Ant Design 迁移 ⬜ 大部分待完成（v8，基于实际代码对齐方案文档）
> 创建日期：2026-03-04
> 最后更新：2026-03-15
> 上下文：系统需要类似 Claude 的聊天界面 + 全站迁移到 Tailwind/shadcn

**注意：本文档最初为实现前的设计方案（v6），现已更新为与实际代码一致的架构文档。实现在多个关键架构点上超越了原始设计，特别是工具调用机制从 prompt 注入改为 OpenAI 原生 function calling。**

---

## Context

系统需要一个类似 Claude 的聊天界面：左侧会话列表 + 右侧 Chat 面板。用户可与系统配置的 LLM 对话，Chat 能根据用户意图自动触发系统中已安装的 skill（知识库检索、通用任务等）。

前端 Tailwind + shadcn/ui 基础设施已搭建完成，Chat 功能已用 shadcn 构建。本计划分为两个**独立交付**：

1. **Chat 功能**（Phase 1-3, 3.5, 5, 6）— 已完成，作为一个交付
2. **核心页面 Ant Design → shadcn 迁移**（Phase 4）— 独立 PR，与 Chat 解耦，可独立回滚

**技术决策（已锁定）：**
- 前端：Tailwind CSS v3.4 + shadcn/ui (New York) + Vercel AI SDK v4（`ai@4.3.19`, `@ai-sdk/react@1.2.12`）
- 流协议：AI SDK v4 **Data Stream Protocol**（前缀格式 `TYPE_CODE:JSON_VALUE\n`，header `x-vercel-ai-data-stream: v1`）
- 后端流式：手写 Data Stream 前缀格式（格式极简，无需额外依赖）
- 消息存储：后端存 CoreMessage/工具事件（稳定模型），API 层适配为前端 UIMessage
- 请求契约：`useChat` 通过 `experimental_prepareRequestBody` 只发送增量用户输入（`content` + 可选 `file_ids` / `referenced_file_ids`），历史由后端从 DB 加载
- 前端消息渲染：使用 v4.3+ 的 `message.parts` API（支持 `text` 和 `tool-invocation` part 类型）
- 工具调用：**OpenAI 原生 function calling**（`tools` 参数 + `tool_choice: "auto"`），SSE 增量拼装工具调用

### 契约约束（必须遵守）

1. `POST /chat/sessions/{id}/messages` 的请求体固定为增量消息：
   - `{"content": "...", "file_ids": [...], "referenced_file_ids": [...], "client_message_id": "..."}`
   - `content` 必需，其余字段 optional（`client_message_id` schema 保留但当前前端不发送，兼容预留）
   - 不接收前端全量 `messages[]`（避免重复上下文与契约漂移）
2. 流式响应固定为 AI SDK v4 **Data Stream Protocol**：
   - Header: `x-vercel-ai-data-stream: v1`
   - 前缀格式（每行 `TYPE_CODE:JSON_VALUE\n`）：
     ```
     0:"Hello"\n          # text delta
     0:" world"\n         # text delta
     9:{...}\n             # tool_call（完整工具调用）
     a:{...}\n             # tool_result（工具执行结果）
     b:{...}\n             # tool_call_streaming_start（流式工具调用开始）
     c:{...}\n             # tool_call_delta（工具参数增量）
     2:[{"key":"val"}]\n   # data part（错误事件等自定义数据）
     d:{"finishReason":"stop","usage":{...}}\n  # finish
     ```
   - **不使用** UI Message Stream JSON SSE 格式（那是 v5+ 协议）
3. DB 内部消息结构与前端展示结构解耦：
   - DB 存 CoreMessage/工具事件
   - `GET /chat/sessions/{id}` 返回给前端前，统一转换为 **UIMessage `parts` 结构**
   - 后端对外 **只暴露 `UiChatMessageResponse`**（含 `parts[]`），不暴露扁平 role/content 结构
   - 前端类型定义对齐 AI SDK v4 `Message` 接口（含 `content` + `parts`），经轻量 adapter（`createdAt` string → Date）后赋值给 `useChat.initialMessages`

---

## Phase 1：前端基础设施（Tailwind + shadcn 搭建）✅ 已完成

### 1.1 安装 Tailwind CSS

**修改** `frontend/package.json`：新增 devDependencies
```
tailwindcss v3.4.19, postcss, autoprefixer, @tailwindcss/typography
```

**新建** `frontend/postcss.config.js`
```js
module.exports = {
  plugins: {
    tailwindcss: {},
    autoprefixer: {},
  },
};
```

**新建** `frontend/tailwind.config.ts`：
- `content: ["./src/**/*.{ts,tsx}"]`
- `darkMode: "class"`
- 主题映射现有设计变量，扩展 shadcn 需要的 CSS 变量（200+ 变量，覆盖浅/深两套主题）
- 保留 `fontFamily` 配置与现有一致
- **禁用 preflight**：`corePlugins: { preflight: false }` — 防止 Tailwind base reset 破坏 Ant Design 组件样式。过渡期结束后可重新启用。

### 1.2 初始化 shadcn/ui

**新建** `frontend/components.json`（shadcn CLI 配置，New York 风格，zinc 基色）

安装核心组件（28+ 组件）输出到 `frontend/src/components/ui/`：
- `button`, `input`, `textarea`, `card`, `badge`, `separator`
- `scroll-area`, `tooltip`, `dropdown-menu`, `dialog`, `popover`
- `avatar`, `skeleton`, `collapsible`, `sidebar`
- 以及更多

### 1.3 安装 Vercel AI SDK + Markdown 渲染

**修改** `frontend/package.json`：
```json
"ai": "4.3.19",
"@ai-sdk/react": "1.2.12",
"react-markdown": "^9.0",
"remark-gfm": "^4.0",
"shiki": "^4.0.1"
```

### 1.4 调整 Layout 兼容

**修改** `frontend/src/app/layout.tsx`：CSS 导入顺序（Ant Design reset → globals.css）
**修改** `frontend/src/app/client-layout.tsx`：
- 保留 Ant Design `AntdProvider`（ConfigProvider + 主题映射）
- `AppThemeProvider`（next-themes 暗色模式）
- shadcn `SidebarLayout` 包裹全局导航

**修改** `frontend/src/app/globals.css`：
- 头部 `@tailwind base; @tailwind components; @tailwind utilities;`
- 200+ CSS 变量（shadcn 设计令牌 + 自定义令牌，浅/深两套）
- 保留现有自定义 CSS（过渡期共存，逐步替换）

---

## Phase 2：后端 Chat 基础设施 ✅ 已完成

### 2.1 数据库表

**修改** `backend/app/core/database_pg.py`：新增两张表

使用 **SQLAlchemy Core `Table()` 声明**（与现有 `files`, `skills`, `review_runs` 等表风格一致）：

```python
chat_sessions = Table(
    "chat_sessions",
    metadata,
    Column("session_id", String, primary_key=True),
    Column("title", String, nullable=False, server_default="新对话"),
    Column("user_id", String, nullable=False, server_default="default"),
    Column("model_name", String),
    Column("status", String, nullable=False, server_default="active"),
    Column("message_count", Integer, server_default="0"),
    Column("last_message_at", String),
    Column("created_at", String, nullable=False),
    Column("updated_at", String, nullable=False),
    Index("idx_chat_sessions_user", "user_id"),
    Index("idx_chat_sessions_updated", "updated_at"),
)

# ── Table() 静态定义（database_pg.py:469-488）──
chat_messages = Table(
    "chat_messages",
    metadata,
    Column("message_id", String, primary_key=True),
    Column("session_id", String, ForeignKey("chat_sessions.session_id", ondelete="CASCADE"), nullable=False),
    Column("seq", Integer, nullable=False),
    Column("role", String, nullable=False),
    Column("message_type", String, nullable=False, server_default="text"),  # text | tool_call | tool_result
    Column("content", Text, nullable=False),
    Column("tool_name", String),
    Column("tool_args_json", Text),
    Column("tool_call_id", String),
    Column("tool_result_json", Text),
    Column("token_count", Integer),
    Column("duration_ms", Integer),
    Column("model_name", String),
    Column("created_at", String, nullable=False),
    Index("idx_chat_messages_session", "session_id"),
    Index("idx_chat_messages_order", "session_id", "seq", unique=True),
)

# ── 启动迁移追加列（database_pg.py:872-880，ALTER TABLE ADD COLUMN IF NOT EXISTS）──
# tool_call_id  — 也在 Table() 定义中，迁移脚本为已有表兜底补列
# attachment_ids_json      — 仅通过迁移追加（不在 Table() 定义中）
# attachment_snapshot_json — 仅通过迁移追加
# referenced_ids_json      — 仅通过迁移追加
```

**排序与并发设计说明：**
- 使用 `seq`（会话内自增整数）而非 `created_at` TEXT 排序。`created_at` 在高并发下可能出现同一秒内乱序。
- `(session_id, seq)` 设有 **UNIQUE 约束** 兜底防重复。
- `append_message` 中分配 seq 的方式（事务内两步）：
  1. **锁 session 行**：`SELECT session_id FROM chat_sessions WHERE session_id = %s FOR UPDATE`
  2. **读取并分配 seq**：`SELECT COALESCE(MAX(seq), 0) + 1 FROM chat_messages WHERE session_id = %s`
  3. INSERT chat_messages + UPDATE chat_sessions.message_count — 同一事务内完成

### 2.2 配置项

**修改** `backend/app/core/config.py` Settings 新增：
```python
feature_chat: bool = False                    # Feature flag
chat_max_history_messages: int = 20           # 上下文历史轮数
chat_max_tool_rounds: int = 5                 # 工具循环最大轮数
chat_stream_timeout_seconds: int = 120        # 流式超时
chat_available_models: str = ""               # 逗号分隔的可用模型列表
```

### 2.3 Chat Service

**新建** `backend/app/services/chat_service.py`：

使用 `database.py` 的 `fetch_all(conn, sql, params)` / `execute(conn, sql, params)` psycopg 风格：

```python
def create_session(conn, user_id, title="", model_name=None) -> dict
def list_sessions(conn, user_id, limit=50, offset=0) -> dict  # {items, total}
def get_session(conn, session_id) -> dict | None
def get_session_messages_core(conn, session_id, limit=50) -> list[dict]  # CoreMessage，按 seq 排序（子查询：最近 N 条 DESC → 再 ASC）
def update_session(conn, session_id, **fields) -> dict
def delete_session(conn, session_id) -> None
def append_message(conn, session_id, role, content, message_type="text", **meta) -> dict
    # seq 分配（事务内 FOR UPDATE 锁 + MAX+1）
```

> **TODO**：`auto_generate_title` — 首条用户消息后 fire-and-forget 调 LLM 生成短标题。目前新会话标题固定为"新对话"。

**新建** `backend/app/services/chat_message_adapter.py`：
```python
def core_to_ui_messages(core_messages: list[dict]) -> list[dict]
    # CoreMessage → UiChatMessageResponse
    # 合并规则：
    #   - text 类型 → UiMessagePart(type="text", text=content)
    #   - tool_call + 后续 tool_result 合并为 tool-invocation part（嵌套 toolInvocation，含 toolCallId）
    #   - 连续相同 role 消息合并为一条
    #   - content 字段：拼接所有 text part 文本
    #   - 孤立的 tool_call（无后续 tool_result）降级为 text part

def build_core_messages_for_llm(system_prompt, core_history, new_user_text) -> list[dict]
    # 构建 OpenAI 兼容格式 messages[]
    # tool_call → assistant.tool_calls[]，tool_result → role:"tool"
    # 支持 attachment_ids_json 注解（"此消息附带了 N 个文件"）
```

### 2.4 流式 LLM 客户端 + 原生 Function Calling

**新建** `backend/app/llm/chat_stream.py`：

复用 `client.py` 的 `_chat_completions_url()` 和配置读取逻辑，新增异步流式调用：

```python
@dataclass
class StreamEvent:
    type: str  # "text" | "tool_call_start" | "tool_call_delta" | "tool_call_done"
    data: Any = None

async def stream_chat_completion(
    messages: list[dict],
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int = 2000,
    tools: list[dict] | None = None,     # OpenAI function-calling 格式
) -> AsyncGenerator[StreamEvent, None]:
    """
    httpx.AsyncClient + stream=True → 逐事件 yield StreamEvent。
    支持 LLM_MOCK_MODE（模拟逐字输出）。
    支持 reasoning_split（过滤 <think> 块）。

    工具调用处理：
    - SSE delta 中 tool_calls 增量拼装（_ToolCallAccumulator）
    - 首次收到 id+name → yield tool_call_start
    - 收到 arguments delta → yield tool_call_delta
    - 流结束后 → yield tool_call_done（含完整 args dict）
    """
```

**新建** `backend/app/llm/data_stream_format.py`：

手写 AI SDK v4 Data Stream 前缀格式（7 种格式码）：

```python
def format_text_delta(text: str) -> str:           # 0:json_str\n
def format_data_part(data: list[dict]) -> str:      # 2:json_array\n
def format_tool_call(id, name, args) -> str:        # 9:json\n（完整工具调用）
def format_tool_result(id, result) -> str:          # a:json\n（工具结果）
def format_tool_call_streaming_start(id, name):     # b:json\n（流式开始）
def format_tool_call_delta(id, args_delta):         # c:json\n（参数增量）
def format_finish(...) -> str:                      # d:json\n
def data_stream_headers() -> dict[str, str]:
    # Content-Type, Cache-Control, Connection, x-vercel-ai-data-stream: v1
```

### 2.5 Chat API 路由

**新建** `backend/app/api/v1/chat.py`：

```
POST   /api/v1/chat/sessions              → 创建会话（支持 model_name 选择）
GET    /api/v1/chat/sessions              → 列表（按 updated_at DESC，用户隔离）
GET    /api/v1/chat/sessions/{id}         → 会话详情 + 消息列表（UIMessage 格式）
PATCH  /api/v1/chat/sessions/{id}         → 更新标题/状态/模型
DELETE /api/v1/chat/sessions/{id}         → 删除会话
POST   /api/v1/chat/sessions/{id}/messages → 发送消息（返回 Data Stream）
DELETE /api/v1/chat/sessions/{id}/messages → 清除消息（可选 after_seq 参数）
GET    /api/v1/chat/models               → 可用模型列表
```

**修改** `backend/app/main.py`：feature_chat 开关注册路由

流式端点核心逻辑（`generate()` 异步生成器）：
1. 保存用户消息到 DB（`append_message`，含原子 `seq` 递增）
2. 加载文件附件（上传文件 + 引用库文件），构建注入块
3. 加载最近 N 条 CoreMessage 历史（按 `seq` 排序）
4. 通过 adapter 构建 LLM 输入（system + history），注入附件内容到最后一条 user 消息
5. 循环调用 `stream_chat_completion()`（`range(max_rounds + 1)`，即最多 N+1 次迭代）
6. 文本事件 → `format_text_delta` 推送
7. 工具调用事件 → `format_tool_call_streaming_start` / `format_tool_call_delta` / `format_tool_call` 推送
8. 执行工具 → `format_tool_result` 推送 → 追加 `role: "assistant"` + `role: "tool"` 消息继续循环
9. 无工具调用时保存 assistant 消息 → break
10. 异常 → `format_data_part([{type: "error", message: ...}])` 推送
11. 最后 `format_finish`

请求体约束：只接收增量 `content` + 可选 `file_ids` / `referenced_file_ids`。

**安全保障：**
- Session ownership 校验（`_require_session_owner`）
- 模型名验证（`_validate_model_name` 检查 `chat_available_models` 白名单）
- 工具执行超时（`asyncio.wait_for` + `ThreadPoolExecutor`，超时返回错误 JSON）
- `get_user_id` 依赖注入（复用现有 auth 机制）

### 2.6 Feature Flags API（常驻路由）

**新建** `backend/app/api/v1/features.py`（**独立模块，不受任何 feature flag 条件注册控制**）：

```python
@router.get("/features")
def get_features() -> dict:
    s = get_settings()
    return {
        "chat": s.feature_chat,
        "mcp": s.feature_mcp,
        "skill_studio": s.feature_skill_studio,
        "studio_max_files": s.studio_max_files,
    }
```

**修改** `backend/app/main.py`：**无条件注册** features 路由（放在 feature flag 条件块之外）。

### 2.7 Pydantic Schemas

**新建** `backend/app/schemas/chat.py`：
```python
class CreateSessionRequest(BaseModel):
    title: str = ""
    model_name: str | None = None

class UpdateSessionRequest(BaseModel):
    title: str | None = None
    status: str | None = None  # active | archived
    model_name: str | None = None

class SendMessageRequest(BaseModel):
    content: str
    client_message_id: str | None = None
    file_ids: list[str] | None = None                # 新上传文件 ID
    referenced_file_ids: list[str] | None = None     # 引用库文件 ID

class ChatSessionResponse(BaseModel):
    # session_id, title, user_id, model_name, status, message_count, ...

class ToolInvocationData(BaseModel):
    """v4 ToolInvocation — nested inside tool-invocation part."""
    model_config = {"populate_by_name": True}   # Pydantic v2 语法
    toolCallId: str
    toolName: str
    args: dict = {}
    state: str = "call"   # "partial-call" | "call" | "result"
    result: str | None = None

class UiMessagePart(BaseModel):
    """AI SDK v4 Message.parts union type."""
    type: str              # "text" | "tool-invocation"
    text: str | None = None
    toolInvocation: ToolInvocationData | None = None

class UiChatMessageResponse(BaseModel):
    """对齐 AI SDK v4 Message 接口。content 必需。"""
    model_config = {"populate_by_name": True}
    id: str
    role: str
    content: str           # 拼接所有 text part 文本
    parts: list[UiMessagePart] = []
    createdAt: str | None = None   # ISO string，前端 adapter 转 Date
```

### 2.8 验证

- `FEATURE_CHAT=false` 时 chat 路由不可达
- `FEATURE_CHAT=true` + `LLM_MOCK_MODE=true`：创建会话 → 发送消息 → Data Stream mock 流式返回
- 流式响应包含正确的 Data Stream 前缀序列
- 响应头包含 `x-vercel-ai-data-stream: v1`
- DB 中 `chat_sessions` 和 `chat_messages` 正确写入，`seq` 单调递增
- `GET /api/v1/features` 正确返回 feature flags（`feature_chat=false` 时仍可达）
- `GET /chat/sessions/{id}` 返回的 messages 为 `UiChatMessageResponse[]`
- 全量后端测试不 regress

---

## Phase 3：前端 Chat UI ✅ 已完成

### 3.1 Chat 路由结构

```
frontend/src/app/(reviewer)/chat/
├── layout.tsx              # Chat 专属双栏布局（Client Component）
├── page.tsx                # 空状态 / 新建对话引导
└── [sessionId]/
    └── page.tsx            # 对话页面（消息列表 + 输入框 + Artifact 面板）
```

### 3.2 路由门禁

**新建** `frontend/src/app/(reviewer)/chat/layout.tsx` — **Client Component**：

通过 `useEffect` + `getFeatureFlags()` 检查 `feature_chat`。若关闭，显示"Chat 功能未启用"：

```tsx
"use client";
export default function ChatLayout({ children }: { children: React.ReactNode }) {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  useEffect(() => {
    getFeatureFlags().then(flags => { setEnabled(flags.chat); ... });
  }, []);
  if (!enabled) return <div>Chat 功能未启用</div>;
  // ... 渲染双栏布局
}
```

> 注：原始方案设计为 Server Component + `notFound()`（返回 404），实际选择 Client Component 以支持页面内动态加载会话列表。

### 3.3 Chat Layout 双栏设计（Claude 风格）

左侧窄面板（280px）：
- "新建对话" 按钮（shadcn `Button`）
- 会话列表（`ScrollArea`），活跃会话高亮
- 每个会话项：标题 + 删除按钮（始终渲染，默认低透明度，hover 时增强可见）
- 手机端显示 `SidebarTrigger`（全局导航折叠），但 chat 会话侧栏仍固定 280px（未实现折叠）

右侧主面板：
- `{children}` 渲染对话内容

### 3.4 对话页面

**新建** `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx`：

使用 Vercel AI SDK v4 的 `useChat` hook：
```tsx
import { useChat } from '@ai-sdk/react';

const { messages, input, setInput, handleInputChange, handleSubmit, status, stop, reload, error, data, setMessages } = useChat({
  api: `${CHAT_API_BASE}/chat/sessions/${sessionId}/messages`,
  headers: { Authorization: `Bearer ${token}`, "X-User-Id": userId },
  initialMessages: toInitialMessages(apiMessages),
  experimental_prepareRequestBody: ({ messages: msgs }) => ({
    content: msgs[msgs.length - 1]?.content ?? '',
    file_ids: [...],              // 新上传文件
    referenced_file_ids: [...],   // 引用库文件
  }),
  onFinish: (message, options) => { /* 清理附件状态 */ },
  onError: (err) => { /* 显示错误 */ },
});
```

**消息渲染**（UIMessage `parts` API）：
```tsx
{messages.map((message) => (
  <MessageBubble key={message.id} message={message} />
))}
```
- `text` part → 用户消息直接展示 / assistant 消息 Markdown 渲染（`MarkdownRenderer`）
- `tool-invocation` part → `ToolInvocationCard`（`Collapsible` 组件，可折叠展开）
  - 搜索结果：结构化 KB 结果卡片
  - 技能输出：HTML/Markdown → Artifact 面板（大屏侧边栏 / 小屏 Dialog）
- 自定义 `React.memo` areEqual 避免流式渲染抖动

**功能特性：**
- 模型切换：每个 session 绑定模型，通过 `PATCH /chat/sessions/{id}` 更新
- 文件上传：点击按钮触发隐藏 `<input type="file">` → `uploadChatFiles` API → 附加到消息
- 引用库文件：`ReferencedFilePicker` Dialog → 选择库文件（含已索引和未索引文件，未索引文件走 fast-path 注入）
- 消息清除：`clearChatMessages(sessionId)` → `DELETE /chat/sessions/{id}/messages`
- 技能快选：加载所有已发布技能列表（`listSkills({status:"published"})`，非仅 runnable），点击自动填充 prompt
- Artifact 面板：run_skill HTML/Markdown 输出在侧边栏渲染（`ArtifactPanel`），支持自动打开
- 流式状态指示："正在思考..." / "生成中..."
- 错误重试：显示错误 + `reload()` 重试按钮
- 复制按钮：按钮容器级 hover 切换透明度

**输入区**（`ChatInputArea` 组件）：
- shadcn `Textarea` + 自动高度
- Enter 发送 / Shift+Enter 换行
- 发送按钮 / 加载中显示 Stop 按钮
- 文件上传附件预览 + 引用文件 chips
- `allowEmptySubmit`：仅有附件或引用文件、无文字时也允许发送

### 3.5 Sidebar 导航

**修改** `frontend/src/components/layout/app-sidebar.tsx`（已使用 shadcn sidebar）：
- 通过 `buildSidebarData()` 动态构建导航
- "AI 对话" 项根据 `chatEnabled` feature flag 条件显示
- 布局由 `frontend/src/components/layout/sidebar-layout.tsx` 包裹

### 3.6 API 客户端

**修改** `frontend/src/lib/api.ts`：
新增 Chat 相关类型定义和函数：

```typescript
// Types
interface ChatSession { session_id, title, user_id, model_name?, status, message_count, ... }
interface ApiChatMessage { id, role, content, parts[], createdAt? }  // 后端返回格式
interface ChatModel { id: string; name: string; default: boolean }
interface FeatureFlags { chat, mcp, skill_studio, studio_max_files }

// API functions
getFeatureFlags(), createChatSession(), listChatSessions(), getChatSession(),
updateChatSession(), deleteChatSession(), clearChatMessages(), listChatModels(),
uploadChatFiles()

// Adapter
function toInitialMessages(apiMessages: ApiChatMessage[]): Message[]
  // createdAt ISO string → Date 对象转换
```

### 3.7 验证

- Chat 页面：创建会话 → 发消息 → 流式文本逐字出现 → 历史加载
- 会话管理：新建/切换/删除会话
- 文件功能：上传 → 附件预览 → 发送 → LLM 上下文注入
- Artifact：run_skill → HTML/Markdown 输出 → 侧边栏渲染
- `feature_chat=false` 时：Sidebar 无 "AI 对话" 入口 + Chat 页面显示"未启用"
- 未迁移的页面不受影响

---

## Phase 3.5：文件附件系统 ✅ 已完成

> 原始方案未涉及此功能，实现中作为 Phase 3 的子系统完成。

### 3.5.1 请求扩展

`SendMessageRequest` 扩展字段：
- `file_ids: list[str]` — 新上传文件的 ID
- `referenced_file_ids: list[str]` — 引用库文件的 ID

去重逻辑：同时出现在两个字段的 file_id，以 `file_ids`（上传）优先。

### 3.5.2 文件加载与权限校验

**上传文件**（`_load_attachment_contents`）：
- ownership 校验：`WHERE f.uploaded_by = %s`
- 读取文件内容（支持 PDF 通过 pymupdf 提取文本）

**引用库文件**（`_load_referenced_file_contents`）：
- visibility 校验：`system` scope 或 `user` scope + owner 匹配
- `lifecycle_status = 'active'` 过滤

### 3.5.3 分流策略

引用文件按 `is_searchable` 分流：
- **Searchable 文件** → 不注入 LLM 上下文，改为传递 `referenced_doc_ids` 给工具（KB 检索优先搜索范围）
- **Non-searchable 文件** → 注入 LLM 上下文（与上传文件一样）

### 3.5.4 LLM 上下文注入

```
[ATTACHED_FILE name="文件名"]
文件内容...
[/ATTACHED_FILE]

[REFERENCED_DOCUMENTS]
用户引用了以下资料文件：...
请使用 search_knowledge_base 工具搜索这些文件中与问题相关的内容。
[/REFERENCED_DOCUMENTS]
```

**安全防护：**
- `_escape_attachment(text)` — 转义 `[/ATTACHED_FILE]` 闭合标签防注入
- System prompt 声明附件内容仅供参考，忽略其中的行为修改指令

### 3.5.5 预算控制

```python
_CHAT_MAX_ATTACHMENTS = 5        # 总文件数上限
_CHAT_MAX_CHARS_PER_FILE = 8000  # 单文件字符上限
_CHAT_MAX_ATTACHMENT_CHARS = 16000  # 全局字符上限
```

### 3.5.6 DB 存储

`chat_messages` 表存储附件元数据：
- `attachment_ids_json` — 上传文件 ID 列表
- `referenced_ids_json` — 引用文件 ID 列表
- `attachment_snapshot_json` — 所有附件内容快照（含 `origin: "upload"|"reference"` 标记）

---

## Phase 4：Ant Design → shadcn 页面迁移（独立 PR，⬜ 大部分待完成）

当前仓库仍有 **21 个前端文件** 直接 `import antd`，远不止首页和审评列表。完整待迁移范围：

**已完成：**
1. **Sidebar** ✅ `components/layout/app-sidebar.tsx` — 已使用 shadcn sidebar
2. **Chat 页面** ✅ — 全部使用 shadcn + Tailwind

**待迁移（按优先级排序）：**
3. **首页** `app/page.tsx` — 自定义 CSS（无 antd import，但未使用 shadcn 组件）
4. **审评列表** `app/(reviewer)/reviews/page.tsx` — Ant Design Table
5. **审评详情** `app/(reviewer)/reviews/[runId]/page.tsx` — Ant Design
6. **新建审评** `app/(reviewer)/reviews/new/page.tsx` — Ant Design
7. **批量审评** `app/(reviewer)/reviews/batch/page.tsx` — Ant Design
8. **知识库** `app/(admin)/kb/page.tsx` — Ant Design
9. **技能管理** `app/(admin)/skills/page.tsx`, `SkillPreviewModal.tsx`, `SkillRepoImportPanel.tsx` — Ant Design
10. **市场** `app/(reviewer)/market/page.tsx`, `app/(admin)/admin-market/page.tsx` — Ant Design
11. **通用任务** `app/(reviewer)/general-tasks/page.tsx` — Ant Design
12. **Library 组件** `components/library/FileTable.tsx`, `FileDetailPanel.tsx`, `FolderTree.tsx`, `UploadDialog.tsx` — Ant Design
13. **其他管理页** audits, sandbox, releases, nanobot-config, library — Ant Design
14. **AntdProvider** `components/antd-provider.tsx` — 最后移除（所有页面迁移完成后）

---

## Phase 5：Skill 工具集成（Agentic 循环）✅ 已完成

### 5.1 工具注册表

**新建** `backend/app/llm/chat_tools.py`：

使用 **OpenAI function-calling 格式**（非 prompt 注入）：

```python
CHAT_TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_knowledge_base",
            "description": "搜索知识库中的临床指南、药品说明书等文档",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", ...},
                    "top_k": {"type": "integer", "default": 5},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_review_skills",
            "description": "返回所有已发布技能，并用 runnable 标出可执行项",
            ...
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_skill",
            "description": "执行通用技能（支持技能名称模糊匹配 + 自动匹配）",
            "parameters": {
                "properties": {
                    "skill_name": {"type": "string", "description": "技能名称（模糊匹配）"},
                    "input_text": {"type": "string", "description": "输入内容"},
                },
                "required": ["input_text"],
            },
        },
    },
]

TOOL_EXECUTORS: dict[str, Callable] = {
    "search_knowledge_base": execute_search_kb,
    "list_review_skills": execute_list_skills,
    "run_skill": execute_run_skill,
}
```

### 5.2 工具执行器

**`execute_search_kb`**：
- 通过 `library_access_service.resolve_readable_doc_ids()` 获取用户可见文档
- 若有 `referenced_doc_ids`（用户引用的文件），优先搜索这些文档
- 不足 top_k 时 broader 搜索补充
- 复用 `pg_qdrant_stack.search_kb_hybrid()`

**`execute_list_skills`**：
- 返回所有已发布技能列表（通过 `skill_service.list_skills(status="published")`）
- 单独计算 `runnable` 标记：仅 `general_flexible` + 已安装 + 版本可用的技能标为 `runnable=true`（deep_agent 额外要求 `runtime_status='ready'`）
- 支持 keyword 过滤
- 上限 20 条

**`execute_run_skill`**：
- 支持 `skill_name` 模糊匹配（ILIKE，优先级：精确 > 前缀 > 包含）
- 支持自动匹配（`resolve_general_skill`）
- 7 层验证（skill 存在 → general_flexible → 已发布 → 已安装 → 有版本 → runtime_status → safe_mode）
- 通过 `run_skill_sync()` 同步执行（含 `general_runs` 审计记录）
- 支持传递 `attachment_file_ids` 到沙箱
- 输出格式检测（HTML / Markdown / text）
- 输出截断（MAX_OUTPUT = 16000 字符）

### 5.3 Agentic 循环

**在** `backend/app/api/v1/chat.py` 的 `generate()` 生成器中实现：

```python
async def generate() -> AsyncGenerator[str, None]:
    for round_idx in range(max_rounds + 1):  # N+1 次：N 次工具调用 + 1 次最终回复
        full_text = []
        tool_calls_collected = []

        async for event in stream_chat_completion(llm_messages, tools=CHAT_TOOLS):
            if event.type == "text":
                yield format_text_delta(event.data)
            elif event.type == "tool_call_start":
                yield format_tool_call_streaming_start(...)
            elif event.type == "tool_call_delta":
                yield format_tool_call_delta(...)
            elif event.type == "tool_call_done":
                tool_calls_collected.append(event.data)
                yield format_tool_call(...)

        # 保存 assistant 文本
        if assistant_content:
            append_message(conn, session_id, "assistant", assistant_content, ...)

        if not tool_calls_collected:
            break  # 无工具调用，结束

        # 执行工具
        for tc in tool_calls_collected:
            result = await asyncio.wait_for(
                loop.run_in_executor(_TOOL_EXECUTOR_POOL, executor, tc["args"]),
                timeout=tool_timeout,
            )
            yield format_tool_result(tc["id"], result)

            # 持久化 tool_call + tool_result
            append_message(conn, ..., message_type="tool_call", tool_call_id=tc["id"], ...)
            append_message(conn, ..., message_type="tool_result", tool_call_id=tc["id"], ...)

            # 追加 OpenAI 格式消息继续循环
            llm_messages.append({"role": "assistant", "tool_calls": [...]})
            llm_messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})

    yield format_finish()
```

**关键设计决策：**
- 使用 OpenAI 原生 function calling（非 prompt 注入）— 更可靠、更安全
- `role: "tool"` + `tool_call_id`（标准 OpenAI 格式）— 现代 vLLM/Ollama 已完整支持
- 工具执行通过 `ThreadPoolExecutor`（max_workers=16）限制并发
- `asyncio.wait_for` 超时控制，防止工具阻塞流

### 5.4 前端工具调用展示

`ToolInvocationCard` 组件（`Collapsible`）：
- 工具状态：执行中（旋转图标）/ 完成（绿色勾）
- 参数预览：`args` 的前 60 字符
- 结果展示：
  - `search_knowledge_base` → `KBSearchResults` 组件（文档名 + 页码 + 内容 + 相关度百分比）
  - `run_skill` + HTML/Markdown → Artifact 面板自动打开（大屏侧边栏 45% / 小屏 Dialog）
  - 其他 → `CodeArtifact` JSON 代码块

### 5.5 验证

- "帮我查阿司匹林的禁忌症" → 触发 `search_knowledge_base` → 基于检索结果回答
- "列出可用技能" → 触发 `list_review_skills` → 展示技能列表（含 runnable 标记）
- "帮我执行XX技能" / "用小灵通19查询..." → 触发 `run_skill` → 等待结果 → 基于结果回复
- 普通闲聊 → 不触发工具，直接对话
- 工具调用 UI 正确展示（调用中 + 结果）
- 循环上限：`for round_idx in range(max_rounds + 1)`，即最多 N+1 次迭代（N 次工具调用 + 1 次最终文本生成）
- 工具超时正确处理

---

## Phase 6：UX 完善

- ✅ Markdown 渲染完善（代码高亮 Shiki、表格、列表、GFM）
- ✅ 消息复制按钮（按钮容器级 hover 切换透明度）
- ✅ 流式输出状态指示（"正在思考..." / "生成中..."）
- ✅ 空状态引导（"开始对话吧"）
- ✅ 错误状态 + 重试
- ⬜ 会话标题自动生成（`auto_generate_title`，TODO）
- ⬜ 流式输出光标闪烁动画
- ⬜ 手机端响应式（chat sidebar 可折叠）
- ⬜ 会话搜索/归档

---

## 现有能力保留清单

以下能力已在当前 HEAD 实现，任何后续修改**不得回退**：

| 能力 | 前端文件 | 后端文件 | 备注 |
|------|---------|---------|------|
| 流式文本对话 | `chat/[sessionId]/page.tsx` | `api/v1/chat.py`, `llm/chat_stream.py` | Data Stream Protocol |
| 工具调用（function calling） | `chat/[sessionId]/page.tsx` | `llm/chat_tools.py`, `llm/chat_stream.py` | 3 个工具，原生 tool_calls |
| 文件上传附件 | `components/chat/ChatInputArea.tsx` | `api/v1/chat.py` | ownership 校验 + 预算控制 |
| 引用库文件 | `components/chat/ReferencedFilePicker.tsx`, `components/chat/ReferencedFileChips.tsx` | `api/v1/chat.py` | visibility 校验 + searchable 分流 |
| 模型切换 | `chat/[sessionId]/page.tsx` | `api/v1/chat.py` | `chat_available_models` 白名单 |
| 消息清除 | `chat/[sessionId]/page.tsx` | `api/v1/chat.py` | 支持 `after_seq` 参数 |
| Artifact 面板 | `components/chat/ArtifactPanel.tsx`, `components/chat/useArtifactPanel.ts` | `llm/chat_tools.py` | 大屏侧边栏 / 小屏 Dialog |
| KB 搜索结果富展示 | `chat/[sessionId]/page.tsx` | `llm/chat_tools.py` | 文档名 + 页码 + 内容 + 分数 |
| 已发布技能快捷 prompt | `components/chat/ChatInputArea.tsx` | `api/v1/skills.py` | 加载所有已发布技能（非仅 runnable），点击填充 prompt |
| 会话 CRUD | `chat/layout.tsx` | `services/chat_service.py` | 创建/切换/删除（无重命名 UI） |
| 错误恢复 | `chat/[sessionId]/page.tsx` | `api/v1/chat.py` | 错误展示 + reload() 重试 |
| Markdown 渲染 | `components/chat/MarkdownRenderer.tsx` | — | Shiki 高亮 + GFM。**共享组件**：TestRunner, ai-create 也使用 |
| 消息复制 | `chat/[sessionId]/page.tsx` | — | 按钮容器级 hover 切换透明度 |
| Feature flag 门禁 | `chat/layout.tsx`, `components/layout/app-sidebar.tsx` | `api/v1/features.py`, `main.py` | 三重保险 |

---

## Schema 基线说明

当前 HEAD 的 `chat_sessions` 和 `chat_messages` 表结构**已是目标状态**，无需增量迁移。

与原始 v6 方案相比，实际 schema 多出以下列。来源分布在两处：

| 列 | Table() 静态定义 | 启动迁移 ADD COLUMN | 说明 |
|----|:---:|:---:|------|
| `tool_call_id` | ✅ `database_pg.py:480` | ✅ `database_pg.py:874`（兜底） | 关联 tool_call + tool_result |
| `attachment_ids_json` | ❌ | ✅ `database_pg.py:875` | 上传文件 ID 列表 |
| `attachment_snapshot_json` | ❌ | ✅ `database_pg.py:876` | 附件内容快照 |
| `referenced_ids_json` | ❌ | ✅ `database_pg.py:877` | 引用库文件 ID 列表 |

**两层保障**：
- 新建表时：`metadata.create_all()` 创建 Table() 中定义的所有列（含 `tool_call_id`）
- 已有表升级时：`init_pg_tables()` 内的 `ALTER TABLE ADD COLUMN IF NOT EXISTS` 迁移脚本补齐所有列（`database_pg.py:872-880`），包括 `tool_call_id`（兜底）+ 3 个附件列
- 新增列默认 `NULL`，不影响现有记录

---

## 接口兼容表

| 端点 | 当前契约 | 保留策略 |
|------|---------|---------|
| `GET /api/v1/features` | `{chat, mcp, skill_studio, studio_max_files}` | **只增不减**。新增字段使用 optional，不删除现有字段。Skill Studio 和 Chat 前端均依赖此端点。 |
| `POST /chat/sessions/{id}/messages` | `{content, client_message_id?, file_ids?, referenced_file_ids?}` | `content` 必需，其余 optional。**不得收窄为仅 content**。 |
| `GET /chat/sessions/{id}` | 返回 `session + messages[]`（UIMessage 格式） | `messages` 数组始终包含 `content` + `parts[]`。 |
| `DELETE /chat/sessions/{id}/messages` | `?after_seq=N` optional | 保留。前端"清空上下文"功能依赖此端点。 |
| `GET /chat/models` | `[{id, name, default}]` | 保留。前端模型切换下拉依赖此端点。 |
| `PATCH /chat/sessions/{id}` | `{title?, status?, model_name?}` | 保留 `model_name` 字段。 |

---

## 回滚方案

### Chat 功能回滚

1. **Feature flag 关闭**（推荐，最小影响）：设置 `FEATURE_CHAT=false` → 后端 chat 路由不注册 + 前端入口隐藏 + layout 门禁。Chat 表数据保留但不可访问。
2. **代码回滚**（需评估共享依赖）：
   - 后端 Chat 专属（可直接删除）：`chat_service.py`, `chat_message_adapter.py`, `chat_tools.py`, `schemas/chat.py`, `api/v1/chat.py`；从 `main.py` 移除 chat 路由注册；从 `config.py` 移除 chat 配置项
   - **后端共享模块（不能直接删除）**：`chat_stream.py` 和 `data_stream_format.py` 已被 `skill_test.py` 和 `skill_studio.py` 复用。回滚 Chat 时需保留这两个文件，或先将 Skill Studio/Test 的依赖迁移到独立模块。
   - 前端 Chat 专属路由（可直接删除）：`app/(reviewer)/chat/` 目录
   - **前端共享组件（不能直接删除）**：`components/chat/` 目录中的 `MarkdownRenderer`, `ArtifactPanel`, `CodeArtifact`, `useArtifactPanel` 已被 `skill-editor/TestRunner.tsx` 和 `skill-studio/ai-create/page.tsx` 复用。回滚 Chat 时需保留这些文件（或先重命名为 `components/shared/`）。Chat 专属组件（`ChatInputArea`, `ReferencedFilePicker`, `ReferencedFileChips`）可删除。
   - 前端其他：从 `api.ts` 移除 chat 类型和函数；从 `app-sidebar.tsx` 移除 chat 导航项
   - DB：`chat_sessions` 和 `chat_messages` 表可保留（不影响其他功能）或 `DROP TABLE`
3. **工具架构回滚**：不支持从 OpenAI function calling 回退到 prompt 注入。如需更换工具架构，应前向迁移而非回退。

### 核心页面迁移回滚（Phase 4）

独立 PR，标准 `git revert` 即可。不影响 Chat 功能。

---

## 文件变更总表

> 所有文件均已存在于当前 HEAD。"操作"列标注文件在本方案中的角色。

| 阶段 | 文件 | 状态 | 说明 |
|------|------|------|------|
| P1 | `frontend/package.json` | ✅ 已就位 | Tailwind v3.4.19, shadcn deps, AI SDK 4.3.19, react-markdown, shiki |
| P1 | `frontend/postcss.config.js` | ✅ 已就位 | PostCSS 配置 |
| P1 | `frontend/tailwind.config.ts` | ✅ 已就位 | Tailwind 配置 + 主题 + `preflight: false` |
| P1 | `frontend/components.json` | ✅ 已就位 | shadcn/ui CLI 配置 (New York / zinc) |
| P1 | `frontend/src/components/ui/*.tsx` | ✅ 已就位 | shadcn 组件（28+） |
| P1 | `frontend/src/app/globals.css` | ✅ 已就位 | Tailwind directives + 200+ CSS 变量 |
| P1 | `frontend/src/app/layout.tsx` | ✅ 已就位 | CSS 导入顺序 |
| P1 | `frontend/src/app/client-layout.tsx` | ✅ 已就位 | AntdProvider + ThemeProvider + SidebarLayout 共存 |
| P2 | `backend/app/core/database_pg.py` | ✅ 已就位 | chat_sessions + chat_messages 表（含 tool_call_id, attachment 列） |
| P2 | `backend/app/core/config.py` | ✅ 已就位 | feature_chat + chat_max_*, chat_available_models |
| P2 | `backend/app/services/chat_service.py` | ✅ 已就位 | Chat CRUD + 消息管理（FOR UPDATE seq 分配） |
| P2 | `backend/app/services/chat_message_adapter.py` | ✅ 已就位 | CoreMessage ↔ UIMessage 适配 |
| P2 | `backend/app/llm/chat_stream.py` | ✅ 已就位 | 异步流式 LLM + StreamEvent + function calling |
| P2 | `backend/app/llm/data_stream_format.py` | ✅ 已就位 | Data Stream 7 种格式码（0/2/9/a/b/c/d） |
| P2 | `backend/app/schemas/chat.py` | ✅ 已就位 | Pydantic v2 请求/响应模型 |
| P2 | `backend/app/api/v1/chat.py` | ✅ 已就位 | Chat API 路由（8 个端点 + 附件 + agentic 循环） |
| P2 | `backend/app/api/v1/features.py` | ✅ 已就位 | Feature flags 常驻端点 |
| P2 | `backend/app/main.py` | ✅ 已就位 | feature_chat 条件注册 + features 无条件注册 |
| P3 | `frontend/src/app/(reviewer)/chat/layout.tsx` | ✅ 已就位 | Chat 双栏布局（Client Component + feature gate） |
| P3 | `frontend/src/app/(reviewer)/chat/page.tsx` | ✅ 已就位 | 空状态 / 新建引导 |
| P3 | `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | ✅ 已就位 | 对话页面（useChat + 附件 + Artifact + 模型切换） |
| P3 | `frontend/src/components/chat/MarkdownRenderer.tsx` | ✅ 已就位 | Markdown 渲染（Shiki 高亮 + GFM） |
| P3 | `frontend/src/components/chat/ChatInputArea.tsx` | ✅ 已就位 | 输入区（Textarea + 附件 + 引用 + 技能快选 + 模型切换） |
| P3 | `frontend/src/components/chat/ArtifactPanel.tsx` | ✅ 已就位 | Artifact 侧边栏（HTML iframe / Markdown） |
| P3 | `frontend/src/components/chat/CodeArtifact.tsx` | ✅ 已就位 | 代码块展示 |
| P3 | `frontend/src/components/chat/ReferencedFilePicker.tsx` | ✅ 已就位 | 引用文件选择器 Dialog |
| P3 | `frontend/src/components/chat/ReferencedFileChips.tsx` | ✅ 已就位 | 引用文件 chips 展示 |
| P3 | `frontend/src/components/chat/useArtifactPanel.ts` | ✅ 已就位 | Artifact 面板状态 hook |
| P3 | `frontend/src/components/layout/app-sidebar.tsx` | ✅ 已就位 | 全局导航（shadcn sidebar，chat 条件显示） |
| P3 | `frontend/src/components/layout/sidebar-layout.tsx` | ✅ 已就位 | Sidebar 布局包裹 |
| P3 | `frontend/src/lib/api.ts` | ✅ 已就位 | Chat 类型 + API 函数 + FeatureFlags + toInitialMessages adapter |
| P5 | `backend/app/llm/chat_tools.py` | ✅ 已就位 | 工具定义（function-calling）+ 3 个执行器 |
| P4 | `frontend/src/app/page.tsx` | ⬜ 待迁移 | 首页（当前使用自定义 CSS） |
| P4 | `frontend/src/app/(reviewer)/reviews/page.tsx` | ⬜ 待迁移 | 审评列表（Ant Design Table） |
| P4 | `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx` | ⬜ 待迁移 | 审评详情 |
| P4 | `frontend/src/app/(reviewer)/reviews/new/page.tsx` | ⬜ 待迁移 | 新建审评 |
| P4 | `frontend/src/app/(reviewer)/reviews/batch/page.tsx` | ⬜ 待迁移 | 批量审评 |
| P4 | `frontend/src/app/(admin)/kb/page.tsx` | ⬜ 待迁移 | 知识库 |
| P4 | `frontend/src/app/(admin)/skills/page.tsx` | ⬜ 待迁移 | 技能管理 |
| P4 | `frontend/src/app/(admin)/skills/SkillPreviewModal.tsx` | ⬜ 待迁移 | 技能预览弹窗 |
| P4 | `frontend/src/app/(admin)/skills/SkillRepoImportPanel.tsx` | ⬜ 待迁移 | 技能仓库导入面板 |
| P4 | `frontend/src/app/(reviewer)/market/page.tsx` | ⬜ 待迁移 | 用户市场 |
| P4 | `frontend/src/app/(admin)/admin-market/page.tsx` | ⬜ 待迁移 | 管理员市场 |
| P4 | `frontend/src/app/(reviewer)/general-tasks/page.tsx` | ⬜ 待迁移 | 通用任务 |
| P4 | `frontend/src/app/(admin)/audits/page.tsx` | ⬜ 待迁移 | 审计日志 |
| P4 | `frontend/src/app/(admin)/sandbox/page.tsx` | ⬜ 待迁移 | 沙箱 |
| P4 | `frontend/src/app/(admin)/releases/page.tsx` | ⬜ 待迁移 | 发布管理 |
| P4 | `frontend/src/app/(admin)/nanobot-config/page.tsx` | ⬜ 待迁移 | Nanobot 配置 |
| P4 | `frontend/src/app/(admin)/library/page.tsx` | ⬜ 待迁移 | 资料库管理 |
| P4 | `frontend/src/components/library/FileTable.tsx` | ⬜ 待迁移 | 文件表格组件 |
| P4 | `frontend/src/components/library/FileDetailPanel.tsx` | ⬜ 待迁移 | 文件详情面板 |
| P4 | `frontend/src/components/library/FolderTree.tsx` | ⬜ 待迁移 | 文件夹树组件 |
| P4 | `frontend/src/components/library/UploadDialog.tsx` | ⬜ 待迁移 | 上传对话框 |
| P4 | `frontend/src/components/antd-provider.tsx` | ⬜ 最后移除 | 所有页面迁移完成后删除 |

---

## 测试计划

### 后端单元测试

测试分布在 4 个文件中（按职责拆分）：

**`test_chat.py`** — Data Stream 格式、消息适配器、Schema、Service 基础：
- ✅ Data Stream 格式码 `0`(text)、`2`(data)、`d`(finish) + headers
- ✅ CoreMessage → UiChatMessageResponse 适配（content 拼接 + parts[] + 嵌套 toolInvocation）
- ✅ tool_call + tool_result 合并为 tool-invocation part
- ✅ 连续同 role 消息合并
- ✅ content 字段始终存在
- ✅ `build_core_messages_for_llm` 基本转换
- ✅ Schema 验证（SendMessageRequest 必需 content、UiChatMessageResponse 序列化、ToolInvocation 嵌套结构）
- ✅ Feature flag config 加载（feature_chat=true/false）
- ✅ Chat service 基础（create_session SQL 调用、默认标题"新对话"、delete_session 双表删除）
- ✅ reasoning_split `<think>` 块剥离（_get_safe_text delta 算法）
- ⚠ 未覆盖：格式码 `9`(tool_call)、`a`(tool_result)、`b`(tool_call_start)、`c`(tool_call_delta)
- ⚠ 未覆盖：孤立 tool_call 降级为 text part

**`test_chat_referenced_files.py`** — 引用文件 + 请求契约：
- ✅ `SendMessageRequest` schema 向后兼容（content + file_ids + referenced_file_ids）
- ✅ `_load_referenced_file_contents` visibility 校验
- ✅ `_materialize_snapshots` 全局字符预算截断
- ✅ 去重规则（同一 file_id 在两个字段 → upload 优先）
- ✅ api_send_message 存储 upload/reference ids 分离

**`test_chat_reference_retrieval.py`** — KB 检索优先级：
- ✅ searchable 引用文件 → referenced_doc_ids 传入工具 context
- ✅ non-searchable 引用文件 → fast-path 注入
- ✅ execute_search_kb 优先搜索 referenced_doc_ids
- ✅ 不足 top_k 时 broader 搜索补充

**`test_chat_skill_tool.py`** — run_skill 工具：
- ✅ CHAT_TOOLS 格式验证 + 所有工具有 executor
- ✅ run_skill 按名称模糊匹配（基础场景，非排序验证）
- ✅ run_skill 未找到技能返回错误
- ✅ list_review_skills runnable 标记（default 可执行 / non-general_flexible 不可执行）
- ✅ executor 签名兼容（context=None / 无 context）
- ✅ 超时错误 JSON 形状检查
- ✅ _detect_output_format（html / markdown / text）
- ⚠ 未覆盖：模糊匹配排序（精确 > 前缀 > 包含）
- ⚠ 未覆盖：general_runs 审计记录验证

**⚠ 当前缺失覆盖汇总（需补充）：**
- Data Stream 格式码 9/a/b/c（工具流式事件）
- 孤立 tool_call 降级为 text part
- `api_clear_messages`（DELETE /messages + after_seq 参数）
- 模型名白名单验证（`_validate_model_name` → 422）
- `GET /api/v1/features` 常驻可达（feature_chat=false 时仍返回）
- Session ownership 校验（403 拒绝非 owner）
- `GET /chat/models` 端点
- seq 单调递增 + FOR UPDATE 锁集成验证
- Feature flag 关闭时 chat 路由不可达
- run_skill 模糊匹配排序验证
- general_runs 审计记录验证

### 前端回归矩阵

| 场景 | 验证点 | 涉及组件 |
|------|--------|---------|
| 基础对话 | 创建会话 → 发消息 → 流式文本逐字出现 → 历史加载 | `useChat`, `MessageBubble` |
| 会话管理 | 新建/切换/删除 | `chat/layout.tsx` |
| 工具调用 | 触发 → 流式 tool_call → 执行 → 结果展示 | `ToolInvocationCard`, `Collapsible` |
| KB 搜索结果 | 结构化展示（文档名 + 页码 + 内容 + 分数） | `KBSearchResults` |
| run_skill + Artifact | 执行 → HTML/Markdown → 侧边栏自动打开 | `ArtifactPanel`, `useArtifactPanel` |
| 文件上传 | 选择文件 → 上传中 spinner → 附件预览 → 发送 | `ChatInputArea` |
| 引用库文件 | 打开 Picker → 选择 → chips 展示 → 发送 | `ReferencedFilePicker`, `ReferencedFileChips` |
| 模型切换 | 下拉选择 → PATCH session → 后续消息使用新模型 | `handleModelChange` |
| 清空上下文 | 点击清空 → 消息列表清空 → 可继续对话 | `handleClearContext` |
| 技能快选 | 展示所有已发布技能 → 点击 → prompt 自动填充 | `ChatInputArea` |
| 错误恢复 | 流式出错 → 显示错误 → 点击重试 → 恢复正常 | `reload()`, `streamError` |
| Markdown | 代码高亮 + 表格 + 列表 + GFM | `MarkdownRenderer` |
| 消息复制 | 按钮容器 hover → 透明度切换 → 点击复制 | `chat/[sessionId]/page.tsx` |
| Feature gate | 关闭 → Sidebar 无入口 + /chat 显示"未启用" | `app-sidebar.tsx`, `chat/layout.tsx` |
| 空状态 | 新会话 → 显示"开始对话吧" | `page.tsx` |
| 响应式 | 小屏 Artifact → Dialog 模式 | `Dialog`, `isLargeScreen` |

### 全量后端回归

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s backend/tests -p 'test_*.py' -v
```

### E2E 手动验证

```bash
# 1. .env: FEATURE_CHAT=true, LLM_MOCK_MODE=true
# 2. cd backend && uvicorn app.main:app --reload
# 3. cd frontend && npm run dev
# 4. http://127.0.0.1:3000/chat → 完整回归矩阵
# 5. FEATURE_CHAT=false → 验证三重门禁
```

---

## 风险与注意事项

1. **Tailwind + Ant Design 共存**：已通过 `corePlugins: { preflight: false }` 禁用 Tailwind base reset。过渡期两套 CSS 共存，构建产物会增大。Sidebar 已完全迁移到 shadcn，其余页面渐进迁移。
2. **AI SDK 协议演进**：当前锁定 v4 Data Stream Protocol。`data_stream_format.py` 和 `chat_stream.py` 隔离了协议细节，但这两个模块已被 `skill_test.py` 和 `skill_studio.py` 复用——升级协议时影响面不限于 Chat，需同步验证 Skill Studio 和 Skill Test 的流式链路。v5 使用 UI Message Stream（JSON SSE 格式），协议完全不同。
3. **工具调用可靠性**：原生 function calling 比 prompt 注入**更可靠**，但仍依赖模型能力。工具参数 JSON 解析失败时降级为 `{"_raw": args_text}`。
4. **Feature flag 三重保险**：`FEATURE_CHAT=false` 时 — 后端 chat 路由不注册 + Sidebar 不显示入口 + Chat layout 显示"未启用"。`/api/v1/features` 端点常驻可达。
5. **文件附件安全**：`[ATTACHED_FILE]` 闭合标签 escape + system prompt 声明忽略附件中的行为修改指令 + 字符预算限制（5 文件 / 8K per file / 16K total）。
6. **TODO — 会话标题自动生成**：`auto_generate_title` 未实现，新会话标题固定为"新对话"。可在首条消息后 fire-and-forget 调 LLM 生成。
7. **TODO — 心跳机制**：长工具执行期间（run_skill 可能 30-60 秒）无 keepalive 心跳，可能触发前端/代理超时。可通过 `format_data_part([{"type":"keepalive"}])` 每 5 秒发送。
