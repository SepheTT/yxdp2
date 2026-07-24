# Chat 对话界面全局简化开发计划

## 0. 文档状态

- 状态：R2，已吸收首轮评审意见，等待 closure-only 复核；尚未批准实施
- 评审对象：本计划本身，不是代码实现
- 计划范围：仅前端 Chat 对话体验
- 建议分支：`codex/chat-ui-conversation-first`
- 建议交付：一个 PR，三个可独立回滚的提交
- Git 基线：`main = origin/main = ba589714dd76e25cd08cfcec18cd4e721e0d2b20`
- 首轮评审结论：`CHANGES REQUIRED`；本版只修复其 6 个 P1、2 个 P2 和对应验收缺口
- 本地设计参考（非仓库提交物）：`/Users/ryan/.codex/generated_images/019f8fd7-0a30-7e30-b20c-e2c6d70cb72f/exec-f28204b9-a3ee-42ae-8059-c6afd9415ba7.png`

## 1. 原始问题

当前 Chat 界面的问题不是某一个“能力选择”状态的局部样式问题，而是整个对话展示缺少统一的信息层级。同一个助手回合中的状态、提示、正文、结果、操作入口和执行过程由多个组件分别渲染，导致：

1. 同一事实被重复表达，例如“部分完成”“2 条提示”“执行过程”同时出现。
2. 同一问题被重复询问，例如正文中的“请选择一个能力继续”和下方选择器中的“请选择最合适的能力”。
3. 普通回答仍带有“结果”“查看结果”“执行过程”等系统化包装，内容本身反而不突出。
4. 文件结果同时出现泛化结果说明和文件卡片，文件名或完成语义容易重复。
5. Header、会话列表和输入区长期展示低频功能，压缩了真正的对话空间。
6. 警告、诊断和工具轨迹与用户需要做出的下一步动作处于同一视觉层级。

根因不是文案过长，而是缺少“一个助手回合只能有一个主要展示面”的统一呈现模型。最短路径应先收敛回合渲染，再压缩外围壳层；不应继续针对各状态增加零散隐藏条件。

## 2. 目标

将 Chat 重构为“对话优先、动作就近、证据可见、过程按需展开”的统一界面：

- 用户首先看到答案、问题、进度或结果。
- 与当前内容直接相关的操作紧邻主要内容。
- 影响判断的证据和限制保持可见。
- 工具轨迹、技术状态、时间戳和诊断信息默认折叠。
- 每个助手回合最多只有一个主要展示面。
- 历史消息和新消息遵循同一套展示规则。
- 保留现有功能、运行协议和证据约束，不通过后端改造解决前端层级问题。

## 3. 设计原则

### 3.1 信息分层

每个助手回合按以下四层组织：

1. **主要内容**：答案、问题、进度或结果。
2. **直接动作**：文件、选择项、打开、下载，以及当前已有安全语义的恢复入口。
3. **信任信息**：证据、来源、影响决策的限制。
4. **诊断信息**：工具轨迹、内部状态、普通提示、时间戳和执行细节，默认折叠。

### 3.2 正交呈现契约

不把“普通回答、运行中、等待输入、文件结果、资料问答、部分成功、真正失败”实现为七个互斥枚举。它们是内容形态和生命周期状态的组合。唯一的回合投影继续建立在现有 `AssistantTurnView` 上，并冻结为以下正交契约：

```text
AssistantTurnPresentation {
  primaryContent: {
    kind:
      | "text"
      | "grounded_answer"
      | "result_group"
      | "selection_prompt"
      | "progress"
      | "failure"
    ...
  }
  status:
    | "idle"
    | "running"
    | "awaiting_input"
    | "succeeded"
    | "partial"
    | "cancelled"
    | "failed"
  resultUnits: ResultUnit[]
  turnActions: TurnAction[]
  evidence: EvidencePresentation | null
  diagnostics: DiagnosticItem[]
  consumedBlockIds: Set<string>
}
```

