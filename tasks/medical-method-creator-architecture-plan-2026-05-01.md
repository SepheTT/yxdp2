# Medical Method Creator 架构升级计划

日期：2026-05-01

面向评审人：Claude

状态：讨论稿，尚未实施

重要更新：

Claude 第一轮评审后，本文件已降级为历史讨论稿。新的执行版路线图见：

- `tasks/medical-method-creator-implementation-roadmap-v0.2-2026-05-01.md`

后续评审和实施应以 v0.2 路线图为准。本文件中关于 MVP 一次性开放所有类型、Portable Package 纳入 MVP、完整 Capability Catalog 一期完成等表述，已被 v0.2 修订版取代。

## 0. 给 Claude 的评审任务

请重点评审这份计划是否真正解决了下面几个核心问题：

1. 医疗类 skill 创建时，如何避免 Creator 临场自由发挥，导致每个 skill 的架构策略完全不同。
2. 如何把已有病历解析、事实抽取、文书分段、知识库检索、证据绑定、guardrail、报告生成能力，抽象成 Creator 可理解、可选择、可组合的能力目录。
3. 如何把普通的 NL authoring 从“自然语言规则编译器”升级成“医疗 Method Creator”。
4. 如何表达同类 skill 之间的临床差异，例如脑卒中用药点评和社区获得性肺炎用药点评。
5. 什么时候应该使用平台能力，什么时候应该配资源脚本，什么时候应该放 Markdown 样板或判读框架。
6. 如何治理运行时 LLM 调用次数和不稳定性，避免一次质控出现数百次自由 LLM 调用。
7. 在生产环境只有 Kimi、MiniMax、小 Qwen 等较弱模型时，怎样让创建和执行仍然稳定。
8. 生成后的 skill / Method 如何版本化备份、导出 ZIP、离线导入，并在目标环境中可校验地重新部署。

评审时请不要只看“文档是否完整”，还要判断：

- 这个方案是否能落到当前 yxdp2 代码体系里。
- 术语是否清楚，是否会被后续 Codex、Claude、Kimi、Qwen 等 Creator 误解。
- 是否存在过度设计。
- 是否存在遗漏的核心运行时约束。
- 是否需要先做更小的 MVP。
- 哪些内容应该进入代码、哪些只应该进入文档、哪些应该变成 schema 或 validator。

## 1. 背景

当前系统是 Pharmacy Review MVP，也就是药学点评和医疗审查相关系统。

项目核心不变量是：

> Every finding must cite evidence. Non-`insufficient_info` findings without evidence are forced to `status=blocked`. No black-box conclusions allowed.

在普通 skill 场景里，skill 可以是一个相对自由的说明、prompt、工作流或脚本集合。但是医疗类 skill 不一样。医疗类 skill 通常涉及：

- 病历质控
- 医保审核
- 医保申诉
- 病历分析
- 用药点评
- 个性化用药方案生成
- 出院随访计划
- 临床路径审查
- 诊疗合理性分析
- 抗菌药合理性审查
- 慢病管理计划

这些任务都具有共同特点：

- 输入通常来自病历、医嘱、检验、检查、病程、出院记录等复杂文书。
- 输出是高风险判断，不允许黑箱结论。
- 每个结论都必须有病例证据和必要的知识库证据。
- 缺信息时要显式 `insufficient_info`，不能猜。
- 运行过程要能审计、复现、解释。
- 弱模型也要能在受控条件下运行。

目前最大的问题是：系统已经有不少底层能力，但还没有把这些能力抽象成稳定的“医疗 Method 创建体系”。因此无论用户通过前端 UI 创建 skill，还是通过 Codex、Claude 直接写入系统，都容易出现架构不统一、逻辑不稳定、运行不可控的问题。

## 2. 当前暴露出的核心问题

### 2.1 创建策略不一致

同样是由 Codex 帮忙创建的 skill，可能采用完全不同的策略。

例如：

- `病历质控new2` 更接近平台原生 Method：使用已有 pipeline、facts contract、section schema、reasoning schema、KB binding、evidence runtime。
- `医保申诉` 则更多采用 deep agent + Python scripts + Markdown 判读框架 + 文件工作区产物。

这说明当前 Creator 在创建 skill 时没有一个强约束的 strategy router，只能临场判断：

- 这次是写脚本？
- 这次是写 Markdown？
- 这次是创建平台原生 Method？
- 这次是 deep agent？
- 这次要不要复用已有工具？
- 这次要不要走 evidence binding？

结果就是：同一个系统里长出了不同风格、不同可靠性、不同可审计性的 skill。

### 2.2 已有能力没有产品化成 Creator 可见目录

当前代码里已经存在大量运行时能力，包括但不限于：

- PDF 解析
- 文档分块
- 病历事实抽取
- 临床事实抽取
- 文书分段
- extension facts
- derived skill views
- reasoning units
- KB retrieval
- evidence binding
- evidence integrity check
- report generation
- guardrails

但是这些能力更多是内部节点、内部服务、内部 contract，而不是给 Creator 使用的能力目录。

Creator 需要看到的不是某个 Python 函数，而是类似下面这样的能力说明：

```yaml
capability_id: extract_patient_facts
display_name: 病例基础事实抽取
intent: 从病历中抽取诊断、用药、检验、手术、过敏史、出院带药等结构化事实
inputs:
  - parsed_pages
  - document_sections
outputs:
  - patient_facts
  - medication_timeline
  - missing_fields
  - source_refs
适用场景:
  - 病历质控
  - 用药点评
  - 随访计划
  - 个性化用药方案
限制:
  - 不直接生成最终结论
  - 不替代证据绑定
runtime_node: backend.app.graph.nodes.extract_patient_facts
```

没有这样的能力目录，Creator 就很容易重新发明流程，甚至绕过平台已有能力。

### 2.3 NL authoring 还只是雏形

当前系统已有自然语言 authoring 的模式，大致是：

```text
用户自然语言
→ intent parse
→ blueprint draft
→ compile
→ preview
→ publish
```

这个方向是对的，但当前更像“NL 规则编译器”，还不是完整的“医疗 Method Creator”。

它缺少：

- Clinical Archetype Resolver：判断这是病历质控、用药点评、医保申诉、随访计划还是个性化用药方案。
- Capability Recommender：根据任务自动推荐需要哪些平台能力。
- Domain Variant Resolver：识别脑卒中、CAP、肿瘤、围手术期、慢病等临床领域差异。
- Evidence Policy Generator：自动给出证据策略草稿。
- Insufficient Info Policy Generator：自动给出缺信息处理策略草稿。
- Execution Plan Generator：控制 LLM 调用次数、缓存、失败策略。
- Weak Model Compatibility Check：判断这个 Method 是否能被弱模型稳定执行。

因此需要从“NL 规则编译器”升级为“医疗 Method Creator”。

### 2.4 临床差异没有被结构化表达

比如“脑卒中用药点评”和“社区获得性肺炎用药点评”都属于用药点评，但实际差异非常大。

脑卒中关注：

- 卒中类型
- 发病时间
- 影像结果
- 抗血小板
- 抗凝
- 房颤
- LDL-C
- 调脂强度
- 出血风险
- 胃黏膜保护
- 出院二级预防

CAP 关注：

- 肺炎诊断依据
- 感染严重程度
- 病原学检查
- 培养药敏
- 抗菌药覆盖范围
- 经验性治疗
- 降阶梯治疗
- 肾功能剂量调整
- 抗菌疗程
- 口服序贯

如果只把它们都写成“用药点评 prompt”，系统就会丢失真正的临床差异。

差异应该体现在 Method Blueprint 中：

- clinical_domain
- clinical_intent
- required_facts
- required_sections
- enabled_extensions
- reasoning_units
- kb_scope
- evidence_policy
- insufficient_info_policy
- output_contract
- tests

### 2.5 运行时 LLM 调用不受控

用户指出：一次病历质控可能出现数百次 LLM 调用。即使 skill 是 Codex 写的，也可能出现这种情况。

这是非常危险的信号。

一次执行有大量 LLM 调用并不必然错误。例如大病历分块抽取 facts 时，可能需要多次结构化抽取。但是如果这些调用是 agent 自由决策、反复读全文、反复判断、反复总结、反复检索，就会造成：

- 成本不可控
- 延迟不可控
- 中间结果不稳定
- 错误逐步放大
- 难以复现
- 难以审计
- 弱模型更容易失控

因此医疗 Method 必须有 execution plan 和 LLM call budget。

### 2.6 弱模型无法承担复杂流程控制

实际生产环境通常不会一直有 Claude Opus、Codex 5.5 这类强模型可用。多数时候可能是：

- Kimi 2.5
- MiniMax 2.7
- Qwen 3.6 27B
- 其他中小模型

这些模型可以做局部结构化任务，但不适合：

- 自己设计医疗流程
- 自己选择工具
- 自己读全病历发现所有问题
- 自己维护全局一致性
- 自己循环修正
- 自己保证证据完整性

所以架构必须把“聪明”放在系统设计里，而不是寄托在单个 prompt 或强模型上。

## 3. 总体目标

目标不是写更强的 prompt，而是把医疗 skill 升级为 `Medical Method`。

医疗 Method 的定义：

> Medical Method 是一个受平台 runtime 执行的、证据约束的、可审计的医疗任务方法包。它通过结构化 Blueprint 描述临床意图、适用范围、事实需求、推理单元、证据策略、运行计划和输出契约。LLM 只在受控节点中完成结构化判断，不负责自由流程控制。

最终目标：

- 前端 UI 创建的 Method、Codex 创建的 Method、Claude 创建的 Method、弱模型辅助创建的 Method，都遵循同一套架构。
- 医疗类 skill 不再是自由 prompt 或自由 agent。
- 创建时自动推荐能力、生成草稿、让用户确认差异。
- 执行时由平台 runtime 控制，不由 skill 自己乱跑。
- 每个 finding 必须有证据，没有证据就 blocked 或 insufficient_info。
- 每个 Method 都有执行预算、缓存策略、失败策略和审计信息。

一句话原则：

> 医疗判断放 Method Blueprint，确定性处理放脚本，说明和样例放 Markdown，已有底座放平台工具，LLM 只在受约束的位置做结构化判断。

## 4. 目标架构概览

建议形成如下链路：

```mermaid
flowchart TD
  A["Creator Context Pack"] --> B["Intent Parser"]
  B --> C["Clinical Archetype Resolver"]
  C --> D["Capability Recommender"]
  D --> E["Method Blueprint Draft"]
  E --> F["Execution Plan Draft"]
  F --> G["Compiler + Validator"]
  G --> H["Preview + Dry Run"]
  H --> I["User Confirmation"]
  I --> J["Publish Method"]
  J --> K["Evidence-Constrained Runtime"]
  K --> L["Auditable Report"]
```

这条链路的核心变化：

旧模式：

```text
用户说需求
→ LLM 自己写 skill
→ skill 自己执行
→ 输出报告
```

新模式：

```text
用户说需求
→ Creator 理解架构和能力目录
→ Creator 生成 Method Blueprint 草稿
→ 用户确认临床差异
→ Compiler/Validator 检查
→ Runtime 按 execution_plan 执行
→ Evidence binding 和 guardrail 控制结果
```

## 5. 三类核心产物

### 5.1 平台提前具备的东西

这些不是每个 skill 临时生成的，而是系统级基础资产：

- Creator Context Pack
- Medical Capability Catalog
- Clinical Archetype Library
- Fact Catalog
- Section Catalog
- Evidence Policy Templates
- Insufficient Info Policy Templates
- Output Contract Templates
- Golden Method Examples
- Creation Strategy Router
- Blueprint Compiler
- Validator
- Dry-run Tester
- Runtime Execution Controller

### 5.2 每个 Method 创建时生成的东西

每个医疗 Method 都应生成：

- method_blueprint
- capability_selection
- required_facts
- required_sections
- reasoning_units
- evidence_policy
- insufficient_info_policy
- output_contract
- execution_plan
- tests
- publish metadata

### 5.3 用户需要确认的东西

用户不应该从 0 写，但需要确认临床差异：

- 临床目标
- 适用范围
- 排除范围
- 疾病领域
- 重点检查逻辑
- 本院规则
- 证据源优先级
- 哪些情况必须 blocked
- 哪些情况可以 insufficient_info
- 报告口径
- 测试病例预期结果

## 6. Creator Context Pack

Creator Context Pack 的目标是让任意 Creator 在创建医疗 Method 之前，先理解系统架构、能力边界和证据约束。

不建议只写一篇长文档。长文档容易被弱模型忽略，也容易在上下文里丢重点。

建议采用：

```text
短宪法 + 结构化能力目录 + 临床范式库 + 策略模板 + golden examples + validator 反馈
```

### 6.1 建议文件

#### 6.1.1 `MEDICAL_METHOD_CREATOR_BOOTSTRAP.md`

这是最高优先级创建规则，应该短、硬、明确。

应包含：

- 医疗 skill 必须创建为 Medical Method，不得创建成自由 prompt。
- 所有非 `insufficient_info` finding 必须绑定证据。
- 缺证据的 finding 必须 blocked。
- 不得绕过平台已有病例处理和证据绑定能力。
- 高风险医疗判断不得完全放在脚本或 Markdown 中自由裁判。
- 创建时必须生成 method_blueprint、capability_selection、execution_plan。
- 发布前必须通过 validator 和 dry run。
- 弱模型运行时必须减少自由文本推理，优先结构化 schema 输出。

#### 6.1.2 `MEDICAL_CAPABILITY_CATALOG.yaml`

面向 Creator 的能力目录。

每个能力需要描述：

- capability_id
- display_name
- intent
- inputs
- outputs
- runtime implementation
- applicable archetypes
- non-goals
- evidence behavior
- cache policy
- model requirements
- examples

#### 6.1.3 `CLINICAL_ARCHETYPE_LIBRARY.yaml`

描述不同医疗任务范式。

初始建议包含：

- chart_qc_case_review
- medication_review
- insurance_audit
- insurance_appeal
- case_analysis
- followup_plan
- personalized_medication_plan

#### 6.1.4 `METHOD_BLUEPRINT_SCHEMA.md`

定义 Method Blueprint 的字段、约束和示例。

#### 6.1.5 `EVIDENCE_POLICY_TEMPLATES.yaml`

不同风险等级对应不同证据要求。

例如：

- low_risk_text_assist
- chart_qc_standard
- medication_review_standard
- medication_plan_high_risk
- insurance_appeal_standard

#### 6.1.6 `INSUFFICIENT_INFO_POLICY_TEMPLATES.yaml`

定义缺信息时如何处理。

例如：

- 缺入院记录：chart_qc 部分 insufficient_info。
- 缺出院记录：随访计划 blocked 或 partial insufficient_info。
- 缺肾功能：用药剂量建议 blocked。
- 缺过敏史：抗菌药方案必须提示无法完整评估。

#### 6.1.7 `GOLDEN_METHOD_EXAMPLES/`

建议先放 6 个标准样例：

- 病历质控 Method
- 脑卒中用药点评 Method
- CAP 用药点评 Method
- 医保申诉 Method
- 随访计划 Method
- 个性化用药方案 Method

### 6.2 Creator 启动时的上下文加载策略

不要一次把所有文档塞给模型。

推荐：

1. 固定加载 `MEDICAL_METHOD_CREATOR_BOOTSTRAP.md`。
2. 固定加载能力目录索引，而不是完整目录。
3. 根据用户意图加载相关 archetype。
4. 根据 archetype 加载相关 golden example。
5. 根据风险等级加载 evidence policy template。
6. 生成草稿后用 validator 给反馈。

这样更适合弱模型，也更容易控制上下文。

## 7. Capability Catalog 设计

能力目录是本方案的地基。

它不是给运行时动态自由调用的“工具箱”，而是给 Creator 创建 Method 时进行选择、组合、配置的“能力清单”。

### 7.1 能力分类

#### 7.1.1 病例输入处理能力

```yaml
- parse_pdf
- chunk_documents
- detect_document_type
- build_document_sections
- extract_page_refs
- normalize_case_text
```

用途：

- 把 PDF 或病历文本变成可索引、可引用、可分段的材料。
- 后续所有事实抽取和证据绑定都依赖它们。

原则：

- 不应由每个 skill 自己重新解析 PDF。
- 不应由 LLM 直接读原始 PDF 并自由总结。

#### 7.1.2 基础事实抽取能力

```yaml
- extract_patient_facts
- extract_diagnoses
- extract_medications
- extract_lab_results
- extract_procedures
- extract_vitals
- extract_allergy_history
- extract_discharge_medications
- extract_timeline_events
```

用途：

- 抽取可复用事实。
- 为多个 Method 共享。

关键要求：

- 固定 schema。
- 记录 source_refs。
- 可缓存。
- 不直接输出最终 finding。

#### 7.1.3 临床上下文能力

```yaml
- extract_clinical_decision_facts
- clinical_typing
- disease_phase_detection
- risk_event_detection
- contraindication_detection
- renal_hepatic_function_summary
- missing_critical_info_detection
```

用途：

- 为具体临床任务提供更高层语义。
- 例如识别卒中类型、CAP 严重程度、肾功能异常、出血风险、感染证据。

注意：

- 这些能力应支持领域扩展。
- 不应硬编码在某一个 skill 内部。

#### 7.1.4 领域扩展事实能力

```yaml
- neurology_facts_v1
- infection_facts_v1
- gastro_facts_v1
- cardiology_facts_v1
- oncology_facts_v1
- perioperative_facts_v1
- insurance_notice_facts_v1
```

用途：

- 表达不同临床领域的差异。
- 支撑脑卒中、CAP、消化道出血、心衰、肿瘤、围手术期等不同 Method。

#### 7.1.5 知识库和证据能力

```yaml
- retrieve_case_evidence
- retrieve_kb_evidence
- hybrid_retrieve
- rerank_evidence
- bind_evidence
- check_evidence_integrity
- source_coverage_check
```

用途：

- 为每个 finding 绑定病例证据和知识库证据。
- 保证最终结论可追溯。

核心要求：

- 非 `insufficient_info` finding 没有证据必须 blocked。
- evidence excerpt 必须能回指原文。
- KB evidence 应记录来源、版本、命中方式和 retrieval trace。

#### 7.1.6 推理能力

```yaml
- run_reasoning_units
- check_preconditions
- apply_completion_policy
- aggregate_findings
- deduplicate_findings
- risk_level_assignment
```

用途：

- 把临床判断拆成小型 reasoning units。
- 每个 unit 只看所需事实和文书段落。

#### 7.1.7 报告能力

```yaml
- render_structured_report
- generate_audit_trace
- generate_user_facing_summary
- export_report
```

用途：

- 把已通过证据约束的 findings 组织成报告。
- 报告语言可以润色，但不能创造新结论。

### 7.2 能力 manifest 示例

