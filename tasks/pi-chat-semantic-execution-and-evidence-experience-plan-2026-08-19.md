# Pi Chat 语义执行与多文献证据体验开发计划

日期：2026-08-19
分支：`codex/pi-chat-experience`
基线：`origin/main@368e450f977ad9d1acb66b6fdb5347f71d29aace`
视觉目标：`/Users/ryan/.codex/generated_images/019ffbf7-a79c-7bd1-b279-b007b865ba36/exec-519c1f79-61d5-4223-8ac7-b0261a9dbef0.png`

## 1. 目标、现状与完成条件

### 1.1 唯一目标

把普通 Chat 的 Pi 默认 Agent 从“后台已接入、前台看不出差别”改造成可感知、可核验的产品体验：用户在问答开始后立即看到本轮**实际发生的业务动作**，动作随执行实时更新；完成后看到经 Python Completion 验证的答案、行内引用和多文献原文依据；管理员可按需查看运行标识和验证状态。

### 1.2 已证实的因果链

1. Node 当前持久化 `model.started/completed`、`tool.started/completed` 等通用生命周期事件。
2. Python `agent_runtime_chat_adapter.progress_events()` 把它们固定翻译为“正在思考 / 思考完成 / 执行工具 / 工具完成”。Node 事件没有安全的查询摘要、结果数或 Receipt 语义，前端无法还原用户关心的实际工作。
3. 前端已有 SSE `run_progress` 合并机制，所以“前端不是流式”并非根因；真正缺的是可展示的、由业务真相生成的语义进度。
4. 最终答案目前只在 Python-qualified Completion 后投影，这是正确的安全边界，不能为了逐 token 动画绕过。
5. 已有 `knowledge_grounding`、ACL 校验的原文预览端点和按文档分组逻辑，但 Pi 终态没有把这一投影稳定送到 live Chat，也没有右侧多文献工作区或行内联动。
6. `domain_tool_invocations.run_id` 是本轮动作的精确关联键；`chat_agent_turns.runtime_run_id` 对每个 Chat turn 唯一，finalization/Completion 也用同一 run id。不能用 session 或时间窗口猜测归属。
7. Python `/tools/invoke` 在返回 202 和排队前，已在同一事务提交 invocation 与 `accepted` job；worker claim 随后提交 `running/started_at`，Receipt 与 `terminal_at` 再提交终态。因此 SSE 每 500ms 读取可观察到 running→terminal，且必须在没有新 Node event 时也重建一次活动快照。
8. `search_skill_kb` 的当前 ToolSpec 使用 `args.query`，终态结果使用整数 `total`；host source receipt 公共投影明确包含 `document_name`、`page_no`、`excerpt` 与 `source_ref`。缺失或类型不合法仍须省略，不得猜测或填 0。
9. `agent_host_runs.state_version` 在 round、tool reserve、tool state persist、finalization、Completion/blocked 迁移时单调递增，可作为 live/history 共用的 durable `snapshot_seq`；Node event seq 继续用于底层事件恢复，不承担业务快照排序。
10. live `knowledge_grounding` 已有明确绑定协议：后端 message id 是持久化 owner，前端把它幂等绑定到当前最新 assistant UI message；历史仍从该持久化行恢复。两种 id 不要求相等。

### 1.3 可测完成条件

以一轮包含两次 `search_skill_kb` 的 Pi Chat 为验收样例，同时覆盖直接回答、失败与取消：

- 请求被接受后 1 秒内出现“本次执行”区域；不得先等待终态。
- 公开时间线只显示真实持久化动作；两次不同查询显示为两个动作，未执行的“理解/核对/检索”不得凭模板出现。
- 检索动作可从 `running` 更新为 `success/failed/cancelled`，成功时显示安全查询摘要、真实命中数和持续时间。
- Pi 的公开时间线不渲染 `model.started/completed` 的“正在思考/思考完成”；既有底层事件与非 Pi 映射不改。原始 Chain of Thought 永不进入 API/DOM。
- 最终答案仍然只在唯一、匹配且 `qualified=true` 的 Python Completion 后出现；Completion 缺失、失败或伪造 Node success 时，答案文本与引用均为 0。
- 经验证采用的多份文献在右侧按文档列出；选中文献后直接显示页码/定位和最多两个已封存摘录，并可通过现有 ACL 端点打开原文。
- 答案中的已验证 `依据：《文档名》第 N 页` 在渲染层显示为可点击编号，点击后选中右侧对应文献/段落；无法唯一绑定的文本不生成可点击引用。
- 管理员展开“技术详情”可见 run、finalization、Completion 的状态与标识；非管理员响应负载和 DOM 均不包含这些标识。
- 刷新后从历史恢复的时间线、答案、引用和终态与 live 状态一致；重复 SSE/重连不产生重复动作或重复来源。
- 桌面端采用答案 + 右栏布局；窄屏使用同一数据的抽屉/折叠区，输入框和答案不被遮挡；键盘和屏幕阅读器可操作。

