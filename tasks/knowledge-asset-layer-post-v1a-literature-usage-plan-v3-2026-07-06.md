# 知识资产层 post-v1a：文献/指南证据化、知识化与多投影使用计划 v3.3

- 日期：2026-07-07
- 状态：draft v3.3，基于 v1a 已实现后的重新收敛计划；本版从“规则转换中心”修订为“证据胶囊 + 知识条目 + 多投影 + validator/能力注册表”，并把运行事实能力收敛为消费约束与 gap，不作为文档资产层前置工程
- 前序：
  - 已实现基线：`tasks/knowledge-asset-layer-roadmap-and-v1a-plan-v2-2026-07-05.md`
  - 上游设计：`tasks/knowledge-distillation-asset-layer-design-v2-2026-07-04.md`
  - Claude 试验输入：`tasks/distilled-content-usage-and-issues-2026-07-06.md`
- 代码基线：v1a 已在 `main` 合并，核心提交到 `b8549160 fix(asset-v1a): close review gaps`

## 0. 重新定义目标

旧 v1a 计划解决的是一件必要但较窄的事：

> 已签核的 PPI 规则和字典资产，如何被确定性审方引擎原子加载、fail-closed 执行、带证据落审计。

本计划解决的是更上层的问题：

> 面对大量医学文献、指南、说明书、专家共识，系统如何识别哪些信息值得保留，如何拆成可审计的知识资产，并分别供 chat、RAG、skill、人工审核使用。

因此主轴不是：

```text
文档 -> 规则卡 + clinical_dictionaries -> deterministic engine
```

而是：

```text
文档
  -> 原文证据层
  -> Evidence Capsule（证据胶囊）
  -> Knowledge Claim / Knowledge Item（知识主张/条目）
  -> 使用方式路由
  -> Validator asset / Structured RAG / Checklist / Reasoning Pack / Human review / Gap report
  -> chat + RAG + skill 消费
```

规则和字典只是其中一种出口。只有能被确定性 validator 稳定执行、且证据和输入字段闭合的条目，才进入 hard finding 路径；其他条目仍然可以作为结构化检索、解释、人工核对清单、复杂论证包或能力缺口输入。

### 0.1 外部 review 吸收口径

Claude review 指出的核心风险成立：**抽象层 schema 必须尽早被真实下游消费验证**。本版据此调整：

- v3a 不再先横向建表和导入 497 项；v3a-0 必须先用最薄脚手架验证 **DDI 维度纵向闭环**：knowledge item -> 标准 `ddi_catalog.interacting_drugs` -> asset collection -> engine `ddi_pair_in_catalog` 命中 -> golden/DB smoke。
- `normalized_payload` 不再允许是空对象；至少为 DDI/dose/admin/definition/recommendation/evidence_summary 定义 v1 schema。可执行维度必须逐字段对齐 engine 实际 `entry.get(...)` 读取路径，不能只写概念字段。
- 知识侧实体归一前置为地基任务；运行事实能力只做现有 skill/engine facts 盘点和 gap 标注。v3a 不启动独立病历事实抽取工程。
- `executability` 不再是 item 的全局单值；item 只记录最大可执行潜力、显式条件和 `required_facts`，实际执行深度由 `item × consumer facts contract × 当前运行事实` 解析。
- A 层条件判断的必要性来自临床指南知识的本性：大量指南表达的是“在有 X 且无 Y 的患者，考虑/避免 Z”。具体样例只验证工程契约，不用来证明 A 层该不该存在。
- v3a-0 同时验证三条薄链路：DDI/dose 这类可执行投影能进现有 engine；条件知识在当前 PPI skill facts 不足时能被正确标注 required_facts gap，并降级为 structured RAG/checklist/insufficient_info；非规则知识能进入 source/structured RAG 并回到原文证据。永久表、registry、UI 在三条薄链路后再铺。

### 0.2 v3 字段审计修订

本计划的 executable payload 不再声称“看起来像 engine 字段”即可通过。每个可执行 item_type 必须同时定义：

- `normalized_payload`：知识层归一字段，服务跨文档治理、冲突和审核。
- `runtime_projection`：投影到某个消费口后的目标形态。
- `engine_projection`：`runtime_projection` 的一种，指写入 `clinical_dictionaries_json` 的真实 engine 条目形状。
- 字段映射测试：至少一个样本必须真投影进目标字典，并被 `engine.py` 对应 op 命中。

没有 `engine_projection` 或映射测试的字段只能作为治理 metadata，不得参与 `max_execution_class="executable"` 判定。

### 0.3 运行边界：谁负责什么

本文后续说“系统自动”时，必须区分三层：

| 层级 | 角色 | 可以自动 | 不能自动 |
|---|---|---|---|
| 建设期/资产生产期 | Codex / Claude / 强模型 + 开发者 + 专家 | 文档蒸馏草稿、字段抽取、候选归一、能力缺口分析、资产包生成建议 | 直接绕过人工签核发布医疗 hard rule |
| yxdp2 平台 | 存储、校验、审核、路由、投影、发布门禁 | 已注册 capability 的确定性路由、字段校验、source_ref 校验、runtime projection、golden/冒烟测试、hash/签名 | 自动发明新的生产级 validator/capability |
| 院内运行期 | 小模型 + deterministic engine + 已发布资产 | 消费已发布资产、受限解释、证据绑定、insufficient_info 降级 | 临场蒸馏指南、创建新规则能力、自动新增 capability、把 RAG 直接变 hard finding |

因此，本计划不是要求院内 7B/27B 模型完成任意文档理解和能力演化。复杂蒸馏和新能力设计发生在建设期；院内部署只消费已审核、已投影、已发布的资产。

## 1. v1a 已完成能力与边界

### 1.1 已完成能力

v1a 是后续所有工作的硬底座，保留并复用：

- `rule_collections / rule_assets / rule_asset_sources`：发布态可执行资产。
- `clinical_dictionaries_json`：引擎使用的冻结字典。
- `binding_role='asset'`：资产绑定与普通文本检索绑定隔离。
- `skill_versions.asset_source_mode='asset'`：PPI deterministic engine 从 DB asset 原子加载。
- collection 级签核、content_hash、version、stale、fail-closed。
- SourceRef / quote_hash / evidence provenance 透传。
- asset vs legacy golden diff 与 DB-backed smoke。

### 1.2 不能把 v1a 误认为已经解决的问题

v1a 没有解决：

- 文献如何分型。
- 指南内容如何拆成通用知识条目。
- 非可执行知识如何被 chat/RAG 使用。
- skill 如何同时编排规则、结构化检索、原文检索和 LLM 判断。
- 多文档冲突、优先级、证据等级如何治理。
- 上百上千份文献的批量分流和质量验收。

### 1.3 兼容原则

- 不改 v1a asset-mode engine 的语义。
- 不把未投影成 validator asset 的知识条目塞进 `rule_assets` 当规则。
- 不把 asset 本体直接变成 searchable 文档；可检索能力通过 projection 生成。
- 现有 PPI skill 可继续用 v1a 的 7 条规则和字典运行。
- 旧的 Claude 497 项蒸馏结果不丢弃，但降级为 staging knowledge items，不视为可执行规则。

## 2. 第一性原则

### P1 文献不是一种资产

不同文档的默认出口不同。hard validator 的可靠基线优先来自药品说明书、本院制度/医保规则；指南/专家共识的大头默认进入条件判断、结构化 RAG、checklist 和 reasoning context，不强行产硬规则。

| 文档类型 | 主要产物 | 默认 validator 策略 |
|---|---|---|
| 药品说明书 | 剂量、禁忌、给药、相互作用、特殊人群 | hard validator 主来源 |
| 本院制度/医保规则 | 本地约束、准入/支付规则 | hard validator 主来源，但需本地优先级和事实契约闭合 |
| 审方规则专家共识 | 审核维度、警示级别、推荐限制、定义 | 条件判断 + RAG；只把字段闭合的小子集进 validator |
| 临床指南/专家共识 | 推荐、适应证、风险分层、证据等级 | 条件判断 + RAG；默认不逼成 hard rule |
| RCT/Meta/系统综述 | 证据 claim、效果/风险结论 | 默认不直接产 hard rule |
| 叙述性综述/教材 | 背景解释、术语说明 | RAG/Chat 为主 |

对当前 PPI 共识 497 项：不再把它们当“可执行规则主来源”。它们主要进入条件判断、结构化 RAG、checklist 和 gap report；DDI 纵向样本只用于验证 schema/engine 字段链路，不等于把共识 497 项批量发布成生产 hard rule。

