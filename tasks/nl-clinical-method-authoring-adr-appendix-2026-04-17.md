# NL Clinical Method Authoring — ADR Appendix（2026-04-17）

> 本文档是主纲 `nl-clinical-method-authoring-v1-roadmap-2026-04-17.md` 的配套 ADR 附录。
>
> **每条 ADR 严格包含**：Context / Assumption / Options / Decision / Validation needed / Rollback condition / Confidence。
>
> **没有 "settled" 措辞**；所有超出 v1 薄链路的能力扩展在此以 "Decision deferred" 或 "Decision made for v1 scope only" 状态记录。真实需求或实验数据到达触发条件后，对应 ADR 进入"review" 状态重评估。

---

## ADR 索引

| ID | 主题 | 状态 | 触发重评估的信号 |
|---|---|---|---|
| ADR-01 | Normalizer 的架构定位 | Decided (v1 scope) | 首个非 clinical case skill 到来 |
| ADR-02 | Canonical 契约 v1 固定为 case | Decided (v1 scope) | 通用药学问答/教育卡 NL 需求到来 |
| ADR-03 | Clinical Facts Schema 新建 | Deferred | `insufficient_mapping_coverage` warnings 累计缺失 facts ≥ 3 种 |
| ADR-04 | Section preset inheritance + `inpatient_cn_v2` | Deferred | 累计缺失 section_role ≥ 3 种 |
| ADR-05a | DSL 数值比较 ops 扩展 | Deferred | 累计 NL 含数值阈值但被 contains 退化 ≥ 3 次（2026-04-19 修订） |
| ADR-05b | DSL `unit_type=iterate` | Deferred | 首个需逐项遍历的 skill 到来 |
| ADR-05c | DSL `output_schema` per-unit | Deferred | 累计多段建议性输出诉求 ≥ 3 次 |
| ADR-06 | Evidence kind 四档扩展 | Deferred | 派生字段能力（ADR-03）先行后触发 |
| ADR-07 | Evidence policy 档位扩展（block/downgrade → 4 档）| Deferred | 真实 skill 出现"提醒但不阻断"需求 |
| ADR-08 | Ambiguity 主动澄清交互 | Deferred（v1 不做）| NL → IR 成功率 < 60% 持续 4 周 |
| ADR-09 | Recompile 增量 diff | Deferred（v1 重新生成）| 医生修订体验反馈明确要求 |
| ADR-10 | `clinical_experience` 发布路径 | Decided (v1 draft-only) | draft mode 通过 ≥ 10 份 fixture 且质控办提案升级 |
| ADR-11 | Facts 输出结构 `{value, reason, provenance}` | Deferred | ADR-03 激活前置 |
| ADR-12 | `extract_clinical_facts_v1` 演进策略 | Deferred | ADR-03 激活前置 |
| ADR-13 | `method_compile_hash` 组成 | Decided (v1 scope) | 有 ADR-03/04/05 任一激活 |
| ADR-14 | Platform findings 证据外显（修 `_source_unit` bypass）| Deferred（v1 已知限制）| 空 evidence > 30% / 幻觉引用 ≥ 1 次 / Reviewer 反馈累计 ≥ 3 次 |
| ADR-15 | `authoring_source` 归属（skills vs skill_versions）| Decided (v1 scope) | — |
| ADR-16 | `method_source_doc_id`（单数）vs `source_doc_ids_json`（多数）语义 | Decided (v1 scope) | — |
| ADR-17 | 告警处置不走 `skills.status` 枚举，用独立 `publish_restricted` flag | Decided (v1 scope) | 若未来有更多"限制性状态"需求（e.g. 审核中 / 试点），考虑抽象成 status machine |
| ADR-18 | `visible_skill_versions` view 谓词 = `is_published=1`，不加新字段 | Decided (v1 scope) | 出现合法的"跨作者看 unpublished version"场景 |
| ADR-19 | `run_purpose` 字段 + `production_skill_runs_view` 作默认视图 | Decided (v1 scope) | 出现无法 join 取 run_purpose 的消费点 |
| ADR-20 | `PublishReadiness` 三字段形态（kind/approved/source_run_id），purpose 不外露 | Decided (v1 scope) | 调用方真需要 purpose 语义 |

---

## ADR-01：Normalizer 的架构定位

### Context

v3 roadmap 把 Normalizer 定义为"唯一核心引擎"，其他 A/B/C/E 都是 service layer。codex P0-1 指出此定位与项目最高优先级（Document-first Method Distillation）冲突：A/B/C/E 对运行时安全、可审计性、方法复现有**独立价值**，不应从属于 "Normalizer 能否用上"。

### Assumption

- 项目架构主干是 Document-first Method Distillation + Evidence-constrained Runtime（`00_READ_FIRST_FOR_CODER_CLAUDE.md:7`）
- NL authoring 是给医生的**入口方式**之一，其他入口（手工 blueprint YAML 编辑 / bundle import / chart studio wizard）仍有独立价值

### Options

- **A.** Normalizer 是唯一中心，其他能力只服务它（v3 立场）
- **B.** Normalizer 是关键入口之一，A/B/C/E 的能力建设以"运行时安全 + 方法复现 + 审计可追溯"为首要判据，NL 可映射性是次要考量
- **C.** 不区分，按需演进

