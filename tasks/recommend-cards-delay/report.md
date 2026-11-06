# 推荐卡与完成态时序修复

工作区：`yxdp2-wt-recdelay`；分支：`fix/recommend-cards-delay`；基线：`952fe45f223b33f94cec2c2998198db6c23de6cb`。

目标：发送选定病历的推荐请求后，不能先显示“已完成／已生成结果”，再等待推荐卡；卡片应在完成态之前或同时可见，完成态与停止按钮恢复发送使用同一个交付边界。

## 根因与证据

**根因是执行完成与消息交付完成使用了两个时钟。** Python 的合格 CompletionReceipt 或 Node 的 `run.completed` 可以先到；前端据此直接宣布成功。推荐卡却要等 Chat 终态投影之后的另一条 SSE 数据事件，停止按钮则等整个消息流结束。代码允许题述的中间状态，离线 DOM 重放也稳定复现。

| 环节 | 当前代码证据 | 对现象的解释 |
| --- | --- | --- |
| 候选来源 | `backend/app/services/tool_runtime/orchestration_tools.py:1653-1697` 构造 `request_skill_selection` 的 `selection.candidates`；`backend/app/services/agent_default_finalizer_service.py:585-611` 从已成功且提交的工具回执识别 `selection_required`。 | 推荐卡来自受验证工具回执，不是前端重新推荐；选择回执在 finalizer 完成前已存在，不需要再等一次候选生成。 |
| “已完成”和最后一步“等待选择能力” | `backend/app/services/agent_runtime_chat_activity_service.py:231-238` 只要 `qualified` 就返回 `success`，即使调用者仍传 `running`；同文件 `330-346` 将合格选择结果标为成功，副标题为“等待选择能力”。`frontend/src/components/chat/PiChatExecutionRail.tsx:25-30` 将 success 显示为“已完成”。 | 三个动作都成功只证明执行／校验已完成，不证明推荐卡已经交付到 UI。 |
| Node 终态 | `agent-runtime/src/runtime/manual-drive-adapter.ts:1103-1125,1154-1160` 先取得完成回执再追加终态；`agent-runtime/src/runtime/event-projector.ts:79-95,157-160` 将终态写入 operation projection 并产生 `run.completed`。`backend/app/services/agent_runtime_chat_adapter.py:850` 将它映射成 `completed/done`。 | CompletionReceipt、Node 终态与 Chat 终态是先后发生的步骤；没有在 Node 完成事件中直接带推荐候选。 |
| SSE 的实际顺序 | `backend/app/api/v1/chat.py:4005-4027` 先发送普通进度／活动快照；`4028-4045` 才调用 `project_terminal_turn`、读取选择回执并发送 `capability_selection_required`；`4058-4072` 再发 tool result、正文和 finish。 | 推荐数据在终态附近独立的 `2: run_progress` 事件中，不在最后的 `d: finish` 中。成功快照／completed 事件先到、卡片后到是代码允许的顺序。 |
| 终态投影包含的工作 | `backend/app/services/agent_runtime_chat_adapter.py:1104-1114` 读取 Node committed messages 并核对合格回执；`1215-1258` 写入 Chat tool result、最终正文及 turn 终态并提交。`backend/app/api/v1/chat.py:511-559,576-588` 再从工具回执恢复候选到公开选择事件。 | 完成提示之后仍可能有后端读取、校验、落库和 SSE 交付；不能把前一个完成信号当作卡片已可用。 |
| “已生成结果”是哪来的 | `frontend/src/lib/assistantTurnView.ts:1354-1376` 接受活动投影的 success；`1415-1421` 产生默认标题“已生成结果”；`frontend/src/components/chat/AssistantTurnCard.tsx:478-479` 在没有 selection 时将标题渲染为 h3。同组件 `457-464` 在 selection 到来后改为推荐卡。 | 这行是前端默认成功标题，不是模型正文，也不是推荐卡加载提示。 |
| 数据到前端后 | `frontend/src/components/chat/ChatView.tsx:1407-1425` 将 SSE run_progress 合入状态；`3402-3419` 从事件提取 selection，传入 `AssistantTurnCard`；`SkillRecommendationCards.tsx:29-47` 直接渲染，无延迟计时器。 | 已收到的候选无需等下一轮轮询才显示；离线分块重放验证了这一点。 |
| 停止按钮 | `frontend/src/components/chat/ChatInputArea.tsx:60,139-140` 根据 useChat 的 submitted/streaming 显示停止按钮；`ChatView.tsx:2576` 用同一 streaming 状态标识当前助手消息。 | 流未结束时保留停止按钮是既有正确行为；原来的成功提示提前了。 |

### 这约 10 秒的边界

题述约 10 秒是用户在验证机的实测值；本轮未连接真实服务、未读取该次请求的逐事件时间戳，因此**没有证据把这 10 秒精确归到某个 SQL、Node 请求或传输缓冲**。能确定的是：代码存在“执行／校验成功 → Node／Chat 终态收尾 → 选择事件交付 → 流结束”的空档，UI 原先在空档起点就宣布成功。

