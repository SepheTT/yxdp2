# Case 智能平台开发拆解与验收计划

## 1. 目标

本文将当前方案拆成实际开发批次、模块责任、并行关系和验收标准，作为本次 `V1 + V1.5` 交付的执行依据。

本计划假设：

- 旧 4 类专项分析不做兼容
- 统一走新 Skill 平台
- 本期只做 `case_id`
- 不做平台级 `Case Graph`
- `Rule Asset` 只做结构化规则卡
- `V1.5` 过程增强只作为 Skill 运行时草案视图存在

## 2. 开发范围收敛结论

本期强制执行以下收敛：

- 只保留 `case` 与 `general` 两类 runner
- `extract_clinical_facts` 本期只做：
  - `clinical_typing`
  - `missing_critical_info`
- 不在本期把 `drug_timelines / risk_events / clinical_phases` 提升为平台公共真源
- 这些过程化能力只允许作为 `V1.5` 的 Skill 内草案增强

## 3. 总体开发批次

建议分 5 个批次推进。

### 批次 A：统一入口与对象模型重构

目标：

- 建立统一 `POST /skill-runs`
- 把运行对象从旧 `review_type` 模型迁到 `skill_scope + capability_type`

范围：

- `POST /skill-runs`
- `GET /skill-runs/{run_id}`
- `GET /skills/{skill_id}/run-config-v2`
- `skills.skill_scope`
- `skills.capability_type`
- `skill_versions.skill_config_json`
- `review_cases` / `review_runs` 语义升级

阻塞关系：

- 后续所有批次都依赖本批次

验收：

- 新入口可运行 `general` Skill
- 新入口不再依赖固定 `review_type`
- `skill_scope` 只有 `case | general`

### 批次 B1：Case 底座核心

目标：

- 让病例成为可复用底座，而不是单次 run 上下文

范围：

- `case_id` 检索改造
- `case_version` 生命周期
- `retrieval_chunks` / 向量 payload 增加 `case_id`
- `extract_patient_facts`
- `case_structured_facts.patient_facts_json`

前置约束：

- `patient_facts_json` 必须明确复用 `extract_patient_facts` 既有契约
- 若本批次统一顶层 schema，必须同步更新直接消费 `patient_facts` 的下游逻辑

阻塞关系：

- B2、C、D、E 都依赖本批次

验收：

- 同一 `case_id` 可跨 run 复用 chunks 和 `patient_facts`
- `run_id` 变化不会导致病例底座丢失

### 批次 B2：Clinical Facts V1

目标：

- 交付稳定可复用的临床判断摘要层

范围：

- `extract_clinical_facts_v1`
- `case_structured_facts.clinical_facts_json`
- `structured_status` 失败语义

本批次只做：

- `clinical_typing`
- `missing_critical_info`

不做：

- 平台级 `drug_timelines`
- 平台级 `risk_events`
- 平台级 `clinical_phases`

验收：

- 病例可稳定产出 `clinical_typing`
- 病例可稳定产出 `missing_critical_info`
- 失败语义可区分 `ready | partial | failed`

### 批次 C：Reference KB 与 Rule Asset

目标：

- 让病例 Skill 同时具备参考依据与规则依据

范围：

- `rule_collections`
- `rule_assets`
- `rule_asset_sources`
- Excel/CSV 规则候选导入
- Reference KB 分类接入
- Skill 运行时装载 KB 和规则卡

本批次约束：

- 规则卡供 Skill/LLM 消费
- 不实现独立 DSL 执行引擎

验收：

- 规则可导入、发布、回链
- 病例结果可引用参考依据与规则依据

### 批次 D：Skill 模型与运行页

目标：

- 让作者和用户都能使用新 Skill 模型

范围：

- Skill Studio 改造
- 运行页按 `run_config_v2` 自动生成表单
- General Runner 适配 `/skill-runs`
- Case Runner 基础闭环

前置约束：

- General Runner 适配必须复用现有 `general_task_service` / `skill_run_service` 语义
- 不新增第二套 General 执行路径

验收：

- 作者可创建 `case` Skill 与 `general` Skill
- 用户运行页可按 Skill 元数据自动展示需要的资源选择器
- `/general-tasks` 可通过统一运行路由适配

### 批次 E：V1.5 Skill 内增强与样板 Skill

目标：

- 在不提升平台真源复杂度的前提下，把高价值过程增强一起做进本期

范围：

- `derive_skill_views` 节点
- `review_runs.derived_views_json`
- 草案视图：
  - `medication_timeline_draft`
  - `risk_event_draft`
  - `clinical_phase_draft`
- 3 个样板 Skill

开工前补充物：

- 每个草案视图的 prompt
- 每个草案视图的 JSON schema
- 草案视图失败时的降级与展示文案

验收：

- 样板 Skill 可消费草案视图
- 草案视图失败不污染病例公共底座
- 输出中明确标识“AI 归纳结果”

## 4. 模块拆解

### 4.1 后端 API

涉及模块：

- `backend/app/api/v1/reviews.py`
- `backend/app/api/v1/general_tasks.py`
- 新增 `backend/app/api/v1/skill_runs.py`
- 新增 `backend/app/api/v1/rule_assets.py`

