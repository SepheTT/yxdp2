# 病历技能边查边存与自行收尾

日期：2026-10-22。已获用户批准的实施范围；工作区 `yxdp2-wt-findings`，分支 `feat/record-findings-self-stop`，基点 `origin/main` / `49a41b35dd95fff5d60c7038fedc971a1faf0d38`。

## 目标与问题证据

目标：病历 `deep_agent + tool_runtime_v1 + skill_loop_v1` 在核实所需条件后由模型自行提交报告，停止为额外佐证反复读取。发现只是工作记录，不增加临床判断规则，不替代报告。

以下为用户提供的本机 qwen3.8-27b 真实运行证据，本次未重新读取患者日志：

- #1106 后已不再首先撞单次输入上限，但仍被60次调用、累计额度或防循环截停。
- 病例A（D-二聚体）：01:01:54起，第8页5个单元固定顺序轮换重读约50次，每段连读两遍，发生在首次压缩前。连续相同调用阈值无法捕获轮换，说明单改压缩不能解决它。
- 病例B（利钠肽）：前25秒已取得关键证据，仍逐张翻检验单；压缩后将9→10→11→15→52…→38等页原样重读。消息中的原文变成回执后，模型缺少独立保存的已核实结论。

因果链：没有发现记录 → 已核实条件无法跨压缩保留 → 追加佐证与重读；轮换又绕开连续重复防线 → 耗尽运行预算。表格可以先存行，病历需要同样用途但不改变报告契约的工作记录。

## 接线与复用检查

- 输入：现有 `RecordSkillInput`；输出：原病历报告。硬判/非硬判规则 N/A：不创建技能或业务判断，只核验引文是否确实交付且逐字存在。
- 复用：`skill_input.py` 的宿主工具安装、schema验证、参数/结果redact；`DeliverySet.ranges/allows` 的实际交付登记；`patient_record_result_contract._record_ref` 的服务端原文解析；runtime现有 `call_signature`、`repeated_in_round` 和 `submit_only_finalize`。
- 现有 skill/package/template/知识规则资产：不创建、不改写。实时实例库存 `inventory_unavailable`（本次不查询业务实例数据库或服务）；不以代码目录冒充实例库存。本次平台接线已由用户明确批准，无需重新申请同一范围。
- 能力目录事实源：`runtime_capability_catalog_sources.py`、`tool_runtime/patient_record_tool_catalog.py`。未登记 `calculate_record_values`，因此也不登记 `record_finding`。
- 指纹事实源：`runtime_capability_catalog_service.py` 的 `dependency_paths` 未包含本次两个生产文件。不修改依赖映射；既有登记绑定的指纹不因此变化。已离线构建当前与基线目录：71个绑定的实现指纹及 `catalog_revision` 全部一致，revision=`871a412cc675814bfb399eb751334c8e0d61d55ffad52f05624cecbd10d64ea8`。

## Now：三项改动

1. **边查边存**：在 `RecordSkillInput` 安装 `record_finding`，label≤60字，status限定supported/contradicted/not_found/out_of_record，quote/note≤120字。supported/contradicted必须同时提供source_ref、quote。source_ref必须实际交付，quote在服务端登记的原文中逐字匹配，且匹配所在绝对区间通过 `delivery.allows`。首次匹配未交付时继续查后续同文片段，避免错拒已交付的另一处。错误返回中文 `ok=false`，不写入发现；同label覆盖。保留note在宿主记录，返回用户要求的精简字段及全部发现清单。trace保留label/status/source_ref/ok，quote与note不进入trace预览。
2. **压缩保留发现**：发现结果带固定工具标识。最新成功清单完整保留，较早成功结果可替换为“见最新发现清单”；错误反馈保留。沿用压缩触发阈值、20%节省或必须分支写回规则、未实际发送与新tool_call_id保护。新提示加入报告说明和首包，要求每核实一项就记录，全部记录后立即交报告。
3. **轮换重复兜底**：按既有调用签名累计跨轮成功的非空结果；同轮相同签名只计一次，失败/缺口不计，空结果沿用原专用防线。第3次成功向下一次模型请求注入系统提醒；如同一调用已有连续重复提醒，复用它，不重复注入。第4次成功完成后设置 `tool_call_repeated`，不再执行后续读取，进入原仅提交收尾；trace标明 `repeat_kind=non_consecutive`。正常的第2次补读不触发此新防线。原连续防线代码保留。

