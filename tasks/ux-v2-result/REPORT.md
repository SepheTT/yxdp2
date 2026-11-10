# 结果页与创建页体验修复

状态：7 项实现、相关测试、隔离浏览器复核及后端全量基线逐项对照已完成；全量存在基线失败，尚未完成 Claude 复审。未提交、未合并。

分支 `fix/v2-result-ux`，起点 `8fd4033b1`。范围仅为本次 7 项问题及同页直接相关的用词、重复和版本号误导。

## 完成条件与边界

- 检查类批量行的结论与分组同源；“有问题 / 需人工 / 未完成 / 正常”统一。作者自定义结论与旧表格结论保留。
- 未完成摘要使用平台记录的失败原因，不再把未采用回答的推理当成未完成原因。
- 相同未完成原因合为一张卡片；对象与方面可展开，原回答与出处仍可查。
- 已生成、已试跑、已发布状态按保存事实恢复；内容未变时查看原版本，修改后才生成下一版。
- 补跑只计可能通过重试完成的对象；明确的资料容量不足单独说明。
- 不调用真实模型，不修改业务库，不重启或切换服务，不改已保存判断与证据，不提交。

## 逐项结论

| 问题 | 已核实的因果链 | 本次处理 |
| --- | --- | --- |
| 1 结论与分组矛盾 | `_legacy_summary` 用旧问题列表推断整份结论，无法表达检查台账中的人工结论；原分组又优先把所有部分完成行归为未完成 | 对实际检查结果标记展示分支，统一由 `result_completion` 决定分组，再用同一分组生成结论列：有问题优先，其次需人工，其次未完成，再正常。已有问题/需人工时，摘要仍保留未完成数量和原因。作者自定义展示、旧表格判断和无逐项清单的问答不进入新覆盖分支 |
| 2 未完成原因不清 | `pending_reason` 和完成情况投影取未采用条目的 `reason`，把回答推理变成执行失败原因 | 按保存的失败代码映射大白话，按每项首要原因归并计数；容量不足优先，未知原因使用明确的通用未完成说明。附加失败原因和原回答留在展开详情，不重复计项 |
| 3 不可用汇总报告 | 支持门槛仅认作者栏目或既有规则；当前检查台账没有可直接复用的按方面汇总输入及对应确认快照 | 采用约定退路：不显示不可用的汇总卡片，删除“此版本不支持汇总报告”。独立的明细 Excel 导出及下载失败反馈保留。按方面汇总列为 Later，理由见下 |
| 4 40 张重复卡片 | 逐项组件直接对每条未完成记录渲染完整卡片 | 复用 `unfinishedExplanation` 与 `packetCategory`，新增一个共用展示组件；相同首要原因一张卡，标题带数量，展开简表保留所有对象与方面。有问题、需人工仍逐条显示并排在未完成说明之前；没有原回答的简表不显示空的说明列；保留原有出处角色及表格/病历打开条件，参考资料不会被误连到当前病历 |
| 5 重开草稿与重复生成 | 默认步骤为草稿；当前选择与生成版本未作完整区分；侧栏写死未试跑/未发布；下一版混用了当前编号与版本数量 | 重开默认定位最新已生成版本，明确指定的历史版本/步骤仍保留。是否已生成按最新生成记录的有效状态和确认内容比较；内容未变时“查看第 N 版”。下一版取完整版本列表和服务端生成编号的最大值加一，排序与服务端并列时间的规则一致。保存后再核对一次，防止重复生成已有的最新版本。版本状态尚未读取时显示读取中，不提前断言未发布 |
| 6 已试跑仍提示首次试跑 | 版本侧栏固定显示首次试跑提示，与已保存试跑和发布状态无关 | 未试跑显示去试跑；已试跑未发布显示查看结果/去发布；已发布显示能力入口和修改需另生成版本。发布入口使用现有能力页面 |
| 7 补跑无效 | 补跑沿用同一份材料重建子运行，无法解决明确的单次资料容量不足；表格公开汇总还丢失了补跑资格字段 | 统一排除确定的容量不足，保留中断、超时、使用限额、引用被拒等重试路径。列表、按钮与继续执行的检查使用同一阻断原因；公开表格汇总保留资格与原因。没有可补跑对象时隐藏按钮，容量不足份数单独说明 |
| 同页版本号 | 页头可能显示批量外壳的版本，用户理解成所选检查技能版本 | 批量页不显示该版本项；单份页的真实能力版本号保留 |

