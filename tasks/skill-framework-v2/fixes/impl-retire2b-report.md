# retire2b 实现报告

日期：2026-10-16。工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-retire2b`；分支：`chore/retire-legacy-batch2b`。

结论：已删除旧审核执行主体与指定 PPI 执行特判，当前通用路径的重点离线回归通过；整体验收仍 **BLOCKED**。2a 所属 API 仍引用已删服务，完整应用导入失败；受硬约束限制，数据库依赖测试与迁移未执行成功。不能据此声明可启动、可发布或全部单测通过。

## 冻结目标与边界

- Now：清除旧审核图、审核入队执行链、旧 PPI 固定流程，保留默认助手、资料问答、工具运行、工作流 v2、检查器、表格/病历批量、病历中心、资料与说明书库、内容发布和定时任务的通用 owner。完成条件按用户原文：依赖证明、指定删除、相关单测和前端验收全部通过。
- Later：2a 删除旧编辑器/页面、旧发布中心与旧报告台账引用；Claude 统一更新架构文档；在允许数据库访问的后续环境中完成数据库依赖验收。
- Not needed：旧产物兼容执行器、占位 shim、PPI 专属模型路由、业务分支替代品、新运行协议、模型调用和基准评测。
- 未做 Git 写操作、数据库查询/写入、服务启动/重启；未访问禁止的配置文件、敏感目录、存储目录或下载目录。测试使用 `/tmp` 的隔离引导屏蔽配置文件加载、数据库连接和网络；没有连接测试数据库。
- 初始已有的 `tasks/skill-framework-v2/retire-inventory-2026-10-16.md` 修改未改动、未计入本报告变更量。
- 已读 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`。本次不创建/接线技能或扩展平台能力；需求、执行轨和删除方案由本次用户指令明确授权，因此没有重复请求确认。库存仅核代码与测试，技能实例以用户给定保留清单为输入，未查询数据库或存储资产。

## 现行路径逐项依赖证明

证明边界：下面是当前代码调用点、导入检查和离线测试，不能替代真实数据库运行或浏览器端到端验收。删除前的 168 项关键契约基线通过；删后相同关键契约继续通过，进一步扩展为 293 项通过。

| 现行路径 | 当前 owner / 调用证据 | 与旧图的关系 |
| --- | --- | --- |
| 默认助手对话 | `backend/app/api/v1/chat.py:1351` → `backend/app/services/agent_runtime_chat_adapter.py:177` | 当前 Agent Runtime 适配器；不调用旧审核工作流。 |
| 资料问答 / 增强核验 | `backend/app/services/source_qa_service.py`、`document_source_json_review_service.py`、`patient_record_sourceqa_enhanced.py`；均单独导入通过 | 原文交付和核验 owner 独立；证据规范化仍用保留的 `graph/evidence_utils.py`。 |
| 模型调工具 | `backend/app/services/general_task_service.py:5243` → `deep_agent_tool_runtime_service.py` 与 `tool_runtime/` | deep_agent + tool_runtime_v1 不经旧图、PPI 固定流程。 |
| 工作流 v2 | `backend/app/services/general_workflow_v2_runtime.py:1274`；13 类基础执行器与文档/表格扩展 | 使用自身调度器；旧 PPI mode 准入、查询分组、提示注入、专属模型、迭代执行钩子已删。 |
| 表格批量（含现行 PPI 基线） | `backend/app/services/user_table_review.py:34`、`backend/app/services/user_table_review.py:132`、`backend/app/services/user_table_review.py:293` → `backend/app/services/check_runner/__init__.py:51` | user_table_review → 固定版本单对象技能/检查器；通用表格分组、计算、交付校验保留。35 项试做/清单/填表离线测试另行通过。 |
| 病历批量 batch_check | `backend/app/services/batch_check_service.py:28`、`backend/app/services/batch_check_service.py:641` → 工作流 v2 / general_task | 不使用 create_review_queued。数据库生命周期验收受限。 |
| 检查器 check_runner | `backend/app/services/check_runner/__init__.py:51`、`backend/app/services/check_runner/__init__.py:279`；cells/report/items 独立 | 删去调用物料函数时旧 generic 开关；未改业务检查项、证据协议或模型策略。 |
| 病历中心：导入、文书整理、事实抽取 | `backend/app/api/v1/patient_records.py:172` → `patient_record_processing.py`、`patient_record_structure.py`、`patient_record_facts.py` | 独立病例文档/事实 owner；没有导入被删图节点。单独导入通过，事实离线测试通过；持久化验收未通过。 |
| 病历中心：工具与报告 | `patient_record_medication_service.py:176`、`patient_record_report_presentation.py`、`tool_runtime/` | 当前报告 owner 独立；旧 review_runs 报告台账由 2a 处理。 |
| 资料库与说明书库 | `library_file_service.py`、`label_library.py`、`api/v1/label_library.py` 单独导入通过 | 删除资料库对 PPI 测试样例的无调用重导出；规则资产结构校验保留，不再加载 PPI 点评引擎。 |
| 内容发布 | `backend/app/services/content_release_service.py:313`；内容发布页面和传输 DOM 单独通过 | 当前通用内容发布入口不执行旧图；旧临床产品/发布元数据仍交 2a 清理，见遗留。 |
| 定时任务 | `backend/app/scheduled_worker.py:23` → `run_skill_sync`（同文件） | 当前通用运行路径；worker 保留当前病历身份、资料问答、KB、内容部署任务，不再注册 run_review_workflow。 |

## 删除项与直接证据

