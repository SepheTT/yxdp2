**READY（本次修复）**：原 22 项已全部消除。完整测试：分支 11,376 项，基线 11,362 项；原始差分仍有 3 项，均已在基线复现为 hash 碰撞或时间戳误判。

[完整失败清单与差分](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planA/tasks/platform-capability/prompts/catalog-CDE-fix2-fullsuite.txt)

全部 **(b) 决策**如下，15 项逐项映射见[裁决报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-planA/tasks/platform-capability/prompts/catalog-impl-CDE-fix2.report.md)：

- 工具保存/继承 2 项：补启用 flags（§3.2、§4）。
- 外部操作 5 项：补真实 active actor（§3.2、§4）。
- Phase5 PG 5 项：补隔离 users 夹具（§3.2、§4）。
- V1→V2 1 项：补 actor、flags、就绪资源（§3.2、§4）。
- 目录 endpoint 1 项：直接调用时显式传入 conn（§4）。
- 材料模板 1 项：未知来源拒绝、隐藏 trial、单开关不能替代精确验收（§3.1、§3.2、§7.2）。

`clinical_case/table_batch` 保持导入、物化接受；是否禁止旧包重导入仍待确认。写入门禁保留，未改 `.env`、未调用真实模型、未提交。