`BoundDocumentInput` 继承宿主工具安装器，但不初始化发现存储，因此不安装新工具；runtime另明确排除该adapter，不启用新计数。

## 不改范围与退场清单

- 不改预算常数、调用/输入/累计/时间上限，不改原文压缩阈值与写回规则；只新增发现结果的压缩分支。
- 不改报告格式、`patient_record_result_contract.py`、报告引用核对及实际交付登记。
- 不改表格 `StructuredTableResult`、检查器、`BoundDocumentInput`、`check_items`、其他运行形态。
- 不改技能内容、模型/部署策略、能力登记依赖映射；不新增服务或数据库存储。
- 退场清单 N/A：增加运行内工作记录，不替代现有产品入口或报告契约。
- Later：真实运行效果有证据后再讨论其他改进；本次不扩大基准或架构范围。
- Not needed：增加预算、按业务线索硬编码停止条件、创建其他运行协议。

## 验收标准

### 离线

- 发现工具：合法记录与全部清单、同label覆盖；未交付/非逐字/范围外引文拒绝；supported/contradicted缺引文拒绝；长度与枚举错误可修正；压缩后最新清单完整、旧清单短回执；trace有记录且不泄漏quote/note。
- 非连续重复：A,B,A,B,A在A第3次后收到提醒；再A在第4次成功后进入仅提交收尾。A两次无新提醒；同轮重复不计；失败不计；非病历运行不受影响；原连续/空结果测试通过。
- 全跑内容引用 `skill_input|RecordSkillInput|compact_history|deep_agent_tool_runtime_service|tool_call_repeat|empty_tool_repeat|calculate_record_values` 的 `backend/tests/**/test_*.py`；失败/错误逐项与独立临时基线比对，不stash当前工作区。

### 本机真实病例（最终通过条件，仍待执行）

两份申诉病例及现有PPI病历技能回归，均由模型自行提交报告收尾；不得因调用次数、输入、累计额度或防循环停止。病例A保持建议申诉并保留恶性肿瘤、手术、高血压等已验收反证，病例B保持建议申诉，PPI结论与基线一致。读原文次数明显减少，无同段循环重读。

逐次记录：run_id、模型自行提交/宿主收尾、stop_reason、结论、读原文次数、同source_ref/页单元重复次数、发现条数、单次输入峰值、总输入、耗时。离线模拟通过不代表这些真实指标通过；新兜底触发本身也不算自行收尾验收通过。

## 实施与测试记录

测试从仓库根目录使用项目 `backend/.venv/bin/python -m unittest` 和 `PYTHONPYCACHEPREFIX=/tmp/pycache`。为禁止敏感配置文件读取和避免创建服务，沿用已检查的临时 `/tmp/readfree-offline/sitecustomize.py`：安装敏感文件open审计钩子，保留仓库测试环境/网络/测试数据库目标保护，跳过Redis创建、测试数据库创建和schema初始化；不伪造数据库成功。

```sh
PYTHONPATH=/tmp/readfree-offline READFREE_TEST_ROOT="$PWD" PYTHONPYCACHEPREFIX=/tmp/pycache \
  backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_record_findings_self_stop \
  backend.tests.unit.test_record_history_compaction \
  backend.tests.unit.test_record_skill_input.RecordSkillInputTests \
  backend.tests.unit.test_patient_record_result_contract \
  backend.tests.unit.test_record_calc_missing_loop \
  backend.tests.unit.test_record_repeat_stop_completion \
  backend.tests.unit.test_tool_loop_repeat_finalize \
  backend.tests.unit.test_empty_tool_repeat -v
```

