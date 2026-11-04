# 切片字段全平台清单

范围：backend/app、frontend/src、scripts 的 Python/TypeScript 生产代码；附身份确认/证据令牌/内容发布的间接调用。未读取环境文件、其他工作区或秘密。

F=文件身份；L=原文/片段定位；D=派生内容/已验证快照；C=内容缓存/构建缓存；O=操作审计/展示。组合表示同一文件存在多种用途，不能一刀切删除字段。

共 197 个文件、2958 处直接或指定间接引用。每处行号和原语句见 JSON。以下逐文件给出判断。

| 文件（首处锚点） | 判断 | 处理理由 |
|---|---|---|
| `backend/app/api/v1/document_distillation.py:322` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/api/v1/library.py:1393` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/api/v1/patient_records.py:72` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/core/database_pg.py:510` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/external/record_findings_projection.py:652` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/kb_worker.py:374` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/retrieval/linearrag/backfill.py:39` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/retrieval/linearrag/entity_activation.py:343` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/retrieval/linearrag/passage_retrieval.py:83` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/retrieval/linearrag/trigraph_builder.py:24` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/retrieval/pg_fts.py:139` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/retrieval/pg_qdrant_stack.py:220` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/retrieval/vector_qdrant.py:223` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/schemas/patient_record_snapshots.py:103` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/agent_authoring_revision_service.py:156` | O | 候选/表单内容摘要或间接准备调用；同名 projection_hash 不是 KB 文件身份。 |
| `backend/app/services/agent_controlled_excerpt_tool_service.py:3497` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/agent_default_finalizer_service.py:476` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/author_result_service.py:95` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/authoring_form_compile_service.py:117` | O | 候选/表单内容摘要或间接准备调用；同名 projection_hash 不是 KB 文件身份。 |
| `backend/app/services/authoring_table_batch_service.py:189` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/canonical_ingest_service.py:11` | C/O | 解析/投影产物身份、任务去重、激活 CAS；构建输入与输出确实随解析策略变化。保留。 |
| `backend/app/services/chat_artifact_service.py:118` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/chat_evidence_display_service.py:19` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/check_items_contract.py:118` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/check_runner/report.py:383` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/content_deployment_service.py:312` | F+D | 发布的原文件校验走文件摘要/资料 scope；active_parse 是检索探针审计。派生内容的 content_projection_hash 是包内容摘要，必须保留。 |
| `backend/app/services/content_release_service.py:150` | F+D | 发布的原文件校验走文件摘要/资料 scope；active_parse 是检索探针审计。派生内容的 content_projection_hash 是包内容摘要，必须保留。 |
| `backend/app/services/decision_trial_authoring_service.py:33` | D | 试跑条件/对照实验快照；切片影响实际交付内容与比较可比性。保留。 |
| `backend/app/services/deep_agent_tool_runtime_service.py:2280` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_composable_chat_service.py:15` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_distillation_ir_service.py:157` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_distillation_lifecycle_service.py:34` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_distillation_pipeline.py:782` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_distillation_publish_service.py:75` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_distillation_skill_projection_service.py:58` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_distillation_workspace_service.py:124` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_dual_layer_rag_service.py:576` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_evidence_status_service.py:35` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_failed_table_repair_service.py:93` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_file_identity_service.py:16` | F+L | 确认/产品选择按文件身份；抽取缓存和片段锚点仍按精确切片。本次修复，旧 JSON 只读兼容。 |
| `backend/app/services/document_grounded_chat_service.py:200` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_identity_extractor.py:15` | F+L | 确认/产品选择按文件身份；抽取缓存和片段锚点仍按精确切片。本次修复，旧 JSON 只读兼容。 |
| `backend/app/services/document_identity_service.py:9` | F+L | 确认/产品选择按文件身份；抽取缓存和片段锚点仍按精确切片。本次修复，旧 JSON 只读兼容。 |
| `backend/app/services/document_ingest_contract.py:191` | C/O | 解析/投影产物身份、任务去重、激活 CAS；构建输入与输出确实随解析策略变化。保留。 |
| `backend/app/services/document_ingest_request_service.py:71` | C/O | 解析/投影产物身份、任务去重、激活 CAS；构建输入与输出确实随解析策略变化。保留。 |
| `backend/app/services/document_ir_repository_service.py:5` | C/O | 解析/投影产物身份、任务去重、激活 CAS；构建输入与输出确实随解析策略变化。保留。 |
| `backend/app/services/document_knowledge_availability_service.py:14` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_mineru_ir_service.py:1919` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_parse_orchestrator_service.py:521` | C/O | 解析/投影产物身份、任务去重、激活 CAS；构建输入与输出确实随解析策略变化。保留。 |
| `backend/app/services/document_parsed_content_service.py:95` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_rag_reset_service.py:94` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_reading_group_service.py:79` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_related_evidence_service.py:142` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_retrieval_diagnostics_service.py:103` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_retrieval_gateway.py:474` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_retrieval_projection_repository_service.py:47` | C/O | 解析/投影产物身份、任务去重、激活 CAS；构建输入与输出确实随解析策略变化。保留。 |
| `backend/app/services/document_retrieval_projection_service.py:30` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_section_attribution_service.py:70` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_section_organize.py:56` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_source_continuation_service.py:18` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_source_coverage_service.py:35` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_source_limited_explanation_service.py:223` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_source_quote_publication_service.py:118` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_source_reading_service.py:118` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_source_retrieval_service.py:218` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_source_version_service.py:9` | F+L | 确认/产品选择按文件身份；抽取缓存和片段锚点仍按精确切片。本次修复，旧 JSON 只读兼容。 |
| `backend/app/services/document_structural_exhaustive_service.py:47` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_structural_qa_adapter.py:450` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_structural_receipt_service.py:62` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_structure_annotation_repository_service.py:47` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_structure_annotation_service.py:392` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_structure_contract.py:44` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_structure_repair_service.py:377` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_table_knowledge_schema.py:36` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_table_page_safety_service.py:388` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_table_result_service.py:68` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_table_routing_service.py:59` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_target_merge_service.py:316` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_target_result_service.py:9` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_targeted_derivation_service.py:98` | D | 蒸馏/派生结论、覆盖台账、表格资产、发布或重绑的精确输入；内容变动需重新定位/验证，不能自动沿用派生审阅。保留。 |
| `backend/app/services/document_version_scope_service.py:32` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_visual_qa_service.py:85` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/document_visual_structure_service.py:298` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/evidence_version_anchor.py:11` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/general_agent_runtime_service.py:634` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/general_authoring_service.py:26` | F+L | 准备时核验确认卡/版本状态及当前章节可读性；不生成新确认。 |
| `backend/app/services/general_run_knowledge_source_service.py:231` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/general_task_service.py:4183` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/general_workflow_runtime.py:227` | L | 子运行引用重铸：检查精确切片及 chunk，再交给父运行。不可因同文件放行失配引用。保留。 |
| `backend/app/services/general_workflow_v2_executors.py:774` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/general_workflow_v2_service.py:1130` | D | 已发布 workflow 的 knowledge_scopes 冻结的是经试跑的知识内容版本；重解析显式 workflow_knowledge_version_drift，需重新验证发布。不是人工资料身份确认。保留。 |
| `backend/app/services/grounded_extraction/runtime_sources.py:33` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/grounded_extraction/schemas.py:43` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/grounded_extraction/sources.py:106` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/kb_fast_answer_service.py:127` | C | 答案缓存含候选片段/已交付引文/权限指纹；切片变化必须重新检索生成，不能沿用旧片段。保留。 |
| `backend/app/services/kb_service.py:221` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/services/knowledge_source_projection_service.py:29` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/library_document_chat_service.py:57` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/library_file_service.py:216` | F+L | 确认/产品选择按文件身份；抽取缓存和片段锚点仍按精确切片。本次修复，旧 JSON 只读兼容。 |
| `backend/app/services/material_blocks/assembly.py:139` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/material_blocks/label_catalog.py:9` | F+L | 确认/产品选择按文件身份；抽取缓存和片段锚点仍按精确切片。本次修复，旧 JSON 只读兼容。 |
| `backend/app/services/material_blocks/label_sections.py:233` | F+L | 冻结确认按文件和确认内容核验；章节按当前切片重定位并核对锚点。无可读章节显式报缺口。 |
| `backend/app/services/material_blocks/runtime.py:508` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/material_blocks/skill_input.py:473` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/material_blocks/supplements.py:96` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/patient_record_access.py:50` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_chat.py:119` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_coverage_backfill.py:30` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_facts.py:652` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_facts_storage.py:50` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_his_facts_publish.py:47` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_his_mapping.py:123` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_his_supplement.py:179` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_job_process.py:49` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_medication_contract.py:10` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_medication_projection.py:178` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_medication_service.py:34` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_medication_tool.py:45` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_processing.py:54` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_publish_service.py:114` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_qa_evidence.py:17` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_qa_presentation.py:90` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_qa_service.py:330` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_reading.py:214` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_result_contract.py:253` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_run_context.py:19` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_runtime_source.py:50` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_scan_hint.py:68` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_slim_tools.py:22` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_snapshots.py:206` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_sourceqa_facts.py:134` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_sourceqa_index.py:17` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_sourceqa_jobs.py:31` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_sourceqa_reading.py:38` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_structure_storage.py:26` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_tools.py:42` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/patient_record_versions.py:49` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/per_check_packet_record_context.py:42` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/runtime_limits.py:253` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/skill_reference_scope_service.py:75` | F | #1287 已按文件身份；旧摘要用同文件历史切片核验。保留。 |
| `backend/app/services/source_qa_contract.py:440` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/source_qa_retrieval_policy.py:157` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/source_qa_service.py:202` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/structured_table_result_service.py:704` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/table_review_result_contract.py:34` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/terminology_collection.py:21` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/tool_runtime/bound_document_input.py:128` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/tool_runtime/bound_record_reader.py:40` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/tool_runtime/evidence_tokens.py:46` | L | 证据令牌绑定宿主回执、文字范围与摘要；通过 registry 间接携带切片，不是文件授权。保留。 |
| `backend/app/services/tool_runtime/patient_record_tool_catalog.py:122` | L/D | 病历版本、物理原文范围、分类/事实/医嘱快照及检索投影；证据范围与派生事实依赖实际解析内容，变化显式失配/重算。保留。 |
| `backend/app/services/tool_runtime/read_skill_kb_section_tool.py:86` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/tool_runtime/search_skill_kb_tool.py:496` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/services/trigraph_orchestrator.py:108` | L/O | 检索物理版本、数据结构或索引/任务审计；用于隔离不同切片内容，不是文件身份确认。保留。 |
| `backend/app/services/user_table_review.py:451` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/skill_runtime/artifacts.py:360` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `backend/app/skills_runtime/ab_compare.py:166` | L/D | 来源读取、回执、引用发布、结构审阅或运行冻结的精确内容边界；不将片段位置弱化为文件匹配。保留。 |
| `frontend/src/app/(admin)/document-distillation/documents/[documentId]/page.tsx:184` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx:275` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/components/chat/DocumentGroundedAnswer.tsx:486` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/components/document-distillation/DocumentContentReview.tsx:265` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/components/document-distillation/TargetedDerivationDialog.tsx:138` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/components/kb/KbPreviewDrawer.tsx:345` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/components/library/DocumentParsedContentDrawer.tsx:303` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/components/library/FileDetailPanel.tsx:616` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/components/result-view/SourcePanel.tsx:129` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/lib/api.ts:1743` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/lib/document-availability.ts:54` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/lib/document-grounded-chat.ts:174` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/lib/document-review-workbench-view-model.ts:38` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/lib/evidence-display-groups.ts:33` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `frontend/src/lib/evidence-recognition.ts:5` | L/O | 展示、原文请求定位或派生审阅状态；不能把新切片的旧选区当已核对。保留；无文件授权判断。 |
| `scripts/acceptance/his_facts_v2_supplement.py:121` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/acceptance/his_facts_v2_upgrade.py:95` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/acceptance/his_source_acceptance.py:5` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/active_kb_snapshot.py:123` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/batch_check_acceptance.py:55` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/chat_evidence_display_replay.py:64` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/check_document_content_admission.py:40` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/collect_hospital_vocabulary.py:46` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/default_agent_controlled_excerpt_e_probe.py:287` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/default_agent_controlled_excerpt_e_real.py:278` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/default_agent_controlled_excerpt_e_real_small_batch.py:639` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/dev/kb_page_coverage_audit.py:20` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/dev/kb_structure_regression.py:37` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/dev/record_facts_first_diagnosis.py:42` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/dev/replay-material-scope.py:53` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/document_ir_index_consistency.py:59` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/document_rag_vnext_gate.py:43` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/document_visual_candidate_benchmark.py:100` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/evidence_qa_rc1_e_real_reviewer.py:95` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/grounded_document_capability_acceptance.py:204` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/grounded_document_real_comparison.py:119` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/ops/refresh_stale_documents.py:45` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/patient_record_inline_images_backfill.py:56` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/patient_record_sourceqa_verify.py:47` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/qfo_e_controlled_probe.py:403` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
| `scripts/replay_document_identity_labels.py:127` | O | 运维/离线验证：精确产物、重建目标、审计或一致性比对；不作为人工身份确认或文件授权。保留。 |