各 `primaryContent.kind` 的最小 payload 同步冻结：

| kind | 必需 payload | 不得承担 |
| --- | --- | --- |
| `text` | 去重后的正文、复制目标 | 文件列表、工具轨迹 |
| `grounded_answer` | 现有 `DocumentGroundedAnswer` 所需回答、来源、引文参数 | 自行复制一套证据 UI |
| `result_group` | 有序 `resultUnitIds` | 把不同文件合并成一个结果 |
| `selection_prompt` | 唯一问题、1–20 个候选、提交中状态、选择 handler | 历史回合停止或通用 retry |
| `progress` | 当前一条用户可理解的进度、可选会话级 stop 关联 | 全量事件日志 |
| `failure` | 用户可理解的原因、当前已存在且安全的恢复入口或说明 | 在有可用结果时抢占主展示面 |

```text
ResultUnit {
  identity: stable artifact id / panel key / normalized file reference
  kind: "rich_preview" | "file" | "download" | "structured_result"
  label: string
  actions: existing open/download/save actions
  sourceBlockIds: string[]
}
```

`ResultUnit.identity` 用于同源 rich preview、下载别名和 fallback 去重；不同稳定 identity 必须全部保留。`sourceBlockIds` 必须并入 `consumedBlockIds`，让测试可以证明同一来源没有在 passthrough 路径再次出现。

约束：

1. `primaryContent.kind` 决定主展示面的内容结构，`status` 只描述生命周期，不能再创建第二个主展示面。
2. `resultUnits` 是同一个结果展示面内部的内容集合，不等同于“一次只有一个文件”。
3. `turnActions` 只承载现有安全语义：打开、下载、保存、复制等。不能把所有交互强行塞进 `TurnAction`。
4. 能力选择控件属于 `selection_prompt` 的内联控件；沿用当前一次性提交处理，提交期间禁用，不能重复发送。
5. 停止属于会话级运行控制，仅在当前请求或运行确实可停止时使用现有 handler；不伪装成历史回合 action。
6. 本计划不新增通用“重试”。只有当前代码能证明可安全复用原输入、不会重复已执行任务时，才能显示现有重试入口；否则提供恢复说明或让用户重新发送。
7. 来源、引文和证据属于信任层；不会因为 `status=partial/failed` 自动进入 diagnostics。

状态的默认视觉语义：

- `idle` / `succeeded`：不显示成功 badge。
- `running`：只显示一条弱进度；存在结果时不得覆盖结果。
- `awaiting_input`：由问题和控件本身表达，不再附加“部分完成”。
- `partial` / `cancelled`：存在可用内容时只显示一条决策相关限制，不使用红色失败主卡。
- `failed`：只有没有可用正文、结果或证据时才允许 `primaryContent.kind="failure"`。

### 3.3 组合优先级和会话级瞬态边界

同一助手回合的主展示面按以下优先级确定：

1. 存在明确待用户回答的选择请求：`selection_prompt`。
2. 存在专用资料问答结果：`grounded_answer`，委托现有 `DocumentGroundedAnswer` 渲染。
3. 存在一个或多个可用结果单元：`result_group`。
4. 存在可用正文：`text`。
5. 尚无可用内容但仍在执行：`progress`。
6. 已终止且没有任何可用内容：`failure`。

组合规则：

| 组合 | 主展示面 | 状态表达 |
| --- | --- | --- |
| running + result | `result_group` | 结果优先，保留一条弱进度和一个停止入口 |
| cancelled + result | `result_group` | 结果优先，以非红色限制说明“已停止” |
| failed + partial text/result | `text` 或 `result_group` | 可用内容优先，失败原因进入决策相关限制或 diagnostics |
| failed + no usable content | `failure` | 红色错误与可执行恢复说明 |
| selection + explanatory text | `selection_prompt` | 只保留一个问题，说明文本合并进该展示面 |
| grounded answer + hidden download | `grounded_answer` | 证据保留；下载作为同一展示面的 action/result unit |

