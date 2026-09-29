# 主系统 chat partial 发布回归修复

结论：目标回归已修复；全套测试并非全绿，保留 2 项规则冲突断言及 3 项修复前已有失败。READY（本次修复）；冲突测试交 Claude 决定，不修改原测试。

## 根因及修复

修复前 backend/app/services/document_source_limited_explanation_service.py:1454-1458 先检查任意 partial 字段，只有非 partial 才调用旧发布判定。因此旧规则允许的 support_assessment=complete / answer_support=partial / task_completeness=partial 被误分为 published_with_notice。
修复前 backend/app/services/agent_controlled_excerpt_tool_service.py:4921-4925 随即在首次审核抛出 limited_explanation_partial_revision_required，进入 candidate_rejected_revision_available 分支，并未执行构造 publication_result。direct 子情形正常；同一个测试在 partial 子情形失败，不能解读为所有 direct 都坏了。

另一个兼容问题：构造 publication 时对旧结果也加入 outcome/issues/diagnostics，导致 publication_hash 和返回字段改变；_terminal 又无条件加入 outcome/issues。

当前修复：
- document_source_limited_explanation_service.py:1456 先调用旧 review_allows_publication，原来允许的结果保持 verified；只有原来拒绝且满足新增 partial 限制的结果才 published_with_notice。
- 同文件 :1677、:1699 仅对 published_with_notice 添加新字段。旧 publication 及完整 publication_result 与 HEAD 构造器比较相等，包括 status、body_markdown、review、引用、hash。
- agent_controlled_excerpt_tool_service.py:2651 同样只对新分支附加 outcome/issues；原结果结构恢复。新增路径仍位于 publication_result 下，也保留工具顶层的 outcome/issues。
- 首次 partial 修订门位于当前 agent_controlled_excerpt_tool_service.py:4924，现在只命中旧规则拒绝的 partial。

生产改动仅上述两个文件的分类、字段附加逻辑。新增 test_partial_publication_fix1，未改用户列出的测试或 test_partial_publication。其他既有未提交内容保留。未 commit、切换分支、启停服务、连接数据库、调用真实模型、读取 .env 或金标。

## 测试统计

每个模块独立 Python 进程。数字格式：通过 / 总数；失败、错误、跳过另列。所有 before 都在生产修复前测得。fix1 新测试的初版对照适配器有问题（HEAD 函数不接受 diagnostics），原日志保留于 harness-draft，不作为有效 before；修正适配器后运行 3/3，通过数不伪称修复前已测。

| 模块 | 修复前通过/总数 | 修复后通过/总数 | 修复后失败/错误/跳过 |
|---|---:|---:|---:|
| offline_tests | 6/6 | 6/6 | 0/0/0 |
| test_agent_controlled_excerpt_native_service | 40/40 | 40/40 | 0/0/0 |
| test_chat_answer_support_boundary | 10/12 | 12/12 | 0/0/0 |
| test_chat_artifact | 21/21 | 21/21 | 0/0/0 |
| test_chat_artifact_knowledge_grounding | 41/41 | 41/41 | 0/0/0 |
| test_chat_content_work_context_service | 6/6 | 6/6 | 0/0/0 |
| test_chat_delivery_fix | 7/8 | 8/8 | 0/0/0 |
| test_chat_evidence_display_service | 15/15 | 15/15 | 0/0/0 |
| test_chat_inline_artifact_service | 21/21 | 21/21 | 0/0/0 |
| test_chat_message_knowledge_source_service | 45/45 | 45/45 | 0/0/0 |
| test_chat_model_reference | 7/7 | 7/7 | 0/0/0 |
| test_chat_model_reference_pg | 0/4 | 0/4 | 0/0/4 |
| test_chat_rank_fusion | 5/5 | 5/5 | 0/0/0 |
| test_chat_reference_retrieval | 7/7 | 7/7 | 0/0/0 |
| test_chat_referenced_files | 22/23 | 22/23 | 1/0/0 |
| test_chat_release_candidate | 6/6 | 6/6 | 0/0/0 |
| test_chat_review_conversation_input | 8/8 | 8/8 | 0/0/0 |
| test_chat_review_delta_recovery | 7/7 | 7/7 | 0/0/0 |
| test_chat_review_recovery | 10/10 | 10/10 | 0/0/0 |
| test_chat_review_revision_binding | 4/4 | 4/4 | 0/0/0 |
| test_chat_skill_tool | 33/35 | 33/35 | 0/2/0 |
| test_chat_tools_kb_receipts | 14/14 | 14/14 | 0/0/0 |
| test_chat_visible_citation_audit | 13/13 | 13/13 | 0/0/0 |
| test_document_source_anchored_reading | 17/17 | 17/17 | 0/0/0 |
| test_document_source_continuations | 13/13 | 13/13 | 0/0/0 |
| test_document_source_coverage_figures | 2/2 | 2/2 | 0/0/0 |
| test_document_source_json_review | 16/16 | 16/16 | 0/0/0 |
| test_document_source_limited_explanation_service | 25/25 | 25/25 | 0/0/0 |
| test_document_source_quote_publication_service | 33/33 | 33/33 | 0/0/0 |
| test_document_source_reading_service | 31/31 | 31/31 | 0/0/0 |
| test_document_source_relation_guard | 4/4 | 4/4 | 0/0/0 |
| test_document_source_retrieval_service | 18/33 | 18/33 | 0/0/15 |
| test_document_source_run_recovery | 25/25 | 25/25 | 0/0/0 |
| test_document_source_session_linearization | 0/3 | 0/3 | 0/0/3 |
| test_host_bound_review_decisions | 11/11 | 11/11 | 0/0/0 |
| test_host_owned_notice | 4/6 | 6/6 | 0/0/0 |
| test_partial_publication | 12/12 | 10/12 | 2/0/0 |
| test_partial_publication_fix1 | —（新增） | 3/3 | 0/0/0 |
| test_source_qa_admission_relevance | 5/5 | 5/5 | 0/0/0 |
| test_source_qa_answer_fidelity | 5/5 | 5/5 | 0/0/0 |
| test_source_qa_common_reserves | 8/8 | 8/8 | 0/0/0 |
| test_source_qa_contract | 18/18 | 18/18 | 0/0/0 |
| test_source_qa_default_config | 3/3 | 3/3 | 0/0/0 |
| test_source_qa_evidence_boundary | 9/10 | 9/10 | 0/0/1 |
| test_source_qa_parent_siblings | 10/10 | 10/10 | 0/0/0 |
| test_source_qa_progress | 5/5 | 5/5 | 0/0/0 |
| test_source_qa_retrieval | 8/8 | 8/8 | 0/0/0 |
| test_source_qa_structure | 5/5 | 5/5 | 0/0/0 |

