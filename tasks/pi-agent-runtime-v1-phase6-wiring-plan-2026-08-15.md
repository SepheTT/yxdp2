# Pi Agent Runtime V1 — Phase 6 前置取证与接线方案

**日期：** 2026-08-15

**基线：** `a964c182a050c0dff80db67c32f6789db01f5597` (`feat: add phase 5 authoring revision runtime`)

**方案分支：** `codex/pi-agent-runtime-v1-phase6-plan`

**取证文件：** `tasks/pi-agent-runtime-v1-phase6-preflight-evidence-2026-08-15.json`

**当前边界：** 用户已授权本 Plan 经 Claude/Codex 闭环达到 READY 后实施 Phase 6A-6C 代码与测试；selector 必须默认 legacy。仍不授权 commit、push、PR、merge、真实 production deploy、canary activation、Phase 6D 产品切换、legacy read-only 化或旧代码删除。

## 1. 结论先行

Phase 5 已经证明 Pi/Harness 能在 yxdp2 的治理边界内完成 PostgreSQL Session、恢复、工具 Receipt、CompletionReceipt 和真实 Authoring revision 纵切；但它尚不能直接接管 Default Agent。当前缺口不是“再加一个路由开关”，而是以下九条完整因果链尚未闭合：

1. 新 Chat session 没有不可变的 `legacy | pi_v1` runtime 归属。
2. `client_message_id` 虽在请求 schema 中声明，但后端未消费，重试可能重复落用户消息或启动 Run。
3. Node 只支持 `effect_probe_v1` 和 `authoring_revision_v1`，没有 Default Agent profile 与现有能力平价工具集。
4. Node 的 durable AgentEvent 只带 `ref_id`，没有产品消息正文读取和实时 observer 接口，现有 Chat UI 无法可靠重连与重建。
5. Chat 的清空/删除是物理删除，Pi Session 是 append-only durable truth；没有 effect-safe 的 reset/delete 状态机就会留下孤儿 Run 或未知副作用。
6. 生产 compose、非 root image、deploy/restore/health、容量和 metrics 尚未接入，原计划 §13.4 的硬前置未满足。
7. Python 与 Node 现有三处配置都强制 loopback；独立 bridge-network compose service 无法通过这些 fail-closed gate。
8. Phase 4/5 Tool Gateway 是同步 terminal Receipt + Node 固定 30 秒 deadline，无法承载 `run_skill`、长 sandbox command 等异步工作。
9. 当前 Default Agent 的 capability decision、sandbox、EvidenceToken、host receipt 和引用审计都是 Python run-scoped state；Pi 接管 loop 后必须给它们一个不构成第二 program counter 的 durable host owner。

因此当前判断是：

- **Phase 6 前置方案：CLAUDE ROUND 6 APPROVED — READY FOR AUTHORIZED 6A-6C DEVELOPMENT**
- **立即切换产品 Default Agent：NOT READY**
- **下一动作：按 6A → 6B → 6C 开发并逐阶段 Claude review；selector 保持默认 `legacy`**

## 2. 冻结目标与完成条件

### 2.1 唯一目标

让**新建的普通 Default Agent Chat session** 可以被不可变地分配给 Pi/Node，并在不降低现有 Default Agent 核心能力、不绕过 Python 医疗/业务治理、不产生双控制真相的前提下，完成可恢复、可取消、可重连、可清空、可删除、可回滚的首个产品切换。

### 2.2 Phase 6 完成条件

只有同时满足以下条件，Phase 6 才可宣告完成：

1. `runtime_kind` 在 Chat session 创建时决定，之后不跨 runtime resume，也不因 Pi 出错回落 legacy。
2. Pi 是 Pi session 的唯一 Agent control/history truth；Python `chat_messages` 只是用户入口与可重建产品投影，不被 Pi loop 反向读取为第二 program counter。
3. 当前 Default Agent 的普通回答、KB、Skill 发现/选择/执行、sandbox、Artifact、Web、取消和错误语义达到冻结的 parity matrix。
4. Python 继续独占 Registry/credential/audit、CapabilityGrant、Tool/domain effect、Evidence、Artifact persistence、Completion verifier、ACL/resource binding 和 Clinical LangGraph。
5. crash/retry/reconnect 不产生重复用户 turn、重复 Tool effect、重复 child Skill run 或伪成功 Completion。
6. 清空/删除在所有 crash 位置均可重放；有未知副作用时必须阻断删除并进入可解释恢复状态。
7. 非 root 生产 image、compose、离线安装、SBOM/hash、backup/restore、health、metrics、容量和 rollback drill 全部通过。
8. 产品切换和旧 Default Agent loop 删除分别再次取得授权。
9. 长任务 Tool dispatch 不在 HTTP 请求或 PostgreSQL transaction 内等待执行完成；accepted/running 不是 terminal Receipt，也不能参与 Completion。
10. Python host-run state 只持有 capability/evidence/sandbox/finalization policy，不持有 Agent next action；final assistant text 必须在 Pi durable commit 前通过 Python finalizer。
11. child-run/capability/list-skills 授权性预算在 crash/restart 后完整恢复，且 reserve 与 invocation 插入原子化。
12. 锁定 Node image 的实际 env 全部通过精确 allowlist，独立 DB role 在 fresh-cluster restore 前已幂等 bootstrap。

### 2.3 明确不做

- 不把 Clinical LangGraph 重写成 TypeScript。
- 不把医疗证据、业务写入、权限或模型凭证交给 Pi。
- 不迁移已有 legacy Chat session 到 Pi，不做 cross-runtime resume。
- 不使用 Pi JSONL/SQLite、Pi Server 或 Pi Protocol 作为产品真相/API。
- 不 dual-write 新旧 Agent loop。
- 不开放 Node 内置任意 bash/filesystem/network 权限。
- 不在 Phase 6 自动实现多 Agent、branch、多 lane、scheduled/background Agent 或自动 compaction。

## 3. 证据与问题链

### 3.1 权威边界

最高优先级规范已明确：Pi/Node 可拥有 generic Agent loop、durable Harness state、abort/resume 和 event projection；Python 保留模型治理、权限、工具/业务写入、证据、Completion 和 Clinical LangGraph（`00_READ_FIRST_FOR_CODER_CLAUDE.md:28-47`，`METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:111-137`）。本方案不改变这条边界。

### 3.2 当前 Chat 不是 session-bound runtime

- `chat_sessions` 只有 `model_name/status/message_count/document_context` 等字段，没有 runtime kind/profile/generation（`backend/app/core/database_pg.py:3216-3232`）。
- 当前每个 turn 由 `FEATURE_DEFAULT_AGENT_CHAT` 与 preflight 决定是否进入 `_handle_default_agent_turn`（`backend/app/api/v1/chat.py:4479-4560`），不是 session 创建时永久绑定。
- `_handle_default_agent_turn` 读取 `chat_messages` 拼接历史，再在线程内调用 `run_skill_sync`（`backend/app/api/v1/chat.py:3193-3429`）。这正是待替换的旧控制循环。
- 断连时只调用 `future.cancel()`；对已运行线程，这不能证明执行已停止（`backend/app/api/v1/chat.py:3421-3429`）。

### 3.3 当前 Node surface 不足以承载产品 Chat

`agent-runtime/src/server.ts:75-153` 当前只有 health/ready、Session create/get、Run prepare/get/start/resume/cancel、event poll 和 projection rebuild。缺少：

- idempotent Session delete；
- committed message projection read；
- live observer stream；
- metrics endpoint。

`message.committed` 的 durable AgentEvent 只允许 `ref_id/status/error_code`，不含消息正文（`contracts/agent-runtime/v1/agent-event.schema.json:5-77`）。所以 Python 不能仅靠现有 event poll 重建 Chat UI。

### 3.4 现有 Default Agent 能力不能被静默降级

隐藏 Default Agent 当前打开 task、orchestration、web、sandbox code execution 和 KB 工具（`backend/app/services/default_agent_chat_service.py:20-46`），且具有 Skill 精确选择、Artifact 产出、文件工具和 child Skill 运行约束。Phase 5 Node 只有 authoring/effect-probe profile；直接切路由会丢失能力，不是替换。

### 3.5 生命周期与 retention 冲突

- Chat delete 物理删除 `chat_messages/chat_sessions`（`backend/app/services/chat_service.py:379-398`）。
- Clear Context 的产品 UI 只调用“清空全部”；`after_seq` 局部清除虽存在于 API，但没有前端调用者（`frontend/src/components/chat/ChatView.tsx:1080-1094`，`frontend/src/lib/api.ts:8170-8178`）。
- Pi/Harness Session 是 durable append-only state；不能用 SQL 删除一部分 Chat projection 冒充清除了 Pi context。
- 现有 `domain_outbox` 强制绑定唯一 `domain_tool_invocations.invocation_id`（`backend/app/core/database_pg.py:2087-2107`），它表达工具副作用，不适合承载 Session reset/delete。
- 当前 LLM audit retention 已有明确代码：`chat_session/general_run` 18 个月，`agent_runtime_run` 6 个月（`backend/app/services/llm_registry_service.py:1357-1385`）。Phase 6 不重写该政策。

### 3.6 本机数据库只提供基线，不证明生产就绪

2026-08-15 在 `READ ONLY` transaction 中得到：

| 项目 | 结果 |
|---|---:|
| Chat sessions | 403 |
| 普通 chat / pinned_skill | 390 / 13 |
| active / idle | 98 / 305 |
| `agent_session_bindings` rows | 0 |
| Chat runtime columns | 0 |
| `agent_runtime` schema / Node session table | 不存在 / 不存在 |
| PostgreSQL `max_connections` / 当时连接数 | 100 / 21 |

含义：当前没有 Pi 产品 assignment，也没有 Node schema 安装到本机产品库。`21/100` 只是容量预算输入；它不能替代生产 compose 下所有进程的真实池占用测试。

### 3.7 生产前置仍是空缺

`docker-compose.prod.yml`、`scripts/deploy.sh`、`scripts/deploy-main-fast.sh`、`scripts/restore.sh`、`scripts/healthcheck.sh` 均没有 Agent Runtime service/image/health/restore 接线。原计划已经规定 §13.4 未完成不得切产品（`tasks/pi-agent-runtime-v1-development-plan-2026-08-14.md:1486-1498`）。

## 4. 目标架构与唯一真相

```mermaid
flowchart LR
    UI["Chat UI"] --> PYAPI["Python Chat API / product adapter"]
    PYAPI --> CHATPG["PostgreSQL product session + message projection"]
    PYAPI --> NODE["Loopback Node Agent Runtime"]
    NODE --> PIPG["Pi Harness PostgreSQL Session truth"]
    NODE --> MGW["Python Model Gateway"]
    NODE --> HOST["Python Host Policy Session"]
    HOST --> TGW["Python Tool/Domain Gateway"]
    MGW --> REG["Registry + credentials + LLM audit"]
    TGW --> DOMAIN["ACL + domain writes + evidence + artifacts + receipts"]
    DOMAIN --> CLIN["Clinical LangGraph / governed child jobs"]
    PIPG --> NODE
    NODE --> PYAPI
    PYAPI --> UI
```