```yaml
capability_id: build_document_sections
display_name: 病历文书分段
intent: 按 Method 需要的 section schema，将病历文本组织成入院记录、病程记录、手术记录、出院记录等结构化文书段
inputs:
  - parsed_pages
  - chunks
  - section_schema
outputs:
  - document_sections_bundle
applicable_archetypes:
  - chart_qc_case_review
  - medication_review
  - followup_plan
  - personalized_medication_plan
evidence_behavior:
  produces_case_source_refs: true
  final_finding_allowed: false
cache_policy:
  reusable_by_case_hash: true
model_requirements:
  can_run_with_weak_model: true
  requires_structured_output: true
non_goals:
  - 不判断质控问题
  - 不生成最终建议
runtime:
  node: backend.app.graph.nodes.build_document_sections
```

## 8. Clinical Archetype Library 设计

Archetype 是临床任务范式。

它解决的是：用户说“我要做一个 skill”，系统先判断它属于哪类医疗任务，再给出合理的默认结构。

### 8.1 初始 Archetype

#### 8.1.1 `chart_qc_case_review`

目标：

- 检查病历完整性、一致性、及时性、合理性。

典型关注：

- 入院记录是否完整。
- 主诉、现病史、诊断是否一致。
- 诊断依据是否充分。
- 手术相关记录是否齐全。
- 病程变化与医嘱、检验是否一致。
- 出院诊断、出院医嘱、出院小结是否一致。

默认能力：

- parse_pdf
- chunk_documents
- extract_patient_facts
- build_document_sections
- document_structure_facts
- derive_skill_views
- retrieve_evidence
- bind_evidence
- run_reasoning_units

#### 8.1.2 `medication_review`

目标：

- 检查用药适应证、禁忌证、剂量、疗程、相互作用、监测、出院带药。

典型关注：

- 是否有适应证。
- 是否存在禁忌证。
- 剂量是否符合肝肾功能和年龄体重。
- 疗程是否合理。
- 是否存在重复用药或相互作用。
- 是否需要监测。
- 出院带药是否与诊断和病情匹配。

默认能力：

- extract_medications
- extract_diagnoses
- extract_lab_results
- renal_hepatic_function_summary
- contraindication_detection
- medication_timeline
- retrieve_kb_evidence
- bind_evidence
- run_reasoning_units

#### 8.1.3 `insurance_audit`

目标：

- 判断诊疗、用药、耗材、收费是否符合医保规则。

典型关注：

- 限定支付条件。
- 适应证。
- 疗程。
- 收费项目与病历证据。
- 耗材使用依据。
- 政策条款。

#### 8.1.4 `insurance_appeal`

目标：

- 针对医保违规通知，从病历和政策中构造可申诉依据。

典型关注：

- 违规通知解析。
- 每个违规项的事实待证点。
- 病历证据匹配。
- 政策依据匹配。
- 申诉理由生成。
- 证据充分性校验。

#### 8.1.5 `followup_plan`

目标：

- 根据诊断、治疗过程、出院带药、异常检验和风险事件生成随访计划草案。

典型关注：

- 随访时间点。
- 随访科室。
- 复查项目。
- 用药监测。
- 风险预警。
- 患者教育。

#### 8.1.6 `personalized_medication_plan`

目标：

- 生成个性化用药方案草案，供医生或药师审核。

特别注意：

- 不能定位为自动开药。
- 必须有高强度证据策略。
- 剂量、禁忌证、肾功能调整必须有药品说明书或权威指南证据。
- 缺关键事实时必须 block 对应推荐。

## 9. Method Blueprint 设计

Method Blueprint 是每个医疗 Method 的核心。

### 9.1 顶层结构

```yaml
method_blueprint:
  method_id:
  display_name:
  version:
  clinical_intent:
  task_archetype:
  clinical_domain:
  target_users:
  risk_level:
  scope:
    include:
    exclude:
  required_facts:
  required_sections:
  enabled_capabilities:
  enabled_extensions:
  reasoning_units:
  evidence_policy:
  insufficient_info_policy:
  output_contract:
  execution_plan:
  tests:
  audit:
    method_version:
    method_source_doc_id:
    method_compile_hash:
```

### 9.2 `clinical_intent`

描述这个 Method 要解决什么临床问题。

错误示例：

```yaml
clinical_intent: 帮我看病历有没有问题
```

正确示例：

```yaml
clinical_intent: 对成人缺血性脑卒中或 TIA 住院病例进行出院二级预防用药点评，重点审查抗血小板、抗凝、调脂、出血风险与出院带药一致性。
```

### 9.3 `scope`

必须明确适用范围和排除范围。

```yaml
scope:
  include:
    - 成人住院病例
    - 缺血性脑卒中
    - TIA
    - 出院用药点评
  exclude:
    - 儿科病例
    - 妊娠期病例
    - 出血性脑卒中急性期治疗方案生成
    - 自动处方开具
```

### 9.4 `required_facts`

列出这个 Method 必须看到哪些事实。

```yaml
required_facts:
  - patient.age
  - diagnoses.primary
  - diagnoses.secondary
  - stroke.type
  - imaging.brain_ct_or_mri
  - medications.inpatient
  - medications.discharge
  - labs.ldl_c
  - labs.renal_function
  - history.bleeding
  - history.atrial_fibrillation
```

### 9.5 `required_sections`

列出必须或建议使用的文书段落。

```yaml
required_sections:
  must:
    - admission_record
    - discharge_summary
    - medication_orders
  should:
    - progress_notes
    - consultation_notes
    - imaging_reports
    - lab_reports
```

### 9.6 `reasoning_units`

每个 Method 由多个 reasoning unit 组成，而不是一个大 prompt。

```yaml
reasoning_units:
  - id: stroke_type_and_antithrombotic_applicability
    purpose: 判断卒中类型和抗栓治疗适用性
    required_facts:
      - stroke.type
      - imaging.brain_ct_or_mri
      - medications.antiplatelet
      - medications.anticoagulant
    required_sections:
      - admission_record
      - discharge_summary
      - medication_orders
    kb_scope:
      - stroke_guideline
      - antithrombotic_guideline
    output_schema: medication_review_finding
    evidence_required:
      case_evidence: true
      kb_evidence: true
    insufficient_info_rules:
      - if stroke.type missing, return insufficient_info
      - if no medication orders, return insufficient_info
    max_llm_calls: 1
```

### 9.7 `output_contract`

医疗 Method 输出不应是自由报告。

推荐 finding 结构：

```yaml
finding:
  id:
  finding_type:
  status: ok | issue | insufficient_info | blocked
  risk_level:
  problem:
  trigger_condition:
  reasoning_chain:
  evidence:
    case:
      - source_ref:
        excerpt:
    kb:
      - source_ref:
        excerpt:
  recommendation:
  confidence:
```

## 10. 创建流程设计

采用“三段态”。

### 10.1 第一段：用户自然语言描述

用户不需要懂系统架构，只需要描述目标。

例如：

```text
我要创建一个脑卒中用药点评 skill，重点看抗栓、抗凝、调脂、出血风险和出院带药。
```

或者：

```text
我要创建一个随访计划 skill，根据出院诊断、出院带药、异常检验和手术情况生成随访安排。
```

### 10.2 第二段：Creator 自动生成草稿

Creator 自动完成：

- intent parse
- task archetype 判断
- clinical domain 判断
- 推荐能力
- 推荐 facts
- 推荐 sections
- 生成 reasoning units 草稿
- 生成 evidence policy 草稿
- 生成 insufficient info policy 草稿
- 生成 output contract 草稿
- 生成 execution plan 草稿
- 生成测试用例骨架

### 10.3 第三段：用户确认和修改

用户确认：

- 适用范围是否准确。
- 排除范围是否准确。
- 本院规则是否需要加入。
- 知识库范围是否准确。
- 哪些结论必须 blocked。
- 哪些情况可以 insufficient_info。
- 报告口径是否合适。
- 示例病例预期是否合理。

## 11. 自动生成与人工确认的边界

### 11.1 系统提前具备

```yaml
prebuilt:
  - capability_catalog
  - archetype_library
  - fact_catalog
  - section_catalog
  - evidence_policy_templates
  - insufficient_info_policy_templates
  - output_contract_templates
  - golden_examples
  - compiler
  - validator
  - dry_run_runner
```

### 11.2 Creator 自动生成

```yaml
creator_generated:
  - task_archetype
  - clinical_domain
  - capability_selection
  - required_facts
  - required_sections
  - enabled_extensions
  - reasoning_units_draft
  - evidence_policy_draft
  - insufficient_info_policy_draft
  - output_contract_draft
  - execution_plan_draft
  - test_skeleton
```

### 11.3 用户确认

```yaml
user_confirmed:
  - clinical_intent
  - include_scope
  - exclude_scope
  - local_hospital_rules
  - domain_specific_priorities
  - evidence_source_priority
  - blocked_conditions
  - insufficient_info_conditions
  - report_style
  - golden_case_expectations
```

### 11.4 不允许每次人工从 0 写

创建体验应该是：

> Creator 先给一个保守草稿，用户修改和确认。

不是：

> 用户从空白页写 clinical rules、facts、sections、evidence policy、output schema。

## 12. 临床差异示例：脑卒中用药点评 vs CAP 用药点评

### 12.1 共同点

两者都属于：

```yaml
task_archetype: medication_review
```

共同使用能力：

```yaml
enabled_capabilities:
  - parse_pdf
  - chunk_documents
  - build_document_sections
  - extract_patient_facts
  - extract_diagnoses
  - extract_medications
  - extract_lab_results
  - medication_timeline
  - retrieve_kb_evidence
  - bind_evidence
  - run_reasoning_units
```

共同证据约束：

- 每个问题必须有病例证据。
- 每个临床判断最好有 KB 证据。
- 涉及剂量、禁忌证、疗程时必须有指南或说明书证据。
- 缺关键事实时不能猜。

### 12.2 脑卒中用药点评

```yaml
method_id: stroke_medication_review
display_name: 脑卒中用药点评
task_archetype: medication_review
clinical_domain: neurology.stroke
clinical_intent: 对成人缺血性脑卒中或 TIA 病例进行用药点评，重点审查抗栓、抗凝、调脂、出血风险和出院二级预防用药。
```

关键事实：

```yaml
required_facts:
  - stroke.type
  - stroke.onset_time
  - imaging.brain_ct_or_mri
  - history.atrial_fibrillation
  - history.bleeding
  - medications.antiplatelet
  - medications.anticoagulant
  - medications.statin
  - labs.ldl_c
  - labs.renal_function
  - discharge.medications
```

reasoning units：

```yaml
reasoning_units:
  - stroke_type_and_antithrombotic_applicability
  - dual_antiplatelet_therapy_rationality
  - atrial_fibrillation_anticoagulation_check
  - bleeding_risk_and_gastroprotection_check
  - statin_intensity_and_ldl_goal_check
  - renal_function_dose_check
  - discharge_secondary_prevention_consistency_check
```

知识库范围：

```yaml
kb_scope:
  - stroke_guidelines
  - antiplatelet_guidelines
  - anticoagulation_guidelines
  - lipid_management_guidelines
  - drug_labels
```

### 12.3 CAP 用药点评

```yaml
method_id: cap_antibiotic_review
display_name: 社区获得性肺炎用药点评
task_archetype: medication_review
clinical_domain: infection.cap
clinical_intent: 对成人社区获得性肺炎住院病例进行抗菌药物点评，重点审查初始经验治疗、病原学证据、覆盖范围、剂量、疗程、药敏调整和序贯治疗。
```

关键事实：

```yaml
required_facts:
  - diagnosis.pneumonia
  - infection.severity
  - symptoms.fever_cough_sputum
  - imaging.chest_ct_or_xray
  - labs.wbc
  - labs.crp_or_pct
  - microbiology.culture
  - microbiology.susceptibility
  - medications.antibiotics
  - labs.renal_function
  - allergy_history
  - treatment.duration
```

reasoning units：

```yaml
reasoning_units:
  - cap_diagnosis_and_antibiotic_indication
  - empiric_antibiotic_coverage_check
  - severity_matched_regimen_check
  - renal_dose_adjustment_check
  - culture_and_susceptibility_adjustment_check
  - antibiotic_duration_check
  - oral_step_down_check
```

知识库范围：

```yaml
kb_scope:
  - cap_guidelines
  - antimicrobial_stewardship_guidelines
  - local_antibiotic_policy
  - drug_labels
```

### 12.4 结论

脑卒中和 CAP 共享底座，但差异必须结构化进入 Blueprint。

不能只靠 prompt 里写一句“按脑卒中”或“按 CAP”。

## 13. 个性化用药方案 Method 示例

### 13.1 定位

不应叫“自动开药 skill”。

建议定位为：

```text
个性化用药方案生成辅助 Method，供医生或药师审核。
```

### 13.2 建议先做窄场景

不要第一版做全科通用。

可以先选：

- 成人 CAP 住院抗感染方案草案。
- 缺血性脑卒中或 TIA 出院二级预防用药方案草案。
- 慢病出院带药优化建议。

### 13.3 输出结构

每条推荐应包含：

```yaml
recommendation:
  drug_or_class:
  purpose:
  dose:
  frequency:
  route:
  duration:
  applies_because:
  avoid_if:
  monitoring:
  case_evidence:
  kb_evidence:
  confidence:
  status: recommended | alternative | insufficient_info | blocked
```

### 13.4 证据策略

高风险策略：

- 每条推荐必须有病例证据。
- 每条推荐必须有 KB 证据。
- 剂量必须有说明书或指南证据。
- 禁忌证判断必须有病例事实支持。
- 肾功能调整必须有肾功能数据和说明书依据。
- 缺关键事实时 block specific recommendation。

### 13.5 默认 execution plan

```yaml
execution_plan:
  max_llm_calls: 12
  max_reasoning_rounds: 1
  allowed_llm_steps:
    - extract_missing_decision_facts
    - run_recommendation_reasoning_units
    - polish_recommendation_language
  forbidden_patterns:
    - direct_prescription_without_evidence
    - final_plan_from_raw_case
    - recursive_agent_loop
  failure_policy:
    missing_diagnosis: blocked
    missing_medication_orders: insufficient_info
    missing_renal_function: block_dose_recommendation
    missing_allergy_history: warn_and_require_review
```

## 14. 随访计划 Method 示例

### 14.1 定位

```text
个性化随访计划生成辅助 Method，供医生、药师或护理团队审核。
```

### 14.2 输入事实

```yaml
required_facts:
  - diagnoses
  - discharge_status
  - discharge_medications
  - abnormal_labs
  - procedures
  - surgeries
  - adverse_events
  - pending_tests
  - followup_plan_existing
```

### 14.3 reasoning units

```yaml
reasoning_units:
  - discharge_readiness_and_followup_applicability
  - diagnosis_based_followup_goals
  - medication_monitoring_plan
  - abnormal_lab_recheck_plan
  - procedure_or_surgery_followup_plan
  - risk_event_warning_plan
  - patient_education_items
  - insufficient_information_check
```

### 14.4 输出结构

```yaml
followup_item:
  time_window:
  department_or_role:
  purpose:
  required_tests:
  medication_monitoring:
  warning_signs:
  case_evidence:
  kb_evidence:
  status:
```

### 14.5 缺信息策略

- 缺出院记录：整体计划 blocked 或 insufficient_info。
- 缺出院带药：用药监测部分 insufficient_info。
- 缺异常检验：复查计划只能基于已有事实，不能猜。
- 缺手术记录：术后随访部分 insufficient_info。

## 15. 病历质控new2 与医保申诉的对比

### 15.1 病历质控new2

它更接近目标形态。

特点：

- 平台原生 seeder。
- clinical_method_bundle。
- declarative pipeline。
- structured reasoning_units。
- facts_contract。
- section_schema。
- report_template。
- KB binding。
- V2 eligibility。
- evidence-constrained runtime。
- 审计落库。

这类 Method 应该成为 golden example。

### 15.2 医保申诉

当前更像探索形态。

特点：

- deep_agent + tool_runtime_v1。
- Python scripts 串联文件处理流程。
- Markdown 判读框架作为参考。
- 脚本解析违规通知、索引病历文本、检索证据、校验申诉依据、组装报告。
- validator 用于防止无证据申诉结论。

它不是错误，而是说明这个任务当时还没平台化。

在新架构里，医保申诉不应因为当前是脚本形态就被排除在 NL 临床方法之外。它应先通过 `insurance_appeal` 或 `custom_clinical_method` 进入通用 Method 路径，再逐步把现有脚本沉淀为这些平台能力：

```yaml
insurance_appeal_method:
  capabilities:
    - parse_insurance_notice
    - extract_violation_items
    - build_case_text_index
    - retrieve_case_evidence
    - retrieve_policy_evidence
    - validate_appeal_basis
    - assemble_appeal_report
  reasoning_units:
    - violation_item_understanding
    - facts_to_prove_generation
    - case_evidence_matching
    - policy_basis_matching
    - appeal_argument_generation
    - evidence_sufficiency_check
```

### 15.3 对比结论

病历质控new2 表示目标形态：

```text
平台能力为主 + Blueprint + Reasoning Units + Evidence Runtime
```

医保申诉表示当前实现里的探索形态：

```text
Deep Agent + Scripts + Markdown Framework + Validator
```

目标不是保留这种分裂，而是让它在 Method Creator 中获得同样的创建、dry-run、publish 路径，同时把脚本能力逐步产品化。

系统需要一个 strategy router，避免 Creator 每次凭感觉选策略。

## 16. Creation Strategy Router

创建任何医疗 Method 前，Creator 必须先生成 creation strategy。

```yaml
creation_strategy:
  pack_format: clinical_method_bundle | deep_agent_bundle | script_bundle | prompt_bundle | hybrid
  why:
  platform_capabilities:
  resource_scripts:
  reference_md:
  user_confirmations:
  validators:
  graduation_path:
```

### 16.1 什么时候用 `clinical_method_bundle`

适合：

- 病历质控
- 用药点评
- 医保审核
- 随访计划
- 个性化用药方案
- 病历分析
- 任何需要审计、证据绑定和结构化 finding 的医疗判断

默认原则：

> 高风险医疗判断默认走 clinical_method_bundle。

### 16.2 什么时候配资源脚本

适合确定性、可测试、可复用的工作：

- 扫描输入文件。
- 解析医保违规通知。
- 建立病历文本索引。
- 搜索候选证据。
- 校验证据 excerpt 是否存在于原文。
- 组装固定格式报告。
- 校验 JSON schema。
- 计算天数、频次、金额、时间线。
- 对文件进行格式转换。

资源脚本不应负责最终临床裁判。

### 16.3 什么时候放 Markdown

适合放：

- 判读框架。
- 输出口径。
- 报告样板。
- 禁止事项。
- 本院规则解释。
- Creator 指南。
- Golden examples。

Markdown 不是执行逻辑，也不能替代 evidence binding。

### 16.4 什么时候用 deep agent

适合研发探索期，而不是生产发布路径：

- 任务还没平台化。
- 输入形式非常杂。
- 需要文件工作区多步骤处理。
- 先验证流程是否成立。

但必须标注：

```yaml
status: exploratory
graduation_path: convert_to_clinical_method_bundle
```