### Decision

**采用 B（v1 scope）**。

Normalizer 定位为"NL 入口"，不是"架构中枢"。A/B/C/E 的任何能力扩展触发评估时，首要判据顺序：

1. 运行时安全（对错误 skill 的防护）
2. 方法可复现（相同 NL + 相同源文档应产出相同 skill）
3. 审计可追溯（method_source_doc_id / method_compile_hash 链完整）
4. NL 可映射性（Normalizer 从 NL 映射到该扩展的可靠性）

### Validation needed

- v1 上线后观察：是否有非 NL 入口的 skill authoring 仍被需要（chart studio wizard、bundle import）；如果 Normalizer 之外的入口完全无人使用，本 ADR 可能需要 review

### Rollback condition

- 若发现多个核心架构决策已按"Normalizer-centric"假设 coded，导致 A/B/C/E 独立演进受阻，需重新讨论

### Confidence

**High**（架构主文档和 codex 两方对齐）

---

## ADR-02：Canonical 契约 v1 固定为 case

### Context

v1 薄链路为 NL 生成的 skill 统一装配 `execution_profile=medical_strict + skill_scope=case + runtime_adapter=clinical_case + domain_engine=clinical`。codex P1-6 指出这把契约写死在 case-only，未来通用药学问答 / 教育卡 / 科研助手类 NL skill 会打穿此层。

### Assumption

- v1 用户群（病历质控和临床药学审查）主诉求 100% 是病历驱动
- 通用药学问答类需求存在但未明确进入 v1 range

### Options

- **A.** v1 强制 case；未来增加 `runtime_adapter` 分支（`clinical_qa` / `clinical_education`）独立走
- **B.** v1 提供多分支 runtime_adapter 选择
- **C.** 抽象 canonical 契约为可插拔策略

### Decision

**采用 A (v1 scope)**。Canonical 契约 v1 固定为 `clinical_case`；对非 case NL skill，Normalizer `ir_generator` 识别并返回 `out_of_v1_scope` 状态，不允许进入 publish 流程。

**Escape hatch**：`skill_versions.authoring_source` 字段的取值扩展（`nl_clinical_method_authoring_v1` → 未来 `nl_clinical_qa_v1` / `nl_clinical_event_v1` 等）为将来分支预留入口；v1 不实现扩展分支。字段归属版本级详见 ADR-15。

**具体分支对应（2026-04-19 补，B1 决策 #3）**：

- `clinical_event_review` 类型（现有 `chart_studio.py` 有 `clinical_mode=clinical_event` 分支）→ 走未来 `nl_clinical_event_v1` authoring_source，**不在 NL authoring v1 scope**
- v1 的 `ir_generator` 对 NL 描述识别到 clinical_event 意图时返回 `out_of_v1_scope: clinical_event_not_supported_in_v1`，拒绝进入 publish 流程
- publish_gate（impl sketch §4.6）校 `skill.applicable_review_type` 在允许子集内（决策 #3 白名单 6 值），命中 `clinical_event_review` 的 skill 被拦截

### Validation needed

- 首个真实的"非 case NL 需求"到来时的响应路径

### Rollback condition

- 若 > 20% 的 NL 输入被判 `out_of_v1_scope`，需提前启动 ADR-02-ext 评估分支 runtime_adapter

### Confidence

**Medium**（user base 清晰但未来需求弹性大）

---

## ADR-03：Clinical Facts Schema 新建

### Context

v3 建议新建 `clinical_facts_schema` preset + 派生字段 + 公式 registry。实际代码里 `extract_clinical_facts_v1` 已存在产出 `clinical_decision_facts`。同时 `extract_patient_facts` 绕开 `llm_client.call_structured`。

### Assumption

- 现有 `extract_clinical_facts_v1` 覆盖范围与临床药学判断所需字段是否匹配，尚未 gap study
- 新建 schema 相对扩展现有是否有更小 churn，取决于 gap 规模

### Options

- **A.** 新建独立 `clinical_facts_schema` preset + 派生层 + 新抽取节点
- **B.** 扩展 `extract_clinical_facts_v1` 的输出 + 引入 schema 约束
- **C.** 不动；v1 薄链路用现有产出

### Decision (v1 scope)

**采用 C（v1 scope）**。v1 薄链路消费现有 `patient_facts` + `clinical_decision_facts` 的 as-is 输出。Normalizer 的 `fact_selectors` 仅能声明 `FACT_NAME_MAP`（`mappings.py:37-54`）白名单内的字段。

**Deferred**：A vs B 的选择等 v1 `insufficient_mapping_coverage` warnings 累计出现缺失 facts 的真实分布后再决策。

### Validation needed

- `insufficient_mapping_coverage` warnings 按 `missing_fact_path` 分类汇总
- 累计不同 `missing_fact_path` ≥ 3 种或同一项缺失 ≥ 3 次 → 触发 Facts Gap Study（独立 task）

### Rollback condition

- n/a（v1 不实施）

### Confidence

**Medium**（决策依据是"等真实数据"，但不排除 v1 初期就大规模缺失）

---