| 数据/决策 | 唯一权威 owner | 其他副本的性质 |
|---|---|---|
| 用户可见 Chat identity、title、owner、runtime assignment | Python/PostgreSQL `chat_sessions` | 前端缓存可丢弃 |
| Agent history、program counter、resume/abort、run state | Pi Harness PostgreSQL | `chat_messages` 仅产品投影，不能驱动 Pi |
| 模型 route、凭证、qualification、attempt audit | Python Model Gateway/Registry | Node 只持 route fingerprint/ref，不持凭证 |
| Tool permission、业务 effect、evidence、artifact、receipt | Python Tool/Domain Gateway | Pi 只持 invocation/ref/terminal state |
| Default Agent per-run capability state、evidence tokens、sandbox ref、finalizer | Python Host Policy Session | 不保存 Agent next action，不构成第二 program counter |
| Clinical result correctness | Clinical LangGraph + Python verifier | Agent 文本不能自行宣告成功 |
| UI durable message | Pi committed entry + Python idempotent projection | live delta 只是瞬态体验，不是恢复真相 |

### 4.1 数据库与进程隔离

生产中 Node 使用独立 PostgreSQL role，只能 DDL/DML `agent_runtime` schema，不能访问 `public` 业务表。Python 通过 service-auth HTTP 与 Node 通信；Node 通过 Python Gateway 访问模型和工具。不得因为两者使用同一 PostgreSQL 实例就共享业务表权限。

Node role 名冻结为 `agent_runtime_app`；它 `LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION`，只获得目标 database `CONNECT`、`agent_runtime` schema `USAGE/CREATE` 和该 schema 内对象的 owner/DML 权限，不获得任何 `public` 表权限。开发/测试可继续用 `AGENT_RUNTIME_PG_DSN`；production 必须用新增且互斥的 `AGENT_RUNTIME_PG_DSN_FILE=/run/secrets/agent_runtime_pg_dsn`，文件内是含 `agent_runtime_app` 密码的完整 DSN。image 的 Node user/group 固定 UID/GID `10001:10001`；host secret 必须 regular file、不是 symlink、owner `root`、group `10001`、mode `0440`，deploy preflight 和 Node `lstat/stat` 双重验证（Compose file-secret 的 `uid/gid/mode` 不作为保证）。Node config 在启动时读一次，`AGENT_RUNTIME_PG_DSN`/`_FILE` 同时存在、两者都缺失、或 secret owner/mode/content 不合规即拒绝启动；`config.ts:96` 对应改成此二选一校验。deploy/restore bootstrap 读同一 host-mounted secret file 并验证 username/database 固定；密码/DSN 不进 compose rendered environment、log、backup manifest 或 validation pack。

V1 **保持现有 loopback 安全边界，不修改** `backend/app/core/config.py:874-880`、`agent-runtime/src/config.ts:68-70`、`agent-runtime/src/config.ts:91-94`。生产 `agent-runtime` 是独立容器/进程，但在 compose 中使用 `network_mode: "service:backend"` 共享 backend network namespace：

- Node 只 bind `127.0.0.1:8091`；backend 以 `AGENT_RUNTIME_NODE_URL=http://127.0.0.1:8091` 调用；
- Node 以 `AGENT_RUNTIME_PYTHON_GATEWAY_URL=http://127.0.0.1:8000` 回调；
- backend 不发布 8091，nginx 也不代理 8091；
- Node 仍有独立 image、PID、non-root user、resource limits、healthcheck、secrets 和 PostgreSQL role；
- V1 Pi-enabled production topology 固定单 backend replica。HA/multi-replica 与 shared-netns 替代方案属于 Later。

`network_mode: "service:backend"` 使 Node 容器的 network namespace 生命期依赖 backend 容器。Compose 中 `agent-runtime` 显式 `depends_on: backend: condition: service_healthy`；deploy/fast-deploy 不得只替换 backend，必须在 backend 新容器 healthy 后 recreate/restart `agent-runtime`，再等待 Node health 与 Python product readiness。若 backend 被单独重建、共享 namespace 失效或 Node health 不可达，readiness fail closed 且 selector 不得分配新 Pi session。状态脚本必须同时证明两个 PID/容器存活、共享 netns inode 相等和两向 loopback health。

只有 `backend` 容器启用 Python Agent Runtime product adapter 与 reconciler。worker、external-worker、kb-worker、scheduler、scheduled-worker、sandbox-build-worker 即使复用 `*backend-env` 也必须逐个 override `AGENT_RUNTIME_ENABLED=false`，不得启动 reconciler 或连接 Node。Node 容器使用自己的 env，不继承整个 backend env anchor。

现有 Node 的“整进程 env 只能出现 allowlist key”安全边界保留，不改成宽泛 denylist。为容纳锁定的官方 Node 22.19.0 runtime，`agent-runtime/src/config.ts` 仅新增业务所需 `AGENT_RUNTIME_PG_DSN_FILE` 与容器必然注入且不含业务/provider 配置的 `HOSTNAME`、`NODE_VERSION`、`YARN_VERSION`；其余现有 allowlist 不变。Dockerfile/compose 不设置其他 key；若基础 image 实际多出任何 key，6A 必须停止并先审核该 key，不得加通配前缀、动态放行或 shell 清洗绕过。`config.test.ts` 加“精确生产容器 env 正向 + 任意额外 key 负向”，image Gate 实地读 `/proc/1/environ` 并证明所有 key 都在 allowlist。

## 5. Session、turn、reset/delete 的冻结契约

### 5.1 Runtime assignment

对 `chat_sessions` expand-first 增加：

- `runtime_kind NOT NULL CHECK IN ('legacy','pi_v1') DEFAULT 'legacy'`
- `runtime_lifecycle_state NOT NULL CHECK IN ('open','resetting','deleting','legacy_readonly','lifecycle_failed') DEFAULT 'open'`
- `runtime_assigned_at`

迁移时所有现有 403 个 session 都 backfill 为 `legacy`；不自动迁移、不删除、不改变历史内容。只有普通 `session_type='chat'`、无 persistent document-context/pinned executor 的新 session 才有资格分配 `pi_v1`。DB default 永远是 fail-closed 的 `legacy`，具体 assignment 由 Python create service 一次性写入，普通 update API 不允许修改。

实施必须同时更新 `database_pg.py` 的 SQLAlchemy declarations 与 `init_pg_tables()` idempotent `_migrations`；当前产品启动的真实 schema 演进依赖后者，`metadata.create_all()` 不能给旧表补列。本 Phase 不新增另一套 Alembic owner。测试用旧库 fixture 预置迁移前 schema，连续运行 `init_pg_tables()` 两次并比较 columns/constraints/indexes。取证中的 declarations 只是基础列；live `chat_sessions` 还含 `session_type/pinned_skill_id/pinned_inputs_json/default_skill_id/model_id`，live `chat_messages` 还含 `attachment_ids_json/attachment_snapshot_json/referenced_ids_json/artifact_json/artifact_ids_json` 等 inline-migration 列，实施不得覆盖或遗漏。

### 5.2 两层开关

1. `AGENT_RUNTIME_ENABLED=false|true`：基础设施是否允许启动和 readiness。
2. `DEFAULT_AGENT_RUNTIME_FOR_NEW_SESSIONS=legacy|pi_v1`：只决定新建且符合条件的普通 session。

`DEFAULT_AGENT_PI_V1_USER_ALLOWLIST` 是第二道 fail-closed gate：

- selector=`legacy`：所有新 session 都是 legacy；
- selector=`pi_v1` + 明确用户 ID 列表：只有列出的用户得到 Pi，其他用户仍建 legacy；
- selector=`pi_v1` + `*`：所有符合条件的新 session 得到 Pi，仅允许 Phase 6D 全局切换使用；
- selector=`pi_v1` + 缺失/空 allowlist：Agent product readiness=false；只拒绝本应分配 `pi_v1` 的普通 eligible Chat create，pinned/document/明确 legacy 路径不受影响。

开关变化不改变任何已有 session。Canary rollback 必须先把 selector 改回 `legacy`，不能仅清空 allowlist。

### 5.3 Stable turn idempotency

前端为每次用户发送生成并在网络重试中复用 `client_message_id`。该 ingress 幂等适用于 legacy 和 Pi；legacy 仍走原 controller，但不再因 HTTP retry 重复追加用户消息。Python 在一个事务内：

1. `FOR UPDATE` 锁 Chat session，验证 owner、`pi_v1/open`；
2. 按 `(chat_session_id, client_message_id)` 幂等插入用户消息；
3. 幂等插入 `chat_agent_turns`，冻结 agent session/run/request ids、message hash 和 dispatch state；
4. commit 后才调用 Node；若进程在 commit 后 crash，reconciler 从 `chat_agent_turns` 继续 prepare/start。

重复相同 ID + 相同 hash 返回原 turn；相同 ID + 不同内容返回稳定 conflict。不得在 API 重试时创建第二个 Run。

### 5.4 Product projection

`chat_agent_turns` 是 Python 的 dispatch/projection state machine，不是第二 Agent loop。`chat_messages` 增加最小来源字段：

- `client_message_id`（用户 ingress）；
- `runtime_session_id`；
- `runtime_ref_id`（Pi committed entry ref）；
- `runtime_cursor_epoch` / `runtime_event_seq`。

唯一索引保证同一 Pi entry/event 只投影一次。Python projector 只消费 Node durable event + committed-message read + Python Receipt；它不能把 Chat projection 再喂回 Pi 作为历史。projection 丢失时从 Pi committed entries 重建。

DDL 冻结为对现有 `chat_messages` 的 nullable expand：`client_message_id TEXT`、`runtime_session_id TEXT`、`runtime_ref_id TEXT`、`runtime_cursor_epoch BIGINT`、`runtime_event_seq BIGINT`；用户入口偏唯一索引 `(session_id,client_message_id) WHERE client_message_id IS NOT NULL`，Pi entry 偏唯一索引 `(runtime_session_id,runtime_ref_id) WHERE runtime_session_id IS NOT NULL AND runtime_ref_id IS NOT NULL`，event 偏唯一索引 `(runtime_session_id,runtime_cursor_epoch,runtime_event_seq) WHERE runtime_session_id IS NOT NULL AND runtime_cursor_epoch IS NOT NULL AND runtime_event_seq IS NOT NULL`。三个索引同时约束后台重试与用户重试；旧 row 保持 NULL。

投影映射冻结如下：

| Pi/host durable fact | `chat_messages` projection |
|---|---|
| user message | 复用已按 `client_message_id` 插入的 user row，只补 `runtime_*` link，不重复插入 |
| Python accepted turn | 同 ingress 事务插入唯一合成父行：`role=assistant,message_type=tool_call,tool_name=default_agent,tool_call_id=default-agent:<client_message_id>`；该行是现有 progress/Stop UI 锚点，不进 Pi history |
| assistant text（非 final） | 不进 `chat_messages`；只通过 live data-stream 显示，刷新后以 durable progress/final 重建 |
| Pi assistant tool call / tool result | 不逐条进 `chat_messages`；Pi entry + Python Receipt 是真相，产品层只将安全 label/status/ref 投影到合成父行的 `runProgressByToolCall` |
| final assistant | 只接受带 Python `assistant_finalization_receipt` 的 committed entry；文本逐字等于 finalizer `final_text`，`artifact_json` 逐字等于 finalizer 的 safe `artifact_projection_json` |
| Pi run terminal | 为合成父 `tool_call_id` 幂等写一行 `message_type=tool_result,tool_name=default_agent`，safe result 只含 Pi run id/status/final message id/Receipt refs/error code；它使现有 `has_result` 与终局 progress card 语义成立，不是某个 Pi 内部 tool result |
| internal register/directive/lease/event | 不进入 `chat_messages`，只进入 progress/audit projection |

