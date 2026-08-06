# Skill / Workflow 对话式创建与版本化修改——冻结可执行开发计划

- 状态：`FROZEN_V2_CODEX_AND_CLAUDE_APPROVED`
- 日期：2026-08-06
- 上位合同：`tasks/skill-and-workflow-product-freeze-contract-2026-08-05.md`
- UI 合同：`tasks/skill-workflow-ui-ia-and-lowfi-2026-08-05.md`
- 实现位置：隔离 worktree `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-skill-workflow-authoring`
- 分支：`codex/skill-workflow-authoring`
- 当前授权：允许完成计划评审和连续开发；不授权数据库 schema、stage、commit、push、merge 或部署

## 1. 唯一目标与完成条件

### 1.1 唯一目标

普通用户先明确选择 Skill 或 Workflow，再用自然语言创建和持续修改一个可验证的临时草稿；对既有通用 Skill 或 `general_workflow_v1` 也可从指定 Version 发起对话修改。任何 Apply 都只创建新的未发布 Version，真实测试通过后才允许用户明确发布。

### 1.2 必须同时成立的完成条件

1. **新建 Skill**：对话可生成并多轮修改 `default` 或 `deep_agent` 草稿；失败轮不污染上一有效 revision；Apply 前无 Skill/Version/Binding；Apply 后只有一个未发布 Version。
2. **修改 Skill**：可从一个 `general_flexible` 的未发布或已发布 Version 开始；Apply 创建新未发布 Version，基线 Version 内容和当前发布状态不变。
3. **新建 Workflow**：自然语言经规划、节点配置、确定性组装和校验生成 `general_workflow_v1`；六类节点、顺序和 yes/no 分支可在统一画布查看和手工编辑。
4. **修改 Workflow**：可通过对话添加、修改、删除节点和连线；无效候选图整体拒绝；Apply 创建新未发布 Workflow Version。
5. **统一状态**：服务端持有 current/previous valid revision、Diff、验证结果和一次撤销；刷新可恢复，revision 冲突 fail-closed，Discard 不产生新业务对象或版本。
6. **模型路由**：authoring 全部使用一个明确、精确、无 fallback 的强模型 route；最终 Skill/Workflow 的运行模型弱或缺失不影响草稿生成。route 不合格时入口阻断，不静默换模型。
7. **真实生命周期**：Apply 后走现有真实 Runtime Preview/Test；Publish 仍由现有权限与发布 gate 明确触发。Apply 不测试、不发布。
8. **来源语义**：只有真实知识检索产生 host-minted receipt 并沿 Workflow 传播；没有使用知识内容的 LLM 输出不伪造引用。现有临床证据门禁和全局 RAG 不变。
9. **UI**：创建入口、第 3 步左右分栏、既有版本“用对话修改”、Workflow 高级画布、Diff/验证/失败回退均完成真实浏览器验收。

任一条缺失都不能判定完成。

## 2. Scope 冻结

### Now

- `general_flexible` 的 `default`、`deep_agent` 新建和版本化对话修改。
- 新格式 `general_workflow_v1` 的新建、版本化对话改图和真实运行。
- 六种节点：`start_input / knowledge_retrieval / llm / skill / condition / output`。
- Redis 临时 authoring session；不新增 DB schema。
- 精确 authoring route；受控 Skill 草稿工具；确定性 Workflow 图编辑工具。
- Apply→未发布 Version→Preview/Test→Publish。
- 现有知识来源 receipt 的铸造、传播和统一展示接线，只修本 Workflow 新路径必需部分。
- 三步入口、持续构建面板、既有对象入口和高级画布。

### Later

- `medical_strict` 和旧 `workflow_v1` 的对话修改。
- Tool、HTTP、Code、Loop、Agent、人工审批节点。
- 任意 secret-reference 存储或外部网络。
- Workflow 模板、协同编辑、多人合并、移动端画布。
- 多模型 benchmark、自动模型选择和 authoring route 自动降级。

### Not needed