| 删除项 | 因果证据与结果 |
| --- | --- |
| 旧图工作流和节点 | `graph/workflow.py`、`profile_router.py`、取消/进度及全部审核图节点删除；当前入口没有旧图执行依赖。仅保留下节共享文件。 |
| review_service、审核 API、worker | 原 `review_service.py` 3726 行删除；`api/v1/reviews.py` 删除，main 注册和旧 janitor 删除；worker 旧审核 claim/执行/reaper/广播补偿任务移除。 |
| skill_run_router 病历质控 case runner | create_review_queued、case 流式执行、重试、取消、审批、可见性、导出/识别与详情逻辑删除；列表/详情/进度只查 general scope，保留通用 ACL。 |
| medical_strict 执行配置与校验 | schema/service 写入只接受 general_flexible；默认值、Markdown 解析/导入、旧医疗技能构建与医疗硬阈值校验清除；存量旧配置不自动改写成另一执行轨。旧发布/播种文件未改，由 2a 负责。 |
| 旧审核附属执行器 | sandbox_service、旧 skills_runtime pipeline_runner/v2_driver/v2_persistence/dispatch、旧表格包试跑服务、旧审核报告导出器、旧临床外部 adapters 与对应启用 profile 清除。此处的旧 declarative v2 不是 general_workflow_v2。 |
| PPI 物料特判 | table_prescription_material 删除处方还原、ppi/p-cab 分类、ppi_medication_ids 和旧词表 replay；唯一非通用 read_material 调用方删除。保留通用坐标、分组、合并单元格、供药天数计算。 |
| PPI 固定流程及钩子 | ppi_review_content / ppi_review_workflow / ppi_io_control / ppi_reason_cleanup 和相关 projection / evidence_miss_guards 删除；v2 校验、执行器、运行、公开目标、能力目录中的钩子清除。 |
| PPI 引擎资产 | prescription_review_engine/data 下 6 个 ppi_*.yaml 删除；engine.py 不再含 PPI 执行器，仅保留资料库现用结构校验；旧 JSON/表格解析器删除。 |
| 数据库约束 | workflow_iteration_profile_check 去掉旧 PPI profile；按既有 NOT VALID 惯例替换命名约束，拒绝后续旧 profile 写入，不扫描/回放旧运行。skills profile 约束同样限制新写入。未连接数据库验证。 |
| 重建与旧算法 | ppi_0508_asset_rebuild.py、audit_rebuild_ppi_0508_asset.py、_table_supply_days_legacy.py 与调用清除；旧 PPI replay/probe 和旧审核烟测脚本一并删除。 |
| 前端 | ReviewDetailPageView、RunReportTableBatch、旧 TableReviewSummary 及无当前调用的旧审核附属组件删除；通用页面删旧 case/PPI 分支；TableReviewPrepare 只留通用表格/检查器试做；ProductTypeSelector 移除 PPI/SUP 模板。 |
| 测试 | 仅删除已退役能力的测试/分支；混合测试保留通用行为。现行 user_table_review、check_runner 和 workflow v2 回归保留；旧边界开关调用同步到唯一通用物料接口。2a 所属页面/播种/发布测试未代改。 |

## 保留部分及依赖点

- `backend/app/graph/evidence_utils.py`：`backend/app/services/knowledge_source_projection_service.py:72`、`backend/app/services/common_result_exit_service.py:414`、`backend/app/skill_runtime/artifacts.py:9`、`backend/app/qc_verifier/rule_gate.py:12` 使用。保留证据有效性和来源 scope 规范化。
- `backend/app/graph/state.py`：`backend/app/llm/guardrails.py:21`、`backend/app/graph/nodes/generate_artifact_from_blueprint.py:11` 及 qc_report 类型依赖。它是类型声明，没有审核工作流注册。
- `backend/app/graph/nodes/generate_artifact_from_blueprint.py` 与两个空包入口：`backend/app/api/v1/skills.py:1816,2184` 的内容产物导出调用仍存在；因此未删此产物生成函数。
- `table_review_result_contract.py`：保留 GuidelineDelivery、bind_guideline_delivery、render_guideline_passages、协议异常与归一化；`backend/app/services/user_table_review.py:18` 和通用 v2 检索交付需要它们。全部 PPI 判断与内容依赖清除。
- `table_review_service.py`：只保留通用 digest、授权/访问、继续、汇总、取消和活跃判定；`user_table_review.py`、`table_review_entry_service.py`、`run_artifact_service.py` 和通用运行详情使用。
- `table_supply_days.py`、`prescription_review_engine/asset_loader.py`、facts/dimensions 参考资产与 engine 中纯结构校验：通用表格计算、`rule_asset_service.py`、`knowledge_item_service.py`、`knowledge_asset_preflight.py` 使用；不再拥有 PPI 点评执行能力。
- 前端 PdfPageViewer、DocumentSourcePreviewDialog、PlatformContextSection 保留：`LibraryFilePreviewDialog.tsx:34`、`KnowledgeSourcePreviewDialog.tsx:32`、`AnswerSourcesWithReviewPreview.tsx:5` 及当前通用运行页面使用。旧目录名不等于旧审核执行依赖。

## 验证结果与限制