### P2 拆得细不等于能执行，能保存不等于能硬判

每条信息必须先回答：

```text
它是事实、定义、推荐、限制、风险因素、证据结论，还是可执行判定？
```

只有满足以下条件的信息才进入确定性规则：

- 输入字段可获得。
- 触发条件可归一。
- 阈值/集合/逻辑明确。
- 冲突优先级已定。
- 可用 fixture 回归。
- 证据 source_ref 闭合。

不满足这些条件的信息不应该被丢弃，而应该进入结构化 RAG、checklist、reasoning pack、human review 或 gap report。

### P3 RAG 不等于原文 chunks

RAG 应分层：

- Source RAG：找原文段落、表格、页码、quote。
- Structured Knowledge RAG：找已蒸馏、已签核的知识条目。
- Rule Asset RAG：找已发布规则卡及其解释。
- Definition RAG：找术语、风险分层、外部定义。
- Conflict RAG：找冲突说明和优先级裁决。

### P4 skill 不只能用规则

skill 的正确形态是编排器：

```text
validator/rule asset：负责硬判
结构化知识检索：负责找已蒸馏知识
原文检索：负责找出处
checklist：负责提示人工核对
reasoning pack：负责复杂解释和候选论证
LLM 判断：负责半确定语境
人工/insufficient_info：负责无法稳定判定的部分
```

区别不是能不能用，而是谁对最终结论负责。

### P5 抽象必须被纵向消费验证，但不是所有抽象都通向规则

通用底座不能先横向铺完整 schema、projection、router，再到后期才发现无法被真实消费。每新增一类可执行知识，必须至少有一个 validator 纵向闭环验证：

```text
knowledge_item -> runtime_projection -> validator/asset-mode engine -> finding/evidence -> golden
```

v3a-0 选择 DDI 作为第一条 validator 投影针，因为 DDI 的字段、触发条件和现有 engine 消费结构最清楚；同时必须选择一条条件知识分流针，因为这才验证指南/共识知识能否在“不扩大运行事实能力”的前提下被正确使用。

条件分流针的作用不是证明 A 层是否必要，也不是启动病历事实抽取。A 层必要性来自领域本性：临床指南和共识的大量知识天然是多信号、带排除条件、带患者状态的判断。v3a 只回答“这条知识需要哪些事实、当前药学点评 skill 有没有、没有时如何安全降级”。

对不可执行知识，也必须有消费验证：

```text
knowledge_item -> structured projection / checklist / reasoning pack -> chat/skill context -> source_ref evidence
```

### P6 capability 自动路由，不让人选择底层转换器

产品和普通开发心智不应该是“选择哪个底层转换器”，而应该是：

```text
knowledge item
  -> capability registry 自动匹配
  -> 能硬判：生成 validator asset
  -> 不能硬判：生成 structured RAG / checklist / reasoning pack
  -> 表达不了但高频：进入 capability gap
```

新增 capability 是平台开发行为，不是院内模型或药师日常操作。

### P7 指南规模化默认轻量，条件判断才重结构化

上百份指南如果每条内容都变成可审核 `knowledge_item`，人工审核和治理成本会失控。默认分两层：

```text
B 层：循证、机制、背景、长篇推荐
  -> entity-tagged source RAG
  -> 基本自动，按药品/诊断/人群/证据等级打轻量标签

A 层：会改变点评结论的条件判断
  -> evidence capsule + knowledge item + condition_expression + required_facts
  -> 小而核心，人工精修，可进入 validator/checklist
```

也就是说，结构化不是越多越好。只有会影响 skill 判断、核对、冲突治理或复用的内容才进入重结构化；其余大头以实体标注 RAG 承载。

### P8 运行事实能力是消费约束，不是文档资产层主体

条件化指南知识能不能硬判，取决于消费它的 skill 已经能拿到哪些运行事实。但这不意味着文档资产层 v3a 要先建设完整病历事实抽取系统。

v3a 的边界是：

- 文档侧：把指南、说明书、共识拆成带出处的 knowledge items。
- 路由侧：为每条 item 标注 `required_facts`、`max_execution_class`、`usage_tags` 和 gap。
- 消费侧：只按当前 skill/engine 已有 facts contract 判断能否 hard rule。
- 缺事实时：降级为 structured RAG、checklist、candidate、insufficient_info 或 capability/fact gap。

v3a 必须做的是“现有药学点评 facts 能力盘点”，不是“5-10 份病历抽取勘查”。盘点输出：

- 当前 PPI deterministic engine / PPI skill 已可用的输入事实。
- 每类 knowledge item 需要的 `required_facts`。
- 当前可 hard rule 的子集。
- 需要降级为 RAG/checklist 的子集。
- 高频但当前 facts 不足的 `fact_gap`，作为后续专项，不阻塞 v3a。

如果某个 consumer 的 facts contract 不覆盖 item.required_facts，系统不能把该 item 当 hard finding，只能降级为 checklist、candidate 或 insufficient_info。

## 3. 新增核心抽象：Evidence Capsule + Knowledge Item + Projection

### 3.1 角色

`Evidence Capsule` 是原文证据的最小可审计单位；`Knowledge Item` 是从证据中提炼出的知识主张；`Projection` 是知识面向某个消费口的使用形态。

三者关系：

```text
kb_documents/kb_chunks
  -> evidence_capsules
     -> knowledge_items
        -> validator assets / clinical_dictionaries
        -> checklist items
        -> reasoning packs
        -> searchable projections
        -> human review tasks
        -> capability gap reports
```

`rule_assets` 只是 validator assets 的一种历史形态。知识底座的主目标不是“把文档都变成规则”，而是让每条有价值信息都有正确出口。

### 3.2 Evidence Capsule 最小 schema

Evidence Capsule 必须能在 UI 上单独查看和审核。它回答的是“原文证据是什么”，不回答“应该怎么用”。

```json
{
  "capsule_id": "string",
  "source_doc_id": "string",
  "source_doc_type": "drug_label|review_consensus|clinical_guideline|local_policy|rct|meta_analysis|systematic_review|narrative_review|other",
  "domain": "string",
  "knowledge_scope": "string",
  "page_no": 1,
  "section": "string|null",
  "quote_text": "原文摘录",
  "quote_hash": "string",
  "source_chunk_id": "string|null",
  "evidence_grade": "string|null",
  "detected_topics": ["ddi", "dose", "recommendation"],
  "extraction_status": "draft|needs_review|approved|rejected",
  "quality_flags": []
}
```

最小验收：

- quote_hash 必须由原文 quote 计算，不能由模型自由生成。
- 缺 `source_chunk_id` 的 capsule 可以入 staging，但不能支撑 hard finding。
- 一个 capsule 可以派生多个 knowledge item；一个 knowledge item 也可以引用多个 capsule。

### 3.3 Knowledge Item 最小 schema

Knowledge Item 表达“文献说了什么”，但不承诺一定可执行。它位于 evidence capsules 与各类消费投影之间：

```text
evidence_capsules
  -> knowledge_items
     -> validator assets
     -> checklist
     -> structured RAG
     -> reasoning pack
     -> capability gap
```