- Dify CLI、Agent Soul、Graphon/Flask 后端、插件市场或前端源码融合。
- 新 Agent Runtime、新通用工具协议、新 DB 表。
- 修改 `DocumentGroundedAnswer`、临床 finding 证据门禁、全局 RAG 参数。
- 为 Prompt 型 Skill 人为生成脚本。
- 把聊天修改和手工画布实现成两套草稿/校验/版本协议。

## 3. 已核对的现状与本次差距

| 现状 | 证据 owner | 本次必要改动 |
|---|---|---|
| 既有 Skill Studio 是有确认门的 Function Calling 对话，但 create 会进入业务写语义 | `backend/app/api/v1/skill_studio.py` | 只借用交互与工具循环模式；通用 authoring 的工具只写 Redis 候选草稿 |
| 隔离分支已有 `general_authoring_*`，目前是一次 `call_structured_exact` 生成完整 `general_authoring_draft_v1` | `general_authoring_service.py`、`llm/client.py` | 保留精确路由与 Apply 底座，升级为可持续 session 和候选工具循环 |
| 当前 draft store 已有 TTL、owner、CAS revision、Apply lease | `general_authoring_draft_store.py` | 增加 operation/base/current/previous/conversation/turn 状态，不新建 DB 表 |
| 当前编辑器保存通过新增 Version，不需要原地改写 Version | `skill_service.py` 与现有编辑器调用链 | revise Apply 复用新增 Version 语义，禁止更新基线行 |
| 隔离分支已有 `general_workflow_v1` validator/runtime/画布原型 | `general_workflow_service.py`、`general_workflow_runtime.py`、`GeneralWorkflowCanvas.tsx` | 审计后保留六节点底座，补 Planner/Builder、图编辑工具、版本入口和统一状态 |
| `run_deep_agent()` 是运行时执行 owner，不是 authoring agent | `general_agent_runtime_service.py` | 不复用为构建 Agent；构建使用独立受控 authoring route |

现有未提交实现不是完成证据。首先审计其边界、调用链和测试；符合本计划的保留，不符合的重写，不做兼容性补丁叠加。

## 4. 最小架构

```text
Create / Revise entry
        │
        ▼
GeneralAuthoringSession (Redis, owner + CAS)
        │ current valid snapshot
        ├─ Skill Build Agent ── controlled draft tools
        │
        └─ Workflow
             ├─ initial: Planner → bounded Node Builders
             └─ revise: deterministic graph edit tools
        │
        ▼
candidate snapshot → host validator → atomic revision commit
        │                                 │
        │ fail                            └─ current + previous + diff
        └─ discard candidate, keep current
        │
        ▼
Apply owner
  create: Skill + unpublished Version
  revise: new unpublished Version only
        │
        ▼
existing Preview/Test → existing Publish gate
```

只有 `general_authoring_service` 是本项目通用 authoring 的业务写 owner。模型工具、API adapter、UI 和旧 Skill Studio 通用入口都不能直接创建、修改或发布业务 Version。

## 5. Authoring Session 合同

### 5.1 Redis 对象

沿用当前 owner-scoped Redis store 和 24 小时 TTL，升级为 `general_authoring_session_v2`：

```text
session_id / request_id / owner_user_id
object_type: skill | workflow
operation: create | revise
state: ready | modifying | applying | applied_unpublished | discarded
base:
  skill_id / version_id / snapshot_hash / runtime_mode / workflow_format
  was_active_published
revision
current_valid_snapshot
previous_valid_snapshot        # 只支持一次撤销
last_diff                      # 服务端生成、已脱敏
validation
conversation[]                 # 有界消息，不存 secret
active_turn: turn_id / expected_revision / state / reason_code
apply_result
authoring_model_provenance
```