助手消息产生前的提交中、流错误和 stuck-run 不属于 `AssistantTurnPresentation`，由 `ChatView` 的会话级 transient surface 负责。互斥规则：

- 匹配的助手回合尚未出现时，只显示一个会话级 transient surface。
- 匹配的助手回合一旦出现，会话级 pending 不再重复展示。
- 若已有可用回合内容，后续 transport/tool failure 进入该回合的限制或 diagnostics，不再额外生成第二个失败卡。
- 无可用回合内容的 pre-turn stream error 保留为会话级失败，并使用当前安全恢复路径；不得凭空新增任务级 retry。

DOM 验收冻结为：每个助手回合最多一个 `data-assistant-primary-surface`，最多一个 `data-assistant-diagnostics-trigger`；会话级 transient surface 不放进历史回合节点。

### 3.4 输入块所有权与消费表

| 输入或渲染路径 | 唯一 owner | consumed / passthrough | 规则 |
| --- | --- | --- | --- |
| `default_agent`、`run_skill` 支持工具块 | `AssistantTurnPresentation` | consumed | 正文、结果、状态、警告投影一次；不再同时渲染旧工具卡 |
| `chat_inline` / 普通 text | `primaryContent` | 被选为正文时 consumed | 与工具结果重复的正文只显示一次；真正独立正文保留 |
| inline Artifact | `resultUnits` | 助手消息已建立回合投影时必须 consumed；只有整条消息不建立回合投影时 passthrough | passthrough 时它是该消息唯一主内容；不得与回合主展示面并列 |
| 多文件或 `artifact_group` | `result_group` | consumed | 所有不同文件均保留；同一 Artifact 的 rich preview、下载别名和 fallback 去重 |
| 资料回答 | `grounded_answer` | consumed | 委托 `DocumentGroundedAnswer`，不复制其证据逻辑 |
| 能力选择 | `selection_prompt` | consumed | 选择控件进入唯一主展示面，相关工具进度进入 diagnostics |
| 未识别工具块 | `diagnostics` | consumed | 可展开查看；不得在主线继续生成独立 `ToolInvocationCard` |
| 隐藏下载 / fallback download | `resultUnits` 或当前主展示面的 action | consumed | 与同一 Artifact 去重，不吞掉不同附件 |
| 非助手消息或无法归属回合的合法块 | `MessageBlockRenderer` | passthrough | 薄分发层继续兜底，不吸收投影、证据或工具内部逻辑 |

去重身份优先使用当前稳定的 Artifact ID、panel key、tool-call 关联和规范化文件引用；不得只按显示文件名合并。每个输入块最终必须明确为 consumed 或 passthrough，不能两边同时渲染，也不能无声丢弃。

## 4. 当前实现边界

实施前应重新核验以下文件及其职责，避免计划与最新代码漂移：

- `frontend/src/lib/assistantTurnView.ts`：助手回合状态和警告的派生。
- `frontend/src/components/chat/ChatView.tsx`：回合级渲染编排、能力选择和各类消息块组合。
- `frontend/src/components/chat/AssistantTurnCard.tsx`：状态、正文、结果、警告和 footer 的主要展示。
- `frontend/src/components/chat/MessageBlockRenderer.tsx`：消息块分发边界，应继续保持轻量。
- `frontend/src/components/chat/AgentActivityCard.tsx`：工具活动和过程展示。
- `frontend/src/lib/messageBlocks.ts`：inline Artifact、文本去重和旧自动打开 helper。
- `frontend/src/lib/run-skill-artifacts.ts`：多文件、Artifact group 和 fallback 结果。
- `frontend/src/lib/liveArtifactPreview.ts`：live preview 到 finalized 的替换行为。
- `frontend/src/components/chat/DocumentGroundedAnswer.tsx`：资料回答、来源和引文的专用展示。
- `frontend/src/components/chat/SkillContextBadge.tsx`：会话默认 Skill 的持久上下文。
- `frontend/src/components/chat/ChatInputArea.tsx`：附件、资料、模型、能力和发送控件。
- `frontend/src/components/chat/ChatSessionSidebarNav.tsx`：会话列表、搜索及说明信息。
- `frontend/src/app/(reviewer)/chat/layout.tsx`：`chat_first` 与标准布局分支。
- `frontend/src/components/ui/sidebar.tsx` 与 `frontend/src/components/layout/app-sidebar.tsx`：现有全局导航折叠能力及用户偏好。
- `frontend/src/components/chat/capabilitySelection.ts`：能力选择输入解析。

