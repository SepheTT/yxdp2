# Harness B7 Checkpoint: B0-B6-min 状态复盘与下一步决策

日期: 2026-06-19  
状态: checkpoint / decision brief, not an implementation plan  
当前基线: `main` at `6858285e merge: harness case context pack [skip ci]`
修订: v2 corrected the authoring-premise error found in adversarial review; `tool_runtime_tools: [...]` already exists as simple package authoring.

## 1. 这个 checkpoint 要回答什么

前面几轮最大的教训是: 不能把输出端校验误叫成 harness。

本 checkpoint 只回答三件事:

1. B0-B6-min 到底是不是在往真正 harness 主线走。
2. 当前能力能安全扩展到什么程度, 还有哪些不能宣称已经解决。
3. 下一包应该先做什么, 才不会把真正的 skill 成功路径问题误缩成工具声明改名。

## 2. 当前已落地的 harness 主干

### 2.1 Tool runtime seam

已落地:

- `RunToolContext`: 单次 run 的平台上下文载体, 包含 `run_id/user_id/is_admin/department_id/kb_scope/case_context_snapshot` 等字段。
- `ToolRegistry`: server-owned 工具注册表, 每个工具带 `realm/access/side_effect/mints_evidence/required_context/required_role`。
- `tool_runtime_v1`: deep agent 使用统一 tool set 进入工具循环。

关键性质:

- 工具不是 agent 自己发明的。
- realm/access 不是 skill manifest 直接决定的, 而是服务端代码决定。
- 未知工具返回安全 payload 或 fail-closed, 不把 Python 异常暴露成可利用的任意执行面。

### 2.2 Host KB tool

已落地:

- `search_skill_kb`
- realm: `HOST_DB`
- access: `read`
- 权威声明源: `skill_versions.tool_runtime_tools_json`
- 只在 `runtime_mode=deep_agent` 且 `execution_protocol=tool_runtime_v1` 下有效。

关键性质:

- skill 只能声明工具名。
- realm/access/handler 由服务端固定。
- 没有开放 HOST_PROCESS / write / arbitrary host tool。
- `tool_runtime_tools_json` 是隐藏字段, 不进入普通 skill snapshot。

### 2.3 Evidence token contract

已落地:

- `search_skill_kb` 在 evidence-token flag ON 时铸造 token。
- agent 最终 evidence 只能引用 `evidence_token_id`。
- 平台 finalizer 凭 ledger 展开 quote/doc/page 等来源字段。
- 手写 quote/source 字段会 fail-closed。

边界:

- 这是结构来源约束, 不是语义判断。
- 它解决的是“quote/ref 是否平台铸造”, 不解决“这条证据是否真的支持这个结论”。
- 只覆盖 `/output/result.json` 中名为 `evidence` 的数组。

### 2.4 Synthetic case context tool

已落地:

- `read_case_context`
- realm: `HOST_CONTEXT`
- access: `read`
- source 只接受 `synthetic_eval`
- 不查 DB, 不读真实 case, 不接受 agent 提供 case_id。

关键性质:

- 这是 runtime context 工具, 不是 case evidence。
- 返回给 agent 的 context 可用于 reasoning/conclusion, 但 prompt 明确不应写入 `evidence[]`。
- 持久化 trace 对 `read_case_context` 使用 redacted preview, 不落 context 值。
- `case_context_snapshot` 只能走 dedicated in-memory param, 不能经 `options_override/options_json/inputs_snapshot_json` 偷渡。

## 3. 方向判断: 现在有没有偏离 harness

判定: B0-B6-min 当前方向是 harness 主线, 没有继续 ECL 化。

理由:

- 主改动都在工具注册、runtime context、工具授权、工具 trace、eval synthetic context 接线上。
- 没有让 `read_case_context` 或 `search_skill_kb` 改 finding status。
- Evidence token finalizer 只约束 evidence 来源结构, 不判结论对错。
- B4-min 只做 token 计数/trace, 不做 G1-G6 / verifier / block / downgrade。

仍需警惕:

- Evidence token finalizer 是输出前结构 finalizer, 它可以合理存在, 但不能继续长成语义 gate。
- 后续如果为了“证据支不支持结论”再加 verifier, 那就是重新回到 ECL 路线, 需要单独产品决策, 不能混在 harness 主线里。

## 4. 当前不能宣称已经解决的事

### 4.1 不能宣称已经支持真实 PHI case context

当前 `read_case_context` 只接受 synthetic eval context。

不能做的宣称:

