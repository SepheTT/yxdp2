# Known Limits

- 0519 规则来自 Excel 表，未包含正式扣分、严重程度、单项否决配置；本包先采用保守默认值。
- Excel `检查规则` 为空的规则会以 `source=rule_table_default` 直出通过，并在结论中标注未实际核查。
- 运行时质控要求以 Excel `检查规则` 为准；`NAME` 仅作为 `rule_title`/来源标题保留，不作为可执行判定规则。
- Excel `检查字段` 到病历文书 role 的映射见 `source/check_field_mapping_audit.json`；未知映射只能回退到规则组既有 selectors。
- `2.*` 核心制度类规则多依赖 HIS/医嘱/时间轴等系统数据；运行内部可保留 raw `insufficient_info` 供诊断，公开 0519 结果会投影为 `issue/result=0`。
- `STD_EVALUATION_CODE` 在 Excel 中为数值字段，`1.10` 会显示为 `1.1`；规则编号必须以 `CODE` 为准。
- 本包为可发布试点资产，正式评分前需要临床和质控管理方 signoff。
