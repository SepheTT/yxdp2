# Low-Code Clinical Skill Builder v1 方案 rev2

## 0. 文档定位

本文档是 Artifact-First V0 之后的下一阶段方案。rev2 已吸收 `tasks/skill-builder-archetype-redesign-discussion-2026-05-06.md` 的核心判断，但没有盲从其中所有绝对表述。

核心变化：

- 原方案主线：`Node Registry + 模板模式 + 自由工作流`
- rev2 主线：`Workflow Archetype + AI Draft + Domain Editor`

一句话：

```text
研发交付稳定的 archetype 类型骨架，
AI 根据文档 / 描述 / chat 历史起草具体内容，
医生在领域专用编辑器里修改确认，
最终仍保存为现有 skill 并走现有 runtime。
```

本文档不是要做一个医疗版 Coze / Dify。它的目标是：

```text
让创建 skill 像低代码一样简单，
但不要把稳定性压力交给医生写 prompt，
也不要丢掉现有医疗 runtime。
```

相关文档：

- `tasks/artifact-first-clinical-method-v0-execution-2026-05-05.md`：V0 runtime 执行记录。
- `tasks/artifact-first-clinical-method-fast-plan-2026-05-05.md`：早期 artifact-first 完整蓝图，保留为背景。
- `tasks/low-code-clinical-skill-builder-discussion-summary-2026-05-06.md`：为什么从 artifact-first 走到低代码 Skill Builder。
- `tasks/skill-builder-archetype-redesign-discussion-2026-05-06.md`：为什么从 Node Registry 再改到 Archetype。

## 1. 先回答本轮讨论中的关键问题

### 1.1 新方案是否依赖旧 V1 / V1.5 / V2 / V3？

不强依赖。

rev2 直接基于 V0 已完成的 runtime 能力：

- `from-blueprint` 创建 published dev skill
- `skill_versions.authoring_bundle_json`
- `skill_versions.output_object_types_json=["review_artifact"]`
- `generate_artifact_from_blueprint`
- `platform_document_outputs`
- `review_artifact` 落库 / PATCH / confirm / export
- `/skill-runs/{runId}` artifact 展示

旧计划中这些不需要先做：

- free-form `NL → blueprint`
- `artifact_template` 表整合
- 审查型 skill artifact 化
- 浏览器 in-place 编辑器
- 多 `generation_strategy`
- 高保真 Word / PDF

但 rev2 会重排旧计划内容：

```text
旧 V1：NL → blueprint
  → 改成：AI Draft for archetype，且必须医生编辑确认

旧 V1.5：在线编辑器
  → 改成：各 archetype 的 Domain Editor，按 archetype 分批做

旧 V2：模板库 / 审查型兼容
  → 改成：artifact_template / 审查型 artifact 化后置

旧 V3：generation_strategy
  → 改成：archetype compiler 逐个落地，不先做通用 strategy 系统
```

### 1.2 这是不是 Coze / Dify？

不是。

Coze / Dify 的常见模式是：

```text
用户拖节点
→ 每个节点写 prompt
→ 连线
→ 执行
```

这个模式的问题是：

- 每个节点都可能成为不稳定 prompt。
- 用户要负责 prompt 稳定性。
- 节点输入输出 schema 通常松散。
- 很难自然继承医疗 facts / retrieval / artifact / skill_version / audit。

rev2 采用的是：

```text
Coze-like creation experience
+ workflow archetype
+ AI draft
+ domain editor
+ existing skill runtime
```

也就是：

- 用户体验要简单。
- 但用户默认不拖任意节点。
- 用户默认不写自由 prompt。
- 用户选择 archetype 或模板。
- AI 只负责起草。
- 医生必须在领域编辑器确认。
- 运行时仍走现有 skill runtime。

### 1.2.1 本轮 review 后的硬边界

rev2 初稿里的 archetype schema 示例只是方向草图，不能作为开发接口。进入产品开发前必须先补一段 **Phase 0: Archetype Schema 验证**，否则会出现两个硬伤：

1. schema 表达不了真实临床场景，例如 PPI 的复合条件、每日再评估、first choice / alternative 动作排序，集采评分的条件评分规则，用药重整的药物等效匹配，PICU 监护的触发与状态转移。
2. 没有回答混合形态怎么处理，例如用药综合评价管理同时包含决策树、评分、多轴线和闭环。

因此本文后续 schema 示例仍然只是 Phase 0 的输入材料；真正可执行接口以 Phase 0 输出的 schema contract 为准。

### 1.3 为什么不继续做 Node Registry？

原先的 Node Registry 想解决“模板之外的灵活性”，方向没错，但产品形态偏向通用节点积木，风险是：

- 太像医疗版 Coze。
- 节点越扩越多。
- 用户需要理解节点输入输出。
- 前端容易演变成复杂画布。
- 医生仍然不知道该怎么从空白开始搭一个可靠流程。

真实医疗场景更像这些类型：

- 决策树
- 加权评分
- 药单 diff
- 多轴线分析
- 时间循环 / 闭环监护
- 线性 artifact 报告

因此 rev2 不以“节点”为产品主抽象，而以“archetype”为主抽象。

但本文不接受“Node Registry 永远不做”的绝对说法。更准确的边界是：

```text
V1 产品层不做通用节点注册表 / 节点画布。
底层 runtime 可以保留受控能力注册，用于 compiler 复用。
```

换句话说：

- 医生看见的是 archetype / domain editor。
- 工程内部可以有 handler registry / compiler registry。
- 不把内部能力注册表产品化成 Coze 式自由节点库。

### 1.4 如果模板没有覆盖，用户怎么办？

三种入口共存：

```text
入口 A：模板参数化
入口 B：chat → 固化
入口 C：Archetype + AI Draft
```

使用方式：

```text
已知产物形态扩展
  → 模板参数化

简单自创产物，用户还没想清楚结构
  → chat → 固化

复杂临床流程，涉及决策树 / 评分 / diff / 多轴线 / 闭环
  → Archetype + AI Draft
```