任务：

- 新建统一 Skill 运行 API
- 将旧 `/reviews` 标为 legacy
- 为前端提供 `run-config-v2`

### 4.2 服务层

涉及模块：

- `review_service`
- `general_task_service`
- 新增 `skill_run_router_service`
- 新增 `case_skill_service`
- 新增 `rule_asset_service`

任务：

- 统一运行路由
- 统一参数校验
- General 路径适配 `/skill-runs`

### 4.3 Workflow / Graph

涉及模块：

- `graph/workflow.py`
- `graph/state.py`
- `graph/nodes/*`

任务：

- 追加 `extract_clinical_facts_v1`
- 追加 `derive_skill_views`
- `load_skill_version` 改为读取 `skill_config_json`
- 将规则卡装载接入主链

### 4.4 存储与检索

涉及模块：

- `core/database_pg.py`
- `retrieval/pg_fts.py`
- `retrieval/pg_qdrant_stack.py`
- `retrieval/vector_qdrant.py`

任务：

- 增加 `case_id`
- 增加 `case_structured_facts`
- 增加 `rule_assets` 相关表
- 调整 case 检索逻辑

### 4.5 Skill Authoring

涉及模块：

- `api/v1/skill_studio.py`
- `skills_runtime/skillmd_parser.py`
- `services/skill_service.py`

任务：

- Skill 元数据 V2
- 新建 Skill 创建向导
- 自动生成运行表单配置

## 5. 并行开发建议

### 可并行

- 批次 A 的 API 与 DB schema 设计
- 批次 B1 的 case 检索改造 与批次 C 的 Rule Asset 表设计
- 批次 D 的 Skill Studio 改造 与 General Runner 适配

### 必须串行

- 批次 A 必须先于所有批次
- B1 必须先于 B2
- B2 必须先于 E 中依赖病例稳定视图的增强 Skill
- C 必须先于病历质控 Skill 的正式验收

## 6. 样板 Skill 定义

### 6.1 全量用药分析 Skill

目标：

- 证明 `case + kb` 路径可用
- 证明 `V1.5` 可在 Skill 内做药物过程增强

V1 依赖：

- `patient_facts`
- `clinical_typing`
- `missing_critical_info`
- `reference_kb`

V1.5 增强：

- `medication_timeline_draft`
- `risk_event_draft`

输出：

- 当前用药总览
- 关键用药问题
- 缺失判断信息
- 若开启增强，则附带“AI 归纳时间线”

### 6.2 病历质控 Skill

目标：

- 证明 `case + rule + kb` 路径可用

V1 依赖：

- `patient_facts`
- `clinical_typing`
- `missing_critical_info`
- `rule_assets`
- `reference_kb`

V1.5 可选增强：

- `clinical_phase_draft`
  - 仅用于改善解释，不作为硬判定真源

输出：

- 缺项
- 冲突
- 规范性问题
- 规则来源
- 规范依据

### 6.3 通讯录查询 Skill

目标：

- 证明 `general + data_source` 路径保留且不退化

依赖：

- `skill_data_tables`

输出：

- 联系人列表
- 科室过滤结果
- 单条详情

## 7. 测试矩阵

### 7.1 单测

- Skill 元数据解析
- API 参数校验
- `case_version` 递增逻辑
- `extract_patient_facts`
- `extract_clinical_facts_v1`
- Rule Asset 导入与发布
- `derive_skill_views` 的成功/失败语义

### 7.2 集成测试

- `case` Skill 运行闭环
- `general` Skill 运行闭环
- `case` Skill + `data_source` 附加输入闭环

### 7.3 端到端验收

- 新建一个病例，上传病历，运行用药分析 Skill
- 给病例绑定规则集，运行病历质控 Skill
- 导入通讯录 Excel，运行通讯录查询 Skill

### 7.4 关键断言

- 草案视图只能写入 run 结果，不能写入病例公共真源
- 草案视图失败不会破坏稳定底座
- old review_type 不参与新链路

## 8. 上线顺序

### 第一步

- 合入 schema 与 `/skill-runs`
- 旧入口继续可用，但不承接新功能

### 第二步

- 上线 `case_id` 底座与 `clinical_facts_v1`
- 内部验证病例 Skill

### 第三步

- 上线 Rule Asset 与样板 Skill
- 上线 V1.5 草案增强

### 第四步

- 前端切到新运行页和新 Skill 模型
- 旧 `/reviews` 进入冻结状态

## 9. 风险与控制

### 风险 1：病例能力想一步到位做成过程真源

控制：

- 过程增强只以 `V1.5` 草案视图实现
- 不提升为平台公共真值

### 风险 2：规则资产化过重

控制：

- 一期只做 Excel/CSV
- 规则卡供 Skill 消费
- 不引入 DSL 引擎

### 风险 3：旧入口与新入口切流混乱

控制：

- 新功能只走 `/skill-runs`
- 旧入口冻结，不再扩展

### 风险 4：General 能力被病例改造拖累

控制：

- 保留独立 `general_skill_runner`
- 使用统一入口适配，不把 General 路径改造成病例流水线
