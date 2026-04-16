# Plan: Skill Run 页面改造 v2 — 绑定 Skill 的 Mini Chat

## 背景

当前 `/skills/{skillId}/run` 页面是单轮执行模式：左侧参数表单，右侧单次输出。很多 `general_flexible` skill 实际需要多轮追问、补充上下文、确认结果，现有页面无法承载。

本次改造目标不是把 run 页变成“普通 chat + 预选一个 skill”，而是做成一个**绑定单个 skill 的专用会话页**，同时保留现有 public run 的运行语义：

- 同样的可见性与权限判断
- 同样的安装来源与有效版本解析
- 同样的 `deep_agent` readiness / bound files gate
- 同样的审计链路与 artifact 下载能力
- 不因为改成 chat 而把现有 schema-based skill 跑坏

---

## 目标

1. 用户在 `/skills/{skillId}/run` 中可以和该 skill 进行多轮对话。
2. 每一轮都只能执行当前绑定 skill，不能切换 skill，不能退化成通用 chat。
3. 继续复用 chat 的消息持久化、tool_call / tool_result 展示、artifact 渲染。
4. 继续复用 public run 的 gating 和版本解析，不能出现“run 页能跑 / mini chat 不能跑”或反之。
5. 对已有 `input_schema` skill 保持兼容，不能简单删除表单。

---

## 非目标

- 不把该页面纳入普通 `/chat` 侧边栏会话列表。
- 不支持在 run 页切换模型、切换 skill、浏览技能列表。
- v1 不引入附件上传、资料引用等通用 chat 上下文能力。
- v1 不保留旧 `run-stream` 那种“技能内部 token 级实时流式输出”；每轮仍走 chat SSE 协议，但 skill 输出以单次完成结果返回。

---

## 核心决策

### 1. 不走“prompt 强制 LLM 调 run_skill”，改走服务端专用分支

`pinned skill` 不能依赖通用 chat 的 system prompt 来“劝”模型调用 `run_skill`。  
当 session 是 pinned 模式时，`POST /chat/sessions/{sessionId}/messages` 直接进入**专用 pinned-turn executor**：

- 不使用通用 `_SYSTEM_PROMPT`
- 不开放 `list_review_skills` / `search_knowledge_base` / `create_scheduled_task`
- 不让模型决定“本轮是否调用 skill”
- 服务端固定执行当前 skill，并把结果写回 chat message 流

这样才能硬性保证“每条消息只走当前 skill”。

### 2. pinned session 继续复用 chat 会话表，但必须是独立 session_type

新增并使用：

- `chat_sessions.session_type = 'pinned_skill'`
- `chat_sessions.pinned_skill_id`
- `chat_sessions.pinned_inputs_json`

其中：

- `session_type` 用于把 pinned session 从普通 chat 列表隔离开
- `pinned_skill_id` 用于绑定 skill
- `pinned_inputs_json` 用于保存当前会话最近一次结构化表单输入，支持刷新后恢复

### 3. 运行语义统一复用 public run target

每次 pinned turn 执行前，统一调用 `resolve_public_run_target()`，而不是自己再写一套 skill 查询逻辑。

这样可以确保以下行为与现有 `/skills/{skillId}/run` 一致：

- skill 可见性
- `general_flexible` / `medical_strict` 分流
- `published` gate
- owner/admin bypass
- install source 解析
- pinned install version 解析
- `deep_agent` runtime readiness
- `no_bound_files` gate

### 4. 不删除表单，改为“结构化上下文 + 对话输入”的 hybrid 模式

run 页左侧改造后：

- 始终保留 skill 信息卡片
- 若 skill 有 `input_schema.fields`，继续展示结构化表单
- 表单不再触发单次运行，而是作为该会话的“固定运行上下文”
- 左侧底部新增对话输入框

发送一轮消息时：

- 当前消息文本作为“本轮用户补充”
- 表单值作为“结构化上下文”
- 两者一起送入 pinned-turn executor

这样既支持多轮对话，也不破坏现有依赖 `{{variable}}` 模板替换的 skill。

---

## 页面行为

## 左侧

- Skill 信息卡片：`skill_name`、`skill_code`、版本、`runtime_mode`
- 如果 `input_schema.fields` 非空，显示“运行上下文”表单
- 输入框固定在左侧底部
- 操作按钮：
  - `发送`
  - `停止`（本轮执行中）
  - `新建对话`