## 文案改前与改后

| 改前 | 改后 |
| --- | --- |
| 问题 / 需核对 / 没查完 / 没问题 | 有问题 / 需人工 / 未完成 / 正常 |
| 结论“未见问题”，摘要却要求人工 | 结论“需人工”，摘要说明需人工项数；另有未完成项时一并说明 |
| 模型判为需人工，理由见该项 | 需要人工核对，原因见该项 |
| 没查完后直接接原回答推理 | 3 项未完成：回答引用的原文与本条不符，未采用 |
| 40 张“资料过长”卡片 | 40 项未完成：资料太多，超出一次能处理的量；展开对象与方面简表 |
| 请联系管理员检查资料处理范围 | 可以在技能里缩小参考资料或背景记录的范围后重新生成版本 |
| 此版本不支持汇总报告 | 隐藏不可用卡片，保留明细导出 |
| 已发布草稿仍显示尚未生成版本 | 第 4 版已生成；显示已发布及使用入口 |
| 内容未变仍“确认并生成第 4 版” | 当前内容已生成为第 4 版；查看第 4 版 |
| 修改后仍沿用旧编号 | 生成第 5 版；确认并生成第 5 版 |
| 已试跑/已发布仍“接下来，试跑一次” | 已试跑，可以查看结果或去发布 / 已发布，大家可以在“能力”里使用 |
| 补跑没查完的（4） | 补跑未完成的（1）；另有 3 份资料太多，补跑也无法完成，需要缩小技能里的资料范围后重新生成版本 |
| 普通结果中显示调用、输入额度等术语 | 处理次数、使用限额、资料太多等可读说明；共用限额组件在这些结果中使用简明展示 |

## 原批次只读复核

对批次 `53c91d65-0acd-41f2-b464-aa109882157c` 的 11 个已保存子结果，使用 PostgreSQL `default_transaction_read_only=on` 读取，再在内存中调用本分支投影。未调用生成、试跑、补跑或报告生成接口。

- 新展示分组：有问题 2、需人工 4、未完成 3、正常 2。
- 其中一份已有 2 项需人工、另有 3 项未完成，按用户指定优先级归“需人工”；摘要明确保留“3 项未完成：回答引用的原文与本条不符，未采用”。所以原来的“需人工 3、未完成 4”在展示分组上变成“需人工 4、未完成 3”，并非修改保存计数或将未完成项算成已完成。
- 容量不足分别影响 12、4、40 项，3 份均不计入可补跑；剩余 1 份仍可补跑。
- 投影前后重新查询数据库行，摘要哈希一致；内存输入也未改变。原判断、引用、完成计数均未改写。
- 证据：`/private/tmp/ux-live-projection-final.log`。

## 原草稿只读复核

对草稿 `543d6f8e-e327-4bd7-9b4b-967a8537d5a2` 仅用只读 SQL 核对：有 4 次已生成记录，最新确为第 4 版、已发布、有 1 次已保存试跑；保存的确认内容和检查点摘要均与该次生成一致。没有调用创建、保存、生成、试跑或发布接口。证据：`/private/tmp/ux-live-draft.log`。

## 改动文件

生产代码：

