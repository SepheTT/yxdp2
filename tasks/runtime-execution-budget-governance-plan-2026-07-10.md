# Runtime Execution Budget Governance Plan

日期：2026-07-10

状态：v2 已通过 second-pass review；A0/A1a 已实施，C1 family coverage 与 D1 方差侦察证据已于 2026-07-11 达到 `ready_for_manual_review`，但 D2 尚未获批、profile 尚未冻结，A1b 及后续阶段未开始。

## 实施状态（更新至 2026-07-11）

- A0 已完成并刷新：只读 baseline、来源字段密度、managed bootstrap 写入语义、历史 trace 重分类和 code execution 分布已写入 `tasks/runtime-execution-budget-baseline-2026-07-11.{json,md}`。
- A1a 已完成：`EXECUTION_BUDGET_SHADOW_ENABLED` 默认关闭；开启后记录 Realm 派生的 work/task/discovery/child/LLM/frame/internal counters，不改变旧 enforcement。
- 真实 exact shadow 成功样本：Default Agent 1 个、ordinary tool-runtime 2 个、artifact-heavy 1 个、clinical-contract 1 个；后三类各有 1 个真实 WORK 样本，artifact/clinical 分别观测到 21/14 个 WORK calls。
- C1 family coverage 已满足，receipt 状态为 `ready_for_manual_review`；coverage minimum 不是统计定标充分性，quick/standard/extended、Default Agent profile、adaptive 参数和 code execution 业务默认值仍未冻结。
- D1 已取得 18 个新增顶层 exact-successful 样本（4/5/4/5），共保留 21 次尝试；医保申诉前三次 terminal contract 失败，第 4 次在同一合成 SQLite 上通过明确 terminal-artifact 提示成功；ordinary 另补 1 个 Task+WORK 混合样本。D1 仅用于方差、可重复性和成本评审，不授权 D2 或生成 profile candidate。
- D2 硬前置：分层 gate 改用 manifest 稳定枚举 `workload_shape` / `contract_type`，并由真实 counters、artifact 格式和 terminal contract trace 交叉验证；不得直接复用 D1 的 `sample_id` / `skill_name` 子串展示判定。
- 本轮严格停止在 C1 人工评审前，详见 `tasks/runtime-execution-budget-calibration-gate-c1-2026-07-11.{json,md}` 和 `tasks/runtime-execution-budget-c1-sample-depth-review-2026-07-11.md`。
- 严格只读代码审查的唯一 P1 已闭合：flag off 的无 Task、无原始 partial trace 异常路径恢复保持 `partial_trace=None`；对应回归测试已加入。

## 0. 第二版结论

本计划保留 `max_steps=300` 实验的证据和备份，但不把“所有 Skill 默认 300”作为产品行为合入主线。

第二版明确作出以下决策：

- `300` 是 `tool_runtime_v1` **单个 general_run frame** 的平台绝对工具调用上限，不是普通 Skill 默认值，也不是包含子 Skill 的整棵运行树上限。
- `tool_runtime_v1` 与 `code_block_v1` 使用不同预算维度；`code_block_v1` 不再把 300 解释为 300 次代码执行。
- Task、Skill discovery、child Skill、普通工作工具和 runtime internal ops 分开观测；每个获准执行的模型工具调用进入 frame total，被拒调用只进入 denied 计数。
- 第一可交付版本先实现固定、协议感知的硬预算和优雅收尾，不立即启用自适应续批。
- 自适应续批作为 fast-follow 独立灰度，默认关闭；只有 shadow 数据证明收益后才启用。
- quick/standard/extended 的具体数值不在本轮冻结。先做 shadow 分类计数，再通过独立 Calibration Gate 定档。
- 旧 `max_steps` 走明确的 legacy enforcement，不在引入多维计数时静默改变历史行为。
- Default Agent 与部分 seed 当前是固定版本 ID 的 managed mutable substrate，bootstrap 会原地更新；计划不再错误假设所有 published version 都不可变。

这次治理要解决的是预算语义、默认值漂移和错误终态，不是单纯选择一个更大的数字。

## 1. 首轮评审处理结果

### 1.1 P0 闭合方式

| Finding | 第二版处理 |
|---|---|
| P0-1 混合 trace 不能给 work 档定值 | 删除对 48/96/180 的当前背书；增加 shadow 分类观测和 Calibration Gate |
| P0-2 子 Skill 绕过父 total | 把 total 明确定义为 run frame；增加运行树最大边界、深度约束、父剩余 wall time 传递和树级 trace |
| P0-3 legacy 只有单维映射 | 增加完整 legacy enforcement matrix、null/malformed 路径和 A2 兼容回归 |

### 1.2 P1/P2 处理方式

- Task 状态迁移不得单独证明进展；文件覆盖/hash 变化不得单独证明进展。
- 被预算拒绝的 batch tool call 必须获得 typed stub result，保持 assistant tool_call 与 tool result 一一配对。
- Timeout 增加 worker/job、caller、frame wall time、child、command、heartbeat、janitor 和 cleanup grace 的层级关系。
- `budget_exhausted_with_result` 继续使用 `status=success`，但 success 指标必须按 `completion_kind` 分段。
- A1 拆为 A1a shadow 和 A1b enforcement，确保关闭 flag 后仍走旧读取链。
- 迁移增加来源判据、managed mutable 例外和 `unknown_intent` 明确处置。
- BudgetClass 优先从既有 `Realm` 派生，只对无法区分的工具使用 override，避免两套分类漂移。
- Skill 编辑器的“最大步骤数”“最大执行步骤”和 placeholder 一并收敛。
- no-tools finalization 明确通过调用 `_call_llm_with_tools(..., tools=[])` 实现。

