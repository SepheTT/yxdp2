# Harness B7 Checkpoint: B0-B6-min 状态复盘与下一步决策

日期: 2026-06-19  
状态: checkpoint / decision brief, not an implementation plan  
当前基线: `main` at `6858285e merge: harness case context pack [skip ci]`

## 1. 这个 checkpoint 要回答什么

前面几轮最大的教训是: 不能把输出端校验误叫成 harness。

本 checkpoint 只回答三件事:

1. B0-B6-min 到底是不是在往真正 harness 主线走。
2. 当前能力能安全扩展到什么程度, 还有哪些不能宣称已经解决。
3. 下一包应该先做什么, 才不会再次把 skill 作者推回手写 JSON / 平台内字段。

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

### 4.2 不能宣称 skill 作者体验已经合格

当前 host 工具声明仍是平台内部 canonical JSON:

```json
{"schema_version":"tool_runtime_tools_v1","enabled_tools":["search_skill_kb","read_case_context"]}
```

这个不是最终用户/skill 作者应该手写的形态。

如果下一步继续堆底层工具, 而不解决 authoring, 就会回到用户之前指出的问题: harness 变成“学习平台 JSON 规则”, 这不是合格的 skill 架构。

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
- 继续加底层能力会掩盖更急的问题: skill 作者如何自然启用这些能力。
- 没有 authoring 层, 后续每扩一个 skill 都会变成手填 `tool_runtime_tools_json`。

### Decision 2: 下一包优先做 Authoring Pack

推荐下一包: Harness Authoring Pack。

目标:

让 skill 作者通过自然、低负担、repo-native 的声明启用 harness 工具, 而不是手写平台内部 JSON。

最小范围:

- 从 `skill.pkg.json` 或 `SKILL.md` 中读取简洁声明。
- 服务端编译成 canonical `tool_runtime_tools_json`。
- 保留当前 fail-closed: 未知工具、错误 runtime、伪造 realm/access 全拒。
- 不引入 LLM 编译器作为唯一依赖。

建议声明形态优先级:

1. 结构化但人能读的 manifest 字段, 例如:

```json
{
  "harness": {
    "tools": ["search_skill_kb", "read_case_context"]
  }
}
```

2. `SKILL.md` 中的轻量声明块, 例如:

```markdown
## Harness

Tools:
- search_skill_kb
- read_case_context
```

不建议第一版做:

- 自然语言任意段落强 LLM 编译。
- UI authoring。
- 自动推断工具权限。
- case/PHI 真实接入。
- ECL 退场。

### Decision 3: 真实 PHI Pack 放在 Authoring 之后

原因:

- 真实 PHI 接入的风险比 authoring 高。
- 如果 authoring 还没做好, 即使真实 context 接入了, skill 作者仍然要手填平台 JSON。
- `read_case_context` 当前 synthetic-only 已足够支撑 eval 回归与开发验证。

真实 PHI Pack 的进入条件:

- Authoring Pack 已能稳定生成 canonical tool declarations。
- 已有至少一个 synthetic eval skill 使用 `read_case_context` 跑通。
- 已有隐私 runbook 和 cleanup 策略。

### Decision 4: ECL 退场只做数据驱动决策, 不提前开发

下一步不应写“ECL 删除计划”。

应先记录退场矩阵:

- quote/ref 伪造: Evidence token 已覆盖一部分。
- unsupported conclusion: 未覆盖。
- missing required check: 未覆盖, 应进入 required-check coverage 设计。
- negative/absence reasoning: 未覆盖, 需要产品策略。
- case facts as evidence: 未覆盖, 需要 Case Evidence Token 或其它机制。

只有矩阵里某类风险有 harness-native 替代后, 才能降级或关闭对应 ECL 子能力。

## 6. 推荐下一包: Harness Authoring Pack

### 6.1 名称

Harness Authoring Pack: human-readable tool declarations.

### 6.2 目标

让一个 skill 能用最小、可读、无需学习内部 JSON 的方式声明:

- 我需要 `search_skill_kb`。
- 我需要 `read_case_context`。
- 我仍运行在 `tool_runtime_v1`。

平台负责:

- 解析声明。
- 校验工具名。
- 校验 runtime mode / execution protocol。
- 生成 canonical `tool_runtime_tools_json`。
- 继续隐藏 owner-only metadata。

### 6.3 第一版不要做

- 不做 LLM natural-language compiler。
- 不从任意自然语言描述里猜工具。
- 不做 UI。
- 不做真实 PHI。
- 不新增 host tool。
- 不改变 EvidenceToken / ECL。

### 6.4 验收门

必须有测试证明:

- `skill.pkg.json` 的 `harness.tools` 能生成 canonical `tool_runtime_tools_json`。
- 未知工具 fail-closed。
- 声明 `read_case_context` 但不是 `tool_runtime_v1` fail-closed。
- local import / materialize / publish / eval-improve clone 不丢字段。
- 生成的 canonical JSON 与手写旧字段等价。
- 普通 skill 没声明时零行为变化。

## 7. 备选下一包: Required-check Coverage Spike

如果不做 Authoring Pack, 第二选择是 required-check coverage spike。

但它风险更高, 因为容易滑回 ECL:

- 如果它只是检查“有没有跑过工具”, 是 harness coverage。
- 如果它判断“答案对不对”, 就变成 ECL。

因此它不应优先于 Authoring Pack。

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

真正的下一步不是再加工具, 而是让 skill 作者以自然、稳定、低负担的方式声明这些能力。否则后续每个 skill 都会被迫理解内部 JSON, 这正是前面大方向差点走偏的根源。

建议进入下一阶段:

Harness Authoring Pack, with no LLM compiler dependency in v1.
