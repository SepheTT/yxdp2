# 院内表病历读原文精简：实施与验证（2026-10-23）

结论：READY。本次范围无新增失败。固定基线为 `5874eefcc`，分支 `fix/his-read-compact`；参照已合并的 PR #1124。未推送、合并、部署或重启服务。

## 目标与改动

目标：院内表按实际 JSON 大小一次交付多个原文区间，减少模型调用与重复出处字段；保持无损续读、证据授权和完整性判定。

| 文件 | 处理 |
| --- | --- |
| `backend/app/services/patient_record_slim_tools.py` | 院内表按 `budget_for - ENVELOPE_RESERVE` 装包；不足空间时段内二分切分，沿用 `chunk_end` 和 receipt 的 `snapshot_continuation`；只登记实际装入的区间。每段 source 仅保留 source_ref/unit_id/start/end，局部区间加 unit_length，有日期则保留 source_date；公共字段放外层。overview 去掉 unit_ids/detail_ids。full_source 从服务端 receipt 恢复院内表完整出处。 |
| `backend/app/services/material_blocks/assembly.py` | original_pages 从 overview 按 record_document_id 读文书，再按 continuation 续读，保留 max_packages 上限。PDF 分支不变。 |
| `backend/app/services/material_blocks/skill_input.py` | 补读出处按当前宿主 run/connection 从 receipt 恢复；导航 read_ref 和待补读参数支持 record_document_id；整份文书只有在冻结目录内所有 unit 均完整交付后才计为已读；识别 original_pages.items 中实际交付的院内表区间。 |
| `backend/app/services/material_blocks/record_index.py` | 文书级院内表导航位置仍标为 mda_medcase。 |
| `backend/tests/unit/test_his_read_compact.py` | 新增 9 项：多段及预算、转义/emoji 无损续读、旧 continuation 和 match_context、source 白名单与日期、overview、服务端 locator 恢复、文书预取/上限/导航/覆盖、DocumentDelivery、record_finding 与历史压缩。 |
| `backend/tests/unit/test_his_read_compact_pg.py` | 新增 1 项隔离 PG 集成：真实 receipt 激活及调用归属、防止误激活其他调用的 receipt、恢复后的出处通过 authorize_source、文书级预取续读完整。 |
| `backend/tests/unit/test_his_narrative_medication_sources_pg.py`、`backend/tests/unit/test_his_snapshot_runtime_pg.py` | 直接调用材料组装的夹具显式绑定 material_connection_scope，复用与生产路径相同的宿主事务，使恢复器可读到未提交的 receipt；原有断言不变。 |

`patient_record_read_original` 的 PDF 主体与基线逐字节比较一致。未修改旧 PDF 读取函数、receipt 表/结构、引用校验器、HIS 规则映射或资料问答索引。

## 规格 C：宿主消费者逐项核查

| 消费者 | 结论与处理 |
| --- | --- |
| slim_tools.full_source | 院内表改为 receipt_context + lookup + valid_subset，恢复服务端身份、locator、URL、quality、representation、unit_length、source_date；使用当前事务或已提交 receipt 的只读连接。消息提供的 locator/URL 等不参与恢复，snapshot_continuation 内部状态仍只留服务端，不带回材料。PDF 原合回逻辑保留。 |
| skill_input._supplement_sources / _location_delivered | 补读时传入宿主 conn/run_id，不能靠消息 locator；按完整 locator 比较的行为保留。文书位置增加所有冻结 unit 的完整区间检查；部分交付不算整份已读。 |
| DocumentDelivery.prepared / authorize_source | prepared 原有 full_source 调用自动取得完整院内表出处；actual-send 仍单独登记。authorize_source 的 locator/URL 等严格比对不变。隔离 PG 验证通过，未放宽授权。 |
| assembly.original / original_pages | original 原有 full_source 调用获得完整出处；original_pages 由逐 unit 改成按文书选择，按 continuation 续读且受 max_packages 限制。导航未读/部分读/完整读及 read_ref 转换已测。 |
| patient_record_sourceqa_facts | 原有 dispatch 已带 tool 和宿主身份，并先 mark_returned、commit；通过 Preparation.original 使用同一 full_source 恢复器。保留事实代次、出处与计算绑定，无需改索引或映射。相关 facts/sourceqa 单测通过。 |
| per_check / per_object | 走独立 BoundRecordReader / read_skill_kb_section；它们使用冻结服务端 directory 的 unit_ids，直接登记并返回完整 receipt，不消费 slim overview 的 unit_ids 或精简字段。保留原路径；对应上下文、授权、隔离 PG 测试通过。 |
| record_finding | 本来就按 source_ref 从服务端 _record_ref 核验，并检查实际交付区间及逐字 quote，不依赖被移除字段；无需生产改动。新增 compact HIS 测试及既有发现测试通过。 |
| history compaction.collect_refs | 仅依赖 source_ref/start/end 和可选 unit_id/page_no；精简后仍可保留完整引用范围、continuation，不新增交付权限。新增测试及既有压缩测试通过。 |
| agent-runtime TypeScript | yxdp-python-tool-gateway 的 ToolReceiptV1.result 是通用 JsonRecord，toolResult 只过滤 _host_ 字段后 JSON.stringify，不读取逐段 locator/quality 等。joined-reading-view 校验的是独立的文献阅读视图，不消费该病历工具投影；无需修改 TS。 |

