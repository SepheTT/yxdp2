# 知识库 Chat 桌面端试用最小修复计划（2026-09-02）

## 1. 唯一目标与完成条件

### 1.1 唯一目标

不重做 Chat 布局、不增加后端业务协议，只修复当前知识库快速回答阻碍桌面浏览器试用的三个问题：

1. 同一轮生成期间同时出现右侧执行面板、左侧知识库进度和回答气泡“生成中”。
2. “参考来源”弹层被长节选撑出桌面视口，内容和“查看原文”按钮不能稳定到达，弹层内部不能上下滚动。
3. “查看相关原文”看起来像开关或立即打开原文，但实际行为是准备一次仅返回原文的新查询，名称与行为不一致。

### 1.2 可测完成条件

- 知识库直接回答处于 `submitted` 或 `streaming` 时，同一轮最多存在一个可见进度面。
- `pi_v1` 桌面端的唯一进度面使用现有右侧执行栏位置；legacy runtime 保留现有左侧内联位置，不能因本次修改丢失进度。
- 首个服务端阶段到达前允许现有中性 submitted skeleton；到达后只原样展示后端发出的 `retrieving / generating / validating / fallback` message，不显示虚构百分比、预计耗时或资料数量。
- 快速回答期间不再额外显示独立的 `data-testid="kb-answer-progress"` 块，也不显示回答气泡通用“生成中”徽标；普通 `/messages` 请求和 Default Agent 的状态显示不变。
- 在 1280×720 桌面视口中，长来源详情弹层不超出可视区域，能在弹层内部滚动到“查看原文”；打开原文的 PDF Dialog 行为不变。
- 原操作按钮统一显示为“按原文重新查询”。点击后仍恢复原问题与原检索范围、切换一次性 `evidence_first`、预填输入框且不自动发送；该次请求无论成功、HTTP/stream error 或用户停止，终态都恢复 `fast_answer`。
- 聚焦测试、一次真实桌面浏览器生成验证和独立代码审查全部通过。

## 2. 已确认的因果链

### 2.1 进度重复

- `ChatView.tsx::PendingChatTurnStatus` 已为 `pi_v1` pending turn 渲染 `PiChatExecutionRail`。
- `ChatView` 又在其后独立渲染 `kbFastProgress`，没有与 pending rail 互斥。
- 流式 assistant shell 还会在 `MessageBubble` 中渲染通用“生成中”徽标。
- `/fast-answer` 通常不产生 `default_agent` tool invocation，因此现有 `assistantHasDefaultAgentTool` 抑制条件不能解决重复。
- 后端已经发出 `kb_answer_progress`，无需增加接口或状态协议。

结论：根因是一个请求有三个展示所有者；本次只统一所有权，不重做右侧面板。

### 2.2 来源弹层

- `AnswerSources.tsx::SourceChip` 的 `PopoverContent` 只有固定 `w-80 p-3`，没有最大高度和纵向 overflow。
- `KnowledgeSourcePreviewDialog` 已具备视口高度和内部滚动，不是本次截图中的根因。

结论：只约束 SourceChip 的详情 popover；不改来源数据、overflow `+N` 列表或 PDF Dialog。

### 2.3 原文查询操作

- `handleKbAnswerAction("view_sources")` 已恢复原范围、设置 `evidence_first`、预填原问题且不自动发送。
- `useChat.onFinish` 只在正常 finish 时把 `evidence_first` 重置为 `fast_answer`；当前 `onError` 与用户 Stop 路径没有同等清理，失败后可能遗留原文模式。
- 前端按钮、toast 和快速回答后端回退提示仍使用“查看相关原文”，造成行为误解。

结论：保留现有请求契约，修正动作名称，并补齐一次性模式的失败/停止终态；它不是开关，也不是打开 PDF 的按钮。

## 3. 范围

### 3.1 Now

预计修改：

- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/PiChatExecutionRail.tsx`
- `frontend/src/components/knowledge-sources/AnswerSources.tsx`
- 上述行为对应的现有测试文件
- `backend/app/services/kb_fast_answer_service.py` 中引用该操作名称的提示及对应测试

### 3.2 Later

- 真实试用证明用户需要同时比较多份文献后，再评估全宽来源列表或手风琴。
- 真实试用证明一次性原文模式提示仍被频繁误解后，再评估输入框内模式提示。

### 3.3 Not needed

- 手机、小屏、移动端布局与验收；本产品本轮只考虑桌面浏览器。
- 新后端进度协议、WebSocket、持久化进度表或运行详情 API。
- 百分比、预计时间、未由服务端提供的资料数量或新的“查看详细过程”。
- 全宽参考文献手风琴、`+N` overflow 重做、来源模型变化或 PDF 页面重做。
- Chat 页面整体重排、主题/token 调整、通用组件重构。
- 数据库迁移、知识库重建、检索/生成/引用核验逻辑调整。
- commit、push、PR、merge、发布或切换当前 3000 端口服务。

## 4. 最小方案

### 4.1 明确一个请求的一个进度所有者

`requestUsesDirectEndpoint` 同时可能出现在 `pi_v1` 和 legacy runtime，不能无条件删除 legacy 的进度。按以下矩阵处理：

| runtime / transport | submitted，尚无 progress | 收到 `kbFastProgress` | assistant shell streaming |
|---|---|---|---|
| `pi_v1` + `/fast-answer` | 现有右侧 rail skeleton | 右侧 rail 显示真实阶段 | 右侧 rail 保留；隐藏气泡“生成中” |
| legacy + `/fast-answer` | 现有左侧内联初始状态 | 同一内联位置改为真实阶段 | 内联状态保留；隐藏气泡“生成中” |
| `pi_v1` + `/messages` | 现有 provisional rail | 现有 activity 优先 | 现有 Default Agent 行为不变 |
| legacy + `/messages` | 现有“正在思考...” | 不适用 | 现有“正在生成回复...”不变 |

本轮 transport 不能继续从可变的 `kbAnswerMode` 现算。所有提交拦截通过、实际发起请求前，冻结 `activeRequestTransport = "fast_answer" | "messages"`，直到 finish/error/stop；进度 owner、streaming badge 和 Stop 必须共用这一冻结值。用户在运行中改变下一轮的 mode，不得改变本轮 transport。

Stop 副作用按冻结的实际 transport 分开：

- direct `/fast-answer`：只调用 AI SDK `stop()`、清理 direct progress，并在本次确为 `evidence_first` 时消费一次性 mode；不得设置 `pendingCancel`、不得调用 `cancelChatRun`、不得因 Stop 开启 session polling。
- `/messages`：保留现有 Agent run 的 `pendingCancel`、`cancelChatRun` 和 polling 行为。

具体改动：

1. 区分“下一轮配置 transport”和冻结的 `activeRequestTransport`；idle 时由 mode 决定下次 endpoint，pending/streaming 时统一读取本轮冻结值。
2. `PendingChatTurnStatus` 接收冻结后的 direct 判定和 `kbFastProgress`，成为 pending 状态的唯一入口。
3. `pi_v1 + direct` 把后端真实阶段交给现有 `PiChatExecutionRail`；无阶段时继续使用已有 skeleton。
4. `PiChatExecutionRail` 只增加一个可选的轻量“本次检索”状态，不创建伪造 `PiChatActivity`，不显示 tool count、document count 或 duration。
5. legacy + direct 在现有内联容器里显示真实阶段；legacy + `/messages` 原样保留。
6. 删除 `ChatView` 后部独立的 `kb-answer-progress` 渲染块。
7. `MessageBubble` 增加只针对冻结后的当前 direct request 的 `suppressStreamingBadge`；同步加入自定义 memo comparator，避免 prop 变化被吞掉。
8. 真实 Default Agent activity 的优先级高于轻量 direct progress；`assistantHasDefaultAgentTool` 路径保持现状。
9. 在 direct request 真正提交时清空上一轮 `kbFastProgress`，`ready/error` 继续清理；用连续两轮 data stream 证明第二轮不会继承上一轮阶段，不引入通用 request id 状态机。
10. 沿用 rail 现有 `aria-live="polite"` 与 reduced-motion 行为；阶段更新只有这一个 live region，不能重复朗读。
11. Stop handler 以冻结的 `activeRequestTransport` 分流：direct 不进入 Agent cancellation；`/messages` 路径原样保留。finish/error/stop 完成相应清理后才释放冻结值。

### 4.2 只修桌面来源详情弹层

1. 只给 `SourceChip` 的 `answer-source-detail` 增加 `max-height: var(--radix-popover-content-available-height)`（保留合理上限）以及 `overflow-y-auto`/`overscroll-contain`，使用 Radix 实际可用空间而非写死页面高度。
2. 文档名、定位和长连续字符使用安全换行，避免横向撑开。
3. 保持当前宽度、`MAX_EXCERPTS=2`、来源选择、ACL owner 和 `source_ref` 传递不变。
4. 不修改 `OverflowSources` 和 `KnowledgeSourcePreviewDialog`；若桌面真实验收证明后者另有独立缺陷，再停止并单独判断，不顺手扩展。

### 4.3 文案清单与语义边界

本次必须改：

- `KB_FAST_BETA_SOURCE_ENTRY_LABEL`：`查看相关原文` → `按原文重新查询`。
- 点击后的 toast：改为“已准备按原文重新查询，确认问题后发送即可。”
- `kb_fast_answer_service.py` 中让用户点击该操作的失败提示：同步使用“按原文重新查询”。
- 直接断言上述 action label/toast 的前后端测试。

本次明确保留：

- 来源 popover 内“查看原文”：它确实立即打开 PDF，语义正确。
- `agent_default_finalizer_service.py` 的普通句子“或直接查看相关原文”：它是通用建议，不指向本次 action 控件。
- 内部 action key `view_sources` 和 `evidence_first` 请求值：属于现有契约，不做无收益重命名。

完成前用精确搜索确认：旧的 action 常量和旧 toast 不再存在；通用自然语言不做机械全局替换。

### 4.4 一次性 `evidence_first` 的终态

1. 仅当所有提交拦截均已通过、真正调用 direct submit 前，且本次实际提交模式为 `evidence_first` 时标记一次性请求 active；点击按钮但尚未发送、能力选择接管或校验失败时都不能标记。
2. 正常 `onFinish`、HTTP/stream `onError` 和用户 Stop 都消费并清除该 active 标记，同时恢复 `fast_answer`。
3. 普通 fast answer、deep analysis、Default Agent 和只预填未发送的状态不触发该清理。
4. retry 不继承已失败/停止的一次性 mode；如用户仍要原文，需再次主动点击“按原文重新查询”。

## 5. 实施顺序

1. 修订计划经新的上下文无关 reviewer 判定 `PLAN_READY`。
2. 补充桌面进度状态矩阵、真实 AI SDK data-stream、stale-progress 和一次性 mode 终态测试。
3. 实现 `PendingChatTurnStatus`、`PiChatExecutionRail` 和 `MessageBubble` 的最小接线。
4. 修复 SourceChip 详情 popover 的桌面纵向滚动与换行。
5. 统一 action label、toast、快速回答回退提示及相关断言。
6. 运行聚焦测试、build 和 `git diff --check`。
7. 在独立端口启动当前 worktree，执行真实桌面浏览器验收。
8. 交给新的上下文无关 reviewer 审查 diff、测试和浏览器证据；若有 P0/P1，只修阻塞项并交给另一名新的上下文无关 reviewer，直至 `READY`。

## 6. 测试与桌面验收

### 6.1 前端测试

- `ChatView.pi-runtime.dom.test.tsx`（或同目录一个专用 fast-answer DOM 集成测试）
  - 使用真实 `useChat` data-stream reducer 与受控 fetch response，不只手动重渲染 props。
  - direct success 覆盖 `submitted → retrieving → generating → validating → text shell → ready`，并覆盖 `fallback`。
  - direct failure 覆盖首个 progress 前 HTTP error、progress 后 stream error 和 Stop/Abort。
  - direct Stop 断言 `cancelChatRun` 未调用、`pendingCancel` 未设置且不会开始 session polling；`/messages` Stop 的既有取消副作用保持不变。
  - `/messages` 运行中把下一轮 mode 改回 `fast_answer` 后再 Stop，仍必须执行 Agent cancellation 且不得隐藏普通 streaming badge；证明所有分流读取冻结 transport 而不是可变 mode。
  - 连续发起第二轮，证明不继承上一轮 progress。
  - 覆盖上表 `pi_v1`/legacy × direct/`/messages` 四类边界，任一时刻只有一个 owner，普通消息行为不变。
  - Default Agent activity 不被 direct progress 覆盖。
  - 新增 `suppressStreamingBadge` 被 memo comparator 正确识别。
  - `evidence_first` 在 success/error/stop 后恢复，而只预填未发送时继续保持。
- `PiChatExperience.dom.test.tsx`
  - 桌面 rail 的 skeleton、真实阶段和 activity 优先级。
  - 不出现伪造动作数、文档数、耗时或技术详情。
- `AnswerSources.test.tsx`
  - `answer-source-detail` 具备最大高度、纵向滚动和长文本换行约束。
  - 点击“查看原文”继续传递原 `source_ref`。
- `ChatView.capabilitySelection.test.ts`、`unified-kb-entry.test.ts` 与相关路由测试
  - action key/route/state reset 不变，只更新界面标签与 toast 断言。

### 6.2 后端测试

- 运行 `kb_fast_answer_service` 的既有聚焦测试，确认只改变提示名称，SSE part、grounding 和持久化结构不变。

### 6.3 构建与环境前置

- 当前开发 worktree 基线：`origin/main@f339c8dff073e8a94a2f506541420ef4c0049904`。
- 当前 3000 前端和 8001 后端来自 post-merge worktree，不停止、不替换。
- 两个 worktree 的 `frontend/package-lock.json` SHA-1 均为 `81d0623668349aa1d926334dbbca41e64cc87b10`。确认目标不存在 `node_modules` 后，以可恢复 symlink 复用 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pr541-postmerge/frontend/node_modules`；该 ignored symlink 不得进入 git diff，任务结束后移除。
- 后端聚焦测试使用现有 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`，但 `PYTHONPATH` 指向本开发 worktree 的 `backend`。
- build 和独立 dev 都显式设置：`NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8001/api/v1`、`API_INTERNAL_URL=http://127.0.0.1:8001/api/v1`、`NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED=true`。
- 先确认 `http://127.0.0.1:8001/health` 为 200；再运行聚焦 `tsx` 测试和 `npm run build`。任何失败都必须区分代码失败与环境失败。
- 独立预览命令固定使用 `npm run dev -- --hostname 127.0.0.1 --port 3001`，不占用 3000。打开页面后从 Network 证明本轮 POST 命中 `/fast-answer` 而不是 `/messages`。
- 3001 与 3000 的 localStorage 不共享；浏览器验收前通过正常登录页面登录 3001，禁止复制或输出 token。登录不可用则验收不得记为通过。

