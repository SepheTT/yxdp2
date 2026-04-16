# 通用 Skill 平台 vNext 修订版 V2 设计方案（2026-04-11）

## 1. 摘要

这份 V2 方案是在上一版修订稿的基础上，继续吸收第二轮评审意见后的完整版本。

结论先行：

1. 平台的大方向不变，仍然是 **通用 Skill 平台 + Clinical Method Engine V2**
2. 上一版已经解决了大多数顶层抽象问题，可以进入 Phase 0
3. 但在进入 Phase 1 的 DDL 和平台主实现前，必须补齐 3 个结构性空白：
   - `L2 event_graph` 的 schema 与构建规则
   - `facts_contract` 失败时的 gating 行为
   - 除 `clinical_method_bundle` 外其余 6 种 `pack_format` 的最小 schema
4. 另外补入 3 个重要修订：
   - `capability_family` 改成开放注册表，不做硬编码枚举
   - trace / observability 变成 **运行记录级结构**，不是 metadata 字段
   - `clinical_event` 明确标注为 `Phase 5+`，不纳入第一批 Clinical Engine 交付范围

本版的设计目标是让这套方案从“方向正确、结构清晰”进一步收敛成“可以启动 Phase 0，并且在 Phase 0 结束时可以决定是否进入 Phase 1”。

---

## 2. 当前判断与已锁定方向

### 2.1 继续保留的核心判断

以下判断继续保持不变：

1. `Skill / Skill Package / Runtime Bundle / Workflow / Domain Engine` 五层分离是正确方向
2. `skill_kind`、`domain_engine`、`runtime_adapter` 必须保持正交
3. `launch_contract` 必须从推断结果升级为发布契约
4. `reasoning_schema` 必须降级为 authoring draft，运行时真源必须是 `clinical_method_bundle`
5. Clinical Runtime 必须采用显式真值流，而不是让 LLM 从原文直接产 finding

### 2.2 已锁定决策

以下决策视为已定稿：

1. 顶层产品词继续使用 `Skill`
2. 管理端继续保留 `Skill Studio`
3. 用户侧继续保留 `job / chat / workspace` 三种运行面
4. `skill_kind` 只表示技术形态，不包含 `clinical`
5. canonical metadata 采用 Tier 1 / Tier 2 的混合结构
6. Clinical signal 层显式拆成 `L3a deterministic` 与 `L3b hybrid`
7. hybrid signal / hybrid check 默认强制 `n=3`
8. `evidence_policy` 必须是正式 schema
9. `clinical_method_bundle` 必须版本化
10. `Phase 0` 是硬门槛，不完成不进入 Phase 1

---

## 3. 顶层架构

## 3.1 五层对象模型

### 1. Skill

用户可见的唯一产品单位，负责：

- 名称、描述、可见性、权限
- 市场展示
- 安装与发布
- 运行入口

### 2. Skill Package

导入与安装包单位，负责：

- 来源
- 包格式
- 文件树
- manifest
- compatibility report

### 3. Runtime Bundle

运行时真源工件，负责：

- runtime adapter
- launch contract
- output object types
- 具体 runtime config
- workflow definition / clinical method bundle / prompt runtime bundle

### 4. Workflow

多个 Skill 的组合编排定义。它可以被发布成一个 Skill，但在内部必须单独建模。

### 5. Domain Engine

Skill 实际落到哪个领域引擎执行。第一阶段只支持：

- `general`
- `clinical`

## 3.2 三个正交主轴

### `skill_kind`

只表示技术形态：

- `prompt`
- `package`
- `workflow`

### `domain_engine`

只表示领域：

- `general`
- `clinical`

### `runtime_adapter`

只表示运行方式：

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

- 脑卒中用药点评 Skill  
  = `skill_kind=package + domain_engine=clinical + runtime_adapter=clinical_case`

- 编排多个临床子 Skill 的 workflow  
  = `skill_kind=workflow + domain_engine=clinical + runtime_adapter=workflow`

