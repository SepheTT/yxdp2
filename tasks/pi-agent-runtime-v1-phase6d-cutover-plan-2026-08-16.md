# Pi Agent Runtime V1 — Phase 6D 绿地收口与唯一 Default Agent Runtime 计划

**日期：** 2026-08-16
**方案分支：** `codex/pi-agent-runtime-v1-phase6-plan`
**Phase 6 实施提交：** `5f467372b359efe7bcc596ff419f92a0dc92e709`
**前序计划评审：** 原 Canary/Legacy 迁移方案曾在 Claude Round 3 达到 READY，但其“存在需兼容的线上 legacy 用户”前提已被用户明确否定，因此不再作为实施依据。
**Greenfield Round 1：** `tasks/pi-agent-runtime-v1-phase6d-greenfield-claude-plan-review-round1-capture-note-2026-08-16.md`，`VERDICT: NOT READY`；具名 P0/P1 已在本版逐项修订。
**Greenfield Round 5：** `tasks/pi-agent-runtime-v1-phase6d-greenfield-claude-plan-review-round5-final-2026-08-16.md`，`OPEN P0/P1: None / VERDICT: READY`。
**当前状态：** `READY — Claude Greenfield Round 5 closure APPROVE；已授权开发`

## 1. 原始事实、唯一目标与完成条件

### 1.1 原始事实

- 系统从未正式上线，没有外部用户、SLA、线上存量会话或线上正在执行的旧 Default Agent Run。
- 当前数据库中的 legacy Chat、dangling tool call 和旧 Default Agent run 都是开发者本人的本地测试数据，不构成兼容契约。
- 代码中仍存在 `_handle_default_agent_turn`、普通 Chat 直接 LLM/tool-calling 分支、per-turn preflight 和 legacy/Pi selector；这些是待替换的实现，不是必须保留的产品能力。
- pinned Skill、单/多文档 grounded Chat、scheduled notification、Clinical LangGraph 是不同业务路径，不等于旧 Default Agent Loop。
- Phase 6A–6C 已实现 Pi Node loop、PostgreSQL SessionStorage、Python Host Policy、Tool/Receipt/Completion、Chat adapter 和 lifecycle，但普通新会话仍可分配到 legacy，且 Pi 工具执行仍隐式依赖旧隐藏 Skill row。

### 1.2 唯一目标

让 `pi_v1` 成为普通 Chat 唯一 Default Agent Runtime，并从生产代码中删除旧普通 Chat agent/direct-LLM loop；医疗安全、业务事实、工具副作用、Evidence、Receipt、审计和完成判定继续由 yxdp2 Python/PostgreSQL 边界掌控。

### 1.3 完成条件

代码闭环必须同时满足：

1. `POST /api/v1/chat/sessions` 创建的普通 Chat 只能持久化为 `runtime_kind='pi_v1'`；Agent Runtime 未启用、未 ready、模型 route 未 qualification 时请求 fail closed，不能创建 legacy session。
2. 普通 Chat message ingress 只有 Pi 路径；代码中不存在 `_handle_default_agent_turn`、普通 Chat direct LLM/tool loop、per-turn preflight 或 Pi→legacy fallback。
3. 旧本地普通 legacy Chat 仍可读取、导出、清理或删除，但发送消息在写入 user message 前返回稳定 409；不新增 `legacy_readonly` 状态、回填任务或“迁移到 Pi”协议。
4. pinned、document、scheduled notification 和 Clinical LangGraph 按明确分类继续使用各自执行器；不得误入 Pi 或普通 legacy fallback。
5. Pi 默认策略、system prompt、ToolSpecs 和 sandbox policy 有显式、版本化的代码/contract owner；Pi 工具执行不依赖 `ensure_default_agent_chat_skill()` 创建的隐藏 DB Skill/version。
6. 所有成功 assistant text 只来自 host-finalized committed entry；0 Evidence/Receipt/Completion 绕过、0 duplicate/unknown effect 自动成功、0 cross-session access。
7. Node/Python 构建、契约、数据库集成、Chat adapter、专用会话回归、故障恢复和有界容量 Gate 全部通过；任何 integration/capacity suite 的 `skipped > 0` 都不是通过。
8. Claude 对最终 diff 自行取证后给出 `APPROVE`，且无 P0/P1。

## 2. 边界

### Now

