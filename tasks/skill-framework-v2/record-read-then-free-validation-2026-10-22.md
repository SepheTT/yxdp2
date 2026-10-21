# 病历技能读过即腾空：实现与验证记录

日期：2026-10-22。工作区：`yxdp2-wt-readfree`，分支：`feat/record-read-then-free`。
基线：`origin/main` = `4291e7c0b30fb8effd146f652a10142fc928900d`。

## 本次已批准修正（基于 a57bf9039）

用户提供的真实复测：本机 qwen3.8-27b，5 次长病历运行的 llm_call_audit 显示单次 prompt_tokens 单调上涨（例：24k → 86k → 100k 上限），压缩从未写回；缓存命中率约 0.95，使沿用表格的缓存收益判断几乎永远不成立。另有 3/5 次被 30 次调用上限截停。这些是用户提供的复测证据，本轮未重新运行模型。

- `RecordSkillInput.compact_history` 保持输入压力 0.65 触发候选，写回条件改为节省量 ≥ before × `HISTORY_MIN_SAVINGS_RATIO`（0.20），不再读取缓存命中率。目的是腾容量，一次回收足够空间以避免频繁重写前缀。已有 force 候选入口、必须分支、未实际交付保护、新 tool_call_id 保护、回执不再激活 input_sent 保持不变。
- `UNLEDGERED_MODEL_ATTEMPTS` 30 → 60，更新紧邻注释与 `test_budget_actual_compute.py` 的两处断言。逐项台账和显式降低次数的保护通过回归；输入、累计与时间预算不变。只改这两处生产逻辑，表格 `StructuredTableResult` 不改。
- 更新 `test_record_history_compaction.py`：删除缓存成本/未知缓存 30%/工具变化免缓存门槛等旧预期；验证 0.95 命中率下节省在 20% 与 95% 之间也写回（旧规则会拒绝）、节省 <20% 且非必须时消息/摘要/审计不变（含 force 与不同缓存统计）、必须分支可在节省 <20% 时写回。原交付、引用核对及回执断言保留。
- 方案第 3 节第 3 条同步新规则与原因；将调用次数放到 60 写入已批准范围，并从“不在本次范围”移除。

### 本轮验证结果

沿用下方首轮记录的离线隔离 harness，已重新检查其代码：禁止敏感配置文件读取，保留测试配置/网络/数据库目标保护，跳过 Redis 创建、测试数据库创建和 schema 初始化。不启动或重启服务，不访问外部机器；未改仓库测试初始化。所有测试均在本机运行。

| 验证 | 结果 |
| --- | --- |
| `test_record_history_compaction.py` | 14 项全部通过（并纳入最终聚焦回归） |
| 上次聚焦选择器 + `test_budget_actual_compute.RecordAttemptCapTests` | 96 项全部通过 |
| 相关文件回归 | 84 文件，1277 tests；1 failure、49 errors、1 skipped |
| `origin/main` 同条件基线 | 83 文件，1263 tests；1 failure、49 errors、1 skipped |
| 失败/错误项逐项比较 | 名称集合完全一致；新增失败/错误 0 |
| `git diff --check` | 通过 |

基线仍为 `4291e7c0b30fb8effd146f652a10142fc928900d`，已核对独立检出 HEAD 与当前 `origin/main`；未 fetch。当前比基线多本分支的病历压缩测试文件。46 个错误为 PostgreSQL 连接 `Operation not permitted`，3 个为连接池超时。唯一失败是 `test_table_check_items.TableItemsFrontend.test_table_projection_checklist_edit_and_record_regression_dom`，Node 缺少 `tsx`；这些失败/错误全部在本轮基线重现。数据库相关文件若同时含纯计算用例，其“数据库受限”状态不表示文件内所有用例失败。

最终聚焦命令：

