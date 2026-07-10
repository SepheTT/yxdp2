# Chat Assistant Turn Surface Redesign Plan

日期：2026-07-10

状态：review draft，仅写计划，不包含代码修改。

## 背景

上一轮已经把 Assistant Turn 的一部分展示逻辑收敛到 `deriveAssistantTurnView(...)`，并修复了 Markdown artifact 阅读态、hidden downloads、auto-open、fallback consumed 集合等问题。但 3001 上的真实 UI 继续暴露出更根本的问题：chat 主阅读区仍然像“工具执行面板”，而不是“对话回复”。

这次 plan 的目标不是继续把按钮缩小一圈，而是重新划清三层边界：

- Chat 主区：回答本身、必要提示、轻量结果入口。
- Artifact/文件区：长文档、多文件、下载/保存/编辑。
- 执行过程：工具步骤、warning 详情、debug 信息。

## 真实问题样本

### 1. 运行态重复

样本：同一个正在运行的 turn 同时显示：

- 外层 `生成中`
- 卡片标题旁 `进行中`
- 标题 `正在处理你的请求`
- footer `进行中 · 第 1 轮 · 执行过程`

判断：不好。技术上可能分别来自 chat stream 和 tool/run state，但对用户是同一个状态，不应重复出现。

### 2. Artifact 打开入口过重

样本：单个 artifact 结果中，`展示结果` 是深色大胶囊按钮。

判断：按钮视觉重量超过标题和摘要。打开右侧面板只是辅助入口，不应成为 chat 主区 primary CTA。已打开状态也不应显示成一个大按钮。

### 3. 普通问答过度 artifact 化

样本：用户问“你还能干啥”，系统生成 `联网能力` artifact，并提示“请在面板中查看完整内容”。

判断：这是路由策略问题。此类短问答/能力说明应直接在 chat 中回答，不应默认生成 artifact。

### 4. 多文件结果按钮泛滥

样本：用户问“你现在能做 PPT 了吗？”，结果卡中平铺了下载 PPT、保存资料库、下载说明 md、已保存、展示结果、打开说明文件等多个大按钮。

判断：这仍是旧工具面板思路。多文件结果应是紧凑文件列表，每个文件行带小操作，而不是把所有 action 平铺为同级大按钮。

### 5. 历史消息误显示 running

样本：多天前的历史记录显示 `正在处理，已有结果`，但正文明确有 `Agent 执行失败: tool runtime exceeded max_steps (24)`。

判断：历史回放不应仅凭旧 invocation state 显示 running。running 必须结合当前活跃会话状态判断。

### 6. 消息缺少时间戳

样本：用户查看多天前历史记录时，无法判断消息时间，也无法辅助判断状态是否可信。

判断：每条消息需要轻量时间戳，但不能和状态/按钮混成噪音。

## 目标

- 普通问答直接在 chat 中输出。
- 单 artifact 只显示轻量 `查看结果` / `右侧已打开` 入口。
- 多文件结果显示紧凑 ResultList，不再平铺大按钮。
- 运行/完成/失败状态只出现一次。
- 历史消息不会显示假 running。
- warning 主区只保留摘要，详情进执行过程。
- 每条消息显示轻量时间。
- unknown/debug/naked JSON tool 继续 fallback，不被吞。

## 非目标

- 不重写后端 agent 执行机制。
- 不改变文件生成能力本身。
- 不删除 artifact panel。
- 不在本轮解决所有视觉主题/配色问题。
- 不把调试信息永久隐藏；只是默认折叠。

## P1：修正状态模型与历史 running

### 问题

当前状态推导仍可能把历史消息判为 `runningWithResult`，并且同一 turn 多处展示 running。

### 改造

在 `deriveAssistantTurnView(...)` 输入增加活跃上下文，建议字段：

```ts
type AssistantTurnRuntimeContext = {
  isLatestAssistantMessage: boolean;
  chatStatus: "submitted" | "streaming" | "ready" | "error";
  isStreaming: boolean;
};
```

或直接传：

```ts
isActiveTurn: boolean;
```

硬规则：

