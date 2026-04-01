# Case 智能平台数据与 API 详细规格

## 1. 目标

本文定义本期正式开发范围内的对象模型、数据表、API 契约和迁移规则，直接服务于本次交付的 `V1 + V1.5`。

- `V1`
  - 建立稳定、可复用的 `case_id` 级病例底座
  - 建立统一 `skill-runs` 运行入口
  - 建立 `Reference KB`、轻量 `Rule Asset`、`General/Data Substrate`
- `V1.5`
  - 允许特定 Skill 在运行时生成“草案级过程视图”
  - 这些视图只作为当前 run 的增强结果，不提升为平台公共真源

本文明确排除以下内容：

- 不做 `patient_id` 纵向患者图谱
- 不做平台级 `Case Graph`
- 不做独立规则 DSL 执行引擎
- 不保留旧 4 类专项分析的兼容语义

## 2. 当前现状与演进原则

现有系统相关事实：

- `/reviews` 仍是病例主入口，运行对象仍是 `review_cases` 和 `review_runs`
- `case_id` 已存在，但 case 检索与索引复用仍主要围绕 `run_id`
- 通用 Skill 已存在 `general_flexible`、`/general-tasks`、`/skills/{skill_id}/run-stream`
- CSV/XLSX 已可导入 `skill_data_tables`
- `skills` 与 `skill_versions` 已具备承载运行时元数据的基础

因此本期采用“在现有系统上改语义和接统一入口”的策略，而不是推倒重来。

## 3. 顶层对象模型

### 3.1 核心对象

- `case_id`
  - 表示一个病例实例
  - 是病例文件、病例 chunks、结构化 facts 的唯一主键
  - 同一 `case_id` 下可有多个 `run_id`

- `run_id`
  - 表示一次 Skill 运行实例
  - 负责执行状态、结果快照、审计和 run-local 增强产物
  - 不再承担病例主索引职责

- `skill_id`
  - 表示一个可发布、可运行的能力单元

- `skill_scope`
  - 只保留两类：`case | general`
  - `case` Skill 可以额外声明需要 `data_source`
  - 本期不引入 `hybrid` 第三类 runner

- `capability_type`
  - 表示 Skill 所属能力族
  - 使用开放字符串，不做数据库 enum
  - 首批推荐值：
    - `medication_analysis`
    - `disease_analysis`
    - `course_analysis`
    - `chart_qc`
    - `directory_query`
    - `policy_qa`

### 3.2 平台底座分层

- `Case Substrate`
  - 病例 chunks
  - `patient_facts`
  - `clinical_facts_v1`

- `Reference KB`
  - 指南、文献、卫健委规范、医院制度、说明书等参考知识

- `Rule Asset`
  - 结构化规则卡
  - 来源主要是 Excel/CSV 或人工发布条款

- `General/Data Substrate`
  - `skill_data_tables`
  - 通用 reference 文件
  - deep-agent 通用运行资源

- `Run-local Derived Views`
  - 只在单次 run 中生成和使用
  - 首批允许：
    - `medication_timeline_draft`
    - `risk_event_draft`
    - `clinical_phase_draft`
  - 只属于 `V1.5`
  - 不回写为病例公共真源

## 4. 数据库改造

### 4.1 `review_cases`

本期不改表名，语义升级为 `Case` 主表。

保留现有字段：

- `case_id`
- `case_name`
- `patient_id_masked`
- `source_type`
- `visit_date`
- `patient_context_json`
- `owner_user_id`
- `department_id`
- `created_at`

新增字段：

- `case_status`
  - `active | archived | deleted`
- `case_version INTEGER NOT NULL DEFAULT 1`
- `last_structured_at`
- `last_ingest_error_text`

规则：

- 文件增删、文件替换、手动修改 `patient_context_json`、显式重建操作，都会触发 `case_version` 递增
- 单次运行参数变化不触发 `case_version` 递增

### 4.2 `review_runs`

本期不改表名，语义升级为统一 Skill 运行实例表。

保留字段：

- `run_id`
- `case_id`
- `status`
- `final_outcome`
- `runtime_options_json`
- `overall_risk_level`
- `overall_summary`
- `error_text`
- `warning_text`
- `created_at`
- `started_at`
- `ended_at`
- `duration_ms`
- `owner_user_id`
- `visibility_scope`
- `department_id`