- 普通 Chat 直接切为 Pi-only。
- 删除旧普通 Chat agent loop、direct LLM loop、preflight selector 与对应测试/配置。
- 消除 Pi 对旧隐藏 Default Agent Skill row 的运行依赖。
- 保留并验证专用会话执行器。
- 补齐这次唯一运行时收口所必需的 isolated capacity 和 rollback evidence；不在没有监控消费者的代码阶段扩张 production metrics。
- Claude 实现 closure review；Codex 修到 `APPROVE`。

### Later

- 用户显式选择非禁止模型后执行七例 live qualification，并写 `default_agent_turn_v1` exact route。
- 在明确授权的本地或验证环境启动完整栈，执行真实 provider/model 的人工产品验收。
- 首次正式部署、commit、push、PR、merge、release、医院离线更新均是独立授权。
- 用户若希望清理本地历史测试会话，再单独给出只读统计和可恢复清理方案。

### Not needed

- Canary user、control user、allowlist、全局 `*` selector。
- 24 小时/24 小时/7 天 soak 与生产迁移样本门槛。
- `legacy_readonly` schema/state、旧会话 backfill、双写、双 controller、cross-runtime resume。
- “在 Pi 新会话中继续”的迁移 API/CTA，或复制旧消息/Tool state/model identity。
- 新配置服务、队列、worker、Prometheus 服务或第三套路由开关。
- 没有明确部署/告警消费者时新增整套 production metrics；正式部署计划再按实际监控入口补齐。
- 自动选择模型、自动写 route，或任何 MiniMax/MiniMax endpoint。

## 3. 冻结目标架构

### 3.1 普通 Chat 只有一个 runtime owner

普通 Chat 的创建与 message ingress 固定为：

```text
POST /chat/sessions
  -> FEATURE_DEFAULT_AGENT_CHAT gate
  -> default_agent_v1 readiness + exact qualified route gate
  -> create chat_session(runtime_kind=pi_v1)
  -> provision PostgreSQL-backed Pi session

POST /chat/sessions/{id}/messages
  -> classify session before accepting user message
  -> pi_v1 ordinary -> Pi adapter only
  -> document -> document handler only
  -> pinned -> pinned handler only
  -> scheduled_notify -> user send forbidden
  -> residual ordinary legacy/unknown conflict -> stable 409
```

不存在 selector、allowlist、per-turn preflight、direct model fallback 或 legacy agent fallback。`FEATURE_DEFAULT_AGENT_CHAT` 只作为停用普通 Default Agent Chat 的 kill switch；关闭时历史仍可读，但新普通 session/turn 都 fail closed。

`AGENT_RUNTIME_ENABLED` 继续表示 Node/Python runtime 基础设施是否启用。它不是另一条 runtime 选择路径；关闭时普通 Chat 不可新建/发送，专用非 Pi 流程不因此被删除。

**代码完成后的产品口径冻结：** 本 Phase 不获准自动选择模型、写 qualification 或 task route，因此在这些 Later 动作完成前，真实普通 Chat 创建将稳定返回 503 `agent_default_runtime_not_ready`。这表示“Pi-only 代码已闭环但尚未激活”，不是允许 legacy fallback，也不是本 Phase 测试失败。成功创建用例只能在 isolated test 中使用显式 qualified-route fixture；不得把 fixture 当作真实环境已可用。最小激活路径固定为：用户选定 enabled/非禁止候选 → 七例 live qualification → 记录 health → admin/TLS/`If-Match` 写 exact route → 重读 identity/fingerprint → 启动/验证 Node/Python readiness；每一步另行授权。

### 3.2 专用会话按业务语义分类

message ingress 在任何 user message 持久化前执行互斥分类：

| 分类 | Exact predicate | 用户 message 行为 |
|---|---|---|
| Pi ordinary | `runtime_kind=pi_v1`，`session_type IS NULL OR chat`，无 document context，无 pinned id | Pi adapter |
| document | `runtime_kind=legacy`，普通 chat type，无 pinned id，有 single/multi document context | 现有 document handler |
| pinned | `runtime_kind=legacy`，`session_type=pinned_skill`，有 pinned id，无 document context | 现有 pinned handler |
| notify | `runtime_kind=legacy`，`session_type=scheduled_notify`，无 pinned/document conflict | 409 `notification_session_user_send_forbidden`；system notification owner 不变 |
| residual old ordinary | `runtime_kind=legacy`，普通 chat type，无 pinned/document | 409 `legacy_default_agent_removed` |
| conflict/unknown | 任何同时命中或无法分类的组合 | 409 `chat_session_runtime_unsupported` |