- `create` 不带 base；`revise` 必须带完整 base。
- `POST /sessions` 只建立 session，不调用模型。create session 初始 `revision=0/current_valid_snapshot=null`；首次 turn 通过后才形成 revision 1，失败或取消仍保持 0 且不可 Apply。revise session 以规范化基线初始化 `revision=1/current=base/previous=null`。
- 生成/修改失败是 `active_turn.state=failed`，不是 session 终态；本轮结束后 session 回到 `ready`，保留 reason_code 和上一有效 revision。Apply 失败同样回到 `ready` 并在 validation 显示阻断，符合 UI “本轮未应用且仍可修正/重试”。
- session 创建时重新校验 owner/admin 权限、`general_flexible`、允许的 runtime/format，并从 DB 精确投影基线快照。
- `snapshot_hash` 对规范化后的可编辑内容计算；不含时间戳、凭据状态等易变派生字段。
- 对话最多保留 20 轮、每轮用户输入最多 8,000 字符；超限返回固定 reason，不截断后假装成功。
- 不记录密钥值、原始 Provider 凭据、整篇知识库文本或用户文件内容；只传允许的资源 ID、名称、角色和必要摘要。

### 5.2 每轮原子语义

1. 客户端提交 `turn_id + expected_revision + message`。
2. Store 用 CAS 把 session 从 `ready` 置为 `modifying`；同 revision 并发请求返回 409。
3. Host 在 create 首轮建立空 candidate，其他轮复制 current snapshot 为 candidate；本轮所有工具仅修改 candidate。
4. 工具循环达到 `finalize` 后运行完整 host validator。
5. 通过：CAS 提交 candidate，`previous=current`，`current=candidate`，revision+1，保存脱敏 Diff。
6. 失败、取消、超时或模型未 finalize：丢弃整个 candidate，current/revision 不变，记录 reason_code。

不允许逐个工具调用直接写 current，也不允许模型把“完成了”当作提交依据。

### 5.3 撤销与 Diff

- `POST /sessions/{id}/undo` 带 `expected_revision`。
- 有 previous 时把它恢复为 current，revision+1，清空 previous；不提供 redo。
- Diff 只比较可编辑业务字段；bundle 文件显示路径、增删和行级文本差异，环境变量和任何疑似 secret 值统一遮蔽。
- 已 Apply Version 不可由 authoring undo 删除或回滚。

## 6. 精确 Authoring Model 路由

- 继续使用单一 task route `general_capability_authoring_v1`，但由 authoring 专用调用器支持两种严格响应：结构化 Planner/Node Builder，以及受控 tool-call loop。
- session 创建时解析一次精确 Registry route，保存非敏感的 `provider_id/model_id/config_version/api_base_fingerprint`。每轮由服务端重新解析 route、取得凭据并逐项比对；任何变化返回 `authoring_route_changed`，要求新建 session，不把 key 写入 Redis。
- route 缺失、被禁、不可调用、结构化输出不兼容或工具轨迹不合格时 fail-closed；`authoring_readiness=false`，入口不可生成。
- 不改变其他 LLM task 的 fallback、默认模型或请求选项。
- 最大每轮 8 个模型回合、24 个工具调用、60 秒；达到预算返回 `authoring_turn_budget_exceeded` 并保留 current。
- 取消只标记本轮；迟到模型响应在提交前再次检查 turn_id/state，不能覆盖已取消或更新后的 revision。

实时资格验证只用 6 个固定 fixture，不扩展为模型竞赛：default Skill、带文件 deep_agent Skill、修改已发布 Skill、带 condition Workflow、Workflow 对话改图、非法越权/非法节点拒绝。六项工具轨迹和最终结构都通过才标记 route 合格。

资格记录不新增表：`scripts/validate_general_authoring_fixtures.py --live --record-health` 固定以 `gate_phase='manual'` 写入现有 `llm_capability_health`，每个 case 在 `case_results` 中包含 `suite=general_authoring_v1`、case name、工具轨迹校验和结果。`GET /readiness` 同时过滤 `gate_phase='manual'`、suite 和 exact route 当前 `provider_id/model_id/config_version`，先按 created_at 取最新完整记录，再要求该记录 `passed=true`；不得先过滤 passed 后回退到旧成功记录。route 或 registry config 变化后资格自动失效，返回 `authoring_model_unqualified`，重新运行固定资格脚本后恢复。manual 行不被现有 preflight/postflight 的 `gate_phase IN ('daily', phase)` 聚合，不能反向关闭全局 Registry。

