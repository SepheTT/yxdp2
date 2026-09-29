你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`，分支：`feat/patient-record-center-phase1`。工作区中有未提交的改动，请保留。不要启停服务。

# 问题

fix2 之后，Claude 在沙箱外跑了后端全量测试（10973 项），与基线对比，**新增了以下失败**：

- ERROR `test_document_evidence_recognition.RecognitionTests.test_partial_publishes_with_notice`
- ERROR `test_agent_composable_completion_loop.ComposableCompletionLoopFixedTests.test_partial_revision_publishes_and_finishes_qfo`
- FAIL `test_composable_terminal_delivery.TerminalDeliveryHostTests.test_bounded_statement_is_frozen_before_review_with_substantive_partial_answer`
- FAIL `test_composable_delivery_boundary.DeliveryStateTransitions.test_current_host_coverage_binds_review_and_exhaustive_absence_cannot_publish`（basis='source_text'）
- FAIL `test_composable_delivery_boundary.DeliveryStateTransitions.test_non_json_review_distinguishes_negative_fact_read_gap_and_whole_source_absence`（basis='source_text'）
- FAIL `test_patient_record_sourceqa_enhanced_runtime.ReviewBinding.test_partial_support_downgrades_completeness`

fix1 修掉的 `test_chat_answer_support_boundary`、`test_chat_delivery_fix`、`test_host_owned_notice` 目前都通过，**修改时不能让它们再出问题**。

根源在于：前两轮每次只跑了自己圈定的几个模块。

# 规则（Claude 已定，不变）

1. 旧规则（HEAD 版 `review_allows_publication` 及其各调用点）允许发布的结果，一律按原样发布，返回结构与 HEAD 完全一致，不附加标注，也不强制修订。
2. `published_with_notice` 只用于旧规则会拒绝、并且拒绝原因是"依据不足"的情况，即 `support_assessment=partial`，或者存在未通过核验的段落但没有被否决。
3. `unsupported`、`conflict`、无依据、越界、审核无效：维持原样，不发布。

# 要求

1. 先写出**完整的受影响测试集合**：用 grep 找出 `backend/tests` 中所有引用了 `review_allows_publication`、`review_publication_outcome`、`published_with_notice`、`publication_result`、`limited_explanation`、`composable`、`answer_support`、`support_assessment` 的测试模块。把清单写进 `evidence/p2-partial-publish/fix3/affected-modules.txt`。
2. 逐个分析上面 6 项新增失败的原因。对每一项给出判断：
   - (a) 实现违反了上面的规则，需要修改实现；
   - (b) 这个测试是本任务新增或修改的，其断言与规则冲突，需要修改测试（仅限本任务新增或修改过的测试，例如 `test_document_evidence_recognition` 如果是新加的）；
   - (c) HEAD 中已有的测试与规则冲突。**这一类不要改**，列出来交给 Claude 决定。

   如何确定测试是否为新增：使用 `git diff HEAD --stat -- backend/tests`、`git log`，或 `git show HEAD:<path>` 对比。
3. 修复后，把第 1 步清单中的**全部模块**逐个运行一遍，再加上 `offline_tests.py` 和病历相关模块（`test_patient_record_*`）。报告每个模块的通过数，以及与 HEAD 基线的差异。基线失败清单在 `tasks/patient-record-platform/evidence/baseline/backend-failing-before-M1.txt`。
   - 运行方式：`PYTHONPYCACHEPREFIX=/tmp/pycache-prp PYTHONPATH=$PWD/backend /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.<module>`
   - 需要数据库或端口而无法运行的，要写明。

# 纪律

- 不调用真实模型，不连接数据库，不启停服务，不读 `.env`，不 commit，不切换分支，不读取金标目录。
- 证据放在 `evidence/p2-partial-publish/fix3/`。

# 最终回复

用中文说明：
- 6 项新增失败各自的原因及归类（a/b/c）；
- 修复内容；
- 需要 Claude 决定的 (c) 类测试；
- 受影响模块的完整测试统计。