`pi_v1 + document_context`、`pi_v1 + pinned`、document+pinned conflict 全部 fail closed，不猜测 owner。读取、标题、导出、clear/delete 仍按现有权限与 lifecycle 契约工作。

### 3.3 Pi engine 与 yxdp2 authority 的边界不变

- Pi/Node：唯一 agent program counter、context loop、tool-call sequencing、committed session entries。
- Python：identity、ACL/Grant、ToolSpecs、业务工具、KB/Evidence、LLM exact route/audit、Receipt、finalizer、Completion、Chat projection。
- PostgreSQL：session/run/tool/effect/audit/completion durable truth。
- Node 不能取得业务表写权限、provider credential、外部公开端口或绕过 Python gateway 的工具。

## 4. 旧隐藏 Skill 依赖的根因修正

### 4.1 当前问题

`backend/app/services/agent_default_tool_executor_service.py::_version_meta()` 当前查询固定的 `platform-default-agent-chat-v2` DB row；该 row 只有旧 `_handle_default_agent_turn` 调用 `ensure_default_agent_chat_skill()` 时才会创建。删掉旧 Loop 后，干净数据库上的 Pi async tool 会报 `agent_default_skill_substrate_missing`。

同时 Node `runtime-profile.ts` 的 `default_agent_v1.systemPrompt` 只有一句 transport policy；旧隐藏 Skill 中的完整默认 Agent 行为说明并未成为 Pi 的显式版本化输入。

### 4.2 修正

1. 新增 Python-owned `backend/app/services/agent_default_policy.py`：
   - canonical `DEFAULT_AGENT_POLICY`；
   - canonical Tool Runtime enabled-tool policy；
   - `synthetic_default_agent_version_metadata()` 构造 Pi tool dispatch 所需的 exact metadata；
   - `validate_synthetic_default_agent_version_metadata()` 对字段全集、identity、policy、asset path 与 compile hash 做 fail-closed 校验；`agent_default_tool_executor_service` 在建立 `SandboxDispatchContext` 前必须调用，任何漂移返回稳定 `agent_default_policy_identity_invalid`；
   - 不写 DB、不创建 Skill/version、不把 policy 假装成用户 Skill。
2. 将当前 root-only `contracts/agent-runtime/v1` 移到可随 Python image 打包的 canonical path `backend/app/contracts/agent-runtime/v1`，同步更新 Python/Node verifier、Dockerfile 和离线验证路径；禁止维护两份 contract tree。当前 backend/worker Docker build context 是 `backend/`，而 `agent_runtime_contracts.py` 指向 repo-root contracts，计划必须修复这个现有 image packaging 缺口。
3. 在该 canonical contract tree 新增 `default-agent-assets/system-prompt.md` 与 `default-agent-assets/scripts/spreadsheet_profile.py`。prompt 从旧隐藏 Skill 中提炼，只保留 Pi 真实支持的工具、Evidence、artifact、spreadsheet、KB/web downgrade 和安全边界；删除关于旧 loop/preflight/旧 result bridge 的描述。`default-agent-assets/` 是 `/skill:ro` 的新 owner，工具执行 synthetic metadata 的 `bundle_root_path` 必须指向它；删除旧 DB bundle materialization 不得删除该能力。
4. `runtime-constants.json` 是 prompt SHA-256 的唯一 expected-hash source；Node 与 Python 都读取同一个字段并校验 asset，readiness 返回 prompt-policy fingerprint。hash/asset 缺失时 fail closed。Node image 从 `backend/app/contracts/agent-runtime/v1` 复制到 `/app/contracts/agent-runtime/v1`；backend/worker image 随 `/app/app/contracts` 自然包含同一资产。`agent-runtime/src/contracts.ts` 必须显式解析两种安装形态：local checkout 的 `<repo>/backend/app/contracts/...` 与 Node image 的 `/app/contracts/...`，且两者都不存在或同时存在但内容/hash 漂移时启动失败。
5. `agent_default_tool_executor_service` 直接使用 synthetic metadata 和 frozen ToolSpecs，不再查询隐藏 Skill row；sandbox workspace/`/input`/`/work`/`/output` 行为保持不变。
6. 将仍用于屏蔽历史隐藏 Skill row 的 `DEFAULT_AGENT_RUNTIME_ADAPTER`、exclusion SQL 和 adapter predicate 移到无副作用的 marker module；历史 row 可继续隐藏，但不再参与执行。
7. 删除 `ensure_default_agent_chat_skill()` 及其 bundle/materialization code；若 `default_agent_chat_service.py` 无生产 caller，则删除文件。旧 DB row 不自动删除。