## 2. 当前事实基线

以下数字是计划评审时的实施前快照。实施后的权威当前值以只读脚本生成的 `tasks/runtime-execution-budget-baseline-2026-07-10.{json,md}` 为准。

### 2.1 运行数据

- `general_runs`：767 条。
- `success`：657 条。
- `failed`：88 条。
- `cancelled`：22 条。
- 26 条失败明确包含 `exceeded max_steps`，占全部失败 29.5%，占全部运行 3.4%。
- 最近 30 天有 5 条此类失败。
- 此类失败集中在较小预算：20、24、12、80；当前样本没有发生在 300。
- 失败较多的 Skill：
  - `pptx-generator2`：8 条。
  - `病历质控new`：6 条。
  - `Default Agent Chat`：4 条。
  - `frontend-slides`：2 条。

### 2.2 Trace 统计的口径限制

成功的 `tool_runtime_v1` 样本中，现有 `trace.steps` 长度约为：

- P50=4
- P75=10
- P90=31
- P95=48
- P99=70
- max=110

这些数字只能证明“现有混合 trace 的规模”，不能直接用作 `work_tool_calls` 分位数，原因包括：

- `task_*` 与普通工作工具混在 trace 中。
- evidence finalizer、document autofill、artifact rescue 等 internal ops 也可能追加 step。
- `_finalize_yibao_appeal_result(...)` 会更新 `tool_calls_executed`。
- `trace.tool_steps` 当前取 `len(trace_steps)`，并不等于纯模型工作工具调用数。

因此本计划不再用 P95=48 直接推出 standard work budget。

### 2.3 已发布版本分布

当前已发布且含 `agent_policy_json` 的版本共 58 个：

| runtime_mode | execution_protocol | max_steps | 数量 | 是否进入 deep-agent 执行 |
|---|---|---:|---:|---|
| `deep_agent` | `tool_runtime_v1` | 300 | 50 | 是 |
| `deep_agent` | `tool_runtime_v1` | 80 | 1 | 是 |
| `deep_agent` | `code_block_v1` | 300 | 6 | 是 |
| `default` | `code_block_v1` | 300 | 1 | 否 |

只有 6 个 `deep_agent + code_block_v1=300` 会把 `SAFETY_CAP` 放大为 610。那个 `runtime_mode=default` 版本虽然 JSON 中有 300，但不走 `run_deep_agent()`，不能算作 610 风险样本。

当前已发布且 `agent_policy_json IS NULL` 的版本：

| runtime_mode | execution_protocol | 数量 | 本计划处理 |
|---|---|---:|---|
| `deep_agent` | `code_block_v1` | 2 | 必须定义 protocol default |
| `default` | `code_block_v1` | 167 | 不进入 deep-agent budget resolver |
| `workflow` | `code_block_v1` | 1 | 不进入本次 deep-agent budget resolver |

### 2.4 当前协议语义

`tool_runtime_v1`：

- `max_steps` 是模型工具调用预算。
- 同一模型回复中的多个 tool calls 分别消耗预算。
- 当前循环上限是 `max_steps + 6` 个 LLM rounds。
- 达到预算抛出 `DeepAgentError`，上层写 `failed`。
- 相同工具与参数连续 5 次触发重复保护。

`code_block_v1`：

- `max_steps` 是代码执行次数。
- runtime safety loop 是 `max_steps * 2 + 10`。

### 2.5 当前配置漂移

- Default Agent：24。
- tool-runtime runner fallback：60。
- bootstrap fallback：80。
- 新建 Skill 前端模板：300。
- GitHub import fallback/cap：300。
- active templates：12、16、18、50、80 等。
- 后端只校验 `max_steps > 0`。

## 3. 目标与非目标

### 3.1 目标

- 复杂任务不再因为过小固定预算在正常推进时频繁失败。
- 每次运行都能说明预算来源、作用域、消耗和停止原因。
- tool runtime 与 code block 的限制对应真实运行语义。
- Task 管理不再挤占工作工具额度，但也不能无限调用。
- 预算边界不绕过权限、证据、输出、取消和子 Skill 限制。
- 预算耗尽时尽可能保留合约有效的已有结果。
- 新建、导入、bootstrap、seed、template 和编辑器最终使用同一个 resolver。
- 历史版本有确定兼容行为和可审计迁移路径。

### 3.2 非目标

- 不改变模型路由、temperature 或 max_tokens。
- 不重做 ECL、Required-check 或临床证据约束。
- 不给普通 Skill 新增 orchestration 权限。
- 不建设跨所有业务的通用计费平台。
- 不在 MVP 实现共享的分布式运行树 token bucket。
- 不在 shadow 数据之前冻结 profile 数值。
- 不自动迁移 `unknown_intent` 版本。

## 4. 预算作用域

### 4.1 Run frame

每个 `general_runs` 行是一个独立 run frame。以下字段只约束本 frame：

- `frame_total_tool_calls_hard`
- `work_tool_calls_hard`
- `task_ops_hard`
- `discovery_ops_hard`
- `child_skill_runs_hard`
- `llm_rounds_hard`
- `code_executions_hard`
- `frame_wall_time_seconds`

`300` 只对应 `frame_total_tool_calls_hard` 的平台绝对上限。

### 4.2 Run tree

Default Agent 的 `run_skill` 会创建独立 child `general_runs`。子运行内部消耗不会计入父 frame total。