- 改前关键基线：168 项通过；删后关键契约：168 项通过；最终重点集：293 项通过（`/tmp/retire2b_core_final.log`）。
- 检查器试做/清单/填表：35 项离线测试通过（`/tmp/retire2b_trial_offline.log`），PG fixture 明确未纳入这条通过结论。
- 通用外部接口 profile 回归：4 项通过（`/tmp/retire2b_external.log`）。
- 当前路径模块单独导入：23/23 通过；这是模块导入，不是应用启动。
- 扩大后端集：实际运行 1878 项，failures=2, errors=50, skipped=23（`/tmp/retire2b_backend_final.log`）。没有导入失败占位测试；剩余涉及禁止的数据库/测试数据库配置、子进程运行限制，以及禁用数据库后未知子写入终态合同失败。完整测试要求未满足。
- 内容发布/定时任务/资料问答补充集：实际运行 299 项，failures=1, errors=45, skipped=1（`/tmp/retire2b_other.log`）。其中前端子进程失败是 tsx CLI IPC 的 sandbox EPERM；同两份前端测试已改用 node --import tsx 单独执行通过（没有修改测试）。其余数据库依赖未通过。
- 前端表格审核与执行详情：12 份测试文件通过；工作流脚本直接项 49 份通过。后者没有计入脚本末尾跳过的 npm 嵌套套件。另执行内容发布 2 份前端测试通过。证据：`/tmp/retire2b_front_dom_final.log`、`/tmp/retire2b_front_workflow.log`、`/tmp/retire2b_front_content.log`。
- `frontend/node_modules/.bin/tsc --noEmit --incremental false` 通过，最终日志 `/tmp/retire2b_tsc_final.log` 无诊断。
- 全后端源码语法解析和 git diff --check 通过；数据库 DDL 仅静态修改。未跑真实 LLM、未验证持久化运行、未启动完整栈、未宣称端到端通过。
- 测试隔离引导在 `/tmp/retire2b_harness/sitecustomize.py`；命令前缀 `PYTHONPATH=/tmp/retire2b_harness:.:backend PYTHONPYCACHEPREFIX=/tmp/retire2b_pycache backend/.venv/bin/python`。它阻止测试引导自动初始化数据库，也防止 dotenv 读取配置文件；无通过伪装。

## 2a / Claude 必须接续的遗留

1. **应用导入阻塞（2a）**：`backend/app/main.py` 仍注册旧 sandbox 与 skill_normalizer。`api/v1/sandbox.py:13` 引用已删 sandbox_service；`api/v1/skill_normalizer.py:12` → `services/skill_normalizer/dryrun_service.py:13,15,721` 引用已删 reviews schema / review_service。最终 main 导入在旧 sandbox 首先失败，证据 `/tmp/retire2b_main_final.log`。没有为它们添加兼容层。
2. **旧编辑器（2a）**：`api/v1/chart_studio.py:46` 引用已删 table_batch_authoring_readiness_service，`:1503` 的旧单元试跑引用已删图节点；相关旧编辑器/沙箱/发布/播种测试留给 2a。该 API 文件未改。
3. **旧报告台账（2a）**：`services/report_service.py:4,9` 引用已删 review_service/report_export_service；其导出能力只服务旧审核台账。此文件未改。
4. **发布/播种/旧 API 类型（2a）**：`services/bootstrap.py`、`services/skill_normalizer/product_registry_v1.py`、publish_gate/create_skill_from_plan/pipeline 仍有旧 medical_strict、clinical_table_batch 定义。`content_release_service.py:196` 的旧临床产品候选分支、`api/v1/features.py:68` 与配置中的废弃表格 feature flag 也待联动清理。`frontend/src/lib/api.ts` 与 `table-review-types.ts` 仍保留旧审核/旧 PPI 响应类型，按 2a 的 API 清理统一收口，未为此改 api.ts。
5. **原有未接触的隐藏分支问题**：`general_workflow_v2_executors.exec_skill` 中 encounter 子技能继承 runtime_limits 的分支仍引用未导入的 execute/dumps_json；原始源码已有同样引用，未把它扩成此次修复。数据库受限，不能宣称该分支已经真实验证。
6. **数据库依赖验收**：两批测试的数据库相关错误、命名约束升级、病历/表格持久化与取消/继续、发布证明、部署前技能清理，须在允许数据库访问的后续验收中执行。本次不能绕过用户硬约束。
7. **Claude 文档**：以下段落仍描述已删架构或旧 PPI 试点。CLAUDE.md / AGENTS.md 未改；只直接更新了 docs/API_MAPPING_SPEC.md。

## 文档段落与建议改法（交 Claude）

