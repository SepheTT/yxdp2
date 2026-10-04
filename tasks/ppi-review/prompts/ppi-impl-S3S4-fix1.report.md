**READY（本次回归修复）**：16 项已消除。PG 根因是 Settings 缓存残留 live 配置；fixture 已显式建立 mock 环境并清理缓存。节点安全投影、构建/编辑和端点清单已补齐，未弱化断言。

最终全套：

- 分支：11,636 项；`origin/main`：11,568 项。
- 双方均 **90 failures、272 errors、66 skipped**；失败名单及原因无差异。
- 用例净增 68：PPI 新增 72，未同步 #626 的用例差异为 −4。

[完整差异与验证证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppi/tasks/ppi-review/ppi-S3S4-fullsuite-comparison.md)。未改 `.env`，未调用真实模型，未提交。