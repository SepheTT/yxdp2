# Medical Method Creator V2 实施路线图 v0.2

日期：2026-05-01

状态：Claude 多轮评审后修订版，供 Phase 1 实施准备评审使用

v0.2.6 修订状态：

- 已吸收第二轮 code-grounded review 中的接口级 P0/P1。
- 本文件仍保留 v0.2 文件名，但内容已按 v0.2.6 决策更新。
- 重点修正：weak model 阈值、Phase 1 capability 名称、finding status 兼容、review type 路由、method_run_assertion schema、source_ref schema、ledger 执行机制和 Portable Package 触发条件。
- v0.2.2 追加修正：`derived_status` 映射改为 post-normalization 的实际 finding/outcome 字面量；LLM budget `counted_tasks` 改为真实 audit task_name 字面量。
- v0.2.3 追加修正：把 UI/UX 作为 Phase 1 并行 gate，补充可用性、美观性、低误操作、防迷路、弱模型解释性和视觉验收标准。
- v0.2.4 追加修正：把 UI-1~UI-6 写入 Phase 1 scope；把 `preview.method_readiness`、`dryrun.method_run_assertion`、new warning codes 和旧 chart_qc-only 文案清理写入 Phase 1 后端/前端契约。
- v0.2.5 追加修正：统一 `support_status` 6 值枚举；定义 `preview.warnings` 与 `method_readiness.warnings` 关系；定义 `applicable_review_type / method_type / legacy_review_type` 过渡映射。
- v0.2.6 追加修正：把 publish gate 从 boolean 改为门禁状态；要求前端不再用 `applicable_review_type` 作为主 state key；约束 readiness warning 不在顶层 `preview.warnings` 双写。

关联旧稿：

- `tasks/medical-method-creator-architecture-plan-2026-05-01.md`

本文件是执行版路线图。旧稿保留作为完整讨论记录，但凡与本文件冲突，以本文件为准。

## 0. 本次修订的核心判断

Claude 对旧稿的主要批评成立：旧稿把战略目标、MVP、离线部署、能力市场、运行时治理和未来扩展全部放进一个所谓 MVP，导致计划过载。

本修订版采用新的拆法：

```text
长期目标：各种医疗 Method 类型都能通过统一 Creator 创建、维护、执行、导出、迁移。

第一期 MVP：只做一个非 chart_qc 类型的端到端竖井，以证明架构可以从 chart_qc-only 走向通用医疗 Method。

后续阶段：全部提前规划，并为每个阶段设置进入条件、退出条件、产物、依赖和触发机制，避免只做第一期后遗忘。
```

这不是放弃“各种类型都能放开”，而是避免把“最终开放”伪装成“一期全部上线”。

## 1. 不再使用的旧表述

以下旧稿表述在本修订版中废止：

1. MVP 一次性开放所有注册医疗类型的创建、dry-run、publish。
2. MVP 同时完成完整 Capability Catalog、完整 Execution Plan runtime enforcement、Portable Package、KB Dependency、全类型 readiness。
3. 从 `_CONTRACTS` 派生出完整 Capability Catalog。
4. MethodTypeManifest、MethodTypeOpenness、MethodReadiness 三套并列持久模型。
5. 把病历工作台立即重命名为临床方法工作台。
6. 把 Portable `.skill.zip` 放进 Medical Method Creator MVP。
7. 只治理 reasoning LLM calls，而不治理病历事实抽取分段调用。

## 2. 总体路线

本路线分为三层：

```text
Layer A：可执行 MVP
  先完成一个非 chart_qc 类型的闭环。

Layer B：扩展路线图
  每个后续阶段都有明确触发条件和验收标准。

Layer C：防遗忘机制
  用 Roadmap Ledger、phase gate、代码 feature flag、文档状态和回归用例确保后续阶段不会消失。
```

## 3. 第一原则

### 3.1 chart_qc 旧路径不重写

现有 `chart_qc_case_review` 是系统里最成熟的路径。第一期不应重写它的 approve gate、qc_run gate 或 published skill 行为。

第一期只做兼容：

- 旧 chart_qc skill 继续按 V1 / legacy path 运行。
- 新 V2 draft 可以写入新字段。
- Runtime 需要 dual-read：优先读 V2 runtime bundle；没有则读 legacy fields。
- 不做批量迁移。

### 3.2 第一条非 QC 竖井选择 `medication_analysis_case_review`

第一期选 `medication_analysis_case_review`，原因：

- 与系统药学点评定位最接近。
- 能复用病历解析、事实抽取、用药事实、KB evidence、finding report。
- 比医保申诉更适合验证“医疗 Method Creator”而不是 deep agent workspace。
- 比随访计划和个性化用药方案更容易定义 finding / evidence / insufficient_info。

### 3.3 类型开放是产品目标，不是一期开关

第一期 UI 可以展示多个医疗类型，但状态必须真实：

```text
chart_qc_case_review:
  support_status: existing_supported
  create_path: legacy_or_v2_compatible
  publish_gate: existing_gate

medication_analysis_case_review:
  support_status: v2_mvp_supported
  create_path: v2_method_creator
  publish_gate: after_dryrun

followup_plan:
  support_status: planned
  create_path: draft_preview_only
  publish_gate: never

insurance_appeal:
  support_status: planned_hybrid
  create_path: draft_preview_only
  publish_gate: never

custom_clinical_method:
  support_status: candidate
  create_path: preview_only
  publish_gate: never
```

这样既不欺骗用户“所有类型都已生产可用”，也不会回到 chart_qc-only。

Phase 1 统一 `support_status` 枚举：

```yaml
existing_supported:
  meaning: 已存在稳定旧路径或兼容路径，例如 chart_qc_case_review
  publish_gate: existing_gate

v2_mvp_supported:
  meaning: Phase 1 V2 主竖井，例如 medication_analysis_case_review
  publish_gate: after_dryrun

draft_only:
  meaning: registry 已收录，可 preview / draft，但 Phase 1 不允许 dry-run 或 publish
  publish_gate: never

planned:
  meaning: 已列入路线图，但当前版本不开放创建闭环
  publish_gate: never

planned_hybrid:
  meaning: 后续 hybrid bundle 类型，例如 insurance_appeal
  publish_gate: never

candidate:
  meaning: 未注册或 custom clinical method 候选，需要先转成 registry 条目
  publish_gate: never
```

