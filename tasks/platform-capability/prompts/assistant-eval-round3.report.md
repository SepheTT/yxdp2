已完成限定修复，报告含逐项分类表：[assistant-eval-round3.report.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-asst3/tasks/platform-capability/prompts/assistant-eval-round3.report.md)。

- 核对全部 46 个失败；8 题标为 `needs template`，保留在分母中。
- 旧 transcript 修正计分后为 **58/100**；这是离线重评，**≥80% 尚待真实重跑验证**。
- Harness 35 项通过；authoring 和全量仍有 main 既有失败。唯一新增失败是时间戳误命中，已在 main 复现。

未改 `.env`、未调用真实模型、未新建模板、未提交。