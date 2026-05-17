# Workflow Archetype Schema Contract v0.1

状态：Phase 0 草案

本文件定义 V1 Skill Builder 的最小 archetype_config 契约。它不是最终长期标准，但已经足够支撑 Phase 1 / Phase 2 / Phase 3a 的工程拆分。

## 1. 通用 Envelope

所有 archetype_config 必须使用同一层 envelope：

```json
{
  "builder_version": "archetype_v1",
  "archetype": "decision_tree",
  "archetype_version": 1,
  "artifact_kind": "clinical_decision_report",
  "title": "PPI/SUP 应激溃疡预防评估",
  "description": "用于结构化评估是否需要启动或停用 PPI 预防。",
  "input_contract": {
    "required_sources": ["case_pdf"],
    "optional_sources": ["guideline_asset", "hospital_policy_asset"]
  },
  "archetype_config": {},
  "local_extensions": []
}
```

字段约定：

| 字段 | 约束 |
|---|---|
| `builder_version` | 固定为 `archetype_v1` |
| `archetype` | 六类正式 archetype 之一，或 Phase 8 条件触发的 `composite_clinical_workflow` 草案 |
| `archetype_version` | 整数，published skill 使用后不可原地改语义 |
| `artifact_kind` | 输出产物类型，例如 `inpatient_medication_record` |
| `input_contract` | 只描述输入角色，不承诺 ACL / RBAC |
| `archetype_config` | archetype 专属配置 |
| `local_extensions` | 本院补充规则，不由 AI Draft 覆盖 |

## 2. local_extensions

通用结构：

```json
{
  "id": "hospital_extra_bleeding_risk",
  "label": "本院补充出血风险因素",
  "applies_to": "top_level_criteria",
  "content": {},
  "source": "manual_doctor_edit",
  "created_by": "admin",
  "created_at": "2026-05-06T00:00:00Z"
}
```

合法 `applies_to`：

| archetype | applies_to enum |
|---|---|
| `linear_artifact` | `sections` / `template_parameters` |
| `decision_tree` | `top_level_criteria` / `evidence_groups` / `branches` / `actions` / `reassessment` |
| `weighted_scoring` | `indicators` / `scoring_rules` / `normalization` |
| `diff_engine` | `dimensions` / `equivalence_rules` / `diff_rules` |
| `multi_axis_analysis` | `axes` / `sections_per_axis` / `cross_axis_summary` / `missing_action_detection` |
| `iterative_loop` | `state_variables` / `triggers` / `repeated_actions` / `exit_conditions` |

规则：

- AI Draft 不得删除或覆盖已有 `local_extensions`。
- 再次 AI Draft 时必须进入 merge preview，由医生确认。
- `local_extensions` 随 skill_version 存储，不跨院共享。

## 2.5 取值来源契约

任何 archetype 只要需要 compiler “取一个字段值再判断 / 评分 / 总结”，都必须声明取值来源，不能只在 prompt 里写字段名。

通用取值来源结构：

```json
{
  "source_id": "consistency_evaluation_passed",
  "label": "是否通过一致性评价",
  "data_source": "drug_profile_asset",
  "data_path": "drug_profile.consistency_evaluation_passed",
  "availability": "direct",
  "resolution_note": "来自药品资料资产的结构化字段。"
}
```

字段约定：

| 字段 | 约束 |
|---|---|
| `source_id` / `field_key` | archetype 内部引用 id，必须稳定 |
| `data_source` | `patient_facts` / `parsed_pages` / `retrieved_assets` / `drug_profile_asset` / `hospital_procurement_rule_asset` 等输入来源 |
| `data_path` | 来源内部路径。`patient_facts` 来源必须以 `patient_facts.` 开头 |
| `availability` | `direct / derived / requires_text_scan / missing_structured` |
| `resolution_note` | 给 compiler / editor 说明该字段如何获得，必须写人能读懂的说明 |

Phase 0 已拍板：`requires_text_scan` 第一版由 archetype compiler 内的受限 value resolver 处理，不立即扩展全局 `extract_patient_facts`。只有当同一派生字段被两个以上 archetype 复用，或进入多个 published skill，才提升为全局 extractor 字段。