- 不能说真实病例上下文已经安全接入。
- 不能让真实 patient context 通过 `explicit_internal` 或其它 source 进入 eval case。
- 不能在没有 runbook 的情况下让真实 context 进入 trace/artifact/general_runs。

真实 PHI 接入必须单独成包, 至少需要:

- 授权边界。
- 去标识/最小字段策略。
- trace/artifact/audit cleanup。
- DB 留存口径。
- 失败回收策略。

### 4.2 不能把工具声明 authoring 误判成头号缺口

修订说明: v1 checkpoint 曾把 canonical 存储形态误写成作者必须手写的形态。这个前提不成立。

平台内部 canonical 形态是:

```json
{"schema_version":"tool_runtime_tools_v1","enabled_tools":["search_skill_kb","read_case_context"]}
```

但作者/包目前已经可以写更简单的 list:

```json
{
  "tool_runtime_tools": ["search_skill_kb", "read_case_context"]
}
```

服务端通过 `normalize_tool_runtime_tools` 生成 canonical `tool_runtime_tools_json`。所以“作者必须手写 canonical JSON”不是事实。

真实缺口不在这个一行 list, 而在更大的 skill 成功路径:

- 作者或弱 LLM 怎么知道某类任务必须查哪些东西。
- 必查地基怎么表达成 coverage, 而不是事后 judge。
- 输出契约怎么让 agent 少猜 schema 和 evidence 形态。
- 真实 case context / case evidence 何时进入 runtime。
- ECL 哪些能力能被 harness-native 机制替代, 哪些不能。

因此, 窄的 Authoring Pack 不能作为下一包默认优先项。若未来要做 authoring polish, 它应是小补丁: 别名字段、文档示例、错误提示, 而不是主线阶段。

### 4.3 不能宣称 ECL 可以退场

Evidence token 解决了 quote/ref 来源伪造的一部分问题, 但没有解决:

- 证据是否支持结论。
- agent 是否漏查必要项。
- 阴性/缺失类结论如何表达。
- case facts 是否能作为 evidence。

所以 ECL 的下一步不是立刻删除, 而是做退场条件决策:

- 哪些 ECL 能被结构 harness 替代。
- 哪些必须保留为产品/安全策略。
- 哪些应该改成 authoring-time / required-check coverage, 而不是 runtime verifier。

## 5. B7 决策建议

### Decision 1: B7 不做新 runtime 能力

建议: B7 到此只作为 checkpoint, 不再写代码。

理由:

- B0-B6-min 已经把最小 harness 骨架打通。
- 继续加底层能力会掩盖更急的问题: skill 怎么稳定地产生合规、完整、可审计的工作过程。
- 工具声明的最小 authoring 已经存在; 不应为了改名再开一包。

### Decision 2: 下一包不做窄 Authoring Pack

不推荐把下一包定为“从 `tool_runtime_tools` 改成 `harness.tools` / `SKILL.md ## Harness`”。

理由:

- 现有 `skill.pkg.json` 的 `tool_runtime_tools: [...]` 已经是简单、可读、无需学习 canonical JSON 的声明。
- 改名不会解决 weak LLM / 普通作者写不出好 skill 的根问题。
- `SKILL.md` 轻量块只对 markdown-first、没有 `skill.pkg.json` 的路径有边际价值, 不应压过更核心的 harness 语义问题。

可保留为后续小补丁:

- 文档示例: 推荐写 `tool_runtime_tools: [...]`。
- 更好的错误提示: 未知工具 / 错误 runtime 时给出 author-facing message。
- 可选别名: `harness.tools` 映射到同一 normalize, 但只有在真实作者路径证明需要时才做。

### Decision 3: 下一包优先做 Skill Success Path / Required-check Coverage 设计

推荐下一步先写设计计划, 不直接写代码。

目标:

- 让 skill 的“必须查什么 / 必须覆盖什么”从隐含提示变成显式运行约束。
- 约束对象是工作过程和覆盖率, 不是结论对错。
- 避免重新发明 ECL。

第一版应只做 spike/plan, 先回答:

- required-check 是谁声明的: skill 包、method rules、还是平台 fixture。
- coverage 检查的对象是什么: 工具调用、query intent、evidence token、case context read, 还是某种 trace event。
- 如何定义“查过”: 只看工具调用是否发生, 还是需要绑定到具体 finding。
- 如何处理阴性/缺失类结论: harness 记录检索尝试, 但不判断临床正确性。
- 失败时是提示、warning、还是 fail-closed。

硬边界:

- 不判“答案对不对”。
- 不跑 verifier。
- 不改 finding status。
- 不要求真实 PHI。
- 不新增 host tool。
- 不把 coverage 当成 ECL 退场证明。