## ADR-04：Section preset inheritance + `inpatient_cn_v2`

### Context

v3 提议建 preset inheritance 机制 + `inpatient_cn_v2`（拆医嘱/报告大类筐）。当前只有 `inpatient_cn_base_v1` 和 fork 的 `shandong_inpatient_cn_v1`。

### Assumption

- 拆细粒度对 NL skill 精准映射有价值
- inheritance 机制相对 fork 模式更可扩展

### Options

- **A.** inheritance + v2 同步建
- **B.** 仅 v2（fork 模式）
- **C.** 不动

### Decision (v1 scope)

**C（v1 scope）**。v1 薄链路使用 `inpatient_cn_base_v1` 原 preset；`mappings.py:22-34` 的 9 项 semantic_role 是 NL 映射上限。

**Deferred**：等累计 warnings 缺失 section_role ≥ 3 种或同一项缺失 ≥ 3 次 → Section Gap Study。

### Validation needed

- 同 ADR-03：真实 warnings 分布

### Rollback condition

- n/a（v1 不实施）

### Confidence

**Medium**

---

## ADR-05a：DSL 数值比较 ops 扩展

### Context

现 `_SUPPORTED_OPS`（`compiler.py:179`）只有 `truthy / equals / not_equals / contains`。临床 NL 常用 `eGFR < 60` 这类阈值判断。

### Assumption

- 数值 ops 扩展改动面明确（有限 compiler + runtime 修改）
- 不同于 iterate 的穿透性改动

### Options

- **A.** v1 前置扩展（加 `>/</>=/<=/between/in/not_in`）
- **B.** Deferred

### Decision (v1 scope)

**B（Deferred）**。v1 Normalizer 遇到数值阈值时：退化到 `contains "低"` 类字符串匹配 + 在 warnings 中 flag "已退化，建议 ADR-05a 评估"。

理由：

- 不确定扩展后 LLM 能否可靠从 NL 生成正确的数值比较（需要 prompt 范式验证）
- 运行时 `_check_precondition` 修改面未独立评估
- 希望用真实 warnings 积累证明真实需求

### Validation needed

- warnings 中 "已退化数值阈值" 累计 **≥ 3 次**（2026-04-19 修订，B1 决策 #2 配套：既然选项 A 允许退化可发，反倒需要更早评估退化边界是否合理）→ 触发独立 ADR-05a 评估

### Rollback condition

- n/a

### Confidence

**Medium-low**（延后决策本身合理，但"退化"可能造成 skill 质量问题）

---

## ADR-05b：DSL `unit_type=iterate`

### Context

v3 把 iterate 列为 "必扩"。codex P1-3 指出 iterate 穿透 IR + compiler + validator + runtime precondition + `aggregate_findings.py:420+` bypass + evidence gate。

### Assumption

- iterate 的改动面比数值 ops 大一个量级
- 许多 skill 看似需要 iterate，其实可以拆成多 unit + applies_when 组合表达

### Options

- **A.** v1 前置实施
- **B.** Deferred，用多 unit 组合表达暂代
- **C.** 独立 spike + ADR，先建 PoC

### Decision (v1 scope)

**B（Deferred）**。v1 Normalizer 遇到逐项遍历需求时：

- 若药物/ADR 等集合数量可预估（≤ 5），LLM 生成 N 个 unit 组合（每 unit 处理一项）
- 若数量不可预估 → 返回 `insufficient_mapping_coverage: iterate_required` 错误，skill 不能发布

**触发 spike 条件**：累计 `iterate_required` 错误 ≥ 3 次 → 启动独立 ADR-05b Spike（估 2 周 PoC），而不是直接升级到 roadmap 承诺项。

### Validation needed

- `iterate_required` 错误累计计数
- Spike 阶段的关键验证：iterate 与 `_source_unit` bypass 的交互能否清晰处理

### Rollback condition

- Spike 证明 iterate 实现成本 > 原估 50%，重新评估（考虑 "不加 iterate 而是允许医生手工展开到 10 unit"）

### Confidence

**Low**（改动面未独立评估）

---

## ADR-05c：DSL `output_schema` per-unit

### Context

现 unit 输出固化为 `pass/issue/needs_plan/insufficient` + 自由文本 evidence。临床 skill 常需要结构化建议（剂量建议 / 监测计划 / 替代药）。

### Assumption

- `output_schema` 扩展会涉及 compiler + runtime `_call_llm`（instructor 约束）+ reviewer UI 动态渲染
- 无此扩展，建议性输出全塞 evidence 自由文本，机器无法验证

### Options

- **A.** v1 前置实施
- **B.** Deferred；v1 建议塞自由文本 evidence
- **C.** 弱化版：v1 允许 unit 声明 `output_hint`（纯文本提示 LLM），不做 schema 约束

### Decision (v1 scope)

**B（Deferred）**。v1 Normalizer 遇到多段建议性输出需求时，合并进 unit 的 `task_template`（现有能力），要求 LLM 在自由文本 evidence 中按结构输出，**但不做机器校验**。

### Validation needed

- Reviewer 反馈："建议性输出结构混乱 / 缺失字段" 累计 ≥ 3 次 → 触发 ADR-05c 评估

### Rollback condition

- n/a