相关文件清单 `/tmp/findings-related-files.txt`；同条件独立基线 `/tmp/findings-baseline-49a41b35d`。首轮完整日志 `/tmp/findings-related.log`、`/tmp/findings-baseline.log`；最终整批日志 `/tmp/findings-related-final.log`、`/tmp/findings-baseline-final.log`。最终整批额外设置 `PG_TIMEOUT_SECONDS=1`，仅缩短测试进程的连接池获取等待，当前与基线条件相同，不改生产运行预算。定向最终日志 `/tmp/findings-focused-final.log`。最终计数与逐文件结果在验证完成后补入。

## 残留风险

- 宿主可以保存发现、强制停止重复，但不能仅凭单测证明模型会及时调用工具或自行提交。真实病例验收未完成。
- 发现没有持久化到数据库，仅在单次运行对象与模型清单中保留；每次新增返回全清单会增加输入，真实规模效果待观察。
- 第2次相同调用允许用于措辞补读；第4次同签名成功会触发兜底，真实业务若需要更多次相同读取仍会受限，这是已批准边界。
- 沙箱内数据库连接受限；对应错误不能当作测试通过。

本次不提交、不暂存、不push/PR/合并，不启动或重启服务，不连接中间机，不读取敏感配置及密钥文件。


## 最终离线验证结果

| 验证 | 当前工作区 | origin/main同条件基线 |
| --- | --- | --- |
| 定向验证（8个选择器） | **142项全部通过** | 不适用：包含新增用例 |
| 相关文件整批 | **108文件，1692 tests** | **107文件，1681 tests** |
| 整批失败 / 错误 / 跳过 | 27 / 128 / 2 | 27 / 128 / 2 |
| 失败/错误逐项对比 | **新增0项，155条问题身份多重集合相同** | 比较时仅归一化合成夹具随机生成的 `src1-<hex>`，其余子用例参数保留 |
| 能力目录 | 71绑定指纹与revision均未变化 | 完全相同 |
| 语法编译、git diff --check、暂存区为空 | 通过 | 不适用 |

整批128项错误：68项直接报数据库socket `Operation not permitted`，57项连接池超时，2项找不到本地 `tsx` 可执行文件，1项 `StopIteration`。27项失败：24项断言正文含数据库连接超时，1项Node缺少 `tsx`，另外2项旧运行时断言失败（`test_execution_error_recovery_still_respects_an_explicit_budget`、`test_container_crash_aborts`）。全部在基线同名同条件重现，不将这些失败、错误或跳过计为通过，也不在本任务修复。

新增11项用例覆盖本方案要求；保留原有连续防线及空结果防线测试通过。首轮扩展定向验证曾发现2条首包提示顺序断言失败，已通过将新说明并入原FAST常量、保留pending_reads末尾位置修复，原断言未放松。最终142项及最终整批均基于修正后代码重跑。

可复现最终整批：

```sh
PG_TIMEOUT_SECONDS=1 PYTHONPATH=/tmp/readfree-offline READFREE_TEST_ROOT="$PWD" \
  PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  $(sed 's#/#.#g;s/\.py$//' /tmp/findings-related-files.txt) -v
```

独立基线为本地shared clone后检出上述完整SHA；未fetch、不stash、不触碰当前Git元数据。基线使用同一选择器，移除基线不存在的新增文件，同一个venv解释器及相同隔离harness。临时文件仅在 `/tmp`；代码及文档修改均在本工作区，未暂存、未提交。

### 全部相关测试文件

结果是文件内失败/错误/跳过数；含受限项不代表该文件内其他测试失败。除新增文件外，均与基线逐项相同。