在新的 Medical Method Creator 里，deep agent 不能成为“某个类型暂不支持”的替代路线。即使是新类型，也应先进入 `custom_clinical_method` candidate；deep agent 只能作为能力原型开发方式，最终要沉淀为 capability、resource script、artifact schema 或 reasoning unit。

### 16.5 什么时候只用 prompt 或模板

仅适合低风险文本辅助。

不适合：

- 医疗判断。
- 用药建议。
- 医保结论。
- 病历质控 finding。
- 任何需要证据约束的结论。

## 17. 运行时 LLM 调用治理

### 17.1 问题定义

一次质控出现数百次 LLM 调用，必须区分两种情况。

合理的多调用：

- 大病历分块抽取事实。
- 每次调用输出固定 schema。
- 结果可缓存。
- 不直接形成最终结论。
- 后续有合并、去重、校验。

不合理的多调用：

- 每条规则都重新读全文。
- 每个候选问题单独问一次 LLM。
- agent 自己决定下一步。
- 反复检索、反复总结、反复修正。
- 最终报告来自自由文本拼接。
- 没有调用预算。
- 没有中间产物校验。

### 17.2 每个 Method 必须有 execution plan

```yaml
execution_plan:
  max_llm_calls: 20
  max_reasoning_rounds: 1
  allowed_llm_steps:
    - extract_missing_facts
    - run_reasoning_units
    - polish_report_language
  forbidden_patterns:
    - per_chunk_free_reasoning
    - per_rule_full_case_reasoning
    - recursive_agent_loop
    - final_report_from_raw_case
    - finding_without_evidence
  cache_policy:
    patient_facts: reuse_by_case_hash
    document_sections: reuse_by_case_hash
    kb_retrieval: reuse_by_query_hash
  failure_policy:
    schema_error: retry_once
    missing_evidence: block_finding
    missing_required_section: insufficient_info
```

### 17.3 推荐运行时形态

医疗 Method 运行时应分四层：

#### 第一层：病例预处理层

目标：

- 一次性完成病历解析、分段、基础事实抽取、时间线抽取。

特点：

- 可多次 LLM 分块调用。
- 必须固定 schema。
- 必须可缓存。
- 不直接生成最终 finding。

#### 第二层：候选问题生成层

目标：

- 基于 Method Blueprint 生成候选检查项。

特点：

- 尽量规则化和确定性。
- 不让 LLM 自由发现所有问题。

例如病历质控可以先生成 checklist：

- 是否有入院记录。
- 主诉和现病史是否匹配。
- 诊断依据是否充分。
- 手术记录是否齐全。
- 出院诊断和出院医嘱是否一致。
- 用药是否缺少适应证、禁忌证或监测依据。

#### 第三层：受控 reasoning units 层

目标：

- 每个 reasoning unit 只看必要 facts 和 sections。
- 输出固定 schema。
- 有证据要求。
- 有缺信息策略。
- 有最多调用次数。

#### 第四层：证据绑定与报告层

目标：

- 绑定 evidence。
- 检查 evidence integrity。
- 生成报告。

要求：

- 报告不能创造新 finding。
- 缺证据的非 insufficient_info finding 必须 blocked。

### 17.4 运行时禁止模式

医疗 Method 运行时应禁止：

- agent 自由循环。
- 无预算 LLM 调用。
- 每条规则全病历重读。
- 无 schema 的中间输出。
- 从 raw case 直接生成 final report。
- 没有 evidence binding 的 finding。
- 靠 Markdown 说明替代 runtime guardrail。

## 18. 弱模型适配

### 18.1 弱模型适合做什么

弱模型适合：

- 从固定枚举里选择。
- 填结构化字段。
- 根据给定证据判断是否满足条件。
- 在小上下文中完成一个 reasoning unit。
- 把已经确认的 finding 改写成报告语言。

### 18.2 弱模型不适合做什么

弱模型不适合：

- 自己设计完整流程。
- 自己选择工具。
- 自己维护全局状态。
- 从几百页病历里自由发现所有问题。
- 多轮递归修正。
- 无 schema 输出。
- 自己保证证据完整性。

### 18.3 适配原则

```yaml
weak_model_policy:
  use_bounded_choices: true
  require_structured_output: true
  minimize_free_text_reasoning: true
  split_into_small_units: true
  forbid_agent_loop: true
  retry_limit: 1
  validation_required: true
  fallback_on_failure: blocked_or_insufficient_info
```

### 18.4 创建阶段适配

弱模型 Creator 不应该自由写 Method。

应该让它：

- 选择 archetype。
- 从 catalog 中选 capability。
- 补 clinical intent。
- 补 include/exclude scope。
- 补 reasoning unit 草稿。
- 根据 validator 反馈修正。

不应该让它：

- 自己发明 runtime。
- 自己写复杂脚本。
- 自己决定是否需要 evidence binding。
- 自己绕过平台能力。

### 18.5 执行阶段适配

弱模型执行时：

- 每个 prompt 输入要短。
- 每次只完成一个 reasoning unit。
- 输出必须是 JSON/Pydantic schema。
- 失败最多 retry once。
- 不通过 validator 就 blocked 或 insufficient_info。

## 19. Validator 和发布门禁

每个医疗 Method 发布前必须通过门禁。

### 19.1 Blueprint schema validation

检查：

- 必填字段是否存在。
- task_archetype 是否合法。
- clinical_domain 是否合法。
- required_facts 是否来自 catalog。
- required_sections 是否来自 section catalog。
- enabled_capabilities 是否存在。
- reasoning_units 是否有输入输出 schema。

### 19.2 Evidence policy validation

检查：

- 非 insufficient_info finding 是否要求 evidence。
- 高风险建议是否同时要求 case evidence 和 KB evidence。
- 剂量、禁忌证、疗程是否要求 drug label 或 guideline。
- 缺证据时是否有 block 规则。

### 19.3 Execution plan validation

检查：

- 是否声明 max_llm_calls。
- 是否声明 max_reasoning_rounds。
- 是否禁止 recursive agent loop。
- 是否禁止 final report from raw case。
- 是否有 cache policy。
- 是否有 failure policy。

### 19.4 Capability availability check

检查：

- 所有声明能力是否存在。
- runtime 是否支持该能力。
- 所需 extension facts 是否已注册。
- KB scope 是否存在。

### 19.5 Weak model compatibility check

检查：

- 是否存在过长 prompt。
- 是否存在自由文本输出。
- 是否存在无 schema reasoning。
- reasoning units 是否过大。
- 是否依赖模型自主工具选择。

### 19.6 Dry run

使用测试病例运行：

- 应产出预期 finding。
- 不应产出无证据 finding。
- 缺信息病例应 insufficient_info。
- 超预算应失败。
- schema 错误应被 validator 捕获。

## 20. 与当前代码的关系

以下是从当前代码中已经看到的近似基础。

### 20.1 已有运行时能力

现有代码中已经存在一些可作为能力目录底层实现的模块：

- `backend/app/graph/workflow.py`
- `backend/app/skills_runtime/pipeline_contracts.py`
- `backend/app/graph/nodes/extract_patient_facts.py`
- `backend/app/graph/nodes/extract_clinical_facts_v1.py`
- `backend/app/graph/nodes/build_document_sections.py`
- `backend/app/graph/nodes/build_extension_facts.py`
- `backend/app/graph/nodes/derive_skill_views.py`
- `backend/app/graph/nodes/retrieve_evidence.py`
- `backend/app/graph/nodes/bind_evidence.py`
- `backend/app/graph/nodes/run_reasoning_units.py`
- `backend/app/services/clinical_method_bundle_service.py`
- `backend/app/services/skill_normalizer/pipeline.py`
- `backend/app/blueprint/mappings.py`
- `backend/app/blueprint/validator.py`

### 20.2 现有能力的问题

它们更多是 runtime implementation，而不是 Creator-facing catalog。

需要补：

- 能力 manifest。
- 创建时推荐逻辑。
- 能力和 archetype 的映射。
- 弱模型可用性说明。
- 证据行为说明。
- 缓存行为说明。

### 20.3 NL authoring 的演进

当前 NL authoring 可以保留，但需要升级：

当前：

```text
NL → intent → blueprint draft → compile → preview/publish
```

目标：

```text
NL
→ intent parse
→ clinical archetype resolve
→ capability recommend
→ method blueprint draft
→ execution plan draft
→ validator
→ preview
→ user confirmation
→ publish
```

## 21. 推荐落地阶段

### Phase 0：只做文档和评审

目标：

- 对齐概念。
- 不改 runtime。
- 先让 Claude、Codex、人类开发者都理解目标。

产物：

- 本计划文档。
- Claude 评审意见。
- 最终版架构设计文档。

验收：

- 评审人能清楚区分 skill、Method、Blueprint、Capability、Archetype、Execution Plan。
- 对病历质控new2和医保申诉的策略差异有一致判断。

### Phase 1：建立 Creator Context Pack

产物：

- `MEDICAL_METHOD_CREATOR_BOOTSTRAP.md`
- `MEDICAL_CAPABILITY_CATALOG.yaml`
- `CLINICAL_ARCHETYPE_LIBRARY.yaml`
- `METHOD_BLUEPRINT_SCHEMA.md`
- `EVIDENCE_POLICY_TEMPLATES.yaml`
- `INSUFFICIENT_INFO_POLICY_TEMPLATES.yaml`

验收：

- Creator 可以基于这些文件解释如何创建脑卒中用药点评 Method。
- Creator 可以解释医保申诉为什么当前代码形态偏 exploratory，但在新架构中应先进入通用 Method 路径，再逐步把现有脚本沉淀成领域能力。

### Phase 2：梳理已有能力目录

目标：

- 把已有 runtime nodes/services 映射成 capability manifest。

产物：

- 能力 ID 列表。
- 每个能力的输入输出。
- runtime 映射。
- 适用 archetype。
- non-goals。
- evidence behavior。

验收：

- 创建病历质控、用药点评、随访计划时可以自动推荐能力。

### Phase 3：定义 Method Blueprint schema 和 validator

目标：

- 不允许医疗 Method 以自由 prompt 方式发布。

产物：

- Blueprint schema。
- Evidence policy validator。
- Execution plan validator。
- Capability availability validator。

验收：

- 缺 execution_plan 的医疗 Method 不能发布。
- 缺 evidence_policy 的医疗 Method 不能发布。
- 引用不存在 capability 的 Method 不能发布。

### Phase 4：升级 NL authoring

目标：

- 从 NL 规则编译器升级为 Method Creator。

新增步骤：

- archetype resolver。
- capability recommender。
- domain variant resolver。
- execution plan generator。
- weak model compatibility check。

验收：

- 用户只写一句需求，也能生成完整草稿。
- 用户只需要确认差异，不需要从 0 写。

### Phase 5：运行时 LLM 调用治理

目标：

- 控制 LLM 调用次数和自由度。

产物：

- execution_plan runtime enforcement。
- max_llm_calls 统计。
- max_reasoning_rounds enforcement。
- cache policy enforcement。
- forbidden patterns 检查。
- 中间产物审计。

验收：

- 一次病历质控不会出现无预算的数百次自由推理调用。
- 多次调用只允许发生在受控的分块抽取或明确 reasoning units 中。
- 超预算时 Method fail closed。

### Phase 6：医保申诉领域优化

目标：

- 在“已经可以用通用 Method 路径创建 / dry-run / publish”的基础上，把医保申诉从 deep_agent exploration 优化为更强的平台原生 Method。

步骤：

1. 保留现有脚本作为确定性能力原型。
2. 抽象 `parse_insurance_notice` capability。
3. 抽象 `retrieve_case_evidence_for_appeal` capability。
4. 抽象 `retrieve_policy_evidence` capability。
5. 抽象 `validate_appeal_basis` capability。
6. 定义 `insurance_appeal_method` archetype。
7. 定义 reasoning units。
8. 接入 evidence binding 和 runtime audit。

验收：

- 医保申诉的生产路径不再依赖自由 deep_agent 流程。
- 每个申诉观点都有病例证据和政策依据。
- 缺证据观点 blocked 或 insufficient_info。

### Phase 7：Golden Examples 和回归集

目标：

- 用样例防止 Creator 退化。

产物：

- 病历质控 Method golden example。
- 脑卒中用药点评 golden example。
- CAP 用药点评 golden example。
- 随访计划 golden example。
- 个性化用药方案 golden example。
- 医保申诉 golden example。

验收：

- Creator 生成的新 Method 能与 golden examples 风格一致。
- Validator 能捕获常见错误。

## 22. 非目标

本计划不建议立刻做：

- 全科通用自动诊疗方案生成。
- 自动处方。
- 完全替代医生或药师审核。
- 让 LLM 自主选择所有工具。
- 每个 skill 自带一套独立 runtime。
- 仅靠 prompt 解决医疗证据约束。

## 23. 关键设计原则

### 23.1 Method 不是 Prompt

医疗 Method 不是一段长 prompt。

它是：

- Blueprint
- Capability selection
- Reasoning units
- Evidence policy
- Execution plan
- Output contract
- Tests

### 23.2 能力提前存在，Method 只选择和配置

Creator 不应该每次重新实现：

- PDF 解析
- 病历事实抽取
- 文书分段
- KB retrieval
- evidence binding
- report rendering

这些应该是平台能力。

### 23.3 临床差异进入 Blueprint

同样是用药点评，不同疾病的差异必须结构化表达。

### 23.4 LLM 只做受控判断

LLM 不负责自由流程控制。

### 23.5 缺信息要显式表达

不能因为缺信息而猜测。

### 23.6 缺证据要 fail closed

非 insufficient_info finding 缺证据必须 blocked。

### 23.7 弱模型优先

架构要假设运行时模型不够强。

如果弱模型也能稳定执行，强模型只会更好。

## 24. 需要 Claude 重点挑战的问题

请 Claude 重点挑战这些点：

1. Capability Catalog 是否会过度抽象？第一版通用能力集应该覆盖哪些最小能力，才能让所有医疗类型都能跑通？
2. Archetype Library 不再限制在 3 类时，generic contract 如何避免变成空泛 prompt？
3. execution_plan 的 `max_llm_calls` 应该是硬限制还是软告警？
4. 对大病历分块抽取，如何区分合理多调用和不合理多调用？
5. 医保申诉是否可以先以 artifact + generic evidence contract 进入平台，而不是继续保持 deep_agent 独立路线？
6. Method Blueprint 是否应该直接进入数据库结构，还是先作为文件/JSON bundle？
7. 弱模型兼容性检查如何量化？
8. Creator Context Pack 应该放在 repo 文档、skill template，还是数据库配置里？
9. Golden examples 应该由真实 skill 反向生成，还是手工设计？
10. 如何避免 Creator 生成过多 reasoning units，导致运行时又变复杂？
11. 当前 `skill_normalizer` 是否适合作为升级入口？
12. 在用户要求所有类型放开的前提下，publish gate 应如何做到“类型不拦截、质量强拦截”？
13. 对 `医保申诉` 这类政策任务，policy evidence 与 clinical evidence 是否应该分两套 evidence contract？
14. 个性化用药方案开放后，是否需要默认 `human_review_required=true` 和更高证据门槛？
15. 随访计划开放后，artifact schema 和 finding schema 应如何并存？
16. Portable Skill Package 是否应该成为发布后的标准交付物，而不是只作为导入来源。
17. 离线环境缺少 KB 文档时，导入应该允许 staged 但禁止 publish，还是直接拒绝 materialize？
18. package_hash、method_compile_hash、snapshot_digest 三者如何分工，才能同时支持备份、离线迁移和运行审计？

## 25. 建议的 MVP

为了避免一次做太大，同时又满足“不能只支持 `chart_qc_case_review`”的产品要求，MVP 不应再定义为“只开放少数类型”。新的 MVP 应定义为：

> 所有注册医疗 Method 类型都能进入统一创建、持久化、dry-run、publish 流程；未注册但可识别为医疗任务的新类型进入 `custom_clinical_method` candidate 路径，补齐 `method_type_manifest` 后进入同一流程。差异由 archetype、domain、capability、evidence_policy 和 execution_plan 表达，而不是由硬编码 review_type 白名单决定。

因此，MVP 的重点不是“一次只做一个病种”，而是先搭出一个通用 Method Authoring Contract，让不同类型都能用同一个底座跑起来。

### MVP 范围

MVP 第一版不应再靠硬编码 review_type 白名单决定开放范围，而应开放 Method Type Registry 中的所有医疗 archetype。第一版 registry 至少应包含：

- `chart_qc_case_review`
- `medication_review`
- `insurance_audit`
- `insurance_appeal`
- `case_analysis`
- `followup_plan`
- `personalized_medication_plan`

这个列表是最低注册集，不是新的发布白名单。后续新增“围手术期抗凝管理”“肿瘤化疗用药点评”“慢病复诊计划”“医保审核”等类型时，正确方式不是再改一个 supported tuple，而是新增或更新 `method_type_manifest`，让它自动进入同一条通用创建链路。

对于 Creator 识别出的新类型，如果 registry 还没有正式条目，也不应直接回到脚本流。应进入 `custom_clinical_method` 暂存路径：

```yaml
method_type:
  id: custom_clinical_method
  proposed_name: 围手术期抗凝管理
  can_create: true
  can_persist_draft: true
  can_dryrun: true
  can_publish_if_validated: false
  publish_blocker:
    - missing_method_type_manifest
```

用户或管理员补全 `method_type_manifest` 后，它就从 custom candidate 毕业为正式注册类型。这样“类型开放”不会退化成“任意 prompt 发布”，但也不会再把系统卡死在 `chart_qc_case_review`。

对于尚未深度领域化的场景，不应显示为“不支持”，而应进入通用能力集：

```yaml
support_level:
  generic_supported: true
  domain_optimized: false
  production_allowed_if_validated: true
```

也就是说：

- 可以创建。
- 可以持久化 draft。
- 可以 dry-run。
- 可以 publish。
- 但如果缺少领域专用事实或证据，具体 finding / recommendation 必须 `insufficient_info` 或 `blocked`。

MVP 需要提供一个通用核心能力集：

- build_document_sections
- extract_patient_facts
- extract_clinical_facts
- build_extension_facts
- derive_skill_views
- retrieve_evidence
- bind_evidence
- run_reasoning_units
- render_structured_report
- audit_persist

MVP 至少需要覆盖这些 golden examples：

- 病历质控new2
- 脑卒中用药点评
- CAP 用药点评
- 随访计划
- 个性化用药方案
- 医保申诉

MVP 至少需要这些 validator：

- evidence_policy_validator
- capability_availability_validator
- package_manifest_validator
- package_dependency_validator
- offline_import_compatibility_validator
- execution_plan_validator
- generic_authoring_contract_validator
- dryrun_assertion_validator
- output_contract_validator
- weak_model_compatibility_validator

### MVP 验收

用户输入：

```text
我要创建一个社区获得性肺炎用药点评 skill
```

系统能生成：

