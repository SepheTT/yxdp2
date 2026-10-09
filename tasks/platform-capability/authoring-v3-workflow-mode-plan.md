# 创建能力改版：流程模式实现计划

状态：READY FOR CLAUDE REVIEW；仅计划，未获生产实施授权。

工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authwf`；分支：`feat/authoring-v3-workflow-mode`；代码基线：`8d7a0da37b8c03e3ba4f227902c2fb3fcf364dcd`（本轮 HEAD 与本地 origin/main 一致）。现场核对日期：2026-10-09。开始时只有用户已有的未跟踪 `.codex-out/`，不读取其内容、不修改、不纳入交付。

已完整读取 `AGENTS.md` 的 Decision and Execution Standard、`docs/skill-authoring/SKILL_CREATION_PROTOCOL.md`、其能力事实源索引及 `00_READ_FIRST_FOR_CODER_CLAUDE.md`。本轮无生产文件修改、模型调用、创建/发布/运行、数据库写入、服务启停、commit/push/merge。下文“拟新增”均是待审方案，测试均是未来验收项。

## 1. 冻结目标、因果链与完成条件

**一个目标**：普通用户用步骤卡片把不同的已发布能力串成流程，平台确定性生成现有 Workflow V2；随后用现有运行、证据与发布链试跑、发布、正式运行。入口同一填写页，顶部用户选择“做一件事 / 串几个步骤”，旧对话入口保留为“专业模式”。一个能力逐个跑再汇总应回能力模式，不要求用户手建流程。

输入是用户原文栏目、按顺序的步骤卡片、精确发布能力版本、显式输入/交付物选择、文件/资料与样例；输出是未发布 V2 版本、真实分步试跑、固定依赖版本的发布流程和详情。卡片描述保留原文，但自然语言不是数据合同。

因果链（代码事实）：现有 V2 有节点注册、图校验、候选/Apply、画布、运行轨迹和发布证明；现有创建助手通过模型工具搭图。已认可样板只有本地文字匹配、假能力、假版本与假运行；没有生产卡片合同和可逆编译。因此本次需要的是**卡片合同、确定性拼装/还原、往返状态和呈现适配**，不需要另一套运行器或画布。

可衡量完成条件：

1. 同一组已确认卡片重复拼装得到相同执行定义 hash；不调用模型搭图；缺版本、必填输入未映射、类型冲突等不能 Apply/试跑。
2. 至少完成三条脱敏验收链：两个不同能力顺序调用；逐个调用能力后整体报告；整合两个上游来源后调用另一能力。精确版本与实际 child run 相符。
3. 删、排、改卡片后重新校验；相关语义变化使旧试跑证明不再满足现有 gate。单纯移动画布位置不应丢证明。
4. 能还原的画布改动完整回卡片；不能还原的完整保留图，只读说明原因并进入专业编辑，零节点/映射/配置丢失。
5. “新建一个能力”取消、刷新、发布成功及重复回调都能回原流程；仅回填该步、该新能力的精确发布版本，不自动升级其他步骤。
6. 分步结果来自真实持久化 trace/child run；失败、取消、未执行、部分对象失败不展示成全部成功。发布确认、详情、历史运行分别读各自精确版本。
7. 1440 与 390 宽 Claude 浏览器走查通过，采用现有 yxdp2 壳层、组件与交互；旧能力模式、专业对话、画布、固定批量入口可用。

判断权限：业务/临床硬判 **N/A**，这里编排已有能力，不新定义专业标准。平台硬判包括必填、版本/权限、字段/类型、图结构与现有 publish gate；AI 对意图、能力匹配和语义交接的判断只能是建议。证据要求：不改子能力的真实 evidence/CompletionReceipt 链；交接保留 RuntimeValue 来源，分步引用不拿最终来源全集代替该步实际来源。

## 2. 主轨、现场库存与复用判断

主轨是 `runtime_mode=workflow`、`runtime_adapter=workflow`、`format=general_workflow_v2`、`schema_version=1`。创建/修订复用 `general_authoring_session_service → general_authoring_service`；执行由 `general_workflow_v2_runtime.execute_general_workflow_v2` 调度现有 executor；正式运行由 `skill_run_service.stream_skill_run` 派发。临床 LangGraph 不在本次主轨，不把 clinical method 直接当通用 skill 步骤。

### 2.1 代码 owner 清单（本分支现场读取）

| 环节 | owner（文件:函数/组件）与事实 | 本次决定 |
| --- | --- | --- |
| 节点注册 | `backend/app/services/general_workflow_v2_registry.py:NODE_SPECS/build_safe_node_catalog/authoring_node_issues`；实有 17 种：start_input、document_extract、grounded_structure_extract、knowledge_retrieval、llm、template_transform、list_operator、skill、condition、merge、iteration、external_action、output、table_prepare、table_review_result、document_prepare、document_merge。文件顶部“十三”注释已过时。新建 authorable 是 13 种；grounded_structure_extract、knowledge_retrieval、llm、external_action 保留历史执行，但新创作不可选。 | 复用事实源。普通卡片只用其顺序组合子集，不能因注册存在就让 AI 新建判断/检索/外部操作节点。 |
| 图定义/校验 | `general_workflow_v2_service.py:normalize_workflow_v2_definition/validate_general_workflow_v2_definition/compile_workflow_v2_for_version/_Validator.check_topology/_v_skill/_v_iteration/_v_merge/_v_output`；控制边与 ValueRef 分离；全局 node id 唯一、无环、上游引用、类型和冻结依赖校验。 | 卡片 compiler 输出这些原结构，再调用同一校验器；不再声明第二份节点 schema。 |
| 限制 | registry 常量：顶层 20 节点、40 边、body 10 节点、逐项 50 项、通用并发上限 4、最多 500 次节点执行、path 深度 8、运行 600 秒。专项表格 profile 有不同限制。 | 从实时 catalog 读限制并按**生成节点数**计数，不只数卡片；不启用专项 profile 绕过通用限制。 |
| 候选/Apply | `general_authoring_session_service.py:create_session/submit_candidate/_strict_v2_candidate/validate_workflow_v2_candidate/apply_session`；`schemas/general_authoring.py:WorkflowV2ManualCandidate` 是严格 envelope；客户端不可提交 frozen_dependencies。`general_authoring_service.py:apply_session_candidate/apply_general_workflow_v2_draft/revise_general_workflow_v2_version/_freeze_v2_definition/_v2_version_payload` 只生成未发布版本，校验、绑定、事务、幂等与基线冲突已有。 | 将确定性结果适配成现有 candidate；不另造创建、发布和依赖冻结生命周期。 |
| 创建助手 build/revise | `general_authoring_agent_service.py:workflow_v2_tool_schemas/WorkflowV2GraphTools`；`general_authoring_session_service.py:_run_workflow_v2_turn/run_turn`：set/add/update/connect/validate/finalize 图工具。`authoring_model_governance.py:QUALIFICATION_CASES/resolve_authoring_route` 中 workflow_v2_build、workflow_v2_revise 是资格用例，**不是两个 HTTP 接口**。 | 对话专业模式继续原路径；普通“生成草稿”走确定性 compiler，不跑这些建图工具。分析第 2 期也不允许改图。 |
| 创作状态 | `general_authoring_draft_store.py:GeneralAuthoringDraftStore.create_session/get_session/commit_turn/acquire_session_apply`，owner 隔离 Redis、24h TTL、WATCH/MULTI、revision CAS。 | 正式候选继续该 session；原稿复用第 1 期拟新增的 PG authoring_form_drafts（§8），不另建流程草稿表。不完整卡片不能塞进 current_valid_snapshot。 |
| 图持久化 | `general_workflow_v2_service.py:autosave_workflow_v2_draft/compute_draft_etag_hash/compute_execution_definition_hash/workflow_v2_hashes`；未发布 `skill_versions.compiled_dsl_json` 为图唯一 owner，PG 行锁+ETag CAS。仅 position 不参与执行 hash。 | 发布前仍以该图为运行真相；卡片元数据另放既有 authoring_meta_json，不往节点里塞未声明字段。 |
| 资源/选择资格 | `general_workflow_v2_studio_projection.py:build_workflow_v2_resource_catalog/read_workflow_v2_resource_definitions` → `runtime_capability_catalog_service.py:build_runtime_capability_catalog/validate_catalog_selection/assert_new_catalog_declarations`；V2 child owner 为 `general_workflow_v2_service.py:build_workflow_v2_skill_catalog/DbDependencyResolver.resolve_skill`。 | 复用实际 resource-catalog；不是拿 `/skills` 全列表或旧 `/skills/available-for-workflow` 当 V2 可调用清单。后者 owner 是 workflow_service，属于旧接口。 |
| child 精确版本 | `DbDependencyResolver.resolve_skill` 已接收 skill_version_id；限已发布、可见、general_flexible、非 workflow，deep_agent 必须 ready；特殊 encounter/分段 child 有专属限制。`_v_skill` 生成 manifest.skills，`general_workflow_v2_executors.py:exec_skill` 与 `general_workflow_service.py:_accessible_frozen_child` 再查权限/精确版本。 | 每个新卡片显式 pin。会外写的 child 当前不能调用；不提示普通用户换外写节点来绕过卡片范围。 |
| 输入/输出合同 | `_child_schema_fields` 只映射有限 form 类型；skill 固定公开输出 text（nullable）、object（nullable）、artifacts、source_refs；`exec_skill` object 取子运行的 output_object。`project_workflow_v2_io_schema/coerce_workflow_v2_start_inputs` 投影流程输入输出。 | 要补精确版本合同投影，不能拿卡片 handoff 字符串或同名 output_schema 字段当实际输出。 |
| 画布 | `frontend/src/components/skill-editor/workflow-mode/WorkflowEditorPage.tsx` 格式派发；`v2/GeneralWorkflowV2EditorPage.tsx`、`WorkflowV2Canvas.tsx`、`WorkflowV2Inspector.tsx`、`workflow-v2-definition.ts:projectBusinessView/availableValueRefs`。已有复杂图提示。 | 复用 `/skill-studio/flow/{skillId}?version_id=...` 专业编辑。projectBusinessView 是显示投影，不是无损逆编译器。 |
| V2 试跑 | `v2/WorkflowV2TestWorkbench.tsx`、`workflow-v2-run.ts:readWorkflowV2Trace/applyRunEvents/projectRunStepStatuses/findRunFailure/stepInputFields/stepOutputEntries/stepGrounding`；工作台复用保存版本预览，持久化读取 `workflow_v2_studio.py` 的 test-runs/events/resume-plan。 | 提取/包装分步展示与样例对照，不重写 preview runner。output_summary 是有界摘要，不是假装完整输入输出。 |
| 旧运行叠加层 | `useWorkflowRunOverlay.ts`、`WorkflowRunOverlayPanel.tsx`、`WorkflowNodeInspector.tsx`：旧 workflow_trace 数组、general task audit/detail。V2 trace 是带 nodes 的对象。 | 复用布局/已有查询思路；不能直接把旧 hook 当 V2 适配器。优先复用 V2 presenter。 |
| 运行真相 | `general_workflow_v2_runtime.py:_checkpoint/_make_iteration_runner/execute_general_workflow_v2`；`general_task_service.py:_run_task` 和 `skill_run_service.py:stream_skill_run` 持久化 general_runs、版本 snapshot、trace。 | 只添加卡片→节点结果投影。通用 iteration 允许部分对象失败并输出 warnings，见 §7，不能声称 fail-fast。 |
| 发布证明 | `general_workflow_v2_service.py:match_workflow_v2_proof_runs/assert_workflow_v2_publish_proof`；`skill_service.py:publish_version/assert_workflow_v2_publish_route`；`general_workflow_v2_studio_projection.py:build_workflow_v2_publish_readiness/build_workflow_v2_publish_result`。 | 同 owner、同精确版本的 success/full/studio_eval，三类 hash 与模型快照匹配才满足现有证明；不新增 tested 布尔。 |
| 批量自动生成 | `authoring_table_batch_service.py:materialize_table_batch_after_publish` 经 `skill_service.py:publish_version` 调用；精确审核能力发布后 materialize V2 **未发布**批量草稿。`encounter_batch_workflow.py:fixed_batch_definition`、`skill_brief.py:build_batch_candidate` 已有固定病历批量；document_section_organize 有分段专项 wrapper。 | 现有专项批量入口可复用；第 1 期未包含通用自动批量，本次不假定它提供。产品已定方向的覆盖缺口在 §8 明列。本模式不推广成所有能力发布即自动发布批量流程。 |
| 历史/正式入口 | `audit_service.py:list_general_task_audits` → `GET /audits/general-tasks` 支持 skill_id/skill_version_id，但当前 require_role(admin)。普通详情复用第 1 期拟扩展 `skill_runs.py:list_skill_runs_endpoint → skill_run_router_service.list_skill_runs` 的精确 skill/version 筛选及原 ACL。`UnifiedSkillRunPage`、`SkillRunDetailPage` 与 `/skills/{id}/run?skill_version_id=...`。 | 管理员可用精确版本 audit；普通用户历史依赖第 1 期列表过滤增量，不降低 audit 权限。当前 listSkillRuns 无精确过滤，不声称已可直接复用。 |

### 2.2 运行环境和资产（只读 GET，未绑定）

2026-10-09 本机 `127.0.0.1:8000` 以下 GET 均为 HTTP 200 且 envelope.success=true：products 11 项、method-types 13、method capabilities 23、skills 3864（published 29，其中 general_flexible 26）、packages 75、KB documents 25、rule collections 7。`/general-authoring/workflow-v2/catalog` 返回 17 节点、13 可选；**此接口不含 skill 库存**。`/workflow-v2/resource-catalog` 的 `capabilities` 返回 14 个可选/可调用条目，字段名不是 skills。`/general-authoring/readiness` 返回 authoring_ready=true，当前 model_name=qwen3.8-27b；未调用或修改该路由。

`lsof` 验证监听 PID 19317/19324 的 cwd 是主工作区 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2`，不是本分支；所以这些数目只证明本机当时库存/服务状态，不证明本计划在本分支已接通，也不证明 14 个能力都适合样板的三步业务。主工作区代码版本与运行部署一致性本轮未认证。

