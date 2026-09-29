# fix3 归因与修复

目标：保持 HEAD 原有可发布结果及返回结构，仅扩大原来因证据不足被拒绝的结果；否决、越界、无依据和无效审核继续拒绝。

## 六项新增失败

| 测试（类名见 repro.log） | 归类 | 实际输入、根因与处理 |
|---|---|---|
| test_document_evidence_recognition.test_partial_publishes_with_notice | b | HEAD 已有测试原名 test_partial_is_still_rejected，被本任务修改。fixture 的 support_assessment=complete，只有 task_completeness=partial，且没有 answer_support=partial；不是证据不足，旧门禁拒绝。恢复 HEAD 拒绝断言。 |
| test_agent_composable_completion_loop.test_partial_revision_publishes_and_finishes_qfo | b | 原名 test_failed_revision_closes_parent_qfo_without_restarting，被本任务修改。review(complete=False) 仍给 support_assessment=complete，仅任务完成度 partial。没有新增发布依据，返回终止而不是 publication_outcome。恢复 HEAD 关闭父 QFO 且不可重启的断言。 |
| test_composable_terminal_delivery.test_bounded_statement_is_frozen_before_review_with_substantive_partial_answer | b | 本任务插入了必须先修订的断言；来源事实和 bounded_read_result 均获 supported，answer_support=partial 对应 task_completeness=partial，HEAD 允许原样发布。恢复 HEAD 单次审核后发布、冻结正文的断言。 |
| test_composable_delivery_boundary.test_current_host_coverage_binds_review_and_exhaustive_absence_cannot_publish（source_text） | b | 本任务将 HEAD 按 basis 判断是否发布改为所有 basis 强制修订。source_text 是已支持的否定事实，HEAD 允许发布；恢复 HEAD 按 basis 分流，整份来源缺失推断仍不发布。 |
| test_composable_delivery_boundary.test_non_json_review_distinguishes_negative_fact_read_gap_and_whole_source_absence（source_text） | b | 与上一项同源，发生于非 JSON 审核接口。恢复 HEAD 对各 support_basis 的发布判断，保留非法 basis 校验。 |
| test_patient_record_sourceqa_enhanced_runtime.test_partial_support_downgrades_completeness | b | 整个文件未跟踪，HEAD 不存在。support_assessment=complete、所有段落 supported，answer_support/task_completeness 均 partial，旧门禁允许发布。应保留输入 completeness=answered，不强制修订、不新增 notice；改名 test_verified_partial_answer_preserves_original_result，并校验完整返回对象、passed/verified、空 issues、只有一次审核。 |

(c) 类：无。没有修改任何 HEAD 原有且与规则冲突的断言；上述前五项对应的四个测试文件均恢复到 HEAD 内容。证据：initial-test-diff.patch、head-compatibility.json、repro.log。

## 实现修复（a）

另行查明 review_publication_outcome 的新增分支允许「supported + unsupported/conflict」混合结果附标注发布，直接违反规则 3。仅收紧此分支的两项条件：证据缺口为 support_assessment=partial 或 unknown 段落；允许的段落 verdict 仅 supported/unknown，并继续要求至少一段 supported。未改 review_allows_publication，其 AST 与 HEAD 一致。

本任务新增 test_partial_publication 原先把 conflict 当成可发布内容：改用 unknown 验证提示及提交回放，并补充 unsupported/conflict 混合段落经修订后仍不能发布的回归测试。全清单测试还发现两处本任务修改的旧断言允许 unsupported 发布：test_chat_review_delta_recovery、test_composable_review_citation_recovery；恢复对应 HEAD 断言。两模块最终全部通过。

## 执行约束和可复现方式

未调用真实模型、未连接数据库、未启停服务、未读取 .env 或金标目录、未提交或切换分支。只改动 fix3-only.patch 所列已有任务文件及本目录证据；保留其他未提交工作。

affected-modules.txt 通过以下等价 grep 搜索生成（63 个模块，包含 integration）：

```sh
rg -l 'review_allows_publication|review_publication_outcome|published_with_notice|publication_result|limited_explanation|composable|answer_support|support_assessment' backend/tests --glob '*.py' | sort
```

加入全部 53 个 test_patient_record_* 模块，去重后 112 个模块，再运行既有 tasks/patient-record-platform/evidence/p2-sourceqa-trial/offline_tests.py，共 113 个运行条目。offline_tests.py 是运行器，其默认执行 test_patient_record_sourceqa_isolation，统计中这 6 项有一次额外运行。

每模块独立进程顺序运行，使用用户指定的 venv、python -m unittest、PYTHONPYCACHEPREFIX=/tmp/pycache-prp 和 backend 路径。额外在 PYTHONPATH 最前加入 guard/sitecustomize.py：绕过会启动 Redis/初始化数据库的测试包 bootstrap，启用 test/mock 模式，拦截数据库连接、网络连接/监听、子进程及私密输入读取。此隔离层仅存于证据目录，没有修改项目测试设施或应用运行配置。run_all.py 是完整命令实现。

两个独立模块缺少 scripts 导入路径（ModuleNotFoundError）；在补充 scripts 路径后分别通过 25/25、2/2。未修改生产导入代码；初次日志保存在 *.first.log / *.first.json，重跑命令在 rerun.py。另两次重跑用于验证恢复的测试断言。

基线使用用户指定的 backend-failing-before-M1.txt，只比较失败身份。该文件没有完整 HEAD 逐模块通过数，且病历新增模块不属于 M1 前基线，不能声称已经执行同环境 HEAD 全量对照。逐模块统计与不一致项见 test-statistics.md；results.json 为首次完整执行，final-results.json 合入必要复验。