可复制执行的命令（均在本 worktree 下执行）：

```bash
test ! -e frontend/node_modules
ln -s /Users/ryan/Documents/dev/vscodeprjs/yxdp2-pr541-postmerge/frontend/node_modules frontend/node_modules

cd frontend
NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED=true npm run test:chat-pi-runtime
NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED=true npm exec tsx -- src/components/chat/PiChatExperience.dom.test.tsx
NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED=true npm exec tsx -- src/components/knowledge-sources/AnswerSources.test.tsx
NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED=true npm exec tsx -- src/components/chat/ChatView.capabilitySelection.test.ts
NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED=true npm exec tsx -- src/components/chat/unified-kb-entry.test.ts
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8001/api/v1 API_INTERNAL_URL=http://127.0.0.1:8001/api/v1 NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED=true npm run build

cd ..
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/yxdp2-kb-chat-trial-pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_kb_fast_answer_service -v

cd frontend
NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8001/api/v1 API_INTERNAL_URL=http://127.0.0.1:8001/api/v1 NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED=true npm run dev -- --hostname 127.0.0.1 --port 3001

# 浏览器验收后，在承载 dev server 的终端按 Ctrl-C，再从 worktree 根目录执行：
test -L frontend/node_modules
unlink frontend/node_modules
test ! -e frontend/node_modules
git status --short
```

