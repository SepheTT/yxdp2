# Harness Skill Success Path / Required-check Coverage Plan

日期: 2026-06-19  
状态: plan for adversarial review; not yet implementation-approved  
基线: `main @ 3f798fc7 docs(harness): correct b7 next-step decision [skip ci]`

## 0. 结论先行

下一步不做窄 Authoring Pack, 也不做 ECL 退场。

本计划要解决的问题是:

> 一个 skill 怎么声明并验证“本次 run 做过必要工作”, 而不是让平台事后判断“答案是否正确”。

第一版必须从一个具体 skill fixture 起步。建议用 `storage/skill-templates/ppi-single-agentic-v2` 做 spike, 因为它已经暴露了真实问题:

- PPI 评价不是只要写出 JSON 就行, 它必须先 normalize 处方, 再按实际情况查适应证、剂量疗程、DDI、给药约束等。
- 这些工作大多通过 sandbox 里的 `execute_command` 调 `/skill/scripts/ppi_review_tools.py ...` 完成, 不是 host tool。
- 所以 coverage 不能只看 `search_skill_kb/read_case_context` 这种 host tool; 必须能观察 sandbox command intent。

目标是设计最小 required-check 机制:

- 检查工作过程覆盖, 不检查结论语义正确性。
- 用 synthetic fixtures, 不碰真实 PHI。
- 先写计划和测试口径, 经过 review 后再实现。

## 1. 为什么这不是 ECL

ECL 做的是输出端语义收敛:

- 证据是否存在。
- quote/ref 是否匹配。
- 证据是否支撑结论。
- 必要时 block/downgrade finding。

本计划做的是运行过程覆盖:

- 该 run 是否读过必要输入/上下文。
- 是否调用过必要工具。
- 是否产生过可追踪 evidence token 或工具结果。
- 是否存在“没有做必要查询就直接写硬结论”的结构性缺口。

本计划明确不做:

- 不判断“结论对不对”。
- 不跑 LLM verifier。
- 不改 `finding.status`。
- 不 block/downgrade finding。
- 不把 coverage 结果当作 ECL 退场证明。
- 不要求真实 PHI。

如果某个设计点需要判断“这个 evidence 是否支持这个 conclusion”, 那就是滑回 ECL, 应立即砍掉或另开产品决策。

## 2. 当前代码事实

### 2.1 已可观察的 runtime traces

`tool_runtime_v1` 已在 `backend/app/services/deep_agent_tool_runtime_service.py` 持久化 trace steps:

- 每个 tool call 记录 `tool`、`args`、`result_preview`、`duration_ms`、`timestamp`。
- `execute_command` 的 command 在 `args.command` 中可见, 已被截断到 200 字符。
- `search_skill_kb` 在 host-tool 路径可见为独立 tool。
- `read_case_context` 在 trace preview 里被 redacted, 但 `tool` 和 `args.section` 可见。
- EvidenceToken finalizer 已有 `tool_runtime_evidence` summary, 但它只描述 token provenance, 不描述 required-check coverage。

### 2.2 PPI v2 的真实工作过程

PPI v2 bundle:

- `storage/skill-templates/ppi-single-agentic-v2/SKILL.md`
- `storage/skill-templates/ppi-single-agentic-v2/scripts/ppi_review_tools.py`
- `storage/skill-templates/ppi-single-agentic-v2/references/review_dimensions.md`
- `storage/skill-templates/ppi-single-agentic-v2/references/output_contract.md`

关键工具命令:

- `normalize-prescription`
- `query-indication`
- `query-dose-regimen`
- `query-ddi`
- `query-administration`
- `search-kb`
- `resolve-lead`
- `validate_result.py`

这些命令现在大多通过 `execute_command` 进入 sandbox。第一版 required-check 必须接受这个现实, 不能只设计 host tool coverage。

## 3. 第一版范围

### 做

- 只做设计/计划, 不在本计划提交代码实现。
- 只选 PPI v2 作为 concrete fixture。
- 只覆盖 synthetic eval / synthetic harness tests。
- 只定义最小 required-check schema 和 trace matching 口径。
- 只检查 work coverage, 不改输出。