## 3. linear_artifact

适用：

- 住院药历
- 病例摘要
- 阶段总结
- 简单结构化报告

最小配置：

```json
{
  "template_parameters": {
    "specialty_focus": "general_inpatient_pharmacy",
    "attention_points": ["用药时间轴", "治疗目标与疗效"]
  },
  "sections": [
    {
      "section_id": "medication_timeline",
      "title": "用药时间轴",
      "block_type": "table",
      "instruction": "按住院时间整理主要用药、剂量、调整原因",
      "columns": [
        {"key": "time", "label": "时间"},
        {"key": "medication", "label": "药物"},
        {"key": "reason", "label": "调整原因"}
      ]
    }
  ]
}
```

`template_parameters` 在 Phase 1 的语义：

- `specialty_focus`：只作为 LLM prompt hint，不改变 schema。
- `attention_points`：作为生成优先级和提示词重点，不作为硬校验。
- `allow_section_toggle`：只给 Editor / 创建页决定是否允许隐藏章节；runtime 只执行实际保存下来的 `sections`。
- `template_parameters` 不得隐式新增 section，也不得绕过 `sections` 契约。

## 4. decision_tree

适用：

- PPI/SUP
- 抗菌药使用分支判断
- 用药审核与干预流程

核心决策：

- `criteria` 是 top-level criterion 定义表。
- `evidence_groups[].criterion_ids` 引用 `criteria[].id`。
- validator 必须拒绝 dangling criterion id。
- `conditions[].expr` 使用受限表达式树，不允许任意代码。
- 每个 criterion 必须声明 `availability`，说明它与 V0 `patient_facts` 的连接方式。

最小配置：

