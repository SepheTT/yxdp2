# 通用 Skill 平台 vNext 正式设计方案（2026-04-11）

## 1. 摘要

这份方案的目标，不是继续围绕“医疗 Skill 怎么做”局部修补，而是把现有系统升级为一个真正的通用 Skill 平台，并把医疗相关能力收敛为其中一个高价值、强结构化、可独立演进的领域引擎。

本方案解决六个核心问题：

1. 平台不再被“医疗系统”身份锁死，而是同时支持通用办公类 Skill、Prompt 类 Skill、Bundle 类 Skill、Deep Agent 类 Skill、Workflow Skill、Clinical Method Skill
2. 用户侧继续只看到 `Skill`，不引入新的顶层产品概念；但平台内部不再让一个 `skill` 同时兼任产品卡、安装包、运行工件、流程定义和领域方法
3. GitHub 导入、URL 导入、本地单文件导入、本地 ZIP 导入、本地目录导入统一进入一条 Package Pipeline
4. `general`、`deep_agent`、`workflow`、`medical_strict` 这些现有概念被重新归位，不再互相混淆
5. 前端不再只是“有个编辑器”，而是形成完整的 Skill Studio / Marketplace / Run Surface / Workspace 闭环
6. 医疗能力继续保留，并升级为 `Clinical Method Engine V2`，但不再绑架整个平台的抽象方式

本方案是架构级重构方案，不是补丁方案。默认允许引入新对象模型、新数据表、新 API、新前端信息架构，也允许对旧字段做兼容封装而不是继续把它们当真源。

---

## 2. 当前代码现状与诊断

### 2.1 已有的正确方向

当前代码已经具备几个重要且正确的基础：

1. 已经有 Skill 作为统一产品单位
2. 已经区分出 `execution_profile`、`runtime_mode`、`launch_contract`
3. 已经有 GitHub 导入、市场安装、兼容性扫描、Bundle 路径、运行时就绪状态
4. 已经有 Prompt 编辑器、AI 创建入口、Workflow 编辑器、Chart/病历工作台
5. 已经有统一运行页和 `job / chat / workspace` 这三种启动面

当前代码中最关键的承接点包括：

