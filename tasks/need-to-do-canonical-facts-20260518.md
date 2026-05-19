# Canonical Clinical Facts Layer 设计 + 多 Producer 架构 + HIS/LIS/PACS 接入存储 — 2026-05-18

## 背景

代码核实结论（截至 2026-05-18）：当前系统是个**单次病例审核器**，完全没有"患者纵向数据"概念，也没有任何外部医疗系统接入设施。

### 现状核实清单

**外部医疗系统接入：完全没有**
- ❌ 没有 `lab_results` / `imaging_studies` / `medication_orders` 等长期临床数据表
- ❌ 没有 ICD-10 / LOINC / ATC / SNOMED-CT 任何编码表
- ❌ 没有 HL7 / FHIR 解析器
- ❌ 没有 `HISClient` / `LISConnector` / `PACSAdapter` 这类客户端类
- ❌ `grep HIS / EMR / HL7 / FHIR` 全部命中其它含义

**患者主索引：没有**
- `review_cases.patient_id_masked` （`backend/app/core/database_pg.py:496`）只是**脱敏字符串**，仅用于显示
- 没有真实 patient_id、没有 MRN、没有跨 case 关联机制
- 当前所有数据都是 **case_id 维度**，跨 case 跨次就诊不互通
- `patient_id` 在代码里仅出现于 `prescription_review_engine`（Excel 表格审方），是 Excel 列名，不持久化

**输入路径现状（详见 [[need-to-do-patients-facts-20260518]]）**：
- PDF 上传 → 走 `extract_patient_facts` LLM Map-Reduce
- Excel 批量审方 → 绕开 patient_facts，另起 `clinical_decision_facts.source = clinical_table_batch`
- `clinical_event` adapter 是半成品壳子，没真正落地

### 问题诊断

**问题 1：结构事实抽取与外部数据接入 schema 不一致**
现有 `patient_facts` 是 LLM 输出的"软"格式（free text 居多），不带 code、不强制 time、不带 source。HIS/LIS 数据天然带这些维度，硬塞进 patient_facts 会丢失信息。

**问题 2：下游 L2 强依赖 free text 关键词**
`extract_clinical_facts_v1.py:155-226` 通过 `_contains_any(["脑梗", "卒中"])` 字符串匹配做 typing。HIS 返回 ICD-10 编码 `I63` 根本识别不出来。

**问题 3：每次审核都是孤岛**
case_id 主键 + `patient_id_masked` 仅显示用 → 同一患者多次审核之间无法 link，无法做纵向分析。

**问题 4：Excel 路径已证明现有架构面对结构化输入会"另起炉灶"**
`synth_clinical_facts_for_table.py` 把 clinical_decision_facts 重写为完全不同的形态，不融入 L1。这是反例，必须避免在 HIS/LIS/PACS 接入时重蹈覆辙。

## 核心设计：Producer → Canonical → View 三层架构

### 架构图

```
┌──────────────────────────────────────────────┐
│ Producers (并行)                             │
│  ├ PDFProducer        (LLM Map-Reduce)        │
│  ├ HISProducer        (医嘱/诊断/出入院)       │
│  ├ LISProducer        (检验报告)               │
│  ├ PACSProducer       (影像诊断结论)           │
│  ├ ExcelProducer      (表格批量审方)           │
│  └ ManualProducer     (用户手填补充)            │
└──────────────┬───────────────────────────────┘
               ↓ 全部产出 CanonicalFact 流
┌──────────────────────────────────────────────┐
│ Canonical Facts Layer                        │
│  CanonicalFact = {                           │
│    fact_type: diagnosis|medication|lab|...,  │
│    value, unit,                              │
│    code: {system: LOINC|ICD10|ATC, value},   │
│    occurred_at, recorded_at,                 │
│    source: {kind, system_id, raw_ref},       │
│    confidence: 0..1, provenance: {...}       │
│  }                                           │
│  - 持久化 + 时间维度 + 编码 + 来源             │
└──────────────┬───────────────────────────────┘
               ↓ 投影
┌──────────────────────────────────────────────┐
│ Views (按消费者需求派生)                      │
│  ├ patient_facts (legacy schema, 兼容旧 skill)│
│  ├ clinical_typing (编码优先)                 │
│  ├ extension_facts (section-aware)            │
│  └ derived_views (skill-specific)              │
└──────────────────────────────────────────────┘
```

### 核心原则

1. **临床事实本质和来源无关**：一条"血肌酐 89 μmol/L @ 2026-05-15 10:00" 不管来自 LIS、HIS 还是 PDF OCR，都是同一条 fact
2. **下游消费者来源无关**：L2 typing / L3 extension / L4 derived_views / rule engine 不再关心数据来自哪里
3. **多来源融合是默认场景**：HIS 给医嘱、LIS 给检验、PACS 给影像、PDF 补外院/手写资料
4. **来源标记必须保留**：每条 fact 带 provenance —— 哪个 producer、哪个版本、哪个原始 source_id

## 必须避开的 3 个陷阱