保留但降级字段：

- `review_types_json`
  - legacy 只读
- `skill_ids_json`
  - legacy 只读

新增字段：

- `runner_scope`
  - `case | general`
- `primary_skill_id`
- `result_schema_version`
- `case_snapshot_version`
- `analysis_result_json`
- `derived_views_json`
  - 保存本次 run 生成的 `V1.5` 草案视图
- `derived_views_status`
  - `skipped | ready | partial | failed`

本期约束：

- 一个 `run_id` 只执行一个 `primary_skill_id`
- 多 Skill 聚合运行不属于本期范围

### 4.3 `skills`

新增字段：

- `skill_scope TEXT NOT NULL DEFAULT 'general'`
- `capability_type TEXT`
- `is_builtin BOOLEAN DEFAULT FALSE`

保留字段：

- `execution_profile`
  - 底层运行约束字段
- `applicable_review_type`
  - legacy 字段，新流程不依赖

### 4.4 `skill_versions`

新增列：

- `skill_config_json TEXT`

继续保留：

- `output_schema_json`
  - 只描述输出结构

`skill_config_json` 结构如下：

```json
{
  "clinical_domains": ["stroke", "bleeding"],
  "required_case_views": [
    "patient_facts",
    "clinical_typing",
    "missing_critical_info"
  ],
  "required_assets": ["reference_kb", "rule_assets"],
  "run_contract": {
    "needs_case": true,
    "supports_case_upload": true,
    "needs_data_source": false,
    "needs_kb_selector": true,
    "needs_rule_selector": true
  },
  "derived_views": {
    "enabled": true,
    "optional_views": ["clinical_phase_draft"],
    "persistence": "run_local"
  },
  "evidence_policy": {
    "priority": ["rule_asset", "case_chunk", "reference_kb"]
  },
  "ui_manifest": {
    "display_name": "病历质控",
    "short_description": "检查病例缺项、矛盾和规范性问题",
    "badges": ["病例分析", "规则驱动", "需要知识库"],
    "empty_state_hint": "请选择病例并指定规则集"
  }
}
```

说明：

- `skill_scope` 与 `capability_type` 只存于 `skills` 表，是路由与产品标签的唯一真源
- `skill_config_json` 不重复保存这两个字段
- `required_case_views` 本期只允许稳定视图：
  - `patient_facts`
  - `clinical_typing`
  - `missing_critical_info`
- `derived_views.optional_views` 才允许声明 `V1.5` 草案视图

### 4.5 `case_structured_facts`

用途：保存一个 `case_id` 最新的稳定结构化事实快照。

建议字段：

- `case_id TEXT PRIMARY KEY`
- `case_version INTEGER NOT NULL`
- `patient_facts_json TEXT NOT NULL`
- `clinical_facts_json TEXT NOT NULL`
- `source_run_id TEXT`
- `structured_status TEXT NOT NULL`
  - `pending | ready | failed | partial`
- `error_text TEXT`
- `created_at TEXT NOT NULL`
- `updated_at TEXT NOT NULL`

说明：

- `clinical_facts_json` 在 `V1` 只包含：
  - `clinical_typing`
  - `missing_critical_info`
- 不在本表中存 `drug_timelines`、`risk_events`、`clinical_phases`
- 若某次 `case_version` 重建失败，不得覆盖上一版 `ready` 快照；应保留最近一次成功快照，并把失败信息记录到当前 run 或错误字段中

### 4.6 `Rule Asset` 相关表

新增表：

- `rule_collections`
- `rule_assets`
- `rule_asset_sources`
- `rule_asset_candidate_rows`

`rule_assets` 关键字段建议：

- `rule_id TEXT PRIMARY KEY`
- `collection_id TEXT NOT NULL`
- `rule_code TEXT`
- `rule_name TEXT NOT NULL`
- `capability_type TEXT`
- `scope TEXT NOT NULL`
  - `case | general`
- `severity TEXT NOT NULL`
- `rule_card_json TEXT NOT NULL`
- `status TEXT NOT NULL`
  - `draft | published | archived`
- `created_at TEXT NOT NULL`
- `updated_at TEXT NOT NULL`

`rule_card_json` 结构如下：

