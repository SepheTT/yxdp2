# Harness 改造 · 蓝图 v4（设计往大设计、实现往小实现）

> v3 经 Codex round-3 评审（两 P0 + 五 P1，全部读代码复核、全部成立）。v4 落进**结构性决定**；实现级细节（golden 用例、ToolFactory 接口、B1b 权威字段）留给 B0/B1a 实现计划。
> 基线 **main @ `205917cc`**。标 **[已核实]** 对该基线有效（ECL 模块行号除外）。
> 前序：v1/v2/v3 同目录保留供 diff。

---

## 0. v3 → v4 变化（吸收 Codex round-3）

| Codex round-3 | v3 的错 | v4 的改 |
|---|---|---|
| **P0-1** run_script 是宿主执行面 | v3 写"默认=4 工具" | **错。默认有 5 个**，第 5 个 `run_script` 用 `subprocess.run` 宿主直跑（[已核实 general_task_service.py:2783/2835/2861]，无沙箱）。→ ToolRegistry 加 **realm=host_db/host_process/sandbox**；`host_process` 对 tool_runtime **默认禁用**；`run_script` 在 B0/B1 **显式 deny**。 |
| **P0-2** B1 依赖 manifest 声明但 authority 被推迟 | v3 让 B1 证明"声明才出现" | import 只稳定写 agent_policy（[已核实 local_skill_package_service.py:456]），无权威工具声明字段。→ **拆 B1a/B1b**：B1a 不需 authority；"声明才出现"挪到 **B1b**，配最小权威源。 |
| **P1-1** 注册表不能静态 | v3 `name→{schema,handler}` | 默认工具 schema/handler 按 run 动态生成（表名/scope/trace）。→ 改 **ToolSpec + ToolFactory(context) → RuntimeToolSet**。 |
| **P1-2** snapshot 不足证等价 | v3 只 snapshot prompt/schema | write_file/execute_command 多特例（yibao/direct report/result 预校验/warnings/trace）。→ 加 **dispatch 级 golden 测试**。 |
| **P1-3** context 字段无来源 | v3 列 role/phi/deadline 等 | general_runs 无 role/is_department_head/phi（[已核实 database_pg.py:1646/1664]，仅 caller_is_admin/department_id/cancel_requested_at）。→ B0 标这些 **optional/unsupported**，每工具声明真实 required_context。 |
| **P1-4** "零新工具"与"接默认工具"矛盾 | v3 B1 既说零新工具又接 KB 工具 | → 拆 **B1a（四沙箱工具等价，纯骨架）/ B1b（opt-in 一个只读 host 工具）**。 |
| **P1-5** ECL 指标不该进第一刀 | v3 验收含"PPI ECL 指标不退化" | 第一刀不动 ECL。→ 改"**PPI Agentic v2 flag-off 行为回归**"，ECL 指标留增量。 |

---

## 1. 诊断（已核实，沿用）

ECL = 输出端事后闸门，非 harness。根因 = **两条运行时割裂**：默认模式（`_build_skill_runtime_tools`，[已核实 general_task_service.py:2517]）有 **5 个工具**（query_data_table / search_skill_kb / read_reference_file / read_uploaded_file + **run_script**）、字典分发；高能力 **tool_runtime_v1**（[已核实 deep_agent_tool_runtime_service.py:1591]）只有 4 沙箱工具、if/elif、无 user/role/case。病历 case 数据工具两边都无。

→ harness = 让高能力路径**安全地**接平台工具与上下文（"安全"= 别把宿主执行面接进来）。

---

## 2. 北极星：主干 vs 其上质量层

```
质量/证据治理层（后续增量）：EvidenceToken · 必查地基 · ECL 退场
─────────────────────────────────────────
★ harness 主干（第一刀 B0/B1a）：RunToolContext + ToolRegistry + 四沙箱工具走注册表 ★
```

先证明主干站起来，再谈证据治理。第一刀只碰主干，且**不接任何宿主执行面**。

---

## 3. 现有运行时边界图（已核实）

