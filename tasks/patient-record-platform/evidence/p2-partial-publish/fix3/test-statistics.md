# 完整模块测试统计

汇总：{"run": 1395, "passed": 1314, "failures": 1, "errors": 35, "skipped": 62, "baseline": 3, "blocked": 33, "unexplained": 0}

范围：63 个关键词匹配模块 + 53 个病历模块，去重 112 个模块；另执行 offline_tests.py 默认 6 项。通过数按 unittest addSuccess 计，子测试不另计；setUpClass 错误不计入 run，但列入 E，不能把 E 简单当作失败用例数。

| 模块 | Run | Pass | F | E | Skip | 与提供的基线失败清单比较 |
|---|---:|---:|---:|---:|---:|---|
| [test_agent_runtime_phase6_pg](logs/test_agent_runtime_phase6_pg.log) | 56 | 0 | 0 | 0 | 56 | 跳过 56 |
| [test_agent_capability_composable_finalization](logs/test_agent_capability_composable_finalization.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |
| [test_agent_composable_completion_loop](logs/test_agent_composable_completion_loop.log) | 20 | 20 | 0 | 0 | 0 | 无当前失败 |
| [test_agent_composable_qfo_integration](logs/test_agent_composable_qfo_integration.log) | 27 | 27 | 0 | 0 | 0 | 无当前失败 |
| [test_agent_controlled_excerpt_native_service](logs/test_agent_controlled_excerpt_native_service.log) | 40 | 40 | 0 | 0 | 0 | 无当前失败 |
| [test_agent_default_policy](logs/test_agent_default_policy.log) | 9 | 9 | 0 | 0 | 0 | 无当前失败 |
| [test_agent_input_measurement](logs/test_agent_input_measurement.log) | 11 | 10 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_agent_model_gateway](logs/test_agent_model_gateway.log) | 11 | 11 | 0 | 0 | 0 | 无当前失败 |
| [test_agent_runtime_chat_activity_service](logs/test_agent_runtime_chat_activity_service.log) | 14 | 14 | 0 | 0 | 0 | 无当前失败 |
| [test_agent_runtime_phase6_host_policy](logs/test_agent_runtime_phase6_host_policy.log) | 7 | 6 | 1 | 0 | 0 | 离线环境阻塞 1 |
| [test_chat_answer_support_boundary](logs/test_chat_answer_support_boundary.log) | 12 | 12 | 0 | 0 | 0 | 无当前失败 |
| [test_chat_delivery_fix](logs/test_chat_delivery_fix.log) | 8 | 8 | 0 | 0 | 0 | 无当前失败 |
| [test_chat_evidence_display_service](logs/test_chat_evidence_display_service.log) | 15 | 15 | 0 | 0 | 0 | 无当前失败 |
| [test_chat_model_reference](logs/test_chat_model_reference.log) | 7 | 7 | 0 | 0 | 0 | 无当前失败 |
| [test_chat_model_reference_pg](logs/test_chat_model_reference_pg.log) | 4 | 0 | 0 | 0 | 4 | 跳过 4 |
| [test_chat_rank_fusion](logs/test_chat_rank_fusion.log) | 5 | 5 | 0 | 0 | 0 | 无当前失败 |
| [test_chat_release_candidate](logs/test_chat_release_candidate.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |
| [test_chat_review_conversation_input](logs/test_chat_review_conversation_input.log) | 8 | 8 | 0 | 0 | 0 | 无当前失败 |
| [test_chat_review_delta_recovery](logs/test_chat_review_delta_recovery.log) | 7 | 7 | 0 | 0 | 0 | 无当前失败 |
| [test_chat_review_recovery](logs/test_chat_review_recovery.log) | 10 | 10 | 0 | 0 | 0 | 无当前失败 |
| [test_chat_review_revision_binding](logs/test_chat_review_revision_binding.log) | 4 | 4 | 0 | 0 | 0 | 无当前失败 |
| [test_composable_candidate_capacity](logs/test_composable_candidate_capacity.log) | 4 | 4 | 0 | 0 | 0 | 无当前失败 |
| [test_composable_candidate_reference_protocol](logs/test_composable_candidate_reference_protocol.log) | 8 | 8 | 0 | 0 | 0 | 无当前失败 |
| [test_composable_delivery_boundary](logs/test_composable_delivery_boundary.log) | 39 | 39 | 0 | 0 | 0 | 无当前失败 |
| [test_composable_parent_boundary](logs/test_composable_parent_boundary.log) | 17 | 17 | 0 | 0 | 0 | 无当前失败 |
| [test_composable_review_citation_recovery](logs/test_composable_review_citation_recovery.log) | 18 | 18 | 0 | 0 | 0 | 无当前失败 |
| [test_composable_review_fix_scope](logs/test_composable_review_fix_scope.log) | 13 | 13 | 0 | 0 | 0 | 无当前失败 |
| [test_composable_terminal_delivery](logs/test_composable_terminal_delivery.log) | 10 | 10 | 0 | 0 | 0 | 无当前失败 |
| [test_composable_tool_execution_failure](logs/test_composable_tool_execution_failure.log) | 9 | 9 | 0 | 0 | 0 | 无当前失败 |
| [test_controlled_table_routing](logs/test_controlled_table_routing.log) | 7 | 7 | 0 | 0 | 0 | 无当前失败 |
| [test_default_agent_e_real_scoring](logs/test_default_agent_e_real_scoring.log) | 19 | 19 | 0 | 0 | 0 | 无当前失败 |
| [test_document_composable_chat](logs/test_document_composable_chat.log) | 9 | 9 | 0 | 0 | 0 | 无当前失败 |
| [test_document_composable_closeout](logs/test_document_composable_closeout.log) | 5 | 5 | 0 | 0 | 0 | 无当前失败 |
| [test_document_evidence_presentation](logs/test_document_evidence_presentation.log) | 10 | 10 | 0 | 0 | 0 | 无当前失败 |
| [test_document_evidence_recognition](logs/test_document_evidence_recognition.log) | 16 | 16 | 0 | 0 | 0 | 无当前失败 |
| [test_document_find_navigation](logs/test_document_find_navigation.log) | 13 | 13 | 0 | 0 | 0 | 无当前失败 |
| [test_document_keyword_discovery](logs/test_document_keyword_discovery.log) | 14 | 11 | 0 | 3 | 0 | 离线环境阻塞 3 |
| [test_document_reading_groups](logs/test_document_reading_groups.log) | 21 | 21 | 0 | 0 | 0 | 无当前失败 |
| [test_document_retrieval_gateway](logs/test_document_retrieval_gateway.log) | 87 | 86 | 0 | 0 | 1 | 跳过 1 |
| [test_document_source_anchored_reading](logs/test_document_source_anchored_reading.log) | 17 | 17 | 0 | 0 | 0 | 无当前失败 |
| [test_document_source_json_review](logs/test_document_source_json_review.log) | 16 | 16 | 0 | 0 | 0 | 无当前失败 |
| [test_document_source_limited_explanation_service](logs/test_document_source_limited_explanation_service.log) | 25 | 25 | 0 | 0 | 0 | 无当前失败；补充 scripts 路径后通过 |
| [test_document_source_relation_guard](logs/test_document_source_relation_guard.log) | 4 | 4 | 0 | 0 | 0 | 无当前失败 |
| [test_document_table_result](logs/test_document_table_result.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |
| [test_evidence_model_view](logs/test_evidence_model_view.log) | 12 | 12 | 0 | 0 | 0 | 无当前失败 |
| [test_host_bound_review_decisions](logs/test_host_bound_review_decisions.log) | 11 | 11 | 0 | 0 | 0 | 无当前失败 |
| [test_host_owned_notice](logs/test_host_owned_notice.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |
| [test_library_document_chat_service](logs/test_library_document_chat_service.log) | 17 | 17 | 0 | 0 | 0 | 无当前失败 |
| [test_limited_explanation_review_pair_contract](logs/test_limited_explanation_review_pair_contract.log) | 2 | 2 | 0 | 0 | 0 | 无当前失败；补充 scripts 路径后通过 |
| [test_partial_publication](logs/test_partial_publication.log) | 13 | 13 | 0 | 0 | 0 | 无当前失败 |
| [test_partial_publication_fix1](logs/test_partial_publication_fix1.log) | 3 | 3 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_api](logs/test_patient_record_api.log) | 0 | 0 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_audit](logs/test_patient_record_audit.log) | 0 | 0 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_coverage](logs/test_patient_record_coverage.log) | 8 | 7 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_document_ownership](logs/test_patient_record_document_ownership.log) | 9 | 0 | 0 | 9 | 0 | 离线环境阻塞 9 |
| [test_patient_record_facts](logs/test_patient_record_facts.log) | 31 | 31 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix1](logs/test_patient_record_facts_fix1.log) | 10 | 10 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix10](logs/test_patient_record_facts_fix10.log) | 11 | 11 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix11](logs/test_patient_record_facts_fix11.log) | 24 | 24 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix12](logs/test_patient_record_facts_fix12.log) | 13 | 13 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix13](logs/test_patient_record_facts_fix13.log) | 5 | 5 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix2](logs/test_patient_record_facts_fix2.log) | 13 | 13 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix3](logs/test_patient_record_facts_fix3.log) | 8 | 8 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix4](logs/test_patient_record_facts_fix4.log) | 16 | 16 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix5](logs/test_patient_record_facts_fix5.log) | 5 | 5 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix6](logs/test_patient_record_facts_fix6.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix7](logs/test_patient_record_facts_fix7.log) | 15 | 15 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_fix8](logs/test_patient_record_facts_fix8.log) | 12 | 12 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_facts_fix9](logs/test_patient_record_facts_fix9.log) | 11 | 11 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_replay](logs/test_patient_record_facts_replay.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_facts_speed](logs/test_patient_record_facts_speed.log) | 6 | 6 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_facts_storage](logs/test_patient_record_facts_storage.log) | 0 | 0 | 0 | 6 | 0 | 离线环境阻塞 6 |
| [test_patient_record_identity](logs/test_patient_record_identity.log) | 8 | 8 | 0 | 2 | 0 | 离线环境阻塞 2 |
| [test_patient_record_identity_fixb](logs/test_patient_record_identity_fixb.log) | 9 | 9 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_inline_images](logs/test_patient_record_inline_images.log) | 11 | 11 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_m5a](logs/test_patient_record_m5a.log) | 0 | 0 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_models](logs/test_patient_record_models.log) | 7 | 7 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_p2m1](logs/test_patient_record_p2m1.log) | 29 | 29 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_p2m1_pg](logs/test_patient_record_p2m1_pg.log) | 0 | 0 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_p2m2](logs/test_patient_record_p2m2.log) | 29 | 29 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_p2m2_fix1](logs/test_patient_record_p2m2_fix1.log) | 16 | 16 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_p2m2_fix2](logs/test_patient_record_p2m2_fix2.log) | 18 | 18 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_p2m2_fix3](logs/test_patient_record_p2m2_fix3.log) | 22 | 22 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_p2m2_fix4](logs/test_patient_record_p2m2_fix4.log) | 10 | 10 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_p2m2_pg](logs/test_patient_record_p2m2_pg.log) | 0 | 0 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_pages](logs/test_patient_record_pages.log) | 23 | 22 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_processing](logs/test_patient_record_processing.log) | 0 | 0 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_patient_record_qa_comparison](logs/test_patient_record_qa_comparison.log) | 11 | 11 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_reading](logs/test_patient_record_reading.log) | 12 | 12 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_scan_hint](logs/test_patient_record_scan_hint.log) | 9 | 9 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_search_table](logs/test_patient_record_search_table.log) | 4 | 4 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_sourceqa_answerability_policy](logs/test_patient_record_sourceqa_answerability_policy.log) | 4 | 4 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_sourceqa_enhanced](logs/test_patient_record_sourceqa_enhanced.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_sourceqa_enhanced_fix1](logs/test_patient_record_sourceqa_enhanced_fix1.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_sourceqa_enhanced_fix2](logs/test_patient_record_sourceqa_enhanced_fix2.log) | 3 | 3 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_sourceqa_enhanced_fix3](logs/test_patient_record_sourceqa_enhanced_fix3.log) | 3 | 3 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_sourceqa_enhanced_runtime](logs/test_patient_record_sourceqa_enhanced_runtime.log) | 12 | 12 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_sourceqa_fix2](logs/test_patient_record_sourceqa_fix2.log) | 11 | 11 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_sourceqa_isolation](logs/test_patient_record_sourceqa_isolation.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_sourceqa_trial](logs/test_patient_record_sourceqa_trial.log) | 22 | 22 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_structure](logs/test_patient_record_structure.log) | 10 | 10 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_structure_fix1](logs/test_patient_record_structure_fix1.log) | 12 | 12 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_structure_fix2](logs/test_patient_record_structure_fix2.log) | 4 | 4 | 0 | 0 | 0 | 无当前失败 |
| [test_patient_record_structure_storage](logs/test_patient_record_structure_storage.log) | 0 | 0 | 0 | 1 | 0 | 离线环境阻塞 1 |
| [test_review_segment_span_schema](logs/test_review_segment_span_schema.log) | 5 | 5 | 0 | 0 | 0 | 无当前失败 |
| [test_revision_failure_display](logs/test_revision_failure_display.log) | 8 | 8 | 0 | 0 | 0 | 无当前失败 |
| [test_selected_copy_title](logs/test_selected_copy_title.log) | 20 | 19 | 0 | 1 | 0 | 原有失败 1 |
| [test_source_continuation_freeze](logs/test_source_continuation_freeze.log) | 4 | 3 | 0 | 1 | 0 | 原有失败 1 |
| [test_source_qa_contract](logs/test_source_qa_contract.log) | 18 | 18 | 0 | 0 | 0 | 无当前失败 |
| [test_source_read_lifecycle](logs/test_source_read_lifecycle.log) | 9 | 8 | 0 | 1 | 0 | 原有失败 1 |
| [test_ten_drug_frozen_review_ab](logs/test_ten_drug_frozen_review_ab.log) | 5 | 4 | 0 | 0 | 1 | 跳过 1 |
| [test_unified_chat_artifacts](logs/test_unified_chat_artifacts.log) | 56 | 56 | 0 | 0 | 0 | 无当前失败 |
| [offline_tests](logs/offline_tests.log) | 6 | 6 | 0 | 0 | 0 | 无当前失败 |

