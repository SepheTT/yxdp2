已完成：[batch-check-plan.v1.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planC/tasks/patient-record-platform/batch-check-plan.v1.md)。

- **V2 现状**：有列表迭代、已发布子 skill 调用和独立报告保存；缺就诊类型、子绑定、失败继续及正式逐项恢复。600 秒预算也阻断 50 份串行。
- **推荐**：skill 页按钮发起固定 V2 组合，落实已确认的 workflow 方向，避免另建批量循环。
- **六个切片**：类型版本、子启动冻结、逐项保存、恢复预算、汇总导出、前端及真实验收。
- **骨架差异**：没有现成问题分类、科室/日期筛选或批量 Excel；当前样板仍为 `trial`，L7 完成状态本轮未核实。

**READY：计划完成。** 仅新增该文档，未改代码、测试或数据库，未调用模型、未提交。