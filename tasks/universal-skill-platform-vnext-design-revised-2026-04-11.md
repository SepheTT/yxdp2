# 通用 Skill 平台 vNext 修订版设计方案（2026-04-11）

## 1. 摘要

这份修订版不是推翻上一版，而是在上一版“大方向正确”的前提下，吸收本轮评审里最重要的结构性修正，把方案从“可讨论”推进到“可开工”。

本版明确坚持以下主线：

1. 平台仍然是一个 **通用 Skill 平台**，医疗只是一种领域引擎，而不是平台本体
2. 用户侧继续只看到 `Skill`，不引入新的顶层产品名词
3. 平台内部继续坚持 `Skill / Skill Package / Runtime Bundle / Workflow / Domain Engine` 分层
4. 继续按原方案 `Phase 1 -> Phase 5` 的顺序推进，不在错误对象模型上先做 Clinical Engine
5. Clinical Engine V2 继续是核心目标，但必须建立在正确的 canonical model、package pipeline 和 launch contract 之上

和上一版相比，本版新增并锁定了 8 个关键修正：

1. `skill_kind` 不再混入 `clinical`
2. canonical metadata 改为“混合版”，把临床专属语义下沉到 `domain_profile_json`
3. Clinical 真值流里的 signal 层拆成 `deterministic` 和 `hybrid`
4. hybrid signal / hybrid check 默认强制 `n=3` 采样投票
5. `evidence_policy` 变成正式 schema，而不是抽象概念
6. `clinical_method_bundle` 强制版本化
7. `Workspace` 和 `Job` 的产品边界形式化
8. 正式加入 `Phase 0`：手工 bundle 样板 + golden case seed 作为硬门槛

---

## 2. 当前代码现状与修订前提

### 2.1 当前代码已经有的骨架

结合当前主分支代码，平台已经具备这些正确但尚未统一化的基础：

1. `skills` 作为统一产品单位
2. `skill_versions` 作为版本化载体
3. `execution_profile`、`runtime_mode`、`pack_format`、`launch_contract` 的雏形
4. GitHub 导入、市场安装、compatibility scan、bundle_root_path
5. Prompt 编辑器、AI 对话创建、Workflow 编辑器、Chart/病历工作台
6. 统一运行页和 `job / chat / workspace` 三类启动面

关键承接文件包括：

- `backend/app/core/database_pg.py`
- `backend/app/services/skill_service.py`
- `backend/app/services/github_import_service.py`
- `backend/app/services/market_service.py`
- `backend/app/services/launch_contract_service.py`
- `backend/app/services/skill_run_router_service.py`
- `backend/app/api/v1/skill_studio.py`
- `backend/app/api/v1/chart_studio.py`
- `frontend/src/app/(admin)/skill-studio/page.tsx`
- `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowEditorPage.tsx`
- `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx`
- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- `frontend/src/app/my-skills/page.tsx`
- `frontend/src/app/(reviewer)/market/page.tsx`

### 2.2 本次修订后的判断

上一版里“平台先重构，再做 Clinical Engine”的顺序是正确的。  
修订点不在于否定这个顺序，而在于把顶层抽象再收紧，避免未来出现：

- 维度正交性被破坏
- clinical 语义污染通用层
- signal 层继续把 deterministic 和 hybrid 混用
- evidence_policy 成为作者自由发挥
- Workspace 和 Job 的边界靠产品讨论而不是架构约束

---

## 3. 目标与非目标

### 3.1 目标

1. 建立一个能同时承载通用 Skill 和临床 Skill 的统一对象模型
2. 统一 GitHub、URL、本地文件、ZIP、目录导入的 Package Pipeline
3. 建立正式的 `launch_contract`，不再以推断为主路径
4. 把医疗能力升级为 `Clinical Method Engine V2`
5. 让前后端同时围绕 canonical model 演进，避免“后端先有、前端没入口”的半成品能力
6. 用手工 bundle 样板和 golden case set 在开工前验证新 Clinical schema 的可表达性和可评估性

### 3.2 非目标

本期明确不做：

1. 不把前台产品词改成 Agent
2. 不立即删除 `execution_profile`、`skill_scope`、`capability_type` 等旧字段
3. 不要求所有历史医疗 Skill 一次性迁移到 Clinical Engine V2
4. 不在本期定义所有未来领域引擎的完整 metadata schema
5. 不在本期做完整的多租户市场生态设计

---

## 4. 已锁定决策

以下决策在本方案中视为已定稿：