### 1.5 每家医院规则不一样，会不会又要研发改代码？

不应该。

研发 hardcode 的不是具体规则，而是类型骨架：

```text
研发交付：
  decision_tree / weighted_scoring / diff_engine 等 archetype
  每种 archetype 的 schema
  每种 archetype 的 Domain Editor
  每种 archetype 的 compiler

AI 起草：
  从指南 / SOP / 自然语言描述中提取规则草稿

医生编辑：
  在领域编辑器里改本院规则、阈值、权重、分支
```

医院差异应落在 archetype 配置里，而不是落在新代码里。

## 2. 总体架构

### 2.1 三层结构

```text
Builder UI（三种入口）
  ├─ 模板参数化
  ├─ chat → 固化
  └─ Archetype + AI Draft
        ↓
Workflow Archetype 体系
  ├─ schema
  ├─ AI draft prompt
  ├─ Domain Editor
  └─ Runtime Compiler
        ↓
Existing Skill Runtime
  ├─ skill_versions
  ├─ review_run
  ├─ case_skill_run
  └─ review_artifact
```

### 2.2 V0 资产全部保留

V0 已有能力不推翻：

- `from-blueprint` API：继续作为 `linear_artifact` 的简化入口或内部 helper。
- hardcoded blueprint registry：迁入 `linear_artifact` archetype 的 template registry。
- `generate_artifact_from_blueprint`：演进为 `linear_artifact` compiler 的 runtime handler。
- `review_artifact` API：所有 archetype 共用。
- `/skill-runs/{runId}` 结果页：所有 archetype 产物共用。
- `output_object_types_json=["review_artifact"]`：产物型 skill 继续沿用。

### 2.3 数据仍落现有字段

V1 不强制新增表。

`skill_versions.authoring_bundle_json` 存：

```json
{
  "builder_version": "archetype_v1",
  "archetype": "decision_tree",
  "archetype_version": 1,
  "archetype_config": {},
  "artifact_blueprint": {},
  "input_asset_roles": [],
  "renderer_hint": {},
  "ai_draft_meta": {
    "draft_source": "pdf|text|chat|template",
    "drafted_at": "...",
    "draft_model": "...",
    "doctor_confirmed_at": null
  }
}
```

`skill_versions.output_object_types_json`：

```json
["review_artifact"]
```

`review_artifact.content_json` 继续使用 V0 结构：

```json
{
  "_meta": {},
  "_warnings": [],
  "sections": []
}
```

### 2.4 AI Draft 必须经医生确认

AI Draft 不能直接发布。

最小状态：

```text
draft_generated
→ doctor_edited
→ validator_passed
→ doctor_confirmed
→ skill_created
```

如果 validator 失败，状态回到 `doctor_edited`，并展示结构化错误；不得进入 `doctor_confirmed`。也就是说，validator 是医生确认前的门，不是创建 skill 后的补救。

V1 开发环境可以让 admin 代表医生确认，但产品语义上必须保留“AI 起草不是最终规则”的边界。

### 2.5 医生确认不能只停留在 admin 自演示

开发环境里 admin 可以代替医生操作权限，但 V1 的产品命题是“医生能在 Domain Editor 里兜底 AI Draft”。因此每个进入 Phase 3+ 的复杂 archetype，至少要安排一次真实医生 / 药师用户完成：

```text
AI 起草
→ Domain Editor 修改
→ validator 通过
→ 创建 skill
→ 跑一个样例
```

如果只有研发或 admin 自己演示，则只能算工程 demo，不能算该 archetype 的产品验证。

Phase 2 `chat → 固化` 也必须纳入真实用户验证。Phase 2 验收至少包含 1 名真实医生 / 药师走完：

```text
chat 多轮调整
→ 固化触发
→ 预览编辑
→ 创建 skill
→ 跑新病例
```

否则无法验证医生实际会调几轮、何时愿意保存、固化预览页是否看得懂。

## 3. Workflow Archetype 体系

### 3.1 Archetype 定义

每个 archetype 是一个稳定类型骨架，包含：

1. `schema`：配置数据结构。
2. `domain_editor`：领域专用编辑器。
3. `ai_draft_prompt`：从 PDF / 文本 / chat 起草配置。
4. `validator`：强校验。
5. `compiler`：编译为 runtime 执行逻辑。
6. `artifact_renderer_hint`：输出产物的展示建议。

### 3.1.1 Archetype 版本升级策略

`archetype_version` 一旦被 published skill 使用，不再原地改语义。

规则：

- schema 破坏性变化必须新增 `archetype_version`，例如 `decision_tree@2`。
- 已发布 skill 永远绑定创建时的 `archetype` + `archetype_version`。
- 旧版本 Editor / validator / compiler 必须保留，直到该版本下所有 skill 都迁移或废弃。
- 迁移必须是显式动作：生成迁移预览、标注差异、由 admin / 医生确认。
- V1 不做自动迁移。

### 3.2 第一批 archetype

| Archetype | 覆盖场景 | Domain Editor | 核心 schema |
|---|---|---|---|
| `linear_artifact` | 药历、摘要、教育单、阶段总结 | section 表单 | sections + blocks |
| `decision_tree` | PPI/SUP、用药审核与干预、条件分支 | 树形编辑器 + 决策点表单 | criteria + branches + actions |
| `weighted_scoring` | 集采评价、药品综合评价 | 三级指标表格 | indicators + weights + scoring_rules |
| `diff_engine` | 用药重整、入出院药单对比 | diff 维度配置表 | data_sources + dimensions + reconciliation_rules |
| `multi_axis_analysis` | 危重患儿方案评估、治疗阶段总结 | 多轴线布局 | axes + sections_per_axis |
| `iterative_loop` | PICU 24h 监护、持续评价闭环 | 时间线 / 循环配置 | triggers + slots + repeated_actions |

### 3.3 为什么不是通用 workflow_blueprint？

