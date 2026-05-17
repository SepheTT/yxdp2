# Skill 平台能力收束、PPI 表格处方点评试点与 Skill Creator 编译器化计划

> STATUS: superseded by `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md` v15 for entry/resource/readiness governance.  
> Keep as historical context only; do not execute new PRs from this v0 plan.

> 日期：2026-05-08  
> 目标读者：Claude / Codex / 平台研发  
> 评审重点：产品心智模型、平台能力边界、PPI 表格点评试点、Skill Creator 自动装配、前端 UI/UX 收束  

## 1. 背景与问题

当前 Skill 平台已经具备多条能力线，但用户侧和创建侧感知非常混乱：

- 用户不知道“能创建什么类型的 skill”。
- 用户不知道“某个需求该从哪个入口创建”。
- 同一个 skill 创建后，维护、运行、发布、调试入口分散。
- 一些 skill 能创建、能绑定 KB，但运行时缺少真正的输入解析或工具能力，导致输出空壳或大量 `信息不足`。
- `execution_profile`、`runtime_adapter`、`capability_type`、`review_type`、`facts_contract`、`section_schema`、`publish_gate` 等概念直接暴露或半暴露给用户，产品心智不清。
- PPI 处方点评暴露出一个典型缺口：平台有 PPI 类型和 KB 绑定，但缺少 “Excel/CSV 处方表 -> 患者级处方 facts -> PPI 五维点评 -> 证据约束批量报告” 的通用能力。

本计划不是为 PPI 写一个一次性程序，而是借 PPI 试点完成 Skill 平台能力收束：

```text
用户描述需求
  -> Skill Creator 识别任务类型
  -> 查询能力矩阵 / 能力注册表
  -> 自动选择 runtime、input adapter、facts contract、tools、KB、输出模板
  -> 生成可试跑、可发布的 skill 框架
  -> 用户只修改业务规则、知识、模板和样例
  -> 缺能力时明确阻断或提示
```

## 2. 设计原则

### 2.1 产品语言优先

用户应该先看到：

- 病历审核
- 表格批量点评
- 通用提示词工具
- 流程自动化
- 文书/报告生成
- 外部工具/深度 Agent

而不是先理解：

- `execution_profile`
- `runtime_adapter`
- `capability_type`
- `review_type`
- `skill_scope`

技术字段保留，但只作为内部实现和技术详情。

### 2.2 能力真实可验证

能力矩阵不能只写“支持”。每个能力必须回答：

- 当前是否真的能运行？
- 适用于哪些 runtime？
- 依赖哪些 feature flag？
- 是否有测试样例？
- 最近一次验证状态是什么？
- 缺口是什么？

### 2.3 创建不伪成功

不支持的组合不得创建成看似可用的 skill。

必须明确显示：

- 仅预览
- 不可发布
- 缺运行能力
- 缺输入适配器
- 缺 facts contract
- 需重建

### 2.4 PPI 做试点，不做特例

PPI 要沉淀的是通用 “表格批量临床点评” 能力。

后续应可扩展到：

- 抗菌药物点评
- 抗凝药点评
- 降糖药点评
- 靶向药辅助用药点评
- 医保明细审核
- 不良反应上报表审核

### 2.5 旧 skill 是资产，但不默认正确

应保护：

- 用户业务意图
- 已绑定 KB
- 已沉淀规则文本
- 验收样例
- 历史运行记录

不应盲目保护：

- 旧 runtime 选择
- 旧 skill 类型
- 旧创建入口
- 旧 prompt 壳
- 错误 facts contract

## 3. 目标产品模型

新增面向用户的 `product_type`，作为 UI 和 Creator 的第一层分类。

