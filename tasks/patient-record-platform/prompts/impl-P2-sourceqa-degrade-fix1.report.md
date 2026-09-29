已修复病历 Source QA 的切段和 issue 处理，保留了工作区原有改动，未提交或切换分支。

- **切段顺序：**先按小节、段落、行、句拆分；仍超限时按引用出现位置切到每块最多 4 个引用，再对超长块按句号、分号、逗号或换行硬切，找不到边界就按字数切。取消了送审时的“整篇一段”回退。超过 [主线 6 段上限](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/document_source_limited_explanation_service.py:57) 时合并相邻段；合并后仍超限才因切段问题记录具体原因、跳过核验并以 `unverified_with_notice` 发布。每段 4 引用、1,200 字的限制见同文件第 58、70 行。
- **issue 处理：**指向 supported 段落、重复或格式不合规的 issue 被逐条丢弃并记入诊断；有效 issue 和核验主体结论继续使用，段落 verdict 不变。issue 本身不触发重试。
- **离线复现：**指定的 9 份正文修改后均无损拼回，每份为 2–6 段；各段为 1–4 引用、13–774 字，全部满足约束。逐题修改前后段数、每段统计及不超过 60 字的摘录在 [replay.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-degrade/fix1/replay.md)。
- **测试：**先写的失败测试修复后，病历专项 **33/33 通过**。冻结的 114 模块加 `offline_tests.py` 共运行 1,408 项：1,327 通过、62 跳过、35 错误、1 失败；失败、错误和跳过的用例身份均与 degrade 报告一致，详见 [验证记录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-sourceqa-degrade/fix1/verification.md)。

验证使用离线守卫；未调用真实模型、连接数据库或启停服务。