必须保留的既有边界：

- `MessageBlockRenderer` 继续作为薄分发层，不吸收工具内部实现。
- 资料问答继续走专用证据展示路径，不能把证据误判为诊断信息。
- 同一结果展示面可以包含多个不同文件，不以“单一卡片”为由丢弃合法结果。
- `chat_first`、标准布局和移动端 Sheet 都继续受支持。
- 全局导航沿用现有折叠能力和已保存的用户偏好，不强制自动折叠。
- Artifact、自动打开、文件下载、引用资料和运行事件的协议不变。

## 5. 实施计划

### Commit 1：统一助手回合的呈现模型

建议提交信息：

```text
refactor(chat): unify assistant turn presentation
```

主要文件：

- `frontend/src/lib/assistantTurnView.ts`
- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/AssistantTurnCard.tsx`
- `frontend/src/lib/messageBlocks.ts`
- 新增 `frontend/src/lib/assistantTurnArtifactAutoOpen.ts`
- 必要时调整 `frontend/src/components/chat/AgentActivityCard.tsx`
- 本节冻结的对应测试文件

实施内容：

1. 按第 3.2 节建立正交 presentation contract，不新增七个互斥 mode。
2. 按第 3.3 节实现组合优先级，并把 pre-turn pending/stream error/stuck-run 留在会话级 transient surface。
3. 按第 3.4 节为每个真实输入块确定唯一 owner 和 consumed/passthrough 结果。
4. `ChatView` 对每个助手回合只组装一次主要渲染树；普通文本不再额外创建“结果”卡。
5. 能力选择的说明、问题和控件合并到 `selection_prompt`，不再作为 `AssistantTurnCard` 的兄弟主卡。
6. 文件结果形成一个 `result_group` 展示面，内部保留全部去重后的 `resultUnits`；不同文件不能被合并或隐藏。
7. 未识别工具进入统一 diagnostics；每个回合最多一个执行详情入口。
8. 普通 warning 默认进入 diagnostics；只有会改变用户判断或下一步动作的限制才靠近主要内容。
9. 资料问答委托现有专用组件，不复制或弱化来源、引文和证据逻辑。
10. 能力选择序号覆盖全部 1–20 个可见候选，并安全拒绝 0、21 和超过实际候选长度的输入。
11. 将当前 `ChatView` 真正使用的 Artifact 自动打开决策提取到 `assistantTurnArtifactAutoOpen.ts`，并由原 effect 调用；删除或收敛不再被真实路径使用的重复 helper，但不改变协议和行为。
12. 为打开、下载、保存和自动打开补真实事件/决策路径测试，不能只测试未被 `ChatView` 使用的 helper。

验收标准：

- 同一助手回合没有重复正文、重复问题或重复文件名。
- 每个助手回合 DOM 中恰有零或一个 primary surface，且最多一个 diagnostics trigger。
- 普通成功回答不再显示“完成”“结果”“查看结果”“执行过程”等系统包装。
- 等待输入时只保留一个明确问题和对应控件。
- running/cancelled/failed 与已有结果组合时结果不被状态遮蔽。
- 真正无可用内容的失败才使用失败主展示面，并只提供当前实现能够安全执行的恢复动作。
- 多文件结果全部可达，同一 rich preview 与 fallback 文件只出现一次。
- 1、6、10、20 可选择；0、21 和超过实际候选长度的序号被安全拒绝。
- initial history、hydrated、面板已打开、用户主动阻断、live → finalized 替换的自动打开决策与当前行为一致。

### Commit 2：简化 Header 与输入区

建议提交信息：

```text
refactor(chat): simplify header and composer
```

主要文件：

- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/ChatInputArea.tsx`
- `frontend/src/components/chat/SkillContextBadge.tsx`
- 对应测试文件