| Product Type | 用户理解 | 典型输入 | 典型输出 | 默认运行形态 |
|---|---|---|---|---|
| `prompt_tool` | 通用提示词工具 | 文本、附件、KB | 文本回答 | general / prompt |
| `workflow_automation` | 流程自动化 | 表单、文件、步骤状态 | 多步骤结果 | general / workflow |
| `clinical_case_review` | 病历审核 / 病历质控 | PDF、病历文本、KB | findings、报告、证据 | clinical_case |
| `clinical_table_batch_review` | 表格批量处方/用药点评 | Excel、CSV、KB | 患者级批量点评报告 | table clinical runtime |
| `clinical_artifact_generator` | 药历、治疗评估、文书生成 | PDF、病历文本 | 结构化文书/报告 | clinical_case + artifact |
| `external_agent_tool` | 外部工具/深度 agent | 文件、工具、工作区 | 工具执行结果 | deep_agent / external |

内部映射关系：

```text
product_type
  -> runtime_adapter
  -> input_adapter
  -> facts_contract
  -> tool_capabilities
  -> output_contract
  -> publish_gate
```

## 4. 分阶段实施

### Phase 0：现状审计与统一术语

目标：先把“平台现在到底有什么、缺什么、入口在哪里”讲清楚。

交付物：

- Skill 能力矩阵 v1：人类可读文档。
- Skill 能力矩阵 v1：机器可读 JSON/YAML。
- Skill 前端入口地图。
- Existing Skill 资产审计规则。
- 统一术语表。

必须覆盖的创建入口：

- Skill Studio
- AI Create
- Prompt Editor
- Flow Editor
- NL Author
- Chart Studio
- Import
- Packages

必须覆盖的维护入口：

- `/skills/[skillId]/edit`
- `/skill-studio/prompt/[skillId]`
- `/skill-studio/chart/[skillId]`
- `/skill-studio/flow/[skillId]`
- `/skills/[skillId]/workspace`

必须覆盖的运行入口：

- `/my-skills`
- `/skills/[skillId]/run`
- `/skills/[skillId]/chat`
- `/skills/[skillId]/case`
- `/skill-runs`
- `/general-tasks`
- case review 入口

必须覆盖的后端能力：

- PDF 解析
- 病历文书拆解
- patient facts 抽取
- clinical facts 整理
- KB 检索
- evidence binding
- data table 导入
- general runtime tools
- dryrun
- publish gate
- case-processing inspector

必须覆盖的 feature flags：

- `FEATURE_SKILL_STUDIO`
- `FEATURE_GENERAL_ENGINE`
- `FEATURE_KB_FLEX_BINDING`
- `FEATURE_LINEARRAG`
- `FEATURE_LINEARRAG_GENERAL`
- 其他和 skill runtime / creator / market 相关的开关

验收标准：

- 能回答“用户要创建 X，应该走哪个入口、能否发布、能否运行、缺什么能力”。
- 明确指出 PPI 当前不是完整可用的表格批量点评 skill，而是需要补能力并重建 canonical skill。
- 所有概念有唯一产品定义，避免继续混用。

### Phase 1：Skill Studio UI 信息架构止血

目标：先解决用户迷路问题，不做深层编辑器大重构。

改造方向：

- Skill Studio 首页改为任务导向，而不是技术入口平铺。
- 保留旧入口，但默认推荐任务导向入口。
- 旧入口进入前显示适用范围和限制。

首页一级入口建议：

```text
创建临床病历审核
创建表格批量点评
创建通用提示词工具
创建流程自动化
创建文书/报告生成器
导入已有 Skill
管理已有 Skill
```

每个入口显示：

- 适合场景
- 支持输入
- 是否需要 KB
- 是否支持批量
- 是否可发布
- 当前能力状态：可用 / 试点 / 仅预览 / 未开放

skill 卡片统一显示：

- 产品类型
- 可运行方式
- 输入要求
- KB 状态
- 发布状态
- 能力缺口
- 推荐维护入口

UI/UX 要求：

- 默认不展示 raw `runtime_adapter`、`execution_profile`，放到“技术详情”折叠区。
- 不支持项使用禁用态和清晰原因。
- 创建前先展示“系统推荐路径”，用户确认后再进入具体编辑器。
- 移动端和窄屏下卡片不堆叠混乱。
- 核心状态使用 badge + 简短说明。
- 不用大段说明文字塞在主界面，说明应在 hover、help drawer 或详情中。