- 只有 `isActiveTurn === true` 才允许 `running` / `runningWithResult`。
- 历史消息即使存在非 terminal invocation state，也不能显示 running。
- 状态推导必须先处理 terminal signal，再处理 running signal：
  1. 先把非 active turn 的 running signal 清零。
  2. 再识别 terminal failed/blocked/cancelled。
  3. terminal failed/blocked/cancelled 优先于 running，即使 active turn 里仍残留 stale running invocation。
- 同一 turn 有 terminal failed/blocked/cancelled signal 时：
  - 有可用结果：`partial_success`
  - 无可用结果：`failed` / `blocked` / `cancelled`
- 只有没有 terminal signal、且 active turn 仍在 streaming/submitted 时，`running + hasUsableResult` 才是 `status: "running"` + `flags.runningWithResult = true`。
- `isActiveTurn` 建议在 ChatView 层推导：`!isInitialHistoryMessage && isLatestAssistantMessage && (chatStatus === "streaming" || chatStatus === "submitted" || isStreaming)`。最终实现需以现有 `useChat` 状态命名为准。

### UI 规则

- 有 AssistantTurnCard 时，ChatView 外层 `生成中` 不显示。
- Running card 只保留一个视觉表达：
  - spinner + `正在处理你的请求`
- 不再额外显示 `进行中` badge。
- footer 不再重复 `进行中`。

### 验收

- 多天前历史失败记录不显示“正在处理”。
- active running turn 不同时出现 `生成中` 和 `进行中`。
- `tool runtime exceeded max_steps` 类失败不会被 running 覆盖。

## P1：普通问答直接 chat inline

### 问题

短问答、能力说明、概念解释被包装成 artifact，导致用户必须去右侧看文档。

### 改造

这里不能主要靠前端按字数猜“短答”。`deriveAssistantTurnView(...)` 当前只拿 message/blocks/previews/panelState，不拿用户原始意图；仅靠内容阈值会误伤“生成一个简短 README / 小表格 / 说明文件”这类明确交付。

应先在后端定义 answer surface contract，再让前端按契约渲染。

#### 后端 answer surface contract

建议在 default-agent runtime 输出或投影阶段明确一种稳定字段，例如：

```json
{
  "answer_surface": "chat_inline | artifact | file_group | rich_artifact",
  "surface_reason": "ordinary_answer | explicit_deliverable | long_structured_output | downloadable_file | rich_display",
  "primary_artifact": true
}
```

规则：

- `chat_inline`：普通问答、能力说明、概念解释、小建议、短说明。不得生成 `summary_plus_artifact` / `file_summary_plus_artifact` / rich projection。
- `artifact`：用户明确要求文档、报告、表格、长 Markdown、可阅读文件，或输出确实是长结构化内容。
- `file_group`：用户明确要求下载、PPT、CSV、JSON、PDF、多文件交付。
- `rich_artifact`：图表、表格、文档视图等需要 rich renderer 的结果。

需要点名检查和修改的真实路径：

- `backend/app/services/default_agent_chat_service.py` 的 Output surface policy。当前策略在约 15 行 / 1200 字以上鼓励写 `/output`，需要加入“普通问答不写文件，不投影 artifact”的更硬约束。
- `backend/app/api/v1/chat.py` 中 default-agent projection 分支：
  - rich projection：`rich_summary_plus_artifact`
  - long output projection：`summary_plus_artifact`
  - file-backed projection：`file_summary_plus_artifact`
- 这些 projection 函数应先检查 answer surface / explicit deliverable / long structured evidence，再决定是否生成 `answer_projection`。

#### 前端保守兜底

前端不能把明确文件交付降级为 inline。只允许非常保守地处理：

- 后端明确标记 `answer_surface === "chat_inline"` 时，按 `text_result/plain` 渲染。
- 没有 surface 字段的历史数据，只做显示降噪，不擅自删除 artifact/file 能力。
- 如果已有 artifact/file actions，前端最多降低视觉权重，不应吞 open/download/save。

### 验收

