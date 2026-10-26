# 能力运行与结果页改造：只读核实报告 v1

核实日期：2026-10-26。当前分支 `main`，HEAD `9d27c62f6fd0c18ba4c218f00763ecfbdef71eec`，符合指定基线。完整读取了 plan.md，并检查六份本地设计图源文件。不讨论 plan §2，不重新设计。

结论：**CHANGES REQUIRED**。目标可以沿现有运行链实现，但方案对病历壳生成现状、入口回退、运行查询数据源、执行事件投影和可删除依赖存在遗漏。先修订这些接线说明，再实施。

证据边界：本次没有修改生产代码、数据库或 Git 状态，没有读取 .env、密钥或 secrets 文件，没有运行测试或真实技能。工作区原有四个 tracked 文档修改及大量 untracked 内容均未动。数据库 TCP 与 `/tmp` socket 查询均被沙箱拒绝：`Operation not permitted`。因此本报告的 SQL 均为**待执行的只读查询，不是查询结果**；无法确认本机缺壳技能和多轮技能的实际清单，也无法确认在线索引。方案列的三个技能 ID 不能据此视为已核实。

以下路径均相对于仓库根目录；行号以本次基线工作区代码为准。

## §1 锚点核对

| 条目 | 属实？ | 正确锚点与核实结果 |
|---|---|---|
| 1：两个创建入口 | 是，但不是同一路由 | `frontend/src/components/capabilities/CapabilityLibraryPage.tsx:427-428`：分别去 `/skill-studio/create` 和 `/skill-studio`。描述为“功能重叠”准确，不能写成 URL 相同。 |
| 2/5：批量壳作为流程展示 | 是 | `backend/app/services/capability_library_service.py:268-283` 按 skill_kind/runtime/category 判流程；`:286-318` 判固定只读；`:343-347` 返回只读链接。原行号有效，但不包含病历壳生成原因。 |
| 2/5：表格发布后生成 | 是，有条件 | `backend/app/services/authoring_table_batch_service.py:29-98` 仅对相应 authoring intent 生成；`:101-124` 才是尝试跟随自动发布，不保证所有壳都发布成功。导入分支 `:39-47` 另走部署载荷。 |
| 2/5：病历只能在创作会话手工生成 | **否** | 已有 `backend/app/services/authoring_record_batch_service.py:5-53` 自动生成草稿；发布 API 在单份提交后调用，见 `backend/app/api/v1/skills.py:3328-3330,3384-3389`。另有重试生成接口 `:3424-3437`。目前缺的是自动发布，不是自动生成。 |
| 2/5：list<encounter> 导致只读 | 是 | `backend/app/services/capability_library_service.py:309-313` 明确如此。`batch_check_service.py:648` 是选壳入口，不是生成或只读判定。 |
| 2：无病历输入技能默认 chat | 有条件属实 | `backend/app/services/skill_service.py:793-807`：encounter 输入返回 None，case 返回 case_workspace，显式非 chat launch_contract 返回 None，其余返回 chat。不是“所有无病历输入都进 chat”。 |
| 2：对话页拒绝病历交给指定技能 | 是 | `backend/app/services/patient_record_chat.py:45-50` 不接受 pinned_skill 会话；`:177-181` 拒绝 requested_skill_id/version 等混合输入。不要删除该服务，它也是病历普通问答链路。 |
| 3：运行页技术信息和通用输入 | 是，部分锚点只是计算逻辑 | `UnifiedSkillRunPage.tsx:518-521` 是 overview 数据计算，实际上屏在 `:1862`；准备项计算 `:1597-1611`，卡片 `:1868-1875`；诊断 `:1927`；通用输入 `:2115-2121`。文件位于 `frontend/src/components/skill-run/`。 |
| 3：运行后不跳、URL 不含 run_id | 普通提交分支属实，不能涵盖所有批量 | `UnifiedSkillRunPage.tsx:1206-1210` 只写 React 状态；`:1692-1749` 内嵌结果工作区。病历批量已经跳转：`frontend/src/components/skill-run/BatchCheckLauncher.tsx:54-58`。 |
| 4a：详情标题固定、缺运行信息 | 基本属实 | `frontend/src/components/skill-run/SkillRunDetailPage.tsx:90-103` 固定标题。`RunWorkbenchShell.tsx:55-138` 没开始时间，但已有 versionLabel 属性。后端 `backend/app/services/skill_run_router_service.py:702-730` 已返回 started_at/ended_at/duration_ms、版本快照；缺的是明确的能力名、运行人显示名、对象展示信息和实际版本展示接线。 |
| 4b：作者结果和重复提醒 | 是，来源需区分 | `frontend/src/components/skill-run/RunResultRenderer.tsx:120-127` 已优先 AuthorResult，并已有折叠原始记录。实际重复展示在 `frontend/src/components/result-view/AuthorResult.tsx:132,147-149,161,173`；出处在 `:160,172`，是字段/分节级。 |
| 4c：Excel 后端已有，单次页没接 | 是 | `backend/app/api/v1/skill_runs.py:273-295` 支持作者样式单份/批量 Excel，单份详情页未接按钮。`frontend/src/components/result-view/AuthorResult.tsx:180-181` 已有 sections 的 HTML `.doc` 下载，不是服务器生成 docx。 |
| 4d：开始/结束分行导致终态仍转圈 | 是，但并非所有事件都不合并 | `frontend/src/components/skill-run/RunExecutionLog.tsx:20-27` 图标只看事件；`:30-50` 已合并 workflow_step 组，工具调用没有合并。运行 terminal 目前只用于空态文案。 |
| 4e：工具名丢失、参数只留参数名 | 部分属实，根因不完整 | `backend/app/services/skill_run_router_service.py:1107-1164` 是标题兜底和投影。工具名原本在事件 label 和 payload.tool，开始参数在 payload.args，见 `deep_agent_tool_runtime_service.py:5647-5657`。病历工具 `patient_record_tool_catalog.py:25-27` 确实删参数值；更直接的问题是 `:34-35` 输出 title/summary，消费者读取 display_title/display_summary。详见 E。 |