验收标准：

- 新用户能从 Skill Studio 判断自己该选哪个创建入口。
- PPI/表格点评入口在能力未完成前显示“试点/缺 structured table adapter”，不能伪装可用。
- 旧入口可访问，但从首页不再鼓励用户直接选择技术入口。

### Phase 2：Capability Registry 机器化落地

目标：让 UI、Creator、publish gate、运行入口共用同一个能力事实源。

新增/整理能力注册模型：

```text
CapabilityRegistry
  product_types[]
  input_adapters[]
  runtime_adapters[]
  tool_capabilities[]
  facts_contracts[]
  output_contracts[]
  feature_flags[]
  support_status
  verification_status
```

建议新增后端服务：

```text
backend/app/services/skill_platform_registry/
```

建议新增 API：

```text
GET  /api/v1/skill-platform/capability-matrix
GET  /api/v1/skill-platform/product-types
POST /api/v1/skill-platform/resolve-intent
POST /api/v1/skill-platform/validate-skill-plan
```

`resolve-intent` 输入：

```json
{
  "user_description": "...",
  "input_assets": [
    {"kind": "pdf|xlsx|csv|kb|text", "role": "case|data_source|reference|sample"}
  ],
  "preferred_domain": "clinical|general|null"
}
```

`resolve-intent` 输出：

```json
{
  "recommended_product_type": "clinical_table_batch_review",
  "recommended_runtime_adapter": "clinical_table_batch",
  "required_input_adapters": ["structured_table_adapter"],
  "required_tools": ["kb_retrieval", "evidence_binding", "prescription_review_engine"],
  "required_facts_contract": "ppi_prescription_facts_v1",
  "support_status": "missing_capability|pilot|supported",
  "missing_capabilities": [],
  "recommended_creation_entry": "/skill-studio/create?type=clinical_table_batch_review"
}
```

`validate-skill-plan` 必须 fail-closed：

- runtime 不存在 -> blocked
- input adapter 不存在 -> blocked
- facts contract 缺失 -> blocked
- KB required 但未绑定 -> warning 或 blocked，按 product type 决定
- publish gate 不满足 -> cannot_publish
- feature flag 关闭 -> blocked

验收标准：

- UI 不再手写散落的 if/else 判断能力状态。
- Creator 不能凭 prompt 猜能力，必须调用 registry。
- registry 能指出 PPI 当前缺 structured table adapter / prescription review engine。
- 补齐能力后，PPI 状态可从 missing capability 变为 pilot/supported。

### Phase 3：PPI 表格处方点评试点

目标：重建 canonical PPI skill，补齐表格批量临床点评平台能力。

#### 3.1 structured_table_adapter V0

能力边界：

```text
Excel/CSV
  -> sheet 识别
  -> 表头识别
  -> 列名归一
  -> 字段语义映射
  -> 行级结构化 records
  -> 患者/处方分组
  -> facts contract 校验
  -> mapping trace / evidence cell refs
```

V0 支持：

- `.xlsx`
- `.csv`
- 单 sheet 或用户选择 sheet
- 一行表头
- 常见中文列名 alias
- 空行过滤
- 按患者 ID、就诊号、处方号、住院号分组
- 缺少分组字段时按行生成处方单元并标记 warning
- 每个 fact 保留来源单元格坐标和原值

V0 不做：

- 任意复杂合并单元格自动还原
- 多层表头深度推理
- 全自动识别所有医院格式
- 全量 DDI 数据库

#### 3.2 table_facts_contract

新增 PPI facts contract：

```text
ppi_prescription_facts_v1
```

核心字段：

- `patient_id`
- `visit_id`
- `prescription_id`
- `patient_name`
- `age`
- `sex`
- `diagnoses[]`
- `medications[]`
  - `raw_name`
  - `normalized_name`
  - `drug_class`
  - `dose`
  - `frequency`
  - `route`
  - `duration`
  - `start_time`
  - `end_time`