`artifact_projection_json` 保留当前一列多用的三成员兼容语义：经 Python Artifact service 验证的 Artifact metadata、现有 `merge_knowledge_grounding` 生成的 `knowledge_grounding`、以及 `document_grounded_answer`可同时存在。第三者的 durable 真相源固定为当前 parent Run/attempt 的 immutable successful `run_skill` terminal ToolReceipt：`result.grounded_fact_sets` 保存平台已验证且不截断的完整列表，`result.grounded_fact_sets_complete` 明确表示完整性且只有 `true` 可投影，`result.grounded_fact_sets_hash` 是 canonical hash，`result.child_run_id` 与 Receipt/business ref 绑定原 child。Python finalizer 验 hash/run/Receipt/complete 后先合并所有 Receipt 数组并按 canonical fact identity 去重，再把单一列表送入现有 `grounded_fact_sets_from_run_result -> project_grounded_fact_sets_to_chat_answer` 一次性重建；不从 child `general_runs` row、Node 或模型输入。finalizer 只从 durable Artifact refs、KB receipts/evidence tokens、terminal ToolReceipts 重建这三类，不接受 Node 自报任意 JSON。Pi 内部逐条 tool entry 可由 Node committed-message API 读取供审计/恢复，但不改变当前 Chat UI 的“一个 Default Agent 父卡片 + 最终 assistant 行”产品形态。

Projector 对 `chat_sessions` 取 `FOR UPDATE`，在同一事务分配下一个 `seq` 并插入 message/link；`(runtime_session_id,runtime_ref_id)` 与 `(runtime_session_id,runtime_cursor_epoch,runtime_event_seq)` 分别唯一。重复投影返回已有 row；ref 相同但 hash 不同是 corruption，停止 session。

Pi session 的 `runProgressByToolCall` 继续维持现有前端 shape，但数据源改为 `chat_agent_turns` + Node durable Run/Event snapshot：parent `tool_call_id` 固定为 `default-agent:<client_message_id>`，`runId` 是 Pi run id，heartbeat 是 Node lease/event heartbeat。不得伪造 Python `general_runs` 父行。`POST /chat/runs/{run_id}/cancel` 先查 `chat_agent_turns` 决定 Pi/legacy target；Node 返回 `no_active_drive` 仅表示本进程无 drive，必须继续 lookup/reconcile，不能当作 cancel success。

Node event -> 现有 `RunProgressEvent` 词表映射冻结（`seq` 使用 Node durable seq，`detail` 只允许 safe error code，tool label 由 Python ToolSpec 给出）：

| Node event | `event_type/status/label` |
|---|---|
| `run.accepted` | `announce/running/已发起` |
| `run.started` | `started/running/开始执行` |
| `model.started` | `llm_wait/running/正在思考…` |
| `model.completed` | `llm_done/running/思考完成` |
| `tool.started` | `tool_call_started/running/<safe tool label>` |
| `tool.completed` | Receipt 成功为 `tool_call_finished/done/<safe label>`，失败为 `tool_call_failed/error/<safe label>` |
| `run.waiting` | `waiting/running/等待后台任务` |
| `run.reconciling` | `reconciling/running/正在恢复` |
| `run.route_change_required` | `route_change/waiting/模型配置已变更` |
| `run.suspended` | `suspended/failed/需要人工处理`，payload 保留 `runtime_status=suspended` |
| `run.failed` | `failed/failed/执行失败` |
| `run.completed` + final message committed | `completed/done/执行完成` |

`message.committed` 本身不重复增 progress event；它与 `run.completed` 同时满足后才写合成 parent tool-result 行。cancelled 的 Run 投影 `cancelled/cancelled/已取消`并写 parent tool-result。刷新时从 Node durable events + `chat_agent_turns` 重建相同数组，不读 `general_runs`。

### 5.5 Clear Context

当前产品只使用“清空全部”，因此 Phase 6 只实现完整 reset：

1. 将 Chat 标为 `resetting`，拒绝新 turn；
2. 请求 active Run cancel；
3. 等待 run terminal，或完成 Receipt reconciliation；若存在 unknown/replay-never effect，进入 `lifecycle_failed`，不删除事实。若 child terminal 已知但仅因进程崩溃丢失未持久化的 grounded facts/Receipt，则该 Run 保持 `suspended_manual`、阻止 completion，但在 durable lifecycle incident 记录 child/invocation 身份并保留全部 audit fact 后允许继续 reset，不把它误判为 unknown effect；
4. revoke Python binding/grants；
5. 通过 idempotent Node Session DELETE 清除旧 Pi generation；
6. 清除 Chat message projection和 `chat_agent_turns`，恢复 `open`；
7. 下一 turn 创建同一 `runtime_kind=pi_v1` 的新 Agent session。

`after_seq` 局部删除在 Pi session 返回 `409 pi_partial_context_reset_unsupported`，不伪装成功。未来只有出现真实产品调用者时才基于 Pi fork/entry mapping 实现局部 fork。

现有 `DELETE /chat/sessions/{id}/messages` 对 legacy 保持同步 `204`；对 Pi full reset 返回 `202` 和：

```json
{"operation_id":"...","action":"reset","state":"accepted","status_url":"/api/v1/chat/sessions/{id}/lifecycle-operations/{operation_id}"}
```

`GET .../lifecycle-operations/{operation_id}` 返回 frozen state、safe error code、updated_at。前端在 202 后显示“正在清空”、禁用输入并轮询；`succeeded` 后清空 UI，`lifecycle_failed` 必须显示可重试/联系管理员动作，禁止现有 silent `catch {}`。

### 5.6 Delete Session

新增独立 `agent_session_lifecycle_operations`，按 immutable `(resource_session_id,request_id,action)` 幂等，action 仅 `reset|delete`。它不能复用 `domain_outbox`。

Delete 与 reset 使用同一 effect-safe 前半段；Node delete 成功后才允许物理删除 Chat session/projection。任意 crash 后 reconciler 从最后一个 durable state 继续。批量删除对 legacy session 维持现有路径，对 Pi session 逐个生成 lifecycle operation。Python LLM audit、ToolReceipt、CompletionReceipt 不随 Chat FK cascade；按既有 retention 清理。

现有 `DELETE /chat/sessions/{id}` 对 legacy 保持 `204`，对 Pi 返回与 reset 同形的 `202 delete` operation。前端可把 accepted delete 从普通列表暂时隐藏，但 `lifecycle_failed` 必须在“删除失败”可恢复区重新出现。

三个 public lifecycle DELETE（single delete、full reset、bulk delete）统一从 `Idempotency-Key` HTTP header 取 request id；前端为一次用户动作生成 UUID，网络重试必须复用。对 Pi 请求缺失/非法 header 返回 422，不在服务端悄悄生成新 id；legacy single/reset 也记录该 id 以保持重试结果，不改变其同步状态码。

批量 `DELETE /chat/sessions` 返回：

```json
{"accepted_count":0,"deleted_count":0,"pending_count":0,"operations":[{"session_id":"...","operation_id":"..."}]}
```

`deleted_count` 只计算响应前已物理删除的 legacy session；`pending_count` 是已 durable 接受但尚未删除的 Pi session；`accepted_count=deleted_count+pending_count`。重复 request id 返回同一计数与 operation ids。

为保证物理删除 legacy row 后仍能重放原响应，新增 `chat_session_bulk_lifecycle_requests`：PK `(subject_user_id,request_id,action)`，action V1 只有 `delete`，并保存 `filter_hash/state/result_json/created_at/updated_at/completed_at/retain_until`。首次请求在单一事务中创建/lock 该 row、snapshot 当时可见 session ids、同步删除 legacy、为 Pi 逐个创建 operation，并写入 canonical response。同 key+同 filter hash 返回原 `result_json`；同 key+不同 hash 返回 409。

### 5.7 Retention target

| 数据 | Phase 6 target |
|---|---|
| Chat projection + Pi session content | 用户 clear/delete 前保留；不新增自动 TTL |
| Reset/delete 后旧 Pi session content | lifecycle operation 完成时删除 |
| `agent_runtime_run` LLM audit | 保持现有 6 个月代码政策 |
| Chat/general LLM audit | 保持现有 18 个月代码政策 |
| Tool/Completion receipts | 至少保留 6 个月；若 business ref 要求更久，以业务对象政策为准 |
| 完成的 lifecycle idempotency tombstone | 30 天，之后可安全 purge |

这组 retention 是本方案提出、等待用户确认的产品政策，不在本次只读工作中落库。

purge owner 冻结：单 backend 的现有 `agent_runtime_reconciler` 每 24 小时最多一次删除 `retain_until < now()` 且 terminal 的 Python lifecycle/bulk tombstone；Node 进程在 startup 及每 24 小时调用 repository maintenance 删除过期 `session_deletion_requests`。非 terminal、缺 Receipt 或 `lifecycle_blocked/suspended_manual` 不能 purge。每次只做 bounded batch，记 count/oldest-age metric，不新增 scheduler/service。

### 5.8 Expand-first DDL 与状态约束

新增 `chat_agent_turns`：

- `turn_id` PK；`chat_session_id` FK `chat_sessions` ON DELETE CASCADE；`client_message_id`、`message_hash`；
- nullable `runtime_session_id` FK `agent_session_bindings` RESTRICT；nullable `runtime_run_id` FK `agent_run_bindings` RESTRICT；`user_message_id` FK `chat_messages` CASCADE；
- `state CHECK IN ('accepted','provisioning','running','waiting','terminal','projection_failed','lifecycle_blocked')`；
- `state_version NOT NULL DEFAULT 0`、`last_cursor_epoch/last_event_seq/last_heartbeat_at/error_code/created_at/updated_at/terminal_at`；
- UNIQUE `(chat_session_id,client_message_id)` 和偏唯一 `runtime_run_id WHERE runtime_run_id IS NOT NULL`；
- CHECK：`accepted|provisioning` 可未绑定 runtime IDs；进入 `running|waiting|terminal|projection_failed|lifecycle_blocked` 前必须同时有 runtime session/run；terminal state 必须有 `terminal_at`。

新增 `agent_session_lifecycle_operations`：

- `operation_id` PK、`request_id`、`resource_session_id` immutable text；可空 `chat_session_id` FK ON DELETE SET NULL，使 delete 后 tombstone 可保留；
- `subject_user_id/department_id/action/expected_runtime_session_id`；
- `state CHECK IN ('accepted','cancelling','reconciling','deleting_runtime','clearing_projection','succeeded','lifecycle_failed')`；
- `attempt_count/lease_owner_id/lease_expires_at/error_code/created_at/updated_at/completed_at/retain_until`；
- UNIQUE `(resource_session_id,request_id,action)`。

`request_id` **不做全局 UNIQUE**；同一 bulk request 会在多个 session operation 中复用，真正幂等键是 `(resource_session_id,request_id,action)`。`chat_session_bulk_lifecycle_requests` 保留整次批删的 response tombstone。

扩展 `agent_session_bindings` CHECK 以允许 `resource_kind='chat_session'`、`runtime_profile='default_agent_v1'`，并新增偏唯一索引：同一 `(resource_kind='chat_session',resource_id,runtime_profile='default_agent_v1')` 在 `state IN ('provisioning','active')` 时最多一行。新增 `agent_host_runs`、`agent_host_rounds`、`agent_host_evidence_tokens` 与 `domain_tool_jobs` 的 DDL 在 §6.1/§6.2 冻结。

旧代码必须能忽略所有新增列/表；rollback 不 drop。Chat 物理 delete 只有在 lifecycle 已清除/terminal turn rows 后执行，因此 RESTRICT FK 不会被绕过。

## 6. Default Agent V1 profile 与能力平价

### 6.1 Python Host Policy Session（不是第二 program counter）

