已按你确定的口径完成 fix2。

- [两个测试](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/tests/unit/test_partial_publication.py:21)已修改：旧规则允许的 partial 结果断言为 `verified`，并与保存的 HEAD 发布结构完整对比；JSON 修订测试改由实际绑定出的 `support_assessment=partial` 驱动。
- [实现](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/document_source_limited_explanation_service.py:1452)需要一处收紧：旧规则仍先判定；新标注发布只考虑依据不足或段落未通过核验，单纯完成度字段不匹配不再放行。
- fix1 所说的三项既有失败已核对：两项 `test_search_kb_accepts_*` 直接列在早期基线；`test_storage_key_only_pdf_pending_uses_pdf_placeholder` 见 fix1 修复前日志，HEAD 测试和实现也保留相同失败条件。**未在 HEAD 另行重跑**。
- 指定离线回归共 **669 项：643 通过、1 失败、2 错误、23 跳过**；剩余失败／错误正是上述三项。前端 `PartialPublication.test.tsx` 通过。逐模块日志和核对依据见 [fix2/RESULTS.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-partial-publish/fix2/RESULTS.md)。