prompt 只是行为指导，不是医疗安全或业务真相 owner；最终安全仍由 Python Receipt/Evidence/finalizer/Completion 强制。

### 4.3 Synthetic metadata 字段冻结

synthetic metadata 不是可选兼容壳；现有 Tool Runtime 用其中的 identity 判定默认 Agent 的工具授权与 KB scope。以下字段必须逐字段存在并有 exact test：

| 字段 | 冻结值/来源 | 运行语义 |
|---|---|---|
| `skill_id` | `DEFAULT_AGENT_SKILL_ID` | 与 runtime adapter 共同授权 orchestration/rich tools/Default Agent KB scope |
| `skill_version_id` | exact `DEFAULT_AGENT_VERSION_ID` | synthetic Tool Runtime identity 与 audit provenance；不得另取新值或依赖 DB row。它不负责开启 Pi capability state，策略版本演进只改 `method_version/method_compile_hash` |
| `skill_name` | `Default Agent Chat` | 安全显示/trace label |
| `runtime_adapter` | `DEFAULT_AGENT_RUNTIME_ADAPTER` | **执行期身份**，不是只读历史 marker |
| `execution_profile` | `general_flexible` | 复用受控 Tool Runtime |
| `runtime_mode` | `deep_agent` | 现有 dispatch policy 语义 |
| `execution_protocol` | `tool_runtime_v1` | external-operation/tool registry fail-closed gate |
| `agent_policy_json` | `DEFAULT_AGENT_POLICY` exact copy | sandbox、step、child-run policy |
| `tool_runtime_tools_json` | canonical enabled-tool policy | `search_skill_kb` 等 host tool exposure |
| `bundle_root_path` | packaged `default-agent-assets` absolute path | `/skill:ro` 及 spreadsheet helper |
| `method_version` | versioned Pi Default Agent policy id | audit provenance |
| `method_compile_hash` | prompt + policy + ToolSpecs canonical SHA-256 | audit/reproducibility |

marker/exclusion module 仍负责隐藏历史 DB Skill row；其中 `skill_id/runtime_adapter` 常量同时是 synthetic dispatch identity 的来源，禁止以“历史数据不再参与执行”为由从 metadata 移除。Pi capability decision state 的 owner 是 `agent_runtime_phase6_host_service`：`create_default_host_run_from_binding()` 从 Chat dispatch context 冻结 `structured_skill_target` 并创建 enabled state；executor 只恢复该 durable state。不得把旧 in-process loop 中的 `deep_agent_tool_runtime_service` version gate误写成 Pi capability owner。

## 5. 代码改造

### 5.1 配置与 deployment wiring

删除：

- `DEFAULT_AGENT_RUNTIME_FOR_NEW_SESSIONS`
- `DEFAULT_AGENT_PI_V1_USER_ALLOWLIST`
- `FEATURE_DEFAULT_AGENT_PREFLIGHT`
- Settings 中对应字段、feature API 字段、compose/env/template/README wiring。

保留：

- `FEATURE_DEFAULT_AGENT_CHAT`
- `AGENT_RUNTIME_ENABLED`
- Node/Python service token、PG role/schema、timeout、pool、route/qualification 配置。

`scripts/lib/agent-runtime-production.sh` 删除 selector/allowlist guard；继续验证 runtime secret、least privilege、topology和readiness。不得新增默认模型或 route。

Contract relocation 必须是一个原子 batch，不能先提交半套路径：

