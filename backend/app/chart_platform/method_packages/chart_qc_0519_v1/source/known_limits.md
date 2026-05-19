# Known Limits

- 0519 规则来自 Excel 表，未包含正式扣分、严重程度、单项否决配置；本包先采用保守默认值。
- `2.*` 核心制度类规则多依赖 HIS/医嘱/时间轴等系统数据。PDF 证据不足时必须返回 `insufficient_info`。
- `STD_EVALUATION_CODE` 在 Excel 中为数值字段，`1.10` 会显示为 `1.1`；规则编号必须以 `CODE` 为准。
- 本包为可发布试点资产，正式评分前需要临床和质控管理方 signoff。