任何前后端 response、registry entry、readiness UI 都必须使用这 6 个值之一。

`publish_gate` 是类型级门禁，不等于当前是否可点 publish：

```yaml
existing_gate:
  meaning: 走已有稳定 gate，例如 chart_qc 旧路径
after_dryrun:
  meaning: 类型允许发布，但必须 dry-run assertion 通过后才可发布
never:
  meaning: 当前阶段不允许发布
```

Preview 阶段如果返回发布状态，必须使用 `publish_allowed_now: boolean` + `publish_blocked_reason: string | null`，不能只用 `publish_allowed: true` 暗示用户已经可以发布。

Phase 1 字段过渡规则：

```yaml
method_type:
  role: V2 canonical field
  ui: 普通作者主显示字段

domain_variant:
  role: V2 domain specialization under method_type
  ui: 普通作者显示为 method_type 的子项或 sub-label

legacy_review_type:
  role: DB / legacy API compatibility field
  ui: 默认隐藏，只在 advanced/debug 显示

applicable_review_type:
  role: legacy preview response alias
  phase1_rule:
    - V2 method: equals method_type
    - chart_qc legacy path: equals legacy_review_type or method_type when identical
  ui: 不作为主显示字段；前端 Phase 1 主 state key 改为 method_type + domain_variant
```

Warnings 字段规则：

```yaml
preview.warnings:
  role: 兼容旧 UI 的顶层 warning list
  phase1_usage: fallback only
  deprecation: Phase 2 后考虑废弃或降级

method_readiness.warnings:
  role: V2 readiness 专用 warning list
  allowed_codes:
    - method_type_not_publishable
    - domain_variant_not_optimized
    - facts_contract_missing
    - weak_model_risk
  phase1_usage: 前端主渲染来源
  backend_emit_rule: 以上 4 个 code 不再重复写入 preview.warnings

dedupe_rule:
  如果同一 code 同时出现在 preview.warnings 和 method_readiness.warnings，前端只渲染 method_readiness.warnings 中的版本。
```

## 4. 关键设计决策

### 4.1 Registry 简化为单一事实源

旧稿的三层模型：

- MethodTypeManifest
- MethodTypeOpenness
- MethodReadiness

改为：

```text
MethodTypeRegistryEntry 持久化。
compute_openness(entry, environment) 运行时派生。
compute_readiness(draft, entry, environment, dryrun) 运行时派生。
```

第一版 Registry 字段：

```yaml
type_id: medication_analysis_case_review
display_name: 用药点评
category: clinical_method
support_status: v2_mvp_supported
default_authoring_preset_id: generic_medication_analysis_v1
default_facts_contract_id: generic_clinical_facts_contract_v1
default_report_template_id: generic_finding_report_template_v1
required_capabilities:
  - parse_pdf
  - chunk_documents
  - build_document_sections
  - extract_patient_facts
  - extract_clinical_facts_v1
  - pre_retrieve_kb
  - run_reasoning_units
  - retrieve_evidence
  - bind_evidence
  - generate_report
capability_aliases:
  generic_clinical_facts:
    runtime_step: extract_patient_facts
    outputs:
      - patient_facts
  medication_orders:
    runtime_step: extract_patient_facts
    output_path: patient_facts.medications
publish_policy:
  requires_dryrun_assertion: true
  requires_evidence_for_non_insufficient_info: true
  allow_fallback_only_findings: false
weak_model_profile: weak_model_safe_v1
```

### 4.2 generic clinical facts contract 必须先定义

`generic_clinical_facts_contract_v1` 是第一期阻塞项。没有它，就不能说支持非 chart_qc。

第一版不要追求覆盖所有临床任务，只覆盖“跨医疗 Method 共用的最小事实层”。

Phase 1 不新增 `extract_generic_clinical_facts` 或 `extract_medication_orders` graph node。它复用现有 `extract_patient_facts` 和 `extract_clinical_facts_v1`，在 Capability Catalog 中通过 alias 暴露为 Creator 可理解的“通用临床事实”和“用药医嘱事实”。

第一版字段：

```yaml
contract_id: generic_clinical_facts_contract_v1
version: 1

required_outputs:
  source_ref:
    schema:
      source_type: chunk | section | page_span
      chunk_id: string | null
      section_id: string | null
      page: integer | null
      start_offset: integer | null
      end_offset: integer | null
      label: string
    phase1_required_shape:
      source_type: chunk
      chunk_id: string
      label: string
    notes: Phase 1 对齐现有 chunk-based references；section/page_span 只作为后续扩展字段。

  case_summary:
    fields:
      - patient_age
      - patient_sex
      - admission_date
      - discharge_date
      - visit_type
      - chief_complaint
      - primary_diagnoses
      - secondary_diagnoses
    evidence_required: true

  document_index:
    fields:
      - section_id
      - section_type
      - title
      - page_range
      - text_span_ref
    evidence_required: false

  diagnosis_facts:
    item_fields:
      - diagnosis_name
      - diagnosis_type
      - onset_or_recorded_time
      - status
      - source_refs
    evidence_required: true

  medication_orders:
    item_fields:
      - drug_name
      - normalized_drug_name_optional
      - dose
      - route
      - frequency
      - start_time
      - end_time
      - order_status
      - explicit_indication_text
      - source_refs
    evidence_required: true

  labs:
    item_fields:
      - test_name
      - value
      - unit
      - reference_range
      - abnormal_flag
      - test_time
      - source_refs
    evidence_required: true
    optional: true

  procedures_and_exams:
    item_fields:
      - name
      - result_summary
      - performed_time
      - source_refs
    evidence_required: true
    optional: true

  allergies_and_contraindications:
    item_fields:
      - substance_or_condition
      - reaction_or_risk
      - source_refs
    evidence_required: true
    optional: true

  missing_required_facts:
    item_fields:
      - fact_key
      - reason
      - searched_sections
      - impact
```

