S1、S2 已实现，未提交。完整文件清单与验证记录见[实施报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planC/tasks/patient-record-platform/prompts/batch-impl-S1S2.report.md)。

- **V2 类型与组合**：修改 registry/service/executors，新增固定组合定义；`encounter`、`list<encounter>` 保留对象，最多 50 项、串行，错误 pin 拒绝，不回退最新版本。
- **启动与冻结**：新增 `encounter_skill_run_launch`，两条单次入口共用事务绑定。每个 child 独立创建 general_run/binding，保留原始输入和材料计划；权限或内容变化在 runtime 前拒绝。新版发布后，已冻结 child 仍使用原 pin，成功项不能被重置执行。
- **边界**：沿用既有编译／发布证明门槛；未改报告算法或 `material_blocks/runtime.py`。

测试：离线合同 **5/5**、定向 PG 与回归 **57/57** 通过。四组指定回归中，workflow **538**、general_task **5** 全通过；skill_run 的 **1 failure**、patient_record 的 **22 errors／2 skips** 均与修改前一致，**没有新增失败**。

S3–S6 的整批预冻结、账本、恢复、汇总／Excel、UI 均延后。未调用真实模型、未写主库；期间 main 的报告算法更新未合入本工作树。**READY（仅 S1/S2）。**