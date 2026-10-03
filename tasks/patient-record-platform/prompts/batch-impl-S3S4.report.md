S3/S4 已完成，**READY（限本轮后端切片）**：逐项台账、失败继续、正式续跑/取消、有限长批预算与 janitor 保护已接入。

测试：批量 42、V2 538、general_task 5、相关回归 37 项通过；skill_run 152 项通过，唯一失败已在 main 独立复现，无新增失败。

[实施报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planC/tasks/patient-record-platform/prompts/batch-impl-S3S4.report.md)

未提交、未调用真实模型、未写主库；`.env` 和 `material_blocks/runtime.py` 未改。