注意：

- 它不是 chart_qc facts contract 的子集。
- 它也不是所有临床任务的终极事实模型。
- 它是药学点评、随访、个性化方案、医保审核都可以共享的“病例事实地基”。
- `explicit_indication_text` 只允许抽取医嘱、病程或诊断中显式出现的用药目的文本；不能在事实抽取阶段推理“这个药可能用于什么”。
- `normalized_drug_name_optional` 在 Phase 1 不要求药名标准化服务存在；没有标准化能力时保留原始 `drug_name`。

### 4.3 generic finding report template 必须同时定义

第一版 `generic_finding_report_template_v1`：

```yaml
finding:
  finding_id: string
  finding_type: string
  title: string
  derived_status: pass | warning | failed | insufficient_info | blocked
  risk_level: low | medium | high
  reasoning_unit_question: string
  triggered_conditions:
    - string
  reasoning_summary: string
  patient_evidence:
    - source_ref
  knowledge_evidence:
    - kb_ref
  missing_information:
    - string
  recommendation:
    action: string
    rationale: string
  audit:
    reasoning_unit_id: string
    checkpoint_ids:
      - string
    evidence_policy_id: string
```

硬约束：

- `derived_status != insufficient_info` 且 `derived_status != blocked` 时必须有 patient evidence。
- 需要知识库支持的结论必须有 knowledge evidence。
- 没有证据时不能输出黑箱结论，只能 blocked 或 insufficient_info。
- Phase 1 不新增 `findings.status` 持久字段。`derived_status` 是展示和 assertion 用的派生字段，由现有 `finding_type + risk_level + blocked + evidence_status` 映射得到。
- Phase 1 不新增 `critical` risk level，继续使用现有 `low | medium | high`。

派生规则：

```text
blocked == true → derived_status=blocked
finding_type == "insufficient" → derived_status=insufficient_info
finding_type in {"ok", "pass", "na"} → derived_status=pass
finding_type == "issue" → derived_status=failed
finding_type == "needs_plan" → derived_status=warning
finding_type in {"skipped", "error"} → derived_status=warning
otherwise → derived_status=warning
```

兼容说明：

- `reasonable`、`unreasonable`、`to_verify`、`insufficient_info` 是 legacy / pre-normalization 字面量；Phase 1 assertion 逻辑不应依赖这些值。
- 后处理后的主 finding 类型以 `issue | needs_plan | ok | insufficient` 为准。
- reasoning outcome 层可能出现 `pass | na | skipped | error`，进入 assertion 统计时按上面的派生规则映射。

### 4.4 LLM budget 与 model registry/audit 绑定

系统已有 LLM audit：

- `logical_call_id`
- `retry_index`
- `run_id`
- `qc_run_id`
- `task_name`
- `prompt_tokens`
- `completion_tokens`
- `status_code`

新 budget 不能另起计数口径。

统一口径：

```text
logical_call_count = count(distinct logical_call_id)
attempt_count = count(*)
retry_inflation = attempt_count - logical_call_count
```

Method budget 分三类：

```yaml
llm_budget:
  preprocessing:
    max_logical_calls: derived_from_case_size
    max_attempts: logical_calls * max_retries
    counted_tasks:
      - extract_patient_facts
      - extract_segment_facts

  reasoning:
    max_logical_calls: 20
    max_attempts: 30
    counted_tasks:
      - skill_reasoning
      - run_reasoning_units
      - assess_medication_finding
      - rerank_evidence
      - strategy_review
    node_step_labels:
      - run_reasoning_units
      - retrieve_evidence
      - bind_evidence

  reporting:
    max_logical_calls: 3
    max_attempts: 5
    counted_tasks:
      - generate_report
```

治理点：

- Preview 阶段显示估算。
- Dry-run 阶段显示实际 `llm_call_audit` 聚合结果。
- Publish gate 校验 budget 是否超限。
- Runtime enforcement 第一版可以先 soft block / warning，第二版再做 hard stop。
- 最终 hard enforcement 应在 LLM client / registry 层统一做，不由每个 graph node 自行计数。
- Phase 1 必须先核实 `llm_call_audit.task_name` 的真实落库分布。V2 Method runtime 中参与预算统计的 LLM 调用必须通过 LLM client / registry runtime，并显式落库为上面的 `counted_tasks`；不能走绕过 audit 的 direct HTTP 分支。
- `node_step_labels` 只用于 UI 解释“哪个 pipeline step 产生了调用”，不能作为 `llm_call_audit.task_name` 的统计口径。

### 4.5 Capability Catalog 第一版只做最小 manifest

`_CONTRACTS` 只能作为 seed，不能声称完整派生。

第一版必填字段：

```yaml
capability_id: generic_clinical_facts
display_name: 通用临床事实抽取
runtime_step: extract_patient_facts
inputs:
  - parsed_pages
  - chunks
outputs:
  - patient_facts
uses_llm: true
evidence_behavior: produces_patient_source_refs
applicable_method_types:
  - medication_analysis_case_review
weak_model_notes: requires_segmented_input_and_structured_schema
```

第一期只为 MVP 竖井用到的能力补 catalog，不追求全能力市场。Catalog 可以使用 Creator-facing alias，但 `runtime_step` 必须指向 `_CONTRACTS` 和 pipeline runner 中真实存在的 step。

### 4.6 weak model compatibility 第一版必须量化

第一版 `weak_model_safe_v1`：

```yaml
max_reasoning_units: 8
max_checkpoints_per_unit: 6
max_checkpoint_batch_size: 3
max_shared_prompt_template_chars_per_task: 5000
max_method_authored_prompt_chars_per_task: 1200
max_context_chars_per_llm_call: 16000
validator_scope:
  shared_legacy_prompts: warning_only
  v2_method_authored_prompts: blocking
requires_section_selector: true
requires_fact_selector: true
forbid_free_tool_selection: true
forbid_unbounded_agent_loop: true
forbid_full_chart_re_read_in_reasoning: true
max_evidence_queries_per_unit: 3
requires_structured_output_schema: true
```

这不是模型能力真理，而是第一版 validator 的工程阈值。后续可按真实运行数据调优。

