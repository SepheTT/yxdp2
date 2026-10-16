# 第二批 a 实施报告

日期：2026-10-16。工作区：`yxdp2-wt-retire2a`，分支：`chore/retire-legacy-batch2a`。

## 完成口径与边界

目标：停掉旧技能播种和旧编辑/展示入口，将发布设置并入能力详情，修复两种删除不完整的问题。通过条件：现行表单、专业模式、工作流 v2、检查器、病历与资料功能的依赖保留；相关离线测试、类型检查与构建通过。

未做 Git 写操作、提交、部署、数据库清理或真实模型调用。未读取敏感配置、`secrets/`、业务 `storage/`、Downloads；构建使用预加载文件系统拦截器，在读取前屏蔽配置和禁止路径。后端验证使用禁止网络和数据库连接、跳过环境配置加载的离线运行器。原有修改 `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` 保留，本任务未修改它；以下统计不包含它。

本任务开始时仅上述清单文件有修改。2b 的旧图管线、`review_service`、`reviews`、PPI 执行代码、工作流 v2 引擎及检查器目录均无本任务 diff。没有访问或调整被禁用的模型与供应商设置。

## 逐项实施与现场复核

| 项目 | 实施结果 | 复核依据 |
|---|---|---|
| 1. 启动播种 | 删除 `DEFAULT_SKILLS`、`SAMPLE_SKILLS`、5 个演示定义、PPI Single Agentic 安装器、种子资料/规则/目录表安装器，以及模板目录读取。`ensure_seed_data` 仅保留初始管理员与网关身份初始化。种子策略不再保护任何持久化技能。 | 修改前搜索安装器、常量及测试引用；修改后这些标识在 `bootstrap.py`/`seed_skill_policy.py` 为零。新启动测试和原管理员初始化测试通过。默认助手合成元数据未改。 |
| 2. 旧编辑器/页面 | 删除 prompt、chart、nl-author、type-registry、capability-catalog 页面，v1 两种编辑器主体与仅由其使用的面板/钩子；删除 chart_studio 接口和 schema。流页面只打开实际选中版本的 v2 编辑器；旧格式明确提示从创建页重建。 | 全仓前端导入复核后删除；路由登记同步移除。55 个实际页面与登记一致，类型检查与构建通过。 |
| 2. 派发/写入 | `capability_library_service` 和创建结果链接统一使用表单、v2 或专业模式。删除 `workflow_legacy` 派发及 `skill_service` 的 v1 新建、校验、发布分支；删除专业模式中原本不可达的旧创建发布实现。 | 编辑器角色矩阵、精确版本、旧格式阻断测试通过。`workflow_legacy`、prompt/chart 链接不再存在于现行前端及派发代码。 |
| 3. 发布中心 | 能力详情增加“发布设置”：管理员设置“对话自动选用”；拥有者/管理员选择此前发布版本后确认回滚，可填原因。删除 releases 页面、侧栏、能力库菜单、首页入口、登记项。 | DOM 验证开关、回滚、只读/查看者限制；重复版本名按 ID 回滚。后端 SQLite 实际执行验证其他技能的发布版本不变。 |
| 3. 版本对比 | 能力详情原来使用 chart_studio 的对比接口，迁至 `GET /skills/{skill_id}/snapshots/diff`，继续复用快照服务；先检查拥有者/管理员权限。 | 新权限测试验证非拥有者 403，且不会读取快照；拥有者传入精确技能及两个版本。 |
| 4. 旧逐项报告 | 停掉表单和专业创建端的 `check_items/v1` 声明产出。检查器关闭时表格能力使用普通文字结果；移除旧创作 schema、声明校验分支、前端 CheckItemsReport 和各报告入口的旧格式派发。病历输出统一归入现行病历报告。 | 检查器关闭的表单测试通过；旧声明被创建 schema 拒绝；前端生产文件不再出现 `check_items/v1` 或 CheckItemsReport。共享依赖保留范围见下节。 |
| 5. 病历台账 | 去掉 Legacy 命名；问题在前，展开问题、需人工、部分检查和没查成条目；正常/不适用只计数，缺失条目仍明确提示。 | 台账 DOM 验证正常/范围外名称不展开、计数可见、问题/人工/没查成可见；类别确认与报告说明回归通过。 |
| 6. API 清理 | 移除 90 个旧函数导出名称（其中 `chartStudioDiffSnapshots` 迁名为通用对比函数，其他为删除），另移除 40 个无依赖类型与 2 个常量。 | 使用 TypeScript AST 逐个统计声明、生产调用、测试调用和 api.ts 内部引用；删除仅剩旧编辑器测试的断言。最终复核无“仅声明、生产零调用”的函数候选。2b 页面仍在引用的导出未删。完整符号清单附后。 |
| 7. run-stream | 删除 `POST /skills/{id}/run-stream`、请求模型及独用导入，保留 run-config 接口。 | 前端、agent-runtime、scripts、docs 无现行 HTTP 调用方；新路由测试验证旧接口不存在、run-config-v2 仍在。共享服务的真实调用见下节。 |
| 8. 文件删除 | 所有来源渠道都删除资料及检索索引；先沿用原有绑定阻断，再调用 `_delete_remote_doc_indexes`，从规范文档或资料投影沿外键清除依赖，最后标记文件删除。 | 四种来源渠道、绑定先阻断、远端调用及规范文档清理测试通过。复合外键的实际 SQL 执行覆盖递归依赖。没有查询业务库，也未执行真实远端删除。 |
| 9. 技能删除 | `delete_skill` 使用 pg_constraint 描述的外键逐级删除，支持复合外键。自引用只清空可空列；复合自引用保留所有权列。发现其他技能拥有的依赖就阻断，不删除其记录。强制删除入口不再提前手工删 qc_run，也不再先截断导入包依赖；发布审计纳入清理。会话仍先解除固定。 | SQLite 外键实际生效，验证多层/复合、自引用、其他技能保留、跨技能引用阻断；强制入口委派测试通过。动态数据表共享则阻断，DROP 失败传播，不能吞错后返回成功。 |
| 10. 旧评测表 | 五张定义和建表迁移在第一批已删，本批确认不会重建，并补独立部署 SQL。 | 当前 `database_pg.py` 无 skill_eval 表定义/建表语句；原退场 schema 测试通过。`scripts/migrations/retire_skill_eval_tables.sql` 为未执行的事务性 DROP，刻意不用 CASCADE。 |