### 陷阱 1：把 HIS JSON 塞进 `extract_patient_facts` 节点
让 LLM 二次处理已结构化数据 → 浪费 + 引入幻觉
**正确做法**：HISProducer 直接产 CanonicalFact，**绕开 LLM**

### 陷阱 2：复用 patient_facts 的扁平 schema 作为 canonical
当前 schema 是 LLM 输出的 free text，不带 code、不强制 time、不带 source
**正确做法**：Canonical 必须是"每条 fact 带 code + time + source + confidence"的强 schema，patient_facts 降级为它的一个 view

### 陷阱 3：废弃 patient_facts 重写
现有 chart_qc 流水线和所有 skill 吃 patient_facts schema
**正确做法**：做"canonical → 旧 patient_facts schema"的兼容投影，让现有 skill 不动也能跑

## 存储设计：HIS/LIS/PACS 接入必须的四件套

### A. Master Patient Index (MPI) — 必须

```sql
patient_master (
  patient_id PRIMARY KEY,         -- 内部统一 ID
  mrn,                            -- 病案号
  his_patient_id, lis_patient_id, -- 各系统映射
  demographics_json,              -- 人口学
  pii_mapping_id,                 -- → 加密 PII 表
  created_at, updated_at
)
```

让跨 case 跨次就诊能 link 到同一患者。`review_cases.patient_id_masked` 改为 FK to `patient_master`。

### B. 原始 payload 备份层 — 合规必须

```sql
external_clinical_payload (
  payload_id PRIMARY KEY,
  source_system,         -- 'his_dongruan' | 'lis_zhongli' | 'pacs_*'
  patient_id,
  raw_payload_json,      -- 原样保留（HL7 / FHIR / 厂商 JSON）
  received_at, parsed_at
)
```

**接口拉回来什么原样存档**，不要丢。用于：追溯、重新解析（producer 升级后）、合规审计。

### C. Canonical Facts 长期表

```sql
clinical_fact (
  fact_id PRIMARY KEY,
  patient_id, case_id,           -- case_id 可空（纵向数据）
  fact_type,                     -- diagnosis|medication|lab_result|vital|procedure|imaging|...
  value, unit,
  code_system, code_value,       -- LOINC / ICD-10 / ATC
  occurred_at, recorded_at,
  source_kind, source_ref,       -- 'pdf' | 'his' | 'lis' | 'pacs' | 'manual'
  confidence,
  version, valid_from, valid_to  -- temporal: 数据会被订正
)
INDEX (patient_id, fact_type, occurred_at)
INDEX (case_id, fact_type)
```

支持的查询模式：
- 单 case 审核：`WHERE case_id = ?`
- 跨 case 纵向：`WHERE patient_id = ? ORDER BY occurred_at`
- 时间趋势：`WHERE patient_id = ? AND fact_type = 'lab_result' AND code = 'creatinine'`

### D. Case ↔ Facts 关联（N:M）

```sql
case_fact_link (case_id, fact_id, role) PRIMARY KEY (case_id, fact_id)
```

一条 fact 可被多次审核引用 —— fact 不变，case 是它的"使用视角"。审计可追的关键。

### E. 合规层 — HIS 接入必须配套

```sql
pii_mapping (masked_id, real_id_encrypted, ...)
data_consent (patient_id, source_system, scope, expires_at)
fact_access_audit (fact_id, accessed_by, accessed_at, purpose)
```

### F. 增量同步 / CDC

HIS 数据会被订正（医嘱改、检验报告复核）：
- `clinical_fact.version` 列，订正时 +1
- `clinical_fact_history` 历史快照表（或用 PG temporal tables）
- 去重 key：`(source_kind, source_id, version)` 唯一

### G. 隐私边界 — 上线前必须决定

- **DICOM 本体**（PACS）不进系统，只引用 `study_uid` + 报告文本结论
- 哪些 fact 进 `retrieval_chunks` 做检索？（建议：仅在审核 run 内存活，跨 run 不索引）
- 跨 case 检索患者历史的权限边界？（同医生 / 同医院 / 同审核 scope）

## 落地路径（按 ROI 排）

### Phase 1：内部抽象先建（不依赖部署上下文）

**A1. `extract_patient_facts` 重构为 Producer 模式 — 高 ROI**
- 节点入口判断 `state["fact_producers"]`，多 producer 并行
- 当前 LLM Map-Reduce 抽象成 `PDFProducer`
- 输出统一为 CanonicalFact 列表（不再直接写 patient_facts）

**A2. 加 Canonical → Legacy patient_facts 投影层 — 高 ROI**
- 函数 `project_to_legacy_patient_facts(facts) -> dict`
- 老 skill / chart_qc 流水线零改动
- 投影时丢失的字段（time、code）通过新 view 提供

**A3. 加 CanonicalFact schema + state 字段 — 低成本**
- `state["canonical_facts"]: list[CanonicalFact]`
- 不立即建表，先在 state 内存里跑通
- 持久化到 `case_structured_facts` 加一列 `canonical_facts_json`