### Decision 4: 真实 PHI Pack 仍然推迟

原因:

- 真实 PHI 接入的风险高于当前所有 synthetic/eval 能力。
- `read_case_context` 当前 synthetic-only 已足够支撑 eval 回归与开发验证。
- 工具声明 authoring 不是 blocker; blocker 是隐私授权、留存、trace/artifact/audit cleanup。

真实 PHI Pack 的进入条件:

- 已有至少一个 synthetic eval skill 使用 `read_case_context` 跑通。
- 已有隐私 runbook 和 cleanup 策略。
- 明确复用 B3 已建立的 trace redaction / options 锁 / dedicated in-memory context 参数, 不另起炉灶。
- 明确真实 context 是否允许进入 `general_runs`, 允许哪些字段, 留存多久。

### Decision 5: ECL 退场只做数据驱动决策, 不提前开发

下一步不应写“ECL 删除计划”。

应先记录退场矩阵:

- quote/ref 伪造: Evidence token 已覆盖一部分。
- unsupported conclusion: 未覆盖。
- missing required check: 未覆盖, 应进入 required-check coverage 设计。
- negative/absence reasoning: 未覆盖, 需要产品策略。
- case facts as evidence: 未覆盖, 需要 Case Evidence Token 或其它机制。

只有矩阵里某类风险有 harness-native 替代后, 才能降级或关闭对应 ECL 子能力。

## 6. 推荐下一包: Skill Success Path / Required-check Coverage Plan

### 6.1 名称

Harness Skill Success Path Plan: required-check coverage without semantic judging.

### 6.2 目标

把“一个合格 skill 必须完成哪些工作过程”表达清楚, 并设计最小 runtime 观测点。

不是让平台判断结论是否正确, 而是让平台知道:

- 是否读了必要上下文。
- 是否查了必要知识源。
- 是否把工具产生的 evidence token 用到了最终输出。
- 是否存在“给出硬结论但完全没有相应检索/读取过程”的结构性缺口。

### 6.3 第一版只做计划, 不直接实现

计划必须先回答:

- required-check 数据模型是否属于 skill 包。
- required-check 是否可以完全基于 synthetic fixtures 验证。
- coverage event 放在 trace 还是独立 ledger。
- 与 EvidenceToken 的关系: token 是 evidence provenance, required-check 是 work coverage, 二者不能混淆。
- 与 ECL 的关系: coverage 只能证明“做过必要工作”, 不能证明“结论正确”。

### 6.4 计划验收门

下一份 plan 至少要有:

- 一个具体 skill fixture, 不做泛平台大抽象。
- 3-5 条 required checks, 来自真实 method/package 规则, 不是凭空发明。
- 每条 required check 对应的可观测 runtime event。
- 明确哪些 failure 只是 warning, 哪些 fail-closed。
- 明确不触碰真实 PHI。
- 明确不改变 EvidenceToken / ECL 行为。
- 明确怎么防止“coverage plan”滑成“语义 verifier”。

## 7. 备选下一包

### 7.1 PHI Context Pack

如果业务上急需真实病例上下文, 可以优先 PHI Context Pack。

但它必须先解决授权、去标识、留存、trace/artifact/audit cleanup, 并复用 B3 的 redaction/option-lock 机制。

### 7.2 Authoring polish patch

如果只是觉得 `tool_runtime_tools` 名字不够直观, 可以做一个小补丁:

- 文档示例。
- 更好的错误提示。
- 可选 `harness.tools` alias。

这不是主线 phase, 不应排在 required-check / PHI 决策之前。

## 8. 当前结论

B0-B6-min 已经把 harness 的最小地基从“概念”推进到“可运行代码”:

- 工具有注册表。
- 工具有 realm/access。
- skill 有 server-owned 工具授权字段。
- KB search 可以作为 host tool。
- KB search 可以铸 evidence token。
- synthetic case context 可以作为 host context tool。
- eval 可以携带 synthetic context。

但这还不是最终可扩展 skill 架构。

修订后的判断:

- 工具声明 authoring 的最小面已经存在: `tool_runtime_tools: [...]`。
- 下一步真正缺口不是“工具 list 怎么写”, 而是“skill 怎么知道必须完成哪些工作过程”。
- 这个问题只能通过 required-check / work coverage 设计来推进, 但必须严守边界: 只检查工作过程覆盖, 不判断答案语义正确。

建议进入下一阶段:

Harness Skill Success Path / Required-check Coverage Plan, with no semantic verifier and no PHI in v1.