### Confidence

**Medium**

---

## ADR-06：Evidence kind 四档扩展

### Context

v3 建议 evidence kind 扩到 `{case_chunk, kb_chunk, derived_fact, clinical_experience}`。codex P2-3 指出 `clinical_experience` 同时做 source_type 和 evidence kind 语义冲突。

### Assumption

- `derived_fact` 依赖 ADR-03 落地
- `clinical_experience` 作为 evidence kind 和作为 skill source_type 语义应分开

### Options

- **A.** 同时做 4 档
- **B.** Deferred，v1 沿用 case/kb 二档
- **C.** 只做语义拆分：`clinical_experience` 仅作 source_type，evidence kind 暂为 `{case_chunk, kb_chunk}`；未来 ADR-03 激活时加 `derived_fact`

### Decision (v1 scope)

**B + C 的组合**：

- evidence kind 维持 `{case_chunk, kb_chunk}` 二档（v1 不扩）
- `clinical_experience` **只作为 `skill_versions.source_type`**，不进 evidence 层级
- 未来 ADR-03 激活时，evidence kind 扩展重启（ADR-06-v2）

### Validation needed

- Reviewer 是否清晰区分 "经验性 skill 来源" 与 "可展示证据"

### Rollback condition

- 若有药学家要求"在 finding 里明示'依据经验'作为证据"，重新评估 evidence kind 扩展

### Confidence

**High**（语义拆分是明确正确的）

---

## ADR-07：Evidence policy 档位扩展

### Context

现 `missing_evidence_action` 二档（block / downgrade_to_insufficient）。v3 建议扩 4 档（+ soft_warn / keep_with_flag）。

### Assumption

- 4 档扩展触发面：`run_reasoning_units.py:1781-1798` + `bind_evidence.py` 多处
- Normalizer 从 NL "提醒但不阻断" 映射的可靠性未验证

### Options

- **A.** v1 前置实施
- **B.** Deferred

### Decision (v1 scope)

**B（Deferred）**。v1 policy 只用 `downgrade_to_insufficient`（compiler 当前默认，见 `compiler.py:366`）。

### Validation needed

- 真实 skill 出现"提醒但不阻断"需求累计 ≥ 3 次

### Rollback condition

- n/a

### Confidence

**Medium**

---

## ADR-08：Ambiguity 主动澄清交互

### Context

Normalizer 遇到 NL 歧义时，是一次性生成 + 医生修订，还是主动问医生？

### Assumption

- 主动澄清 UX 复杂（问什么、问几个、时机）
- 一次性生成 + 修订是可接受的 MVP

### Options

- **A.** v1 做主动澄清
- **B.** Deferred

### Decision (v1 scope)

**B（Deferred，v1 不做）**。

### Validation needed

- NL → IR 成功率 < 60% 持续 4 周 → 触发 ADR-08 重评估
- 医生反馈"希望系统主动问"累计 ≥ 5 次

### Rollback condition

- n/a

### Confidence

**High**

---

## ADR-09：Recompile 增量 diff

### Context

医生修订时，v1 采用"重新完整生成"，不做字段级 diff。

### Assumption

- 重新生成易实现，符合 MVP
- 字段级 diff 涉及 reasoning_schema 树形合并，复杂

### Decision (v1 scope)

**Deferred**。v1 修订 = 重新生成完整 preview；前端可并排显示上一版做对比，但后端不做 diff。

### Validation needed

- 医生反馈"每次修订都全变，我找不到我改的那部分"累计 ≥ 3 次

### Confidence

**High**

---

## ADR-10：`clinical_experience` 发布路径

### Context

v3 允许 `source_type=clinical_experience`（无源文档的经验性 skill）直接发布，仅 warning。codex P0-2 指出这对 Evidence-constrained Runtime 是过宽口子。

### Decision (v1 scope)

**v1 限 draft-only**：

- `clinical_experience` 允许 create draft（`is_published=0`）
- 允许 draft-mode run（工作台特殊标记）
- **禁止** `is_published=1`
- `POST /skill-normalize/publish` 对 clinical_experience **走专门分支**（skill_normalizer 上游分流，**不调** `skill_service.publish_version`），返回 **200** + `{status: "draft_only", reason: "clinical_experience_draft_only"}`——对医生是成功路径，不是错误
- publish_gate 内的 `clinical_experience_production_forbidden` 检查保留作为**后备防线**（防御其他代码路径意外调 publish_version），**不对外暴露为 API 错误码**（详见主纲 §4.4 + 实现草案 §3.3 / §5.3）
- 升级路径（draft → production）**不在 v1 自动开放**，需人工（质控办）提案 + 累计 ≥ 10 份 fixture draft-mode 通过

### Validation needed

- draft-mode 使用量与质控办升级提案数量

### Rollback condition

- 若 > 3 个月无任何 `clinical_experience` draft，说明需求未验证，考虑在 v2 删除此 source_type

### Confidence

**High**

---

## ADR-11：Facts 输出结构 `{value, reason, provenance}`

### Context

v3 建议抽取输出从 `{field: value}` 升级为 `{field: {value, reason, provenance}}`。codex P2-2 指出"保留 `.value` 捷径" 不是完整兼容策略。