发送规则：

- `textarea` 有内容时可发送
- 或者存在有效的结构化输入时可发送首轮
- required fields 继续沿用当前 `validate_inputs()` 规则

## 右侧

- 对话消息流
- tool_call / tool_result 卡片
- artifact 预览与下载
- 刷新后恢复历史消息

首屏空态：

- 无历史消息时显示引导文案，不显示旧版“点击运行”

---

## 会话生命周期

### Session 解析

run 页不直接调用通用 `createChatSession()`，新增专用接口：

`POST /chat/pinned-sessions/resolve`

请求：

```json
{ "skill_id": "..." }
```

行为：

1. 校验当前用户对该 skill 至少有 run-config 可见权限
2. 查找当前用户下 `session_type='pinned_skill' AND pinned_skill_id=:skill_id AND status='active'` 的最新会话
3. 若存在则返回该 session
4. 若不存在则创建新 session 并返回

### 新建对话

run 页点击“新建对话”时：

1. 将当前 pinned session 置为 `archived`
2. 新建同一 skill 的 pinned session
3. 表单值重置为 run-config 默认值
4. 进入空白消息流

不使用“清空消息但复用同一个 session_id”，避免并发和状态歧义。

### 普通 chat 隔离

普通 `/chat` 列表默认只展示：

- `session_type='chat'`
- `session_type='scheduled_notify'`

`pinned_skill` session 不进入普通 chat 侧边栏。

---

## Backend 设计

### 1. 数据库

在 `chat_sessions` 上新增：

```sql
ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS pinned_skill_id VARCHAR;
ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS pinned_inputs_json TEXT;
```

复用现有 `session_type` 列，新增取值：

- `chat`
- `scheduled_notify`
- `pinned_skill`

建议新增索引：

```sql
CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_sessions_user_active_pinned_skill
ON chat_sessions(user_id, pinned_skill_id)
WHERE session_type = 'pinned_skill' AND status = 'active';
```

说明：

- 同一用户同一 skill 同时只允许 1 个 active pinned session
- “新建对话”必须先 archive 旧 session，再创建新 session
- `resolve_pinned_session()` 需要带重试逻辑，处理并发创建时的唯一索引竞争

### 2. Schema / API 合同

新增：

- `ResolvePinnedSessionRequest`
- `PinnedChatSessionResponse` 复用 `ChatSessionResponse` 字段并补充：
  - `session_type`
  - `pinned_skill_id`
  - `pinned_inputs_json`

`get_session()` / `list_sessions()` / `api_get_session()` 的返回结构都要补齐这些字段，避免前后端契约不一致。

`SendMessageRequest` 扩展：

```python
class SendMessageRequest(BaseModel):
    content: str
    client_message_id: Optional[str] = None
    file_ids: Optional[List[str]] = None
    referenced_file_ids: Optional[List[str]] = None
    pinned_inputs: Optional[Dict[str, str]] = None
```

约束：

- 仅 `session_type='pinned_skill'` 时允许消费 `pinned_inputs`
- 普通 chat 忽略该字段

### 3. Session Service

`chat_service.py` 补充：

- `create_pinned_session(...)`
- `resolve_pinned_session(...)`
- `archive_session(...)`

`create_session()` 不承担 pinned 逻辑，避免通用入口绕过校验。

### 4. pinned-turn executor

在 `backend/app/api/v1/chat.py` 中对 `api_send_message()` 分支：

- 普通 session：继续走现有通用 chat 编排
- `pinned_skill` session：进入新分支 `_handle_pinned_skill_turn(...)`

执行流程：

1. 校验 session owner
2. 读取 `session.pinned_skill_id`
3. 调 `resolve_public_run_target()` 校验当前 skill 仍然可运行
4. 若当前 target 不可运行：
   - 返回 409 / 422
   - 响应体带 `block_reason` / `block_message`
   - 前端把 run 页切回现有 blocked state
5. 检查是否已有 in-flight pinned turn
   - 规则：若最新一条核心消息是当前 session 上一个 pinned turn 写入的 `tool_call`，且尚未落对应 `tool_result + assistant text`，则本次请求返回 409
   - 目标：避免两个 tab 同时向同一个 pinned session 发消息导致轮次交叉
