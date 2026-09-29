**READY：R1–R4 已修复。** 仅修改后端；未改前端、未提交或推送。

采用**读取时生成阅读视图**：历史数据立即生效，原始存储无损，M2-A 分级和 M2-B 编排不变。

前端接口字段：

- `units`：默认返回所选来源的阅读单元，按阅读顺序排列。
- `other_text`：未选来源的单元数组；附 `other_text_description`、`other_text_collapsed_by_default`。
- 表格 `related_unit_ids`：关联原块和原表格单元。
- `coordinates.can_highlight`：是否可精确框选；`location_reason` 提供依据。
- `?view=all`：返回全部存储单元。

修复对应关系：

- **R1**：扫描页正文在前，水印文字归入 `other_text`。
- **R2**：结构化表格替换重复块，保留原位置与关联。
- **R3**：扫描页移除数值未对齐误标，真实结构问题保留；电子页保留限制及文字层原值。
- **R4**：按坐标范围、换算结果和页号映射判断；兼容历史数据，横向内容不再自动降级。

测试：定向 **57/57 通过**；全量 **10,406 项**，91 failures、219 errors、63 skipped。相比基线，仅增加已知 `ps` 沙箱失败 5 项，**未知新增失败 0 项**。

[接口说明与证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m2-fixB/README.md) · [全量比对](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m2-fixB/baseline-comparison.json)