```json
{
  "item_id": "string",
  "collection_id": "string",
  "domain": "string",
  "knowledge_scope": "string",
  "source_doc_id": "string",
  "source_doc_type": "drug_label|review_consensus|clinical_guideline|local_policy|rct|meta_analysis|systematic_review|narrative_review|other",
  "evidence_capsule_ids": ["string"],
  "item_type": "dose|ddi|admin|indication|contraindication|special_population|definition|risk_factor|recommendation|evidence_summary|evidence_claim|documentation_required|treatment_prerequisite|timing_window|meta|policy_constraint",
  "subject": {
    "raw": {},
    "drug_ids": ["string"],
    "drug_class_ids": ["string"],
    "condition_ids": ["string"],
    "lab_ids": ["string"],
    "population_ids": ["string"],
    "unresolved_terms": ["string"]
  },
  "claim_text": "指南原意的结构化短句",
  "normalized_payload": {
    "schema_version": "knowledge-item-payload/<item_type>/v1"
  },
  "applicability": {
    "schema_version": "knowledge-item-applicability/v1"
  },
  "condition_expression": {
    "schema_version": "knowledge-item-condition/v1",
    "logic": "all|any|none|null",
    "signals": [
      {
        "fact_ref": "prescriptions.normalized_drug_names",
        "op": "exists|contains|equals|in|not_in|gt|gte|lt|lte|between|regex|unsupported",
        "value": "string|number|boolean|array|null",
        "normalized_ref": "drug_id|condition_id|lab_id|population_id|null",
        "negate": false
      }
    ]
  },
  "required_facts": [
    "prescriptions.normalized_drug_names",
    "patient_facts.diagnoses",
    "clinical_decision_facts.lab_results"
  ],
  "evidence_grade": "string|null",
  "alert_level": "禁用|不推荐|慎用|关注|null",
  "source_refs": [
    {
      "doc_id": "string",
      "source_chunk_id": "string",
      "page_no": 1,
      "section": "string|null",
      "quote_text": "string",
      "quote_hash": "string"
    }
  ],
  "max_execution_class": "executable|support_only|conflict_pending|archival_only",
  "usage_tags": ["validator", "structured_rag", "checklist", "reasoning_pack", "llm_assess", "human_review", "definition", "projection", "explanation", "capability_gap"],
  "consumer_execution": {
    "resolved_by_consumer": true,
    "default_when_required_facts_missing": "checklist|insufficient_info|support_only"
  },
  "runtime_projection": {
    "kind": "validator_asset|clinical_dictionary|structured_projection|checklist|reasoning_pack|gap_report|none",
    "target_ref": "string|null"
  },
  "capability_match": {
    "capability_id": "ddi_pair|dose_range|admin_constraint|structured_projection|none",
    "match_status": "matched|missing_fields|missing_runtime_input|unsupported|conflict_pending"
  },
  "intended_consumers": ["chat", "rag", "skill", "reviewer", "validator", "asset_factory"],
  "review_status": "draft|machine_rejected|needs_review|approved|rejected|published",
  "quality_flags": []
}
```

`condition_expression.signals[]` 的最小语义：

- `fact_ref` 必须来自当前 consumer facts inventory 或稳定枚举；没有对应事实时只能降级，不得 hard finding。
- `op` 必须是平台已实现的确定性算子；未知算子写 `unsupported` 并进入 checklist/gap。
- `value` 用于字面值、阈值或集合；`normalized_ref` 用于指向 subject/字典归一 id。二者至少一个存在。
- `negate=true` 表达排除条件，如“无活动性出血”“未使用二线治疗”。
- v3a-0 只要求支持 `exists/contains/equals/in` 和 `unsupported`；数值阈值和区间可以在 v3b 后扩。

`source_refs` 是从 `evidence_capsules` 派生的冗余快照，便于消费口快速返回证据；source of truth 仍是 capsule。hard finding 必须能追回完整 capsule。

证据一致性不变量：

```text
capsule.quote_text 订正
  -> quote_hash 重算
  -> 引用该 capsule 的 item.source_refs 快照失效
  -> 已发布 validator asset / rule_asset / projection 标记 stale
  -> 重新投影 + golden/冒烟测试 + reviewer 重新签核
```

如果某个消费口选择读时反查 capsule 而不保存 source_refs 快照，也必须在 audit 中记录 capsule_id 和读取时 quote_hash。禁止出现 finding 引用订正前错误证据但资产仍显示 fresh 的状态。

`max_execution_class` 表达知识条目的最大可执行潜力，不等于任何 skill 的实际执行深度。运行时必须用 `required_facts + condition_expression + consumer facts contract + 当前运行事实` 解析实际结果：

```text
same knowledge item
  + 病历点评 facts contract(诊断/症状/化验可用) -> validator/candidate finding
  + 审方表格 facts contract(只有药品/剂量) -> checklist 或 insufficient_info
```

### 3.4 最小 normalized_payload schema

这些 schema 由现有 engine 标准字段反推，先覆盖能纵向验证的维度。没有满足对应 payload 且无法投影成对应 `engine_projection` 的 item，不得标 `max_execution_class="executable"`。

硬规则：

- 每个可执行 payload 字段必须能指到 engine 的读取位置，例如 `entry.get("drug")`、`entry.get("single_dose")`、`constraint.get("required_route")`。
- 知识层可以保留 canonical id、category 等治理字段，但这些字段默认不等于 engine 可读字段。
- projection/router 不得静默丢弃字段；未映射字段必须进入 `quality_flags` 或 `metadata.unused_by_engine`。
- v3a-0 的 DDI 测试必须验证：knowledge item -> `ddi_catalog.interacting_drugs[]` -> `_matching_ddi_entries` -> `_ddi_asset` -> finding/evidence。

**DDI payload -> `ddi_catalog.interacting_drugs`**

```json
{
  "schema_version": "knowledge-item-payload/ddi/v1",
  "interacting_drug_id": "digoxin",
  "drug": "地高辛",
  "aliases": ["digoxin", "地高辛"],
  "anchor_ppis": ["奥美拉唑"],
  "applies_class_wide": false,
  "severity": "low|medium|high|critical|undetermined",
  "mechanism": "string",
  "ppi_management": "string",
  "monitoring": "string",
  "metadata": {
    "drug_display_name": "地高辛",
    "category": "cardiac_glycoside|null"
  }
}
```

DDI 的 `engine_projection` 直接写入 `ddi_catalog.interacting_drugs[]`，必须包含 engine 实读的 `drug` 主键。`engine.py` 当前读取路径：

```text
_entry_anchor_applies: applies_class_wide, anchor_ppis
_matching_ddi_entries: drug, aliases
_ddi_asset: drug, severity, mechanism, ppi_management, monitoring
```

因此 `interacting_drug_id` 是治理 id，不可替代 `drug`。

**Dose payload -> `dose_regimens.entries`**

v3b 的默认 validator 投影目标是 `dose_regimens.entries`，不是 `dose_table.entries`。原因是 `dose_regimens` 支持药品归一、适应证、途径、单次剂量、日剂量、频次和疗程；`dose_table` 是 legacy/fallback 形态，只读 `match/single_dose_min/single_dose_max`，不能表达指南中的完整 regimen。

```json
{
  "schema_version": "knowledge-item-payload/dose/v1",
  "regimen_id": "ppi_consensus_omeprazole_gerd_iv",
  "drug": {"canonical_name": "奥美拉唑", "class_id": "PPI", "aliases": ["omeprazole", "奥美拉唑"]},
  "indication_text": "胃食管反流病",
  "dosage_form": ["注射剂"],
  "indication_tags": ["GERD"],
  "route": "oral|iv|iv_drip",
  "single_dose": {"min": 40, "max": 40, "unit": "mg", "text": "40 mg"},
  "daily_dose": {"min": 40, "max": 40, "unit": "mg", "text": "40 mg/day"},
  "frequency": {"normalized": ["qd"], "text": "每天1次"},
  "duration": {"min_days": 2, "max_days": 3, "text": "2-3 d"},
  "population": {"age_group": "adult", "special_conditions": []}
}
```

Dose 的 `engine_projection` 写入 `dose_regimens.entries[]`，必须满足当前 engine 读取：

```text
_regimen_drug_matches: drug.canonical_name / drug.class_id / drug.aliases
_matching_dose_regimens: indication_tags, route
_regimen_dose_limits_for_rx: single_dose.min/max
_regimen_daily_dose_limits_for_rx: daily_dose.min/max, or single_dose.min/max + frequency.normalized
_regimen_asset: regimen_id, indication_text, drug.canonical_name, single_dose, frequency, route, duration
```

如果未来要投影到 `dose_table.entries`，必须定义独立 payload：`match/single_dose_min/single_dose_max`，并单独做 engine 命中测试；不得把 `dose_regimens` 的嵌套结构假装成 `dose_table`。

**Admin payload -> `administration_constraints.entries`**

```json
{
  "schema_version": "knowledge-item-payload/admin/v1",
  "constraint_id": "ppi_consensus_omeprazole_iv_admin",
  "drug": {"canonical_name": "奥美拉唑", "class_id": "PPI"},
  "route_scope": ["iv_drip"],
  "required_route": "iv_drip",
  "diluents": ["0.9%氯化钠注射液", "5%葡萄糖注射液"],
  "min_infusion_minutes": 20,
  "max_infusion_minutes": null,
  "max_reconstituted_solution_hours": 12,
  "max_duration_days": null,
  "metadata": {
    "constraint_type": "route|diluent|infusion_time|reconstitution_time|co_administration|duration",
    "forbid_other_diluents": true
  }
}
```

Admin 的 `engine_projection` 写入 `administration_constraints.entries[]`，必须满足当前 engine 读取：