6. 校验 `pinned_inputs`
   - 若 skill 有 `input_schema`，调用现有 `validate_inputs()`
7. 构造本轮真实 `input_text`
8. 若本轮 `pinned_inputs` 与 `session.pinned_inputs_json` 不同，则更新 `chat_sessions.pinned_inputs_json`
   - 仅在“成功受理发送请求”时更新
   - 不在前端每次表单编辑时写库
9. 写入 user message
10. 写入 synthetic tool_call message
   - `tool_args_json` 只记录当前用户消息、skill 名称、是否携带结构化输入
   - 不把完整 transcript 原样写进 tool args，避免消息流卡片失控
   - `tool_call_id` 由服务端生成，统一使用 `pinned-<sessionId>-<seq>` 前缀，避免与 LLM tool_call_id 混淆
11. 执行固定 skill
12. 写入 tool_result message
13. 写入 assistant text message
14. 返回 chat SSE 流

### 5. input_text 构造规则

新增专用 helper，例如 `build_pinned_skill_input_text(...)`。

输入来源：

- 当前 `pinned_inputs`
- 历史 user / assistant text 消息
- 当前用户消息

规则：

1. 若有 `pinned_inputs`：
   - 先调用现有 `_build_input_text(version, pinned_inputs)` 生成结构化块
2. 历史上下文只取 user / assistant 文本消息
   - 不把 `tool_result` JSON 原样塞回 transcript
3. 按 runtime_mode 区分历史策略：
   - `default`：带最近文本历史，最多 20 条 text message，且总长度不超过 12k chars
   - `deep_agent`：不带完整历史，只带“最近 1 轮 user + assistant 文本摘要窗口”，总长度不超过 4k chars
4. 统一拼接为：

```text
[STRUCTURED_CONTEXT]
...
[/STRUCTURED_CONTEXT]

[CONVERSATION]
用户: ...
技能: ...
[/CONVERSATION]

[CURRENT_USER_MESSAGE]
...
[/CURRENT_USER_MESSAGE]
```

说明：

- 两种 runtime 都使用同一套编译入口，但历史窗口策略不同
- `deep_agent` 仍是“每轮一次独立 run”，只保留最小必要的跨轮上下文，避免 prompt 膨胀

### 6. skill 执行路径

新增 pinned 专用执行函数，底层仍复用 `run_skill_sync()`：

- skill_id 来自 `session.pinned_skill_id`
- version 来自 `resolve_public_run_target()`
- 通过 `options_override` 记录来源：

```json
{
  "_source": "pinned_skill_chat",
  "chat_session_id": "...",
  "pinned_skill_id": "...",
  "turn_mode": "pinned"
}
```

这样 general_runs 审计仍然可追溯。

### 7. SSE 返回形式

仍使用现有 AI SDK data stream 协议，顺序为：

1. synthetic `tool_call_start`
2. synthetic `tool_call`
3. 等待 skill 执行
4. `tool_result`
5. assistant text delta
6. finish

注意：

- v1 的 assistant text 可以一次性输出完整结果，不要求技能内部 token 级流式透传
- 右侧消息流仍能正常渲染 tool 卡片和 artifact
- 默认模式下保留技能内部 token 级流式输出不是 v1 目标；先优先保证 pinned turn 语义、持久化和断线恢复闭环

---

## Frontend 设计

### 1. 页面加载顺序

`frontend/src/app/skills/[skillId]/run/page.tsx`

加载流程改为：

1. `getSkillRunConfig(skillId)`
2. 若 run-config blocked：
   - 沿用当前 not found / medical strict / blocked 页面
3. 调 `resolvePinnedSession(skillId)`
4. `getChatSession(sessionId)`
5. 用 `pinned_inputs_json` 恢复左侧表单状态
6. 用 chat messages 恢复右侧消息流

### 2. 左侧输入区

不直接复用当前 `ChatInputArea`。

原因：

- 现有 `ChatInputArea` 自带模型切换
- 自带技能浏览器
- 自带附件 / 引用资料
- 自带“清空上下文”语义
- 布局固定在消息流底部

v1 新建一个更小的 `PinnedSkillInputPanel`：

- 支持 textarea
- 支持发送 / 停止 / 新建对话
- 支持可选结构化表单
- 不暴露通用 chat 工具栏

