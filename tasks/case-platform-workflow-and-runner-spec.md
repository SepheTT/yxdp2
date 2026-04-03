# Case 智能平台 Workflow 与 Runner 详细规格

## 1. 目标

本文定义统一 Skill 运行时的执行分流、节点职责、状态流转、证据融合和失败语义，直接指导：

- `case_skill_runner`
- `general_skill_runner`
- workflow 节点改造
- 事件流与进度展示

本期范围明确为 `V1 + V1.5`：

- `V1`
  - 稳定病例底座
  - 稳定 facts 视图
- `V1.5`
  - Skill 运行时的可选草案视图增强

本期不包含：

- `hybrid_skill_runner`
- 平台级 `build_case_graph`
- 平台级 `drug_timelines / risk_events / clinical_phases` 公共真源

## 2. 运行器总览

### 2.1 运行器分类

- `case_skill_runner`
  - 处理 `skill_scope=case`
  - 输入：`case_id` 或新上传病例文件
  - 核心依赖：Case Substrate、Reference KB、Rule Asset
  - 可选接入：`data_source`

- `general_skill_runner`
  - 处理 `skill_scope=general`
  - 输入：文本、reference 文件、data_source 文件
  - 核心依赖：`general_flexible`、`skill_data_tables`、reference 文件、deep-agent

### 2.2 分发规则

统一入口收到 `skill_id` 后：

1. 读取 `skills.skill_scope`
2. 读取 `skill_versions.skill_config_json`
3. 根据 `skill_scope` 分流
4. 根据 `run_contract` 校验资源

分发结果：

- `case` -> `case_skill_runner`
- `general` -> `general_skill_runner`

### 2.3 数据源扩展规则

如果 `case` Skill 声明：

```json
{
  "run_contract": {
    "needs_data_source": true
  }
}
```

则由 `case_skill_runner` 额外装载 `data_source_scope`，不再单独创建 `hybrid` runner。

## 3. Case Runner 主流程

### 3.1 主链路

Case Runner 固定执行顺序如下：

1. `prepare_case_context`
2. `parse_case_documents`
3. `chunk_case_documents`
4. `index_case_chunks`
5. `extract_patient_facts`
6. `extract_clinical_facts_v1`
7. `load_skill_config`
8. `resolve_rule_assets`
9. `resolve_reference_kb_scope`
10. `resolve_optional_data_sources`
11. `derive_skill_views`
12. `run_skill`
13. `retrieve_evidence`
14. `bind_evidence`
15. `persist_analysis_result`
16. `finalize_run`

### 3.2 节点职责

#### `prepare_case_context`

输入：

- `case_id`
- 运行请求中的 `input_files`
- `runtime_options`

职责：

- 校验 `case_id` 是否存在
- 若没有 `case_id` 但有文件，则创建新 case
- 若已有 case 且附加了新文件，更新 `review_case_files`
- 根据文件和上下文变化计算 `case_version`

输出：

- `case_id`
- `case_version`
- `case_changed`

#### `parse_case_documents`

职责：

- 读取当前 case 绑定文件
- 解析 PDF、Word、结构化文本
- 输出标准化 `parsed_pages` / `parsed_text`

缓存规则：

- 文件集合和 `case_version` 未变化时可复用

#### `chunk_case_documents`

职责：

- 将病例文档切块
- 生成稳定 chunk id
- 将人工补充说明并入 chunks

#### `index_case_chunks`

职责：

- 将 chunks 写入 `retrieval_chunks`
- 写入向量索引
- `source_scope='case'`
- 使用 `case_id + case_version` 标识当前索引快照

#### `extract_patient_facts`

职责：

- 复用现有 map-reduce LLM 与规则补充链路
- 产出稳定基础结构化事实

实现来源：

- 现有节点实现：
  - `backend/app/graph/nodes/extract_patient_facts.py`
- 现有提取 prompt：
  - `backend/app/llm/prompts/tasks/extract_patient_facts.md`
  - `backend/app/llm/prompts/tasks/extract_segment_facts.md`

`B1` 必须复用现有 `extract_patient_facts` 契约，禁止由调用方各自重新发明字段结构。

`patient_facts_json` 顶层最小结构要求如下：