## 7. Skill Build Agent

### 7.1 可用工具

仅提供以下草稿工具；参数使用严格 JSON Schema，unknown field 拒绝：

1. `set_skill_identity(display_name, description)`
2. `set_skill_spec(runtime_mode, input_schema, output_schema, prompt_or_system_config)`
3. `put_bundle_file(path, content)`
4. `delete_bundle_file(path)`
5. `set_resource_plan(resources)`：只在 create session 可用，且只能引用 session 已授权资源 ID；revise 调用固定拒绝
6. `set_environment_requirements(requirements)`：只允许非敏感变量声明
7. `validate_skill_candidate()`
8. `finalize_skill_candidate(summary)`

工具 executor 只能修改内存 candidate。身份、owner、ACL、Provider 凭据状态、authoring model provenance、Version ID、发布状态和 receipt 全部由 Host 注入，模型不可设置。

### 7.2 Runtime 边界

- `default`：必须有 prompt、输入输出 contract；不能包含 bundle 或 file 结果。
- `deep_agent`：必须有 system prompt、允许的 `code_block_v1 | tool_runtime_v1`、至少一个 bundle 文件；沿用无网络沙箱和当前 package/preflight。
- bundle 只允许相对路径、最多 32 文件、单文件 256 KiB、总计 1 MiB；拒绝绝对路径、`..`、软链接描述、隐藏凭据文件和二进制内容。
- Prompt 型 Skill 不生成占位脚本；需要平台当前不存在的工具、网络或 secret 注入时以 `unsupported_runtime_capability` 阻断。

### 7.3 修改既有 Skill

- 基线只能是 `general_flexible` 且 runtime 为 `default` 或 `deep_agent` 的精确 Version。
- candidate 从规范化基线复制；模型只看可编辑字段。当前知识库、文件和数据表绑定按 Skill 只读投影，不进入可编辑 candidate。
- 当前资源 owner 是 `skill_id` 而不是 Version。在不改 DB schema 的 Now 范围内，revise 不允许增加、删除或改变资源角色；否则会改变旧 published Version。需要不同资源时创建新 Skill，版本级资源绑定进入 Later。
- Apply 前重查权限、基线存在、runtime 未越界、snapshot hash 一致；不一致返回 `base_version_conflict`。
- default revise 直接用现有 `create_skill_version` 创建新未发布 Version。
- deep_agent revise 是独立的必要子任务：先用 `import_local_skill_package` 产生新的 staged package/bundle 目录，但不调用会新建 Skill 的 `materialize_local_skill_package`；再给 `create_skill_version` 增加可选、Host-only 的显式 `bundle_root_path` payload。函数先计算 `effective_bundle_root = payload.bundle_root_path or prev_bundle`，tool-runtime 的 bundle 存在性判断和 INSERT 都使用该值；缺省仍继承旧 published bundle，保证既有调用点不变。authoring revise 同时传新 `package_id + bundle_root_path + execution_protocol`，即使基线从未发布也不得把 `tool_runtime_v1` 静默降级，新 Version 的 preflight 必须解析到新目录。
- 任一 revise 都不 `UPDATE` 基线，不自动切换已发布 Version；deep_agent 回归断言基线行的 `bundle_root_path/package_id/execution_protocol` 和实际目录内容均未改变。

## 8. Workflow 生成与对话改图

### 8.1 初次生成

参考 Dify 的职责拆分，但不引入其引擎：

1. Planner 结构化输出节点骨架、依赖和分支意图，不写 ID、ACL、冻结版本或 receipt。
2. Host 校验只含六类节点并生成稳定 node_id。
3. 对需要配置的节点调用 Node Builder，最大并发 3；Builder 只返回该类型节点的严格 data contract。
4. Host 确定性组装 nodes/edges、解析资源与可用 Skill、运行完整 validator。revise 只能引用父 Skill 当前已绑定的资源，不能通过改图引入新绑定。
5. 任一节点失败则整轮失败，不留下半张有效图。