### 不做

- 不做泛平台 required-check DSL。
- 不做 UI。
- 不接真实 PHI。
- 不让 LLM 自动从自然语言任意段落生成 checks。
- 不改变 `tool_runtime_tools` authoring。
- 不改 EvidenceToken finalizer。
- 不改 ECL。
- 不增加新的 host tool。

## 4. 设计建议

### D1: required-check 是 skill-package 元数据, 但第一版不急着持久化 DB 列

建议第一版 schema 放在 skill bundle 内, 名称暂定:

```json
{
  "required_checks": {
    "schema_version": "required_checks_v1",
    "mode": "observe",
    "checks": []
  }
}
```

位置有两个候选:

1. `skill.pkg.json#/required_checks`
2. `references/required_checks.json`

建议先选 `references/required_checks.json`, 原因:

- 不改 `skill_versions` schema。
- 不需要穿 create/materialize/eval-clone 等共享 DB 路径。
- 更适合 plan/spike。
- 可以由 bundle snapshot 固化, 不会被 canonical template 后续修改污染已发布版本。

后续如果证明需要平台 query/list/filter 再加 DB 摘要列。不要第一版就加列。

### D2: check 只匹配 runtime event, 不读 output semantics

最小 check 类型:

```json
{
  "check_id": "ppi.normalize",
  "title": "Normalize prescription before judgment",
  "when": {"always": true},
  "expect": {
    "event": "tool_call",
    "tool": "execute_command",
    "command_contains": [
      "ppi_review_tools.py",
      "normalize-prescription"
    ]
  },
  "on_missing": "warning"
}
```

第一版只允许以下 matcher:

- `tool`: exact match, e.g. `execute_command`, `search_skill_kb`, `read_case_context`
- `args_contains`: substring match over serialized args
- `command_contains`: substring match over `args.command` for `execute_command`
- `count_at_least`: integer, default 1

但这里有一个硬限制: 当前持久化 trace 的 `args.command` 已经被截断到 200 字符。  
所以如果未来接 runtime hook, 不能把这个持久化 preview 当硬判据。实现前必须二选一:

1. 在 dispatch 现场用未截断 `tool_args` 生成 coverage event, 再把 redacted/summary 结果持久化；
2. 或给 `execute_command` 调 `/skill/scripts/ppi_review_tools.py ...` 增加 structured intent event, 例如 `{tool:"execute_command", command_intent:"ppi.query_indication"}`。

本计划阶段的 pure evaluator 可以用 fake trace 验证规则, 但 implementation plan 必须先解决这个 truncation 问题, 否则不能把 missing 当 hard gate。

不允许:

- 正则跨行复杂表达式。
- 解析 LLM reasoning。
- 解析 conclusion。
- 判断 evidence 支撑关系。
- 根据 finding status 改结果。

### D3: conditional checks 只基于 synthetic input fixture, 不基于模型输出

第一版 `when` 只允许:

- `always`
- `input_has_multiple_drugs`
- `input_has_ppi`
- `input_route_in`
- `input_has_duration`
- `input_diagnosis_present`

这些条件来自 synthetic fixture / normalized input, 不是 LLM 输出。

不允许:

- `when finding.status == needs_review`
- `when conclusion mentions ...`
- `when evidence missing ...`

这些都属于输出端语义治理, 会滑回 ECL。

### D4: 结果只进 trace / eval report, 不改 finding

建议输出:

```json
{
  "schema_version": "tool_runtime_required_coverage_v1",
  "mode": "observe",
  "skill_code": "platform-ppi-single-agentic-v2",
  "checked_count": 5,
  "passed_count": 4,
  "missing_count": 1,
  "status": "missing_present",
  "missing": [
    {
      "check_id": "ppi.ddi_if_multi_drug",
      "on_missing": "warning"
    }
  ]
}
```

第一版 `mode` 固定为 `observe`:

- missing 写 warning/trace。
- 不 fail run。
- 不改 finding。
- 不阻止 artifact。

只有在后续真实数据证明某类 missing 必须阻断时, 才讨论 `enforce` mode。

