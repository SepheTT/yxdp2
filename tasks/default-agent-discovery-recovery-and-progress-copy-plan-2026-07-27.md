# Default Agent 能力发现、恢复语义与 Chat 进度文案短 Plan

> 状态：IMPLEMENTED — Claude 实施、Codex 真实验收发现并闭环选择前副作用后最终 `APPROVE`
> 日期：2026-07-27
> 实施基线：执行时从最新 `origin/main` 建隔离工作树；不在当前脏工作树直接开发

## 1. 冻结目标

只实现一个用户结果：**Chat 必须用用户能理解的状态，先完成能力决策，再开始实际工作；已经恢复的内部错误不得继续伪装成当前失败。**

本轮只关闭三个已证问题：

1. 无本轮用户指定能力时，Default Agent 在能力发现完成前仍可创建任务、启动沙箱或尝试写文件。
2. 同一次运行中已经恢复的协议错误，前端仍把整个回答标成“部分步骤失败”。
3. Chat 把内部 `round/iteration` 直接显示成“第 N 轮”，即使用户只说“你好”。

完成条件：

- “你好”只显示 `正在思考…` 等用户态文案，Chat 主界面和执行详情均不出现“第 N 轮”。
- “把刚才的答案做成 PPT”在用户选择前只做能力发现并显示当前候选；零任务创建、零沙箱启动、零原生写文件、零 child run、零 Artifact。
- 可恢复错误成功恢复后，最终回答不再显示“部分步骤失败”；未恢复或最终失败仍明确报错。
- `round`、原始错误码、恢复次数继续保留在后端 trace/audit，不牺牲诊断能力。

## 2. 当前证据与因果链

真实会话 `f2f57f3b-1f95-4dba-96f0-ff4c5655a8e8`、Parent Run
`2e4af9de-0fbc-40a3-b5f2-c3d9c1f54ca7`：

```text
PPT 请求
→ task_create
→ LLM 4000-token 工具调用被截断（3998 completion tokens）
→ 协议恢复成功
→ list_files 启动沙箱
→ task_update
→ write_file 被 capability discovery guard 拒绝
→ 宽查询返回 21 项并要求缩小范围
→ “pptx”查询返回 4 项
→ 宿主显示能力选择 CTA
```

最终 parent 状态为 `success`，无 child、无 Artifact，但耗时约 76 秒，并持久化了三个
`error/failed` 事件。问题不是页面崩溃，也不是输出预算不足：

- 现有门禁位于 `RuntimeToolSet.dispatch`，已经能阻止大部分有副作用的非
  `RUN_STATE` 工具；真实缺口是：
  - `Realm.RUN_STATE` 被 carve-out，导致 `task_create/task_update` 在 discovery 前仍可执行；
  - `Realm.SANDBOX` 的 `read_file/list_files` 标成 `side_effect=False`，但执行时
    `require_session(...)` 仍会启动沙箱，因此绕过现有 `side_effect` 门禁。
- 前端只要历史事件出现过 `error/failed`，就把当前回答视为失败或部分成功；后续
  `tool_call_protocol_recovered` 不会同时抵消 progress status、parsed warnings 和 trace
  warnings 三条失败来源。
- 后端把 `llm_round_started/llm_wait` 的用户文案直接写成“第 N 轮”，前端又优先展示该文案。

## 3. Now A — 能力发现优先的宿主阶段门

Production owner：