## §2 逐条回答 A–G

### A. 壳识别、生成、发布、导入与补建

**A1：识别已有可复用函数，但没有两种壳统一的识别函数。**

- 病历：复用 `backend/app/services/batch_check_service.py:32-50` 的 `fixed_batch_child(conn, definition)`。它验证冻结子依赖、发布时状态、禁止外部写、子版本存在，再与平台固定图的 execution hash 比较，返回精确 skill_id/skill_version_id。比名字包含“批量”、出现 list<encounter>、单看 record_batch_entry 都可靠。登记字段 `record_batch_entry` 是可追踪来源，但历史手工固定壳没有该登记也可能有效。
- 表格：先用单份版本 `authoring_meta_json.table_batch_entry` 的**反向登记**确认平台关联，再验证目标精确版本的 `user_table_review.qualified_definition` 和 `judge` 子技能身份。登记写入见 `backend/app/services/authoring_table_batch_service.py:89-95`，图语义验证见 `backend/app/services/user_table_review.py:80-114`。
- 已有 `capability_library_service.py:78-97` 的 `_is_table_review_entry`、`_table_batch_run_entry`，可复用资格检查和可运行 URL 解析，但不能单独用来判断“平台自动生成”。`qualified_definition` 明确允许作者修改提示词/查询/范围；**“符合表格图形、里面调用了 reviewer”不等于自动壳**，否则会隐藏作者自建流程。
- 统一函数应同时返回关联子技能及精确版本；壳隐藏应在列表计数、筛选和分页之前完成。识别隐藏不能删掉运行资格解析所用的 runtime_map 条目。草稿不发布、不清理；自建流程不因有 iteration/skill 节点就被隐藏。

**A2：已经自动建草稿；管理员试跑和发布限制仍由代码强制。**

历史证据：`encounter_batch_workflow.py:1-5` 明确“复用现有 V2 接缝、发布仍需成功试跑证明”。该注释在提交 `5b27b9533`（2026-10-04）已存在。`tasks/skill-framework-v2/record-skill-path-fix-plan-2026-10-20.md:35-39` 明确决定自动备草稿、管理员试跑再发布；`:78` 解释后来为何允许管理员替成员所有者提供试跑证明。对应提交 `d115947a9`。

当前强制点：`backend/app/services/skill_service.py:3209-3215` 禁止非管理员发布固定病历壳；`general_workflow_v2_service.py:3529-3563` 只接受有效管理员的精确图、依赖、模型快照试跑；`:3656-3723` 执行真实发布证明门禁。表格有专门 follow-single 例外 `:3614-3653,3698-3705`，病历没有。

**原因判断**：找到的是沿用通用 V2 发布证明、限制验收权限的明确历史决定；没有找到“每次更换已批准单份版本后，纯固定壳仍必须另做人工业务审核”的独立论证。壳确实没有独立业务判断，但仍有资源绑定、冻结、权限和汇总行为。单份已批准不能在当前代码中自动代替壳试跑证明。

建议最小改法：扩展已有病历生成服务，新增**只针对完全匹配平台固定图、精确已发布合格子版本、无外部写的内部跟随发布路径**，由正式发布服务重新验证；原有单份病历批准、普通工作流试跑和发布门禁保留。不能只在发布钩子里直接调用 publish_version 并宣称完成，也不能全局免除 V2 试跑。保留现有“单份先提交、壳另事务、失败可重试”的边界，见 `skills.py:3384-3421`。

**A3：content_release 需要覆盖入口，但不能直接套普通 authoring 钩子。**

`authoring_record_batch_service.py:19-21` 明确排除 content_release；表格服务 `:39-47,127-180` 明确要求部署携带经过核对的载荷，不凭源草稿重新生成。内容激活直接调用 `publish_version`，见 `backend/app/services/content_deployment_service.py:2986-3018`，不会经过 `skills.py` 的提交后生成钩子；表格有专门部署接线 `:2310-2318`。

因此，“所有来源的可批量病历技能最终都有匹配已发布壳”需要把内容激活作为接线入口；但需在方案明确**导入的是源资产中的壳，还是目标机派生壳**，保留部署 provenance/回滚边界。当前普通钩子是主动跳过，不是遗漏一行调用。且 general skill codec 目前仅特殊处理 table_batch_intent/entry，见 `backend/app/services/general_skill_release_codec.py:226-249`；不能假定 record_batch_entry 已能原样跨环境运输。此项只需补清本次接线边界，不另造发布体系。