- `backend/app/core/database_pg.py`
- `backend/app/services/skill_service.py`
- `backend/app/services/launch_contract_service.py`
- `backend/app/services/skill_run_router_service.py`
- `backend/app/services/github_import_service.py`
- `backend/app/services/market_service.py`
- `backend/app/api/v1/skill_studio.py`
- `backend/app/api/v1/chart_studio.py`
- `frontend/src/app/(admin)/skill-studio/page.tsx`
- `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- `frontend/src/components/skill-editor/InlineSkillEditor.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowEditorPage.tsx`
- `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx`
- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- `frontend/src/app/my-skills/page.tsx`
- `frontend/src/app/(reviewer)/market/page.tsx`

### 2.2 当前真正存在的问题

当前平台的核心问题不是“功能不够多”，而是“抽象层次混乱”。

#### 问题 1：Skill 负担过重

现在的 `skill` 同时承担了：

- 用户看到的产品卡
- 市场安装单位
- GitHub / URL 导入后的落地产物
- 运行时配置容器
- Workflow 定义载体
- 医疗方法工件承载体

这导致：

- 导入逻辑和创建逻辑混在一起
- 发布逻辑和运行逻辑缠在一起
- Prompt Skill、Workflow Skill、Clinical Skill 被迫共享很多不合适的字段

#### 问题 2：现有核心维度没有正式化

虽然现在已经有：

- `execution_profile`
- `runtime_mode`
- `launch_contract`
- `pack_format`
- `compatibility_status`

但这些概念分散在不同服务里，缺少统一的 canonical model。结果是：

- 前端很多地方仍然只能靠推断
- 导入和创建出来的 Skill 结构不一致
- Workflow、Deep Agent、Prompt、Clinical 之间的边界不清楚

#### 问题 3：GitHub 导入、本地导入、市场安装不是同一条链

当前 GitHub 导入能力已经不弱，但系统缺少一个统一的 “Skill Package” 概念，所以：

- GitHub 导入像一条特殊能力
- URL 导入像另一条能力
- 本地导入又是另一套入口
- 市场 listing / install 和 package compatibility 只是弱关联

#### 问题 4：前端 Studio 是工具集合，不是完整作者体验

现在的 `Skill Studio` 已经有：

- Prompt 编辑器
- AI 对话创建
- Workflow 编辑器
- 病历工作台

但这些是并列页面集合，不是一个有统一对象模型的创作体系。缺少：

- archetype 选择
- source 选择
- package inspection
- package manifest 编辑
- launch contract 的正式编辑体验
- result object 类型的清晰配置

#### 问题 5：医疗能力很强，但当前抽象方式不适合整个平台

医疗相关代码现在已经走出了自己的路径，例如：

- `facts_contract`
- `section_schema`
- `report_template`
- `reasoning_schema`
- `chart-studio`

这说明平台已经隐含存在 “领域引擎” 概念。问题在于它还没有被正式上升为 `Domain Engine`，而是被包装成 “病历类 Skill 的特殊写法”。

#### 问题 6：launch contract 还不是发布契约

当前 `launch_contract_service.py` 还在做推断。  
这在早期没问题，但在现在这种多运行模式、多包格式、多结果类型的平台里，继续依赖推断会造成：

- 前端入口不稳定
- 相同 Skill 的打开方式不透明
- Workspace 无法成为正式产品面

---

## 3. 目标与非目标

### 3.1 目标

1. 建立统一的通用 Skill 平台对象模型
2. 统一所有导入来源与包格式
3. 统一运行时抽象与启动入口
4. 让前端 Studio / Marketplace / Run / Workspace 与后端能力一一对齐
5. 让医疗引擎成为平台的一个正式领域引擎，而不是“特殊硬编码”
6. 保证旧有 Skill 能兼容迁移，不要求一次性推翻全部历史数据

### 3.2 非目标

本期明确不做：

1. 不把前台产品词改成 Agent
2. 不立即删除所有旧字段
3. 不一次性迁移所有历史 Skill 到新包格式
4. 不在本期做所有专科 Clinical Package 的全量重建
5. 不要求 Deep Agent、Workflow、Clinical 共享完全相同的 authoring UI

---

## 4. 已锁定决策

以下决策在本方案内视为已定稿：

1. 前台继续统一叫 `Skill`
2. 管理端继续保留 `Skill Studio` 作为主入口
3. 本地导入第一版一次支持：单文件、ZIP、目录
4. `job / chat / workspace` 继续作为唯一三种用户可见启动面
5. 医疗能力归入 `Clinical Method Engine V2`
6. `execution_profile`、`runtime_mode`、`pack_format`、`launch_contract` 继续保留，但以后只有 canonical fields 才是真源
7. 新前端功能必须和新后端对象模型同步落地，不允许只改后端不改 UI

---

## 5. 新的顶层架构

### 5.1 顶层产品与系统对象

未来平台统一分为五个对象层次：

#### 1. Skill

面向用户的唯一产品单位，承载：

- 名称
- 描述
- 可安装性
- 可运行性
- 市场展示
- 权限可见性

#### 2. Skill Package

面向系统的导入与安装包单位，承载：

- 来源
- 包格式
- 文件树
- manifest
- 兼容性扫描结果
- bundle 根目录

#### 3. Runtime Bundle

面向运行时的标准化工件，承载：

- runtime adapter
- launch contract
- output object types
- runtime config
- workflow definition 或 method bundle

#### 4. Workflow Definition

由多个 Skill 组成的编排定义。它是 Skill 的一种实现形式，但在内部要单独建模。

#### 5. Domain Engine

Skill 运行时实际落到哪个领域引擎上执行。第一阶段只正式支持：

- `general`
- `clinical`

### 5.2 五个统一维度

所有 Skill / Version / Package / Run / Listing 统一挂上五类 canonical metadata：

#### `skill_kind`

- `prompt`
- `package`
- `workflow`
- `clinical`

#### `capability_family`

- `utility`
- `evaluate`
- `analyze`
- `plan`
- `educate`
- `render`
- `consult`
- `automate`
- `research`
- `compliance`

#### `domain_engine`

- `general`
- `clinical`

#### `stage_scope`

- `admission`
- `initial_24h`
- `inpatient_daily`
- `event_driven`
- `discharge`
- `follow_up`
- `full_episode`
- `retrospective`

#### `runtime_adapter`

- `prompt`
- `tool_runtime`
- `deep_agent`
- `workflow`
- `clinical_case`
- `clinical_event`
- `consult`
- `research`
- `compliance`

---

## 6. 新的数据模型

### 6.1 `skills` 表改造

在现有 `skills` 表基础上新增 canonical metadata：

- `skill_kind`
- `capability_family`
- `domain_engine`
- `domain_package`
- `stage_scope_json`
- `default_launch_contract_json`

保留但降级为兼容字段：

- `execution_profile`
- `skill_scope`
- `capability_type`

兼容策略：

- 老数据继续保留旧字段
- 新代码优先读 canonical fields
- 若 canonical field 缺失，再通过兼容映射回推旧字段

### 6.2 新增 `skill_packages` 表

统一承载导入包与资源包。

建议字段：

- `package_id`
- `skill_id`
- `source_type`
  - `github`
  - `url`
  - `upload_file`
  - `upload_zip`
  - `upload_directory`
  - `studio_template`
  - `local_bundle`
- `source_ref`
- `source_repo`
- `source_path`
- `source_branch`
- `pack_format`
- `bundle_root_path`
- `manifest_json`
- `file_manifest_json`
- `compatibility_status`
- `compatibility_report_json`
- `import_status`
- `owner_user_id`
- `created_at`
- `updated_at`

### 6.3 `skill_versions` 表扩展

新增：

- `package_id`
- `runtime_adapter`
- `authoring_bundle_json`
- `runtime_bundle_json`
- `output_object_types_json`
- `launch_contract_json`

保留兼容字段：

- `runtime_mode`
- `pack_format`
- `bundle_root_path`
- `compiled_dsl_json`

### 6.4 统一包格式

平台正式支持以下 `pack_format`：

- `prompt_md`
- `prompt_bundle`
- `script_bundle`
- `tool_runtime_bundle`
- `deep_agent_bundle`
- `workflow_bundle`
- `clinical_method_bundle`

统一约定可选 manifest 文件：`skill.pkg.json`

如果包内没有该文件，系统自动生成 synthesized manifest。

---

## 7. 统一导入与安装流水线

### 7.1 Package Pipeline

所有导入方式都必须进入同一条 Package Pipeline：

1. `detect`
   - 识别来源类型
   - 识别 pack format
2. `normalize`
   - 生成标准 manifest
   - 生成文件清单
3. `scan`
   - 兼容性扫描
   - 脚本依赖扫描
   - 运行模式建议
   - 安全限制检查
4. `register package`
   - 写入 `skill_packages`
5. `materialize version`
   - 生成 `skill_versions`
6. `publish / install`
   - 市场发布、安装、刷新统一走标准流

### 7.2 包文件角色系统

统一支持以下文件角色：

- `entrypoint`
- `reference`
- `sample`
- `asset`
- `script`
- `workflow_def`
- `clinical_bundle`

这套角色同时服务于：

- Package Studio
- 兼容性扫描
- runtime adapter 决策
- Clinical Studio / Workflow Studio / Prompt Studio 的入口路由

### 7.3 新增后端 API

#### 导入 API

- `POST /skills/import/upload`
  - 支持单文件 / ZIP / 目录上传
- `POST /skills/import/github`
- `POST /skills/import/url`

#### Package 管理 API

- `GET /skill-packages/{package_id}`
- `GET /skill-packages/{package_id}/files`
- `POST /skill-packages/{package_id}/rescan`
- `POST /skill-packages/{package_id}/materialize`

#### 发布与安装 API

- 市场发布与安装统一引用 `package_id` 和 `version_id`
- listing 不再是孤立概念，而是 Package / Version 的分发面

---

## 8. 运行时架构

### 8.1 新的运行路由原则

以后 Skill 运行不再靠 `execution_profile` 做主路由，而统一由：

- `domain_engine`
- `runtime_adapter`

共同决定。

### 8.2 通用 Runtime 家族

#### `prompt`

适合：

- md-only skill
- 轻量 prompt skill
- 查询、问答、生成类通用技能

#### `tool_runtime`

适合：

- 带资源文件
- 带结构化数据源
- 需要轻量工具调用
- 但不需要完整 deep-agent 沙箱执行

#### `deep_agent`

适合：

- 运行时处理用户上传文件
- 生成 Word/Excel/PDF/图表
- 复杂多步脚本处理
- 需要 sandbox/code execution

#### `workflow`

适合：

- 编排多个已存在 Skill
- 条件分支
- 多步组合执行

#### `consult`

适合：

- 对话型技能
- 用药咨询
- 通用问答
- 基于已有 Skill 的 chat-first interaction

### 8.3 医疗 Runtime 家族

#### `clinical_case`

适合：

- 病例批处理
- 质控
- 点评
- 分析
- 计划生成

#### `clinical_event`

适合：

- 医嘱审核
- 检验结果触发
- 出院触发
- 随访触发

### 8.4 统一结果对象

以后所有 runtime 都要落到统一结果对象类型：

- `finding`
- `analysis_section`
- `plan_item`
- `education_item`
- `artifact`
- `consult_answer`
- `research_artifact`

这样可以解决现在“所有东西都像 finding，但其实不是 finding”的问题。

---

## 9. Launch Contract 正式化

### 9.1 新原则

`launch_contract` 以后不再只是推断结果，而是正式版本元数据。

发布时：

- 必须显式保存 `launch_contract_json`
- 后端只负责校验和补默认值
- 前端以它为唯一入口真源

### 9.2 保留的三种启动面

用户可见的启动面继续只有三种：

- `job`
- `chat`
- `workspace`

### 9.3 后端职责变化

`launch_contract_service.py` 以后只做两件事：

1. 校验组合是否合法
2. 在草稿缺省时给出默认值

不再由它决定“这个 Skill 应该是什么产品面”。

### 9.4 Workspace 正式产品化

当前 `workspace` 在前端基本还未正式可用。  
本方案要求把它真正做成一等运行面，用于：

- deep-agent skill
- package skill
- 文件处理类 skill
- 复杂 artifact 输出 skill

---

## 10. Clinical Method Engine V2

### 10.1 定位

医疗能力不再是平台的唯一主轴，而是一个正式的领域引擎：

- `domain_engine=clinical`

### 10.2 新的 Clinical Bundle 结构

新的 `clinical_method_bundle` 统一包含：

- `facts_contract`
- `section_contract`
- `signal_defs`
- `atomic_checks`
- `analysis_frames`
- `plan_generators`
- `education_templates`
- `cross_check_rules`
- `evidence_policy`
- `report_template`

### 10.3 新的执行流

统一采用六层真值流：

1. `raw_sections`
2. `patient_facts`
3. `event_graph`
4. `derived_signals`
5. `claim_candidates`
6. `verified_outputs`

### 10.4 与现有医疗代码的关系

当前这些能力继续承接：

- `section_schema`
- `facts_contract`
- `report_template`
- `chart-studio`
- `reasoning_schema`

但角色发生变化：

- `reasoning_schema` 降级为 authoring 草稿结构
- `clinical_method_bundle` 才是运行时真源
- 旧的 platform prompt / 复合 checkpoint 不再作为未来主线

### 10.5 旧医疗链路兼容策略

现有病历类 Skill 不要求立刻全部迁移。策略是：

- 旧版继续通过 compatibility adapter 运行
- 新创建的医疗 Skill 默认走 V2
- Chart Studio 渐进演化为 Clinical Studio，而不是另起一套完全不兼容的新页面

---

## 11. 前端信息架构

## 11.1 用户侧

继续保留统一 Skill 认知，主要入口为：

- `My Skills`
- `Marketplace`
- `Run Center`
- `Chat`
- `Workspace`

不把平台切成“医疗系统”和“非医疗系统”两个平行产品。

## 11.2 管理侧

继续保留 `Skill Studio` 作为主入口。  
但 Studio 首页从现在的“编辑器清单页”改成“创建方式入口页”。

---

## 12. Skill Studio 重构

### 12.1 新的 Studio 首页

进入 `/skill-studio` 后，先做两步选择：

#### 第一步：选择 Archetype

- `Prompt Skill`
- `Package Skill`
- `Workflow Skill`
- `Clinical Method Skill`

#### 第二步：选择来源

- 空白创建
- GitHub 导入
- URL 导入
- 本地上传
- 模板创建

### 12.2 四个 Studio 工作区

#### 1. Prompt Studio

在现有 Prompt Editor / InlineSkillEditor 基础上演进。

负责：

- prompt template
- input schema
- model config
- run contract
- canonical metadata

#### 2. Package Studio

新增工作区。

负责：

- 文件树浏览
- manifest 编辑
- 文件角色标注
- 兼容性预览
- runtime 建议与覆盖
- package 物化版本

#### 3. Workflow Studio

基于现有 Workflow Editor 演进。

负责：

- Skill 组合编排
- workflow version publish
- workflow trace 预览
- launch contract 配置

#### 4. Clinical Studio

基于现有 ChartSkillWorkbenchV2 演进。

负责：

- facts contract
- signal defs
- atomic checks
- evidence policy
- report design
- plan / education / analysis 构件

---

## 13. 各前端页面改造要求

### 13.1 `/admin/skills`

从“技能列表 + 导入入口”升级为“治理面 + 导入面”。

新增展示：

- `skill_kind`
- `capability_family`
- `domain_engine`
- `stage_scope`
- `runtime_adapter`
- `package status`

保留：

- URL 导入
- 仓库导入

但底层统一走 Package Pipeline。

### 13.2 `/my-skills`

卡片上新增：

- `skill_kind`
- `capability_family`
- `launch mode`
- `domain package`
- `stage scope`

并继续显示：

- 当前版本
- 发布状态
- 是否可运行

### 13.3 Marketplace

市场卡片新增：

- 包来源
- pack format
- compatibility status
- runtime adapter

安装页与 listing 不再只关心 “有没有这个 Skill”，而要能表达：

- 这个安装来自哪个 package
- 这个 package 当前兼容性如何
- 是否固定版本

### 13.4 Unified Run Page

`UnifiedSkillRunPage` 升级为统一 launcher：

- 不再主要按 `case/general` 区分
- 改为按：
  - `launch_contract`
  - `runtime_adapter`
  - `output_object_types`

渲染不同表单与结果面

### 13.5 Workspace

新增真正可用的 Workspace 页面，至少包含：

- 输入区
- 运行状态区
- 文件树
- artifact 面板
- trace 面板
- 重新运行 / 下载 / 保存操作

---

## 14. 结果页统一设计

不同能力类型统一对应结果皮肤：

### evaluator

展示：

- `finding list`

### analyzer

展示：

- `analysis sections`

### planner

展示：

- `plan items`

### educator

展示：

- `education sheet`

### package / deep-agent

展示：

- `artifacts + workspace outputs`

### consult

展示：

- `chat answer`

### workflow

展示：

- `child outputs + workflow trace`

---

## 15. 接口与类型改造

### 15.1 Backend Schema 新增

新增或扩展以下 schema：

- `SkillPackage`
- `PackageManifest`
- `PackageFileEntry`
- `RuntimeBundle`
- `LaunchContract`
- `OutputObjectType`
- `ClinicalMethodBundle`

### 15.2 Frontend API 类型扩展

`frontend/src/lib/api.ts` 统一增加或扩展：

- `SkillItem`
- `SkillVersion`
- `SkillRunConfigV2`
- `SkillRunDetail`
- `MarketListing`
- `SkillInstall`

增加字段：

- `skill_kind`
- `capability_family`
- `domain_engine`
- `domain_package`
- `stage_scope`
- `runtime_adapter`
- `output_object_types`
- `launch_contract`
- `package_id`
- `pack_format`

### 15.3 兼容策略

- 旧 API 字段继续接受
- 服务端 normalize 到 canonical fields
- 新前端优先读 canonical fields
- 旧字段仅用于历史数据兼容与过渡期 fallback

---

## 16. 分阶段实施计划

### Phase 1：建立 canonical model 与 Package 基础设施

目标：

- 新增 `skill_packages`
- 扩展 `skills / skill_versions`
- 建立 canonical metadata
- 让 GitHub 导入走统一 package pipeline

涉及：

- `database_pg.py`
- `skill_service.py`
- `github_import_service.py`
- `market_service.py`
- `frontend/src/lib/api.ts`

### Phase 2：本地导入全量打通

目标：

- 支持单文件、ZIP、目录导入
- 完成 package inspection 和 compatibility preview
- 做出 Package Studio

涉及：

- 新 upload/import API
- `admin/skills`
- `SkillRepoImportPanel`
- 新 Package Studio 页面与组件

### Phase 3：Skill Studio IA 重构

目标：

- archetype chooser
- source chooser
- Prompt Studio / Package Studio / Workflow Studio 统一挂到 Skill Studio 壳内

涉及：

- `frontend/src/app/(admin)/skill-studio/page.tsx`
- Studio 导航
- skill editor 状态模型

### Phase 4：运行层与 Launch Contract 重构

目标：

- 显式 `launch_contract_json`
- 运行路由改为 `domain_engine + runtime_adapter`
- Workspace 正式可用
- Unified Run Page 支持多结果皮肤

涉及：

- `launch_contract_service.py`
- `skill_run_router_service.py`
- `UnifiedSkillRunPage.tsx`
- 新 workspace route/page

### Phase 5：Clinical Method Engine V2

目标：

- 建立 `clinical_method_bundle`
- Clinical Studio 升级
- 新医疗 Skill 全部走 V2
- 旧链路走兼容适配

涉及：

- `chart_studio.py`
- `skill_authoring_service.py`
- graph/nodes 中临床运行主链
- `ChartSkillWorkbenchV2.tsx`

---

## 17. 测试与验收

### 17.1 导入测试矩阵

覆盖：

- 单 md 文件
- prompt bundle
- zip bundle
- directory bundle
- GitHub repo skill
- workflow bundle
- clinical bundle

### 17.2 发布与安装测试

覆盖：

- compatibility pass / fail
- 自动建议 runtime / 手工覆盖 runtime
- launch contract 合法 / 非法
- 市场发布 / 安装 / 卸载 / 固定版本

### 17.3 运行测试

覆盖：

- prompt + job
- prompt + chat
- deep-agent + workspace
- workflow orchestration
- clinical_case
- clinical_event

### 17.4 前端 E2E

覆盖：

- Skill Studio archetype 选择
- GitHub / URL / upload 导入
- Package Studio 文件角色编辑
- Prompt Skill 创建与发布
- Workflow Skill 编排与发布
- Clinical Skill 创建与发布
- Workspace 启动与 artifact 展示
- Marketplace 安装与运行

### 17.5 医疗专项回归

覆盖：

- facts contract 校验
- signal derivation
- atomic checks 编译
- evidence adjudication
- cross-check contradiction
- 旧 chart-studio 技能兼容

---

## 18. 风险与注意事项

### 风险 1：新旧字段双轨期复杂度上升

应对：

- 明确 canonical fields 才是真源
- 所有 normalize 逻辑集中在服务层
- 前端统一优先读新字段

### 风险 2：Package Studio 可能把 Studio 复杂度抬高

应对：

- 对普通 Prompt Skill，默认走最小路径，不强迫用户理解 package internals
- Package Studio 主要服务导入类和复杂 Bundle 类场景

### 风险 3：Clinical Studio 如果和 Package Studio 混杂，会变得过重

应对：

- Clinical Studio 只处理临床方法对象
- Package 相关能力通过 source/package side panel 进入，不把 clinical authoring 页面变成文件管理器

### 风险 4：Workspace 如果只做入口不做结果整合，会再次沦为假能力

应对：

- Workspace 必须与 artifact、trace、rerun、export 打通
- 不能只加按钮不落实际页面

---

## 19. 最终结论

这次改造的本质，不是“再给现在的 Skill 系统补几个字段”，而是把平台正式升级为：

**一个通用 Skill 平台 + 一个医疗临床方法引擎。**

其中：

- 通用平台负责：
  - Skill 产品单位
  - Package 导入
  - Marketplace 分发
  - Runtime 路由
  - Studio 作者体验
  - Run / Chat / Workspace 启动面

- Clinical Method Engine 负责：
  - 医疗结构化方法
  - facts / signals / atomic checks / evidence runtime
  - 医疗结果对象生成与审计

这样的平台才能同时承载：

- 普通办公类 Skill
- Prompt 类 Skill
- GitHub 开源 Skill
- Bundle / Script Skill
- Deep Agent Skill
- Workflow Skill
- 医疗质控 / 分析 / 点评 / 监护 / 教育类 Skill

而不会继续陷入“明明想做通用平台，但抽象方式其实只适合医疗；明明支持很多 Skill，但内部对象模型只有一个 skill 表硬扛”的状态。