---

## 4. Canonical Metadata

## 4.1 Tier 1：平台 canonical metadata

只有跨领域稳定的元数据进入平台 canonical 层：

- `skill_kind`
- `domain_engine`
- `runtime_adapter`
- `launch_contract_json`
- `output_object_types_json`
- `capability_family`

### `capability_family` 的修订

这一版不再把它设计成严格硬枚举，而改为：

- 平台维护一份 **默认注册表**
- Skill 必须填写值，但允许扩展新值
- 新值必须通过 lint / registry 校验后才能发布

默认建议值可以从以下集合起步：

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

但它不是数据库硬约束 enum，而是受控扩展字符串。

### 为什么这样做

因为未来通用领域一定会出现：

- `translate`
- `summarize`
- `code_review`
- `document_transform`

如果现在就把 `capability_family` 写死成不可扩展枚举，后续一定会返工。

## 4.2 Tier 2：领域特定 metadata

所有领域特定语义统一放入：

- `domain_profile_json`

### Clinical Domain 的第一版建议

```json
{
  "stage_scope": ["inpatient_daily", "discharge"],
  "specialty": "neurology",
  "target_condition": "acute_ischemic_stroke",
  "care_setting": "inpatient"
}
```

### General Domain

可为空对象，或由未来其他领域 schema 自行定义。

---

## 5. 数据模型改造

### 5.1 `skills` 表

新增：

- `skill_kind`
- `domain_engine`
- `capability_family`
- `domain_profile_json`
- `default_launch_contract_json`

保留兼容字段：

- `execution_profile`
- `skill_scope`
- `capability_type`

### 5.2 `skill_packages` 表

新增统一导入包表，建议字段：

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

### 5.3 `skill_versions` 表

新增：

- `package_id`
- `runtime_adapter`
- `runtime_bundle_json`
- `launch_contract_json`
- `output_object_types_json`
- `authoring_bundle_json`

保留兼容字段：

- `runtime_mode`
- `pack_format`
- `bundle_root_path`
- `compiled_dsl_json`

### 5.4 运行记录表的 trace 扩展

trace 不属于 metadata，而属于运行记录。

因此不在 `skills` 或 `skill_versions` 上新增 `trace_json`，而是在运行记录层扩展统一 trace 结构：

- `skill_runs.trace_json`
- `general_runs.trace_json`
- `review_runs.trace_json`

如果现有表已有：

- `workflow_trace_json`
- `agent_trace_json`
- `retrieval_trace_json`

则在 Phase 1 规划兼容映射，逐步统一到一套结构化 trace schema。

---

## 6. 统一 Package Pipeline

所有导入方式统一进入：

1. `detect`
2. `normalize`
3. `scan`
4. `register`
5. `materialize`
6. `publish / install`

## 6.1 支持的 `pack_format`

- `prompt_md`
- `prompt_bundle`
- `script_bundle`
- `tool_runtime_bundle`
- `deep_agent_bundle`
- `workflow_bundle`
- `clinical_method_bundle`

## 6.2 `skill.pkg.json`

统一定义可选 manifest：

- `skill.pkg.json`

若缺失，则由平台根据：

- `SKILL.md`
- `scripts/`
- `references/`
- workflow 定义
- clinical bundle 文件

自动合成。

## 6.3 七种格式的最小 schema

这部分是本版新增，用来补齐 Package Pipeline 落地前的结构空白。

### 1. `prompt_md`

- 必填文件：
  - `SKILL.md`
- 可选文件：
  - `references/`
  - `assets/`
- manifest 顶层字段：
  - `pack_format`
  - `entry`
  - `launch_contract`
  - `variables`（可选）

### 2. `prompt_bundle`

- 必填文件：
  - `SKILL.md`
  - `skill.pkg.json`
- 可选文件：
  - `prompts/`
  - `references/`
  - `assets/`
- manifest 顶层字段：
  - `pack_format`
  - `entry`
  - `prompt_refs`
  - `variables`
  - `launch_contract`