### 6.4 真实桌面浏览器验收

在独立端口启动本 worktree，API 指向现有 8001 后端，使用无敏感信息的专用测试会话：

1. 以原 PPI 问题真实发送一次，在 1280×720 录取 `submitted / retrieving或generating / streaming / ready` 过程证据；全过程同一轮最多一个进度面。
2. 完成后确认回答、引用和来源 chip 保持原样。
3. 打开截图中同类长来源详情，记录 popover bounding rect 在视口内、`scrollHeight > clientHeight`、滚轮前后 `scrollTop` 增加、页面主滚动位置不变，且“查看原文”最终进入 popover 可视区。
4. 点击“查看原文”，确认既有 PDF Dialog 正常打开；关闭后页面未异常滚动。
5. 点击“按原文重新查询”，确认原问题与范围被恢复、输入框预填、提示正确，且没有自动新增消息。
6. 检查浏览器 console 无本次改动引入的新 error。

该验证允许写入一条本地专用 Chat 测试会话/消息；不修改知识库、配置、权限或 canonical 会话。

### 6.5 放行门槛

- 聚焦测试与 frontend build 通过。
- 真实桌面浏览器验收 1—6 全部通过。
- `git diff --check` 通过。
- diff 仅包含 Now 范围文件，没有无关格式化、移动端专门改造或新协议。
- 上下文无关代码审查结论为 `READY`，无 P0/P1。