MVP 明确采用以下边界，而不宣称“父 300 覆盖整棵树”：

- 只有 Default Agent 拥有 `run_skill`。
- Default Agent 不能调用自身。
- 普通 child Skill 不获得 orchestration tools，因此最大深度为 1。
- `child_skill_runs_hard` 默认 2，平台硬上限 3。
- 每个 child frame 仍受自身最大 300 约束。
- 理论平台最坏树级工具调用上界为：父 300 + 2 个默认 child × 300 = 900；若显式允许 3 个 child，则绝对上界为 1200。
- Default Agent 默认继续保持 child hard limit 2；不在本计划中提高到 3。

运行树 trace 必须记录：

- parent resolved budget。
- 每个 child 的 resolved profile 和 frame hard limits。
- `tree_frame_total_upper_bound`。
- child 实际 terminal status、tool usage 和 duration。

### 4.3 运行树时间约束

工具调用数在 MVP 中按 frame 管理，但 wall time 必须在父子间递减传递：

- 启动 child 前计算父 frame 剩余工作时间。
- child effective wall time 取 `min(child configured wall time, parent remaining wall time - cleanup reserve)`。
- 剩余时间不足以安全启动 child 时返回 `child_run_deadline_insufficient`，不得启动。
- child 完成后父重新计算剩余 deadline。

共享树级工具调用 ledger 作为后续可选项，只有树级成本数据证明 900 上界不可接受时再设计。

## 5. 目标预算契约

### 5.1 用户配置

用户侧默认只展示：

```json
{
  "execution_budget_profile": "quick | standard | extended | custom"
}
```

高级 custom 才展示具体额度。旧 `max_steps` 只读显示为 legacy，不继续作为新写入字段。

### 5.2 ResolvedExecutionBudget

建议新增：

- `backend/app/services/execution_budget.py`

```python
@dataclass(frozen=True)
class ResolvedExecutionBudget:
    profile: str
    source: str
    enforcement_mode: str
    frame_total_tool_calls_hard: int
    work_tool_calls_hard: int
    task_ops_hard: int
    discovery_ops_hard: int
    llm_rounds_hard: int
    finalization_rounds_reserved: int
    code_executions_hard: int
    child_skill_runs_hard: int
    frame_wall_time_seconds: int
    adaptive_extension_enabled: bool
    work_tool_calls_soft: int | None
    extension_chunk: int
```

`source`：

- `explicit_custom`
- `explicit_profile`
- `legacy_max_steps`
- `protocol_default`
- `caller_deadline_clamp`

`enforcement_mode`：

- `legacy_aggregate`
- `profile_fixed`
- `profile_adaptive`

### 5.3 平台绝对上限

以下值可以在 A1a 前冻结，因为它们是平台护栏，不是业务 profile 定标：

| 维度 | 平台硬上限 |
|---|---:|
| 单 frame 模型工具调用 | 300 |
| 单 frame LLM rounds | profile/custom 300；legacy aggregate 兼容例外 306 |
| 单 frame 代码执行 | 40 |
| Default Agent child runs | 2，平台结构 hard cap 保持 3 |
| 单 frame wall time | 3600s，但还要受 caller/job deadline clamp |
| finalization LLM reserve | 1 round |

`code_executions_hard=40` 仍需 A0/A1a 验证现有 code-block 使用分布，但任何情况下不恢复 300 次代码执行。

### 5.4 Profile 数值冻结规则

本版不再要求当前评审接受 48/96/180。A1a shadow 数据完成后，由 Calibration Gate 冻结 profile。

定标数据必须按 Skill family 和 BudgetClass 输出：

- `work_tool_calls`：P50/P75/P90/P95/P99/max。
- `task_ops`：P50/P90/P95/P99/max。
- `discovery_ops`、`child_skill_runs`。
- `llm_rounds`。
- `code_executions`。
- `runtime_internal_ops`，仅观测。
- `frame_total_tool_calls`。
- work/task/LLM 的联合分布，避免直接把单维上限相加。

建议定标原则，而不是预先写死结果：

- quick：覆盖目标轻任务 family 的 P90。
- standard：覆盖普通 tool-runtime family 的 P95。
- extended：覆盖已确认重型 family 的 P95，并参考全体 P99。
- 所有值按稳定步长向上取整，并受平台绝对上限 clamp。
- Default Agent 单独查看 parent frame 分布，但最终仍选择一个通用 profile，不维护专属魔法数字。

Calibration Gate 必须输出：

- 候选表和计算依据。
- 被每个候选档覆盖/截断的历史运行数。
- 至少一组 shadow 实际运行，而不是只依赖历史 trace 重分类。
- 评审结论：`接受 / 修改后接受 / 不接受`。

在 Gate 通过前，profile 数值不得进入 UI 默认、import 默认或 DB migration。

### 5.5 Custom 关系校验

```json
{
  "execution_budget_profile": "custom",
  "execution_budget": {
    "frame_total_tool_calls_hard": 240,
    "work_tool_calls_hard": 120,
    "task_ops_hard": 48,
    "discovery_ops_hard": 2,
    "llm_rounds_hard": 160,
    "code_executions_hard": 20,
    "child_skill_runs_hard": 2,
    "frame_wall_time_seconds": 900,
    "adaptive_extension_enabled": false
  }
}
```

校验：

