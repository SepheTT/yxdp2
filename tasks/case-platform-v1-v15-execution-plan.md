# Case 平台 V1 + V1.5 干活规划

状态说明（2026-04-02）：

- 当前 worktree 中，这份计划对应的 `PR-1` 到 `PR-10` 已全部落地
- 本文保留为“实施路径记录”，不是当前最新交付状态
- 当前最新状态请看：
  - `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-case-platform/tasks/case-platform-v1-v15-delivery-checklist.md`
  - `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-case-platform/tasks/case-platform-v1-v15-closeout.md`

## 1. 目标

本文是基于当前实施规格和两轮评审结论整理出的实际执行规划，回答 4 个问题：

- 现在先做什么
- 哪些能并行
- 每一步交付什么
- 按什么顺序把 `V1 + V1.5` 做出来

本文假设：

- 批次 A 可以立即开工
- 批次 B1 在 `patient_facts` schema 明确后可以开工
- 批次 E 必须等 `B2 + C` 完成，并补齐草案视图 prompt / schema

## 2. 总体推进顺序

推荐顺序：

1. `A` 统一入口与 Skill 元数据
2. `B1` case 底座核心与 `patient_facts`
3. `C` Rule Asset 与 Reference KB 接轨
4. `B2` `clinical_facts_v1`
5. `D` Skill Studio / 运行页 / General 路径适配
6. `E` V1.5 草案增强与样板 Skill

这样排的原因：

- `A` 是所有后续改造的入口真源
- `B1` 是病例底座的最小闭环
- `C` 可以与 `B1` 部分并行，不必等到 `B2` 后才开始
- `B2` 依赖 `patient_facts`
- `D` 依赖 `A`
- `E` 依赖病例底座稳定、规则资产可用、运行入口跑通

## 3. 推荐 PR 切分

### PR-1：统一运行入口骨架

目标：

- 建立 `/skill-runs` 最小可用入口

范围：

- 新增 `api/v1/skill_runs.py`
- 新增 `skill_run_router_service`
- `skills` 表增加：
  - `skill_scope`
  - `capability_type`
- `skill_versions` 表增加：
  - `skill_config_json`
- `review_runs` 增加：
  - `runner_scope`
  - `primary_skill_id`
  - `result_schema_version`
  - `case_snapshot_version`
  - `analysis_result_json`
  - `derived_views_json`
  - `derived_views_status`

验收：

- `/skill-runs` 可创建 `general` 类型 run
- 旧接口不受影响

### PR-2：Skill 配置与路由规则

目标：

- 平台能基于 `skills.skill_scope` 与 `skill_config_json` 做统一装配

范围：

- `skills` / `skill_versions` 读写逻辑
- `run-config-v2`
- `skill_config_json` 解析
- `case/general` 路由分发

验收：

- Skill 可以声明：
  - `required_case_views`
  - `required_assets`
  - `run_contract`
  - `derived_views`
  - `evidence_policy`

### PR-3：Case 检索主键迁移

目标：

- 让病例底座真正以 `case_id` 为真源

范围：

- `retrieval_chunks` 增加 `case_id` / `case_version`
- 向量 payload 过滤改为支持 `case_id`
- case 相关检索从 `run_id` 转为 `case_id`

验收：

- 同一病例跨 run 可复用 chunk 检索结果

### PR-4：`extract_patient_facts` 统一化

目标：

- 按 [case-platform-patient-facts-schema.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-case-platform/tasks/case-platform-patient-facts-schema.md) 落地 `patient_facts_json`

范围：

- `extract_patient_facts`
- `case_structured_facts`
- 直接消费 `patient_facts` 的下游兼容处理

关键点：

- 顶层正式写入：
  - `diagnoses`
  - `medications`
  - `lab_results`
  - `vitals`
  - `procedures`
  - `course_events`
- 保留：
  - `document_profile`
  - `clinical_flags`
  - `document_signals`

验收：

- `patient_facts_json` 满足字段级 schema

### PR-5：Rule Asset 基础表与导入链路

目标：

- 先把规则卡资产化基础建起来

范围：