- 后端：`runtime_limits.py`、`check_result_completion.py`、`skill_result_view_service.py`、`runtime_limit_visibility.py`、`batch_check_service.py`、`user_table_review.py`、`table_review_service.py`、`batch_report_service.py`。
- 前端：`BatchResultTable.tsx`、`BatchCheckSummary.tsx`、`UserTableReviewSummary.tsx`、`BatchReportCard.tsx`、`CheckItemsReport.tsx`、`PacketCheckItemsReport.tsx`、`UnfinishedCheckItems.tsx`、`packet-result-presentation.ts`、`CheckCompletion.tsx`、`RuntimeLimitNotice.tsx`、`batch-check-types.ts`、`SkillRunDetailPage.tsx`、`BridgeWorkspace.tsx`、`BridgeGeneratePanel.tsx`。
- 测试：新增 `backend/tests/unit/test_ux_v2_result.py`；补充表格公开汇总、合并卡片、重开状态、发布状态读取中、编号及补跑 DOM 回归；仅更新受影响的旧文案、共享夹具和按钮有无断言，保留权限、接口、来源与行为约束。

## 验证

### 已完成

- `npm run test:b2-bridge`：79 项通过。
- `npm run test:run-ui-batch3`：43 项通过。
- `npm run test:execution-view`、`test:entry-permissions`、`test:retire2a`、`test:result-visibility`：通过。
- 批量相关独立 DOM（BatchCheckSummary、UserTableReviewSummary、UserTableReview、BatchReviewUX、BatchReportCard）：通过。
- `npm run test:table-review`：完整脚本通过；额外找到并仅更新惰性加载测试的旧筛选按钮文案，加载与权限约束不变。日志 `/private/tmp/ux-table-review-final.log`。
- CheckCompletion 与 BatchReportCard DOM：17 项通过，含隐藏汇总卡后独立明细导出的失败提示。日志 `/private/tmp/ux-completion-dom-final.log`。
- `npx tsc --noEmit`：通过。
- `git diff --check`：通过。
- 新增平台界面文案扫描：14 个前端生产文件、8 个后端生产文件，新增技术文案 0；四类词、失败说明、生成和发布状态不含模型、token、JSON、manifest、版本协议码等技术输出。旧词替换的输入匹配串、代码标识、原回答保留内容不属于新增界面文案。

后端相关模块在专用测试库串行运行：288 项通过。日志：`/private/tmp/ux-backend-target-final.log`。全量及基线结果见下。

### 浏览器复核

当前 3000 端口属于主仓前端；遵守“不改主仓、不重启服务”，没有把主仓页面当成本分支验收。

使用 esbuild 加载本分支的实际 React 组件和实际样式，材料全部是合成数据；只替换接口、登录上下文及框架路由边界，真实 `fetch` 一律拒绝。Playwright CLI 被当前沙箱拒绝启动 Chrome，改用 CUA 操作现有 Chrome 的新标签页。未操作原业务页、发布或补跑。

已实际观察并点击验证：40 项原因合并、展开 40 行简表、批量四类筛选、补跑 1 份与容量不足 3 份、不可用汇总卡消失、重开已发布草稿到第 4 版、未修改显示查看第 4 版、删除一栏后显示生成第 5 版、已试跑未发布的下一步、未试跑的首次试跑提示。截图也已目视检查。

截图（均为合成数据）：

- [容量不足合并卡](../../output/playwright/ux-v2-result/capacity-collapsed.png)
- [展开受影响对象](../../output/playwright/ux-v2-result/capacity-expanded.png)
- [批量需人工筛选](../../output/playwright/ux-v2-result/batch-filter.png)
- [已发布草稿重开](../../output/playwright/ux-v2-result/published-reopen.png)
- [内容未变的生成页](../../output/playwright/ux-v2-result/unchanged-generate.png)
- [修改后的第 5 版](../../output/playwright/ux-v2-result/changed-generate.png)
- [已试跑未发布](../../output/playwright/ux-v2-result/trialed-unpublished.png)

