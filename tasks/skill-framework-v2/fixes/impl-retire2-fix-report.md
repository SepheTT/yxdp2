# 第二批合并验收修复报告

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-retire2`；分支：`chore/retire-legacy-batch2`。
基线 HEAD：`7ec9ee87b63f1817c52f42e203d943ed19a1cd8c`；参照 origin/main：`4c89ebd103a239f75c9846f42faeec4adba6dcb4`。仅工作区代码与报告变更，无 Git 写操作。

## 目标与完成条件

恢复保留范围内的病历逐项结果合同：创作/保存不再将 check_items/v1 删除、覆盖或无条件拒绝；material_blocks 逐对象 fanout、per_check_packet、病历批量汇总继续读取同一合同与完整覆盖账本。展示顺序为问题、需人工、没查成，正常/不适用/范围外只计数。表格检查器关闭时仍回退文字，PPI、旧审核、旧编辑器和旧播种保持退场。

本报告的 READY 表示实现与离线验收完成，可交 Claude 执行本机 PG 验收；不表示 3411 项已全绿，也不表示已运行下列 PG 测试。

## 根因与修复依据

- **R1 现行依赖误删**：ResultContract 删除 CheckDeclaration/schema_version/object_collection/checks 后，`patient_record_result_contract.normalize_result_contract` 把带 encounter 的逐项合同重写成普通报告；`_draft_skill_config` 不再写逐项标记，`create_skill_version` 又无条件拒绝此格式。现有 `check_items_contract.declaration` 要求标记和格式同时存在，因此启动直接报 mismatched_check_items_contract，后续 fanout/packet/结果封存尚未发生。已按 origin/main 恢复这四处及创作工具 JSON Schema。
- **R2 次生清理错误**：两个 UnboundLocalError 来自上述启动拒绝后测试 finally 引用尚未赋值的 run_id/report；修复启动根因，未把业务执行器错误隔离或断言降级。是否消失须本机原复现确认。
- `check_items_contract.py`、material_blocks、per_check_packet*、batch_check* 当前与 origin/main 无差异，原读写、证据约束、完整分母、重试恢复及导出链仍在；无需复制或重建执行器。恢复 Schema 与入口即重新接通这些现行依赖。
- 共享 ResultContract 与显式逐项标记继续支持已有表格结果的读取、子结果与汇总；没有恢复 `authoring_form_assembler`、`skill_brief` 的“关闭检查器则创建旧表格合同”路径，也没有恢复 TableCheckItems 组件或测试。现有 assembler 离线反例确认关闭时输出 text。
- 前端恢复 CheckItemsReport 及其 DOM、PatientRecordReport 分派、RunResultRenderer 格式识别、UserTableReviewSummary 内嵌结果、batch-check-types 与预览 API 类型。CheckItemsReport 只展开有意义条目；范围外对象也只显示计数。正常条目仍在后台覆盖账本和导出中，未过滤持久化结果。原病历台账的第二批展示改动保留。
- **G1 治理元数据**：移除零现行引用、指向已删 skill_platform.py 的审计引用；冻结目录增加已退场键。治理复跑另发现验收索引仍留 `template.ppi_table_review` 的两个精确绑定，已仅移除对应 pending 记录，未增加或伪造验收通过记录；目录 --check 与治理测试通过。
- 同步修正第二批把“现行逐项合同应接受”改为“应拒绝”的四处单测；新增 5 项病历合同回归，覆盖工具传输、归一化、逐对象标记保留及负向拒绝。

## 135 条原始失败逐条处置

原清单 43 ERROR + 92 FAIL，共 135 条、103 个独立测试名；重复项保留逐条登记。L 为原清单行号，测试名去除清单重复追加的末级方法名。下表是归因和处置记录，不冒充对应 PG 项已复跑。

| # / 原清单行 | 原状态 | 测试 | 归类 | 依据与动作 |
| --- | --- | --- | --- | --- |
| 1 / L3 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_failed_result_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 2 / L6 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_fatal_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 3 / L9 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_missing` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 4 / L12 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_original_basis` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 5 / L15 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_reason_original` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 6 / L18 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_rejected_seal_keeps_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 7 / L21 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_success` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 8 / L24 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_failed_result_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 9 / L27 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_fatal_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 10 / L30 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_missing` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 11 / L33 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_original_basis` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 12 / L36 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_reason_original` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 13 / L39 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_rejected_seal_keeps_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 14 / L42 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_success` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 15 / L45 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_failed_result_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 16 / L48 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_fatal_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 17 / L51 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_missing` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 18 / L54 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_original_basis` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 19 / L57 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_reason_original` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 20 / L60 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_rejected_seal_keeps_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 21 / L63 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_queued_success` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 22 / L66 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_failed_result_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 23 / L69 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_fatal_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 24 / L72 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_missing` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 25 / L75 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_original_basis` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 26 / L78 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_reason_original` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 27 / L81 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_rejected_seal_keeps_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 28 / L84 | ERROR | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_sync_success` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 29 / L87 | ERROR | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_arbitrary_preclaim_failures_close_objects_without_failing_parent` | 现行病历依赖误删 | R2：启动先被合同拒绝，清理 finally 再引用未赋值变量而掩盖首错；根因同 R1，本机复跑确认清理正常。 |
| 30 / L90 | ERROR | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_non_streamed_entry_uses_same_fanout` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 31 / L93 | ERROR | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_unknown_and_misclassified_identity_child_failures_leave_partial_parent` | 现行病历依赖误删 | R2：启动先被合同拒绝，清理 finally 再引用未赋值变量而掩盖首错；根因同 R1，本机复跑确认清理正常。 |
| 32 / L96 | ERROR | `tests.unit.test_table_check_items.TableItemsAuthoringPG.test_one_line_two_semantic_checks_review_edit_confirm_and_save` | 旧行为断言 | D1：检查器关闭时表格现回退文字；更新生成与保存断言，仍检查编辑清单保留。 |
| 33 / L99 | ERROR | `tests.unit.test_authoring_form_compile_pg.FormCompilePGTests.test_table_contract_and_publish_materializes_existing_batch_owner` | 旧行为断言 | D1：保留批量草稿物化，改断言 text 且无旧表格标记。 |
| 34 / L102 | ERROR | `tests.unit.test_table_check_items.TableItemsAuthoringPG.test_one_line_two_semantic_checks_review_edit_confirm_and_save` | 旧行为断言 | D1：检查器关闭时表格现回退文字；更新生成与保存断言，仍检查编辑清单保留。 |
| 35 / L105 | ERROR | `tests.unit.test_per_object_fanout_budget_context.FanoutBudgetPathPG.test_prefetch_lock_retry_and_real_dispatch_use_frozen_budget` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 36 / L108 | ERROR | `tests.unit.test_skillmd_roundtrip.TestImportExportRoundTrip.test_pharma_skill_body_clean` | 旧行为断言 | D2：旧医疗 profile 已拒绝；导出重建不再播回 pharma 字段。 |
| 37 / L111 | ERROR | `tests.unit.test_skill_trial_defects.TrialLifecycleAndContentTests.test_published_delete_returns_409_and_preserves_audit_and_versions_before_any_cleanup` | 旧行为断言 | D3：发布审计不再独立禁止删除；改验 API 委托共享 FK 删除，保留强制权限边界。 |
| 38 / L114 | ERROR | `tests.unit.test_skill_trial_defects.TrialLifecycleAndContentTests.test_published_delete_returns_409_and_preserves_audit_and_versions_before_any_cleanup` | 旧行为断言 | D3：发布审计不再独立禁止删除；改验 API 委托共享 FK 删除，保留强制权限边界。 |
| 39 / L117 | ERROR | `tests.unit.test_skill_trial_defects.TrialLifecycleAndContentTests.test_published_delete_returns_409_and_preserves_audit_and_versions_before_any_cleanup` | 旧行为断言 | D3：发布审计不再独立禁止删除；改验 API 委托共享 FK 删除，保留强制权限边界。 |
| 40 / L120 | ERROR | `tests.unit.test_skill_trial_defects.TrialLifecycleAndContentTests.test_published_delete_returns_409_and_preserves_audit_and_versions_before_any_cleanup` | 旧行为断言 | D3：发布审计不再独立禁止删除；改验 API 委托共享 FK 删除，保留强制权限边界。 |
| 41 / L123 | ERROR | `tests.unit.test_skill_run_controls_pg.RunControlsPG.test_case_permissions_and_existing_snapshot_retry` | 旧行为断言 | D4：两个测试和 case_run helper 只服务已删 review_runs 重跑；删除，保留现行 general/病历绑定控制。 |
| 42 / L126 | ERROR | `tests.unit.test_skill_run_controls_pg.RunControlsPG.test_changed_case_or_unpublished_version_blocks_before_retry` | 旧行为断言 | D4：两个测试和 case_run helper 只服务已删 review_runs 重跑；删除，保留现行 general/病历绑定控制。 |
| 43 / L129 | ERROR | `unittest.loader._FailedTest.test_bootstrap_seeding_refuses_a_v2_definition` | 旧测试选择器 | D5：清单引用已删旧播种测试；删除精确选择器，当前模块其余检查保留。 |
| 44 / L132 | FAIL | `tests.unit.test_authoring_gaps_batch1.AuthoringSelectionTests.test_table_without_existing_reviewer_has_one_authoring_route` | 旧行为断言 | D1：无检查器不再要求旧 check_items 合同；固定关闭开关，断言 text。 |
| 45 / L135 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_failed_result_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 46 / L138 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_fatal_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 47 / L141 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_missing` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 48 / L144 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_original_basis` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 49 / L147 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_reason_original` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 50 / L150 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_rejected_seal_keeps_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 51 / L153 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_success` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 52 / L156 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_failed_result_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 53 / L159 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_fatal_keeps_error_and_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 54 / L162 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_missing` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 55 / L165 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_original_basis` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 56 / L168 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_reason_original` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 57 / L171 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_rejected_seal_keeps_steps` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 58 / L174 | FAIL | `tests.unit.test_check_items_streamed_run.CheckItemsEntriesPG.test_preview_stream_success` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 59 / L177 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_arbitrary_preclaim_failures_close_objects_without_failing_parent` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 60 / L180 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_bound_guidelines_pass_all_children_and_parent_adoption` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 61 / L183 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_budget_expired_recovery_preserves_completed_objects` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 62 / L186 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_called_count_excludes_unclaimed_child_and_retains_prior_started_attempt` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 63 / L189 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_child_quota_error_is_local_and_retains_success` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 64 / L192 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_child_tampering_and_foreign_object_are_rejected` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 65 / L195 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_continue_completed_parent_does_not_queue` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 66 / L198 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_continue_refuses_changed_exact_version` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 67 / L201 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_continue_surface_retries_only_failed_object_through_original_worker` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 68 / L204 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_draft_trial_children_execute_without_ready_status` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 69 / L207 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_failed_object_retry_preserves_successes_and_attempt_history` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 70 / L210 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_identity_failure_fails_parent` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 71 / L213 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_normative_conclusion_without_reference_stays_manual` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 72 / L216 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_one_object_failure_isolated_and_other_objects_complete` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 73 / L219 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_parent_cancel_keeps_sealed_results_and_denominator` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 74 / L222 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_quota_classification_survives_interrupted_child_result` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 75 / L225 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_reference_revocation_keeps_child_parent_and_sibling_results` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 76 / L228 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_success_recovery_rebuilds_without_model_calls` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 77 / L231 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_synthetic_fanout_cannot_satisfy_real_publish_gate` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 78 / L234 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_terminal_preview_cancel_cleans_residue_and_preserves_live_writer` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 79 / L237 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_three_objects_independent_same_version_and_12_pairs` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 80 / L240 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_timeout_retains_live_child_and_other_successes` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 81 / L243 | FAIL | `tests.unit.test_record_per_object_fanout.FanoutEntriesPG.test_trial_child_rechecks_current_admin_permission` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 82 / L246 | FAIL | `tests.unit.test_per_object_context_txn.ObjectSQLIsolationPG.test_admission_sql_failure_rolls_back_partial_child_and_continues` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 83 / L249 | FAIL | `tests.unit.test_per_object_context_txn.ObjectSQLIsolationPG.test_child_claim_lock_allows_qa_receipt_foreign_key` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 84 / L252 | FAIL | `tests.unit.test_per_object_context_txn.ObjectSQLIsolationPG.test_each_registration_releases_version_lock_and_rolls_back_its_sql_error` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 85 / L255 | FAIL | `tests.unit.test_per_object_context_txn.ObjectSQLIsolationPG.test_real_executor_closes_error_before_child_claim` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 86 / L258 | FAIL | `tests.unit.test_per_object_context_txn.ObjectSQLIsolationPG.test_sql_preparation_failure_closes_child_and_parent_admits_next_object` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 87 / L261 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_model_can_correct_tool_parameters_in_same_child` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 88 / L264 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_model_can_correct_tool_parameters_in_same_child` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 89 / L267 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_model_can_correct_tool_parameters_in_same_child` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 90 / L270 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_model_can_correct_tool_parameters_in_same_child` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 91 / L273 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_model_can_correct_tool_parameters_in_same_child` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 92 / L276 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_model_can_correct_tool_parameters_in_same_child` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 93 / L279 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_old_inherited_identity_stage_does_not_block_valid_parent_retry` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 94 / L282 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_real_parent_identity_error_still_terminates` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 95 / L285 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_recovered_terminal_child_without_local_future_is_isolated` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 96 / L288 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_unadoptable_cached_child_retries_only_that_object` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 97 / L291 | FAIL | `tests.unit.test_per_object_failure_isolation.UnknownObjectFailuresPG.test_unknown_and_misclassified_identity_child_failures_leave_partial_parent` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 98 / L294 | FAIL | `tests.unit.test_ability_details.AbilityDetailsTests.test_filters_present_in_both_count_and_page_sql_preserving_acl` | 测试适配 | T1：SQL 空白差异及 general owner 列改为 gr.user_id；保留参数、双查询、病历 uploaded_by ACL 断言。 |
| 99 / L297 | FAIL | `tests.unit.test_product_capability_policy_mapping.TestProductCapabilityPolicyMapping.test_policy_evidence_paths_exist` | 治理依赖误留 | G1：已删 skill_platform.py 的审计引用无现行登记使用；移除引用并登记 frozen inventory 已退场键。 |
| 100 / L300 | FAIL | `tests.unit.test_per_check_packet_contract.PacketLaunchPG.test_existing_old_run_does_not_adopt_later_live_packet_declaration` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 101 / L303 | FAIL | `tests.unit.test_per_check_packet_contract.PacketLaunchPG.test_external_snapshot_injection_rejected_before_persistence` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 102 / L306 | FAIL | `tests.unit.test_per_check_packet_contract.PacketLaunchPG.test_general_queue_freezes_internal_options_and_worker_stops` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 103 / L309 | FAIL | `tests.unit.test_per_check_packet_contract.PacketLaunchPG.test_resave_omitting_config_preserves_packet_content_and_existing_marker` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 104 / L312 | FAIL | `tests.unit.test_per_check_packet_contract.PacketLaunchPG.test_saved_preview_api_freezes_then_refuses_execution_without_model` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 105 / L315 | FAIL | `tests.unit.test_per_object_scope_fanout_pg.ScopeFanoutPG.test_all_excluded_zero_children_real_matrix_export_and_seal` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 106 / L318 | FAIL | `tests.unit.test_per_object_scope_fanout_pg.ScopeFanoutPG.test_one_format_repair_no_ack_and_resume_no_duplicate_scope_call` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 107 / L321 | FAIL | `tests.unit.test_per_object_scope_fanout_pg.ScopeFanoutPG.test_scope_trial_requires_matching_successful_parent_http_audit` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 108 / L324 | FAIL | `tests.unit.test_per_object_scope_fanout_pg.ScopeFanoutPG.test_uncertain_routes_to_real_child_only_and_full_denominator` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 109 / L327 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_cancel_during_input_freeze_has_full_sealed_denominator_without_calls` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 110 / L330 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_cancel_late_response_does_not_replace_cancelled_ledger` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 111 / L333 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_cancel_late_response_retains_completed_packet_in_all_entries` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 112 / L336 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_four_transport_slots_shared_by_scope_and_packets_across_connections` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 113 / L339 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_last_round_real_wrapper_keeps_qualified_pair_and_common_seal` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 114 / L342 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_missing_reference_preserves_proposed_decision_and_manual` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 115 / L345 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_one_basis_correction_reuses_v1_qualification` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 116 / L348 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_packet_attempt_status_and_profile_cas_across_connections` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 117 / L351 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_parent_cancel_latch_rejects_terminal_result_before_ledger_cascade` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 118 / L354 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_real_stream_saves_each_pair_artifact_and_common_seal` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 119 / L357 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_restore_successes_no_model_reissue` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 120 / L360 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_restore_unknown_call_closes_without_reissue` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 121 / L363 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_scope_all_excluded_no_packets_and_full_sealed_matrix` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 122 / L366 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_scope_cancel_still_seals_full_denominator_without_packets` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 123 / L369 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_scope_exclusion_only_dispatches_uncertain` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 124 / L372 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_scope_partial_cancel_retains_already_sealed_exclusions` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 125 / L375 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_second_shape_failure_is_technical_incomplete` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 126 / L378 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_single_shape_correction_no_ack_or_history` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 127 / L381 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_sync_and_worker_have_same_frozen_dispatch` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 128 / L384 | FAIL | `tests.unit.test_per_check_packet_pg.PacketPG.test_transport_failure_isolated_without_replay` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 129 / L387 | FAIL | `tests.unit.test_per_check_packet_record_context_pg.RecordContextPG.test_shared_context_real_receipt_sent_sealed_and_restore_without_read_or_model` | 现行病历依赖误删 | R1：恢复结果 DTO → encounter 归一化保留 → 写入标记/声明校验；执行器、覆盖账本不改。 |
| 130 / L390 | FAIL | `tests.unit.test_batch_review_ux.BatchReviewUXTests.test_duplicate_identifier_hints_are_bounded_to_nonempty_values` | 旧行为断言 | T2：现行只有通用表格检查，generic=False 不再选择 PPI 分支；两种参数同样返回去空值后的重复提示。 |
| 131 / L393 | FAIL | `tests.unit.test_skillmd_roundtrip.TestExportSkillAsMd.test_export_fallback_reconstructs_md` | 旧行为断言 | D2：旧医疗 profile 已拒绝；导出重建不再播回 pharma 字段。 |
| 132 / L396 | FAIL | `tests.unit.test_entry_audit_library_admin_frontend.EntryAuditLibraryAdminFrontendTests.test_entry_routing_and_failure_feedback` | 旧入口断言 | D6：admin-entry 仍读取已删 releases/page.tsx；移除该入口样本，其余七个组件与现行管理入口检查保留。 |
| 133 / L399 | FAIL | `tests.unit.test_continue_edit_form_entry.ContinueEditFormEntryTests.test_business_labels_do_not_make_ordinary_skill_chart_studio` | 旧编辑器断言 | D7：普通和旧临床元数据均走现行 conversation；不恢复 prompt/chart_studio 路由。 |
| 134 / L402 | FAIL | `tests.unit.test_continue_edit_form_entry.ContinueEditFormEntryTests.test_chart_studio_has_actual_clinical_runtime` | 旧编辑器断言 | D7：普通和旧临床元数据均走现行 conversation；不恢复 prompt/chart_studio 路由。 |
| 135 / L405 | FAIL | `tests.unit.test_entry_audit_studio_frontend.EntryAuditStudioFrontendTests.test_legacy_product_matrix_uses_form` | 旧入口断言 | D8：旧 CapabilityMatrixClient 及其 DOM 已退场；删除对应包装测试，保留资料绑定 DOM。 |

## 已执行离线验证

测试进程在应用导入前跳过自动 PG/Redis bootstrap，启用测试模式/模型 mock、临时文件根目录，拦截数据库连接及网络；Python/Node 文件守卫阻止受限配置与目录读取。失败诊断仅输出测试名、异常类型和文件/行号，不输出断言操作数或配置源码。借用主工作区现成 Python venv 与 frontend/node_modules，仅本工作区安装临时依赖链接，不改主工作区。

| 验证组 | 结果 |
| --- | --- |
| 病历合同/packet/fanout/批量、Schema、第二批删除与入口、治理核心组 | 210 项通过 |
| 引用校验/纠正、packet 输入/执行/上下文、scope、预算、批量导出、表单 | 210 项通过 |
| 新增 RecordItemsRestoration | 5 项通过 |
| 入口 DOM 包装及试跑 Source QA/资料边界 | 9 项通过 |
| general_authoring API/service/session/workflow/budget/limits/病历创作离线合同 | 336 项通过 |
| 合计 | 770 次测试执行，最终各组均 0 失败、0 错误、0 跳过；不是原 3411 项的全量替代 |
| `python3 scripts/build_runtime_capability_catalog_policy.py --check` | verified |
| 验收 manifest 精确测试选择器 AST 存在性核对 | 未解析项 0 |
| 前端 `tsc --noEmit` | 通过 |
| `npm run test:patient-records` | 全部 26 个脚本通过 |
| `npm run test:retire2a`（已加入恢复的 CheckItemsReport DOM） | 全部 5 个脚本通过；含现行台账/类别确认/说明、格式分派 |
| test:table-review 的 9 个脚本 | 全部通过；tsx CLI 在沙箱创建 IPC 管道 EPERM，逐条改用等价 `node --import tsx` 执行 |
| UserTableReviewSummary DOM 新增内嵌逐项结果反例 | 通过，正常只计数、没查成可见 |
| `npm run build` | 通过，44/44 静态页，含类型与 lint 阶段 |
| `git diff --check` | 通过 |

运行记录：最初 87 项复现旧断言失败；修复后扩展验证如上。探索性预算模块运行触及两个实际需要 PG 的类（CapacityMigrationTests、SharedInputPoolTests），连接/网络守卫拦截并出现 PoolTimeout，无数据库查询成功；随后将这两个类归入本机 PG 复跑，离线仅运行 RuntimeLimitsTests。最初目录验收索引测试暴露 PPI 遗留绑定，修正后通过。最初 ASGI 导入因临时离线环境开启 Studio 而缺少其启动凭据被拒，改为关闭该可选开关后入口导入通过；路由测试自行检查对应 router。这些环境限制未通过放宽产品安全校验来规避。

离线执行使用临时 `/private/tmp/retire2_tests.py`（安全 unittest runner）与 `/private/tmp/retire2_front.py`（安全 Node 输出/文件守卫）。各组离线选择器列于下文；可用相同参数在本机重跑，正常 PG 验收仍使用项目标准隔离测试入口。临时 runner 不属于产品代码。


离线 runner 参数统一为 `tests.unit.<下列模块/类>`：

- A（210）：test_check_items_contract.CheckItemsTests；test_per_check_packet_contract.PacketContracts；test_continue_edit_form_entry；test_skillmd_roundtrip；test_authoring_gaps_batch1.AuthoringSelectionTests；test_batch_review_ux；test_product_capability_policy_mapping；test_ability_details.AbilityDetailsTests；test_record_per_object_fanout.FanoutContracts；test_per_object_failure_isolation.SharedDispatchIsolation；test_per_object_context_txn.ScopedPreparation；test_table_check_items.TableItems；test_patient_record_result_contract；test_authoring_batch_wiring.BatchWiringContract；test_authoring_batch_wiring.BatchInventoryContract；test_runtime_capability_catalog；test_runtime_capability_catalog_acceptance；test_retire2a_deletion；test_retire2a_release；test_retire2_integrate。
- B（210）：test_check_items_basis_correction；test_check_items_basis_identity；test_check_items_reason_consistency；test_per_check_packet_executor；test_per_check_packet_input；test_per_check_packet_issue_gate；test_per_check_packet_plain_query；test_per_check_packet_pr3b；test_per_check_packet_record_context；test_per_check_packet_retrieval；test_per_check_packet_shape_object_basis；test_per_check_packet_table_headers_context_query；test_per_object_fanout_budget_context.MaterialBudgetContextTests；test_per_object_fanout_budget_context.FanoutConcurrencyTests；test_per_object_reference_scope；test_per_object_scope_basis_wiring；test_per_object_scope_contract；test_per_object_scope_service；test_runtime_limits_derived.RuntimeLimitsTests；test_batch_check_export；test_batch_check_s3s4_contract；test_authoring_form_assembler；test_authoring_form_service；test_authoring_form_upload；test_workflow_v2_encounter_runtime_limits。
- C（5）：test_retire2_check_items_restore。
- D（9）：test_entry_audit_library_admin_frontend；test_entry_audit_studio_frontend；test_skill_trial_defects.TrialSourceQaTests；test_skill_trial_defects.TrialBasisNoticeTests；test_skill_trial_defects.TrialSelectedPolicyIdentityTests；test_skill_trial_defects.TrialModelVisibleSelectionTests。
- E（336）：test_general_authoring_api；test_general_authoring_budget；test_general_authoring_clarify_refuse；test_general_authoring_limits；test_general_authoring_patient_record.CreationContracts；test_general_authoring_round2；test_general_authoring_service；test_general_authoring_session；test_general_authoring_workflow_v2。

## Claude 本机重点复跑（未执行）

按以下顺序，使用项目标准测试隔离环境；不得把旧错误清单消失或离线 mock 通过等同真实 PG 通过。

1. 病历合同启动与原复现：`test_check_items_streamed_run`、`test_check_items_contract.CheckItemsRuntimePG`、`test_general_authoring_patient_record.CreationApplyPG`。
2. 逐对象执行/隔离/恢复：`test_record_per_object_fanout.FanoutEntriesPG`、`test_per_object_failure_isolation.UnknownObjectFailuresPG`、`test_per_object_context_txn.ObjectSQLIsolationPG`、`test_per_object_fanout_budget_context.FanoutBudgetPathPG`、`test_per_object_scope_fanout_pg`。特别检查原 UnboundLocalError 两项及取消后账本完整分母。
3. 分包：`test_per_check_packet_contract.PacketLaunchPG`、`test_per_check_packet_pg`、`test_per_check_packet_record_context_pg`、`test_per_check_packet_table_pg`。覆盖冻结合同重存、同步/worker 一致性、实际读取交付、一次修复、scope、取消、恢复不重发模型。
4. 病历批量与导出：`test_batch_check_pg`、`test_batch_check_summary_pg`、`test_batch_check_s3s4_pg`、`test_batch_check_concurrency_pg`。
5. 更新过的 PG 测试：`test_table_check_items.TableItemsAuthoringPG` 与 `.TableItemsRuntimePG`、`test_authoring_form_compile_pg`、`test_skill_trial_defects.TrialLifecycleAndContentTests`、`test_skill_run_controls_pg`。确认关闭检查器仍为文字、批量草稿仍可物化、删除走共享 FK owner、现行 general 重跑控制保留。
6. 明确依赖 PG 的预算验证：`test_runtime_limits_derived.CapacityMigrationTests`、`.SharedInputPoolTests`。
7. 以上通过后重跑原本机 3411 项合并验收集合；原清单中的删除/重命名测试选择器应使用更新后的 manifest。

## 范围与交付状态

Now：本轮恢复、135 条归因、全部可运行的相关离线检查完成。Later：Claude 执行上述真实 PG 验收；不在此工作区访问数据库或服务。Not needed：恢复旧表格 fallback、TableCheckItems、PPI/旧审核/旧编辑器/旧播种，或新增执行协议、模型策略、服务及基准评测。

未读取受限配置文件、secrets、项目 storage 或 Downloads；未查询数据库，未调用真实模型，未改禁用模型及端点，未提交/暂存/推送。

READY