仓库模板/包现场目录包含 `storage/skill-templates/bingli-zhikong-new`、`backend/app/data/skill_templates/yibao_appeal`、`backend/app/chart_platform/method_packages/chart_qc_0603_v1`。结论：复用平台能力，**不创建真实业务 skill/package/template**；这些临床库存不拿来充当流程默认模板。KB/规则资产本次不消费，绑定/发布状态逐项验证 N/A：本轮无选定业务资产。未来用户选择资料沿用 ACL 与绑定，不自动给 child 添加父流程资料。

可选能力清单目前主要投影输入，普通非 encounter 条目还可能多次 resolve 到最新版本；没有完整精确版本 output contract 投影。这是**字段/版本选择 UI 的接线缺口**，不是冻结能力缺失。合同 API 与选择能力会在同一 live catalog/DbResolver 后补薄投影；撤回、归档或无权限时不降级为“最新版本”。

## 3. 产品流程与边界

样板事实源：authproto 分支 `proto/authoring-v3-clickable`，现场 HEAD `76ac7816636cd85b43fafb2bcd68addeac80ef5c`；`frontend/src/app/(admin)/skill-studio/proto-v3/flow-prototype.tsx:FlowPrototype/ModeChoice`、`page.tsx:sections` 与 `tasks/platform-capability/authoring-v3-prototype.md` 的“流程模式：每屏落地复用什么”。样板工作树可能有未提交内容，落地 UI 以已认可现有文件为准，不只 cherry-pick HEAD；不复制模拟数据和 contains 匹配规则进生产。

| 屏幕 | 行为与主操作 | 事实 owner |
| --- | --- | --- |
| 填写 | 共用用途/输入/检查范围/输出/依据/补充说明，处理步骤栏改成卡片；每卡四项与排序、新建能力。复杂映射只在选了能力后展开其必填输入来源，不另造技术配置页。 | 共用 form shell + §4 card DTO + 实时可调用合同。 |
| 分析 | 确定性平台问题与第 2 期 AI 建议分开；批注定位原栏目/step_id；修改即旧批注待重新分析，旧响应不可盖新原稿。 | compiler/宿主 errors + 独立建议适配。 |
| 草稿 | 简化图只读；不完整卡片可显示“待准备”的设计概要并保存原稿，但不得创建半有效 V2 candidate/version。完整才“生成可试跑草稿”。专业编辑进入已有画布。 | 服务器 compile → candidate → Apply，返回 skill_id/version_id。 |
| 试跑 | 每卡实际结果、逐项展开、失败位置、样例对照、最终输出与来源；普通入口默认完整试跑，单节点/模拟种子仍属画布专业测试。 | WorkflowV2TestWorkbench、真实 trace/child result。 |
| 发布 | 核对每一步的能力名、固定 version label + 精确 id、最终输出、版本说明与最后核对句。发送指定 version_id，读 publish-result 验证实际发布。 | 现有 publish-readiness/publish API。 |
| 详情/正式运行 | 步骤、引用版本、版本切换、该版本试跑/正式记录分开标识、打开真实结果、专业编辑。 | version + sidecar 可验证投影、audit/general run。 |