```sh
PYTHONPATH=/tmp/readfree-offline READFREE_TEST_ROOT="$PWD" PYTHONPYCACHEPREFIX=/tmp/pycache \
  backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_record_history_compaction \
  backend.tests.unit.test_record_skill_input.RecordSkillInputTests \
  backend.tests.unit.test_patient_record_result_contract \
  backend.tests.unit.test_table_read_submit_interleave.TableHistoryTests \
  backend.tests.unit.test_llm_prefix_cache_stability \
  backend.tests.unit.test_budget_actual_compute.RecordAttemptCapTests -v
```

相关文件选择：`backend/tests` 下引用 `compact_history|skill_input|RecordSkillInput|structured_table_result|run_budget|UNLEDGERED` 的 82 个 `test_*.py`，加上上次聚焦中的 `test_patient_record_result_contract.py` 与上次相关清单中的 `test_skill_input_binds_original_request.py`，共 84 文件。按文件名排序后一次 unittest 运行；基线用同一清单，排除基线不存在的 `test_record_history_compaction.py`。日志与清单：

- `/tmp/readfree-capacity-compaction.log`、`/tmp/readfree-capacity-focused.log`
- `/tmp/readfree-capacity-related.log`、`/tmp/readfree-capacity-baseline.log`
- `/tmp/readfree-capacity-test-files.txt`、`/tmp/readfree-capacity-test-modules.txt`、`/tmp/readfree-capacity-baseline-modules.txt`

本轮未做真实长病历模型复测，未宣称真实输入峰值、耗时或病例正确率已改善。离线聚焦验收 READY；真实运行指标与数据库集成仍待复测。