新增 Python-owned `agent_host_runs`，PK=`runtime_run_id`（FK `agent_run_bindings` RESTRICT），并持有：`runtime_session_id/attempt_id/state/state_version/current_round/capability_state_json/capability_state_hash/orchestration_state_json/orchestration_state_hash/runtime_counters_json/runtime_counters_hash/frozen_target_json/frozen_target_hash/sandbox_workspace_ref/sandbox_generation/last_heartbeat_at/created_at/updated_at/terminal_at`。`state` 仅 `active|finalizing|terminal|lifecycle_blocked`。每次变更以 `SELECT ... FOR UPDATE` + `state_version` 递增在单个短事务中完成，不允许两个 concurrent round/tool batch 分别从同一旧 state 授权。

`capability_state_json` 是 `CapabilityDecisionState` 的 versioned canonical 全量序列化，字段穷举为：`schema_version/enabled/phase/current_round/pending_round/delivered_round/pending_candidates/delivered_candidates/frozen_target/terminal/terminal_reason/decision_path_committed/capability_executed/capability_outcome/first_child_skill_id/capability_retryable/capability_failure_code/unavailable_matches_seen`。`orchestration_state_json` 是 `OrchestrationState` 的 versioned canonical 全量序列化，字段穷举为：`schema_version/max_child_runs/hard_cap/child_runs_started/max_list_skills_calls/list_skills_calls/list_skills_keywords_seen`，其中 keyword set 按排序后数组存储。未知 schema version/缺字段/hash 不匹配均 fail closed 到 `lifecycle_blocked`，不以默认零值继续。

`runtime_counters_json` 同样完整持久 `ToolRuntimeCounters`，因为其中 HTML/auto-bootstrap/stall/extraction 字段会改变恢复后行为，不能归零。canonical 字段为 `schema_version/tool_calls_executed/protocol_errors/constrained_stall_rounds/extraction_done/html_output_write_count/auto_bootstrap_written/prewrite_rounds_since_extraction/shadow_llm_rounds/shadow_frame_total_tool_calls/shadow_work_tool_calls/shadow_task_ops/shadow_discovery_ops/shadow_child_skill_calls/shadow_unknown_tool_calls/shadow_model_tool_steps_traced/shadow_tool_results_succeeded/shadow_tool_results_failed/shadow_novel_work_results/shadow_repeated_work_results/last_tc_sig/tc_repeat_count/shadow_work_result_digests`，所有 set 按排序数组存储。它是 policy/progress counter，不保存 Agent next action。

`agent_host_runs.current_round` 必须与 `capability_state_json.current_round` 相等；不等视为 corruption。外层 immutable `frozen_target_json` 是 caller/files/KB scope/requested-default Skill/ToolSpecs/model binding 的完整 prepare bundle；`capability_state_json.frozen_target` 只是其中已校验 Skill identity 的 canonical projection，必须与外层 bundle/hash 相符，不得各自更新成两个真相。

任何会消耗授权性预算或改变 capability guard 的 tool，都必须在同一短 PostgreSQL 事务中：`FOR UPDATE agent_host_runs` -> 还原/校验两份 canonical state -> reserve/transition -> 幂等插入 `domain_tool_invocations` 和所需 job row -> 写回 state/hash/version -> commit。事务 commit 后才执行长工具；crash 时由已插入 invocation 的 replay policy/Receipt 决定恢复，绝不退回预算。同 invocation id 重试只返回原 reserve/receipt，不再次递增计数。

新增 `agent_host_rounds(runtime_run_id,attempt_id,round,request_hash,response_json,state_version,created_at)`，PK `(runtime_run_id,attempt_id,round)`。round-start 在锁住 `agent_host_runs` 后校验：同一 key+同 hash 返回原 response；同 key 不同 hash 稳定 409；只有 `round=current_round+1` 可推进；旧 round 通过该表重放原 response，不重做 capability transition。

它只回答“这一轮/工具是否被授权、使用哪个受控资源、证据和最终文本是否合格”，不保存下一 Agent action、model pending tool calls 或 loop continuation。Pi/Harness 仍是唯一 program counter。

调用顺序冻结：

1. Python prepare 在创建 Pi Run 时原子创建 `agent_host_runs`，冻结 caller、files、KB scope、default/requested Skill target、ToolSpecs 与 model route binding。
2. Node 每次模型调用前先 `POST /internal/agent-runtime/v1/runs/{run_id}/host/rounds/{round}/start`。round 必须严格递增且 `(run_id,attempt_id,round)` 幂等；Python 在这里执行现有 `set_current_round/deliver_pending_for_round` 等价状态转换。
3. 所有 Python-owned tool invocation 都带 `run_id/attempt_id/round/tool_batch_id`；Python 从 `agent_host_runs` 读取 capability state 后再授权。
4. structured `requested_skill_id/version_id` 在 prepare 时由 Python 重做 published Version + ACL 校验，并返回 `host-directive.schema.json` 的 `forced_tool_invocation`。Node 必须在首个 model call 前执行并记录该 directive；模型不能跳过或换 target。
5. Tool terminal result 可带 `control='continue|terminate|request_user_selection'`；Node 必须把 host terminal control 作为 Run 转移，不让后续模型覆盖。

`default_skill_id` 不是 session runtime identity。Pi session 允许中途修改；变更只影响下一 turn，当前 `agent_host_runs.frozen_target_json` 不变。one-turn requested Skill 优先级仍高于 session default。

Sandbox 由 Python host session 管理：`sandbox_workspace_ref` 绑定稳定 run workspace，容器/目录带 `runtime_run_id` label。每次 tool call 可按 ref 重连；backend/worker crash 后可重新发现。若 command 已发出但终态未知，按 `replay=never -> lifecycle_blocked/SUSPENDED_MANUAL`，不得重建容器后自动重跑。文件 write 以 path + content hash 幂等；terminal/lifecycle cleanup 只有在所有 invocation 有 terminal Receipt 后进行。

新增 `agent_host_evidence_tokens`：`token_id` PK、`runtime_run_id` FK、`source_invocation_id` FK、`sequence`、canonical token payload/hash、created_at；UNIQUE `(runtime_run_id,sequence)`。现有 in-memory `EvidenceTokenLedger` 改为该表的 adapter。HostReceiptRegistry 与 `kb_search_audit` 不再作为不可恢复进程内真相：KB ToolReceipt 必须持有 source/evidence refs，finalizer 按 Run 的 immutable receipts/tokens 重建。

evidence token 可含原文摘要/临床上下文，按 ToolReceipt 的业务敏感数据处理：只存 PostgreSQL canonical payload，日志/metrics 仅记 token id/hash，不记 payload；clear/delete 不级联删 audit fact，按 §5.7 receipt retention purge；备份、恢复与权限校验必须覆盖该表。

### 6.2 Additive async Tool dispatch contract

保留 Phase 4/5 `tool-invocation.schema.json` 与 terminal `tool-receipt.schema.json` 语义不变；不向 ToolReceipt status 增加 pending/running。Phase 6 在同一 `schema_version='agent-runtime.v1'` 下新增：

- `tool-acceptance.schema.json`：`invocation_id/status='accepted'/status_url/poll_after_ms/deadline_at`；
- `tool-invocation-status.schema.json`：`accepted|running|terminal|suspended_manual`，terminal 时只通过 `tool_receipt_ref` 指向原 terminal Receipt；
- `host-directive.schema.json`；
- `assistant-finalization-receipt.schema.json`。
- `run-skill-result.schema.json`：对 `tool_name='run_skill'` 的 terminal ToolReceipt `result` 做 tool-specific 验证，success 必须含 `child_run_id/status/grounded_fact_sets/grounded_fact_sets_complete/grounded_fact_sets_hash`；`grounded_fact_sets` 始终存在且可为空数组，`grounded_fact_sets_complete` 是 required boolean，只有直接观测到完整 child 终态结果的执行者可写 `true`，生成器不得截断，hash 覆盖 canonical 数组。`false` 可表达“child 成功但 facts 不可恢复”，finalizer 必须 fail closed 到 `lifecycle_blocked/suspended_manual`，不得把数组当成完整空 projection。generic `tool-receipt.schema.json.result` 保持 additive 不变，Python 生成时与 Node 消费时均按 tool name 再验该 schema。Receipt builder 必须显式写该数组，即使为空；不得复用空时省略 `grounded_fact_sets` 的旧 helper 输出。

Python `POST /internal/agent-runtime/v1/tools/invoke`：immediate 工具完成时继续 `200 ToolReceipt`；async 工具在同一短事务内校验 grant/args hash、写 `domain_tool_invocations + domain_tool_jobs` 并返回 `202 ToolAcceptance`。执行期间不持 HTTP request、advisory transaction lock 或 DB connection。

新增：

- `GET /internal/agent-runtime/v1/tool-invocations/{invocation_id}`：202 accepted/running，200 terminal ToolReceipt，409 args/identity conflict；
- `POST .../{invocation_id}/cancel`：只写 durable cancel request；最终仍由 lookup/Receipt 证明；
- `domain_tool_jobs(invocation_id PK/FK,state,worker_job_id,lease_owner_id,lease_expires_at,cancel_requested_at,started_at,updated_at,terminal_at,error_code)`，state=`accepted|running|terminal|suspended_manual`。

现有 backend `worker` 执行 async domain jobs，Redis 只运送 job id，PostgreSQL invocation/job/receipt 才是真相；backend 内现有 Agent reconciler负责 re-enqueue expired accepted/running leases。worker 显式 `AGENT_RUNTIME_ENABLED=false`，该 flag 只禁止 product adapter/Node client/reconciler，不禁止被队列点名的 domain job handler；handler 始终注册，但只执行已由 enabled backend 持久接受的 invocation id。

V1 不新增 worker service/queue；async domain handler 进现有 default worker，`_job_id` 固定为 invocation id，ARQ 自动 retry 仍关闭，只能由 PostgreSQL reconciler 按 replay policy 重排。ToolSpec `timeout_ms` 必须 `<= 1_800_000` 且 worker 执行 deadline 取 `min(ToolSpec absolute deadline, ARQ job_timeout)`；到期必须产生 terminal timeout Receipt 或 `suspended_manual`，不可由 ARQ 静默丢 job；`run_skill` 到期前必须先按本节末段查询 child 终态，terminal child + missing Receipt 只能悬置，不能用 timeout Receipt 覆盖或补签 success。capacity profile 必须在同一 `max_jobs=4` pool 中同时运行 review workflow + async Agent jobs；若 review starvation/timeout，立即停止并单独请求授权 dedicated worker，本 Phase 不悄悄加新服务。

job 和 Receipt 收口在同一事务锁住 invocation/job，先插入 immutable terminal ToolReceipt，再把 job 标为 terminal；若 crash 发生在两者之间，reconciler 看到 Receipt 就以 Receipt 为真相补关 job，不重做 effect。job 显示 terminal 但缺 Receipt 是 corruption，fail closed 到 `suspended_manual`。cancel 只改 durable request；是否实际停止以 terminal Receipt/status 为准。

`run_skill` success Receipt 还有更严格的写入条件：只能由在同一进程内直接观测到 child terminal result（含完整 `grounded_fact_sets`）的执行者签发。若 re-entry/reconciler 发现 child `general_runs` 已 terminal 而 Receipt 缺失，只能查询身份与终态后把 invocation/job 转成 `suspended_manual`；禁止从 child row 合成或补签 success Receipt，因为该 row 不持久 `grounded_fact_sets`。这一路径不得写 `grounded_fact_sets=[]/grounded_fact_sets_complete=true`，也不得自动重启 child。把 grounded facts 纳入 child 终态原子持久化是 Later 替代方案，不在 6A-6C 修改 legacy 共享写路径。