- `ppi_medications[]`
- `pcab_medications[]`
- `co_medications[]`
- `special_population_flags`
- `source_rows[]`
- `source_text`
- `prescription_original_text`

字段状态：

- required：诊断、药品名称、剂量/频次/途径中至少部分可识别。
- optional：年龄、性别、疗程、肝肾功能。
- missing 时必须进入 `information_insufficient`，不得默认合理。

#### 3.3 prescription_review_engine V0

通用处方点评引擎，PPI 是第一个规则包。

PPI 五维规则：

1. 适应证评估  
   结合诊断判断是否存在 PPI 指征；无明确指征 -> 不合理或需人工复核。
2. 药物选择  
   结合诊断、特殊人群、肝肾功能、合并用药判断品种是否合适。
3. 重复用药  
   同处方 ≥2 种 PPI，或 PPI + P-CAB，无合理说明 -> 不合理。
4. 用法用量  
   检查 route、dose、frequency；缺字段 -> 信息不足；明显超范围 -> 不合理。
5. DDI  
   重点覆盖：
   - 奥美拉唑/艾司奥美拉唑 + 氯吡格雷
   - PPI + 华法林
   - PPI + 地高辛
   - PPI + 依赖胃酸吸收的抗肿瘤靶向药
   - PPI + 重点抗病毒药/抗真菌药

执行策略：

- 重复用药、药品分类、核心 DDI、剂量频次先走 deterministic rules。
- LLM 只负责结合诊断、指南证据、患者上下文生成解释和建议。
- 没有 table fact 或 KB evidence 时，不输出强结论。

#### 3.4 canonical PPI skill 重建

旧 PPI skill 不原地修补，做资产审计后重建：

```text
旧 PPI skill
  -> 提取可用业务描述、KB 绑定、输出模板
  -> 新建 canonical PPI 表格处方点评 skill
  -> runtime_adapter = clinical_table_batch
  -> product_type = clinical_table_batch_review
  -> facts_contract = ppi_prescription_facts_v1
  -> tools = structured_table_adapter + prescription_review_engine + kb_retrieval + evidence_binding
```

输出报告：

- Markdown 总报告。
- 每个患者/处方包含：
  - 处方原文
  - 结构化 facts 摘要
  - 五维点评结果
  - 不合理原因
  - 改进建议
  - 指南/KB 证据
  - 信息不足项
- 总览包含：
  - 总处方数
  - 合理/不合理/信息不足数量
  - 主要问题分布
  - 高风险 DDI 列表
  - 需人工复核列表

验收样例：

- 合理 PPI
- 无适应证 PPI
- 两种 PPI 重复
- PPI + P-CAB
- 奥美拉唑 + 氯吡格雷
- 剂量/频次缺失
- 没有诊断
- 非 PPI 处方
- 真实文件：`2026第一季度PPI处方点评表-上传.xlsx`

成功标准：

- 不再大面积输出“未提取到稳定判定依据”。
- 每个处方至少能展示原始表格证据和结构化 facts。
- 不合理项必须说明命中的规则和证据。
- 信息不足必须指出缺哪个字段，而不是泛泛提示补充病历。

### Phase 4：Skill Creator 编译器化

目标：Creator 不再只是聊天 prompt，而是 capability-aware compiler。

AI Create 后端工具新增：

```text
inspect_capabilities
resolve_skill_intent
draft_skill_plan
validate_skill_plan
create_skill_from_plan
```

Creator 流程：

```text
用户描述
  -> resolve_skill_intent
  -> 生成 SkillPlan
  -> validate_skill_plan
  -> 展示推荐路径、可用能力、缺口
  -> 用户确认
  -> create_skill_from_plan
```

SkillPlan 必须包含：

```json
{
  "product_type": "...",
  "runtime_adapter": "...",
  "input_contract": {},
  "facts_contract_id": "...",
  "required_tools": [],
  "kb_policy": {},
  "output_contract": {},
  "report_template_id": "...",
  "sample_requirements": [],
  "publish_gate": {},
  "missing_capabilities": []
}
```

规则：