这是本分支组件的隔离浏览器复核，不是部署后的整页、真实账号权限或真实试跑验收。

### 后端全量与基线

按要求在仓库根运行：

```text
PYTHONPYCACHEPREFIX=/tmp/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py'
```

最终测试引导使用本机专用 `pharmacy_review_ux_20261110_test`，模型模拟模式及独立临时 Redis，禁止业务库连接及非本机网络。隔离回执保存在 `/private/tmp/ux-full-isolation-frozen/`。最终全量、基线全量及两轮失败项重跑的连接回执分别只出现各自的 `_test` 库名，非本机连接尝试均为 0。

用户给定 `/private/tmp/hidebg-full-claude.log` 当前不存在，无法据该文件逐条核对。已从 `8fd4033b1` 用 `git archive` 建立 `/private/tmp/ux-main-baseline` 临时副本，不切换分支、不写主仓；已针对全量失败逐条复跑基线，并执行基线全量。

首轮全量与相关测试共享 `pharmacy_review_test` 并发运行，相关测试出现 24 项 `users` 表不存在错误；该批并发结果作废。已停止仅本任务启动的测试进程，使用专用 `pharmacy_review_ux_20261110_test` 串行重跑相关模块和最终全量。干扰日志保留在 `/private/tmp/ux-backend-full-interrupted.log`、`/private/tmp/ux-backend-target-interfered.log`。业务库未参与测试。

最终全量：16,162 项，12 failures、3 errors、108 skipped，耗时 2397.400 秒。日志 `/private/tmp/ux-backend-full-final.log`。其中两项为去技术词后的旧文案断言，已只更新预期文案；重新运行全量中失败的 14 个唯一测试后，这两项已通过。另有 2 项全量失败未在单独重跑中复现，但已在基线全量复现相同断言。重跑日志 `/private/tmp/ux-failure-recheck.log`（14 项，8 failures、3 errors）。

逐项重跑对照：本分支 14 项 / 8 failures / 3 errors；`8fd4033b1` 同样 14 项 / 8 failures / 3 errors，失败测试集合完全一致。基线重跑日志 `/private/tmp/ux-baseline-failure-recheck.log`。以下均为实际执行结果。

| 测试 | 本分支全量 | 本分支重跑 | 基线全量 | 基线重跑 | 归类 |
| --- | --- | --- | --- | --- | --- |
| `unit.test_decision_runtime.DecisionRuntimeTests.test_table_batch_rules_are_explicitly_rejected_before_material_reads` | ERROR | ERROR | ERROR | ERROR | 基线全量及重跑同一失败 |
| `unit.test_document_partial_ingest.DocumentPartialIngestTests.test_canonical_ir_projection_and_persisted_raw_keep_exclusion_boundary` | ERROR | ERROR | ERROR | ERROR | 基线全量及重跑同一失败 |
| `unit.test_kb_page_coverage.PageCoverageTests.test_legacy_alignment_quarantine_is_detected_after_filtering` | ERROR | ERROR | ERROR | ERROR | 基线全量及重跑同一失败 |
| `integration.test_agent_runtime_phase6_pg.AgentRuntimePhase6PostgresTests.test_default_host_snapshot_is_database_independent_and_preserves_structured_target` | FAIL | FAIL | FAIL | FAIL | 基线全量及重跑同一失败 |
| `integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool` | FAIL | FAIL | FAIL | FAIL | 基线全量及重跑同一失败 |
| `unit.test_check_runner_label_package.PackageTest.test_no_configuration_and_environment_path` | FAIL | FAIL | FAIL | FAIL | 基线全量及重跑同一失败 |
| `unit.test_patient_record_material_blocks.DeclarationTests.test_catalog_generated_and_save_validation_uses_same_definition` | FAIL | FAIL | FAIL | FAIL | 基线全量及重跑同一失败 |
| `unit.test_pinned_chat_first_send_frontend.PinnedChatFirstSendFrontendTests.test_entry_handoff_and_unsent_draft_dom` | FAIL | FAIL | FAIL | FAIL | 基线全量及重跑同一失败 |
| `unit.test_pinned_skill_stream_frontend.PinnedSkillStreamFrontendTests.test_captured_stream_dom_and_accepted_attachment_cleanup` | FAIL | FAIL | FAIL | FAIL | 基线全量及重跑同一失败 |
| `unit.test_record_midway_provider_error.RecordMidwayProviderErrorTests.test_midway_400_delivers_completed_facts_and_marks_rest_manual` | FAIL | PASS | PASS | PASS | 旧文案断言已修正 |
| `unit.test_record_midway_provider_error.RecordMidwayProviderErrorTests.test_midway_400_with_failed_closing_still_reports_needs_manual` | FAIL | PASS | PASS | PASS | 旧文案断言已修正 |
| `unit.test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results` | FAIL | PASS | FAIL | PASS | 基线全量同一失败；单独重跑均通过 |
| `unit.test_run_completion_persistence.WriteBoundaryAudit.test_all_production_source_writes_use_explicit_projection_boundary` | FAIL | FAIL | FAIL | FAIL | 基线全量及重跑同一失败 |
| `unit.test_table_check_items.TableItems.test_forged_quote_and_foreign_object_are_local` | FAIL | PASS | FAIL | PASS | 基线全量同一失败；单独重跑均通过 |