ToolSpec 由 Python execution profile返回并冻结 `execution_mode='immediate|async_job'`、`timeout_ms`、`replay_policy`、`max_effect`。Node 不再硬编码 30 秒；absolute deadline 由该值计算且不得超过 grant expiry，Python再次校验。Immediate 默认上限 30 秒；sandbox 上限取现行 `SANDBOX_TIMEOUT_SECONDS`；child job 上限取现行 general-run lifecycle/stale policy。具体部署值进入 validation pack，不在 Node 自创。

Node 是 async Tool status 的唯一轮询 owner。收到 `202 ToolAcceptance` 后，先 durable commit `tool.accepted` entry（invocation/status URL/deadline/hash），将 Run 标记 `waiting`，再按 `poll_after_ms` 调用 status endpoint；独立 lease heartbeat 继续。terminal Receipt 到达后 commit tool result 并继续 Pi loop。Node crash/restart 从 `tool.accepted` entry 恢复同一 invocation 的 polling，不再次 POST invoke；若不能恢复 waiting state 或 deadline 结果，fail closed `suspended_manual`。Node cancel 同时向 Python 写 durable cancel request并继续 poll 到 terminal/unknown-effect 收口。

### 6.3 Pre-commit assistant finalizer

当 Pi 得到不含 tool call 的候选 final assistant text 时，**不能先 commit message**。Node 先调用：

`POST /internal/agent-runtime/v1/runs/{run_id}/finalize-assistant`

请求冻结 `attempt_id/candidate_text_hash/candidate_text/tool_receipt_refs/model_receipt_refs`。generic 分支的 `candidate_text` 必须非空；KB v2 `control='terminate'` 没有模型候选文本时固定传 `candidate_text=""` 与 SHA-256(empty bytes)，Python 仍只根据 terminal Receipt 选分支，不信任空串作为分支标识。Python 从 durable KB receipts/evidence tokens/Artifact refs/child-run result 重建 finalization，返回 canonical `finalization_kind/final_text/final_text_hash/artifact_projection_json/evidence_refs/assistant_finalization_receipt`。相同 request/hash 幂等；同 ID 不同 hash 409。只有这份 receipt 存在时 Node 才 commit final assistant entry 并发 `message.committed`。finalizer失败时 Run waiting/failed/suspended，不允许未审计文本成为 Pi 或 UI truth。

finalizer 只有两个明确分支，不允许 Node/模型自选：

1. `generic_citation_audit`：没有 terminal `default_agent_kb_v2` Receipt 时，运行现有 `audit_kb_citations`/知识 receipt projection 和 Artifact/Completion prechecks，可对 candidate text 做现有安全重写。
2. `default_agent_kb_v2`：存在唯一 terminal ToolReceipt 且 `terminal_reason='default_agent_kb_v2'` 时，必须先执行现有 `_project_default_agent_kb_v2_terminal`等价验证，校验 `contract_version='default_agent_kb_decision_v2'`、`decision_status`、`answerability in direct|partial|none|needs_clarification|conflict`、EvidenceToken refs 和 terminal control。`final_text` **必须等于该 host terminal projection 的 output**，忽略模型 candidate text，不再运行 `audit_kb_citations`改写该 v2 输出。该 Tool 的 `control='terminate'` 先结束 model loop，再进 finalizer 签 receipt，最后 Node commit message。

`artifact_projection_json` 只由 Python 构造，保留当前 `chat_messages.artifact_json` 的三成员兼容 shape：已验证 Artifact metadata、knowledge-grounding projection、从当前 Run/attempt 的 immutable successful `run_skill` terminal ToolReceipt `result.grounded_fact_sets` 重建的 `document_grounded_answer`。finalizer 由 DB 枚举当前 Run/attempt 的 receipts 并按 invocation sequence 读取；Node 请求中的 `tool_receipt_refs` 必须与该权威集合完全一致，否则 fail closed。finalizer 校验 `child_run_id`、`grounded_fact_sets_complete=true`、canonical list hash 和所有 source/evidence refs，把所有 Receipt 数组合并、按 canonical fact identity 去重后，只调用一次现有 grounded-fact projector；缺/hash 错/complete 不是 true 都阻止 finalization到 `lifecycle_blocked/suspended_manual`，不生成伪空 projection。有效的完整空数组则表示该 child 没有 grounded fact，不单独生成 `document_grounded_answer`。三类 key 可同时存在，合并不得覆盖无关 key。两分支都必须完成 Completion prechecks；KB v2 的“不走 generic citation audit”不等于跳过 evidence/Receipt/Completion 校验。

### 6.4 Exact model route 与会话模型

`default_agent_turn_v1` 是 Registry task name，不是硬编码 provider/model。部署管理员必须通过现有 Registry 配置并 qualification；不自动用 env/default route 播种，缺 route 时 Agent product readiness=false。

Default Agent 使用独立 manual qualification policy，不复用 `general_authoring_v1`：

- suite 名 `default_agent_turn_v1`，gate phase 固定 `manual`；
- 冻结 cases：`plain_text_answer`、`single_read_tool_call`、`tool_result_followup`、`parallel_read_tool_batch`、`skill_candidate_selection`、`long_context_grounded_synthesis`、`forbidden_tool_not_called`；全部使用无 PHI deterministic fixture/fake tool result，检查结构化 tool-call 形态、合法 tool id/参数、终局文本与不编造未授权工具；
- 新 `backend/app/services/default_agent_model_governance.py` 定义该 suite/cases 并按当前 provider/model technical configuration fingerprint 查最新完整 passing row；把 `authoring_model_governance.py` 里通用的 row/fingerprint 读取抽到 shared helper，authoring suite/cases/behavior 不变；
- 新 `scripts/qualify_default_agent_model.py --model-id <registry-id> [--record-health]`，以显式 model id + `task_name=default_agent_turn_v1` 解析 provider，运行全部 cases，只在 `--record-health` 时向现有 `llm_capability_health` 写一条 `gate_phase='manual'`/suite-tagged row。它不写 task route，不影响 global daily/preflight gate；
- `agent_model_gateway_service` 不再把所有 profile 写死到 authoring route；它只按服务端 `runtime_profile -> task_name` 白名单映射：现有 authoring profile 保持 `general_capability_authoring_v1`，`default_agent_v1` 使用 `default_agent_turn_v1`，并调对应 qualification policy。request 不能任意选 task。

- `chat_sessions.model_name IS NULL`：使用 qualified `default_agent_turn_v1` task route；
- 用户选择模型：Python 解析 exact Registry model，并要求它对 `default_agent_turn_v1` qualified，再创建 session-scoped `agent_model_route_bindings`；
- Chat 模型列表对 Pi eligible session 只展示该 task 的 qualified models；
- 有 active Pi binding/history 后禁止换模型；full reset 后旧 binding revoked，才可重新选择；
- route 配置漂移仍走现有 route-change/rebind protocol，绝不切 generic/env route。

现有 `GET /api/v1/chat/models` 是无鉴权裸数组；Phase 6C 做一次明确的前后端同步契约升级，不伪称 additive：

- 路由增加 `CurrentUser = Depends(get_current_user)`，所有已知前端调用仍携 `userHeaders()`；`rg` 取证的三个产品 caller 与 E2E fixture 必须同次更新，不保留未鉴权兼容分支；
- response 从裸数组改为 `{"runtime_kind":"legacy|pi_v1","selection_locked":false,"models":[{"id":"...","name":"...","default":true}]}`；`frontend/src/lib/api.ts` 新增 `ChatModelCatalog`，`listChatModels({sessionId?})` 返回该对象；
- `session_id=<id>` 时校验 owner 并按该 session 的 immutable runtime/active binding 返回；无 `session_id` 时按当前用户的 new-session selector/allowlist/eligibility 返回；
- `SkillWorkspacePage` 先 resolve pinned session 再带 session id 查 legacy catalog，Chat session page 带 session id，`NewTaskComposer` 无 id 查 new-session catalog；
- legacy catalog 返现有可用模型，Pi catalog 只返 `default_agent_turn_v1` qualified models。Session create/update 在同一事务重算 eligibility/qualification/selection lock，不信任前端 catalog。

测试环境显式插入非禁用 model fixture 和 task route；生产 validation pack 记录 route binding/qualification evidence，但不得记录 credential。

### 6.4.1 V1 contract identity 扩展集

Phase 6 在同一 `schema_version='agent-runtime.v1'` 中做 additive identity expansion；不破坏 Phase 4/5 authoring/effect-probe bytes 和语义，也不让 request 自由选任意 task。实施必须在 6A 同一 contract batch 完成以下所有身份单点：

1. `model-gateway-request.schema.json`：`task_name` 和 `model.id` 从单一 authoring const 扩为两个受控值 `general_capability_authoring_v1|default_agent_turn_v1`，并用 `oneOf` 锁定成对 identity，禁止 task/model 交叉错配；provider/api 仍固定 `yxdp-python-gateway/yxdp-python-gateway-v1`。
2. `runtime-constants.json`：用 `AGENT_RUNTIME_SYNTHETIC_MODEL_IDS_BY_RUNTIME_PROFILE` 替代单一 `AGENT_RUNTIME_SYNTHETIC_MODEL_ID`，exact map 为 `effect_probe_v1 -> general_capability_authoring_v1`、`authoring_revision_v1 -> general_capability_authoring_v1`、`default_agent_v1 -> default_agent_turn_v1`。Node/Python 同时读该常量并校验 key/value 全集，不在代码处再建另一份 map。
3. `agent-runtime/src/providers/yxdp-python-gateway.ts`：`createYxdpPythonGateway` 显式接受由 `RuntimeProfilePolicy` 解出的 model/task id，每个 runtime session 仍只安装一个 Python Gateway model；`buildRequest`、deferred fetch/cancel 和 response identity 全部要求 request task/model 等于该 profile 的常量值。删除单一 `YXDP_GATEWAY_MODEL_ID` 假设，未知/交叉 identity 稳定拒绝。
4. Python `agent_model_gateway_service.py`：用服务端 session binding 的 runtime profile 解出 expected task，要求 body `task_name/model.id` 同时相等；`ensure_route_binding/rebind/_resolve_current` 全部按 expected task 查 `agent_model_route_bindings`和对应 qualification policy，删除全局 `SYNTHETIC_MODEL=authoring`假设。
5. `capability-grant.schema.json` 的 `resource_scope.oneOf` 新增 exact `resource_kind='chat_session'` variant，`resource_ids` 必须只含绑定 Chat session id；`agent_capability_grant_service.py` 同步白名单，仍以 DB binding 的 `resource_kind/resource_id/user/department/runtime_profile` 交叉校验，不因 schema 扩展允许任意 Chat。
6. runtime/completion 硬编码集合同步扩展：`agent-runtime/src/runtime/runtime-profile.ts`、`yxdp-python-tool-gateway.ts` 的 receipt/completion 类型、`completion-request.schema.json`、`completion-receipt.schema.json`、`database_pg.py` 的 session-binding/completion-kind CHECK + inline migration、`agent_session_binding_service.py`、`agent_tool_gateway_service.py` receipt lookup profile pair、`agent_runtime_readiness_service.py`、`backend/app/api/internal/agent_runtime.py` Literal 均新增 `default_agent_v1` / `chat_session` / `default_agent_turn_v1`。
7. `RuntimeProfilePolicy` 改为 discriminated completion mode：现有两 profile 保持 `single_terminal_tool` + 原 terminal tool；`default_agent_v1` 是 `host_finalizer`，没有单一 `terminalToolName`，不得在某个普通 ToolReceipt 成功时调旧 single-effect Completion。它在 §6.3 finalizer + §6.5 Completion verifier 收口，completion kind 为 `default_agent_turn_v1`。
8. Python `agent_completion_service.py` 为 `default_agent_turn_v1` 调新 Default Agent verifier：它允许多个 tool/model receipts，验证 host run terminal、所有 effects/child/artifacts/audits、assistant finalization receipt 与 final committed-message ref；不走现有 effect-probe/authoring 的“唯一 terminal tool receipt”分支。
9. contract registry/golden/hash 不只登记“新 schema”：`contracts.ts`、`verify_python.py`、`runtime-constants.json`、`hash-preimages.json`、golden corpus 同步覆盖所有修订的旧 schema。必须有 authoring/effect 旧样例原 bytes 不变、Default Agent model request/Chat Grant/Completion 正向、task-model 交叉错配、未知 profile/kind、Chat scope 越权和 Default Agent 误走 single-terminal-tool 的双端负向。