实施内容：

1. Header 默认保留会话标题、会话默认 Skill 的紧凑可见状态和更多菜单。
2. 会话文件、运行历史等低频入口收进更多菜单或明确的上下文入口。
3. 输入区默认结构收敛为：
   - 左侧 `+`：附件、引用资料、资料相关入口。
   - `工具`：模型与“一次性能力提示”等运行选择。
   - 输入框：自适应增高。
   - 右侧发送或停止按钮。
4. 明确区分以下状态，不合并成新的“上下文系统”：
   - **会话默认 Skill**：持久影响后续消息路由；保持可见，保留正常、不可用、切换和清除状态。
   - **一次性能力提示**：当前只向输入框写入提示词；不显示为“已启用能力”chip。
   - **附件**：当前待发送文件。
   - **资料引用**：当前消息引用的知识资料。
   - **文档模式**：保留其必要模式标识和退出入口。
5. 只有真正持续生效的资料引用、附件或模式状态才显示可移除 chip。
6. “清空上下文”移入更多菜单，只保留当前清空语义；不新增原本不存在的确认框。

验收标准：

- 空闲状态下 Header 和输入区明显更紧凑。
- 附件、引用资料、资料、模型、能力、清空上下文均仍可到达。
- 上传、解析、引用、模型切换、发送、停止的现有行为不变。
- 保持当前键盘语义：`Shift+Enter` 发送、`Enter` 换行；上传或解析期间的禁用逻辑不变。
- 菜单关闭后的焦点恢复、触发按钮 `aria-label` 和键盘可达性通过测试。
- 会话默认 Skill 正常、不可用、切换及清除状态无需猜测；一次性能力提示不冒充持久状态。

### Commit 3：简化会话壳层

建议提交信息：

```text
refactor(chat): simplify conversation shell
```

主要文件：

- `frontend/src/components/chat/ChatSessionSidebarNav.tsx`
- `frontend/src/app/(reviewer)/chat/layout.tsx`
- 对应测试文件

实施内容：

1. 会话栏默认只保留新建、搜索、最近会话和按需加载更多。
2. 移除顶部说明文案和底部永久计数说明。
3. “最多搜索 50 条”等系统限制只在搜索结果受影响时上下文展示。
4. 通过间距和宽度调整让主要对话区获得更多空间。
5. 保留移动端 Sheet。
6. 保留 `chat_first` 与标准布局两条路径。
7. 不重写全局导航，不覆盖用户已保存的展开或折叠选择。

验收标准：

- 会话列表不再长期占用空间解释自身。
- 新建、搜索、重命名、删除和加载更多均正常。
- `chat_first`、标准用户、不同访问角色均可正常进入 Chat。
- 桌面和移动布局没有遮挡、横向溢出或不可操作区域。

## 6. 测试计划

### Gate A：聚焦测试与类型检查

冻结以下新增测试文件：

- `frontend/src/components/chat/ChatView.turnPresentation.test.tsx`
  - 每回合最多一个 primary surface、一个 diagnostics trigger。
  - 支持工具 + 未知工具、text + inline Artifact、资料回答 + 隐藏下载。
  - history → streaming → tool result → ready 的重投影，以及 `MessageBubble` memo comparator。
  - pre-turn pending/stream error 与已出现助手回合的互斥。