- 所有值是正整数。
- 每个模型工具调用恰好进入一个子分类，同时进入 frame total。
- 每个子分类 hard limit 不大于 frame total。
- frame total 不大于 300。
- code executions 不大于 40。
- child hard limit 不大于 3；Default Agent 默认仍为 2。
- wall time 不大于 3600，且受 caller deadline 二次 clamp。
- `llm_rounds_hard` 不要求小于 frame total，因为一轮可能零个或多个 tool calls；但必须小于等于 300，避免无工具空转。
- adaptive=false 时，soft 和 extension 不生效。
- adaptive=true 时，`0 < work_soft < work_hard` 且 extension chunk 不超过二者差值。

## 6. Legacy 完整契约

### 6.1 Resolver 优先级

1. 合法 explicit custom。
2. 显式 profile。
3. 旧 `max_steps`。
4. 协议 default。
5. caller/job deadline clamp。
6. 平台绝对上限 clamp。

同时存在新 profile 和旧 `max_steps` 时，新 profile 生效，trace 写 `legacy_max_steps_ignored`。

### 6.2 Legacy enforcement matrix

#### tool_runtime_v1 + max_steps=N

- `enforcement_mode=legacy_aggregate`。
- `legacy_steps_hard=clamp(N, 1, 300)` 继续使用旧聚合计数语义。
- category counters 只做 shadow，不参与拒绝。
- `frame_total_tool_calls_hard=legacy_steps_hard` 仅作为新 trace 投影，不替代旧 enforcement counter。
- `work_tool_calls_hard=legacy_steps_hard`、`task_ops_hard=legacy_steps_hard` 用于结构完整性，但不独立 enforcement。
- `discovery_ops_hard` 继续使用现有 list-skills guard。
- `llm_rounds_hard=legacy_steps_hard+6`，保持旧循环边界。N=300 时得到 306，这是仅限 legacy compatibility 的例外；custom/profile 仍受 300 轮校验，且 legacy aggregate 仍最多接受 300 个工具调用。A3 引入 legacy finalization 时从这 306 轮内预留最后一轮，不额外扩成 307。
- `child_skill_runs_hard` 读取旧字段，缺失时为 2，仍受平台 hard cap 3。
- `adaptive_extension_enabled=false`、`work_soft=None`、`extension_chunk=0`。
- timeout 在 A1a/A1b legacy mode 继续使用旧优先级，不让 `timeout_seconds` 突然改变 sandbox 行为。

#### tool_runtime_v1 + null/malformed policy

- 使用旧 runner fallback `max_steps=60` 构造 legacy aggregate。
- 写 `legacy_policy_missing` 或 `legacy_policy_invalid` warning。
- 不因为 malformed JSON 进入 custom/profile。

#### code_block_v1 + max_steps=N

- A1a 只 shadow，不改变执行。
- A2 开始使用 `code_executions_hard=min(N, 40)`。
- `llm_rounds_hard` 与 code execution 分离，不再由 `N * 2 + 10` 无界放大。
- N>40 写 `legacy_code_execution_clamped`。

#### deep_agent code_block_v1 + null/malformed policy

- 旧 fallback N=60。
- A2 clamp 到 code executions 40。
- 当前 2 个已发布相关版本必须进入迁移报告。

#### runtime_mode=default/workflow

- 不进入本次 deep-agent budget resolver。
- 即使 agent_policy JSON 中有 max_steps，也不能误算为 code-block runtime 风险。

### 6.3 Legacy 回归标准

A1a、A1b 和 A2 都必须有 legacy fixture：

- flag 关闭时调用旧读取链。
- tool-runtime legacy fixture 的已接受 tool call 序列、terminal status、artifact 集合与改造前一致。
- batch 截断 warning 和取消行为保持一致。
- category shadow 计数不能改变执行顺序。
- code-block >40 是唯一明确允许的安全性 breaking change，并必须告警。

## 7. 工具分类与计数

### 7.1 复用 Realm

`ToolSpec` 已有显式 `Realm`。预算分类优先从 Realm 派生：

| Realm/工具 | Budget class |
|---|---|
| `RUN_STATE` | `TASK` |
| `HOST_ORCHESTRATION/list_skills` | `DISCOVERY` |
| `HOST_ORCHESTRATION/run_skill` | `CHILD_SKILL` |
| 其他模型可调用工具 | `WORK` |

如未来出现 Realm 无法准确映射的例外，才在 `ToolSpec` 增加可选 `budget_class_override`。不要求每个 ToolSpec 重复声明一遍分类。

每个获准执行的模型 tool call：

- 增加一次 `frame_total_tool_calls`。
- 恰好增加一个分类计数。
- `run_skill` 不再同时双算 work 和 child；它计入 CHILD_SKILL + frame total，子运行工作量进入自己的 frame。

未获准执行的调用不增加 usage counter，只增加 `denied_tool_calls`，并按 §7.4 返回 typed stub。这样 hard limit 表示真实获准执行的副作用/读取次数，不会被一个超大模型 batch 自身突破。

### 7.2 Internal ops

Prewarm、finalizer、artifact rescue、schema check 等：

- 不进入 profile 的模型工具调用额度。
- 增加 `runtime_internal_ops` 观测计数。
- 进入 trace 和 wall time。
- 必须受 finalization deadline、输出契约和安全检查约束。
- 不能通过 internal ops 再启动新的模型工具循环。

Legacy aggregate mode 为复现旧行为，可以继续保留旧 finalizer 对 legacy counter 的特殊影响；profile mode 不继承该混合语义。

### 7.3 LLM rounds

- 每次调用 `_call_llm_with_tools` 前预留一轮。
- 最后 1 轮保留给 no-tools finalization。
- 普通工具循环不得消耗 finalization reserve。
- no-tools finalization 使用 `_call_llm_with_tools(messages, tools=[])`，使请求 payload 不包含 `tools/tool_choice`。

