# 新旧并存清理清单（退场清单）

日期：2026-10-16　状态：待用户确认　依据：只读代码盘点（main@7ffa45427，Explore 子任务，Claude 抽查 5 条属实）+ 本机数据库只读计数。
原则（目标稿 §10）：每个新功能必须带退场清单；删除/迁移数据先确认；中间机清理须当次授权；可逆优先（归档、隐藏、重定向优先于物理删除）。

---

## 批次 A：零引用代码，直接删（不影响任何现有功能）

| 内容 | 证据 |
|---|---|
| 前端 SkillStudioAdminActions.tsx | 只有它自己和它的测试引用，测试还断言首页不渲染它 |
| 前端 ChartSkillWorkbench（旧版，377 行）及只被它引用的 4 个面板、ReasoningPolicyPanel | 无任何导入，已被 ChartSkillWorkbenchV2 取代 |
| 前端 SkillRunPanel、SkillRunBar、StructuredInputBar、SkillWorkspacePage、PinnedSkillInputPanel、FileBindingsPanel、DocumentSourceChunkDrawer、DefaultAgentResultCard、ui/multi-select、hooks/use-reviews、use-skills、use-kb | 只有测试引用或无人引用；/skills/[id]/workspace 已重定向到对话（先改 task-first-contract.test.ts:36） |
| 后端 api/v1/skill_studio.py.bak（1021 行，已进 git） | 无人导入 |
| 后端 api/v1/writing.py + 前端 getWritingDraft/updateWritingDraft/deleteWritingDraft | 前端 0 处调用（Claude 核对） |
| 功能开关 agent_workspace_v1、work_context_v1 | 后端零消费，前端只有声明 |
| reviews.py 里 4 个永远返回 410 的端点 | 同步改 test_reviews_api_compat |

## 批次 B：隐藏入口 / 重定向（不删代码，先让用户只看到新入口）

| 内容 | 处理 | 注意 |
|---|---|---|
| /skill-studio/flow 新建（仍建出旧版 v1 工作流） | 重定向到 /skill-studio/create?mode=workflow | 存量 v1 工作流照常可编辑（迁移见批次 C） |
| /skill-studio/prompt 新建页 | 重定向到 /skill-studio/create；prompt/[id] 暂留 | capability_library_service.py:373 仍把管理员的非表单技能派到这里 |
| /skill-studio/chart、/skills/nl-author（页面自称“遗留”）、type-registry、capability-catalog（“历史能力”） | 在能力库里隐藏入口（CapabilityLibraryPage.tsx:122-125） | chart 类旧技能编辑仍派到这里，迁移后再删 |
| 旧侧栏 sidebar-data.ts 里指向旧页面的项 | 删掉旧项 | — |
| /skill-studio/ai-create（“专业模式”） | **暂不动**：成员修改旧技能仍走这里；随“创建入口合并”一起处理（已记提醒） | — |

## 批次 C：迁移后删（先迁存量，再删旧路）

