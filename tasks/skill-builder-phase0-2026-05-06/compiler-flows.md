# Compiler 纸面流程

状态：Phase 0 草案

Compiler 的职责是把医生确认后的 `archetype_config` 转成 runtime 可执行过程，并最终生成 `review_artifact`。

V1 不要求每种 archetype 都拆成独立 LangGraph 节点；可以先在一个 runtime handler 内串行执行。

## 1. 通用流程

```mermaid
flowchart TD
  A["Load skill_version.authoring_bundle_json"] --> B["Validate archetype_config"]
  B --> C["Resolve input assets / patient facts"]
  C --> D["Run archetype compiler"]
  D --> E["Generate review_artifact.content_json"]
  E --> F["Persist review_artifact"]
```

统一输出：

```json
{
  "_meta": {
    "builder_version": "archetype_v1",
    "archetype": "decision_tree",
    "archetype_version": 1,
    "source_run_id": "review_run_id",
    "source_case_skill_run_id": "case_skill_run_id"
  },
  "sections": []
}
```

## 1.5 通用 value resolver

Phase 1-3 不扩展全局 `extract_patient_facts`。compiler 内部先使用受限 value resolver 处理 `availability`：

| availability | compiler 行为 |
|---|---|
| `direct` | 直接读取 `data_source + data_path` |
| `derived` | 读取已存在派生字段，例如 `patient_facts.clinical_flags.*` |
| `requires_text_scan` | 在对应来源内做受控文本扫描或结构化列表二次匹配，输出 `resolved / insufficient_info / manual_review` |
| `missing_structured` | 不自动判断，进入人工确认或阻止 published |

resolver 第一版只在 archetype compiler 内部使用，不把结果写回 `patient_facts`。当同一字段被多个 archetype 复用时，再升级为 extractor 字段。

## 2. linear_artifact compiler

流程：

1. 读取 `sections`.
2. 将 `template_parameters.specialty_focus / attention_points` 作为 prompt hint。
3. 对每个 section 按 block type 调 LLM 或 facts formatter。
4. 拼成 `review_artifact.sections`.

失败策略：

- 某 section 缺信息：该 section 写 `_warnings`，不阻断整份 artifact。
- JSON 非法：返回 blocked artifact draft，不创建 skill。

## 3. decision_tree compiler

流程：

```mermaid
flowchart TD
  A["Resolve criteria.data_path"] --> B["Evaluate criteria"]
  B --> C["Aggregate evidence_groups"]
  C --> D["Evaluate conditions"]
  D --> E["Select branches"]
  E --> F["Render actions and reassessment"]
  F --> G["Artifact decision summary"]
```

关键约束：

- `criterion_ids` 必须全部解析。
- condition expr 只能使用受限表达式。
- branch 命中可以多条；输出按 action rank 排序。
- reassessment 必须进入 artifact，而不是仅作为配置存在。

## 4. weighted_scoring compiler

流程：

1. 展开指标树。
2. 读取 `value_sources[]`，对每个叶子指标通过 `scoring_rule.field` 或 `rules[].when.field` 取值。
3. 按 `scoring_rule` 计算原始分。
4. 按 weight 汇总。
5. 按 normalization 生成总分和等级。
6. 输出 score table + rationale + missing inputs.

关键约束：

- 叶子指标没有 scoring_rule 时不能运行。
- scoring_rule 引用未声明 value source 时不能运行。
- AHP 权重不由 compiler 推导。
- 缺关键输入时该指标显示 `insufficient_info`，不自动给 0 分，除非 scoring_rule 明确要求。

## 5. diff_engine compiler

流程：

```mermaid
flowchart TD
  A["Extract medication lists"] --> B["Normalize drug ingredients"]
  B --> C["Match by primary_key"]
  C --> D["Apply equivalence_rules"]
  D --> E["Compute dimension diffs"]
  E --> F["Apply reconciliation rules"]
  F --> G["Render reconciliation report"]
```

关键约束：

- drug name 字符串不直接作为唯一匹配键。
- 等效替换必须保留 reason 字段。
- 无法归一的药物进入 manual review bucket。

## 6. multi_axis_analysis compiler

流程：

1. 对每个 axis 的 `structured_fields.fields[].key` 读取 `source_bindings[]`。
2. 生成每轴 sections。
3. 检查 missing_action_detection targets。
4. 按 output_schema 生成 cross_axis_summary。
5. 输出多轴线 artifact。

关键约束：

- cross-axis summary 不允许纯自由文本；必须满足 output_schema。
- structured field 没有 source binding 时不能进入 summary / missing action 判断。
- missing action 必须输出“缺失 / 未缺失 / 信息不足”三态。

## 7. iterative_loop compiler

流程：

1. 构建 time_slot state table。
2. 每个 time slot 填 state_variables。
3. 根据 trigger condition 计算触发事件。
4. 输出 repeated actions 和 trigger-specific actions。
5. 检查 exit_conditions。

关键约束：

- `delta.baseline` 必须明确。
- trigger 不能引用未声明 state variable。
- 输出必须保留每个 trigger 的时间点、依据和动作。

## 8. composite_clinical_workflow compiler

Phase 1-3 不做。

如果 Phase 8 触发，compiler 只支持受限组合：

- module 串行执行
- shared_context 显式传递
- 不支持任意图循环
- 每个 module 仍然是已实现 archetype