通用 workflow_blueprint 看起来灵活，但会把医生推向技术概念：

- node id
- edge
- input / output schema
- prompt
- runtime handler

这对目标用户不友好。

Archetype 的优势：

- 医生看到的是业务结构。
- 每种 archetype 可以做强校验。
- 每种 editor 可以贴合临床思维。
- runtime compiler 可控。
- 医院差异通过配置解决。

### 3.4 各 archetype 示例

> **重要**：参见 §1.2.1，本节示例只是 Phase 0 的输入材料，不是最终接口。Phase 0 必须用 PPI 决策、集采评分、用药重整、治疗阶段总结、PICU 24h 监护五个复杂真实案例，以及 V0 住院药历 `linear_artifact` 对照案例纸面跑通后，才能冻结 schema。

#### 3.4.1 `linear_artifact`

适合：

- 住院药历
- 病例摘要
- 患者用药教育单
- 治疗阶段总结

配置示例：

```json
{
  "archetype": "linear_artifact",
  "sections": [
    {
      "section_id": "medication_timeline",
      "title": "用药时间轴",
      "block_type": "table",
      "instruction": "按住院时间整理主要用药、剂量、调整原因"
    }
  ]
}
```

#### 3.4.2 `decision_tree`

适合：

- PPI 应激溃疡预防
- 抗菌药使用分支判断
- 用药审核与干预流程

配置示例：

```json
{
  "archetype": "decision_tree",
    "evidence_groups": [
      {
        "id": "sup_major_risk_factors",
        "label": "SUP 主要高危因素",
        "aggregation": {"operator": "count_true"},
        "criterion_ids": ["mechanical_ventilation_present", "coagulopathy", "history_gi_bleeding"]
      },
      {
        "id": "sup_minor_risk_factors",
        "label": "SUP 次要高危因素",
        "aggregation": {"operator": "count_true"},
        "criterion_ids": ["sepsis_or_shock", "icu_stay", "high_dose_glucocorticoid"]
      }
    ],
    "criteria": [
      {
        "id": "mechanical_ventilation_present",
        "label": "机械通气或预计机械通气超过 48 小时",
        "evidence_source": "patient_facts",
        "data_path": "patient_facts.course_events",
        "availability": "requires_text_scan",
        "resolution_note": "Phase 3a 仅识别病历文本是否提及机械通气，具体时长需人工复核。"
      },
      {
        "id": "coagulopathy",
        "label": "凝血功能障碍",
        "evidence_source": "patient_facts",
        "data_path": "patient_facts.lab_results",
        "availability": "requires_text_scan"
      },
      {
        "id": "history_gi_bleeding",
        "label": "既往或当前消化道出血",
        "evidence_source": "patient_facts",
        "data_path": "patient_facts.clinical_flags.has_gi_bleed_signal",
        "availability": "derived"
      },
      {
        "id": "sepsis_or_shock",
        "label": "脓毒症、感染性休克或严重感染",
        "evidence_source": "patient_facts",
        "data_path": "patient_facts.clinical_flags.sepsis_or_shock",
        "availability": "requires_text_scan",
        "resolution_note": "Phase 3a 仅识别病历文本是否提及脓毒症、感染性休克、休克或严重感染，需人工复核。"
      },
      {
        "id": "icu_stay",
        "label": "ICU/重症监护场景",
        "evidence_source": "patient_facts",
        "data_path": "patient_facts.clinical_flags.icu_stay",
        "availability": "requires_text_scan",
        "resolution_note": "Phase 3a 仅识别病历文本是否提及 ICU、重症监护或重症医学科，不判断 ICU 天数。"
      },
      {
        "id": "high_dose_glucocorticoid",
        "label": "大剂量糖皮质激素使用",
        "evidence_source": "patient_facts",
        "data_path": "patient_facts.medications",
        "availability": "requires_text_scan"
      }
    ],
  "conditions": [
    {
      "id": "ppi_indicated",
      "expr": {
        "or": [
          {"gte": [{"var": "sup_major_risk_factors.count_true"}, 1]},
          {"gte": [{"var": "sup_minor_risk_factors.count_true"}, 2]}
        ]
      }
    }
  ],
  "branches": [
    {
      "when": {"condition": "ppi_indicated"},
      "actions": [
        {"rank": "first_choice", "text": "建议保留或启动 PPI 预防，并说明依据"},
        {"rank": "alternative", "text": "如存在禁忌或相互作用，给出替代方案"}
      ]
    },
    {
      "when": {"not": {"condition": "ppi_indicated"}},
      "actions": [
        {"rank": "first_choice", "text": "评估是否停用无指征 PPI"}
      ]
    }
  ],
  "reassessment": {
    "enabled": true,
    "interval": "daily",
    "stop_condition": "风险因素解除或转出 ICU 后重新评估"
  }
}
```

#### 3.4.3 `weighted_scoring`

适合：

- 集采药品综合评价
- 药品遴选评分
- 多指标药学评价

配置示例：

```json
{
  "archetype": "weighted_scoring",
  "indicators": [
    {
      "id": "clinical_efficacy",
      "label": "临床疗效",
      "weight": 40,
      "children": [
        {
          "id": "evidence_level",
          "label": "证据等级",
          "weight": 20,
          "scoring_rule": {
            "type": "conditional_points",
            "rules": [
              {"when": {"field": "consistency_evaluation_passed", "equals": true}, "points": 7},
              {"when": {"field": "consistency_evaluation_passed", "equals": false}, "points": 1}
            ],
            "default_points": 0
          }
        },
        {
          "id": "guideline_recommendation",
          "label": "指南推荐",
          "weight": 20,
          "scoring_rule": {
            "type": "rubric",
            "levels": [
              {"label": "强推荐", "points": 10},
              {"label": "弱推荐", "points": 5},
              {"label": "不推荐", "points": 0}
            ]
          }
        }
      ]
    }
  ],
  "normalization": {"max_score": 100}
}
```

#### 3.4.4 `diff_engine`

适合：