| 内容 | 迁移 | 再删 |
|---|---|---|
| 表格类新建默认编译到检查器（CHECK_RUNNER_AUTHORING 默认开） | 按用户决定改为“模型调工具”默认；检查器改为显式选择（对照基线） | check_items/v1 回退分支 |
| 旧版 v1 工作流 | 用现有 general_workflow_v1_to_v2_upgrade.py 升级存量 | GeneralWorkflowEditorPage、LegacyWorkflowEditorPage、workflow_legacy 派发 |
| 旧 prompt 编辑器的“评测”页（/skill-studio/eval/* 三页 + 后端 skill_eval 路由） | 新试跑（TrialPanel/TrialCompare）已覆盖 | 三页与路由；历史评测数据去留见“待确认” |
| check_items/v1 报告仍在产出（general_authoring_agent_service.py:200） | 停止新产出 | CheckItemsReport 只读保留给历史运行 |
| 病历旧台账 LegacyPatientRecordReport（全列所有药品） | 改为只列问题、其余计数（目标稿 §3.3） | 旧台账组件 |
| PPI 专用界面：RunReportTableBatch（标题写死“PPI…Pilot 报告”）、TableReviewPrepare 的 PPI 分支、TableReviewSummary | PPI 改为用户写规则的普通技能后 | 这些界面 |
| PPI 专用后端：table_prescription_material.py 非通用分支、ppi_review_content/workflow/io_control/reason_cleanup（约 1600 行，嵌在 v2 执行器里）、prescription_review_engine 的 ppi_*.yaml、数据库约束 'ppi_table_review/v1' | 同上（PPI 用新方式重做并通过验收 §7 第 1 条） | 这些代码与钩子；_table_supply_days_legacy.py 保留（历史运行重放要用） |
| reviews.py 其余接口（前端已全部改走 skill_runs） | 确认无外部调用方 | 整个文件；同步改 docs/API_MAPPING_SPEC.md |

## 批次 D：启动播种（每次启动都跑 bootstrap）

| 内容 | 处理 |
|---|---|
| DEFAULT_SKILLS（卒中、肺炎、PPI、抗菌药点评；规则为空却作为已发布系统技能） | 停止播种；本机与两机已有记录由管理员归档（种子尊重归档） |
| SAMPLE_SKILLS 4 个及种子知识库、规则、目录表 | 改为可选（开关或脚本），默认不播 |
| 5 个平台演示技能（3 个 PPI）、PPI 种子知识库、PPI 规则资产、PPI Single Agentic | 停止播种；先确认两机上有无用户在用 |

## 批次 E：本机数据（只归档，不物理删除；两机另行盘点并当次授权）

| 内容 | 数量 | 处理 |
|---|---|---|
| 测试草稿：“Chart QC”系列 | 59 | 归档 |
| 已标“【旧测试草稿】”的草稿 | 13 | 归档 |
| 其他开发期草稿（走查-流程复验、表格批量审核、绑定资料整理等） | 约 9 | 逐个看后归档；“住院病历 PPI 用药点评”保留（实跑在用） |
| 已发布的 PPI 旧版本：PPI处方点评·表格批量（2542306c）、PPI处方点评（通用逐项版）（3bf06e57） | 2 | 归档；现行为 be897856 + 3b707dd2（新方式验收） |
| 源文件已删除但检索仍在用的资料 | 6 | 从检索中下线（文件已删，不应再被引用） |
| 历史运行、对话会话（480） | — | 保留（历史可追溯）；开发期会话可按日期批量归档，待确认 |

## 批次 F：仓库与开发产物（不影响产品，影响维护）

| 内容 | 处理 |
|---|---|
| 仓库根已提交的旧产物：design-qa*.png/.md、*.md.resolved、needhelp.md、2026-02-25 简报与评审报告、DB_DDL_DRAFT.sql、backup-bingli-zhikong-20260327/ | 移到 archives/ 或删除（确认后） |
| 未纳入版本管理的文件 455 个（tasks/ 365、scripts/ 77 等） | tasks/ 下的说明与证据：有用的提交，其余归档；scripts/ 下一次性验证脚本：归档 |
| 本机工作区 6 个（yxdp2-wt-*）+ Codex 工作区 4 个 | 按 9-26 归档做法打包后移除；**review-envelope-hotfix 工作区里有向量库工作目录、labelsec 工作区的 storage 被本机库引用，不能删** |
| 冷归档盘上的 67 个工作区 | 已归档，不动 |

---

## 待用户确认
1. 批次 A、B 是否直接做（我建议直接做：零风险或可逆）。
2. /reviews、/writing、/agents、/skill-run/[id]、/skills/[id]/workspace 这些只做重定向的旧路由：中间机有真实使用者可能存了书签，建议保留重定向一个发布周期再删？
3. /sandbox、/releases、/skill-assets、/skill-packages 与新发布、试跑功能重叠：哪个是唯一的发布入口？（我需要再核一次各自用途后给建议）
4. 旧 prompt 编辑器的历史评测数据：保留只读还是随页面一起下线？
5. 批次 E 归档范围；开发期对话会话是否按日期批量归档。
6. 两机（中间机、验证机）上的同类清理：本机做完、再盘点两机，当次授权后执行。
7. PPI 专用代码（批次 C）的删除时点：建议在 PPI 用新方式重做并通过验收后。

---

## 用户决定（10-16）
1. 批次 A、B 直接做（Codex 第一批，工作区 yxdp2-wt-retire1）。
2. 只做跳转的旧路由直接删除。
3. 发布相关：内容发布（/skill-assets）保留为唯一跨环境发布通道；发布中心（/releases）的回滚与“对话自动选用”并入能力详情后删除；沙箱测试（/sandbox）、Skill Packages（/skill-packages）删除。
4. 旧提示词编辑器的评测页与历史评测数据一起下线。
5. 开发期对话会话按日期归档。
6. 两机清理：本机做完后盘点，每次当次授权。
7. **追加原则**：旧技能、旧版的东西一律清除；不为旧产物保留旧能力（删除旧引擎时，它产出的历史运行、报告格式、“只读兼容/历史重放”分支一并删除）。

## 保留清单（清单外一律清除；待用户核对）
- 对话：默认助手、资料问答/增强核验、在对话中使用技能。
- 创建：表单创建页（含工作流卡片）、试跑、发布；“专业模式”保留到入口合并。
- 执行：模型调工具（deep_agent + tool_runtime_v1）、工作流 v2（逐份/批量/表格批量入口）。
- 检查器：保留作对照，只留 PPI 新方式两个技能（be897856、3b707dd2）作基线。
- 病历中心：病历导入（PDF/院内病案）、文书整理、事实抽取、病历工具、新版病历报告。
- 资料：资料库、说明书库、相互作用库、内容发布。
- 其他：能力详情、我的能力、运行记录、定时任务、用药写法词库、用户权限、模型管理、平台配置。
- 现行病历技能：围手术期抗菌药物预防用药检查（2b37e769）、逐份病历检查（a24a56ef）、住院病历 PPI 用药点评（f79dd4b3）。

## 执行顺序
1. 本机数据库整体备份：~/.yxdp2/backups/local-pg-before-retire-20261016-1720.dump（1.8GB，pg_restore 可读 412 张表数据）✅
2. 第一批代码清理（A、B + 旧路由 + 沙箱/Skill Packages + 旧评测）：Codex 进行中。
3. 用户核对保留清单后：本机旧技能及其运行/产物清除；旧版 PPI“通用逐项版”的规则文字先导出留作新版 PPI 素材。
4. 第二批代码清理（随本机旧数据清除一起）：旧工作流 v1、旧提示词/病历质控编辑页、发布中心（先迁回滚与自动选用）、check_items/v1 与病历旧台账、病历质控图管线与旧审核接口、PPI 专用代码（只服务被删的旧 PPI 技能）、启动播种。每项先确认保留清单里的现行功能（含 PPI 基线 be897856/3b707dd2）不依赖它。
5. 两机盘点与清理（当次授权）。

## 第二批补充（第一批审查时发现）
- frontend/src/lib/api.ts 中 40 多个导出函数在前端零调用（如 listAgentCatalog、chartStudio*、generalAuthoringDraft 系列、旧 KB 绑定与提交、旧审核进度订阅、市场与兼容报告等；部分内容发布相关函数需核对是否改由页面直调）。逐个复核后删除。
- 后端 POST /skills/{id}/run-stream（skill_run.py:85）：前端唯一调用方随第一批删除；确认无外部调用方（agent-runtime、院内对接）后删除。

## 本机数据清理结果（10-16，用户亲自执行脚本；脚本在 ~/.yxdp2/retire/）
- 备份：~/.yxdp2/backups/local-pg-before-retire-20261016-1720.dump。
- 旧技能：156 个删除（已归档 74、草稿 80、已发布 2），连带运行 2920、运行事件 8.3 万、病历问答记录 1.5 万、工作流逐项 3537、版本 216 等（purge_skills.py，按外键连带删除，保留清单 6 个技能的版本/运行数前后一致）。样板技能 14 个保持管理员归档（停播种合并后再删）。旧版 PPI“通用逐项版”规则已导出：tasks/skill-framework-v2/ppi-general-rules-archive-2026-10-16.md。
- 残留资料：源文件已删除的 7 份资料彻底清除（数据库 4.02 万条 / 19 张表 + 检索切片 3451 + 向量库），复查 54 个外键无悬空，在用 47 份不变（purge_kbdocs.py）。
- 旧评测数据：随旧技能清空（5 张表 0 条），表结构随第二批删除。
- 开发期会话：401 个归档（今天之前最后更新的、或固定在已删技能上的），今天的 75 个保留（archive_sessions.py）。
- 现存技能：20 个 = 保留 6 + 归档样板 14。

## 第二批补充（数据清理中发现的缺陷）
- 资料库文件“删除”只把文件标为已删，只有对话上传的文件会连带删资料与索引（library_file_service.py soft_delete_file）→ 资料库文件删后仍可被检索。修：所有渠道删除文件时都清资料、切片与索引。
- 平台自带的 delete_skill 漏了 7 类关联表（旧质控一致性、工作流逐项、导入包、旧质控运行、发布审计、对外接口登记），删已有运行的技能会失败 → 修为按外键完整删除（随第二批）。

## 更正（10-16 晚，第二批合并验收发现）
- **check_items/v1（逐项检查报告格式）不是旧东西，属于保留清单**：盘点称其“已被检查器 check_runner/v1 取代”，但检查器只覆盖表格；病历链路（逐对象 fanout、分包 per_check_packet、逐项标记的病历技能、病历批量汇总）现行使用它作为结果格式与覆盖账本。2a 删除后验收 135 项失败（3411 项中），已交 Codex 恢复（表格回退分支仍删除），展示仍按“只列有意义的”。

## 2026-10-18 对话助手退场

目标：创建入口统一到表单；对话新建/修订界面与独占 HTTP 入口退场。完成条件：无活跃入口生成旧地址、书签重定向、共享链路不删、受影响测试与类型检查完成。

盘点范围：`rg` 全扫 `frontend/src`、`backend/app`、`agent-runtime/src`、`scripts`，排除环境文件与 secrets。下表为修改前的全部文件级引用（包含测试与文字引用，不把它们误当生产调用）。本次不修改运行时，不启动服务，不做 Git 写操作。

### Now：删除独占文件与函数

| 删除项 | 全部引用文件 | 决定 |
| --- | --- | --- |
| `frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/authoring-gaps-batch1.dom.test.tsx` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/AuthoringBundleAssets.dom.test.tsx` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/EvidenceRequirementsEditor.dom.test.tsx` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/ReviseAuthoringEntry.tsx` | `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`；`frontend/src/lib/skill-studio-ai-create-visibility.test.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/AuthoringApplyDirtyGate.dom.test.tsx` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx` | `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`；`frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-layout.test.ts`；`frontend/src/components/skill-studio/authoring/AuthoringWorkflowFlagGate.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/authoring-gaps-batch1.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/authoring-session-view.test.ts`；`frontend/src/lib/skill-studio-ai-create-visibility.test.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/authoring-candidate-review.test.ts` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/authoring-user-language.test.ts` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/AuthoringOperationCatalogGate.dom.test.tsx` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/EvidenceRequirementsEditor.tsx` | `frontend/src/components/skill-studio/authoring/AuthoringCandidateView.tsx`；`frontend/src/components/skill-studio/authoring/EvidenceRequirementsEditor.dom.test.tsx` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/AuthoringBundleAssets.tsx` | `frontend/src/components/skill-studio/authoring/AuthoringBundleAssets.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringSessionPanel.tsx`；`frontend/src/lib/api.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/skill-brief-examples.ts` | `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/SkillBriefEditor.tsx`；`frontend/src/components/skill-studio/authoring/authoring-gaps-batch1.dom.test.tsx` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/AuthoringWorkflowFlagGate.dom.test.tsx` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/AuthoringCollectionPicker.dom.test.tsx` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/skill-brief-examples.v1.json` | `frontend/src/components/skill-studio/authoring/skill-brief-examples.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/authoring-operation-catalog.test.ts` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/authoring-operation-catalog.ts` | `frontend/src/components/skill-editor/workflow-mode/v2/GeneralWorkflowV2EditorPage.tsx`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowPublishFeedback.dom.test.tsx`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2Inspector.tsx`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2IterationDialog.tsx`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2LibraryEntry.dom.test.tsx`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2PublishedDraft.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringCandidateView.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringOperationCatalogGate.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/authoring-operation-catalog.test.ts`；`frontend/src/lib/api.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/AuthoringCollectionPicker.tsx` | `frontend/src/components/skill-studio/authoring/AuthoringCollectionPicker.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/authoring-collection-selection.test.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/AuthoringCandidateView.tsx` | `frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-layout.test.ts`；`frontend/src/components/skill-studio/authoring/AuthoringOperationCatalogGate.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/ReviseAuthoringEntry.tsx`；`frontend/src/components/skill-studio/authoring/authoring-user-language.test.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/authoring-collection-selection.ts` | `frontend/src/components/skill-studio/authoring/AuthoringCollectionPicker.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringCollectionPicker.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringSessionPanel.tsx`；`frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/authoring-collection-selection.test.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/SkillBriefEditor.tsx` | `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/authoring-gaps-batch1.dom.test.tsx` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/authoring-collection-selection.test.ts` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/authoring-candidate-review.ts` | `frontend/src/components/skill-studio/authoring/AuthoringCandidateView.tsx`；`frontend/src/components/skill-studio/authoring/authoring-candidate-review.test.ts`；`frontend/src/components/skill-studio/authoring/authoring-collection-selection.test.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/SkillBriefReview.tsx` | `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/components/skill-studio/authoring/AuthoringSessionPanel.tsx` | `frontend/src/components/skill-studio/authoring/AuthoringApplyDirtyGate.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringCollectionPicker.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringOperationCatalogGate.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/ReviseAuthoringEntry.tsx`；`frontend/src/components/skill-studio/authoring/authoring-collection-selection.test.ts`；`frontend/src/components/skill-studio/authoring/authoring-gaps-batch1.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/authoring-user-language.test.ts` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `frontend/src/lib/skill-studio-ai-create-visibility.test.ts` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `backend/app/api/v1/skill_studio.py` | `backend/app/api/v1/features.py`；`backend/app/api/v1/skill_test.py`；`backend/app/core/config.py`；`backend/app/main.py`；`frontend/src/app/(admin)/skill-studio/layout.tsx`；`frontend/src/app/page.tsx`；`frontend/src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx`；`frontend/src/components/capabilities/CapabilityLibraryPage.delete.dom.test.tsx`；`frontend/src/components/capabilities/CapabilityLibraryPage.tsx`；`frontend/src/components/layout/app-sidebar.tsx`；`frontend/src/components/skills/SkillDetailPage.dom.test.tsx`；`frontend/src/components/skills/SkillDetailPage.tsx`；`frontend/src/lib/api.ts`；`frontend/src/lib/feature-flag-policies.test.ts`；`frontend/src/lib/feature-flag-policies.ts`；`frontend/src/lib/home-capability-links.test.ts`；`frontend/src/lib/home-capability-links.ts`；`frontend/src/lib/product-capabilities.test.ts`；`frontend/src/lib/product-capability-registry.json`；`scripts/deploy.sh`；`scripts/post-deploy-check.sh` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `backend/app/schemas/skill_studio.py` | `backend/app/api/v1/features.py`；`backend/app/api/v1/skill_studio.py`；`backend/app/api/v1/skill_test.py`；`backend/app/core/config.py`；`backend/app/main.py`；`frontend/src/app/(admin)/skill-studio/layout.tsx`；`frontend/src/app/page.tsx`；`frontend/src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx`；`frontend/src/components/capabilities/CapabilityLibraryPage.delete.dom.test.tsx`；`frontend/src/components/capabilities/CapabilityLibraryPage.tsx`；`frontend/src/components/layout/app-sidebar.tsx`；`frontend/src/components/skills/SkillDetailPage.dom.test.tsx`；`frontend/src/components/skills/SkillDetailPage.tsx`；`frontend/src/lib/api.ts`；`frontend/src/lib/feature-flag-policies.test.ts`；`frontend/src/lib/feature-flag-policies.ts`；`frontend/src/lib/home-capability-links.test.ts`；`frontend/src/lib/home-capability-links.ts`；`frontend/src/lib/product-capabilities.test.ts`；`frontend/src/lib/product-capability-registry.json`；`scripts/deploy.sh`；`scripts/post-deploy-check.sh` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `backend/app/llm/prompts/meta/skill_pattern_spec.md` | `backend/app/api/v1/skill_studio.py` | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `backend/tests/unit/test_skill_studio_api.py` | 无外部调用 | 删除；生产调用仅来自同批退场助手；共享入口中的测试分段相应更新 |
| `api.ts::operateAuthoringBundleAsset` | `frontend/src/components/skill-studio/authoring/AuthoringBundleAssets.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringBundleAssets.dom.test.tsx` | 删除前端独占包装；后台内部服务按下表保留 |
| `api.ts::getGeneralAuthoringReadiness` | `frontend/src/components/skill-studio/authoring/authoring-gaps-batch1.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/ReviseAuthoringEntry.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringWorkflowFlagGate.dom.test.tsx` | 删除前端独占包装；后台内部服务按下表保留 |
| `api.ts::editSkillBrief` | `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx` | 删除前端独占包装；后台内部服务按下表保留 |
| `api.ts::confirmSkillBrief` | `frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/SkillBrief.dom.test.tsx` | 删除前端独占包装；后台内部服务按下表保留 |
| `api.ts::cancelGeneralAuthoringTurn` | `frontend/src/components/skill-studio/authoring/AuthoringSessionPanel.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringOperationCatalogGate.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/CapabilityAuthoringShell.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringApplyDirtyGate.dom.test.tsx` | 删除前端独占包装；后台内部服务按下表保留 |
| `api.ts::submitGeneralAuthoringCandidate` | `frontend/src/components/skill-studio/authoring/AuthoringSessionPanel.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringBundleAssets.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringOperationCatalogGate.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/EvidenceRequirementsEditor.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringApplyDirtyGate.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringCandidateView.tsx`；`frontend/src/components/skill-studio/authoring/EvidenceRequirementsEditor.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringBundleAssets.tsx` | 删除前端独占包装；后台内部服务按下表保留 |
| `api.ts::undoGeneralAuthoringSession` | `frontend/src/components/skill-studio/authoring/AuthoringSessionPanel.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringApplyDirtyGate.dom.test.tsx`；`frontend/src/components/skill-studio/authoring/AuthoringOperationCatalogGate.dom.test.tsx` | 删除前端独占包装；后台内部服务按下表保留 |

### HTTP 接口

| 删除项（均为 /api/v1 下） | 全部调用方 |
| --- | --- |
| `POST /skill-studio/ai-create/messages` | 前端/Node/脚本无调用；`main.py` 只为此挂载旧 skill_studio router；工具表、schema、独占提示词同时删 |
| `GET /general-authoring/readiness`（`get_authoring_readiness`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `PUT /general-authoring/sessions/{session_id}/brief`（`edit_brief_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `POST /general-authoring/sessions/{session_id}/brief/confirm`（`confirm_brief_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `POST /general-authoring/sessions/{session_id}/bundle-assets/operations`（`bundle_asset_operation_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `POST /general-authoring/sessions/{session_id}/turns/{turn_id}/cancel`（`cancel_turn_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `PUT /general-authoring/sessions/{session_id}/candidate`（`submit_candidate_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `POST /general-authoring/sessions/{session_id}/undo`（`undo_session_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `POST /general-authoring/drafts/generate`（`generate_draft_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `GET /general-authoring/requests/{request_id}`（`get_request_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `POST /general-authoring/requests/{request_id}/cancel`（`cancel_request_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `GET /general-authoring/drafts/{draft_id}`（`get_draft_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `PUT /general-authoring/drafts/{draft_id}`（`update_draft_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `POST /general-authoring/drafts/{draft_id}/discard`（`discard_draft_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |
| `POST /general-authoring/drafts/{draft_id}/apply`（`apply_draft_endpoint`） | 无直接调用；前端 brief/候选/撤销/取消/资产/就绪包装只被退场助手使用；旧 draft/request HTTP 无前端/Node/脚本调用 |

### 保留边界

- `WorkflowV2ConversationDrawer` → `create/get/run/discard/applyGeneralAuthoringSession` → sessions 创建/查询/turns/discard/apply HTTP：流程画布仍调用，全部保留；只改编辑页新建流程链接。
- `/brief-options` → `getSkillBriefOptions` → `authoring-v3/ExternalOperationSource.tsx`：表单外部取数复用，保留；external-operation-catalog、workflow-v2/catalog 同样保留。
- `general_authoring_session_service` / `general_authoring_service` / draft store 与内部 make_brief、organize_checks、submit_candidate、apply_session、project_baseline_snapshot：表单 prepare/generate 与表格批量派生复用，保留；删 HTTP 包装不删内部实现。
- `skill_brief.document_table_choices` / `can_build_document_candidate` / `build_document_candidate`；general_authoring_service 的 document_batch_intent 与逐段入口派生；全部 `document_section_organize` 后台代码：**保留：以后接到表单，10-18 用户决定**。
- `general-authoring-ui-state.ts`：流程画布 Drawer 仍调用消息与阻断投影，保留共享文件及相关测试。
- `authoring/workflow-cards/**`、表单 authoring-v3、画布本身与 Agent runtime 均保留。
- `general-authoring/agent-runtime/experimental/**`：独立实验接线，非本次创建页，不改运行时。

### 入口与验证

- 首页删除专业模式；导航普通技能改表单、流程仍画布；能力库无表单来源技能禁用编辑并显示中文原因。
- 旧 page 删除，`/skill-studio/ai-create/route.ts` 仅保留最小 HTTP 书签重定向，skill_id/version_id 转表单查询，旧 workflow 新建转 mode=workflow。registry 删除专业模式能力项。
- TrialCompare 删除高级编辑/advanced 跳转；layout 只删除旧说明，保留共享画布 CSS。
- 删除旧测试与离线清单/package 脚本条目；混合测试仅删除旧助手部分。
- Later：把长文档逐段整理接到表单（本次不做）。Not needed：运行时改造、业务专用逻辑、部署、Git 写操作。

### 保留项调用方复核（删除后）

| 项 | 全部文件级引用 |
| --- | --- |
| `make_brief` | `backend/app/services/skill_brief.py`；`backend/app/services/authoring_annotation_rules.py`；`backend/app/services/general_authoring_session_service.py`；`backend/app/services/authoring_form_compile_service.py` |
| `organize_checks` | `backend/app/services/general_authoring_session_service.py`；`backend/app/services/authoring_form_compile_service.py` |
| `submit_candidate` | `backend/app/services/authoring_form_compile_service.py`；`backend/app/services/general_authoring_session_service.py` |
| `apply_session` | `backend/app/api/v1/general_authoring.py`；`backend/app/services/authoring_form_compile_service.py`；`backend/app/services/general_authoring_session_service.py` |
| `project_baseline_snapshot` | `backend/app/services/authoring_form_compile_service.py`；`backend/app/services/general_authoring_session_service.py`；`backend/app/services/authoring_form_service.py`；`backend/app/services/workflow_form_service.py`；`backend/app/services/general_authoring_service.py` |
| `document_table_choices` | `backend/app/services/skill_brief.py`；`backend/app/services/general_authoring_service.py` |
| `can_build_document_candidate` | `backend/app/services/skill_brief.py`；`backend/app/services/general_authoring_session_service.py` |
| `build_document_candidate` | `backend/app/services/skill_brief.py`；`backend/app/services/general_authoring_session_service.py` |
| `document_batch_intent` | `backend/app/services/document_section_organize.py`；`backend/app/services/general_authoring_service.py` |
| `document_section_organize` | `backend/app/services/general_workflow_v2_service.py`；`backend/app/services/deep_agent_tool_runtime_service.py`；`backend/app/services/user_table_review.py`；`backend/app/services/common_result_exit_service.py`；`backend/app/services/runtime_capability_catalog_service.py`；`backend/app/services/skill_service.py`；`backend/app/services/object_access_policy.py`；`backend/app/services/tool_runtime/read_skill_kb_section_tool.py`；`backend/app/services/general_authoring_service.py`；`backend/app/api/v1/skill_runs.py`；`backend/app/services/general_workflow_service.py`；`backend/app/services/general_workflow_v2_runtime.py`；`backend/app/services/structured_table_result_service.py`；`backend/app/services/general_workflow_v2_executors.py` |
| `general_authoring_service` | `backend/app/services/document_section_organize.py`；`backend/app/services/authoring_form_assembler.py`；`backend/app/services/local_skill_package_service.py`；`backend/app/services/general_authoring_draft_store.py`；`backend/app/services/workflow_form_service.py`；`backend/app/services/general_authoring_agent_service.py`；`backend/app/services/library_file_service.py`；`backend/app/services/general_authoring_session_service.py`；`backend/app/services/general_skill_release_codec.py`；`backend/app/services/authoring_table_batch_service.py`；`backend/app/services/authoring_form_compile_service.py` |
| `createGeneralAuthoringSession` | `frontend/src/lib/api.ts`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2ConversationDrawer.tsx`；`frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-diff.test.ts` |
| `getGeneralAuthoringSession` | `frontend/src/lib/api.ts`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2ConversationDrawer.tsx` |
| `runGeneralAuthoringTurn` | `frontend/src/lib/api.ts`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2ConversationDrawer.tsx` |
| `discardGeneralAuthoringSession` | `frontend/src/lib/api.ts`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2ConversationDrawer.tsx`；`frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-diff.test.ts` |
| `applyGeneralAuthoringSession` | `frontend/src/lib/api.ts`；`frontend/src/components/skill-editor/workflow-mode/v2/WorkflowV2ConversationDrawer.tsx`；`frontend/src/components/skill-editor/workflow-mode/v2/workflow-v2-diff.test.ts` |
| `getSkillBriefOptions` | `frontend/src/lib/api.ts`；`frontend/src/components/skill-studio/authoring-v3/FormPage.dom.test.tsx`；`frontend/src/components/skill-studio/authoring-v3/ExternalOperationSource.tsx` |

补充删除：`backend/tests/unit/test_authoring_binary_operations_frontend.py`（仅调用退场 AuthoringBundleAssets DOM）；二进制资产 PG 测试只删独占 HTTP 测试，内部服务覆盖保留。

### 退场收尾补充

- sidebar-data 的 MEMBER_SKILL_STUDIO_ITEM 按旧 registry id 初始化，改为 structured_create，避免删除注册项后导入即报错。
- 旧 page 删除，改用 `ai-create/route.ts` 的 GET 307 跳转，因此从页面与能力 registry 中完全移除；不把兼容跳转重新注册为可发现能力。新增 retired-authoring-entry.test.ts 验证版本参数、流程模式与重复参数。
- 删除 general-authoring-ui-state 内独占的存储、恢复、应用/撤销/差异/资源描述函数，以及 authoring-session-view.test.ts。只保留 Drawer 使用的消息和阻断项投影；共享测试同步收窄。
- 删除导航中无其他调用的 isChartStudioSkill、api.ts 的 GeneralAuthoringReadiness 和 BundleAssetOperationRequest 前端类型。后台共享 schema 与内部服务保留。
- runtime_capability_catalog_policy.json 中旧 frontend_navigation/agent_admin.ai_create 是目录策略记录，不是入口链接；遵守不改运行时，本次保留记录。

### 全仓扫描补充（含 frontend/tests）

- 删除 `frontend/tests/e2e/ai-create-busy-feedback.spec.ts`：4 个用例仅验证已删消息接口和旧页面；指定调用范围无调用方。
- 删除 `frontend/tests/e2e/skill-platform-ppi-table-batch-smoke.spec.ts`：仅通过旧页面创建已退场的临床表格包；指定调用范围无调用方，不改现行表格批量派生。
- 更新 `frontend/tests/e2e/capability-center.spec.ts`：保留能力库/导入/导航覆盖，mock 编辑入口改表单，首页只剩三个入口、没有专业模式。调用方 `frontend/playwright.capability-center.config.ts` 保留。遵守不启动服务，本次不运行 E2E。

- `_public_authoring_payload` 与 `_PRIVATE_AUTHORING_FIELDS` 只供已删 draft/request HTTP 投影使用，全仓无其他生产调用，删除及对应单测；会话共享错误映射保留。

### 实际验证与剩余引用（2026-10-18）

- 删除共 36 个文件、15 个 HTTP 接口；新增一个 GET 307 兼容路由及其 5 例测试。删除路径见 PR 改动；验证以合并前离线验收为准。
- 前端实际命令：`npm run test:authoring-forms`（8/8 文件、214/214 个 node:test 用例）；`npm run test:workflow`（51/51 文件）；`npm run test:capability-center`（20/20 文件）；`node --import tsx src/components/layout/page-scroll-layout.test.ts`；`node node_modules/typescript/bin/tsc --noEmit --incremental false`。均通过。
- 沙箱禁止 tsx CLI 的 IPC，以上 npm 命令通过临时 `npm_config_script_shell=/tmp/retire-shell` 仅将命令开头的 tsx 替换为 `node --import tsx`；测试内容不变。原始未加适配的 npm 命令因 IPC 权限失败，不记通过。
- 后端从工作区根目录带 `PYTHONPATH=backend:.` 顺序检查 75 个直接引用相关模块（含 main/schema）的单测模块。标准测试引导受沙箱端口/PostgreSQL 限制，无法完成；无 PG/Redis 集成通过结论。
- 补充离线命令：`PYTHONPATH=backend:. PYTHONPYCACHEPREFIX=/tmp/retire-pycache backend/.venv/bin/python /tmp/retire-backend-tests.py`（另两次通过 RETIRE_TEST_LIST/RETIRE_RESULTS 指定追加或重跑模块；按模块取最后结果）。临时 harness 保留仓库测试隔离、跳过启动时 DB 建表、真实连接立即失败、禁止 Redis 启动；仅把测试内 tsx 子进程换成 node --import tsx。
- 离线合计 1505 次测试执行：1426 通过、31 断言失败、48 测试错误，另 21 类初始化错误（错误合计 69），0 跳过。错误类型为 40 OperationalError、23 DeepAgentError、3 DraftStoreUnavailable、StopIteration/KeyError/PermissionError 各 1；PermissionError 为本任务禁止访问受限文件的保护触发。不可将所有失败归因于数据库，也不把这些模块记通过。
- 本次核心共享链路离线通过：general_authoring_api 20、general_authoring_service 22、capability_library_service 26、continue_edit_form_entry 8、general_authoring_session 61、general_authoring_workflow_v2 162、skill_brief 23、entry_audit_studio_frontend 1。未改运行时来修复扩展测试失败。
- 全仓再查四个名称（排除环境/密钥目录、依赖、构建目录与本地存储）：ai-create 出现在 57 个文件，三个已删组件名分别在 18/6/8 个文件。生产源码内只有重定向测试显式引用旧 URL；旧 URL 的 GET 兼容路由通过目录名保留。其它均为历史文档、旧报告、非生产浏览器验证片段、本清单和验证记录，不是运行入口。详细路径全部保存在验证 JSON；frontend/tests 已无旧 URL。
- 扩展查询 ai_create：product-capabilities.test.ts 仅断言旧注册项不存在；runtime_capability_catalog_policy.json 保留旧目录策略记录（无页面/链接，遵守不改运行时）。
- `git diff --check` 通过；未启动应用或基础服务，未连远程机器，未做 Git 写操作。未执行浏览器 E2E。
- 结论：退场改动已完成；前端验收通过。后端完整验收 **NOT READY**，需在可用的隔离 PG/Redis 测试环境重跑并核对扩展检查失败。


## 2026-10-18 S9：旧病历质控残留退场

- **Now / 已删除**：0519 结果专用归一化策略及其两处外部 facade 调用；0603 的适配器投影、LLM 预算/mock/专属格式回退、结构化 schema、3 份提示词、GraphState 字段、前端结果面板/运行分支/识别 API；`qc_report/` 全部 5 个模块及上述退场能力的 6 份专属测试。`qc_report/` 已无现行生产调用方，不保留历史报告兼容链。
- **验收切换**：部署档案、院内验收与回归脚本从交付包 `content_release.package` ZIP 的 `manifest.json` 读取技能/工作流；不按编号或种子包名指定必验技能。普通技能检查发布与运行状态；外部接口仅验显式声明且确在内容清单中的技能。缺少清单给出中文“未验收任何技能”提示，不恢复旧默认。
- **保留原因**：`graph/evidence_utils.py` 仍被 `skill_runtime/artifacts.py`、`qc_verifier/rule_gate.py`、`common_result_exit_service.py`、`knowledge_source_projection_service.py` 调用；`graph/nodes/generate_artifact_from_blueprint.py` 仍被 `api/v1/skills.py` 的两个产物入口调用，故连同其 `GraphState` 类型与包初始化文件保留。现行通用证据/产物能力没有替代方，不能随旧质控删除。
- **目录历史**：`chart_qc_0603_v1` / `run_chart_qc_0603` 已在现有 `REMOVED_CODE_KEYS` 登记，生成策略中均为 `excluded`；冻结快照保留作审计，不重新登记或改写历史。能力目录相关测试通过。
- **Later**：在允许数据库/Redis 连接的环境补跑受阻集成测试；本次没有启动服务、连接远程、修改数据或执行 Git 写操作。**Not needed**：新建技能、业务路由、重建能力目录快照、迁移现行 graph 共享部件。

逐文件说明、实际测试命令与环境限制见 [S9 实施报告](s9-implementation-report-2026-10-18.md)。指定的 `now-dev-plan-2026-10-17.md` 及“补充（10-17，改写指导文档时发现）”小节在本次基线不存在，范围依本次已确认任务执行。

## 2026-10-18：长文档逐段整理与表单入口

- 删除 `qualify_parent` 及其“个别段未完成就把整次改为 failed”的调用和旧断言；正常完成汇总/导出的运行沿用 `success`，覆盖缺口保留在 `completion.partial`、`needs_manual` 和既有 `completed_with_failures` 批量语义中。
- 删除原文只按 ID 比对、全部缺口挂第 1 段的实现；投影策略明确排除的页眉页脚等单列说明，其余缺失原文按物理页归到邻近段，保留单元编号、页码和人工核对说明，不能据此声称精确归属或全文穷尽。
- 删除 brief 独占的内联单段规格，改用 `document_section_candidate` 纯函数；原 brief 入口保留确认门禁并调用同一函数，表单 document 类型直接复用。
- 保留单段技能、现有逐段工作流模板/冻结身份/逐行依据核对/补跑机制及 xlsx 导出；这些是当前入口的实际执行与证据基础。保留旧冻结账本缺少页码时的缺口展示，防止既有结果静默丢失说明；没有迁移或改写既有运行。
- 保留 material/table/encounter、七栏表单和现有发布门禁；未恢复对话创建入口，未增加业务规则、运行时或服务。

- 结果读取不再用当前切段元数据重新要求旧结果哈希相等，改为核验已冻结账本完整哈希与当前规范源身份，避免新增展示字段使旧结果不可读；执行时的身份漂移门禁保持。

## 2026-10-18 批量提速第一刀

- 删除：表格的默认并发 3/1、病历独立的 `ENCOUNTER_BATCH_CONCURRENCY` 及默认 4、worker 固定 4 槽；三处统一读取后端 `execution_settings.batch_concurrency()`，环境变量 `BATCH_CONCURRENCY` 默认 6，合法范围 1–8。部署时旧环境变量需改名；不再保留独立覆盖入口。
- 删除：迭代硬上限 4、表格校验上限 4 和表格特例上限 60；统一硬上限 8。保留流程中显式声明及运行已冻结的并发，避免修改既有执行语义。
- 删除：工具调用 HTTP 流在完整缓冲后访问 `resp.text` 的读取路径；替换为逐行读取，`LLM_STREAM_CONTENT_IDLE_SECONDS` 默认 20 秒无内容增量即关闭并沿现有有界重试链立即重试，心跳不续期。
- 保留：非流式调用、工具参数原子校验、额度门禁、重试次数与预算限制、写操作串行约束、两类批量的线程池子运行路径。子运行不占 arq 独立槽位，worker 槽位同步使用共享设置即可。
- 扩展：空结束原因且已见结束标志的未完成参数 JSON 归入上游截断，沿用小批提交提示；合法参数不受影响。审计沿用 `generation_params_json.stream_timing`，记录 `first_content_ms`（请求开始至首内容增量）与 `max_content_gap_ms`（包括末尾停滞），不新建表。

- 前端同步退场：删除选择表格审核技能时强制覆盖并发为 3 的逻辑，保留后端生成或流程显式声明的值；编辑器上限改读后端目录，删除固定上限 4，同步目录测试快照。

## 2026-10-18 批量提速第二刀：压缩逐项提交

- 删除普通表格逐项和单检查包中 columns、单对象 object_id 必填的旧约束，以及对象依据必须由模型重复抄写全文的说明；以补全和单元格引用替代。
- 检索及章节原文在表格模型视图中改为运行内短别名，删除重复传回长引用编号的要求；别名只在内存中还原，不进入封存结果。
- 保留显式 object_id、columns、source_ref 与逐字 quote 写法，按本次兼容要求仍走同一校验链；保留原始引用编号、送达窗口、对象归属、权限及封存校验，审计和展示仍使用原编号与原文。
- 保留未声明固定栏目的通用整理首次 columns 必填：平台没有合同就不能猜栏目；多对象提交仍须显式 object_id，歧义单元格列名须改用 c 编号或行列定位。

## 2026-10-18：表格批量入口随单对象改版复用流程

- 删除：改版发布仅按新草稿编号找入口、找不到就另建批量流程的旧分支；保留原运行时的改版路径所继承的旧入口引用（含版本包元数据镜像）也一并清除。
- 替代：草稿记录准确基线版本，发布沿基线找已有入口，调用正式流程版本接口；入口记录其对应的单对象版本。连续改版与发布重试继续使用同一流程。
- 保留：首次发布创建流程；内容发布按导出图安装及升级，通过安装方单对象版本重新绑定并记录入口。版本祖先编号和入口单对象编号属于本机生命周期信息，不参与跨环境内容哈希。
- 不迁移、不删除：已存在的重复流程、旧流程版本与历史数据；按本次明确范围，只修正后续版本关系。

## 2026-10-18：检查结果通用展示规矩（本工作区）

- 删除 `run-skill-artifacts.ts` 的 `visibleCheckCells`；三个检查报告和表格汇总的逐项结果统一经过 `resultVisibility`，不再各自决定正常项是否展开。
- 删除 `CheckRunnerReport` 随 `result_scope=all` 全列原始条目的分支、病历台账按固定状态决定隐藏的分支、表格汇总重复的逐项渲染分支；由合同 `display.shown/counts` 控制。正常项默认只计数，显式勾选后可列出。
- 删除病历报告文本中默认逐条展开正常项/不适用项、逐条列范围外对象名的路径；保留问题、需人工、没查成及各状态计数。病历运行列表删除写死的临床待审核文案，展示保存结果计算的问题数。
- 保留三类合同的原始 `cells/items/ledger`、依据校验、覆盖分母、内部完成度汇总及检查器 `result_scope` 执行协议：它们负责执行与追溯，展示规矩不改变执行账本。
- 保留展开式原文事实目录、逐项出处入口和覆盖诊断：它们是核对来源与未查范围的入口，不是默认详列正常检查结论。旧结果缺少 `display` 时走统一默认，不保留旧的默认全列语义。
- 保留纯文字输出原有合同；有明确检查项的材料技能仅显式加入展示说明，不迁移运行轨。导入技能“沿用原运行配置”不新增表单勾选。
- 删除结构化检查报告之后重复渲染全量依据面板的入口（正常项会在这里再次出现）；问题条目内仍可展开依据，纯文字回答的依据面板保留。病历批量汇总中的问题列表也通过通用函数；逐份执行状态和覆盖诊断保留。

## 2026-10-18：长文档逐段整理四处显示修正

- 删除段名仅依赖检索命中标题的路径；改从知识库显示名、原文件名、文档编号顺序取值，汇总中的“来源文档”和 Excel 同步展示。
- 删除只展示未覆盖块编号、Excel 整段状态被“需人工”覆盖的旧呈现；保留块编号用于追溯，并附物理页码和最多 80 字的原文开头。缺失投影块的片段从同一解析版本、经哈希校验的 IR 取得，未交付窗口单独列明。
- 删除与已核对行出处重复的正文尾注；仅匹配尾部书名、页码与该行依据相同且去除后仍有正文的情况，保留出处格、原文引文、来源范围和模型判断。
- 保留“完整交付＋模型无条目声明＋检查范围”的空段合同；可读范围无条目与真实结构缺口分别展示，真实缺口仍需人工核对，不以零行推断无条目。不改业务规则、运行时、发布门或历史运行数据；旧冻结结果缺少片段时明确提示无法提供，不伪造原文。


## 2026-10-18：A1 第 6 轮重试额度与引用编号修复

- 删除/替换：传输切断或超时后对同一请求再次预占循环、病历材料和共享池输入额度的路径；改为复用原预占，最终成功按返回用量结算，全部失败保留一次估算。
- 删除/替换：编号还原仅查短别名的分支；补充本次已实际交付原编号加 `r_` 的精确映射。压缩投影同步替换 `unit_id` 中重复的原编号，避免引用长编号与短别名并存。
- 保留：正常多轮和独立调用的原计量方式、每次传输尝试的次数及审计、时间/单次容量限制，以及逐字引用、已交付范围和来源身份核验；它们仍承担各自的额度与证据约束。持久化原编号和非压缩协议保留，短别名仅用于模型传输；`source_chunk_id` / `chunk_id` 是读工具的独立定位编号，保留以免破坏补读。


## 2026-10-18：A1 第 7 轮引文纠正与累计额度预警

- 删除/替换：引文逐字核验失败后一律只给“不可拼接/改变项号”提示的路径；有足够相似内容时，改为在同编号、已授权且实际交付的连续范围内给出最多 240 字原文及首个差异字位置。完全找不到相近片段时保留原回执，因为宿主不能替模型编造出处。
- 删除/替换：只看单次请求的 65% 提醒条件；同时比较累计已计费输入加现有收尾预留与累计上限的 65%，沿用先提交、暂停续读的入口。
- 删除/替换：达到压缩触发条件后立即改写历史的路径；先构造候选，节省量须大于最近一次有效缓存命中比例估算的失效代价。无统计时节省须超过 30%；工具列表或历史已经变化导致缓存失效时不重复计失效代价。被跳过的候选不修改原消息、送达哈希或压缩审计。
- 保留：原有核验分支及逐字匹配条件、来源权限/哈希/交付窗口/检查项范围、一次纠正上限、完整宿主原文、工具消息配对，以及现有额度计量和收尾限制；相似匹配仅生成纠正建议，不接受错误引文。保留原压缩候选规则，避免删除仍需提交的最新原文；不引入业务规则、不修改历史数据。

## 2026-10-19：全文检索等价索引预筛

- 删除/替换：对可证明索引覆盖的纯中文 LIKE 模式，无条件把整个资料范围送入 `scoped` 正文 lower/LIKE/多次 unnest 的入口；改由独立 MATERIALIZED GIN 超集、标题候选与未被索引覆盖的正文兜底合并后进入同一套评分 SQL。标题先去重再转小写，避免按切片重复规范化。
- 保留：原入围查询（包括单字前缀）、标题文档频率、粗排上限、浮点评分、标题窗口、排序及所有权限/版本/生命周期限制，保证本次不引入检索策略变化。
- 保留：英文词内子串、标点、混合字符、单字等无法证明安全的模式沿用范围扫描；分析器版本不明或正文未完整包含在已索引 search_text 中的行保留原 LIKE 检查，防止漏候选。章节上下文增强文本通过精确包含检查证明正文覆盖；不以字段相等作为唯一证明。
- 旧 `scoped` SQL 仅冻结在测试 fixture 中作为等价性对照；生产只保留一套评分实现。未新增索引、迁移、服务、业务词表或单字入围政策。

## 2026-10-19：全文检索第 2 轮冗余单字入围退场

- 删除/替换：完整评分词项直接生成 `admission_query`、标题频率筛选为空时恢复完整评分 query 的旧路径；改为只从独立入围词项生成，避免已剔除单字再次独立入围。同一函数的无 LIKE/patient_record FTS 判断同步接入，生产不保留旧政策开关。
- 保留：完整原 query 的评分词项、孤立及纯单字、字母数字词、标题/正文 LIKE 入口、标题文档频率、粗排上限、排序、权限/版本/生命周期和截止。普通中文主 LIKE 已排除单字；英文词内子串等不可证明安全的模式继续范围扫描，防止丢失 LIKE 召回。
- 保留：第 1 轮索引预筛及未索引正文兜底、只读 benchmark 和旧 SQL 测试 fixture。fixture 仅验证同一入围政策下预筛与范围扫描等价，新增测试单独固定本轮有意删除的候选；不保留第二套生产评分实现。不增加词表、索引、迁移或服务。

## 2026-10-19：全文检索第 3 轮候选回表

- 删除/替换：标题候选对全范围做 Hash Semi Join、候选与全范围正文规范化结果做普通 JOIN、精排再次从全范围取行的路径；改为命中文档驱动标题取片，以及候选/粗排编号驱动带 `OFFSET 0` 屏障的主键回表。范围成员校验在候选回表之后，正文规范化在成员校验之后。
- 删除/替换：未索引正文兜底直接按范围三元组展开并检查正文的入口；改为先筛同 source_scope 中“分析器版本未知/不同，或 search_text 与 chunk_text 不相等”的保守编号集合，再主键回表及验证范围。排除已有 GIN/标题编号后，仅对这些异常候选保留原精确包含/LIKE 检查，避免章节增强行全部进入正文规范化。仍需扫描等值关系，无法保证异常集合很小；现有元数据无法廉价证明正文覆盖，因此未完全取消 position，不能声称全部固定开销已消失。
- 保留：一次只取 doc_id/doc_title 的范围标题扫描、同文档多个标题的集合语义、完整范围/生命周期约束、入围政策、评分和排序；非纯中文安全模式继续原范围入口，防止丢失词内子串等召回。第 2 轮 SQL 只冻结于测试 fixture 作对照，无第二套生产实现或策略开关。
- 删除/替换：benchmark 查询不存在的 kb_documents.id；统一用 doc_id。命令行文件参数展开用户目录，保留 v1 JSON 与只读事务；未创建输出目录、数据库迁移、索引、服务或缓存。

## 2026-10-19：全文检索第 4 轮范围集合重复计算退场

- 删除/替换：安全中文索引预筛路径中，在标题、候选回表和精排各自展开范围数组的方式。KB 三元组、二元组、生命周期、legacy 和全版本范围统一生成唯一的 `scope_keys MATERIALIZED` 小集合；标题与兜底从键集合驱动窄扫描，候选主键回表后显式 JOIN 校验，重叠授权通过候选编号去重。精排复用已获准的 coarse 编号，不再重复校验同一快照的范围。
- 删除：第 3 轮全 source_scope 的 `fallback_ids` 异常编号扫描，以及随后逐异常编号主键回表的路径。改为范围驱动的 `possible_unindexed`，只传递编号、分析器版本和正文覆盖判定需要的两列文本，先排除 GIN/标题编号，再做原 CASE 包含/LIKE 判定；不把全范围正文统一 lower/拼接。
- 删除/替换：小表必须自然选择 GIN 的测试及其 5000 条背景数据。改为测试保存点内 `SET LOCAL enable_seqscan=off` 验证索引可用性，随后回滚到保存点恢复设置。
- 保留：第 2 轮 SQL fixture 和范围扫描 fixture，仅作测试对照；原入围、LIKE 兜底、评分、排序、权限和生命周期语义。英文、混合字符、单字等非索引预筛路径继续原读取形状，避免扩大本轮性能改动。原始第 2/3 轮执行计划及实施记录作为证据保留。
- 保留限制：当前没有可信正文覆盖元数据，兜底仍需文本等值/包含判断；未新增索引、迁移、服务或全局配置。本沙箱不能访问本机 PG，300ms 兜底目标、40 题等价性及用户报告的单字符召回失败尚未完成真实数据库验收。

## 2026-10-19：全文检索第 5 轮（实测调优）

- 删除/替换：知识库/资料来源全文检索的两套入围读取形状——“纯中文模式走索引预筛”与“英文/数字/通配符模式走全范围 lower/拼接/LIKE”——合并为一套候选驱动读取：GIN 超集（位图读）+ 标题选中文档的切片（doc_id 索引）+ 一次窄顺序扫描（只找索引无法担保的行：正文不在已索引 search_text 中、分析器版本不明、非中文词项用原文大小写超集正则或原 LIKE）。范围成员只用 `scope_keys` 做一次哈希半连接；正文匹配只对候选做。
- 删除/替换：第 4 轮按键逐行回表的兜底（`possible_unindexed`/`candidate_rows` 主键回表）、候选编号去重 CTE、匹配阶段每行多次 unnest 子计划与 lower 拼接、粗排排序键中每行一次的 frequencies 子查询；改为每行一次性逐词 strpos/正则标志、一次 detoast，标题稀有度按同序浮点相加（逐位相同）。入围 tsquery 改为按 GIN 编号判断，仅在命中词项的行填不满粗排上限时才读取。
- 删除：测试 fixture `lexical_scope_scan.sql`、`lexical_round2_admission.sql` 及其按片段拼接的第 2 轮/范围扫描对照；改为单一冻结 fixture `lexical_scope_scan_reference.sql`（HEAD 原全范围读取 + 第 2 轮入围政策），所有 PG 等价测试都对照它。
- 保留：入围政策（第 2 轮）、标题文档频率规则、粗排上限 1024、评分公式与浮点、标题前两项窗口、最终排序、权限/版本/生命周期；单字查询与 patient_record 读取形状不变。未新增索引、迁移、服务、缓存、全局配置或业务词表。
- 保留限制：仍有两次窄全范围读取（按键取标题、找未覆盖正文/非中文词项的顺序扫描），因为没有持久化的“正文已被索引覆盖”标记，也没有包含标题的索引；去掉它们需要迁移，本轮不做。

## 2026-10-19：全文检索第 7 轮固定开销退场（新增列与在线索引）

- 删除/替换：每次查询对全范围逐行 position(chunk_text IN search_text) 找“正文未被索引覆盖”的行，改为读新列 `lexical_body_in_search`（触发器维护，空值退回原判定）及其部分索引；scope_titles 每键回表读全部切片，改为覆盖索引纯索引读取（超长标题单独读）；不开 facet 时把“只被入围 tsquery 命中”的行随候选一起读出解压，改为只在粗排尾部需要时按编号读取。
- 保留：入围政策、评分、排序、权限/版本/生命周期；facet 读取形状；含英文/数字词项时的原文正则扫描。只新增可空列、函数、触发器和三个 CONCURRENTLY 索引，不删不改已有列与数据；存量由 `scripts/backfill_lexical_body_flag.py` 分批回填，可中断重跑。推荐先跑脚本再部署代码；先部署代码也不出错（列或覆盖索引不存在时自动退回原判定，进程内缓存，缺失时每 60 秒复查）。
- 评审修复：覆盖索引 `idx_retrieval_chunks_doc_title_cover` / `idx_retrieval_chunks_doc_long_title`（只限标题长度、可能阻断写入）由 `idx_retrieval_chunks_title_cover` / `idx_retrieval_chunks_title_overflow`（按整个条目长度划分）取代；旧两个只在本机 midcopy 建过，已删除，未进入任何部署。列存在缓存改为按库与会话身份、不缓存含写入的事务；孤立单字判断改为与分析器同样的 NFKC 归一化。

## 2026-10-20：全文检索范围成员哈希比对

- 删除：keyed KB 路径中候选与 admission 尾部的相关 `EXISTS + kind OR` 成员判断、`scope_conditions/scope_condition` 生成器，以及 `scope_keys` 中只供旧判断使用的 kind/版本/生命周期列。生产只保留可哈希的等值成员判断。
- 删除/替换：标题逐范围键执行 kind OR 的路径；按去重 doc_id 驱动原有窄索引读取，覆盖与 overflow 两段均使用同一成员键判定，保留同文档不同版本标题的集合语义。
- 保留：五类范围、NULL 严格等值与 lifecycle/legacy 的空版本约束、原入围/评分/排序/截止、标题索引和超长条目兜底；非 keyed、单字及 patient_record 读取形状不变。旧 EXISTS/OR 与旧标题读取只在新增测试中冻结，用于结果对照，不是生产备选路径。
- 未新增索引、迁移、服务或业务规则；未改 benchmark 输出。真实 PG 集合、分数及 EXPLAIN 验收仍待可访问本机 PG 的环境执行（本沙箱回环连接返回 EPERM）。

## 2026-10-20 内容发布：管理员确认下线与能力取代

- 删除 `_check_general_install_plan` 中的 `general_skill_implicit_removal_blocked` 一刀切分支；对应测试改为验证真正的复用资产阻断。
- 替代机制：预检列出技能、流程、知识的待下线集合及原因；安装与激活要求 `confirmed_removals` 精确匹配，继续复用 `_removal_blockers` 和既有 removals 执行路径。
- 被取代的在管能力不再经过普通下线的直接归档/取消发布 SQL；统一调用 lifecycle 归档，保留其版本发布标记以供 lifecycle 撤销恢复；同事务禁用受管记录。
- 保留普通下线、发布验证、维护窗口、备份恢复及 reconcile：这些仍是实际执行和恢复入口；完整数据库恢复负责还原普通下线的版本、知识和受管状态。
- 保留 lifecycle 默认自行提交的行为供原调用者使用；内容发布显式关闭自行提交，并记录归档前的生命周期、市场入口和定时任务状态，供撤销恢复。
- 同批下线的流程与子能力之间的引用不再误报为包外依赖；仍拦截真正的外部使用和复用资产下线。
- 环境标识、发布包格式、打包侧和知识复用策略未改；目标管理员的决定只记在目标部署记录、激活快照和回执中。


## 内容发布下线/取代补修（2026-10-20）

- 删除：仅在下线分支内执行的技能/流程引用查询实现，改为与取代校验共用 `_skill_reference_blocker`，避免不在管取代对象漏检；同时删除预检对可由同批取代选择解决的引用阻断的一刀切失败分支，逐项阻断展示和安装/激活查库门禁继续有效。
- 删除：把缺失 `removals` 当成已检查空清单的投影、确认错误只给文字而保留旧清单的页面行为，以及取代归档固定使用部署创建者的署名；分别改为旧部署补预检入口、最新清单清勾重确认、执行激活的管理员署名。
- 保留：既有预检/安装/激活接口、已完成安装与验证、备份/维护状态、引用 SQL 的编译 JSON LIKE 语义，以及服务调用未提供激活者时的创建者/system 兜底；原因是本轮只补目标安全校验与可继续确认的交互，不新增依赖解析或部署/恢复协议，不重装旧部署。

## 2026-10-20：内容安装检索探针等待索引任务

- 删除/替换：知识安装后只凭文档的可检索状态放行探针的路径；安装将现有入库任务的 `request_id` 写入资产引用，reconcile 先检查该任务回执，只有 `success` 才进入原有文档就绪检查与探针。`queued/running`、未成功或回执尚不可用时保持 `indexing`，不计安装失败；任务 `failed` 报 `content_kb_index_failed`。
- 保留：已有资产不需新入库时的文档就绪检查（有当前入库请求时仍先等待该请求）、索引成功后探针未命中的 `content_kb_probe_no_match`、generation/owner 门禁、现有 lease/reconcile 调度与知识原文核验；它们分别负责复用、真实检索失败、并发归属、等待推进及来源保真。
- 未新增表、睡眠或调度机制；未改发布包格式、检索、下线/取代和入库策略。新增离线回归登记在普通能力安装组，并纳入现有无服务离线命令。

## 2026-10-20：窄扫描范围预筛与内容发布证明纠错

- 删除/替换：小范围 keyed KB 窄扫描仅按 source_scope 过滤、再到候选外层判断范围的读取方式；去重文档数不超过 32 时先以 scope_keys 的 doc_id 做半连接预筛，外层五类精确成员判断继续保留。大范围保持原 SQL，避免整库新增半连接成本；32 是保守启用上限，真实性能仍需 PG 实测。严格 NULL 等值语义、入围、评分、排序和时限不变；标题读取已有按文档索引路径，非 keyed 路径保留。
- 删除/替换：检索失败或超时的空候选被当成 content_kb_probe_no_match 的路径；只有 retrieval_status=complete 且未超时才判断命中，否则报可重试 content_kb_probe_failed，并记录 deadline_stage。成功检索确实未命中的修复要求保留。
- 删除/替换：仅凭 success 与提交凭证接受试跑证明的路径；逐项账本、表格批量报告及其子运行的未检查项均阻止验证，明确报告数量并要求重跑。凭证完整性、版本/材料绑定和需人工核对这一有效结论继续保留。
- 未新增表、配置、索引、业务规则或运行时机制；未改发布包、下线/取代逻辑。旧窄扫描仅在等价性测试中冻结作对照，不保留生产备选路径。

## 2026-10-20：小范围全文候选读取与词法复用

- 删除/替换：不超过 32 份去重文档的 keyed KB 查询中，全库 GIN 产生 gin_ids、admission_ids、admission_title_ids 后再过滤范围的路径；改为先按 scope_keys.doc_id 物化索引判断所需的三列，再执行相同 tsquery。候选正文按已命中 id 读取，五类精确成员判断、分数、排序、NULL 语义和 3.5 秒时限保留。超过 32 份及非 keyed 路径保留原读取方式，避免改变整库路径。
- 删除/替换：LinearRAG 建立词法安全网后在同次回退中重复执行相同词法读取；只在这一次包装器调用内复用成功的原始候选（含成功空集合），异常/部分结果不缓存。融合、来源资格前后复核及 enrichment 保留，避免改变召回与交付安全；并行和串行是互斥分支，均通过同一读取函数执行。
- 删除/替换：filter_default_doc_ids 的整行 to_jsonb 和 source_state 包装兼容读取；改取 doc_id、source_version_state、default_retrieval_excluded，保留缺失文档、历史授权、NULL/布尔及去重顺序语义。旧 SQL 仅保留在等价性测试作对照。
- 不新增表、配置、索引、服务或业务规则；内容发布、技能和模型调用代码未修改。只读影子基准逐题调用 admin_diagnostic 网关，记录耗时、状态、超时、候选顺序与分数，并可离线比较。中间机 p95 指标须由影子基准确认，不以本机耗时代替。


## 2026-10-20 病历能力创建、核对与固定批量接线

- 删除：`TrialCompare.publishError` 中无法覆盖后端 `message_zh` 的病历原因码内联文案表，统一消费后端发布错误映射。
- 删除：`assert_template_selection` 读取常量决定模板成员保存/试跑权限的旧判断；改为精确模板版本、变体的实时目录验收判定，不再保留第二套转正开关。
- 删除：创建页覆盖后端原因的统一“当前选择的处理方式暂不可用”文案；显示目录对应的验收、功能配置或权限原因。
- 保留：`CHECK_ONE_RECORD_STATUS='trial'` 及模板/材料的旧 catalog payload 构建字段。实际目录会覆盖其状态和可用性；改变常量仍不能伪造真实验收。相关读取点见验收说明。
- 保留：`general_authoring_session_service.run_turn` 的 batch 分支。`api/v1/general_authoring.py` 的 `POST /sessions`、`POST /sessions/{session_id}/turns` 仍是实际调用方，`skill_brief` 仍声明 batch 选择；本次不能把它标为零引用删除。新发布钩子与该分支复用 `build_batch_candidate`，没有复制固定流程生成器。退场条件：会话 API 的 batch 调用方另行退场后同步移除分支。
- 保留：已有批准判定、审计、管理员试跑与发布限制、固定流程只读编辑器和表格批量生成器；病历处理第4项、跨环境内容发布保持原边界。

## 2026-10-20：病历批量草稿在单份发布提交后生成

- 删除：`publish_version` 事务内的病历批量生成调用，以及发布接口仅从事务内生成结果读取链接的旧路径；普通发布、编辑器保存并发布两个入口均先提交单份发布，再用独立事务尝试生成，失败只返回中文原因与补生成提示。
- 替换：创建页只展示成功链接的行为；生成失败显示原因并提供「生成批量草稿」，已发布病历版本的能力详情也提供补生成或已有链接。补生成接口按源版本加锁，复用确定性草稿标识和持久链接，重复请求返回已有草稿。
- 保留：固定流程生成器、所有者归属、结构条件、批准规则、证明归属、编译与运行策略；它们仍负责真实生成及执行边界。保留内部发布函数本身的事务归属，不在服务层自行提交。
- 后续记录（本次不改）：`materialize_table_batch_after_publish` 仍位于发布事务内，同样调用 `apply_general_workflow_v2_draft` / 依赖冻结链，存在同类事务耦合风险；本次未在真实 PG 复现表格问题，不据此改变表格路径。未修改病历处理第4项或验收记录。

## 2026-10-20：发布后病历批量草稿的验收阻断提示与夹具修复

- 删除/替换：批量输入及材料 trial 门禁统一落入“生成服务暂时不可用”的旧提示路径，改为可读的验收中提示；原始异常仍只记服务器日志，依赖、所有者及未知失败的原映射保留。
- 删除/替换：三项真实 PG 批量生成测试默认用成员所有者、只模拟执行器开关的夹具，改为管理员所有者并显式启用目录所需功能配置；新增成员所有者验收前单份发布成功、批量生成及管理员重试仍被拦下的断言。两份测试模块已登记在离线清单的“病历能力创建批准与固定批量发布”组。
- 保留：`list<encounter>` 实时验收门槛、目录可见性、所有者身份、发布先提交及草稿独立事务、`logger.exception`；未修改或伪造目录验收记录，未新增生产执行路径或业务规则。

### 2026-10-20 · 病历处理 NUL 与运行事实就绪（方案第 4 项）

- 删除：`process_batch` 在异常处理外调用 `publish_batch` 的旧路径，改为同一带租约隔离的失败收尾；发布失败沿用 `MAX_RETRIES=2`、`retry_pending` 与既有退避，耗尽后 `failed`，不遗留 `running`。
- 删除：病历运行绑定容忍空目录、空事实代次的旧逻辑，以及前端仅凭“可读”允许检查的判断；改为当前结构完成且匹配的事实已发布，未就绪统一拒绝。批量冻结不再吞掉这一拒绝。
- 保留：原始 OCR/文字层响应产物及其哈希，派生页面在发布边界唯一清理 NUL，页面、内容单元、事实输入与引用校验共用清理后的文字；其它可存的控制字符及原有乱码质量信号不变。
- 保留：原文查阅/问答的可读条件、既有运行的冻结快照与失败记录、手动重试和自动重试次数；本次不改 OCR、不排队等待、不补写旧运行，不做服务启动或远端恢复。

### 2026-10-20 · HIS 原文运行与事实依赖分离

- 删除/替换：`bind_run` 对所有消费者一律要求事实代次的分支；改为读取宿主已冻结且通过既有校验器验证的材料声明，只有明确的 `skill_loop_v1` 非事实材料计划可以绑定无事实版本。声明缺失、无效、默认材料、分类材料和会主动枚举用药的 `bound_document_*` 继续拒绝无事实运行。
- 删除/替换：6 项 HIS 原文读取/刷新测试依赖未声明用途的运行夹具；改用明确的原文计划，断言保留结构且事实代次为空，不伪造发布，不改用药测试的事实夹具。
- 保留：完整且一致的目录、版本/权限/原文可读门禁、冻结运行和原文回执校验；用药工具仍在缺少事实代次时明确拒绝。它们分别保障结构边界、访问权限、历史复现和事实依赖。
- 保留：NUL 清理、失败落库、导入/创建/发布链路、前端和历史聊天行为；本次只修运行绑定的依赖判定，不新增表、服务、配置或业务规则。

### 2026-10-20 · 补充资料分页测试显式声明原文材料

- 删除/替换：补充资料 PDF 分页、未解析缺口与表格行列分页测试中未声明材料用途的技能夹具；仅该测试改用 `skill_loop_v1`、`record.original_pages`、`ledger_mode=not_applicable` 的明确原文计划。测试会改写页面，使原事实代次不再匹配，故不为纯读取分页测试补造无关事实。
- 保留：原有 PDF 页码、未解析缺口、表格续页及单元格定位断言；增加冻结运行不要求事实、事实代次为空且保留结构的断言，并登记到离线验收清单的运行事实就绪组。
- 保留：全部生产代码、默认技能的事实就绪要求及其他补充资料测试夹具；本次未放宽运行门禁，未新增或保留替代生产路径。

### 2026-10-20 · 补充资料分页测试独立 PDF 夹具

- 删除/替换：该测试直接改写主病历首页及其哈希的夹具，以及为此添加的原文专用材料声明和空事实代次断言；改用单独上传的补充 PDF，在其解析页准备“体重60 kg”，不使主病历目录或事实失效。
- 保留：主病历已完成且一致的目录、已发布事实代次及 `structure_id` 断言；保留 PDF 页码、未解析缺口、表格续页和行列定位断言，并核对补充 PDF 正文。生产门禁及其他测试不变。
- 验收登记：沿用 `scripts/acceptance/offline_manifest.json` 中“病历处理NUL清理、发布失败收尾与运行事实就绪”组已登记的同一测试方法，不新增测试入口。

## 2026-10-20：计算缺口重复调用转入病历部分交付

- 删除/替换：计算工具只返回机器缺口码的旧返回分支，保留 `status/missing` 语义并附中文补读、修参或需人工的行动说明；删除病历技能循环在同名同参第5次调用时直接抛错的路径，复用已有受限收尾。
- 替换：缺数据/失败的同参调用从第2次起在结果中提示停止原样重试；同一签名按解析后的参数计数，批量或穿插调用也不能绕过失败次数上限。
- 保留：表格重复读取提醒及第5次转入仅提交收尾的行为；病历 `check_items/v1` 的 common exit、已提交项、引用核验、宿主补缺与完成状态语义，以及非账本病历的 bounded 收尾。非病历、非表格运行原有直接防循环错误仍保留，未扩展其交付合同。
- 保留：计算算法、来源交付校验、原始机器缺口码、身份/权限致命错误；未改检索、模型配置、内容发布或病历入库。