## 保留未删项及理由

- **检查器共用模块**：`check_items_contract.py` 的 `CODES/LABELS` 被 `check_runner/model.py:5` 使用；`table_item_verdict` 被 `check_runner/ledger.py:4` 使用；`table_host_input` 被 `check_runner/__init__.py:180` 使用。`per_check_packet_contract` 的字段模型被 `material_blocks/templates.py:114` 使用。不能整份删除这些模块而不改检查器/当前材料与工具执行路径。本批不拆这些共享模块，不改检查器、模型工具执行、v2 引擎内的相关消费分支；这不是继续保留旧展示入口。旧声明仅作为测试夹具放在 tests/support，生产创建已拒绝旧格式。
- **共享执行服务**：`stream_skill_run` 仍由 `skill_test.py:603,638` 和 `skill_run_router_service.py:59,854` 调用，服务函数及共享测试必须保留；删除的是无调用方的旧 HTTP 入口。
- **工作流候选展示**：`GeneralWorkflowCanvas` 和 `general-workflow-definition` 仍被专业模式的 `AuthoringCandidateView.tsx:30,31,497` 使用。保留这两个展示依赖，v1 编辑器主体及新建/派发已删。v1 升级/运行辅助中被现行模块引用的代码未扩展清理；v2 引擎未改。
- **导入页**：`/skill-studio/import` 仍提供本地/远程包导入，走现行包接口，完成后派到专业模式或 v2，保留。
- **NL-author 类型**：现行 `lib/api/skill_normalizer.ts` 仍用其类型，已从删除的页面目录移到 `lib/api/skill-normalizer-types.ts`。
- **平台规则/文书预设**：只删除五个明确的演示技能定义。其余 chart_platform 预设仍被 `document_section_service`、`facts_contract_validator` 等读取；方法包仍有 `knowledge_item_source_adapters` / `product_registry_v1` 读者，不扩大删除。
- **按名称回滚的当前调用**：`content_deployment_service.py` 仍按版本名调用 rollback_skill，故服务保留该现行调用方式，同时优先精确版本 ID。能力详情使用 ID，避免同名版本选错；内容发布模块未改。