只选同一 skill 的重复卡片给“可用能力模式的批量入口”建议与链接，不自行合并用户已写流程；不硬拦现有可表达组合。顶部切换保留两种模式各自草稿；专业模式保持原入口及其权限。入口/route ledger 改动由第 1 期统一 owner，流程分支不同时重新设计首页。

## 4. 卡片合同与确定性拼装

### 4.1 拟新增 card DTO（不是运行协议）

拟文件 `backend/app/schemas/workflow_cards.py`；前端镜像 `components/skill-studio/authoring/workflow-cards/workflow-card-types.ts`。复用共用 form 的原文/文件域，只定义本模式字段：

```ts
type WorkflowCards = {
  schema_version: "workflow_cards/v1";
  form_revision: number;
  start_fields: StartFieldSelection[]; // key/label/type/required，来自现有 V2 允许类型
  steps: Array<{
    step_id: string;                   // 创建一次保留；重排不改 id
    description: string;
    skill_ref: { skill_id: string; skill_version_id: string } | null;
    handling: "each" | "all" | null;
    items_source: CardValueRef | null; // each 必填，不从描述猜列表
    inputs: Record<string, {
      source: CardValueRef;
      encoding: "native" | "json_text";
      transform?: "read_file_text"; // 用户显式选；仅 file/list<file> → text
    }>;
    handoff_text: string;              // 原文，不能据此寻址
    handoff: Array<{ key: string; label: string; source: CardValueRef }>;
    collect_sources: Array<{ key: string; source: CardValueRef }>;
  }>;
  output_fields: Array<{key: string; label: string; source: CardValueRef;
    primary: boolean; nullable: boolean}>;
};
// CardValueRef 只可选 start field / 上游 step delivery / 当前 iteration item 或 index；
// 保留公开 output_key + 用户确认 path，服务器翻译为 V2 ValueRef。
```

step_id、机器 key 用平台分配并校验；不让用户输入 node id。卡片原文保存 description/handoff_text，运行所需字段只用显式选择。前端展示来源业务名/能力输入名，技术字段仅入 payload。所有 DTO extra forbid、数量/字符串上限复用既有 authoring/registry 限制；不引入无界 blob。

卡片元数据还保存 `step_node_map`（step_id → 顶层容器、body 能力、辅助 merge）、`compiler_version=1` 与生成时 execution_definition_hash。map 由服务器生成；不信任客户端 map/hash/frozen_dependencies。变更顺序只改控制边，不改已有 ID。

### 4.2 字段映射的三类决策

| 能确定性完成 | 必须由用户选 | AI 只能建议（第 2 期） |
| --- | --- | --- |
| 已确认 CardValueRef → node/output_key/path；精确 skill input key → input_mapping；handling → 容器；既有字段类型/required →校验；已有 bindings 保存原引用。 | 初次选择每个必填输入来源、多个同类型交付物的哪一个、JSON 子字段 path、逐个对象来源、每项交出哪个输出、整体合并哪些上游、最终主要输出及可空性。即使只有一个类型兼容项，也只预选供核对，不宣称语义已匹配。 | 哪个能力可能符合步骤、前后交付物是否语义接得上、对象单位是文件/处方/就诊还是整组、适合选哪条 path、是否需要另建能力。 |
| 原已确认绑定在重开时可以确定性恢复，不每次让用户重选。 | 换能力/版本后保留仍有效的映射并突出待核对部分；未知 key 或不同合同不能静默继续。 | 模型回复缺能力不能自动成为平台必改；只有真实 skill_ref 缺失/不可调用是确定性必改。 |

合同读取拟加 `GET /workflow-v2/skills/{skill_id}/versions/{version_id}/call-contract`。返回精确 id/label、输入字段原始类型+V2投影/required、真实公开输出、可用 result_contract 信息及 contract_hash、callable/稳定 reason_code。实现先检查 live discovery 是否允许该 skill，再以明确 version pin 调用 DbDependencyResolver 检查版本/权限/ready/专属 profile/外写。回历史版本不要求“它等于最新版本”，但不绕过 skill 当前资格。新增响应不能泄露无权版本内容。

输出类型边界：公开 text/object/artifacts/source_refs 来自 registry。子 output_schema 的 fields/required_keys 不等于 object 的强类型树，也不等于会产出同名端口；`result_contract.kind=json` 只在实际 child output_object 存在时可消费。初次字段 path 可由用户明确指定，静态类型记为 unknown，提示“需试跑确认字段/列表”；不把该选择标成已证明类型，也不自动跨 known 类型冲突。试跑缺路径/值为 null/非列表由现有 resolver、iteration、child input 校验失败。未知合同不足以确定如何接线的步骤保留待准备，可改选公开 text、换能力或去专业编辑。

**不新建通用 schema 推断器。** 已知类型按 `_child_schema_fields` 与 registry 核验；未支持的输入 form 类型显示“当前流程卡片不能确认此输入”，不把 date/switch/list/file 等猜成另一类型。file/resource transport 是否被该精确 child 调用链消费必须验证；普通 exec_skill 对资源会字符串化，不能把文件 ID 自动当已读取文件原文。Now 支持 text/number/boolean 现有传递，以及经资格检查的 encounter 专属路径；普通 file→child 能力仅在已证明读取合同下开放，未证明时改用已有 document_extract 读取文本或提示能力缺口。

### 4.3 图生成规则

拟 owner：`backend/app/services/workflow_cards_service.py:assemble_workflow_cards/validate_workflow_cards`。生成定义仍是原 V2 shape，node_version=1、error_policy 默认为 stop/max_attempts=1、source_port=default、target_port=control。不添加业务判断或自由提示词节点。

1. 流程一个 `start_input`，字段为用户已选允许类型；一个最终 `output`，1–20 fields 且恰好一个 primary。默认从末步已确认交付物生成 output，字段不为空就不猜选别的结果；nullable 要显式核对，不能用 nullable=true 掩盖缺少主要结果。
2. `handling=all`：调用一次 `skill`。逐字段写 input_mapping，config 必写 skill_id+skill_version_id；交付物只能引用实际公开输出及确认 path。**all 不意味着凭空加 merge**。
3. `handling=each`：一个 `iteration`，items_ref 是显式 list 来源；body 只有一个 skill 节点（通常为根节点；用户显式选择读文件文本时前置一个 document_extract），其逐项输入用 `{scope:"iteration",output_key:"item",path:[...]}`；可同时读取迭代之前的 start/上游只读值。带 document_extract 时 iteration.item 仅在 body 根读取，后续 skill 通过该根的 text 引用，不在非根 skill 再直接引用 iteration.item（现有 scope 限制）；需要原文件+文本复合输入且不能表达时提示专业编辑/换完整输出能力。body.output_ref 指向已选的一个交付结果。默认 max_concurrency=1，不改模型/预算/通用上限。encounter 列表按现有规则串行。
4. 逐个来源可选 start 的 list<file>/list<encounter>、上游 iteration.items、上游 skill.object 中用户明确选定的列表 path。纯文本“每份/每行”不构成列表；不会自动按换行拆、猜表头或分组。同一个 item 的连续能力最好单独分卡表达：each→each 必须重新选上一步结果列表，不能仅靠“都选逐个”自动 zip 或保留未交出的字段。需同时原对象+结果而当前 body 只交一个值时，换有完整 object 输出的能力，或专业编辑；不拼未验证复合对象。
5. 汇总集合分两件事：iteration 已返回有序 items 列表，无需一个单输入 merge；多个**不同上游节点**的交付物要合成整体上下文时，用户选 2–10 来源，生成 `merge(mode=wait_all)`，输入 key 稳定且唯一，输出 values 为 object。每个来源节点连控制边到 merge（至少两个不同上游）；原顺序链继续保留，merge 最后接本卡 skill，不制造额外并行能力调用。多个字段同出一个上游时直接多字段映射，不伪造两个控制上游。
6. “总结成报告”必须选报告能力，本卡为 all；合并节点不会写总结。不生成直接 llm 节点，遵守新流程仅组合已有 skill 的 gate。
7. 数据边和控制边分开生成：input_mapping 可以读已确认拓扑上游/start，控制执行仍按卡片顺序。重排后未来节点的引用一律报必改；不自动改用同名字段。ID 按 step_id 与辅助角色稳定生成，edge ID 按端点/端口确定性生成；首次导入旧图时保留原 ID，避免无关 hash 漂移。
8. 若输入直接是文本，或 file 需要转换成文本：只在用户明确选择“读文件文本”时加 registry 已有 `document_extract`（single/list 模式），纳入 map 和节点上限；它读取解析文档/inline 内容，不把上传成功等同解析可用，不触发另一条临床事实抽取。
9. assemble 后同请求调用 `compile_workflow_v2_for_version(...ensure_bindings=False)` 与 authoring/catalog gate；写入只经现有 candidate→Apply。冻结 manifest 由宿主在 Apply/试跑/发布的真实阶段生成，不由 card DTO 携带。