### Assumption

- 现有读取点数量需盘点
- 原地换形状有半升级风险

### Options

- **A.** 原地换（v3 立场）
- **B.** 新命名空间（`patient_facts_v2` 或 `patient_facts_enriched`），旧 `patient_facts` 不变
- **C.** 适配层（读取时按需包装/解包装）

### Decision (v1 scope)

**Deferred**。v1 不改抽取输出结构。此 ADR 与 ADR-03（Clinical Facts Schema）绑定，一起评估。

### Validation needed

- ADR-03 激活时同步
- 选项 B vs C 的选择需先盘点现有读取点（`grep "patient_facts\["` 全仓）

### Confidence

**Low**（选项需更多调研）

---

## ADR-12：`extract_clinical_facts_v1` 演进策略

### Context

v3 把新抽取节点写成 greenfield。实际 `extract_clinical_facts_v1` 已存在（`workflow.py:23,154,199`）。

### Assumption

- 新建 vs 扩展现有节点的选择依赖 gap 规模

### Options

- **A.** 新建 `extract_clinical_facts_v2` 节点并存
- **B.** 扩展现有 v1 节点
- **C.** 按 skill preset dispatch（v1 节点内部分支）

### Decision (v1 scope)

**Deferred**（与 ADR-03 绑定）。

v1 薄链路不触碰 `extract_clinical_facts_v1`；Normalizer 生成的 skill 消费其当前输出。

### Validation needed

- 同 ADR-03

### Confidence

**Medium**

---

## ADR-13：`method_compile_hash` 组成

### Context

审计字段 `method_compile_hash` 需定义精确组成。v3 提 `SHA-256(reasoning_schema + mappings snapshot)`。

### Assumption

- hash 变化应反映"最终 skill 行为变化"
- 过窄（只 reasoning_schema）会漏掉 mappings 变动导致的行为漂移
- 过宽（包含所有 preset + formula + config）会让不相关更新触发 hash 变化

### Options

- **A.** `SHA-256(reasoning_schema_json)` 单项
- **B.** `SHA-256(reasoning_schema_json + mappings_py_snapshot_hash)`
- **C.** `SHA-256(reasoning_schema_json + mappings + section_schema_json + facts_contract_json)`
- **D.** `SHA-256(reasoning_schema_json + all_ref_snapshots_from_authoring_meta + report_template_json)`

### Decision (v1 scope, 2026-04-19 修订)

**C**。impl sketch §6 让 `section_schema_json` 和 `facts_contract_json` **完整 inline** 写入每个 skill_version 行；这两份内容直接决定 facts 抽取和 section 识别，属运行时判决基础。B 只含 mappings snapshot 会漏掉它们的变更，打穿"方法可复现"审计承诺。

**明确不含 `report_template_json`**：report template 属呈现层，变更只影响报告排版/文案，不改变判决；纳入会让 hash 在纯 UI 改动时抖动。若作者未来可改 report template，则另加独立的 `report_template_hash`（v1 不做，YAGNI）。

等 ADR-03/04/05 任一激活时重评估（可能升到 D）。

### Validation needed

- 一年内是否发生过"mappings/section_schema/facts_contract 未变 + 其他 ref 变 → 行为漂移"的事件
- 是否出现需要 report_template 独立 hash 的作者定制需求

### Rollback condition

- 发生上列事件 → 升级到 D 或加 `report_template_hash`

### Confidence

**Medium-High**（2026-04-19 修订后，基于 §6 inline 写入的真实语义收敛）

---

## ADR-14：Platform findings 证据外显（v1 已知限制）

### Context

Platform findings 通过 `_source_unit=True` 全局跳过证据门禁，三处代码：

- `backend/app/graph/nodes/bind_evidence.py:55-56` — 跳过无证据降级
- `backend/app/graph/nodes/aggregate_findings.py:420+` — 跳过 issue/needs_plan 桶的证据门
- `backend/app/graph/nodes/run_reasoning_units.py:1755-1756` — 跳过 "无病历原文证据" 的 block/downgrade

这是 chart QC 时期的取舍（checkpoint 本身是规则基础，KB 只是补充）。在 NL clinical method authoring 场景下，reviewer 看不到"这条 finding 基于哪段病历"，而且有"LLM 在 task_template 里自主引用不存在的章节片段"的潜在幻觉风险。

### Assumption

- 修复需协调 3 处代码
- 正确修复方案需要先决定 evidence kind 结构（ADR-06）和 evidence validator（校验引用的 section_id + char_range 真实存在）
- 在无 evidence kind 架构下强行让 platform findings 产出 evidence，可能引入"LLM 幻觉引用"新风险

### Options

- **A.** v1 前置修复（建 evidence kind + validator + 改 3 处 bypass）
- **B.** Deferred 为 v1 已知限制，监控 + 重评估阈值
- **C.** 妥协：v1 让 platform findings 输出 `evidence = [{kind: "case_chunk", text: "section_text_excerpt", validated: false}]`，UI 标"未验证"

### Decision (v1 scope)

**B（Deferred，记录为 v1 已知限制）**。v1 薄链路生成的 skill 因走 platform 路径继承此 bypass。

