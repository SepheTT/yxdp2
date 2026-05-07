# AI Draft / Validator 失败 Fallback UX

状态：Phase 0 草案

## 1. 失败类型

| 类型 | 例子 | 默认处理 |
|---|---|---|
| 输入不可解析 | 扫描流程图、OCR 顺序错乱 | 提示补充自然语言描述或手工填表 |
| Draft JSON 非法 | LLM 输出不是合法 JSON | 显示失败原因，允许重新起草 |
| Schema 校验失败 | 缺 section、缺 scoring_rule | 进入手工填表模式 |
| 引用错误 | dangling criterion_ids | 高亮具体字段 |
| 医生不满意 | 结构不符合预期 | 允许继续 chat 或从模板重开 |

## 2. UX 路径

```mermaid
flowchart TD
  A["上传资料 / 输入描述"] --> B["AI Draft"]
  B --> C{"Draft 成功?"}
  C -- "否" --> D["显示失败原因"]
  D --> E["补充描述 / 重新上传 / 手工填表"]
  C -- "是" --> F["Domain Editor"]
  F --> G["Run Validator"]
  G --> H{"Validator 通过?"}
  H -- "否" --> I["字段级错误 + 手工修正"]
  I --> F
  H -- "是" --> J["医生确认"]
  J --> K["创建 skill"]
```

## 3. 手工填表模式

手工填表不是 JSON 编辑器，而是最小 Domain Editor：

- 对 `decision_tree`：显示 Criteria / Groups / Conditions / Branches 表。
- 对 `weighted_scoring`：显示指标树和 scoring_rule 表。
- 对 `diff_engine`：显示 data_sources / dimensions / match_strategy / rules。
- 对 `multi_axis_analysis`：显示 axes / sections / summary schema / missing targets。
- 对 `iterative_loop`：显示 time_slots / state_variables / triggers / exit_conditions。

## 4. 错误信息要求

错误必须是医生能理解的：

不要：

```text
ValidationError at $.archetype_config.conditions[0].expr
```

要：

```text
“PPI 指征判断”引用了不存在的条件或指标，请先在“判断指标”里补齐。
```

## 5. 不承诺能力提示

当输入是扫描流程图或图片时，必须提前显示：

```text
当前版本不保证从扫描流程图中还原完整流程。建议补充文字描述，或直接在编辑器中手工配置。
```

