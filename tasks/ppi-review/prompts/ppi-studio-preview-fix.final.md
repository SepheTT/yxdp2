已修复，**READY（本次修复）**：

- 发布路由/健康资格失败返回清晰的 422。
- 预览与正式运行统一规范定义哈希，真实修改仍报漂移。
- 已验证完整预览 → 证明认可 → 发布 → 正式运行成功，未放宽发布门。

定向 86 项通过。全量分支 11,667 项、main 11,663 项；双方失败名单一致，均有 90 failures、272 errors、66 skipped，**无新增失败**。

[详细报告](tasks/ppi-review/prompts/ppi-studio-preview-fix.report.md)

未改 `.env`、未调用真实模型、未提交。