### 3. `script_bundle`

- 必填文件：
  - `skill.pkg.json`
  - `scripts/entry.py` 或等价 entry script
- 可选文件：
  - `requirements.txt`
  - `assets/`
  - `references/`
- manifest 顶层字段：
  - `pack_format`
  - `entry_script`
  - `runtime_requirements`
  - `launch_contract`

### 4. `tool_runtime_bundle`

- 必填文件：
  - `skill.pkg.json`
  - `tools/` 或 `scripts/`
- 可选文件：
  - `references/`
  - `assets/`
  - `tool_specs/`
- manifest 顶层字段：
  - `pack_format`
  - `entry`
  - `tool_specs`
  - `runtime_requirements`
  - `launch_contract`

### 5. `deep_agent_bundle`

- 必填文件：
  - `skill.pkg.json`
  - `scripts/` 或 agent entry
- 可选文件：
  - `references/`
  - `assets/`
  - sandbox config
- manifest 顶层字段：
  - `pack_format`
  - `entry`
  - `agent_policy`
  - `sandbox_requirements`
  - `launch_contract`

### 6. `workflow_bundle`

- 必填文件：
  - `skill.pkg.json`
  - workflow definition 文件
- 可选文件：
  - `templates/`
  - `assets/`
- manifest 顶层字段：
  - `pack_format`
  - `workflow_definition_ref`
  - `launch_contract`
  - `input_contract`

### 7. `clinical_method_bundle`

- 必填文件：
  - `skill.pkg.json`
  - clinical bundle 主文件
- 可选文件：
  - `references/`
  - `templates/`
  - `samples/`
- manifest 顶层字段：
  - `pack_format`
  - `bundle_version`
  - `runtime_min_version`
  - `entry`
  - `launch_contract`

### Phase 0 要求

Phase 0 结束时，这 7 种格式都必须至少有一份 **手工可识别样本**，以证明 detect 步骤有客观依据。

---

## 7. Launch Contract 与运行面

### 7.1 正式化原则

`launch_contract_json` 从推断结果升级为发布契约。

发布时必须显式存在。  
推断逻辑仅用于：

- 历史 Skill fallback
- 草稿默认值

### 7.2 用户侧三种运行面

- `job`
- `chat`
- `workspace`

### 7.3 `Workspace` vs `Job` 的裁决规则

#### Job

适合：

- 一次性结果生成
- 主要输出为：
  - `finding`
  - `analysis_section`
  - `plan_item`
  - `education_item`
- 运行之间彼此独立

#### Workspace

适合：

- 主要输出为 `artifact`
- artifact 需要人工迭代修改
- 需要保留连续会话上下文
- 运行时长中-长

**决策规则：**

只要 Skill 的主要输出是 artifact，且 artifact 预期需要人工二次修改或持续编辑，就必须走 `workspace`。

---

## 8. Clinical Method Engine V2

## 8.1 真值流

Clinical Runtime 的正式真值流定义为：

1. `L0 raw_sections`
2. `L1 patient_facts`
3. `L2 event_graph`
4. `L3a deterministic_signals`
5. `L3b hybrid_signals`
6. `L4 claim_candidates`
7. `L5 verified_outputs`

## 8.2 L2 `event_graph` 正式补充

这是本版新增的核心内容。

### 为什么必须在 Phase 0 定义

很多 deterministic signal 实际上依赖的是**时序状态查询**，不是扁平 facts 查询。

例如：

- `dual_antiplatelet_duration_days`
- `bp_deferral_at_discharge`
- `is_ppi_prescribed`

这些都要求：

- 识别事件起止
- 识别事件中断
- 识别事件原因
- 按 episode 查询连续状态

这正是 `event_graph` 的职责。

### 事件 schema 草稿