提交状态：已尝试按批准的六个文件执行 `git add` 后提交，但 Git 元数据在主仓库 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.git/worktrees/yxdp2-wt-readfree/`，沙箱拒绝创建 `index.lock`（`Operation not permitted`）。暂存未成功，无新提交 SHA；修改保留在本工作区，HEAD 仍为 `a57bf9039b6c16fb327054fb451668ef6ba1db18`。

### 本轮相关文件结果

| 测试文件 | 结果 |
| --- | --- |
| `test_batch_auto_resume_pg.py` | 数据库受限（同基线） |
| `test_batch_check_pg.py` | 数据库受限（同基线） |
| `test_batch_check_s3s4_contract.py` | 通过 |
| `test_bound_document_delivery.py` | 数据库受限（同基线） |
| `test_bound_record_reader.py` | 数据库受限（同基线） |
| `test_budget_actual_compute.py` | 数据库受限（同基线） |
| `test_chat.py` | 通过 |
| `test_check_items_contract.py` | 数据库受限（同基线） |
| `test_consistency_review.py` | 通过 |
| `test_default_agent_capability_decision_protocol.py` | 通过 |
| `test_document_organize_route.py` | 数据库受限（同基线） |
| `test_document_sections.py` | 数据库受限（同基线） |
| `test_empty_tool_repeat.py` | 通过 |
| `test_general_workflow_v2_node_contract_snapshots.py` | 通过 |
| `test_general_workflow_v2_runtime.py` | 通过 |
| `test_general_workflow_v2_service.py` | 通过 |
| `test_his_narrative_medication_sources_pg.py` | 数据库受限（同基线） |
| `test_his_prerun_refresh.py` | 通过 |
| `test_his_snapshot_runtime_pg.py` | 数据库受限（同基线） |
| `test_issue_notes_split_replay.py` | 通过 |
| `test_items_gate_submit_finalize.py` | 数据库受限（同基线） |
| `test_l7_dimension_followup.py` | 通过 |
| `test_l7_kb_relaxed_limits.py` | 通过 |
| `test_l7_label_priority.py` | 通过 |
| `test_l7_label_sections.py` | 通过 |
| `test_label_catalog.py` | 通过 |
| `test_llm_prefix_cache_stability.py` | 通过 |
| `test_material_batch_lock_pg.py` | 数据库受限（同基线） |
| `test_material_block_sent_size_budget.py` | 通过 |
| `test_material_consistency_readability.py` | 通过 |
| `test_material_host_normalize.py` | 通过 |
| `test_material_large_record_batches.py` | 通过 |
| `test_material_scope_ledger.py` | 通过 |
| `test_organize_rows_rejected.py` | 数据库受限（同基线） |
| `test_organize_section_cost_columns.py` | 数据库受限（同基线） |
| `test_patient_record_compact_not_facts.py` | 通过 |
| `test_patient_record_ledger_coverage.py` | 含跳过（同基线） |
| `test_patient_record_material_blocks.py` | 通过 |
| `test_patient_record_result_contract.py` | 通过 |
| `test_patient_record_supplements.py` | 数据库受限（同基线） |
| `test_patient_record_templates.py` | 通过 |
| `test_per_check_packet_input.py` | 通过 |
| `test_per_check_packet_issue_gate.py` | 通过 |
| `test_per_check_packet_reference_tools.py` | 通过 |
| `test_per_check_packet_retrieval.py` | 通过 |
| `test_per_check_packet_shape_object_basis.py` | 通过 |
| `test_per_object_context_txn.py` | 数据库受限（同基线） |
| `test_per_object_fanout_budget_context.py` | 数据库受限（同基线） |
| `test_platform_live_check.py` | 通过 |
| `test_quote_budget_correction.py` | 通过 |
| `test_record_calc_missing_loop.py` | 通过 |
| `test_record_facts_first_check.py` | 通过 |
| `test_record_facts_first_stage3.py` | 通过 |
| `test_record_facts_first_stage4.py` | 通过 |
| `test_record_history_compaction.py` | 通过 |
| `test_record_kb_cited_refs.py` | 数据库受限（同基线） |
| `test_record_repeat_stop_completion.py` | 通过 |
| `test_record_run_fact_requirements.py` | 通过 |
| `test_record_skill_input.py` | 数据库受限（同基线） |
| `test_record_skill_kb_delivery.py` | 数据库受限（同基线） |
| `test_reference_data_tools.py` | 通过 |
| `test_retry_input_accounting.py` | 通过 |
| `test_runtime_limits_derived.py` | 数据库受限（同基线） |
| `test_s3_record_budget_report.py` | 通过 |
| `test_s3_record_catalogue_mode.py` | 通过 |
| `test_s3_record_index_partial.py` | 通过 |
| `test_s3_record_trial_json.py` | 数据库受限（同基线） |
| `test_skill_input_binds_original_request.py` | 通过 |
| `test_skill_run_encounter_contract.py` | 数据库受限（同基线） |
| `test_skill_tool_loop_budget.py` | 通过 |
| `test_small_batch3.py` | 数据库受限（同基线） |
| `test_source_qa_deadline_failure.py` | 通过 |
| `test_table_append_stall.py` | 数据库受限（同基线） |
| `test_table_check_items.py` | 数据库受限（同基线）；缺少 tsx（同基线） |
| `test_table_item_efficiency.py` | 通过 |
| `test_table_items_host_finish.py` | 通过 |
| `test_table_output_truncation.py` | 数据库受限（同基线） |
| `test_table_read_submit_interleave.py` | 数据库受限（同基线） |
| `test_table_submission_compact.py` | 通过 |
| `test_tool_loop_repeat_finalize.py` | 通过 |
| `test_tool_runtime_orchestration_tools.py` | 通过 |
| `test_workflow_cards.py` | 通过 |
| `test_workflow_cards_pg.py` | 数据库受限（同基线） |
| `test_workflow_v2_call_contract.py` | 通过 |

## 首轮 a57bf9039 的历史记录

以下保留首轮实现和验证事实；缓存收益判断、次数不变等描述只对应首轮，现行规则以本次已批准修正为准。

## 改动边界与决定

- 生产变更仅在 `backend/app/services/material_blocks/skill_input.py`：`compact_history` 与对应原文补读提示。
- 直接引用表格的 `INPUT_PRESSURE`（0.65），复用 `_request_shape`、`ToolLoopBudget.payload/admission_tokens` 与已有 token 估算；表格的收益判断写在类方法内，没有可直接调用的独立函数。因此病历方法内只保留短的收益/单次上限判断，未改表格运行时或复制它的读取/提交协议。
- 先在副本上生成回执。净节省严格大于预计缓存损失才写回；无缓存统计时沿用表格的 30% 门槛。原请求或按本轮增长预测的下一请求会超过单次上限时，候选必须更小且能放进上限才允许强制写回。累计预算与预算常数不变。
- 已交付的病历原文（text/excerpt/content，含短原文）完整移除，保留 source_ref、start、end、page_no、可选 unit_id、chars、SHA-256 text_hash 及中文补读提示。source 内嵌原文也移除。
- 对“全部已交付原文换回执／同来源保留最新”的边界采用本轮推进时说明的解释：已交付历史全部可换回执，最新尚未交付的补读保留完整原文；比较范围由 source_ref/start/end 保留。不会为了保留每页唯一的历史原文而继续占满输入。
- `sent_hashes` 保证确实交付过；上一实际请求的消息指纹额外保护“JSON 与旧读取完全相同、tool_call_id 不同”的新补读。写回后登记回执摘要，避免 input_sent 把历史视图误当作一次新交付。DeliverySet 和宿主原文不改。
- 搜索 snippet 截到 160 字、知识库预算裁剪逻辑保持原样。引用核对、报告格式、其他运行形态、运行预算未修改。

## 测试环境及其限制

标准命令（当前工作区、基线独立检出均尝试）：

```sh
PYTHONPYCACHEPREFIX=/tmp/pycache YXDP2_TEST_MODE=1 backend/.venv/bin/python -m unittest backend.tests.unit.test_record_skill_input -q
```

标准初始化在导入用例之前因临时 Redis 的 socket.bind 返回 `PermissionError: Operation not permitted` 而中断，未启动服务。

为执行纯计算断言，使用临时 `/tmp/readfree-offline/sitecustomize.py`：沿用测试环境的配置、网络和数据库目标保护；跳过不可用的 Redis 创建、测试数据库创建及 schema 初始化；另加禁止读取敏感配置文件的审计钩子。未改仓库测试初始化代码；未伪造数据库连接或数据库测试成功。

离线运行形式（仍由仓库根目录、项目 venv、unittest 执行）：

```sh
PYTHONPATH=/tmp/readfree-offline READFREE_TEST_ROOT="$PWD" PYTHONPYCACHEPREFIX=/tmp/pycache \
  backend/.venv/bin/python -m unittest $(cat /tmp/readfree-test-modules.txt) -v