### 4.4 已验证的列表→文本缺口及最小适配（必须审）

观察：`_v_skill` 拒绝已知 list/object 到 text；但 `exec_skill` 的 string_mapping 对 dict/list 已使用 `json.dumps(...ensure_ascii=False)`。`template_transform:_render_template` **明确拒绝 dict/list**，list_operator 也没有 join/JSON serialization。不能把 iteration.items 装进 merge.values 再挖一个 unknown path 来规避静态校验；不能声称模板已能拼整列表。

为实现“逐个审核→报告能力（text 输入）”，本计划拟**只扩展 skill config 的一个可选字段**：

```json
"input_encoding": {"review_results": "json_text"}
```

字段为 input_mapping key 的子集，值只允许 json_text。仅当精确 child 目标映射为 text、source 为 object/list<text|number|boolean|enum|object> 或显式确认的 unknown path 才允许；已知 scalar/file/artifact/encounter 及它们的列表不作为此桥接来源。unknown 运行时还必须核对实际值为 dict/list，否则按 input invalid 失败；不以声明替代 runtime 校验。卡片用户确认“把完整结果作为 JSON 文本交给这个输入”，平台记录对应输入编码。`_v_skill` 对该字段绕开的只是**明确 transport 的类型转换**，其余 required、权限、版本、source、limits 仍校验；未声明字段的老定义保持原规则。

`exec_skill` 对新声明调用现有同一 json.dumps 逻辑，null/资源形状/path 缺失保留真实失败；不要新增裁剪、业务归纳、去掉失败项或重新绑定 sources。RuntimeValue refs 和逐元素来源仍经同一 mapping 传播。encoding 属执行配置，必须影响 execution_definition_hash，改编码后重新试跑。registry、validator、executor 合同同时加测试；仍 17 节点，无 DDL，无新 runtime/工具/模型。

这是输入交接范围内的必要增量：没有它，上述正向验收链对既有 text 报告能力无法合法生成图。若 Claude 不接受该显式适配，当前替代只能把列表直接作为 output 或选已能接该类型的能力；不得声称“逐个后整体报告”已完成，也不得偷偷扩大成通用数据转换平台。此项与主计划一起等用户确认，不在本轮实施。

### 4.5 两个确定性例子

简单链：start.question:text → skill A@a1（input=q 来源 start.question）→ skill B@b1（input=context 来源 A.text）→ output（B.text primary）。无 iteration、无 merge、零 AI 建图。

逐个后整体：start.files:list<file> → iteration S1（item → document_extract → skill A@a1，body.output_ref=A.object；此 file/text 辅助 body 形状在 recognizer 中显式支持，无同源 merge）→ skill B@b1（review_results ← S1.items，review_statuses ← S1.item_statuses，两个输入均 input_encoding=json_text）→ output（B.text primary，同时返回 S1.item_statuses 非 primary）。用户若只需 A 逐份处理后把结果收集起来，返回能力模式批量入口，不强迫建立这个报告流程。

多来源：S1 产出用药材料，S2 产出审核结论，顺序 S1→S2；S3 显式收集 S1.object 与 S2.text，增加 S1→merge、S2→merge、merge→S3 skill C@c1。C 可以选两个独立输入来源而省略 merge，只有要求整体对象时才保留 merge+json_text。merge 不把 A 的引用自动冒充 B 实际采用的引用。

## 5. 固定“必须修改”与 AI 边界

新增卡片错误码是已有平台校验/已冻结 card schema 的呈现投影，不能依据模型评分创建硬规则。错误 payload 统一 `{code, step_id?, field?, source:"platform", params}`；中文理由固定模板，不把宿主路径/内部 id 泄漏给普通用户。

| 固定 code（拟新增卡片层，既有码可直接沿用） | 触发事实 | 固定理由与动作 |
| --- | --- | --- |
| cards_skill_missing | 未选 skill_ref，或新能力未发布 | “这一步还没有已发布能力。请选择或创建并发布后返回。” |
| workflow_skill_unavailable / cards_contract_unsupported | live catalog/精确 resolver 拒绝；嵌套 workflow、临床轨、未 ready、专属 profile 不符或外写 child | “这个能力版本当前不能作为该流程步骤调用。请选择可调用版本或回能力模式处理。”显示已知业务原因，不透露无权资产。 |
| cards_handling_missing | handling 为 null | “请选择逐个处理或整体处理。” |
| cards_items_source_required / workflow_iteration_input_invalid | each 没有对象来源，或已知类型不是列表 | “逐个处理需要一个对象列表。请选择列表来源，不能把整段文字当作列表。” |
| workflow_skill_input_invalid | 缺 child required、未知 key、已知类型不兼容 | “这一步的输入「{label}」尚未接好。请选择兼容来源。” |
| cards_encoding_required / cards_encoding_invalid | list/object→text 未确认编码，或 encoding 目标不合法 | “该结果是一组数据。请确认按 JSON 文本交接，或选择其他兼容输入。” |
| cards_handoff_missing / workflow_output_missing | 没有实际交付物/主要输出 | “请选择这一步实际交出的结果，并指定一个最终主要输出。” |
| cards_source_not_upstream | 重排后引用下游/自身，或误用 iteration.item 的 scope | “这个输入只能来自本步之前或当前对象。请重新选择来源。” |
| workflow_merge_invalid / cards_collect_invalid | 输入数量不符、重复 key、来源未形成两个控制上游 | “合并需要两个至十个不同上游结果；同一步的多个字段请直接对应输入。” |
| cards_graph_limit / workflow_iteration_body_invalid | 超现有节点/边/执行预算；嵌套 iteration/不允许 body 类型 | “这个组合超出当前流程范围。请减少步骤或使用专业编辑支持的结构。”专业编辑也不能提高硬上限。 |
| base_version_conflict / cards_return_conflict | revision/ETag 改变或返回目标被删除 | “流程已被修改，请核对当前步骤后再选择新能力。” |
| 现有 publish/readiness code | 没有当前版本匹配完整试跑、权限/版本/路由失效 | 复用 workflow-v2-copy 固定业务文案；不让核对勾选替代 gate。 |

未知 path、抽取字段可能缺失等不是静态平台“已不支持”的结论：显示明确待试跑风险；实际缺值失败后展示 runtime 固定错误。用户原文“上下步可能接不上”、提到非对应能力、对象单位没说明由 AI 提建议；只有实际 null/字段/图/资格事实升级为必改。

**第 2 期**：第 1 期不提供 AI 批注；届时与能力模式第 2 期共用栏目批注 envelope，复用现有 qualified authoring route/cancel/provenance，输入为本次 revision 的原文+card map+已授权合同，输出仅 `{section_key, step_id?, source_quote, suggestion}`。多查三件事：未匹配到能力、语义交接不完整、逐个/整体单位不清。quote 必须原文匹配；模型不赋 must_fix、不造资源 ID、不改 cards/graph、不调用 build/revise 图工具。确定性平台问题先返回，模型超时/失败显示“分析未完成”，不造成已有效卡片不可生成。新请求仍受原 budget/资格/路由稳定性约束，不新增模型资格套件或调参。

## 6. 画布回卡片与新建能力往返

### 6.1 可逆范围与算法

拟 `workflow_cards_service.py:project_workflow_cards`。`projectBusinessView` 继续作概要；是否可编辑由服务器 recognizer + 重编译比较决定。

可逆子集：一个 start/output、顺序 skill 链；每卡一个 iteration（body 一个 skill，可带明确 document_extract 读当前文件文本）；可识别的 wait_all merge→skill；已支持显式 encoding；卡片支持的 error_policy 与映射。辅助节点必须有确定归属，所有节点、边、config、output fields 逐项覆盖。

流程：读取指定版本图/authoring_meta → 校验 sidecar（hash/map 只是提示）→ 按真实拓扑/精确 pin/配置反解 → 用原 ID 与当前 label/配置重新 assemble → 比较原图和重编译图的执行定义（只排除 position、既有 frozen_dependencies，规则沿用现有 hash owner）。匹配才返回 editable/cards；sidecar 原文与图 label 的改动不一致时以图当前显示字段为准，旧原文保留作历史说明，不能用旧文本覆盖新 label。重新保存时带实际 ETag。

