**READY：修复已完成，未提交。**

- 共享 schema 与提示词已对齐：reason ≤60 字、recommendation ≤40 字，合理时允许空建议；要求最短必要引用、不复述处方事实。
- V2 注册表、编译校验器及 PPI judge 均支持 8192，最低值仍为 200。
- 定向 **254 项全通过**，含导入、完整预览与发布证明。
- backend 全量 **11,684 项**；与 origin/main 相比新增失败 **0**。双方均有既有 90 failures、272 errors、66 skipped。

未修改 `.env`、未调用真实模型、未 commit。旧版本需重新导入。编辑器仍有旧 HTML 上限 4096，不限制导入或执行，已记录于报告。

[详细报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppifix3/tasks/ppi-review/prompts/ppi-output-budget.report.md)