**A4：缺壳清单未能进行本机 SQL 核实；推荐一次性补建脚本，不在运行时建。**

运行时只选已验证发布壳的行为属实：`batch_check_service.py:648-674`。脚本应先输出候选清单，复用识别、生成和正式发布路径，按**单份版本**幂等；已有匹配手工发布壳优先复用，不能只看到 record_batch_entry 为空就重复创建。现有登记的同版本幂等逻辑在 `authoring_record_batch_service.py:22-25`。失败不撤销单份发布。

下面 SELECT 可查“已发布病历版本—登记—已发布候选壳”矩阵，不读患者正文。**尚未执行成功。** `published_candidates IS NULL` 可确认没有该冻结子版本候选；非空仍须调用 `fixed_batch_child` 验证完整图，并检查可运行权限，不能拿 JSON 外形当最终有效证明。

```sql
WITH singles AS (
  SELECT s.skill_id, s.skill_name, sv.skill_version_id, sv.version_label,
         COALESCE(NULLIF(sv.authoring_meta_json,''),'{}')::jsonb AS meta
  FROM skills s JOIN skill_versions sv ON sv.skill_id=s.skill_id
  WHERE s.status='published' AND sv.is_published=1
    AND EXISTS (
      SELECT 1 FROM jsonb_array_elements(
        COALESCE(NULLIF(sv.input_schema_json,''),'{}')::jsonb
          ->'fields') f WHERE f->>'type'='encounter'
    )
), wrappers AS (
  SELECT s.skill_id, sv.skill_version_id,
         COALESCE(NULLIF(sv.compiled_dsl_json,''),'{}')::jsonb
           #> '{frozen_dependencies,skills,check_record}' AS child
  FROM skills s JOIN skill_versions sv ON sv.skill_id=s.skill_id
  WHERE s.status='published' AND sv.is_published=1
    AND sv.runtime_mode='workflow'
)
SELECT c.skill_id,c.skill_name,c.skill_version_id,c.version_label,
       c.meta->'record_batch_entry' AS registered_entry,
       (c.meta ? 'content_release') AS imported,
       (SELECT jsonb_agg(jsonb_build_object(
           'skill_id',w.skill_id,'version_id',w.skill_version_id))
        FROM wrappers w
        WHERE w.child->>'skill_id'=c.skill_id
          AND w.child->>'skill_version_id'=c.skill_version_id
       ) AS published_candidates
FROM singles c ORDER BY c.skill_name,c.skill_version_id;
```

### B. /skills/[skillId]/chat 入口、多轮与专用代码

**B1：入口清单。** 对 frontend/src、backend/app 和 backend/tests 的源码搜索得到以下生产者/消费者：

| 类别 | 位置 | 处理 |
|---|---|---|
| 我的能力卡 | `frontend/src/components/capabilities/CapabilityLibraryPage.tsx:195-201` | 技能经 getSkillPrimaryRunHref；流程已直接 run。 |
| 技能详情 | `frontend/src/components/skills/SkillDetailPage.tsx:212` | 经同一 helper。 |
| 统一搜索 | `frontend/src/components/search/useUnifiedSearch.ts:51` | 经同一 helper。 |
| 智能体详情 | `frontend/src/app/agents/[skillId]/page.tsx:156` | 经同一 helper，不能只改“我的能力”。 |
| 运行页自身 | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:1798-1802` | 存在直接拼接 chat URL 的按钮，应随旧提示分支退场。 |
| 入口 helper | `frontend/src/lib/skill-launch.ts:15-38` | chat、旧 general_run 和 launch_contract.mode=chat 都返回 chat。必须一起改，否则后端返回 None 后仍回退 chat。 |
| 后端生成产品 URL | `backend/app/services/default_agent_capability_service.py:55-64` | 返回 kind=pinned_skill_chat、fresh_task_endpoint 和 product_entry=/skills/{id}/chat。 |
| 对话能力交接 | `frontend/src/components/chat/capabilitySelection.ts:248-254,273` | 使用后端 product_entry；表格附件还可能改走 table_batch_entry，不能丢 file_id。 |
| chat 页 | `frontend/src/app/skills/[skillId]/chat/page.tsx:21-26` | 调 resolvePinnedSession 后跳 `/chat/{session_id}`，本页只是入口适配器。 |

没有搜索到首页或 ChatSessionSidebarNav 直接拼 `/skills/{id}/chat` 的生产链接；侧栏历史会话进 `/chat/{session_id}`，不是本次旧技能页。`GeneralWorkflowV2EditorPage.tsx:34` 有 helper 的未使用导入，可顺手删除该导入，不代表存在另一个运行入口。market 展示入口标签来自元数据，也应更新文案，但不是额外 chat URL。

关联测试清单（修改相关断言，不整文件删）：

- `frontend/src/lib/skill-launch.test.ts:31-56`；`components/capabilities/CapabilityLibraryPage.test.tsx:11`。
- `frontend/src/components/chat/ChatView.first-send.dom.test.tsx:44,67-69`；`ChatView.capabilitySelection.test.ts:92,909`；`agentActivity.test.ts:69,417`。
- `backend/tests/unit/test_default_agent_capability_action_routing.py:118,218`、`test_agent_capability_selection_control.py:22`、`test_default_agent_capability_decision_protocol.py:122`、`test_tool_runtime_orchestration_tools.py:131`。
- `backend/tests/unit/test_launch_contract.py:395,407`、`test_record_skill_path.py:265-270`、`test_skill_run_service.py:791`。
- `backend/tests/integration/test_capability_action_fresh_task_pg.py:27`、`test_agent_runtime_phase6_pg.py:595`。
- 前端 PatientRecordRun/UnifiedSkillRunPage workflowV2 等夹具也含 preferred_entry_shell=chat，需按新入口合同调整。

**B2：不能确认“没有只能多轮对话的技能”。**

代码不存在可据此完整盘点的统一 chat_only 标志。`launch_contract.mode=chat` 只是入口合同，不足以证明任务必须多轮。旧 pinned 链确有能力差异：`backend/app/services/skill_run_service.py:1084-1121` 拼入结构化输入、历史轮次和当前消息；`backend/app/api/v1/chat.py:2778-2791` 实际调用；`:2845-2869` 还带上前轮产物。新的独立运行没有 session/history，不能宣称仅改路由就保持这些能力。

本机无法读库，因此不能提供真实技能名称清单，也不能断言不存在。以下 SELECT 可先列需审查的发布版本，再读这些版本的逻辑及使用记录判断；不是把全部 chat 合同都标成多轮依赖。

```sql
SELECT s.skill_id,s.skill_name,sv.skill_version_id,sv.version_label,
       sv.entry_shell_policy,sv.launch_contract_json