Phase 1 不用 1200 字符阈值阻断现有共享 prompt。当前共享 prompt 中 `skill_reasoning.md` 已接近 5000 字符，因此共享 prompt 只做 warning；1200 字符只约束新创建 Method 自带的额外 prompt、说明或自由文本模板。

### 4.7 deep agent 不强行毕业为 reasoning_units

医保申诉这类 Method 可能天然是：

```text
artifact generation + evidence appendix + scripts + references
```

不应强迫它们都变成 `reasoning_units`。

后续目标应是：

```text
平台治理的 hybrid method bundle
```

而不是：

```text
所有东西都必须 clinical_method_bundle
```

### 4.8 Phase 1 review type 路由规则

Phase 1 必须让下面输入可达：

```text
创建一个用药点评 Method
→ method_type=medication_analysis_case_review
→ applicable_review_type=medication_analysis_case_review  # legacy alias only

创建一个脑卒中用药点评 Method
→ method_type=medication_analysis_case_review
→ domain_variant=stroke_medication_review
→ applicable_review_type=medication_analysis_case_review  # legacy alias only
→ needs_variant_confirmation=true

创建一个社区获得性肺炎用药点评 Method
→ method_type=medication_analysis_case_review
→ domain_variant=pneumonia_medication_review
→ applicable_review_type=medication_analysis_case_review  # legacy alias only
→ needs_variant_confirmation=true
```

现有 `stroke_medication_review`、`pneumonia_medication_review`、`ppi_medication_review`、`antibiotic_medication_review` 在 Phase 1 不作为独立 publishable method type。它们先作为 `medication_analysis_case_review` 的 domain variant 进入 V2 竖井。

Phase 1 代码实现时必须补齐关键词：

```text
用药点评
药学点评
用药审查
用药合理性
合理用药
```

如果输入同时命中脑卒中、肺炎、PPI、抗菌药等领域词，Creator 不应返回 `undetermined`，而应返回：

```yaml
method_type: medication_analysis_case_review
domain_variant_candidates:
  - stroke_medication_review
applicable_review_type: medication_analysis_case_review  # legacy alias only
needs_domain_variant_confirmation: true
```

### 4.9 method_run_assertion 第一版 schema

Phase 1 必须冻结 `method_run_assertion`，否则 medication analysis 的 dry-run approve 分支无法实现。

第一版不一定新增独立数据库表，可以先从 `review_runs/findings/evidence_links/llm_call_audit` 聚合生成 assertion JSON。但 dry-run approve 必须以该 schema 为统一 contract。

```yaml
method_run_assertion:
  assertion_version: 1
  run_id: string
  skill_id: string
  skill_version_id: string
  task_archetype: medication_analysis_case_review
  status: succeeded | failed
  final_outcome: normal | insufficient_info | blocked
  finding_count: integer
  non_insufficient_finding_count: integer
  evidence_link_count: integer
  findings_without_patient_evidence_count: integer
  findings_without_required_knowledge_evidence_count: integer
  fallback_only: boolean
  llm_call_count_estimated: integer | null
  llm_call_count_actual: integer | null
  llm_attempt_count_actual: integer | null
  budget_exceeded: boolean
  derived_status_breakdown:
    pass: integer
    warning: integer
    failed: integer
    insufficient_info: integer
    blocked: integer
  blocking_reasons:
    - string
```

Approve 条件：

```text
status == succeeded
fallback_only == false
budget_exceeded == false
findings_without_patient_evidence_count == 0
findings_without_required_knowledge_evidence_count == 0
```

### 4.10 runtime bundle dual-read 责任边界

Phase 1 的 dual-read 优先级不放在 `load_skill_version` 自己判断，而由现有 `resolve_clinical_runtime_context` 负责：

```text
runtime_bundle_json 是合法 clinical_method_bundle → source=runtime_bundle
否则 authoring_bundle_json 合法 → source=authoring_bundle
否则 legacy section/facts/report/reasoning fields → source=legacy_fields
```

Phase 1 必须补一个回归断言：

```text
V2 draft 写入 runtime_bundle_json 后，skill_meta_bundle[review_type].runtime_bundle_source == "runtime_bundle"。
旧 chart_qc version 没有 runtime_bundle_json 时仍可从 legacy fields 运行。
```

## 5. 全生命周期路线图

下面每一期都必须进入 Roadmap Ledger。第一期完成后，系统或项目管理文档必须能看到下一期的状态，而不是靠人记忆。

### Phase 0：计划收敛与防遗忘基线

目标：

- 把旧稿的战略蓝图收敛成可执行路线图。
- 明确哪些内容进入 MVP，哪些进入后续阶段。
- 建立后续阶段不被遗忘的机制。

产物：

- 本文件。
- Roadmap Ledger 初始条目。
- Feature flag 列表。
- Phase gate 列表。
- PR template requirement 文档。

退出条件：

- Claude 第二轮评审不再指出 MVP 范围不可落地。
- P0 gap 都有明确设计决策。
- `generic_clinical_facts_contract_v1`、`generic_finding_report_template_v1`、`method_run_assertion` 三个 schema 已冻结到本文件。
- Phase 1 capability 名称全部能映射到现有 pipeline step 或明确 alias。
- Phase 1 review type 路由规则已冻结。
- Roadmap Ledger 执行机制已定义。
- Phase 1 开工前需要的 PR template 字段已写入 `tasks/medical-method-creator-pr-template-requirement.md`。

### Phase 1：非 chart_qc MVP 竖井

目标：

基于现有 `NL 临床方法` 入口，完成 `medication_analysis_case_review` 的创建、preview、persist、dry-run、approve、publish 闭环。

范围：