- task_archetype: medication_review
- clinical_domain: infection.cap
- 推荐 capabilities
- required_facts
- required_sections
- reasoning_units
- evidence_policy
- insufficient_info_policy
- execution_plan
- 用户确认清单

并能明确告诉用户：

- 哪些是系统自动给出的。
- 哪些需要用户确认。
- 哪些使用通用支持。
- 哪些已经领域优化。
- 哪些缺少专用事实会在运行时降级为 `insufficient_info`。
- 发布前需要通过哪些 dry-run assertion。
- 该 Method 能导出为 `.skill.zip`，并在离线环境导入后保持 method_compile_hash / package_hash 可校验。
- 离线导入时，如果目标环境缺少 capability、Method type manifest、KB 依赖或资源脚本依赖，必须在 Package Studio 显示为 blocking / warning / info。

新的 MVP 不允许出现这种状态：

```text
该类型不是 chart_qc_case_review，因此不能持久化、不能 dry-run、不能发布。
```

允许出现的是：

```text
该类型已进入通用医疗 Method 路径；
当前缺少 infection_facts_v1，因此 CAP 严重程度、病原学覆盖、药敏降阶梯等判断只能在证据不足时返回 insufficient_info / blocked；
通过 dry-run 和 evidence gate 后仍可发布，但会标记 support_level=generic_supported。
```

## 26. 最终目标状态

完成后，医疗 skill 创建和执行应变成：

```text
用户自然语言描述
→ Creator 读取 Context Pack
→ 识别 Archetype 和 Clinical Domain
→ 推荐能力
→ 生成 Method Blueprint 草稿
→ 生成 Execution Plan 草稿
→ Validator 检查
→ 用户确认差异
→ Dry Run
→ 发布
→ Runtime 按计划执行
→ Evidence Binding
→ Guardrails
→ Auditable Report
```

而不是：

```text
用户自然语言描述
→ LLM 自由写一个 skill
→ skill 自己决定怎么跑
→ 中间数百次 LLM 调用
→ 输出不可控报告
```

## 27. 最后总结

这次讨论的核心不是“怎么写一个更好的 skill”，而是：

> 如何让医疗类 skill 永远不再只是 skill，而是受证据约束、受运行计划控制、能被弱模型稳定执行、能被平台审计的 Medical Method。

最重要的结构性改变有四个：

1. **创建前有上下文**

   Creator 必须先理解系统架构、能力目录、证据规则和禁止事项。

2. **创建中有 Blueprint**

   临床意图、事实需求、推理单元、证据策略、缺信息策略都结构化表达。

3. **执行时有 Execution Plan**

   LLM 调用、缓存、失败、重试、禁止模式都受控。

4. **发布前有 Validator**

   不符合证据约束、能力约束、运行约束的医疗 Method 不允许发布。

最终原则再次强调：

> 医疗判断放 Method Blueprint，确定性处理放脚本，说明和样例放 Markdown，已有底座放平台工具，LLM 只在受约束的位置做结构化判断。

## 28. 补充：基于现有 `NL 临床方法` 入口继续演进

本节补充一个关键落点：

> 这套 Medical Method Creator 架构不应该另起一个新入口，而应该优先基于当前 `http://127.0.0.1:3000/skill-studio` 中的 `NL 临床方法` 入口继续演进。

原因不是“省事”，而是当前代码已经具备一条较完整的雏形链路：

```text
/skill-studio
→ /skills/nl-author
→ /skill-normalize/preview
→ /skill-normalize/revise
→ /skill-normalize/dryrun
→ /skill-normalize/dryrun-approve
→ /skill-normalize/publish
→ clinical_case runtime
```

这条链路已经包含医疗 Method Creator 需要的若干关键概念：

- 自然语言输入。
- 来源绑定。
- preview。
- revise。
- dry-run。
- approve。
- publish gate。
- `authoring_source=nl_clinical_method_authoring_v1`。
- `runtime_adapter=clinical_case`。
- `method_version`。
- `method_compile_hash`。
- `section_schema`。
- `facts_contract`。
- `reasoning_schema`。
- `run_reasoning_units`。
- evidence binding。

因此，正确路线是：

```text
不要重做一个 Medical Method Studio。
不要在通用 AI 对话创建入口里继续扩医疗能力。
不要让 Codex/Claude 继续绕过已有 NL authoring 直接写 skill。
应该把现有 NL 临床方法入口升级成 Method Creator 主入口。
```

### 28.1 当前代码调研结论

本节记录当前代码事实，避免计划停留在概念层。

#### 28.1.1 Skill Studio 入口

前端入口位于：

```text
frontend/src/app/(admin)/skill-studio/page.tsx
```

当前 `STUDIO_SHORTCUTS` 已包含：

```text
NL 临床方法 → /skills/nl-author
```

同一页面当前还有：

- 提示词编辑器。
- AI 对话创建。
- 流程编辑器。
- 病历工作台。
- NL 临床方法。

产品判断：

- 不需要新开 `/medical-method-studio`。
- 可以继续使用 `/skills/nl-author` 作为实际页面。
- 后续可以把入口文案从 `NL 临床方法` 逐步改成 `医疗 Method Creator` 或 `NL 医疗 Method`。
- 如果要更突出，可以在 `/skill-studio` 首页把它从 shortcut 提升成临床区的一级卡片，但路由不必变。
- `病历工作台` 不应继续和 `NL 临床方法` 作为两个平级的“新建医疗 skill”入口展示。更准确的关系是：`NL 临床方法` 负责创建，`病历工作台` 负责编辑、精修、调试和维护。
- 长期建议把 `病历工作台` 改名为 `临床方法工作台`，避免用户以为它只服务病历质控或 chart_qc。

建议的用户心智：

```text
我要新建医疗方法 → NL 临床方法 / 医疗 Method Creator
我要维护已有方法 → 临床方法工作台
我要细调章节、facts、reasoning units、KB、dry-run → 临床方法工作台
```

进一步说，`/skill-studio` 首页也需要从“多个平级按钮”调整为清晰的信息架构。建议四大区：

```text
1. 创建通用技能
2. 创建 / 管理临床方法
3. 编排流程
4. 导入 / 离线部署
```

其中 `创建 / 管理临床方法` 内部再区分：

```text
新建临床方法 → /skills/nl-author
管理已有临床方法 → /skill-studio/chart
```

这样不是删除入口，而是把入口关系讲清楚。

#### 28.1.2 NL Authoring 前端页面

页面位于：

```text
frontend/src/app/(admin)/skills/nl-author/page.tsx
```

当前页面已经具备完整创作闭环：

```text
输入 NL 方法描述
→ 绑定来源
→ 生成 Preview
→ Review 类型确认
→ Warnings
→ Dry-run 与发布
```

当前页面状态包括：

- `nlDescription`
- `source`
- `previewResponse`
- `reviewTypeValue`
- `dryrunResult`
- `dryrunDetail`
- `approvedAt`
- `methodVersion`
- `releaseNote`
- `publishOutcome`

这说明当前页面已经不是普通表单，而是一个完整 authoring workbench。后续应增强它的中间语义，而不是重建 UI。

#### 28.1.3 当前前端类型限制

类型定义位于：

```text
frontend/src/app/(admin)/skills/nl-author/types.ts
```

当前前端展示的 `NL_ALLOWED_REVIEW_TYPES` 包括：

```text
chart_qc_case_review
medication_analysis_case_review
stroke_medication_review
pneumonia_medication_review
ppi_medication_review
antibiotic_medication_review
```

但真正支持 dry-run / publish 的只有：

```text
NL_AUTHORING_SUPPORTED_REVIEW_TYPES = ["chart_qc_case_review"]
```

前端注释已经说明：

- 其他 review type 只是让 UX 展示“将来会支持什么”。
- 选择它们会生成不可发布 preview。
- 后端会跳过 draft 持久化，所以 dry-run 不可用。

这与后端限制一致。

但新的产品要求是：

> 不能继续让 `chart_qc_case_review` 成为唯一可 dry-run / publish 的 NL 临床方法类型。

因此，前端类型限制需要从“双列表：allowed vs supported”改成从 Method Type Registry 读取。示例结构如下：

```yaml
registered_method_types:
  - chart_qc_case_review
  - medication_review
  - insurance_audit
  - insurance_appeal
  - case_analysis
  - followup_plan
  - personalized_medication_plan

support_level:
  generic_supported: true
  domain_optimized: true | false
```

这里的 `registered_method_types` 是动态注册表，不是前端写死的枚举。前端可以缓存展示，但发布判断必须以后端 registry、generic contract 和 validator 为准。

UI 不再告诉用户“当前 review 类型暂不支持 NL dryrun，请改回 chart_qc_case_review”，而是告诉用户：

- 当前类型走 generic clinical method contract。
- 哪些领域能力尚未优化。
- 哪些判断会因为缺少领域事实或证据而自动 `insufficient_info` / `blocked`。
- 通过通用 dry-run assertion 后可以 publish。

#### 28.1.4 后端 API

后端入口位于：

```text
backend/app/api/v1/skill_normalizer.py
```

当前 API：

```text
POST /skill-normalize/preview
POST /skill-normalize/revise
GET  /skill-normalize/fixtures
POST /skill-normalize/dryrun
POST /skill-normalize/dryrun-approve
POST /skill-normalize/publish
```

这套 API 名字还是 `skill_normalizer`，但实际语义已经接近 `method_creator`。

后续建议：

- 保留现有 API 兼容。
- 可以新增 v2 API，例如 `/method-creator/preview`，内部复用并逐步替换。
- 不建议直接删除 `/skill-normalize`，因为当前前端、测试和 publish gate 已经依赖它。

#### 28.1.5 当前 Normalizer Pipeline

核心逻辑位于：

```text
backend/app/services/skill_normalizer/pipeline.py
```

当前 preview 链路：

```text
parse_intent(nl_description)
→ bind_source(source)
→ generate_blueprint_draft(intent, source)
→ validate_blueprint_draft(draft)
→ to_blueprint_ir(draft)
→ compile_blueprint(ir)
→ validate_compiled_schema(reasoning_schema)
→ render_preview(reasoning_schema)
→ persist draft if supported review_type
```

这正是可以升级成 Medical Method Creator 的骨架。

但当前有一个非常关键的硬限制：

```python
NL_AUTHORING_SUPPORTED_REVIEW_TYPES = ("chart_qc_case_review",)
```

代码注释说明：

- 当前 NL authoring V1 只为 `chart_qc_case_review` 提供 `section_schema / facts_contract / report_template` 预设。
- medication review 等类型没有这些预设。
- 如果强行 dry-run，`build_document_sections` 会退化，`run_reasoning_units` 会看不到有效章节和文本。
- 因此后端直接限制为只支持病历质控。

这条限制在 V1 是合理的 fail closed，但在目标形态中不能继续作为类型开放策略。否则系统会永远只有病历质控走平台，其他医疗任务继续被迫走脚本或 deep_agent。

新的正确演进方式是：

```text
先建立 generic clinical method contract，
让所有 registered medical method types 都能持久化、dry-run、publish；
再逐步补齐 domain-specific presets / facts / fixtures / validators，
把 support_level 从 generic_supported 提升为 domain_optimized。
```

也就是说：

- 删除或绕开 chart_qc-only persistence gate。
- 不再靠 `NL_AUTHORING_SUPPORTED_REVIEW_TYPES` 决定类型是否能进入流程。
- 用通用 section schema / facts contract / report template 保证最低可运行。
- 用 evidence_policy / execution_plan / dry-run assertion 保证安全。
- 用 domain_optimization_gaps 提醒当前还缺哪些专病能力。

#### 28.1.6 当前 Review Type 推断

当前推断逻辑位于：

```text
backend/app/services/skill_normalizer/ir_generator.py
```

当前 `infer_review_type` 是关键词逻辑：

- 病历质控、质量、规范、完整性、格式 → `chart_qc_case_review`
- 用药分析、合理性、综合评估、全量用药 → `medication_analysis_case_review`
- 脑卒中、卒中 → 候选 `stroke_medication_review`
- 肺炎 → 候选 `pneumonia_medication_review`
- PPI、质子泵 → 候选 `ppi_medication_review`
- 抗菌药、抗生素 → 候选 `antibiotic_medication_review`

这个逻辑可以作为 V1 fallback，但不足以支撑 Method Creator。

升级目标：

```text
infer_review_type
→ resolve_method_classification
→ task_archetype + clinical_domain + risk_level + creation_strategy
```

例如：

```yaml
task_archetype: medication_review
clinical_domain: infection.cap
legacy_review_type: pneumonia_medication_review
creation_strategy: clinical_method_bundle
```

#### 28.1.7 当前 Blueprint 编译器

当前编译器位于：

```text
backend/app/blueprint/compiler.py
```

当前模型：

```text
BlueprintDraft.clinical_lines
→ BlueprintIR.clinical_lines
→ one clinical line compiles to one reasoning_unit
```

每个 unit 包含：

- `unit_id`
- `unit_name`
- `unit_type=review`
- `task_template`
- `policy_notes`
- `section_selectors`
- `fact_selectors`
- `checkpoints`
- `completion_policy`
- optional `preconditions`

当前 `completion_policy` 已有：

```yaml
all_checkpoints_required: true
allow_insufficient_info: true
missing_evidence_action: downgrade_to_insufficient
```

这与未来 Method Blueprint 的思想一致，但还缺：

- `clinical_domain`
- `task_archetype`
- `enabled_capabilities`
- `enabled_extensions`
- `evidence_policy`
- `insufficient_info_policy`
- `execution_plan`
- `weak_model_policy`
- `source_policy`
- `test_policy`

所以不是推翻 compiler，而是把它作为 V1 adapter：

```text
MethodBlueprintV2
→ normalize to reasoning_schema
→ existing run_reasoning_units can continue执行
```

#### 28.1.8 当前 Mapping 白名单

当前映射位于：

```text
backend/app/blueprint/mappings.py
backend/app/blueprint/validator.py
```

当前 section 映射覆盖：

- 医嘱单
- 病程记录
- 出院小结/出院记录
- 护理记录
- 影像报告
- 检验报告
- 检查检验报告
- 入院记录

当前 fact 映射覆盖：

- 用药清单
- 用药时间线
- 用药变更记录
- 诊断列表
- 手术/操作记录
- 不良事件
- 检验结果
- 随访计划
- 出院带药
- 卒中分型
- 房颤状态
- 消化道出血事件

这解释了为什么现在用药点评、CAP、随访计划只能有限表达。

Method Creator 不应该让 LLM 乱造 fact path。扩展事实必须先进入 catalog 和 validator。

#### 28.1.9 当前 Authoring Preset

当前 authoring preset 逻辑位于：

```text
backend/app/services/skill_authoring_service.py
```

当前默认 preset 只有：

```yaml
chart_qc_case_review:
  section_schema_id: inpatient_cn_base_v1
  facts_contract_id: chart_qc_inpatient_v1
  report_template_id: chart_qc_inpatient_v1
```

`resolve_default_authoring_preset_refs` 对非 chart_qc 返回 `None`。

这就是 NL authoring 当前只能发布病历质控的直接原因。

要让 CAP 用药点评达到 `domain_optimized`，不是只改下拉框，而是至少要补：

```yaml
pneumonia_medication_review:
  section_schema_id: inpatient_cn_base_v1
  facts_contract_id: pneumonia_medication_review_v1
  report_template_id: medication_review_v1
  enabled_extensions:
    - document_structure_facts_v1
    - medication_context_facts_v1
    - infection_facts_v1
```

其中 `infection_facts_v1` 当前不存在，需要先建。

但注意：这不应再成为 CAP 类型能否创建、dry-run、publish 的前置条件。新的策略是：

```yaml
pneumonia_medication_review:
  generic_contract:
    section_schema_id: inpatient_cn_base_v1
    facts_contract_id: generic_clinical_facts_contract_v1
    report_template_id: generic_finding_report_template_v1
  support_level: generic_supported
  domain_optimization_gaps:
    - infection_facts_v1
    - pneumonia_medication_review_v1
```

CAP 专用 facts_contract 和 `infection_facts_v1` 决定“能不能做得深”，不决定“能不能进入 Method Creator 流程”。

#### 28.1.10 当前 Extension Facts

当前 extension facts registry 位于：

```text
backend/app/chart_platform/presets/facts/registry.json
```

当前已有：

- `document_structure_facts_v1`
- `medication_context_facts_v1`
- `gastro_facts_v1`
- `neurology_facts_v1`

当前缺：

- `infection_facts_v1`
- `renal_hepatic_facts_v1`
- `cardiology_facts_v1`
- `insurance_notice_facts_v1`
- `followup_planning_facts_v1`

这意味着：

- 脑卒中用药点评可以较快达到 `domain_optimized`，因为已有 `neurology_facts_v1`。
- PPI/消化场景可以较快达到 `domain_optimized`，因为已有 `gastro_facts_v1`。
- CAP 用药点评在补 `infection_facts_v1` 前先以 `generic_supported` 运行。
- 医保申诉在补 `insurance_notice_facts_v1` 前先以 artifact + generic evidence contract 运行。
- 随访计划在补 `followup_planning_facts_v1` 前先以 generic plan artifact 运行。

#### 28.1.11 当前 Clinical Method Bundle

当前 bundle 服务位于：

```text
backend/app/services/clinical_method_bundle_service.py
```

它已经定义：

```text
CLINICAL_METHOD_BUNDLE_TYPE = "clinical_method_bundle"
CLINICAL_CASE_RUNTIME_ADAPTER = "clinical_case"
CLINICAL_EVENT_RUNTIME_ADAPTER = "clinical_event"
```

并提供：

- `build_clinical_method_bundle`
- `extract_clinical_method_components`
- `resolve_clinical_runtime_context`
- deterministic hint policy normalization

这说明平台已经有较正确的 bundle 方向。

但当前 NL authoring 持久化时主要写 legacy fields：

- `section_schema_json`
- `facts_contract_json`
- `report_template_json`
- `reasoning_schema_json`
- `authoring_meta_json`

而不是像 chart_studio 那样明确写：

- `runtime_bundle_json`
- `authoring_bundle_json`

后续 Medical Method Creator 应逐步改成：

```text
NL preview / publish 生成 clinical_method_bundle，
并把 bundle 写入 runtime_bundle_json / authoring_bundle_json。
legacy fields 可继续同步写，作为兼容。
```

#### 28.1.12 当前 Runtime 加载

当前 runtime 加载位于：

```text
backend/app/graph/nodes/load_skill_version.py
```

加载顺序已经支持：

```text
runtime_bundle_json
→ authoring_bundle_json
→ section_schema_json / facts_contract_json / report_template_json / reasoning_schema_json
→ resolve_clinical_runtime_context
```

如果存在 reasoning_schema：

```text
skill_meta_bundle[review_type]["reasoning_mode"] = "platform_prompt"
skill_meta_bundle[review_type]["reasoning_schema"] = reasoning_schema
```

这说明只要 NL authoring 写入更完整的 `clinical_method_bundle`，runtime 侧已经有入口可以消费它。

#### 28.1.13 当前 Pipeline Block Contract

当前 pipeline contract 位于：