FROM skills s JOIN skill_versions sv ON sv.skill_id=s.skill_id
WHERE s.status='published' AND sv.is_published=1
  AND (sv.entry_shell_policy='chat'
       OR COALESCE(NULLIF(sv.launch_contract_json,''),'{}')::jsonb
            ->>'mode'='chat')
ORDER BY s.skill_name;
```

**B3：确定只为旧页面服务的删除项很少。**

可以删除该 `chat/page.tsx`、唯一被它调用的前端 `resolvePinnedSession`（`frontend/src/lib/api.ts:7179`），以及后端 `POST /chat/pinned-sessions/resolve`（`backend/app/api/v1/chat.py:2472-2522`）及仅验证它的测试分支。

**不能随该页面整块删除** chat_service 的 create/resolve_pinned_session：后端 `/pinned-sessions/{session_id}/new` 在 `chat.py:2525-2543` 仍调用；`/pinned-sessions/fresh`（`:2272`）被普通对话能力交接使用，前端调用在 `capabilitySelection.ts:161`。`_stream_pinned_skill`、build_pinned_skill_input_text、既有 pinned 历史会话读取、运行记录 pinned 查询也并非页面独占。需要迁移的是手工运行产品入口；保留用户已定的对话自动选用和历史可读链。

尤其不能单独把 resolve_preferred_entry_shell 改为 None 就完工：`default_agent_capability_service.py:147-154` 仍按 shell 派生 dedicated target，无 chat shell 时普通非 inline 技能可能变成 dedicated_target_unsupported。应补精确版本 run_page target，inline 自动选用的规则保持原语义。

### C. 病历运行关联、查询和索引

**C1：实际输入不是 inputs.encounter_id 统一字段。**

- 单份和病历批量子运行：`general_runs.inputs_json.general_input.<encounter字段的key>.encounter_id/version_id`。key 来自技能 input_schema，可变；写入见 `backend/app/services/general_task_service.py:1244-1251`，资源解析 `patient_record_skill_input.py:71-98`。
- 批量父：`inputs_json._batch_check.inputs.encounters[]`，写入 `batch_check_service.py:158-183`；父 skill_id 是壳，不是单份能力。
- **正式查询真源已经是 `encounter_run_bindings(run_id,encounter_id,version_id,context_json)`**。单份冻结时写入见 `encounter_skill_run_launch.py:12-26`、`patient_record_run_context.py:108-109`；批量子运行走相同 create_child 路径，重试复制绑定见 `encounter_skill_run_launch.py:128-137`。子运行 general_runs.skill_id 就是单份能力 ID。

**C2：按 skill_id 查“跑过没有+最近结论”已有实现，不必另写 JSON 扫描。**

`GET /patient-records/encounters/{id}/runs?skill_id=...&latest=true` 已存在：`backend/app/api/v1/patient_records.py:385-450`。它关联 encounter_run_bindings 与 general_runs，考虑合并病历 family、现行记录读权限、production_review，排除试跑及一份病历内部的 per-object 子执行，保留 encounter_batch_v1 子运行，并用 RUN_CONCLUSION_SQL 和完成度投影给结论。

新增列表条件应复用该关联和口径，通过 EXISTS/NOT EXISTS 和批量取最近项完成；不要对列表每份逐个请求 /runs。ran=yes 应表示有正式可见运行，失败/取消也是“跑过”，最近运行状态、时间、结论分别返回，不能拿 success 当“查完”。按技能统计可跨技能版本，最近项应带实际 skill_version_id；病历合并后不能漏掉旧 encounter_id。

**C3：接口落点与索引。**

- 列表在 `backend/app/api/v1/patient_records.py:313-344`，并非只有 q：已有 status、uploaded_by、limit、offset。当前 scope、合并 family 和 active 判定必须保留。
- hospital/source 信息还来自合并家族确认值，见 `_encounter_view` `:131-163`、`_encounter_location_values` `:167`；不能只查根 encounters.hospital 而让“显示有这个医院，筛选却筛不出”。设计图是医院/来源，方案 API 列表仅写 hospital，需补 source 或明确统一参数。
- readiness 已有统一投影 default_run_ready，见 `:144-162`；底层 `patient_record_facts_storage.py:595-603` 支持“暂停预抽取时完整目录即可运行”，不能重新写成必须 facts published。
- 索引代码已有 `idx_encounter_run_bindings_version(encounter_id,version_id)`、绑定 run_id 主键，以及 general_runs 的 skill_id、parent_run_id 索引，见 `backend/app/core/database_pg.py:3402-3404,4114-4121`。先按这些索引和关联写查询；没有依据直接要求 JSON GIN 或新字段。在线索引及数据量未验证，是否加 `(skill_id,created_at,run_id)` 等组合索引应由真实 SELECT 执行计划决定。
- ids_only 必须与列表共享 scope、筛选、合并和 readiness。它至少返回选定的 encounter_id + version_id，最多 300；不能只取分页的第一页，或 LIMIT 300 后才过滤 readiness。明确总匹配数、可选数和已返回数，避免“全选”实际漏选。

在线待查索引的只读语句：

```sql
SELECT tablename,indexname,indexdef FROM pg_indexes
WHERE schemaname='public'
  AND tablename IN ('general_runs','encounter_run_bindings','encounters')