可还原改动：改 label、替换可调用精确版本并映射、顺序重排后来源仍合法、可表达的 each/all 变更、调整输出、纯位置变化。反解后保留实际 map；不能回到旧卡片图。

不可还原：condition、任意并行/多路 fan-out（生成的顺序合并捷径除外）、first_active merge、多能力/自定义 body、卡片不支持的模板/列表运算/专项表格或分段结构、旧禁用节点、自定义重试、无可确定卡片归属、缺精确 pin。只读概要必须能列出所有节点/未知结构及理由，提供同精确版本“专业编辑（画布）”，禁用覆盖式卡片保存。不得对复杂图运行“一键简化”、删节点或用示意图覆盖真图。

原有已发布版本只读；编辑必须创建新未发布版本（现有 revise owner），不能通过 metadata 更新修改已发布正文/卡片快照。旧图无 sidecar 时只在 recognizer 完整往返通过后显式选择卡片编辑；不自动迁移全部历史流程。sidecar 出错不影响既有图执行。

### 6.2 新建能力往返（精确版本与并发）

1. 点新建前，经第 1 期 `PUT /general-authoring/forms/{formDraftId}` 把栏目/steps/start/资料/sample 的 ID/角色保存到 **PG 表单**，携带 expected_revision。此保存不依赖模型资格或 Redis 是否过期。文件 bytes 沿用 library/storage owner，不进 form_json，不从浏览器恢复丢失 bytes。保存失败留原页重试，不先导航。
2. 宿主在父表单 generation_json 的 workflow 专属域登记 `{return_context_id,parent_form_id,parent_revision,step_id,nonce,child_form_id?,child_session_id?,created_skill_id?,state}`。context 不等同 Redis session，持久恢复随 PG 表单；URL 只传 opaque context，不带患者原文/资料列表。继续 actor/owner 检查，不把 ID 当授权。
3. 进入同一 `/skill-studio/create` 的能力模式，预填该步 description、上一交付物说明、本步预期输出。资料只预填说明，不自动绑定全部父资料或替用户选专业标准。第 1 期默认 child 是 deep_agent/tool_runtime_v1 通用 text 合同，不假定它有 JSON 字段/列表输出；需要专用输出合同则用户在专业编辑确认后发布，再查真实合同能否接线。沙箱未 ready 则说明真实能力创建阻塞，不模拟成功。
4. child form 的宿主 generation_json 记录精确 Apply 结果（复用第 1 期稳定 form→session/apply 幂等设计），回调关联到父 context。**Apply 未发布不能选为可调用能力**。`onPublished({skill_id,version_id})` 先回读实际 published 版本，再由服务器核对 context 所关联的 child form/Apply 和 V2 exact contract；不能查询最新版替代响应。
5. parent revision/step_id/pending 状态不变：PG CAS 只回填该卡精确 skill_ref，并重新检查输入/输出合同；分析 stale，语义变更令旧证明失效。即使 child 发布过程产生批量 wrapper，回流程选择单能力，不填 wrapper workflow。
6. 父稿被并行修改或卡片被删除：不覆盖，保留新能力，返回父稿当前状态并展示可重新选择的精确新版本。重复回调幂等；第二个不同能力不能替换已完成返回。取消/失败只返回父稿，不能创建重复卡片。
7. 刷新、关闭、换浏览器、Redis 24h 到期，仍按 formDraftId 恢复 PG 原稿/context；原已 Apply version 以 generation_json 与正式版本交叉核对。恢复正式 session 复用第 1 期 form-only 恢复，不恢复旧 active_turn/lease。父表单已归档/删除或上下文被明确撤销时展示原因和新能力详情；不能以 Redis TTL 为理由要求重填。

导航复用 `frontend/src/lib/skill-studio-navigation.ts:normalizeStudioReturnHref/normalizeStudioEditorHref/withStudioReturnTo` 的站内 allowlist。第 1 期尚未承诺 seed/onPublished，按 §8 本模式补薄接口。正式身份只由服务端 Apply/Publish 判定，不接受 query 参数声称发布成功。父原稿 PG 与正式 candidate Redis 分工清楚，不双写一份“永久会话”。

## 7. 试跑、发布、详情接线

拟前端 `workflow-cards/workflow-card-run-projection.ts:projectCardRunResults`：读取**该 run 的版本快照与该版本 map**，按 `(node_id, iteration_index)` 分组，不用当前草稿 map 解释旧 run。一个卡片的 container/辅助节点/body child 都要覆盖；分卡状态依真实执行排序，最先失败/取消决定该卡状态；普通完成需所有已要求节点成功，iteration 父 success 不能盖住 item_statuses 中失败。

复用 `WorkflowV2TestWorkbench` 的 runner、events、取消与现有 presenter，提取适当展示插槽，不复制整工作台。top-level statuses helper 不展示 body，需本模式增加聚合 helper；有界 outputs_summary 展示摘要并标注，完整结果经真实 child_run_id 的既有详情入口授权读取。与用户 output sample 并排，标“参考样例”，不由 UI 宣称业务正确。

**现有通用 iteration 不是全失败即停止**：`_make_iteration_runner` 记录失败项为 null、item_statuses、failed_index/warnings，但容器可成功，流程可继续汇总；现有 publish proof 查成功 full run/hash，没有“全部 iteration item 都成功”附加条件。因此：

- 单个普通 skill node 失败按原 stop policy，后续显示未执行，最终结果未生成。
- 逐项部分失败展示“部分对象未完成”，实际继续就继续显示下游与已生成输出，并明确失败范围；汇总输入显式映射完整 items+statuses，不能只滤成功项；若报告能力只有一个 text 输入，当前不凭空把同源两字段打包（merge 不满足入度，template 不支持列表），提示给该能力补两个输入或专业编辑。不能隐去 statuses 来宣称完整汇总已接通。output 额外保留各 iteration.item_statuses（非 primary）便于核对，计入 20 fields 上限。
- 不把部分失败改报“所有步骤完成”，也不在本 PR 修改 runtime/publish gate。若业务要求所有项失败即阻止整体报告/发布，是另一个运行失败策略决定，需单独授权；当前计划不会暗中承诺样板假运行的所有失败行为等于实际引擎。
- 分步/模拟测试无法发布；完整真实运行、最终输出与持久化证明由现有 gate 判断。发布页展示真实 warning/逐项失败范围与宿主 readiness；勾选仅是人工核对。

正式入口固定 parent version_id，run snapshot 记录依赖；child 后来升级不影响已发布 parent。发布前重新 GET saved draft/readiness 与 frozen manifest 核对卡片 pin；任何发生重新冻结的差异必须显示，不能悄悄发布；发布以服务端最终 transaction 结果为准。

详情优先复用同版本 cards sidecar；验证不通过则从真实图只读投影。步骤显示引用精确版本与运行 child 版本；普通记录区用第 1 期拟增强的 `listSkillRuns({skill_id,skill_version_id})` 与现有 V2 test-runs；管理员 audit 作为管理入口，分别标“发布前试跑”和“正式运行”，点击后以该次 snapshot 显示。公开/非 owner 权限沿用现有正式详情 API，不拿 owner-only `read_workflow_v2_draft` 给所有读者。没有记录显示空态，无合成“成功”。

资料选择沿用 EnhancedFilePicker 与文件 ACL。流程选择 reference 不表示 V2 child 自动消费；父 binding、子版本自身 KB bindings 和 sample 文件角色须分别显示。新流程无直接 knowledge_retrieval 节点，不能绕 authorable gate。文件包继承/下载、原文预览、沙箱恢复均不是本模式的新后端职责。

## 8. 依赖能力模式第 1 期的共用部分

本节是**待双方对齐的接口提案，不是已存在组件清单**。2026-10-09 初查 authv3 时文件尚未生成，最终复核时已交付并现场读取 [第 1 期计划](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-authv3/tasks/platform-capability/authoring-v3-phase1-implementation-plan.md)。审查快照 SHA256：`ce4a01d722871950b5a97400c600de99cbe721f09d8588ec6007de2dd743a411`（仍未实施，审前重读若发生改动）。已据其 §3–5 调整本计划：共用 PG 持久表单而非 Redis 原稿、共用 forms CRUD/prepare/generate、统一 /skill-studio/create。未修改该工作区；Claude 仍需同时审两份未实施计划。

统一位置按第 1 期计划：`frontend/src/components/skill-studio/authoring-v3/`；名称可以随第 1 期落稿调整，形状与语义需稳定。流程专有代码放 `authoring/workflow-cards/`，不抢共用 owner。