- `backend/app/services/tool_runtime/registry.py`
- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/tool_runtime/capability_decision_state.py`
- `backend/app/services/tool_runtime/orchestration_tools.py`

不新增第二层门禁，只收紧 `RuntimeToolSet.dispatch` 的现有条件。判定以
`(realm, access, side_effect)` 为准：

| discovery 尚未 delivered 时的工具类型 | 处理 |
|---|---|
| 模型普通文本回答 | 放行 |
| `Realm.HOST_ORCHESTRATION` 的 `list_skills/request_skill_selection` | 放行 |
| `Realm.RUN_STATE` read：`task_list/task_get` | 放行，不创建持久状态 |
| `Realm.HOST_DB/HOST_CONTEXT/HOST_NETWORK` read | 放行，不启动沙箱、不创建任务 |
| `Realm.RUN_STATE` write：`task_create/task_update` | 阻断 |
| `Realm.SANDBOX` read/write，包括 `read_file/list_files` | 全部阻断，因为 read 也会启动 sandbox session |
| `run_skill` 及其他 host write/有副作用工具 | 沿用现有 capability decision 阻断/选择契约 |

在上述分类上实现窄的阶段约束：

1. 当本轮没有 `requested_skill_id`、能力决策已启用且 discovery 尚未 delivered 时：
   - 允许模型直接回答普通文本；
   - 按上表放行不启动沙箱、不创建持久状态的低风险只读查询，以及 `list_skills` 和完成能力
     决策所需的控制工具；
   - `task_create/task_update`、全部 sandbox 工具、`create_rich_artifact/run_skill` 等受限工具
     不得执行，也不得启动沙箱或形成任务记录。
2. 模型过早请求非发现工具时，宿主将其转换为“请先完成能力发现”的内部控制转移，继续下一
   LLM round：
   - `RuntimeToolSet.dispatch` 继续返回稳定的 `code="capability_discovery_required"`；
   - deep-agent 主循环识别该 code，不发 `tool_call_failed/error`，改发
     `capability_discovery_required/running`，也不把对应 trace step 标成 failed；
   - 复用现有 `capability_decision_retries`/host recovery 上限，超过上限沿用现有明确终止语义，
     防止模型反复触发后静默循环。
3. discovery 返回多个重新校验后仍可运行的候选时，沿用现有完整、保序 CTA，宿主不推荐、
   不置顶、不替用户选择。
4. discovery 返回唯一候选时，保留现有 `can_auto_select` 与 Entry Shell 契约；本轮不改选择策略。
5. 宽查询要求缩小范围属于 discovery refinement，不记作最终工具失败；重复/耗尽现有限额后才
   按现有失败语义终止。
6. 本次只扩大“discovery 前是否阻断”的集合，不扩大“原生路径已提交”的集合：
   - `commit_native_path()` 仍只对原有集合调用，即 `side_effect=True`、非 `RUN_STATE`、
     非 `run_skill` 的原生工具；
   - 新纳入门禁的 `RUN_STATE` write 与全部 sandbox 工具在 discovery delivered 后放行时不得
     调用 `commit_native_path()`；
   - 这样 `task_create/list_files` 不会提前把 `decision_path_committed` 置真，
     `capability_decision_retry` 与 host recovery CTA 回退路径继续生效。

## 4. Now B — 恢复事件与最终状态对账

Production owner：

- `backend/app/services/deep_agent_tool_runtime_service.py`
- `frontend/src/lib/assistantTurnView.ts`
- `frontend/src/components/chat/agentActivity.ts`
- 不新增数据库字段；事件 payload/trace/warnings 使用现有 JSON 载体

规则：

1. 后端强制生成稳定的 `protocol_incident_id`，不按文案或相邻时序猜测：
   - 每次进入新的 protocol-error 恢复周期时生成一个 ID；
   - 同一周期的 `tool_call_protocol_error/retry/exhausted/recovered` progress payload 与对应
     trace step 全部携带同一 ID；
   - recovery 后再次发生错误必须生成新 ID；
   - 历史事件若没有 ID，前端保守视为未恢复，不做猜测性抵消。
2. 前端按 `protocol_incident_id` 独立归并每一组 incident：
   - 同 ID 出现 `tool_call_protocol_recovered`，该 incident 终态为 recovered；
   - 同 ID 出现 `exhausted`，或只有 error 没有 recovery，该 incident 终态为 failed；
   - recovered incident 不再设置 `statusHints.failed`，不产生“部分步骤失败”；
   - 第一组 recovered、第二组未恢复时，最终仍为 failed，只显示第二组错误。
3. 对账必须同时覆盖三条独立失败来源：
   - run progress event/status hints；
   - 后端 `warnings` 经 `parsedWarnings/classifyWarning` 形成的结果告警；
   - trace step 的 `code/error_code` 经 `traceWarnings` 形成的告警；
   以 progress/trace 中带 ID 的 incident 集合作为唯一终态来源：已知的
   `tool_runtime_protocol_error:*` / `tool_call_protocol_recovered` 字符串 warning 不单独猜测配对；
   当存在未恢复 ID 时由该 incident 的 trace 生成一条红色原因，全部 ID 都 recovered 时这些
   warning 统一降级为中性 detail，最多保留一条 `已自动恢复`。
4. guard/refinement 等预期控制事件使用 `running/info`，不进入失败汇总。
5. 没有 recovery、recovery 最终失败、真实工具执行失败，继续保持红色错误和明确原因。
6. 刷新后的持久化事件与实时 SSE 使用同一归并函数和同一 incident 终态规则，不能实时正常、
   刷新后又变失败。

## 5. Now C — 用户态进度文案

Production owner：

- `backend/app/services/deep_agent_tool_runtime_service.py`：
  `llm_round_started.label/payload.display_summary`
- `backend/app/services/general_agent_runtime_service.py`：`llm_wait.label`
- `frontend/src/components/chat/agentActivity.ts`：Chat fallback 兜底，防止旧持久化事件继续播报轮次
- `frontend/src/lib/assistantTurnView.ts`：Chat 主卡片与折叠详情的消费路径

层次决策：后端两处生产者改用户态 label/summary，继续原样保留 payload 中的
`round/iteration/seq`；前端 Chat 消费层增加旧事件 fallback 兜底。只替换 Chat 展示文案：

| 运行阶段 | Chat 文案 |
|---|---|
| `llm_round_started` / `llm_wait` | `正在思考…` |
| capability discovery | `正在查找合适的能力…` |
| capability selection | `等待你选择能力` |
| child skill running | `正在使用 {skill_name}…` |
| native file generation | `正在生成文件…` |
| recoverable retry | `正在重新尝试…` |
| success / failed / cancelled | 沿用明确的完成、失败、停止文案 |

约束：

- Chat 主卡片、折叠详情、刷新恢复和无障碍 live region 均不播报“第 N 轮”。
- 不把所有状态笼统替换为“正在思考”；能力发现、用户选择和 Skill 执行仍显示真实阶段。
- 本轮不调整布局、颜色、动效或组件尺寸。
- `frontend/src/components/skill-run/runExecutionTimeline.ts` 是独立 Skill Run 页面，不是本轮 Chat
  消费者；本轮不删除其审计轮次展示，但增加回归断言，确保后端 label 改动不影响它继续从
  `payload.round` 读取诊断信息。

## 6. 验证

聚焦测试：

- `backend/tests/unit/test_deep_agent_runtime.py`
- `backend/tests/unit/test_default_agent_capability_decision_protocol.py`
- `frontend/src/components/chat/agentActivity.test.ts`
- `frontend/src/lib/assistantTurnView.test.ts`
- `frontend/src/lib/run-progress.test.ts`
- `frontend/src/components/skill-run/runExecutionTimeline.test.ts`

必测场景：

1. 普通“你好”：可直接文本回答；活动卡只出现 `正在思考…`，无 round 文案。
2. PPT 多候选：首次非发现工具请求被内部转向 discovery；CTA 前零任务、零沙箱、零文件、
   零 child、零 Artifact；guard 分流事件只允许 `running/info`，零 error-status progress event。
3. 宽 discovery → 聚焦 discovery → 多候选 CTA：中间 refinement 不造成“部分步骤失败”。
4. protocol error → recovered → success：trace 保留完整证据，Chat 最终为 success。
5. protocol error → recovery failed：Chat 最终为 failed，错误原因仍可见。
6. 第一组 incident recovered + 第二组 incident 未恢复：按不同 ID 对账，最终为 failed，只有
   第二组显红。
7. 用同一份 `events + trace + warnings` fixture 分别走实时增量派生与刷新重建路径，断言最终
   status、warnings、details 相同。

断言级验收：

- `test_deep_agent_runtime.py` 捕获 emit 序列，证明 discovery guard 分流没有
  `tool_call_failed/error`，且零 sandbox/task/file/child 副作用。
- capability discovery delivered 后分别调用 `task_create` 与 `list_files`，断言
  `decision_path_committed` 仍为 `False`，随后模型只返回文本时仍触发现有 host recovery CTA。
- 前端构造单 incident recovered、单 incident exhausted、双 incident 混合三类 fixture，同时覆盖
  statusHints、parsedWarnings、traceWarnings。
- `run-progress.test.ts` 和 Chat activity/view 测试证明新事件及旧持久化 `第 N 轮` label 都只在
  Chat 显示为阶段文案；`runExecutionTimeline.test.ts` 证明独立 Skill Run 诊断页仍保留轮次。

真实浏览器验收：

- 新建独立验证会话，不复用或删除用户历史会话。
- 分别发送“你好”和等价 PPT 请求；记录 session/parent/child IDs。
- 检查 DOM、控制台、请求、DB events、general run 与 Artifact：
  - “你好”无轮次文案；
  - PPT 在选择前只有候选 CTA；
  - 点击一个候选只产生一个精确 child；
  - 恢复成功后无红色失败；
  - 刷新后状态不回退。

## 7. Later / Not needed / Stop

Later：

- 根据真实 trace 统计 discovery refinement 和自动恢复比例。
- 是否为管理员提供独立的原始 round/iteration 诊断视图，另行讨论。

Not needed：

- 增加全局 token 上限或修改模型/provider/thinking 策略。
- PPT 专用关键词路由、推荐器、embedding ranking。
- 新数据库表/列、事件总线或新基础设施。
- Figma、效果图或 Chat 视觉重设计。
- 隐藏真实且未恢复的错误。

Stop：

- 三个完成条件分别通过聚焦测试和真实浏览器验收后即停止，不顺带修改其他 Chat、
  Artifact、Skill 或文档来源功能。
- 若必须新增全局模型策略、数据库 schema 或通用路由平台，先报告证据与成本并取得批准。
- 连续三次修改仍未减少原复现中的错误步骤或轮次文案时，停止并重新核对生产调用链。