妥协方案 C 作为 reviewer 体验过差时的 fallback 保留设计，**不在 v1 落地**。

### 明确限制范围（v1 已知限制）

- **影响范围**：v1 发布的所有 NL-authored skill（因默认走 platform_prompt 路径）
- **症状**：finding 的 `evidence` 字段可能为空或仅含 LLM 自主引用的文本
- **风险**：LLM 可能引用实际不存在的章节片段，当前无自动校验
- **Reviewer 后果**：UI 可能无法显示 finding 的可追溯依据，需在界面明示"本 finding 的证据可能未经 runtime 验证"

### Validation needed（监控 + 重评估信号）

**v1 上线后必须跟踪的监控指标**（roadmap §3.6 + §5）：

| 指标 | 阈值 |
|---|---|
| Platform finding 空 evidence 占比 | > 30% 告警 |
| Reviewer 证据充分性评分 < 3 的 finding 比例 | > 20% 告警 |
| Red-team 每月抽样发现幻觉引用 | ≥ 1 次告警 |
| Reviewer 累计反馈 "AI 依据找不到" | ≥ 3 次 |

**重评估触发**（任一满足则 ADR-14 从 Deferred 转 Under Review）：

- 任一监控指标持续 2 周超阈值
- Red-team 发现 1 次真实幻觉引用
- v1 发布 skill 数 ≥ 10 后，任一上述信号命中

转入 Under Review 后，优先评估方案 C（"未验证 evidence" 标记）作为短期补救，ADR-06（evidence kind 架构）作为长期方案。

### Rollback condition

- n/a（本条是"不做"的决策；触发重评估即是解除延后，不涉及回滚）

### Confidence

**Medium-low**（延后决策本身可接受，但埋了生产风险；监控落地必须同步）

---

## ADR-15：`authoring_source` 归属（skills vs skill_versions）

### Context

v1 薄链路需要一个字段标识 skill 是由何种 authoring 路径产生，用于 `publish_version` 分流 scoped gate。候选位置：

- **skills 表**（全局属性）
- **skill_versions 表**（版本级属性）

### Assumption

- 同一 skill 可能出现**多种 authoring path 的版本并存**：v1 由 NL authoring 生成，v2 医生用 manual blueprint 编辑后导入（或反之）
- `skills.authoring_source` 放全局会在多 authoring path 共存时漂移；要么撑着原值（不反映当前版本），要么改成最新值（丢失历史版本来源信息）
- `skill_versions.authoring_meta_json` 已存在（`database_pg.py:308`），authoring_source 与之同位符合 locality

### Options

- **A.** `skills.authoring_source`（skill 级）
- **B.** `skill_versions.authoring_source`（版本级）
- **C.** 两处都放（skills 存"最近一次 publish 的 authoring_source"，skill_versions 存当次）

### Decision (v1 scope)

**B（版本级）**。

**防漂移约束**（必须随本 ADR 一起生效）：

1. `skill_versions.authoring_source` 设 `NOT NULL`，默认 `manual`（作为安全网：保护意外路径和 migration 回填）
2. Migration 对已有 skill_versions 行回填 `manual`；不回溯改任何现有行的行为
3. `publish_version` 的 scoped dispatch **必须按 `skill_versions.authoring_source` 分支**；禁止按 `skills` 表字段判断 authoring path
4. **NL authoring 代码路径**（`skill_normalizer.publish` 及任何未来新 authoring pathway）**必须显式写入**对应 authoring_source 值，不依赖默认；其他传统路径（手工新建、bundle import）允许依赖默认 `manual`。区别：NL/future authoring **断言必须显式**，traditional 路径 **default 兜底可接受**
5. 新增两条守护测试：
   - `tests/unit/test_authoring_source_dispatch_is_version_scoped.py` — 断言 publish scoped dispatch 只读 `skill_versions.authoring_source`，不读 `skills.*`
   - `tests/unit/test_nl_authoring_writes_source_explicitly.py` — 断言 `skill_normalizer.pipeline` 创建 version 时显式传 `authoring_source='nl_clinical_method_authoring_v1'`，不让它从 default 漂

### Validation needed

- 守护测试是否随 scoped gate 一起上线
- 一年内是否发生 "publish dispatch 误读 skills 字段" 的回归

### Rollback condition

- 若版本级 authoring_source 带来的多版本并存场景 < 5 例/年，重新评估是否合并为 skill 级（选项 A）
- 若出现新的 authoring pathway 需要"同一 skill 所有版本共享" 属性，此时在 `skills` 表另加字段，不改本决策

### Confidence

**High**（已对照真实 DB schema + 考虑过多版本并存场景）

---

## ADR-16：`method_source_doc_id` 单数主来源 vs `source_doc_ids_json` 多数完整集合

### Context

最高优先级文档（`00_READ_FIRST_FOR_CODER_CLAUDE.md:11` + `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:55-64`）明确要求审计字段 `method_source_doc_id`（单数 UUID）。前一版文档只引入了 `source_doc_ids_json`（多 UUID 集合），未落主来源字段，违反最高优先级规范（codex P0）。

实际场景中一个 skill 可能同时引用多份文档（主指南 + 补充制度 + 药品说明书），但**主来源**必须单一以支撑：