## 验证结果与边界

- 后端三组离线回归：**242 + 118 + 75 = 435 项通过**。包含删除、启动、能力库权限与编辑器矩阵、创建表单/会话/报告契约、检索边界、当前共享工具契约及 4 项发布/路由验证。
- 6 项 `CreationApplyPG` 需要真实数据库，**未运行**；没有把它们算作通过。PG 元数据锁、真实远端索引删除和部署后行为不由 SQLite/Mock 测试证明。测试网络和连接被阻断，所有服务结果均为离线夹具。
- 前端选定 `test:capability-center`、`test:retire2a`、`test:workflow` 共 **85 个不同脚本**。初跑 82 通过；3 个旧路由/旧格式断言修正后分别通过。API 最终清理后重跑能力详情 **31 项**、表单 API **5 项**；另测通用接口静态检查 **18 项**及 UI walkthrough，通过。所有这些都是 DOM/离线测试，未声称做过浏览器真人流程。
- `node node_modules/typescript/bin/tsc --noEmit`：通过。
- 路由登记：**55 physical = 55 tracked = 55 registered**，通过。
- `npm run build`：通过（预加载文件系统保护，未读取环境配置）。构建含已有 Browserslist/SWC 提示，不影响完成。
- `git diff --check`：通过。受影响 Python 文件 AST 语法复核通过。Git index 未写入。
- 新后端测试在 `scripts/acceptance/offline_manifest.json` 的“退场第二批a删除完整性与停止播种”登记；前端新增 `test:retire2a`，删除脚本对已退场测试的引用。

离线运行器先设置测试隔离标记、跳过 `.env` 加载，阻止 socket 和 PostgreSQL 连接，不使用默认会启动服务的测试 bootstrap；前端用仓库已有 `node --import tsx` 方式绕过沙箱禁止的 tsx IPC。一次默认 bootstrap 在启动隔离 Redis 时被沙箱拒绝，随后改用上述离线方式，未借此启动业务服务。

## 行数与文件统计

相对当前 HEAD，排除原有清单修改及本报告：已跟踪文件新增 **926 行**、删除 **39468 行**；本任务另新增/迁入 **880 行**（7 个文件）；合计净减少 **37662 行**。完整删除 **107 个文件**。这是代码/测试/定义的 diff 统计，不含数据库记录与磁盘存储数据。

## 部署、2b 与 Claude 收尾

- 本批没有清任何数据库数据。合并后由 Claude 按用户授权删除 14 个已归档样板技能；先停播种，再做该清理。
- `storage/skill-templates` 没有读取、遍历或删除；启动依赖已断开，其目录实体如需清除交 Claude 在另行允许读取/操作存储时处理。
- `ppi_rule_asset_bootstrap.py`、PPI 方法包、旧图管线读到的事实/规则预设属于并行边界或还有现行读者，本批未动。2b 应在完成其运行管线清理后复核残留读者。对约定的 2b 源文件复核，未发现仍导入本批已删除符号的直接引用；这些文件没有本任务 diff。
- 部署前按用户决定清除旧技能及产物。部署新代码后，使用部署机既有受管数据库连接执行 `psql -X -v ON_ERROR_STOP=1 --file scripts/migrations/retire_skill_eval_tables.sql`。先确认备份、旧评测代码已下线；脚本只删指定五表，不使用 CASCADE，意外外键依赖会停止事务。**本机未执行**，也未提供或读取连接配置。
- Now：本报告所列清理与两种删除修复已完成。Later：两机数据清理/部署、存储目录实体处理、共享模块抽离后的进一步退场。Not needed：旧技能迁移、历史逐项报告只读兼容、新建服务、模型策略调整和大型基准评测。