```

基线使用 `/tmp/readfree-baseline-4291e7c0b` 内的独立 Git 检出（本地 shared clone，避免改主仓库的工作文件或 worktree 元数据），在相同条件下运行同一批现有用例；没有 stash，也未复制本次生产代码到基线。

## 最终结果

| 验证 | 结果 |
| --- | --- |
| 新增 RecordHistoryCompactionTests | 16 项通过（含 6 组字段/嵌套子用例） |
| 最终聚焦回归 | 95 项，全部通过 |
| 最终相关文件回归 | 147 个文件；1817 tests；1 failure、88 errors、20 skipped |
| origin/main 同条件基线 | 146 个文件；1801 tests；1 failure、88 errors、20 skipped |
| 逐项对比失败/错误名称 | 完全一致；本改动新增失败/错误 0 |
| git diff --check | 通过 |

88 项错误中，78 项直接报数据库连接 `Operation not permitted`，10 项报连接池超时；均在基线重现。唯一失败为 `test_table_check_items.TableItemsFrontend.test_table_projection_checklist_edit_and_record_regression_dom`，Node 无法找到 `tsx`，也在基线重现。不能将这些数据库错误或跳过解释为测试已通过。

最终聚焦回归选择器：

```text
backend.tests.unit.test_record_history_compaction
backend.tests.unit.test_record_skill_input.RecordSkillInputTests
backend.tests.unit.test_patient_record_result_contract
backend.tests.unit.test_table_read_submit_interleave.TableHistoryTests
backend.tests.unit.test_llm_prefix_cache_stability
```

新增断言覆盖：0.65 以下完全不改、0.65 边界完整回执、首包 user 材料、未交付保护、同来源旧副本/最新补读、相同 JSON 的新工具响应、划算/不划算、未知缓存门槛、工具列表变化、单次上限强制写回、无法缓解上限不写回、text/excerpt/content 与 int 范围、160 字 snippet、DeliverySet 范围不变、宿主原文不变、同一现有报告夹具压缩前后完整核对结果一致、提示允许定点补读。

日志（本机会话临时文件）：

- `/tmp/readfree-final-focused.log`
- `/tmp/readfree-final-all-tests.log`
- `/tmp/readfree-baseline-tests.log`
- `/tmp/readfree-initial-tests.log`
- `/tmp/readfree-baseline-standard.log`
- `/tmp/readfree-test-files.txt`、`/tmp/readfree-test-modules.txt`

## 相关测试文件完整清单

目录均为 `backend/tests/unit/`。选取规则为内容引用 compact_history / skill_input / RecordSkillInput / structured_table_result，或文件名匹配 test_patient_record_* / test_*material_block* / test_*skill_input* / test_*structured_table* 的并集。

| 测试文件 | 结果 |
| --- | --- |
| `test_batch_auto_resume_pg.py` | 数据库受限（同基线） |
| `test_batch_check_pg.py` | 数据库受限（同基线） |
| `test_bound_document_delivery.py` | 数据库受限（同基线） |
| `test_bound_record_reader.py` | 数据库受限（同基线） |
| `test_budget_actual_compute.py` | 数据库受限（同基线） |
| `test_chat.py` | 通过 |
| `test_check_items_contract.py` | 数据库受限（同基线） |
| `test_consistency_review.py` | 通过 |
| `test_default_agent_capability_decision_protocol.py` | 通过 |
| `test_document_organize_route.py` | 数据库受限（同基线） |
| `test_document_sections.py` | 数据库受限（同基线） |
| `test_empty_tool_repeat.py` | 通过 |
| `test_general_workflow_v2_node_contract_snapshots.py` | 通过 |
| `test_general_workflow_v2_service.py` | 通过 |
| `test_his_narrative_medication_sources_pg.py` | 数据库受限（同基线） |
| `test_his_prerun_refresh.py` | 通过 |
| `test_his_snapshot_runtime_pg.py` | 数据库受限（同基线） |
| `test_items_gate_submit_finalize.py` | 数据库受限（同基线） |
| `test_llm_prefix_cache_stability.py` | 通过 |
| `test_material_block_sent_size_budget.py` | 通过 |
| `test_organize_rows_rejected.py` | 数据库受限（同基线） |
| `test_patient_record_api.py` | 数据库受限（同基线） |
| `test_patient_record_attached_runs.py` | 数据库受限（同基线） |
| `test_patient_record_audit.py` | 数据库受限（同基线） |
| `test_patient_record_compact_not_facts.py` | 通过 |
| `test_patient_record_coverage.py` | 数据库受限（同基线） |
| `test_patient_record_dispatch_light.py` | 数据库受限（同基线） |
| `test_patient_record_document_ownership.py` | 数据库受限（同基线） |
| `test_patient_record_facts.py` | 通过 |
| `test_patient_record_facts_basicinfo.py` | 通过 |
| `test_patient_record_facts_closeout.py` | 通过 |
| `test_patient_record_facts_coverage.py` | 通过 |
| `test_patient_record_facts_fix1.py` | 含跳过 |
| `test_patient_record_facts_fix10.py` | 通过 |
| `test_patient_record_facts_fix11.py` | 通过 |
| `test_patient_record_facts_fix12.py` | 通过 |
| `test_patient_record_facts_fix13.py` | 通过 |
| `test_patient_record_facts_fix2.py` | 通过 |
| `test_patient_record_facts_fix3.py` | 通过 |
| `test_patient_record_facts_fix4.py` | 通过 |
| `test_patient_record_facts_fix5.py` | 通过 |
| `test_patient_record_facts_fix6.py` | 通过 |
| `test_patient_record_facts_fix7.py` | 通过 |
| `test_patient_record_facts_fix8.py` | 数据库受限（同基线） |
| `test_patient_record_facts_fix9.py` | 通过 |
| `test_patient_record_facts_nursing_temperature.py` | 通过 |
| `test_patient_record_facts_prose_labs.py` | 通过 |
| `test_patient_record_facts_replay.py` | 含跳过 |
| `test_patient_record_facts_revalidate.py` | 数据库受限（同基线） |
| `test_patient_record_facts_round1.py` | 通过 |
| `test_patient_record_facts_round2.py` | 通过 |
| `test_patient_record_facts_round3.py` | 通过 |
| `test_patient_record_facts_speed.py` | 数据库受限（同基线） |
| `test_patient_record_facts_storage.py` | 数据库受限（同基线） |
| `test_patient_record_historical_report.py` | 数据库受限（同基线） |
| `test_patient_record_identity.py` | 数据库受限（同基线） |
| `test_patient_record_identity_fixb.py` | 通过 |
| `test_patient_record_inline_images.py` | 通过 |
| `test_patient_record_json_constrained.py` | 通过 |
| `test_patient_record_ledger_coverage.py` | 含跳过 |
| `test_patient_record_m5a.py` | 数据库受限（同基线） |
| `test_patient_record_material_blocks.py` | 通过 |
| `test_patient_record_material_blocks_pg.py` | 数据库受限（同基线） |
| `test_patient_record_material_compute.py` | 通过 |
| `test_patient_record_medication_projection.py` | 含跳过 |
| `test_patient_record_medication_service.py` | 通过 |
| `test_patient_record_medication_tool.py` | 数据库受限（同基线） |
| `test_patient_record_models.py` | 数据库受限（同基线） |
| `test_patient_record_output_budget.py` | 通过 |
| `test_patient_record_p2m1.py` | 通过 |
| `test_patient_record_p2m1_pg.py` | 数据库受限（同基线） |
| `test_patient_record_p2m2.py` | 通过 |
| `test_patient_record_p2m2_fix1.py` | 通过 |
| `test_patient_record_p2m2_fix2.py` | 通过 |
| `test_patient_record_p2m2_fix3.py` | 通过 |
| `test_patient_record_p2m2_fix4.py` | 通过 |
| `test_patient_record_p2m2_pg.py` | 数据库受限（同基线） |
| `test_patient_record_pages.py` | 含跳过 |
| `test_patient_record_processing.py` | 数据库受限（同基线） |
| `test_patient_record_qa_comparison.py` | 通过 |
| `test_patient_record_reading.py` | 含跳过 |
| `test_patient_record_result_contract.py` | 通过 |
| `test_patient_record_run_context.py` | 通过 |
| `test_patient_record_scan_hint.py` | 通过 |
| `test_patient_record_search_table.py` | 含跳过 |
| `test_patient_record_sourceqa_answerability_policy.py` | 通过 |
| `test_patient_record_sourceqa_auto_index.py` | 通过 |
| `test_patient_record_sourceqa_degrade.py` | 通过 |
| `test_patient_record_sourceqa_degrade_fix1.py` | 含跳过 |
| `test_patient_record_sourceqa_enhanced.py` | 通过 |
| `test_patient_record_sourceqa_enhanced_fix1.py` | 通过 |
| `test_patient_record_sourceqa_enhanced_fix2.py` | 通过 |
| `test_patient_record_sourceqa_enhanced_fix3.py` | 通过 |
| `test_patient_record_sourceqa_enhanced_fix4.py` | 通过 |
| `test_patient_record_sourceqa_enhanced_fix5.py` | 通过 |
| `test_patient_record_sourceqa_enhanced_runtime.py` | 通过 |
| `test_patient_record_sourceqa_facts.py` | 通过 |
| `test_patient_record_sourceqa_fix2.py` | 通过 |
| `test_patient_record_sourceqa_isolation.py` | 通过 |
| `test_patient_record_sourceqa_lock_boundary.py` | 数据库受限（同基线） |
| `test_patient_record_sourceqa_review_batches.py` | 通过 |
| `test_patient_record_sourceqa_round4.py` | 通过 |
| `test_patient_record_sourceqa_round5.py` | 通过 |
| `test_patient_record_sourceqa_round6.py` | 通过 |
| `test_patient_record_sourceqa_trial.py` | 通过 |
| `test_patient_record_structure.py` | 含跳过 |
| `test_patient_record_structure_fix1.py` | 数据库受限（同基线） |
| `test_patient_record_structure_fix2.py` | 含跳过 |
| `test_patient_record_structure_storage.py` | 数据库受限（同基线） |
| `test_patient_record_supplements.py` | 数据库受限（同基线） |
| `test_patient_record_templates.py` | 通过 |
| `test_patient_record_tool_catalog.py` | 通过 |
| `test_per_check_packet_input.py` | 通过 |
| `test_per_check_packet_issue_gate.py` | 通过 |
| `test_per_check_packet_reference_tools.py` | 通过 |
| `test_per_check_packet_shape_object_basis.py` | 通过 |
| `test_platform_live_check.py` | 通过 |
| `test_quote_budget_correction.py` | 通过 |
| `test_record_calc_missing_loop.py` | 通过 |
| `test_record_facts_first_check.py` | 通过 |
| `test_record_facts_first_stage3.py` | 通过 |
| `test_record_facts_first_stage4.py` | 通过 |
| `test_record_history_compaction.py` | 通过 |
| `test_record_kb_cited_refs.py` | 数据库受限（同基线） |
| `test_record_repeat_stop_completion.py` | 通过 |
| `test_record_run_fact_requirements.py` | 通过 |
| `test_record_skill_input.py` | 数据库受限（同基线） |
| `test_record_skill_kb_delivery.py` | 数据库受限（同基线） |
| `test_reference_data_tools.py` | 通过 |
| `test_s3_record_budget_report.py` | 通过 |
| `test_s3_record_catalogue_mode.py` | 通过 |
| `test_s3_record_index_partial.py` | 通过 |
| `test_s3_record_trial_json.py` | 数据库受限（同基线） |
| `test_skill_input_binds_original_request.py` | 通过 |
| `test_skill_run_encounter_contract.py` | 数据库受限（同基线） |
| `test_small_batch3.py` | 数据库受限（同基线） |
| `test_table_append_stall.py` | 数据库受限（同基线） |
| `test_table_check_items.py` | 缺少 tsx（同基线） |
| `test_table_item_efficiency.py` | 通过 |
| `test_table_items_host_finish.py` | 通过 |
| `test_table_output_truncation.py` | 数据库受限（同基线） |
| `test_table_read_submit_interleave.py` | 数据库受限（同基线） |
| `test_table_submission_compact.py` | 通过 |
| `test_tool_loop_repeat_finalize.py` | 通过 |
| `test_workflow_cards.py` | 通过 |
| `test_workflow_cards_pg.py` | 数据库受限（同基线） |
| `test_workflow_v2_call_contract.py` | 通过 |

## 残留风险与未验证项

未进行方案中的真实长病历模型复测，因此尚未证明真实病例结论正确率、单次输入峰值或耗时改善；数据库集成和实际服务路径也未在此沙箱验收。压缩后的逐字引用依赖按回执定点补读，可能增加工具调用；本次不改变次数、输入上限或其他预算。

## 第二次修正（基于 e4f02df0e）

用户提供的本机真实运行日志：一次 finalize 的 compact_history 候选从 **48,244 → 53,225 tokens**，压缩反而变大；33 条消息中有 16 条工具消息，已发送且可压缩的 7 条被改写，另外 9 条未变。本轮未读取真实运行数据或重新运行模型。

根因：`patient_record_read_original` 返回许多短段，每段的 `source` 是 `patient_record_qa_evidence.register` 生成的完整证据字典，内含 excerpt、标识、哈希和交付元数据。旧递归算法给 item 和嵌套 source 各生成一次带长提示与文本哈希的回执，短段原文被更长的回执替代。原测试只用人造长文本，没有覆盖这种真实形状。

本轮生产改动仅限 `RecordSkillInput.compact_history`：

- 已实际交付的原文工具结果按整条消息生成一个 `{ok, compacted, notice, refs}` 回执。refs 只含 source_ref、page_no、可选 unit_id、start、end；只保留一份 continuation（存在时），删除所有原文、哈希、质量、坐标和其他元数据。`source_kind='record'` 的工具返回同样适用；病历搜索仍走原来的 snippet 截断路径。
- 每条候选都与原消息实际序列化长度比较；不更短（含等长）则保留原样，避免别的消息的节省掩盖该消息变大。prepared_materials 与其他含 source 的消息继续使用原有递归行为并受此保护。
- 0.65 输入压力、20% 节省或必须分支、新 tool_call_id 和未交付保护保持不变；回执哈希写入 sent_hashes，重发回执不再次激活 DeliverySet。知识库命中裁剪保持不变。

测试增加真实返回夹具：每条 18 段、每段 30–200 字，source 按 register 的真实字段构造。覆盖 refs 数量和坐标、全文与哈希移除、单条 notice、continuation、未交付消息不变、变大及等长候选不替换、record 来源工具、四条消息触发整体写回、回执不重复激活、已交付范围与原始证据不变。原有报告引用核对前后结果一致测试继续通过。

| 验证 | 结果 |
| --- | --- |
| `test_record_history_compaction.py` | 20 tests 全部通过 |
| 上次聚焦回归（含本文件与 RecordAttemptCapTests） | 102 tests 全部通过，无失败、错误或跳过 |
| `git diff --check` | 通过 |

沿用已核对的 `/tmp/readfree-offline/sitecustomize.py`：阻止敏感配置文件读取，保留隔离配置和网络/数据库目标保护，跳过 Redis 创建、数据库创建与 schema 初始化。本轮未启动或重启服务。聚焦回归命令仍从仓库根目录执行：

```sh
PYTHONPATH=/tmp/readfree-offline READFREE_TEST_ROOT="$PWD" PYTHONPYCACHEPREFIX=/tmp/pycache \
  backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_record_history_compaction \
  backend.tests.unit.test_record_skill_input.RecordSkillInputTests \
  backend.tests.unit.test_patient_record_result_contract \
  backend.tests.unit.test_table_read_submit_interleave.TableHistoryTests \
  backend.tests.unit.test_llm_prefix_cache_stability \
  backend.tests.unit.test_budget_actual_compute.RecordAttemptCapTests -v
```

聚焦日志：`/tmp/readfree-second-focused.log`。本轮全部通过，无需失败项与 origin/main 对比；未重跑前轮 84 文件回归或数据库集成。

同一夹具的离线量化（tokens 为完整请求的现有估算器值，非真实模型用量）：

| 场景 | 原文工具消息序列化字符数 | 完整请求估算 tokens | 实际写回 | DeliverySet 范围 |
| --- | --- | --- | --- | --- |
| 1 条消息、18 段 | 22,901 → 2,291（剩余约 10.0%） | 13,138 → 1,891 | 是 | 不变 |
| 4 条消息、72 段 | 91,604 → 9,164（剩余约 10.0%） | 50,851 → 5,863 | 是 | 不变 |

本轮离线验收 **READY**；真实长病历运行的压缩后输入与耗时仍待用户复测。仅修改本工作区上述生产方法、对应测试和本记录，保持未暂存；未执行提交、push、PR、合并或连接中间机。HEAD 保持 `e4f02df0e`。