ORDER BY tablename,indexname;
```

### D. AuthorResult 引用与重复提示

**D1：不能可靠对应字段内每一条。** `_sources` 以作者字段标签/分节标题为 key，值为引用 ID 数组；落库转成字段 key，见 `backend/app/services/author_result_service.py:348-404`。`refs` 是这些 ID 的原文/事实/依据字典，没有 sentence/span/item_index 对齐；整理模型还被要求不把编号写进正文（`:250-252`）。`skill_result_view_service.py:50-61` 原样投影字段/分节 sources。

所以采用方案已允许的分支：**保持字段/分节级引用，移到标题旁**。按换行、序号或引用顺序拆配会制造不存在的逐条证据关系。本批不改引用合同。

**D2：重复信息有三类来源，不全是同义文本。**

| 展示 | 来源 | 保留语义 |
|---|---|---|
| result_completion | `skill_result_view_service.py:18-28` 从原始报告和保存的运行证据派生；`check_result_completion.py:57-66,100` | 检查覆盖、待人工、没查成、覆盖未知；不是作者可改的结论。 |
| notes | `author_result_service.py:97-107,170-189` | 覆盖缺口、逐问题人工确认名单、范围外/无问题说明。 |
| 待人工结论/原因/字段提示 | `author_result_service.py:351-401`；展示 `AuthorResult.tsx:134-173` | 作者选待人工、全部问题需人工、字段出处没对上、必填未填；原因不等价。 |

合成“需要你看一下的”可做展示去重；原字段、来源语义、覆盖计数、字段 unverified 和人工编辑记录继续保留。不能删 notes 的逐问题名单，或让人工改结论覆盖 result_completion。原始输出链接已经存在（`RunResultRenderer.tsx:123-126`），主要是改布局。

### E. 可见权限、参数白名单和事件位置

**E1：单份绑定病历的 trace/事件权限与病历读取一致，且可能更窄；不能泛化到全部运行。**

- `/skill-runs/{id}` 经 `skill_run_router_service.py:890-903` 的对象 ACL；普通 detail 已返回 trace/workflow_trace（`:724-725`），并非仅管理员可看 trace。
- 对绑定病历，`object_access_policy.py:97-112` 优先采用病历访问，不落回部门共享 general-run ACL；`patient_record_run_access.py:9-23` 重新检查当前 encounter/version 和补充材料权限。病历权限本体在 `patient_record_access.py:16-44`：可读角色、非 chat_first、上传者或管理员。
- `/events` 还经 `check_run_technical_access`（`skill_run_router_service.py:1008-1059`）。绑定病历只要通过 bound_run_read_access 就能看，不限能力作者。界面“仅能力作者与管理员”的文字不适用于绑定病历。
- 病历批量父例外：`batch_check_service.py:449-478` 父允许 owner/admin 看状态索引，逐份内容再在 `summary` `:614-624` 检查；导出用 all-or-nothing 检查。**能看父运行不代表能看每份病历**。不可把子运行的 keywords 直接汇总进父 progress/trace 而跳过逐份 ACL。

结论：绑定单份运行中保存经过类型检查的 page_no 和限长 keywords 可行；其它普通运行或批量父不能套“能看运行就能看所有病历”的推理。新增详情摘要若读取子事件，必须按 child bound ACL；保留不可读项但不显示姓名、查询词或正文。无需另建权限体系。

**E2：白名单可用，但要按类型和工具白名单处理。** `patient_record_tool_catalog.py:137-140` 的 keywords 是搜索参数，page_no 是 PDF 原文参数。保留 page_no 为正整数；keywords 为有界字符串列表，限制总长度/项数并截断展示，其他仍只保留参数名。不要复制 source_ref、continuation、任意问题正文和路径。白名单不校验词语是不是隐私，因此安全前提是上述现行病历 ACL，不能靠截断代替授权。

院内快照读原文可以用 unit_id/record_document_id 而没有 page_no；这时展示“读病历原文”即可，不能伪造页号。其他查询工具的 query/question 参数不在这两个键中，标题也应有正确的无参数兜底。

**E3：工具名和参数的位置，及标题真正根因。**

- 原始开始事件：`event.label` 是 tool_name，`payload.tool` 是工具名，`payload.args` 是观测参数，见 `deep_agent_tool_runtime_service.py:5647-5657`。
- 原始结束事件：payload.tool、duration_ms、ok 和 display 投影，**不重复携带 args**，见 `:5938-5973`。trace step 在 `:5829-5835` 另存 tool、args、duration_ms。
- `/progress` 投影只返回 title/summary/category/group 等，`skill_run_router_service.py:1149-1165` 没返回 tool/args；`:1168-1180` 又把所有工具归入 tool_activity。前端无法只靠当前 progress 接口可靠生成次数、页码、查询词和逐次配对。
- 现成中文名已在 `patient_record_tool_catalog.py:134-145`。问题在该文件 `:34-35` 的 display hook 返回 `title/summary`，而 `_tool_runtime_event_display_payload` 原样转交（`deep_agent_tool_runtime_service.py:2969-2998`），router 读取 `display_title/display_summary`。应修这个接缝，不只修改 router 的通用兜底标题。
- 当前这条主要工具 emit 路径没有把模型 tool_call_id 写进开始/结束 payload。需要为一对事件增加共享调用关联键，并投影必要的安全元数据；用工具名配对会把同名多次调用混在一起。历史事件用有边界的顺序配对，无法确认时明确未知，不补造成功。
- 终态取消/失败也须停止动画；未收到结束事件的调用显示“已停止/未确认完成”，不能统一打成功勾。历史已脱敏的参数无法恢复，验收第 5 条应使用改造后的新运行。

### F. 两种批量能否只重跑没跑成的

**能复用现有接口，条件是“没跑成”按可重试的执行状态定义。**

| 批量 | 已有接口/服务 | 能力和边界 |
|---|---|---|
| 病历 | `POST /skill-runs/{id}/continue`；`backend/app/api/v1/skill_runs.py:408-426`；`batch_check_service.continue_batch:690-736` | 成功 ledger 项跳过；success child 复用；failed/cancelled child 建重试，见 `:267-302`。保留成功结果和父 run_id，活动执行者不重入。 |
| 表格 | 同一 continue；另有 `POST /skill-runs/{id}/table-review/rerun-failed`，`skill_runs.py:429-436` | `user_table_review.py:835-908`：continue 受每项三次上限；rerun-failed 只在父终态执行，为 failed 项刷新尝试预算，success 不动，未执行项继续。活动 child 不允许重叠执行。 |

病历的可重试判断已有 `batch_check_service.py:500-501`、`summary.can_continue:643`。缺 child_run_id 的冻结失败项不能凭 continue 重新创建有效绑定（`:270-278`），可能仍需修复权限/记录后重新发起。

**不支持自动补跑的范围**：病历 child.status=success 但报告 partial/not_completed/coverage_unknown，现有 continue 会保留该结果；“待人工判断”也不是执行失败。表格成功但需人工的结论同样不应重跑。现有前端已明确说明病历未完成/覆盖待核对报告不会自动补跑，见 `frontend/src/components/skill-run/BatchCheckSummary.tsx:54`。

建议统一按钮的可操作项采用服务端 retry_available/can_continue 和表格 ledger 状态；展示结论过滤采用 result-view 的作者结论，不把技术失败、覆盖未完成、业务不合理混为一个枚举。本批不扩展内核去补查 success 报告。按作者结论计数/筛选已有 `skill_result_view_service.py:262-274`，优先复用，而非仅拿旧 Summary 的固定合理/不合理分类。

### G. 补全退场清单

| 项目 | 同批动作 | 必须保留/迁移的消费者 |
|---|---|---|
| UnifiedSkillRunPage 普通运行结果分支 | 删除 `:1692-1749` 内嵌结果、对应 activeRunId/轮询/trace 展示状态及仅供它使用的 imports，提交后跳详情 | case 分支 Later，不跟着删；共享渲染器仍供详情和试跑使用。 |
| 运行前 overview/准备卡/DebugInfoPanel | 删本页调用和无用准备派生逻辑 | DebugInfoPanel 仍在 `frontend/src/app/(reviewer)/general-tasks/page.tsx:399` 使用，不删共享文件。SkillOverviewPanel 本次检索生产调用仅运行页，删调用后可删除其组件及独占 adapter，但要对 adapter 引用另查。 |
| EncounterSelector | 替换正式运行页调用 | `TrialCompare.tsx:12,212` 仍在创作试跑使用，TestRunner.tsx:36 还引用其类型。先迁移这些消费者才可删文件；否则本批保留共享组件并明确原因。 |
| BatchEncounterSelector | 新弹窗替代全部正式运行调用后删除 | 当前还被 `BatchCheckLauncher.tsx:8,71` 使用；不能只替换 UnifiedSkillRunPage 后删文件。 |
| BatchCheckLauncher | 合并单份/多份运行后删除正式运行页独立批量卡及组件 | 原 batch_selection sessionStorage 输入必须迁到新页面，病历中心入口 `components/patient-records/BatchRecordLaunch.tsx:24-27` 仍发送它；管理员试跑入口若仍为发布所需，迁移到创作/验收现有位置。 |
| TableReviewPrepare | 改正式运行页接线和布局，不删共享文件 | TrialPanel.tsx:124、ContentGeneralValidation.tsx:80 使用；上传、列映射、分组键和文件 hash 确认必须保留。 |
| 旧技能 chat 页及入口 | 删除页面、唯一 resolve API client/endpoint；移除 helper 和服务端 URL 的旧手工入口分支 | 自动选用、fresh handoff、历史 pinned 会话和 chat/patient_record_chat 服务不整块删。见 B。 |
| 我的能力“创建能力”按钮 | 删除 `CapabilityLibraryPage.tsx:427` | 保留去创作中心入口和其权限/开关。 |
| RunWorkbenchShell/RunExecutionLog | 替换旧布局和工具逐事件渲染分支 | 详情页仍在用这两个组件，可原位改；不能删除组件后遗漏 SkillRunDetailPage。workflow_step 合并逻辑若仍满足需求可复用。 |
| 旧结果与作者结果 | 删重复布局/重复提醒，不删结果合同 | AuthorResult、RunResultRenderer、CheckItems/PatientRecord/CheckRunner/DocumentSection 的旧结果兼容分支继续按 plan D 保留；旧输出不重算。 |

测试退场/改写：`UnifiedSkillRunPage.result-surface.test.ts` 的页内工作区断言；`RunWorkbench.dom.test.tsx` 的旧标签/逐事件断言；`ChatView.first-send.dom.test.tsx` 的旧页面入口用例；`test_chat.py:251` 的 resolve 专用测试；B 所列 URL/shell 断言。替换为跳转、新弹窗、终态无动画、共享消费者仍可用的断言，不删包含自动选用、权限或历史读取的整套测试。病历生成/门禁测试、表格首次/跟随发布测试要改成验证新窄例外，而不是删除旧保护断言。

## §3 问题清单

### P0

未发现有充分代码证据的 P0。数据库受限是核实缺口，不冒充已发现生产事故。

### P1

1. **A 按“尚无自动生成”设计，会重复造链路，且自动发布直接撞门禁。** 证据：`authoring_record_batch_service.py:5-53`、`skills.py:3384-3387` 已有提交后生成；`skill_service.py:3214-3215` 和 `general_workflow_v2_service.py:3715-3723` 仍要求管理员/成功试跑。建议：在原服务上扩展精确固定壳跟随发布例外，保留单份先提交、独立事务、失败可恢复；复用手工已发布壳。完成条件补“普通成员发布单份可产生可运行壳、失配图仍拒发、失败不撤销单份”。

2. **B 只改后端 shell 和链接，仍可能跳已删除 chat，或使对话交接无有效目标。** 证据：`skill-launch.ts:28-33` 仍从 launch_contract 回退 chat；`default_agent_capability_service.py:147-154` 依赖该 shell，`_dedicated_target:82` 没普通 run_page 兜底。建议：同时改 helper 和后端手工 target，保留精确 skill_version_id、file_id/交接材料；inline 自动选用保持原行为。对话入口变更以一条真实交接回归验收。

3. **“没有多轮专属技能”尚未验证，直接删链可能丢任务能力。** 证据：`skill_run_service.py:1084-1121` 有历史上下文，`chat.py:2845-2869` 有前轮产物继承；本机技能清单未能读库。建议：实施前补齐发布技能清单核实，将确实依赖多轮的具体技能交用户决定；不把 mode=chat 当多轮证明，不改变已定“技能运行不进 chat”。

4. **表格壳以“定义里有 reviewer”作为兜底识别，会误隐藏自建流程。** 证据：`user_table_review.py:80-112` 接受可编辑提示词/查询/范围，不能证明平台生成。建议：反向登记 + 精确依赖 + 完整图资格；无登记的历史项先列清单确认，不靠名称或任意 reviewer 节点自动隐藏。验收包含“作者自建、恰好调用同一 reviewer 的流程仍显示”。

5. **病历“跑过/最近结论”用输入 JSON 重新实现，会漏合并病历、误计内部子运行或扩大结果可见范围。** 证据：`patient_records.py:385-450` 已有绑定、family、ACL、production 和批量子运行过滤。建议：把该口径批量接入列表及 ids_only，复用完成度与作者结论；保留当前用户访问限制，不按全库 skill_id 直接泄露其他用户运行的结论。

6. **G 的文件删除清单会断创作试跑和病历中心批量入口。** 证据：`TrialCompare.tsx:212` 仍用 EncounterSelector；`BatchCheckLauncher.tsx:71` 用 BatchEncounterSelector；`BatchRecordLaunch.tsx:27` 发 batch_selection。建议：只删已替代调用，迁移 sessionStorage/固定病历版本参数；未迁移的共享文件列保留理由，不能先删后补。补病历中心选多份、详情固定版本、创作试跑三个入口回归。

7. **E 现有 progress 契约不足以可靠配对/分组；标题改错层会保留原故障。** 证据：`patient_record_tool_catalog.py:34-35` 键名错位；`skill_run_router_service.py:1149-1180` 没 tool/args/调用 ID；`deep_agent_tool_runtime_service.py:5653-5656,5938-5948` 开始/结束未共享调用 ID。建议：先修 display 键名，再补安全投影和共享关联键，最后改前端；终态失败/取消停止动画但不冒充成功。批量父展示子细节必须保留逐份 ACL（`batch_check_service.py:614-624`）。

8. **F 的“没跑成”未冻结口径，照字面实现会显示可补跑却实际跳过。** 证据：`batch_check_service.py:267-283` 无条件复用 success，`:500-501` 可重试项范围更窄；表格 `user_table_review.py:861-886` 需终态并受尝试预算限制。建议：UI 使用服务端可重试执行项；业务待人工、已保存覆盖未完成分开展示，复用当前接口，不承诺自动补查成功报告。完成条件增加一批成功+技术失败，重跑后成功项 child_run_id 和结果不变。

9. **新页头要求展示“单份能力”，实际批量父 skill_id 是隐藏壳；F 缺每项用时字段。** 证据：`batch_check_service.py:683-685` 父用 wrapper 身份；`:610-612` summary child SELECT 没 started_at/ended_at/duration_ms，`skill_result_view_service.py:152-168` 行投影也没用时。建议：父详情从冻结 check_record/judge 解析展示能力及其精确版本，同时保留执行壳身份；行查询补已有 duration/timestamps，不从当前最新版本或父耗时猜。否则设计图⑥的能力名/版本/逐份用时无法落地。

### P2（不挡目标，简列）

- **医院/来源条件少写了 source；“只看能运行”不可只看 facts。** 证据：`patient_records.py:156-158`、`patient_record_facts_storage.py:595-603`。补参数及复用 readiness；不扩展就诊模型。
- **当前不是完全没有原始输出折叠/版本属性。** 证据：`RunResultRenderer.tsx:123-126`、`RunWorkbenchShell.tsx:59`。直接调整已有区域，避免重做。
- **重试会重置 started_at。** 证据：`batch_check_service.py:719-722`、`user_table_review.py:899-900`。页头明确显示本轮开始/用时，或首轮 created_at；不要把重试后的 started_at 称为最初开始时间。
- **字段级引用、人工提示合并不应改变 Excel/Word 与页面语义。** 证据：`skill_result_view_service.py:296-331`、`AuthorResult.tsx:50-71`。复用同一完成度/说明投影，避免只在页面删重复后导出含义不一致。
- **自动建壳并非仅插入新行。** 已有服务会 UPDATE 单份 authoring_meta，发布会切换发布状态。plan §7 应改为实际写集合及失败恢复说明；本次没有执行这些写入。
- **历史事件没有参数值，不能回填真实查询词。** 新运行验证即可，旧运行有安全兜底。额外历史重算、全局重写 launch_contract、JSON 索引和批量内核补查均 Not needed。
- **索引是否需要、缺壳与多轮技能清单仍待在线证据。** 本次 SQL 被沙箱拒绝；不要把计划中的三个技能当实测清单或把预定测试写成已通过。

## §4 改动量估计

估计包含必要生产接线、新组件/补建脚本和相关测试，不含重做批量内核、case 改造、服务器 docx；同一文件跨 PR 可能重复。

| plan §5 批次 | 生产/脚本文件数量级 | 测试文件数量级 | 主要落点 |
|---|---:|---:|---|
| 1 后端基础 | 12–18 | 8–12 | 现有 record batch 生成器、壳识别及能力列表、正式发布/证明窄例外、两个发布 API、内容激活必要接线、入口/target、运行详情、encounters 筛选、事件/工具 display、补建脚本。索引文件仅有执行计划依据才计入。 |
| 2 运行页/弹窗/入口/部分退场 | 9–15 | 7–11 | UnifiedSkillRunPage、新选择弹窗与选择摘要、api.ts、skill-launch、详情/搜索/智能体卡必要接线、旧 chat 页/resolve API 删除、病历中心 batch_selection 迁移。共享试跑选择器默认保留。 |
| 3 结果/过程/批量/其余退场 | 9–14 | 7–11 | SkillRunDetailPage/RunWorkbenchShell、AuthorResult/RunResultRenderer、RunExecutionLog、两种 Summary/BatchResultTable、运行详情/批量行必要字段、导出按钮和语义去重。 |

总量约 **30–45 个不同的生产/脚本文件，20–30 个不同测试文件**；不是三个只改样式的小 PR。若不把当前缺失的事件字段、目标路由和批量展示元数据列入第 1 批，第 3 批会回头补后端。建议第 1 批先冻结这些最小接口字段，后两批按已确认设计落地。

Now：补齐上述阻断接线与真实清单，再按原三批执行。Later：保持 plan 原有 Later。Not needed：另建运行框架、改变证据核对规则、重构批量内核或开展大 benchmark。本报告未实施或验证任何修改后的行为。

VERDICT: NEEDS PLAN CHANGES
