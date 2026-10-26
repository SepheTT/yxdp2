# 第二批相关单测修复：第二轮

## 目标与完成条件

只处理 `retire2-related-failures.md` 中 75 条记录（33 FAIL、42 ERROR，包含同一测试的重复子案例）：恢复误删的现行依赖；更新已退役行为的断言；保留目录、出处、权限、审计、证据与发布保护。完成条件为逐条有处置、可离线执行的相关测试通过、真实 PG 复跑范围明确。本报告的 READY 表示修复可交给本机验收，不表示 12751 项已全部重新通过。

工作区与分支：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-retire2`，`chore/retire-legacy-batch2`。HEAD 保持 `2f7c8cf5f7458f5e1f0ead0579863cd830e03126`。只读比较本地 main `4c89ebd103a239f75c9846f42faeec4adba6dcb4`，未切换、提交、暂存或进行其他 Git 写操作。原有未跟踪失败清单未改动。

## 根因与处置依据

依赖链：退役删除除了移除旧执行器，也截断了仍在使用的通用读取、边界合同及治理路径；另外一些测试 fixture/断言仍选择退役的 profile、导入器或执行器。按调用所属层分别修复，未恢复旧审核图、旧表格运行器、PPI 规则执行、旧编辑器、播种、发布中心或 check_items 表格回退。

### 恢复现行依赖

| 编号 | 原因与实际处理 |
| --- | --- |
| R1 | `skill_service.revalidate_version` 的条件语句误删，变成无条件抛错。恢复只有非 deep_agent 才拒绝的判断；现有预检、runtime_status 写回及失败语义不变。 |
| R2 | 恢复 PDF 对外边界种类、合同投影/归一化、租户范围选择、KB 配置可解阻塞、固定 Skill 与可读且绑定 KB 的权限校验。权限校验使用现行 facade user/资料绑定 owner，不导入已删 review_service。主干存在这些通用边界；对应测试继续覆盖创建、冲突、归档再启用及文件 staging/失败清理。历史 PDF 合同仅可读取和诊断；`get_adapter('case_review_pdf')` 仍为 None，真实 readiness 仍阻止向已删执行器提交。未注册 clinical_table_batch 或 PPI 执行器。 |
| R3 | 恢复 `skill_normalizer/ops_scan.py` 与其告警依赖 `alerting.py`，保留来源隔离治理的消费者清单；general-only 列表不再有 rr join，断言改为同义的 `gr.external_run_id IS NULL`，不恢复旧 case 列表。完整消费者集合与排除断言保留，未降低计数或放宽白名单。监控未添加新定时任务；提醒间隔沿用 48 小时默认和显式函数参数，不复活已删除配置开关。 |
| R4 | 恢复历史已认证 chart_qc PDF 合同定义和精确元数据匹配，使现行漂移报告能识别同步、合同漂移、profile ID 漂移及未知来源；未恢复临床执行器。能力目录构建脚本同步移除这一个已恢复合同的 removed 标记；目录治理测试原样保留。 |
| R5 | 技能包摘要/入口展示不得先把持久化的 clinical_case 元数据纠正成 prompt。读取 shell 时保留已有 adapter，再处理缺省值；恢复两个主干已通过的摘要断言。创建/运行的 adapter 白名单不变。 |
| R6 | 运行配置读取与禁用执行是不同层。保留现行 case config 的字段、derived views、包摘要和入口读取；阻塞原因更新为退役后的 `unsupported_execution_profile`。未恢复 medical_strict 运行。 |
| R7 | 恢复表格材料的术语盘点与写前来源/冻结内容复核，接到当前 `user_table_review/v1` / `review_objects` 的 rows、cell_refs。只用已有显式 supply_days_mapping 赋予 frequency/route 维度；未映射、缺单元格、外来 file/hash 保持缺口。保留 owner、文件 ACL、私有来源排除、物理词去重、未知词、原文位置和写前漂移拒绝。PG fixture 同步改用现行 profile/对象结构。 |
| R8 | 恢复从所选 Skill 最新已发布版本读取显式文件合同的通用路径，逐个执行所选合同的文件要求；已有显式 snapshot 优先，严格隐式子调用检查仍先于功能开关。表格测试改为显式 xlsx/xls/csv、单文件和大小合同；不恢复 clinical_table_batch 名称推断。新增反例证明只给退役 adapter 名称不能获得文件合同。 |
| R9 | clinical_event 仍是现行 general 路径；其 PG fixture 默认插入已禁的新 medical_strict 行，先被数据库约束拒绝。改为明确 general_flexible/general，保留真实路由与精确版本 adapter 断言。未访问 PG，待本机复核。 |
| R10 | 发布保护测试不能删除。恢复 `restriction.resolve_alert` 的治理链及其依赖：锁定目标、严格回退到更旧版本、publish gate、Workflow V2 证明校验，再修改发布状态，审计/权限逻辑保留。未恢复旧 normalizer API、编辑器或发布中心入口。原 `test_the_alert_promotion_route_calls_the_gate` 保留并通过。 |

### 更新退役断言，保留混合模块的通用/治理部分

| 编号 | 原因与实际处理 |
| --- | --- |
| T1 | 删除 medical_strict 专属版本兼容测试类；不恢复其默认版本可创建、deep_agent 禁用的旧组合规则。其余 deep_agent 预检、权限、审计、工具运行测试保留。 |
| T2 | 整份删除仅针对退役功能的五个测试文件：`test_asset_mode_golden_diff`（PPI 旧表格转换）、`test_chart_qc_contract_backfill`（旧 registry 合同回填）、`test_replay_regression_pack_policy`（已删旧回放脚本）、`test_review_worker_idempotency`（仅余旧 case_skill_runs 重试初始化）、`test_v2_ab_harness_warmup`（已删旧 A/B 预热脚本）。没有恢复这些被测旧 owner。 |
| T3 | ECL 是现行能力，完整实物化和落库断言保留；只移除对已删临床 portable copier 的过时 mock。它不属于普通 SKILL.md 实物化依赖，不能为 mock 补一个空函数。 |
| T4 | frontmatter 不再推断/接收旧医疗执行 profile。显式旧 profile 断言改为被当前 execution_profile 校验拒绝；只有 pharma-category 的描述元数据不激活旧 profile。保留通用导入、目录/出处及安全检查。 |
| T5 | PPI fixture 已整体删除。把超过 800 字的已交付引用、未交付尾段及截断提示反例迁到当前 GenericTableTests，保留证据交付校验强度。 |
| T6 | 删除 PPI 药师比较/加载/CLI 生成案例与其 fixture；L7 药师复核包保留。混合 workbook 测试保留 L7 行、意见空白、验证列表，并以通用合成 workbook 继续验证公式注入转义、私有权限；没有删掉这些保护。 |
| T7 | 旧 verified asset activation owner 已退役。用现行 `publish_version` 重写为 `test_package_provenance_cannot_bypass_local_trial_chain`：有 package 来源仍须本地精确版本试跑/事实核对链，未满足时不得发布，满足后才可发布。其余六项 PG 试跑/权限/审计/漂移案例保留；本轮未连接 PG。 |
| T8 | 删除旧 case 与 PPI inline JSON 创建测试，不为它们恢复 create_review_queued；模块保留 general/clinical_event 路由测试。 |
| T9 | 存储清理本身保留。mock 查询序列按当前五个引用表更新，旧 sandbox_runs 引用改用现行 library_saved_artifacts；删除顺序、FK 阻塞、锁、环境与维护窗口断言全部保留。 |
| T10 | 旧 workflow_v1 发布/冻结入口属于退役旧流程，依据 `retire-inventory-2026-10-16.md` 的“旧版 v1 工作流”。用明确拒绝发布且无 is_published 写入的反例替换旧发布成功测试；现行 Workflow V2 证明/绕过门禁测试保留。 |
| T11 | 上轮恢复的 check_items 声明 DTO 已合法；修正“连合法旧 DTO 也必须拒绝”的断言，仍拒绝额外 scope/tools/no_concern 字段，check_runner 精确 marker 反例保留。接受 DTO 不恢复已删表格运行回退。 |
| T12 | review_runs schema 缺省值已改为 general_flexible，更新旧 medical_strict 默认断言。其余 schema/非法 profile 校验保留；该条是 PG 测试，待本机验证。 |
| T13 | 删除只要求 clinical_table_batch 自动派生启动合同的测试；其余启动合同、入口与显式合同校验保留。 |
| T14 | 删除 canonical backfill 中 medical_strict 的 package/evaluate/clinical_case 默认分支断言；保留当前 workflow/automate 与 artifact 合同断言。 |
| T15 | PPI runtime YAML 规则已退役，删除必须扫描到五维活动规则的旧断言。现存包/维度标签元数据的三项一致性测试保留；没有恢复 PPI 规则。 |
| T16 | sandbox/runs 从必须存在改为必须不存在；保留 features 和共享 package 读取入口注册断言。 |

## 原清单逐条对应

以下行号指原失败清单。相同测试名的多个子案例分别列出，未去重掩盖错误数。

| # / 原行号 | 类型 | 原测试（省略 backend.tests.unit 前缀） | 归类 | 处置依据 |
| --- | --- | --- | --- | --- |
| 1 / L3 | ERROR | `test_asset_mode_golden_diff.AssetModeGoldenDiffTests.test_converter_preserves_full_dictionary_keyset` | 测试仍在断言已删旧行为 | T2 |
| 2 / L6 | ERROR | `test_chart_qc_contract_backfill.TestChartQcContractBackfill.test_check_mode_fails_when_rows_still_need_backfill` | 测试仍在断言已删旧行为 | T2 |
| 3 / L9 | ERROR | `test_chart_qc_contract_backfill.TestChartQcContractBackfill.test_resolves_from_authoring_meta` | 测试仍在断言已删旧行为 | T2 |
| 4 / L12 | ERROR | `test_chart_qc_contract_backfill.TestChartQcContractBackfill.test_resolves_from_facts_contract_json_first` | 测试仍在断言已删旧行为 | T2 |
| 5 / L15 | ERROR | `test_chart_qc_contract_backfill.TestChartQcContractBackfill.test_resolves_legacy_metadata_columns_for_chart_qc_v1` | 测试仍在断言已删旧行为 | T2 |
| 6 / L18 | ERROR | `test_chart_qc_contract_backfill.TestChartQcContractBackfill.test_resolves_shandong_from_report_template_before_registry_default` | 测试仍在断言已删旧行为 | T2 |
| 7 / L21 | ERROR | `test_chart_qc_contract_backfill.TestChartQcContractBackfill.test_resolves_unknown_when_no_registry_default_exists` | 测试仍在断言已删旧行为 | T2 |
| 8 / L24 | ERROR | `test_chart_qc_contract_backfill.TestChartQcContractBackfill.test_resolves_v2_catalog_metadata_from_authoring_meta` | 测试仍在断言已删旧行为 | T2 |
| 9 / L27 | ERROR | `test_deep_agent_runtime.TestPreflight.test_revalidate_success` | 误删现行依赖 | R1 |
| 10 / L30 | ERROR | `test_ecl_column_plumbing.TestEclPlumbing.test_materialize_local_package_real_path_persists_ecl` | 测试仍在断言已删旧行为 | T3 |
| 11 / L33 | ERROR | `test_external_admin_exposure_prC.AdminExposureApiServiceTests.test_create_allows_custom_external_skill_id_when_suggested_id_is_taken` | 误删现行依赖 | R2 |
| 12 / L36 | ERROR | `test_external_admin_exposure_prC.AdminExposureApiServiceTests.test_create_case_review_exposure_allows_kb_setup_runtime_options` | 误删现行依赖 | R2 |
| 13 / L39 | ERROR | `test_external_admin_exposure_prC.AdminExposureApiServiceTests.test_create_reactivates_archived_exposure_for_same_tenant_external_id` | 误删现行依赖 | R2 |
| 14 / L42 | ERROR | `test_external_skill_facade_pr1.ProductionSkillRunsViewConsumerRosterTests.test_exclude_consumers_apply_facade_filter` | 误删现行依赖 | R3 |
| 15 / L45 | ERROR | `test_external_skill_facade_pr2.ExternalSkillFacadeCreateRunTests.test_artifact_file_is_cleaned_when_artifact_insert_fails` | 误删现行依赖 | R2 |
| 16 / L48 | ERROR | `test_external_skill_facade_pr2.ExternalSkillFacadeCreateRunTests.test_case_review_pdf_rejects_multiple_files_before_staging` | 误删现行依赖 | R2 |
| 17 / L51 | ERROR | `test_external_skill_facade_pr2.ExternalSkillFacadeCreateRunTests.test_default_max_file_size_is_enforced` | 误删现行依赖 | R2 |
| 18 / L54 | ERROR | `test_external_skill_facade_pr2.ExternalSkillFacadeCreateRunTests.test_pdf_artifact_uses_server_generated_storage_key` | 误删现行依赖 | R2 |
| 19 / L57 | ERROR | `test_github_import.TestFrontmatter.test_fm9_pharma_field_inferred_medical` | 测试仍在断言已删旧行为 | T4 |
| 20 / L60 | ERROR | `test_l7_kb_relaxed_limits.RelaxedLimitsTests.test_ppi_quote_beyond_800_is_accepted_but_unserved_tail_and_notice_are_rejected` | 测试仍在断言已删旧行为 | T5 |
| 21 / L63 | ERROR | `test_pharmacist_review_packet.PacketTests.test_ppi_missing_failed_pending_skipped_and_saved_precedence` | 测试仍在断言已删旧行为 | T6 |
| 22 / L66 | ERROR | `test_pharmacist_review_packet.PacketTests.test_ppi_rejects_ambiguous_incomplete_or_foreign_identity` | 测试仍在断言已删旧行为 | T6 |
| 23 / L69 | ERROR | `test_pharmacist_review_packet.PacketTests.test_ppi_rejects_ambiguous_incomplete_or_foreign_identity` | 测试仍在断言已删旧行为 | T6 |
| 24 / L72 | ERROR | `test_pharmacist_review_packet.PacketTests.test_ppi_rejects_ambiguous_incomplete_or_foreign_identity` | 测试仍在断言已删旧行为 | T6 |
| 25 / L75 | ERROR | `test_pharmacist_review_packet.PacketTests.test_ppi_rejects_ambiguous_incomplete_or_foreign_identity` | 测试仍在断言已删旧行为 | T6 |
| 26 / L78 | ERROR | `test_pharmacist_review_packet.PacketTests.test_ppi_rejects_ambiguous_incomplete_or_foreign_identity` | 测试仍在断言已删旧行为 | T6 |
| 27 / L81 | ERROR | `test_pharmacist_review_packet.PacketTests.test_ppi_rejects_ambiguous_incomplete_or_foreign_identity` | 测试仍在断言已删旧行为 | T6 |
| 28 / L84 | ERROR | `test_pharmacist_review_packet.PacketTests.test_ppi_serial_join_ignores_item_index_and_sorts_disagreements` | 测试仍在断言已删旧行为 | T6 |
| 29 / L87 | ERROR | `test_pharmacist_review_packet.PacketTests.test_workbooks_have_same_rows_blank_reviews_validation_and_no_formulas` | 测试仍在断言已删旧行为 | T6 |
| 30 / L90 | ERROR | `test_publish_patient_record_trial.TrialGatePG.test_actual_verified_import_activation_requires_local_trial_chain` | 测试仍在断言已删旧行为 | T7 |
| 31 / L93 | ERROR | `test_replay_regression_pack_policy.ReplayRegressionPackPolicyTests.test_replay_reasoning_variant_passes_resolved_policy_to_runtime_helper` | 测试仍在断言已删旧行为 | T2 |
| 32 / L96 | ERROR | `test_review_worker_idempotency.TestReviewWorkerFailureRecoveryDb.test_ensure_initial_case_skill_runs_resets_running_retry_attempt` | 测试仍在断言已删旧行为 | T2 |
| 33 / L99 | ERROR | `test_skill_run_router_service_db.TestSkillRunRouterServiceDb.test_create_skill_run_case_routes_without_skills_runtime_adapter_column` | 测试仍在断言已删旧行为 | T8 |
| 34 / L102 | ERROR | `test_skill_run_router_service_db.TestSkillRunRouterServiceDb.test_create_skill_run_clinical_event_routes_general_from_skill_version_runtime_adapter` | 误删现行依赖 | R9 |
| 35 / L105 | ERROR | `test_skill_run_router_service_db.TestSkillRunRouterServiceDb.test_create_skill_run_prescription_json_accepts_inline_json_without_file` | 测试仍在断言已删旧行为 | T8 |
| 36 / L108 | ERROR | `test_storage_cleanup_service.TestStorageCleanupService.test_plan_legacy_storage_cleanup_excludes_fk_blocked_files` | 测试仍在断言已删旧行为 | T9 |
| 37 / L111 | ERROR | `test_terminology_collection_s4.InventoryPG.test_table_frozen_material_unknown_and_acl` | 误删现行依赖 | R7 |
| 38 / L114 | ERROR | `test_v2_ab_harness_warmup.WarmPdfParserResolvesViaRequireLocalPath.test_warmup_aborts_on_warm_a_warm_b_drift` | 测试仍在断言已删旧行为 | T2 |
| 39 / L117 | ERROR | `test_v2_ab_harness_warmup.WarmPdfParserResolvesViaRequireLocalPath.test_warmup_does_not_use_stored_path_when_storage_key_set` | 测试仍在断言已删旧行为 | T2 |
| 40 / L120 | ERROR | `test_v2_ab_harness_warmup.WarmPdfParserResolvesViaRequireLocalPath.test_warmup_propagates_resolver_error` | 测试仍在断言已删旧行为 | T2 |
| 41 / L123 | ERROR | `test_v2_ab_harness_warmup.WarmPdfParserResolvesViaRequireLocalPath.test_warmup_uses_require_local_path_not_stored_path` | 测试仍在断言已删旧行为 | T2 |
| 42 / L126 | ERROR | `test_workflow_skill_runtime.TestPublishWorkflowVersion.test_publish_version_validates_and_freezes_workflow` | 测试仍在断言已删旧行为 | T10 |
| 43 / L129 | FAIL | `test_authoring_check_scope.AuthoringCheckScopeTests.test_marker_is_exact_and_old_contract_remains_strict` | 测试仍在断言已删旧行为 | T11 |
| 44 / L132 | FAIL | `test_deep_agent_runtime.TestMedicalStrictNoRegression.test_create_version_deep_agent_on_medical_strict_rejected` | 测试仍在断言已删旧行为 | T1 |
| 45 / L135 | FAIL | `test_dual_skill_model.TestDualSkillSchema.test_review_runs_engine_profile_default` | 测试仍在断言已删旧行为 | T12 |
| 46 / L138 | FAIL | `test_external_admin_exposure_prC.AdminExposureApiServiceTests.test_create_rejects_custom_external_skill_id_when_already_taken` | 误删现行依赖 | R2 |
| 47 / L141 | FAIL | `test_external_profile_publish_prI.ExternalProfileDriftReportTests.test_drift_report_detects_contract_and_profile_id_drift` | 误删现行依赖 | R4 |
| 48 / L144 | FAIL | `test_external_profile_publish_prI.ExternalProfileDriftReportTests.test_drift_report_marks_in_sync_profile_rows` | 误删现行依赖 | R4 |
| 49 / L147 | FAIL | `test_external_profile_publish_prI.ExternalProfileDriftReportTests.test_drift_report_treats_legacy_sources_as_unknown_without_crashing` | 误删现行依赖 | R4 |
| 50 / L150 | FAIL | `test_external_profile_publish_prI.ExternalProfileDriftReportTests.test_drift_report_treats_null_optional_fields_as_missing` | 误删现行依赖 | R4 |
| 51 / L153 | FAIL | `test_external_skill_facade_pr1.ExternalSkillFacadeDefaultHidingTests.test_unified_skill_run_list_hides_facade_runs_by_default` | 误删现行依赖 | R3 |
| 52 / L156 | FAIL | `test_external_skill_facade_pr1.ProductionSkillRunsViewConsumerRosterTests.test_exclude_consumers_apply_facade_filter` | 误删现行依赖 | R3 |
| 53 / L159 | FAIL | `test_external_skill_facade_pr1.ProductionSkillRunsViewConsumerRosterTests.test_production_skill_runs_view_consumers_are_classified` | 误删现行依赖 | R3 |
| 54 / L162 | FAIL | `test_github_import.TestFrontmatter.test_fm10_pharma_profile_without_review_type_raises` | 测试仍在断言已删旧行为 | T4 |
| 55 / L165 | FAIL | `test_github_import.TestFrontmatter.test_fm11_implicit_pharma_category_without_review_type_raises` | 测试仍在断言已删旧行为 | T4 |
| 56 / L168 | FAIL | `test_github_import.TestFrontmatter.test_fm5_medical_strict_requires_review_type` | 测试仍在断言已删旧行为 | T4 |
| 57 / L171 | FAIL | `test_launch_contract.TestInferLaunchContract.test_clinical_table_batch_derives_v2_contract` | 测试仍在断言已删旧行为 | T13 |
| 58 / L174 | FAIL | `test_launch_input_validator.LaunchInputValidatorTests.test_launch_contract_snapshot_can_drive_table_batch_validation` | 误删现行依赖 | R8 |
| 59 / L177 | FAIL | `test_launch_input_validator.LaunchInputValidatorTests.test_non_table_batch_skill_does_not_validate_files` | 误删现行依赖 | R8 |
| 60 / L180 | FAIL | `test_launch_input_validator.LaunchInputValidatorTests.test_table_batch_accepts_case_xlsx_file` | 误删现行依赖 | R8 |
| 61 / L183 | FAIL | `test_launch_input_validator.LaunchInputValidatorTests.test_table_batch_rejects_multiple_files` | 误删现行依赖 | R8 |
| 62 / L186 | FAIL | `test_launch_input_validator.LaunchInputValidatorTests.test_table_batch_rejects_pdf_file` | 误删现行依赖 | R8 |
| 63 / L189 | FAIL | `test_pharmacist_review_packet.PacketTests.test_cli_fixture_never_connects_database_and_prints_only_counts_paths` | 测试仍在断言已删旧行为 | T6 |
| 64 / L192 | FAIL | `test_phase1_skill_backfill.TestPhase1SkillBackfill.test_infer_skill_patch_defaults_medical_to_package_evaluate` | 测试仍在断言已删旧行为 | T14 |
| 65 / L195 | FAIL | `test_phase1_skill_backfill.TestPhase1SkillBackfill.test_infer_version_patch_sets_clinical_defaults` | 测试仍在断言已删旧行为 | T14 |
| 66 / L198 | FAIL | `test_phase2_external_api_readiness.ExternalApiReadinessProfileTests.test_clinical_profile_readiness_accepts_active_tenant_exposure` | 误删现行依赖 | R2 |
| 67 / L201 | FAIL | `test_phase2_external_api_readiness.ExternalApiReadinessProfileTests.test_clinical_profile_readiness_blocks_inactive_tenant_exposure` | 误删现行依赖 | R2 |
| 68 / L204 | FAIL | `test_ppi_rule_dimensions.PpiRuleDimensionGovernanceTests.test_runtime_yaml_rules_use_known_dimensions_and_rule_groups` | 测试仍在断言已删旧行为 | T15 |
| 69 / L207 | FAIL | `test_retire_legacy_routes.TestRetiredLegacyRoutes.test_main_does_not_register_retired_routes` | 测试仍在断言已删旧行为 | T16 |
| 70 / L210 | FAIL | `test_skill_package_read_path.TestSkillPackageReadPath.test_get_skill_detail_includes_package_summary_from_best_version` | 误删现行依赖 | R5 |
| 71 / L213 | FAIL | `test_skill_package_read_path.TestSkillPackageReadPath.test_list_skills_includes_package_summary_from_best_version` | 误删现行依赖 | R5 |
| 72 / L216 | FAIL | `test_skill_run_service.TestRunConfigV2.test_run_config_v2_returns_normalized_case_config` | 误删现行依赖 | R6 |
| 73 / L219 | FAIL | `test_storage_cleanup_service.TestStorageCleanupService.test_apply_legacy_storage_cleanup_deletes_in_required_order` | 测试仍在断言已删旧行为 | T9 |
| 74 / L222 | FAIL | `test_storage_cleanup_service.TestStorageCleanupService.test_plan_legacy_storage_cleanup_summarizes_targets` | 测试仍在断言已删旧行为 | T9 |
| 75 / L225 | FAIL | `test_workflow_v2_publish_proof.TestPublishBypassRoutes.test_the_alert_promotion_route_calls_the_gate` | 误删现行依赖 | R10 |

## 已执行验证

- 最终去重后的相关离线集：**611 项通过，0 失败、0 错误、0 跳过**。包括所有仍适用的失败模块离线部分、新增 10 项恢复/反例、deep_agent 可离线部分、Skill 运行配置、完整启动合同、能力目录与来源治理、发布保护、生命周期/权限、第二批删除与 check_items 恢复回归。
- `scripts/build_runtime_capability_catalog_policy.py --check`：verified；能力目录测试未删、未降低覆盖要求。
- 本轮 32 个新增/修改 Python 文件 AST 语法检查通过（含待 PG 执行的测试）。`git diff --check` 通过。最后把异常输出保护案例接到现行 L7 CLI 后，药师复核包模块另行 17 项复跑通过。
- 原 3407 项平台集合和 12751 项相关集合没有完整重跑；没有将 mock/静态检查称为真实 PG 或端到端通过。

执行环境：借用主工作区已有 Python venv，导入路径指向本工作区。临时 runner 禁止自动数据库 bootstrap、网络、真实 PG 连接及受限文件读取，模型 mock、临时运行目录。没有读取本地敏感配置文件、受限目录或打印敏感源码；测试诊断只记录测试名、异常类别、文件和行号，不输出断言操作数。Git 操作仅为只读状态/历史/差异检查。没有启停服务、读业务数据库或改动模型/端点。

探索性扩跑曾在 60 个 deep_agent/stream 案例触发禁止连接的守卫：这些测试虽有模型/沙箱 mock，现行路径仍访问模型快照/审计等持久 owner，不能在本轮伪造数据库成功。部分测试把早期连接阻断包装成运行错误，继而呈现后置断言失败。这 60 项没有删除、改松或计入最终 611；已归入本机复跑。两个发布限制 PG 类也被连接守卫拒绝，未计入离线通过。没有真实连接或业务查询成功。

离线选择器与安全输出记录：`/private/tmp/retire2_fix2_selectors.json`、`/private/tmp/retire2_fix2_pg_dependent.json`、`/private/tmp/retire2_fix2_final.json`；临时安全 runner `/private/tmp/retire2_fix2_tests.py`。这些临时文件不属于产品交付或测试绕过。

最终离线选择器（模块整体；单独标明的类除外）：

- `tests.unit.test_external_skill_facade_pr1`
- `tests.unit.test_external_profile_publish_prI`
- `tests.unit.test_skill_package_read_path`
- `tests.unit.test_launch_input_validator`
- `tests.unit.test_external_admin_exposure_prC`
- `tests.unit.test_external_skill_facade_pr2`
- `tests.unit.test_authoring_check_scope`
- `tests.unit.test_github_import`
- `tests.unit.test_l7_kb_relaxed_limits`
- `tests.unit.test_pharmacist_review_packet`
- `tests.unit.test_storage_cleanup_service`
- `tests.unit.test_workflow_skill_runtime`
- `tests.unit.test_phase1_skill_backfill`
- `tests.unit.test_phase2_external_api_readiness`
- `tests.unit.test_ppi_rule_dimensions`
- `tests.unit.test_retire_legacy_routes`
- `tests.unit.test_workflow_v2_publish_proof`
- `tests.unit.test_deep_agent_runtime.TestPreflight`
- `tests.unit.test_terminology_collection_s4.InventoryPure`
- `tests.unit.test_deep_agent_runtime`
- `tests.unit.test_skill_run_service`
- `tests.unit.test_launch_contract`
- `tests.unit.test_dual_skill_model.TestFeatureFlags`
- `tests.unit.test_retire2_fix2_restore`
- `tests.unit.test_runtime_capability_catalog`
- `tests.unit.test_runtime_capability_catalog_acceptance`
- `tests.unit.test_retire2_integrate`
- `tests.unit.test_retire2a_deletion`
- `tests.unit.test_retire2a_release`
- `tests.unit.test_retire2_check_items_restore`
- `tests.unit.test_publish_gate_errors`
- `tests.unit.test_skill_publish_restriction_api`
- `tests.unit.test_skill_lifecycle_pr1a_auth`
- `tests.unit.test_skill_normalizer_publish_readiness`
- `tests.unit.test_skill_lifecycle_service`

## 建议 Claude 本机连库复跑（本轮未执行）

使用项目标准隔离测试环境；沿用脱敏结果收集器，不输出失败断言的完整操作数或配置源码。

1. 本轮现行依赖原复现：`test_external_skill_facade_pr1`、`test_external_skill_facade_pr2`、`test_external_admin_exposure_prC`、`test_external_profile_publish_prI`、`test_phase2_external_api_readiness`、`test_skill_package_read_path`、`test_launch_input_validator`、`test_skill_run_service`。这些模块的离线部分已通过；连库运行用于检验真实权限和持久化边界。
2. `test_ecl_column_plumbing`：尤其普通 SKILL.md 实物化后的 evidence_convergence 落库；已删旧 copier mock 不得补回。`test_skill_run_router_service_db`：尤其 general_flexible/general 的 clinical_event 精确版本路由。
3. `test_terminology_collection_s4` 全模块：当前通用表格 profile、未知词/原文位置、失败对象仍计入、来源 ACL、私有来源排除、幂等与写前漂移。另跑 `test_retire2_fix2_restore` 的 10 个离线反例作为对照。
4. `test_publish_patient_record_trial` 全模块：含重写的 package provenance 不能绕过本地试跑/人工事实核对；`test_dual_skill_model` 全模块：含新的 review_runs general_flexible 默认值。
5. `test_deep_agent_runtime` 与 `test_skill_run_service` 全模块：补齐被离线守卫拦截的 60 项模型快照/审计依赖路径，重点包括 code-block/ReAct/context/empty-envelope 与 authoring stream。不得把守卫下的后置断言失败直接归为新的实现缺陷。
6. 恢复的告警治理链：`test_skill_normalizer_restriction`、`test_skill_publish_restricted_default`、`test_publish_restricted_orthogonal_to_status`；并复跑 `test_workflow_v2_publish_proof`，确认告警回退发布不能绕过 V2 证明。
7. 上述通过后，复跑原 3407 平台验收与 12751 相关集合。原显式选择器若指向已删测试，按本报告替换为保留模块/新方法，不恢复退役实现。

## 范围与状态

Now：75 条逐项归因与代码/测试处置、611 项可离线相关回归及目录/语法/格式校验完成。Later：上述真实 PG 与原两套本机集合验收。Not needed：恢复任何旧审核/PPI/clinical_table_batch 执行链、旧导入器/编辑器、添加服务或定时任务、扩大模型/部署策略、Git 提交或发布。

READY