基线全量：16,155 项，14 failures、109 errors、109 skipped，耗时 2314.465 秒；日志 `/private/tmp/ux-main-baseline-full.log`。本分支新增 7 项后端测试，因此全量总数多 7 项。

归档副本没有 Git 元数据，且未带 `agent-runtime/node_modules`，造成基线额外 110 条失败记录：106 个 Git 相关错误、1 个 Git 前置断言失败、3 个缺少 `ajv` 的 Node 测试失败。这些不当作代码基线故障，也不用于比较失败总数。没有为了修复测试环境去修改主仓或安装依赖。

本分支全量的 14 个唯一失败测试中，2 个旧文案断言已修正并重跑通过；其余 12 个唯一测试（含子测试合计 10 failures、3 errors）均在基线全量复现。两项仅全量失败的断言也与基线一致：`reference_revocation` 的 12/8 数量差、伪造引用的拒绝原因差异。未发现本次生产代码新增的失败；这不等于全量通过。原始完整日志及逐项结果保留，比较明细 `/private/tmp/ux-full-comparison-final.json`。

用户提供的旧日志不存在，未用其 5 failures / 1 error 统计替代当前执行结果。


## Now / Later / Not needed

- **Now**：上述 7 项的直接体验修复、真实保存结果的只读投影核对、相关测试、隔离浏览器复核。
- **Later**：检查类批量按方面汇总报告。现有链的输入是作者栏目/既有规则；需要补齐每方面的实际应查与已查分母、排除项说明、Excel/Word 输入、生成与确认时的一致快照哈希，以及不同检查结果格式的验证。完整实现与回归估计 4–6 小时，超出半天及本轮 3 小时预算，因此本轮按约定隐藏不可用卡片。没有新增服务或放开空入口。
- **Not needed**：改判断或引用校验规则、重算历史结果、更换模型、修改业务技能、生成真实试跑、重启/部署。

## 交接

尚未调用 Claude。任务同时要求 Claude 复审与“不调用模型”，已询问是否交由现有 Claude 会话审查提交；未收到新的授权前遵守不调用模型。Claude 复审、提交及合并均未冒充完成。

复审应仅检查本次 diff 和七项完成条件，特别是作者自定义结论、旧表格结论、未完成项保留、公开表格汇总字段、补跑阻断与创建页真实状态。不得写业务库或调用真实模型；不扩展检查器、不重开技能架构。

verdict：NEEDS_DECISION