- `backend/app/services/agent_runtime_contracts.py` 改为 packaged app contract path；
- `agent-runtime/src/contracts.ts` 支持 §4.2 的 local/image 两个安装形态并校验 prompt hash；
- `agent-runtime/src/runtime/runtime-profile.ts` 的 `default_agent_v1.systemPrompt` 必须读取 packaged `default-agent-assets/system-prompt.md` 的完整内容，不再使用当前一句 transport literal；读取内容与 `runtime-constants.json` expected hash 不一致时模块加载/Node startup fail closed；
- `agent-runtime/Dockerfile`、`scripts/validate_agent_runtime_offline_delivery.sh` 从 canonical Python package path 复制同一 tree；
- `scripts/deploy-main-fast.sh` 的 change scope 对 `backend/app/contracts/agent-runtime/**` 同时触发 backend、worker 和 agent-runtime rebuild/restart；该专用 case 必须放在通用 `backend/*` 之前，或在 `backend/*` 分支内并置 `BUILD_AGENT_RUNTIME`，并删除失效的旧 `contracts/agent-runtime/*` case，避免 shell first-match 只重建 Python image；
- `backend/tests/unit/test_agent_runtime_contract_inventory.py`、Node tests、offline image file inventory 和 prompt hash test 同步；inventory 必须对 canonical tree 缺失响亮失败；
- Python package metadata声明该 contract tree 为 package data，避免未来 `pip install .`/wheel 丢资产；
- build/release 只接受同一 Git commit 生成的 Node、backend、worker contract fingerprint。

### 5.2 普通 session 创建与模型目录

修改 `agent_runtime_chat_adapter.py`：

- 删除 `_allowlisted()` 和 legacy-returning selector。
- 新增 `require_default_agent_runtime_ready()`；顺序固定为 feature gate → runtime readiness → 返回 `pi_v1`。
- 无 session 的 model catalog 固定返回 Pi qualified catalog；已有 document/pinned legacy session 仍返回其现有专用 catalog。
- initial provision 失败的空 Pi session 保留审计事实并 `status='archived'`、`runtime_lifecycle_state='lifecycle_failed'`，不出现在 sidebar；不得留下 active 空壳。

修改 `chat.py::api_create_session`：

- 普通创建只能传 `runtime_kind='pi_v1'`。
- 未 ready 时不插入 session。
- default Skill handoff和显式模型仍由现有 ACL/qualification gate 验证。

### 5.3 Message ingress 重排

修改 `chat.py::api_send_message`：

1. 先读取 session、权限与结构分类；分类失败时不写 user message、不创建 run。
2. Pi ordinary 继续使用 `ensure_runtime_session_binding -> accept_turn -> dispatch_turn -> host-finalized projection`。
3. 将现有 `_accept_legacy_user_message` 重命名为 `_accept_specialized_user_message`；只允许 document/pinned 分类通过后调用并进入原专用 handler，名称不再暗示 ordinary legacy runtime。
4. notify、residual legacy ordinary、unknown/conflict 返回 §3.2 稳定 409。
5. Pi ingress 不读取 `FEATURE_DEFAULT_AGENT_PREFLIGHT`，也不走普通 direct LLM。
6. `client_message_id` 幂等 hash 只覆盖客户端稳定请求身份（content、显式 file ids、显式 requested Skill/version）；首次接受时冻结实际继承 file context/KB scope。重试复用已存 dispatch context，不因文件后来被删除或继承集合变化误报 conflict；同 key 的稳定请求字段变化仍 409。

### 5.4 删除旧普通 Chat 运行代码

逐符号边界冻结如下；若实际调用图与表冲突，停止并修订计划，不凭名字猜测：