### 8.2 图编辑工具

持续修改只提供确定性图操作：

1. `add_workflow_node(type, client_ref, data)`
2. `update_workflow_node(node_ref, patch)`
3. `delete_workflow_node(node_ref)`
4. `connect_workflow_nodes(source_ref, target_ref, source_handle)`
5. `disconnect_workflow_nodes(source_ref, target_ref, source_handle)`
6. `set_condition_branch(condition_ref, branch, target_ref)`，branch 只允许 `yes|no`
7. `validate_workflow_candidate()`
8. `finalize_workflow_candidate(summary)`

模型使用本轮 `client_ref`，最终 node/edge ID 由 Host 生成。工具不能写 `frozen_versions`、ACL、owner、receipt 或执行状态。

`set_condition_branch` 是该 condition 指定分支出边的原子替换；`connect_workflow_nodes` 若 source 为 condition，必须显式提供 `yes|no` handle，并拒绝同 handle 第二条出边。两者共用同一 edge executor，不产生双写语义。

### 8.3 六节点 contract 与验证

- `start_input`：唯一开始节点，声明受限输入字段。
- `knowledge_retrieval`：只引用 session/父 Workflow 已授权可检索文档；查询来自上游 ValueRef。
- `llm`：固定 prompt template 和上游映射；模型 route 由 Host 解析。
- `skill`：只允许当前用户可用的已发布非 Workflow Skill；Apply 冻结精确 child version。
- `condition`：确定性比较，必须各有一条 `yes`、`no` 出边。
- `output`：至少一个最终输出，字段只能引用可达上游。

Validator 必须拒绝：未知节点或字段、重复 ID、悬空边、非法 handle、环路、不可达节点、缺分支、多开始、无输出、ValueRef 指向非上游、越权资源、未发布/Workflow child Skill、输入 mapping 缺 required 字段。

对话和画布调用同一 normalize/validate 函数；画布不能绕过对话层的约束。

### 8.4 来源传播

- `knowledge_retrieval` 复用实际检索 owner，并由 Host 铸造通过现有 validator 的 receipt。
- `llm`、`skill`、`condition` 只传播其实际使用的上游 grounding；不得由模型补写 citation。
- child Skill grounding 只有通过现有验证并重新绑定到父 Workflow run 后才传播。
- `output` 只返回最终输出实际使用的 grounding；LLM-only 分支来源为空是合法结果。
- 不修改临床 evidence contract、`DocumentGroundedAnswer` 或全局检索阈值。

## 9. Apply、Preview/Test 与 Publish

### 9.1 Apply

- 请求必须带 `expected_revision` 和幂等 `apply_request_id`。
- Apply lease 沿用 Redis CAS；DB commit 后响应丢失可通过 `authoring_meta.general_authoring_session_id` 找回同一 Version。
- `create`：一个 transaction 创建 Skill、未发布 Version 和资源绑定。
- `revise`：一个 transaction 创建新未发布 Version 及其 version-owned package/definition；只读复用现有 skill-level 资源，不创建第二个 Skill、不写资源绑定、不修改基线。deep_agent 必须走第 7.3 节的 staged package + 显式 bundle path 路径，不得调用 materialize 新建 Skill，也不得写入基线 bundle 目录。
- deep_agent materialize/preflight 和 Workflow validate/freeze 必须在 commit 前完成；失败回滚精确新建内容并让 session 回到 ready/blocked，可修后重试。
- Apply 成功返回 `skill_id / skill_version_id / editor_url / state=applied_unpublished`；不调用 publish。

不新增通用 GC。失败清理只针对本次 Apply 明确创建的 package/bundle 目录；无法精确证明归属时保留并记录，不做宽泛删除。

### 9.2 Preview/Test