- 审计主链追溯（"这个 finding 最终依据哪一份 method 文档"）
- 同 skill 多版本对比（对比 v1 vs v2 的主 method 是否同源）
- Method 的 "版本 / 来源 / 编译哈希" 三元审计

### Assumption

- 一份 skill 只有一个主 method（即使引用多文档）
- `clinical_experience` 情况下无文档，主来源可以为 NULL（ADR-10 决定）

### Options

- **A.** 只用 `source_doc_ids_json`（数组；前一版文档立场）
- **B.** 只用 `method_source_doc_id`（单数；丢多文档信息）
- **C.** 两者并存：`method_source_doc_id` 是主来源（对齐最高架构），`source_doc_ids_json` 是完整集合

### Decision (v1 scope)

**C**。

- `skill_versions.method_source_doc_id` VARCHAR — 主来源（单数 UUID）
- `skill_versions.source_doc_ids_json` TEXT — 完整集合（JSON array of UUIDs）
- 约束：
  - 若 `source_doc_ids_json` 非空，`method_source_doc_id` 必须是其中一个 UUID
  - 非 `clinical_experience` 时 `method_source_doc_id` 必填（publish gate 校验）
  - `clinical_experience` 时两者都可为 NULL，审计链通过 `source_type` + 作者 ID 兜底
- 主来源确定规则（Normalizer 侧）：
  - Normalizer `ir_generator` 在产出 BlueprintIR 时，**哪份文档被引用条款最多**即为主来源
  - 若多文档引用数相同或无法判断，Normalizer 返回 warning 让医生在 UI 人工指定
  - `method_source_doc_id` 持久化到 `authoring_meta_json.method_source_selection_rationale`（"被 Normalizer 选中因为 X" 或 "医生人工指定"）

### Validation needed

- Publish gate 单测覆盖：非 clinical_experience 无 `method_source_doc_id` → 拒发
- 约束单测：`method_source_doc_id` 不在 `source_doc_ids_json` 里 → 拒发

### Rollback condition

- 若实践发现"多份主来源文档共治"真实存在（如两份指南相互补充、无可判定单一主来源），重新评估（选项 A）

### Confidence

**High**（直接对齐最高优先级文档）

---

## ADR-17：告警处置不走 `skills.status` 枚举

### Context

前一版文档把 "连续 2 次 rollback → `skills.status='suspended'`" 作为告警处置后果。codex P1 指出：现有 status 枚举 `draft/published/archived` 跨多处消费（`skill_lifecycle_service.py:95,146` / `schemas/market.py:19` 的 Literal），加新值 `suspended` 会打穿市场接口、生命周期转换、列表页过滤。不是局部变更。

### Assumption

- 现有 status 枚举是 lifecycle machine 的核心，扩展成本大
- 告警驱动的"受限发布"和 lifecycle 语义是**正交**的：skill 可以既是 `published` 也是 `publish_restricted`（已发布但禁新版本）

### Options

- **A.** 扩 status 枚举加 `suspended` 值，全局更新 lifecycle / market / list 代码
- **B.** 不动 status，新增独立 `publish_restricted` BOOLEAN
- **C.** 完全不做自动限制，告警只通知人工

### Decision (v1 scope)

**B**。

- `skills` 表新增列：`publish_restricted` BOOLEAN NOT NULL DEFAULT false
- 含义：**该 skill 是否禁止发布新版本**，与现有 status 枚举正交
- 影响面：仅 `publish_version` 新增一条 check（restricted=true → 要求 extra token）
- 不触动：现有 status 枚举 / market / lifecycle / install / archive 任何路径
- UI 可选加"受限"标签（非必需），但在 market 列表过滤里**不按 restricted 过滤**，保持用户可发现

### Validation needed

- 现有 status 相关测试全绿（无回归）
- publish_restricted=true 时 publish 新版本被拒（有 extra token 时放行）
- 不影响现有已发布版本的 run

### Rollback condition

- 若未来需要多种"限制性状态"（如 "审核中" / "试点" / "召回"），考虑升级到一个 status machine 抽象；v1 只认 `publish_restricted` 单 flag

### Confidence

**High**（已核实 status 枚举消费点，正交设计副作用最小）

---

## ADR-18：`visible_skill_versions` 不加新字段（2026-04-19）

### Context

NL authoring 每次 preview/revise 都在 `skill_versions` 写一行 `is_published=0` 的 draft。需要避免这些 draft 污染现有 latest-version 消费点（`market_service.py:20`、`chart_studio.py:800`、`skill_run_router_service.py:101`、`skills.py:391` 等）。

### Assumption

- `is_published` 字段本身已承载"公开"语义
- 所有"unpublished 的 version 对非作者不可见"的规则，在 NL authoring 之前就应存在；NL authoring 只是放大了问题
- 作者编辑场景需要看自己的 draft，但那是按 viewer 身份授权，不是按字段标识

### Options

- **A.** view 谓词 = `authoring_source = 'manual' OR is_published = 1`（白名单按来源值）
- **B.** view 谓词 = `NOT (authoring_source = 'nl_*' AND is_published = 0)`（黑名单按来源值）
- **C.** 加 `skill_versions.visibility_scope` / `is_authoring_draft` 新列，写入点统一维护
- **D.** view 谓词 = `WHERE is_published = 1`；作者编辑场景走 resolver 直查原表

