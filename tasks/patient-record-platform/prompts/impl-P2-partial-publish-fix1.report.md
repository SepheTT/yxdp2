已修复，原有未提交改动保留，未启停服务或提交代码。

**根因**：`document_source_limited_explanation_service.py` 修复前第 1454–1458 行优先匹配 `partial`，将旧规则允许发布的结果误判为 `published_with_notice`；随后 `agent_controlled_excerpt_tool_service.py` 修复前第 4921–4925 行强制进入修订分支，未返回 `publication_result`。

**修复**：先执行旧发布判定；仅旧规则拒绝的 partial 进入新增路径。旧结果不再附加新字段，完整 `publication_result`（包括正文、status、hash）与 HEAD 原构造函数比较通过。新增标注发布仍放在 `publication_result` 下，附带 outcome/issues。

| 测试模块 | 修复前通过 | 修复后通过 |
|---|---:|---:|
| test_chat_answer_support_boundary | 10/12 | 12/12 |
| test_chat_delivery_fix | 7/8 | 8/8 |
| test_host_owned_notice | 4/6 | 6/6 |
| test_partial_publication | 12/12 | 10/12 |
| 新增兼容性检查 | — | 3/3 |
| offline_tests.py | 6/6 | 6/6 |

原新增测试保留 **2 项规则冲突**，未修改，由 Claude 决定：

- `test_three_outcomes_and_all_partial_axes`：要求旧可发布 partial 也变成标注发布。
- `test_json_partial_revises_once_then_publishes_with_notice`：要求旧可发布 partial 先拒绝并修订。

指定范围全部执行：修复后 **669 项，641 通过、5 失败/错误、23 跳过**。剩余包括上述 2 项冲突及修复前已有的 3 项失败；跳过为数据库相关 22 项、私有历史样本缺失 1 项。前端新增模块通过。

**每个模块的前后统计、失败原因及原始日志**均在 [fix1/RESULTS.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-partial-publish/fix1/RESULTS.md)。

**READY：本次回归修复完成；全套测试并非全绿。**