| 文件与段落行号 | 原段落摘记 | 建议改法 |
| --- | --- | --- |
| `CLAUDE.md:40-40` | Pharmacy Review MVP (药学点评系统) — an evidence-constrained medication review system. Uploads patient case PDFs, runs La | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `CLAUDE.md:104-108` | - **Backend:** FastAPI + LangGraph + SQLAlchemy (Python >=3.9) | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `CLAUDE.md:110-110` | ### LangGraph Workflow (backend/app/graph/) | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `CLAUDE.md:112-112` | The review pipeline is a LangGraph StateGraph sharing GraphState (TypedDict in state.py): | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `CLAUDE.md:169-171` | - review_service.py — orchestrates review workflow, SSE streaming | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `AGENTS.md:7-7` | Pharmacy Review MVP (药学点评系统) — an evidence-constrained medication review system. Uploads patient case PDFs, runs La | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `AGENTS.md:137-141` | - **Backend:** FastAPI + LangGraph + SQLAlchemy (Python >=3.9) | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `AGENTS.md:143-143` | ### LangGraph Workflow (backend/app/graph/) | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `AGENTS.md:145-145` | The review pipeline is a LangGraph StateGraph sharing GraphState (TypedDict in state.py): | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `AGENTS.md:202-204` | - review_service.py — orchestrates review workflow, SSE streaming | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `00_READ_FIRST_FOR_CODER_CLAUDE.md:30-32` | authoring/runtime paths are Python-owned, with LangGraph providing the clinical | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `00_READ_FIRST_FOR_CODER_CLAUDE.md:34-41` | bindings, and clinical LangGraph jobs. | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:24-26` | - *Responsibility:* The LangGraph engine that orchestrates tool calls and state management. | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:47-48` | *The LangGraph Execution Engine.* | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:113-116` | current system description in Sections 1-7. Today, LangGraph remains the | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:122-129` | / Clinical LangGraph jobs / Deterministic, evidence-constrained clinical domain workflows invoked as governed jobs, | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/BASELINE.md:36-38` | - FastAPI + LangGraph | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/DEPLOYMENT.md:554-557` | - LLM 调用走 instructor + httpx，超时由 LLM_TIMEOUT_SECONDS 控制（默认 90s）；失败抛错到对应 LangGraph 节点，case 会被标 blocked | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/HANDOFF.md:41-48` | - Orchestration: **LangGraph** | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/HANDOFF.md:63-63` | ## 4. LangGraph 标准节点（Phase 1） | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/LANGGRAPH_APPENDIX_TYPEDDICT_AND_ROUTER.md:1-1` | # LangGraph 附录：State TypedDict + Router Pseudo-code（MVP） | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/LANGGRAPH_APPENDIX_TYPEDDICT_AND_ROUTER.md:161-161` | ## 3) Node Registration Skeleton（LangGraph 伪代码） | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/LANGGRAPH_NODE_SPEC.md:1-1` | # 药学点评 MVP：LangGraph 节点规范（v0.1 草案） | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/LANGGRAPH_NODE_SPEC.md:3-3` | > 目标：定义可落地的 LangGraph 工作流节点、状态对象、路由规则和默认运行参数，用于“病例/PDF输入 → 结构化患者事实 → 规则判定 + 证据检索 → 生成药学点评报告 → 审计落库”的 MVP 闭环。 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/LANGGRAPH_NODE_SPEC.md:44-44` | > 说明：LangGraph 中推荐使用单一 State 在节点间流转；下述字段为 MVP 最小集，可按实现语言映射到 TypedDict/Pydantic/zod。 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/LLM_INTEGRATION_SPEC.md:20-21` | LLM 不直接“读完整病历+完整指南后给答案”，而是嵌入 LangGraph 节点中受控执行。 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:24-26` | - *Responsibility:* The LangGraph engine that orchestrates tool calls and state management. | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:47-48` | *The LangGraph Execution Engine.* | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/PHASE1_PHASE2_MASTER_PLAN.md:54-56` | - FastAPI + LangGraph | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/PHASE1_PHASE2_MASTER_PLAN.md:87-87` | ## 4.2 核心运行流程（LangGraph） | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/PHASE1_PHASE2_MASTER_PLAN.md:183-185` | - 与 LangGraph 主流程协同，不替代主流程 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/PROJECT_STRUCTURE.md:5-147` | │  │  │  ├─ review_service.py | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/PROJECT_STRUCTURE_MVP_MIN.md:99-102` | - 后端：LangGraph 主流程 + 审计落库 + 证据锚点绑定 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/Skill-runtime.md:322-333` | LangGraph 兼容           ✅              ❌      ❌            ✅            ❌ | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/architecture/agent-architecture.md:395-395` | 当前已确定首个真实需求试点为 PPI 表格批量点评，但仍处于 activation blocked：Profile 保持 disabled，Catalog/Detail 代码合并不等于获准生产开放。历史 Chat、Case、Wor | 改成通用 user_table_review 工作流 → 固定版本检查器；业务内容留在技能资产，不再描述平台 PPI 固定流程。 |
| `docs/architecture/architecture-decisions.md:319-319` | 真实 PPI 表格批量业务需求已在 Phase 2 被选定；截至 2026-07-20，当前状态更新为： | 改成通用 user_table_review 工作流 → 固定版本检查器；业务内容留在技能资产，不再描述平台 PPI 固定流程。 |
| `docs/architecture/yxdp2-v2-overview.md:125-125` | 当前已确定首个真实 Agent 产品需求为 PPI 表格批量点评，Catalog/Detail 代码已合并，但 Profile 和默认 Catalog Flag 保持关闭，生产激活仍受结果/证据语义及产品、药师验收门禁约束。其他历 | 改成通用 user_table_review 工作流 → 固定版本检查器；业务内容留在技能资产，不再描述平台 PPI 固定流程。 |
| `docs/bigbrainv1.md:1-16` | pharma-profile: medical_strict | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/bingliv1_skill.md:1-16` | pharma-profile: medical_strict | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/brain1.md:1-15` | pharma-profile: medical_strict | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/chart-qc-0603-medical-record-map-splitting-handoff-2026-06-03.md:52-56` | - 0603 runner：backend/app/graph/nodes/chart_qc_0603.py | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/implementation_plan_patched.md:100-100` | ### Phase 4: 渲染层 dedupe 聚合（review_service.py） | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/implementation_plan_patched.md:102-102` | #### [MODIFY] review_service.py | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/implementation_plan_patched.md:123-128` | / review_service.py / 4 / dedupe_key 聚合渲染 + aggregator_version / | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/skill-deepagents-llmsandbox.md:7-8` | - medical_strict：继续走现有严格 DSL / graph 工作流，禁止 agent runtime 与代码执行 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/skill-deepagents-llmsandbox.md:23-50` | - 保留现有 execution_profile = medical_strict / general_flexible | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/skill-deepagents-llmsandbox.md:88-116` | - medical_strict | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/skill-deepagents-llmsandbox.md:220-238` | - 当 execution_profile="medical_strict" 时，提交 runtime_mode="deep_agent" 直接 400 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/skill-deepagents-llmsandbox.md:267-277` | - v1 不改 medical_strict 的任何执行语义 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/superpowers/plans/2026-04-09-skill-types-v7.md:23-31` | - backend/app/graph/nodes/run_reasoning_units.py:704-719,977-1002 — Propagate rule_ref/reference/source in findings | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/superpowers/plans/2026-04-09-skill-types-v7.md:66-67` | - Modify: backend/app/graph/nodes/run_reasoning_units.py | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/superpowers/plans/2026-04-09-skill-types-v7.md:71-73` | - Modify: backend/app/services/review_service.py | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/投标参数及控标项-Skills能力.md:52-65` | / 3.8 / **LangGraph 工作流编排** / 基于 LangGraph StateGraph 的 DAG 工作流：支持条件路由（blocked/error 分支）、策略审视循环、节点级错误隔离 / ★★★★ / | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/设计方案_部门权限与知识库隔离改造.md:22-22` | 本次改造的目标是用最小的代码变动量覆盖上述三个问题，不触动 LangGraph workflow 核心逻辑、检索栈和 LLM 调用链。 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/设计方案_部门权限与知识库隔离改造.md:28-34` | - review_service.py（报告完成后的审批状态分支） | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/设计方案_部门权限与知识库隔离改造.md:200-200` | review_service.py 中计算 accessible_kb_doc_ids 的位置（当前约 1300-1310 行）： | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/设计方案_部门权限与知识库隔离改造.md:263-263` | **Step 3：review_service.py 报告完成后增加分支** | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/设计方案_部门权限与知识库隔离改造.md:274-277` | # review_service.py - _on_run_finished() 回调 | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/设计方案_部门权限与知识库隔离改造.md:355-369` | / services/review_service.py / 修改 / 传入 department；_on_run_finished 写 approval_status / | 移到历史设计档案；当前说明改为默认助手/工具运行、工作流 v2、检查器及各域服务，删旧审核 API/节点与执行配置。 |
| `docs/skill-authoring/PPI_V2_WALKTHROUGH.md:3-40,54-73` | 仍以旧 bundle-local PPI 资产和 SQLite 工具链充当当前 walkthrough。 | 按用户保留清单重写为当前工作流/检查器示例；旧资产路径本次未读取，不声称它们已物理删除。 |