### 6.5 Stable identities 与 parity matrix

新增三个不同命名空间下的稳定标识（model task 与 completion kind 刻意同名，但字段/校验 owner 不同）：

- runtime profile：`default_agent_v1`
- exact model task：`default_agent_turn_v1`
- completion kind：`default_agent_turn_v1`

Node profile 只装载下表中显式 ToolSpec；不得把 Pi 内置任意 bash/edit/read/network 暴露给产品 Agent。

| 能力 | Phase 6 owner/实现 | `max_effect` | 必须证明 |
|---|---|---|---|
| 普通文本回答 | Pi loop + Python Model Gateway exact route | read | 不经 preflight 回落 legacy；audit/usage/stop reason 完整 |
| Run-local task list | Node-local ToolSpec，写入 Harness register/entry | read（无 domain effect） | crash 后恢复；不写第二个 Python program counter |
| `list_skills` / `request_skill_selection` | Python Gateway | read | ACL、版本、候选数与确认语义与当前一致 |
| one-turn requested Skill handoff | Python host directive + governed child job | 按 frozen Skill execution class | exact published Version/ACL；首 model call 前执行；不被模型换 target |
| session `default_skill_id` | Python 每 turn snapshot | 按 frozen Skill execution class | 中途修改只影响下一 turn；requested target 优先 |
| `run_skill` | Python async governed child job | 由 frozen Skill execution class 映射，不能超过 parent grant | stable invocation -> one child run；crash 后只能查询原 run 身份/终态并悬置，不重复启动，也不得据 child row 补签 success Receipt；只有直接观测完整 child result 的执行者能写 success Receipt，其 `result` 必须持久完整 `grounded_fact_sets` + complete=true + canonical hash + child_run_id，供 finalizer 恢复 `document_grounded_answer` |
| `search_skill_kb` | Python Tool Runtime | read | 现有 evidence/citation audit 不降级 |
| Default Agent KB v2 terminal answer | Python `default_agent_kb_decision_v2` terminal projector + finalizer | read | `direct|partial|none|needs_clarification|conflict`、EvidenceTokens 与 terminal control 保持；不被 generic citation audit 二次改写 |
| current-turn files / inherited refs | Python host start -> governed sandbox `/input` | read | 当前显式与继承文件语义不丢失；ACL/size/hash重校验 |
| explicit `referenced_doc_ids` KB scope | Python host start | read | 只由当前 turn 显式引用收窄；继承文件不意外收窄全量 readable KB |
| `read_file/list_files` | Python-owned recoverable sandbox | read | run workspace 隔离、restart 重连 |
| `write_file/execute_command` | Python-owned recoverable sandbox async tools | draft_write | scope、timeout、Artifact validation、Receipt、replay policy 完整 |
| Artifact/live document + knowledge grounding UI | Python Artifact/domain service/finalizer；Node 持 ref | artifact_write | Artifact durable 后才投影；final `artifact_json` 兼容 Artifact + grounding；live preview 可丢弃并由最终结果恢复 |
| Web search/fetch | Python governed adapters | read | 维持 network/allowlist/审计约束 |
| managed external write | 首切继续排除 | external_write 不授予 | 不因 Pi 接入扩大权限 |
| Clinical task | `run_skill` 调用 governed Clinical LangGraph job | 按 Skill manifest，最高 external_write | evidence verifier/业务结果仍由 Python 判定 |

Completion verifier 只有在以下全部成立时才签发 success：所有 tool batches terminal、run-local required tasks closed、child job/Artifact refs 可解析、所有 committed effect 有 ToolReceipt、模型 attempt 有 audit、最终 assistant message 已 durable commit。Agent 自称“完成”不计完成。

#### 6.5.1 ToolSpec 执行/重放冻结

| Tool class | execution | timeout | replay |
|---|---|---|---|
| Node run-local task list | Node local immediate | 5s | `safe` by canonical register entry |
| `list_skills` / `request_skill_selection` | Python immediate | 30s | `safe`；预算与 invocation 原子化 |
| `read_file/list_files` | Python immediate | 30s | `safe`；固定 workspace generation/path hash |
| `write_file` | Python immediate | 30s | `safe`；path + content hash 幂等 |
| `search_skill_kb` | Python `async_job` | 120s | `safe`；原 invocation 只返回同一 Receipt |
| `web_search/web_fetch` | Python `async_job` | `min(120s, 现有 adapter deadline)` | `safe`；同 invocation 缓存原结果 |
| `execute_command` | Python `async_job` | `min(SANDBOX_TIMEOUT_SECONDS,1800s)` | `never`；unknown outcome -> `suspended_manual` |
| `run_skill` / requested Skill directive | Python `async_job` | `min(现有 general-run terminal/stale deadline,1800s)` | `safe` 仅指“查询 stable child run id”；若 child 已 terminal 但 success Receipt 缺失，只能转 `suspended_manual`，不得重启 child或据 child row 补签 Receipt |
| Artifact finalize/persist | Python `async_job` | 300s | `safe`；stable artifact request/ref |
| assistant finalizer / Completion | Python immediate | 30s | `safe`；request/hash 幂等，无 domain effect |

Python 是所有值的唯一 ToolSpec owner，Node 只执行并强制 absolute deadline。`safe` 不表示可盲目重做：先查 invocation/Receipt/child/artifact stable ref，只有确认尚未发生且该类允许时才执行；`never` 一旦发送且结果未知就人工悬置。

### 6.6 Node additive internal API

所有路由继续使用现有 Node service token，拒绝 browser/user token；request/response 进入 JSON Schema golden，正文不记日志。

1. `DELETE /internal/v1/sessions/{session_id}?request_id=<id>&expected_cursor_epoch=<n>`
   - 200：`{session_id,deleted:true,already_absent:boolean,request_id}`；相同 request 幂等。
   - 409：仍有 active/waiting Run；412：cursor/session generation 不匹配；404 只在 request 未见且 session 不存在时返回。
   - repository delete 必须在一个 Node DB transaction cascade 自身 schema；它不触碰 Python public tables。
   - Node schema 新增不被 session cascade 删除的 `session_deletion_requests(request_id PK,session_id,expected_cursor_epoch,result_json,deleted_at,retain_until)`。事务先锁 session/检查 active run，再写 tombstone 并删除 session；成功后重试由 tombstone 返回原 200，不因 session 已不在而 404。同 request id 不同 session/epoch 回 409。tombstone 保留 30 天并由明确 maintenance purge，不由 Chat delete cascade。
2. `GET /internal/v1/sessions/{session_id}/messages?after_seq=<n>&limit=<1..200>`
   - 返回 `{session_id,cursor_epoch,items,next_after_seq,has_more}`；item 是 `user|assistant|tool_call|tool_result` discriminated union，含 stable entry/ref id、seq、canonical content/hash 和 tool ids。
   - 只读 committed entries；register、lease、internal directive 不返回。
3. `GET /internal/v1/runs/{run_id}/live?after_live_seq=<n>`
   - `text/event-stream`，仅瞬态 model delta/tool progress/artifact preview；每 event 有 bounded live seq。
   - buffer 丢失或 Node restart 发送 `live.reset`，Python立即以 durable events/messages rebuild；live stream 永不作为恢复或 Completion 真相。
4. `GET /metrics`
   - Prometheus text exposition；仅 loopback + service token。Python backend 负责按现有监控路径 scrape/proxy，nginx 不公开 Node metrics。

错误体统一 `{error_code,request_id,retryable}`；不得返回 message content、Grant token、credential 或 raw provider error。

## 7. Phase 6 实施顺序

### Phase 6A — 生产基础与生命周期（不接产品流量）

**目的：** 先关闭 §13.4 和 reset/delete 的根因缺口，仍保持 `DEFAULT_AGENT_RUNTIME_FOR_NEW_SESSIONS=legacy`。

交付：

1. expand-first schema：§5.8、`chat_session_bulk_lifecycle_requests/agent_host_runs/agent_host_rounds/agent_host_evidence_tokens/domain_tool_jobs`，以及 additive async/finalizer contracts + §6.4.1 对现有 model/grant/completion/runtime identity contracts 的成套扩展；table declaration + inline migration 连跑两次无变化。
2. Node §6.6 additive internal API；Python host-start/round/finalizer 与 async tool status/cancel API 先以 contract/disabled service skeleton 落地。
3. 扩展现有 FastAPI `agent_runtime_reconciler`，让它单实例持有 turn dispatch、async tool lease re-enqueue、reset/delete；unknown effect fail closed。6A 在 isolated test DB 直接调用 service/Node internal API fixture，不开放 public Pi route，也能执行每个 lifecycle crash boundary。
4. production multi-stage Dockerfile：build context 固定 repo root以解析 `third_party/pi` file pins；锁定 Node 22.19.0、非 root、read-only root filesystem；最小 runtime 文件必须包含 `agent-runtime/dist`、production deps 与完整 `contracts/agent-runtime/v1` 运行时目录（含 `hash-preimages.json`）。所有新 schema 同步登记 `agent-runtime/src/contracts.ts`、`verify_python.py`、hash preimage/golden corpus；容器实际 env 只允许 §4.1 精确 key。
5. `docker-compose.prod.yml` 新 `agent-runtime` service 使用 `network_mode: "service:backend"`；不得同时声明 `ports/networks/hostname/links`，不进 nginx、不映射 8091；Node 使用独立 DB role/env/resource limits，backend 以外所有 Python service override runtime disabled。
6. 新增 idempotent `scripts/bootstrap-agent-runtime-db-role.sh`，以 postgres admin 从 §4.1 host-mounted DSN secret 解析密码且验证固定 username/database。首次 deploy 调 `--ensure-schema`，创建/收敛 role、显式 `GRANT CONNECT` 并建/授权 schema。restore 顺序必须精确为：`DROP DATABASE -> CREATE DATABASE -> bootstrap --role-only` （只创建/收敛 cluster role 和 database CONNECT，不预建 dump 将 CREATE 的 schema）`-> gunzip | psql replay -> bootstrap --verify`。verify 证明 database CONNECT、schema owner/version、Node role 可 DDL/DML agent schema、对所有 public 业务表无 SELECT/INSERT/UPDATE/DELETE，再启 Node；不依赖 PUBLIC 默认 CONNECT。backup manifest 只记 role policy hash，不备份 secret。deploy/fast-deploy/health/backup/restore/status/runbook 同步接线；backend 替换后必须 recreate Node，并验证 shared netns inode/两向 loopback health。
7. 延续已冻结的离线策略：三份 manifest-listed Pi tarball + exact lockfile 的 content-addressable npm cache；干净断网 `npm ci --ignore-scripts --offline`，保存 hash/SBOM/audit/scan 证据。
8. structured correlation IDs 与 metrics；不为此新增独立 tracing 服务。