- `frontend/src/lib/assistantTurnArtifactAutoOpen.test.ts`
  - initial history、hydrated、已有面板、用户阻断。
  - live preview 首次打开、重复事件、live → finalized panel 替换。
- `frontend/src/components/chat/ChatInputArea.test.tsx`
  - `+` 与“工具”菜单的功能可达性、焦点恢复和 `aria-label`。
  - `Shift+Enter` 发送、`Enter` 换行。
  - 上传/解析期间禁用。
  - 一次性能力提示只写入输入，不伪装为持久 Skill。
- `frontend/src/components/chat/ChatSessionSidebarNav.test.tsx`
  - 新建、搜索、重命名、删除和加载更多。
  - 搜索上限只在结果受影响时出现。
  - 移动 Sheet 的触发与关闭。

冻结以下既有测试修改：

- `frontend/src/lib/assistantTurnView.test.ts`
  - 正交 content/status 组合：running + result、cancelled + result、failed + partial、failed + empty。
  - 多文件全部保留，同一 rich/fallback 去重。
- `frontend/src/components/chat/AssistantTurnCard.test.tsx`
  - 普通正文无结果包装。
  - 多文件结果全部可见。
  - 打开、下载、保存、复制的真实点击 handler。
- `frontend/src/components/chat/ChatView.capabilitySelection.test.ts`
  - 单一问题/控件。
  - 1、6、10、20 成功；0、21、超过实际候选长度和非整数被安全拒绝。
- `frontend/src/components/chat/DocumentGroundedAnswer.test.tsx`
  - 来源、引文、证据和同行下载操作均保留。
- `frontend/src/components/chat/ChatView.copyAction.test.ts`
  - 统一投影后复制动作仍绑定正确内容。
- `frontend/src/components/chat/chat-session-list.test.ts`
  - 保留现有分页 helper 回归。

逐文件执行，不能只依赖聚合脚本：

```bash
cd frontend
npx tsx src/lib/assistantTurnView.test.ts
npx tsx src/components/chat/AssistantTurnCard.test.tsx
npx tsx src/components/chat/ChatView.capabilitySelection.test.ts
npx tsx src/components/chat/ChatView.copyAction.test.ts
npx tsx src/components/chat/DocumentGroundedAnswer.test.tsx
npx tsx src/components/chat/chat-session-list.test.ts
npx tsx src/components/chat/ChatView.turnPresentation.test.tsx
npx tsx src/lib/assistantTurnArtifactAutoOpen.test.ts
npx tsx src/components/chat/ChatInputArea.test.tsx
npx tsx src/components/chat/ChatSessionSidebarNav.test.tsx
```

随后执行现有聚合 Gate 与类型检查：

```bash
cd frontend
npm run test:artifacts
npm run test:document-grounded-chat
npx tsc --noEmit
```

若实施中更名或合并上述测试文件，必须先更新本计划并在 PR 验证表中给出一一映射；不能以“由其他测试间接覆盖”省略命令。

### Gate B：构建与可重放浏览器验证

新增固定文件：

- `frontend/tests/e2e/chat-conversation-first.spec.ts`
- `frontend/tests/e2e/fixtures/chat-conversation-first.ts`

fixture 使用 Playwright route interception，遵循当前 API schema，禁止调用真实 LLM。固定会话路由与断言：