| 文件（backend/tests/下） | 当前结果 | 基线对比 |
| --- | --- | --- |
| `integration/test_ecl_convergence_e2e.py` | 2错误 | 相同 |
| `unit/test_authoring_binary_consistency.py` | 通过 | 相同 |
| `unit/test_batch_auto_resume_pg.py` | 2错误 | 相同 |
| `unit/test_batch_check_pg.py` | 1错误 | 相同 |
| `unit/test_bound_document_delivery.py` | 1错误 | 相同 |
| `unit/test_bound_record_reader.py` | 1错误 | 相同 |
| `unit/test_budget_actual_compute.py` | 1错误 | 相同 |
| `unit/test_chat.py` | 通过 | 相同 |
| `unit/test_check_items_contract.py` | 1错误 | 相同 |
| `unit/test_check_items_streamed_run.py` | 1错误 | 相同 |
| `unit/test_check_runner_summary_export.py` | 1错误 | 相同 |
| `unit/test_check_runner_table_object.py` | 1错误 | 相同 |
| `unit/test_check_runner_trial.py` | 1错误 | 相同 |
| `unit/test_child_skill_completion_contract.py` | 4错误 | 相同 |
| `unit/test_deep_agent_runtime.py` | 26失败 / 32错误 | 相同 |
| `unit/test_default_agent_capability_decision_protocol.py` | 通过 | 相同 |
| `unit/test_default_agent_kb_receipt_minter.py` | 通过 | 相同 |
| `unit/test_default_agent_kb_scope_integration.py` | 通过 | 相同 |
| `unit/test_document_organize_route.py` | 1错误 | 相同 |
| `unit/test_document_sections.py` | 1错误 | 相同 |
| `unit/test_ecl_events_trace.py` | 2跳过 | 相同 |
| `unit/test_ecl_gate.py` | 通过 | 相同 |
| `unit/test_ecl_posture_injection.py` | 3错误 | 相同 |
| `unit/test_ecl_runtime_passthrough.py` | 7错误 | 相同 |
| `unit/test_empty_tool_repeat.py` | 通过 | 相同 |
| `unit/test_evidence_floors.py` | 1错误 | 相同 |
| `unit/test_execution_budget.py` | 通过 | 相同 |
| `unit/test_external_exposure_readiness_prA.py` | 通过 | 相同 |
| `unit/test_general_workflow_v2_node_contract_snapshots.py` | 通过 | 相同 |
| `unit/test_general_workflow_v2_service.py` | 通过 | 相同 |
| `unit/test_generic_kb_marker_grounding.py` | 通过 | 相同 |
| `unit/test_harness_b1a_smoke.py` | 通过 | 相同 |
| `unit/test_his_prerun_refresh.py` | 通过 | 相同 |
| `unit/test_items_gate_submit_finalize.py` | 2错误 | 相同 |
| `unit/test_l7_kb_relaxed_limits.py` | 通过 | 相同 |
| `unit/test_llm_prefix_cache_stability.py` | 通过 | 相同 |
| `unit/test_local_rules_current_mode.py` | 1错误 | 相同 |
| `unit/test_material_batch_lock_pg.py` | 1错误 | 相同 |
| `unit/test_material_object_original_basis.py` | 1错误 | 相同 |
| `unit/test_organize_rows_rejected.py` | 1错误 | 相同 |
| `unit/test_organize_section_cost_columns.py` | 1错误 | 相同 |
| `unit/test_organize_steps_basis.py` | 1错误 | 相同 |
| `unit/test_patient_record_material_blocks_pg.py` | 2错误 | 相同 |
| `unit/test_patient_record_p2m1_pg.py` | 1错误 | 相同 |
| `unit/test_patient_record_supplements.py` | 1错误 | 相同 |
| `unit/test_per_check_packet_contract.py` | 1错误 | 相同 |
| `unit/test_per_check_packet_pg.py` | 1错误 | 相同 |
| `unit/test_per_check_packet_table_pg.py` | 1错误 | 相同 |
| `unit/test_per_object_scope_fanout_pg.py` | 1错误 | 相同 |
| `unit/test_quote_budget_correction.py` | 通过 | 相同 |
| `unit/test_record_calc_missing_loop.py` | 通过 | 相同 |
| `unit/test_record_facts_first_check.py` | 通过 | 相同 |
| `unit/test_record_facts_first_stage3.py` | 通过 | 相同 |
| `unit/test_record_facts_first_stage4.py` | 通过 | 相同 |
| `unit/test_record_findings_self_stop.py` | 通过 | 新增11项全通过 |
| `unit/test_record_history_compaction.py` | 通过 | 相同 |
| `unit/test_record_kb_cited_refs.py` | 12错误 | 相同 |
| `unit/test_record_per_object_fanout.py` | 1错误 | 相同 |
| `unit/test_record_repeat_stop_completion.py` | 通过 | 相同 |
| `unit/test_record_report_source_marker.py` | 12错误 | 相同 |
| `unit/test_record_run_fact_requirements.py` | 通过 | 相同 |
| `unit/test_record_run_single_citation_id.py` | 通过 | 相同 |
| `unit/test_record_skill_input.py` | 1错误 | 相同 |
| `unit/test_record_skill_kb_delivery.py` | 5错误 | 相同 |
| `unit/test_reference_data_tools.py` | 通过 | 相同 |
| `unit/test_run_tool_context_wiring.py` | 3错误 | 相同 |
| `unit/test_runtime_capability_catalog.py` | 通过 | 相同 |
| `unit/test_runtime_version_rules.py` | 2错误 | 相同 |
| `unit/test_s3_record_budget_report.py` | 通过 | 相同 |
| `unit/test_s3_record_catalogue_mode.py` | 通过 | 相同 |
| `unit/test_s3_record_index_partial.py` | 通过 | 相同 |
| `unit/test_s3_record_trial_json.py` | 1错误 | 相同 |
| `unit/test_search_kb_evidence_token_demo_bundle.py` | 通过 | 相同 |
| `unit/test_search_skill_kb_tool_builder.py` | 通过 | 相同 |
| `unit/test_skill_external_operation_tools.py` | 1错误 | 相同 |
| `unit/test_skill_kb_rank_fusion_locators.py` | 通过 | 相同 |
| `unit/test_skill_run_encounter_contract.py` | 2错误 | 相同 |
| `unit/test_skill_run_patient_record_result.py` | 1错误 | 相同 |
| `unit/test_skill_tool_loop_budget.py` | 通过 | 相同 |
| `unit/test_table_append_stall.py` | 1错误 | 相同 |
| `unit/test_table_check_items.py` | 1失败 / 2错误 | 相同 |
| `unit/test_table_item_efficiency.py` | 通过 | 相同 |
| `unit/test_table_output_truncation.py` | 1错误 | 相同 |
| `unit/test_table_read_submit_interleave.py` | 1错误 | 相同 |
| `unit/test_table_submission_compact.py` | 通过 | 相同 |
| `unit/test_text_answer_citation_floor.py` | 通过 | 相同 |
| `unit/test_text_skill_delivery.py` | 1错误 | 相同 |
| `unit/test_tool_call_protocol.py` | 通过 | 相同 |
| `unit/test_tool_hook_golden.py` | 通过 | 相同 |
| `unit/test_tool_loop_repeat_finalize.py` | 通过 | 相同 |
| `unit/test_tool_runtime_case_context_trace_redaction.py` | 通过 | 相同 |
| `unit/test_tool_runtime_default_agent_kb_scope.py` | 通过 | 相同 |
| `unit/test_tool_runtime_dispatch_helper.py` | 通过 | 相同 |
| `unit/test_tool_runtime_evidence_contract.py` | 通过 | 相同 |
| `unit/test_tool_runtime_host_case_context.py` | 通过 | 相同 |
| `unit/test_tool_runtime_host_search_kb.py` | 通过 | 相同 |
| `unit/test_tool_runtime_install_fail_fast.py` | 通过 | 相同 |
| `unit/test_tool_runtime_network_tools.py` | 通过 | 相同 |
| `unit/test_tool_runtime_observability_redaction.py` | 通过 | 相同 |
| `unit/test_tool_runtime_orchestration_tools.py` | 通过 | 相同 |
| `unit/test_tool_runtime_prompt_tools.py` | 通过 | 相同 |
| `unit/test_tool_runtime_registry_security.py` | 通过 | 相同 |
| `unit/test_tool_runtime_required_coverage.py` | 通过 | 相同 |
| `unit/test_tool_runtime_schema_golden.py` | 通过 | 相同 |
| `unit/test_ui_walkthrough_create_use.py` | 2错误 | 相同 |
| `unit/test_workflow_cards.py` | 通过 | 相同 |
| `unit/test_workflow_cards_pg.py` | 1错误 | 相同 |
| `unit/test_workflow_v2_call_contract.py` | 通过 | 相同 |

离线实现验收 **READY**；三份真实病例的模型自行收尾、结论与读取次数验收 **NOT READY（待本机复测）**。