```json
{
  "event_id": "evt_001",
  "event_type": "medication_start",
  "timestamp": "2024-11-17T00:00:00Z",
  "timestamp_confidence": "exact",
  "subject": {
    "medication_id": "med_aspirin"
  },
  "relations": {
    "caused_by": ["evt_000"],
    "interrupted_by": ["evt_020"],
    "part_of": ["episode_001"]
  },
  "source_citations": [
    {
      "section": "病程记录",
      "page": 3,
      "quote": "..."
    }
  ],
  "source_llm_confidence": "high"
}
```

### 事件类型第一版

- `medication_start`
- `medication_stop`
- `medication_change`
- `adverse_event`
- `lab_result`
- `procedure`
- `diagnosis`
- `discharge`

### 关系类型第一版

- `caused_by`
- `interrupted_by`
- `part_of`
- `follows`
- `associated_with`

### 构建规则

`event_graph` 从以下输入构建：

- `patient_facts`
- `medication_timeline`
- `adverse_events`
- `lab summaries`
- `discharge plans`

Phase 0 必须输出一份“从 facts 构建 event_graph”的手工算法说明，至少解释：

1. medication start/stop 如何判定
2. 连续用药 episode 如何识别
3. adverse event 如何挂到 episode 上
4. discharge 事件如何作为 timeline 终点

### `event_graph` 与 signal 的交互

- `L3a deterministic signals` 可以读取 `event_graph` 做时序查询
- `L3b hybrid signals` 可以把 `event_graph` 作为前提上下文
- 一个 signal 不能直接跳过 L2 去依赖原始 sections 进行复杂时序判断

## 8.3 `signal_defs`

强制分为：

```json
{
  "signal_defs": {
    "deterministic": [],
    "hybrid": []
  }
}
```

### deterministic signal

至少声明：

- `signal_id`
- `type`
- `inputs`
- `computation`

### hybrid signal

至少声明：

- `signal_id`
- `type`
- `prerequisites`
- `llm_judge_config`
- `confidence_bucket`

## 8.4 `sampling_config`

这是 bundle 必填字段。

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

- hybrid signal 默认 `n=3`
- hybrid check 默认 `n=3`
- 只有显式低风险豁免项才能降为单次判读

## 8.5 `facts_contract` 的双重角色

这一版明确把 `facts_contract` 分成两个层面：

### 1. 静态 schema 校验

发生在：

- authoring / publish 阶段

检查：

- 结构是否完整
- required fields 是否声明
- conditional requirements 是否合法

### 2. 运行时 coverage / gating

发生在：

- runtime 的 L1 后、L2 前或 L2 后

检查：

- 事实覆盖率是否满足 bundle 要求
- 关键事实缺失时如何处理

### `facts_contract` 结构补充

```json
{
  "facts_contract": {
    "required_fields": [
      {
        "path": "medications[].name",
        "coverage": "100%",
        "on_missing": "block_skill"
      },
      {
        "path": "medications[].dose",
        "coverage": "80%",
        "on_missing": "mark_affected_checks_insufficient"
      },
      {
        "path": "medication_timeline",
        "min_entries": 5,
        "on_missing": "degrade_to_manual_review"
      }
    ],
    "conditional_requirements": [
      {
        "when": "has_any_adverse_event_of_type(gi_bleed)",
        "require": ["medication_timeline_daily_granularity"]
      }
    ],
    "on_validation_fail": "report_then_skip_affected_checks"
  }
}
```

### 三档 runtime fallback

#### `block_skill`

- 关键基础事实缺失
- 整个 Skill 中断

#### `mark_affected_checks_insufficient`

- 仅影响部分 signal/check
- 只把受影响的 checks 标为 `insufficient`

#### `degrade_to_manual_review`

- 不完全阻断
- 标记结果不可靠，并要求人工复核

### 与 `fallback_if_missing` 的关系

- `facts_contract` 负责全局 coverage gating
- `fallback_if_missing` 负责单个 atomic check 的局部缺失策略

规则：

- 全局 gating 先执行
- 单 check fallback 后执行

## 8.6 `evidence_policy`