没有发现推荐路径的固定 10 秒前端延迟：`ChatView.tsx:1796-1799` 的进度轮询为 3 秒；`1662-1664` 的终态 history hydration 延迟为 350 ms，失败重试为 500 ms（`1653-1657`）；后端观察循环为 500 ms（`chat.py:4074-4075`）。这些是补偿／观察机制。正常活跃流已有明确的候选事件和结束事件，不应缩短轮询掩盖状态边界错误。Node client 的默认 10 秒是 HTTP 超时上限（`backend/app/services/agent_runtime_node_client.py:90-107`），不是这次成功路径发生了 10 秒超时的证据。

刷新立即出现卡片也符合该链：终态后 history 通过同一个 `_attach_capability_selection_events` 从回执恢复选择数据。此事实不证明卡片曾在浏览器内等待一个 10 秒定时器。

## 最小改动

- `frontend/src/components/chat/ChatView.tsx:3303-3310,3424-3428`：仅对当前仍在流式交付的 Pi Default Agent 消息，将提前到达的成功快照显示为进行中；默认成功占位标题显示为“正在处理你的请求”。候选事件到达仍立即显示原有推荐卡；消息流结束后显示真实成功状态，与发送按钮恢复同步。
- `frontend/src/components/chat/ChatView.recommendations.dom.test.tsx:61-121`：新增两项真实 useChat wire → 状态合并 → ChatView DOM 的分块回归，使用合成病历并核对 `composer_intent=material_task`、`composer_skill_mode=prepare`。分别重放合格活动快照先到、completed 事件也先到，暂停候选交付后再释放候选和 finish。
- 本报告。

为什么放在这里：ChatView 同时知道执行快照与当前消息流是否交付完毕，也能覆盖 SSE 和轮询合入的快照。只改变显示完成的条件，保留执行回执、终态发布门禁、推荐逻辑、卡片样式及轮询频率。历史消息、失败与取消状态不经过这次 success 显示转换。未修改后端、agent-runtime 源码或 dist，因而无需构建 dist。

## 前后时序

| 时点 | 修复前 | 修复后 |
| --- | --- | --- |
| 成功活动快照／completed 事件到达，候选尚未交付 | 执行过程“已完成”；正文只有“已生成结果”；停止按钮仍在 | 执行过程保持“进行中”；正文“正在处理你的请求”；停止按钮仍在 |
| 选择事件到达，流尚未结束 | 推荐卡才出现 | 推荐卡立即出现，执行过程仍为进行中 |
| 流结束 | 发送按钮恢复 | 执行过程显示“已完成”，发送按钮同时恢复；卡片已经存在 |

这次修复消除的是“完成之后仍等推荐卡”的错误显示顺序，**没有宣称把模型／后端总耗时从约 41 秒降到约 31 秒**。

## 验证结果

| 检查 | 实际结果 |
| --- | --- |
| 新时序用例对修复前代码 | 两项均失败于“候选未到时不应显示空成功标题”；原有 16 项通过。日志 `/tmp/recommend-delay-before.log`。 |
| 修复后推荐 DOM 测试 | **18/18 通过**，包含新增的两种时序；选定病历请求参数、卡片先于完成显示、停止恢复均有断言。日志 `/tmp/recommend-delay-after.log`。 |
| 相关 chat 前端测试 | **63 个文件，Node runner 141/142 通过，0 跳过**；唯一失败为以下基线问题。旧自带 runner 脚本按文件计一项，未把内部 case 重复相加。日志 `/tmp/recommend-delay-chat-tests.log`。 |
| `cd frontend && ./node_modules/.bin/tsc --noEmit --incremental false` | 退出 0，无错误；日志 `/tmp/recommend-delay-tsc-final.log`。 |
| `git diff --check` | 通过。 |
| 后端／agent-runtime 单测与构建 | 未运行；这两层未改动。没有连接真实服务做浏览器或模型耗时验收。 |

广测中唯一失败：`frontend/src/components/chat/first-turn.test.ts:385` 断言请求不含 `LOCAL_ONLY`，但同基线的 `first-turn.ts:234-235` 已将材料病历标识放入 `composer_record`。这两个文件均与 HEAD 一致；该测试只导入未改动的 first-turn helper（api 为 type-only），不导入 ChatView。独立运行仍复现相同失败，日志 `/tmp/recommend-delay-baseline-first-turn.log`。不属于推荐显示时序修复，未顺手修改。

可复跑命令（工作区 `frontend/`）：

```sh
node --import tsx --test --test-reporter=tap src/components/chat/ChatView.recommendations.dom.test.tsx
node --import tsx --test --test-reporter=tap --test-concurrency=2 src/components/chat/*.test.ts src/components/chat/*.test.tsx src/lib/assistantTurnView.test.ts src/lib/assistantTurnArtifactAutoOpen.test.ts src/lib/pi-chat-activity.test.ts src/lib/run-progress.test.ts src/lib/messageBlocks.test.ts src/lib/default-agent-activity.test.ts
./node_modules/.bin/tsc --noEmit --incremental false
```

Now：修复完成态与结果交付的时序，并保留离线回归。Later：如需减少真实后端尾段耗时，再用同一请求的逐事件时间戳定位；这不影响本次完成态一致性的修复。Not needed：缩短轮询、改推荐策略、重构 runtime 或更改模型。

未读取环境文件或密钥；未启动／重启服务、终止进程、安装依赖；用户指定的同事维护文件未改；未执行 git add/commit/push。

VERDICT: READY（显示时序回归与类型检查通过；广测唯一失败是独立复现的既有 first-turn 断言，真实后端尾段耗时未测量。）
