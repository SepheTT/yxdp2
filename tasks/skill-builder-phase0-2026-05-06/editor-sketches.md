# Domain Editor 草图

状态：Phase 0 草案

本文只描述页面结构和医生可编辑面，不做视觉稿。

## 1. 通用编辑器骨架

所有 archetype editor 共用三栏：

```text
左侧：结构导航
中间：领域表单
右侧：预览 / 校验结果 / 本院补充
```

通用动作：

- 保存草稿
- 运行 validator
- 医生确认
- 重新 AI Draft
- 进入手工填表模式
- 导出配置 JSON

医生不直接编辑：

- `builder_version`
- `archetype`
- `archetype_version`
- compiler 内部字段

医生可以编辑：

- 标题和说明
- 规则/指标/章节/动作
- 本院补充规则
- 输出展示顺序

## 2. linear_artifact editor

核心界面：

- 章节列表
- 每个章节的 block type
- 段落/table/structured fields/recommendation list 配置
- 模板参数

适合医生操作：

- 增删章节
- 修改章节说明
- 调整表格列
- 增加本院补充章节

## 3. decision_tree editor

核心界面：

```text
Criteria Tab
  - criterion id
  - label
  - evidence_source
  - data_path
  - expected_type

Evidence Groups Tab
  - group id
  - criterion_ids 多选
  - aggregation

Conditions Tab
  - condition id
  - expression builder

Branches Tab
  - when
  - actions
  - rank

Reassessment Tab
  - enabled
  - interval
  - stop_condition
```

必须有的校验体验：

- dangling `criterion_ids` 在 Evidence Groups 表格里直接标红。
- branch 引用不存在 condition 时标红。
- expression builder 不让医生写任意代码。
- reassessment 开启后必须填 interval。

## 4. weighted_scoring editor

核心界面：

- 指标树
- 权重表
- scoring_rule 表单
- 总分归一规则
- 分级结果规则

必须有的校验体验：

- 同级权重合计不等于父级权重时标红。
- 叶子指标没有 scoring_rule 时不能确认。
- AHP 不自动推导；如果规则里给出权重，医生手填。

## 5. diff_engine editor

核心界面：

- 数据来源选择：入院前 / 住院中 / 出院
- diff 维度表
- match_strategy 配置
- equivalence_rules 配置
- diff rules 表

必须有的校验体验：

- 少于两个 data_sources 不能确认。
- 没有 primary_key 不能确认。
- 等效替换规则必须显示“需要原因 / 不需要原因”。

## 6. multi_axis_analysis editor

核心界面：

- 轴线列表
- 每轴 section 配置
- cross_axis_summary 输出 schema
- missing_action_detection 目标表

必须有的校验体验：

- 至少两个轴线。
- 每个轴线至少一个 section。
- cross_axis_summary 开启后必须有 output_schema。
- missing_action_detection 的 target 必须可解释给医生看。

## 7. iterative_loop editor

核心界面：

- time_slots 时间线
- state_variables 表
- triggers 表
- repeated_actions 列表
- exit_conditions 表

必须有的校验体验：

- trigger 引用不存在 state variable 时标红。
- `delta.baseline` 必须从 enum 中选。
- exit_conditions 不能为空。

## 8. 本院补充规则面板

右侧单独展示：

```text
标准规则
本院补充规则
```

每条本院补充必须显示：

- 来源
- 创建人
- 创建时间
- applies_to
- 合并状态

重新 AI Draft 后：

- 标准规则可被建议更新。
- 本院补充规则默认保留。
- 如 AI Draft 与本院补充冲突，进入 merge preview，不直接覆盖。

