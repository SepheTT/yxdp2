# fix5 离线实现与验证

## 根因与处理

- Q10：旧的新增门禁只允许 `unknown` 混合段落，导致一段 `unsupported` 拖住四段已支持内容。保留 HEAD 版 `review_allows_publication` 的 `verified` 路径；整体 `unsupported/conflict`、越界或无效审核不发布。其余来源支持为 `partial` 或存在非 supported 段落的有效审核，有至少一段 supported 时为 `published_with_notice`。`unsupported/unknown` 保留原文并就近显示审核 reason；`conflict` 不进入正文，原编号不重排，问题列表明确写「与原文矛盾，未显示」。审核后仍只修订一次。
- Q18：病历审核是一次同步调用，服务端只有当前一份 candidate 和 evidence。模型回显两个哈希不会增加安全性，且一次抄写错误会误拒绝。病历工具允许省略哈希字段；若返回，服务端也忽略其值，并将本次冻结的 `candidate_hash/evidence_hash` 注入后交给未改动的主线 `_validated_review`。主线 `document_source_quote` 工具协议未修改。
- 主系统 chat 的结果卡片与病历答案卡片均在未核实段落旁显示 reason，冲突段落只显示在问题列表。病历 `answer_body` 也保存就近标注，公开段落列表排除 conflict。

## 测试

先写的 fix5 用例复现了 Q10 混合拒绝、conflict 混合拒绝和模型错误哈希拒绝；修复后 6/6 通过。旧规则可发布结构沿现有 HEAD 对照测试保持一致。前端 `ControlledExcerptLiteralDisplay.dom.test.tsx`、`PartialPublication.test.tsx`、`DocumentGroundedAnswer.test.tsx`（34/34）、`PatientRecordAnswer.test.tsx` 均通过；`tsc --noEmit` 与 `git diff --check` 通过。

最终代码快照按 fix3 `affected-modules.txt` 的 63 个模块、全部病历模块及 fix5 新模块去重后运行 114 个模块，另运行 `offline_tests.py`：**1406 run、1323 passed、62 skipped、3 failures、35 errors**。`offline_tests.py` 为 6/6。逐模块结果见 `results.json`、`logs/` 和 `all-modules.txt`。与 fix4 比较，35 个 error 和 62 个 skip 的身份完全一致；新增 6 项全部通过。3 个 failure 中，1 个 `test_agent_runtime_phase6_host_policy` 是 fix4 已有失败；以下 2 个是新规则与 HEAD 原有断言冲突，未修改 HEAD 测试：

1. `test_chat_review_delta_recovery.test_ref_only_keeps_all_text_and_rechecks_untouched_segment`：旧断言要求混合语义审核不发布，新规则会带提示发布。
2. `test_composable_review_citation_recovery.test_second_semantic_rejection_does_not_get_binding_correction`：旧断言要求第二次语义拒绝后关闭，新规则允许带提示发布路径继续。

未调用真实模型、连接数据库、启停服务、读取 `.env` 或金标目录；未 commit 或切换分支。因而本记录证明离线契约与展示，不声称 Q10/Q18 已经真实模型重跑通过。