- 只允许 owner/admin、`general_flexible`、精确 Version。
- Apply 前只有结构/package/图静态验证，不声称真实运行成功。
- Apply 后通过现有 Runtime 路径测试未发布 Version；返回真实 run_id、节点状态、结果、错误和来源。
- `default/deep_agent/general_workflow_v1` 分别走实际 owner，不建立第二套模拟执行器。

### 9.3 Publish

- 保留现有显式发布 API、权限、deep-agent preflight 和其他 gate。
- 发布新 Version 后旧 published Version 的处理沿用现有生命周期。
- authoring 代码不能替用户自动 publish，也不能把“测试通过”解释为发布授权。

## 10. API 合同

统一前缀 `/api/v1/general-authoring`：

| Endpoint | 作用 | 核心输入 | 成功结果 |
|---|---|---|---|
| `GET /readiness` | 路由/Redis/feature readiness | 无 | ready + reason |
| `POST /sessions` | 创建 create/revise session，不调用模型 | object_type、operation、base、request_id、create 场景允许的资源目录 | revision 0 或基线 revision 1 session |
| `GET /sessions/{id}` | 刷新恢复 | session_id | 公共 session |
| `POST /sessions/{id}/turns` | 初次生成或继续修改 | turn_id、expected_revision、message | 新 revision 或失败且 revision 不变 |
| `POST /sessions/{id}/turns/{turn_id}/cancel` | 取消当前轮 | 无 | current 保持 |
| `PUT /sessions/{id}/candidate` | 右栏受控字段或画布手工提交 | expected_revision、object_type 对应完整 candidate | 同一 validator 通过后的新 revision |
| `POST /sessions/{id}/undo` | 撤销最近有效修改 | expected_revision | 新 revision |
| `POST /sessions/{id}/discard` | 放弃未 Apply 草稿/修改 | expected_revision | discarded |
| `POST /sessions/{id}/apply` | 创建未发布 Version | expected_revision、apply_request_id | applied_unpublished |

兼容期可保留当前 `/drafts/generate` 等 adapter，但只能映射到 session owner；不得保留另一套 create-and-publish 或独立 draft 写语义。新 UI 只调用 session API。

固定错误 reason 至少包括：`feature_disabled`、`draft_store_unavailable`、`route_unavailable`、`authoring_model_unqualified`、`authoring_route_changed`、`request_conflict`、`revision_conflict`、`turn_in_progress`、`authoring_turn_budget_exceeded`、`candidate_invalid`、`unsupported_runtime_capability`、`resource_change_requires_new_object`、`resource_access_denied`、`resource_not_searchable`、`base_version_conflict`、`apply_in_progress`、`preview_failed`、`cancelled_by_user`、`session_expired`。

API 只返回公共派生字段，不返回模型 key/base、raw credential、内部 package 路径或完整 prompt 日志。

## 11. UI 实现

### 11.1 页面与入口

- 保留现有“创建能力”三步入口和独立临床 Method 入口。
- Skill/Workflow 新建第 2 步收集初始描述和既有资源，不要求 Runtime/节点 JSON；revise 直接进入第 3 步并只读展示继承的 skill-level 资源。
- 第 3 步统一使用左右分栏：左侧会话，右侧 Skill 分组配置或 Workflow 步骤/画布。
- `default/deep_agent` 编辑器和 `general_workflow_v1` 画布增加“用对话修改”；带精确 version_id 启动 revise session。

### 11.2 右栏固定信息

- 新建/修改、基线版本和当前发布状态。
- 当前 revision、本轮状态、验证结果、阻断项。
- 本轮 Diff 和“撤销上次修改”。
- 新建主操作“放弃草稿 / 应用草稿”；修改主操作“放弃修改 / 应用更改”。
- 修改场景固定说明“将创建新的未发布版本，不影响当前发布版本”。

### 11.3 Workflow 交互

- 普通用户默认看简单步骤；高级画布复用现有 `@xyflow/react`。
- 左栏对话和手工画布编辑共享 session revision；保存画布通过 `PUT /candidate` 走同一 validator/CAS。
- condition 固定 yes/no 两端口；连线决定执行顺序，拖动只改变坐标。
- 无效图展示具体阻断项并禁用 Apply；不在简单步骤页复制第二套拓扑编辑。