```json
{
  "criteria": [
    {
      "id": "mechanical_ventilation_present",
      "label": "机械通气或预计机械通气超过 48 小时",
      "evidence_source": "patient_facts",
      "data_path": "patient_facts.course_events",
      "availability": "requires_text_scan",
      "resolution_note": "Phase 3a 仅识别病程/医嘱文本是否提及机械通气，具体时长需人工复核。"
    }
  ],
  "evidence_groups": [
    {
      "id": "sup_major_risk_factors",
      "label": "SUP 主要高危因素",
      "aggregation": {"operator": "count_true"},
      "criterion_ids": ["mechanical_ventilation_present"]
    }
  ],
  "conditions": [
    {
      "id": "ppi_indicated",
      "expr": {"gte": [{"var": "sup_major_risk_factors.count_true"}, 1]}
    }
  ],
  "branches": [
    {
      "id": "start_or_continue_ppi",
      "when": {"condition": "ppi_indicated"},
      "actions": [
        {"rank": "first_choice", "text": "建议保留或启动 PPI 预防，并说明依据"}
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

## 5. weighted_scoring

适用：

- 集采药品综合评价
- 药品遴选评分
- 多指标药学评价

核心决策：

- 不能只有 `weight`，每个叶子指标必须有 `scoring_rule`。
- V1 不承诺自动推导 AHP 权重；如果规则已给出权重，医生在 Editor 中手填。
- validator 必须检查权重合计、评分范围、缺省规则。
- `value_sources[]` 必填；所有 `scoring_rule.field` 和 `scoring_rule.rules[].when.field` 都必须引用 `value_sources[].source_id`。

支持评分规则：

| type | 用途 |
|---|---|
| `conditional_points` | 条件命中给分，例如一致性评价通过给 7 分 |
| `rubric` | 等级评分，例如强推荐 / 弱推荐 / 不推荐 |
| `manual_score` | 医生手动评分，AI 只填说明 |

最小取值来源示例：

```json
{
  "value_sources": [
    {
      "source_id": "price_decrease_percent",
      "label": "降价幅度",
      "data_source": "price_asset",
      "data_path": "price.decrease_percent",
      "availability": "direct",
      "resolution_note": "来自集采价格资产的结构化字段。"
    }
  ]
}
```

## 6. diff_engine

适用：

- 用药重整
- 入院前 / 住院中 / 出院药单对比

核心决策：

- 必须支持药物归一和等效匹配，否则会退化成字符串 diff。
- `match_strategy.primary_key` 默认使用 `normalized_drug_ingredient`。
- `equivalence_rules` 表示临床上可接受但需要说明的替代。

## 7. multi_axis_analysis

适用：

- 治疗阶段总结
- 危重患儿治疗方案综合评估

核心决策：

- `axes[]` 定义分析轴。
- 每个轴有 `sections_per_axis`。
- 每个 `structured_fields.fields[].key` 必须在 `source_bindings[]` 中声明来源。
- `cross_axis_summary.output_schema` 必须存在，不能只靠自由文本。
- `missing_action_detection.targets` 用于显式识别“应做但未做”的动作。

`source_bindings` 示例：

```json
{
  "source_bindings": [
    {
      "field_key": "platelet_trend",
      "data_source": "patient_facts",
      "data_path": "patient_facts.lab_results",
      "availability": "requires_text_scan",
      "resolution_note": "从检验结果中抽取血小板时间趋势。"
    }
  ]
}
```

## 8. iterative_loop

适用：

- PICU 24h 监护
- 复发风险持续预警
- 疗效跟踪评价

核心决策：

- `time_slots` 定义时间点。
- `state_variables` 定义可被 trigger 引用的状态变量，并且必须声明 `data_path` 与 `availability`。
- `triggers[].condition` 使用受限表达式树。
- `delta.baseline` 必须显式声明。

state variable 结构：

```json
{
  "id": "gcs_score",
  "label": "GCS 评分",
  "data_path": "patient_facts.vitals",
  "availability": "requires_text_scan",
  "resolution_note": "V0 没有 GCS 专用字段，需要从生命体征/病程记录识别。"
}
```

合法 `delta.baseline`：

| baseline | 语义 |
|---|---|
| `previous_time_slot` | 与上一时间点比较 |
| `admission_baseline` | 与入院基线比较 |
| `rolling_window` | 与滑动窗口比较，必须额外声明窗口大小 |

## 9. composite_clinical_workflow

`composite_clinical_workflow` 是 Phase 8 条件触发的受限组合容器，不进入 Phase 1-3。

最小结构：

```json
{
  "modules": [
    {"id": "eligibility", "archetype": "decision_tree"},
    {"id": "score", "archetype": "weighted_scoring"}
  ],
  "module_order": ["eligibility", "score"],
  "shared_context": ["patient_facts", "retrieved_assets"],
  "output": {"artifact_kind": "composite_review_report"}
}
```

约束：

- `modules[].archetype` 只能引用已实现基础 archetype。
- `module_order` 必须覆盖所有 module id，不能引用不存在的 module。
- V1 不支持任意图循环。
- `shared_context` 必须显式列出。

## 10. Validator 最小规则

通用：

- `builder_version / archetype / archetype_version / artifact_kind / title` 必填。
- `archetype_config` 必填且类型正确。
- `local_extensions.applies_to` 必须属于对应 archetype enum。
- `availability` 必须属于 `direct / derived / requires_text_scan / missing_structured`。

`decision_tree`：

- 所有 `criterion_ids` 必须引用现有 `criteria[].id`。
- 所有 `when.condition` 必须引用现有 `conditions[].id`。
- `conditions[].expr` 只能使用允许表达式。

`weighted_scoring`：

- 每个叶子指标必须有 `scoring_rule`。
- 同级权重合计必须为 100，或声明 `normalization`.

`diff_engine`：

- `data_sources` 至少两个。
- `match_strategy.primary_key` 必填。

`multi_axis_analysis`：

- 每个 axis 必须有 `sections_per_axis`。
- `cross_axis_summary.enabled=true` 时必须有 `output_schema`。

`iterative_loop`：

- `time_slots` 至少两个。
- trigger 中的变量必须存在于 `state_variables`。
- `delta.baseline` 必填。

`composite_clinical_workflow`：

- `modules` 至少两个。
- `module_order` 必须与 module ids 一致。
- `shared_context` 必须显式。