| 能力面 | 现状 | [已核实]锚点 |
|---|---|---|
| 默认工具（**5 个**） | query_data_table/search_skill_kb/read_reference_file/read_uploaded_file + **run_script(宿主 subprocess)** | general_task_service.py:2517 / 2783 / 2861 |
| 默认分发 | name→handler 字典，schema/handler **按 run 动态生成** | general_task_service.py:3448 / 2554 |
| tool_runtime_v1 | 仅 4 沙箱工具 / if-elif / 无 context / 提示词写死 | deep_agent_tool_runtime_service.py:1134 / 2005 / 1591 / 1092 |
| write/execute 特例 | yibao/direct report/result 预校验/warnings/trace | deep_agent_tool_runtime_service.py:2037 / 2049 / 2069 |
| 病历 case 数据 | 平台函数有，未接成工具 | case_processing_inspector_service.py:1195 |
| import 持久化 | 只稳定写 agent_policy/execution_protocol；**无权威工具声明字段** | local_skill_package_service.py:456 / 481 |
| general_runs 列 | caller_is_admin/department_id/cancel_requested_at；**无 role/phi** | database_pg.py:1646 / 1664 |

---

## 4. 完整接口蓝图（设计往大）

### 4.1 `RunToolContext`【B0】
- 身份：`user_id` / `is_admin`（来自 general_runs.caller_is_admin）/ `department`（department_id）
- **optional/unsupported（B0 不假装有）**：`role` / `is_department_head` / `phi_boundary` / `deadline` / `token_budget`（`cancellation` 可接 cancel_requested_at）
- 对象：`case_id` / `review_run_id`（**留位，B0 不接 case 工具**）
- 范围：`kb_scope` / `data_scope` / `rule_scope`（复用 skill_run_context）
- 审计：`audit_source_context`
- 来源还原：从 general_runs 行 + options_json + user_id + department **组装**；缺的字段标 unsupported，别让未来 case 工具误以为权限已具备。

### 4.2 `ToolRegistry` → `ToolSpec` + `ToolFactory(context)` + `RuntimeToolSet`【B0】
- **不是静态表**（P1-1）：`ToolSpec` 描述静态元数据；`ToolFactory(RunToolContext)` 按当次上下文**生成** `RuntimeToolSet{schemas, executors, trace_collectors}`（表名/scope/runtime files/trace side-channel 都按 run 来）。
- `ToolSpec` 字段：`name`、**`realm`(host_db/host_process/sandbox)**、`access`(read/write)、`side_effect`、`mints_evidence`（B0 留字段、**不消费、不写 trace**）、`required_context`、`required_role`。
- **安全铁律**：`host_process`（=run_script 这类宿主执行）对 tool_runtime_v1 **默认禁用**；`run_script` 在第一刀显式 deny。
- 现实依据：默认路径已是 `executors[name]` 字典（动态生成），factory 化即可；tool_runtime_v1 的 if/elif 改为消费 RuntimeToolSet。

### 4.3 `EvidenceToken`【后续增量，只画边界】
先冻输出契约（禁 agent 写 quote/ref、平台凭 token 展开；现成先例 [已核实 deep_agent_tool_runtime_service.py:2056]）→ 再铸票 → 薄绑定校验 + 可选语义 verifier。

### 4.4 `coverage gate / 必查地基`【后续增量，只画边界】
查整条链（必查项→工具调用→返回证据→finding/insufficient），fixture 从一个 method package 的 formal_rules 编 3-5 条起步。

---

## 5. ★ 第一刀：B0 + B1a（真正最小，零风险）★

**目标**：证明高能力 runtime 能在统一注册表上跑现有四沙箱工具、行为等价。**零新工具、零 authority、零宿主执行面、零可观察行为变化。**

### B0 — 骨架
- 冻结 `RunToolContext`（§4.1，缺的字段标 unsupported）。
- 冻结 `ToolSpec/ToolFactory/RuntimeToolSet`（§4.2，含 realm + run_script deny）。

### B1a — 四沙箱工具走注册表（纯骨架）
- tool_runtime_v1 的 read_file/write_file/list_files/execute_command 改为经 ToolFactory→RuntimeToolSet 分发（替 if/elif）。
- **dispatch 级 golden 测试**证明行为等价：每个工具的成功 / 失败 / 特例（yibao/direct report/result 预校验）/ warnings / trace payload 全等价（P1-2）。
- `run_script` / 任何 `host_process` 工具：deny，不得进入。

### 明确不做（围栏）
- ❌ 不接任何 host 工具（含默认 KB/数据工具）—— 那是 B1b
- ❌ 不做 manifest authority / 工具声明源 —— B1a 不需要
- ❌ 不接 case 工具 / EvidenceToken / 必查地基 / ECL

### 验收
- 四工具 dispatch golden 测试绿（**无 LLM 单测**）；
- **现有 deep_agent skill 冒烟**：PPT / PPI-Agentic / 医保申诉，行为等价（命令 + mock/真实 LLM 边界在计划里写死）；
- **PPI Agentic v2 flag-off 行为回归**（不碰 ECL 指标，P1-5）；
- B0 接口单测绿。