1. 保留 chart_qc 旧路径。
2. 新增 `MethodTypeRegistryEntry` 最小表或配置。
3. 定义 `generic_clinical_facts_contract_v1`。
4. 定义 `generic_finding_report_template_v1`。
5. 定义 `generic_medication_analysis_v1` authoring preset。
6. 允许 `medication_analysis_case_review` 走 V2 persist。
7. 新 V2 draft 写入 `runtime_bundle_json`，同时保留 legacy mirror fields。
8. 新增 medication analysis 的 `method_run_assertion`。
9. Dry-run approve 对 medication analysis 使用新 assertion。
10. chart_qc approve gate 不改。
11. LLM call count 从 `llm_call_audit` 聚合展示，不另建计数。
12. 核实并标准化 V2 Method 的 `task_name` 落库；预算相关 LLM 调用不得绕过 audit。
13. weak model validator 第一版只做 warning 或 blocking warning。
14. 补齐 `用药点评`、`药学点评`、`合理用药` 等 review type 关键词。
15. 将脑卒中、肺炎、PPI、抗菌药等用药点评亚型先映射为 medication analysis 的 domain variant。
16. 扩展 preview response，返回 `method_readiness` block，供 UI 展示方法类型、领域变体、支持状态、事实契约、能力链、证据策略、弱模型状态、预算估算和下一步动作；`capability_chain` 必须由后端聚合为不超过 6 个用户可读环节，底层 capability id 只进入 advanced/debug。
17. 扩展 dry-run response，返回 `method_run_assertion` block，供 UI 展示证据覆盖、finding 状态分布、LLM 调用摘要、阻断原因和下一步动作。
18. 后端新增或改写 readiness warning codes：
   - `method_type_not_publishable`
   - `domain_variant_not_optimized`
   - `facts_contract_missing`
   - `weak_model_risk`
19. 对 `medication_analysis_case_review` 不再 emit `applicable_review_type_not_supported_by_nl_authoring`；其他类型如果仍 emit，该 warning 文案也不能出现 `chart_qc_case_review` 字面量。
20. UI-1：Skill Studio 临床卡片纠偏。
21. UI-2：NL Authoring 术语升级 + chart_qc-only 文案清理。
22. UI-3：Method Readiness Summary。
23. UI-4：Dry-run Assertion View。
24. UI-5：病历工作台定位调整。
25. UI-6：视觉和响应式验收。

不做：

- 不开放所有类型 publish。
- 不做 Portable Package。
- 不迁移旧 chart_qc published skills。
- 不做完整能力市场。
- 不做医保申诉 hybrid runtime。
- 不做 hard runtime budget kill switch。

进入条件：

- Phase 0 评审通过。
- `generic_clinical_facts_contract_v1` 字段冻结。
- `source_ref` 字段结构冻结。
- `method_run_assertion` 字段结构冻结。
- medication analysis 的最小 reasoning unit 模板冻结。
- `generic_clinical_facts` 和 `medication_orders` alias 已确认映射到 `extract_patient_facts`，不是新 graph node。
- `preview.method_readiness` 字段结构冻结。
- `dryrun.method_run_assertion` 字段结构冻结。
- readiness warning codes 冻结。
- UI-1~UI-6 已拆成独立任务卡或 PR。

退出条件：

- 用户能从 `/skill-studio` 进入 NL 临床方法。
- 输入“创建一个用药点评 Method”后，系统识别为 `medication_analysis_case_review`。
- 输入“创建一个脑卒中用药点评 Method”后，系统识别为 `medication_analysis_case_review`，并标记 `domain_variant=stroke_medication_review`。
- Preview 能展示事实需求、能力需求、证据策略、预算估算。
- Draft 能持久化。
- Dry-run 能执行并产生 `method_run_assertion`。
- 非 insufficient_info finding 必须有 evidence。
- Publish gate 对 medication analysis 生效。
- 旧 chart_qc skill 回归通过。
- V2 draft 的 `runtime_bundle_source` 为 `runtime_bundle`；旧 chart_qc 没有 runtime_bundle 时仍走 legacy fields。
- Preview response 包含 `method_readiness`，前端能展示 Method Readiness Summary。
- Dry-run response 包含 `method_run_assertion`，前端能展示 Dry-run Assertion View。
- `medication_analysis_case_review` 不再出现“请改回 chart_qc_case_review”或“只支持 chart_qc_case_review”的 UI 文案。
- `ReviewTypeSelector` 主显示 method type，domain variant 作为子项或 sub-label；legacy review type 不直接暴露给普通作者。
- `nl-author` 前端状态不再以 `applicable_review_type` 作为主 key；Phase 1 改用 `method_type + domain_variant`，`applicable_review_type` 只作为兼容字段保留。
- UI-1~UI-6 验收通过。

核心验收用例：

```text
Case A：普通用药点评
  创建 → dry-run → finding 带病例证据和知识证据 → publish

Case B：缺关键检验
  创建 → dry-run → insufficient_info → 不编造结论

Case C：无证据结论
  运行时 guardrail → blocked

Case D：旧 chart_qc
  原有 published skill 不受影响
```

### Phase 2：类型开放视图与 draft-only 扩展

目标：

让用户看到“各种类型会被支持”，但真实区分 `existing_supported`、`v2_mvp_supported`、`draft_only`、`planned`、`planned_hybrid`、`candidate`。

范围：

1. Registry 增加更多类型条目：
   - `followup_plan`
   - `personalized_medication_plan`
   - `insurance_audit`
   - `insurance_appeal`
   - `clinical_pathway_review`
   - `custom_clinical_method`
2. UI 显示每个类型的支持级别。
3. 非 MVP 类型允许生成 preview draft，但默认禁止 publish。
4. Readiness 由 `compute_readiness` 派生，不落三套状态表。

进入条件：

- Phase 1 medication analysis publishable path 稳定。

退出条件：

- 用户不会误以为 draft-only 类型已经生产可用。
- Creator 不再因为 review_type 不在 chart_qc 白名单而直接失败。
- 任何非 publishable 类型都有明确解释和下一步建议。

### Phase 3：Capability Catalog 最小可管理版

目标：

把 MVP 竖井用到的能力产品化成 Creator 可读、UI 可展示、validator 可检查的最小目录。

范围：

1. 为 Phase 1 用到的能力建立最小 manifest。
2. 能力 UI 只读展示。
3. Capability recommender 第一版使用规则，不使用 LLM。
4. Validator 检查 draft 引用的能力是否存在、是否启用、是否适合该 method type。

进入条件：

- Phase 1 已经证明最小能力链路能跑通。