- `rule_collections`
- `rule_assets`
- `rule_asset_sources`
- `rule_asset_candidate_rows`
- Excel/CSV 候选导入
- 管理端发布最小链路

验收：

- 一张规则表可导入并发布成规则卡

### PR-6：`clinical_facts_v1`

目标：

- 交付 `clinical_typing + missing_critical_info`

范围：

- `extract_clinical_facts_v1`
- `case_structured_facts.clinical_facts_json`

验收：

- `clinical_facts_v1` 可稳定落库

### PR-7：General 路径适配统一入口

目标：

- 不改坏现有 general 能力的前提下接入 `/skill-runs`

范围：

- `/skill-runs -> general_task_service / skill_run_service` 映射
- `general_runs` 状态查询映射
- SSE 事件格式对齐

验收：

- 通讯录类 Skill 可从 `/skill-runs` 跑通

### PR-8：Case Runner 与资源自动装载

目标：

- 把病例底座、规则卡、KB、data_source 装配到统一运行上下文

范围：

- `case_skill_runner`
- `resolve_rule_assets`
- `resolve_reference_kb_scope`
- `resolve_optional_data_sources`
- `run_skill`

验收：

- `case` Skill 能自动拿到声明过的资源

### PR-9：V1.5 草案增强

目标：

- 让高价值过程增强进入本期，但不污染公共真源

范围：

- `derive_skill_views`
- `medication_timeline_draft`
- `risk_event_draft`
- `clinical_phase_draft`
- run-local 持久化与展示标记

验收：

- 草案视图失败不会破坏稳定底座
- 输出中明确展示“AI 归纳结果”

### PR-10：3 个样板 Skill

目标：

- 用真实应用证明底座可用

范围：

- 全量用药分析 Skill
- 病历质控 Skill
- 通讯录查询 Skill

验收：

- 三个 Skill 都能从新入口完整跑通

## 4. 并行建议

### 可并行

- `PR-1` 与数据库 migration 设计
- `PR-3` 与 `PR-5`
- `PR-6` 与 `PR-7`
- 样板 Skill 设计可以在 `PR-8` 期间同步准备 prompt 和输出 schema

### 不建议并行

- `PR-4` 与直接依赖 `patient_facts` 的下游大改
  - 先统一 schema，再扩散
- `PR-9` 与平台底座不稳定时同步推进
  - 草案增强必须站在稳定底座之上

## 5. 每周干活节奏建议

### 第 1 周

- 完成 `PR-1`
- 完成 `PR-2`
- 完成 `PR-3` 的 migration 设计

目标：

- 统一入口和新对象模型站住

### 第 2 周

- 完成 `PR-3`
- 完成 `PR-4`
- 启动 `PR-5`

目标：

- `case_id` 底座与 `patient_facts_json` 跑通

### 第 3 周

- 完成 `PR-5`
- 完成 `PR-6`
- 完成 `PR-7`

目标：

- Rule Asset、`clinical_facts_v1`、General 统一入口跑通

### 第 4 周

- 完成 `PR-8`
- 完成 `PR-9`
- 启动 `PR-10`

目标：

- `case` Skill 运行时自动装载与 `V1.5` 草案增强可用

### 第 5 周

- 完成 `PR-10`
- 做端到端联调
- 做样板 Skill 验收

目标：

- 形成一个可演示、可继续扩 Skill 的平台底座

## 6. 当前最优先事项

现在立即应该做的，不是继续扩方案，而是：

1. 冻结 `patient_facts` schema
2. 建 `PR-1 / PR-2 / PR-3 / PR-4` 的任务卡
3. 先把统一入口和病例底座跑通

## 7. 我建议的实际开工顺序

如果现在就开始写代码，我建议按这个顺序开：

1. 先做 `PR-1`
2. 紧接着做 `PR-2`
3. 然后做 `PR-4`
4. 再做 `PR-3`

原因：

- `PR-1/2` 先把运行入口和配置真源稳住
- `PR-4` 先把 `patient_facts` 契约定成真的
- `PR-3` 再把检索全面迁到 `case_id`

这比“先大改检索，再改 schema”更稳。