### Phase 2：解耦下游（顺带解决 patients-facts task 痛点）

**B1. L2 `_build_clinical_typing` 改为编码优先 — 高 ROI**
- 先看 fact.code_system == 'ICD-10' 直接 typing
- 没编码再 fallback 现有关键词匹配
- 让 HIS 接入和 PDF 抽取产出一致的 L2
- 与 [[need-to-do-patients-facts-20260518]] 的方案 A 协同

**B2. L1 patient_facts schema 补字段 — 中 ROI**
- 加 demographics / patient_history / 用药阶段区分 / imaging_results
- 这些恰恰是 HIS 最容易给的，HIS 接入和 L1 补字段是同一问题的两面
- 详见 [[need-to-do-patients-facts-20260518]] 的方案 B

### Phase 3：外部接入（**取决于部署上下文**）

**C1. MPI + raw_payload 两张表先建**
- 即使没有真正 HIS 接入，先建表作为接入承接点
- ExcelProducer 路径可以先用 MPI 做跨 case 关联

**C2. 实施第一个 Producer：选定试点医院的 HIS / LIS**
- 完全取决于实际医院 + 厂商
- 标准混乱（东软 / 卫宁 / 嘉和 / 中联，每家不同），需逐家适配
- 接入前要先跑通：等保、隐私、数据出境、合规

**C3. clinical_fact 长期表 + CDC**
- 进真实生产环境后才建
- 需要 patient_master / case_fact_link / version 配套

## 关键风险与现实考量

### 风险 1：[[feedback_ask_deployment_context_first]] — 不要为假设的部署过度设计

HIS/LIS/PACS 接入**只有真正进医院网内才有意义**：
- 厂商接口标准混乱，每家医院都是定制工程
- 合规复杂（等保、隐私、医疗数据出境管控）
- 长尾工程，单家适配可能数月起步

**当前应做**：Phase 1 + Phase 2（内部抽象 + 下游解耦），不依赖任何外部接入
**Phase 3 暂缓**：明确试点医院 + 厂商 + 合规方案后再启动

### 风险 2：[[feedback_no_handcrafted_samples]] — Canonical schema 设计需真实数据验证

不要凭工程师想象设计 fact_type 枚举和 code_system 列表。要：
- 拿 1-2 家真实医院的 HIS/LIS 接口文档作为锚
- 临床专家协审字段映射（与 [[feedback_acceptance_two_layer]] 一致）
- Phase 1 阶段先用现有 PDF 抽取的字段集合作为最小起步

### 风险 3：与现有 chart_qc 流水线的兼容

`chart_qc` skill 当前直接吃 patient_facts schema：
- 投影层必须做到位（A2）
- 现有 case_structured_facts 表的 patient_facts_json 不能立即换
- 双写一段时间：写 canonical_facts_json + project 出来的 patient_facts_json
- 验证一致性 → 再切读

## 与其它 tasks 的关联

### 前置 / 协同
- [[need-to-do-patients-facts-20260518]] —— 4 层结构事实完整性 + 持久化问题
  - 本 task 的 Phase 2 / B1 完全覆盖该 task 的方案 A（L2 去脑卒中化）和 B（L1 补字段）
  - 两个 task 应当**作为一个工程**协同推进
- [[need-to-do-kb-files-20260518]] —— KB / case chunks 落盘架构
  - 关联较弱：retrieval_chunks 是文本检索层，canonical_fact 是结构化层
  - 但 case_fact_link 设计可参考 retrieval_chunks 的 source_scope 分层思路

### 后续派生
- 如果 Phase 3 落地：会触发新的 task —— PII 加密策略、跨 case 检索权限、医疗数据合规审计

## 一句话总结

**应该融合，但融合的"中心"不是 patient_facts，而是要新建一个 Canonical Clinical Facts Layer**：PDF 抽取和 HIS/LIS/PACS 接入都是它的 Producer，下游 typing/extension/views 都是它的 Consumer。当前完全没存储外部医疗数据、连 MPI 都没有 —— 真要做 HIS 接入得配齐 MPI + raw_payload + canonical_fact + 合规层四件套。**但落地的前提是先有清晰的部署上下文（哪家医院 / 什么 HIS / 合规要求）；当前能立刻做的是 Phase 1 + Phase 2（Producer 抽象 + 下游解耦），让架构能承接未来接入**。

## 关联组件 / 文件

- `backend/app/graph/nodes/extract_patient_facts.py` — Phase 1 主要重构点
- `backend/app/graph/nodes/extract_clinical_facts_v1.py:155-226` — Phase 2 B1 解耦点
- `backend/app/services/case_structured_facts_service.py` — 投影层 + 持久化扩展
- `backend/app/core/database_pg.py:491` (review_cases) — MPI 改造起点
- `backend/app/skills_runtime/prescription_review_engine/` — ExcelProducer 重构对标
- `backend/app/external/adapters.py` — 外部接入框架的反向参考（当前是对外曝光，HIS 接入是对内拉取）