| 第 1 期对应项与本模式适配拟名 | 职责/接口形状 | 若第 1 期不提供，本模式最小方案 |
| --- | --- | --- |
| `AuthoringV3Shell`（第 1 期 FormPage 的 slot 扩展） | Header/Main、六步导航、mode choice 与原文表单外壳；props `{mode:'ability'|'workflow', onModeChange, stage, sections, stepsSlot, actionSlot}`。入口 route 由第 1 期拥有。 | 现有 Header/Main/Card/Button 包一层 flow-specific shell，装在第 1 期同页 slot；不能再建独立首页或另一套导航。 |
| `AuthoringSectionField` / `AuthoringFormState`（第 1 期 SectionFields/form_json） | 固定 section key、raw_text、field errors/annotations；form DTO `{schema_version,revision,sections,resources,samples}`，stepsSlot 专供本模式。 | 复用 Textarea/Input/Label 的薄渲染与相同 section keys；不另定义第二套能力栏。 |
| `AuthoringResourcePicker`（第 1 期 AssetRoleDialog/EnhancedFilePicker） | EnhancedFilePicker、已存 file_id/doc_id/role、引用资料与随包文件区分；`value/onChange`。不替 runtime 宣称消费。 | 直接包装现有 EnhancedFilePicker，保存资源引用并由现有 _resolve_resources 授权；不移植 proto 假上传。 |
| `AuthoringAnnotationList` / `AnalysisEnvelope`（第 1 期不提供 AI 批注；拟第 2 期共用） | 按 section/step anchor 原文批注；`{revision,platform_issues,suggestions,status}`，suggestion 无硬判权限，stale/retry/cancel。 | 首期用确定性 issues 渲染 Card/Alert；第 2 期补薄 suggestions renderer。没有 AI 实现不冒充 AI 分析完成。 |
| `useAuthoringV3Draft`（第 1 期 authoring_form_service/forms CRUD） | PG authoring_form_drafts 为原稿唯一事实；返回 `{formDraftId,revision,saveForm,readForm,flush}`；form_json 增 mode discriminated union。generation_json 只由宿主保存 session/Apply/返回关联。 | 第 1 期已明确提供持久恢复，必须复用其 PR1。若未合并，本模式 PR3 等该后端 PR，不回退 Redis TTL；不另建表或重复实现 CRUD。 |
| `AbilityCreateSeed` / `onPublished`（第 1 期未承诺，需本模式补薄 prop） | 输入 `{description,inputHint,outputHint,returnContextId}`；发布后回调 `{skill_id,version_id}`；`onCancel`，不只返回名字/version label。 | 薄 entry adapter + 现有能力创建/Apply/publish owner；若第 1 期没有新栏目的 seed 能力，直接扩展其 prop/初始 form 状态，仍不回旧对话代替已定结构表单。 |
| `AuthoringTrialShell`（第 1 期 TrialCompare 插槽扩展） | 共享文件/文本样例、输入/输出对照布局与操作；props `{sample,runSurface,resultSurface}`，runtime 自有 runner；第 1 期 TestRunner 与 V2 Workbench 分别接 runSurface。 | 包装 V2 TestWorkbench 与现有 sample picker；不套 TestRunner 的能力运行合同硬替 V2。 |
| `AuthoringPublishConfirm`（第 1 期 PublishConfirmation 插槽扩展） | 版本说明、核对句、saving/publishing 状态；slots `{dependencies,readiness}`、`onConfirm(versionId,note)`。 | 使用 WorkflowV2PublishDialog/现有 Dialog+Checkbox；实际 publish/readiness 仍原 owner。 |
| `AuthoringDetailShell`（第 1 期 SkillDetailPage slots） | 名称/选中精确 version/records/resources/professionalHref slots，正式入口。 | flow-specific detail wrapper 复用 V2FixedView/BusinessView/audit/detail，后台 API 不重建。 |
| 单能力批量 eligibility 与发布后入口（第 1 期未提供泛化批量） | 第 1 期仅通用 deep_agent/text 合同，明确不自动推导表格/病历/JSON 合同；不可假定新能力发布后即有自动批量。将来批量 owner 可返回 `{available,entryHref,reason}`。 | 本模式只指向现有受支持批量入口，不 materialize 泛化 wrapper；未知资格写“该能力当前没有已准备好的批量入口”，不让用户为单能力硬建流程。所有能力自动批量是尚未覆盖的已定产品方向，应由独立能力批量计划补资格/生成/发布设计；本计划不声称第 1 期或本模式已完成它。 |

后端共用 PG form/恢复、前端 api.ts、统一 /skill-studio/create 和 route ledger 以第 1 期 owner 为准；本模式只加 workflow 分支 union、cards sidecar、call-contract 与往返上下文。任一第 1 期方案与本节冲突时，先调计划和接口适配，不平行做第二套共用系统。

## 9. 可独立合并的 PR 序列

合并图：PR1 → PR2 → PR3；PR4 依赖 PR2/3 + 第 1 期共用填写页；PR5 依赖 PR3/4 和第 1 期 PR5 的普通历史过滤（可先独立合并该过滤小增量）；PR6（分析第 2 期）依赖 PR4 + 共用批注接口。PR1–2 可独立先做；PR3 需第 1 期后端 PR1（PG 表单），但 PR1–3 均可在第 1 期前端表单合并前先做，保持普通用户入口未接通；PR4–5 形成可使用闭环后一起开放。每个 PR 为独立可审 diff，不借“审计划”授权 commit/push/merge/release。

规模为含测试的审阅估算，不是承诺工期；新文件函数均标“拟新增”。不做 benchmark、真实付费大循环；mock/offline 与隔离 PG 验证优先。

### PR1：精确调用合同与显式 JSON 文本交接

- Owner：`general_workflow_v2_registry.py:skill NodeSpec`、`general_workflow_v2_service.py:_v_skill/DbDependencyResolver.resolve_skill/build_workflow_v2_skill_catalog`、`general_workflow_v2_executors.py:exec_skill`；拟 `general_workflow_v2_studio_projection.py:read_workflow_v2_call_contract`、`workflow_v2_studio.py:api_workflow_v2_call_contract`、`api.ts` 类型。
- 改动：按精确 pin 的合同薄投影；目录保持既有 live eligibility 与 current API 形状，不通过旧 available-for-workflow 接口；input_encoding 可选声明及限定类型桥接，复用已有 JSON stringify/来源。修正合同投影的版本 label/原始类型信息；不广泛开放所有历史版本列表。
- 数据/接口/DDL：新增只读 call-contract GET；skill config 增可选 input_encoding，属于执行定义并改变语义 hash；catalog 增字段需兼容旧消费者。无 DDL，不改 schema_version=1/17-node 数目；无声明旧图保持原行为。
- 必要性/延期：没有精确合同就不能保证 UI pin 与输入一致；没有编码桥接就不能合法完成 list→text 报告链。延期会阻塞 PR2 正向用例。
- 测试：unit 精确版本/已发布/ACL/ready/外写拒绝、无合同/nullable 输出、known list→text 无声明拒绝、有声明通过、错误 target/key/null/resource 拒绝、运行 JSON 原值与 refs 不丢、改 encoding 使 hash 改变；PG 用 `tests/support/pg_temp_schema.py` 建两版 child 验证旧 pin 与最新不混淆、撤回/权限变化拒绝；DOM 用 call-contract 错误/未知字段显示测试。
- Claude 浏览器点：在现有画布/测试 fixture 上确认目录仍能选能力，合同字段为业务名；没有上线新的创建入口。本轮未浏览器验证。
- 风险/回退：新的 encoding 是有意执行配置扩展，应先部署兼容 reader 再开放 writer；若回滚到不认识字段的旧后端，已存新定义不能运行，不可声称前端回退即可。紧急回退先关闭卡片新写入并保留兼容 reader，精确版本可继续使用；新字段失败时保留用户稿，不静默删除 encoding。
- 规模：约 6–8 文件，S/M（1–2 开发日）；可先合并。

### PR2：卡片 DTO、确定性 compiler、平台错误映射

