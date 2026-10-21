# 病历技能读过即腾空：实现与验证记录

日期：2026-10-22。工作区：`yxdp2-wt-readfree`，分支：`feat/record-read-then-free`。
基线：`origin/main` = `4291e7c0b30fb8effd146f652a10142fc928900d`。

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