- “你还能干啥”直接在 chat 中回答。
- “你现在能做 PPT 了吗”直接说明能力。
- “帮我生成 10 页 PPT”才进入文件/artifact 结果。
- 后端测试证明普通短答不生成 `answer_projection` / artifact meta；明确 PPT/报告/下载意图才生成。

### 历史 artifact 兼容策略

旧消息里已经存在的 `summary_plus_artifact`、`file_summary_plus_artifact`、rich projection 不能靠前端强行改写为普通问答，否则会丢打开、下载、保存入口。

本轮策略：

- 不做数据迁移。
- 不把旧文案当作新的 surface contract。
- 前端只隐藏/改写 UI chrome，例如 `已生成完整结果（约 N 行 / N 字）`、`已保存为 Artifact`、`生成结果` 这类内部说明。
- 旧 artifact/file actions 仍按 descriptor 渲染，不能因为去噪被吞。
- 新消息是否生成 artifact，必须由后端 `answer_surface` / projection policy 决定。

## P1：用 ResultList 替代 actions 平铺

### 问题

多结果场景中，download/save/open/already-saved 被渲染为多个大按钮，主区像操作面板。

### 改造

不要在 `AssistantTurnCard` 中直接 `actions.map(button)`。

新增 ResultList 纯 descriptor。注意：这里不能把 hook 状态塞进 `deriveAssistantTurnView(...)`，否则会破坏纯投影边界。`deriveAssistantTurnView(...)` 只输出 descriptor；组件层再用 `artifactPanelState`、`useSavedArtifacts(...)`、download/open handlers 解析状态和副作用。

```ts
type TurnResultUnit = {
  key: string;
  title: string;
  kind: "document" | "file" | "artifact" | "table" | "code" | "other";
  subtitle?: string;
  primary?: boolean;
  panelKey?: string;
  panelData?: ArtifactPanelData;
  artifactId?: string;
  file?: {
    runId: string;
    path: string;
    filename: string;
    sizeBytes?: number;
  };
  actions: TurnResultAction[];
};

type TurnResultAction =
  | { kind: "open_panel"; key: string; panelKey: string; panelData: ArtifactPanelData; artifactId?: string }
  | { kind: "download"; key: string; runId: string; path: string; filename: string; sizeBytes?: number }
  | { kind: "save"; key: string; runId: string; path: string; filename: string }
  | { kind: "copy"; key: string; text: string };
```

组件层状态 resolver：

```ts
type RenderedResultItemState = {
  isOpen: boolean;     // 来自 artifactPanelState.panelKey
  isSaved?: boolean;   // 来自 useSavedArtifacts(runId)
  isSaving?: boolean;  // 来自 useSavedArtifacts(runId)
};
```

多 runId 保存状态不能用一个全局 runId；必须按 action/file 的 `runId + path` 查询。

与 fallback 的关系：

- 被 `consumedToolCallIds` 消费的 run_skill/default_agent 结果进入 ResultList。
- unknown/debug/naked JSON tool 不消费，继续 ToolInvocationCard fallback。
- hidden pinned downloads：如果被 ResultList 消费，输出 `consumedHiddenDownloadKeys`；未消费的继续走 ChatView 的 `GeneratedFileDownloadStrip` fallback。
- rich primary + fallback file：同一路径只算一个 result unit，但仍保留 download/save action。
- run_skill artifacts、多 artifact metas、多下载文件都必须稳定映射为 result units/actions。

展示规则：

- 单结果：
  - 摘要下方一行 inline `查看结果 ->`
  - 已打开则显示 `右侧已打开 ✓`
- 多结果：
  - 显示 `已生成 N 个文件`
  - 默认展示最多 2-3 个 result rows。
  - 其余折叠为 `更多文件 N 个`。
- 每个文件行右侧放小图标/文字操作：
  - 下载
  - 查看
  - 保存/已保存
- `已保存` 绑定到具体文件行，不单独占一个大按钮。

### 验收

- PPT 多文件结果不再出现 5-6 个同级大胶囊按钮。
- 主结果可识别，例如 PPT 是主结果，说明 md 是次要结果。
- 文件名长时不撑爆布局。
- 保存状态能看出对应哪个文件。
- open/download/save/copy descriptor 完整保留，不丢 panelData、runId/path/filename。
- hidden pinned download 未被消费时仍 fallback。