### 11.4 视觉验收

- 用真实路由生成创建入口、Skill 构建、Workflow 构建、高级画布、既有 Skill 修改、既有 Workflow 修改截图。
- 按 UI 合同 `ENTRY-3STEP / SKILL-SPLIT / WORKFLOW-SPLIT / WORKFLOW-BRANCH / REVISE-VERSION / FAILED-TURN / RESPONSIVE` 逐项验收；检查 1440px 桌面和窄屏上下布局。
- 浏览器验收覆盖：对话成功修改、失败轮回退、Diff、undo、condition 分支连线、Apply 文案和新 Version 导航。

## 12. 文件级实现边界

### Backend Now

- `backend/app/schemas/general_authoring.py`：session v2、turn/tool、base/diff/undo 公共 schema。
- `backend/app/services/general_authoring_draft_store.py`：session state、turn lease、candidate commit、undo、apply CAS。
- `backend/app/services/general_authoring_agent_service.py`：新增，专用 exact route 和受控 tool loop。
- `backend/app/services/general_authoring_service.py`：session owner、Skill candidate validator、create/revise Apply。
- `backend/app/services/general_workflow_service.py`：Planner/Builder 组装、图工具 executor、唯一 validator/freeze。
- `backend/app/services/general_workflow_runtime.py`：只补实测发现的六节点运行或 grounding 缺口。
- `backend/app/api/v1/general_authoring.py`：session API 和最小兼容 adapter。
- `backend/app/llm/client.py`、`request_options.py`：只做 authoring exact tool/structured 调用所需的 scoped 改动，不重写通用 LLM API。
- `backend/app/services/skill_service.py`：`create_skill_version` 增加缺省兼容的显式 `bundle_root_path`，只供新 bundle 的 version-owned 调用；既有调用不传时保持继承语义。
- `backend/app/services/local_skill_package_service.py`：revise 只复用 import/stage 与精确清理，不调用 materialize 新建 Skill。
- 其他现有 Skill/version/package/resource service：仅为 create/revise version 复用做最小参数化。

### Frontend Now

- `CapabilityAuthoringShell.tsx` 拆为入口、会话面板、Skill 预览、Workflow 预览共用状态 owner。
- `frontend/src/lib/api.ts` 增加 session/turn/undo/apply 类型和调用。
- `GeneralWorkflowCanvas.tsx` / `GeneralWorkflowEditorPage.tsx` 接共享 revision/validator 与 revise 入口。
- default/deep_agent 编辑器只新增“用对话修改”入口，不重写原编辑器。
- 删除或迁移旧通用 AI create 中直接写/发布的可达入口；临床创建 owner 不变。

### 明确不改

- DB schema/migration。
- 临床 Method 创建、finding evidence gate、`DocumentGroundedAnswer`。
- 全局 RAG、全局模型 fallback、旧 `workflow_v1` runtime。

## 13. 测试与验证

### 13.1 Backend 聚焦测试

- session：create revision 0/首次成功 revision 1、revise 基线 revision 1、owner、TTL、request 幂等、CAS、并发 turn、取消迟到结果、route changed、恢复、discard、apply lease。
- revision：成功提交、失败不变、Diff 脱敏、undo 一次、第二次无 previous。
- Skill：default/deep_agent 工具轨迹、非法工具/字段/路径/secret/超限、create/revise、revise 资源变更拒绝、基线不变、新 Version 未发布；deep_agent revise 的新 Version 精确指向新 bundle/package，基线行和基线目录内容不变，未发布且无 published 基线时也不降级 protocol。
- Workflow：Planner/Builder 组装、八个图工具、六节点 schema、环路/分支/ValueRef/ACL/child version、失败候选整体回退。
- Apply：事务回滚、幂等恢复、deep-agent preflight、workflow freeze、无自动 publish。
- Runtime：condition yes/no、knowledge→llm→output 来源、LLM-only 无伪引用、child Skill grounding 合法传播。
- model qualification：固定 suite 仅以 manual 写入既有 `llm_capability_health`、最新失败不回退旧成功、当前 fingerprint 放行、config/route 变化后 readiness 阻断；写入 authoring 成功/失败行前后 `evaluate_registry_gate(preflight/postflight)` 结果不变。
- compatibility：临床创建、旧 `workflow_v1`、非 authoring Skill CRUD/publish、现有测试入口不回归。