### 7.4 Batch 预算拒绝契约

模型返回 batch tool calls 时：

1. 按原始顺序解析每个 tool call 的 class。
2. 对每个调用执行预算预留。
3. assistant message 保留模型返回的全部 tool calls。
4. 获准调用正常执行并追加 tool result。
5. 未获准调用追加 typed stub result，保证每个 tool_call_id 都有对应结果。

Stub payload：

```json
{
  "ok": false,
  "code": "execution_budget_denied",
  "budget_class": "work",
  "reason": "frame_total_hard_limit",
  "retryable": false
}
```

要求：

- 不执行被拒绝工具的任何副作用。
- total 或 LLM hard limit 到达后直接进入 finalization。
- 只有某个子分类额度耗尽而其他工作仍允许时，模型最多获得一轮调整机会；这里“一轮”严格指一次 `_call_llm_with_tools` 请求与响应往返，不得无限改换分类规避限制。
- trace 保留旧 `tool_runtime_tool_call_batch_truncated` 的兼容投影，同时增加结构化 denied count。

## 8. 固定预算 MVP

第一可交付版本不启用自动续批：

- `enforcement_mode=profile_fixed`。
- 运行开始即获得 profile 的完整 hard limits。
- Task 不消耗 work hard limit，但受 task + frame total 限制。
- Discovery 和 child 各有独立限制。
- 达到任何不可恢复的 hard limit 后进入 finalization。

这样先解决四个已证实根因：

1. 过小、漂移的默认值。
2. Task 挤占工作工具额度。
3. code-block 300/610 风险。
4. 预算耗尽丢失部分结果。

自适应续批不阻塞这四项交付。

## 9. 自适应续批 fast-follow

### 9.1 启用门槛

- `EXECUTION_BUDGET_ADAPTIVE_EXTENSION_ENABLED=false` 为默认。
- 先做 shadow decision，不真正改变 granted budget。
- Shadow 至少覆盖 Default Agent、普通文件 Skill、PPT/表格和一个临床强契约 Skill。
- 只有 false-positive/false-negative review 通过后才对 allowlist 开启。

### 9.2 初始判定参数

以下是 shadow candidate，必须在 Adaptive Gate 冻结：

- 滑动窗口：最近 12 个模型 tool calls。
- error ratio 必须 `< 0.5`。
- 归一化重复签名比例必须 `< 0.4`。
- 允许续批需满足：至少 1 个 strong progress，或至少 2 个不同来源的 weak progress。

Strong progress：

- 新增一个非空、通过基础文件校验的 `/output` artifact。
- required output contract 缺口数量下降。
- child Skill 成功并返回新 artifact/结构化结果。

Weak progress：

- 获得此前未见过 result digest 的成功 WORK tool result。
- 成功读取此前未读取的数据范围或文件，并产生新的可用结果 digest。
- 成功命令产生新的结构化结果，而不是仅重复 stdout。

不得单独构成进展：

- `task_create/task_update` 或 task completed。
- 文件覆盖、size/hash 变化，但没有新增有效输出或契约进展。
- 模型自然语言声称“有进展”。
- 重复搜索、重复读取、重复命令。

“有效分析但暂无 artifact”通过两个不同的 novel successful WORK results 获得 weak-progress 资格，不依赖 task 自报。

### 9.3 续批

- work granted 从 shadow 校准后的 soft value 开始。
- 每次只增加固定 `extension_chunk`。
- 不超过 work hard、frame total、LLM rounds 或 wall deadline。
- Task/discovery/child/frame total/wall time 不可续批。
- 每次 decision 写 reason code 和窗口统计，不记录敏感参数正文。

## 10. 预算耗尽与终态

### 10.1 Completion kind

第一版不新增 `general_runs.status=partial_success`，保持现有终态：

- `success`
- `failed`
- `cancelled`

新增 trace/event 契约：

- `complete`
- `budget_exhausted_with_result`
- `budget_exhausted_without_result`

Warnings 使用稳定 code：

- `execution_budget_exhausted`

### 10.2 Finalization

预算耗尽后：

1. 停止接收新的工具调用。
2. 给被拒 tool calls 补 typed stub result。
3. 收集已有 `/output` artifact。
4. 执行现有 rescue/finalizer，但不得再开工具循环。
5. 用预留的 no-tools LLM round 生成诚实摘要。
6. 校验 required artifact、ECL、Required-check 和证据约束。

终态：

- 有可用输出且所有必须契约通过：`status=success` + `completion_kind=budget_exhausted_with_result`。
- 没有可用输出：`status=failed` + `error_stage=execution_budget`。
- 必须契约失败：沿用对应 failed/blocked 语义，不因存在部分文件变成 success。
- 用户取消优先于 budget exhaustion。

### 10.3 指标口径

任何报表不得只用 `status=success` 表示完整成功。

固定指标：

- `complete_success_rate`：`status=success AND completion_kind=complete` / 非 cancelled terminal runs。
- `usable_result_rate`：`complete OR budget_exhausted_with_result` / 非 cancelled terminal runs。
- `budget_exhaustion_rate`：所有 `execution_budget_exhausted` / 非 cancelled terminal runs。
- `budget_partial_rate`：`budget_exhausted_with_result` / 非 cancelled terminal runs。
- `budget_failure_rate`：`budget_exhausted_without_result` / 非 cancelled terminal runs。

`completion_kind` 同时进入：