| 路由 | fixture | 必须断言 |
| --- | --- | --- |
| `/chat/e2e-chat-plain` | 普通正文 | 一个 primary；无结果包装；无 diagnostics trigger |
| `/chat/e2e-chat-selection` | 20 个能力候选 | 一个问题；一个选择控件；选择 6/10/20 可提交一次 |
| `/chat/e2e-chat-running-result` | running + result、cancelled + result | 结果持续可见；状态弱化；停止只在运行中出现 |
| `/chat/e2e-chat-multi-artifact` | PPTX + notes + rich/fallback 同源项 | 两个不同文件均可达；同源项只出现一次；打开/下载有效 |
| `/chat/e2e-chat-grounded` | 回答 + 来源 + 引文 + hidden download | 证据可见；下载在同一展示面；无第二张主卡 |
| `/chat/e2e-chat-partial` | 可用正文/结果 + warning/tool error | 结果优先；一个 diagnostics trigger；不显示红色失败主卡 |
| `/chat/e2e-chat-failure` | pre-turn stream error；无结果终止失败 | 各自只有一个失败 surface；不出现不安全的通用 retry |

访问矩阵：

- 标准布局：Admin、Member、Viewer 各验证一次 Chat 可达性；如果 Viewer 当前产品权限禁止进入，断言现有拒绝行为而不是放宽权限。
- `chat_first`：使用现有访问配置 fixture 验证专用 shell。
- 全局导航：预置展开和折叠两种 `sidebar_state` cookie，确认 Chat 改动不覆盖它。
- viewport：`1440x900`、`1280x800`、`390x844`。

每个场景的自动断言：

- 每个助手回合 `data-assistant-primary-surface` 数量不超过 1。
- `data-assistant-diagnostics-trigger` 数量不超过 1。
- 页面没有水平溢出或被遮挡的主要操作。
- 键盘焦点能够进入菜单、选项、发送、停止和文件操作，并能返回输入框。
- 收集 `console.error`、未处理异常和失败网络请求；预期 fixture 请求除外，其余必须为 0。