1. 顶层产品单位继续叫 `Skill`
2. 管理端继续保留 `Skill Studio`
3. `Skill / Skill Package / Runtime Bundle / Workflow / Domain Engine` 五层分离保持不变
4. `job / chat / workspace` 继续作为唯一三种用户可见启动面
5. `skill_kind` 只表示技术形态，不包含 `clinical`
6. canonical metadata 采用“混合版”
7. Clinical signal 层明确拆为 deterministic / hybrid
8. hybrid signal / hybrid check 默认强制 `n=3`
9. `evidence_policy` 必须形式化
10. Phase 0 是硬门槛，不完成不进入 DDL 和平台主实现

---

## 5. 新的顶层对象模型

### 5.1 五层对象

#### 1. Skill

面向用户的唯一产品单位，负责：

- 名称、描述、可见性、权限
- 安装与发布
- 市场展示
- 运行入口

#### 2. Skill Package

面向系统的导入与安装包单位，负责：

- 来源
- 包格式
- 文件树
- manifest
- compatibility report

#### 3. Runtime Bundle

面向运行时的真源工件，负责：

- runtime adapter
- launch contract
- output object types
- workflow definition / method bundle / runtime config

#### 4. Workflow

组合多个 Skill 的编排定义。  
它在用户眼里仍然可以发布成一个 Skill，但内部必须独立建模。

#### 5. Domain Engine

Skill 运行时落到哪个领域引擎上执行。第一阶段只支持：

- `general`
- `clinical`

### 5.2 三个正交主轴

本版明确要求三个维度严格正交：

#### `skill_kind`

只描述技术形态：

- `prompt`
- `package`
- `workflow`

#### `domain_engine`

只描述领域：

- `general`
- `clinical`

#### `runtime_adapter`

只描述运行方式：

- `prompt`
- `tool_runtime`
- `deep_agent`
- `workflow`
- `clinical_case`
- `clinical_event`
- `consult`
- `research`
- `compliance`

示例：

- 一个脑卒中用药点评 Skill  
  = `skill_kind=package + domain_engine=clinical + runtime_adapter=clinical_case`

- 一个 Workflow 编排多个临床子 Skill  
  = `skill_kind=workflow + domain_engine=clinical + runtime_adapter=workflow`

这样不会再出现 “clinical 到底是种类还是领域” 的歧义。

---

## 6. Canonical Metadata 修订版

### 6.1 Tier 1：平台 canonical metadata

只有跨领域稳定的字段才能进入平台 canonical 层。

第一版固定为：

- `skill_kind`
- `domain_engine`
- `runtime_adapter`
- `launch_contract_json`
- `output_object_types_json`
- `capability_family`

其中 `capability_family` 的定位被明确收窄为：

- 用于结果皮肤选择
- 用于市场过滤
- 用于 Skill Studio 默认模板与标签

它不承载具体领域方法逻辑，不得代替 clinical-specific metadata。

第一版建议枚举：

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

### 6.2 Tier 2：领域特定 metadata

所有领域特定语义统一下沉到：

- `domain_profile_json`

#### 对 clinical domain 的第一版建议结构

```json
{
  "stage_scope": ["inpatient_daily", "discharge"],
  "specialty": "neurology",
  "target_condition": "acute_ischemic_stroke",
  "care_setting": "inpatient"
}
```

#### 对 general domain

可为空对象，或者以后由对应 domain schema 再扩展。

### 6.3 为什么要这样分层

这样做的好处是：

1. 避免 clinical 语义泄漏到通用平台层
2. 通用 Skill 不必填写无意义的 `stage_scope`
3. 新增 domain 时不需要继续改核心 `skills` 表 schema
4. clinical 和非 clinical 可以独立演进各自 metadata

---

## 7. 数据模型改造

### 7.1 `skills` 表

新增 canonical fields：

- `skill_kind`
- `domain_engine`
- `capability_family`
- `domain_profile_json`
- `default_launch_contract_json`

保留兼容字段：

- `execution_profile`
- `skill_scope`
- `capability_type`

策略：

- 新代码优先使用 canonical fields
- 旧字段只作为兼容映射与迁移桥梁

### 7.2 `skill_packages` 表

新增统一导入包表，字段建议：

- `package_id`
- `skill_id`
- `source_type`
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

### 7.3 `skill_versions` 表

新增：

- `package_id`
- `runtime_adapter`
- `runtime_bundle_json`
- `launch_contract_json`
- `output_object_types_json`
- `authoring_bundle_json`

保留：

- `runtime_mode`
- `pack_format`
- `bundle_root_path`
- `compiled_dsl_json`

---

## 8. 统一 Package Pipeline

所有导入方式统一进入：

