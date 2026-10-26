# 第二批整合实施与验收报告

日期：2026-10-16。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-retire2`；分支：`chore/retire-legacy-batch2`。

结论：指定清理、当前入口导入和重点离线回归已完成；整体验收 **BLOCKED**。没有把模块导入、关闭 lifespan 的 ASGI 配置加载或 DOM 测试冒充完整应用启动、真实沙箱运行或持久化验收。完整栈依赖数据库，而本次明确禁止访问数据库；扩大后端测试也没有全部通过。另有一次早期测试断言输出违反了敏感配置源码输出约束，见末节。

## 目标、复现与边界

- 目标：打通 2a/2b 合并后的应用导入，删除旧临床方法包的创建/试运行/发布/运输依赖，保留用户给定的现行功能、通用工作流及代码执行沙箱。完成条件：当前应用/worker 入口可加载，当前功能回归通过，目录策略和文档锚点一致；完整启动与受限测试必须另有真实验收证据。
- 原始复现：隔离环境执行 `python -c "import app.main"`，在 `api/v1/sandbox.py → sandbox_service` 处报 ModuleNotFoundError。旧 skill_normalizer API 又会经 dryrun_service 导入已删的审核 schema/service。两份 2a/2b 报告的遗留段已先读。
- 只做工作区代码/文档/测试修改；未做 Git 写操作、数据库迁移、业务数据清理、服务重启、模型调用、外部部署或提交。未读取 `.env` / `.env.*` / `secrets/` 内容，未读取业务 storage 和 Downloads 的文件内容。
- 已读技能创建协议。本任务删除旧框架，未创建、迁移或重新接线任何技能实例；输入/输出、执行轨和删除范围由本次指令给定。实例库存/数据库资产查询为 N/A（明确禁止），只按当前代码和保留清单核依赖。

## 删除和联动

| 项目 | 修改与证据 |
| --- | --- |
| 旧试运行 | 删除 sandbox API、main 注册、前端三个 sandbox 请求和 SandboxGatePanel；内容发布验证不再上传临床 PDF 或查询 sandbox_runs。旧表定义、DDL 与清理/重置登记也删除。当前 backend/app 和前端生产代码中旧 sandbox_runs 读写、三项请求和面板引用为零。 |
| 内容发布 | 删除 clinical_method_bundle 的候选、选择 schema、序列化、安装、绑定重建及验证分支；旧 skill-assets exports/imports 运输 API 与服务删除。general_skill、general_workflow_v2 及上传/蒸馏知识依赖仍走原当前 owners。去掉具体业务技能 ID 的 pilot 白名单，保留版本冻结、资料闭包、目标验证、lease/write fence 和回滚门禁。 |
| normalizer | 删除旧临床 pipeline、dryrun、产品/方法/能力注册、fixtures、IR、预览、hash/budget/metrics、catalog、旧 chart_qc 白名单与兼容配置。旧 skill_platform 与 skill_normalizer API 一并删除。保留的共享函数和调用点见下表。 |
| 专业模式 | ai-create 保留通用 CapabilityAuthoringShell 和精确版本 ReviseAuthoringEntry；移除 ProductRegistry/旧临床结构化模式、ProductTypeSelector 及其孤立 InlineSkillEditor。表单/工作流卡片和 import 页面未被删除。 |
| 旧报告与类型 | report_service、旧 chart_qc cache/baseline 删除；chart_studio 与 report_export_service 已在前两批删除，本轮确认没有为它们加兼容层。清除旧审核报告下载/重跑请求、旧表格报告 helper、旧 PPI/审核专用响应类型和外部结果专用展示。当前运行记录仍可查看/取消，通用外部结果保留脱敏 JSON 展示。 |
| 配置和播种 | 去掉只服务产品注册表、旧临床表格批量和旧 NL 监控的字段/开关；worker 不再跑旧 NL authoring 扫描。bootstrap 只保留管理员与网关身份初始化；无当前调用的 PPI 规则播种器删除。 |
| 旧声明式 pipeline | 删除仅被 Skill.md 解析器引用、但已无执行 owner 的旧 pipeline_plan/pipeline_contracts；解析器明确拒绝旧 pipeline，不把旧产物悄悄改成通用工作流。general_workflow_v2 的注册和调度 owner 保留。 |
| 文档与治理 | 更新 docs/skill-authoring 的能力来源、checkpoint 和指南，移除旧临床/PPI 资产能力主张及 storage 锚点；保留测试逐条核对当前路径、符号、路由和 flag。CLAUDE.md / AGENTS.md 未改。 |

## 现行依赖与保留依据

以下是现场代码依赖证明；不代表真实数据库、浏览器端到端或外部系统验收已经完成。

| 保留功能 | 当前 owner / 调用点 |
| --- | --- |
| 默认助手、对话中用技能 | `backend/app/api/v1/chat.py` → Agent Runtime；`backend/app/services/skill_run_service.py:560` (stream_skill_run) 仍被 skill_test/skill_run_router 使用。 |
| 资料问答/增强核验 | `backend/app/services/source_qa_service.py`；document_source_json_review_service / patient_record_sourceqa_enhanced 的当前路径独立保留。 |
| 模型调工具与文件生成 | `backend/app/services/deep_agent_tool_runtime_service.py`、tool_runtime；general_task_service 的 deep_agent + tool_runtime_v1 派发保留。 |
| 表单创建/试跑/发布、工作流卡片 | `backend/app/api/v1/general_authoring.py` → authoring_form_service / workflow_cards_service / workflow_cards_draft_service；当前 TrialPanel/WorkflowV2TestWorkbench 保留。 |
| 专业模式与导入 | `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`；`frontend/src/app/(admin)/skill-studio/import/page.tsx`；`backend/app/services/local_skill_package_service.py:378` (materialize_local_skill_package) 与 remote_skill_package_service 保留。 |
| 工作流 v2 | `backend/app/services/general_workflow_v2_runtime.py`；`backend/app/services/general_workflow_v2_executors.py:1712` (exec_skill)。 |
| 表格/病历批量 | `backend/app/services/user_table_review.py`、`backend/app/services/batch_check_service.py`；不使用旧 clinical_table_batch runner。 |
| 检查器与共享契约 | `backend/app/services/check_runner/__init__.py` → check_items_contract 的枚举、table_item_verdict、table_host_input；material_blocks 仍使用当前字段模型，因此这些共享契约保留。 |
| 病历中心 | `backend/app/services/patient_record_processing.py`、patient_record_structure / patient_record_facts；patient_record_report_presentation / patient_record_publish_service 仍负责当前文书、事实、试跑、报告。 |
| 资料/说明书/相互作用库 | `backend/app/services/library_file_service.py`、label_library / knowledge_item_service；无按名称整目录删除共享文书/事实预设。 |
| 内容发布 | `backend/app/services/content_release_service.py:579` (_portable_general_skill)、`backend/app/services/content_release_service.py:681` (_portable_workflow_v2)；`backend/app/services/content_deployment_service.py:973` (_materialize_general_skill) / _materialize_workflow_v2。 |
| 共享发布门禁 | `backend/app/services/skill_normalizer/publish_gate.py:33` (assert_child_completion_contract)、`backend/app/services/skill_normalizer/publish_gate.py:159` (validate_skill_publish)；skill_service 的 publish/rollback/listing 仍调用。 |
| 当前病历发布试跑 | `backend/app/services/skill_normalizer/publish_readiness.py:18` (resolve_publish_readiness) → patient_record_publish_service；不再查询旧试运行表。 |
| 权限/审批限制 | `backend/app/services/skill_normalizer/restriction.py:59` (grant_approval_token) / consume_approval_token / lift_restriction；skills API、agent_product_profile_service、skill_service 的现行调用保留。 |
| 能力详情/我的能力/运行记录/定时任务 | `frontend/src/components/capabilities/CapabilityLibraryPage.tsx`、SkillDetailPage / SkillRunsBoardPage；scheduled_tasks API 与 scheduled_worker 仍使用当前通用运行路径。 |
| 词库、用户、模型与配置 | `backend/app/api/v1/vocabulary.py`、users / llm_registry / settings / features；未调整模型选择、供应商端点、权限策略或实际配置值。 |
| 通用包哈希/校验 | `backend/app/services/portable_method_package_contract.py:143` (compute_package_hash)、build_checksums_manifest / validate_checksums_manifest；authoring_bundle_asset_service 和当前病历技能包完整性仍需要它们。 |

normalizer 最终只保留 `__init__.py`、publish_gate、publish_readiness、publish_gate_errors（及当前错误映射）、restriction。`clinical_method_bundle_service.py` 只保留被现行调用方引用的 adapter 身份常量；旧 bundle 构建/解析/政策逻辑已删。

## 合并遗留修复

1. `general_workflow_v2_executors.py:41` 补齐 execute/dumps_json 导入。新测试先在 skill_runtime_limits 和 user_table_limits 两种来源下复现 NameError；修复后验证限额、父截止时间、原快照字段保留，并在 execute_child 前写入且提交。没有用真实数据库验证该分支。
2. authoring_dependency_service 不再引用已删的处方别名表 ALIASES；精确列名与用户确认映射保持权威，不添加业务替代词表。40 项依赖核对测试通过。
3. `_should_warn_missing_kb_bindings` 原有两个无条件 return 使 file-only tool runtime 必定收到 KB 警告；恢复 runtime_mode / execution_protocol 两个判断。既有 4 项发布测试通过。
4. publish_listing 中 deep_agent readiness 判断主体已丢失，仅留下注释。既有测试复现 runtime_status=failed 仍不抛错；恢复 ready 检查。通用外部导入/发布 102 项与上述 4 项合计 106 项通过。

## 能力目录

- 冻结 CSV 没有修改，SHA256：`ebb3e2357bc1a50602d12bc95c84d363db25bd25c1122c2cd160bdf32cc5c6d8`；编译脚本保持该 hash 校验。
- REMOVED_CODE_KEYS 当前共 167 项（包含前两批与本轮删除）：authoring_checkpoint=2、clinical_domain_profiles=4、clinical_graph_nodes=43、clinical_steps=23、external_adapters=3、external_interface_profiles=3、frontend_navigation=23、method_types=13、pipeline_contracts=29、products=11、rag_dependencies=1、repo_templates=9、runtime_declarations=3。
- 冻结后已删除项按实际现行 registry 对照登记；NEW_CODE_KEYS 没有留下已不存在的项。策略 JSON 只由编译脚本生成，最终 `python3 scripts/build_runtime_capability_catalog_policy.py --check` 通过。
- 治理测试完整保留覆盖、未来 key 拒绝、精确快照、环境/修订隔离等断言；没有删除此前被恢复的治理测试块。对整份 owner 已删除的目录，只有其全部冻结 key 明确在 REMOVED_CODE_KEYS 时才允许缺文件；未登记或只登记部分即失败。旧模板播种注册退场，不再遍历 storage；不声称磁盘实体已经删除。
- 文档和工具/节点的目录覆盖测试通过；旧 PPI template 精确断言随其退场移除，不把它重新注册以凑测试。

## 测试结果

测试隔离：dotenv 加载关闭，文件审计拦截受保护配置/目录，真实 psycopg 与 socket 连接拦截；Python bytecode 与测试临时文件置于 /tmp。未启动运行数据库。前端预加载文件系统保护，禁止读取受保护路径。离线 Mock/内存夹具不能证明 PostgreSQL 事务、权限和外键行为。

| 验证 | 实际结果 |
| --- | --- |
| 应用与入口 | app.main 及全部六个顶层 worker（worker、kb、scheduled、sandbox_build、document_distillation、patient_record）导入通过。uvicorn.Config 加载通过，lifespan=off；不是完整栈启动。 |
| 最终重点集 | 129 项，0 failures / 0 errors，OK；含入口、限额回归、能力目录、文档、沙箱、通用包导入、内容 archive、worker、parser 和发布错误映射。 |
| 当前共享依赖补充 | 74 项 OK（病历包哈希、表单依赖、病历 preflight、沙箱展示脱敏/文件/派发辅助）；检索边界另 6 项 OK。 |
| 导入/发布补充 | 106 项 OK；包含修复后的 deep_agent readiness 拒绝分支和缺资料提示逻辑。 |
| 最终受影响后端集合 | 39 个测试模块，run=782，failures=2，errors=14，skipped=0；其中 29 个模块完全通过、509 项。其余未通过记录运行时观察到受限依赖拦截，不能算通过，也不据此保证回本机就会通过。 |
| 全量离线尝试 | 第一轮 1,095 个文件、run=12,445 / failures=179 / errors=999 / skipped=92，另 1 个文件超时；第二轮 1,082 个文件、run=12,271 / failures=172 / errors=931 / skipped=92。这是清理过程中的全量尝试，不是最终全绿；随后仅重跑受影响集合和具体验收，不能把两轮的数字相加当独立通过数。 |
| 前端 | 173 份不同离线/DOM/登记脚本全部通过；旧报告操作最后移除后，运行列表权限 DOM 再次通过。tsx CLI 的 IPC 限制通过 node --import tsx 运行既有测试解决。 |
| TypeScript / 构建 | tsc --noEmit --incremental false 通过；最终 npm run build 通过（已屏蔽环境文件读取）。只有已有 Browserslist/SWC 提示。 |
| 静态检查 | 修改 Python AST 解析、git diff --check、策略 --check 均通过；保护清单的 sandbox owners、Dockerfiles、infra/skill-runtime 无 diff。 |
| 新测试登记 | test_retire2_integrate 与 test_workflow_v2_encounter_runtime_limits 已登记 offline_manifest.json；删除不存在的旧测试登记。前端受影响外部结果测试登记 test:retire2-integrate。 |

执行沙箱相关结果逐项列出（全部为离线测试，不是 Docker/nsjail 实机烟测）：

| 测试 | 结果 |
| --- | ---: |
| test_sandbox_adapter | 26 / 26 通过 |
| test_sandbox_dispatch_context | 3 / 3 通过 |
| test_sandbox_resource_janitor | 8 / 8 通过 |
| test_worker_kb_drain（含保留的沙箱 janitor 启停） | 9 / 9 通过 |
| test_deep_agent_patient_record_preflight | 3 / 3 通过 |
| test_tool_runtime_observability_redaction | 8 / 8 通过 |
| test_tool_runtime_file_tools | 8 / 8 通过 |
| test_tool_runtime_dispatch_helper | 14 / 14 通过 |

完整 deep_agent 主测试包含真实持久化、Redis/受限文件等依赖，没有整套通过；不得把上表推论成所有执行沙箱关联测试均已完成。

最终受影响集合中的未通过记录（保留，不删除或伪装成成功）：

- `tests.unit.test_child_skill_completion_contract`：test_artifact_contract_with_a_real_pptx_succeeds [DeepAgentError]; test_artifact_contract_without_files_fails_the_run [DeepAgentError]; test_forged_pptx_fails_the_run_on_the_code_block_protocol_too [DeepAgentError]; test_legacy_version_is_unchanged_on_the_code_block_protocol [DeepAgentError]。
- `tests.unit.test_dual_skill_model`：setUpClass [PermissionError]。
- `tests.unit.test_general_skill_release_codec`：test_repo_validator_never_imports_code_from_supplied_delivery_data [PermissionError]。
- `tests.unit.test_knowledge_item_ddi_projection_from_db`：setUpClass [PermissionError]。
- `tests.unit.test_middle_test_defects`：test_original_read_lock_then_case_index_can_complete [PermissionError]; test_real_registry_missing_seed_preserve_and_no_qualification_fabrication [PermissionError]。
- `tests.unit.test_runtime_limits_derived`：test_old_schema_seed_idempotence_and_no_reader_lock_pileup [PermissionError]; test_concurrent_children_share_atomic_cumulative_limit_and_usage [PermissionError]。
- `tests.unit.test_skill_editor_backend`：test_list_models [AssertionError]; test_deep_agent_requires_skill_id [AssertionError]。
- `tests.unit.test_skill_external_operation_tools`：test_real_default_tool_loop_trace_never_persists_business_values [PermissionError]。
- `tests.unit.test_skill_normalizer_restriction`：setUpClass [PermissionError]。
- `tests.unit.test_skill_runs_routing_diagnostic`：test_outer_transport_retries_use_exact_route_and_audit_without_legacy_fallback [PermissionError]。

## 行数及逐文件删除证据

以本工作区任务开始时的 HEAD 为基准，不包含本报告：跟踪文件 219 个，新增 422 行，删除 45,501 行；另新增两份测试共 105 行。合计新增 527 行、删除 45,501 行、净减少 44,974 行。完整删除 113 个跟踪文件。统计不包含业务数据库、storage 或 Downloads 数据。

| 整文件删除 | 删除行数 | 证据/归属 |
| --- | ---: | --- |
| `backend/app/api/v1/sandbox.py` | 56 | 仅调用已删 sandbox_service 的旧临床方法包试运行 API；现行执行沙箱不走此 API。 |
| `backend/app/api/v1/skill_normalizer.py` | 390 | 接口只服务旧 NL 创作、fixtures、旧试运行及其治理面板；共享发布/权限服务保留。 |
| `backend/app/api/v1/skill_platform.py` | 184 | 注册的全部旧产品均指向已退场的医疗执行轨；现行表单和专业创作均不调用它。 |
| `backend/app/services/chart_qc_baseline_service.py` | 1318 | 旧病历质控缓存/基线计算；删除旧 normalizer 发布路径后没有现行调用方。 |
| `backend/app/services/chart_qc_cache_service.py` | 408 | 旧病历质控缓存/基线计算；删除旧 normalizer 发布路径后没有现行调用方。 |
| `backend/app/services/portable_method_package_export_service.py` | 375 | 旧临床方法包运输/分发链；现行内容发布改由 content release/general codec owners 提供。 |
| `backend/app/services/ppi_rule_asset_bootstrap.py` | 236 | 旧 PPI 业务种子/规则安装器，bootstrap 已不调用，无现行生产读者。 |
| `backend/app/services/report_service.py` | 96 | 只聚合旧 review_service / report_export_service；现行病历报告使用独立 owner。 |
| `backend/app/services/skill_asset_export_service.py` | 772 | 旧临床方法包运输/分发链；现行内容发布改由 content release/general codec owners 提供。 |
| `backend/app/services/skill_asset_import_service.py` | 1390 | 旧临床方法包运输/分发链；现行内容发布改由 content release/general codec owners 提供。 |
| `backend/app/services/skill_normalizer/alerting.py` | 306 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/capability_catalog.py` | 567 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/chart_qc_catalog_library.py` | 120 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/chart_qc_compatibility.yaml` | 27 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/create_skill_from_plan.py` | 416 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/dry_run_planner.py` | 101 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/dryrun_metadata_resolver.py` | 111 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/dryrun_service.py` | 1032 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/fake_sandbox_blocklist.py` | 27 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/fixtures_registry.py` | 126 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/hash.py` | 68 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/hybrid_contract.py` | 318 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/intent_parse.py` | 129 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/ir_generator.py` | 354 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/legacy_chart_qc_publish_allowlist.yaml` | 5 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/legacy_chart_qc_publish_allowlist.yaml.seed` | 60 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/llm_budget.py` | 302 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/metrics.py` | 137 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/models.py` | 433 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/ops_scan.py` | 237 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/pipeline.py` | 1309 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/preview_renderer.py` | 131 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/product_intent_resolver.py` | 135 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/product_registry.py` | 168 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/product_registry_v1.py` | 223 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/registry.py` | 580 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/source_binder.py` | 117 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/skill_normalizer/validator.py` | 64 | 旧临床 NL 创作、产品/方法注册、试运行、发布白名单或其独用依赖；外部现行调用已收敛到本报告所列三个共享 owner。 |
| `backend/app/services/version_resolver.py` | 65 | 旧按医疗 profile 分派的版本解析器，无生产调用方；市场现行解析使用 skill_version_resolver。 |
| `backend/app/skills_runtime/pipeline_contracts.py` | 272 | 旧声明式临床 pipeline 编译器，执行 owner 已在 2b 删除；解析入口现拒绝此字段。 |
| `backend/app/skills_runtime/pipeline_plan.py` | 173 | 旧声明式临床 pipeline 编译器，执行 owner 已在 2b 删除；解析入口现拒绝此字段。 |
| `backend/tests/unit/test_authoring_source_dispatch_is_version_scoped.py` | 36 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_chart_qc_0514_package.py` | 104 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_chart_qc_0516_package.py` | 178 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_chart_qc_0516_publish_script.py` | 41 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_chart_qc_0519_package.py` | 253 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_chart_qc_baseline_service.py` | 482 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_chart_qc_cache_service.py` | 331 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_chart_qc_router_preflight.py` | 113 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_clinical_event_smoke.py` | 229 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_clinical_method_bundle_service.py` | 297 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_create_bingli_zhikong_new2.py` | 84 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_evidence_miss_guards.py` | 344 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_external_case_review_setup_prH.py` | 56 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_external_chart_qc_profile_prG.py` | 161 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_external_prescription_review_adapter.py` | 679 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_generate_shandong_chart_qc_skill.py` | 62 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_import_chain_integration.py` | 234 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_mcp_create_review.py` | 214 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_medication_order_safety_readiness_scripts.py` | 2379 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_nl_authoring_fixtures_schema.py` | 108 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_phase1_model_fit_prediction_runner.py` | 387 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_phase8_stroke_golden_regression.py` | 81 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_pipeline_contracts.py` | 34 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_pipeline_plan.py` | 61 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_portable_method_package_export_service.py` | 204 | 旧临床方法包运输/分发链；现行内容发布改由 content release/general codec owners 提供。 |
| `backend/tests/unit/test_portable_method_package_roundtrip.py` | 111 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_ppi_rule_asset_bootstrap.py` | 98 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_product_registry_real_demand_validation.py` | 142 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_product_registry_v1.py` | 926 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_qc_run_claim_lifecycle.py` | 83 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_asset_export_service.py` | 424 | 旧临床方法包运输/分发链；现行内容发布改由 content release/general codec owners 提供。 |
| `backend/tests/unit/test_skill_asset_import_service.py` | 684 | 旧临床方法包运输/分发链；现行内容发布改由 content release/general codec owners 提供。 |
| `backend/tests/unit/test_skill_normalizer_alerting.py` | 157 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_api.py` | 528 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_capability_catalog.py` | 121 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_dryrun.py` | 2361 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_hash.py` | 175 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_hybrid_contract.py` | 137 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_intent_parse.py` | 39 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_ir_generator.py` | 88 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_method_registry.py` | 346 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_metrics.py` | 166 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_nl_pipeline.py` | 450 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_ops_scan.py` | 202 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_preview_renderer.py` | 58 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_publish_gate.py` | 1868 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_normalizer_validator.py` | 53 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skill_platform_table_batch_backend_smoke.py` | 256 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_skills_portable_package_api.py` | 63 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_snapshot_api.py` | 166 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `backend/tests/unit/test_v2_runner_dispatch.py` | 100 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `docs/skill-authoring/CHART_QC_AUTHORING.md` | 85 | 仅服务本轮退场链路；现行依赖详见保留表。 |
| `frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx` | 374 | 旧临床创作、产品矩阵、旧试运行或其独用 API/展示依赖；现行入口及路由登记同步保留。 |
| `frontend/src/app/(admin)/skill-platform/capabilities/__tests__/CapabilityMatrixClient.test.tsx` | 150 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `frontend/src/app/(admin)/skill-platform/capabilities/page.tsx` | 14 | 旧临床创作、产品矩阵、旧试运行或其独用 API/展示依赖；现行入口及路由登记同步保留。 |
| `frontend/src/components/external-runs/CaseReviewReportResultView.tsx` | 126 | 只展示旧审核/旧 PPI 专用响应；现行通用外部结果保留安全 JSON 展示。 |
| `frontend/src/components/external-runs/RecordFindingsResultView.tsx` | 175 | 只展示旧审核/旧 PPI 专用响应；现行通用外部结果保留安全 JSON 展示。 |
| `frontend/src/components/skill-editor/InlineSkillEditor.tsx` | 835 | 旧临床创作面板删除后生产引用为零；现行专业创作使用 CapabilityAuthoringShell。 |
| `frontend/src/components/skill-editor/SandboxGatePanel.test.ts` | 146 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `frontend/src/components/skill-editor/SandboxGatePanel.tsx` | 275 | 旧临床创作、产品矩阵、旧试运行或其独用 API/展示依赖；现行入口及路由登记同步保留。 |
| `frontend/src/components/skill-run/skillRunReportShell.test.ts` | 122 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `frontend/src/components/skill-studio/ProductTypeSelector.test.ts` | 124 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `frontend/src/components/skill-studio/ProductTypeSelector.tsx` | 804 | 旧临床创作、产品矩阵、旧试运行或其独用 API/展示依赖；现行入口及路由登记同步保留。 |
| `frontend/src/components/skill-studio/authoring/clinical-method-authoring-contract.test.ts` | 45 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `frontend/src/components/skill-studio/authoring/clinical-method-authoring-contract.ts` | 71 | 旧临床创作、产品矩阵、旧试运行或其独用 API/展示依赖；现行入口及路由登记同步保留。 |
| `frontend/src/lib/api/skill-normalizer-types.ts` | 523 | 旧临床创作、产品矩阵、旧试运行或其独用 API/展示依赖；现行入口及路由登记同步保留。 |
| `frontend/src/lib/api/skill_normalizer.ts` | 184 | 旧临床创作、产品矩阵、旧试运行或其独用 API/展示依赖；现行入口及路由登记同步保留。 |
| `frontend/src/lib/ppi-rule-dimensions.test.ts` | 28 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `frontend/src/lib/ppi-rule-dimensions.ts` | 54 | 旧临床创作、产品矩阵、旧试运行或其独用 API/展示依赖；现行入口及路由登记同步保留。 |
| `frontend/src/lib/skill-assets.test.ts` | 150 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |
| `frontend/src/lib/skill-assets.ts` | 227 | 旧临床创作、产品矩阵、旧试运行或其独用 API/展示依赖；现行入口及路由登记同步保留。 |
| `frontend/tests/e2e/medical-method-creator-ux-closeout.spec.ts` | 1169 | 测试对象为已退场的页面、方法包、旧执行器或接口；混合测试仅删对应分支，保留当前检查。 |

