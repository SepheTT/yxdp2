# decision/v1 运行文字输入

文字仅供 `source: "user_field"` 使用。默认最多 500 字符，可用 `max_length`
声明 1–500 的更小上限。非空原文（包括前后空白和换行）保存在运行的
`general_input`、输入快照、宿主事实和本次采集上下文中。纯空白视为未填写。
这不扩展通用 AuthoringField，也不允许模型提交或覆盖使用者字段。

```json
{
  "id": "indication",
  "label": "主要适应证",
  "instruction": "填写本次明确适应证",
  "type": "text",
  "source": "user_field",
  "binding": "request.indication",
  "max_length": 500,
  "ui_section": "evaluation"
}
```

复用现有状态条件语法，文字的 `value` 表示类型、非空和长度均有效；
`incomplete` 表示未填写。也可以组合 `not` / `all` / `any`：

```json
{"state_is": "indication", "status": "value"}
{"state_is": "indication", "status": "incomplete"}
{"not": {"state_is": "indication", "status": "value"}}
```

最后一种可用于“未提供有效适应证则交人工”的门控。错误类型或超长值不能
冒充有效文字。文字不支持任何比较（包括相等、属于列表）、数值计算、
取分引用、缺失默认值，或其他状态条件；不对文字进行病种推断。

`ui_section` 是可选的输入展示元数据：`evaluation`（及未声明）进入
“先填本次评价”，`costs` 进入默认折叠的“费用比较（可选）”。分组不猜测
字段编号、名称、单位或章节名；`group` 原样保留为规则章节信息。费用仍可
不填，其缺失如何影响总分由规则决定。具体业务包的文字迁移和三项费用
定义由后续规则包修订完成。

旧 boolean 包与已有事实快照继续按原类型读取。boolean 改为 text，或改变
文字长度上限，都会改变输入签名；旧快照须重新试跑，不自动转换为文字。