```text
backend/app/skills_runtime/pipeline_contracts.py
```

它已经定义了很多能力级节点：

- `parse_pdf`
- `chunk_documents`
- `build_document_sections`
- `extract_patient_facts`
- `extract_clinical_facts_v1`
- `build_extension_facts`
- `derive_skill_views`
- `load_skill_version`
- `pre_retrieve_kb`
- `run_reasoning_units`
- `retrieve_evidence`
- `bind_evidence`
- `catalog_evaluate`
- `generate_report`
- `persist_finding`
- `audit_persist`
- `finalize_run`

这正是 Capability Catalog 的代码基础。

第一版 Capability Catalog 不应该从零写，而应该从 `_CONTRACTS` 派生，再补 Creator-facing 描述。

#### 28.1.14 当前 Dry-run Gate

当前 dry-run 逻辑位于：

```text
backend/app/services/skill_normalizer/dryrun_service.py
```

已有安全点：

- draft 必须未发布。
- draft 必须是 `authoring_source=nl_clinical_method_authoring_v1`。
- V1 当前要求 review_type 在 `NL_AUTHORING_SUPPORTED_REVIEW_TYPES`，但目标形态必须移除这条 chart_qc-only 限制。
- dry-run 使用 fixture。
- selected skill snapshot 固定 draft version，而不是加载最新 published。
- run_purpose 固定为 `authoring_dryrun`。
- approve 时检查 run 属于当前 skill。
- approve 时检查 selected_skills_json 包含当前 draft_version_id。
- approve 时拒绝 `final_outcome in {blocked, insufficient_info}`。
- approve 时拒绝 system fallback-only finding。

这些设计应该保留。

但当前有一个非 chart_qc 扩展的阻塞点：

```text
approve_dryrun 当前要求 qc_run 存在，
且 qc_run.execution_path == v2_declarative，
且 qc_run.status == succeeded。
```

这对病历质控是合理的，但对 medication_review、insurance_appeal、followup_plan 未必成立。

因此，放开所有类型的第一优先级不是补某一个病种 preset，而是先把 dry-run approve 从 `qc_run` 专属门禁升级为通用 Method run 门禁：

```text
all clinical_method:
  检查 method_run_assertion / findings / evidence_links / unit_outcomes / artifacts / llm budget

chart_qc:
  额外检查 qc_run v2_declarative

other clinical_method:
  不依赖 qc_run
```

否则，哪怕 CAP 用药点评能够 dry-run，也会在 approve 被 chart_qc 专属逻辑卡住。

#### 28.1.15 当前 Publish Gate

当前 publish gate 位于：

```text
backend/app/services/skill_normalizer/publish_gate.py
```

已有门禁：

- `authoring_source` 必须是 NL authoring。
- `review_type` 必须在 ALLOWED。
- V1 当前要求 `review_type` 必须在 NL supported；目标形态必须移除此类型白名单，改为 generic Method validator。
- `runtime_adapter` 必须是 `clinical_case`。
- 必须有 `method_version`。
- 必须有 `method_compile_hash`。
- 正式来源必须有 `method_source_doc_id` 和 `source_doc_ids`。
- source doc 必须仍可读。
- 个人 KB 不允许作为生产正式来源。
- 必须 dry-run approved。
- clinical experience 默认不能直接生产发布。

这些都是正确方向。

后续应增加：

- `runtime_bundle_json` 必须是 `clinical_method_bundle`。
- `method_blueprint` 必须存在。
- `execution_plan` 必须存在。
- `evidence_policy` 必须存在。
- capability availability check 必须通过。
- weak model compatibility check 必须通过。
- LLM call budget check 必须通过。

发布门禁的原则也要调整：

```text
不能因为类型不是 chart_qc 而拒绝发布；
只能因为这个具体 Method draft 没有通过证据、执行计划、输出契约、dry-run assertion 而拒绝发布。
```

#### 28.1.16 当前 LLM 调用风险点

当前代码中 LLM 调用来源至少包括：

1. `extract_patient_facts`

   - 按 3500 字符分段。
   - 每段一次 LLM extraction。
   - 最多 4 并发。
   - 大病历会产生很多 segment calls。

2. `run_reasoning_units`

   - 每个 reasoning unit 执行。
   - 每个 unit 内每 3 个 checkpoint 一批 LLM 调用。
   - 当前 unit 执行强制串行 `max_parallel = 1`，这是稳定性上的好事。
   - 如果 Creator 生成过多 unit/checkpoint，调用数仍会膨胀。

3. `retrieve_evidence`

   - rerank strategy 可能走 LLM 或 LLM fallback。

4. `generate_report`

   - 通常会有一次 report summary LLM。

5. `assess_findings_with_llm`

   - 当前 `MAX_REMOTE_ASSESS_CALLS = 999`。
   - 但 platform reasoning_units findings 会跳过 generic LLM re-assessment。
   - 这说明 platform reasoning path 是避免“每个 finding 再评估一次”的正确方向。

因此 execution_plan 的调用预算不能只写在文档里，必须能被 runtime 统计和约束。

建议计算公式：

```text
estimated_llm_calls =
  extract_patient_facts_segment_count
  + sum(ceil(unresolved_checkpoints_per_unit / 3))
  + document_unit_count
  + evidence_rerank_llm_call_count
  + report_generation_call_count
  + optional_assessment_call_count
```

对于 NL clinical Method，默认应禁止 generic `assess_findings_with_llm` 复评，优先走 `run_reasoning_units + bind_evidence`。

## 29. 为什么应继续用现有入口

### 29.1 用户心智连续

用户已经在 `/skill-studio` 看到：

- 提示词编辑器
- AI 对话创建
- 流程编辑器
- 病历工作台
- NL 临床方法

如果再新增一个“医疗 Method Creator”入口，会让用户困惑：

- 医疗 skill 到底从哪里创建？
- 病历工作台和 Method Creator 是什么关系？
- NL 临床方法是不是废弃了？
- AI 对话创建能不能创建医疗 skill？

更好的做法：

```text
保留入口
升级名称
增强流程
限制医疗 skill 只能走这条高约束路径
```

这里还要补一个重要判断：

```text
NL 临床方法不是病历工作台的替代品。
病历工作台也不应该继续承担主创建入口。
```

两者应该形成前后关系：

```text
NL 临床方法
→ 生成 Method draft
→ preview / dry-run / approve / publish gate
→ 打开临床方法工作台
→ 精修 sections / facts / reasoning units / KB / fixtures / package export
```

这样用户不会面对两个并列入口，也不会失去病历工作台里已有的精细配置能力。

### 29.2 技术债最小

现有 `/skills/nl-author` 已经有：

- source binder。
- preview。
- review type override。
- warning panel。
- dry-run polling。
- approve。
- publish。
- approval token 支持。

这些都很难在新页面里无成本重做。

### 29.3 安全机制已有雏形

当前后端已经有：

- draft provenance check。
- dry-run provenance check。
- selected draft version pinning。
- publish gate。
- source doc audit。
- method hash。
- clinical experience draft-only。

这比从通用 AI 对话创建入口改造更安全。

### 29.4 与 canonical architecture 对齐

`METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 已经明确：

```text
Skill Studio screens should be mentally mapped to Method Studio workflows.
```

所以把 `/skill-studio` 的 NL 临床方法入口升级成 Method Creator，是与最高优先级架构文档一致的。

## 30. 现有入口的目标形态

未来这个入口应从：

```text
NL Clinical Method Authoring
写 NL → 绑来源 → 看 preview → dry-run → approve / publish
```

升级为：

```text
Medical Method Creator
写 NL
→ 识别任务范式
→ 识别临床领域
→ 推荐平台能力
→ 生成 Method Blueprint
→ 生成 Execution Plan
→ 展示风险和缺口
→ 用户确认
→ Dry-run
→ Approve
→ Publish
```

这里的目标是“类型开放”，不是“只开放病历质控”：

```text
任何注册医疗 Method 类型
→ 都能生成 draft
→ 都能进入通用 clinical_method_bundle
→ 都能 dry-run
→ 都能在通过统一门禁后 publish
```

对于 registry 尚未收录的新医疗类型：

```text
未知但可归入医疗任务
→ 进入 custom_clinical_method candidate
→ 可以生成 draft 和 dry-run
→ 需要补齐 method_type_manifest 后才允许 publish
```

这样既满足“各种类型都能放开”，又保留一个清楚的生产安全边界。

类型开放不等于放松安全。安全由下面几件事保证：

- evidence_policy。
- insufficient_info_policy。
- execution_plan。
- generic Method run assertion。
- output_contract validator。
- LLM budget。
- human_review_required 标记。

### 30.1 NL 临床方法与病历工作台的边界

这两个入口都要保留底层能力，但不应该保留为两个平级的医疗创建入口。

推荐定位：

```text
NL 临床方法 / 医疗 Method Creator:
  从自然语言需求生成医疗 Method 草稿。
  负责 classification、capability recommendation、blueprint、execution_plan、evidence_policy、preview、dry-run、publish gate。

病历工作台 / 临床方法工作台:
  对已有 Method 做结构化编辑和运行维护。
  负责 section schema、facts contract、extension facts、KB binding、reasoning units、checkpoint 导入、unit dry-run、validation、snapshot、package export。
```

通俗说：

```text
NL 临床方法 = 入口和自动起草器。
病历工作台 = 专业编辑器和调试台。
```

因此，医疗 Method 的标准流转应该是：

```text
新建:
  /skills/nl-author
  → draft_id
  → dry-run / approve
  → publish 或 draft_only
  → 打开工作台继续维护

维护:
  /skill-studio/chart/{skill_id}
  → 编辑 reasoning units / facts / KB / sections
  → unit dry-run
  → validate
  → publish
```

历史上的 `病历工作台` 新建按钮可以保留，但应降级为：

- 高级手动新建。
- 从空白模板新建。
- 导入后维护。
- 对 chart_qc / clinical_event 做低层配置。

普通用户的新建路径应该优先进入 `NL 临床方法`。

### 30.2 页面仍然隐藏底层技术字段

当前页面文案强调：

```text
整个页面只呈现业务语义，不要求你面对 blueprint、schema 或运行时技术字段。
```

这个方向是对的。

后续不应该把 YAML 原样扔给医生或药师。应采用两层展示：

```text
默认视图：医生/药师可读
高级视图：Blueprint / YAML / JSON / validator details
```

### 30.3 页面结构建议

建议从当前 5 块升级为 8 块：

```text
1. 输入 NL 方法描述
2. 绑定来源
3. Method 分类确认
4. 能力推荐确认
5. Method Blueprint Preview
6. Evidence / Insufficient Info Policy
7. Execution Plan / LLM Budget
8. Dry-run / Approve / Publish
```

### 30.4 Method 分类确认

当前 `ReviewTypeSelector` 应升级为 `MethodClassificationPanel`。

展示：

```yaml
task_archetype: medication_review
clinical_domain: infection.cap
legacy_review_type: pneumonia_medication_review
risk_level: high
creation_strategy: clinical_method_bundle
confidence: medium
needs_user_confirmation: true
```

用户可以修改：

- task archetype。
- clinical domain。
- legacy review type。
- 适用范围。
- 排除范围。

修改后必须重新生成 preview。

### 30.5 能力推荐确认

新增 `CapabilityRecommendationPanel`。

展示：

```yaml
recommended_capabilities:
  - parse_pdf
  - chunk_documents
  - build_document_sections
  - extract_patient_facts
  - extract_clinical_facts_v1
  - build_extension_facts
  - derive_skill_views
  - pre_retrieve_kb
  - run_reasoning_units
  - retrieve_evidence
  - bind_evidence
```

每个能力显示：

- 为什么推荐。
- 当前是否可用。
- 是否需要新增 preset。
- 是否会调用 LLM。
- 是否可缓存。
- 如果缺失会导致什么。

### 30.6 Blueprint Preview

当前 `PreviewPanel` 展示：

- trigger_conditions
- judgment_points
- required_sections
- output_format
- evidence_requirement
- degraded_markers

未来应扩展为：

```yaml
method_preview:
  clinical_intent:
  scope:
  required_sections:
  required_facts:
  enabled_extensions:
  reasoning_units:
  output_contract:
  user_confirmation_items:
```

普通用户看到自然语言卡片，高级用户可以展开 YAML。

### 30.7 Evidence Policy Panel

新增展示：

```yaml
evidence_policy:
  case_evidence_required: true
  kb_evidence_required: true
  missing_case_evidence_action: block_finding
  missing_kb_evidence_action: downgrade_or_block
  quote_must_match_source: true
```

用药方案、剂量、禁忌证、医保申诉等高风险场景要显示更强约束。

### 30.8 Execution Plan Panel

新增展示：

```yaml
execution_plan:
  estimated_llm_calls:
  max_llm_calls:
  max_reasoning_units:
  max_checkpoints_per_unit:
  allowed_llm_steps:
  forbidden_patterns:
  cache_policy:
  failure_policy:
```

这块是治理“数百次 LLM 调用”的核心。

页面上不一定叫 `execution_plan`，可以叫：

```text
运行预算与稳定性
```

展示给用户：

- 预计调用几次模型。
- 哪些步骤会调用模型。
- 哪些步骤是确定性的。
- 超预算时会怎么处理。
- 缺证据时会怎么处理。

## 31. 后端演进设计：从 Skill Normalizer 到 Method Creator

### 31.1 不要直接废弃 `skill_normalizer`

当前 `skill_normalizer` 已经承担了：

- intent parse。
- source binding。
- draft generation。
- compiler。
- validator。
- persistence。
- dry-run。
- publish。

应该采用渐进演进：

```text
skill_normalizer v1
→ method_creator facade
→ shared creator services
→ skill_normalizer compatibility layer
```

### 31.2 建议新增服务边界

可以新增内部模块：

```text
backend/app/services/method_creator/
  context_pack.py
  capability_catalog.py
  archetype_registry.py
  classification.py
  recommender.py
  blueprint_v2.py
  execution_plan.py
  validators.py
  preview.py
```

`skill_normalizer.pipeline.preview_draft` 后续调用这些服务，而不是继续把所有逻辑堆在一个 pipeline 文件里。

### 31.3 v2 Preview Response

当前 response：

```yaml
draft_id:
preview:
warnings:
mapping_coverage:
publishable:
applicable_review_type:
review_type_source:
candidate_review_types:
needs_review_type_confirmation:
skill_id:
```

建议兼容扩展：

```yaml
method_creator:
  version: v2
  classification:
    task_archetype:
    clinical_domain:
    legacy_review_type:
    risk_level:
    creation_strategy:
  capability_recommendation:
    selected:
    missing:
    unsupported:
  method_blueprint:
    clinical_intent:
    scope:
    required_facts:
    required_sections:
    enabled_extensions:
    reasoning_units:
    output_contract:
  evidence_policy:
  insufficient_info_policy:
  execution_plan:
  readiness:
    can_preview:
    can_persist_draft:
    can_dryrun:
    can_publish:
    blockers:
    warnings:
```

旧前端可以继续读 `preview`，新前端读 `method_creator`。

### 31.4 Classification Resolver

当前 `infer_review_type` 是关键词匹配。

未来应拆成：

```text
IntentTuple
→ MethodClassification
```

输出：

```yaml
task_archetype:
clinical_domain:
legacy_review_type:
candidate_domains:
confidence:
needs_confirmation:
reasoning:
```

其中 `legacy_review_type` 仍然保留，因为当前 DB 和 runtime 很多地方还依赖 `applicable_review_type`。

### 31.5 Capability Recommender

第一版 recommender 不需要 LLM。

可以基于：

- task_archetype。
- clinical_domain。
- risk_level。
- source_type。
- current preset availability。
- pipeline_contracts。

生成：

```yaml
capability_selection:
  required:
  optional:
  unavailable:
  why:
```

### 31.6 Type Openness Resolver

必须替代硬编码：

```python
NL_AUTHORING_SUPPORTED_REVIEW_TYPES = ("chart_qc_case_review",)
```

但新的目标不是把一个硬编码 tuple 换成另一个“可发布白名单”。新的目标是：

> 类型默认开放，质量由通用 contract 和 validator 控制。

因此，resolver 不应回答“这个 review_type 支不支持”，而应回答：

```yaml
type_openness:
  recognized: true
  can_create: true
  can_persist_draft: true
  can_dryrun: true
  can_publish_if_validated: true
  support_level: generic_supported | domain_optimized | experimental
  missing_optimizations:
    - infection_facts_v1
    - domain_specific_report_template
  enforced_degradation:
    - missing_domain_fact_to_insufficient_info
    - missing_required_evidence_to_blocked
```

最小规则：

```text
recognized medical method type:
  can_create = true
  can_persist_draft = true
  can_dryrun = true, if generic dry-run fixture or uploaded test case exists
  can_publish = true, if generic authoring contract + evidence policy + execution_plan + dry-run assertion pass

unregistered but medical method candidate:
  can_create = true
  can_persist_draft = true
  can_dryrun = true, if uploaded test case exists
  can_publish = false, until method_type_manifest is approved
```

作者体验上，不能再出现：

```text
当前 review 类型暂不支持 NL dryrun，请改回 chart_qc_case_review。
```

应改成：

```text
当前 Method 使用通用医疗运行契约；尚未启用 CAP 专用 infection_facts_v1，因此部分判断会因缺少领域事实而返回 insufficient_info。完成 dry-run 和证据校验后仍可发布。
```

实现上需要三层 fallback：

1. **Generic Case Authoring Contract**

   所有病例型 Method 默认使用 `inpatient_cn_base_v1` 或后续通用 section schema。

2. **Generic Facts Contract**

   所有病例型 Method 默认拥有诊断、用药、检验、手术/操作、病程事件、出院带药、随访计划等基础 facts。领域事实缺失不能阻断类型，只能影响相关 reasoning unit。

3. **Generic Report Template**

   所有 finding 型 Method 默认输出“问题点 + 触发条件 + 推理链路 + 证据段落 + 建议动作”。计划型或申诉型 Method 默认输出 artifact schema，并可附带 findings。

领域优化只提升质量，不决定能不能进入创建链路。

### 31.7 Method Blueprint V2

当前 `BlueprintDraft` 可继续作为 V1。

新增 V2：

```yaml
MethodBlueprintDraftV2:
  classification:
  clinical_intent:
  scope:
  source_policy:
  capability_selection:
  required_facts:
  required_sections:
  enabled_extensions:
  reasoning_units:
  evidence_policy:
  insufficient_info_policy:
  output_contract:
  execution_plan:
  tests:
```

然后提供 adapter：

```text
MethodBlueprintDraftV2.reasoning_units
→ reasoning_schema
```

### 31.8 Runtime Bundle Persist

当前 NL draft persist 应逐步改为：

```text
build_clinical_method_bundle(...)
→ write runtime_bundle_json
→ write authoring_bundle_json
→ mirror legacy section_schema_json / facts_contract_json / report_template_json / reasoning_schema_json
```

这样可以与 chart_studio 和 existing runtime resolver 对齐。

### 31.9 Publish Gate 增强

新增门禁：

```text
runtime_bundle_json must be clinical_method_bundle
method_blueprint must exist
execution_plan must exist
evidence_policy must exist
capability_selection must resolve
required extensions must exist
dryrun assertion must match archetype
llm budget must not exceed configured max
weak model policy must pass
```

## 32. Dry-run / Approve 的非 chart_qc 扩展

这是最容易被忽略、也最容易被 Claude 挑出来的问题。

当前 `approve_dryrun` 是 chart_qc-oriented：

```text
必须存在 qc_run
必须 execution_path == v2_declarative
必须 status == succeeded
```

这对病历质控 new2 很好，但对其他 Method 会成为阻塞。

### 32.1 目标：Method Run Assertion

建议引入通用 dry-run assertion：

```yaml
method_run_assertion:
  run_id:
  skill_id:
  skill_version_id:
  task_archetype:
  clinical_domain:
  execution_path:
  status:
  finding_count:
  evidence_link_count:
  unit_outcome_count:
  fallback_only:
  final_outcome:
  llm_call_count:
  budget_exceeded:
```

### 32.2 不同 Method 的 approve 条件

所有 Method 的共同 approve 前置：

```text
必须生成 method_run_assertion。
必须绑定当前 draft skill_version_id。
必须记录 execution_plan 实际执行摘要。
必须记录 llm_call_count。
必须检查 fallback_only。
必须检查 evidence coverage。
```

chart_qc：

```text
继续要求 qc_run v2_declarative succeeded，但它只是 chart_qc 的附加断言；
通用入口仍以 method_run_assertion 为统一 approve contract。
```

medication_review：

```text
要求 case_skill_run 或 equivalent method assertion succeeded。
要求 run_reasoning_units executed。
要求 findings 非 fallback-only。
要求非 insufficient_info findings 有 evidence_links。
```

insurance_appeal：

```text
要求 violation_items parsed。
要求 appeal_basis validated。
要求每个申诉观点有 case evidence 或 policy evidence。
```

followup_plan：

```text
要求 output artifact 通过 schema。
要求关键随访项有病例事实来源。
高风险用药监测项需要 KB evidence。
```

personalized_medication_plan：

```text
要求 recommendation artifact 通过 schema。
每条具体用药推荐必须有 case evidence + KB evidence。
剂量、禁忌证、肾功能调整必须有 drug label / guideline evidence。
缺关键事实时 block specific recommendation。
必须显示 human_review_required。
```

### 32.3 Approve 不能只看 review_runs.status

当前代码已经意识到这个问题，所以它检查：

- selected draft version。
- final_outcome。
- qc_run。
- fallback-only finding。

未来也必须保持这种思想：

```text
review_runs.status=success 只能说明流程没崩，
不能说明 Method 产物可靠。
```

## 33. LLM 调用治理落到现有入口

### 33.1 Preview 阶段先估算

preview 时就给出：

```yaml
estimated_llm_calls:
  extract_patient_facts: "depends_on_case_size"
  reasoning_units: 7
  evidence_rerank: "0 if bge, maybe >0 if llm fallback"
  report_generation: 1
```

如果无法估算，也要显示：

```text
无法精确估算，因为病例长度未知；当前 Method 上限为 N 个 reasoning LLM calls。
```

### 33.2 Method 层预算

每个 Method 必须有：

```yaml
execution_plan:
  max_reasoning_units: 8
  max_checkpoints_per_unit: 6
  max_reasoning_llm_calls: 12
  max_total_llm_calls_soft: 30
  max_total_llm_calls_hard: 60
```

区分：

- 病例预处理分段抽取调用。
- clinical reasoning 调用。
- evidence rerank 调用。
- report 调用。

不要用一个粗糙数字把所有调用混在一起。

### 33.3 Runtime Enforcement

当前 `llm_events` 已经在多个节点记录调用事件。

但仅靠事后统计不够，因为：

- `extract_patient_facts` 里存在直接 HTTP 调用路径。
- 大病历分段调用可能在统计前已经发生。
- evidence reranker 也可能触发额外调用。

因此需要两层：

1. 运行前预算检查。
2. 运行中预算计数。

推荐：

```text
runtime_options.llm_budget
→ node start checks
→ each llm call increments budget
→ hard limit triggers fail closed
```

### 33.4 Creator 侧限制

Creator 不允许生成无限 reasoning units。

Validator 应检查：

```text
reasoning_unit_count <= max_reasoning_units
checkpoint_count <= max_total_checkpoints
checkpoint_per_unit <= max_checkpoints_per_unit
estimated_reasoning_calls <= max_reasoning_llm_calls
```

当前 `run_reasoning_units` 每 3 个 checkpoint 一批 LLM，所以估算很明确：

```text
reasoning_llm_calls = sum(ceil(checkpoints_in_unit / 3))
```

如果 deterministic hint 先解决部分 checkpoint，可以减少实际调用，但不能降低发布前的最坏情况预算。

## 34. 推荐实施路线：直接基于现有入口推进

### 34.1 Phase A：把当前入口定位写清楚

目标：

- 明确 `/skills/nl-author` 是 Medical Method Creator 的主入口。
- 明确普通 AI 对话创建不允许发布医疗高风险 Method。
- 明确 `病历工作台` 是已生成 Method 的专业工作台，而不是普通用户的主新建入口。
- 将页面文案从“病历工作台”逐步调整为“临床方法工作台”，避免继续绑定 chart_qc 心智。

改动范围：

- 文档。
- 页面文案。
- 创建策略说明。
- `/skill-studio` 首页信息架构。

不动 runtime。

验收：

- 用户从 `/skill-studio` 能理解：医疗方法创建应走 `NL 临床方法`。
- 用户能理解：进入工作台是为了维护已有 Method、细调 reasoning units / facts / KB / sections。
- 用户能理解四类入口分别对应通用创建、临床方法、流程编排、导入部署。
- Claude/Codex 不再默认直接写 medical skill 文件。

### 34.2 Phase B：移除 chart_qc-only 创建限制

目标：

- 建立 Method Type Registry / `method_type_manifest`。
- 所有注册医疗 Method 类型都能生成 draft。
- 所有注册医疗 Method 类型都能持久化到 `skill_versions`。
- 所有注册医疗 Method 类型都能进入 dry-run。
- 尚未注册的新医疗类型进入 `custom_clinical_method` candidate，可 draft / dry-run，但发布前必须补 manifest。
- 不再用 `NL_AUTHORING_SUPPORTED_REVIEW_TYPES=("chart_qc_case_review",)` 决定是否可持久化。

新增 preview / draft 信息：

- classification。
- capability recommendation。
- method blueprint draft。
- evidence policy draft。
- execution plan draft。
- support_level。
- generic contract fallback。
- domain optimization gaps。
- method_type_manifest status。

验收：

- 用户输入 CAP 用药点评，可以生成 draft_id。
- 用户输入脑卒中用药点评，可以生成 draft_id。
- 用户输入医保申诉，可以生成 draft_id。
- 用户输入随访计划，可以生成 draft_id。
- 用户输入个性化用药方案，可以生成 draft_id。
- 用户输入一个 registry 尚未收录的医疗任务，可以生成 candidate draft_id，并明确提示需要补 `method_type_manifest` 才能生产发布。
- 非 chart_qc 不再因为 review_type 被跳过持久化。
- 如果缺领域专用 extension，页面显示 `generic_supported`，但不阻断类型。

### 34.3 Phase C：Capability Catalog MVP

目标：

- 从 `pipeline_contracts._CONTRACTS` 生成第一版 capability catalog。

MVP 能力：

- parse_pdf
- chunk_documents
- build_document_sections
- extract_patient_facts
- extract_clinical_facts_v1
- build_extension_facts
- derive_skill_views
- pre_retrieve_kb
- run_reasoning_units
- retrieve_evidence
- bind_evidence
- generate_report
- audit_persist
- finalize_run

每个能力补 Creator-facing 描述。

验收：

- Preview 能说明为什么推荐某个能力。
- Validator 能检查 selected capability 是否存在。

### 34.4 Phase D：建立通用 Method Dry-run / Approve Gate

目标：

- 不同类型都能 dry-run。
- 不同类型都能 approve。
- 不再让 `approve_dryrun` 被 `qc_run` 专属逻辑卡住。

做法：

```text
authoring_dryrun
→ run selected draft version
→ collect method_run_assertion
→ validate assertion by task_archetype
→ approve if assertion passes
```

验收：

- chart_qc 仍可使用 `qc_run v2_declarative` 作为强校验。
- medication_review 使用 `run_reasoning_units + evidence_links + unit_outcomes` 校验。
- followup_plan 使用 artifact schema + evidence coverage 校验。
- insurance_appeal 使用 appeal_basis schema + policy/case evidence 校验。
- personalized_medication_plan 使用 recommendation schema + 高风险 evidence policy 校验。

### 34.5 Phase E：通用 Authoring Presets，而不是逐病种等齐

从：

```python
NL_AUTHORING_SUPPORTED_REVIEW_TYPES = ("chart_qc_case_review",)
```

升级为：

```text
type_openness = resolve_method_type_openness(classification)
```

通用 preset：

- `generic_case_section_schema_v1`
- `generic_clinical_facts_contract_v1`
- `generic_finding_report_template_v1`
- `generic_plan_artifact_template_v1`
- `generic_appeal_artifact_template_v1`

领域 preset：

- `stroke_medication_review_v1`
- `pneumonia_medication_review_v1`
- `ppi_medication_review_v1`
- `followup_plan_v1`
- `insurance_appeal_v1`

关键原则：

> 通用 preset 保证类型能打开；领域 preset 负责把结果做深。

验收：

- 缺 `infection_facts_v1` 不再导致 CAP 类型完全不可 dry-run。
- 缺 CAP 专用 preset 时，CAP Method 使用 generic medication_review contract。
- 只有具体判断缺少事实/证据时，该判断 blocked 或 insufficient_info。

### 34.6 Phase F：写入 runtime_bundle_json

目标：

- NL authored Method 与 chart_studio 的 runtime bundle 路径对齐。

验收：

- 新 NL draft version 同时有：
  - `runtime_bundle_json`
  - `authoring_bundle_json`
  - legacy mirror fields
- `load_skill_version` 的 `runtime_bundle_source` 显示 `runtime_bundle`。

### 34.7 Phase G：Execution Plan Runtime Enforcement

目标：

- 从 preview 展示升级到真实约束。

验收：

- Creator 生成过多 reasoning units 时 preview blocked。
- 运行时超出 hard budget 时 fail closed。
- dry-run 结果展示实际 LLM call count。
- publish gate 拒绝 budget unknown 的高风险 Method。

### 34.8 Phase H：并行补齐领域优化包

在通用开放后，再并行补领域优化，而不是把领域优化作为能否开放的前置条件。

优先补齐：

- `neurology_facts_v1` 已有，完善 stroke medication facts_contract。
- `gastro_facts_v1` 已有，完善 PPI medication facts_contract。
- 新增 `infection_facts_v1`，优化 CAP。
- 新增 `insurance_notice_facts_v1`，优化医保申诉。
- 新增 `followup_planning_facts_v1`，优化随访计划。
- 新增 `renal_hepatic_facts_v1`，服务所有用药方案和剂量判断。

验收：

- 缺领域优化不阻断类型开放。
- 有领域优化时，support_level 从 `generic_supported` 升级为 `domain_optimized`。

### 34.9 Phase I：Portable Method Package 导出和离线导入

目标：

- 从已创建的 skill / Method 版本生成完整 `.skill.zip`。
- 让开发环境创建的 Method 能在离线部署环境导入、校验、materialize、dry-run、publish。
- 不再只导出 `SKILL.md`，而是导出可复现的版本包。

改动范围：

- 扩展现有 `/skills/{skill_id}/export`：保留 Markdown 导出，新增 package ZIP 导出。
- 新增 `skill_package_export_service.py`，负责从 `skills`、`skill_versions`、`skill_packages`、snapshot、bundle root、KB bindings 汇总文件。
- 复用现有 `local_skill_package_service.import_local_skill_package` 的 ZIP 导入链路。
- 扩展 Package Studio，展示导入环境的缺失能力、缺失 KB、缺失 Method type manifest、缺失 runtime adapter。

验收：

- 在开发环境创建 CAP 用药点评 Method，导出 `.skill.zip`。
- 在离线环境上传 ZIP，系统进入 `staged` package。
- Package Studio 显示 package manifest、文件清单、hash、兼容性报告和 dependency report。
- 如果目标环境能力齐全，可以 materialize 成 draft。
- materialize 后必须重新 dry-run，不允许导入后直接生产发布。
- 如果缺 KB 或 capability，允许 staged，但 publish gate 阻断并给出明确缺口。

## 35. 前端具体改造建议

### 35.1 Skill Studio 首页信息架构重设

当前 `/skill-studio` 首页的问题不是功能太少，而是入口太平。

现在用户会同时看到：

- 提示词编辑器。
- AI 对话创建。
- 流程编辑器。
- 病历工作台。
- NL 临床方法。
- 导入已有内容。

这会制造三个误解：

1. 医疗 skill 到底从 `病历工作台` 建，还是从 `NL 临床方法` 建。
2. `AI 对话创建` 是否也能创建医疗高风险 Method。
3. 导入 package 之后应该去哪里 materialize / 管理。

建议把首页重设为四大区：

```text
Skill Studio
├── 创建通用技能
│   ├── 提示词技能
│   └── AI 辅助创建普通技能
│
├── 创建 / 管理临床方法
│   ├── 新建临床方法：医疗 Method Creator
│   │   → /skills/nl-author
│   └── 管理已有方法：临床方法工作台
│       → /skill-studio/chart
│
├── 编排流程
│   ├── 新建流程
│   └── 管理流程
│
└── 导入 / 离线部署
    ├── GitHub 导入
    ├── URL 导入
    ├── 本地 ZIP / 目录导入
    ├── Portable .skill.zip 导入
    └── Package Studio
```

四区的业务规则：

```text
普通技能走通用创建。
医疗方法走临床方法 Creator。
复杂执行链走流程编排。
已有资产走导入 / 离线部署。
```

这不是大改 runtime，而是先改信息架构和入口文案，让用户和 Creator 都不再误解路线。

### 35.2 保留页面路由

保留：

```text
/skills/nl-author
```

可选增加 alias：

```text
/skill-studio/method
```

但 alias 内部跳转到同一页面，不要分裂实现。

同时保留：

```text
/skill-studio/chart
/skill-studio/chart/{skill_id}
```

但它的产品定位应调整为：

```text
临床方法工作台
```

而不是和 `NL 临床方法` 并列竞争的“新建医疗 skill”入口。

Skill Studio 首页建议从两个平级 shortcut 改成一个临床区：

```text
医疗 Method
  主按钮：新建医疗 Method
    → /skills/nl-author
  次按钮：管理已有临床方法
    → /skill-studio/chart
```

这样保留现有路由和代码，又降低用户困惑。

### 35.3 页面标题

当前：

```text
NL Clinical Method Authoring
```

建议：

```text
医疗 Method Creator
```

副标题：

```text
用自然语言描述临床目标，系统生成可审计、证据约束、可试跑的医疗方法草稿。
```

### 35.4 保留医生视角，增加高级展开

不要直接展示：

- `runtime_bundle_json`
- `authoring_bundle_json`
- 原始 YAML
- 内部 capability id

默认展示业务语言。

但高级面板允许查看：

- method_blueprint YAML。
- execution_plan YAML。
- validator details。

### 35.5 ReviewTypeSelector 升级

替换为：

```text
MethodClassificationPanel
```

包含：

- 任务类型。
- 临床领域。
- 当前兼容 review type。
- 系统置信度。
- 是否需要用户确认。
- 为什么这样判断。

### 35.6 WarningsPanel 升级

当前 warning 已经会显示 unsupported review type。目标形态下不应再用“unsupported review type”作为非 chart_qc 的常态提示，而应改为 support_level 和 optimization gaps。

未来 warning 分级：

```yaml
blocking:
  - cannot_publish
  - missing_generic_contract
  - missing_execution_plan
  - missing_evidence_policy
warning:
  - weak_model_risk
  - source_doc_multiple
  - llm_budget_high
  - domain_optimization_missing
info:
  - generic_supported
```

### 35.7 DryRunPanel 升级

Dry-run fixture 应按 Method 分类过滤：

```text
chart_qc fixtures
stroke medication fixtures
ppi fixtures
cap fixtures
insurance appeal fixtures
followup fixtures
```

并展示：

- 实际 LLM call count。
- 是否超预算。
- finding evidence coverage。
- fallback-only 检查结果。
- insufficient_info 比例。

### 35.8 Skill / Method Package 导出和导入 UI

当前前端已经有：

- `/skills` 页面里的“本地 Package 导入”。
- `/skill-packages` 列表。
- `/skill-packages/{packageId}` 详情和 materialize。

但还缺从已创建 Skill 反向导出的 UI。

建议增加三个入口：

1. **Skill 详情页 / 编辑页导出**

   展示：

   ```text
   导出当前版本
   - SKILL.md
   - Portable .skill.zip
   ```

   医疗 Method 默认推荐 `.skill.zip`，因为只导出 `SKILL.md` 会丢失 runtime bundle、evidence policy、facts contract、execution plan 和 KB dependencies。

2. **NL 临床方法发布后导出**

   Publish 成功后，页面提供：

   ```text
   下载离线部署包
   查看 Package Manifest
   复制 package_hash
   ```

3. **Package Studio 增强**

   现有 Package Studio 已能展示 manifest、file_manifest、compatibility_report。

   需要新增：

   - Dependency Report。
   - KB Dependency Check。
   - Capability Check。
   - Method Type Manifest Check。
   - Runtime Adapter Check。
   - Dry-run Required Badge。
   - Export Source Snapshot。

UI 原则：

- 普通用户看到“可否离线部署”和“缺什么”。
- 管理员看到 hash、manifest、文件清单、依赖差异。
- 不允许导入后直接发布，必须 materialize 成 draft 并重新 dry-run。

### 35.9 临床方法工作台改造

当前 `病历工作台` 已经承担了很多 Medical Method 的精修能力，包括：

- 临床意图。
- KB binding。
- 病例阅读配置。
- facts contract。
- extension facts。
- reasoning units。
- checkpoint 导入。
- unit dry-run。
- validation。
- 版本快照。

这些能力不应该塞进 NL 创建页，否则创建页会变成复杂编辑器。

建议把它明确改成：

```text
临床方法工作台
```

页面职责：

- 管理已有医疗 Method。
- 编辑结构化配置。
- 运行单元级 dry-run。
- 查看 validator。
- 查看版本快照。
- 导出 portable package。

页面不再强调“新建技能”，而是强调：

```text
从 NL 创建入口生成草稿后，在这里继续精修和维护。
```

保留“新建”能力，但放到高级区域：

```text
高级手动新建
从空白模板新建
```

并提示普通用户优先使用 `医疗 Method Creator`。

## 36. 后端具体改造建议

### 36.1 新增 MethodClassification 模型

建议：

```yaml
MethodClassification:
  task_archetype:
  clinical_domain:
  legacy_review_type:
  candidate_legacy_review_types:
  risk_level:
  confidence:
  source: auto | author_hint | pending_confirmation
  needs_confirmation:
```

### 36.2 新增 CapabilityManifest 模型

建议：

```yaml
CapabilityManifest:
  capability_id:
  display_name:
  runtime_step:
  inputs:
  outputs:
  side_effects:
  applicable_archetypes:
  applicable_domains:
  uses_llm:
  cache_policy:
  evidence_behavior:
  non_goals:
```

### 36.3 新增 MethodTypeManifest / MethodTypeOpenness / MethodReadiness 模型

建议：

```yaml
MethodTypeManifest:
  method_type_id:
  display_name:
  task_archetype:
  default_runtime_adapter: clinical_case
  default_generic_contract:
    section_schema:
    facts_contract:
    report_template:
  default_capabilities:
  default_evidence_policy:
  default_execution_plan:
  default_output_contract:
  risk_level:
  human_review_required:
  publish_requirements:
  domain_optimization_packages:
  owner:
  status: active | candidate | deprecated

MethodTypeOpenness:
  recognized:
  can_create:
  can_persist_draft:
  can_dryrun:
  can_publish_if_validated:
  support_level: generic_supported | domain_optimized | experimental
  domain_optimization_gaps:
  enforced_degradation:

MethodReadiness:
  can_preview:
  can_persist_draft:
  can_dryrun:
  can_publish:
  blockers:
  warnings:
  missing_presets:
  missing_extensions:
  missing_fixtures:
  unsupported_runtime_gates:
```

两者区别：

- `MethodTypeManifest` 是“类型注册表”的单个条目。新增医疗类型时先补这个 manifest，而不是去改 chart_qc / supported tuple。
- `MethodTypeOpenness` 回答“这个类型能不能进入统一流程”。目标是注册类型默认都能进入。
- `MethodReadiness` 回答“这个具体 draft 是否通过发布门禁”。它可以因为缺 execution_plan、证据策略、dry-run 失败而阻断某个 draft，但不能因为类型不是 chart_qc 而阻断。

### 36.4 新增 ExecutionPlan 模型

建议：

```yaml
ExecutionPlan:
  max_reasoning_units:
  max_checkpoints_per_unit:
  max_reasoning_llm_calls:
  max_total_llm_calls_soft:
  max_total_llm_calls_hard:
  allowed_llm_steps:
  forbidden_patterns:
  cache_policy:
  failure_policy:
```

### 36.5 新增 Validators

第一批：

- `validate_capability_selection`
- `validate_method_type_manifest`
- `validate_authoring_preset_readiness`
- `validate_type_openness`
- `validate_generic_authoring_contract`
- `validate_method_blueprint`
- `validate_evidence_policy`
- `validate_execution_plan`
- `validate_weak_model_compatibility`
- `validate_dryrun_gate_support`

### 36.6 修改 skill_normalizer pipeline

不要一口气重写。

建议先插入新阶段：

```text
parse_intent
→ resolve_method_classification
→ resolve_type_openness
→ recommend_capabilities
→ resolve_generic_authoring_contract
→ generate_blueprint_draft
→ generate_execution_plan
→ validate_readiness
→ compile
→ preview
```

其中 V1 的 `applicable_review_type` 仍从 classification 的 `legacy_review_type` 派生，但不再用它做 chart_qc-only 白名单拦截。

### 36.7 修改 dryrun_service

新增：

```text
resolve_dryrun_approval_policy(task_archetype, clinical_domain, review_type)
```

所有 Method 都走 generic assertion。

chart_qc 可以额外检查 `qc_run`，但不能让 `qc_run` 成为其他类型 approve 的前置。

### 36.8 修改 publish_gate

加入：

- runtime bundle validation。
- execution plan validation。
- evidence policy validation。
- readiness validation。
- dry-run assertion validation。

### 36.9 新增 Portable Package Export Service

当前后端已经有：

- `GET /skills/{skill_id}/export`：导出 `SKILL.md`。
- `export_skill_as_md`：优先返回原始 `SKILL.md`，否则从数据库重建。
- `POST /skills/packages/import-local`：支持 ZIP、目录、单文件上传。
- `skill_packages` 表：记录 package 来源、bundle root、manifest、file_manifest、compatibility_report、materialization。
- `skill_versions.package_id`、`bundle_root_path`、`runtime_bundle_json`、`authoring_bundle_json`。
- `skill_snapshot_service`：发布时生成不可变 snapshot，包含 source 和 compiled 文件。

缺口是：没有从数据库里的已创建 Skill / Method 版本反向生成完整 ZIP package。

建议新增服务：

```text
backend/app/services/skill_package_export_service.py
```

核心函数：

```python
export_skill_version_package(
    conn,
    *,
    skill_id: str,
    version_id: str | None,
    include_kb_sources: bool = False,
    include_run_fixtures: bool = True,
    export_mode: Literal["portable", "backup", "airgap"],
) -> ExportedPackage
```

接口：

```text
GET /skills/{skill_id}/export?format=md
GET /skills/{skill_id}/export?format=package
GET /skills/{skill_id}/versions/{version_id}/export?format=package
```

第一版可复用现有 endpoint，通过 query 参数分流；如果担心兼容性，也可以新增：

```text
GET /skills/{skill_id}/package-export
```

导出过程：

1. 加载 `skills` 和目标 `skill_versions`。
2. 校验 `check_skill_export`。
3. 读取原始 `SKILL.md`。
4. 读取所有结构化字段：
   - `runtime_bundle_json`
   - `authoring_bundle_json`
   - `reasoning_schema_json`
   - `section_schema_json`
   - `facts_contract_json`
   - `report_template_json`
   - `authoring_meta_json`
   - `skill_config_json`
   - `launch_contract_json`
   - `compiled_dsl_json`
5. 如果存在 `snapshot_path`，优先读取 snapshot 作为 compiled/source 的可信版本。
6. 如果存在 `bundle_root_path`，复制 bundle 中的 `scripts/`、`references/`、`assets/`、root files。
7. 生成 `skill.pkg.json`。
8. 生成 `dependencies/`：
   - `capabilities.json`
   - `method_type_manifest.json`
   - `kb_dependencies.json`
   - `runtime_dependencies.json`
9. 生成 `checksums.json` 和 package hash。
10. 用 ZIP stream 返回。

导入过程不另起炉灶，继续走：

```text
POST /skills/packages/import-local
→ import_local_skill_package
→ scan_bundle
→ skill_packages staged
→ Package Studio
→ materialize_local_skill_package
```

但要增强 `import_local_skill_package`：

- 识别 `skill.pkg.json` 的 `schema_version` 和 `export_kind`。
- 对 `portable_method_package` 做专门 validation。
- 把 `package_dependency_report` 写入 `compatibility_report_json`。
- 对缺 capability / 缺 KB / 缺 method_type_manifest 做分级：
  - blocking：不能 materialize 或不能 publish。
  - warning：可以 materialize，但必须 dry-run。
  - info：只影响 domain_optimized。

重要原则：

- 导入永远不直接创建 published skill。
- 导入后 materialize 的 version 默认 `is_published=0`。
- 即使 ZIP 来自同一系统，也必须重新 dry-run。
- package hash 用于证明包内容未被改动，不替代运行时 evidence audit。

## 37. 当前最小不丢脸 MVP

用户明确要求：不能只支持 `chart_qc_case_review`，各种类型都要能放开。

因此这里的 MVP 需要重新定义。它不是“只开放一个或两个类型”，而是：

> 用通用医疗 Method Contract 一次性打开所有注册医疗类型；未注册的新医疗类型先进入 candidate，再用 `method_type_manifest` 注册；质量由 validator、evidence gate、execution_plan、dry-run assertion 控制。

这比“只做 preview，不让非 chart_qc 发布”更难，但方向更对。否则系统仍然会回到“只有病历质控能走平台，其他类型又被迫让 Codex/Claude 写脚本”的老问题。

### 37.1 MVP 目标

基于现有 `NL 临床方法` 入口，实现：

```text
Universal Medical Method Creator V2
```

MVP 必须做到：

- 所有注册医疗类型都能创建 draft。
- 所有注册医疗类型都能 dry-run。
- 所有注册医疗类型都能在通过 validator 后 publish。
- 发布不再由 `review_type == chart_qc_case_review` 决定。
- 发布由通用 Method Contract、证据约束、执行预算、dry-run assertion 决定。

### 37.2 MVP 包含

1. 当前入口不变。
2. preview response 增加 method_creator block。
3. 生成 classification。
4. 生成 capability recommendation。
5. 生成 method_blueprint draft。
6. 生成 evidence_policy draft。
7. 生成 insufficient_info_policy draft。
8. 生成 execution_plan draft。
9. 为所有类型生成 runtime_bundle_json。
10. 为所有类型生成 authoring_bundle_json。
11. 为所有类型提供 generic authoring preset fallback。
12. 为所有类型提供 generic dry-run assertion。
13. 把当前代码限制转成 support_level 和 domain_optimization_gaps，而不是“不可用”。
14. 为已生成版本提供 Portable `.skill.zip` 导出。
15. 为导入的 Portable package 提供 dependency check、materialize draft、目标环境 dry-run、publish gate。

### 37.3 MVP 示例

用户输入：

```text
我要创建一个社区获得性肺炎用药点评 skill。
```

系统输出：

```yaml
classification:
  task_archetype: medication_review
  clinical_domain: infection.cap
  legacy_review_type: pneumonia_medication_review
  creation_strategy: clinical_method_bundle

capability_recommendation:
  selected:
    - parse_pdf
    - build_document_sections
    - extract_patient_facts
    - build_extension_facts
    - retrieve_evidence
    - bind_evidence
    - run_reasoning_units
  generic_fallback:
    section_schema: generic_case_section_schema_v1
    facts_contract: generic_clinical_facts_contract_v1
    report_template: generic_finding_report_template_v1
  domain_optimization_gaps:
    - infection_facts_v1
    - pneumonia_medication_review_v1 facts_contract

type_openness:
  can_preview: true
  can_persist_draft: true
  can_dryrun: true
  can_publish_if_validated: true
  support_level: generic_supported

execution_plan:
  max_reasoning_units: 8
  max_checkpoints_per_unit: 6
  max_reasoning_llm_calls: 12

degradation_policy:
  missing_infection_facts_v1: related_units_return_insufficient_info
  missing_kb_evidence: block_non_insufficient_findings
```

这不是假装领域能力已经完备，而是把“类型能开放”和“领域是否深度优化”分开：

- 类型开放：由 generic contract 保证。
- 质量安全：由 evidence gate 和 validator 保证。
- 领域深度：由后续 domain optimization package 提升。

### 37.4 MVP 验收

Claude 不应能指出：

- 入口不清楚。
- 没看现有 `/skills/nl-author`。
- 仍然把非 chart_qc 卡在不可持久化 / 不可 dry-run。
- 忽略 dryrun approve 里的 qc_run 限制，没有给出通用 assertion 替代方案。
- 忽略 runtime_bundle_json。
- 忽略 weak model 和 LLM call budget。
- 忽略 current facts/section mapping 白名单。
- 忽略已创建 Method 的备份、ZIP 导出和离线导入部署。

## 38. 需要补充给 Claude 的评审问题

在原有问题基础上，新增这些：

1. 是否同意 `/skills/nl-author` 作为 Medical Method Creator 主入口，而不是新增入口？
2. 当前 `skill_normalizer` 是应该直接演进，还是用 `method_creator` facade 包一层？
3. 是否同意把 `病历工作台` 改名或定位为 `临床方法工作台`，只作为维护和精修入口，而不是普通用户的主新建入口？
4. Skill Studio 首页是否应把两个平级入口合并成一个“医疗 Method”区域：主按钮新建，次按钮管理？
5. 是否同意 Skill Studio 首页重设为四大区：创建通用技能、创建 / 管理临床方法、编排流程、导入 / 离线部署？
6. 如何最快移除 `NL_AUTHORING_SUPPORTED_REVIEW_TYPES` 对 draft persistence / dry-run / publish 的 chart_qc-only 限制？
7. 通用 Method dry-run assertion 应该基于现有 `review_runs/findings/evidence_links/unit_outcomes` 组合，还是新增 `method_run_assertions` 表？
8. NL authored draft 是否必须尽快写入 `runtime_bundle_json`，还是可以继续 legacy fields 过渡？
9. Generic authoring contract 的最低字段集应该是什么，才能让 medication_review、followup_plan、insurance_appeal、personalized_medication_plan 都能 dry-run？
10. `execution_plan` 放在 `runtime_bundle_json`、`authoring_meta_json`，还是新增字段？
11. LLM budget enforcement 应该在 LLM client 层统一做，还是在每个 graph node 分别做？
12. `extract_patient_facts` 的分段 LLM 调用是否应纳入 Method budget，还是作为病例预处理基础预算单独管理？
13. 是否应该禁止 NL authored Method 进入 generic `assess_findings_with_llm`，只允许 platform reasoning + evidence binding？
14. 对“通用支持但未领域优化”的 Method，UI 应如何提示风险，避免用户误以为等同于专病深度优化？
15. 个性化用药方案虽然要开放创建和发布路径，是否需要更高等级的默认 evidence_policy 和人工确认门禁？
16. 医保申诉是否应在同一 runtime 中输出 artifact + findings，而不是继续独立 deep_agent 文件流？
17. Portable `.skill.zip` 是否应该成为医疗 Method 的默认导出格式，而 `SKILL.md` 只作为阅读和简单 skill round-trip？
18. 导入离线包后是否一律 materialize 为 draft，并强制目标环境重新 dry-run，不能沿用源环境的 publish 状态？
19. KB dependencies 是只导出 manifest，还是支持管理员选择 airgap 模式打包 KB 原文？
20. package_hash、method_compile_hash、snapshot_digest 的职责边界是否清晰？
21. 现有 `local_skill_package_service` 是否应直接增强，还是新增 `portable_package_import_service` 包一层以降低回归风险？

## 39. 本补充后的决策结论

最终建议：

```text
继续使用现有 NL 临床方法入口。
把它升级为 Medical Method Creator。
病历工作台保留，但定位调整为临床方法工作台：负责维护、精修、调试和版本管理，不再作为普通用户的主新建入口。
Skill Studio 首页不再把二者作为平级创建入口，而应合并成“医疗 Method”区域：新建走 NL Creator，管理走工作台。
Skill Studio 首页整体重设为四大区：创建通用技能、创建 / 管理临床方法、编排流程、导入 / 离线部署。
第一阶段就移除 chart_qc-only 的类型限制。
所有注册医疗类型都能创建、持久化、dry-run，并在通过通用 validator 后 publish。
未注册的新医疗类型不回退到自由脚本，而是进入 custom candidate：可创建、可试跑、可补 manifest，补齐后按同一套门禁发布。
领域专用 facts_contract / extension / fixture 不再作为类型开放前置条件，而是作为 domain_optimized 能力逐步补齐。
execution_plan、runtime_bundle、evidence_policy、generic dry-run assertion 变成所有医疗 Method 的发布硬门禁。
发布后的医疗 Method 必须能导出 Portable `.skill.zip`，离线环境导入后只能成为 draft，必须重新 dry-run 后才能 publish。
```

最重要的一句：

> 这不是“在 Skill Studio 旁边再做一个医疗创建器”，也不是删除病历工作台；而是把 NL 临床方法提升为创建入口，把病历工作台升级为临床方法工作台。

## 40. 补充：Skill / Method 的备份、下载和离线部署

用户提出的问题非常关键：

> 在开发环境下创建了一个 skill，是否可以方便地导出成 ZIP 包，直接去离线环境部署的平台上导入？

答案应该是：**必须可以**。

而且对于医疗 Method，这不是普通便利功能，而是生产架构能力：

- 开发环境、测试环境、离线医院环境之间需要迁移。
- 医疗 Method 需要版本可追溯。
- 发布内容需要 hash 可校验。
- 离线环境不能依赖 GitHub 或公网。
- 不能只靠数据库手工复制。
- 不能只导出 `SKILL.md`，否则会丢失 runtime bundle、facts contract、evidence policy、execution plan、dry-run 断言和 KB 依赖。

因此本方案新增一个正式产物：

```text
Portable Skill Package / Portable Method Package
```

文件形态：

```text
xxx.skill.zip
```

导出后的包应该能完成三件事：

1. **备份**

   同一环境中可恢复某个 skill / Method 版本。

2. **迁移**

   从开发环境、测试环境迁移到离线部署环境。

3. **审计**

   能证明导入后的版本与导出时内容一致，能追踪来源、hash、依赖和发布前 dry-run。

## 41. 当前代码里已有的基础

当前系统并不是从零开始。

### 41.1 已有 Markdown 导出

已有 API：

```text
GET /skills/{skill_id}/export
```

代码位置：

```text
backend/app/api/v1/skills.py
```

当前行为：

- 调用 `check_skill_export` 做权限检查。
- 调用 `export_skill_as_md`。
- 返回 `text/markdown`。

`export_skill_as_md` 位于：

```text
backend/app/services/skill_service.py
```

它的导出优先级是：

1. `skill_md_file_id` 原始内容。
2. `skill_md_path` 原始内容。
3. 从数据库字段重建一个 `SKILL.md`。

这个能力适合：

- 普通 prompt skill。
- 简单 Markdown skill。
- 调试或人工查看。

但不够支持医疗 Method 离线部署。

### 41.2 已有本地 Package 导入

已有 API：

```text
POST /skills/packages/import-local
POST /skills/packages/{package_id}/materialize
```

代码位置：

```text
backend/app/api/v1/skills.py
backend/app/services/local_skill_package_service.py
```

当前导入能力已经支持：

- 单个 `.md`。
- `.zip` 包。
- 浏览器目录上传。
- 自动寻找唯一 `SKILL.md`。
- 读取可选 `skill.pkg.json`。
- 检测 `pack_format`。
- 扫描兼容性。
- 把文件落到 `uploads/skill_packages/{package_id}/bundle`。
- 在 `skill_packages` 表创建 staged package。
- 用户再进入 Package Studio materialize 成 Skill。

这是非常好的底座。

### 41.3 已有 Package Studio

前端已有：

```text
/skill-packages
/skill-packages/{packageId}
```

当前 Package Studio 能展示：

- package_id。
- source_type。
- pack_format。
- import_status。
- compatibility_status。
- source repo / path / ref。
- bundle_root_path。
- materialized skill / version。
- manifest。
- file_manifest。
- compatibility_report。

它已经是“离线导入后人工确认”的合适位置。

### 41.4 已有数据库字段

`skill_packages` 已经有：

```text
package_id
source_type
source_ref
source_repo
source_path
source_branch
source_commit_sha
pack_format
bundle_root_path
manifest_json
file_manifest_json
compatibility_status
compatibility_report_json
import_status
materialized_skill_id
materialized_version_id
```

`skill_versions` 已经有：

```text
package_id
skill_md_file_id
skill_md_path
bundle_root_path
runtime_bundle_json
authoring_bundle_json
reasoning_schema_json
section_schema_json
facts_contract_json
report_template_json
authoring_meta_json
skill_config_json
launch_contract_json
compiled_dsl_json
snapshot_digest
snapshot_path
```

这些字段足够支撑第一版 Portable Package，不需要先大改数据库。

### 41.5 已有 Snapshot Service

`skill_snapshot_service.py` 已经能在发布时生成：

```text
storage/skill-snapshots/{skill_id}/{version_id}/
  manifest.json
  source/
  compiled/