- `missing_capabilities` 非空时，不允许创建 published runnable skill。
- 允许创建 draft/preview skill，但 UI 必须明显显示“缺能力，不可运行/不可发布”。
- 医学类 skill 默认 evidence required。
- 表格批量临床点评必须有 input adapter + facts contract。
- Creator 生成的业务内容必须和平台能力分离：业务规则写入 skill，解析/检索/证据绑定使用平台工具。

验收标准：

- 用户描述“批量 PPI 处方点评，输入 Excel，结合指南和 DDI”时，Creator 推荐 `clinical_table_batch_review`，而不是普通 prompt 或 clinical_case。
- 如果 table adapter 未开启，Creator 明确提示缺口，不创建伪可用 skill。
- 如果用户描述“写一个普通总结助手”，Creator 推荐 `prompt_tool`，不要求医学 facts contract。

### Phase 5：已有 Skill 资产审计与重建

目标：不盲目迁移旧 skill，也不盲目全部重建。

分类规则：

| 分类 | 条件 | 处理 |
|---|---|---|
| A 保留型 | runtime、输入、输出、发布状态一致，能稳定运行 | 补能力声明和 UI 分类 |
| B 升级型 | 业务合理，但缺 facts contract / metadata / KB policy | 原 skill 升级 |
| C 重建型 | 业务有价值，但 runtime/input/model 选错 | 新建 canonical skill，旧 skill 标记 replaced |
| D 归档型 | demo、空壳、不可运行、无业务价值 | 从默认选择中隐藏，保留审计记录 |

审计输出字段：

```text
skill_id
skill_name
当前 product_type 推断
当前 runtime_adapter
当前可运行方式
KB 状态
最近运行状态
问题分类
建议动作
replacement_skill_id
```

PPI 预期分类：C 重建型。

验收标准：

- 旧 skill 不会因为 UI 收束而打不开。
- 默认创建/运行入口不再推荐 D 类 skill。
- C 类 skill 有明确“建议重建”提示和可复制的业务资产清单。

### Phase 6：深层编辑器逐步统一

目标：在能力模型稳定后，再收敛编辑器，不做早期大爆炸重构。

统一维护工作台：

```text
/skills/[skillId]/workspace
```

工作台 tabs：

- Overview
- Inputs
- Facts Contract
- Tools & Capabilities
- KB & References
- Rules / Reasoning Units
- Output Template
- Test Samples
- Dry Run
- Versions & Publish
- Run History
- Technical Details

路由策略：

- 旧编辑器保留为具体 tab 或 deep link。
- `/skill-studio/prompt/[id]`、`/skill-studio/chart/[id]`、`/skill-studio/flow/[id]` 不立即删除。
- 新 UI 默认进入 workspace，再根据 product_type 嵌入或跳转到合适编辑器。
- 技术字段集中在 Technical Details，不散落在用户主路径。

验收标准：

- 用户从 skill 卡片点击“维护”，总是进入同一个 workspace 心智模型。
- workspace 能告诉用户这个 skill 为什么能/不能运行。
- 深层编辑能力不倒退。

## 5. 关键接口和类型变化

### 5.1 新增内部概念

- `product_type`
- `input_adapter`
- `tool_capability`
- `support_status`
- `verification_status`
- `skill_plan`
- `table_facts_contract`
- `clinical_table_batch` runtime adapter

### 5.2 建议新增 API

```text
GET  /api/v1/skill-platform/capability-matrix
GET  /api/v1/skill-platform/product-types
POST /api/v1/skill-platform/resolve-intent
POST /api/v1/skill-platform/validate-skill-plan
POST /api/v1/skills/from-skill-plan
POST /api/v1/skill-runs/table-preview
```

### 5.3 建议复用现有能力

- 复用 `skill_versions.authoring_bundle_json` 存 skill plan / input contract / table mapping profile，避免 V0 过早加大量 DB 列。
- 复用现有 KB binding endpoint。
- 复用现有 skill run board 和 evidence preview。
- 复用现有 `case-processing` 思路，为表格类新增 `table-processing` 视图，而不是另起孤立页面。

