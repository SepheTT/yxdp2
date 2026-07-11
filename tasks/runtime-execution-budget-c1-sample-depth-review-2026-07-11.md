# Runtime Execution Budget C1 Sample-Depth Review

日期：2026-07-11
状态：`d1_evidence_ready_for_manual_review`
约束：本文件只提出 shadow 定标样本门槛，不冻结 profile，不授权 A1b。

## 1. 当前结论

2026-07-11 C1 receipt 已达到 family coverage：

| family | exact success | exact successful WORK | coverage gate |
|---|---:|---:|---|
| default_agent | 1 | 0 | covered |
| ordinary_tool_runtime | 2 | 1 | covered |
| artifact_heavy | 1 | 1 | covered |
| clinical_contract | 1 | 1 | covered |

新增 canary：

- `e44bf4ff-e37b-4472-9190-d2dcc6d4e5ab`：`pptx-generator2`，21 WORK、15 LLM rounds、1 个有效 PPTX artifact。
- `9df37c1a-6999-48da-97a3-041b6878d3a0`：`PPI-Single Agentic点评`，14 WORK、12 LLM rounds、1 个通过契约校验的 `result.json`。

该结果证明分类、持久化和真实 sandbox 链路可用，不足以证明 quick/standard/extended 的分位数。

## 2. 为什么不能现在冻结

当前统计实现使用 nearest-rank percentile。P95 的秩为 `ceil(0.95 * N)`：

- 当 `N < 20` 时，P95 等于样本最大值。
- 当 `N = 20` 时，P95 才首次落到第 19 个有序样本，而非最大值。

因此，每个 family 的 1 个 coverage 样本只能作为 canary。历史样本可用于选择 workload，但历史混合 trace 不能替代 exact shadow 分类数据。

## 3. 建议的两阶段门槛

### D1：方差侦察批

先达到以下最小深度，仅用于验证可重复性和估算成本，不生成 profile candidate：

| family | 计数口径 | D1 目标 | 当前 | 还需 |
|---|---|---:|---:|---:|
| default_agent | exact successful runs | 5 | 1 | 4 |
| ordinary_tool_runtime | exact successful WORK runs | 5 | 1 | 4 |
| artifact_heavy | exact successful WORK runs | 5 | 1 | 4 |
| clinical_contract | exact successful WORK runs | 5 | 1 | 4 |

D1 总计还需 16 个成功样本。所有失败、超时和中断尝试也必须保留在分母中，禁止只保留成功结果。

### D1 执行结果（2026-07-11）

- 18 个新增顶层 exact-successful 样本已达到 4/5/4/5；原有 coverage 与派生 child 另按 baseline 口径保留。
- 共保留 21 次顶层尝试：18 成功、3 失败；失败均来自医保申诉 terminal contract。第 4 次医保尝试在同一合成 SQLite 上通过明确要求三个 terminal artifacts 后成功，说明终态完成对提示词敏感。
- 原始 16 样本 batch 为 15/16；PPI V2 route 与医保 terminal-artifact run 均作为独立 supplement 保留。补样不覆盖、不删除前三次医保失败。
- Default Agent child 场景派生了 1 个 ordinary child run。它进入全量 runtime baseline，但不计入 16 个顶层 D1 目标。
- artifact 实体与格式校验、PPI 契约校验和聚合统计见 `tasks/runtime-execution-budget-d1-evidence-2026-07-11.{json,md}`。

D1 当前为 4/5/4/5 个新增成功顶层样本，且 Default 四场景、ordinary 检索/文件/Task+WORK、artifact PPTX/XLSX/第三格式、clinical PPI/病历质控/医保分层均已形成真实证据。当前仅进入人工评审，不自动授权 D2；`profile_values_frozen=false`、`proceed_to_a1b=false` 保持不变。

### D2：分位数定标批

D2 前置修订：不得直接复用 D1 报告中基于 `sample_id` / `skill_name` 子串的分层展示判定作为自动 gate。D2 manifest 必须为每个样本声明稳定枚举 `workload_shape`，clinical 样本另声明 `contract_type`；runner/report 必须用实际 `task_ops`、`discovery_ops`、`child_skill_calls`、WORK counters、artifact 格式和 terminal contract trace 交叉验证声明。字符串只允许作为展示标签。该修订不改变 D1 evidence 或本轮提交结论。

D1 通过后，再将每个 profile/family 的有效样本扩展到：

| family | 计数口径 | D2 最低目标 | 当前 | 还需 |
|---|---|---:|---:|---:|
| default_agent | exact successful runs | 20 | 1 | 19 |
| ordinary_tool_runtime | exact successful WORK runs | 20 | 1 | 19 |
| artifact_heavy | exact successful WORK runs | 20 | 1 | 19 |
| clinical_contract | exact successful WORK runs | 20 | 1 | 19 |

`20/family` 是 nearest-rank P95 的数学下限，不是充分性保证。对同一 family 按完成时间排序的 exact-successful 定标样本集，达到 20 个样本后每新增 5 个样本复算一次；定义 `relative_change = abs(P95_N - P95_{N-5}) / P95_{N-5}`。当 `P95_{N-5}=0` 且 `P95_N>0` 时按无限变化处理，两者均为 0 时变化为 0。若 `relative_change > 0.15`，该 family 再追加 10 个样本后复审。首批从 coverage 样本扩展到 20 个样本只建立比较基线，不适用该早停判据。

## 4. 分层要求

- 每个非 Default Agent family 至少覆盖 3 个不同 Skill 或明确不同的 workload shape。
- artifact-heavy 至少覆盖 PPTX、XLSX 和另一类文件 artifact；轻/中/重 workload 建议按 8/8/4 分布。
- clinical-contract 至少覆盖 PPI、病历质控和医保/处方类契约中的 3 种；只使用脱敏或合成输入。
- ordinary_tool_runtime 同时覆盖检索型、文件处理型和 Task/Discovery 混合型调用。
- Default Agent 覆盖短问答、多步 Task、文件上下文和 child-skill 候选场景；child 调用仍受现有 hard cap 约束。

## 5. 单样本验收

- `status=success`，同时保留失败尝试用于 failure/truncation rate。
- `source=runtime_shadow_exact`，`mode=observe_only`，`enforcement_changed=false`。
- 非 Default Agent 定标样本必须 `work_tool_calls > 0`。
- `unknown_tool_calls=0`；若非零，先修分类再纳入分位数。
- artifact-heavy 的输出文件必须真实存在并通过格式校验。
- clinical-contract 的结构化结果必须通过对应契约与证据校验。
- shadow 开关不得改变 tool-call 序列、terminal status、artifact 集合或 legacy enforcement。

## 6. 决策边界

D1 完成后只评审采样设计和成本。D2 及稳定性条件满足后，才允许在独立 C1 人工决议中填写 profile candidate。只有该决议明确设置：

- `profile_values_frozen=true`
- `proceed_to_a1b=true`

才能创建 A1b enforcement 分支。在此之前，`EXECUTION_BUDGET_PROFILES_ENABLED` 必须保持关闭。