## 7. 风险、回退与停止条件

### 7.1 风险控制

- `requestUsesDirectEndpoint` 不等于 `pi_v1`：状态矩阵必须同时锁住 legacy，避免删除唯一进度。
- `MessageBubble` 使用自定义 memo comparator：新增 prop 必须加入比较。
- activity 与轻量 progress 同时存在时，真实 activity 必须优先。
- Popover overflow 必须施加在 `PopoverContent` 自身；DOM class 测试不能替代真实滚轮验收。
- 一次性 mode 必须由“实际发送过 evidence-first 请求”的标记驱动；不能用 `status === ready && mode === evidence_first`，否则用户刚点击、尚未发送时就会被错误重置。
- Stop 必须按 transport 分流；direct 请求没有 Agent run id，不能进入 `pendingCancel` 或 `cancelChatRun`。
- 本轮 transport 必须在真正提交前冻结，并供 endpoint、进度 owner、badge 和 Stop 共用；禁止在运行中从当前 mode 重新推导。

### 7.2 回退

- 无数据迁移、协议变更或持久化状态变更。
- 验证失败时只撤销本任务拥有的 diff hunk，不使用文件级 reset，不触碰用户改动或 canonical 运行目录。
- 审查或验收未通过时不提交、不推送、不合并。

### 7.3 停止条件

- 达成第 1.2 节并取得上下文无关代码审查 `READY` 后立即停止，不追加 Later 项。
- 若连续三次修改仍不能关闭同一问题，停止补丁循环，重新检查状态所有权或 Radix 定位根因。
- 若必须新增后端协议、重写来源数据模型、改变全局 Chat shell 或专门开发移动端，视为范围增长，停止并请求批准。

## 8. 授权边界

本轮包括：计划、独立计划评审、实现、聚焦测试、一次本地专用 Chat 验收、独立代码评审以及关闭 P0/P1 所需的修复复审。

本轮不包括：commit、push、PR、merge、发布、知识库重建、配置/权限变更或 canonical 本地服务切换。