| 动作 | 符号/模块 | 理由 |
|---|---|---|
| 删除 | `_handle_default_agent_turn`、`_restore_default_agent_recorded_failure`、`_build_default_agent_input_text` | 仅旧 ordinary agent loop |
| 删除 | `_default_agent_output_*`、`_default_agent_is_capability_question`、`_default_agent_has_explicit_deliverable_intent` | 旧 loop output/preflight helper |
| 删除 | `extract_default_agent_session_files`、`infer_default_agent_answer_surface`、`project_default_agent_answer`、`project_file_backed_default_agent_answer`、`project_rich_default_agent_answer` | 旧 general_run → Chat bridge；Pi 使用 committed-message projection |
| 删除 | `build_default_agent_artifact_preview_metadata`、`_default_agent_*bridge*`、`_default_agent_*preview*`、`_hide_default_agent_rich_sidecar_artifacts` 及仅被上述调用的 helper | 旧 loop artifact/live bridge |
| 删除 | ordinary legacy direct `stream_chat_completion`/`CHAT_TOOLS`/`TOOL_EXECUTORS` branch 和只被它使用的 `_SYSTEM_PROMPT/_ORCHESTRATION_PROMPT/_ARTIFACT_INSTRUCTION` | Pi 是普通 Chat 唯一 loop；AI Edit 自己的 `stream_chat_completion` 保留 |
| 删除 | `default_agent_preflight_service.py`、对应 config/feature API、专属 tests 和 regression-pack entries | 不再存在 per-turn runtime/direct 分流 |
| 删除/更新 | `execution_budget_audit_service.MANAGED_BOOTSTRAP_WRITE_PATHS` 中 `ensure_default_agent_chat_skill` 条目及其测试；default-agent family 文案改为 Pi host/tool receipts | 防止审计清单长期报告不存在的 DB writer |
| 保留 | `_freeze_default_agent_target` | Pi requested/default Skill handoff仍在调用 |
| 保留 | `_handle_pi_default_agent_turn`、`agent_runtime_chat_adapter` projection helpers | Pi ingress/host-finalized Chat projection |
| 保留 | `_handle_pinned_skill_turn`、single/multi-document handlers、scheduled notification service | 独立业务 owner |
| 保留 | shared Tool Runtime、Evidence、KB、Artifact、Skill child-run、history read/export/clear/delete | yxdp2 authority 与专用能力 |

删除旧 `backend/tests/unit/test_chat.py` 中只验证上述旧 projection/loop 的 cases；以 Pi-only ingress、tool-family exposure、host-finalized committed-message 和专用分类 tests替换。`test_chat_reference_retrieval.py` 中旧 preflight cases 改为 Pi `kb_scope`/显式 file context tests；不得整体删除引用资料回归。

静态 Gate：

```bash
rg -n "_handle_default_agent_turn|decide_default_agent_route|FEATURE_DEFAULT_AGENT_PREFLIGHT|DEFAULT_AGENT_RUNTIME_FOR_NEW_SESSIONS|DEFAULT_AGENT_PI_V1_USER_ALLOWLIST" \
  . --glob '!tasks/**' --glob '!agent-runtime/node_modules/**' --glob '!agent-runtime/dist/**'
```

生产代码/config 结果必须为 0；历史 `tasks/` 文档不重写。另用 AST/import inventory 证明表中“删除”符号无生产 caller，“保留”符号仍由 Pi/专用路径覆盖。

### 5.5 前端产品契约

修改 `frontend/src/lib/api.ts`、Chat UI、`frontend/src/components/skill-run/SkillWorkspacePage.tsx` 和 feature policy：

- model catalog 请求失败不得再伪造 `{runtime_kind:'legacy', models:[]}`；返回显式 unavailable/error，由 UI 显示“Agent Runtime 尚未就绪”，不呈现可用 legacy 模式。
- `agent_default_runtime_not_ready`/`agent_default_chat_disabled` 在新建页显示不可用状态；不自动创建会话或重试到其他 runtime。
- residual ordinary legacy session 显示本地旧测试会话只读状态，composer 禁用；读取、标题、导出、clear/delete仍可用，不新增迁移 CTA。
- `legacy_default_agent_removed`、`chat_session_runtime_unsupported`、`notification_session_user_send_forbidden` 有稳定中文映射；pinned/document UI不被只读规则误伤。
- Pi session 的 model locked/catalog/clear/delete 现有异步 lifecycle UI 保持。
- 删除 `feature-flag-policies.ts` 中 `default_agent_preflight` 与 `fallback_legacy` Default Agent policy，改成显式 fail-closed/unavailable，并同步 `feature-flag-policies.test.ts`；SkillWorkspacePage 对 pinned session 的 catalog unavailable形态显式处理，不能只让 Chat 侧 TypeScript 通过。

## 6. 有界容量 Gate

当前没有正式部署和监控消费者，因此本 Phase 不新增 production metric exposition/bridge。继续保留现有 Node foundation gauges；capacity runner 直接采集测试进程 metrics 与 PostgreSQL exact rows。正式部署计划确定 Prometheus/告警 owner 后，再基于实际消费者补充 bounded metrics，避免写一套无人读取的观测代码。

新增 `scripts/pi_agent_runtime_phase6_validation.py --profile capacity --mode isolated`；`--mode` 是本 Phase 新参数，其他 profile 默认 isolated。执行拓扑冻结为：

