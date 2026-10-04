已修复：receipt 缺少 `origin_run_id`，导致检索成功却没有有效交付证据。已补齐身份、加入 `[G1]` 引用映射和分组检索，并将限长原始响应保存到逐项账本；证据校验未放宽。

- 五张真实条目离线回放：每张有效交付从 0 增至 12。
- 定向 203 项通过；完整 11,698 项，相比起始主线无新增失败。仍有既有 90 个 failure、272 个 error。
- 未调用真实模型、修改 `.env`、提交或部署。

[详细报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-ppicite/tasks/ppi-review/prompts/ppi-citation.report.md)

**READY：代码与离线验收完成；真实模型临床效果尚未验证。**

