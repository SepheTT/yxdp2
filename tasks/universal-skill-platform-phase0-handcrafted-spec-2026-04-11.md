# 通用 Skill 平台 vNext Phase 0 手工样板规范（2026-04-11）

## 1. 目的

这份文档定义 Phase 0 期间所有“手工样板”和“虚拟运行记录”的统一写法。

它解决的问题不是“做什么”，而是：

1. bundle 样板到底怎么写
2. `event_graph` 到底怎么写
3. `facts_contract` gating 到底怎么表达
4. 7 种 `pack_format` 的样本长什么样
5. 虚拟运行记录用什么格式写
6. golden answer 如何组织

本规范是以下执行计划的配套文档：

- [universal-skill-platform-phase0-execution-plan-2026-04-11.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/universal-skill-platform-phase0-execution-plan-2026-04-11.md)

---

## 2. 总原则

### 2.1 手工样板不是临时草稿

Phase 0 的手工样板必须视为正式设计输入。

它们应当：

- 可复读
- 可比较
- 可审查
- 可作为后续实现的直接参照

### 2.2 所有样板都必须最小可识别

每份样板都必须满足：

- 有固定文件名
- 有明确 schema
- 有最小必填字段
- 有示例值

### 2.3 不允许“懂的人自然知道”

任何需要靠口头补充理解的字段，视为 schema 设计失败。

---

## 3. 目录与文件建议

Phase 0 期间建议把样板和样例整理成类似结构：

```text
tasks/phase0/
  clinical-bundle/
    bundle-sample.json
    report-template.json
  event-graphs/
    case-a-event-graph.json
    case-b-event-graph.json
    construction-note.md
  golden-cases/
    case-a/
      source-note.md
      expert-a.json
      expert-b.json
      agreed.json
    case-b/
      ...
  pack-formats/
    prompt-md/
    prompt-bundle/
    script-bundle/
    tool-runtime-bundle/
    deep-agent-bundle/
    workflow-bundle/
    clinical-method-bundle/
  virtual-runs/
    case-a-run-1.md
    case-a-run-2.md
    case-b-run-1.md
    case-b-run-2.md
```

如果暂时不建目录，也要保证最终文件名可一一映射到这些对象。

---

## 4. `clinical_method_bundle` 样板规范

## 4.1 最小顶层结构

```json
{
  "bundle_version": "clinical_method_v2.0.0",
  "runtime_min_version": "1.0.0",
  "facts_contract_gating_spec_ref": "",
  "facts_contract": {},
  "section_contract": {},
  "required_episodes": [],
  "required_event_types": [],
  "signal_defs": {
    "deterministic": [],
    "hybrid": []
  },
  "atomic_checks": [],
  "analysis_frames": [],
  "plan_generators": [],
  "education_templates": [],
  "cross_check_rules": [],
  "evidence_policy": {},
  "sampling_config": {},
  "report_template": {}
}
```

说明：

- Phase 0 的脑卒中用药点评样板默认宿主 Skill 的 `output_object_types = ["finding"]`
- 若 `facts_contract` 的具体求值语义在 bundle 外部文档中正式定义，必须通过 `facts_contract_gating_spec_ref` 显式引用，不能只靠作者口头说明
- 因此 `analysis_frames`、`plan_generators`、`education_templates` 在 Phase 0 样板中允许留空数组
- `section_contract` 与 `report_template` 不允许留空，因为脑卒中点评样板必须验证“如何找 section”和“如何渲染 finding 报告”
- 若某个 deterministic signal 依赖特定治疗时段或联合暴露窗口才能成立，必须在 `required_episodes` 中显式声明该 episode 的构造意图
- 若某个 signal 依赖 WP-3 通过归纳或合成得到的派生事件，必须在 `required_event_types` 中显式声明该 event type 的生成意图

## 4.2 `sampling_config`

Phase 0 默认写法：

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

## 4.3 `evidence_policy`

