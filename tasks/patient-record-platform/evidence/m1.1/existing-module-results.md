# M1.1 相关现有模块执行结果

检索命令：`rg -l "canonical_ingest|document_ingest|document_parse|document_structure|retrieval" backend/tests --glob "test_*.py"`，排除新增归属测试后，共 186 个模块。

以下是冻结最终代码后的同一轮执行；全部模块名传入 unittest。失败条目含 subtest，跳过项目见原始日志。

```text
Ran 3958 tests in 102.327s
FAILED (failures=16, errors=20, skipped=25)
```

| 模块 | 结果 |
|---|---|
| `backend.tests.integration.test_agent_runtime_phase6_pg` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.integration.test_default_agent_kb_retrieval_deadline_pg` | 1 条失败/错误 |
| `backend.tests.integration.test_kb_fast_answer_persistence_pg` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.integration.test_source_qa_parent_siblings_pg` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_agent_composable_completion_loop` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_agent_controlled_excerpt_native_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_agent_default_finalizer_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_agent_input_measurement` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_agent_medical_document_evidence_v11` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_agent_platform_regression_pack` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_agent_runtime_chat_activity_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_asset_binding_resolver` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_asset_evidence_chain` | 1 条失败/错误 |
| `backend.tests.unit.test_asset_mode_end_to_end_smoke` | 1 条失败/错误 |
| `backend.tests.unit.test_bind_evidence_after_extraction` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_bounded_optional_rerank` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_build_extension_facts` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_canonical_ingest_activation_blocked_state` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_canonical_ingest_v3` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_case_processing_inspector_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_case_retrieval_key_migration` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_case_runner_resource_context` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chart_asset_populator` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chart_studio_phase5` | 1 条失败/错误 |
| `backend.tests.unit.test_chat_answer_support_boundary` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chat_artifact_knowledge_grounding` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chat_evidence_display_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chat_message_knowledge_source_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chat_model_reference` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chat_rank_fusion` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chat_reference_retrieval` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chat_review_conversation_input` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chat_tools_kb_receipts` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_chat_visible_citation_audit` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_check_retrieval_index_integrity` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_composable_candidate_reference_protocol` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_composable_delivery_boundary` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_composable_review_citation_recovery` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_composable_terminal_delivery` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_composable_tool_execution_failure` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_deep_agent_runtime` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_default_agent_e_real_scoring` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_default_agent_kb_receipt_minter` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_default_agent_kb_scope_integration` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_dict_ner` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_distilled_skill_hybrid_retrieval` | 1 条失败/错误 |
| `backend.tests.unit.test_document_artifact_storage_wiring` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_composable_chat` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_distillation_api` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_distillation_lifecycle_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_distillation_phase_a_schema` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_distillation_phase_b_publish` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_distillation_pipeline` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_distillation_repair_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_distillation_skill_projection_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_evidence_presentation` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_evidence_recognition` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_find_navigation` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_grounded_chat_service` | 1 条失败/错误 |
| `backend.tests.unit.test_document_grounded_dual_layer_rag` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_ingest_lease` | 2 条失败/错误 |
| `backend.tests.unit.test_document_ir_index_consistency_script` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_keyword_discovery` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_knowledge_file_resolver` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_knowledge_library_task_split` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_parse_orchestrator_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_parsed_content_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_partial_ingest` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_rag_answerability_runtime` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_rag_reset_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_rag_vnext_builders` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_rag_vnext_gate1` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_rag_vnext_gate_harness` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_reading_groups` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_related_evidence_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_retrieval_boundary` | 1 条失败/错误 |
| `backend.tests.unit.test_document_retrieval_consumers` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_retrieval_diagnostics_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_retrieval_gateway` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_retrieval_v3_adapters` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_semantic_retrieval_spike` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_anchored_reading` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_continuations` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_coverage_figures` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_json_review` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_limited_explanation_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_quote_publication_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_reading_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_retrieval_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_run_recovery` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_source_session_linearization` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_structural_exhaustive_service` | 2 条失败/错误 |
| `backend.tests.unit.test_document_structural_qa_adapter` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_structural_qa_mode` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_structure_contract` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_structure_repair_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_structure_serialization_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_table_page_safety_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_target_merge_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_target_result_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_targeted_derivation_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_targeted_publish_gate` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_document_visual_structure_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_drug_normalization_router` | 3 条失败/错误 |
| `backend.tests.unit.test_ecl_events_trace` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_ecl_gate` | 1 条失败/错误 |
| `backend.tests.unit.test_ecl_gate_strip_keep` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_failed_table_image_repair` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_authoring_session` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_authoring_workflow_v2` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_prompt_runtime_grounding` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_run_knowledge_source_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_grounding` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_runtime` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_v1_to_v2_upgrade` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_v2_grounding` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_v2_node_contract_snapshots` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_v2_rag_wiring` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_v2_registry` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_v2_runtime` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_general_workflow_v2_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_generic_kb_marker_grounding` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_host_bound_review_decisions` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_ingest_service` | 7 条失败/错误 |
| `backend.tests.unit.test_kb_async_ingest_strategy` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_kb_evidence_policy` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_kb_fast_answer_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_kb_index_reliability` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_kb_preview` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_kb_startup_repair` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_kb_table_projection` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_kb_worker_ingest_request_required` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_knowledge_item_ddl` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_knowledge_item_source_adapters` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_knowledge_source_projection_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_library_api` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_library_document_chat_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_library_lifecycle_document_knowledge_isolation` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_library_pr1_schema` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_linearrag` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_linearrag_general` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_medical_structure_evidence_v12` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_offline_delivery_acceptance_packaging` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_p0_p1_regressions` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_phase1_trace_view` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_phase_b_guardrails_and_contextual` | 1 条失败/错误 |
| `backend.tests.unit.test_phase_b_rerank_router` | 3 条失败/错误 |
| `backend.tests.unit.test_phase_d_evidence_consistency` | 4 条失败/错误 |
| `backend.tests.unit.test_platform_demo_skills` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_ppi_indication_and_sup_scenarios` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_prescription_review_engine_v0` | 5 条失败/错误 |
| `backend.tests.unit.test_qc_finding_persistence` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_query_priority_terms` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_rebind_document_source_script` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_remote_reranker` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_reranker_offline_deployment` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_reranker_probe_reuse` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_reranker_settings` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_reserve_qualification` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_retrieval_gates` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_review_worker_reranker_warmup` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_revision_failure_display` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_sample_skill_bootstrap` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_search_kb_evidence_token_demo_bundle` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_search_skill_kb_tool_builder` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_selected_copy_title` | 1 条失败/错误 |
| `backend.tests.unit.test_skill_asset_import_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_skill_normalizer_dryrun` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_skill_normalizer_nl_pipeline` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_skill_runs_api` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_source_qa_admission_relevance` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_source_qa_common_reserves` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_source_qa_contract` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_source_qa_evidence_boundary` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_source_qa_parent_siblings` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_source_qa_progress` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_source_qa_retrieval` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_system_settings_pdf_strategy` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_table_batch_authoring_readiness_service` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_table_batch_pilot_acceptance` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_tool_runtime_default_agent_kb_scope` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_tool_runtime_evidence_contract` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_tool_runtime_evidence_tokens` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_unified_chat_artifacts` | 未见失败/错误（含跳过情况见日志） |
| `backend.tests.unit.test_user_auth` | 未见失败/错误（含跳过情况见日志） |

## 失败/错误条目

```text
ERROR: test_default_agent_kb_retrieval_deadline_pg (unittest.loader._FailedTest.test_default_agent_kb_retrieval_deadline_pg)
ERROR: test_citation_hit_carries_kb_scope_passes_gate (backend.tests.unit.test_asset_evidence_chain.AssetEvidenceChainTests.test_citation_hit_carries_kb_scope_passes_gate)
ERROR: test_db_backed_asset_mode_runs_engine_retrieve_and_bind (backend.tests.unit.test_asset_mode_end_to_end_smoke.AssetModeEndToEndSmokeTests.test_db_backed_asset_mode_runs_engine_retrieve_and_bind)
ERROR: test_chat_pdf_uses_text_layer_without_library_ingest (backend.tests.unit.test_ingest_service.TestChatUsesLibraryUpload.test_chat_pdf_uses_text_layer_without_library_ingest)
ERROR: test_legacy_upload_does_not_create_kb_doc (backend.tests.unit.test_ingest_service.TestLegacyFilesEndpointNoIngest.test_legacy_upload_does_not_create_kb_doc)
ERROR: test_upload_triggers_ingest (backend.tests.unit.test_ingest_service.TestLibraryUploadTriggersIngest.test_upload_triggers_ingest)
ERROR: test_library_non_pdf_skips_request_time_extraction (backend.tests.unit.test_ingest_service.TestUploadFastPathFlow.test_library_non_pdf_skips_request_time_extraction)
ERROR: test_library_pdf_skips_request_time_ocr (backend.tests.unit.test_ingest_service.TestUploadFastPathFlow.test_library_pdf_skips_request_time_ocr)
ERROR: test_hybrid_falls_back_to_llm_when_bge_has_no_scores (backend.tests.unit.test_phase_b_rerank_router.TestRerankRouter.test_hybrid_falls_back_to_llm_when_bge_has_no_scores)
ERROR: test_hybrid_prefers_bge_and_skips_llm (backend.tests.unit.test_phase_b_rerank_router.TestRerankRouter.test_hybrid_prefers_bge_and_skips_llm)
ERROR: test_hybrid_uses_passthrough_when_bge_missing_and_llm_fallback_disabled (backend.tests.unit.test_phase_b_rerank_router.TestRerankRouter.test_hybrid_uses_passthrough_when_bge_missing_and_llm_fallback_disabled)
ERROR: test_case_fallback_search_used_when_primary_case_query_misses (backend.tests.unit.test_phase_d_evidence_consistency.TestEvidenceCoverageWarning.test_case_fallback_search_used_when_primary_case_query_misses)
ERROR: test_no_warning_when_kb_hits_exist (backend.tests.unit.test_phase_d_evidence_consistency.TestEvidenceCoverageWarning.test_no_warning_when_kb_hits_exist)
ERROR: test_warns_when_bindings_exist_but_no_kb_hits (backend.tests.unit.test_phase_d_evidence_consistency.TestEvidenceCoverageWarning.test_warns_when_bindings_exist_but_no_kb_hits)
ERROR: test_retrieve_evidence_backfills_missing_finding_id (backend.tests.unit.test_phase_d_evidence_consistency.TestFindingIdResilience.test_retrieve_evidence_backfills_missing_finding_id)
ERROR: test_bound_reference_docs_take_precedence_over_seed_ppi_rule_source (backend.tests.unit.test_prescription_review_engine_v0.PrescriptionReviewEngineV0Tests.test_bound_reference_docs_take_precedence_over_seed_ppi_rule_source)
ERROR: test_chart_qc_v2_retrieve_prefetches_rule_refs_before_long_retrieval (backend.tests.unit.test_prescription_review_engine_v0.PrescriptionReviewEngineV0Tests.test_chart_qc_v2_retrieve_prefetches_rule_refs_before_long_retrieval)
ERROR: test_retrieve_evidence_prefers_rule_asset_source_docs_for_rule_refs (backend.tests.unit.test_prescription_review_engine_v0.PrescriptionReviewEngineV0Tests.test_retrieve_evidence_prefers_rule_asset_source_docs_for_rule_refs)
ERROR: test_rule_asset_doc_ids_respect_readable_scope (backend.tests.unit.test_prescription_review_engine_v0.PrescriptionReviewEngineV0Tests.test_rule_asset_doc_ids_respect_readable_scope)
ERROR: test_real_host_freeze_uses_resolved_scope_not_file_display_names (backend.tests.unit.test_selected_copy_title.BuilderAndFrozenTests.test_real_host_freeze_uses_resolved_scope_not_file_display_names)
FAIL: test_publish_chart_skill_validates_runtime_bundle_when_legacy_fields_empty (backend.tests.unit.test_chart_studio_phase5.ChartStudioPhase5Tests.test_publish_chart_skill_validates_runtime_bundle_when_legacy_fields_empty)
FAIL: test_linearrag_graph_hits_pass_through_shared_strict_filter (backend.tests.unit.test_distilled_skill_hybrid_retrieval.DistilledHybridRoutingTest.test_linearrag_graph_hits_pass_through_shared_strict_filter)
FAIL: test_multi_document_context_has_an_independent_handler_and_no_feedback_gate (backend.tests.unit.test_document_grounded_chat_service.DocumentGroundedChatServiceTests.test_multi_document_context_has_an_independent_handler_and_no_feedback_gate)
FAIL: test_each_writing_stage_is_fenced_immediately_before_it_writes (backend.tests.unit.test_document_ingest_lease.CanonicalIngestFenceWiringTests.test_each_writing_stage_is_fenced_immediately_before_it_writes)
FAIL: test_lost_lease_stops_the_run_before_any_stage_write_or_activation (backend.tests.unit.test_document_ingest_lease.CanonicalIngestFenceWiringTests.test_lost_lease_stops_the_run_before_any_stage_write_or_activation)
FAIL: test_direct_retrieval_tables_have_only_exact_nonquery_owners (backend.tests.unit.test_document_retrieval_boundary.DocumentRetrievalBoundaryTests.test_direct_retrieval_tables_have_only_exact_nonquery_owners)
FAIL: test_ambiguous_and_unresolved_anchors_fail_closed (backend.tests.unit.test_document_structural_exhaustive_service.DocumentStructuralExhaustiveServiceTests.test_ambiguous_and_unresolved_anchors_fail_closed)
FAIL: test_exact_section_anchor_walks_closed_span_without_search_evidence (backend.tests.unit.test_document_structural_exhaustive_service.DocumentStructuralExhaustiveServiceTests.test_exact_section_anchor_walks_closed_span_without_search_evidence)
FAIL: test_activation_exception_falls_back (backend.tests.unit.test_drug_normalization_router.TestFallbackStability.test_activation_exception_falls_back)
FAIL: test_empty_passages_falls_back (backend.tests.unit.test_drug_normalization_router.TestFallbackStability.test_empty_passages_falls_back)
FAIL: test_generic_query_falls_back_to_hybrid (backend.tests.unit.test_drug_normalization_router.TestRouterIntegration.test_generic_query_falls_back_to_hybrid)
FAIL: test_hook_gates_and_rewrites_result (backend.tests.unit.test_ecl_gate.TestEclFinalizeHook.test_hook_gates_and_rewrites_result)
FAIL: test_fallback_to_disk_when_no_inline_context (backend.tests.unit.test_ingest_service.TestChatFastPathConsumption.test_fallback_to_disk_when_no_inline_context)
FAIL: test_inline_context_ignored_when_searchable (backend.tests.unit.test_ingest_service.TestChatFastPathConsumption.test_inline_context_ignored_when_searchable)
FAIL: test_sentinel_prevents_retry (backend.tests.unit.test_phase_b_guardrails_and_contextual.TestRerankerFailureSentinel.test_sentinel_prevents_retry)
FAIL: test_ppi_rule_engine_emits_duplicate_and_ddi_with_table_cell_candidates (backend.tests.unit.test_prescription_review_engine_v0.PrescriptionReviewEngineV0Tests.test_ppi_rule_engine_emits_duplicate_and_ddi_with_table_cell_candidates)
```