## P1：Artifact open action 降级

### 问题

`展示结果` 深色大按钮视觉过重。

### 改造

- 文案从 `展示结果` 改为 `查看结果`。
- 用 inline/ghost/link 风格，不使用深色实心大按钮。
- 已打开时不显示操作按钮，只显示轻量状态：
  - `右侧已打开 ✓`
- 对单 artifact，入口和 `执行过程` 同一层级。

### 验收

- `查看结果` 不压过标题和摘要。
- 已打开状态不是大 CTA。

## P1：Warning 与执行过程降噪

### 问题

footer 出现 `部分完成 · 执行完成 · 执行过程`，状态语义混乱。

### 改造

主区 warning：

- 只显示一行摘要，例如：
  - `部分步骤受限，2 条提示。`
  - `部分步骤失败，详情见执行过程。`

footer：

- 只放轻量入口：
  - `2 条提示`
  - `执行过程`
  - 时间戳
- 不显示 `执行完成` 这类内部执行状态。
- 失败原因摘要可显示一次，但详情必须在执行过程。

### 验收

- 不出现 `部分完成 · 执行完成` 这种自相矛盾组合。
- 主区不会铺 warning URL 列表。
- 执行过程展开后详情仍完整。

## P2：消息时间戳

### 问题

历史对话无法判断消息时间。

### 数据契约

当前真实契约已经存在：

- `backend/app/services/chat_message_adapter.py` 写出 `createdAt`。
- `frontend/src/lib/api.ts` 的 `ApiChatMessage` 已有 `createdAt?: string`。
- `toInitialMessages(...)` 已将 `createdAt` string 转成 `Date`。

因此历史消息不要新增 `created_at` 字段，也不要改成 snake_case。计划重点应是：

- 历史消息直接使用现有 `createdAt`。
- 实时 streaming / newly appended messages 要补稳定时间来源，避免只有历史回放有时间。
- MessageBubble/MessageLike 层统一读取 `createdAt?: Date | string`，渲染时 normalize。
- 如果 useChat 新消息没有 createdAt，则在前端 append/send 时赋本地时间，或由后端 stream 首包/持久化回读补齐；二者需选一个并测试 history/realtime 一致性。

### 显示规则

- 今天：`14:32`
- 昨天：`昨天 14:32`
- 更早：`7月3日 14:32`
- 跨年：`2025年12月28日 14:32`
- hover/title 显示完整时间。

位置：

- 用户消息：气泡下方右侧。
- assistant 消息：卡片 footer 轻量显示。

### 验收

- 每条历史消息可见时间。
- 新发送/实时生成的消息也有时间。
- 刷新后时间不变化、不消失。
- 时间不和按钮、状态抢位置。

## P2：视觉密度统一

### 改造

- 卡片内边距减少，避免工具面板感。
- 操作用 icon button 或 inline text。
- 文字按钮只用于唯一主动作。
- 文件列表行高固定，长文件名 truncate。
- 移动端不依赖 hover：
  - 常驻小图标，或
  - 更多菜单。

## P2：刷新一致性与回放

### 问题

当前目标之一是实时完成态和历史回放一致，但 running/history、artifact opened state、saved state 都可能因刷新分叉。

### 验收

- 运行中 -> 完成后刷新，布局不变形。
- 历史失败消息刷新后不显示 running。
- artifact 已打开状态按当前 panelKey 正确刷新。
- 多文件 ResultList 刷新后主次不抖动。

## 建议实施顺序

1. 后端 answer surface / projection contract：
   - 修改 default-agent 输出策略。
   - 收敛 `summary_plus_artifact`、`file_summary_plus_artifact`、rich projection 触发条件。
   - 普通问答不生成 `answer_projection` / artifact meta。

2. 状态模型：
   - 增加 `AssistantTurnRuntimeContext` / `isActiveTurn`。
   - 先清非 active running，再按 terminal failed/blocked/cancelled 优先级推导状态。
   - 收敛 ChatView 外层 running，避免同 turn 重复状态。

