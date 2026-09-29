已更新两个指定测试，保留了各自原本保护的行为：

- [引用修订测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_chat_review_delta_recovery.py:27)：仍核验只改引用时文字不变、未改段落重新受审；混合结果现断言为 `published_with_notice`，且未核实段落有就近标注。
- [第二次语义拒绝测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_composable_review_citation_recovery.py:216)：仍核验没有额外绑定纠正轮次；混合结果带标注发布，整体 `unsupported/conflict` 仍不发布。

按 fix5 相同的 114 个模块及 `offline_tests.py` 离线重跑：**1406 项，1325 通过、62 跳过、35 错误、1 失败**。两个指定测试均通过；错误和跳过的用例身份与 fix5 相同，唯一失败是 fix4 已存在的 host policy 用例。日志与逐项结果见 [fix6 证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-partial-publish/fix6/findings.md)。未提交，原有工作区改动已保留。