- 文档级摘要字段：
  - `manual_notes`
  - `manual_notes_user`
  - `chief_complaint`
  - `known_allergies`
  - `comorbidities`
  - `text_length`
  - `document_profile`
  - `clinical_flags`
  - `document_signals`
  - `missing_fields`

- 结构化提取字段：

- `diagnoses`
- `medications`
- `lab_results`
- `procedures`
- `course_events`
- `allergies`
- `source_refs`

其中结构化提取字段的字段形态应与现有 prompt 约定保持一致：

- `medications`
  - `[{name, dose, frequency, route, start, stop}]`
- `lab_results`
  - `[{item, value, unit, time}]`
- `course_events`
  - `[{time, event}]`

若在 `B1` 中发现现有节点输出与上述结构不完全一致，必须在同一批次内统一为单一 `patient_facts_json` 契约，并同步更新下游消费者；不得让不同节点各自解释不同 schema。

写入：

- `case_structured_facts.patient_facts_json`

#### `extract_clinical_facts_v1`

职责：

- 在 `patient_facts` 基础上做“判断摘要层”增强
- 只产出本期稳定公共视图

输出固定为：

- `clinical_typing`
- `missing_critical_info`

建议结构：

```json
{
  "clinical_typing": {
    "primary_problem_tags": ["ischemic_stroke", "atrial_fibrillation"],
    "acute_flags": ["possible_gi_bleeding"],
    "therapy_context": ["antithrombotic_management"]
  },
  "missing_critical_info": [
    {
      "code": "missing_egfr",
      "label": "缺少肾功能评估",
      "why_it_matters": "影响部分抗栓和抗菌药方案判断",
      "severity": "high"
    }
  ]
}
```

明确排除：

- 不在该节点输出 `drug_timelines`
- 不在该节点输出 `risk_events`
- 不在该节点输出 `clinical_phases`

写入：

- `case_structured_facts.clinical_facts_json`

#### `load_skill_config`

职责：

- 装载 `primary_skill_id`
- 读取 `skill_config_json`
- 校验 `required_case_views`
- 校验 `required_assets`

#### `resolve_rule_assets`

职责：

- 根据请求的规则集范围装载规则卡
- 过滤出当前 Skill 需要的规则
- 构建内存态 `resolved_rule_assets`

明确约束：

- 本期不做独立规则引擎
- 这里输出的是结构化规则卡包，供 Skill/LLM 消费

#### `resolve_reference_kb_scope`

职责：

- 根据请求的 KB 集合范围构建检索 scope
- 为后续取证和解释准备约束条件

#### `resolve_optional_data_sources`

职责：

- 若 `run_contract.needs_data_source=true`，装载 `skill_data_tables`
- 将 data source 作为 case Skill 的附加输入

#### `derive_skill_views`

职责：

- 只为声明了 `derived_views.enabled=true` 的 Skill 生成增强草案视图
- 使用稳定 facts、选定 chunks 和必要参考材料进行单 Skill 内推导

本期允许的草案视图：

- `medication_timeline_draft`
- `risk_event_draft`
- `clinical_phase_draft`

规则：

- 只写入 `review_runs.derived_views_json`
- 失败时默认不阻塞整次 run
- 如果 Skill 将某草案视图标为 `required_local_view`，则该 Skill 可降级失败或提示需人工复核

#### `run_skill`

职责：

- 执行单个 Skill
- Skill 只能消费统一装配好的视图和资产，不再自行重跑整份病历解析

统一输入视图：

- `case_basic`
- `patient_facts`
- `clinical_facts`
- `resolved_rule_assets`
- `reference_scope`
- `resolved_data_sources`
- `derived_views`

#### `retrieve_evidence`

职责：

- 根据 Skill 输出的 finding / claim 补取证据

证据来源：

- `case_chunk`
- `rule_asset`
- `reference_kb`
- `data_source`

排序：

- 默认优先级由 `skill_config_json.evidence_policy.priority` 指定
- 若未声明，默认：
  - `case_chunk`
  - `rule_asset`
  - `reference_kb`
  - `data_source`

#### `bind_evidence`

职责：

- 将证据绑定到 Skill 输出项
- 标准化来源类型和引用结构
- 如果结论依赖 `derived_views`，必须标记为“AI 归纳”

#### `persist_analysis_result`

职责：

- 写入 `review_runs.analysis_result_json`
- 写入 `review_runs.derived_views_json`
- 写入 warnings 与 trace

