# DecisionTree Expression Builder 草图

状态：Phase 0 草案

## 1. 目标

医生不写 JSON 表达式。

Editor 要把：

```json
{
  "or": [
    {"gte": [{"var": "sup_major_risk_factors.count_true"}, 1]},
    {"gte": [{"var": "sup_minor_risk_factors.count_true"}, 2]}
  ]
}
```

展示成医生能理解的规则：

```text
满足以下任一条件：
  1. SUP 主要高危因素 命中数量 ≥ 1
  2. SUP 次要高危因素 命中数量 ≥ 2
```

## 2. UI 结构

```text
Condition: PPI 有指征

[ 任一条件满足 v ]

  Row 1:
    [SUP 主要高危因素.count_true v] [≥ v] [1]

  Row 2:
    [SUP 次要高危因素.count_true v] [≥ v] [2]

[+ 添加条件]
[+ 添加分组]

预览：
满足任一：主要高危因素 ≥1，或次要高危因素 ≥2。
```

## 3. 节点类型

Expression Builder 只允许这些节点：

| 节点 | UI |
|---|---|
| `and` | “全部满足”分组 |
| `or` | “任一满足”分组 |
| `not` | “不满足” |
| `gte` | ≥ |
| `gt` | > |
| `lte` | ≤ |
| `lt` | < |
| `eq` | 等于 |
| `var` | 从 criteria / evidence_groups / state_variables 下拉选择 |
| literal number/string/boolean | 输入框 |

不允许：

- 任意 JS/Python 表达式
- 自由文本条件
- 未注册变量

## 4. 变量来源

可选变量来自：

- `criteria[].id`
- `evidence_groups[].id + aggregation output`
- Phase 未来：`state_variables[].id`

例子：

| UI label | 内部 var |
|---|---|
| SUP 主要高危因素命中数 | `sup_major_risk_factors.count_true` |
| SUP 次要高危因素命中数 | `sup_minor_risk_factors.count_true` |
| 有消化道出血信号 | `history_gi_bleeding.value` |

## 5. Validator

保存 condition 时必须校验：

- operator 合法。
- var 存在。
- literal 类型与 operator 匹配。
- 分组不能为空。
- 嵌套深度 V1 限制为 3 层，防止医生陷入复杂规则树。

## 6. PPI 示例

医生操作：

1. 新建条件：`ppi_indicated`
2. 选择“任一条件满足”
3. 添加 Row 1：`SUP 主要高危因素命中数` `≥` `1`
4. 添加 Row 2：`SUP 次要高危因素命中数` `≥` `2`
5. 保存

系统生成：

```json
{
  "id": "ppi_indicated",
  "expr": {
    "or": [
      {"gte": [{"var": "sup_major_risk_factors.count_true"}, 1]},
      {"gte": [{"var": "sup_minor_risk_factors.count_true"}, 2]}
    ]
  }
}
```