Phase 0 默认写法：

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
      }
    },
    "conflict_resolution": {
      "strategy": "highest_severity_wins"
    },
    "fallback_when_insufficient": "insufficient"
  }
}
```

## 4.4 `signal_defs`

### deterministic signal

最小结构：

```json
{
  "signal_id": "dual_antiplatelet_duration_days",
  "type": "integer",
  "inputs": ["event_graph"],
  "computation": "duration_days_of_episode('dual_antiplatelet_regimen')"
}
```

deterministic signal 约束：

- computation 不应只是“起一个黑盒 helper 名”
- 如果 computation 需要领域定义，必须至少补一项：
  - `definition`
  - `value_table`
  - `episode_ref`
  - `event_predicates`
- 如果 computation 涉及“连续暴露天数”或其他日数计算，必须补：
  - `day_count_convention`
- Phase 0 的目标不是做完整 DSL，而是保证第二执行人能读懂 computation 的真实语义边界
- 如果 computation 使用类似 `episode_has_medication_class()` 这类 helper，必须写明它按：
  - `time_overlap`
  - 或 `member_presence`
  判定，不能留给执行人脑补

### hybrid signal

最小结构：

```json
{
  "signal_id": "gi_bleed_confirmed",
  "type": "categorical",
  "prerequisites": ["has_gi_related_symptoms"],
  "llm_judge_config": {
    "n_samples": 3,
    "prompt_template": "..."
  },
  "confidence_bucket": ["high", "medium", "low"]
}
```

`prerequisites` 规则：

- `prerequisites` 必须是 `signal_id` 的数组，不允许混入自然语言描述
- 数组中的多个 signal 默认按 `AND` 关系解释
- 每个 prerequisite signal 必须返回布尔值或可直接转为布尔值
- 如果前提较复杂，应先定义一个 composite deterministic signal，再在 `prerequisites` 中引用它

hybrid signal 的证据边界：

- 第一优先级：`event_graph.source_citations`
- 第二优先级：若 `source_citations` 不足以支撑稳定判读，但原始病例正文中确有同一事件窗口内的更强原文，可补充 `docx_backfill_evidence`
- 不允许直接凭“作者记得原文大概有这个意思”作判断，所有 backfill 都必须落成可引用的原文摘录

## 4.4A `required_episodes`

当 signal 或 check 依赖特定治疗阶段、并发窗口、联合用药时段时，Phase 0 必须显式声明 `required_episodes`。

最小结构：

```json
{
  "required_episodes": [
    {
      "episode_id": "dual_antiplatelet_regimen",
      "episode_type": "medication_regimen",
      "start_condition": "首个同时存在阿司匹林和 P2Y12 抑制剂的 medication_start / medication_change 事件",
      "end_condition": "任一药物停用、降阶为单抗、出院、或中断超过 24h",
      "member_sources": [
        "medication_start",
        "medication_stop",
        "medication_change",
        "discharge"
      ]
    }
  ]
}
```

要求：

- `episode_id` 必须是 signal / check 可直接引用的稳定标识
- `start_condition` 与 `end_condition` 必须描述成可以落到 event graph 上的规则
- Phase 0 允许文字描述，但不允许只写抽象名词而不写边界
- WP-3 的 event_graph 样板必须以 `required_episodes` 为正式输入契约

## 4.4B `required_event_types`

当 signal 依赖“由 WP-3 在 event graph 上合成出来的派生事件”时，Phase 0 必须显式声明 `required_event_types`。

最小结构：

```json
{
  "required_event_types": [
    {
      "event_type": "possible_gi_bleeding",
      "source_from": [
        "document_profile.course_events[]",
        "adverse_events[]",
        "labs[]"
      ],
      "synthesis_rule": "当病程或检验满足 GI bleed 可疑证据时生成。",
      "required_by_signals": [
        "possible_gi_bleed_signal_present",
        "gi_bleed_confirmed"
      ]
    }
  ]
}
```

要求：

- `event_type` 必须是 signal / check 可直接引用的稳定标识
- `source_from` 必须说明该派生事件从哪些 facts、sections 或基础 events 合成
- `synthesis_rule` 必须写明最小生成边界，不允许只写抽象名词
- `required_by_signals` 必须列出直接依赖该 event type 的 signal
- 若某个 signal 需要使用派生 event，但未在 `required_event_types` 中声明，视为 Phase 0 样板不完整
- WP-3 的 event_graph 样板必须同时以 `required_episodes` 和 `required_event_types` 为正式输入契约

## 4.5 `atomic_checks`

每个 atomic check 最小结构：

```json
{
  "check_id": "ATB-BLEED-01",
  "check_type": "hard",
  "preconditions": ["admission_is_acute_ischemic_stroke"],
  "required_facts": ["medication_timeline"],
  "required_signals": [
    "gi_bleed_confirmed",
    "antithrombotic_escalation_after_bleed",
    "restart_plan_documented"
  ],
  "decision_rule": {
    "if": {
      "expr": "signal('gi_bleed_confirmed') == true AND signal('antithrombotic_escalation_after_bleed') == true"
    },
    "then": "issue",
    "elif": [
      {
        "expr": "signal('gi_bleed_confirmed') == true AND signal('restart_plan_documented') == true",
        "then": "needs_review"
      }
    ],
    "else": "pass"
  },
  "verification_rule_ref": "clinical_decision",
  "fallback_if_missing": "insufficient"
}
```

## 4.6 `decision_rule` 规范

Phase 0 必须统一采用嵌套 JSON 表达，不允许：

- 纯自然语言 `decision_rule`
- 多人各自发明不同 JSON 形状
- 同一份 bundle 中同时混用字符串 DSL、决策表和 prose 描述

最小结构：

```json
{
  "decision_rule": {
    "if": {
      "expr": "signal('dual_antiplatelet_duration_days') >= 21"
    },
    "then": "pass",
    "elif": [
      {
        "expr": "signal('dual_antiplatelet_duration_days') >= 14 AND event_graph.has_interruption_reason('gi_bleed')",
        "then": "needs_review"
      }
    ],
    "else": "issue"
  }
}
```

Phase 0 最小表达能力只允许：

- `signal('signal_id')`
- `fact('path')`
- `event_graph.has_event('event_type')`
- `event_graph.has_interruption_reason('reason_code')`
- 比较操作：`== != > >= < <=`
- 布尔操作：`AND OR NOT`
- 括号：`( )`

如果某个判断写不进上述最小能力范围，应先把复杂逻辑下沉为 deterministic signal 或 hybrid signal，而不是把 decision_rule 变成“黑盒说明文字”。

## 4.7 `section_contract`

脑卒中用药点评样板在 Phase 0 必须给出最小 `section_contract`。

```json
{
  "section_contract": {
    "required_sections": [
      {
        "role": "admission_record",
        "alias": ["入院记录"]
      },
      {
        "role": "progress_note",
        "alias": ["病程记录", "日常病程"]
      },
      {
        "role": "discharge_summary",
        "alias": ["出院记录", "出院小结"]
      }
    ],
    "optional_sections": [
      {
        "role": "consultation_note",
        "alias": ["会诊记录"]
      }
    ],
    "on_missing_required": "mark_affected_checks_insufficient"
  }
}
```

## 4.8 `report_template`

脑卒中用药点评样板在 Phase 0 必须给出最小 `report_template`。

```json
{
  "report_template": {
    "output_object_type": "finding",
    "sections": [
      {
        "section_id": "overall_summary",
        "title": "总体结论",
        "source": "report_summary"
      },
      {
        "section_id": "findings",
        "title": "问题清单",
        "source": "verified_outputs.findings",
        "item_template": {
          "fields": [
            "title",
            "trigger",
            "reasoning_path",
            "case_evidence",
            "kb_evidence",
            "recommended_action"
          ]
        }
      }
    ]
  }
}
```

## 4.9 `cross_check_rules`

`cross_check_rules` 在 Phase 0 必须有统一最小结构，但允许为空数组。

```json
{
  "cross_check_rules": [
    {
      "rule_id": "BLEED-RESTART-CONSISTENCY",
      "applies_to_checks": ["ATB-BLEED-01", "ATB-BLEED-03"],
      "strategy": "raise_manual_review_if_conflict",
      "description": "当出血后升级抗栓与已记录的重启计划结论冲突时，转人工复核"
    }
  ]
}
```

若脑卒中点评样板第一版暂不需要跨 check 纠偏，可写：

```json
{
  "cross_check_rules": []
}
```

## 4.10 Phase 0 中可留空的字段

以下字段在 Phase 0 脑卒中用药点评样板中允许留空：

- `analysis_frames`
- `plan_generators`
- `education_templates`

条件是：

- 宿主 Skill 的 `output_object_types = ["finding"]`
- 当前样板目标仅验证 finding 类输出

如果样板目标改成分析型、计划型或教育型 Skill，则这三个字段必须补齐最小 schema 后才能继续。

---

## 5. `event_graph` 样板规范

## 5.1 `event_graph` 顶层结构

建议结构：

```json
{
  "graph_version": "1.0",
  "events": [],
  "episodes": []
}
```

## 5.2 Event schema

最小结构：

```json
{
  "event_id": "evt_001",
  "event_type": "medication_start",
  "timestamp": "2024-11-17T00:00:00Z",
  "timestamp_confidence": "exact",
  "subject": {},
  "relations": {
    "caused_by": [],
    "interrupted_by": [],
    "part_of": []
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

## 5.3 Event type 第一版

- `medication_start`
- `medication_stop`
- `medication_change`
- `adverse_event`
- `lab_result`
- `procedure`
- `diagnosis`
- `discharge`

补充约束：

- 上述 8 类是基础事件类型
- 若 bundle 在 `required_event_types` 中声明了派生事件，则 `event_graph` 样板允许直接使用这些派生 `event_type`
- 派生 `event_type` 必须能回溯到 `required_event_types[*].synthesis_rule`

## 5.4 Relation type 第一版

- `caused_by`
- `interrupted_by`
- `part_of`
- `follows`
- `associated_with`

## 5.5 `timestamp_confidence` 第一版枚举

Phase 0 必须统一使用以下 4 档：

- `exact`
  - 精确到分钟或更高
- `day`
  - 只能精确到日
- `week`
  - 只能精确到某个住院周或“住院后 X 天”
- `relative`
  - 只能保证偏序，不能保证绝对时间

规则：

- `relative` 类型 event 不得直接参与精确 delta 计算
- 当 deterministic signal 需要精确 duration 时，必须依赖 `exact` 或 `day`

## 5.6 medication event 的 `subject` 结构

这是 Phase 0 必须显式采用的写法，不允许只写 `medication_id`。

```json
{
  "subject": {
    "medication_id": "med_aspirin",
    "generic_name": "阿司匹林",
    "dose": "100mg",
    "frequency": "qd",
    "route": "po",
    "state_at_event": "started"
  }
}
```

理由：

- 很多 signal 依赖剂量、频次、给药途径
- 只写 medication_id 不足以支持强度判断和 regimen 变化判断

## 5.7 `episode` 对象

Phase 0 明确把 episode 视为独立对象类型。

```json
{
  "episode_id": "episode_001",
  "episode_type": "medication_regimen",
  "start_event": "evt_010",
  "end_event": "evt_050",
  "interrupted_by": ["evt_020"],
  "members": ["evt_010", "evt_011", "evt_050"],
  "state_summary": {
    "regimen": ["aspirin", "clopidogrel"]
  }
}
```

`episode_type` 第一版建议值：

- `medication_regimen`
- `hospital_stay`
- `treatment_phase`

这样像 `dual_antiplatelet_duration_days` 这类 signal 就可以直接基于 episode 计算。

## 5.8 构建说明文档要求

每份 `event_graph` 样板都必须配一份构建说明，至少解释：

1. medication start / stop / change 如何识别
2. adverse event 如何挂接到 regimen episode
3. discharge event 如何终止住院 episode
4. 哪些 event 来自确定性 facts，哪些来自语义判读

---

## 6. `facts_contract` gating 规范

## 6.1 双重角色

`facts_contract` 在 Phase 0 中必须同时承担两种职责：

### 1. publish-time schema validation

检查：

- 结构完整性
- required_fields 是否存在
- conditional_requirements 是否合法

### 2. runtime coverage gating

检查：

- L1 抽取结果是否达到运行该 Skill 的最低事实要求

## 6.2 最小结构

```json
{
  "facts_contract": {
    "required_fields": [
      {
        "path": "medications[].name",
        "coverage": "100%",
        "on_missing": "block_skill"
      }
    ],
    "conditional_requirements": [
      {
        "when": "has_any_medication(['替罗非班','依替巴肽'])",
        "require_all": [
          {
            "path": "medication_timeline[]",
            "granularity": "day"
          }
        ],
        "require_any": [
          {
            "path": "document_profile.course_events[]",
            "match_terms": ["桥接", "加强抗血小板"],
            "min_entries": 1
          },
          {
            "path": "document_profile.procedure_lines[]",
            "match_terms": ["造影", "取栓", "支架", "球扩"],
            "min_entries": 1
          }
        ],
        "on_missing": "mark_affected_checks_insufficient"
      }
    ],
    "on_validation_fail": "report_then_skip_affected_checks"
  }
}
```

## 6.2A `conditional_requirements` 约束

Phase 0 中的 `conditional_requirements` 不允许写成自然语言说明。

合法形式：

- `when`: 布尔条件字符串
- `require_all`: 一组必须同时满足的结构化要求
- `require_any`: 一组满足其一即可的结构化要求
- `on_missing`: 当前条件路径缺失时的 fallback

每个 requirement item 至少应包含：

- `path`
- 以及下列之一：
  - `min_entries`
  - `coverage`
  - `non_empty`
  - `granularity`
  - `match_terms`
  - `filter`

不允许：

- `"procedure_lines or explicit bridge rationale note"`
- `"medication_timeline with daily granularity"`
- `"ppi therapy record or discharge/refusal note"`

这类把多个含义粘在一起的自然语言条件。

## 6.2B `followup_plan` 最小结构

当 bundle 或 check 引用了 `followup_plan` 时，Phase 0 至少按以下最小结构理解：

```json
{
  "followup_plan": {
    "summary": "",
    "restart_strategy": "",
    "trigger_or_timing": "",
    "note": ""
  }
}
```

约束：

- `followup_plan` 可以为空对象
- 但若 `facts_contract` 或 `required_facts` 引用了它，必须明确采用哪一种“非空”语义：
  - 任一字段非空即视为存在
  - 或指定必须检查 `restart_strategy`
  - 或指定必须检查 `trigger_or_timing`
- Phase 0 脑卒中 finding 样板默认采用“任一字段非空即视为存在”

## 6.3 三档 fallback

### `block_skill`

适用：

- 核心基础事实缺失
- 整份病例已不具备继续运行价值

### `mark_affected_checks_insufficient`

适用：

- 只影响部分 signal / checks
- 全局仍可运行

### `degrade_to_manual_review`

适用：

- 数据不足以支持自动稳定判断
- 但仍希望保留人工复核价值

## 6.4 `coverage` 度量定义

Phase 0 必须采用明确的 coverage 语义。

推荐定义：

```text
coverage("medications[].dose", 0.8)
=
count(m in medications where m.dose != null and valid_dose_format(m.dose))
/
count(medications)
>= 0.8
```

也就是说：

- 不是只看字段是否存在
- 也要看值是否非空且通过最小格式校验

## 6.5 与 `fallback_if_missing` 的关系

规则固定为：

1. 先跑全局 `facts_contract` gating
2. 再跑单个 atomic check 的 `fallback_if_missing`

不允许反过来。

---

## 7. 7 种 `pack_format` 的手工样本规范

## 7.1 Common Manifest Base

Phase 0 明确要求所有 manifest 都共享一个共同基结构。

```json
{
  "pack_format": "prompt_md",
  "skill_name": "示例 Skill",
  "skill_version": "0.1.0",
  "launch_contract": {
    "mode": "job"
  },
  "canonical_metadata": {
    "skill_kind": "prompt",
    "domain_engine": "general",
    "capability_family": "utility"
  }
}
```

在此基础上，不同格式再加 extension fields。

## 7.2 `prompt_md`

### 必填文件

- `SKILL.md`

### 可选文件

- `references/`
- `assets/`

### 扩展字段

- `entry`
- `variables`

## 7.3 `prompt_bundle`

### 必填文件

- `SKILL.md`
- `skill.pkg.json`

### 可选文件

- `prompts/`
- `references/`
- `assets/`

### 扩展字段

- `entry`
- `prompt_refs`
- `variables`

## 7.4 `script_bundle`

### 必填文件

- `skill.pkg.json`
- `scripts/entry.py`

### 可选文件

- `requirements.txt`
- `assets/`

### 扩展字段

- `entry_script`
- `runtime_requirements`

## 7.5 `tool_runtime_bundle`

### 必填文件

- `skill.pkg.json`
- `tools/` 或 `scripts/`

### 扩展字段

- `entry`
- `tool_specs`
- `runtime_requirements`

## 7.6 `deep_agent_bundle`

### 必填文件

- `skill.pkg.json`
- agent entry 脚本

### 扩展字段

- `entry`
- `agent_policy`
- `sandbox_requirements`

## 7.7 `workflow_bundle`

### 必填文件

- `skill.pkg.json`
- workflow definition 文件

### 扩展字段

- `workflow_definition_ref`
- `input_contract`

## 7.8 `clinical_method_bundle`

### 必填文件

- `skill.pkg.json`
- clinical bundle 主文件

### 扩展字段

- `bundle_version`
- `runtime_min_version`
- `entry`

---

## 8. 虚拟运行记录规范

## 8.1 为什么必须写虚拟运行记录

虚拟运行记录是用来验证：

- bundle schema
- event_graph schema
- facts_contract gating
- signal 设计
- evidence adjudication

能否在一份真实病历上闭环。

## 8.2 每份虚拟运行记录必须包含

### 1. 病例摘要

- 基本背景
- 关键信息
- 复杂点

### 2. L1 `patient_facts`

- 手写结构化 facts

### 3. L2 `event_graph`

- 引用或内嵌 event_graph

### 4. L3a deterministic signals

- 每个 signal 的计算过程
- 输入依据
- 计算结果

### 5. L3b hybrid signals

- 3 次模拟判读
- 每次的输入依据
- 投票结果
- confidence bucket

### 6. L4 claim candidates

- 每个 check 的 candidate 结果
- 依赖的 facts / signals

### 7. L5 verified outputs

- adjudication 后的最终结果
- evidence policy 触发情况

### 8. 与 golden answer 对照

- 一致项
- 不一致项
- 原因分析

## 8.3 两次独立执行

同一份 bundle 和病例，至少由两个人独立写一版虚拟运行记录。

如果结果不一致，说明：

- decision_rule 不够明确
- facts gating 不够明确
- evidence_policy 约束不够明确

这些问题必须在 Phase 0 内收敛。

---

## 9. Golden Answer 规范

## 9.1 标注要求

每份病例建议由 2 位临床专家独立标注：

- atomic check 结论
- 关键依据

## 9.2 `expert-x.json` 最小结构

```json
{
  "case_id": "case_a",
  "expert_id": "expert_a",
  "annotation_date": "2026-04-15",
  "annotations": [
    {
      "check_id": "DAPT-DURATION-01",
      "expected_result": "issue",
      "confidence": "high",
      "rationale": "双抗疗程仅 14 天，低于目标疗程下限",
      "key_evidence": [
        {
          "section": "病程记录",
          "date": "2024-11-17",
          "quote": "..."
        },
        {
          "section": "出院医嘱",
          "quote": "..."
        }
      ],
      "allow_insufficient": false,
      "allow_manual_review": false
    }
  ]
}
```

字段要求：

- `expected_result` 第一版建议值：`pass | issue | insufficient | needs_review | na`
- `confidence` 第一版建议值：`high | medium | low`
- `key_evidence` 至少包含足够让另一位评审人复核的病例证据

## 9.3 `agreed.json` 最小结构

```json
{
  "case_id": "case_a",
  "merged_at": "2026-04-16",
  "agreed_annotations": [
    {
      "check_id": "DAPT-DURATION-01",
      "expected_result": "issue",
      "confidence": "high"
    }
  ],
  "disagreements": [
    {
      "check_id": "PPI-PROPHYLAXIS-01",
      "expert_a": "pass",
      "expert_b": "insufficient",
      "resolution": "reasonable_disagreement",
      "notes": "两种临床观点都合理，后续系统输出 insufficient 或 manual_review 都可接受"
    }
  ]
}
```

## 9.4 一致项与分歧项

### 一致项

可作为 golden

### 分歧项

标为：

- `reasonable_disagreement`

在后续运行中：

- 输出 `insufficient`
- 输出 `manual_review`

都可视为合理结果。

## 9.5 Golden 对照要求

虚拟运行记录必须优先与 `agreed.json` 对照。

规则：

- `agreed_annotations` 是 Gate Review 的主对照集
- `disagreements` 不计入强制一致率
- 若系统在 `reasonable_disagreement` 项上输出 `insufficient` 或 `manual_review`，可视为合理
- `agreed_annotations` 中无论 `confidence` 是 `high` 还是 `medium`，在 Phase 0 Gate 2 中都先按同权计入一致率
- 但所有 `confidence = medium` 的一致项，必须在 Gate Review 中单独列为：
  - `stable_medium_agreement`
  - 或 `fragile_agreement`
  不能与 `high` 置信一致项混在一起不加区分

---

## 10. 最终验收模板

Phase 0 的样板文档最终应能支持这句判断：

> 用当前 bundle schema、event_graph schema、facts_contract gating 和 evidence policy，
> 我们可以手工把一份真实脑卒中病历走完六层真值流，
> 并让结果与专家 golden answer 在可量化范围内对齐。

如果做不到，就说明 schema 仍然不够。

---

## 11. 最终结论

这份手工样板规范的意义，在于把 Phase 0 从“讨论设计”变成“用统一格式验证设计”。

只要：

- bundle 样板写得出来
- event_graph 样板写得出来
- facts_contract gating 写得清楚
- 7 种 pack_format 都能给出最小样本
- 虚拟运行记录能对上 golden

那么 V2 方案就具备进入 Phase 1 的资格。

如果其中任何一个环节写不出来，说明问题还在 schema 层，而不是实现层。那就应该继续回到 Phase 0 修设计，而不是急着写代码。