- trace JSON。
- terminal event payload。
- `warnings_json` 的稳定 code，方便 SQL 过滤。

Chat 主区显示“已返回当前结果，执行预算已用尽”，不显示普通 complete，也不能显示 running。

## 11. Deadline 与 timeout 层级

### 11.1 单一 effective deadline

每个 frame 在开始时计算 monotonic effective deadline：

```text
effective_frame_deadline = min(
  configured_frame_wall_time,
  caller_remaining_deadline - cleanup_grace,
  worker_job_remaining_deadline - cleanup_grace
)
```

建议初始 `cleanup_grace=60s`，与当前 Chat timeout 常见的 `+60s` 缓冲对齐；该值在 A1a 观测后冻结。

### 11.2 层级关系

必须满足：

```text
worker/job hard timeout
  > caller future timeout
    > frame work deadline
      >= single command timeout
```

- Scheduled worker 当前 `job_timeout=1800s`，因此 scheduled task 的 effective frame wall time 必须不超过 `1800-cleanup_grace`，即使 custom 配了 3600。
- Scheduled task 当前通过 `timeout_override` 注入任务 timeout；迁移后应转换为 caller deadline，而不是继续作为隐藏 sandbox 特例。
- Chat future 从同一个 resolved deadline 派生，外层必须给 finalization/cleanup 留时间。
- `execute_command` 保留现有 30 秒硬帽，新 timeout 取 `min(30s, requested timeout, frame remaining work time)`。
- Child effective wall time不超过 parent remaining deadline。
- LLM HTTP timeout 也不能超过 frame remaining deadline。

### 11.3 Heartbeat 与 janitor

- Heartbeat 继续每 15 秒更新 `last_heartbeat_at`。
- 正常预算/timeout 收尾必须早于 stale recovery。
- Chat pinned stale recovery 阈值应基于 resolved deadline + cleanup grace，而不是只看全局 llm/sandbox timeout。
- Startup janitor 的 2 小时回收是 crash recovery，不是正常 wall-time enforcement。
- Janitor 强制回收不能伪装成 budget exhaustion，也不保证 artifact rescue；写独立 `error_stage=startup_recovery/chat_session_recovery`。
- 若 frame work deadline 到达，应主动进入 finalization，而不是等待 watchdog/janitor。

## 12. 来源判定与迁移

### 12.1 当前事实

当前并非所有 published versions 都是不可变快照：

- `ensure_default_agent_chat_skill(...)` 使用固定 `DEFAULT_AGENT_VERSION_ID`，`ON CONFLICT DO UPDATE` 会原地更新 `agent_policy_json` 等字段。
- `bootstrap.py` 中部分 seed 也会更新已有固定版本 ID，并重新标记 published。

因此迁移必须区分 managed mutable substrate 与用户版本。

### 12.2 来源分类规则

A0 输出逐版本 source audit，使用真实字段组合，不依赖单一猜测：

1. `platform_default_agent`
   - 固定 Default Agent skill/version ID。
   - `runtime_adapter=DEFAULT_AGENT_RUNTIME_ADAPTER`。
   - `source_ref=platform_default_agent_chat`。

2. `repo_managed_seed`
   - `source_type/authoring_source/source_ref/package_id` 命中 repo seed manifest。
   - 版本内容 digest 与 seed/template manifest 对得上。

3. `external_import`
   - 有 `origin_listing_id/source_ref/bundle_root_path` 等导入证据。

4. `user_owned`
   - owner 非 system，且不命中任何 managed/import marker。

5. `unknown_intent`
   - 判据冲突、缺字段或不能证明来源。

每条记录输出 evidence fields 和 classification reason，供人工 review。

### 12.3 迁移策略

- Default Agent：允许 managed upsert 更新固定 substrate，但必须生成 before/after receipt；这是显式例外，不宣称它是不可变审计快照。
- Repo seed：遵循其现有 managed semantics，但每次变更必须有 seed digest 和 receipt。
- External import：创建新版本或走 refresh 契约，不直接把未知 300 当 extended。
- User-owned published version：不原地更新；由 owner/admin 创建新版本。
- Unknown intent：保持 legacy enforcement，不迁移，进入人工待办列表。
- 两个 deep-agent null-policy published 版本：进入人工 migration report，迁移前按 protocol default 运行。

### 12.4 迁移回滚

- Feature flag 只能回滚 resolver/enforcement，不能自动撤销已写入版本的 policy。
- 迁移是单独的 apply gate，不与代码 flag 混为一体。
- 每次 apply 前生成 before JSON，apply 后生成 after JSON，并提供反向 patch SQL/脚本。
- 不删除历史 receipt。

## 13. UI 与作者体验

### 13.1 编辑器

- `AgentPolicyEditor.tsx` 的“最大步骤数”和 placeholder=20 一并移除/替换。
- `skillOverview.ts` 的“最大执行步骤”替换为“执行预算”。
- 新建模板不再写 `max_steps=300`。
- Profile 使用 select 或 segmented control。
- Custom 才展开协议适用的高级字段。
- Legacy 版本显示“兼容模式：max_steps=N”，提供显式迁移入口，不静默保存为新 profile。

### 13.2 概览与运行过程

- 普通用户只看 quick/standard/extended。
- owner/admin 可查看 resolved source、frame scope 和 child tree upper bound。
- Budget extension 只显示在执行过程，不在 Chat 主回复区反复提示。
- `budget_exhausted_with_result` 保留 artifact open/download/save。

## 14. 实施批次与 Gates

每批独立提交、独立 review。未通过 gate 不得进入下一批。