### 3. 消息流复用

将现有 chat 页内联实现拆成可复用组件：

- `MessageThread`
- `MessageBubble`
- `ToolInvocationCard`
- `ArtifactPanel` / `ArtifactCard`

run 页复用消息渲染，不复用 chat 页整体容器。

实施方式：

- PR3 内先做“纯提取、不改行为”的组件抽离
- 再让 run 页接入这些组件
- 不直接嵌入整个 chat session 页面，避免把模型切换、技能浏览、引用资料、普通 chat 工具栏一起带入 run 页

### 4. 表单状态

若 skill 有 `input_schema.fields`：

- 左侧继续渲染 `FormPreview`
- 每次发送时把当前 form state 一并提交为 `pinned_inputs`
- 后端仅在本轮 `pinned_inputs` 与当前 session 快照不同的情况下更新 `pinned_inputs_json`

刷新后：

- 若 session 有 `pinned_inputs_json`，优先用它恢复
- 否则回退到 run-config 默认值

### 5. 新建对话

run 页“新建对话”按钮行为：

1. archive 当前 pinned session
2. resolve 新 session
3. 切换到新 session 的空消息流
4. 表单重置为默认值

不走普通 chat 的 `clearChatMessages()`。

---

## 不改动的部分

- 普通 `/chat` 的通用编排逻辑
- 现有 `/skills/{skillId}/run-config` gate 语义
- `run_skill_sync()` 的默认 / deep_agent 执行主链路
- artifact 下载接口
- RBAC 基础能力

---

## PR 拆分

## PR1：Backend groundwork

- DB migration：`pinned_skill_id`、`pinned_inputs_json`
- session schema / service / response contract 补齐
- `resolve_pinned_session` API
- `list_sessions` 默认排除 `pinned_skill`
- unit tests for session resolve / list filtering

## PR2：Pinned turn executor

- `api_send_message()` pinned 分支
- transcript 编译 helper
- 复用 `resolve_public_run_target()`
- synthetic tool_call / tool_result persistence
- stale session / blocked target handling
- backend tests for default / deep_agent / schema-based paths

## PR3：Frontend run page

- run 页接 pinned session resolve
- 左侧 hybrid 输入区
- 右侧消息线程复用
- 新建对话 / 刷新恢复 / blocked fallback

---

## 验证

### Backend

1. pinned session resolve：同一用户同一 skill 重复进入页面时复用 active session。
2. pinned session 不出现在普通 `/chat` 列表。
3. `medical_strict` skill 仍返回现有 blocked state，不能创建可发送的 pinned session。
4. 非 owner 的 installed skill、system install、default install、pinned install version 行为与 public run 一致。
5. skill 被下线 / 运行时失效后，旧 session 下一次发送返回明确 `block_reason`。
6. schema-based skill：
   - required fields 缺失时报错
   - `{{variable}}` 替换仍生效
7. deep_agent skill：
   - `runtime_not_ready`
   - `no_bound_files`
   - ready path + artifact result
8. synthetic `tool_call_id` 使用 `pinned-` 前缀，不与普通 chat 的 LLM tool_call_id 混淆。
9. 并发安全：
   - 两个 tab 同时 resolve 同一 skill，只产生 1 个 active pinned session
   - 两个 tab 同时 send 到同一 session，第二个请求收到 409 in-flight turn 错误

### Frontend

1. 无 schema skill：直接多轮对话可用。
2. 有 schema skill：左侧表单保留，发送时带上 form state。
3. 刷新页面后：
   - 历史消息恢复
   - 左侧表单恢复
4. “新建对话”后：
   - 旧会话归档
   - 新会话为空
   - 表单重置
5. tool_result 中的 artifact 链接可打开。

### 回归

1. 普通 `/chat` 行为不变。
2. 旧 public run blocked 页面不变。
3. `scheduled_notify` session 仍正常显示。

---

## 交付后判定标准

满足以下条件才算完成：

1. `/skills/{skillId}/run` 已可进行多轮会话。
2. 每一轮都由服务端固定执行该 skill，而不是依赖模型自行挑选。
3. 现有 schema-based skill 不因页面改造失效。
4. 普通 chat 列表与行为不被 pinned session 污染。
5. 默认 / deep_agent 两类 skill 都有自动化测试覆盖。