执行：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
scripts/dev/status-local-stack.sh
cd frontend
npm run build
npx playwright test tests/e2e/chat-conversation-first.spec.ts
```

Gate B 前置条件是 canonical local stack 已健康运行；若状态检查失败，只使用 `scripts/dev/start-local-stack.sh` 恢复，再重新执行状态检查，不手工启动零散服务。

真实本地数据补充 smoke，不作为唯一验收来源。实施时先用只读 API 或会话列表重新确认样本存在，再记录最终 URL，不允许静默替换场景。当前可复核样本：

- 普通文本：`/chat/ad73a5e7-6766-4ef7-a6a1-8937641065ad`
- 文件结果：`/chat/8f2d3aba-1b02-487f-9e6c-51e62313f288`
- 资料回答：`/chat/7219e71f-e20a-4879-a4b6-e6efe9af19a7`
- 部分完成/能力选择：`/chat/b1f81d07-75dc-4b88-be2a-82abb7ff595d`

浏览器证据写入 `tasks/chat-ui-conversation-first-evidence/`：

- `manifest.md`：Git SHA、角色、路由、fixture 或真实 session、viewport、操作和断言结果。
- 截图：`<scenario>-<access-profile>-<viewport>.png`。
- `console.json`：每个场景的 console/error 汇总。

如果本次没有修改后端，不运行全量后端测试；若实现中发现必须改后端，应停止并先更新计划、说明阻塞证据和新增风险，再请求确认。

## 7. 非目标

本计划明确不包含：

- 修改后端状态、事件、warning 或消息协议。
- 修改数据库、API 路由或历史消息数据。
- 改造 Default Agent 的能力发现、选择或路由策略。
- 修改 Skill 内容、命名、元数据或治理机制。
- 重写 Artifact 协议、自动打开策略、预览机制或下载语义。
- 弱化资料问答和临床场景的证据约束。
- 重做全局设计系统、品牌视觉或其他业务页面。
- 新增 Chat 显示偏好系统、工作流配置或用户配置表。
- 迁移或重写历史会话。
- 为每一种状态继续增加独立的局部隐藏补丁。

## 8. 风险与控制

| 风险 | 控制措施 |
| --- | --- |
| 将内容形态和生命周期重新混成状态特例 | 固定正交契约、组合优先级和 pre-turn transient 边界 |
| 过度简化后隐藏了有效结果 | 多文件与组合态测试；同时验证历史会话和新会话 |
| 将证据误折叠为技术详情 | 保留资料问答专用组件与现有证据测试 |
| 破坏 Artifact 自动打开或下载 | 让 `ChatView` 使用单一可测试决策 helper；覆盖真实点击和 live → finalized |
| 合法多文件被错误去重 | 一个 result group 保留所有不同 result units，只按稳定 Artifact 身份去重 |
| 会话默认 Skill 与一次性提示混淆 | 分别展示和测试两种语义，不新增统一“上下文系统” |
| 功能收进菜单后难以发现 | 菜单使用用户语言；只对真正持续生效的上下文显示 chip |
| 一次改动过大难以回滚 | 拆成三个职责单一、可独立验证和回滚的提交 |
| 根据旧代码实施导致计划漂移 | 开工前重新核验 Git 基线、目标文件和现有测试 |
| 只修截图状态而未解决全局重复 | 先统一 presentation model，再调整外围布局 |

## 9. 实施与发布纪律

1. 从实施时最新的 `origin/main` 创建 `codex/chat-ui-conversation-first`。
2. 开工前记录 `HEAD`、`main`、`origin/main`、worktree 和工作区状态。
3. 只暂存本计划范围内的前端文件和测试，保留所有无关本地文件。
4. 每个提交分别完成聚焦测试；三个提交完成后再执行完整 Gate A、Gate B 和浏览器验证。
5. PR 中附上第 6 节固定 fixture 和真实样本的前后对比证据，并明确说明未修改后端协议。
6. 任何必须扩展到后端、数据迁移或 Artifact 协议的发现，都视为计划变更，不在实现中顺手扩大范围。

## 10. Claude closure-only 复核要求

请 Claude 对 R2 做只读、独立、证据驱动的 closure-only 复核，不重新开启已经认可的产品方向：

1. 先重新核验当前 `HEAD`、`main`、`origin/main`、worktree、目标代码和现有测试，不直接采信计划中的现状判断。
2. 评审对象仍是计划，不是代码实现或发布批准。
3. 不修改任何文件，不提交、不推送、不启动实现。
4. 如果认为必须修改后端或重写 `MessageBlockRenderer`，必须先给出当前代码中的具体阻塞证据；不能以通用架构偏好扩大范围。
5. 只复核首轮 6 个 P1 与 2 个 P2 是否闭合：
   - 正交 presentation contract、组合优先级、会话级 transient 边界和 select/stop/retry 语义。
   - inline Artifact、未知工具、资料回答、能力选择和隐藏下载的唯一 owner/consumption。
   - 一个结果展示面包含全部去重 result units，不丢多文件。
   - 会话默认 Skill、一次性能力提示、附件、资料引用和文档模式语义分离。
   - 当前真实 Artifact auto-open effect 与打开/下载/保存动作有直接测试。
   - 新增测试文件、逐文件命令、fixture、角色、viewport、DOM 与 console 断言可重放。
   - 不再声称存在“原有清空确认”。
   - 1–20 及越界能力序号行为已冻结。
6. 对每个原 finding 给出 `CLOSED` 或 `OPEN`；`OPEN` 必须引用 R2 具体行号和当前代码证据。
7. 不以新的 UI 偏好重新打开首轮已经认可的方向；只有会阻止实施或导致关键回归的新 P0/P1 才能新增 finding。
8. 输出固定结构：
   - `Closure Matrix`
   - `P0`
   - `P1`
   - `P2`
   - `Missing acceptance/test gaps`
   - `Scope creep risks`
   - `Final verdict`
9. 只要任一首轮 P1/P2 未闭合，或新增 P0/P1，结论必须为 `CHANGES REQUIRED`。`Final verdict` 最后一行必须严格为以下之一：

```text
APPROVE
```

或

```text
CHANGES REQUIRED
```