```text
_matching_administration_constraints: drug.canonical_name, route_scope
_administration_constraint_violations: required_route, max_duration_days, diluents, min_infusion_minutes, max_infusion_minutes, max_reconstituted_solution_hours
_constraint_asset: constraint_id, drug.canonical_name, required_route, max_duration_days, diluents, min_infusion_minutes, max_infusion_minutes, max_reconstituted_solution_hours
```

`constraint_type` 与 `forbid_other_diluents` 只作为治理 metadata；当前 engine 不读取它们，不能把它们当 runtime 行为开关。

**Definition / recommendation / evidence payload**

这些默认不进 hard rule，但必须结构化到可检索、可解释：

```json
{
  "schema_version": "knowledge-item-payload/definition/v1",
  "term_id": "upper_gi_bleeding_high_risk",
  "term_display": "上消化道出血高危患者",
  "definition_text": "string",
  "depends_on_external_ontology": ["Forrest"]
}
```

### 3.5 知识侧归一与运行事实契约

`subject` 不允许只存自由文本，`required_facts` 也不能只写成自然语言说明。v3a 只建设知识侧归一，并引用现有 consumer facts contract：

1. 知识侧 subject 归一：文献说的是哪个药、诊断、检验、人群或状态。
2. 运行事实契约引用：这条知识若要 hard rule，需要 consumer 提供哪些事实。

v3a-0 先盘点当前 PPI skill/engine 已有事实能力，v3a-1 再落最小知识侧归一契约：

- 药品：复用现有 PPI drug master / aliases，形成 `drug_ids`、`drug_class_ids`。
- 诊断：先接 ICD-10 或院内诊断字典的最小映射表，无法归一的进入 `unresolved_terms`。
- 检验：先接 LOINC 或院内检验字典的最小映射表，无法归一的进入 `unresolved_terms`。
- 人群/状态：建立内部 canonical ids，如 `elderly`、`pregnancy`、`severe_hepatic_impairment`。
- `required_facts`：使用稳定路径或枚举表达，例如 `prescriptions.normalized_drug_names`、`prescriptions.route`、`patient.diagnoses`、`labs.egfr`、`treatment_history.prior_line_failure`。不要求 v3a 实现所有路径，只要求能被 gap report 统计。

v3a-1 的归一边界必须封住：只覆盖 v3a-0 三类样本文档和 PPI 497 项中实际出现的术语；不建设通用 ICD-10/LOINC 映射库。归不了的术语进入 `unresolved_terms`，不阻塞入库、RAG 或 checklist，只阻止自动 hard rule 和自动冲突裁决。

归一不完整不阻止入库，但会影响分流：

- 知识侧 subject 缺关键归一 id 的 item 不能进入 `max_execution_class="executable"`，冲突治理也不能自动裁决。
- 当前 consumer facts contract 缺失某个 `required_facts` 时，该条件 item 不能产生 hard finding，只能降级为 checklist、candidate 或 insufficient_info。
- v3a-0 必须输出 fact gap 统计：哪些知识可被当前 PPI skill 直接执行，哪些只能 RAG/checklist，哪些高频事实缺口值得后续专项建设。

### 3.6 Capability Registry

Capability Registry 是平台内部能力注册表，不是药师要选择的 UI 概念。它负责把知识条目自动路由到已注册能力。

Capability Registry 不参与 v3a-0 的最薄承重针。v3a-0 可以用手写 fixture/JSON 映射验证 DDI hard-rule、条件分流和 source/RAG 三条薄链路；只有薄链路成立后，v3a-1 才把已验证的匹配逻辑产品化成 registry。

每个 capability 至少声明：

```json
{
  "capability_id": "ddi_pair",
  "display_name": "药物相互作用判定",
  "accepted_item_types": ["ddi"],
  "required_payload_fields": ["drug", "aliases", "severity", "mechanism", "ppi_management"],
  "required_source_ref": ["doc_id", "source_chunk_id", "quote_text", "quote_hash"],
  "required_runtime_facts": ["prescriptions.normalized_drug_names"],
  "output_projection": "clinical_dictionaries.ddi_catalog.interacting_drugs",
  "validator_entrypoint": "ppi_engine.ddi_pair_in_catalog",
  "failure_reasons": ["missing_fields", "missing_runtime_input", "source_ref_incomplete", "conflict_pending"],
  "golden_tests": ["ddi_pair_asset_mode_smoke"]
}
```

自动路由规则：

```text
knowledge_item
  -> find matching capabilities by item_type + normalized_payload
  -> validate required fields/source_ref/runtime facts
  -> if matched: generate runtime_projection draft
  -> if not matched but useful: route to structured RAG/checklist/reasoning pack
  -> if unsupported and recurring: route to capability gap
```

capability gap 最小输出：

```json
{
  "gap_id": "string",
  "gap_type": "missing_capability|missing_runtime_fact|unsupported_payload|conflict_governance",
  "suggested_capability": "treatment_prerequisite|null",
  "sample_item_ids": ["string"],
  "source_doc_types": ["local_policy", "clinical_guideline"],
  "missing_runtime_facts": ["treatment_history", "treatment_outcome"],
  "why_existing_capabilities_fail": "string",
  "recommended_next_action": "structured_rag_only|build_fact_extractor|design_new_capability|human_policy_review"
}
```

新增 capability 是平台开发和专家评审动作；院内模型、普通操作者和普通 skill 作者不创建 capability。

### 3.7 与 v1a 的关系

- `rule_assets` 仍然只放可执行规则。
- `clinical_dictionaries_json` 仍然只放 engine 真实读取的标准字典。
- `knowledge_items` 可以被投影成 validator assets / `rule_assets` / 字典，但不能直接冒充规则。
- `knowledge_items` 可以生成 searchable projection、checklist、reasoning pack，供 chat/RAG/skill/人工审核使用。
- 每个投影产物必须反向记录来源 capsule ids 与 item ids。

### 3.8 统一存储但不混用

所有蒸馏条目进入统一的 `knowledge_items` 平台表，但靠以下字段形成硬边界：

- `source_doc_id/source_doc_type`：保留文档来源边界。
- `domain`：医学领域或业务域，如 `ppi_medication_review`、`anticoagulation`、`medical_insurance`。
- `knowledge_scope`：更细的知识集合边界，如 `ppi_consensus_2022`、`ppi_drug_labels_2026`、`hospital_policy_v1`。
- `item_type`：知识形态。
- `max_execution_class + usage_tags`：最大可执行潜力和消费方式；实际执行深度由消费端 facts contract 解析。
- `review_status`：治理状态。
- `runtime_projection`：是否已经投影到某个消费产物。

平台允许统一查询和跨文档去重，但任何消费口都不得默认读取全库。chat/RAG/skill 必须通过显式 scope、projection 或 binding 取子集。

## 4. 使用方式路由

### 4.1 PPI 共识类文档的分流

以《质子泵抑制剂审方规则专家共识》为例：

| 内容 | 正确归宿 |
|---|---|
| 奥美拉唑 + 氯吡格雷 | DDI knowledge item -> `ddi_pair` capability -> `ddi_catalog.interacting_drugs` -> validator finding |
| 给药途径/溶媒/输注时间 | admin knowledge item -> `admin_constraint` capability -> `administration_constraints.entries` -> validator finding |
| 剂量/频次/疗程 | dose knowledge item -> `dose_range` capability -> `dose_regimens.entries` -> validator finding |
| “慢性胃炎仅在特定条件下可用 PPI” | recommendation/conditional indication item -> structured RAG + checklist；只有条件字段稳定后才进入 validator |
| Forrest 高危定义 | definition item -> definition RAG / risk model dependency |
| 老人“无需调整剂量” | special_population item -> explanation / structured RAG；通常不产 hard finding |
| 证据等级定义 | meta item -> evidence display / reviewer context |
| 长篇推荐意见 | recommendation item -> reasoning pack / chat / RAG / evidence-bound LLM candidate assessment |
| “长期用药需评估风险” | checklist item -> skill 输出人工核对项，不直接判违规 |
| 多条反复出现但现有 capability 表达不了的条件 | capability gap -> 平台 roadmap，不在院内自动新增能力 |

### 4.2 max_execution_class、usage_tags 与消费端执行深度

每条 item 必须被机器或 reviewer 标注粗粒度 `max_execution_class`，再用 `usage_tags` 表达可用出口。但 `max_execution_class` 只是知识本身的最大潜力，不是全局固定执行结果。实际执行深度必须由消费端按 facts contract 现场解析。