- Owner：拟 `schemas/workflow_cards.py`，`services/workflow_cards_service.py:validate_workflow_cards/assemble_workflow_cards`；接现有 `compile_workflow_v2_for_version/validate_workflow_v2_candidate`，禁止另造 node spec。
- 改动：§4 全部映射子集、ID/map、固定 errors；无模型搭图；不完整保存原稿但不提交非法 candidate。限制从 live catalog/registry 取，引用精确合同。
- 数据/接口/DDL：新增 workflow_cards/v1 DTO；纯 compiler 暂无新线上 API，PR3 接第 1 期 forms/{id}/prepare 的 workflow 分支，返回 `{revision,issues,projection?,step_node_map}`，只校验不生成业务版本、不绑定资产。复用 form owner ACL；纯保存/预检查无模型，不要求资格 ready，正式生成仍走现有 session 资格。禁止 forged graph/manifest。无 DDL。
- 必要性/延期：否则“按卡片固定生成”仍是模型/前端猜测，验收 hash 与必须修改无事实 owner。
- 测试：unit 同输入同 hash、顺序/重排与引用变化、each/all、合法 merge 控制入度、单来源免 merge、JSON 编码、文件读文本、最终 fields、节点上限与 forbidden body；mock resolver 不替代真实资格。PG 用 2–3 个合成 published child，验证 compile→现有 Apply 仅一未发布 parent、exact manifest。DOM 测 pure card model/固定错误文案，暂不造线上表单。
- Claude 浏览器点：未接入口时只核对后续可用 fixture 与既有画布图合同；不能宣称本 PR 已完成用户界面。
- 风险/回退：错误映射漂移、unknown path 被误当类型证明；固定规则覆盖已知类型，unknown 单独标识并留给真实试跑。不调用新 endpoint 即回旧行为，原图无变化。
- 规模：约 5–7 文件，M（2–3 日）；可先合并。

### PR3：共用持久表单、Apply 元数据、可逆投影与往返上下文

- Owner：第 1 期拟 `authoring_form_service.py`/forms schemas/routes 的 mode 分支；拟 `workflow_cards_service.py:project_workflow_cards`；现有 `general_authoring_session_service.py:create_session/submit_candidate/apply_session/project_baseline_snapshot`、`general_authoring_service.py:_session_draft_payload/_authoring_meta/apply_session_candidate`；`general_workflow_v2_service.py:autosave_workflow_v2_draft`、`workflow_v2_studio.py`。
- 改动：复用 PG 原稿 revision、generation_json 稳定 form→session→Apply 关联（第 1 期 §3.6）；prepare 走确定性 cards compiler，generate 把完整合法图提交现有 candidate/Apply，零 AI 建图。Apply 仅写未发布版本，并携带 server-verified cards sidecar。Redis 仍只有正式候选与 lease，不能成为原稿持久真相。return context 存父 form 宿主域并通过 owner/CAS 回填；原文不因 TTL 丢失。
- 数据/接口/DDL：**不新增本模式表或列**；依赖第 1 期 `authoring_form_drafts` 的 PG DDL。form_json 增 mode=ability/workflow 的 union，旧无 mode 记录视为 ability；workflow schema 只新增 cards/start/output。generation_json 加宿主管理 workflow return/context/编译元数据，不能客户端写。既有 authoring_meta_json 加 `workflow_cards:{schema_version,cards,step_node_map,execution_definition_hash}`，保留其他 meta/GENERAL_AUTHORING_SCHEMA。
- 接口：复用 `POST/GET/PUT /general-authoring/forms`、`/forms/{id}/prepare`、`/forms/{id}/generate`，workflow generate 分支仍 recheck catalog/ACL/qualification，不旁路。仅拟加 `POST /forms/{id}/workflow-return-context` 与 `POST /forms/{id}/workflow-return-context/{context}/complete`，分别登记/关联/取消/精确发布返回；可独立浏览器 adapter 消费，不造第二个 forms CRUD。
- Applied 后编辑：拟 `GET/PUT /workflow-v2/skills/{id}/versions/{v}/cards`；GET 是 owner 草稿投影，普通正式详情走原版本授权接口；PUT 带 expected_draft_etag_hash 和 expected_cards_hash，PG 行锁下同时核对、server assemble/校验，一事务写 compiled_dsl+meta。先 Apply 前 PG form 为输入 owner；Apply 后图为执行 owner，继续填写生成改稿必须记录精确基线并走原 revise。两个 owner 不在后台互相同步写；旧表单仅保存版本链接/原文历史。canvas autosave 继续原 route，sidecar stale 时 recognizer 读真实图，不用旧 form 覆盖。
- 必要性/延期：避免 Redis 过期丢稿、重复 Apply、回调/多标签覆盖与发布图被卡片改写；延期不能完成新建能力返回与专业编辑往返。
- 测试：unit recognizer 全节点覆盖、复杂只读、position、label/版本/输出还原；PG form owner/CAS/跨浏览器读取、TTL 后已 Apply 唯一版本、commit 后 Redis 响应失败、重复/伪造返回/删卡/取消；图+meta 原子保存、published 拒写、基线漂移。复用第 1 期隔离 PG 迁移测试，新增 mode/schema 向后兼容；Redis 继续现有 fake CAS/lease 测试，不需新增永久域。DOM 状态恢复 adapter 测试。
- Claude 浏览器点：真正交互在 PR4 集中验证：保存后关闭/换浏览器、Redis 会话过期恢复、跨页面精确发布返回、并行标签冲突。PR3 不以原型通过冒充持久化/API通过。
- 风险/回退：PG form 与正式 Apply 之间的时间窗复用第 1 期稳定身份/幂等恢复；未准备好该 owner 则等后端 PR1/相关恢复增量，不双建表。关 workflow mode 写入后已有图继续运行，保留 form/meta，无删除迁移。
- 规模：约 8–12 文件，M/L（3–4 日）；依赖第 1 期后端 PR1 与 form 恢复合同，可在其前端 PR3 合并前先做。

### PR4：共用填写页接流程卡片、设计概要与新建能力返回

- Owner：第 1 期统一 entry/shell/form；拟 `workflow-cards/WorkflowCardForm.tsx/WorkflowCardInputMapping.tsx/WorkflowCardDraftPreview.tsx/useWorkflowCardDraft.ts`；`api.ts`、`skill-studio-navigation.ts`；旧专业路径 owner `CapabilityAuthoringShell/ai-create/page.tsx` 保持接通。
- 改动：样板四项卡片、增加删除排序、固定版选择与必要输入映射；共用文件/资料/样例；平台必改显示、原稿恢复、生成后进入 saved version。seed/context 与真实发布 callback；专业编辑站内导航。本模式在第 1 期 FormPage 增加 mode slot 并保留两类原稿；第 1 期原计划不显示 flow，本 PR 才接入口，普通流程不跑对话搭图。只有 PR5 闭环准备后才把入口视为可发布生产路径。
- 数据/接口/DDL：仅消费 PR1–3、共用 props；无 DDL/新持久真相。统一 route 若第 1 期已提供不再新增；如需 flow 详情 query，显式复用同页 mode+version，不开另一个平行“创建能力”产品入口；route ledger 权限在第 1 期 owner 中一起验证。
- 必要性/延期：这是已认可样板的真实交互与往返落地，缺它用户仍需画布/对话。
- 测试：unit draft stale/切模式保留/选版本变合同；DOM 增删排序、缺能力无法生成 executable draft、未完成可保存设计稿、field source picker、冲突/错误/过期/刷新、取消/Apply 未发布/发布回填精确 version/重复回调/删卡；旧入口保持。
- Claude 浏览器点：1440/390 同真实壳层，无横向溢出；输入文字、错误定位焦点、排序键盘可达、选择器业务名称与固定版；全新能力取消回、保存草稿关闭/换浏览器/Redis过期恢复、发布回原步骤、两标签冲突；专业编辑修改后按可逆/只读返回。用真实数据/脱敏样例，mock 只验 UI 不验运行。
- 风险/回退：共用文件/入口冲突、新能力已创建却返回失败；服务端 context 可恢复，详情中仍可找到能力。撤去 flow slot 恢复旧专业入口，保留草稿，不删能力。
- 规模：约 8–11 文件，M（2–3 日）；等待第 1 期表单（若缺组件用 §8 最小 wrapper，经对齐后实施）。

### PR5：分步真实试跑、版本发布确认、详情/正式运行

