已修复。6 项指定失败均属 **(b)**，没有 **(c)** 类测试需要 Claude 决定。

| 失败测试 | 原因与处理 |
|---|---|
| `test_partial_publishes_with_notice` | 只有任务完成度 partial，并非证据不足；恢复 HEAD 拒绝断言。 |
| `test_partial_revision_publishes_and_finishes_qfo` | 同样误把任务未完成当成证据不足；恢复 HEAD 关闭 QFO 的断言。 |
| `test_bounded_statement_is_frozen_before_review_with_substantive_partial_answer` | HEAD 允许发布，却新增了强制修订断言；恢复原断言。 |
| `test_current_host_coverage_binds_review_and_exhaustive_absence_cannot_publish` | `source_text` 已获支持，应该正常发布；恢复按 basis 判断。 |
| `test_non_json_review_distinguishes_negative_fact_read_gap_and_whole_source_absence` | 同上，发生于非 JSON 审核路径。 |
| `test_partial_support_downgrades_completeness` | 新增测试错误要求已核实的部分回答降级并附标注；改为验证原样返回、无需修订。 |

另修复一处 **(a)** 实现问题：禁止混合段落中的 `unsupported/conflict` 通过标注发布；保留 `unknown` 等未被否决的证据不足路径。`review_allows_publication` 与 HEAD 完全一致。

完整验证覆盖 **63 个受影响模块＋全部病历模块，去重 112 个模块，再加 offline_tests.py**：

- 运行 **1395** 次：**1314 通过，62 跳过**。
- 剩余 **3 项基线原有错误、33 项环境阻塞记录**（含测试类初始化失败）。
- 无无法解释的新增失败。
- fix1 三个保护模块：**12/12、8/8、6/6**。

[完整逐模块统计与基线差异](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-partial-publish/fix3/test-statistics.md) · [归因、修复及验证限制](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-partial-publish/fix3/findings.md)

未连接数据库、调用真实模型、启停服务、读取 `.env` 或金标目录；未提交或切换分支。