## 2. 冻结边界（Now / Later / Not needed）

### Now

1. Pi 普通 Chat 的版本化语义活动 DTO 和 Python 投影。
2. SSE 与历史恢复使用同一 DTO；稳定合并、失败/取消/恢复语义。
3. 桌面右栏、移动折叠区、动态执行时间线、管理员技术详情。
4. Pi 终态 live `knowledge_grounding` 投影，多文献列表、摘录选择、原文预览。
5. 已验证可见引用的行内编号与右栏联动。
6. 聚焦单元、PostgreSQL 集成、前端状态与 DOM 测试，以及一轮本地 3000 端口浏览器验收。

### Later

- Completion 通过后把完整答案做纯展示层分块动画；这不改变产品真相，也不阻塞本次目标。
- 面向海量工具的可配置展示 DSL、用户自定义时间线分组、跨轮执行分析仪表盘。
- 对第三方 Web 引用采用与 KB 不同的可信来源协议和右栏展示。

### Not needed

- 不暴露原始模型 token、隐藏推理或 Chain of Thought。
- 不把每轮固定成“理解问题 → 检索 → 核对 → 生成”；简单回答可以没有工具动作。
- 不改 Pi 的 JSONL/SQLite/Server/Protocol 为产品真相，不重写 Node Agent Runtime。
- 不新建数据库表或迁移；现有 invocation/job/receipt/finalization/completion/audit/message 行足够形成投影。
- 不改模型路由、能力选择、医疗证据判定、工具权限或 Completion 协议。
- 不改变非 Pi 的 run_skill、单文档问答和文档审阅界面。

## 3. 产品与数据契约

### 3.1 Python-owned `pi_chat_activity/v1`

在 `backend/app/services/agent_runtime_chat_adapter.py` 相邻位置新增独立投影服务 `agent_runtime_chat_activity_service.py`。它只读取当前 run 的权威表，返回受限公开 DTO：

```json
{
  "contract_version": "pi_chat_activity/v1",
  "snapshot_seq": 7,
  "revision": "sha256-of-semantic-public-snapshot",
  "run_status": "running|success|failed|cancelled",
  "started_at": "ISO-8601",
  "updated_at": "ISO-8601",
  "duration_ms": 1234,
  "actions": [
    {
      "action_id": "tool:<invocation-id>",
      "kind": "knowledge_search|skill_call|file_work|artifact_work|web_lookup|other_tool|finalization",
      "title": "检索：奥美拉唑适应证",
      "summary": "知识库检索 · 5 条结果",
      "status": "running|success|failed|cancelled",
      "started_at": "ISO-8601",
      "completed_at": "ISO-8601|null",
      "duration_ms": 18000
    }
  ],
  "summary": {
    "tool_calls": 2,
    "adopted_documents": 4,
    "verification": "pending|passed|failed"
  },
  "admin": null
}
```

约束：