| max_execution_class | 含义 | 可能消费口 |
|---|---|---|
| executable | 条件和字段在某些消费者下可确定性判定 | validator assets / rule_assets / engine / checklist |
| conflict_pending | 与其他文档冲突，待裁决 | 冲突队列 |
| support_only | 不直接硬判，但可支持解释/检索/checklist/LLM | chat/RAG/skill context/human review |
| archival_only | 存档，不参与运行 | 审计/复核 |

初始分类规则：

- `item_type in {ddi,dose,admin}` 且 `normalized_payload` 满足对应 schema、subject 关键实体已归一、source_ref 完整、无冲突、capability 匹配成功 -> `max_execution_class="executable"` + `usage_tags=["validator"]`。
- 条件适应证/前置条件/资料要求类 item 如果有显式 `condition_expression` 与 `required_facts` -> `max_execution_class="executable"`，但只有消费者 facts contract 覆盖 required_facts 时才进入 validator；否则降级 checklist 或 insufficient_info。
- 长文本推荐、条件适应证、需语境综合但证据完整 -> `support_only` + `usage_tags=["structured_rag","reasoning_pack","llm_assess"]`。
- 定义/术语 -> `support_only` + `usage_tags=["definition","structured_rag"]`。
- 需要人工核对但不能硬判 -> `support_only` + `usage_tags=["checklist","human_review"]`。
- 缺关键归一 id、缺 source_ref、需要外部定义但未补齐 -> `support_only` + `usage_tags=["human_review"]` 或 `archival_only`，不得进入 validator。
- 现有 capability 表达不了但同类高频出现 -> `support_only` + `usage_tags=["capability_gap"]`，进入建设期能力缺口池。
- 与同 subject 高优先级文档冲突 -> `conflict_pending`。

消费端解析规则：

```text
actual_execution_depth = resolve(
  item.max_execution_class,
  item.required_facts,
  item.condition_expression,
  skill.facts_contract,
  current_runtime_facts
)
```

示例：

| 知识 | 病历点评消费者 | 审方表格消费者 |
|---|---|---|
| 慢性胃炎伴消化道出血/高危因素时可考虑 PPI | 若诊断、症状、化验/病程事实可抽取，条件可求值，可进入 validator/candidate finding | 若只有药品、剂量、给药途径，条件不可求值，输出 checklist 或 insufficient_info |

## 5. 多口消费契约

### 5.1 Chat

Chat 不直接读 `rule_collections` 本体，而读已发布 projection；projection 可以来自 knowledge item、definition、reasoning pack 或 rule explanation。

```text
question
  -> structured knowledge search
  -> source evidence search
  -> answer with citations
```

Chat 可回答：

- “指南对奥美拉唑注射剂怎么要求？”
- “为什么奥美拉唑和氯吡格雷不推荐联用？”
- “这个推荐的证据等级是什么？”
- “哪些内容是规则，哪些只是建议？”

验收：

- 每个回答至少能回到 `source_refs.quote_text`。
- 结构化 item 命中要展示 item_type、evidence_grade、alert_level。
- 不允许只引用 projection 文本而不引用原文 source_ref。

### 5.2 RAG

RAG 需要两个索引面：

1. 原文索引：来自 `kb_chunks/retrieval_chunks`。
2. 结构化投影索引：由 `knowledge_items`、`rule_assets`、definitions、reasoning packs、checklist summaries 生成。

Projection doc 规则：

- `doc_type` 使用普通可检索类型或新增 `knowledge_projection`。
- `is_searchable=true`。
- 每个 projection chunk 必须包含 `generated_from`。
- projection chunk 不能成为 source of truth；只用于召回，最终证据仍指向 source_ref 原文。

### 5.3 Skill

Skill 可以声明混合依赖：

```json
{
  "requires": {
    "validator_asset": true,
    "structured_knowledge_search": true,
    "source_evidence_search": true,
    "checklist": true,
    "reasoning_pack": false,
    "llm_assessment": false
  }
}
```

Skill 的绑定粒度不是“全库 knowledge_items”，而是：

```text
skill_id
  -> validator asset / rule collection(s)
  -> structured knowledge projection(s)
  -> checklist projection(s)
  -> reasoning pack scope(s)
  -> source document scope(s)
  -> optional LLM assessment scope(s)
```

绑定必须带过滤条件：`domain`、`knowledge_scope`、`item_type`、`max_execution_class`、`review_status`、`facts_contract_id`。没有绑定的知识条目对该 skill 不可见。

推荐执行顺序：

```text
normalize facts
  -> deterministic validators
  -> structured knowledge retrieval
  -> checklist generation
  -> reasoning pack retrieval
  -> source evidence retrieval
  -> optional LLM assessment
  -> evidence binding / guardrails
  -> findings + insufficient_info
```

硬规则：

- 可执行 hard finding 由 validator asset / rule asset 负责。
- LLM assessment 只能产生 evidence-bound candidate finding 或 insufficient_info。
- 结构化 RAG、checklist、reasoning pack 不能单独产生高风险 hard finding；只有 `max_execution_class="executable"` 且当前 skill facts contract 覆盖 `required_facts`、条件已求值的 item，才可通过 validator asset 产生 hard finding。
- 所有非 `insufficient_info` finding 仍受 evidence guardrail 约束。

### 5.4 UI 审核工作台

这些中间产物必须能在 UI 上查看和调整，否则专家无法负责。

最小 UI 面：

| 页面/面板 | 可见内容 | 可操作内容 | 不允许操作 |
|---|---|---|---|
| Source Evidence | PDF 页码、quote、chunk、quote_hash、capsule 状态 | 标记 quote 错误、退回重抽、批准 capsule | 手改 hash、无原文造证据 |
| Knowledge Items | item_type、subject 归一、claim_text、payload、source capsule | 改 item_type、修正归一、改 claim、改证据等级、批准/拒绝 | 绕过 source_ref 发布 hard finding |
| Routing | max_execution_class、usage_tags、capability_match、required_facts、失败原因 | 降级为 RAG/checklist、送人工复核、标冲突、批准进入 validator | 手选底层转换器、创建 capability |
| Projection Preview | validator asset、structured RAG、checklist、reasoning pack 预览 | 批准发布、退回修改 | 修改底层 validator 代码 |
| Skill Binding | skill 绑定的 domain/scope/projection/validator assets | 绑定/解绑已发布资产，设置过滤条件 | 读取未绑定全库知识 |

普通操作者看到的是“这条知识是否正确、该如何使用、是否发布绑定”，不是“选择或创建底层转换器”。

### 5.5 治理签核继承

`knowledge_item_collections` 与 v1a `rule_collections` 都有 version、content_hash、签核和发布状态，但不能设计成双重人工签核，否则规模化文献吞吐会被治理流程压垮。

默认原则：

```text
专家人工签核发生在 knowledge item / source evidence 层
  -> validator projection 是机械产物
  -> asset publish gate 做确定性复核
  -> 通过后继承知识层签核，不再要求第二次人工签核
```

资产层 publish gate 必须检查：

- knowledge collection 已签核且未 stale。
- capsule/source_ref/quote_hash 未 stale。
- projection 使用的 item hash 与签核时一致。
- engine_projection 字段完整，且通过对应 golden/DB smoke。
- capability、facts contract、governance priority 与签核记录一致。

机械投影的客观边界：

- 机械：只按已签核 item 的字段声明做一对一 `engine_projection`/projection 字段映射，不派生新值、不合并多条 claim、不改变 alert/severity/condition/source_ref。
- 语义：任何值变换、阈值推导、多 item 合并、冲突裁决、source_ref 替换、alert/severity 改写，都不是机械投影，必须重新人工签核。

只有以下情况需要重新人工签核：

- capsule quote 被订正，导致 quote_hash 变化。
- item claim、subject、condition_expression、required_facts 或 normalized_payload 变化。
- projection 不是机械映射，而是引入语义裁剪、合并或冲突裁决。
- capability 代码或 engine 语义升级，导致同一 item 的运行含义变化。
- 冲突治理结论变化，或高优先级来源覆盖低优先级来源。

因此，v3 的治理目标是“单点专家签核 + 确定性投影门禁 + stale 后重签”，不是知识层和资产层双重人工签核。

## 6. 兼容与迁移策略

### 6.1 对 v1a 的兼容