1. `detect`
2. `normalize`
3. `scan`
4. `register`
5. `materialize`
6. `publish / install`

### 8.1 支持的包格式

- `prompt_md`
- `prompt_bundle`
- `script_bundle`
- `tool_runtime_bundle`
- `deep_agent_bundle`
- `workflow_bundle`
- `clinical_method_bundle`

### 8.2 统一 manifest

统一定义可选文件：

- `skill.pkg.json`

若不存在，则由系统根据：

- `SKILL.md`
- `scripts/`
- `references/`
- `workflow` 定义
- clinical authoring 文件

自动合成。

### 8.3 文件角色系统

统一支持：

- `entrypoint`
- `reference`
- `sample`
- `asset`
- `script`
- `workflow_def`
- `clinical_bundle`

这套角色同时服务于：

- Package Studio
- compatibility scan
- materialize 流程
- runtime adapter 选择

### 8.4 新增后端 API

- `POST /skills/import/upload`
- `POST /skills/import/github`
- `POST /skills/import/url`
- `GET /skill-packages/{package_id}`
- `GET /skill-packages/{package_id}/files`
- `POST /skill-packages/{package_id}/rescan`
- `POST /skill-packages/{package_id}/materialize`

---

## 9. Launch Contract 与运行面

### 9.1 Launch Contract 真源化

`launch_contract` 从推断结果升级为发布真源。

发布时必须显式保存：

- `launch_contract_json`

推断逻辑只用于：

- 历史 Skill fallback
- 草稿态默认值

### 9.2 三种用户可见启动面

继续保留：

- `job`
- `chat`
- `workspace`

### 9.3 Workspace vs Job 的正式边界

这是本版新增的正式规则。

#### `Job`

适合：

- 一次性结果生成
- 输出主要是 `finding / analysis_section / plan_item / education_item`
- 每次运行彼此独立
- 不依赖连续人工迭代编辑

#### `Workspace`

适合：

- 有主要 artifact 产出
- 产出需要人工反复修改
- 运行上下文需要连续保留
- 单次执行时长中到长

决策规则：

**只要一个 Skill 的主要结果是 artifact，且 artifact 需要人工迭代修改，就必须走 Workspace。**

示例：

- 病历质控报告 → `Job`
- 用药点评 → `Job`
- 监护计划草案，如果只生成一次性结构化计划 → `Job`
- 监护计划需要医生不断修改、保存、再运行 → `Workspace`
- Word/PPT/Excel 产物生成类 Skill → `Workspace`

---

## 10. 统一结果对象

正式定义结果对象多态，不再把所有东西都塞成 finding：

- `finding`
- `analysis_section`
- `plan_item`
- `education_item`
- `artifact`
- `consult_answer`
- `research_artifact`

前端必须围绕这些结果对象提供对应结果皮肤。

---

## 11. Clinical Method Engine V2

### 11.1 定位

Clinical Engine V2 是：

- `domain_engine=clinical`

之下的正式运行时，不再只是 chart-studio 的一个特殊约定。

### 11.2 新的真值流

修订后的 Clinical Runtime 真值流为：

1. `L0 raw_sections`
2. `L1 patient_facts`
3. `L2 event_graph`
4. `L3a deterministic_signals`
5. `L3b hybrid_signals`
6. `L4 claim_candidates`
7. `L5 verified_outputs`

### 11.3 为什么 signal 层必须拆开

deterministic 和 hybrid 的本质完全不同：

#### deterministic signal

- 通过规则、集合、时间线、字段计算稳定得出
- 100% 可复现
- 适合直接单元测试

示例：

- `is_ppi_prescribed`
- `dual_antiplatelet_duration_days`
- `bp_deferral_at_discharge`

#### hybrid signal

- 有确定性前提，但核心判断需要语义判读
- 必须承认其不是绝对真值
- 需要多次采样与一致性策略

示例：

- `gi_bleed_confirmed`
- `treatment_plan_documented`
- `symptom_severity_level`

如果两者都叫 derived_signal 而不区分，运行时实现一定会把 hybrid signal 当 deterministic 用，然后稳定性问题会重新出现。

### 11.4 `clinical_method_bundle` 正式结构

第一版至少包含：

- `bundle_version`
- `runtime_min_version`
- `facts_contract`
- `section_contract`
- `signal_defs`
- `atomic_checks`
- `analysis_frames`
- `plan_generators`
- `education_templates`
- `cross_check_rules`
- `evidence_policy`
- `sampling_config`
- `report_template`

#### 版本化要求

bundle 必须显式带：

```json
{
  "bundle_version": "clinical_method_v2.0.0",
  "runtime_min_version": "1.0.0"
}
```