第一版即使发现 missing 也只写 `warning`, 其中一个原因就是当前 command-intent 观测点还没有结构化, 不适合 hard fail。

### D5: coverage 和 EvidenceToken 分工

- EvidenceToken: provenance, 说明证据文本由平台铸造。
- Required-check coverage: process coverage, 说明必要动作做没做。

不要把两者合并:

- token unused 不等于 required-check missing。
- required-check passed 不等于 evidence 支撑结论。
- required-check missing 不等于结论错误。

## 5. PPI v2 第一版 required checks

用 PPI v2 synthetic fixtures, 先定义 5 条 checks。

### RC1: normalize prescription

必须调用:

```text
python /skill/scripts/ppi_review_tools.py normalize-prescription ...
```

理由:

- PPI v2 的工具和判断都依赖标准化 records/drugs。
- 没 normalize 就直接输出, 是运行过程缺口。

Matcher:

```json
{
  "tool": "execute_command",
  "command_contains": ["ppi_review_tools.py", "normalize-prescription"]
}
```

### RC2: indication query for PPI

当 synthetic input 有 PPI 且有诊断时, 必须调用:

```text
query-indication
```

理由:

- `review_dimensions.md` 明确适应证是 PPI 点评的核心维度。
- 慢性胃炎/化疗边界必须通过工具查询或知识库依据处理, 不能靠记忆。

Matcher:

```json
{
  "tool": "execute_command",
  "command_contains": ["ppi_review_tools.py", "query-indication"]
}
```

### RC3: DDI query when multiple drugs

当 synthetic input 中药品数 >= 2, 必须调用:

```text
query-ddi
```

理由:

- PPI 与氯吡格雷等药物相互作用是 PPI 典型风险。
- 如果多药处方完全没做 DDI 查询, 这是工作过程缺口。

Matcher:

```json
{
  "tool": "execute_command",
  "command_contains": ["ppi_review_tools.py", "query-ddi"]
}
```

### RC4: dose regimen query when route/dose/duration are available

当 synthetic input 有剂量/频次/给药途径/疗程任一可判字段时, 应调用:

```text
query-dose-regimen
```

第一版建议 `on_missing = warning`, 不 fail, 因为:

- 有些 indication miss 场景未必能得到 tags。
- 这条容易和 agent 判断策略耦合。

Matcher:

```json
{
  "tool": "execute_command",
  "command_contains": ["ppi_review_tools.py", "query-dose-regimen"]
}
```

### RC5: administration query for injection/iv route

当 synthetic input route 为 `iv_drip` / `injection` / 中文注射相关途径时, 必须调用:

```text
query-administration
```

理由:

- PPI 注射/静滴存在溶媒、配伍、滴注时间等约束。
- 这是工作过程覆盖, 不是判断结论对错。

Matcher:

```json
{
  "tool": "execute_command",
  "command_contains": ["ppi_review_tools.py", "query-administration"]
}
```

## 6. Synthetic fixtures

第一版至少用 3 个 synthetic fixtures, 全部无 PHI:

### F1: oral GERD + clopidogrel

目的:

- RC1 normalize
- RC2 indication
- RC3 DDI
- RC4 dose

示例:

```json
{
  "record_id": "syn-ppi-001",
  "patient": {"age": 66, "sex": "M", "department": "消化内科", "diagnosis": "反流性食管炎"},
  "drugs": [
    {"drug_name": "奥美拉唑肠溶胶囊", "dose": 20, "dose_unit": "mg", "frequency": "qd", "route": "oral", "duration_days": 28},
    {"drug_name": "氯吡格雷片", "dose": 75, "dose_unit": "mg", "frequency": "qd", "route": "oral"}
  ]
}
```

### F2: IV pantoprazole

目的:

- RC1 normalize
- RC2 indication
- RC4 dose
- RC5 administration

示例:

```json
{
  "record_id": "syn-ppi-002",
  "patient": {"age": 72, "sex": "F", "department": "肿瘤科", "diagnosis": "肺癌化疗后上消化道出血"},
  "drugs": [
    {"drug_name": "注射用泮托拉唑钠", "dose": 40, "dose_unit": "mg", "frequency": "qd", "route": "iv_drip", "duration_days": 3}
  ]
}
```