## 删除的文件

- `backend/app/api/v1/chart_studio.py`
- `backend/app/chart_platform/demo_skills/chart_qc_platform_v2.json`
- `backend/app/chart_platform/demo_skills/neurology_med_risk_v1.json`
- `backend/app/chart_platform/demo_skills/ppi_analysis_v1.json`
- `backend/app/chart_platform/demo_skills/ppi_single_json_v1.json`
- `backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json`
- `backend/app/schemas/chart_studio.py`
- `backend/tests/unit/test_chart_studio_dry_run_policy.py`
- `backend/tests/unit/test_chart_studio_phase5.py`
- `backend/tests/unit/test_platform_demo_skills.py`
- `backend/tests/unit/test_platform_skill_run_readiness.py`
- `backend/tests/unit/test_ppi_single_agentic_skill_bundle.py`
- `backend/tests/unit/test_sample_skill_bootstrap.py`
- `backend/tests/unit/test_seed_lifecycle.py`
- `backend/tests/unit/test_seed_lifecycle_pg.py`
- `frontend/src/app/(admin)/releases/page.tsx`
- `frontend/src/app/(admin)/skill-studio/chart/[skillId]/page.tsx`
- `frontend/src/app/(admin)/skill-studio/chart/page.tsx`
- `frontend/src/app/(admin)/skill-studio/prompt/[skillId]/page.tsx`
- `frontend/src/app/(admin)/skill-studio/prompt/page.tsx`
- `frontend/src/app/(admin)/skills/capability-catalog/page.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/DryRunPanel.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/MethodReadinessPanel.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/NLInputPanel.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/PreviewPanel.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/ReviewTypeSelector.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/RevisionPanel.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/SourceBinder.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/WarningsPanel.tsx`
- `frontend/src/app/(admin)/skills/nl-author/page.tsx`
- `frontend/src/app/(admin)/skills/nl-author/types.ts`
- `frontend/src/app/(admin)/skills/type-registry/page.tsx`
- `frontend/src/components/chart-skill/CaseReadingPanel.tsx`
- `frontend/src/components/chart-skill/ChartRulePreviewButton.tsx`
- `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx`
- `frontend/src/components/chart-skill/ClinicalEventConfigPanel.tsx`
- `frontend/src/components/chart-skill/DraftGeneratorCard.tsx`
- `frontend/src/components/chart-skill/DraftPipelineSidebar.tsx`
- `frontend/src/components/chart-skill/FactBuildingPanel.tsx`
- `frontend/src/components/chart-skill/InputAssetsPanel.tsx`
- `frontend/src/components/chart-skill/UnitDryRunPanel.tsx`
- `frontend/src/components/chart-skill/ValidationPanel.tsx`
- `frontend/src/components/observation/VersionHistoryPanel.tsx`
- `frontend/src/components/skill-editor/AgentExposureDiagnosticsPanel.test.tsx`
- `frontend/src/components/skill-editor/AgentExposureDiagnosticsPanel.tsx`
- `frontend/src/components/skill-editor/AgentProductProfilePanel.test.tsx`
- `frontend/src/components/skill-editor/AgentProductProfilePanel.tsx`
- `frontend/src/components/skill-editor/AuthoringTableBatchNotice.tsx`
- `frontend/src/components/skill-editor/ClinicalOverlayGovernancePanel.tsx`
- `frontend/src/components/skill-editor/EditorHeader.tsx`
- `frontend/src/components/skill-editor/EncounterTrialApprovalPanel.dom.test.tsx`
- `frontend/src/components/skill-editor/EncounterTrialApprovalPanel.tsx`
- `frontend/src/components/skill-editor/ExternalApiPanel.tsx`
- `frontend/src/components/skill-editor/ExternalOperationSelectorPanel.tsx`
- `frontend/src/components/skill-editor/MedicationTemplateOverview.dom.test.tsx`
- `frontend/src/components/skill-editor/PublishReadinessChecklistPanel.tsx`
- `frontend/src/components/skill-editor/SkillConfigPanel.tsx`
- `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- `frontend/src/components/skill-editor/SkillResourcesOverviewPanel.tsx`
- `frontend/src/components/skill-editor/clinicalOverlayPolicy.test.ts`
- `frontend/src/components/skill-editor/clinicalOverlayPolicy.ts`
- `frontend/src/components/skill-editor/external-operation-selection.test.ts`
- `frontend/src/components/skill-editor/external-operation-selection.ts`
- `frontend/src/components/skill-editor/external-write-test-state.test.ts`
- `frontend/src/components/skill-editor/external-write-test-state.ts`
- `frontend/src/components/skill-editor/use-external-write-run.dom.test.tsx`
- `frontend/src/components/skill-editor/use-external-write-run.ts`
- `frontend/src/components/skill-editor/workflow-mode/GeneralWorkflowEditorPage.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvas.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowCanvasContextMenu.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowConditionEditor.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowDraftStatusPanel.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowFullDetailDrawer.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowNodeEditPanel.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowNodeInspector.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowNodePanel.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowPropertyPanel.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowRunOverlayPanel.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowRuntimeSheet.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowSettingsDialog.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowStatusBar.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowStepCard.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowStepDetailsPanel.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowStructurePreview.tsx`
- `frontend/src/components/skill-editor/workflow-mode/WorkflowToolbar.tsx`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowCatalog.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowDestructiveConfirm.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowDraftAnalysis.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowEditorActions.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowEditorSession.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowHistory.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowInspectorState.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowRunOverlay.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowToolbarActions.ts`
- `frontend/src/components/skill-editor/workflow-mode/useWorkflowWorkspaceInteractions.ts`
- `frontend/src/components/skill-editor/workflow-mode/workflow-canvas-focus.test.ts`
- `frontend/src/components/skill-editor/workflow-mode/workflow-canvas-focus.ts`
- `frontend/src/components/skill-editor/workflow-mode/workflow-definition.test.ts`
- `frontend/src/components/skill-editor/workflow-mode/workflow-definition.ts`
- `frontend/src/components/skill-editor/workflow-mode/workflow-editor-types.ts`
- `frontend/src/components/skill-editor/workflow-mode/workflow-reference-analysis.test.ts`
- `frontend/src/components/skill-editor/workflow-mode/workflow-reference-analysis.ts`
- `frontend/src/components/skill-editor/workflow-mode/workflow-run-presenters.ts`
- `frontend/src/components/skill-run/CheckItemsReport.dom.test.tsx`
- `frontend/src/components/skill-run/CheckItemsReport.tsx`
- `frontend/src/components/skill-run/TableCheckItems.dom.test.tsx`
- `frontend/tests/e2e/workflow-editor.smoke.spec.ts`