原因：

- bundle schema 一定会演进
- 没有版本字段，未来 runtime 兼容性会失控

### 11.5 `signal_defs` 强制结构

```json
{
  "signal_defs": {
    "deterministic": [],
    "hybrid": []
  }
}
```

#### deterministic signal 定义

至少包含：

- `signal_id`
- `type`
- `computation`
- `inputs`

#### hybrid signal 定义

至少包含：

- `signal_id`
- `type`
- `prerequisites`
- `llm_judge_config`
- `confidence_bucket`

### 11.6 `sampling_config` 正式结构

这是本版新增的强制字段。

默认建议：

```json
{
  "sampling_config": {
    "hybrid_check_n_samples": 3,
    "agreement_policy": "majority",
    "confidence_bucket_thresholds": {
      "high": 1.0,
      "medium": 0.66,
      "low": 0.34
    },
    "on_disagreement": "escalate_to_insufficient"
  }
}
```

规则：

- 所有 hybrid signal 默认 `n=3`
- 所有 hybrid check 默认 `n=3`
- 只有显式标记为低风险且说明原因时，才能单次判读

### 11.7 `evidence_policy` 正式结构

本版要求 evidence policy 形式化，而不是概念化。

建议结构：

```json
{
  "evidence_policy": {
    "verification_rules": {
      "clinical_decision": {
        "required": ["kb_evidence", "case_evidence"],
        "min_kb_score": 0.7,
        "min_case_citations": 1
      },
      "chart_qc": {
        "required": ["case_evidence"],
        "kb_optional": true
      },
      "timing_compliance": {
        "required": ["kb_evidence", "case_evidence"],
        "kb_must_specify_time_window": true
      }
    },
    "conflict_resolution": {
      "strategy": "highest_severity_wins"
    },
    "fallback_when_insufficient": "insufficient"
  }
}
```

每个 atomic check 必须引用：

- `verification_rule_ref`

这样 L5 adjudication 才不会退回到 heuristic。

### 11.8 `atomic_checks` 最低要求

每个 atomic check 至少声明：

- `check_id`
- `check_type`
  - `hard`
  - `hybrid`
  - `judge`
- `preconditions`
- `required_facts`
- `required_signals`
- `decision_rule`
- `verification_rule_ref`
- `fallback_if_missing`

### 11.9 `reasoning_schema` 的新角色

`reasoning_schema` 降级为：

- authoring draft
- 编辑器 UX 输入层

运行时不再直接读取它。  
真正执行的是真正编译后的 `clinical_method_bundle`。

---

## 12. 前端信息架构

### 12.1 用户侧

继续保留统一入口：

- `My Skills`
- `Marketplace`
- `Run Center`
- `Chat`
- `Workspace`

不拆成“医疗系统”和“通用系统”两个产品。

### 12.2 管理侧

继续保留 `Skill Studio` 这个壳，但首页变成：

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

### 12.3 四个 Studio 工作区

#### Prompt Studio

负责：

- prompt template
- input schema
- model config
- basic launch contract

#### Package Studio

负责：

- file tree
- manifest
- file roles
- compatibility preview
- runtime suggestion
- materialize

#### Workflow Studio

负责：

- Skill 编排
- workflow definition
- workflow publish
- workflow trace preview

#### Clinical Studio

负责：

- facts contract
- signals
- atomic checks
- evidence policy
- sampling policy
- report design

并基于当前：

- `ChartSkillWorkbenchV2`
- `chart_studio.py`
- `facts_contract`
- `section_schema`
- `report_template`

逐步演进，而不是重写整套 UI。

---

## 13. 运行页与结果页

### 13.1 Unified Run Page

`UnifiedSkillRunPage` 不再主要按 `case/general` 区分，而要按：

- `launch_contract`
- `runtime_adapter`
- `output_object_types`

决定：

- 输入表单
- 文件上传区
- rule/kb/data selector
- 输出皮肤

### 13.2 结果皮肤

统一支持：

- evaluator → `finding list`
- analyzer → `analysis sections`
- planner → `plan items`
- educator → `education sheet`
- package/deep-agent → `artifact/workspace outputs`
- consult → `chat answer`
- workflow → `child outputs + workflow trace`

---

## 14. Phase 0：开工前硬门槛

### 14.1 手工 `clinical_method_bundle_v2` 样板

在写 DDL 之前，先手工写一份 bundle 样板。

建议目标：

- 脑卒中用药点评

最低要求：

- 3 个 deterministic signal
- 2 个 hybrid signal
- 5-8 个 atomic check
- 完整 `sampling_config`
- 完整 `evidence_policy`

