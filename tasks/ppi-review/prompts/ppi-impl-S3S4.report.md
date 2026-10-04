已实现两处 S1 修正及 S3/S4，未修改 `.env`、调用真实模型或提交。

注射支/瓶按每次消耗整容器向上取整：40mg、1 支、30mg qd 算 **1 天**，余量不跨次使用。

- 离线专项与 V2/目录回归：**264/264 通过**。
- 17 项 PG 用例未执行：沙箱拒绝数据库连接；完整套件也被 Redis bind 阻断。
- 旧引擎 5 项不通过，与 HEAD 基线复跑一致。

[实施报告及沙箱外复跑命令](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppi/tasks/ppi-review/prompts/ppi-impl-S3S4.report.md)

**NOT READY：待补 PG 验收。**