- Owner：`v2/WorkflowV2TestWorkbench.tsx/workflow-v2-run.ts/WorkflowV2PublishDialog.tsx/WorkflowV2PublishSuccess.tsx/GeneralWorkflowV2EditorPage.tsx`，拟 `workflow-cards/workflow-card-run-projection.ts/WorkflowCardRunResults.tsx/WorkflowCardDetail.tsx`；`UnifiedSkillRunPage/SkillRunDetailPage`；后端复用 studio projection、audit_service，不改 executor/publish gate。
- 改动：卡片聚合+逐项展开、child result 跳转与样例对照、partial warnings；共用发布壳增加 fixed dependency 列表，读取真 readiness/publish-result；详情准确版本/试跑/正式记录、旧复杂图只读+画布。普通入口完成完整试跑后发布，正式运行使用发布版。
- 数据/接口/DDL：不新建 run 表/结果协议；不新增运行 API；普通历史消费第 1 期精确列表过滤（其 PR5 未合并时等待该增量，不开放 admin audit 给 member）。现场 `general_task_service.py:build_skill_version_snapshot` 明确排除 compiled_dsl/内部 meta，故需在该 owner 加 **最小可公开 workflow_cards_display_snapshot**：step_id、node map、已可展示的业务 label、能力名/固定版，不含七栏原稿、原始输入、资源ID、全部配置或 graph。两条 run 入口共用此 snapshot owner，不改 trace schema/ACL。旧 run 无 map 则逐节点展示历史结构，不补当前 map。无 DDL。
- 必要性/延期：否则卡片完成状态/历史版本会误读 trace，无法完成真实闭环。
- 测试：unit `(node_id,index)` 聚合、多个 item、partial/取消/未执行、辅助 merge、摘要与完整结果区分、不同 run 版本 map；PG真实合成 children/离线模型：持久化 parent-child exact version、full proof、语义变更失效、position 不失效、child 升级不替旧 parent、failed/selected/production 不证明 publish；DOM逐卡结果、发布 warning/固定 pin、勾选不绕 gate、运行记录/失败结果、public/owner权限。
- Claude 浏览器点：三条 §1 脱敏链从填写到正式运行；单步失败后未执行；逐项部分失败并与 runtime 实际继续状态一致；输出 null/路径缺失能定位；试跑结束刷新后记录仍在；发布后升级 child 再跑 parent 仍使用原 pin；历史版本详情不串；复杂画布返回不丢图。浏览器真实输出证明交接/产品闭环，不替代临床正确性验收。
- 风险/回退：trace 摘要不足、同卡多 item被覆盖、snapshot漏 meta；严格读取 persisted keys，不补造。回退显示原 V2 TestWorkbench/FixedView/专业画布，已发布图与原运行器继续使用，关普通卡片入口即可。
- 规模：约 8–12 文件，M（2–3 日）；依赖 PR4，不等 AI 第 2 期。

### PR6（Later，第 2 期）：按步骤 AI 建议

- Owner：第 1 期共用批注/分析接口；拟 `services/workflow_cards_analysis_service.py:analyze_workflow_cards`、schema 建议 envelope 与前端 annotation adapter；复用 `authoring_model_governance.resolve_authoring_route`/原 LLM structured call/cancel/stability。
- 改动：仅 §5 三类建议与原文定位、revision stale；平台必改由 PR2 已独立完成。不是把 build/revise 的工具循环套到普通用户分析。
- 数据/接口/DDL：复用共用分析 route 的 workflow 分支；若不存在，只加 session scoped analyze endpoint，不改 model/task routing policy/budget/qualifications。无 DDL；输出只保存当前原稿 revision 的分析结果，无运行授权字段。
- 必要性/延期：用户已定第 2 期帮助理解缺能力/交接/单位，延期不阻塞确定性生成/运行；首期页面明确显示平台检查，不虚称 AI 分析已上线。
- 测试：unit mock 模型虚构版本/硬限制一律只能建议、source_quote定位失败降级、取消/超时、旧 revision不覆盖；PG N/A（不加 PG持久化或业务写）；DOM stale/retry、忽略建议仍可生成、必须修改只由平台事实。复用现有 authoring_route回归，禁止新增大 benchmark。
- Claude 浏览器点：建议定位到正确 card/栏目，小屏查看批注、改字段立即 stale；AI 失败不损稿、不误标通过、建议不自动改能力/图；没有必改时可生成。
- 风险/回退：建议冒充确定事实、延迟旧回复覆盖。通过来源分型+CAS；停用建议界面/endpoint，PR1–5 确定性闭环保留。
- 规模：约 4–6 文件，S/M（1–2 日）；单独第 2 期授权与审查，不捆首期合并。

## 10. 验证执行纪律与 Claude 审查重点

以上测试本轮**均未执行**。本轮只做 git/read owner/GET 库存与文档一致性检查，没做 browser 或 runtime smoke。未来实现按风险执行：先定向 unit，再隔离 PG（不能写日常生产 schema）、DOM/typecheck，再经授权的少量真实脱敏流程和 Claude 浏览器走查。不要把 mock/DOM 结果写成真实试跑已通过。

定向回归已有：`test_general_workflow_v2_registry/service/runtime/node_contract_snapshots/test_scope`、`test_general_authoring_session` 与 `test_general_authoring_service`；专项批量/encounter 相关现有 test 仅在触及 owner 时跑。前端用现有 tsx DOM 测试风格、`workflow-v2-definition/run/publish/autosave/history` 与 `UnifiedSkillRunPage.workflowV2.dom.test.tsx`，再 `tsc --noEmit` 与 route-ledger（仅入口/权限变动时）。新增 named tests 跟各 PR，不跑与目标无关的大套件/付费评估。

Claude 应优先回答：

1. PR1 的显式 JSON 交接是否必要、是否只处理明确 transport，未削弱证据/权限/版本 gate？能否按已读 owner 找到更小可复用路径？拒绝时需指出具体可运行替代，不能只说“复用 merge”。
2. compiler 与 inverse 是否覆盖全部生成节点/边/配置，能否保证复杂图只读而不丢内容？控制图的 merge indegree 与 ValueRef 上游关系能通过原 validator？
3. 第 1 期拟议 plan 与 §8 的 PG form/mode union 是否一致，谁拥有入口、onPublished 与第 2 期批注？缺项是否只需最小 wrapper，避免重复生命周期？
4. form revision/session CAS、PG ETag、immutable version、return context 是否各守边界？精确 pin 后 capability 升级/权限变化是否可解释且无静默替换？
5. 是否如实表达 iteration partial success 与现有 proof，没暗增全平台 fail-fast/发布规则？history 是否绑定真实 run snapshot，而不是新草稿？

计划审查结论要求 `APPROVE / CHANGES REQUIRED`，基于当前代码独立检查。本轮不发消息给 Claude、不调用外部委派工具；用户交 Claude 审后才进入另一次授权实施。

## 11. Now / Later / Not needed 与未验证事项

**Now**：PR1–5，顺序卡片/精确合同/必要 JSON 交接、同 owner 原稿、可逆范围、能力往返、真实分步结果、既有发布/详情/正式入口。必要性全部对应 §1 完成条件；未形成闭环前不把普通流程入口宣布上线。

**Later**：第 2 期 AI 分析；单能力通用自动批量的独立接线计划（现有专项覆盖有限，第 1 期未纳入，不改用户已定方向）；更多卡片可逆结构/多能力 body/更强输出类型合同；如用户要求“部分对象失败即阻断汇总/发布”，单独讨论失败策略。均不趁本次扩大。

**Not needed / 明确不做**：

- 不改模型、路由、资格政策、预算/并发上限、全局 evidence/CompletionReceipt/发布门；MiniMax-M2.7 与任何 MiniMax endpoint 禁止，不选、不推荐、不带入新配置，发现冲突先报告。
- 不触发任何 Paseo 相关工具、技能、CLI、插件或服务；不新增 Node/Pi runtime/后台 service。
- 不新建 workflow runner、画布、通用 schema/规则引擎、任意数据转换协议；不把流程模式变成直接 LLM/检索/外部操作设计器。
- 不推广单能力批量生成为全平台自动发布政策；不把临床 method/子 workflow 接成普通 skill；不绕当前专项 profile/authorable/catalog gate。
- 不做沙箱环境恢复、二进制包继承/下载、全平台资产/KB迁移、现有历史图批量改写、新治理页面、部署/性能/大规模 benchmark。
- 不扩展文件/患者数据授权、自动给 child 绑定父资料；不改业务临床检查标准/阈值；不把样板展示当安全/临床验收。
- 不 stage/commit/push/merge/release；不清理 `.codex-out/` 或其他工作区。

尚未验证：本分支部署/实际试跑；样板 1440/390 像素验收；第 1 期拟议共用接口尚未实现/共同审定；选定业务能力输出是否真的包含所需 path/列表及 child 对 file 的消费合同。以上不阻止把计划交 Claude，但会阻止把相应接线宣称可用。没有明确列表/输入合同时用待准备/换能力/专业编辑，不脑补。

按 `docs/skill-authoring/SKILL_CREATION_PROTOCOL.md` 第 4 步“最后必须明确询问用户是否确认；未确认前不得进入实现”：**请在 Claude 审完并对齐第 1 期计划后，确认是否按本计划（含 PR1 显式 JSON 交接、PR1–5 首期范围、PR6 留第 2 期）实施？本轮止于计划。**
