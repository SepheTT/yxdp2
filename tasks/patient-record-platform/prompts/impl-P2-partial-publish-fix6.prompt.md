你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区中有未提交的改动，请保留。不要启停服务。

# Claude 的决定（针对 fix5 报告列出的两个 HEAD 测试冲突）

用户选择的 B 方案，改变的正是"段落结果有好有坏时（混合段落）不发布"这一行为。因此，下面两个 HEAD 测试**按新规则更新**：

1. `test_chat_review_delta_recovery.test_ref_only_keeps_all_text_and_rechecks_untouched_segment`
2. `test_composable_review_citation_recovery.test_second_semantic_rejection_does_not_get_binding_correction`

# 要求

- **先读懂每个测试原本要保护的核心意图，更新后必须仍然保护它。** 只改"混合段落时是否发布"这一条断言。例如：
  - 测试 1 原本检查"只改引用时保留全部文字，并重新核验未触及的段落"。这一点照样断言，只是最终结果改为 `published_with_notice`，并带就近标注。
  - 测试 2 原本检查"第二次语义拒绝后不再给绑定纠正机会"。这一点照样断言（不能出现额外的纠正轮次），只是结束状态改为按新规则：带标注发布；如果审核整体为 unsupported/conflict，则不发布。
- 在测试中用注释写明："2026-09-28 用户决定 B：混合段落改为标注后发布"。
- 其他 HEAD 测试不改。
- 按 fix5 的 114 个模块，加上 `offline_tests.py` 重跑。预期结果：除 fix4 已存在的 `test_agent_runtime_phase6_host_policy` 失败外，与 fix5 相同，且这两个测试通过。

# 纪律

不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。证据放到 `tasks/patient-record-platform/evidence/p2-partial-publish/fix6/`。

# 最终回复

用中文说明：两个测试的原意、更新后的断言，以及测试统计。