- 保留当前 PPI asset-mode engine。
- 保留现有 published PPI collection 的运行语义。
- 不要求旧 collection 立即迁移到 knowledge_items。
- 新增 knowledge layer 不改变 `asset_source_mode='asset'` 的输出。

### 6.1.1 存储与消费的兼容关系

v1a 的 `rule_collections` 是可执行资产集合；post-v1a 的 `knowledge_item_collections` 是知识条目集合。二者不是替代关系：

```text
knowledge_item_collections
  -> project executable subset
  -> validator assets / rule_collections / clinical_dictionaries_json

knowledge_item_collections
  -> project support subset
  -> searchable projection docs / checklist / reasoning packs / gap reports
```

一个 skill 可以同时绑定一个 rule collection、一个或多个 knowledge projection、checklist 或 reasoning pack；也可以只绑定其中一种。旧 v1a skill 不绑定 knowledge projection 时，运行行为不变。

### 6.2 对 Claude 497 项的处理

Claude 497 项不应继续被描述为“497 条规则”。迁移发生在 v3a-1，且必须以 v3a-0 薄链路验证结果为前提：

```text
497 distilled records
  -> normalize into evidence_capsules + knowledge_items(staging)
  -> source_ref / capsule normalization
  -> max_execution_class + usage_tags + capability_match + required_facts routing
  -> DDI vertical validator projection pilot
  -> selected executable subset projected to dictionaries/rules
  -> support subset projected to structured RAG / checklist / reasoning pack
  -> unsupported recurring subset reported as capability gaps
```

必须补的迁移验收：

- 每条 item 有 `item_type`。
- 每条 capsule 有标准 `quote_text/source_chunk_id/quote_hash`；每条 item 反向引用 capsule，不能只保留 `source.quote` 或 `page`。
- 每条 item 有 `max_execution_class`、`usage_tags`、`required_facts`。
- 每条 item 有 `capability_match` 或明确的非 validator 使用路由。
- 每条 item 的 subject 有归一状态；无法归一的术语进入 `unresolved_terms`。
- DDI/dose/admin 的 executable subset 必须投影到当前 engine 标准字段。
- 未映射字段不得被静默丢弃，必须进入 `quality_flags`。

### 6.3 对当前 PPI asset collection 的标注

如果 collection 中只有 7 条可执行 rule card，而另有 497 项素材，应在治理层明确显示：

```text
runtime_executable_rules_count = 7
evidence_capsules_count = K
knowledge_items_count = 497
validator_projected_items_count = N
projection_items_count = M
checklist_items_count = C
capability_gap_count = G
```

避免用户误以为 497 项都已被引擎执行。

## 7. 数据模型路线

### 7.1 v3a-1 最小 DDL

v3a-0 不新增永久表。它用 fixture JSON、临时脚本和退化胶囊验证 DDI hard-rule、条件分流、source/RAG 三条薄链路：

```text
退化胶囊 = 1:1 source_ref + quote_hash + source_chunk_id
```

只有 v3a-0 的 DDI hard-rule、条件分流、source/RAG 三条薄链路通过后，v3a-1 才新增当天会被导入、证据化、分类、投影追踪用到的表，expand-only：

```text
knowledge_item_collections
  collection_id
  source_doc_ids_json
  domain
  knowledge_scope
  collection_type       # source_batch | domain_pack | projection_source | migration_staging
  status
  version
  content_hash
  signed_by
  signed_at
  created_at
  updated_at

evidence_capsules
  capsule_id
  collection_id
  source_doc_id
  source_doc_type
  domain
  knowledge_scope
  page_no
  section
  quote_text
  quote_hash
  source_chunk_id
  evidence_grade
  detected_topics_json
  extraction_status
  quality_flags_json
  created_at
  updated_at

knowledge_items
  item_id
  collection_id
  source_doc_id
  domain
  knowledge_scope
  source_doc_type
  evidence_capsule_ids_json
  item_type
  subject_json
  claim_text
  normalized_payload_json
  applicability_json
  condition_expression_json
  required_facts_json
  evidence_grade
  alert_level
  source_refs_json
  max_execution_class
  usage_tags_json
  runtime_projection_json
  capability_match_json
  intended_consumers_json
  review_status
  quality_flags_json
  normalization_status
  created_at
  updated_at

knowledge_item_links
  link_id
  item_id
  target_type       # validator_asset | rule_asset | dictionary_entry | projection_chunk | checklist | reasoning_pack | source_doc | conflict | capability_gap
  target_id
  relation
  created_at
```

### 7.2 v3c/v3d 后续 DDL

projection 与消费绑定不在 v3a 建。等 v3c/v3d 真接入结构化 RAG 和 skill 混合消费时再新增：

```text
knowledge_projections
  projection_id
  collection_id
  domain
  knowledge_scope
  projection_type       # structured_rag | chat | skill_context | definition_index | conflict_index | checklist | reasoning_pack
  filter_json           # item_type / max_execution_class / usage_tags / review_status / source_doc_type / facts_contract_id
  generated_doc_id      # kb_documents.doc_id for searchable projection, nullable until generated
  generated_from_hash
  status
  created_at
  updated_at

knowledge_consumption_bindings
  binding_id
  consumer_type         # skill | chat_profile | rag_profile | validator | asset_factory
  consumer_id
  target_type           # knowledge_collection | knowledge_projection | source_doc_scope | validator_asset_scope
  target_id
  filter_json
  enabled
  created_at
```

### 7.3 为什么不复用 rule_assets

`rule_assets` 的语义已经很清楚：发布态可执行规则卡。把推荐意见、定义、meta、risk 文本塞进去会破坏 v1a 的 fail-closed 语义。

### 7.4 为什么不只用 JSON 存在 rule_collections

可以短期导入 JSON，但上百上千文档需要：

- 按 item_type 查询。
- 按药品/适应证/人群过滤。
- 独立审核。
- 投影生成。
- 冲突对齐。
- 投影追踪。

这些都需要 item 级行。

## 8. 冲突与优先级

新增 `governance_priority` 规则，至少支持：

```text
本院规则 > 药品说明书 > 国家指南/共识 > 学会指南/专家共识 > 系统综述/Meta > RCT > 观察性研究 > 叙述综述
新版 > 旧版
强推荐 > 弱推荐
高证据等级 > 低证据等级
本地 formulary/医保约束 可覆盖通用医学建议，但必须显示来源
```

冲突不是自动合并，而是产出：

```text
conflict_group
  subject
  competing_items
  proposed_resolution
  reviewer_decision
```

未裁决冲突的 item 默认 `max_execution_class='conflict_pending'`，不得投影成 hard-rule validator asset。

## 9. 新分期计划

### v3a-0：文档资产薄链路 + 规则/RAG 分流承重针

目标：在不先铺表、registry、UI 的前提下，验证“文档 -> 知识条目 -> 使用分流”的最小闭环，并证明它能优先服务 PPI 药学点评。

v3a-0 的脚手架原则：

- 不新增永久 DDL。
- 不导入 497 项全量。
- 不建 capability registry。
- 不建审核 UI。
- Evidence Capsule 退化为 `source_ref + source_chunk_id + quote_text + quote_hash`。
- 用 fixture JSON 和临时脚本保留输入、投影产物、运行回执，避免沉没成本。

任务：

1. Source strategy sample set：至少选 3 类真实文档压测 schema：PPI 共识、1 份 PPI/相关药品说明书、1 份本院或医保/政策类规则；不能只用一份共识定死通用 schema。
2. Current PPI facts/result inventory：盘点当前 PPI deterministic engine / PPI skill 已能消费的事实字段，形成 `consumer_facts_inventory`；同时盘点结果侧 schema 是否能承载 `hard_finding / candidate_finding / checklist / insufficient_info / fact_gap`。这一步只读现有 skill/engine 能力，不新增病历抽取器。
3. Distillation thin schema：从 3 类文档各抽少量样本，手写或半自动生成最小 `source_ref / quote_hash / item_type / subject / normalized_payload / required_facts / usage_tags` fixture。
4. DDI hard-rule needle：用 1 条来源完整的 DDI item，优先来自说明书/已核准药物事实来源，手写最小 `normalized_payload + engine_projection`，投影进标准 `ddi_catalog.interacting_drugs`；产物必须含 `drug/aliases/anchor_ppis/applies_class_wide/severity/mechanism/ppi_management/monitoring`。
5. Engine validation：生成隔离测试 asset collection，绑定到 PPI asset-mode skill，构造处方命中 `ddi_pair_in_catalog`，断言 finding + evidence + golden/DB smoke。
6. Conditional routing needle：选 1-3 条指南/共识里的条件知识，写 `condition_expression + required_facts`，用 `consumer_facts_inventory` 判断当前 PPI skill 是否可执行。缺事实时必须输出 structured RAG/checklist/insufficient_info/fact_gap，而不是要求 v3a 新增事实抽取。
7. Source/RAG needle：选 3-5 条不能 hard rule 的推荐、定义、证据说明，复用现有 pg_qdrant 检索栈和轻量实体标注，生成 source/structured RAG fixture，断言可检索且回答能回到原文 source_ref；v3a-0 不新建 projection 索引工程。
8. Thin-needle tests：
   - v1a asset-mode golden 不变。
   - DDI 投影缺 `drug` 必须失败。
   - DDI item 缺 source_ref/quote_hash 不得伪装为 runtime evidence。
   - 条件 item 的 required_facts 不在当前 PPI facts inventory 时不得产生 hard finding。
   - 缺事实的条件 item 必须有明确降级路由和 fact_gap 记录。
   - structured/source RAG hit 必须回到原文 source_ref。