### 13.2 Frontend 聚焦测试

- 三步入口和临床分流。
- create/revise 文案与按钮 gate。
- turn loading/cancel/failure keeps revision、Diff、undo、refresh recovery。
- format dispatch，simple steps/advanced canvas 同一 definition。
- condition yes/no 连线、环路阻断、Apply 后导航精确 Version。

### 13.3 真实闭环

使用隔离分支本地栈和合格 authoring route，各做一次：

1. default Skill create→两轮修改→失败轮→undo→Apply→未发布 Preview→Publish。
2. deep_agent Skill create（含真实 bundle）→Apply preflight→未发布 Test。
3. 从已发布通用 Skill revise→Apply→证明基线仍发布且新 Version 未发布。
4. Workflow create（knowledge、llm、condition、skill、output）→画布分支→yes/no 两次运行。
5. 已发布 `general_workflow_v1` 对话改图→非法环路拒绝→合法修改 Apply→新未发布 Version。
6. knowledge 路径有来源；LLM-only 路径无来源且不伪造 citation。

真实运行、DB 行、run trace、HTTP 与浏览器截图分别取证，不能用单元测试替代。

## 14. 实施顺序与硬门

### M0：现有隔离实现审计

- 对照本计划审计未提交 diff、实际 callers、状态 owner、版本与 UI 数据流。
- 删除矛盾设计：一次性 one-shot-only、generated 页只读、仅 create、不支持 revise。
- 门：保留/重写清单明确，聚焦基线测试可运行。

### M1：统一 Session + Skill Build Agent

- 先通过现有 Model Registry admin/service 路径把用户已选且通过资格测试的千问模型显式配置到 `general_capability_authoring_v1`；不提交 key、不写 fallback。运行六 fixture 并以 manual 记录资格后 readiness 才可放行。
- 完成 session v2、exact tool loop、Skill candidate、Diff/undo、create/revise Apply。
- 门：三条 Skill 真实闭环通过，基线 Version 不变，无自动 publish。

### M2：Workflow 初次生成与六节点 Runtime

- 完成 Planner/Builder、deterministic assembly、validator/freeze、真实 runtime/grounding。
- 门：完整六节点 Workflow 的 yes/no 与来源语义通过。

### M3：Workflow 对话改图 + 统一 UI

- 完成图工具、版本化 revise、左右分栏、编辑器入口和高级画布共享 revision。
- 门：浏览器完成成功修改、失败回退、Diff、undo、Apply 新 Version。

### M4：独立复核与交付

- 跑聚焦测试、真实闭环、DB/trace/browser 证据，修复 P0/P1。
- Codex 独立检查实际调用链、diff、测试、运行和 UI 数据流。
- 门：Codex `READY`；Later 项未混入；无 commit/push/merge/deploy。

任一里程碑门未通过，不把后续代码存在当成前一阶段完成；但用户无需逐阶段重复确认，按本冻结计划连续执行到 M4。

## 15. 停止与交付标准

完成条件全部成立、评审无 P0/P1、聚焦测试与六条真实闭环有证据、UI 基线 ID 逐项无阻断差异后停止。交付报告只包含：

- 做成了什么及用户可见变化。
- 关键文件和验证证据。
- 当前分支/未提交状态。
- 明确的 Later/Not needed。
- 是否 `READY`。

不得在完成后继续扩展节点、模型、RAG、证据协议、模板市场或发布流程；commit、push、merge、部署等待单独授权。