### Decision (v1 scope)

**D**。A/B 都把语义绑死在 `authoring_source` 取值上，未来加新 authoring path 要改 view，维护脆。C 是重复 `is_published` 的语义（列冗余 + 写入维护负担 + 一致性漂移风险）。**D 最简单也最稳**：view 默认最严，所有"偷懒 latest-any"消费点自然被收严；作者视角走 `resolve_latest_for_authoring(skill_id, viewer)` 直查原表 + owner 校验。

### Validation needed

- 是否有合法场景需要"非作者看 unpublished version"（目前识别到的都是作者侧编辑）
- resolver 切入后现有 market / lifecycle / runtime 路由回归测试全绿

### Rollback condition

- 发现合法场景需跨作者看 unpublished version → 引入语义字段或按场景定制 resolver

### Confidence

**High**

---

## ADR-19：`run_purpose` + `production_skill_runs_view`（2026-04-19）

### Context

新增 `POST /skill-normalize/dryrun` 会产生 run，这些 run 不应泄漏到：
- `list_skill_runs` 默认列表
- `audit_service` 生产审计
- PR3 观测视图（如 `v_nl_authoring_evidence_link_monitor`）
- `scheduled_task_service` / `run_artifact_service` 等下游

`skill_runs_view` 是全局中枢视图（`database_pg.py:2585-2641`），是 `review_runs UNION ALL general_runs`。

### Assumption

- 仅加字段不够，必须切默认视图
- `skill_runs_view` 本体保留给作者 opt-in
- 冗余到 `audit_runs.audit_scope` 没必要（可按 run_id join `review_runs` 取）

### Decision (v1 scope)

两件事同步做：

1. **两张底表都加字段**：`review_runs.run_purpose VARCHAR DEFAULT 'production_review'` **和** `general_runs.run_purpose VARCHAR DEFAULT 'production_review'`（因为 `skill_runs_view` 是 UNION，只给一半加字段会导致 view 另一半缺列）
2. **视图切分**：`skill_runs_view` 原样保留 + 两个 UNION 分支都 SELECT `run_purpose`；新建 `production_skill_runs_view` = `SELECT * FROM skill_runs_view WHERE run_purpose = 'production_review'`；所有非 authoring 消费点默认切到这个视图

**不加 `audit_runs.audit_scope`**：冗余字段，`audit_runs.run_id` 可 join `review_runs.run_purpose`。

### Validation needed

- 新 dry-run 入口产的 run 在所有非 authoring 消费点（list/audit/schedule/monitoring）不出现
- 原有 general_runs 列表/查询在切 view 后行为不变

### Rollback condition

- 发现无法通过 join 取 run_purpose 的场景 → 再冗余到 audit_runs

### Confidence

**High**

---

## ADR-20：`PublishReadiness` 形态（2026-04-19）

### Context

`publish_version()` 现在硬门 sandbox_runs（`skill_service.py:2242`），NL-authored skill 发布需要替代机制。需把"能否发布"抽成统一接口。

### Assumption

- v1 只有两路批准来源：sandbox（现有）、authoring dry-run（新）
- 未来其他 authoring path 的 readiness 扩展 = 加 enum 值 + 加 resolver 分支
- 防御性检查（"误拿 production run 当 dryrun 批准"）应在 resolver 内部做，不外露

### Options

- **A.** 三字段 `kind / approved / source_run_id`；purpose 在 resolver 内部校验
- **B.** 四字段 + `source_run_purpose`
- **C.** 插件/注册机制

### Decision (v1 scope)

**A**。`kind` 取值 `'sandbox_required' | 'dryrun_required' | 'general_skip'` 已唯一决定 source 类型；`source_run_purpose` 可从 kind 推断，纳入出参就是冗余，增加 API 面且让防御逻辑漏到调用方。

内部不变式：`kind == 'dryrun_required'` 时 resolver 必须查 `review_runs.run_purpose == 'authoring_dryrun'` 且批准有效，否则 `approved=False`。

C 过度抽象：v1 只有两路，等第三路真出现再扩。

### Validation needed

- 新增 authoring path 时，resolver 扩展是否自然（只改 kind enum + 分支）
- publish 调用方代码是否全都不依赖 `source_run_purpose`

### Rollback condition

- 调用方真需要 purpose 语义（目前识别不到）

### Confidence

**High**

---

## 通用约定

### 何时触发 ADR 评估

- 明确信号达到 ADR 定义的"Validation needed"阈值
- 真实 skill 需求到来且本 ADR 是阻塞项
- 生产观测指标（主纲 §5）跌破告警阈值且归因到某 ADR

### ADR 状态流转

```
Deferred → Under Review → Decided (scope限定) → Implemented
                       ↘ Rejected
```

- 转入 Under Review 需创建独立 spike task
- 转入 Decided 需更新本附录 + 主纲相应 §
- Rejected 的 ADR 保留条目 + 拒绝理由，以免未来重复提

### 不设"Settled 不要 relitigate"措辞

每条 ADR 都可能被新信号重新打开。