Exit：

- PPI consumer facts inventory：列出当前 PPI skill/engine 已有事实、可 hard rule 的 required_facts、缺口事实和对应降级策略。
- PPI result inventory：列出当前输出 schema 已支持的结果类型；若不能表达 checklist/candidate/insufficient_info/fact_gap，v3a-1 必须先补接线任务，不能把这些路由视为可落地。
- 至少 1 个 DDI 纵向样本完成 knowledge_item fixture -> dictionary -> engine finding -> evidence 闭环。
- 至少 1 个条件知识样本完成 knowledge_item fixture -> required_facts check -> hard-rule 或 checklist/RAG/insufficient_info/fact_gap 的安全分流；不要求新增病历事实抽取能力。
- 至少 1 个非规则知识样本完成 source/structured RAG fixture -> 检索 -> 原文 source_ref 闭环。
- 至少 3 类真实文档样本参与 schema 压测，说明书与本院/医保规则的 hard validator 来源策略被验证。
- 明确 v3a-1 是否可以落正式 DDL；如果 DDI hard-rule、条件分流、RAG source_ref 三条薄链路没有通过，不能进入全量导入 497 项。

### v3a-1：Evidence Capsule + Knowledge Item MVP

进入条件：v3a-0 的 DDI hard-rule、条件分流和 source/RAG 三条薄链路完成，且 PPI consumer facts inventory 已明确。

目标：把经过薄针验证的 schema 产品化为最小知识层，导入 Claude 497 项为 staging 素材，并形成可审核、可路由、可投影的治理底座。

任务：

1. DDL：新增 `knowledge_item_collections / evidence_capsules / knowledge_items / knowledge_item_links`。
2. Normalization substrate：落最小药品/诊断/检验/人群 canonical id 契约；PPI 先复用现有 drug aliases，诊断/检验只覆盖 v3a-0 样本和 PPI 497 项实际出现的术语，本地映射表之外全部进 unresolved_terms，不建设通用 ICD-10/LOINC 工程。
3. Evidence Capsule normalizer：把旧 `source.quote/page/src` 转成标准 capsule，缺 chunk/hash 的标 `quality_flags`。
4. Payload schemas：落 DDI/dose/admin/definition/recommendation/evidence_summary/conditional_indication 的 `normalized_payload` v1 schema，并为 DDI 定义 `engine_projection` 字段映射表。
5. Importer：导入 Claude 497 项到 staging collection，形成 capsule-item 引用关系；大头指南背景内容只做 entity-tagged RAG，不强制转 item。
6. Routing v0：按 §4.2 规则给每条 item 打 `max_execution_class`、`usage_tags`、`required_facts`、`runtime_projection` 初值。
7. Capability registry v0：只把 v3a-0 已验证过的 `ddi_pair` 和条件判断路由逻辑注册成平台内部 capability；自动输出 `capability_match` 与失败原因。
8. UI review v0：能查看 evidence capsule、knowledge item、routing/capability_match、required_facts、DDI validator projection 预览。
9. Reviewer report：输出 capsule/item/routing 统计、DDI validator 投影成功率、条件判断求值率、不可执行原因、capability gap。
10. Tests：
    - 导入不影响现有 v1a asset-mode golden。
    - source_ref/capsule 缺失不得伪装为 runtime evidence。
    - 497 项不进入 `rule_assets`。
    - 缺归一 id 或缺 source_ref 的 DDI item 不能标 executable。
    - capsule quote 订正会使下游 item/projection/validator asset stale。
    - knowledge collection 签核后，机械 validator projection 可以继承签核；projection hash/source hash 不一致时必须 stale，不得发布。

Exit：

- 497 项全部有 evidence capsule、item_type、max_execution_class、usage_tags、required_facts、capability_match、source_ref、normalization 状态。
- 至少抽样 50 条人工核对 evidence capsule 与 source_ref。
- 明确 executable subset 候选数。
- DDI 字段映射测试覆盖 engine 实读字段，证明治理 id 不会替代 runtime `drug` 字段。
- UI 能展示并审核 capsule、item、routing、validator projection 预览。
- 治理报告明确：哪些投影继承知识层签核，哪些因语义变化、source stale、冲突裁决或 capability 变化需要重新人工签核。

### v3b：Capability 扩展 + admin/dose validator + checklist

目标：用第二、第三个可执行维度继续反推 schema，同时把不能硬判但适合人工核对的内容投影成 checklist。

任务：

1. 归一扩展：补 PPI 相关诊断 tag、常见检验/病理状态、特殊人群 canonical ids。
2. Admin capability：knowledge_items -> `administration_constraints.entries`，覆盖 route/diluent/infusion/reconstitution；只把 engine 实读字段写入 runtime 条目，`constraint_type/forbid_other_diluents` 保留为 metadata。
3. Dose capability：knowledge_items -> `dose_regimens.entries`，只接受字段完整项，不靠自由文本硬解析；本阶段不投影 `dose_table.entries`。
4. Checklist projection：把“需核对适应证/长期用药风险/资料缺失”类条目投影成 skill 可展示的人工核对项；v3b 只做 projection/view，不建独立 checklist 表或复杂生成器。
5. Routing ruleset：把 §4.2 初始规则固化为可测试规则，输出 rejected/needs_review/gap 原因。
6. Tests：
   - admin/dose 投影产物被现有 engine 消费。
   - dose 投影目标固定为 `dose_regimens.entries`；如果误产 `dose_table` 结构，测试失败。
   - admin 投影产物缺 `constraint_id/drug.canonical_name`，或缺对应约束类型所需的 `required_route/diluents/min_infusion_minutes/max_reconstituted_solution_hours` 等字段时不能发布。
   - checklist item 不产生 hard finding，只产生人工核对项。
   - 字段缺失项不会被误标 executable。
   - routing 规则对 DDI/admin/dose/recommendation/definition/checklist 的样例稳定。

Exit：

- DDI/admin/dose 三个维度都有最小纵向样本。
- checklist 至少覆盖一类非硬判但高价值内容。
- routing 对 497 项输出稳定统计，人工抽样误分率可接受。

### v3c：结构化 RAG + Reasoning Pack projection

目标：让 chat/RAG/skill 能检索已蒸馏知识和结构化论证，而不是只检索原文 chunks。

任务：

1. DDL：新增 `knowledge_projections`。
2. Projection generator：knowledge_items -> searchable projection docs/chunks。
3. Projection registry：写 `knowledge_projections`，记录 projection_type、filter_json、generated_doc_id、generated_from_hash。
4. Projection schema：chunk 内包含 item_id、item_type、subject、claim_text、evidence_grade、alert_level、source_ref 摘要。
5. Reasoning pack view：对复杂推荐在检索时组合 `claim/evidence/applicability/counterpoints/conflicts` 结构，供解释和候选判断使用；v3c 不先做独立持久化 reasoning_pack 表，除非 v3d 真实 skill 消费证明需要。
6. Retrieval API：支持 `source=structured_knowledge|source_doc|rule_asset|reasoning_pack|checklist` 过滤，并支持 projection_id/domain/knowledge_scope 过滤。
7. Chat grounding：chat answer 引用 structured hit/reasoning pack 时，同时带回原文 source_ref。
8. Tests：
   - projection 可检索。
   - reasoning pack 可被 chat/skill 召回并回到原文证据。
   - projection hit 不替代原文证据。
   - source_ref 丢失时 answer 降级或拒答。
   - 未绑定 projection 的 skill/chat profile 不会检索到该 projection。