3. ResultList descriptor / render state 分层：
   - 纯投影层只产出 `resultUnits` / `resultActions` / consumed 集合。
   - render 层 resolver 处理 open/saved/saving 状态。
   - 覆盖 hidden downloads、run_skill artifacts、rich primary + fallback file、多 runId。

4. Warning/footer：
   - 去掉重复状态。
   - warning summary + execution details。

5. 时间戳：
   - 历史消息沿用现有 `createdAt`。
   - 补实时/newly appended message 时间来源。
   - 做轻量显示和刷新一致性测试。

6. 视觉 polish：
   - 按钮层级、间距、移动端。

## 必须测试

### 投影层测试

- active running 才能显示 running。
- 历史 failed trace 不显示 running。
- active turn 中 terminal failed/blocked/cancelled 优先于 stale running invocation。
- runningWithResult 保持 flag，不变成 status。
- `answer_surface === "chat_inline"` 渲染为 `text_result` 或 plain。
- 没有 surface 字段的历史 artifact 不吞 open/download/save。
- 明确文档/PPT 请求仍是 artifact/file result。
- 单 artifact 不产生大按钮式 actions。
- 多文件生成 ResultList，主次稳定。
- rich primary panel + 同路径 fallback file 只产生一个 result unit，但保留 open/download/save。
- hidden pinned download：一个被消费进入 ResultList、一个未消费继续 fallback。
- warning summary 不含 URL，details 含 URL/source。

### 后端测试

- 普通短答不生成 `answer_projection` / artifact meta。
- “你还能干啥”不写 `/output`，不触发 artifact projection。
- “你现在能做 PPT 了吗”直接回答能力，不生成文件。
- “帮我生成 10 页 PPT”触发 file/artifact projection。
- 明确报告/下载/表格文件意图触发对应 projection。
- 长结构化输出仍允许 artifact，但必须带明确 `answer_surface` / `surface_reason`。
- `summary_plus_artifact`、`file_summary_plus_artifact`、rich projection 分支分别有正向和负向用例。

### UI 组件测试

- 有 AssistantTurnCard 时外层 `生成中` 不显示。
- Running card 只出现一个 running 状态文案。
- 单 artifact 显示 `查看结果` inline action。
- 已打开显示 `右侧已打开 ✓`，无大按钮。
- 多文件结果不出现多个大胶囊按钮。
- 保存状态贴在具体文件行。
- footer 不显示 `执行完成`。
- 时间戳按日期格式显示。
- 历史消息和 realtime/newly appended message 都显示时间，刷新后不变化。

### 浏览器 smoke

- 天气 15 天预报：
  - partial_success 正确。
  - warning 主区简洁。
  - 展开过程有 URL/source。
  - Markdown 表格在右侧格式化。

- “你还能干啥”：
  - 直接 chat 回复。
  - 不打开 artifact。

- “你现在能做 PPT 了吗”：
  - 直接 chat 回复。
  - 不生成文件。

- “帮我生成 10 页 PPT”：
  - 多文件 ResultList。
  - PPT 主结果清晰。
  - 操作不铺满主区。

- 历史失败消息：
  - 不显示正在处理。
  - 显示消息时间。

## 风险点

- 如果只改 UI，不改 projection policy，artifact 过度生成仍会继续。
- 如果只根据 artifact meta 判断结果类型，普通短答仍可能被强制 artifact。
- 如果 ResultList 直接复用现有 actions，保存状态和文件行可能串线。
- 如果 active turn 依赖不明确，历史 running 会再次出现。
- 如果时间戳数据源不稳定，刷新后时间可能消失。

## Review 重点

请 review 时重点看：

- 是否先解决状态/投影/结果层契约，而不是先调样式。
- 普通问答 inline 的判定是否过宽或过窄。
- 多文件 ResultList 是否会误吞下载/保存能力。
- fallback tool card 是否仍保留。
- historical running 修复是否会误伤真实 active running。
- 时间戳是否有可靠数据源。