## 6. 测试计划

### 6.1 Backend 单元测试

- capability matrix 解析和校验。
- product_type -> runtime/input/tool 映射。
- feature flag 关闭时 validate blocked。
- `ppi_prescription_facts_v1` required/missing 校验。
- table column alias mapping。
- prescription grouping。
- PPI/P-CAB 重复用药规则。
- PPI DDI deterministic rules。
- 剂量/频次缺失 -> `information_insufficient`。

### 6.2 Backend 集成测试

- `resolve-intent`：PPI Excel 诉求 -> `clinical_table_batch_review`。
- `validate-skill-plan`：缺 adapter -> blocked；补齐后 -> pilot/supported。
- canonical PPI skill 创建、试跑、生成批量报告。
- KB 未绑定时医学发布 gate 阻断或警告。
- 旧 clinical_case 病历 skill 不受 table adapter 影响。
- general prompt/data table skill 不被误路由到 clinical table batch。

### 6.3 Frontend 测试

- Skill Studio 首页任务导向卡片。
- unsupported/planned 状态不可误点击创建 published skill。
- skill 卡片显示真实可运行方式。
- 技术字段默认隐藏，Technical Details 可查看。
- PPI 表格点评创建向导上传 Excel 后展示字段映射。
- 字段映射缺 required 字段时阻断运行。
- 运行后报告能展示处方原文 + 点评结果。

### 6.4 E2E 验收

- 创建普通 prompt skill。
- 创建病历质控 skill。
- 创建 PPI 表格批量点评 skill。
- 用真实 PPI Excel 跑批量点评。
- 查看 table-processing、evidence、report。
- 旧 skill 打开、编辑、运行路径不破坏。

## 7. Rollout 策略

建议使用 feature flags：

```text
FEATURE_SKILL_CAPABILITY_MATRIX
FEATURE_SKILL_STUDIO_TASK_HOME
FEATURE_CLINICAL_TABLE_BATCH
FEATURE_SKILL_CREATOR_COMPILER
```

上线顺序：

1. capability matrix 只读 API + UI 只读展示。
2. Skill Studio 首页止血，但保留旧入口。
3. PPI table batch behind flag。
4. Creator 接 registry，只先做推荐和校验。
5. Creator 创建 skill plan。
6. workspace 收敛旧维护入口。

回滚策略：

- 所有新入口 behind flag。
- 旧路由保留。
- 不自动修改旧 skill。
- PPI canonical skill 新建，不覆盖旧 skill。
- 旧运行记录不迁移。

## 8. Claude 评审重点

请重点审查：

- 是否把 UI 信息架构止血放得足够早。
- `product_type -> runtime_adapter -> input_adapter -> facts_contract -> tools` 分层是否清晰。
- 是否存在新的概念重复或命名漂移。
- PPI 是否被做成通用表格临床点评能力，而不是一次性脚本。
- `clinical_table_batch` 是否应该是新 runtime adapter，还是应通过 existing clinical_case graph 分支实现。
- capability registry 是否会和现有 `capability_catalog` / `method_type_registry` 重叠，应如何合并。
- 是否应该用 `authoring_bundle_json` 承载 V0 skill plan，还是需要新表。
- 旧 skill 的保留/升级/重建/归档策略是否足够安全。
- UI 是否真正降低用户认知负担，而不是换一批技术词。
- 发布门禁是否足够 fail-closed，避免再次出现“创建成功但运行空壳”。

## 9. 默认假设

- V0 不删除旧入口，只做默认入口收敛和状态提示。
- V0 不自动修改旧 skill，只生成审计报告和建议动作。
- PPI 采用重建 canonical skill，不原地修补旧 PPI skill。
- 表格批量临床点评需要医学证据约束，不能简单降级成 general prompt + SQL 查询。
- `structured_table_adapter` 是平台能力；PPI 只声明 facts contract、规则包、KB 和报告模板。
- 能力矩阵必须机器可读，并被 UI 和 Creator 消费。
- 医学类不支持能力时默认阻断，不做静默 fallback。