1. runner 用现有 native PostgreSQL DSN 创建唯一临时 schema，启动本地 gateway/model/tool stub 与 `AGENT_RUNTIME_PG_POOL_MAX=10` 的 Node test process；不连接产品 API、不改 public DB schema/model registry/route。
2. Node test `agent-runtime/src/test/agent-runtime-phase6-capacity.test.ts` 创建 20 个独立 `default_agent_v1` session/run 并发；stub 返回 host-finalized read-tool结果。
3. 另起 5 个 governed-write fixture；每个 invocation/job/receipt/effect/completion cardinality 必须 exact 1，crash/retry fixture不得出现第二 effect。
4. 单独生成 10,000 durable events，按固定 page size 读取 cursor，rebuild projection 并与 incremental canonical hash 比较。
5. 对独立 session 并发 cancel/reset/delete，完成后查询 Node schema与 Python lifecycle fixture：0 active/orphan run、0 pending lifecycle、0 pool waiter。
6. runner 在 finally drop 唯一临时 schema、关闭 stub/Node；清理失败使 profile失败并报告 schema 名，不静默遗留。

固定阈值：

- 全 profile 120 秒内完成；0 test error、0 skip、0 deadlock、0 pool acquisition timeout/exhaustion；
- pool total `<=10`，采样 waiting p95 `<=2s`，结束 waiting `=0`；
- 20/20 read turn、5/5 governed write 得到 expected terminal；0 duplicate/unknown effect success；
- 10k cursor page read p95 `<=1s`，full rebuild `<=30s`，incremental/rebuild hash 100% 相等；
- cancel/reset/delete结束后 durable/in-process nonterminal count均为0；
- 三个相同 workload wave 后 settled RSS 的 wave3-wave1 增量 `<= max(64MiB, wave1*10%)`，event-loop lag p95 `<=200ms`。

shared ARQ worker 与 review workflow 的真实 starvation 属于首次部署前的 production-compose validation，不在没有 Redis/worker/runtime route 的 isolated Gate 中伪造。若 PostgreSQL/Node 22.19.0 不可用或任何 suite skipped，runner 退出非零并写 `blocked` evidence；不得把 skip 当通过。

## 7. 验证与验收

### 7.1 固定命令

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.integration.test_agent_runtime_phase6_migration \
  backend.tests.integration.test_agent_runtime_phase6_pg \
  backend.tests.unit.test_agent_runtime_phase6_host_policy \
  backend.tests.unit.test_default_agent_model_governance \
  backend.tests.unit.test_agent_runtime_phase6_chat_adapter -v

# runner/closure 必须解析 unittest summary；skipped > 0 时整组失败

backend/.venv/bin/python backend/app/contracts/agent-runtime/v1/verify_python.py

cd agent-runtime && npm run check

cd frontend && npm run test:chat-pi-runtime

PYTHONPATH=backend backend/.venv/bin/python \
  scripts/pi_agent_runtime_phase6_validation.py --profile capacity --mode isolated

scripts/validate_agent_runtime_offline_delivery.sh

# Docker 可用时做 Python image contract packaging smoke；不启动容器或服务
docker build --build-arg PREFETCH_RERANKER_MODEL=0 \
  -t yxdp2-phase6d-backend-contract-smoke backend

docker run --rm --entrypoint python yxdp2-phase6d-backend-contract-smoke -c \
  "from pathlib import Path; import hashlib,json; p=Path('/app/app/contracts/agent-runtime/v1'); c=json.loads((p/'runtime-constants.json').read_text()); a=p/'default-agent-assets/system-prompt.md'; assert (p/'hash-preimages.json').is_file() and a.is_file(); assert hashlib.sha256(a.read_bytes()).hexdigest()==c['DEFAULT_AGENT_SYSTEM_PROMPT_SHA256']"