| 前端新增模块 | 修复前 | 修复后 |
|---|---|---|
| PartialPublication.test.tsx | 通过 | 通过 |

同口径 666 项：修复前 635 通过、1 断言失败、7 错误、23 跳过；修复后 638 通过、3 断言失败、2 错误、23 跳过。另加 fix1 新测试 3/3，修复后总计 669 项、641 通过。前端按模块统计，不混入 Python 项数。offline_tests.py 的 6 项已计入总数。git diff --check 通过。

新兼容性测试从记录于 baseline-head.txt 的 HEAD 提取旧 builder / _terminal，保存在 legacy_builder.py / legacy_terminal.py，以当前确定性 fixture 运行旧函数和修复函数，比较完整 publication_result 与顶层字段集合。覆盖 v20/v21 direct/partial 和 host notice direct/partial/none；另验证旧拒绝 partial 经修订后发布及提交前校验。该证据验证代码契约，不声称真实模型或数据库验收。

## 与本次规则冲突（保留原测试，由 Claude 决定）

1. test_partial_publication.PublicationPolicy.test_three_outcomes_and_all_partial_axes，第 28 行：前一行已明确断言旧 review_allows_publication 为 True，随后却要求 published_with_notice。与“原来能发布的行为不变；新状态仅作用于原拒绝的 partial”冲突。
2. test_partial_publication.ChatRevision.test_json_partial_revises_once_then_publishes_with_notice，第 136 行：全部段落 supported、仅 answer_support=partial 的旧可发布候选，被要求先拒绝并修订。修复后立即正常发布，这是本次明确要求的行为。

## 修复前后相同的其他失败

- test_chat_referenced_files.TestMaterializeSnapshotsBudget.test_storage_key_only_pdf_pending_uses_pdf_placeholder：期待“PDF 正在后台解析中”，实际空字符串。
- test_chat_skill_tool.TestExecutorSignatureCompat.test_search_kb_accepts_context_none
- test_chat_skill_tool.TestExecutorSignatureCompat.test_search_kb_accepts_no_context
  后两项 patch 的 app.llm.chat_tools._get_readable_kb_doc_ids 不存在。

这些不属于本次 publication_result 回归；未扩大修复范围。

## 跳过和执行约束

前后相同：22 项数据库测试跳过（chat_model_reference_pg 4、document_source_retrieval_service 15、document_source_session_linearization 3）；source_qa_evidence_boundary 1 项因私有历史样本缺失跳过。无端口类跳过。

guard/sitecustomize.py 在 unittest 导入前禁用测试包自动服务启动，强制 mock/test mode，禁止数据库连接及连接池启动；阻断 socket connect/bind/DNS、子进程及 .env/金标打开。数据库和网络入口以 SkipTest 阻断，未建立连接。指定 unittest 命令保留，PYTHONPATH 额外加入 guard；guard 还加入 scripts 路径，以支持仓库测试对脚本的裸导入。最初 limited_explanation 模块缺 scripts 导入路径，修正 runner 后在生产修复前重跑成功，最终统计使用该结果。

复现整套：

    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evidence/p2-partial-publish/fix1/run_suite.py after

单模块：

    PYTHONPYCACHEPREFIX=/tmp/pycache-prp PYTHONPATH="$PWD/tasks/patient-record-platform/evidence/p2-partial-publish/fix1/guard:$PWD/backend" /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_chat_answer_support_boundary

原始输出及逐项跳过原因见 before/*.log、after/*.log；机器可读统计见同名 JSON。前端命令为 frontend 目录下 node --import tsx src/components/chat/PartialPublication.test.tsx。

Now：本次回归修复与指定离线验证已完成。
Later：Claude 决定两个冲突断言；既有三项失败另行处理。
Not needed：改检索、模型策略、数据库、服务或扩展平台协议。