- 投影入参是精确 `run_id`；动作查询只能 `WHERE invocation.run_id=%s`，并继续绑定同一 run 的 attempt。动作来源仅为 `domain_tool_invocations` + `domain_tool_jobs` + `domain_tool_receipts`，以及同一 run 的真实 assistant finalization/Completion；不从 session/time window 或模型生命周期事件猜测业务动作。
- `snapshot_seq` 取同一 run 的 `agent_host_runs.state_version`，是前端可比较的 durable 单调序号。活动快照是该时刻的**完整权威列表**；前端只接受 `snapshot_seq >= current` 且语义 `revision` 不同的快照，并整体替换旧列表。`action_id` 只用于 React key、焦点和动效连续性，不跨快照累加。
- `revision` 只哈希语义字段：run status、action id/kind/title/summary/status/started/completed、summary 计数与 verification；排除 `updated_at` 和运行中的动态 `duration_ms`。前端用 `started_at` 本地显示运行耗时，终态再使用后端冻结的 duration。
- 查询参数只允许按工具白名单投影：首期 `search_skill_kb` 取已核实的 `args_json.query`，去控制字符并限制 80 字；结果数只读终态 Receipt 已核实的 `result_json.total`。缺失、负数或非整数时省略该摘要片段，不得显示 0、猜字段或遍历 payload。不得把原始结果正文、路径、命令、URL、内部错误或完整 args 放入公开 DTO。
- 其他工具通过显式 `tool_name -> kind/title/safe summary projector` 注册表投影；未知工具仅显示 Python ToolSpec 的安全名称和状态，不显示参数/结果。现有 tool display projector 可复用但不得直接透传 Receipt。
- 两次不同 invocation 默认保持两个动作；不做 LLM 语义聚类。完整列表按 `invocation.created_at, tool_batch_id, tool_batch_index, invocation_id` 稳定排序。
- finalization 动作只有真实 finalization/Completion 状态才能出现；通过时摘要可显示“采用 N 份文献 · 引用验证通过”。没有 adopted grounding 时不声称使用文献。
- DTO 最多 24 个动作；超出时保留首尾并返回安全的省略计数。所有字符串和摘录继续受现有上限约束。
- `admin` 仅在后端确认 `current_user.role == admin` 时构造，包含 run id、finalization receipt id、Completion receipt id、model call 数和验证状态；普通成员的 JSON **省略该键**，不能只靠 CSS 隐藏。GET history 与 live handler 都显式传入服务器判定的 `is_admin`，不能信任请求体。
- 内容字段 fail-closed：不确定就省略；活动投影传输 fail-open：投影异常只记录服务端日志并省略本帧 `activity`，不得中断 SSE、不得影响 `project_terminal_turn()`、最终答案或 grounding。

### 3.2 传输与恢复

- 扩展 `format_run_progress()` 使 `run_progress` data part 可携带 `activity` 快照；旧调用方和没有快照的事件保持兼容。
- Pi live 在 dispatch 后立即投影并发送首个 `actions: []` 或已有动作的 activity；随后现有 500ms 轮询每次都重建投影，即使没有新的 Node event，仅在 `snapshot_seq/revision` 变化时发送。无变化继续用现有 keepalive，不重复 activity。终态投影后发送最后一次 success/failed/cancelled activity。
- `session_progress()` 历史加载调用同一个投影函数并把 activity 放在与 live `run_progress.activity` 同名同形的位置。Node 生命周期事件与 `progress_events()` 既有映射保留给恢复/诊断和兼容；Pi 新轨道不渲染它们，非 Pi 调用方零变化。
- `RunProgressState` 增加 `activity?`；`mergeRunProgressState()` 仅接受合法 `contract_version` 和不小于当前值的 `snapshot_seq`。更新时整体替换 activity，事件合并逻辑不变；相同 revision 保留现有 activity 对象，避免 aria-live 重播。
- 终态投影成功后，从持久化 assistant message 的 `artifact_projection_json.knowledge_grounding` 发出一次现有前端已支持的：

```json
{"type":"knowledge_grounding","message_id":"<persisted assistant row>","knowledge_grounding":{...}}
```

- 该 data part 必须在 `project_terminal_turn()` 已完成、且 Completion-qualified 的 `final_text` 行已持久化后发出。失败/取消不得发出引用。每条 SSE 连接只发一次；重连可重发同一持久化 message id，但前端按该 owner id替换/去重，不能追加来源。
- 历史路径继续由 `chat_message_adapter` 从同一 assistant 行恢复，确保 live/refresh 同源。

### 3.3 引用与原文联动

- `knowledge_grounding.sources` 仍只包含 host receipt registry 已验证并被最终答案采用的来源；检索候选不能提前显示为“引用文献”。运行中只显示命中数量。
- 新增纯前端 `GroundedCitationMarkdown`：只遍历 Markdown **文本节点**，识别固定格式 `依据：《标题》第 N 页`（或无页码形式）；标题做 NFKC/空白规范化后与 adopted source 的 `document_name` 精确相等，页码存在时必须整数相等，命中集合恰为 1 才按正文首次出现顺序渲染 `[1]`、`[2]` 按钮。代码块、链接目标、0 命中或多命中保持原文。点击通过 React closure 选择来源，不把 `source_ref`、document id 或 chunk id写入 DOM 文本/属性。
- 无页码引用只有在该文档能唯一落到一个 adopted source 时才可点击；歧义、格式不匹配或 malformed source 保持普通文字。
- 右栏复用 `answerSourceSelections()`、`knowledgeSourceForRef()` 和 `KnowledgeSourcePreviewDialog` 的 ACL owner，不复制来源解析或授权逻辑。