```

里面包含：

- reasoning_schema。
- section_schema。
- facts_contract。
- report_template。
- authoring_meta。
- skill_config。
- runtime_bundle。
- compiled_dsl。
- authoring_bundle。
- launch_contract。

这对 package export 很有价值。

如果导出的是已发布版本，应优先使用 snapshot 内容作为可信导出来源。

## 42. 当前缺口

当前能力缺的是“反向打包”。

现状是：

```text
外部 ZIP / 目录 / SKILL.md
→ import_local_skill_package
→ skill_packages staged
→ materialize 成 skill
```

但还没有：

```text
系统内已有 skill / Method version
→ export_skill_version_package
→ xxx.skill.zip
→ 另一环境 import_local_skill_package
→ staged
→ materialize
→ dry-run
→ publish
```

具体缺口：

1. `GET /skills/{skill_id}/export` 只能导出 Markdown。
2. 没有完整导出 `runtime_bundle_json`、`authoring_bundle_json`、facts contract、execution plan。
3. 没有导出 `bundle_root_path` 下的 scripts / references / assets。
4. 没有导出 capability dependencies。
5. 没有导出 Method type manifest。
6. 没有导出 KB dependencies。
7. 没有 package hash / checksums。
8. 导入后 compatibility scan 还没有专门理解 portable medical package。
9. materialize 时还没有把 portable package 中的 compiled/source JSON 写回 `skill_versions`。
10. UI 还没有“导出 ZIP / 下载离线部署包”的入口。

## 43. Portable Package 的三种模式

不能把所有导出都做成一种模式。

建议定义三种：

### 43.1 `md_only`

用途：

- 人工查看。
- 简单 prompt skill。
- 非生产调试。

包含：

```text
SKILL.md
```

风险：

- 不适合医疗 Method 迁移。
- 会丢失大量结构化运行时信息。

### 43.2 `portable`

用途：

- 标准离线迁移。
- 开发环境到离线平台部署。
- 推荐默认模式。

包含：

```text
SKILL.md
skill.pkg.json
source/
compiled/
dependencies/
fixtures/
references/
assets/
scripts/
checksums.json
README.md
```

不默认包含：

- 患者真实病历。
- 运行历史。
- 审计日志全文。
- 大型 KB 原文。

### 43.3 `airgap`

用途：

- 完全离线环境。
- 目标环境无法预先同步 KB。

可选包含：

```text
kb_sources/
kb_documents_manifest.json
```

风险：

- KB 原文可能有版权或院内权限问题。
- 包体积大。
- 需要更严格导出权限。

原则：

> 默认 `portable` 只导出 KB 依赖清单，不导出 KB 原文；只有管理员明确选择 `airgap` 时，才允许打包可迁移的 KB 原文。

## 44. Portable `.skill.zip` 推荐目录结构

建议第一版结构如下：

```text
SKILL.md
skill.pkg.json
README.md
checksums.json

source/
  clinical_intent.txt
  logic_notes.txt
  reasoning_schema.json
  section_schema.json
  facts_contract.json
  report_template.json
  authoring_meta.json
  input_schema.json
  output_schema.json
  skill_config.json

compiled/
  runtime_bundle.json
  authoring_bundle.json
  compiled_dsl.json
  launch_contract.json

method/
  method_blueprint.json
  evidence_policy.json
  insufficient_info_policy.json
  execution_plan.json
  output_contract.json
  method_type_manifest.json

dependencies/
  capabilities.json
  kb_dependencies.json
  runtime_dependencies.json
  model_compatibility.json
  package_dependency_report.json

fixtures/
  README.md
  *.fixture.json

references/
  *.md
  *.json
  *.pdf

assets/
  *

scripts/
  *
```

说明：

- `SKILL.md` 保持当前导入器兼容，因为现有 `import_local_skill_package` 要求 package 里有且只有一个 `SKILL.md`。
- `skill.pkg.json` 是 package 主 manifest。
- `source/` 放作者输入和可编辑配置。
- `compiled/` 放运行时已编译产物。
- `method/` 放 Medical Method Creator 的高层语义产物。
- `dependencies/` 放离线导入时要检查的依赖。
- `fixtures/` 只放脱敏 dry-run fixture，不放真实病历。
- `references/` 放 Method 自带的判读框架、样板、非 KB 大库文件。
- `scripts/` 放 deterministic resource scripts，不放自由 agent 工作区临时文件。

## 45. `skill.pkg.json` 建议 schema

示例：

```json
{
  "schema_version": "portable-skill-package/v1",
  "export_kind": "portable_method_package",
  "pack_format": "clinical_method_bundle",
  "export_mode": "portable",
  "exported_at": "2026-05-01T00:00:00Z",
  "source_environment": {
    "app": "yxdp2",
    "app_version": null,
    "runtime_contract_version": "v1"
  },
  "source_skill": {
    "skill_id": "dev-skill-id",
    "skill_name": "社区获得性肺炎用药点评",
    "skill_code": "cap_medication_review",
    "skill_kind": "package",
    "domain_engine": "clinical",
    "execution_profile": "medical_strict"
  },
  "source_version": {
    "skill_version_id": "dev-version-id",
    "version_label": "v1.0.0",
    "is_published": true,
    "method_version": "cap-med-review-v1",
    "method_compile_hash": "sha256:...",
    "snapshot_digest": "sha256:..."
  },
  "method": {
    "task_archetype": "medication_review",
    "clinical_domain": "infection.cap",
    "runtime_adapter": "clinical_case",
    "support_level": "generic_supported",
    "human_review_required": true
  },
  "dependencies": {
    "capabilities_file": "dependencies/capabilities.json",
    "kb_dependencies_file": "dependencies/kb_dependencies.json",
    "runtime_dependencies_file": "dependencies/runtime_dependencies.json"
  },
  "files": [
    {
      "path": "SKILL.md",
      "sha256": "..."
    }
  ],
  "package_hash": "sha256:..."
}
```

`package_hash` 的计算范围应覆盖除 `package_hash` 字段自身以外的所有文件内容和文件路径。

它和现有 hash 的关系：

```text
method_compile_hash:
  证明 Method 编译产物一致。

snapshot_digest:
  证明发布快照 source/compiled 内容一致。

package_hash:
  证明 ZIP 包整体内容未被篡改。
```

三者不能互相替代。

## 46. KB 依赖如何处理

医疗 Method 离线迁移最容易被忽略的是 KB。

不能只迁移 Method 逻辑，还要知道它依赖哪些知识来源。

### 46.1 默认只导出 KB dependency manifest

建议文件：

```text
dependencies/kb_dependencies.json
```

结构：

```json
{
  "schema_version": "kb-dependencies/v1",
  "dependencies": [
    {
      "doc_id": "source-env-doc-id",
      "doc_title": "成人社区获得性肺炎诊疗指南",
      "doc_type": "guideline",
      "version_label": "2024",
      "source_scope": "system",
      "required": true,
      "sha256": "sha256-of-source-file-or-text",
      "binding_scope": "evidence",
      "reason": "CAP 抗菌药选择和疗程判断需要指南证据"
    }
  ]
}
```

导入环境检查逻辑：

```text
按 sha256 精确匹配
→ 匹配不到时按 doc_title + version_label 候选匹配
→ 仍匹配不到则标记 missing_kb_dependency
```

缺 KB 的处理：

- 可以 staged。
- 可以 materialize 成 draft。
- 可以 dry-run，但相关 finding 可能 `insufficient_info` / `blocked`。
- 不允许 production publish，除非 evidence_policy 声明该 KB 是 optional。

### 46.2 `airgap` 模式可导出 KB 原文

如果导出时选择 `airgap`：

```text
kb_sources/
  {doc_id}/source.pdf
  {doc_id}/metadata.json
```

导入时可以创建或绑定 KB 文档。

但必须满足：

- 只有管理员可导出。
- 导出 UI 明确提示版权和院内资料风险。
- 不允许打包患者病历。
- 导入后仍要重新索引 KB。
- 重新索引后的 chunk id 可以变化，但 doc hash 和 retrieval trace 要能对齐。

## 47. 后端实现路径

### 47.1 新增导出服务

新增：

```text
backend/app/services/skill_package_export_service.py
```

职责：

- 加载 skill 和 version。
- 检查导出权限。
- 汇总数据库 JSON 字段。
- 合并 snapshot 内容。
- 合并 bundle root 文件。
- 生成 package manifest。
- 生成 dependency manifests。
- 生成 checksums。
- 输出 ZIP 文件或字节流。

建议核心函数：

```python
def export_skill_version_package(
    conn,
    *,
    skill_id: str,
    version_id: str | None = None,
    export_mode: str = "portable",
    include_kb_sources: bool = False,
    include_fixtures: bool = True,
    current_user: CurrentUser | None = None,
) -> SkillPackageExportResult:
    ...
```

返回：

```python
@dataclass
class SkillPackageExportResult:
    filename: str
    media_type: str
    content: bytes | BinaryIO
    package_hash: str
    manifest: dict[str, Any]
```

第一版可以先返回 bytes；包变大后改 StreamingResponse。

### 47.2 扩展导出 API

当前：

```text
GET /skills/{skill_id}/export
```

建议兼容扩展：

```text
GET /skills/{skill_id}/export?format=md
GET /skills/{skill_id}/export?format=package
GET /skills/{skill_id}/export?format=package&version_id=...
GET /skills/{skill_id}/export?format=package&export_mode=airgap
```

默认保持 `format=md`，避免破坏现有前端或外部调用。

医疗 Method 的 UI 默认调用 `format=package`。

### 47.3 生成导出包时如何取数

优先级：

1. 如果是 published version 且有 `snapshot_path`：

   - 读取 snapshot 的 `source/` 和 `compiled/`。
   - 用 `snapshot_digest` 写入 manifest。

2. 否则从 `skill_versions` 当前字段生成：

   - draft 也允许导出，但 manifest 标记 `is_published=false`。
   - draft 导出只能用于备份或迁移草稿，不能在目标环境直接 publish。

3. 如果有 `bundle_root_path`：

   - 复制 bundle root 中允许的文件。
   - 排除临时目录、运行产物、缓存、大文件工作区。

4. 如果有 `package_id`：

   - 读取原始 `skill_packages.manifest_json`。
   - 保留 origin package 信息。

5. 生成新的 export manifest：

   - 不直接复用旧 package_id。
   - 生成新的 package hash。

### 47.4 扩展导入服务

现有 `import_local_skill_package` 已经会读取 `skill.pkg.json`。

需要新增对 portable package 的识别：

```text
manifest.schema_version == "portable-skill-package/v1"
manifest.export_kind in ["portable_skill_package", "portable_method_package"]
```

增强点：

- 校验 `checksums.json`。
- 校验 `package_hash`。
- 读取 `dependencies/package_dependency_report.json`。
- 对 `method_type_manifest.json` 做 registry 检查。
- 对 `capabilities.json` 做本地 capability registry 检查。
- 对 `kb_dependencies.json` 做本地 KB 匹配。
- 把 dependency report 写回 `skill_packages.compatibility_report_json`。

### 47.5 扩展 materialize

当前 `materialize_local_skill_package` 主要通过 `create_skill_from_markdown` 创建 skill，然后设置：

- `pack_format`
- `skill_md_path`
- `runtime_mode`
- `execution_protocol`
- `agent_policy_json`
- `bundle_root_path`
- `package_id`
- `source_ref`
- `compatibility_status`
- `compatibility_report_json`
- `bundle_status`

对于 portable Method package，需要额外写回：

- `runtime_adapter`
- `runtime_bundle_json`
- `authoring_bundle_json`
- `reasoning_schema_json`
- `section_schema_json`
- `facts_contract_json`
- `report_template_json`
- `authoring_meta_json`
- `skill_config_json`
- `launch_contract_json`
- `compiled_dsl_json`
- `method_source_doc_id`
- `source_doc_ids_json`
- `method_version`
- `method_compile_hash`

但导入环境中的状态必须是：

```text
is_published = 0
dryrun_approved_at = null
last_dryrun_run_id = null
status = draft
```

也就是说，迁移的是“可复现草稿”，不是直接复制生产发布状态。

### 47.6 Publish Gate 增强

导入来源为 portable package 的 Method，publish gate 需要额外检查：

- package hash 已校验。
- materialized version 的 runtime bundle 与 package manifest 一致。
- dependency report 没有 blocking。
- capability requirements 全部满足。
- required KB dependencies 全部已绑定或已重新索引。
- 已在目标环境 dry-run approved。
- method_compile_hash 与导入后的 compiled bundle 一致。

如果这些不满足：

```text
publish blocked
```

但不影响 staged / materialized draft。

## 48. 前端实现路径

### 48.1 Skill 列表和详情页

在 Skill 列表或详情页增加：

```text
导出
  - 导出 SKILL.md
  - 导出离线部署包 (.skill.zip)
```

显示规则：

- 普通 prompt skill：两个选项都可用。
- 医疗 Method：默认突出 `.skill.zip`。
- draft：提示“草稿导出仅用于备份或迁移草稿，导入后仍需 dry-run / publish”。
- published：提示“导出当前发布版本”。

### 48.2 NL 临床方法页面

在 publish 成功后增加：

```text
下载离线部署包
```

同时显示：

- `method_version`
- `method_compile_hash`
- `package_hash`
- `support_level`
- `kb_dependencies` 数量

### 48.3 Package Studio

现有 `/skill-packages/{packageId}` 页面要增加：

- `Dependency Report` 面板。
- `KB Dependencies` 面板。
- `Capability Requirements` 面板。
- `Method Type Manifest` 面板。
- `Package Hash` 校验结果。
- `Materialize 后必须 dry-run` 提示。

按钮逻辑：

```text
兼容性 incompatible:
  禁止 materialize，除非是 clinical_method_bundle 且错误只属于可降级项。

dependency blocking:
  允许 staged，但 materialize 按错误类型决定。

缺 required KB:
  允许 materialize，禁止 publish。

缺 runtime adapter / capability:
  禁止 materialize 或运行前 blocked。
```

### 48.4 Package 列表

增加筛选：

- source_type: `local_upload` / `github` / `portable_export`。
- pack_format: `clinical_method_bundle` / `prompt_bundle` / `deep_agent_bundle`。
- import_status: `staged` / `materialized` / `blocked`。
- dependency_status: `ok` / `warning` / `blocking`。

## 49. 安全和合规边界

Portable Package 不能变成泄露数据的通道。

默认不导出：

- 患者病历原文。
- review run 输入。
- review run 输出。
- 审计日志全文。
- 用户上传的病例文件。
- 个人 KB 文档原文。
- 运行时临时工作区。
- LLM 中间思考内容。

可以导出：

- Method 定义。
- 结构化 schema。
- 脱敏 fixtures。
- 公开或系统级 reference。
- resource scripts。
- capability requirements。
- KB dependency manifest。

需要管理员确认才可导出：

- KB source files。
- 院内制度原文。
- 医保政策文件原文。
- 大型 reference PDFs。

导入时也要注意：

- 不信任 ZIP 中的脚本。
- scripts 只能作为 resource scripts，必须经过 compatibility scan。
- deep_agent / tool_runtime 包需要 sandbox preflight。
- 医疗 Method 即使通过 scan，也要 dry-run 才能 publish。

## 50. 与 Medical Method Creator 的关系

Portable Package 不是独立于 Method Creator 的旁路。

它应该成为 Method 生命周期的一环：

```text
Create
→ Preview
→ Dry-run
→ Publish
→ Snapshot
→ Export Package
→ Import Package
→ Materialize Draft
→ Dry-run in target environment
→ Publish in target environment
```

这能解决一个非常现实的问题：

```text
开发环境中用强模型创建 Method；
离线医院环境中只有弱模型运行 Method。
```

导出包带走的是结构化 Method，不是创建过程中的强模型能力。

目标环境只需要：

- 支持相同 runtime contract。
- 有所需 capability。
- 有所需 KB。
- 能按 execution_plan 运行。
- 能通过 dry-run。

这样就不会要求离线环境也有 Claude Opus 或 Codex 级别模型。

## 51. Portable Package 的 MVP 验收用例

### 51.1 普通 prompt skill

流程：

```text
创建 prompt skill
→ 导出 SKILL.md
→ 导出 .skill.zip
→ 离线导入
→ materialize
→ 运行
```

验收：

- `SKILL.md` round-trip 不丢核心字段。
- ZIP 导入能进入 Package Studio。

### 51.2 病历质控 Method

流程：

```text
创建病历质控 Method
→ dry-run approved
→ publish
→ export .skill.zip
→ 离线导入
→ dependency check ok
→ materialize draft
→ dry-run approved
→ publish
```

验收：

- `runtime_bundle_json` 不丢。
- `reasoning_schema_json` 不丢。
- `section_schema_json` 不丢。
- `facts_contract_json` 不丢。
- `method_compile_hash` 可校验。

### 51.3 CAP 用药点评 Method

流程：

```text
开发环境 support_level=generic_supported
→ 导出 package
→ 离线环境缺 infection_facts_v1
→ 导入 staged
→ materialize draft
→ dry-run 中相关判断 insufficient_info / blocked
→ publish gate 根据 evidence_policy 决定是否允许发布
```

验收：

- 缺领域优化不导致 package 无法导入。
- 缺 required KB 会阻断生产发布。
- UI 能解释“类型已开放，但领域优化缺失”。

### 51.4 医保申诉 Method

流程：

```text
包含 scripts + references + appeal artifact schema
→ export package
→ 离线导入
→ compatibility scan 检查 scripts
→ policy KB dependency check
→ materialize
→ dry-run
```

验收：

- scripts 进入 bundle root。
- references 可查看。
- appeal artifact schema 写回 version。
- 缺政策 KB 时禁止 publish。

## 52. 这部分方案的最终结论

Portable Package 必须成为医疗 Method 架构的一等公民。

最终设计原则：

```text
SKILL.md 适合阅读和简单 skill round-trip。
.skill.zip 适合真实迁移、备份、离线部署。
医疗 Method 默认导出 .skill.zip。
导入只进入 staged / draft。
目标环境必须重新 dry-run。
publish gate 以 dependency report、evidence policy、execution_plan、runtime_bundle 和 dry-run assertion 为准。
```

最重要的一句：

> 医疗 Method 的可移植性不能靠复制数据库，也不能靠重新让 LLM 创建一遍；必须靠可校验、可导入、可重新 dry-run 的 Portable Package。