退出条件：

- Creator preview 能解释“为什么推荐这些能力”。
- Draft 不能引用不存在的 capability。
- Capability manifest 字段不超过第一版必填集。

### Phase 4：LLM Budget Enforcement v1

目标：

把“数百次 LLM 调用”的问题从事后抱怨变成可观测、可预算、可限制。

范围：

1. 预算继续绑定 `llm_call_audit`。
2. 增加 per-run 聚合：
   - logical calls
   - attempts
   - retry inflation
   - tokens
   - task breakdown
3. Preview 阶段估算。
4. Dry-run 阶段展示实际。
5. Publish gate 对明显超预算 Method 阻断。
6. Runtime 先做 soft enforcement。

进入条件：

- Phase 1/2 的 V2 method 有稳定 task_name 和 source_context。

退出条件：

- 一次 dry-run 后能解释 LLM 调用来自哪里。
- 预处理、推理、报告三类预算能分开看。
- 预算和 audit 数字一致。

### Phase 5：第二个 publishable 类型

目标：

验证架构不是 medication analysis 专用。

推荐候选：

1. `followup_plan`
2. `personalized_medication_plan`
3. `insurance_audit`

不建议第二个就选 `insurance_appeal`，因为它是 hybrid artifact 类型，会引入 scripts、references、artifact schema、policy KB 等额外复杂度。

进入条件：

- Phase 1 medication analysis 稳定。
- Phase 2 类型开放视图稳定。
- Phase 3 最小 capability catalog 可用。

退出条件：

- 第二个非 QC 类型可以 publish。
- 复用 `generic_clinical_facts_contract_v1`，只增加必要 domain extension。
- 不复制一套全新 runtime。

### Phase 6：Hybrid Method 支持

目标：

支持医保申诉这类不是单纯 finding report 的 Method。

范围：

1. 定义 `hybrid_method_bundle`。
2. 支持 scripts + markdown references + artifact schema。
3. 输出允许：
   - appeal letter
   - evidence appendix
   - structured findings
4. 脚本必须走 compatibility scan。
5. Policy KB dependency 必须进入 publish gate。

进入条件：

- 至少两个 publishable clinical method 类型稳定。
- Capability Catalog 和 budget v1 可用。

退出条件：

- 医保申诉不再只能靠一次性 Python 脚本旁路实现。
- Hybrid bundle 仍受 evidence、audit、dry-run、publish gate 约束。

### Phase 7：Portable Package 独立计划

目标：

解决开发环境创建 Method 后，导出到离线部署环境的问题。

状态：

这部分非常重要，但不属于 Phase 1 MVP。它应拆成独立计划文件：

```text
tasks/portable-method-package-offline-deployment-plan-2026-05-01.md
```

主线只保留接口预留：

- Method definition 必须可序列化。
- runtime_bundle 必须有 hash。
- dependency manifest 必须可生成。
- imported package 默认只能 materialize 为 draft。
- 目标环境必须重新 dry-run。

进入条件：

- 至少一个 V2 Method publishable。
- runtime_bundle_json 稳定。
- dependency manifest 格式稳定。
- 存在明确 demand-pull 触发条件之一：
  - 已有离线部署项目需要迁移 V2 Method。
  - Phase 1 的 medication analysis 需要跨环境交付。
  - Phase 5 第二个 publishable 类型启动前需要迁移能力验证。
  - 管理员明确要求备份/下载已发布 Method。

退出条件：

- `.skill.zip` 可以导出、导入、dependency check、materialize、dry-run、publish。
- 不依赖重新让强模型生成一遍 Method。

### Phase 8：全类型开放与领域优化包

目标：

从“少数 publishable 类型”逐步走向“注册类型默认可进入 Creator，符合 readiness 才能 publish”。

Phase 8 首个试点类型：

- `stroke_medication_review`
- 选择原因：
  - 已作为 `medication_analysis_case_review` 的 domain variant 存在。
  - 可复用既有 medication analysis runtime、facts contract、method_run_assertion、budget soft gate、publish gate。
  - 能最小化新行为面，专注验证“registry-first expansion”是否成立。

范围：

1. 为常见临床域增加 domain extension：
   - stroke_medication_review
   - cap_medication_review
   - perioperative_antimicrobial_review
   - chronic_disease_followup
2. 增加 golden examples。
3. 增加 regression suite。
4. 增加 capability admin UI。
5. 增加 type registry admin UI。

进入条件：

- Phase 1-6 至少完成 4 个。
- LLM budget v1 可观测。
- 至少两个非 QC 类型已经 publishable。

退出条件：

- 新增一个医疗类型主要靠 registry + preset + contract + examples，而不是临场写完整流程。
- Creator 对弱模型仍稳定。

Phase 8 PR 拆分原则：

1. PR1 planning / guardrail only：
   - 明确 `stroke_medication_review` 为首个 registry-first pilot。
   - 不改 registry 行为、不新增 DB schema、不改 runtime pipeline、不开放 capability admin UI 或 type registry admin UI。
2. PR2 registry-first pilot activation：
   - 让 `stroke_medication_review` 从 domain variant preview 进入 persist / dry-run / approve / publish 路径。
   - 只复用 `medication_analysis_case_review` 的既有 method type、facts contract、assertion、budget soft gate、publish gate。
   - 补 V1 fallback、publish gate、method_run_assertion、ReviewType schema 与 UI 状态测试。
3. PR3 golden examples / regression：
   - 增加 stroke-focused golden examples。
   - 增加 regression suite，证明新类型靠 registry + preset + contract + examples 扩展。
   - 明确 chart_qc、medication_analysis、followup_plan、insurance_appeal、Portable Package 不回归。
4. Closeout：
   - 只有当新增类型完成 preview → persist → dry-run → approve → publish 且回归稳定时，才能把 Phase 8 标记为 complete。

### Phase 9：Registry Governance UI 与发布硬化

目标：

把 Phase 8 证明过的 registry-first 扩展模式变成可审计、可解释、可回归的日常治理面，而不是继续靠开发者读代码确认类型状态和能力适配。

Phase 9 首个方向：