目的：

1. 验证 bundle schema 是否真的能表达临床逻辑
2. 提前暴露 schema 缺字段问题
3. 给 Clinical Studio 和 runtime 实现提供真样板

### 14.2 Golden Case Seed

在 Phase 0 就开始准备：

- 3-5 份真实脑卒中病历
- 每份病历按 atomic check 给专家标注：
  - 期望判定
  - 关键依据

并逐步扩展成：

- 每个 domain engine 10-20 个 golden inputs 种子
- 每个 atomic check 3-5 个 golden assertion

### 14.3 为什么它是硬门槛

如果 bundle 样板都写不出来，说明 schema 设计仍然不成立；  
如果 golden seed 都没有，Phase 5 完成后也无法证明新引擎真的优于旧流程。

因此：

**Phase 0 不完成，不进入 Phase 1 的 DDL 和平台主实现。**

---

## 15. 分阶段实施

### Phase 0

- 手工 bundle 样板
- golden case seed
- canonical metadata 最终确认

### Phase 1：canonical model + package substrate

- 新增 `skill_packages`
- 扩展 `skills` / `skill_versions`
- 引入 canonical metadata
- GitHub / URL 导入先统一进入 package pipeline

### Phase 2：本地导入 + Package Studio

- 支持单文件 / ZIP / 目录导入
- 上线 Package Studio
- 打通 materialize 流程

### Phase 3：Skill Studio IA + Launch Contract

- archetype chooser
- source chooser
- Launch Contract 正式化
- Job / Chat / Workspace 的 Studio 配置入口

### Phase 4：运行层统一 + Workspace 落地

- skill run 路由切到 `domain_engine + runtime_adapter`
- Unified Run Page 升级
- Workspace 页面正式可用

### Phase 5：Clinical Engine V2

- 实现 `clinical_method_bundle`
- Clinical Studio 发布链切换到 bundle 真源
- 旧 chart-studio skill 走 compatibility adapter

### 并行轨

#### 并行轨 A：严格顺序

- Phase 0 -> 1 -> 2 -> 3 -> 4 -> 5

#### 并行轨 B：内容与测试

- golden case 标注
- clinical bundle schema 打磨
- deterministic signal 规则沉淀
- 旧医疗 skill 迁移设计

#### 并行轨 C：文档与决策

- RFC
- ADR
- Studio wireframe review
- 每阶段 retro

---

## 16. 测试与验收

### 16.1 导入测试

覆盖：

- md-only skill
- prompt bundle
- zip bundle
- directory bundle
- GitHub repo skill
- workflow bundle
- clinical bundle

### 16.2 发布与安装测试

覆盖：

- compatibility pass/fail
- runtime suggestion override
- launch contract validation
- listing publish/install/uninstall
- pinned version

### 16.3 运行测试

覆盖：

- prompt + job
- prompt + chat
- deep-agent + workspace
- workflow orchestration
- clinical_case
- clinical_event

### 16.4 Clinical 专项测试

覆盖：

- facts coverage
- event graph consistency
- deterministic signal unit tests
- hybrid signal n=3 投票回归
- atomic check verification_rule 约束
- evidence adjudication
- insufficient fallback

### 16.5 Golden Regression

目标：

- 每个 atomic check 至少 3-5 个 golden assertions
- Clinical 核心 check 至少 80% 有 golden 覆盖后，才算 Phase 5 可验收

### 16.6 前端 E2E

覆盖：

- Skill Studio archetype/source 选择
- Package Studio 导入与 materialize
- Launch Contract 配置
- Workspace 打开与 artifact 面板
- Clinical Studio bundle 发布
- 统一结果皮肤

---

## 17. 最终结论

这份修订版的核心结论是：

平台的大方向没有变，顺序也没有变，真正需要修的是抽象纯度和运行时形式化程度。

最终要落成的是：

**一个通用 Skill 平台 + 一个以 Clinical Method Bundle 为运行真源的临床引擎。**

其中最关键的四个技术结论必须坚持：

1. `Skill / Skill Package / Runtime Bundle` 三分必须坚持
2. `clinical` 必须从 `skill_kind` 中剥离出来
3. `reasoning_schema` 必须降级为 authoring draft，运行真源必须是 `clinical_method_bundle`
4. hybrid signal / hybrid check 必须默认走 `n=3` 采样投票

如果这四点成立，再加上：

- mixed canonical metadata
- formalized evidence_policy
- bundle versioning
- Phase 0 手工样板与 golden seed

那么这个方案就是一份可以进入实现的正式设计，而不是停留在概念层的路线图。