### 3.3 复用策略

以下节点在 `case_version` 未变化时默认复用：

- `parse_case_documents`
- `chunk_case_documents`
- `index_case_chunks`
- `extract_patient_facts`
- `extract_clinical_facts_v1`

以下节点每次运行重新执行：

- `load_skill_config`
- `resolve_rule_assets`
- `resolve_reference_kb_scope`
- `resolve_optional_data_sources`
- `derive_skill_views`
- `run_skill`
- `retrieve_evidence`
- `bind_evidence`
- `persist_analysis_result`

原因：

- `derived_views` 属于 run-local 草案，不提升为共享病例真源

## 4. General Runner 主流程

### 4.1 适配原则

General Runner 不改造成病例流水线，而是通过统一入口适配现有通用能力。

适配要求：

- `/skill-runs` 收到 `skill_scope=general` 请求后，归一化为现有 `general_task_service` 所需参数
- 保留现有 `general_flexible`、`data_source`、reference 文件、deep-agent 路径
- 新增能力通过 `skill_config_json` 和统一运行入口暴露，不再新增平行入口

### 4.2 主链路

1. `load_general_skill_config`
2. `validate_general_inputs`
3. `resolve_data_sources`
4. `resolve_reference_files`
5. `run_general_skill`
6. `persist_general_run`

### 4.3 典型场景

- 通讯录查询
- 值班表查询
- 科室制度问答
- 结构化报表查询

### 4.4 适配实现要求

`/skill-runs` 对 `general` scope 的适配必须遵循以下要求：

- `skill_run_router_service`
  - 只负责把统一请求映射到现有 General 运行路径
  - 不允许新建第二套平行 General 执行引擎

- 非流式运行
  - 语义对齐现有 `general_task_service.create_general_task()`
  - 结果继续写入 `general_runs`

- 流式运行
  - 语义对齐现有 `skill_run_service.stream_skill_run()`
  - SSE 事件格式复用现有 Data Stream 约定，不定义第二套流协议

- 状态查询
  - `/skill-runs/{run_id}` 在 `runner_scope=general` 时，底层映射到 `general_runs`
  - 如需事件流或进度查询，映射到现有 `general_run_events`

- 迁移期约束
  - 旧 `/general-tasks` 与 `/skills/{skill_id}/run-stream` 可保留
  - 新功能只从 `/skill-runs` 进入
  - 服务层应逐步复用现有 service，而不是复制逻辑

## 5. 状态与失败语义

### 5.1 `case_structured_facts.structured_status`

- `pending`
  - 尚未完成 facts 构建
- `ready`
  - `patient_facts` 与 `clinical_facts_v1` 均可用
- `partial`
  - `patient_facts` 可用，但 `clinical_facts_v1` 部分失败
- `failed`
  - 稳定 facts 构建失败

### 5.2 `review_runs.derived_views_status`

- `skipped`
  - Skill 未声明任何草案视图
- `ready`
  - 所有声明的草案视图成功生成
- `partial`
  - 部分草案视图生成失败
- `failed`
  - 全部草案视图失败，且 Skill 依赖这些视图

### 5.3 运行失败规则

- 稳定 facts 失败时，`case` Skill 直接失败
- 草案视图失败时：
  - 若仅为增强项，则继续运行并给出 warning
  - 若被 Skill 声明为强依赖，则该次 run 可失败或降级为人工复核

## 6. 版本与缓存要求

### 6.1 `case_version`

触发条件：

- 文件新增、删除、替换
- `patient_context_json` 修改
- 管理员手动重建

实现要求：

- 必须由数据库原子递增
- 所有基于病例底座的缓存都按 `case_id + case_version` 键控

### 6.2 草案视图缓存

本期默认不做跨 run 共享缓存。

原因：

- 草案视图不是平台真源
- 受 Skill prompt、Skill version、运行配置影响较大

## 7. 验收标准

- `case` 与 `general` 两类 runner 都可从 `/skill-runs` 正常触发
- `case_skill_runner` 可在不依赖平台 `Case Graph` 的前提下完成完整闭环
- `extract_clinical_facts_v1` 只产出稳定视图
- `derive_skill_views` 只产出 run-local 草案视图
- `case` Skill 可选接入 `data_source`，无需第三类 runner