## 尚未闭合与约束执行记录

- **完整启动/真实数据库：未验证。** 当前只证明 import 与 ASGI 配置加载；完整 lifespan、PostgreSQL schema/持久化、取消/继续、发布事务及部署内容恢复，由 Claude 在允许数据库访问的本机合并验收执行。
- **执行沙箱实机：未验证。** 未构建镜像、未启动 Docker/nsjail 执行真实用户代码，也未调用真实模型/供应商。上面的专用单测全部通过，不能代替这一层。
- **全量测试：未全绿。** 除受影响集合的受限依赖记录外，全量过程中的其他失败还没有逐项完成真实环境归因/复跑；不能把旧报告结论或中间全量结果当最终验收。
- **敏感源码输出约束曾违反。** 早期文档测试失败时，assertIn 把 config.py 全文带入断言输出，包含本应禁止打印的配置源码行。随后改为只显示测试名/异常类别/摘要，后续输出不再带完整断言操作数；没有读取 .env/secrets 内容。已发生的输出无法追溯撤销，故不声明全部硬约束均达成。
- **存储/历史数据：未清理。** 没有查询或删除业务库旧技能、旧产物、storage 目录实体；旧数据库遗留表也未在运行库执行 DROP。禁用旧代码/播种不等于这些数据已物理删除。
- Now：本报告内代码整合与重点离线证明完成。Later：上述真实环境验收、未闭合全量回归和用户已安排的 Claude 数据/文档收尾。Not needed：旧产物兼容 shim、旧 runner 恢复、业务专属替代分支、扩大模型策略或引入新服务。

BLOCKED