---

## 6. 后续增量 backlog（只画不做）

| # | 增量 | 关键前置 |
|---|---|---|
| **B1b** | opt-in **一个只读 host 工具**（如 search_skill_kb）进 tool_runtime_v1 | 需**最小工具声明权威源**（skill_versions 专用列或 server-validated agent_policy.allowed_tools，覆盖 local/GitHub import + runtime load）；host_db realm 显式启用、DB 连接生命周期 |
| 2 | EvidenceToken | 先冻输出契约 |
| 3 | 病历 case 数据工具 | 依赖 case_id/RBAC/PHI；跨谱系真空白 |
| 4 | 必查地基 | fixture 起步 |
| 5 | manifest authority 全链路 | 摘要丢字段，重解析先例 [已核实 local_skill_package_service.py:481] |
| 6 | eval/regression 扩 context | 现 case schema 无运行上下文 [已核实 skill_eval_service.py:440] |
| 7 | ECL 退场 | 六门（含误杀率抽检 + 无 verifier 语义漏网被产品接受）；做时重核 evidence_convergence_service.py 行号 |

---

## 7. 第一刀迁移影响（行为等价）

| skill | 第一刀(B0/B1a)影响 | 证明 |
|---|---|---|
| PPT/通用 deep_agent | 四工具走注册表，等价 | dispatch golden + 冒烟 |
| PPI-Agentic v2 | 四工具走注册表，等价 | **flag-off 行为回归** |
| 医保申诉 | 四工具走注册表，finalize/特例不变 | 现有 40 测试 + 特例 golden |
| PPI-Single / 质控 0519/0603 | 第一刀不碰（非 tool_runtime_v1 主路或后续增量） | 回归冒烟 |
| 默认 general skill | 第一刀不碰（B1b 才动默认工具接入） | — |

---

## 8. 执行方式

设计往大、实现往小。每增量：一分支、Codex goal 一口气跑、最后一 PR，但**内部分层 + 每层硬测试门 + 遇红即停**。文档正式化前移入 main 的 tasks/（硬前置）。**写 B0/B1a 计划时整段读 `_build_skill_runtime_tools` + `_build_tool_schemas` + 完整分发**（堵死"数错工具面"的复发）。

---

## 9. 已知风险 / 最易返工点

- **R1**：把 run_script/host_process 误带进 tool_runtime → §4.2 realm + 显式 deny 防它。
- **R2**：静态 registry 做完发现默认工具必须按 run 动态生成 → §4.2 ToolFactory 防它。
- **R3**：B1 依赖 manifest 声明但无权威链 → 拆出 B1b、B1a 不依赖防它。
- **R4**：只测 prompt/schema，实际 payload/warnings/trace 漂移 → dispatch golden 防它。
- **R5**：第一刀又把 ECL/证据治理拉回来 → §5 围栏 + 删 ECL 验收防它。
- **R6**：B0 接口漏字段致后续返工 → 四接口一次画全缓解，仍是主要残留风险。

---

## 10. 给 Codex（如再评）重点看

1. §5 B0/B1a 围栏够不够严？run_script/host 执行面排除干净没？
2. §4.2 ToolFactory(context)→RuntimeToolSet 与现有动态 executors 接得上吗？
3. realm 模型（host_db/host_process/sandbox）够不够覆盖现有工具的安全分层？

---

## 附：代码锚点（基线 main @ `205917cc`，B0/B1a 相关均与 main 零差异）

| 主张 | [已核实]锚点 |
|---|---|
| 默认 5 工具含 run_script 宿主 subprocess | general_task_service.py:2517 / 2783 / 2835 / 2861 |
| 默认分发动态字典 | general_task_service.py:3448 / 2554 |
| tool_runtime_v1 仅 4 工具/if-elif/无 context/写死提示词 | deep_agent_tool_runtime_service.py:1134 / 2005 / 1591 / 1092 |
| write/execute 特例 | deep_agent_tool_runtime_service.py:2037 / 2049 / 2069 |
| 输出契约先例（agent 写 /work、平台组装 /output） | deep_agent_tool_runtime_service.py:2056 |
| import 无权威工具声明字段 | local_skill_package_service.py:456 / 481 |
| general_runs 无 role/phi | database_pg.py:1646 / 1664 |
| eval case 无运行上下文 | skill_eval_service.py:440 |
