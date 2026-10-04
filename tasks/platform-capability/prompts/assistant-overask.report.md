已完成修复：只有影响构建内容的缺失决策才追问；合法草稿中的 `open_questions` 保留为可见备注，拒绝与候选校验继续生效。

30 题分类：13 题重复询问、16 题可默认或记录缺口、1 题真实依赖缺口。

267 项离线测试及 30 项 harness 测试通过。指定 authoring 和全套测试被沙箱端口限制阻塞，与 `origin/main` 错误一致；全套尚未验收。未改 `.env`、调用真实模型或提交。

[完整报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-asst2/tasks/platform-capability/prompts/assistant-overask.report.md)