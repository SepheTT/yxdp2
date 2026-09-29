你是资深全栈工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区中有未提交的改动，请保留。不要启停服务。

# 问题：主系统 chat 回归

完成 `impl-P2-partial-publish` 任务后，Claude 在沙箱外跑了后端全量测试，并与基线对比，新增了以下失败（都是 `KeyError: 'publication_result'`）：

- `backend/tests/unit/test_chat_answer_support_boundary.py:66`：`AnswerSupportBoundaryTests` 与 `JoinedReadingAnswerSupportBoundaryTests` 的 `test_direct_and_partial_preserve_original_candidate_and_review`
- `backend/tests/unit/test_chat_delivery_fix.py:38`：`HostStatusTests.test_mixed_actual_tool_review_publication`
- `backend/tests/unit/test_host_owned_notice.py:23` 和 `:27`：`HostNoticeTests` 的两个测试

这些测试覆盖的都是**原本应该正常发布**的情形：`answer_support` 为 direct 或 partial、有 host notice、实际工具审核发布。现在 `step(action=review)` 的返回里不再包含 `publication_result`。这说明主线原来"已核实发布"的路径被改坏了，或者返回结构被改了。

`impl-P2-partial-publish.report.md` 里说"知识库原有测试全部通过"，但这几个模块显然没有运行。

# 要求

1. 找到根因，写明"文件:行号"：是哪一处改动使这些路径不再返回 `publication_result`。
2. 修复，要求：
   - 原来能发布的情形，行为和返回结构**与修改前完全一致**（`publication_result.publication` 中的 status、body_markdown 等不变）；
   - 新增的 `published_with_notice` 只作用于原来被拒绝发布、整体为 partial 的那一类，而且返回结构同样放在 `publication_result` 下，同时额外带上 outcome 和 issues。
3. **不要修改上面这些测试来迁就代码。** 如果某个测试确实与用户选定的新规则冲突，单独列出来说明原因，由 Claude 决定。
4. 运行以下测试并报告结果：
   - 上面列出的全部测试模块；
   - 其他所有以 `test_chat_`、`test_host_`、`test_document_source_`、`test_agent_controlled_excerpt` 开头的模块，以及 `test_source_qa*`；
   - `impl-P2-partial-publish` 新增的测试；
   - 病历隔离测试 `offline_tests.py`；
   - 命令：`PYTHONPYCACHEPREFIX=/tmp/pycache-prp PYTHONPATH=$PWD/backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.<module>`。如有测试因需要端口或数据库而跳过，请说明。
5. 在 `evidence/p2-partial-publish/fix1/` 中列出每个模块在修复前后的通过数。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。
- MiniMax 永久禁用。

# 最终回复

用中文说明：
- 根因；
- 修复内容；
- 与新规则有冲突的测试（如有）；
- 各测试模块的统计。