## 真实院内表体积核对

运行 `5d2661b5-8b2f-4e7d-a6b2-c76cfa0520cf`，冻结版本 `7e68b798`，文书 `1b1149c81d06478fa3471a8b3612df5d:1`（90 行临时医嘱）。字符口径为 `len(json.dumps({'ok': True, **response}, ensure_ascii=False))`，包含 catalog 外层字段和 ToolDispatchResult 的 ok；不是字节数或 token 数。

| 指标 | 改前 | 改后 |
| --- | ---: | ---: |
| 读完调用次数 | 90 | 4 |
| 原文总字符 | 6,673 | 6,673 |
| 每次原文字数 | 44–87，平均 74.14 | 2050, 2030, 2017, 576 |
| 每次完整响应字符 | 2,600–2,688 | 7,685, 7,685, 7,645, 2,664 |
| 全部响应总字符 | 239,695 | 25,679 |
| receipt 数 | 90 | 92 |
| overview 调用数 | 7 | 1 |
| overview 完整响应总字符 | 18,289 | 2,940 |
| overview JSON 碎片数 | 7 | 0 |

调用减少 95.56%，总响应字符减少 89.29%。改后每次完整响应均小于 8,000 字符；overview 11 份文书一次返回。未分页的 overview 投影（含计数和 notice、未含外层/paging）9,859 → 2,436 字符；仅目录 items 为 9,273 → 1,850 字符。

改前 90 次的原文字数，按调用顺序：

```text
79, 75, 78, 76, 75, 76, 72, 80, 64, 74, 78, 79, 75, 76, 63, 73, 79, 58, 79, 76, 78, 79, 74, 78, 76, 76, 75, 76, 65, 79, 79, 78, 76, 76, 75, 72, 62, 75, 78, 78, 76, 75, 76, 60, 70, 75, 80, 76, 76, 67, 79, 75, 78, 76, 78, 44, 62, 80, 69, 80, 80, 87, 80, 79, 78, 66, 69, 79, 87, 78, 78, 79, 67, 59, 76, 80, 67, 78, 79, 56, 78, 75, 72, 65, 76, 66, 73, 78, 77, 69
```

改后共 92 个 receipt（两行跨包切分），全部 returned=true、general_run_id 正确且 tool_call_id 与实际返回调用一致；按 unit_id 和区间拼回的原文 SHA-256 与改前一致：`6696157c677cdaa249a41ced9c4df4174a8a763751f87bc4709ccf5fae45cda7`。

测量方法及限制：改前通过真实 `_execute_read` 完整测量。改后该入口新建 QA 所需的 encounter_versions 行锁，被正在运行的本机后端事务长期持有，三次尝试均锁超时；没有终止该事务或重启服务。体积核对改用该运行已有、已授权的 QA 上下文，实际调用 slim 读取函数、相同 catalog 外层封装、check、revalidate（不请求 FOR UPDATE）及 mark_returned，并提交 receipt；没有改变生产授权/锁逻辑。完整 catalog 事务、receipt 激活与授权语义另由隔离 PG 测试验证。因此这里证明真实冻结材料的读取次数、体积和无损交付，不声称验证了当前运行中新建 QA 的行锁可用性或端到端延迟。