```

再运行受影响的 Chat/pinned/document/notification/feature/config/lifecycle focused tests；被删除的 legacy-loop tests 必须由 Pi-only ingress、专用分类和 host-finalized contract tests替代，不能只删不补。

### 7.2 必须新增的行为测试

- ordinary create 成功只产生 `pi_v1`；runtime/route/qualification 不 ready 时 503 且 session delta=0。
- initial provision failure 只产生 archived lifecycle_failed 空 session，sidebar delta=0。
- Pi ordinary send 只走 Pi，retry 同 client id 幂等，不同 payload 409。
- Pi+document、Pi+pinned、document+pinned、unknown state 在 message delta=0 时稳定 409。
- residual legacy ordinary send 409 `legacy_default_agent_removed`，message/run delta=0；read/title/export/clear/delete仍可用。
- pinned/document 专用 handler 仍可写，且不会创建 Pi binding。
- notification user send forbidden；system notification append 回归通过。
- Pi tool dispatch 在干净 DB、没有隐藏 Skill row 时仍成功；policy/prompt hash 不一致时 readiness fail closed。
- synthetic metadata 逐字段等于 §4.3；`list_skills/run_skill`、`create_rich_artifact`、rich document draft、`search_skill_kb` 四个工具族均被正确注册；KB trace 证明 default-agent all-readable formal scope，而非普通 bound-skill scope。
- synthetic metadata validator 对 exact `skill_version_id=DEFAULT_AGENT_VERSION_ID` 通过，任一 identity/policy/hash 字段漂移在 executor 建立 dispatch context 前稳定 fail closed。
- Pi capability state 独立验证 Host 通路：Chat `structured_skill_target` 进入 `create_default_host_run_from_binding()` 的 frozen target，enabled capability state 被 executor恢复并进入 `run_skill` dispatch；该断言不得依赖旧 in-process loop 的 version gate。
- `/skill/scripts/spreadsheet_profile.py` 在 Docker/NSJail sandbox fixture 中可读可执行，且来源为 packaged default-agent-assets，不是 DB bundle bootstrap。
- raw model delta 永不进入 Chat truth；只有 finalization receipt + committed entry + Completion qualified 后投影 assistant text。
- duplicate/unknown effect、Node/Python disconnect、restart/reconcile、cancel/reset/delete 全部 fail closed 或 exact-once。
- MiniMax provider/model/env/route 仍由现有三层禁令拒绝。
- 前端 catalog unavailable 不伪造 legacy；三类稳定 409/503 文案、residual legacy composer disabled、pinned/document 可写均通过 `test:chat-pi-runtime`。

## 8. 回滚

本 Phase 不做线上 cutover；代码回滚单位是上一版 image/commit，不是 selector。

- 新 image 中没有 legacy ordinary loop，所以 `FEATURE_DEFAULT_AGENT_CHAT=false` 只能暂停新普通 Chat，不能切换到旧 runtime。
- 若首次正式部署后必须恢复旧实现，先停止 Node/backend，恢复上一版包含旧 loop 的 image，再按该 image 自己的配置契约启动；禁止在新 image 中伪造 legacy fallback。
- expand-only Phase 6 schema 与 Pi durable rows不自动删除；不得让已有 Pi session 跨 runtime resume。
- route、qualification、业务数据和本地历史测试数据均不在本次代码 rollback 中自动修改。
- Node、backend、worker 与 canonical contract asset 必须按同一 Git commit/image set 原子回滚；禁止只回滚其中一个镜像后绕过 prompt/contract fingerprint fail-closed。

## 9. 立即停止条件

出现任一项立即停止并回到根因：

1. 需要保留双 controller、dual-write 或 Pi→legacy fallback 才能通过测试；
2. 普通 session/turn 在 runtime 不 ready 时创建 legacy 数据；
3. 专用 document/pinned/notify/Clinical 路径被错误送入 Pi；
4. Pi 工具仍要求旧隐藏 Skill row 才能执行；
5. Node 取得业务表写权限、model credential、外部公开端口或绕过 Python host authority；
6. raw model text、unknown effect 或缺 Receipt/Completion 的结果成为产品 truth；
7. isolated capacity 出现 deadlock、pool exhaustion、orphan 或 duplicate effect；review-worker starvation 只属于首次部署前 production-compose validation 的停止条件；
8. 需要自动选择模型、写 route、部署、迁移/删除数据，却没有对应授权；
9. 任一配置或依赖出现 MiniMax/MiniMax endpoint；
10. 三个连续修复动作没有改善同一 Gate。

## 10. 交付与授权边界

本次用户确认授权：修订 Phase 6D 计划、Claude closure review、在本 Phase 6 worktree 内实施上述绿地收口、运行本地/isolated 验证、Claude 实现复审并修到 closure。

不包含：模型选择、qualification health 写入、task route 写入、修改当前运行栈、数据库业务数据清理、commit、push、PR、merge、deploy、release 或正式激活。任何未能在本地执行的 live/provider/部署验证必须明确列为未执行，不得冒充通过。