## 4. 前端交互与视觉实现

### 4.1 信息架构

- 布局 gate 只看该 assistant turn 已出现的 `default_agent` tool invocation；它在 dispatch 前由 SSE 立即发送，因此不依赖 activity。该 gate 一成立就固定桌面两栏：左侧现有答案/结果，右侧 320–360px “本次执行”。普通消息仍保持当前 48rem 阅读宽度。
- activity 尚未到达时右栏显示“已提交，正在开始”骨架，不伪造任何动作；首个 activity 到达后原位更新，容器宽度不跳变。终态后保留为审计摘要。
- 顶部：状态、总耗时、真实工具动作数。
- 中部：语义动作时间线；进行中动作使用克制的动效，完成/失败/取消使用图标和文字，不能只靠颜色。
- 下部：Completion 后显示“引用文献”列表。选中一份文献后在同栏展开页码与最多两个摘录，点击“查看原文”打开现有预览 Dialog。
- 管理员最下方提供默认折叠的“技术详情”；普通用户不渲染该区域。
- 屏幕小于桌面断点时，右栏成为答案下方的折叠“本次执行与引用”区域；不挤压正文，也不覆盖 sticky composer。

### 4.2 状态语义

- running：展示已真实接受/执行的动作与当前动作；不显示未来模板步骤。
- success：只在 Completion passed 后展示“已完成/验证通过”。
- failed：保留已完成动作，当前/终态标为未完成，并显示现有安全错误提示；无答案、无引用。
- cancelled：保留取消前动作，终态为“已停止”；不得把已返回候选表述为最终采用来源。
- reconnect/reconcile：仅接受不小于当前 `snapshot_seq` 的完整快照；相同 seq 的不同 revision 允许吸收同一事务后可见的业务行，更小 seq 丢弃。action id 保持视觉连续，不闪回、不重复；history 仍由同一持久化投影生成。

### 4.3 可访问性

- 当前动作更新使用 `aria-live="polite"`，已完成历史不反复朗读。
- 所有引用、文献选择和折叠器可键盘操作，有可理解的 accessible name 和 focus ring。
- 尊重 `prefers-reduced-motion`；进行中动画不作为唯一状态信号。
- 摘录为文本，不使用不可选择的图片；长标题/摘录可换行且有边界。

## 5. 实施顺序与文件边界

### Step A — 后端语义活动投影

主要文件：

- 新增 `backend/app/services/agent_runtime_chat_activity_service.py`
- 修改 `backend/app/services/agent_runtime_chat_adapter.py`
- 修改 `backend/app/llm/data_stream_format.py`
- 修改 `backend/app/api/v1/chat.py`

动作：实现精确 run 关联、durable `snapshot_seq`、语义 revision、内容 fail-closed/传输 fail-open、安全限长的 DTO；接入每 500ms live 投影和 history；在终态成功后发出幂等 grounding data part；公开负载和 admin 负载分层。不得修改既有 `progress_events()` 语义。

### Step B — 前端契约、合并与引用模型

主要文件：

- 修改 `frontend/src/lib/run-progress.ts`
- 新增 `frontend/src/lib/pi-chat-activity.ts`
- 扩展 `frontend/src/lib/knowledge-grounding.ts`
- 新增 `frontend/src/components/chat/GroundedCitationMarkdown.tsx`

动作：严格验证 DTO，按 snapshot 替换；建立 adopted source 的唯一引用编号/匹配；不把内部 ID 输出到 DOM。

### Step C — 两栏体验与现有 Chat 接线

主要文件：

- 新增 `frontend/src/components/chat/PiChatExecutionRail.tsx`
- 新增或重构 `frontend/src/components/knowledge-sources/AnswerSourceWorkspace.tsx`
- 修改 `frontend/src/components/chat/ChatView.tsx`
- 修改 `frontend/src/components/chat/AssistantTurnCard.tsx`
- 如需要，最小扩展 `frontend/src/components/chat/MarkdownRenderer.tsx`

动作：Pi turn 专属响应式布局；真实时间线、引用列表/摘录、行内引用联动和 admin 技术详情；Pi 页面避免同时显示旧的扁平“查看执行详情”和底部来源 chips，其他 runtime 保持原样。