## 移除的旧 API 导出名称

### 函数（90）

`getReviewArtifact`, `listAnalysisSkills`, `archiveAuthoringForm`, `generateGeneralAuthoringDraft`, `getGeneralAuthoringRequest`, `cancelGeneralAuthoringRequest`, `getGeneralAuthoringDraft`, `updateGeneralAuthoringDraft`, `discardGeneralAuthoringDraft`, `applyGeneralAuthoringDraft`, `upgradeWorkflowV1ToV2`, `createSkill`, `importSkillFromMarkdown`, `getAgentProductProfile`, `updateAgentProductProfile`, `getAgentExposureDiagnostic`, `listAgentCatalog`, `listSkillPackageFiles`, `readSkillPackageFile`, `createSkillAssetExport`, `getSkillAssetExport`, `runSkillAssetExport`, `createSkillAssetImport`, `getSkillAssetImport`, `runSkillAssetImport`, `distributeSkillAssetImport`, `materializeExternalExposureProfile`, `getExternalExposureReadinessBatch`, `createAdminExternalExposure`, `validateAdminExternalExposureRequest`, `cancelExternalSkillRun`, `createExternalSkillRunMultipart`, `createExternalSkillRunJson`, `saveAndPublishVersion`, `compileSkillVersion`, `validateSkillVersion`, `updateSkillMeta`, `uploadKbDocuments`, `bindKbDocuments`, `updateKbBinding`, `deleteKbBinding`, `subscribeReviewProgress`, `getMarketListing`, `getListingCompatibilityReport`, `getSkillExternalWriteReadiness`, `restartNanobot`, `newPinnedSession`, `getSkillRunConfig`, `getKbSubmission`, `chartStudioListPresets`, `chartStudioCreateSkill`, `chartStudioGetAuthoring`, `chartStudioUpdateAuthoring`, `chartStudioGenerateDraft`, `chartStudioValidate`, `chartStudioPublish`, `chartStudioRunTableBatchDryRun`, `chartStudioGetTableBatchDryRunReport`, `chartStudioImportPreview`, `chartStudioImportConfirm`, `chartStudioDryRunUnit`, `registerDocumentDistillationRun`, `publishReviewedDocumentVersion`, `listDocumentTargetResults`, `getDocumentTargetActivitySummary`, `listDocumentRemediationCases`, `listDocumentDistillationModels`, `uploadDocumentDistillationSource`, `syncAcceptedDocumentDistillationStaging`, `approveDocumentDistillationForChat`, `createDocumentDistillationChatSession`, `listDocumentDistillationRemediationCases`, `listDocumentDistillationRepairRevisions`, `decideDocumentDistillationRepairRevision`, `stageDocumentDistillationRepairRevision`, `activateDocumentDistillationRepairRevision`, `prepareDocumentDistillationRun`, `sealDocumentDistillationRun`, `parseDocumentDistillationRun`, `buildDocumentDistillationReviewPack`, `validateDocumentDistillationRun`, `importDocumentDistillationStaging`, `exportDocumentDistillationDbReviewPack`, `applyDocumentDistillationReview`, `queryDocumentDistillationSourceGrounding`, `chartStudioListSnapshots`, `chartStudioGetSnapshot`, `chartStudioDiffSnapshots`, `getEncounterTrialReadiness`, `approveEncounterTrial`