- `Method Type Registry` 只读治理视图
- `Capability Catalog` 只读治理视图
- 选择原因：
  - Phase 2-8 已经让 registry / readiness / capability chain 成为 Method Creator 的 source-of-truth。
  - 后续再开放 domain variants 前，管理员需要能看清每个 method type 的支持状态、发布门禁、断言要求、证据要求、facts contract、capability chain 与 Phase 归属。
  - 可最小化行为风险：先做 read-only governance，不引入 registry mutation、DB schema、runtime pipeline 或新 publish gate。

范围：

1. Type Registry admin/read-only surface：
   - 展示 method_type、domain_variant、support_status、publish_gate、publish_blocked_reason。
   - 展示 method_run_assertion_required、knowledge_evidence_required、facts_contract、phase、next_action。
   - 明确 preview-only / publishable / hybrid / existing-gate 的差异，不让用户误以为所有类型都可发布。
2. Capability Catalog governance/read-only surface：
   - 展示 capability_id、display_name、runtime_step、applicable_method_types、grouping 与 validator issue。
   - 普通作者仍看用户友好的 capability_chain；admin 才能看到 raw capability ids。
3. Regression and release hardening：
   - 把 registry / capability / readiness / NL Authoring 关键测试维持在 regression script 中。
   - 给 governance UI 加至少 desktop/tablet/mobile 视口检查。
   - 补齐运营文档，说明 registry 状态如何影响 preview、persist、dry-run、approve、publish。

明确排除：

- 不开放更多 domain variants；CAP、围手术期抗菌药、慢病随访等留给后续 roadmap。
- 不做可写 registry admin、capability editor、schema migration、runtime_bundle mutation、sandbox execution 或 hard runtime kill switch。
- 不改变 chart_qc、medication_analysis、followup_plan、insurance_appeal、Portable Package 的既有行为。

进入条件：

- Phase 8 complete。
- `method_type` registry、capability catalog、method readiness、method_run_assertion、Portable Package regression 已在 main 稳定。

退出条件：

- Admin 能在 UI 中审计 method type registry 与 capability catalog 的真实状态。
- Governance UI 与 backend registry/capability payload 一致，并有 regression / typecheck / responsive visual coverage。
- 没有新增 runtime behavior、publish gate bypass、DB schema 或 Phase 10 work。

Phase 9 PR 拆分原则：

1. PR1 planning / activation：
   - 激活 Phase 9，明确 read-only registry/capability governance 和 release hardening 为范围。
   - 不改 runtime、frontend app behavior、backend API behavior、DB schema 或 registry 数据。
2. PR2 Type Registry governance surface：
   - 后端复用现有 registry payload 或增加只读 metadata 字段。
   - 前端新增 admin 可见的 method type registry view，覆盖 support / gate / assertion / evidence / phase 状态。
   - 保持 ordinary NL Authoring 作者体验不变。
3. PR3 Capability Catalog governance surface：
   - 后端暴露或复用 capability catalog validation metadata。
   - 前端新增 admin 可见的 capability catalog view，覆盖 applicability、runtime_step、grouping、validator issue。
   - 不允许 UI 直接修改 capability definitions。
4. PR4 Release hardening / docs：
   - 补 CI/regression gaps、operator docs、responsive visual checks 和 no-developer-speak guardrails。
   - 只有 governance UI 可审计且回归稳定时，才能把 Phase 9 标记 complete。

## 6. Roadmap Ledger 防遗忘机制

为了避免“只做第一期，后面忘了”，必须引入 Roadmap Ledger。

已新增 Roadmap Ledger 文档：

```text
tasks/medical-method-creator-roadmap-ledger.md
```

初始内容：

```markdown
# Medical Method Creator Roadmap Ledger

## Current Phase

- active_phase: Phase 0
- next_phase: Phase 1
- last_review_date: 2026-05-01
- owner: project_owner_to_assign_before_phase1

## Phase Status

| Phase | Status | Entry Gate | Exit Gate | Blockers | Next Review |
|---|---|---|---|---|---|
| Phase 0 | complete | - | Claude second review | no blocking review issues | complete |
| Phase 1 | complete | Phase 0 approved | medication_analysis publishable | no blocking review issues | complete |
| Phase 2 | complete | Phase 1 stable | draft-only types visible | no blocking review issues | complete |
| Phase 3 | complete | Phase 1 stable | capability minimal UI | no blocking review issues | complete |
| Phase 4 | complete | stable audit task names | budget/audit consistent | no blocking review issues | complete |
| Phase 5 | complete | Phase 2/3 stable | second type publishable | no blocking review issues | complete |
| Phase 6 | complete | two publishable types | hybrid method supported | no blocking review issues | complete |
| Phase 7 | complete | runtime_bundle stable | package round-trip | no blocking review issues | complete |
| Phase 8 | complete | multiple types stable | registry-first expansion | no blocking review issues | complete |
| Phase 9 | active | Phase 8 complete | registry/capability governance UI | Phase 9 planning review pending | Phase 9 PR1 planning |
```

规则：

1. 每完成一个 phase，必须更新 ledger。
2. 每个 phase 的 PR / commit / plan 都必须写明：
   - active phase
   - completed exit gates
   - next phase
   - remaining blockers
3. 不能关闭一个 phase 而不指定下一次 review 日期。
4. 如果某个 phase 被跳过，必须写 skip reason。
5. Portable Package 虽拆出主 MVP，也必须作为 Phase 7 保留在 ledger，避免遗忘。

## 7. Feature Flag 策略

第一版 feature flag 列表：

```text
NL_METHOD_CREATOR_V2_ENABLED
NL_MEDICATION_ANALYSIS_ENABLED
METHOD_TYPE_REGISTRY_ENABLED
METHOD_RUN_ASSERTION_ENABLED
METHOD_RUNTIME_BUNDLE_WRITE_ENABLED
METHOD_LLM_BUDGET_VIEW_ENABLED
METHOD_LLM_BUDGET_ENFORCE_ENABLED
PORTABLE_METHOD_PACKAGE_ENABLED
```

默认：