### Step D — 验证与本地产品验收

不修改数据库内容之外的生产配置，不切模型路由。使用隔离测试 schema/现有本地测试数据完成：

1. 后端纯单元测试。
2. PostgreSQL 聚焦集成测试。
3. 前端 reducer/投影测试、组件测试、Chat DOM 测试。
4. TypeScript lint/build 与 Python compile/diff check。
5. 本地 stack 已健康时，在 `http://127.0.0.1:3000` 发起：直接回答、两次 KB 检索、失败或取消各一轮，检查 live、refresh、ACL 和 admin/member 差异。若真实模型或本地服务不可用，只报告该层未执行，不用 mock 结果冒充 live 验收。

## 6. 测试矩阵

### 6.1 后端单元

- 两次不同 KB 查询产生两个稳定 action；同一 invocation 的 running→success 在完整快照中保持同 action id。
- search query 清洗/80 字上限；Receipt 结果只投影合法 total；正文、args、命令、URL、内部错误不泄漏。
- 未知工具只显示安全标签和状态。
- model lifecycle 不进入 actions。
- action 上限、state_version snapshot_seq 单调性与排除时钟字段的 revision 确定性。
- member DTO 无 admin ids；admin DTO 只含允许字段。
- `format_run_progress` 向后兼容并携带合法 activity。
- activity projector 异常时只省略 activity，最终文本/grounding 仍可正常投影。

### 6.2 PostgreSQL 集成

- 真实 invocation/job/receipt 时间戳投影 running/success/duration/result count。
- 同一 session 连续两轮各一次检索，两个 run 的 activity 严格隔离；history 恢复后仍各自只有一条。
- qualified Completion + exact finalization + committed assistant entry：最终 activity passed，grounding data part 的 message id 指向持久化行。
- Completion false、missing/error、伪造 Node success：assistant text=0、grounding data part=0、verification 不得 passed。
- 失败/取消、重放、reconcile 和重复 project：动作/assistant row 恰好一次；同一 owner grounding data part 重发后来源列表仍恰好一份。
- member/admin 同 run 的 payload 隔离。

### 6.3 前端状态与组件

- activity schema fail-closed；旧 progress 仍能恢复但 Pi 新轨道不伪造步骤。
- SSE 完整 snapshot 替换；success seq 后到达旧 running seq 不闪回；相同 revision 不重复 aria-live；refresh 一致。
- 两次检索显示两个动作；简单直接回答没有虚构检索。
- 多文献按文档分组，选择后显示正确页码/摘录，超过列表可滚动。
- 规范且唯一的可见引用生成编号并选中正确来源；歧义/恶意/malformed 不可点击。
- 仅 default_agent 标记、activity 尚未到达时右栏骨架已存在且无虚构步骤，首帧后布局宽度不变。
- 普通用户 DOM 不含 run/receipt/source_ref/document_id/chunk_id；管理员折叠后可见批准字段。
- desktop 双栏、mobile 折叠、keyboard、aria-live、reduced-motion。
- 非 Pi、run_skill、单文档问答快照不变。

## 7. 风险、回退与停止条件

- 风险：为了漂亮而把检索候选误称为采用来源。控制：来源区域和行内编号只读 Completion 后冻结的 `knowledge_grounding`。
- 风险：把模型/工具原始 payload 泄漏到 UI。控制：Python 显式 projector allowlist + 前端 strict validator + DOM secret assertions。
- 风险：SSE 与历史形状漂移或乱序闪回。控制：同一 Python 投影函数、版本号、durable snapshot_seq、语义 revision、live/history 对照测试。
- 风险：两栏侵入其他 Chat 模式。控制：仅已有 `default_agent` tool invocation 激活布局，非 Pi DOM 回归测试；activity 缺失只显示 Pi 骨架或兼容回退，不改其他 runtime。
- 风险：引用格式变化导致行内无法绑定。控制：fail-closed 保持普通文字，右栏来源仍可用；不猜测。
- 回退：后端去掉 `activity`/grounding data part 后旧客户端仍按现有 event/answer 工作；新前端在 default_agent activity 暂缺/异常时保留答案与无动作骨架，不阻断核心问答。系统尚未正式部署，本期不新增运行时 feature flag。

停止条件：上述可测完成条件全部有对应自动化证据，Claude closure-only review 无 P0/P1，且本地浏览器验收层被明确标记为已通过或因外部条件未执行。届时停止，不顺带修改模型、部署或其他 Chat runtime。