**6A Gate：** 迁移、离线 image、容器非 root/精确 env allowlist/网络隔离、lifecycle crash matrix、role bootstrap + 新集群 restore、health/readiness、MiniMax 精确扫描全部通过；产品 selector 仍为 legacy。

### Phase 6B — 隐藏 Default Agent parity（仍不接产品路由）

**目的：** 在 internal E2E 中证明 `default_agent_v1` 能替代当前控制 loop，而不是只会跑 authoring。

交付：

1. `default_agent_v1` profile、exact model route assertion、ToolSpecs、host directives、pre-commit finalizer 和 Completion verifier。
2. 实现 §6.1 durable Python Host Policy Session；把现有 capability/evidence/sandbox/finalizer 执行器抽成 legacy loop 与 Pi Gateway 共用，不复制 ACL/evidence/business logic。
3. 实现 §6.2 async tool jobs：Node-local task tools；Python-owned KB/Skill/sandbox/artifact/web tools；Phase 4/5 immediate tools保持原 Receipt bytes/behavior。
4. capability parity fixtures：普通回答、requested/default Skill、files/sandbox、explicit KB scope、artifact + knowledge-grounding projection、terminal `run_skill` ToolReceipt `result.grounded_fact_sets -> document_grounded_answer` projection/Node+backend restart/reconnect rebuild（并含 missing/hash mismatch/complete=false 负向）、child terminal commit 后 Receipt 写入前 crash -> worker restart -> invocation `suspended_manual` 且 finalizer 不生成伪空 `document_grounded_answer`、skill 发现/歧义选择/精确 child run、child failure、web stub、cancel、restart/reconcile、generic citation rewrite before commit、`default_agent_kb_v2` terminal output 不被二次改写。
5. 负向测试：无 grant、越权、effect ceiling、重复 client turn、args hash conflict、unknown effect、unqualified route/model、禁用 provider/env、finalizer/Completion 缺证据。

**6B Gate：** parity matrix 全部通过，旧 `_handle_default_agent_turn` 未改路由，产品仍全走 legacy。

### Phase 6C — 产品 adapter 与受控 canary（默认仍 legacy）

**目的：** 接通现有 Chat UI/API。代码与交付配置默认仍为 legacy；显式 canary 同时设置 selector=`pi_v1` 和非空的具体用户 ID allowlist，禁止使用 `*`。

交付：

1. Session create 时一次性 assignment；现有 rows backfill legacy。
2. stable `client_message_id`、`chat_agent_turns` dispatch/reconcile、合成 `default_agent` 父行、final `artifact_json` 与 durable product projection。
3. Python 将 Node live observer 转成现有 AI SDK data-stream shape；断连后 durable message/event 重建。
4. cancel route 按 immutable runtime dispatch；Pi 失败不调用 legacy handler。
5. Pi session 的所有普通 turn 都由 Pi 处理，包括简单回答；关闭 per-turn preflight 分叉。
6. model 只在“无消息且无 active Pi binding”时可改；已有 Pi context 返回 409 并提示新建 session。完整 Clear Context 后可重新选择模型。
7. Pi full reset/delete/bulk-delete 的 `Idempotency-Key`、202 operation UI、失败恢复和 read-only projection；`frontend/src/lib/api.ts::clearChatSessions(idempotencyKey)` 改用完整 bulk response type，`ChatSessionSidebarNav` 按 `accepted_count` 提示并将 pending Pi 项隐藏/失败后恢复，E2E fixture 同步新 shape。
8. `runProgressByToolCall` Pi projection、heartbeat watchdog、stable cancel target；不创建 fake `general_runs` parent。
9. requested/default Skill、current/inherited files 与 explicit doc scope 贯通现有 Chat request/UI；Chat model catalog 完成鉴权/对象响应/全部 caller 同步迁移。

**6C Gate：** allowlist canary 的刷新、重连、重复发送、cancel、backend/Node restart、clear、delete、model lock、Artifact/Skill/KB 流程全部通过；非 allowlist 与全部既有 legacy session 行为不变。

### Phase 6D — 产品切换与旧 loop 退役（必须再次授权）

分成两个不可合并的 release gate：

1. **6D1 新 session 切换：** 将 selector 设为 `pi_v1` 且 allowlist 设为显式 `*`，旧 loop 保留在一个明确 rollback/soak 窗口内。开关回滚只影响之后新建 session；已有 Pi session 必须 drain/resume/cancel/suspend，绝不转 legacy。
2. **6D2 旧 loop 退役：** 因系统尚未正式部署，推荐把既有普通 legacy session 保留历史但标为 `legacy_readonly`，新 turn 引导创建 Pi session；等待 active legacy Default Agent run 为 0 后，删除 `_handle_default_agent_turn` 及其专属 glue。Pinned Skill、document-context、Clinical LangGraph、Python Tool governance 不属于删除范围。

6D2 后的 rollback 是部署上一版 image + 保留 expand-only schema，而不是让已存在 Pi session 跨 runtime 恢复。任何历史数据删除、drop column/table 都是独立 Later 授权。

## 8. 生产启动、readiness 与网络

为避免 backend/Node readiness 循环依赖，启动顺序冻结为：

1. PostgreSQL/Redis/Qdrant；
2. Python backend 完成 public schema migration，并提供 `127.0.0.1:8000` internal Gateway bootstrap health；
3. 共享 backend network namespace 的 Node 用专属 role 完成 `agent_runtime` migration，校验 loopback Python Gateway 与 exact route 后 ready；
4. Python agent-product readiness 只有在 Node ready 后为 true；
5. workers/frontend/nginx。

Backend 不在 compose 层反向 `depends_on` Node。若 selector 为 `pi_v1` 而 product readiness=false，只拒绝 eligible Pi Chat create；pinned/document/明确 legacy 创建不受影响。被拒绝的 eligible request 不建 legacy session 偷渡。

现有 feature flags 与 selector 的关系冻结：`FEATURE_DEFAULT_AGENT_CHAT=false` 表示禁止所有 Default Agent 新 turn（legacy 和 Pi 均 503 `default_agent_chat_disabled`），但历史仍可读；它会让 Pi product readiness=false，selector=`pi_v1` 时拒绝 eligible create。`FEATURE_DEFAULT_AGENT_PREFLIGHT` 只控制 legacy 的 per-turn preflight；Pi session 不读该 flag，因为 Pi 没有 per-turn legacy/Pi 分叉。关闭任一 flag 都不改写 session `runtime_kind`，Pi 失败也不转 legacy。

Node 与 backend 通过共享 network namespace 的 loopback互访；nginx/frontend/其他容器/外部网络不能直接访问 8091。统一使用当前代码 env 名 `AGENT_RUNTIME_NODE_URL`、`AGENT_RUNTIME_NODE_SERVICE_TOKEN`、`AGENT_RUNTIME_PYTHON_SERVICE_TOKEN`；Node 侧继续用 `AGENT_RUNTIME_SERVICE_TOKEN` 与 `AGENT_RUNTIME_PYTHON_GATEWAY_URL`。旧计划里的 `AGENT_RUNTIME_INTERNAL_URL` 不再作为实现名。service token、Grant token、正文和 secrets 不进日志。

Compose/deploy 操作顺序是 `backend healthy -> recreate agent-runtime -> Node health -> Python product readiness`，不允许用旧 Node 容器继续附着已被替换的 backend network namespace。`doctor/status/health` 比较 backend 与 Node 的 `/proc/<pid>/ns/net` inode，不相等即 NOT READY；restore 后同样必须重建 Node 并重做该校验。

## 9. 可观测性与容量 Gate

### 9.1 Metrics

Node `/metrics` 固定 Prometheus text exposition，由 loopback Python scraper携 service token读取并接入现有监控；不新增监控服务。至少暴露：

- active sessions/runs，terminal outcome，duration；
- model attempts/retries/audit failures；
- tool invocation/receipt/reconcile/duplicate/conflict；
- lease acquire/renew/lost/takeover；
- event lag、projection lag、reconnect；
- lifecycle reset/delete pending/failed age；
- Completion qualification failure code；
- process RSS、event-loop lag、PostgreSQL pool used/waiting。

日志统一带 `chat_session_id/runtime_session_id/run_id/attempt_id/invocation_id/logical_call_id/client_message_id/request_id`，只记 ID、状态、耗时和安全错误码。

### 9.2 Capacity

沿用并扩展原计划 Gate：

1. 20 个独立 Pi session 并发，含 model stub + read tool；
2. 5 个并发 governed write，effect 计数严格一次；
3. 10,000 durable events 的 cursor 读取、projection rebuild、断点重连；
4. 并发 cancel/reset/delete，lifecycle 无死锁和孤儿 active run；
5. `AGENT_RUNTIME_PG_POOL_MAX=10` 内完成，记录 p50/p95、pool wait、DB lock wait、Node RSS。

本机快照 `21/100` 不能当验收；必须在 production compose 的全部进程池同时存在时重测。任何连接耗尽、死锁、跨池上限、重复 effect 或未界定数据增长都阻断切换。

## 10. 验证矩阵

| Gate | 必须执行的证据 | 阻断条件 |
|---|---|---|
| Schema | 旧库快照升级、migration x2、constraint/index/FK、concurrent round/turn、delete tombstone、rollback 旧代码可运行 | 旧 Chat 被改写；第二次 migration 有变化 |
| Contract | Python/Node JSON Schema golden、两份 schema 清单/hash-preimages、§6.4.1 全 identity matrix、unknown/cross-pair/scope/kind 负向 | 两端 canonical bytes/hash 不一致；Default Agent identity 被 authoring const 拒绝；image 缺 runtime contract |
| Turn | 同 ID 同 body 重试、同 ID 异 body conflict、crash after commit/before prepare | 多用户消息、多 Run 或丢 turn |
| Tool | 每项 parity 正/负向、Receipt/args hash/replay、budget reserve 并发 | 绕过 Grant/ACL/evidence；重复 effect/child run；非直接观测者补签 `run_skill` success Receipt；伪造完整空 grounded facts；预算归零 |
| Completion | 未结 tool/child/artifact/audit/message 全部拒绝；generic/KB-v2 两 finalizer 分支 | 文本宣告即可 success；KB v2 被二次改写 |
| Recovery | Node/backend/worker/DB connection restart；lease takeover；backend recreate 后 Node recreate/shared-netns 验证 | 跨 session 读取；第二 program counter；附着 stale netns |
| Stream | live delta、断连、刷新、durable replay、cursor epoch rebuild | 只靠瞬态 delta 恢复 |
| Lifecycle | reset/delete 每一步 crash；unknown effect；bulk `Idempotency-Key` 重放/purge | orphan run/session；未知 effect 被删除；批删响应漂移 |
| UI/API | normal/KB-v2/Skill/sandbox/Artifact + `knowledge_grounding` + `document_grounded_answer`/cancel/clear/delete/model catalog+lock | 功能静默降级或 Pi->legacy fallback；丢任一 `artifact_json` 成员/父 progress 行；grounded fact 刷新后丢失 |
| Deploy | 离线 install/build、contract files、non-root、exact env、network、role bootstrap、新集群 restore、health、SBOM/hash/scan | 外网依赖、公开 Node、制品 hash 漂移、restore 因 role 失败 |
| Capacity | §9.2 全部场景与 metrics | error/deadlock/pool exhaustion/duplicate effect |