- 入院前 / 住院中 / 出院药单对比
- 用药重整

配置示例：

```json
{
  "archetype": "diff_engine",
  "data_sources": ["preadmission_medications", "discharge_medications"],
  "dimensions": ["drug_name", "dose", "route", "frequency", "indication"],
  "match_strategy": {
    "primary_key": "normalized_drug_ingredient",
    "equivalence_rules": [
      {
        "type": "same_therapeutic_class",
        "class_system": "local_drug_class",
        "treat_as": "therapeutic_substitution",
        "requires_reason": true
      }
    ]
  },
  "rules": [
    {"type": "missing_at_discharge", "severity": "high"},
    {"type": "dose_changed_without_reason", "severity": "medium"},
    {"type": "therapeutic_substitution_without_reason", "severity": "medium"}
  ]
}
```

#### 3.4.5 `multi_axis_analysis`

适合：

- 危重患儿治疗方案综合评估
- 肿瘤 / 感染 / 营养 / 器官功能多轴线分析

配置示例：

```json
{
  "archetype": "multi_axis_analysis",
  "axes": [
    {
      "id": "anti_infection",
      "label": "抗感染治疗",
      "sections_per_axis": [
        {"section_id": "current_status", "title": "当前状态"},
        {"section_id": "problems", "title": "问题识别"},
        {"section_id": "recommendations", "title": "建议"}
      ]
    },
    {
      "id": "organ_function",
      "label": "肝肾功能与剂量",
      "sections_per_axis": [
        {"section_id": "renal_function", "title": "肾功能"},
        {"section_id": "dose_adjustment", "title": "剂量调整"}
      ]
    }
  ],
    "cross_axis_summary": {
      "enabled": true,
      "instruction": "综合各轴线形成治疗阶段结论，指出相互影响的治疗问题",
      "output_schema": {
        "block_type": "structured_fields",
        "required_fields": [
          "stage_summary",
          "cross_axis_interactions",
          "priority_problems",
          "recommended_next_actions"
        ]
      }
    },
  "missing_action_detection": {
    "enabled": true,
    "targets": [
      {"id": "missing_coagulation_factor", "label": "是否存在应补充但未补充的凝血因子"}
    ]
  }
}
```

#### 3.4.6 `iterative_loop`

适合：

- PICU 24h 监护
- 复发风险持续预警
- 疗效跟踪评价

配置示例：

```json
{
  "archetype": "iterative_loop",
  "time_slots": ["0h", "6h", "12h", "24h"],
  "state_variables": [
    {
      "id": "gcs_score",
      "label": "GCS 评分",
      "data_path": "patient_facts.vitals",
      "availability": "requires_text_scan"
    },
    {
      "id": "infection_risk",
      "label": "感染风险",
      "data_path": "patient_facts.clinical_flags.has_pneumonia_or_infection_signal",
      "availability": "derived"
    }
  ],
  "triggers": [
    {
      "id": "gcs_drop",
      "condition": {
        "lt": [
          {"delta": {"variable": "gcs_score", "baseline": "previous_time_slot"}},
          -2
        ]
      },
      "actions": ["反馈 MDT", "重新评估用药风险"]
    }
  ],
  "repeated_actions": [
    "重点指标监测",
    "风险预警",
    "治疗效果评价"
  ],
  "exit_conditions": [
    {"condition": "24h_review_completed"},
    {"condition": "转出 PICU"}
  ]
}
```

`delta.baseline` 必须在 Phase 0 冻结为枚举，初始建议包括：`previous_time_slot`、`admission_baseline`、`rolling_window`。PICU 24h 案例必须验证每个 trigger 使用的基线，compiler 不允许自行猜测。

### 3.5 Archetype 组合策略

真实 PPTX 场景里存在混合形态，例如：

- 用药综合评价管理 = 决策树 + 评分 + 多轴线 + 闭环。
- 病例科研思路 = 线性 artifact + 发散生成 + 评估。
- 用药审核与干预 = 多步串行决策树 + 干预动作。

本文明确选择：

```text
V1 Phase 1-3 不支持任意 archetype 组合。
但 Phase 0 必须定义组合边界。
Phase 4+ 如真实需求强烈，再引入 composite_clinical_workflow 容器。
```

`composite_clinical_workflow` 不是 Coze 式自由节点画布，而是受限组合容器：

```json
{
  "archetype": "composite_clinical_workflow",
  "modules": [
    {"id": "eligibility", "archetype": "decision_tree"},
    {"id": "score", "archetype": "weighted_scoring"},
    {"id": "monitoring", "archetype": "iterative_loop"}
  ],
  "module_order": ["eligibility", "score", "monitoring"],
  "shared_context": ["patient_facts", "retrieved_assets"],
  "output": {"artifact_kind": "composite_review_report"}
}
```

Phase 1-3 遇到混合场景时，不假装单一 archetype 能覆盖；应标记为 `requires_composite_workflow`，进入 composite backlog。

### 3.5.1 Composite phase 触发条件

V1 不立即做 `composite_clinical_workflow`。只有满足以下任一条件才启动独立 phase：

- composite backlog 中有 ≥3 个真实医生提出的混合场景。
- 单个试点医院明确要求一个混合场景进入演示 / 试用。
- Phase 4+ 的单一 archetype 已无法继续解释主要需求。

backlog 不能靠口头记忆，Phase 0 必须同时产出一份 `composite_backlog` 模板：

```json
{
  "requested_by": "doctor_or_pharmacist_user_id",
  "site": "pilot_hospital_id",
  "source": "interview | ticket | demo_feedback | contract_requirement",
  "scenario_title": "用药综合评价管理",
  "required_archetypes": ["decision_tree", "weighted_scoring", "multi_axis_analysis"],
  "why_single_archetype_fails": "需要先判断适用人群，再评分，再输出闭环监护建议",
  "current_workaround": "hardcoded workflow | manual report | unsupported",
  "evidence_link": "ticket_or_interview_note_url",
  "product_owner_decision": "backlog | start_phase_8 | reject"
}
```