### Phase A0：静态 baseline 与来源审计

工作：

- 新增只读 baseline 脚本。
- 输出当前状态、失败分布、协议/policy/null 分布。
- 基于历史 trace 做 best-effort tool-name 重分类，并标注 classification quality/unknown bucket。
- 输出 58 个非空 policy 版本、2 个相关 null-policy 版本的来源判据清单。
- 核验所有 managed bootstrap 的 insert/update semantics。
- 输出 `tasks/runtime-execution-budget-baseline-YYYY-MM-DD.{json,md}`。

Exit gate：

- baseline 可重复生成。
- 混合 trace 不再被当成 work-only 数据。
- unknown classification 显式保留。
- 不修改数据库。

### Phase A1a：Shadow instrumentation，零 enforcement 变化

工作：

- 实现 resolver，但 runner 继续使用旧 `max_steps` 读取链。
- 增加 Realm 派生的 shadow counters。
- 记录 work/task/discovery/child/LLM/internal/frame total。
- 记录 profile 定标和 adaptive 判定所需的原始信号，不在数值冻结前生成具有效力的 profile decision。
- 新 policy 校验只 warning，不拒绝保存/运行。
- Adaptive extension 不执行；A1a 只采集后续 shadow decision 所需的窗口数据。

Exit gate：

- 同一 fixture 开关 shadow 后，tool-call 序列、结果、artifact、status 一致。
- Shadow trace 能和旧 aggregate counter 对账。
- 没有新增 budget-denied 结果。

### Calibration Gate C1：冻结 profile 与 adaptive 参数候选

输入：

- A0 历史重分类。
- A1a 真实 shadow runs。
- 按 Skill family 的分类分位数。

输出：

- quick/standard/extended 固定值。
- Default Agent profile 选择。
- code execution 默认值与 40 hard cap 复核。
- Adaptive 参数只作为下一阶段 shadow candidate。

Gate 结论必须人工 review 后写入 `tasks/`。

### Phase A1b：Resolver enforcement 接线

工作：

- `EXECUTION_BUDGET_PROFILES_ENABLED` 后接入新 resolver。
- 新 profile/custom 使用 resolved budget。
- Legacy 继续走 legacy aggregate enforcement。
- 新写入非法 profile/custom 开始拒绝；既有非法/legacy 只 warning。
- flag 关闭时调用旧读取链，不只是在新 resolver 中模拟旧值。

Exit gate：

- flag off 与改造前行为一致。
- flag on 的 profile fixture 使用 C1 值。
- legacy/null/malformed matrix 全覆盖。

### Phase A2：固定多维预算与 code-block 分离

工作：

- Profile mode 开启 frame/work/task/discovery/child/LLM 固定 hard limits。
- 实现 batch reserve + typed stub result。
- legacy tool-runtime 保持 aggregate enforcement。
- code-block 改用独立 code execution hard limit，legacy >40 clamp。
- 删除 profile mode 对 `max_steps + 6` 和 `max_steps * 2 + 10` 的隐式依赖。

Exit gate：

- 每个 tool_call_id 都有结果。
- Task 不消耗 work，但消耗 task + frame total。
- Child 计入 child + frame total，不双算 work。
- 所有 hard limits 不可突破。
- 旧 tool-runtime fixture 无回归。
- code-block 无路径执行超过 40 次代码。

### Phase A3：Finalization、completion metrics 与 timeout

工作：

- Typed budget exhaustion error。
- no-tools finalization reserve。
- artifact collection/rescue/contract recheck。
- completion_kind + warnings + event payload。
- Deadline hierarchy、caller clamp、child remaining deadline、command remaining time。
- Heartbeat/stale recovery 与主动收尾对齐。
- Chat 投影和分段指标。

Exit gate：

- 有合约有效结果时返回 partial completion，不丢 artifact。
- 无结果或契约失败时不会伪 success。
- complete success rate 与 usable result rate 可分别查询。
- Scheduled worker 1800s 外层不会被 3600s custom wall time突破。
- Watchdog/janitor 不与正常 finalization 竞态写错终态。

### Phase A4：配置源、UI 与 migration dry-run

工作：

- Default Agent、import、bootstrap、seed、template、新建 UI 写 profile。
- 两处中文步骤标签和 placeholder 一并清理。
- 生成 migration dry-run、source audit、before receipt。
- Unknown intent 保持 legacy。

Exit gate：

- 新写入点不再产生 `max_steps`。
- `rg max_steps` 只剩兼容读取、迁移、测试和历史文档。
- Dry-run 逐版本可解释，不修改 DB。

### Phase A5：自适应续批 shadow 与 allowlist fast-follow

工作：

- 运行 §9 的 shadow decision。
- 人工抽查 false positive/negative。
- Adaptive Gate 冻结窗口、阈值、soft 和 chunk。
- 只对 allowlist 开启。

Exit gate：

- Task/file rewrite 不能单独骗取续批。
- 无 artifact 的有效分析不会系统性误杀。
- 开启后成本和成功率改善有证据。
- 关闭 flag 立即回到 fixed profile。

### Phase A6：迁移 apply 与分组灰度

顺序：

1. Default Agent + 2 个低风险 tool-runtime Skill。
2. PPT/表格 artifact Skill。
3. 病历质控、PPI、医保等强契约 Skill。
4. code-block legacy 版本。

Unknown intent 不进入自动 apply。

Exit gate：

- `budget_failure_rate < 1%`，并同时报告 complete/usable rate。
- 没有权限、证据、输出契约绕过。
- profile 覆盖率符合 C1 定义。
- before/after/reverse receipt 完整。

