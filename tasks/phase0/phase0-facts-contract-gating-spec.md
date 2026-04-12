# Phase 0 facts_contract gating 规则说明

## 1. 目的

这份文档把 `facts_contract` 从 bundle 字段，收敛成可执行的 Phase 0 规则。

它回答 4 个问题：

1. `required_fields` 怎么判定通过或失败
2. `conditional_requirements` 怎么在 runtime 中求值
3. 三档 fallback 如何落到 skill / signal / check
4. gating 结果如何组织成可复核的输出

---

## 2. 输入与输出

## 2.1 输入

- 一个已冻结的 `clinical_method_bundle`
- 一份 `patient_facts`
- 可选的 `document_profile`、`clinical_flags`、`medication_timeline` 等结构化子树

## 2.2 输出

运行期 gating 的标准输出建议为：

```json
{
  "contract_status": "pass | partial | failed",
  "global_effect": "none | block_skill | degrade_to_manual_review | mark_affected_checks_insufficient",
  "results": [],
  "affected_checks": [],
  "affected_signals": [],
  "notes": []
}
```

最小示例：

```json
{
  "contract_status": "partial",
  "global_effect": "mark_affected_checks_insufficient",
  "results": [
    {
      "contract_item_id": "required.medications.dose",
      "status": "failed",
      "reason": "coverage_below_threshold"
    }
  ],
  "affected_checks": ["STROKE-DAPT-01", "STROKE-LIPID-01"],
  "affected_signals": ["dual_antiplatelet_duration_days", "high_intensity_lipid_lowering_present"],
  "notes": ["仅影响部分 check，skill 可继续运行"]
}
```

---

## 3. 运行顺序

固定顺序如下：

1. 校验 `required_fields`
2. 基于 `when` 条件求值 `conditional_requirements`
3. 计算每一项失败的 fallback
4. 聚合成全局 `global_effect`
5. 将影响范围映射到 `affected_signals` 与 `affected_checks`
6. 运行 check 时，再应用单个 check 的 `fallback_if_missing`

不允许反过来。

---

## 4. `required_fields` 求值规则

## 4.1 基本判断

每个 `required_field` 至少包含：

- `path`
- `on_missing`

并且至少包含以下约束之一：

- `coverage`
- `min_entries`
- `non_empty`
- `granularity`
- `filter`

## 4.2 常见度量

### `coverage`

```text
coverage("medications[].dose", 0.8)
=
count(m in medications where m.dose != null and valid_dose_format(m.dose))
/
count(medications)
>= 0.8
```

### `min_entries`

```text
min_entries("adverse_events[]", 1)
=
count(adverse_events) >= 1
```

### `non_empty`

```text
non_empty("followup_plan")
=
value_exists(followup_plan)
AND (
  (type(followup_plan) == string AND trim(followup_plan) != "")
  OR
  (
    type(followup_plan) == object
    AND any(
      trim(followup_plan.summary) != "",
      trim(followup_plan.restart_strategy) != "",
      trim(followup_plan.trigger_or_timing) != "",
      trim(followup_plan.note) != ""
    )
  )
)
```

### `granularity`

```text
granularity("medication_timeline[]", "day")
=
all(entry in medication_timeline where entry.start_time has at least day precision)
```

### `filter`

```text
filter("medications[]", {"medication_class": "PPI"}, min_entries=1)
=
count(m in medications where m.medication_class == "PPI") >= 1
```

---

## 5. `conditional_requirements` 求值规则

## 5.1 `when`

`when` 是布尔条件字符串。

Phase 0 允许的最小能力：

- `has_any_medication([...])`
- `fact('path') == value`
- `signal_flag('path') == true|false`
- `AND / OR / NOT`

在当前脑卒中样板中，优先使用：

- `has_any_medication(['替罗非班','依替巴肽'])`
- `clinical_flags.has_gi_bleed_signal == true`

## 5.2 `require_all`

`require_all` 中的每一项必须都满足，否则当前条件块失败。

## 5.3 `require_any`

`require_any` 中至少一项满足即可。

## 5.4 条件块判定

条件块的标准逻辑为：

```text
if when == false:
  skip
else:
  require_all must pass
  require_any (if present) must have at least one pass
```

---

## 6. 三档 fallback 的正式语义

## 6.1 `block_skill`

含义：

- 基础事实缺失，无法继续执行 skill

效果：

- skill 直接进入 blocked
- 不再继续 signal / check 计算

典型场景：

- `clinical_typing.stroke_type` 缺失
- `medications[].name` 全部不可用

## 6.2 `mark_affected_checks_insufficient`

含义：

- skill 可继续运行
- 但依赖该事实的部分 signal / checks 必须标 `insufficient`

效果：

- 仅在影响范围内传播
- 不影响完全无关的 check

典型场景：

- `medications[].dose` coverage 不足
- tirofiban 分支缺少指征记录

## 6.3 `degrade_to_manual_review`

含义：

- 自动判断稳定性不足
- 但仍保留人工复核价值

效果：

- 相关 check 可保留 `manual_review_candidate` 或在虚拟运行中标注“需人工解释”
- Phase 0 中先统一记为 `needs_manual_review` 注记，不额外发明正式状态值

典型场景：

- GI bleed 路径存在，但 PPI/再启动记录不完整
- 时间粒度不足，无法稳定推导时序

---

## 7. 影响范围映射

## 7.1 从 fact 到 signal

优先依据：

- `signal_defs[*].inputs`
- `signal_defs[*].definition`

补充约束：

- 若某个 signal 引用了 `followup_plan`，必须同时说明它依赖的是：
  - `summary`
  - `restart_strategy`
  - `trigger_or_timing`
  - 或“任一字段非空”
- Phase 0 当前脑卒中样板采用“任一字段非空”作为最小存在性判定
- `signal_defs[*].event_predicates`
- `signal_defs[*].episode_ref`

判断某个缺失 fact 是否会影响 signal。

## 7.2 从 signal 到 check

依据：

- `atomic_checks[*].required_signals`
- `atomic_checks[*].required_facts`

若 signal 不可靠，则依赖它的 check 必须进入 fallback。

## 7.3 聚合优先级

当多个 contract item 同时失败时，优先级如下：

```text
block_skill > degrade_to_manual_review > mark_affected_checks_insufficient > none
```

---

## 8. 当前脑卒中样板的 gating 解释

## 8.1 tirofiban 条件块

```json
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
          "match_terms": ["桥接", "加强抗血小板", "急性血栓", "脑血供差", "脑血供较差"],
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
```

解释：

- 不再强制要求 `procedure_lines[]` 必有
- Case B 只要有 day 级 medication timeline，且病程或 procedure 中任一边能支撑指征，就允许继续跑 `STROKE-GP-01`

## 8.2 GI bleed 条件块

解释：

- 先确保存在 GI bleed 路径和 day 级 medication timeline
- 再要求 PPI、course event 或 followup_plan 里至少有一条补充证据
- 不满足时降级到人工复核，而不是直接 block skill

---

## 9. Phase 0 输出要求

在 WP-6 虚拟运行记录里，每次都要显式写出：

- 哪些 `required_fields` 通过
- 哪些 `conditional_requirements` 被触发
- 每个触发块的 `require_all / require_any` 判定
- 最终 `global_effect`
- 被标记为 `insufficient` 的 signal / check

如果第二执行人无法从 bundle 和本规则文档推出一致的 gating 结果，说明 schema 还没收敛。