这一版继续保持正式 schema：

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

## 8.7 `clinical_method_bundle` 正式结构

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

## 8.8 `clinical_event` 的状态

本版明确：

- `clinical_event` 先只保留为 runtime adapter 名称
- 不属于 Phase 5 的第一批交付
- 其具体输入格式、触发方式、执行流在 `Phase 5+` 再定义

避免读者误解为它和 `clinical_case` 同时交付。

---

## 9. Frontend IA 与结果面

### 9.1 Skill Studio

继续保留 `Skill Studio` 壳，但首页改为两步入口：

1. 选择 archetype
   - `Prompt Skill`
   - `Package Skill`
   - `Workflow Skill`
   - `Clinical Method Skill`
2. 选择来源
   - 空白创建
   - GitHub 导入
   - URL 导入
   - 本地上传
   - 模板创建

### 9.2 四个工作区

- `Prompt Studio`
- `Package Studio`
- `Workflow Studio`
- `Clinical Studio`

### 9.3 Clinical Studio 的新增 UX 约束

这是对评审中 `check_type` UX 建议的采纳。

#### 新建 check 的默认值

- 默认 `check_type=hard`

#### 选择 `hybrid` 时

必须说明原因，例如：

- 规则无法表达
- 事实语义不清
- 需要临床判读

#### 选择 `judge` 时

必须显示警告：

- 稳定性上限更低
- 会依赖 confidence bucket 托底

这部分不是 Phase 0 阻塞项，但必须写入 Phase 5 的 Clinical Studio 实现要求。

### 9.4 统一结果皮肤

按结果对象渲染：

- `finding`
- `analysis_section`
- `plan_item`
- `education_item`
- `artifact`
- `consult_answer`
- `research_artifact`

---

## 10. Trace / Observability

这是本版新增章节。

### 10.1 为什么必须定义

六层真值流意味着一次运行会产生：

- L0 raw_sections 选择记录
- L1 patient_facts 抽取记录
- L2 event_graph 构建记录
- L3a deterministic_signals 规则执行记录
- L3b hybrid_signals 采样、投票、confidence 记录
- L4 claim_candidates 生成与 evidence binding 记录
- L5 verified_outputs adjudication 记录

如果没有统一 trace 格式，后续调试、审计和评估都会很困难。

### 10.2 Trace 的归属

trace 是 **运行记录级** 数据，不属于 Skill metadata。

### 10.3 第一版 trace schema 方向

```json
{
  "trace_version": "1.0",
  "steps": [
    {
      "layer": "L3b",
      "node": "hybrid_signal_vote",
      "subject_id": "gi_bleed_confirmed",
      "status": "success",
      "inputs_ref": ["evt_001", "fact_003"],
      "sampling": {
        "n": 3,
        "votes": ["yes", "yes", "no"],
        "agreement": "majority",
        "confidence": "medium"
      }
    }
  ]
}
```

### 10.4 实施位置

- Phase 1 预留 run-level trace 结构
- Phase 4 正式实现统一 trace / observability

---

## 11. Phase 0 扩展版

上一版的 Phase 0 只有两项，本版扩展为五项。

## 11.1 手工 `clinical_method_bundle` 样板

目标病种：

- 脑卒中用药点评

最低要求：

- 5-8 个 atomic checks
- 3 个 deterministic signals
- 2 个 hybrid signals
- 完整 `sampling_config`
- 完整 `evidence_policy`

## 11.2 手工 `event_graph` 样板

基于真实脑卒中病历，至少手工构建：

- 1-2 份 `event_graph.json`

要求覆盖：

- medication start / stop
- adverse event
- discharge
- 至少一个 episode 级时序关系

目的是验证：

- `event_graph` schema 是否真的能支撑 signal 计算

## 11.3 Golden Case Seed

至少 3-5 份真实病历，要求专家标注：

- 每个 atomic check 的期望判定
- 关键病例依据

## 11.4 Pack Format Schema 草稿