### 类型（40）

`AgentProductProfileRecord`, `AgentCatalogFilter`, `AgentCatalogList`, `SkillRunConfig`, `SkillAssetExportRecord`, `SkillAssetExportRunResult`, `SkillAssetImportPackageSkill`, `SkillAssetImportDryRunResult`, `SkillAssetImportRecord`, `SkillPackageFile`, `ImportMarkdownSkillOptions`, `GeneralAuthoringDraft`, `ExternalProfileMaterializationReport`, `MaterializeExternalProfileResult`, `CreateAdminExternalExposurePayload`, `AdminExternalExposureValidationFile`, `AdminExternalExposureValidationResult`, `ProgressEvent`, `PhaseGroup`, `SkillExternalWriteReadiness`, `ChartStudioPresets`, `ChartAuthoringSectionSummary`, `ChartAuthoringVersion`, `ChartAuthoringBundle`, `ChartKbBinding`, `ChartAuthoringResponse`, `ChartValidationResult`, `ChartDraftSuggestion`, `ChartDraftResponse`, `ChartTableBatchDryRunReport`, `ImportPreviewResult`, `ImportConfirmResult`, `DryRunUnitResult`, `DocumentDistillationModel`, `DocumentDistillationPreparePayload`, `DocumentDistillationSealPayload`, `DocumentDistillationImportPayload`, `DocumentDistillationApplyReviewPayload`, `SnapshotListItem`, `EncounterTrialReadiness`

### 常量（2）

`PHASE_GROUPS`, `RESERVED_ACCESS_PROFILE_OPTIONS`

READY