## 15. 测试矩阵

### 15.1 Resolver/compatibility

- explicit custom/profile/legacy/default 优先级。
- null、malformed、同时含新旧字段。
- tool-runtime legacy 12/24/60/80/300。
- deep-agent code-block 12/60/300/null。
- runtime_mode default/workflow 不误入 resolver。
- flag off 调用旧链。

### 15.2 Tool runtime

- Realm 到 budget class 映射。
- 每次调用恰好一个 class + frame total。
- 多 tool-call batch 原子预留。
- denied calls typed stub 一一配对。
- Task、discovery、child 和 work 独立 hard limit。
- total hard limit 优先。
- finalization reserve 不被普通循环消耗。
- cancel 优先于 exhaustion。

### 15.3 Run tree

- Default Agent child hard limit 2。
- child 不能获得 orchestration tools。
- child wall time 被父剩余 deadline clamp。
- 剩余时间不足时不创建 child run。
- tree upper bound 和 child usage 写 trace。

### 15.4 Code block

- code executions 和 LLM rounds 分开。
- legacy 300 clamp 40 并 warning。
- safety loop 不再按 610 放大。
- offload、flush、cleanup 在边界仍执行。

### 15.5 Finalization/status

- complete success。
- budget exhausted with result。
- budget exhausted without result。
- required artifact/ECL/Required-check failure。
- heartbeat、caller timeout、startup janitor race。
- 历史 Chat 不显示假 running。

### 15.6 Adaptive

- task completion alone denied。
- file overwrite alone denied。
- novel successful work results qualify。
- error/repetition threshold。
- strong/weak progress组合。
- flag off 回到 fixed behavior。

## 16. 可观测性与告警

Trace budget snapshot：

- configured/resolved/source/enforcement mode。
- frame/work/task/discovery/child/LLM/code/internal usage。
- deadline clamps。
- denied calls 与 reason。
- child tree upper bound 和实际消耗。
- completion kind。
- adaptive shadow/real decisions。

首版告警：

- `budget_failure_rate > 1%`。
- 某 profile family 的 P95 连续超过 hard limit 的 80%。
- `budget_exhausted_with_result` 比例异常上升。
- `legacy_code_execution_clamped` 出现。
- stale recovery 仍发生在 configured deadline 之后。
- child tree 实际成本接近 theoretical upper bound。

告警阈值在 C1/A3 smoke 后冻结，不能只写事件不定义运营动作。

## 17. Feature flags 与回滚

- `EXECUTION_BUDGET_SHADOW_ENABLED`
- `EXECUTION_BUDGET_PROFILES_ENABLED`
- `EXECUTION_BUDGET_PARTIAL_COMPLETION_ENABLED`
- `EXECUTION_BUDGET_ADAPTIVE_EXTENSION_ENABLED`

回滚：

1. 关闭 adaptive，回到 fixed profile。
2. 关闭 partial completion，恢复旧 failure，但保留 trace。
3. 关闭 profiles，旧版本调用旧读取/enforcement 链。
4. Shadow 可继续保留，不影响执行。

不可通过 flag 回滚：

- 已执行的 version policy migration。
- code-block 300 次执行能力；安全 hard cap 不恢复。
- 已持久化 trace/events/receipts。

迁移回滚依赖 A4/A6 的 reverse receipt，而不是 feature flag。

## 18. Review Gate v2

进入实施前请确认：

1. 是否接受 `300` 只表示 run frame hard cap，不表示整棵运行树？
2. 是否接受运行树 MVP 使用“深度 1 + child 2 + child frame 300 + 父剩余 wall time”界定，而暂不实现共享 tool-call ledger？
3. 是否接受 profile 数值推迟到 A1a 后的 Calibration Gate，不在本计划当前版本冻结？
4. 是否接受 Realm 派生分类，run_skill 计 CHILD + frame total，不双算 WORK？
5. 是否接受 legacy tool-runtime 保持 aggregate enforcement，新 profile 才启用多维 enforcement？
6. 是否接受固定 hard-budget MVP 先上线，自适应续批默认关闭并作为 fast-follow？
7. 是否接受 success + completion_kind，但所有成功率必须拆为 complete/usable 两套口径？
8. 是否接受 Default Agent/seed 是 managed mutable 例外，用户版本和 unknown intent 不原地迁移？
9. 是否接受 code-block legacy >40 是明确 breaking safety clamp，不能通过 flag 恢复？
10. 是否接受 timeout 以 caller/job deadline 为外层，配置 3600 不保证每个调用场景都能获得 3600？

## 19. 实施顺序硬约束

最终顺序：

```text
A0 static baseline/source audit
-> A1a shadow instrumentation
-> Calibration Gate C1
-> A1b resolver enforcement
-> A2 fixed multidimensional budget/code-block split
-> A3 finalization/deadline/metrics
-> A4 config/UI/migration dry-run
-> A5 adaptive fast-follow
-> A6 migration apply/gray rollout
```

不得跳过：

- 不再用混合 `trace.steps` P95 直接定 work profile。
- 不把 frame 300 描述成运行树 300。
- 不在 legacy 多维契约缺失时进入 A2。
- 不在 batch stub-result 契约缺失时改预留逻辑。
- 不在 caller/job/watchdog deadline 未对齐时声称 timeout 已统一。
- 不在没有 source audit 和 reverse receipt 时迁移数据库。
- 不用 adaptive extension 掩盖死循环、契约失败或证据不足。