## 变更量及逐文件删除清单

- 本批跟踪文件：316 个；新增 606 行，删除 92,584 行，净减少 91,978 行。按 Git numstat 统计，排除用户已有的 inventory 修改与本报告。
- 整文件删除 192 个；其余 124 个为局部删除/必要联动。下面逐项给出文件删除量；测试、脚本与 UI 都纳入统计。

| 文件 | 新增行 | 删除行 | 状态 / 删除依据 |
| --- | ---: | ---: | --- |
| `backend/app/api/v1/reviews.py` | 0 | 422 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/api/v1/skill_runs.py` | 0 | 511 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/core/database_pg.py` | 18 | 15 | 局部修改；命名约束与默认执行配置更新，未执行数据库 |
| `backend/app/external/adapters.py` | 0 | 334 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/external/projection.py` | 1 | 15 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/graph/cancellation.py` | 0 | 9 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/domain_profile.py` | 0 | 158 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/id_utils.py` | 0 | 73 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/_unit_lineage.py` | 0 | 60 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/aggregate_findings.py` | 0 | 748 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/assess_findings_with_llm.py` | 0 | 993 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/audit_persist.py` | 0 | 124 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/bind_evidence.py` | 0 | 119 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/build_document_sections.py` | 0 | 195 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/build_extension_facts.py` | 0 | 362 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/build_report_inputs.py` | 0 | 29 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/chart_qc_0603.py` | 0 | 3297 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/chart_qc_json_parser.py` | 0 | 143 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/checkpoint_evidence_selector.py` | 0 | 492 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/chunk_and_index.py` | 0 | 36 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/compile_chart_qc_report.py` | 0 | 74 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/derive_skill_views.py` | 0 | 318 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/evaluate_catalog_shadow.py` | 0 | 60 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/extract_clinical_facts_v1.py` | 0 | 331 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/extract_patient_facts.py` | 0 | 2024 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/extract_table_facts.py` | 0 | 66 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/finalize_run.py` | 0 | 301 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/finding_postprocess.py` | 0 | 688 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/gate_rules.py` | 0 | 173 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/generate_report.py` | 0 | 318 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/generate_table_batch_report.py` | 0 | 979 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/ingest_case.py` | 0 | 55 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/load_skill_version.py` | 0 | 1039 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/parse_pdf.py` | 0 | 296 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/parse_prescription_json.py` | 0 | 90 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/parse_table.py` | 0 | 73 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/populate_chart_assets.py` | 0 | 15 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/pre_retrieve_kb.py` | 0 | 247 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/preload_skill_config.py` | 0 | 60 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/project_compiler_shadow.py` | 0 | 76 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/retrieve_evidence.py` | 0 | 1377 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/run_prescription_review_engine.py` | 0 | 115 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/run_reasoning_units.py` | 0 | 4292 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/run_rule_engine.py` | 0 | 19 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/run_skill_reasoning.py` | 0 | 1134 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/strategy_review.py` | 0 | 183 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/structured_reasoning.py` | 0 | 483 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/nodes/synth_clinical_facts_for_table.py` | 0 | 25 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/profile_router.py` | 0 | 48 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/progress.py` | 0 | 553 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/retrieval_context_budget.py` | 0 | 66 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/routers.py` | 0 | 22 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/graph/workflow.py` | 0 | 1295 | 删除文件；旧审核图节点/执行支撑；共享文件已单独保留 |
| `backend/app/main.py` | 1 | 5 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/mcp/tools.py` | 0 | 216 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/schemas/reviews.py` | 0 | 269 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/schemas/skills.py` | 2 | 4 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/_table_supply_days_legacy.py` | 0 | 141 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/capability_library_service.py` | 1 | 2 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/check_runner/__init__.py` | 1 | 1 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/clinical_method_bundle_service.py` | 0 | 3 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/evidence_miss_guards.py` | 0 | 188 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/external_interface_profile_service.py` | 0 | 94 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/external_skill_exposure_admin_service.py` | 2 | 108 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/external_skill_exposure_readiness_service.py` | 4 | 117 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/external_skill_facade_admin_service.py` | 0 | 3 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/external_skill_facade_service.py` | 0 | 4 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/general_task_service.py` | 2 | 3 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/general_workflow_v2_executors.py` | 51 | 340 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/general_workflow_v2_runtime.py` | 13 | 58 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/general_workflow_v2_service.py` | 5 | 21 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/github_import_service.py` | 3 | 18 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/knowledge_asset_v3a0.py` | 0 | 30 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/knowledge_item_service.py` | 0 | 2 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/launch_contract_service.py` | 0 | 21 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/launch_input_validator.py` | 1 | 141 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/portable_method_package_contract.py` | 1 | 187 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/portable_method_package_export_service.py` | 3 | 3 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/ppi_0508_asset_rebuild.py` | 0 | 238 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/ppi_io_control.py` | 0 | 720 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/ppi_reason_cleanup.py` | 0 | 75 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/ppi_review_content.py` | 0 | 536 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/ppi_review_workflow.py` | 0 | 261 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/report_export_service.py` | 0 | 303 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/review_service.py` | 0 | 3726 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/runtime_capability_catalog_policy.json` | 0 | 16 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/runtime_capability_catalog_sources.py` | 0 | 16 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/runtime_limits.py` | 2 | 6 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/sandbox_service.py` | 0 | 223 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/skill_asset_import_service.py` | 1 | 1 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/skill_run_control_service.py` | 8 | 29 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/skill_run_router_service.py` | 164 | 1299 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/skill_run_service.py` | 3 | 4 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/skill_service.py` | 23 | 192 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/table_batch_authoring_readiness_service.py` | 0 | 433 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/table_prescription_material.py` | 72 | 201 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/table_review_entry_service.py` | 49 | 93 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/table_review_export_service.py` | 1 | 49 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/table_review_projection.py` | 0 | 60 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/table_review_result_contract.py` | 5 | 486 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/table_review_service.py` | 17 | 708 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/table_supply_days.py` | 0 | 5 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/terminology_collection.py` | 1 | 42 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/user_table_review.py` | 2 | 2 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/services/workflow_v2_iteration_store.py` | 1 | 37 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/dispatch.py` | 0 | 468 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/pipeline_runner.py` | 0 | 450 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/prescription_review_engine/data/ppi_ddi_core.yaml` | 0 | 166 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/prescription_review_engine/data/ppi_dosage.yaml` | 0 | 80 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/prescription_review_engine/data/ppi_drug_selection.yaml` | 0 | 47 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/prescription_review_engine/data/ppi_duplicate_medication.yaml` | 0 | 48 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/prescription_review_engine/data/ppi_hp_regimen.yaml` | 0 | 48 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/prescription_review_engine/data/ppi_indication.yaml` | 0 | 44 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/prescription_review_engine/engine.py` | 1 | 2034 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/prescription_review_engine/json_parser.py` | 0 | 341 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/prescription_review_engine/table_parser.py` | 0 | 371 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/skillmd_parser.py` | 5 | 28 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/v2_driver.py` | 0 | 455 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/v2_persistence.py` | 0 | 685 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/skills_runtime/validator.py` | 1 | 11 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/tools/migration_gate.py` | 0 | 98 | 删除文件；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/app/worker.py` | 10 | 587 | 局部修改；旧审核/PPI 调用链清除；必要通用依赖保留，见前述 owner 证据 |
| `backend/scripts/backfill_selected_skills_v0_to_v1.py` | 0 | 180 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/scripts/bootstrap_regression_variants.py` | 0 | 1007 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/scripts/publish_stroke_review_0413_v130.py` | 0 | 527 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/scripts/publish_stroke_review_0413_v131.py` | 0 | 494 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/scripts/publish_stroke_review_0413_v132.py` | 0 | 238 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/scripts/publish_stroke_review_0413_v133.py` | 0 | 203 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/scripts/replay_regression_pack.py` | 0 | 547 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/scripts/review_service_smoke.py` | 0 | 204 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/scripts/run_phase1_model_fit_predictions.py` | 0 | 2042 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/scripts/run_v2_fixture_ab_acceptance.py` | 0 | 978 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `backend/tests/unit/test_aggregate_suppressed_filter.py` | 0 | 153 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_aggregated_finding_item_verifier_fields.py` | 0 | 41 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_apply_rule_gate_verdict.py` | 0 | 91 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_artifact_first_v0.py` | 0 | 30 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_asset_evidence_chain.py` | 0 | 85 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_asset_golden_baseline.py` | 0 | 40 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_asset_mode_db_wiring.py` | 0 | 230 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_asset_mode_end_to_end_smoke.py` | 0 | 117 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_asset_mode_golden_diff.py` | 0 | 52 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_batch_review_ux.py` | 0 | 11 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_bind_evidence_after_extraction.py` | 0 | 139 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_blocked_kb_workflow.py` | 0 | 64 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_build_document_sections.py` | 0 | 78 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_build_extension_facts.py` | 9 | 151 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_capability_library_service.py` | 0 | 8 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_case_retrieval_key_migration.py` | 0 | 114 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_case_runner_resource_context.py` | 0 | 358 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_asset_populator.py` | 0 | 131 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_qc_0519_result_policy.py` | 0 | 62 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_qc_0603_llm_first.py` | 0 | 1420 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_qc_acceptance.py` | 2 | 111 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_qc_json_parser.py` | 0 | 43 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_qc_p1a3_e2e_acceptance.py` | 0 | 168 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_qc_rule_gate_observability.py` | 0 | 157 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_qc_rule_gate_runtime_hook.py` | 0 | 142 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_studio_dry_run_policy.py` | 0 | 92 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_chart_studio_phase5.py` | 0 | 63 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_check_runner_items.py` | 1 | 1 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_checkpoint_evidence_selector.py` | 0 | 251 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_create_bingli_zhikong_new2.py` | 0 | 142 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_derive_skill_views.py` | 0 | 254 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_derived_views_reasoning.py` | 0 | 50 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_engine_asset_mode.py` | 0 | 100 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_evidence_miss_guards.py` | 13 | 182 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_evidence_validity.py` | 5 | 733 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_external_case_review_file_boundary_prH.py` | 0 | 98 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_external_case_review_setup_prH.py` | 0 | 124 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_external_exposure_readiness_prA.py` | 0 | 115 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_external_interface_profiles_prF.py` | 1 | 20 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_external_prescription_review_adapter.py` | 2 | 706 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_external_skill_facade_pr1.py` | 0 | 8 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_external_skill_facade_pr4.py` | 0 | 500 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_extract_clinical_facts_v1.py` | 0 | 133 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_extract_patient_facts_schema.py` | 0 | 559 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_extraction_regression.py` | 0 | 96 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_finding_postprocess_after_extraction.py` | 0 | 86 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_general_engine.py` | 0 | 17 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_import_chain_integration.py` | 2 | 240 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ingest_case_review_types.py` | 0 | 61 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_kb_flex_binding.py` | 0 | 20 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_knowledge_asset_v3a0_ddi_projection.py` | 1 | 47 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_knowledge_item_ddi_projection_from_db.py` | 0 | 27 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_launch_input_validator.py` | 1 | 29 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_linearrag.py` | 0 | 125 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_load_skill_version_explicit_draft.py` | 0 | 94 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_mcp_list_reviews.py` | 0 | 63 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_mcp_strict_mode.py` | 4 | 109 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_medication_order_safety_runtime.py` | 0 | 305 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_middle_retest_defects.py` | 8 | 70 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_observation_a0.py` | 0 | 192 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_p0_p1_regressions.py` | 0 | 562 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_parse_pdf_text_file.py` | 0 | 42 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_pdf_router.py` | 5 | 315 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_pharmacy_l1_projection.py` | 0 | 184 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_phase1_trace_view.py` | 0 | 92 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_phase1_workflow.py` | 0 | 205 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_phase_b_guardrails_and_contextual.py` | 0 | 90 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_phase_b_rerank_router.py` | 0 | 329 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_phase_d_evidence_consistency.py` | 0 | 754 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_pipeline_runner.py` | 0 | 197 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_platform_acceptance.py` | 1 | 1 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_portable_method_package_contract.py` | 1 | 52 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_0508_asset_rebuild.py` | 0 | 191 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_0508_asset_rebuild_cli.py` | 0 | 101 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_applicability.py` | 0 | 184 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_assertion_gate.py` | 0 | 151 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_citation_linkage.py` | 0 | 202 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_clinical_policy.py` | 0 | 443 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_ddi_compatibility_distillation.py` | 12 | 494 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_gastritis_retrieval.py` | 0 | 183 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_indication_and_sup_scenarios.py` | 0 | 465 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_invalid_basis.py` | 0 | 99 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_io_control.py` | 0 | 429 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_json_recovery.py` | 0 | 208 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_prescription_table_review_bundle.py` | 0 | 138 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_prescription_table_review_regression.py` | 0 | 97 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_prescription_table_review_v3_parser.py` | 0 | 71 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_result_contract_diagnostics.py` | 0 | 184 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_review_s1s2.py` | 0 | 448 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_review_s3s4.py` | 0 | 235 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_review_s5.py` | 0 | 246 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_run3_regression.py` | 0 | 214 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_run7_followup.py` | 0 | 272 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_run8_followup.py` | 0 | 195 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_single_agentic_skill_bundle.py` | 0 | 348 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_studio_preview_pg.py` | 0 | 222 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_table_batch_finding_policy.py` | 0 | 46 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_table_batch_package_v2.py` | 0 | 243 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_v10.py` | 0 | 182 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_v10_pg.py` | 0 | 87 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_v7.py` | 0 | 174 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_v7_pg.py` | 0 | 268 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_v8.py` | 0 | 183 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_v8_pg.py` | 0 | 40 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_v9.py` | 0 | 99 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_v9_pg.py` | 0 | 87 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_ppi_verdict_rules.py` | 0 | 145 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_pr1_label_gate.py` | 0 | 272 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_pr2_domain_filter.py` | 0 | 233 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_precondition.py` | 0 | 244 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_prescription_review_engine_v0.py` | 0 | 1418 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_profile_router.py` | 0 | 239 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_qc_catalog_shadow_verifier_output.py` | 0 | 20 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_qc_catalog_shadow_workflow_wiring.py` | 0 | 92 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_qc_finding_persistence.py` | 0 | 473 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_qc_new_catalog_live_hook.py` | 0 | 88 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_qc_report_bridge_skip.py` | 0 | 88 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_qc_report_inputs_builder.py` | 0 | 18 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_qc_report_workflow_wiring.py` | 0 | 123 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_reasoning_unit_workbench_fixes.py` | 0 | 813 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_remediation_p0.py` | 0 | 466 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_retrieval_gates.py` | 0 | 341 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_review_api_debug_override.py` | 0 | 80 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_review_evidence_preview_api.py` | 0 | 211 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_review_export_v1.py` | 0 | 129 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_review_service_blocked_output.py` | 0 | 53 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_review_service_runtime_context.py` | 0 | 287 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_review_type_coverage.py` | 0 | 80 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_review_worker_idempotency.py` | 0 | 885 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_reviews_api_compat.py` | 0 | 133 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_reviews_auth.py` | 0 | 105 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_run_reasoning_required_roles.py` | 0 | 2327 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_runtime_capability_catalog.py` | 0 | 140 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_seed_lifecycle_pg.py` | 0 | 65 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_selected_skill_snapshot_v1.py` | 0 | 278 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_skill_import_pipeline.py` | 0 | 776 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_skill_lifecycle_pr1a_auth.py` | 1 | 74 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_skill_platform_table_batch_run_smoke.py` | 0 | 469 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_skill_run_controls.py` | 1 | 1 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_skill_runs_api.py` | 0 | 9 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_skill_runtime_education_artifacts.py` | 0 | 18 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_sync_surface_suppressed.py` | 0 | 35 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_table_batch_authoring_readiness_service.py` | 0 | 273 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_table_batch_pilot_acceptance.py` | 0 | 124 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_table_batch_report_schema.py` | 0 | 479 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_table_batch_workflow_topology.py` | 0 | 301 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_table_prescription_material_continuation.py` | 1 | 1 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_table_review_pg.py` | 0 | 588 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_terminology_vocabulary_s1.py` | 1 | 35 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_terminology_vocabulary_s2.py` | 0 | 30 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_terminology_vocabulary_s6.py` | 0 | 217 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_unit_lineage.py` | 0 | 76 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_user_table_formal_start.py` | 0 | 31 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_user_table_review.py` | 10 | 41 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_v2_ab_compare.py` | 0 | 180 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_v2_driver_isolation.py` | 0 | 922 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_v2_persistence.py` | 0 | 442 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_v2_runner_dispatch.py` | 0 | 986 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_worker_kb_drain.py` | 0 | 75 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_worker_v2_blocked_atomic.py` | 0 | 339 | 删除文件；退役能力测试删除或混合测试保留通用分支 |
| `backend/tests/unit/test_workflow_s4_convergence.py` | 0 | 3 | 局部修改；退役能力测试删除或混合测试保留通用分支 |
| `docs/API_MAPPING_SPEC.md` | 16 | 491 | 局部修改；过时接口映射更新 |
| `frontend/src/components/RunReportTableBatch.tsx` | 0 | 291 | 删除文件；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/review-detail/KbEvidenceChunkPreviewDialog.tsx` | 0 | 270 | 删除文件；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/review-detail/ReviewDetailPageView.tsx` | 0 | 2467 | 删除文件；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/review-detail/artifacts/ArtifactJsonEditor.tsx` | 0 | 57 | 删除文件；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/review-detail/artifacts/ArtifactRenderer.tsx` | 0 | 194 | 删除文件；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/skill-run/RunResultRenderer.tsx` | 2 | 11 | 局部修改；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/skill-run/RunWorkbench.dom.test.tsx` | 0 | 10 | 局部修改；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/skill-run/SkillRunDetailPage.summary.dom.test.tsx` | 2 | 51 | 局部修改；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/skill-run/SkillRunDetailPage.tsx` | 4 | 573 | 局部修改；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/skill-run/TableReviewPrepare.tsx` | 19 | 22 | 局部修改；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/skill-run/TableReviewSummary.tsx` | 0 | 67 | 删除文件；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx` | 5 | 421 | 局部修改；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `frontend/src/components/skill-studio/ProductTypeSelector.tsx` | 1 | 8 | 局部修改；旧审核/PPI UI、模板或对应 DOM 断言清理 |
| `scripts/build_runtime_capability_catalog_policy.py` | 0 | 1 | 局部修改；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `scripts/chart_qc_accel1_smoke.py` | 0 | 413 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `scripts/import_ppi_review_workflow.py` | 0 | 61 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `scripts/medication_order_safety_pilot_smoke.py` | 0 | 334 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `scripts/medication_order_safety_real_case_closure.py` | 0 | 740 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `scripts/probe_ppi_evidence_miss_guards.py` | 0 | 357 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `scripts/probe_ppi_gastritis_retrieval.py` | 0 | 82 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `scripts/replay_ppi_assertion_gate.py` | 0 | 214 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |
| `scripts/replay_ppi_io_control.py` | 0 | 167 | 删除文件；仅调用已退役图/PPI owner 的脚本或目录钩子 |

READY 条件仍缺：2a 去除旧调用点后的完整应用导入，以及在后续允许数据库访问的环境中完成原要求的全部受影响测试/迁移验证。

BLOCKED