启动 Phase 8 必须由产品负责人记录 `product_owner_decision=start_phase_8`，并引用至少一条真实医生 / 药师反馈或试点工单；不能只因为内部觉得“以后可能需要”就启动。

如果触发，新增：

```text
Phase 8：composite_clinical_workflow
周期：约 4-5 周
前置：至少 2 个已实现的基础 archetype
```

## 4. AI Draft

### 4.1 AI Draft 的定位

AI Draft 是起草助手，不是自动发布器。

它做：

- 从指南 / SOP / 流程图 / 自然语言描述中起草 archetype 配置。
- 从 chat 历史中提取稳定的 artifact 结构。
- 从已有 skill / template 派生新配置。

它不做：

- 不直接发布 skill。
- 不跳过医生确认。
- 不保证临床正确性。
- 不替代 Domain Editor。

### 4.2 Draft 来源

三种来源：

| 来源 | 用途 |
|---|---|
| PDF / SOP / 指南 | 复杂 archetype 起草，如 decision_tree / scoring。V1 优先支持文字版 PDF、Markdown、表格类 SOP |
| 自然语言描述 | 快速起草简单配置 |
| chat 历史 | 仅将探索过的 `linear_artifact` 固化为 skill，不用于 decision_tree / weighted_scoring / diff_engine |

### 4.2.1 流程图 / 扫描件边界

V1 不承诺从扫描流程图中可靠起草 archetype。

支持：

- 文字版指南 PDF
- Markdown / Word / 纯文本 SOP
- 表格类评分细则
- 医生自然语言描述

不稳定 / 暂不承诺：

- 扫描件流程图
- 图片里嵌套的复杂泳道图
- OCR 后顺序错乱的多列流程图

产品上必须明确提示：

```text
如果上传的是流程图图片或扫描件，AI Draft 可能无法还原结构。建议补充自然语言描述，或直接在编辑器中手工配置。
```

### 4.3 Draft 输出要求

必须强 schema：

- 使用 Pydantic / instructor。
- 输出必须是合法 archetype_config。
- 不合法则返回 draft error，不写 skill。
- draft error 允许用户手工编辑或重新起草。

### 4.4 27B 模型可行性边界

可行：

- 线性 artifact section 起草。
- chat 历史中提取 section / instruction。
- 简单决策树草稿。
- 简单评分指标草稿。

风险较高：

- 复杂指南中自动抽完整多层决策树。
- AHP 权重推导。V1 不承诺自动推导 AHP；如果医院规则已经给出 AHP 或专家权重，医生在 Editor 中手工填写，AI Draft 只负责结构化录入。
- 多轮监护闭环配置。

策略：

```text
不要让模型一次读 10K 对话或整本指南生成完整 skill。
必须拆成短任务：结构抽取、节点/指标抽取、规则说明、名称描述。
```

### 4.5 本院补充规则

所有复杂 archetype 的 schema 必须预留 `local_extensions`，用于保存本院补充因素、阈值、例外规则和说明。

通用结构：

```json
{
  "local_extensions": [
    {
      "id": "hospital_extra_bleeding_risk",
      "label": "本院补充出血风险因素",
      "applies_to": "criteria",
      "content": {},
      "source": "manual_doctor_edit",
      "created_by": "user_id",
      "created_at": "..."
    }
  ]
}
```

规则：

- AI Draft 不得覆盖已有 `local_extensions`。
- 重新起草时必须走 merge，而不是 replace。
- Domain Editor 必须把“标准规则”和“本院补充”视觉区分。
- 多医院私有化部署时，`local_extensions` 随 skill_version 存储，不跨院共享。

Phase 0 必须为每个 archetype 冻结 `local_extensions.applies_to` 的合法枚举。初始建议：

| archetype | applies_to enum |
|---|---|
| `linear_artifact` | `sections` / `template_parameters`，Phase 0 可决定是否禁用 local_extensions |
| `decision_tree` | `top_level_criteria` / `evidence_groups` / `branches` / `actions` / `reassessment` |
| `weighted_scoring` | `indicators` / `scoring_rules` / `normalization` |
| `diff_engine` | `dimensions` / `equivalence_rules` / `diff_rules` |
| `multi_axis_analysis` | `axes` / `sections_per_axis` / `cross_axis_summary` / `missing_action_detection` |
| `iterative_loop` | `state_variables` / `triggers` / `repeated_actions` / `exit_conditions` |

不在枚举内的扩展点必须由 Editor 拒绝，避免本院补充规则变成无结构 JSON 垃圾桶。

## 5. Domain Editor

### 5.1 为什么需要 Domain Editor

如果 AI 起草后直接给 JSON，医生无法安全修改。

如果做通用节点画布，医生仍要理解技术概念。

因此每个 archetype 要有自己的领域编辑器。

### 5.2 编辑器原则

1. 医生看业务语言，不看 JSON。
2. 每个 archetype 一个专业 UI。
3. 强校验内置。
4. 支持本院补充规则。
5. 支持预览 artifact 输出。
6. 保存前必须通过 schema 校验。

### 5.2.1 AI 重新起草与医生编辑的 merge 规则

医生在 Domain Editor 里改过的内容优先级高于 AI Draft。

如果用户选择“基于新指南重新起草”：

```text
旧 confirmed config
+ 新 AI draft
→ 生成 merge preview
→ 标注新增 / 修改 / 冲突
→ 医生逐项接受或拒绝
```

禁止新 draft 直接覆盖医生已确认配置。

### 5.3 各编辑器形态

| Archetype | Editor 形态 |
|---|---|
| `linear_artifact` | section 表单：章节、block_type、生成说明、显示顺序 |
| `decision_tree` | 决策树视图 + 决策点 / 分支 / 动作表单 |
| `weighted_scoring` | 三级指标表 + 权重合计校验 |
| `diff_engine` | 药单来源 + diff 维度 + 规则表 |
| `multi_axis_analysis` | 多轴线列布局 + 每轴 section |
| `iterative_loop` | 时间线 + 每个时间点动作配置 |