测量脚本及原始统计位于 `/tmp/his_read_compact_measure.py`、`/tmp/his-read-before.json`、`/tmp/his-read-after.json`；仅保存数字、哈希和调用计数，没有保存病历原文。测量进程在 app 导入前设置禁止 dotenv 加载的 test-mode 标志并显式提供用户允许的本机 DSN；未读取或打印 .env/密钥，未选择或调用被禁模型。

## 测试命令与结果

所有模块均从各自工作区根逐个执行，所有 PG 模块串行；无真实模型调用。主命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.<模块>
```

最终 211 个模块、2,499 个 unittest 用例：210 个模块通过；仅 `test_s3_record_trial_json` 的同一测试在 decoded=False/True 两个子用例失败，原因是既有测试将 BoundDocumentInput mock 成非 type，导致 isinstance 的第二参数类型错误。相同命令在独立 detached 基线工作树 `/tmp/yxdp2-his-main-5874eefcc`（5874eefcc）复现完全相同的两个失败。未修改该既有问题。规格列出的 `test_small_ui_presentation`、`test_table_check_items`、`test_ui_walkthrough_create_use` 本次均通过。

新增 9 项纯单测和 1 项 PG 集成均通过。首次回归发现的两处直接组装 PG 夹具未绑定宿主事务、纯夹具没有 conn 属性的问题已处理并复跑通过；DOM 依赖缺失通过复用本机现有 frontend/node_modules 解决，没有安装新依赖或启动服务。PDF 原文主体逐字节不变检查及 git diff --check 均通过。

完整模块日志、最终结果和基线复跑日志：`/tmp/his-compact-tests/`；下面列出每个实际模块的最终结果，均使用上面的逐模块命令。结果不重复累加复跑次数。

| 模块 | 用例数 | 结果 |
| --- | ---: | --- |
| `test_assistant_eval_harness` | 50 | 通过 |
| `test_bound_document_delivery` | 16 | 通过 |
| `test_bound_record_reader` | 20 | 通过 |
| `test_check_items_basis_correction` | 8 | 通过 |
| `test_check_items_basis_identity` | 16 | 通过 |
| `test_check_items_contract` | 35 | 通过 |
| `test_check_items_reason_consistency` | 9 | 通过 |
| `test_check_items_reference_tools` | 11 | 通过 |
| `test_check_items_streamed_run` | 21 | 通过 |
| `test_deep_agent_patient_record_preflight` | 3 | 通过 |
| `test_empty_tool_repeat` | 8 | 通过 |
| `test_general_authoring_patient_record` | 14 | 通过 |
| `test_grounded_document_delivery_contract` | 6 | 通过 |
| `test_his_directory_display_fields` | 6 | 通过 |
| `test_his_facts_mapping_upgrade` | 6 | 通过 |
| `test_his_narrative_extraction_pg` | 5 | 通过 |
| `test_his_narrative_medication_sources` | 3 | 通过 |
| `test_his_narrative_medication_sources_pg` | 2 | 通过 |
| `test_his_narrative_supplement_pg` | 22 | 通过 |
| `test_his_prerun_refresh` | 10 | 通过 |
| `test_his_prerun_refresh_pg` | 7 | 通过 |
| `test_his_read_compact` | 9 | 通过 |
| `test_his_read_compact_pg` | 1 | 通过 |
| `test_his_snapshot_contract` | 15 | 通过 |
| `test_his_snapshot_facts` | 9 | 通过 |
| `test_his_snapshot_facts_pg` | 5 | 通过 |
| `test_his_snapshot_import_pg` | 13 | 通过 |
| `test_his_snapshot_medications` | 5 | 通过 |
| `test_his_snapshot_migration_pg` | 4 | 通过 |
| `test_his_snapshot_reading` | 7 | 通过 |
| `test_his_snapshot_reading_pg` | 8 | 通过 |
| `test_his_snapshot_runtime` | 9 | 通过 |
| `test_his_snapshot_runtime_pg` | 8 | 通过 |
| `test_his_structured_facts` | 10 | 通过 |
| `test_his_structured_facts_pg` | 1 | 通过 |
| `test_items_gate_submit_finalize` | 14 | 通过 |
| `test_material_batch_lock_pg` | 10 | 通过 |
| `test_material_block_sent_size_budget` | 3 | 通过 |
| `test_material_consistency_readability` | 14 | 通过 |
| `test_material_host_normalize` | 11 | 通过 |
| `test_material_large_record_batches` | 20 | 通过 |
| `test_material_object_original_basis` | 17 | 通过 |
| `test_material_scope_ledger` | 47 | 通过 |
| `test_material_templates_facts_pause` | 2 | 通过 |
| `test_patient_record_api` | 11 | 通过 |
| `test_patient_record_attached_runs` | 6 | 通过 |
| `test_patient_record_audit` | 2 | 通过 |
| `test_patient_record_compact_not_facts` | 8 | 通过 |
| `test_patient_record_coverage` | 8 | 通过 |
| `test_patient_record_dispatch_light` | 15 | 通过 |
| `test_patient_record_document_ownership` | 9 | 通过 |
| `test_patient_record_facts` | 36 | 通过 |
| `test_patient_record_facts_basicinfo` | 9 | 通过 |
| `test_patient_record_facts_closeout` | 6 | 通过 |
| `test_patient_record_facts_coverage` | 10 | 通过 |
| `test_patient_record_facts_fix1` | 7 | 通过 |
| `test_patient_record_facts_fix10` | 11 | 通过 |
| `test_patient_record_facts_fix11` | 24 | 通过 |
| `test_patient_record_facts_fix12` | 13 | 通过 |
| `test_patient_record_facts_fix13` | 5 | 通过 |
| `test_patient_record_facts_fix2` | 13 | 通过 |
| `test_patient_record_facts_fix3` | 8 | 通过 |
| `test_patient_record_facts_fix4` | 19 | 通过 |
| `test_patient_record_facts_fix5` | 5 | 通过 |
| `test_patient_record_facts_fix6` | 6 | 通过 |
| `test_patient_record_facts_fix7` | 18 | 通过 |
| `test_patient_record_facts_fix8` | 13 | 通过 |
| `test_patient_record_facts_fix9` | 11 | 通过 |
| `test_patient_record_facts_nursing_temperature` | 17 | 通过 |
| `test_patient_record_facts_pause_pg` | 6 | 通过 |
| `test_patient_record_facts_prose_labs` | 14 | 通过 |
| `test_patient_record_facts_replay` | 0 | 通过 |
| `test_patient_record_facts_revalidate` | 10 | 通过 |
| `test_patient_record_facts_round1` | 16 | 通过 |
| `test_patient_record_facts_round2` | 18 | 通过 |
| `test_patient_record_facts_round3` | 14 | 通过 |
| `test_patient_record_facts_speed` | 11 | 通过 |
| `test_patient_record_facts_storage` | 23 | 通过 |
| `test_patient_record_historical_report` | 1 | 通过 |
| `test_patient_record_identity` | 23 | 通过 |
| `test_patient_record_identity_fixb` | 9 | 通过 |
| `test_patient_record_inline_images` | 11 | 通过 |
| `test_patient_record_json_constrained` | 20 | 通过 |
| `test_patient_record_ledger_coverage` | 11 | 通过 |
| `test_patient_record_m5a` | 19 | 通过 |
| `test_patient_record_material_blocks` | 62 | 通过 |
| `test_patient_record_material_blocks_pg` | 4 | 通过 |
| `test_patient_record_material_compute` | 6 | 通过 |
| `test_patient_record_medication_projection` | 62 | 通过 |
| `test_patient_record_medication_service` | 48 | 通过 |
| `test_patient_record_medication_tool` | 8 | 通过 |
| `test_patient_record_models` | 12 | 通过 |
| `test_patient_record_output_budget` | 12 | 通过 |
| `test_patient_record_p2m1` | 30 | 通过 |
| `test_patient_record_p2m1_pg` | 8 | 通过 |
| `test_patient_record_p2m2` | 29 | 通过 |
| `test_patient_record_p2m2_fix1` | 16 | 通过 |
| `test_patient_record_p2m2_fix2` | 18 | 通过 |
| `test_patient_record_p2m2_fix3` | 22 | 通过 |
| `test_patient_record_p2m2_fix4` | 10 | 通过 |
| `test_patient_record_p2m2_pg` | 3 | 通过 |
| `test_patient_record_pages` | 0 | 通过 |
| `test_patient_record_processing` | 16 | 通过 |
| `test_patient_record_qa_comparison` | 12 | 通过 |
| `test_patient_record_reading` | 0 | 通过 |
| `test_patient_record_result_contract` | 40 | 通过 |
| `test_patient_record_run_context` | 10 | 通过 |
| `test_patient_record_scan_hint` | 9 | 通过 |
| `test_patient_record_search_table` | 0 | 通过 |
| `test_patient_record_sourceqa_answerability_policy` | 4 | 通过 |
| `test_patient_record_sourceqa_auto_index` | 27 | 通过 |
| `test_patient_record_sourceqa_degrade` | 11 | 通过 |
| `test_patient_record_sourceqa_degrade_fix1` | 7 | 通过 |
| `test_patient_record_sourceqa_enhanced` | 6 | 通过 |
| `test_patient_record_sourceqa_enhanced_fix1` | 6 | 通过 |
| `test_patient_record_sourceqa_enhanced_fix2` | 3 | 通过 |
| `test_patient_record_sourceqa_enhanced_fix3` | 3 | 通过 |
| `test_patient_record_sourceqa_enhanced_fix4` | 5 | 通过 |
| `test_patient_record_sourceqa_enhanced_fix5` | 11 | 通过 |
| `test_patient_record_sourceqa_enhanced_runtime` | 12 | 通过 |
| `test_patient_record_sourceqa_facts` | 11 | 通过 |
| `test_patient_record_sourceqa_fix2` | 11 | 通过 |
| `test_patient_record_sourceqa_isolation` | 6 | 通过 |
| `test_patient_record_sourceqa_lock_boundary` | 5 | 通过 |
| `test_patient_record_sourceqa_review_batches` | 12 | 通过 |
| `test_patient_record_sourceqa_round4` | 11 | 通过 |
| `test_patient_record_sourceqa_round5` | 11 | 通过 |
| `test_patient_record_sourceqa_round6` | 11 | 通过 |
| `test_patient_record_sourceqa_trial` | 25 | 通过 |
| `test_patient_record_structure` | 15 | 通过 |
| `test_patient_record_structure_fix1` | 9 | 通过 |
| `test_patient_record_structure_fix2` | 2 | 通过 |
| `test_patient_record_structure_storage` | 12 | 通过 |
| `test_patient_record_supplements` | 15 | 通过 |
| `test_patient_record_templates` | 6 | 通过 |
| `test_patient_record_tool_catalog` | 8 | 通过 |
| `test_per_check_packet_contract` | 25 | 通过 |
| `test_per_check_packet_executor` | 5 | 通过 |
| `test_per_check_packet_input` | 5 | 通过 |
| `test_per_check_packet_issue_gate` | 7 | 通过 |
| `test_per_check_packet_pg` | 20 | 通过 |
| `test_per_check_packet_plain_query` | 5 | 通过 |
| `test_per_check_packet_pr3b` | 5 | 通过 |
| `test_per_check_packet_record_context` | 11 | 通过 |
| `test_per_check_packet_record_context_pg` | 1 | 通过 |
| `test_per_check_packet_reference_tools` | 1 | 通过 |
| `test_per_check_packet_retrieval` | 11 | 通过 |
| `test_per_check_packet_shape_object_basis` | 5 | 通过 |
| `test_per_check_packet_table_headers_context_query` | 8 | 通过 |
| `test_per_check_packet_table_pg` | 2 | 通过 |
| `test_per_object_context_txn` | 9 | 通过 |
| `test_per_object_failure_isolation` | 8 | 通过 |
| `test_per_object_fanout_budget_context` | 11 | 通过 |
| `test_per_object_reference_scope` | 9 | 通过 |
| `test_per_object_scope_basis_wiring` | 9 | 通过 |
| `test_per_object_scope_contract` | 4 | 通过 |
| `test_per_object_scope_fanout_pg` | 4 | 通过 |
| `test_per_object_scope_service` | 13 | 通过 |
| `test_record_calc_missing_loop` | 21 | 通过 |
| `test_record_facts_first_check` | 12 | 通过 |
| `test_record_facts_first_stage3` | 16 | 通过 |
| `test_record_facts_first_stage4` | 14 | 通过 |
| `test_record_findings_self_stop` | 33 | 通过 |
| `test_record_floor_adopt` | 7 | 通过 |
| `test_record_general_check` | 6 | 通过 |
| `test_record_history_compaction` | 20 | 通过 |
| `test_record_kb_cited_refs` | 12 | 通过 |
| `test_record_merge_step4` | 10 | 通过 |
| `test_record_midway_provider_error` | 4 | 通过 |
| `test_record_per_object_fanout` | 35 | 通过 |
| `test_record_processing_nul_readiness` | 9 | 通过 |
| `test_record_repeat_stop_completion` | 7 | 通过 |
| `test_record_report_source_marker` | 8 | 通过 |
| `test_record_run_fact_requirements` | 13 | 通过 |
| `test_record_run_single_citation_id` | 3 | 通过 |
| `test_record_skill_input` | 31 | 通过 |
| `test_record_skill_kb_delivery` | 4 | 通过 |
| `test_record_skill_path` | 19 | 通过 |
| `test_s3_record_budget_report` | 11 | 通过 |
| `test_s3_record_catalogue_mode` | 10 | 通过 |
| `test_s3_record_index_partial` | 12 | 通过 |
| `test_s3_record_trial_json` | 3 | 既有失败，基线相同 |
| `test_skill_kb_rank_fusion_locators` | 5 | 通过 |
| `test_skill_run_patient_record_result` | 14 | 通过 |
| `test_small_ui_presentation` | 4 | 通过 |
| `test_table_basis_record_evidence` | 17 | 通过 |
| `test_table_check_items` | 34 | 通过 |
| `test_tool_runtime_case_context_snapshot` | 5 | 通过 |
| `test_tool_runtime_case_context_tool` | 3 | 通过 |
| `test_tool_runtime_case_context_trace_redaction` | 2 | 通过 |
| `test_tool_runtime_default_agent_kb_scope` | 6 | 通过 |
| `test_tool_runtime_dispatch_helper` | 14 | 通过 |
| `test_tool_runtime_evidence_contract` | 8 | 通过 |
| `test_tool_runtime_evidence_tokens` | 6 | 通过 |
| `test_tool_runtime_file_tools` | 8 | 通过 |
| `test_tool_runtime_host_case_context` | 5 | 通过 |
| `test_tool_runtime_host_search_kb` | 8 | 通过 |
| `test_tool_runtime_install_fail_fast` | 6 | 通过 |
| `test_tool_runtime_network_tools` | 18 | 通过 |
| `test_tool_runtime_observability_redaction` | 8 | 通过 |
| `test_tool_runtime_orchestration_tools` | 43 | 通过 |
| `test_tool_runtime_prompt_tools` | 6 | 通过 |
| `test_tool_runtime_registry_security` | 10 | 通过 |
| `test_tool_runtime_required_coverage` | 7 | 通过 |
| `test_tool_runtime_rich_artifact_tools` | 17 | 通过 |
| `test_tool_runtime_rich_document_draft_tools` | 4 | 通过 |
| `test_tool_runtime_schema_golden` | 6 | 通过 |
| `test_tool_runtime_task_tools` | 3 | 通过 |
| `test_tool_runtime_tools_authority` | 7 | 通过 |
| `test_tool_runtime_tools_plumbing` | 3 | 通过 |
| `test_ui_walkthrough_create_use` | 6 | 通过 |

## 偏离、未决项与下一步

- 功能实现无规格偏离。实测方法因既有版本行锁作了上述调整，未把服务级体积核对描述成新建 QA 成功或 HTTP 端到端验证。
- 规格给出的体积和每段字数是约数，报告采用本次同一冻结文书的完整遍历数字。
- Now 已完成：预算内多段交付、无损续读、最小模型视图、宿主恢复、目录精简、覆盖/导航、逐模块回归、本地提交。
- Later：本机后端释放已有行锁后，可再跑原 `_execute_read` 做完整入口复核；既有 `test_s3_record_trial_json` 夹具问题留后续。本次未修复无关问题。
- Not needed：改 PDF 读取、receipt schema、HIS 映射、资料问答索引、TS 通用传输、模型路由或服务状态。