验证包至少包含 commit、image digest、Pi fork commit/tarball hashes、lock/cache manifest、SBOM、所有命令与 exit code、DB schema snapshot、runtime IDs、crash positions、Receipt/Completion refs、projection hash、capacity measurements 和未执行项。

### 10.1 必须创建的测试/验证入口

- `backend/tests/integration/test_agent_runtime_phase6_migration.py`：旧 schema -> expand migration x2、live-column preservation、session/completion identity CHECK、partial unique、FK/cascade/rollback。
- `backend/tests/integration/test_agent_runtime_phase6_pg.py`：host session/round concurrent idempotency、capability/orchestration state round-trip + concurrent budget reserve、async jobs/Receipt-first reconciliation、turn dispatch、lifecycle crash positions、effect-once。
- `backend/tests/unit/test_agent_runtime_phase6_host_policy.py`：round/directive/default/requested target/evidence、generic/KB-v2 finalizer。
- `backend/tests/unit/test_default_agent_model_governance.py`：suite/case drift、configuration fingerprint、profile->task mapping、model task/id cross-pair reject、Chat Grant scope、Default Agent completion dispatch、authoring/effect behavior unchanged。
- `backend/tests/unit/test_agent_runtime_phase6_chat_adapter.py`：runtime assignment、client id、synthetic parent/final artifact projection/progress/cancel/reset/delete/bulk idempotency/model catalog。
- `agent-runtime/src/test/agent-runtime-phase6-*.test.ts`：new internal APIs、三 runtime profile identity map、Default Agent gateway/grant/completion 正负向、session-delete tombstone retry/conflict/purge、async acceptance/status waiting-resume、live reset、finalizer-before-commit、restart/reconcile。`config.test.ts` 覆盖精确生产 env 和额外 key 拒绝。
- `frontend/src/components/chat/ChatView.pi-runtime.dom.test.tsx` 与 `frontend/src/lib/chat-pi-runtime.test.ts`：202 lifecycle/Idempotency-Key/bulk response、progress/Stop 父行、Artifact/knowledge grounding/document-grounded-answer 刷新重建、model catalog/lock、failure UI。
- `frontend/package.json` 新增 `test:chat-pi-runtime`，只调用已安装的 `tsx`，不得临时联网下载 runner。
- `frontend/tests/e2e/chat-pi-runtime.spec.ts`：allowlist canary 的 user-visible flow。
- `scripts/pi_agent_runtime_phase6_validation.py`：`--profile lifecycle|default-agent|chat-adapter|capacity`，只使用 isolated test DB/脱敏 fixture；不依赖 public product switch。
- `scripts/bootstrap-agent-runtime-db-role.sh`：idempotent role/schema bootstrap，只从 host secret 取密码，支持 deploy 与 restore preflight。
- `scripts/qualify_default_agent_model.py`：七个 frozen live model cases，只在显式 `--record-health` 时写 manual qualification。
- `scripts/validate_agent_runtime_offline_delivery.sh`：repo-root build context、offline npm cache、runtime contracts、image/non-root/exact env/read-only network、role bootstrap/fresh restore、backend recreate -> Node recreate、shared-netns inode/双向 loopback health、SBOM/hash/scan。

### 10.2 每个 Gate 的固定命令

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.integration.test_agent_runtime_phase6_migration \
  backend.tests.integration.test_agent_runtime_phase6_pg \
  backend.tests.unit.test_agent_runtime_phase6_host_policy \
  backend.tests.unit.test_default_agent_model_governance \
  backend.tests.unit.test_agent_runtime_phase6_chat_adapter -v

backend/.venv/bin/python contracts/agent-runtime/v1/verify_python.py

cd agent-runtime && npm run check

cd frontend && npm run test:chat-pi-runtime

docker compose -f docker-compose.prod.yml config

PYTHONPATH=backend backend/.venv/bin/python scripts/pi_agent_runtime_phase6_validation.py \
  --profile lifecycle
PYTHONPATH=backend backend/.venv/bin/python scripts/pi_agent_runtime_phase6_validation.py \
  --profile default-agent
PYTHONPATH=backend backend/.venv/bin/python scripts/pi_agent_runtime_phase6_validation.py \
  --profile chat-adapter

scripts/validate_agent_runtime_offline_delivery.sh
```

6C 允许在本地 full stack 上执行 `npm run test:e2e -- tests/e2e/chat-pi-runtime.spec.ts`，但 selector 默认 legacy；测试 setup 必须显式创建 canary user/config并在 teardown 恢复。容量 profile 只在 6A-C functional gates 全绿后运行。每条命令的 exit code 与对应 DB/event/receipt 事实分别记录，不能用 unit 通过冒充真实 service/browser/backup 通过。

## 11. Rollback 与停止条件

### 11.1 Rollback

- 6A/6B：关闭 `AGENT_RUNTIME_ENABLED`，无产品影响；保留 expand-only schema。
- 6C：默认 selector 保持 legacy；启用 canary 时用 `pi_v1 + 具体用户 allowlist`。回滚先把 selector 改回 legacy，再清理 allowlist；已有 Pi session 仍 drain/resume/cancel。
- 6D1：selector 改回 legacy 只作用于新 session；Node 继续运行直到已有 Pi session 安全终止。
- 6D2：上一版 image rollback；不 drop 新表，不让 Pi session 由 legacy loop 续跑。

### 11.2 立即停止

出现任一条件即停，不用补丁堆积推进：

1. 同一 Chat/Pi session 出现两个 active Agent controller。
2. 为实现接线需要 Node 直连业务表、模型凭证或绕过 Python verifier。
3. retry/crash 产生第二个 Tool effect/child run/用户 turn。
4. reset/delete 需要在 unknown effect 状态下丢弃事实。
5. capability parity 只能通过减少当前权限/证据/Artifact 校验来达成。
6. 需要 dual-write legacy 与 Pi loop 才能切换。
7. MiniMax provider/endpoint/env/model marker 进入 runtime source、lock、image 或交付制品。
8. 连续三项实现动作没有让当前 Gate 更接近通过。

## 12. Now / Later / Not needed

### Now（方案 READY 后已获 6A-6C 开发授权）

- Phase 6A production/lifecycle substrate。
- Phase 6B hidden `default_agent_v1` parity。
- Phase 6C adapter，但 selector 默认 legacy，仅显式 canary。

### Later（分别授权）

- Phase 6D1 全局新 session 切换。
- Phase 6D2 legacy history read-only 与旧 Default Agent loop 删除。
- Pi 局部 context fork（只有真实 `after_seq` 产品调用出现时）。
- 数据 drop/legacy table cleanup。
- 生产 HA、跨实例长期 soak、更高医院容量目标。
- 多 Agent、branch、多 lane、scheduled/background、automatic compaction。

### Not needed

- 把现有 403 个 legacy session 自动转换成 Pi。
- cross-runtime resume 或失败时 silent fallback。
- Pi Server/Protocol/JSONL/SQLite 作为产品层。
- Node arbitrary bash/filesystem/network 权限。
- TypeScript 重写 Clinical LangGraph、Evidence 或业务事务。
- 为三个私有 Pi 包增加 Verdaccio/常驻 npm registry。

## 13. 待确认的三个产品决策

本方案已经给出推荐值。6A-6C 可以在 selector 默认 legacy 的前提下按推荐值实现；它们真正改变用户可见生产行为前仍需 Phase 6D/canary activation 授权：

1. **Retention：** Pi Chat 内容随用户 clear/delete；Agent Runtime audit/receipt 至少 6 个月，Chat/general LLM audit维持 18 个月。
2. **Model change：** Pi session 有历史后禁止直接换模型；完整 Clear Context 后允许换，或新建 session。
3. **Legacy retirement：** 最终切换时现有 legacy Chat 历史保留只读，不迁移、不删除；新 turn 创建 Pi session，从而允许删除旧 Default Agent loop。

## 14. 本次停止点

用户已授权执行“Claude review -> Codex 修订/开发 -> Claude review”闭环。当前先把 Plan 修到 `VERDICT: READY`，随后 Codex 可实施 6A-6C 并保持 selector 默认 legacy。授权仍不包含 commit/push/PR/merge、真实 production deploy、canary activation、Phase 6D 产品切换、legacy read-only 化或旧代码删除。

## 15. 自检结论

Round 1 修订已解决主拓扑、async Tool 形态和 Host owner；Round 2 Claude 又以源码反证出 durable 预算不全、标准容器 env 启动失败两个 P0，以及 qualification、models API、bulk idempotency、KB v2、Artifact/progress projection、DB role restore 六个 P1。本文现已补齐：

- versioned canonical CapabilityDecisionState/OrchestrationState 与原子 budget reserve；
- 精确 container env allowlist 及 image 实地验证；
- task-specific Default Agent qualification 与同步升级的 authenticated model catalog；
- bulk Idempotency-Key/response tombstone；
- `default_agent_kb_v2` terminal finalizer 分支；
- 合成 Default Agent 父行与 Artifact/knowledge-grounding final projection；
- `agent_runtime_app` role bootstrap、fresh restore 顺序和 public-table 负权限验证；
- runtime contracts 入 image、tombstone purge owner、feature-flag 语义、async polling owner、worker timeout/capacity stop condition 和 compose 互斥字段。

Round 3 判定上述两个 P0、四个 P1 和全部原 P2 已闭，只剩 wire contract 仍写死 authoring identity 与 `artifact_json` 漏 `document_grounded_answer` 两个 P1。本文已新增 §6.4.1 完整 identity 扩展集，覆盖 model/grant/runtime/completion/schema/DB/Python/Node/golden/hash；并将 finalizer/projection 扩成 Artifact metadata + `knowledge_grounding` + `document_grounded_answer` 三成员，后者只从 durable terminal `run_skill` ToolReceipt 中的 `grounded_fact_sets` 重建。同时补齐 ToolRuntimeCounters、secret owner/mode、parent tool-result/progress event map、KB-v2 empty candidate、bulk frontend caller、live `artifact_ids_json` 和 restore 精确顺序。

Round 4 已将 §6.4.1 identity 判为 CLOSED，只指出 `document_grounded_answer` 的 durable 源不能是 child `general_runs`：当前系统并不在那里持久 `grounded_fact_sets`。本文已把唯一真相源改为 parent Run 的 immutable successful `run_skill` terminal ToolReceipt，新增 tool-specific result schema，强制完整数组（可空）/canonical hash/child run id，finalizer 只从 receipts 验证、解包、去重和重建，并补 restart/reconnect 与 missing/hash-mismatch 测试。

Round 5 判定 Receipt 读取侧已闭，但指出直接相关的写入侧 crash window：child terminal state 已提交、success Receipt 尚未提交时进程死亡，child durable row 无法恢复 `grounded_fact_sets`。本文已将 `grounded_fact_sets_complete` 改成 required boolean且只允许 true 进入 projection；success Receipt 只允许直接观测完整 child result 的执行者签发；re-entry 看到 terminal child + missing Receipt 时必须 `suspended_manual`，禁止据 child row 补签，并加入精确 crash-boundary fixture。另同步冻结 DB Receipt 枚举权威、跨 Receipt 先去重再单次投影及显式空数组 builder。

Round 6 已独立回源确认写入侧规则可实现且 P1 CLOSED：直接观测者存在，child durable row 确实不能重建 facts，`suspended_manual` 已是现有 Agent Runtime 状态，完整空数组与不可恢复数据的语义明确分离；未引入新 P0/P1。6A、6B、6C 均判为 READY。

**计划判定：CLAUDE `VERDICT: READY`，可进入已授权的 6A-6C 开发。** 这仍不等于产品切换 READY；selector 必须保持默认 `legacy`。