7 种 `pack_format` 都要有：

- 最小必填结构
- 手工样本

否则 detect / normalize 无法进入 Phase 1。

## 11.5 `facts_contract` gating 规则

必须写成正式 schema，并明确：

- block_skill
- mark_affected_checks_insufficient
- degrade_to_manual_review

三档策略及其触发条件。

## 11.6 Phase 0 的最终验收物

Phase 0 结束时必须产出一份 **虚拟运行记录**。

内容包括：

1. 手写 `patient_facts`
2. 手写 `event_graph`
3. 手写 deterministic signal 结果
4. 手写 hybrid signal 的 3 次模拟判读
5. 手写 claim candidates
6. 手写 adjudicated verified outputs

并与 golden answer 对照。

只有这份虚拟运行记录能够对上 golden answer，才允许进入 Phase 1。

### Phase 0 预估时长

- 从上一版的 `1-2 周`
- 调整为 `2-4 周`

---

## 12. Phase 1 - Phase 5

### Phase 1：canonical model + package substrate

- 新增 `skill_packages`
- 扩展 `skills / skill_versions`
- 引入 canonical metadata
- GitHub / URL 导入统一进入 package pipeline
- 预留 run-level trace 结构

### Phase 2：本地导入 + Package Studio

- 支持单文件 / ZIP / 目录导入
- Package Studio 上线
- materialize 流程打通

### Phase 3：Skill Studio IA + Launch Contract

- archetype chooser
- source chooser
- Launch Contract 正式化
- Job / Chat / Workspace 的 Studio 配置入口

### Phase 4：运行层统一 + Workspace + Trace

- 按 `domain_engine + runtime_adapter` 路由运行
- Unified Run Page 升级
- Workspace 页面正式可用
- 统一 trace / observability 正式落地

### Phase 5：Clinical Engine V2（第一批）

- `clinical_method_bundle` 执行器
- Clinical Studio 发布链切换到 bundle 真源
- 旧 chart-studio skill 走 compatibility adapter
- 第一批只覆盖 `clinical_case`

### Phase 5+

- `clinical_event` 的具体执行流
- 事件触发型 clinical runtime

---

## 13. 测试与验收

### 13.1 导入测试

覆盖：

- 单 md
- prompt bundle
- zip bundle
- directory bundle
- GitHub repo skill
- workflow bundle
- clinical bundle

### 13.2 发布与安装测试

覆盖：

- compatibility pass/fail
- runtime suggestion override
- launch contract validation
- listing publish/install/uninstall
- pinned version

### 13.3 运行测试

覆盖：

- prompt + job
- prompt + chat
- deep-agent + workspace
- workflow orchestration
- clinical_case

### 13.4 Clinical 专项

覆盖：

- facts coverage
- event_graph consistency
- deterministic signal 单元测试
- hybrid signal n=3 投票回归
- atomic check verification_rule gating
- evidence adjudication

### 13.5 Golden Regression

要求：

- 每个核心 atomic check 至少 3-5 个 golden assertions
- Clinical 第一批交付前至少 80% 的核心 checks 有 golden 覆盖

---

## 14. 最终结论

V2 方案的最终结论是：

1. 当前方向是对的，完全值得继续推进
2. 上一轮 8 个结构性修正已经把方案从“容易返工”拉到了“架构正确”
3. 本轮新增的 3 个结构性空白，必须前置到 Phase 0 解决
4. 只有在 Phase 0 用手工 bundle 样板、event_graph 样板、golden case seed、facts gating 和 pack format schema 草稿验证通过后，才应该进入 Phase 1

这意味着平台下一步最重要的事情，不是立刻写 DDL，也不是立刻做运行时实现，而是先证明：

**这套 schema 真的能表达一条真实脑卒中用药点评 Skill 的运行逻辑。**

如果能表达，并且虚拟运行记录能对上 golden answer，那么这套方案就不是“抽象很好看”，而是真正具备进入工程实现阶段的资格。