### 5.4 V1 首批 Editor

不要一次做 6 个。

V1 首批：

1. `linear_artifact` editor
2. `decision_tree` editor

原因：

- `linear_artifact` 复用 V0 最多。
- `decision_tree` 临床场景密度高，且最能证明不是简单模板生成器。

## 6. 三种创作入口

### 6.1 模板参数化模式

覆盖：

- 已知产物形态扩展。
- 药历换专科。
- 点评换药物。
- 报告换场景。

用户流程：

```text
新建 Skill
→ 使用模板
→ 选住院药历 / 用药点评报告等
→ 修改标题、章节、关注点、参考资料
→ 保存
```

本质：

```text
linear_artifact archetype 的简化入口
```

### 6.2 chat → 固化模式

覆盖：

- 简单自创产物。
- 用户一开始不知道结构。
- 先对话探索，满意后固化。

流程：

```text
医生在 chat 中上传病历 / 描述需求
→ 系统生成临时 artifact
→ 医生多轮调整
→ 系统检测结构稳定
→ 提示“是否固化为 skill”
→ 后台抽取 linear_artifact 配置
→ 医生确认
→ 创建 skill
```

关键点：

- chat 阶段不是 skill。
- 固化后才生成 skill。
- 只适合 `linear_artifact` 或简单产物。
- 不用于复杂决策树 / 评分 / diff。

### 6.3 Archetype + AI Draft 模式

覆盖：

- 决策树
- 评分体系
- 用药重整
- 多轴线分析
- 闭环监护

流程：

```text
选择 archetype
→ 上传指南 / SOP / 流程图 / 输入自然语言描述
→ AI 起草配置
→ Domain Editor 编辑
→ 校验通过
→ 创建 skill
```

### 6.4 医生如何选择入口

不要在第一屏抛复杂概念。

产品层可以这样问：

```text
你想创建什么？

1. 从已有模板快速创建
   适合：药历、点评报告、治疗评估、教育单

2. 先和 AI 试一试，满意后保存成 skill
   适合：病例摘要、阶段总结、PPT 分享材料

3. 从指南 / 流程 / 评分表创建复杂 skill
   适合：PPI 决策树、集采评分、用药重整、PICU 监护
```

## 7. Runtime Compiler

### 7.1 不新建一套 runtime

所有 archetype 最终仍编译到现有 review runtime。

不要另起 agent app runtime。

### 7.2 每个 archetype 自带 compiler

不做通用 workflow executor。

示例：

`linear_artifact`：

```text
parse / facts
→ LLM section generation
→ artifact compose
→ platform_document_outputs
```

`decision_tree`：

```text
parse / facts
→ evaluate_criteria
→ branch evaluation
→ action generation
→ artifact compose
```

`weighted_scoring`：

```text
parse / facts / asset retrieval
→ collect indicator evidence
→ deterministic score calculator
→ LLM summary
→ artifact compose
```

`diff_engine`：

```text
parse / medication facts
→ normalize medication lists
→ deterministic diff
→ LLM explanation
→ artifact compose
```

### 7.3 Compiler 输出不一定是显式 graph nodes

V1 为速度，可以先在一个 artifact generation node 内串行执行 compiler。

后续如果某个 archetype 稳定，再拆成 LangGraph 节点。

这点是对 `skill-builder-archetype-redesign-discussion` 的修正：不强制一开始把每个 compiler 展开成完整 LangGraph 节点序列。

## 8. chat → 固化实现细节

### 8.1 chat state

新增显式状态，不依赖原生 chat memory：

```json
{
  "evolving_schema": {},
  "iteration_count": 0,
  "last_stable_at": 0,
  "user_adjustments": []
}
```

### 8.2 固化触发

先用确定性规则，不用 LLM 判断：

- 成功生成轮数 >= 3
- 最近 3 轮中至少 2 轮 sections + block_type hash 一致
- 最近 2 轮用户没有新增 section / 改 block_type
- 用户有主动满意信号，或点击“保存为 skill”

满足后提示：

```text
这个输出结构已经稳定，是否保存为一个可复用 skill？
```

### 8.3 固化抽取任务

分 4 个小任务，避免一次性大 prompt：

1. sections 结构：规则抽取，不用 LLM。
2. 每 section instruction：每个 section 单独 LLM 小任务。
3. 参数化字段：启发式 + LLM 小任务。
4. skill 名称 / 描述：LLM 小任务。

失败策略：

- 任一任务失败不阻断。
- 给医生预览时显示缺失项。
- 医生可手动补。

## 9. API 草案

### 9.1 Archetype / Template

| Method | Path | 用途 |
|---|---|---|
| GET | `/api/v1/skill-builder/archetypes` | 返回 archetype 列表 |
| GET | `/api/v1/skill-builder/templates` | 返回模板参数化入口 |

### 9.2 AI Draft

| Method | Path | 用途 |
|---|---|---|
| POST | `/api/v1/skill-builder/draft-from-text` | 从自然语言起草 archetype config |
| POST | `/api/v1/skill-builder/draft-from-pdf` | 从指南 / SOP 文件起草 |
| POST | `/api/v1/skill-builder/draft-from-chat` | 从 chat 历史固化 linear_artifact |

### 9.3 Validate / Create

| Method | Path | 用途 |
|---|---|---|
| POST | `/api/v1/skill-builder/validate-archetype` | 校验 archetype config |
| POST | `/api/v1/skill-builder/create-skill` | 创建 published dev skill |
| POST | `/api/v1/skill-builder/preview` | 预览 artifact 结构 / 样例输出 |

### 9.4 create-skill body

```json
{
  "name": "PPI 应激溃疡预防点评",
  "description": "根据本院 PPI/SUP 规范判断是否有指征",
  "archetype": "decision_tree",
  "archetype_version": 1,
  "archetype_config": {},
  "artifact_blueprint": {},
  "input_asset_roles": []
}
```

