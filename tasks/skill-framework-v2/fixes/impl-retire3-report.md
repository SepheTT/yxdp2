# 第三批退场实施报告

日期：2026-10-16。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-retire3`；分支：`chore/retire-legacy-batch3`。

结论：本批代码清理与规定范围的非数据库验证完成，可提交后续审查。数据库删表、真实应用启动、执行沙箱实机和部署未执行；本结论不替代这些验收。

## 目标与边界

- 完成条件：指定孤立模块及其新增孤立依赖清零；旧方法包按现行消费路径处理；无读写旧表退出建表/启动 DDL 并提供部署 SQL；零引用前端类型/常量清理；旧 NL 草稿与文档残余清理；现行保留路径的离线回归通过。
- 因果链：前两批删除旧图/审核/临床创建入口 → 本轮模块只剩专属测试或无调用 → 其私有依赖再失去消费者。按生产导入、动态字符串、实际 SQL 与外键分别核对，未按目录名称推定退场。
- 依据：`impl-retire2-integrate-report.md` 开头、退场清单“用户决定/保留清单”、`impl-retire2b-report.md` 文档建议；已读两份优先开发文档和技能创建协议。未创建、迁移、评估或接线技能实例；数据库库存查询 N/A（本轮禁止访问）。
- 只改本工作区，未执行 Git 写操作、数据库/网络请求、部署或服务启停。未开放受保护配置文件/目录；源码展示过滤敏感行，失败结果仅记录用例名、异常类型及位置，不输出断言完整操作数。
- 原有 `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` 修改未写入或覆盖，以下统计不归入本任务。`CLAUDE.md`、`AGENTS.md` 不改。

## 后端模块与孤立依赖闭包

删除 18 个指定模块；`alerting` 的两个现行共享定义移到 restriction 后删除；另删除 4 个由本轮产生的孤立模块，共 23 个 Python 生产文件。最终生产扫描：已删 owner 的导入和模块字符串均为 0；从已删模块原始依赖反查当前消费者，新增孤立候选为 0。

| 新孤立模块 | 失去的最后生产调用方 |
| --- | --- |
| `services/chart_document_subtype_classifier.py` | `chart_asset_populator` |
| `services/review_evidence_preview_service.py` | `case_processing_inspector_service`、`finding_evidence_anchor_service` |
| `skills_runtime/rule_engine.py` | `tools/run_rule.py` |
| `chart_parser/subtype_router.py` | `shadow_evaluator`、`chart_document_subtype_classifier` |

第二轮后没有继续产生孤立依赖。没有把其他原本无调用的入口/模块当作本轮新增孤立项扩大删除。逐文件证据见末尾清单。

## 方法包与现行保留依赖

| 包/路径 | 处理与证据 |
| --- | --- |
| `chart_qc_0514_v1` | 整包 24 文件删除；生产无方法包读取路径，仅余目录冻结登记、退役发布/构建脚本或专属测试。 |
| `chart_qc_0516_v1` | 整包 26 文件删除；生产无方法包读取路径，仅余目录冻结登记、退役发布/构建脚本或专属测试。 |
| `chart_qc_0519_v1` | 整包 29 文件删除；生产无方法包读取路径，仅余目录冻结登记、退役发布/构建脚本或专属测试。 |
| `chart_qc_0603_v1` | 整包 26 文件删除；生产无方法包读取路径，仅余目录冻结登记、退役发布/构建脚本或专属测试。 |
| `medication_order_safety_v0` | 整包 23 文件删除；生产无方法包读取路径，仅余目录冻结登记、退役发布/构建脚本或专属测试。 |
| `ppi_table_batch_v1` | 删除包壳、compiled、source 中旧执行契约等 23 文件；保留 source/clinical_dictionaries 的 14 份 JSON，原路径和内容无 diff。现行 knowledge_item_source_adapters.discover_source_candidates 仍读取它；处方检查器/知识项测试仍用这些字典。 |

- 现行包读取核对：`knowledge_item_source_adapters.py` 是生产中 `method_packages` 的唯一读取 owner。`material_blocks`、内容发布 `general_skill / general_workflow_v2`、病历中心没有读取已删包；旧 `product_registry_v1` 已不在当前工作树，未恢复它。
- 字典路径保留的是现行资料消费依赖，不保留旧方法包的 manifest/compiled/runtime/发布能力；六个 `repo_packages` key 均登记到编译脚本 `REMOVED_CODE_KEYS`。
- 当前默认助手、Source QA、通用工具运行、表单/工作流卡片、工作流 v2、检查器、病历中心、内容发布的入口未删除。执行沙箱 owner、worker、Dockerfiles、`infra/skill-runtime` 无代码 diff。

## 旧表与部署执行

SQL：`scripts/migrations/retire_legacy_batch3.sql`。没有访问任何数据库；这里只提供经过源码依赖与 metadata 检查的部署脚本。

| 表 | 无现行读写的证据/处理 |
| --- | --- |
| `case_structured_facts` | 唯一事实快照生产 owner 已删；移除 Table、建表/索引 DDL 和 reset 旧表登记。 |
| `case_medical_record_maps` | 唯一 0603 map 生产 owner 已删；移除 Table、建表/索引 DDL。 |
| `nl_authoring_mapping_gaps` | NL 草稿流水线已在第二批退场，无生产 SQL；移除 Table/DDL 和旧视图。 |
| `catalog_load_events` | 当前 loader 不写该表，生产无 SQL 调用；移除 Table/DDL。 |
| `method_dryrun_runs` | 旧试运行 owner 已删，生产无 SQL；移除 Table 及清理脚本中的旧 SQL。 |
| `chart_qc_consistency_gate_runs` | 旧一致性 owner 已删，生产无 SQL；移除 Table 及清理脚本旧 SQL。 |
| `chart_qc_finding_cache` | 旧缓存服务已删，生产无 SQL；移除 Table、ALTER/索引 DDL。 |
| `sandbox_runs` | 第二批已移除 Table/启动 DDL，本轮补入部署 DROP；删除仍查询此表的旧 NL smoke 脚本。 |

视图先删：`v_nl_authoring_evidence_link_monitor`、`v_nl_authoring_mapping_gaps`、`v_nl_authoring_quality`。已同时移除 CREATE VIEW 与启动 view hash 登记。随后删除上表 8 张旧表；它们互相没有保留外键，均先于所引用的现行父表处理（父表不删）。SQL 使用事务、5 秒锁等待上限及 `IF EXISTS`，不使用 `CASCADE`；未知环境依赖会使事务失败，不能默默连带删除。

仍保留的旧名表，按当前依赖保留：

| 保留表 | 当前依赖点 |
| --- | --- |
| `review_runs` | `skill_runtime/orchestrator.py` 读写；`mcp/acl.py`、`document_retrieval_gateway.py`、`external/worker.py` 和 audit_service 查询。 |
| `qc_run` | `skill_runtime/orchestrator.py` 读写；runtime_diagnostic_service、qc_report 查询；review_artifact 外键依赖。 |
| `qc_projection_manifest` / `qc_finding` / `qc_evidence` / `qc_finding_targets` | qc_report/projection.py、compiler.py 仍有 SQL；不能以旧质控命名直接删表。 |
| `review_run_events` | runtime_diagnostic_service 的现行查询。 |
| `findings` | audit_service.py、qc_report/compiler.py 仍有 SELECT；这是数据库表依赖，和当前结果 JSON 的 findings 字段分别核对。 |
| `evidence_links` | skill_runtime/artifacts.py 查询/插入；artifact_block_evidence 外键依赖。 |
| `review_cases` / `chart_section` / `qc_rule` | 当前 review_case_files/review_runs/case_document_sections、qc_* / evidence_links 的保留外键依赖；即使没有独立业务 SELECT 也不能单独 DROP。 |
| `nl_authoring_events` / `nl_authoring_alerts` | restriction.py 现行发布限制仍读写；patient_record_publish_service 仍写事件。 |

部署执行方式：确认备份后，停止旧版本应用及相关 worker；交付本批代码后、启动新版本前，在既定应用数据库/目标 schema 的运维连接环境中执行：

```sh
psql -X -v ON_ERROR_STOP=1 -f scripts/migrations/retire_legacy_batch3.sql
```

本轮未执行此命令。部署后需另外验证 DROP 结果、当前入口及真实业务运行；若失败，先核查依赖，不加 CASCADE。SQLAlchemy metadata 的 161 张剩余表已在离线模式完成外键解析，无悬空引用；启动源码不再出现上述退场表/视图名。

## NL Author 与前端

- `restriction.py` 就地拥有 `AlertNotifier` 和 `is_non_accept_action`；动作集合与原 predicate 一致，限制判定、处置、审计和通知行为未改。删除 alerting 及其回滚集成测试。
- `skill_normalizer/pipeline`、preview_draft / publish_draft 在本轮开始时已无生产实现/调用，不恢复兼容层；删除仍导入它们的旧集成测试。capability_library_service 中同名发布事件文字不是旧 pipeline 调用，保留。publish_gate / publish_readiness / restriction 仍保留。
- 前端逐个核对导出声明与全 src/tests 的引用，再反复清除新增孤立类型。删除 22 个零引用导出，最终 TypeScript AST 再扫剩余零引用类型/常量为 0。

| 文件 | 删除导出 |
| --- | --- |
| `frontend/src/lib/api.ts` | `ReviewDetail`, `CaseSkillRunsResponse`, `RetryCaseSkillRunResult`, `CreateSkillFromChatDraftPayload`, `CreateSkillFromDecisionTreeTemplatePayload`, `CreateSkillFromWeightedScoringTemplatePayload`, `CreateSkillFromBlueprintResult`, `ReviewKbEvidenceChunkPreview`, `CreateReviewResult`, `SkillProductSupportStatus`, `STUDIO_AI_CREATE_API`, `FindingItem`, `DoctorReport`, `CaseSkillRun`, `CaseReviewArtifact`, `CreateSkillFromBlueprintPayload`, `PlatformDocumentOutput`, `DoctorReportItem`, `CaseSkillRunStatus`, `CaseSkillRunExecutionPath` |
| `frontend/src/lib/capability-library-presenter.ts` | `PRESENTATION_OPTIONS` |
| `frontend/src/lib/rich-artifacts.ts` | `RichChartKind` |

## 测试裁剪与文档

混合测试只去掉已删模块的 import/用例；若第二批后剩下的用例也全部属于本轮退场模块，则整份删除，未保留空测试壳。专属套件逐文件列于附录。保留 `test_ppi_ddi_compatibility_distillation` 全部 3 例；其 guardrails 文字不导入已删模块。

| 修改测试 | 删除内容 |
| --- | --- |
| `backend/tests/integration/test_figure_text_consumer_boundaries.py` | 仅删除已退场 owner 的 allowlist/精确浏览登记；全部断言和其余 owner 继续核对。 |
| `backend/tests/unit/test_artifact_first_v0.py` | `test_audit_payload_tolerates_llm_event_without_model_version` |
| `backend/tests/unit/test_document_retrieval_boundary.py` | 仅删除已退场 owner 的 allowlist/精确浏览登记；全部断言和其余 owner 继续核对。 |
| `backend/tests/unit/test_llm_integration.py` | `test_audit_payload_uses_llm_prompt_hashes` |
| `backend/tests/unit/test_middle_retest_defects.py` | 仅删除已无用的旧模块 import；现行用例保留。 |
| `backend/tests/unit/test_phase_b_guardrails_and_contextual.py` | `test_dangerous_language_low_confidence_triggers_insufficient`, `test_guardrails_downgrades_to_insufficient_not_to_verify`, `test_original_high_risk_low_confidence_still_works` |
| `backend/tests/unit/test_worker_kb_drain.py` | `test_list_missing_cancelled_broadcast_excludes_acked_runs` |

docs 下没有 archive 惯例，因此删除 20 份只描述旧架构的文档；混合文档仅更新旧图、固定 PPI 试点、旧临床交接/发布要求及相应链接。保留执行沙箱的权限、文件、网络与隔离说明。`CLAUDE.md` / `AGENTS.md` 不变；它们中的历史命令引用不在本轮修改范围。

## 实际验证结果

Python 测试在 dotenv 关闭、受保护文件审计拦截、真实 PostgreSQL/SQLite/网络连接拦截的进程中执行。仅选取不访问数据库的部分；所有能力目录治理用例完整执行。测试不打印完整断言操作数或配置源码。前端以文件访问保护预加载运行，屏蔽受保护路径；Node 消费者测试复用本机已有依赖到本工作区的 ignored node_modules 链接，无新安装/依赖版本修改。

| 验证 | 实际结果 |
| --- | --- |
| 最终后端非数据库集合 | 21 模块、301 用例，0 failures / 0 errors；下表逐项列数，未把早期重跑累加。 |
| 能力目录策略 | `python3 scripts/build_runtime_capability_catalog_policy.py --check` 通过。 |
| 应用/worker 入口 | test_retire2_integrate 的现有入口导入用例通过；不是 lifespan 启动或真实运行。 |
| 前端测试 | 12 份脚本全部 exit=0，其中 7 份 DOM；通过 node --import tsx 运行。 |
| TypeScript | `tsc --noEmit --incremental false` 通过。 |
| 生产构建 | `npm run build` 通过，完成静态生成、优化、build traces 与路由表；环境文件读取被屏蔽。 |
| 静态检查 | 变更 Python AST、git diff --check、schema 外键解析、孤立闭包复扫通过。 |
| 冻结/保留约束 | 目录治理测试原文件无 diff；冻结 CSV SHA256 保持 `ebb3e2357bc1a50602d12bc95c84d363db25bd25c1122c2cd160bdf32cc5c6d8`；沙箱生产 owners/infra 无 diff。 |

| 后端模块 | 最终实际执行/通过 |
| --- | ---: |
| `test_retire2_integrate` | 5 |
| `test_runtime_capability_catalog` | 13 |
| `test_runtime_capability_catalog_acceptance` | 9 |
| `test_retire2_fix2_restore` | 10 |
| `test_retire2_check_items_restore` | 5 |
| `test_artifact_first_v0` | 126 |
| `test_document_retrieval_boundary` | 6 |
| `test_llm_integration` | 2 |
| `test_middle_retest_defects` | 14 |
| `test_phase_b_guardrails_and_contextual` | 2 |
| `test_ppi_ddi_compatibility_distillation` | 3 |
| `test_worker_kb_drain` | 8 |
| `test_knowledge_item_source_adapters` | 13 |
| `test_sandbox_adapter` | 26 |
| `test_sandbox_dispatch_context` | 3 |
| `test_sandbox_resource_janitor` | 8 |
| `test_llm_client_determinism` | 12 |
| `test_skill_authoring_docs` | 24 |
| `test_retire2a_deletion` | 6 |
| `test_retire2a_release` | 3 |
| `test_qc_run_overlay_schema` | 3 |

前端实际运行：

```text
src/lib/rich-artifacts.test.ts
src/lib/capability-library-presenter.test.ts
src/lib/authoring-form-api.test.ts
src/lib/authoring-form-analysis-api.test.ts
src/lib/external-facade.test.ts
src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx
src/components/capabilities/CapabilityLibraryPage.delete.dom.test.tsx
src/components/skill-run/SkillRunsBoardPage.permissions.dom.test.tsx
src/components/skill-run/SkillRunDetailPage.summary.dom.test.tsx
src/components/skill-run/CheckItemsReport.dom.test.tsx
src/components/skills/SkillDetailPage.dom.test.tsx
src/components/skill-run/PatientRecordReport.items.dom.test.tsx
```

未能在限制内验证（均未删测试或冒充成功）：

- 最终集合排除 12 个数据库用例：2 个 middle-retest PG、2 个 source-adapter SQLite、1 个 qc_run PostgreSQL、6 个 foreign-key SQLite、1 个 rollback SQLite。初次扩大运行观察到数据库保护拦截；最终明确按“不连数据库的部分”选取。
  - `tests.unit.test_middle_retest_defects.QualifiedRouteSeedPGTests.test_latest_failed_incomplete_disabled_are_skipped_and_route_preserved`
  - `tests.unit.test_middle_retest_defects.QualifiedRouteSeedPGTests.test_stale_configuration_or_no_passed_latest_record_falls_back`
  - `tests.unit.test_knowledge_item_source_adapters.KnowledgeItemSourceAdapterTests.test_source_audit_reports_raw_counts_not_canonical_counts`
  - `tests.unit.test_knowledge_item_source_adapters.KnowledgeItemSourceAdapterTests.test_sqlite_schema_uses_readonly_connection`
  - `tests.unit.test_retire2a_deletion.ForeignKeyDeletionTests.test_composite_fk_transitive_children_and_other_skill_are_preserved`
  - `tests.unit.test_retire2a_deletion.ForeignKeyDeletionTests.test_composite_self_reference_only_nulls_nullable_parent_column`
  - `tests.unit.test_retire2a_deletion.ForeignKeyDeletionTests.test_identifier_quoting`
  - `tests.unit.test_retire2a_deletion.ForeignKeyDeletionTests.test_nonnullable_cross_skill_reference_fails_without_deleting_it`
  - `tests.unit.test_retire2a_deletion.ForeignKeyDeletionTests.test_nullable_cross_skill_reference_is_preserved_and_blocks_deletion`
  - `tests.unit.test_retire2a_deletion.ForeignKeyDeletionTests.test_self_reference_detaches_other_skill_and_other_run`
  - `tests.unit.test_retire2a_release.ExactRollbackTests.test_repeated_version_labels_roll_back_to_selected_id_and_preserve_other_skill`
  - `tests.unit.test_qc_run_overlay_schema.TestQcRunOverlaySchema.test_qc_run_type_check_rejects_invalid_literal_in_postgres`
- `test_knowledge_item_import_service`、`test_knowledge_item_review_service`、`test_skill_normalizer_restriction` 在 setUpClass 被数据库保护拦截，未执行套件用例。
- DROP SQL 的实库外键/视图依赖、锁竞争、权限、数据备份/恢复与部署后验证未执行；离线 metadata 只能证明源码定义没有悬空外键。
- 未启动数据库/服务、未调用真实模型，未做真实病历、浏览器端到端或执行沙箱容器烟测。
- 早期遇到旧登记/半个 allowlist 条目已修复并复跑；测试环境的日志屏蔽导致 assertLogs 失败、Python 根路径遗漏导致测试导入失败、Node 缺 ajv 均通过修正临时测试环境解决，没有修改产品逻辑来绕过断言。

## Now / Later / Not needed

- Now：本轮代码、SQL 交付与离线验收已完成，停止继续扩展清理。
- Later：在允许数据库访问和部署操作的独立授权阶段执行 SQL 与真实验收。
- Not needed：保留旧包运行能力、伪造历史兼容层、调整全局模型/供应商策略、扩展平台协议或大规模 benchmark。

## 逐文件删除清单与依据

以下 240 个 tracked 删除文件逐项登记（151 个包内文件按相同包消费证据分组标记）。没有将原有退场清单修改计入。

证据标记：M=最终生产导入/模块字符串为零；O=本轮最后调用方删除产生的孤立依赖；T=仅测试已删模块/旧包或旧草稿流水线，现行用例不存在；P=方法包无当前执行读取，现行字典另保留；S=只构建/发布/诊断已删模块、方法包或旧沙箱表；D=整份仅描述退场架构，docs 无 archive 惯例。

| 删除文件 | 依据 |
| --- | --- |
| `backend/app/chart_parser/subtype_router.py` | O |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/SKILL.md` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/checksums.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/compiled/authoring_bundle.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/compiled/compiled_dsl.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/compiled/launch_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/compiled/runtime_bundle.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/dependencies/capabilities.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/dependencies/kb_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/dependencies/package_dependency_report.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/dependencies/runtime_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/examples/chart_qc_0514_sample_001.input.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/expected_outputs/chart_qc_0514_sample_001.expected.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/signoff/clinical_signoff.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/skill.pkg.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/authoring_meta.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/facts_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/input_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/known_limits.md` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/parser_preset.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/reasoning_schema.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/report_template.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/rule_pack.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/section_schema.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0514_v1/source/skill_config.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/SKILL.md` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/checksums.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/compiled/authoring_bundle.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/compiled/compiled_dsl.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/compiled/formal_rules.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/compiled/launch_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/compiled/runtime_bundle.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/dependencies/capabilities.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/dependencies/kb_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/dependencies/package_dependency_report.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/dependencies/runtime_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/examples/chart_qc_0516_sample_001.input.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/expected_outputs/chart_qc_0516_sample_001.expected.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/signoff/clinical_signoff.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/skill.pkg.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/authoring_meta.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/facts_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/formal_rules.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/input_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/known_limits.md` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/parser_preset.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/reasoning_schema.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/report_template.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/rule_pack.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/section_schema.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0516_v1/source/skill_config.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/SKILL.md` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/checksums.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/compiled/authoring_bundle.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/compiled/compiled_dsl.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/compiled/formal_rules.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/compiled/launch_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/compiled/runtime_bundle.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/dependencies/capabilities.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/dependencies/kb_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/dependencies/package_dependency_report.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/dependencies/runtime_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/examples/chart_qc_0519_sample_001.input.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/expected_outputs/chart_qc_0519_sample_001.expected.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/signoff/clinical_signoff.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/skill.pkg.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/authoring_meta.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/check_field_mapping_audit.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/facts_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/formal_rules.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/input_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/known_limits.md` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/output_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/parser_preset.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/reasoning_schema.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/report_template.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/rule_pack.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/rules_0519.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/section_schema.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0519_v1/source/skill_config.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/SKILL.md` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/checksums.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/compiled/authoring_bundle.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/compiled/compiled_dsl.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/compiled/launch_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/compiled/runtime_bundle.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/dependencies/capabilities.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/dependencies/kb_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/dependencies/package_dependency_report.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/dependencies/runtime_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/examples/chart_qc_0603_sample_001.input.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/expected_outputs/chart_qc_0603_sample_001.expected.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/signoff/clinical_signoff.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/skill.pkg.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/authoring_meta.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/facts_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/input_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/known_limits.md` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/output_contract.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/parser_preset.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/reasoning_schema.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/report_template.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/rule_pack.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/rules_0603.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/section_schema.json` | P |
| `backend/app/chart_platform/method_packages/chart_qc_0603_v1/source/skill_config.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/SKILL.md` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/checksums.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/compiled/authoring_bundle.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/compiled/compiled_dsl.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/compiled/launch_contract.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/compiled/runtime_bundle.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/dependencies/capabilities.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/dependencies/kb_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/dependencies/package_dependency_report.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/dependencies/runtime_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/examples/medication_order_safety_sample_001.input.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/expected_outputs/medication_order_safety_sample_001.expected.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/signoff/clinical_signoff.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/skill.pkg.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/source/authoring_meta.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/source/facts_contract.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/source/input_contract.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/source/known_limits.md` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/source/parser_preset.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/source/reasoning_schema.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/source/report_template.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/source/rule_pack.json` | P |
| `backend/app/chart_platform/method_packages/medication_order_safety_v0/source/skill_config.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/SKILL.md` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/checksums.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/compiled/authoring_bundle.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/compiled/compiled_dsl.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/compiled/launch_contract.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/compiled/runtime_bundle.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/dependencies/capabilities.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/dependencies/kb_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/dependencies/package_dependency_report.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/dependencies/runtime_dependencies.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/examples/ppi_table_batch_sample_001.input.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/expected_outputs/ppi_table_batch_sample_001.expected.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/signoff/clinical_signoff.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/skill.pkg.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/authoring_meta.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/facts_contract.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/input_contract.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/known_limits.md` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/parser_preset.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/reasoning_schema.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/report_template.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/rule_pack.json` | P |
| `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/skill_config.json` | P |
| `backend/app/llm/guardrails.py` | M |
| `backend/app/qc_rules/shadow_evaluator.py` | M |
| `backend/app/qc_runtime/run_manifest.py` | M |
| `backend/app/services/case_processing_inspector_service.py` | M |
| `backend/app/services/case_runner_resource_service.py` | M |
| `backend/app/services/case_structured_facts_service.py` | M |
| `backend/app/services/chart_asset_populator.py` | M |
| `backend/app/services/chart_document_subtype_classifier.py` | O |
| `backend/app/services/chart_draft_service.py` | M |
| `backend/app/services/chart_qc_0519_deterministic.py` | M |
| `backend/app/services/chart_qc_0603_medical_record_map_service.py` | M |
| `backend/app/services/checkpoint_import_service.py` | M |
| `backend/app/services/facts_contract_validator.py` | M |
| `backend/app/services/finding_evidence_anchor_service.py` | M |
| `backend/app/services/knowledge_asset_v3a0.py` | M |
| `backend/app/services/review_evidence_preview_service.py` | O |
| `backend/app/services/review_run_event_service.py` | M |
| `backend/app/services/skill_normalizer/alerting.py` | M |
| `backend/app/skill_runtime/load_findings.py` | M |
| `backend/app/skills_runtime/rule_engine.py` | O |
| `backend/app/tools/run_rule.py` | M |
| `backend/app/tools/write_audit.py` | M |
| `backend/tests/integration/test_alert_resolve_to_rollback.py` | T |
| `backend/tests/integration/test_case_processing_inspector_service.py` | T |
| `backend/tests/integration/test_nl_authored_skill_publish.py` | T |
| `backend/tests/integration/test_normalizer_to_compile_pipeline.py` | T |
| `backend/tests/integration/test_v_nl_authoring_evidence_link_monitor.py` | T |
| `backend/tests/unit/test_build_extension_facts.py` | T |
| `backend/tests/unit/test_case_processing_inspector_service.py` | T |
| `backend/tests/unit/test_case_runner_resource_service.py` | T |
| `backend/tests/unit/test_chart_asset_populator.py` | T |
| `backend/tests/unit/test_chart_document_subtype_classifier.py` | T |
| `backend/tests/unit/test_chart_qc_0519_deterministic.py` | T |
| `backend/tests/unit/test_chart_qc_0603_llm_first.py` | T |
| `backend/tests/unit/test_chart_qc_flow_validation_script.py` | T |
| `backend/tests/unit/test_chart_subtype_router.py` | T |
| `backend/tests/unit/test_checkpoint_import.py` | T |
| `backend/tests/unit/test_extract_clinical_facts_v1.py` | T |
| `backend/tests/unit/test_extract_patient_facts_schema.py` | T |
| `backend/tests/unit/test_facts_contract_validator.py` | T |
| `backend/tests/unit/test_finding_evidence_anchor_service.py` | T |
| `backend/tests/unit/test_knowledge_asset_v3a0_ddi_projection.py` | T |
| `backend/tests/unit/test_knowledge_asset_v3a0_routing.py` | T |
| `backend/tests/unit/test_knowledge_asset_v3a0_schema.py` | T |
| `backend/tests/unit/test_knowledge_asset_v3a0_source_rag.py` | T |
| `backend/tests/unit/test_qc_catalog_shadow_evaluator.py` | T |
| `backend/tests/unit/test_qc_catalog_shadow_verifier_output.py` | T |
| `backend/tests/unit/test_qc_run_manifest.py` | T |
| `backend/tests/unit/test_reasoning_unit_workbench_fixes.py` | T |
| `backend/tests/unit/test_review_evidence_preview_service.py` | T |
| `backend/tests/unit/test_review_evidence_preview_service_db.py` | T |
| `backend/tests/unit/test_review_type_coverage.py` | T |
| `backend/tests/unit/test_skill_runtime_load_findings.py` | T |
| `docs/BASELINE.md` | D |
| `docs/HANDOFF.md` | D |
| `docs/LANGGRAPH_APPENDIX_TYPEDDICT_AND_ROUTER.md` | D |
| `docs/LANGGRAPH_NODE_SPEC.md` | D |
| `docs/LLM_INTEGRATION_SPEC.md` | D |
| `docs/PHASE1_PHASE2_MASTER_PLAN.md` | D |
| `docs/PROJECT_STRUCTURE.md` | D |
| `docs/PROJECT_STRUCTURE_MVP_MIN.md` | D |
| `docs/bigbrainv1.md` | D |
| `docs/bingliv1_skill.md` | D |
| `docs/brain1.md` | D |
| `docs/chart-qc-0603-medical-record-map-splitting-handoff-2026-06-03.md` | D |
| `docs/chart-qc-0603-plan-review-response-2026-06-03.md` | D |
| `docs/chart-qc-0603-skill-discussion-handoff-2026-06-03.md` | D |
| `docs/chart-qc-0603-v2-strict-review-response-2026-06-03.md` | D |
| `docs/chart-qc-0603-v3-strict-review-response-2026-06-03.md` | D |
| `docs/chart-qc-0603-v4-strict-review-response-2026-06-03.md` | D |
| `docs/chart-qc-0603-v5-strict-review-response-2026-06-03.md` | D |
| `docs/chart-qc-0603-v6-strict-review-response-2026-06-03.md` | D |
| `docs/implementation_plan_patched.md` | D |
| `"docs/\346\212\225\346\240\207\345\217\202\346\225\260\345\217\212\346\216\247\346\240\207\351\241\271-Skills\350\203\275\345\212\233.md"` | D |
| `"docs/\350\256\276\350\256\241\346\226\271\346\241\210_\351\203\250\351\227\250\346\235\203\351\231\220\344\270\216\347\237\245\350\257\206\345\272\223\351\232\224\347\246\273\346\224\271\351\200\240.md"` | D |
| `scripts/apply_chart_qc_0516_deterministic_formal_qc.py` | S |
| `scripts/build_chart_qc_0519_package.py` | S |
| `scripts/build_chart_qc_0603_package.py` | S |
| `scripts/chart_qc_flow_validation.py` | S |
| `scripts/compile_chart_qc_0516_formal_rules.py` | S |
| `scripts/export_chart_qc_0516_package.py` | S |
| `scripts/gate0_nl_authoring_smoke.py` | S |
| `scripts/knowledge_asset_v3a0_pilot.py` | S |
| `scripts/measure_pharmacy_l1_v0_proxy.py` | S |
| `scripts/publish_chart_qc_0516_skill.py` | S |
| `scripts/publish_chart_qc_0519_skill.py` | S |
| `scripts/publish_chart_qc_0603_skill.py` | S |
| `scripts/replay_qc_run.py` | S |

READY