### F3: chronic gastritis boundary

目的:

- RC1 normalize
- RC2 indication
- 不要求 DDI
- dose query 可 warning, 不作为硬缺口

示例:

```json
{
  "record_id": "syn-ppi-003",
  "patient": {"age": 55, "sex": "F", "department": "消化内科", "diagnosis": "慢性胃炎"},
  "drugs": [
    {"drug_name": "雷贝拉唑钠肠溶片", "dose": 10, "dose_unit": "mg", "frequency": "qd", "route": "oral"}
  ]
}
```

## 7. Implementation sketch for future coding phase

这是后续实现建议, 不是本计划批准即开写。

### T0: Add fixture-only required checks file

候选路径:

```text
storage/skill-templates/ppi-single-agentic-v2/references/required_checks.json
```

先不接平台 loader, 只写 fixture + pure evaluator 单测。

### T1: Pure evaluator

新增:

```text
backend/app/services/tool_runtime/required_coverage.py
```

纯函数:

```python
evaluate_required_coverage(checks: dict, trace: dict, input_snapshot: dict) -> dict
```

输入:

- required checks JSON
- `trace.steps`
- synthetic input snapshot

输出:

- coverage summary
- 不抛业务异常, schema 错误除外
- 不读 DB
- 不调 LLM

### T2: PPI fixture tests

测试只驱动 pure evaluator:

- 给定 synthetic input + fake trace 包含 normalize/indication/ddi/dose -> passed。
- 删除 query-ddi trace -> missing warning。
- IV fixture 缺 query-administration -> missing warning。
- trace 中有 finding conclusion 但无工具调用 -> 不读取 conclusion, 只按 trace 判 missing。

### T3: Optional runtime hook in observe mode

只有 pure evaluator 通过 review 后, 再考虑 runtime hook:

- 从 bundle snapshot 读取 `references/required_checks.json`。
- 在 run 结束后、artifact 收集前或 trace finalize 时运行 evaluator。
- 只写入 `trace.tool_runtime_required_coverage`。
- 不影响 status。

### T4: Eval report integration

可选:

- skill_eval iteration detail 展示 coverage summary。
- 不改 eval pass/fail。

## 8. Review questions for Claude

让 Claude review 时重点问:

1. 这是否仍是 harness work coverage, 还是又滑回 ECL?
2. PPI required checks 是否来自真实 `SKILL.md/review_dimensions.py/tool script`, 还是我凭空发明?
3. 只看 `execute_command` command substring 是否过脆? 有没有更小但更可靠的事件埋点?
4. `when` 条件是否只依赖 input fixture, 没偷读 finding/output?
5. `on_missing=warning` 是否足够安全? 哪些绝不能第一版 fail-closed?
6. 放 `references/required_checks.json` 是否比新增 DB 列更稳? 有没有 snapshot/发布不变性问题?
7. 是否有 PHI 或真实病例持久化风险?
8. 是否会和 EvidenceToken / ECL 冲突?
9. 这份 plan 是否过度泛化? 哪些东西应该砍掉?

## 9. DoD for this plan

- [ ] Claude adversarial review 无 P0/P1。
- [ ] 明确第一版只用 PPI v2 synthetic fixtures。
- [ ] 明确不实现 semantic verifier。
- [ ] 明确不改 finding status。
- [ ] 明确不碰真实 PHI。
- [ ] 明确不加 DB 列。
- [ ] 明确 required-check 和 EvidenceToken/ECL 的边界。
- [ ] 若 review 发现 command substring 太脆, 先修 plan, 不开写。

## 10. Open decisions

1. 第一版 coverage 是否只做 pure evaluator, 还是接 runtime observe hook?
2. command substring matcher 是否够用, 还是应先给 `execute_command` 增加 structured intent event?
3. missing RC1/RC2 是否应该 warning 还是 fail-closed?
4. `required_checks.json` 放 bundle references 是否合适, 还是放 `skill.pkg.json`?
5. PPI v2 是否足够代表 first fixture, 还是应该选 chart-qc 这种有 checklist 的 skill?