## 10. 前端形态

### 10.1 不做通用节点画布

V1 不做 Coze-style canvas。

### 10.2 三个入口

```text
新建 Skill
├── 使用模板快速创建
├── 在 chat 中试做并固化
└── 从指南 / 流程 / 评分表创建复杂 skill
```

### 10.3 Domain Editor 首批

V1 首批：

- `LinearArtifactEditor`
- `DecisionTreeEditor`

暂缓：

- `WeightedScoringEditor`
- `DiffEngineEditor`
- `MultiAxisAnalysisEditor`
- `IterativeLoopEditor`

### 10.4 UI 简化原则

不要显示：

- node id
- edge
- GraphState
- JSON schema
- runtime handler

应该显示：

- 章节
- 决策点
- 判断条件
- 动作建议
- 评分项
- 权重
- 本院补充规则

## 11. 分期实施

### Phase 0：Archetype Schema 验证

周期：约 3-4 周，包含 1 轮 schema / Editor 草图迭代缓冲。此阶段必须在 Phase 1 之前完成。

目标：把 archetype schema 从“方向草稿”升级为可开发接口。

Phase 0 验证包路径：

```text
tasks/skill-builder-phase0-2026-05-06/
```

输入案例：

1. PPI/SUP 决策树：验证复合条件、证据聚合、动作排序、每日再评估。
2. 集采评分：验证三级指标、权重、条件评分规则、总分归一。
3. 用药重整：验证药物等效匹配、治疗替换、剂量 / 频次 / 指征 diff。
4. 治疗阶段总结：验证 `multi_axis_analysis` 的跨轴综合结论和缺失项识别。
5. PICU 24h 监护：验证 `iterative_loop` 的触发-反馈链路、状态转移和退出条件。

交付：

- `linear_artifact / decision_tree / weighted_scoring / diff_engine / multi_axis_analysis / iterative_loop` 的 schema contract 草案。
- 五个复杂案例 + 一个 V0 住院药历 `linear_artifact` 对照案例的纸面 JSON。
- 每个案例的 Domain Editor 草图。
- 每个案例的 compiler 纸面流程。
- archetype 组合策略结论：哪些场景单一 archetype 覆盖，哪些标记 `requires_composite_workflow`。
- `criteria / criterion_ids / evidence_groups` 等引用关系的硬接口定义，禁止 dangling reference。
- `composite_backlog` 模板和 Phase 8 启动记录规则。
- `data_path → V0 patient_facts` 映射表，标明 `direct / derived / requires_text_scan / missing_structured`。
- V1 runtime 接入决策：如何复用或演进 V0 `generate_artifact_from_blueprint` 路径。
- `decision_tree` expression builder 纸面草图。
- `requires_text_scan` 实施路径：Phase 3a 第一版由 archetype compiler 内置受限 value resolver，不先改全局 `extract_patient_facts`。
- `weighted_scoring / multi_axis_analysis` 的取值来源契约：评分字段和多轴字段必须声明 `data_source / data_path / availability / resolution_note`。
- AI Draft 失败 / 校验失败时的 fallback UX 草图。
- archetype 版本升级策略确认。

验收：

```text
AI Draft 输出
→ Domain Editor 可编辑
→ validator 可判断通过/失败
→ compiler 能说明如何生成 review_artifact
```

Phase 0 不写正式产品代码，但可以写 schema prototype / throwaway parser。

### Phase 1：`linear_artifact` 模板参数化

周期：约 3 周。

交付：

- `linear_artifact` archetype schema
- template registry
- template parameter UI
- `create-skill` 支持 `linear_artifact`
- 复用 V0 generator / review_artifact

覆盖：

- 住院药历
- 药历变体
- 简单报告

### Phase 2：chat → 固化

周期：约 5-6 周，包含至少 1 轮真实医生 / 药师反馈后的 UX 微调。

交付：

- chat artifact state
- 固化触发规则
- 4 子任务抽取
- 固化预览页
- 生成 `linear_artifact` skill

覆盖：

- 病例摘要
- 阶段总结
- PPT 分享材料
- 简单自定义 artifact

### Phase 3a：`decision_tree` schema + Editor + compiler v1

周期：约 4 周。

这是偏紧估算。Phase 3a 启动后第 2 周必须重新校准范围：如果 `condition expr` 校验、`criterion_ids` 引用校验、branches 覆盖校验或 DecisionTreeEditor 联调超出预期，则优先保留 schema + validator + compiler v1，压缩可视化编辑体验。

交付：

- decision_tree schema
- DecisionTreeEditor
- decision_tree validator
- 通用 `decision_tree` compiler 的 v1 实现，使用 PPI/SUP 场景做端到端验证

覆盖：

- PPI/SUP 决策
- 条件分支类点评

### Phase 3b：`decision_tree` AI Draft + 多场景验证

周期：约 4 周。

交付：

- AI Draft from text / PDF
- 2 个以上 decision_tree 场景验证
- 医生 / 药师完整走一遍 AI Draft → Editor → 创建 skill → 样例运行

覆盖：

- PPI/SUP 决策
- 用药审核与干预流程

### Phase 4：`weighted_scoring` archetype

周期：约 3-4 周。

交付：

- weighted_scoring schema
- WeightedScoringEditor
- 权重合计校验
- deterministic score calculator
- scoring artifact renderer

覆盖：

- 集采药品评价
- 药品综合评分

### Phase 5：`diff_engine` archetype

周期：约 3-4 周。

覆盖：

- 用药重整
- 入出院药单差异

### Phase 6：`multi_axis_analysis`

周期：约 3-4 周。

覆盖：

- 危重患儿多维治疗评估
- 治疗阶段总结

### Phase 7：`iterative_loop`

周期：约 4-5 周。

覆盖：

- PICU 24h 监护
- 复发风险持续预警
- 疗效跟踪闭环

### Phase 8：`composite_clinical_workflow`（条件触发）