Exit：

- PPI 共识关键问题可以由 chat 命中 structured item 并引用原文。
- RAG trace 能区分 structured hit 与 source hit。
- Reasoning pack 能展示主张、适用范围、证据、冲突，而不产生 hard finding。

### v3d：Skill 混合消费契约

目标：skill 同时使用 validator、结构化 RAG、checklist、reasoning pack、原文 RAG 和 LLM assessment。

任务：

1. Skill launch contract 扩 `structured_knowledge_search`、`source_evidence_search`、`checklist_context`、`reasoning_pack_context`。
2. DDL：新增 `knowledge_consumption_bindings`。
3. 增加 `knowledge_consumption_bindings` 解析：skill 只看显式绑定的 projections/source scopes。
4. PPI skill 增加 context/checklist/reasoning retrieval node，不改变 deterministic engine 输出。
5. LLM assessment contract：只允许输出 `evidence_bound_candidate` 或 `insufficient_info`。
6. Guardrail：LLM/RAG 结论无 source evidence 仍 blocked。
7. Tests：
   - deterministic finding 不受 RAG top-k 影响。
   - LLM assessment 缺证据 -> insufficient_info/blocked。
   - structured item/checklist/reasoning pack 可作为解释和人工核对上下文，但不直接 hard block。
   - 未绑定 domain/scope 的 knowledge item 不进入 skill context。

Exit：

- PPI skill 能解释规则命中理由，并在非硬判场景给出 evidence-bound 建议或 insufficient_info。
- PPI skill 能展示人工核对项，并明确区分 hard finding、candidate finding、checklist。

### v3e：建设期 Asset Factory 与规模化文献分诊

目标：面向上百上千文献，在建设期使用 Codex/Claude/强模型生产草稿资产；yxdp2 平台负责确定性校验、审核、投影和发布门禁；院内 runtime 只消费已发布资产。

任务：

1. Document classifier：文档类型、领域、年份、证据类型、是否 hard-judgment 表型；v3a schema 设计至少用说明书/指南/RCT 三类样例压测，批量化放本阶段。
2. Extraction policy router：不同文档走不同抽取策略；B 层指南背景默认输出 entity-tagged source RAG，A 层条件判断才输出 evidence_capsule + knowledge_item，不再产临时私有格式。
3. Conflict detector：同 normalized subject 下冲突检测；自由文本 subject 不参与自动冲突。
4. Capability gap analyzer：统计高频 unsupported 条目，输出“需要新增什么平台能力/缺什么 runtime fact/是否值得开发”的建设期报告。
5. Batch dashboard：吞吐、拒绝率、人工审核耗时、validator 投影率、checklist 数、reasoning pack 数、gap 数。
6. Sampling QA：按文档类型抽样核对。

Exit：

- 每批文献输出分型统计、capsule 数、knowledge item 数、validator 投影率、checklist/reasoning/gap 数、冲突率、人工审核量。

## 10. PPI 近期执行建议

不要立刻把 497 项全部重蒸成规则。建议顺序：

1. 先盘点当前 PPI deterministic engine / PPI skill 已能消费的事实字段，形成 `consumer_facts_inventory`。
2. 从 PPI 共识、说明书、本院/医保规则各抽少量样本，先做 fixture 级 `source_ref / quote_hash / item_type / subject / required_facts / usage_tags`。
3. 先定义 DDI 的最小 `normalized_payload + engine_projection`，用退化 capsule/source_ref 跑 DDI thin needle 到 engine 命中。
4. 先补 `condition_expression + required_facts` schema，用 1-3 条 PPI 条件知识跑分流薄针；当前 facts 不足就输出 checklist/RAG/insufficient_info/fact_gap，不新增病历抽取。
5. 同时选几条 definition/recommendation/evidence_summary 跑 source/structured RAG 薄针，证明非规则知识能检索并回原文。
6. 只有 DDI hard-rule、条件分流、RAG source_ref 三条薄链路通过后，再落 `evidence_capsules + knowledge_items` DDL，并修 source_ref。
7. 再导入 Claude 497 项为 staging items，输出 routing/capability_match/gap 统计，不把它们当 497 条规则。
8. 再建 capability registry v0 和 UI review v0，只产品化已经被薄针验证过的路由。
9. admin/dose 放 v3b，继续纵向验证。
10. recommendation/special_pop/definition 先进 structured RAG / checklist；reasoning pack 暂不独立持久化，等真实消费者证明需要。

这样能最快验证整条新路径，同时不破坏 v1a 已经稳定的确定性引擎。

## 11. 必须补的验收口径

- 文献分型准确率：抽样人工核对。
- Evidence Capsule 完整率：有 doc_id/chunk_id/quote_text/quote_hash 的比例。
- Knowledge item 审核通过率。
- Max execution class 分布：executable/support_only/conflict_pending/archival_only。
- Consumer execution depth 分布：同一批 item 在不同 facts contract 下解析成 validator/checklist/candidate/insufficient_info 的比例。
- Required facts gap coverage：每类 item 的 required_facts 是否能被当前 PPI facts inventory 覆盖；不能覆盖时是否有 checklist/RAG/insufficient_info/fact_gap 路由。
- Validator projection rate：可执行项中实际投影成功比例，而不是总条目数。
- Checklist coverage：非硬判但需要人工核对的条目是否形成 checklist。
- Reasoning pack grounding：复杂推荐是否能回到原文 evidence capsule。
- 纵向验证数：至少 DDI/admin/dose 各有 engine 消费样本后才允许规模化。
- 归一完整率：subject 中 drug/condition/lab/population 的 canonical id 覆盖率。
- Structured RAG hit quality：命中 item 是否真的回答问题。
- Skill 结论稳定性：确定性 finding 不受 RAG top-k 影响。
- Evidence guardrail：所有非 insufficient_info 结论都有原文证据。
- Conflict pending rate：冲突未裁决项不得进入 hard rule。

## 12. 关键风险

| 风险 | 处理 |
|---|---|
| 又把所有知识塞成规则 | 强制 `max_execution_class + usage_tags + required_facts + consumer facts contract` 解析 |
| RAG/checklist/reasoning pack/LLM 变成黑箱判定 | skill 契约规定它们只做 evidence/context/human review/candidate，hard finding 需 validator asset |
| projection 被误当真相源 | projection 必须带 generated_from，最终证据回 source_ref |
| 497 项看似很多但不可用 | 用 validator projection rate、capsule 完整率、checklist/reasoning/gap 统计验收，不用 item 数验收 |
| 文档资产层被运行事实工程拖大 | v3a 只盘点现有 PPI facts 并标注 fact_gap；缺事实时降级，不在本阶段新增病历抽取器 |
| 大量文档冲突 | 先归一 subject，再做 conflict_group + governance_priority |
| schema 悬空 | v3a-0 先用 DDI hard-rule、条件分流、source/RAG 三条薄链路反向验证，再铺正式表/registry/UI |
| 双重人工签核拖垮吞吐 | 默认知识层单点人工签核，机械投影继承签核，asset publish gate 做确定性复核；stale/语义变化才重签 |
| 院内小模型被误用为资产生产者 | 明确建设期 asset factory 与院内 runtime 边界；院内只消费已发布资产 |
| 破坏 v1a 稳定性 | DDI/admin/dose validator 投影均使用隔离测试 collection；发布前 golden 门控 |

## 13. 总判断

v1a 是正确的规则资产底座，但不是完整的文献知识系统。

post-v1a 的主线应从“继续扩规则”转为“建立证据胶囊、知识条目和多投影消费契约”：

```text
先让系统诚实知道文献说了什么；
再判断哪些能被现有 capability 执行；
再把可执行部分投影成 validator asset；
其余部分通过结构化 RAG、checklist、reasoning pack、原文 RAG、LLM assessment、人工复核或 capability gap 使用。
```

但抽象层不能悬空，范围也不能被运行事实工程拖大。v3a-0 必须先用 DDI 做一条可执行投影薄针，用条件知识做一条 required_facts 分流薄针，用非规则知识做一条 source/structured RAG 薄针。当前 PPI skill 没有的事实只记录 fact_gap 并安全降级，不在文档资产层阶段新增病历抽取工程。通过这些门之后，再铺 Evidence Capsule 表、knowledge item 表、capability registry、UI、structured projection、checklist、reasoning pack、skill 混合消费和规模化 asset factory。