```json
{
  "applies_to": {
    "clinical_domains": ["stroke"],
    "case_kinds": ["discharge_record"],
    "capability_types": ["chart_qc"]
  },
  "required_views": ["patient_facts", "clinical_typing"],
  "trigger_hints": ["contains_discharge_document"],
  "judgment_instruction": "检查出院相关文书中是否能找到主诉信息；若无法确认，标为需人工复核。",
  "output_template": {
    "finding_type": "issue",
    "title": "出院记录疑似缺少主诉",
    "risk_level": "medium"
  },
  "explanation_template": "若出院记录缺少主诉，属于文书完整性问题。"
}
```

明确约束：

- `V1/V1.5` 不定义独立规则 DSL
- `rule_card_json` 是结构化规则卡，不是可执行脚本
- 规则判定由 Skill/LLM 在运行时消费这些规则卡完成

### 4.7 `retrieval_chunks` 与向量 payload

现有病例 chunk 存储需补充：

- `case_id`
- `case_version`
- `source_scope='case'`

要求：

- case 检索主键从 `run_id` 迁为 `case_id`
- 向量 payload 中必须可按 `case_id` 精确过滤

## 5. API 契约

### 5.1 `POST /skill-runs`

用途：统一运行入口。

请求：

```json
{
  "skill_id": "skill_xxx",
  "case_id": "case_xxx",
  "input_files": [],
  "kb_scope": {
    "collection_ids": ["kb_collection_a"]
  },
  "rule_scope": {
    "collection_ids": ["rule_collection_a"]
  },
  "data_source_scope": {
    "table_ids": ["table_xxx"]
  },
  "runtime_options": {
    "stream": true
  }
}
```

约束：

- `skill_scope=case`
  - 必须提供 `case_id` 或 `input_files`
- `skill_scope=general`
  - 不接受 `case_id`
- `run_contract.needs_data_source=true`
  - 才允许提交 `data_source_scope`

响应：

```json
{
  "run_id": "run_xxx",
  "runner_scope": "case",
  "status": "queued",
  "primary_skill_id": "skill_xxx"
}
```

### 5.2 `GET /skill-runs/{run_id}`

返回：

- 运行状态
- 结构化结果
- 证据摘要
- `derived_views_status`

### 5.3 `GET /skills/{skill_id}/run-config-v2`

返回：

- `skill_scope`
- `capability_type`
- `skill_config_json`
- `output_schema_json`

用途：

- Skill Studio 编辑页
- 用户运行页自动生成表单

## 6. 校验与版本规则

### 6.1 `case_version` 触发条件

以下操作必须触发 `case_version` 递增：

- 新增病例文件
- 删除病例文件
- 替换病例文件内容
- 手动修改 `patient_context_json`
- 管理员显式点击“重建病例底座”

实现要求：

- 使用数据库原子更新递增版本
- 同一个 `case_id` 的重建任务按最新 `case_version` 写入

### 6.2 稳定视图与草案视图边界

稳定视图：

- `patient_facts`
- `clinical_typing`
- `missing_critical_info`

草案视图：

- `medication_timeline_draft`
- `risk_event_draft`
- `clinical_phase_draft`

规则：

- 稳定视图写入 `case_structured_facts`
- 草案视图只写入 `review_runs.derived_views_json`
- 下游 Skill 必须把草案视图展示为“AI 归纳结果”，不可伪装成病例真值

## 7. 迁移与切流

### 7.1 接口切流

- `POST /skill-runs` 成为新功能唯一正式入口
- 旧 `/reviews`
  - 进入 legacy 模式
  - 不再承接新能力
- 旧 `/skills/{skill_id}/run-stream` 与 `/general-tasks`
  - 迁移期可保留
  - 服务层逐步转为调用统一运行路由

### 7.2 数据切流

- `review_cases` / `review_runs` 继续沿用
- 新数据按新语义写入
- 旧运行记录不做结构化迁移

## 8. 验收标准

- 本期正式支持的 `skill_scope` 只有 `case` 和 `general`
- 一个 run 只运行一个主 Skill
- `case_id` 成为病例 facts 与检索复用主键
- `clinical_facts_json` 只包含 `V1` 稳定视图
- `V1.5` 草案视图只保存在 run 结果中
- `Rule Asset` 以结构化规则卡形式运行，不要求 DSL 执行引擎