周期：约 4-5 周。

触发条件见 §3.5.1。未触发前不进入 V1 执行承诺。

交付：

- composite schema
- 模块串行 / 嵌套策略
- shared_context 传递规则
- composite artifact renderer
- 至少 1 个混合场景端到端样例

### 11.1 阶段选择建议

建议先做：

```text
Phase 0 → Phase 1 → Phase 2 → Phase 3a
```

不要一口气承诺 6 个 archetype 全部完成。

原因：

- Phase 0 先防止 schema 定错。
- Phase 1 复用 V0，最快出价值。
- Phase 2 解决“模板外简单需求”。
- Phase 3a 证明复杂流程不是硬编码，但先不承诺 AI Draft 多场景质量。
- Phase 8 只有在 composite backlog 达到触发条件后才启动。

## 12. 风险与取舍

### 12.1 风险：Domain Editor 工程量被低估

每个 archetype 一个专业 UI，工程量可能比通用画布还大。

规避：

- 一次只做一个新 archetype。
- 每个 archetype 至少用 2 个真实场景纸面推演后再开工。
- editor 第一版只做表单 / 表格，不做复杂可视化。

### 12.2 风险：AI Draft 不准

规避：

- AI Draft 只起草。
- 强制医生确认。
- validator 不通过不能创建 skill。
- draft 失败允许手工填表。

Fallback UX 必须在 Phase 0 草图里画清楚：

```text
AI Draft 失败 / 校验失败
→ 显示失败原因和缺失字段
→ 提供“进入手工填表模式”
→ 用最小模板预填
→ 用户逐项补齐
→ validator 实时提示
```

### 12.3 风险：archetype schema 定错

规避：

- 每个 archetype 开发前先选 2 个真实场景。
- 用纸面 JSON 走一遍。
- 再写 schema / editor / compiler。

### 12.4 风险：27B 模型起草复杂结构质量不够

规避：

- 拆成小任务。
- 复杂指南先辅助抽取，不要求一键完成。
- 必要时降低为“AI 辅助提示 + 医生填表”。

### 12.5 风险：过早迁表

规避：

- V1 不迁 `artifact_template`。
- archetype registry 先代码化。
- 等真实使用稳定后 V2 再管理后台化。

### 12.6 风险：混合场景被单一 archetype 硬塞

规避：

- Phase 0 必须分类 mixed scenarios。
- Phase 1-3 只承诺单一 archetype。
- 混合场景标记 `requires_composite_workflow`。
- 不允许为了 demo 把决策树 + 评分 + 闭环硬塞进一个 archetype。

## 13. 不盲从讨论文档的调整点

本文接受讨论文档的主线，但做了四处修正：

1. 不采用“Node Registry 永远不做”的绝对说法。
   - 产品层不做通用节点画布。
   - 工程内部仍可有 handler / compiler registry。

2. 不要求每个 archetype compiler 一开始都展开成 LangGraph 节点序列。
   - V1 可先在一个 generation node 内串行执行。
   - 稳定后再拆节点。

3. 不承诺 Phase 1-7 全部连续完成。
   - 推荐只承诺 Phase 0-3a。
   - Phase 4+ 按真实需求排序。

4. 不把所有流程图输入都视为 AI Draft 可处理。
   - 文字版 SOP / 指南优先。
   - 扫描流程图必须提示风险，并要求自然语言补充。

## 14. 推荐优先级

最高优先级：

1. Phase 0 schema 验证。
2. `linear_artifact` archetype 参数化。
3. `create-skill` 从 archetype config 创建 skill。
4. `LinearArtifactEditor`。
5. chat → 固化。
6. `decision_tree` Phase 3a。

中优先级：

- `weighted_scoring`
- `diff_engine`

后置：

- `multi_axis_analysis`
- `iterative_loop`
- `artifact_template` 表整合
- 审查型 skill artifact 化
- 高保真 Word / PDF

## 15. Claude Review 提示词

可把下面整段给 Claude 做 review：

```text
你是一名资深医疗 AI 产品架构师 + 平台后端架构师。请对以下 rev2 方案做独立、严苛 review：

待审文件：
tasks/low-code-clinical-skill-builder-v1-plan-2026-05-06.md

背景文件：
tasks/skill-builder-archetype-redesign-discussion-2026-05-06.md
tasks/low-code-clinical-skill-builder-discussion-summary-2026-05-06.md
tasks/artifact-first-clinical-method-v0-execution-2026-05-05.md

Review 重点：
1. rev2 是否正确从 Node Registry / 自由工作流切换到 Archetype + AI Draft + Domain Editor？
2. 它是否避免了医疗版 Coze / Dify 的自由 prompt 不稳定问题？
3. 它是否保留了现有 skill runtime：skill_versions / review_run / case_skill_run / review_artifact？
4. “研发交付 archetype 半成品，AI 起草内容，医生编辑确认”这个边界是否合理？
5. Phase 0 schema 验证是否足以防止 decision_tree / weighted_scoring / diff_engine 的 schema 过简？
6. 组合策略是否足够清楚：Phase 1-3 不做任意组合，混合场景进入 composite_clinical_workflow backlog？
7. 是否低估了 Domain Editor / AI Draft / Compiler 的工程复杂度？
8. 是否应该按 Phase 0 → Phase 1 → Phase 2 → Phase 3a 推进，还是有更高 ROI 的顺序？
9. 哪些设计必须写得更 decision-complete 才能进入执行？

请输出：
- 总体判断：可执行 / 条件可执行 / 不可执行
- P0：方向性错误或会导致 V1 跑不通的问题
- P1：会造成明显返工或工期失控的问题
- P2：工程边界或后续维护问题
- 已经做对、不应改回去的设计
- 推荐最小执行批次

不要建议回到通用 Node Registry / 完整 Coze 画布 / 复杂 RBAC / 自动临床审核。用户目标是尽快做出可用、可医生编辑、可保留医疗 runtime 的低代码 clinical skill builder。
```