## 未通过与跳过的具体原因

- **跳过** `test_agent_runtime_phase6_pg` 共 56 项：PostgreSQL is required
- **环境阻塞** `test_delayed_gateway_response_within_tool_deadline_preserves_exact_receipt (backend.tests.unit.test_agent_input_measurement.InputMeasurementTests.test_delayed_gateway_response_within_tool_deadline_preserves_exact_receipt)`：`RuntimeError: FIX3_OFFLINE_BLOCKED: socket.bind`。
- **环境阻塞** `test_host_api_rejects_non_object_state_and_invalid_finalizer_contract (backend.tests.unit.test_agent_runtime_phase6_host_policy.AgentRuntimePhase6HostPolicyTests.test_host_api_rejects_non_object_state_and_invalid_finalizer_contract)`：`AssertionError: 503 != 422`。
- **跳过** `test_chat_model_reference_pg` 共 4 项：opt-in temp-table PostgreSQL tests
- **环境阻塞** `test_real_postgres_discovery_timeout_preserves_outer_transaction (backend.tests.unit.test_document_keyword_discovery.DiscoveryGatewayTests.test_real_postgres_discovery_timeout_preserves_outer_transaction)`：`RuntimeError: FIX3_OFFLINE_BLOCKED: database connection`。
- **环境阻塞** `test_real_postgres_literal_discovery_filters_exact_versions_and_bounds_results (backend.tests.unit.test_document_keyword_discovery.DiscoveryGatewayTests.test_real_postgres_literal_discovery_filters_exact_versions_and_bounds_results)`：`RuntimeError: FIX3_OFFLINE_BLOCKED: database connection`。
- **环境阻塞** `test_real_postgres_ranks_question_qualifiers_before_page_and_paginates_exact_scope (backend.tests.unit.test_document_keyword_discovery.DiscoveryGatewayTests.test_real_postgres_ranks_question_qualifiers_before_page_and_paginates_exact_scope)`：`RuntimeError: FIX3_OFFLINE_BLOCKED: database connection`。
- **跳过** `test_document_retrieval_gateway` 共 1 项：local PostgreSQL unavailable: FIX3_OFFLINE_BLOCKED: database connection
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_api.PatientRecordApiTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_audit.PatientRecordAuditTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_transactional_backfill_dry_run_idempotency_and_hash_guard (backend.tests.unit.test_patient_record_coverage.CoverageBackfillTests.test_transactional_backfill_dry_run_idempotency_and_hash_guard)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_encounter_document_can_own_all_four_sources_after_restart (backend.tests.unit.test_patient_record_document_ownership.PatientRecordDocumentOwnershipTests.test_encounter_document_can_own_all_four_sources_after_restart)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_fresh_initialization_twice_is_identical (backend.tests.unit.test_patient_record_document_ownership.PatientRecordDocumentOwnershipTests.test_fresh_initialization_twice_is_identical)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_kb_delete_retains_old_dependency_restriction_then_cleans_identity (backend.tests.unit.test_patient_record_document_ownership.PatientRecordDocumentOwnershipTests.test_kb_delete_retains_old_dependency_restriction_then_cleans_identity)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_kb_insert_upsert_bulk_and_rollback_are_atomic (backend.tests.unit.test_patient_record_document_ownership.PatientRecordDocumentOwnershipTests.test_kb_insert_upsert_bulk_and_rollback_are_atomic)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_legacy_backfill_preserves_ids_rows_and_switches_all_fks (backend.tests.unit.test_patient_record_document_ownership.PatientRecordDocumentOwnershipTests.test_legacy_backfill_preserves_ids_rows_and_switches_all_fks)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_nonexistent_document_rejected_by_all_four_sources (backend.tests.unit.test_patient_record_document_ownership.PatientRecordDocumentOwnershipTests.test_nonexistent_document_rejected_by_all_four_sources)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_owner_collision_is_rejected (backend.tests.unit.test_patient_record_document_ownership.PatientRecordDocumentOwnershipTests.test_owner_collision_is_rejected)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_skipped_insert_on_other_unique_key_does_not_leave_identity (backend.tests.unit.test_patient_record_document_ownership.PatientRecordDocumentOwnershipTests.test_skipped_insert_on_other_unique_key_does_not_leave_identity)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_version_pending_identity_lifecycle_and_idempotency_constraints (backend.tests.unit.test_patient_record_document_ownership.PatientRecordDocumentOwnershipTests.test_version_pending_identity_lifecycle_and_idempotency_constraints)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_facts_fix8.Fix8RecordingIntegrationTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_facts_speed.PipelineTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_facts_storage.FactPersistenceTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_facts_storage.FactStorageTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_facts_storage.HorizontalPublicationTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_facts_storage.IdentityMergePublicationTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_facts_storage.NativeLayoutPublicationTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_facts_storage.PublicationBoundaryTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_identity.IdentityApiTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_identity.IdentitySafetyTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_m5a.M5ATests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_p2m1_pg.PatientRecordM1PGTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_p2m2_pg.PatientRecordM2PGTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `test_cli_without_policy_is_offline (backend.tests.unit.test_patient_record_pages.PatientRecordPagesTests.test_cli_without_policy_is_offline)`：`RuntimeError: FIX3_OFFLINE_BLOCKED: subprocess.Popen`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_processing.PatientRecordProcessingTests)`：`KeyError: 'TEST_PG_DSN'`。
- **环境阻塞** `setUpClass (backend.tests.unit.test_patient_record_structure_storage.StructureStorageTests)`：`KeyError: 'TEST_PG_DSN'`。
- **原有失败** `test_real_host_freeze_uses_resolved_scope_not_file_display_names (backend.tests.unit.test_selected_copy_title.BuilderAndFrozenTests.test_real_host_freeze_uses_resolved_scope_not_file_display_names)`：`app.services.agent_runtime_phase6_host_service.AgentHostPolicyError: agent_host_frozen_target_invalid`。
- **原有失败** `test_server_accept_host_hash_and_tool_consume (backend.tests.unit.test_source_continuation_freeze.ContinuationFreezeTests.test_server_accept_host_hash_and_tool_consume)`：`app.services.agent_runtime_phase6_host_service.AgentHostPolicyError: agent_host_frozen_target_invalid`。
- **原有失败** `test_actual_accept_and_host_share_lifecycle_both_conditions (backend.tests.unit.test_source_read_lifecycle.ConsumptionTests.test_actual_accept_and_host_share_lifecycle_both_conditions)`：`app.services.agent_runtime_phase6_host_service.AgentHostPolicyError: agent_host_frozen_target_invalid`。
- **跳过** `test_ten_drug_frozen_review_ab` 共 1 项：compile Node projection and set NODE_REVIEW_PROJECTOR

基线只提供失败名单，不含逐模块通过总数；“无当前失败”不代表执行过同环境 HEAD。当前保留的 3 项普通错误均命中基线，没有无法解释的新增产品失败。禁止数据库/端口条件下未验证的部分需要另行环境验收。