```text
NL_METHOD_CREATOR_V2_ENABLED=false
NL_MEDICATION_ANALYSIS_ENABLED=false
METHOD_LLM_BUDGET_ENFORCE_ENABLED=false
PORTABLE_METHOD_PACKAGE_ENABLED=false
```

上线顺序：

1. 开 preview。
2. 开 persist。
3. 开 dry-run。
4. 开 publish。
5. 开 budget view。
6. 最后才开 enforcement。

## 8. 迁移和回滚策略

### 8.1 chart_qc

第一期：

- 不迁移。
- 不改 gate。
- 不改 published skill。
- 只加兼容读取。

回归测试：

- 现有 chart_qc skill 能继续运行。
- 现有 chart_qc dry-run approve 行为不变。
- 关闭 V2 flag 后 chart_qc 不受影响。

### 8.2 新 V2 Method

第一期新建 V2 draft：

- 写 `runtime_bundle_json`。
- 同步 legacy mirror fields。
- `runtime_adapter` 仍保持当前 runtime 可识别值。
- publish 前必须有 `method_run_assertion`。

回滚：

- 关闭 `NL_MEDICATION_ANALYSIS_ENABLED` 后，不再允许新建 medication analysis V2。
- 已创建 draft 保留，但 UI 标记为 disabled by feature flag。
- 已发布版本是否可运行由 runtime flag 决定，不自动删除。

## 9. Skill Studio 信息架构

`/skill-studio` 需要重设，但第一期不大改路由。

Phase 1 只要求现有 `NL 临床方法` 入口可达、文案不误导，并能完成 medication analysis MVP。首页四区重设属于 Phase 2 默认范围；除非 Phase 1 实施时已经必须改首页，否则不把四区重设纳入 Phase 1 退出条件。

v0.2.3 修订：Phase 1 不做完整首页重构，但必须做最小 UI/UX 对齐，避免用户继续误解“医疗方法到底从哪里新建”。完整设计见：

```text
tasks/medical-method-creator-ui-ux-plan-2026-05-01.md
```

Phase 1 UI/UX 最小 gate：

1. `/skill-studio` 的临床入口必须把“新建临床方法”作为主动作，指向 `/skills/nl-author`。
2. `/skill-studio` 的临床入口必须把“管理 / 精修已有方法”作为次动作，指向 `/skill-studio/chart`。
3. 首页文案不能再暗示“病历工作台是普通用户新建用药点评 Method 的主入口”。
4. `/skills/nl-author` 页面标题和状态文案必须从 `NL Clinical Method Authoring / review type` 调整为“临床方法创建 / 方法类型 / 领域变体 / 支持状态”。
5. `ReviewTypeSelector` 的文案不能再说“发布白名单只包含 6 类病例质控场景”。
6. `WarningsPanel` 不能再显示“NL 编辑器目前只支持 chart_qc_case_review”这类旧文案。
7. Preview 必须展示 Method Readiness 摘要：方法类型、领域变体、支持状态、事实契约、证据策略、弱模型兼容、预算估算、是否可发布。
8. Dry-run 必须展示 `method_run_assertion` 摘要：证据覆盖、finding 状态分布、LLM 调用摘要、阻断原因和下一步动作。
9. 病历工作台保留，但定位为“维护、精修、调试已生成临床方法”；新建按钮降级为高级入口或保留但加解释。
10. 页面必须通过桌面和移动视口的基本视觉验收：主路径按钮不溢出、状态 badge 不互相冲突、重要阻断原因首屏可见、无明显文本重叠。

首页四区：

```text
1. 创建通用技能
2. 创建 / 管理临床方法
3. 编排流程
4. 导入已有内容
```

临床方法区内部：

```text
新建临床方法 → NL 临床方法 / Medical Method Creator
管理已有方法 → 病历工作台
```

第一期不强制把“病历工作台”改名为“临床方法工作台”，只加副标题和解释：

```text
病历工作台
用于维护、精修、调试已生成的临床方法
```

后续 Phase 2 或 Phase 3 再考虑重命名。

## 10. 分阶段验收总表

| Phase | 用户可见成果 | 后端成果 | 风险控制 |
|---|---|---|---|
| 0 | 清晰路线图 | 无代码 | MVP 不过载 |
| 1 | 用药点评可创建发布，且用户不迷路 | V2 persist + assertion + UI readiness | chart_qc 不动，旧 UI 文案不误导 |
| 2 | 多类型状态可见 | registry + readiness | 不假装全可发布 |
| 3 | 能力可查看 | minimal catalog | 不让 Creator 乱选能力 |
| 4 | LLM 调用可解释 | audit/budget 聚合 | 数字口径统一 |
| 5 | 第二类型可发布 | domain extension | 验证非单点设计 |
| 6 | 医保申诉 hybrid | scripts/artifact bundle | 不走旁路黑箱 |
| 7 | 离线包迁移 | package export/import | 目标环境重 dry-run |
| 8 | 类型扩展常态化 | registry-first expansion | 弱模型可控 |
| 9 | 管理员能审计类型与能力状态 | registry/capability governance UI | 只读治理，不改运行时 |

## 11. 给第二轮评审的明确问题

请 Claude 第二轮只评审本文件，不再按旧稿判定 MVP 范围。

重点评审：

1. Phase 1 是否已经足够小，能在当前代码体系中落地。
2. `generic_clinical_facts_contract_v1` 字段是否足以支撑 medication analysis MVP。
3. `generic_finding_report_template_v1` 是否符合 evidence-constrained runtime。
4. LLM budget 与 `llm_call_audit` 的口径是否一致。
5. chart_qc 不迁移、不重写 gate 的策略是否能降低回归风险。
6. Roadmap Ledger 是否足以防止后续阶段遗忘。
7. Portable Package 拆到 Phase 7 是否合理，还是应该提前到 Phase 2/3。

## 12. 最终结论

新的路线不是“只做第一期”，也不是“一期做完全部”。

正确节奏是：

```text
第一期做窄，但必须完整。
后续阶段先规划，但不能假装已完成。
每一期都有 ledger、gate、flag、验收和下一期触发条件。
```

这样既能回答 Claude 的 MVP 过载问题，也能解决用户担心的“后面阶段被遗忘”问题。
