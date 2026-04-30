# LLM 模型配置统一治理计划

日期：2026-04-30
**修订版本：v10（封板版：吸收最终 closure review，Phase 0 / Phase 1 可启动）**
状态：Approved for Phase 0 / Phase 1 implementation
目标：把散落在 5 处 env / 3 处代码硬编码 / 1 处 DB / 多处 Admin UI 的模型相关配置归一到「DB 唯一事实源 + Admin UI 操作入口」，未来变更只在 UI 一个地方做，不碰 env、不重启服务。

## 修订历史

- v1：初稿，被打回
- v2：scope 收窄到 chat/reasoning，Settings 不动，Phase 0 前置，加密前置
- v3：8 项决策细节落地（密钥 fail-closed、事务化 default、事案文案、shadow 5 项标准、回滚 runbook 等）
- v4：codex 二审 13 项修正
  1. 启动时序拆分：env+key 校验 pre-import，DB/seed/resolver smoke 在 init_db 后
  2. Scope/env 收敛对齐：Phase 1 只收 chat/reasoning 相关 env，**保留** `EMBEDDING_*` / `RERANKER_*` / `VLM_OCR_*`
  3. **模型身份重构**：引入 `model_alias`（全局唯一）；session / API 全部用 `model_id`；`model_name` 仅作 LLM API payload 字段
  4. Shadow 设计明确化：**仅做 resolver 配置对比**，不做真实双调用；退出标准重写
  5. R6 回滚禁止删 audit：仅停 feature flag + 停止写入，绝不 drop `llm_call_audit`
  6. Default 「恰好一个」防御：partial unique + 启动健康检查 + 事务后断言 + 管理 API 守卫 + 修复脚本
  7. 缓存 SLA 修正：version check 也 TTL 化（5s）；TTL 命中 ≤100µs，未命中 ≤5ms
  8. 调用点完整扫描规则：`settings.llm_*` ∪ `get_settings().llm_*` ∪ `client.settings.*` ∪ `resolve_task_model` 四类全覆盖
  9. `llm_call_audit` 加 `source_kind` / `source_id` / `user_id`，覆盖 chat / general task / admin test
  10. Audit 写失败语义按场景定义（clinical fail-closed / chat best-effort / admin ignore）
  11. 所有 seed 幂等：`ON CONFLICT DO NOTHING`
  12. Task routing seed 严格：缺 hardcoded model 时**阻塞 Phase 3 验收**，不允许悄悄漂移到 default
  13. Phase 0 / Phase 2 PR 边界明确：Phase 0 = schema + stub + 密钥；Phase 2 = registry + 调用点 + 写 API + UI
- v5：codex 三审阻塞项修正
  1. Stage 1 不再要求 LLM bootstrap env；DB 已有 registry 时生产可无 LLM env 重启
  2. default invariant 升级为 **active default**：model enabled 且 provider enabled 才算可用 default
  3. Shadow 仍不双调用，但必须按旧路径 effective config 对比，并增加 synthetic provider/model health gate
  4. PostgreSQL 迁移 SQL 改为可执行写法；禁止 `ADD CONSTRAINT IF NOT EXISTS`
  5. 临床 review/qc run 冻结 `config_version`，通过 `llm_config_snapshot` 保证 run 内一致
  6. Admin 写接口统一使用 global config ETag，避免 row version / global version 双 token 混乱
  7. Task routing seed 不再裸按 `model_name` 选模型，必须走 alias 或 bootstrap provider 显式映射
- v6：codex 四审阻塞项修正
  1. 启动失败验收拆分：Stage 1 密钥错误断言 exit 78；Stage 2 registry 空且无 bootstrap env 只断言非零退出 + 结构化错误码
  2. Shadow health 升级为 capability health suite：结构化输出、reasoning split、长上下文、MFE-1/M2.7 子集新路径回归
  3. clinical fail-closed 明确「audit 先成功，业务副作用才可落地」；audit 失败丢弃 LLM 响应并回滚节点侧写入
  4. frozen snapshot 改为 run-scoped preload，避免 review run 每次 LLM call 都读 DB
  5. 删除 row-level `config_version`，只保留 global config version + snapshot
  6. 老 chat session `model_name` fallback 改为确定性精确匹配
  7. Phase 0 readiness 改为 runtime-derived，不允许手工 flag 漂移
- v7：codex 五审 P1/P2 修正
  1. LLM 调用失败也必须写 audit error 行，audit 成功后再 re-raise
  2. task routing seed 改为全量预解析 + 单事务写入，禁止 partial INSERT
  3. shadow baseline 增加首次环境 fallback；true gate 拆成 pre-flight / post-flight
  4. capability health suite 增加预算与采样策略
  5. Phase 0 readiness 明确 startup latched + readiness 周期复检 + structured log schema
  6. Settings 不保存 key env var 字段，改为模块常量
  7. legacy fallback 改为 metric + UI 阈值提示
- v8：codex 六审 P1/P2 修正
  1. Phase 0 check 拆成 startup latched 与 runtime readiness 两个字段，写 API 只看 runtime
  2. post-flight gate 明确同时跑 MFE-1/M2.7 子集与 capability health suite
  3. 测试矩阵补 LLM 失败 + audit 失败双轴边界
  4. clinical run error_code 区分 `audit_and_llm_both_failed_no_audit_record`
  5. health budget cap 明确只影响采样范围外组合，不污染 100% 采样通过口径
  6. mock 临时 key 与 `settings_encryption_key_present` 语义拆开
  7. UI 状态矩阵补 ETag 412 并发冲突
- v9：codex 七审 closure P1/P2 修正
  1. mock / 临时 key 模式下 Admin 写接口允许但必须 warning，明确写入数据重启后不可用
  2. `llm_call_audit` 增加 `logical_call_id` / `retry_index`，串联 retry 的 1:N audit 行
  3. 集成测显式覆盖 LLM 失败 + audit 失败双失败路径
  4. `/api/v1/features` 删除固定 `phase0_check_source`，补 `key_mode` 枚举
  5. 412 并发冲突 UI 拆成 PATCH 与动作类处理
  6. capability health 的「最近变更」限定为 resolver 输出相关字段
  7. `_resolved_cache.maxsize=256` 作为 Phase 2 下限，禁止回退 64
- **v10（封板版）**：最终 closure P1 收敛
  1. retry 双失败 error_code 明确按最终 attempt audit 结果判定，前序 audit 行只作 trace
  2. 非 clinical / 无 retry 调用点的 `logical_call_id` 默认生成规则补齐
  3. capability health daily budget 单位明确为 logical call / case，retry attempt 不消耗 gate cap
  4. §13.2 audit 行数断言改为「成功写入 audit 的 attempt 数」，避免与双失败用例冲突
  5. P2 仅记录：mock 临时 key active default degraded、`AuditedLLMResult` 字段契约

---

## 1. 现状（事实，已核验）

### 1.1 散落点

| 层 | 位置 | 性质 |
|---|---|---|
| 配置 schema | `backend/app/core/config.py:Settings` 类 | 单点 schema |
| Env 加载 | `config.py:299-300` 先 load root `.env`，再 load `backend/.env`；`name in os.environ` 即跳过（`config.py:222`） | **root 胜**（已核验） |
| Env 来源 | 仓库根 `.env` / `backend/.env` / `docker-compose.yml:82` / `docker-compose.prod.yml:20,328` / `*.env.example` | 5 处 |
| 代码硬编码 | `app/llm/model_router.py:6-15` `_DEFAULT_TASK_MODELS`（9 task）<br/>`config.py:304/375/471` 兜底默认值<br/>`scripts/phase1_model_gateway_check.py:18-21` | 3 处 |
| DB override | `system_settings.default_llm_model` | 已存在 |
| Admin UI | `(admin)/admin-settings/page.tsx` | 已能切默认模型 |
| Admin API | `GET/PUT /api/v1/settings/llm-model` | 已存在 |
| Chat 下拉 | `/api/v1/chat/models` | 已读 `chat_available_models` |

### 1.2 调用点（v7 机器清单）

四类 `rg` 扫描规则（详见 §19 附录 C）：

| 扫描类别 | 命中数 | 说明 |
|---|---|---|
| `settings\.(llm_\|embedding_\|chat_available\|reranker_\|vlm_)` | 以脚本输出为准 | v3 已识别 |
| `get_settings\(\)\.(llm_\|chat_available\|embedding_)` | 以脚本输出为准 | **v4 新增覆盖** |
| `\.settings\.(llm_\|chat_available\|embedding_)` | 以脚本输出为准 | **v4 新增覆盖**（client.settings.* 等） |
| `resolve_task_model\|_DEFAULT_TASK_MODELS\|default_task_model_map` | 以脚本输出为准 | **v4 新增覆盖** |

v7 复核基线：combined `rg` 当前命中 **143 行 / 18 文件**，另有 **4 个历史风险候选文件**。实现 PR 必须重新生成机器清单，不允许继续使用人工估算。具体清单见 §19。

### 1.3 既有可复用基建

- `Settings` dataclass 是单点 schema
- `system_settings.default_llm_model` + `system_settings_service.get_effective_llm_model` 已实现 DB override
- Admin UI 已有「模型选择 + 切换」组件
- `/api/v1/chat/models` 已存在
- 优先级链路 `session > DB > env > 代码兜底` 已贯通

---

## 2. 设计原则（v7 扩展）

| 原则 | 含义 |
|---|---|
| **env = bootstrap-only** | 仅 DB 为空时用于首次 seed / 灾难恢复；DB 已有 registry 后生产启动不得要求 LLM env |
| **Settings 不动** | 不在 Settings 加 lazy DB property；允许新增静态 env 字段（如 feature flag / encryption key） |
| **Resolver 独立** | 新增 `ProviderResolver` service，运行时调用解析；Settings 仅作 fallback |
| **Audit-first** | per-attempt provider snapshot 与 `logical_call_id` 串联能力同 Phase 2 落地 |
| **Encrypt-first** | 加密 + 启动校验 + 回滚 runbook 在写接口开放前完成 |
| **Scope-narrow** | v1 只做 `openai_compatible` chat / reasoning；其他 plan |
| **Behavior-preserving** | task routing 迁移按现有硬编码 seed，不悄悄改默认 |
| **SLA-explicit** | 缓存 SLA 写「跨进程最多 30s 生效」，**禁止** 写「立即生效」 |
| **Default-invariant** | 始终**恰好** 1 个 active default chat 模型（model enabled + provider enabled），DB + 启动 + 事务 + API 四层防护 |
| **Identity-by-id** *(v4)* | session / API / chat history 全部存 `model_id`；`model_name` 仅作 LLM payload 字段；`model_alias` 全局唯一 |
| **Audit-never-drop** *(v4)* | 任何回滚不允许删 `llm_call_audit`，可只读冻结 |
| **Idempotent-seed** *(v4)* | 所有 seed SQL 必须 `ON CONFLICT DO NOTHING` 或等价 |
| **Run-config-freeze** *(v6)* | 临床 review/qc run 开始时冻结 `config_version` 并 preload run context；run 内所有 LLM call 使用同一 snapshot |

---

## 3. 痛点回顾

| 编号 | 痛点 | 处理 |
|---|---|---|
| A | 可用模型 list 是 env 硬定义 | Phase 2 |
| B | 多 .env 优先级混乱（root 胜，已核验） | Phase 1 |
| C | API base / API key 全局共享，多 provider 切不了 | Phase 2 |
| D | Embedding / Reranker / VLM 没 UI | **不做**，独立 plan |
| E | Task 级路由是硬编码 dict | Phase 3 |
| F | Audit 不记录 provider 出处 | Phase 2 |
| **G** *(v4)* | **多 provider 下 model_name 不唯一** | §5 模型身份策略 |
| **H** *(v4)* | **Audit 无法关联 chat / general task 业务对象** | §8.8 + §17 audit 写失败矩阵 |

---

## 4. Phase 拆分（含 PR 边界）

```
Phase 0 — Foundation（独立 PR；不依赖 Phase 1/2）
   │  - 加密 runbook + 单测
   │  - audit schema（仅 CREATE TABLE，无业务接入）
   │  - ProviderResolver 接口契约（stub 即可）
   │  - 启动校验（拆分时序：5.4）
   │  - 回滚 runbook（含演练）
   │  - 验收：Foundation 硬门槛独立通过；写 API 仍 503
   ↓
Phase 1 — env 收敛（独立 PR；与 Phase 0 并行）
   │  - 仅收 chat/reasoning env，保留 embedding/rerank/VLM env
   │
   ↓
Phase 2 — Registry + Resolver + Call site 迁移 + per-attempt Audit + UI
   │  - 必须 Phase 0 Foundation 验收通过
   │  - shadow 模式至少 7 天 + 7 项退出标准
   │  - 切 true 才算完
   │
   ↓
Phase 3 — Task 级路由 UI（依赖 Phase 2）
   │
   ↓
Phase X — Embedding / VLM / Reranker（各自独立 plan）
```

**PR 边界（v4 关键澄清）**：

| Phase | 落地 PR 内容 | 不在本 PR | 验收能否独立 |
|---|---|---|---|
| Phase 0 | schema 创建 + 密钥代码 + resolver stub + runbook | 业务接入 / seed / 写 API 实现 | ✓ 独立 |
| Phase 1 | .env 文件清理 + 启动校验 + 文档 | 任何 LLM 调用代码改动 | ✓ 独立 |
| Phase 2 | bootstrap seed + 调用点迁移 + 写 API + UI + shadow | Phase 3 task UI | ✓ 独立（含 shadow 灰度） |
| Phase 3 | task_routing 表 + UI + model_router 改造 | embedding/VLM | ✓ 独立 |

**Phase 2 必须包含**（v4 修正：v3 把 audit schema 同时挂 Phase 0 又挂 Phase 2，矛盾）：

- bootstrap seed（5.3）
- registry 写 API
- `llm_config_snapshot` 写入与 clinical run config freeze
- 调用点接入 ProviderResolver
- per-attempt audit 写入（接入到 Phase 0 已建好的 `llm_call_audit` 表）
- shadow 模式实现
- Admin UI（providers / models / shadow diff）

---

## 5. 模型身份策略（v4 新增 P0）

### 5.1 问题

v3 假设 `model_name` 全局唯一，但：

- schema `UNIQUE (provider_id, model_name)` 只保证同 provider 内唯一
- 多 provider 共存时同名模型会出现（chocwell 的 `gpt-4.1` vs OpenAI 官方的 `gpt-4.1`）
- `chat_sessions.model_name` 现在是裸字符串，多 provider 后无法定位 endpoint
- `resolve_by_model_name(model_name)` 在多 provider 下不确定行为

### 5.2 决策

**三层身份**：

| 字段 | 类型 | 用途 | 唯一性 |
|---|---|---|---|
| `model_id` | uuid hex | 内部主键，session / API / audit 引用 | 全局唯一 |
| `model_alias` | varchar | 用户友好别名，下拉显示 + URL slug | **全局唯一**（DB UNIQUE） |
| `model_name` | varchar | LLM API payload 里 `"model": "..."` 字段 | 同 provider 内唯一 |
| `display_name` | varchar | UI 展示名 | 不强制唯一（详见 §23 UI 状态） |

举例：

```
{
  model_id: "f7a8b...",         // 内部主键
  model_alias: "chocwell-gpt-4.1",  // 全局唯一，给 admin / API 用
  model_name: "gpt-4.1",         // 发给 LLM endpoint 的字段
  display_name: "GPT-4.1（Chocwell 代理）",  // UI 显示
  provider_id: "...",
}
```

### 5.3 schema 调整（影响 §8.1）

```sql
ALTER TABLE llm_model_registry ADD COLUMN IF NOT EXISTS model_alias VARCHAR;
-- 先按 provider/model_name 回填唯一 alias；冲突自动加 -2 / -3
-- 回填完成并验证无 NULL / 无重复后：
ALTER TABLE llm_model_registry ALTER COLUMN model_alias SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_llm_model_alias ON llm_model_registry(model_alias);

-- bootstrap 时 model_alias 默认 = model_name；如同名冲突自动加 -2 / -3 后缀
```

### 5.4 现有 chat_sessions / API 的迁移

`chat_sessions.model_name` 现状：裸字符串。

**迁移策略（向后兼容）**：

1. `chat_sessions` 表加新列 `model_id VARCHAR`，nullable；v1 不加 FK，避免老 session / archived model 阻塞历史读取
2. `model_name` 列保留（兼容老 session）
3. 新建 chat session 时同时写 `model_id` + `model_name`
4. 读取时优先查 `model_id`，找不到再按下方 deterministic legacy fallback 处理
5. 6 个月后回填 + 切硬约束（不在本 plan）

**legacy `model_name` fallback 必须确定性**：

1. 对老行 `model_name` 做 `strip()`，不做大小写折叠，不做模糊匹配
2. 找当前 active default model 的 provider
3. 在该 provider 下精确匹配 `llm_model_registry.model_name == legacy_model_name`，且 model/provider 均 enabled
4. 命中 1 行则使用该 `model_id`
5. 未命中则退回当前 active default model_id，并记录 metric `legacy_model_fallback_to_default_total{session_age_bucket,legacy_model_name}`；日志只打 debug，避免告警噪声

禁止使用「模糊匹配」「按 sort_order 取第一个」等隐式策略。

迁移观测：Admin UI 展示最近 7 天 legacy fallback 比例；连续 30 天为 0 才允许推进 6 个月后的硬约束切换。

**API 调整**：

- `GET /api/v1/chat/models` 返回结构新增 `model_id` / `model_alias` 字段（`model_name` 保留）
- POST chat session 接受 `model_id` 优先，`model_name` 仅向后兼容

### 5.5 resolver 接口签名调整

```python
class ProviderResolver:
    def resolve_for_capability(
        self, capability: str, *, task_name: str | None = None
    ) -> ResolvedProvider: ...

    def resolve_by_model_id(self, model_id: str) -> ResolvedProvider: ...   # 新

    def resolve_by_model_alias(self, model_alias: str) -> ResolvedProvider: ...  # 新

    def resolve_by_model_name_legacy(
        self, model_name: str, *, active_default_provider_only: bool = True
    ) -> ResolvedProvider:
        """向后兼容：仅供老 chat_sessions；精确匹配 active default provider 下的 model_name，未命中退 active default"""
```

`resolve_by_model_name_legacy` 是过渡期 API，新代码禁止使用，老 chat session 读取专用。

`model_alias` 格式：`^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$`，UI/API/seed 三处共用同一 validator；seed 冲突时自动建议 `-2` / `-3` 后缀，Admin 手工输入冲突时返回 `model_alias_already_exists`。

---

## 6. Phase 0 — Foundation（2 天，独立 PR）

### 6.1 启动时序拆分（v7 修正 bootstrap env 与退出码/log 边界）

v3 错误：「`startup_checks` 在 `app = FastAPI(...)` 之前调用」。
现实：`main.py:112` 的 `init_pool / init_db` 在 startup hook 里，所以 import 阶段还没有 DB。

**v7 拆分**：

```python
# app/main.py（伪代码）

# === Stage 1：纯 import 阶段，可访问 env，禁访问 DB ===
from app.core.config import get_settings
from app.startup.preflight import preflight_check_env_and_keys

settings = get_settings()
preflight_check_env_and_keys(settings)   # 失败 → sys.exit(78)

app = FastAPI(...)

# === Stage 2：startup hook，DB 已 init ===
@app.on_event("startup")
async def startup():
    init_pool(settings)
    init_db()                              # CREATE TABLE IF NOT EXISTS（含 Phase 0 表）
    bootstrap_llm_registry()               # 仅 Phase 2 接入后非空；Phase 0 期间 no-op
    init_provider_resolver()               # Phase 2 接入后；Phase 0 期间用 stub
    run_post_init_health_checks()          # active default exactly-one 检查、resolver smoke
```

**Stage 1 校验**（仅依赖 env，pre-import）：

- `SETTINGS_ENCRYPTION_KEY` 存在 / 长度正确 / 自检 round-trip
- **不检查** `LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL_NAME` 是否存在；Stage 1 禁访问 DB，不能判断 registry 是否已 seed
- root .env 与 backend/.env 同名 LLM 项 overlap warning

**Stage 2 校验**（DB 可用后）：

- `llm_provider` / `llm_model_registry` / `llm_call_audit` / `llm_config_version` 表存在
- 如果 DB registry 非空：**不得要求** LLM bootstrap env；直接跑 active default exactly-one 断言（§20）
- 如果 DB registry 为空：才要求 `LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL_NAME` 可用于 bootstrap seed
- 如果 Phase 2 已接入：bootstrap_llm_registry 完成 + active default exactly-one 断言（§20）
- `MODEL_REGISTRY_ENABLED=true` 时 resolver smoke：`resolve_for_capability("chat")` 不抛 `ProviderNotConfigured`，失败阻止 readiness / 启动失败
- `MODEL_REGISTRY_ENABLED=shadow` 时 resolver smoke 失败记录 degraded，不影响老路径，但必须阻塞升 true

### 6.2 密钥管理 runbook（v3 §5.1 全文 + v4 修正）

**算法**：AES-256-GCM（依赖 `cryptography>=42.0`）

**主密钥 env**：`SETTINGS_ENCRYPTION_KEY`

- 格式：base64 编码 32 字节
- 验证：`validate_encryption_key(env_value) -> bytes`，长度不符抛 `EncryptionKeyMalformed`

**启动校验**（在 Stage 1 完成）：

| 场景 | 行为 |
|---|---|
| 生产模式（`LLM_MOCK_MODE=false`） | 必须设置 + 解码 32B + round-trip 自检。失败 → `sys.exit(78)` |
| Mock / dev 模式（`LLM_MOCK_MODE=true`） | 进程内随机 32B 临时 key；启动 banner 大字警告：「TEMP KEY ACTIVE — cannot decrypt any persisted ciphertext from previous runs」 |
| 单测模式（`PYTEST_CURRENT_TEST` 存在） | 同 mock |

**临时 key 不可解历史密文**：

- 临时 key 启动后所有解密先查 `kid`，非 `temp:{pid}:{epoch}` 的密文 → `EncryptionKeyMismatch`
- DB 读到非 `temp:` kid 行 → resolver 返回 `ProviderTemporaryKeyCannotDecrypt`
- Admin UI 标记「需要持久化加密密钥才能查看 / 调用此 provider」

**DB 字段格式**：`{kid}:{iv_b64}:{ciphertext_b64}`

- `kid`：常驻 v1/v2/...；临时 `temp:{pid}:{startup_epoch}`
- `iv` 12 字节随机

**轮换 runbook**：见 `docs/runbooks/encryption-key-rotation.md`，5 步流程。

### 6.3 Audit Schema（v4 加 source 关联字段）

```sql
-- per-attempt snapshot：每个外部 provider HTTP attempt 一行
CREATE TABLE IF NOT EXISTS llm_call_audit (
  audit_call_id           VARCHAR PRIMARY KEY,
  logical_call_id         VARCHAR NOT NULL,                 -- 一次 graph node / client 逻辑调用；retry 多行共享
  retry_index             INTEGER NOT NULL DEFAULT 0 CHECK (retry_index >= 0),

  -- v4 新增：业务对象关联
  source_kind             VARCHAR NOT NULL CHECK (source_kind IN (
    'review_run','qc_run','chat_session','general_run','admin_test','sandbox','unknown'
  )),
  source_id               VARCHAR NOT NULL,                 -- 对应业务 id；无天然 id 时写 synthetic:<uuid>
  user_id                 VARCHAR,                          -- 触发用户（admin / chat user）

  -- 仍保留兼容 v3 字段（review/qc 用）
  run_id                  VARCHAR,                          -- review_runs.run_id（无 FK，避免历史 run 删除）
  qc_run_id               VARCHAR,

  task_name               VARCHAR NOT NULL,
  capability              VARCHAR NOT NULL CHECK (capability IN ('chat','reasoning')),

  -- per-attempt provider snapshot（不加 FK，避免删 provider 时丢审计）
  provider_id             VARCHAR NOT NULL,
  provider_name           VARCHAR NOT NULL,
  api_base_fingerprint    VARCHAR NOT NULL,                 -- sha256(api_base) 前 16 hex（默认）
  api_base_raw            VARCHAR,                          -- sanitize 后 URL（去 query/userinfo），仅 admin 角色查询时返回
  model_id                VARCHAR NOT NULL,
  model_alias             VARCHAR NOT NULL,                 -- v4 新增
  model_name              VARCHAR NOT NULL,

  -- 配置版本溯源
  config_version          BIGINT NOT NULL,
  task_routing_version    BIGINT,

  -- 调用现场
  request_hash            VARCHAR,
  status_code             INTEGER,
  elapsed_ms              INTEGER,
  prompt_tokens           INTEGER,
  completion_tokens       INTEGER,
  error_kind              VARCHAR,
  error_text              TEXT,                             -- 不含 api_key

  created_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_llm_call_audit_source ON llm_call_audit(source_kind, source_id, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_call_audit_user ON llm_call_audit(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_call_audit_run ON llm_call_audit(run_id, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_call_audit_task_created ON llm_call_audit(task_name, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_call_audit_provider ON llm_call_audit(provider_id, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_call_audit_config_version ON llm_call_audit(config_version);
CREATE INDEX IF NOT EXISTS idx_llm_call_audit_logical ON llm_call_audit(logical_call_id, retry_index);
```

**P0 必含字段**（写入校验，缺失抛错）：`logical_call_id`, `retry_index`, `source_kind`, `source_id`, `task_name`, `capability`, `provider_id`, `model_id`, `model_name`, `config_version`, `api_base_fingerprint`。

**retry audit 粒度规则（v9）**：

- `audit_call_id` = 一次物理 provider HTTP attempt。
- `logical_call_id` = 一次业务逻辑 LLM 调用（例如一个 graph node 的一次 `call_structured`），必须在 retry loop 之前生成；同一逻辑调用内的所有 attempt 共享该值。
- `retry_index` 从 0 递增；若 attempt 1 失败、attempt 2 成功，则 audit 表有两行，最终有效行为取同一 `logical_call_id` 下最大 `retry_index` 行。
- `AuditedLLMResult` 必须携带 `logical_call_id` 和最终成功 attempt 的 `audit_call_id`；finding/report trace 优先引用这两个 id。
- 若全部 attempt 失败，则最大 `retry_index` 行是最终失败原因；LLM 失败 + audit 写失败时按 §17 的双失败 error_code 处理。
- 非 clinical / 无 retry loop 调用点：允许由 `record_llm_call` 内部默认生成新的 `logical_call_id`，并写 `retry_index=0`。
- 任何包装了 retry 的 client（无论 `source_kind` 是 review/chat/general/admin/sandbox/capability health）必须在 retry loop 之前显式生成 `logical_call_id`，并在所有 attempt 间复用。
- `AuditedLLMResult` 字段契约：`audit_call_id`, `logical_call_id`, `retry_index`, `source_kind`, `source_id`, `model_id`, `model_alias`, `model_name`, `config_version`, `raw_response` / `parsed_output`。Phase 2 可调整类型细节，但不得删这些审计追踪字段。

**审计表增长策略（v7）**：

- v1 不做硬分区，避免 Phase 0 schema 复杂化；但必须保留 `created_at` 前缀索引和 `config_version` 索引。
- retention 按 `source_kind` 分流：`review_run` / `qc_run` clinical audit 永留；`chat_session` / `general_run` 默认 18 个月，超期归档到冷存储；`admin_test` / `sandbox` 默认 6 个月。
- 当 `llm_call_audit` 超过 5M 行或月增量超过 1M 行时，必须开独立迁移把表转为 `created_at` 月度分区；该迁移不得与 registry 主体 PR 混做。
- 条件 retention / 分区改造走独立 PR；Phase 2 只交付索引和增长监控。

**audit_runs 表**：

```sql
ALTER TABLE audit_runs ADD COLUMN IF NOT EXISTS config_version BIGINT;
```

仅 review_run 级 snapshot；精确每次调用查 `llm_call_audit`。

**config snapshot 表（v5 新增，保证临床 run 内一致）**：

```sql
CREATE TABLE IF NOT EXISTS llm_config_snapshot (
  config_version BIGINT PRIMARY KEY,
  snapshot_json  JSONB NOT NULL,
  snapshot_hash  VARCHAR NOT NULL,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_llm_config_snapshot_created ON llm_config_snapshot(created_at);
```

- `snapshot_json` 包含 provider / model / task_routing 的解析必要字段，含 `api_key_cipher` / `api_key_kid`，**不含 api_key 明文**。
- 每个写事务先锁 `llm_config_version`，更新配置，递增 version，再在同一事务写入对应 `llm_config_snapshot`。
- clinical `review_run` / `qc_run` 开始时读取当前 version 写入 `audit_runs.config_version`；run 内 resolver 只用该 version 的 snapshot。

**clinical LLM 调用副作用顺序（v6 P0）**：

1. clinical callsite 只能通过 `call_llm_with_audit_guard(...)` 访问外部 LLM。
2. wrapper 收到 LLM 响应后，先写 `llm_call_audit`；audit 写成功前，响应不得返回给 graph node。
3. graph node 只有拿到 `AuditedLLMResult` 后才能解析响应、修改 GraphState、写 finding/report。
4. 若 audit 写失败：丢弃该次 LLM 响应，抛 `AuditWriteFailed`，节点侧 DB 事务回滚，run 标记 blocked；禁止把未审计响应落到 GraphState、finding、report 或 cache。
5. 外部 token 扣费无法回滚，重跑可能重复扣费；这是 fail-closed 的显式代价，run error 中写 `llm_response_discarded_due_audit_failure`。

### 6.4 ProviderResolver 接口契约（v4 §5.5）

```python
@dataclass(frozen=True)
class ResolvedProvider:
    provider_id: str
    provider_name: str
    api_base: str
    api_base_fingerprint: str
    api_key: str                          # 解密明文，禁止落 log/GraphState
    model_id: str
    model_alias: str                       # v4 新增
    model_name: str
    config_version: int
    capability: str
    task_name: str | None

class ProviderResolutionError(Exception): ...
class ProviderNotConfigured(ProviderResolutionError): ...
class ProviderDisabled(ProviderResolutionError): ...
class ProviderNotFound(ProviderResolutionError): ...
class ProviderTemporaryKeyCannotDecrypt(ProviderResolutionError): ...
class ProviderResolverNotInitialized(ProviderResolutionError): ...   # Phase 0 期间

@dataclass(frozen=True)
class RunResolverContext:
    config_version: int
    snapshot_hash: str
    routes: dict[tuple[str, str | None], dict]   # (capability, task_name) -> provider/model snapshot

class ProviderResolver:
    def current_config_version(self) -> int: ...
    def preload_run_context(self, config_version: int) -> RunResolverContext: ...
    def resolve_for_capability(self, capability, *, task_name=None, run_context=None) -> ResolvedProvider: ...
    def resolve_by_model_id(self, model_id) -> ResolvedProvider: ...
    def resolve_by_model_alias(self, model_alias) -> ResolvedProvider: ...
    def resolve_by_model_name_legacy(self, model_name, *, prefer_default_provider=True) -> ResolvedProvider: ...
    def invalidate_local(self) -> None: ...
```

Phase 0 期间：所有方法返回 `ProviderResolverNotInitialized`，调用点感知不到（Phase 2 接入前 callsite 还走老路径）。

### 6.5 回滚 runbook（v4 修正 R6）

| 场景 | 触发条件 | 回滚步骤 |
|---|---|---|
| **R1：feature flag 紧急关闭** | shadow 期间发现新旧不一致 / 错误率超阈值 | `MODEL_REGISTRY_ENABLED=false` → 重启 backend → 所有调用走老路径，**不写新 audit**，老路径保留原有 audit 行为 |
| **R2：单个 provider 出问题** | provider 探活失败 / 业务报错 | 若该 provider 承载 default，先选择 `fallback_default_model_id`；Admin UI → status=disabled → 30s 内所有非 frozen 路由跳过 |
| **R3：default 切换出错** | 新默认模型无法响应 | UI promote-default 切回旧模型（事务化保证至少 1 个 enabled default） |
| **R4：加密密钥误丢** | env key 被清 | 启动 fail-closed → 备份恢复 → 重启；如无备份且 v1 已删 → 走 R5 |
| **R5：DB 全丢** | 灾难场景 | bootstrap env 三项 → 启动 → seed 自动重建 |
| **R6：Phase 2 整体回退**（**v4 修正**） | 灰度后发现根本性问题 | **保留 `llm_call_audit` 数据，只读冻结**：<br/>1. `MODEL_REGISTRY_ENABLED=false`<br/>2. resolver 主动停止写新 audit 行<br/>3. `llm_provider` / `llm_model_registry` 表保留但不再被读（feature flag false 已生效）<br/>4. **绝不 DROP `llm_call_audit`**（含已写入的灰度期审计）<br/>5. 必要时把 audit 表标 `read_only=true`（PG 视图 / 应用层）<br/>6. 系统行为回到 Phase 2 接入前（老路径），但灰度期审计证据完整保留 |

**演练要求**：Phase 0 验收前必须在 dev 跑 R1 / R2 / R3，归档日志。

### 6.6 Phase 0 验收（独立 PR）

**Foundation 硬门槛**：

- [ ] `cryptography>=42.0` + `cachetools>=5.3` 已加 `pyproject.toml` + 锁版本（v4 §21 附录 F）
- [ ] `SETTINGS_ENCRYPTION_KEY` 缺失/错长度时生产模式 `sys.exit(78)`
- [ ] mock 临时 key 启动成功；读旧 kid 密文报 `EncryptionKeyMismatch`
- [ ] 加解密 round-trip + kid 轮换单测通过
- [ ] `llm_call_audit` 表已建（含 `source_kind` / `source_id` / `user_id` / `model_alias` 列）
- [ ] `audit_runs.config_version` 列已加（NULLABLE）
- [ ] `llm_provider` / `llm_model_registry` / `llm_config_version` / `llm_config_snapshot` 表已建（含 `model_alias` 列 + 所有 v6 约束）
- [ ] `ProviderResolver` `current_config_version` / `preload_run_context` / 4 个 `resolve_*` 方法签名固定，stub 抛 `ProviderResolverNotInitialized`
- [ ] `preflight_check_env_and_keys`（Stage 1）+ `run_post_init_health_checks`（Stage 2）拆分集成到 `main.py`
- [ ] `docs/runbooks/encryption-key-rotation.md` 完整
- [ ] `docs/runbooks/llm-model-governance-rollback.md` 含 R1-R6 + R6 不删 audit 强调
- [ ] R1 / R2 / R3 在 dev 演练通过，截图 / 日志归档

Phase 0 不通过：Phase 2 写 API 默认 503 `service_unavailable_phase0_incomplete`。

---

## 7. Phase 1 — env 收敛（0.5 天，独立 PR，与 Phase 0 并行）

### 7.1 收敛规则（v4 修正 P0-2）

**仅收 chat / reasoning 相关 env**，**保留** embedding / reranker / VLM 相关 env：

**仓库根 `.env`（删除）**：

- `LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL_NAME` / `LLM_TASK_MODEL_OVERRIDES_JSON` / `CHAT_AVAILABLE_MODELS` / `LLM_TEMPERATURE` / `LLM_TOP_P` / `LLM_MAX_TOKENS` / `LLM_TIMEOUT_SECONDS` / `LLM_RETRY_*` / `LLM_REASONING_SPLIT` / `LLM_ENABLE_THINKING` / `LLM_MOCK_MODE` / `LLM_ENABLED`

**仓库根 `.env`（保留）**：

- `EMBEDDING_*`（Phase X 前仍由 env 管理）
- `RERANKER_*`（同上）
- `VLM_OCR_*`（同上）
- 基础设施变量（`PG_DSN` / `REDIS_URL` / `QDRANT_URL` / `STORAGE_ROOT` / `ADMIN_TOKEN` / `MCP_HMAC_SECRET` / `SETTINGS_ENCRYPTION_KEY`）

**`backend/.env`（保留）**：作为 bootstrap 唯一来源
**`backend/.env.example`**：

- 保留 `LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL_NAME`（bootstrap 示例，注释明确）
- 删除 `CHAT_AVAILABLE_MODELS`（DB 提供）
- 保留 `EMBEDDING_*` / `RERANKER_*` / `VLM_OCR_*` 注明「v1 仍由 env 管理，待 Phase X 迁 DB」

**`.env.example`（仓库根）**：

- 删除所有 LLM 相关项
- 保留 embedding / reranker / VLM 项（待 Phase X）
- 加注释「LLM 配置走 admin UI，本文件不再表达运行期 LLM 入口」

**`docker-compose.yml:82`**：删除 `CHAT_AVAILABLE_MODELS` 整行
**`docker-compose.prod.yml:20,328`**：默认 `kimi-k2.5` 删掉，未注入则 `${LLM_MODEL_NAME:?LLM_MODEL_NAME required}` fail-closed

### 7.2 启动校验（修正方向）

```python
def _check_env_priority_overlap(settings):
    """
    现实：root .env 胜（已核验）
    告警：root .env 的 LLM 项会**覆盖** backend/.env 同名项
    v4 范围：仅检查 LLM 相关，embedding/reranker/VLM 保留 env，不告警
    """
    LLM_PREFIXES = ("LLM_", "CHAT_AVAILABLE")  # v4：embedding/reranker/VLM 不在告警范围
    root_keys = _read_keys_only(repo_root / ".env", prefixes=LLM_PREFIXES)
    backend_keys = _read_keys_only(repo_root / "backend" / ".env", prefixes=LLM_PREFIXES)
    overlap = root_keys & backend_keys
    if overlap:
        logger.warning(
            "root .env contains LLM-related keys that override backend/.env: %s — "
            "move them to backend/.env or rely on DB registry (Phase 2+)",
            sorted(overlap),
        )
```

### 7.3 文档同步

- 更新 `00_READ_FIRST_FOR_CODER_CLAUDE.md`：「LLM 模型配置走 admin UI；embedding/reranker/VLM 仍由 env 管理（Phase X 待迁）」
- 更新 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`：audit 章节注明 `llm_call_audit` 表 + `config_version` + `source_kind`
- 更新 `backend/.env.example` / `.env.example` 注释

### 7.4 Phase 1 验收

- root `.env` grep `LLM_\|CHAT_AVAILABLE` 无输出
- root `.env` grep `EMBEDDING_\|RERANKER_\|VLM_OCR_` **保留**（embedding/reranker/VLM 服务仍可用）
- `docker-compose.yml` `CHAT_AVAILABLE_MODELS` 已删
- `docker-compose.prod.yml` `LLM_MODEL_NAME` 默认 fallback 已删
- 启动 warning 文案方向正确
- 真实跑一次 review run（含 embedding 召回 + VLM OCR）→ 全流程不退化

---

## 8. Phase 2 — Registry + Resolver + Audit + UI（8-10 天 + 14 天灰度）

### 8.1 Schema（v6 含 model_alias + snapshot + 幂等 seed）

```sql
CREATE TABLE IF NOT EXISTS llm_provider (
  provider_id      VARCHAR PRIMARY KEY,
  name             VARCHAR NOT NULL UNIQUE,
  display_name     VARCHAR NOT NULL,
  provider_type    VARCHAR NOT NULL CHECK (provider_type = 'openai_compatible'),  -- v1 强制
  api_base         VARCHAR NOT NULL,
  api_key_cipher   TEXT NOT NULL,
  api_key_kid      VARCHAR NOT NULL,
  status           VARCHAR NOT NULL DEFAULT 'enabled' CHECK (status IN ('enabled','disabled','archived')),
  is_bootstrap     BOOLEAN NOT NULL DEFAULT FALSE,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by       VARCHAR,
  archived_at      TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS llm_model_registry (
  model_id         VARCHAR PRIMARY KEY,
  provider_id      VARCHAR NOT NULL REFERENCES llm_provider(provider_id) ON DELETE RESTRICT,
  model_alias      VARCHAR NOT NULL UNIQUE
                    CHECK (model_alias ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$'), -- 全局唯一
  model_name       VARCHAR NOT NULL,                          -- LLM payload 字段，同 provider 内唯一
  display_name     VARCHAR NOT NULL,
  capabilities     JSONB NOT NULL DEFAULT '["chat","reasoning"]',
  status           VARCHAR NOT NULL DEFAULT 'enabled' CHECK (status IN ('enabled','disabled','archived')),
  is_default_chat  BOOLEAN NOT NULL DEFAULT FALSE,
  is_bootstrap     BOOLEAN NOT NULL DEFAULT FALSE,
  sort_order       INTEGER NOT NULL DEFAULT 0,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by       VARCHAR,
  archived_at      TIMESTAMPTZ,
  UNIQUE (provider_id, model_name)
);

-- 全局唯一 model-level default：partial unique（保证 ≤1）
-- active default（provider enabled + model enabled）无法用跨表 partial index 表达，见 §20 应用层/事务层断言
CREATE UNIQUE INDEX IF NOT EXISTS uq_llm_model_default_chat
  ON llm_model_registry((true))
  WHERE is_default_chat = true AND status = 'enabled';

-- disabled / archived 不能 default
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'ck_default_must_be_enabled'
  ) THEN
    ALTER TABLE llm_model_registry
      ADD CONSTRAINT ck_default_must_be_enabled
      CHECK (NOT is_default_chat OR status = 'enabled');
  END IF;
END $$;

-- v1 capabilities 仅允许 chat / reasoning
DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint WHERE conname = 'ck_capabilities_v1'
  ) THEN
    ALTER TABLE llm_model_registry
      ADD CONSTRAINT ck_capabilities_v1
      CHECK (
        capabilities <@ '["chat","reasoning"]'::jsonb
        AND jsonb_array_length(capabilities) > 0
      );
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_llm_model_registry_status_default
  ON llm_model_registry(status, is_default_chat);

-- 全局配置版本号
CREATE TABLE IF NOT EXISTS llm_config_version (
  pk BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (pk),
  version BIGINT NOT NULL DEFAULT 1,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO llm_config_version (pk, version)
VALUES (TRUE, 1)
ON CONFLICT (pk) DO NOTHING;                         -- v4 修正 P1-6

CREATE TABLE IF NOT EXISTS llm_config_snapshot (
  config_version BIGINT PRIMARY KEY,
  snapshot_json  JSONB NOT NULL,
  snapshot_hash  VARCHAR NOT NULL,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- chat_sessions 加 model_id
ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS model_id VARCHAR;
-- 故意不加 FK，向后兼容老 session 行
```

### 8.2 状态机（含 default 切换事务化）

| 当前状态 | 允许转换 |
|---|---|
| `enabled` | → `disabled`（保留配置）<br/>→ `archived`（仅 is_bootstrap=false） |
| `disabled` | → `enabled`<br/>→ `archived`（仅 is_bootstrap=false） |
| `archived` | 终态 |

**全局约束**：

- `is_bootstrap=true` 不允许 archive
- `is_default_chat=true` 不允许直接 disable / archive
- 必须先把 default 转给另一个 enabled 模型
- `provider.status != 'enabled'` 时，其下任何模型都不能作为 active default；disable/archive provider 必须先传 `fallback_default_model_id`，或确认该 provider 下没有 default 模型

**事务化切换 default**：

```sql
BEGIN;
SELECT 1
FROM llm_model_registry m
JOIN llm_provider p ON p.provider_id = m.provider_id
WHERE m.model_id = $1 AND m.status = 'enabled' AND p.status = 'enabled'
FOR UPDATE;
UPDATE llm_model_registry SET is_default_chat = false WHERE is_default_chat = true;
UPDATE llm_model_registry SET is_default_chat = true WHERE model_id = $1;
UPDATE llm_config_version SET version = version + 1, updated_at = now();
-- 写 llm_config_snapshot(new_version, snapshot_json, snapshot_hash)
SELECT count(*)
FROM llm_model_registry m
JOIN llm_provider p ON p.provider_id = m.provider_id
WHERE m.is_default_chat = true AND m.status = 'enabled' AND p.status = 'enabled';
-- 必须 == 1，否则触发回滚 + 告警
COMMIT;
```

API 层：`POST /admin/llm/models/{id}/disable` 该模型为 default 时，必须带 `?fallback_default_model_id=xxx`，否则 400。
API 层：`POST /admin/llm/providers/{id}/disable|archive` 若 provider 下存在 default 模型，也必须带 `?fallback_default_model_id=xxx`，否则 400。

### 8.3 Bootstrap（幂等 + at-least-one 防御）

```python
class BootstrapConfigurationError(RuntimeError): ...

def _seed_llm_registry_from_env(conn):
    # 必须在现有 startup/schema advisory lock 内执行，避免多 worker 并发 seed。
    cnt = fetch_one(conn, "SELECT count(*) AS c FROM llm_provider")
    if cnt["c"] > 0:
        # 已有 DB registry：不得要求 LLM env；只跑 active default exactly-one 修复/断言。
        _ensure_at_least_one_default(conn)
        _ensure_snapshot_exists_for_current_version(conn)
        return
    s = get_settings()
    if not s.llm_api_base or not s.llm_api_key:
        raise BootstrapConfigurationError(
            code="llm_bootstrap_env_missing",
            message=(
                "Cannot bootstrap llm_provider: both DB empty and env LLM_API_BASE/LLM_API_KEY "
                "unset. Set bootstrap env or seed DB before starting."
            ),
        )
    provider_id = uuid.uuid4().hex
    encrypted = encrypt_provider_key(s.llm_api_key)
    execute(conn, """
        INSERT INTO llm_provider
        (provider_id, name, display_name, provider_type, api_base, api_key_cipher,
         api_key_kid, is_bootstrap)
        VALUES (%s, 'bootstrap-default', 'Bootstrap Default', 'openai_compatible',
                %s, %s, %s, TRUE)
        ON CONFLICT (name) DO NOTHING
    """, (provider_id, s.llm_api_base, encrypted.cipher, encrypted.kid))
    provider = fetch_one(conn, """
        SELECT provider_id FROM llm_provider
        WHERE name = 'bootstrap-default'
        FOR UPDATE
    """)
    provider_id = provider["provider_id"]

    available = [m.strip() for m in s.chat_available_models.split(",") if m.strip()]
    default_model_name = s.llm_model_name
    if default_model_name not in available:
        available.append(default_model_name)              # v4 P1-7：缺失 default 时强制补，不漂移

    default_seen = False
    for idx, name in enumerate(available):
        is_default = (name == default_model_name) and not default_seen
        if is_default:
            default_seen = True
        alias = _ensure_unique_alias(conn, name)          # 同名冲突自动加 -2/-3
        execute(conn, """
            INSERT INTO llm_model_registry
            (model_id, provider_id, model_alias, model_name, display_name, capabilities,
             is_default_chat, is_bootstrap, sort_order)
            VALUES (%s, %s, %s, %s, %s, '["chat","reasoning"]', %s, TRUE, %s)
            ON CONFLICT (model_alias) DO NOTHING
        """, (uuid.uuid4().hex, provider_id, alias, name, name, is_default, idx))
    _ensure_at_least_one_default(conn)
    _write_config_snapshot(conn, version=1)
```

`_ensure_at_least_one_default`：实际语义是 `_ensure_exactly_one_active_default`，见 §20；保留短名仅为伪代码可读性。

### 8.4 ProviderResolver 实现（v9 修正 frozen snapshot 性能与 cache 容量）

```python
class ProviderResolver:
    def __init__(self, conn_factory, keyring):
        # v4 修正：version cache 也 TTL 化
        self._version_cache_ttl = 5    # 秒
        self._resolved_cache_ttl = 30  # 秒（跨进程 SLA）
        self._version_cache: tuple[int, float] | None = None    # (version, fetched_at)
        self._resolved_cache: TTLCache = TTLCache(maxsize=256, ttl=self._resolved_cache_ttl)
        self._lock = threading.RLock()

    def _get_config_version_cached(self) -> int:
        now = time.monotonic()
        if self._version_cache and now - self._version_cache[1] < self._version_cache_ttl:
            return self._version_cache[0]
        v = self._read_config_version_from_db()    # 真实 DB 查
        self._version_cache = (v, now)
        return v

    def preload_run_context(self, config_version: int) -> RunResolverContext:
        # review/qc run start 调一次：读 snapshot JSON、校验 hash、构建 immutable route dict
        snapshot = self._read_snapshot_from_db(config_version)   # ≤10ms p95，一次性
        return self._build_run_context(snapshot)

    def resolve_for_capability(self, capability, *, task_name=None, run_context=None) -> ResolvedProvider:
        with self._lock:
            current = run_context.config_version if run_context else self._get_config_version_cached()
            if self._resolved_cached_version != current:
                self._resolved_cache.clear()
                self._resolved_cached_version = current
            key = (current, capability, task_name)
            if key in self._resolved_cache:
                return self._resolved_cache[key]               # ≤100µs（纯内存）
            if run_context is not None:
                row = run_context.routes.get((capability, task_name)) or run_context.routes.get((capability, None))
            else:
                row = self._query_db(capability, task_name)    # ≤5ms p95
            if not row:
                if run_context is not None:
                    raise ProviderNotConfigured(f"No provider in config snapshot {run_context.config_version}")
                row = self._fallback_settings(capability, task_name)
            resolved = self._build(row, current)
            self._resolved_cache[key] = resolved
            return resolved

    def invalidate_local(self) -> None:
        """同进程写后调用，立即清缓存（version + resolved）"""
        with self._lock:
            self._version_cache = None
            self._resolved_cache.clear()
```

**性能 SLA 修正**：

| 路径 | 耗时 |
|---|---|
| Resolved cache 命中 + version cache 命中 | **≤100µs** |
| Resolved cache 命中 + version cache miss | ≤5ms（DB 一次 SELECT version） |
| Resolved cache miss | ≤5ms p95（DB 一次 JOIN + 解密） |
| Run context preload | ≤10ms p95（run start 一次 snapshot JSON 读取 + 解密/构建） |
| Frozen run resolve | **≤100µs**（run 内纯内存 dict；禁止每次 LLM call 读 snapshot DB） |

`RunResolverContext` 只在 worker 进程内存中存在，不进 GraphState / DB / log；如需缓存解密后的 api_key，只能放在 context 私有字段并由 `__repr__` masking。

`_resolved_cache.maxsize=256` 是 Phase 2 下限，禁止回退 64；Phase 2 PR 需要记录 7 天内实际 `(config_version, capability, task_name)` cardinality，若 p95 超过 180 则扩大到 512。

**跨进程 SLA**：写后对非 frozen 调用最多 **30s** 生效；version TTL 只决定何时清本地 cache，不得写成 5s+30s 叠加。clinical frozen run 不追随新配置，直到 run 结束。

### 8.5 Admin API（v6 含 global ETag + TLS）

```
GET    /api/v1/admin/llm/providers
POST   /api/v1/admin/llm/providers
PATCH  /api/v1/admin/llm/providers/{id}
POST   /api/v1/admin/llm/providers/{id}/disable?fallback_default_model_id=xxx
POST   /api/v1/admin/llm/providers/{id}/enable
POST   /api/v1/admin/llm/providers/{id}/archive?fallback_default_model_id=xxx
POST   /api/v1/admin/llm/providers/{id}/test

GET    /api/v1/admin/llm/models
POST   /api/v1/admin/llm/models
PATCH  /api/v1/admin/llm/models/{id}
POST   /api/v1/admin/llm/models/{id}/disable?fallback_default_model_id=xxx
POST   /api/v1/admin/llm/models/{id}/enable
POST   /api/v1/admin/llm/models/{id}/archive?fallback_default_model_id=xxx
POST   /api/v1/admin/llm/models/{id}/promote-default
```

**统一 request/response schema**：见附录 §23 Admin UI 状态矩阵；实际 API schema 必须在 Phase 2 PR 中以 Pydantic model 固化。

**TLS-only**：所有包含 `api_key` 或 provider 写操作的 Admin API 仅允许 HTTPS。生产环境若 `X-Forwarded-Proto` / request scheme 不是 `https`，返回 `426 Upgrade Required`，并且不记录 request body。

**临时 key 写入语义（v9）**：

- mock / dev 临时 key 模式下 Admin 写接口仍允许，用于本地验证 UI 流程；`api_key` 会按当前进程临时 `kid` 正常加密落库。
- 所有 provider/model 写响应必须带 `X-Warning: temporary-key-data-volatile-after-restart`，JSON body 也必须包含 `warnings: ["temporary-key-data-volatile-after-restart"]`。
- UI 必须在临时 key 黄条中提示「本次新增或修改的 provider 密钥重启后失效」；重启后这些临时 `kid` 密文按 `ProviderTemporaryKeyCannotDecrypt` 处理。
- 生产模式（`LLM_MOCK_MODE=false`）禁止临时 key；缺持久化 `SETTINGS_ENCRYPTION_KEY` 在 Stage 1 直接 `sys.exit(78)`。

**统一错误码**：

| HTTP | code | 说明 |
|---|---|---|
| 400 | `must_specify_fallback_default` | disable/archive default 时未带 fallback |
| 400 | `model_alias_already_exists` | alias 重复 |
| 400 | `model_alias_invalid_format` | alias 格式不合法 |
| 403 | `bootstrap_cannot_be_archived` | bootstrap 标记不可 archive |
| 409 | `referenced_by_task_routing` | model 被 task_routing 引用 |
| 412 | `etag_mismatch` | If-Match global config_version 不符 |
| 426 | `https_required` | 生产环境 Admin 写接口未走 TLS |
| 422 | `provider_type_not_supported` | 非 openai_compatible |
| 503 | `service_unavailable_phase0_incomplete` | Phase 0 Foundation 验收未通过 |
| 503 | `provider_temporary_key_cannot_decrypt` | 临时 key 无法解历史密文 |

**ETag 来源（v6 统一）**：每个写接口必带 `If-Match: <llm_config_version.version>`，只使用全局 config version 作为并发 token。response 只返回 `global_config_version`；不再维护 provider/model/task_routing 的 row-level `config_version`，避免 stale 字段误导实现。

**写事务固定顺序**：

1. `SELECT version FROM llm_config_version WHERE pk=true FOR UPDATE`
2. 校验 `If-Match == version`，否则 412
3. 执行 provider/model/task_routing 变更
4. active default exactly-one 断言
5. `version += 1`
6. 写入 `llm_config_snapshot(version, snapshot_json, snapshot_hash)`
7. commit 后 `invalidate_local()`

### 8.6 现有 endpoint 兼容（含 model_id 透出）

| endpoint | v4 实现 | 返回结构 |
|---|---|---|
| `GET /api/v1/chat/models` | 读 registry；新增 `model_id` / `model_alias` 字段；保留 `id`/`name`/`default` | 兼容 + 扩展 |
| `GET /api/v1/settings/llm-model` | 同上 | 兼容 |
| `PUT /api/v1/settings/llm-model` | 内部走 `promote-default`；接受 `model_id` 优先，`model_name` 兼容 | 兼容 |

### 8.7 调用点迁移（v7 机器清单）

按 §1.2 四类 `rg` 扫描完整覆盖。详见 §19。

### 8.8 Audit 集成 + 写失败矩阵（v4 §17）

每次 LLM 调用 finally 写 `llm_call_audit`。**source_kind / source_id 必填**；没有天然业务 id 的调用必须先生成 `synthetic:<uuid>`，禁止空字符串。

clinical review/qc 额外规则（v5）：

- run 创建时调用 `current_config_version()`，写入 `audit_runs.config_version`
- run start 调用 `preload_run_context(audit_runs.config_version)`；GraphState 只持有 version，不持有 api_key/material
- 所有 review/qc LLM call 调用 `resolve_for_capability(..., run_context=run_resolver_context)`
- `llm_call_audit.config_version` 必须等于 run 冻结 version；不等即 fail-closed
- 管理员中途切 default 不影响已启动 run；新配置只影响后续 run / chat / general task
- clinical call wrapper 必须遵守 §6.3 的副作用顺序：audit 成功后才返回 LLM 响应给 graph node

写失败语义按场景区分：

| 场景 | 调用上下文 | audit 写失败行为 |
|---|---|---|
| 临床 review_run / qc_run | clinical fail-closed | **抛错**，标记 run blocked，整个 run 失败 |
| chat_session | best-effort | log + Sentry，不影响用户对话 |
| general_run | best-effort | log + Sentry |
| admin_test / sandbox | ignore | log warning |

详见 §17。

### 8.9 Shadow 设计（v8 修正有效性与运行成本）

**v7 决策：shadow 仍不做生产业务双调用，但不只比较 settings。**

理由：

- 真实双调用 = 双倍成本 + 双倍 LLM endpoint 压力 + 副作用未对齐（chat 写 history、review 落 finding）
- 业务无法接受双倍 token 消耗
- shadow 流量内验证「resolver 选择的配置」是否等于老路径 effective config
- shadow 流量外必须跑 capability health suite，验证解密、鉴权、结构化输出、reasoning split、长上下文与 MFE-1/M2.7 子集

**Shadow 模式**：

```python
if MODEL_REGISTRY_ENABLED == "shadow":
    # 老路径正常调用
    old_effective = resolve_old_effective_llm_config(
        source_kind=source_kind,
        source_id=source_id,
        task_name=task_name,
        session_model_id=session_model_id,
        explicit_model_name=explicit_model_name,
        settings=settings,
    )
    old_response = call_old_path(...)

    # 新路径仅 resolve，不发请求
    try:
        resolved = provider_resolver.resolve_for_capability(
            capability,
            task_name=task_name,
        )
        new_model_name = resolved.model_name
        new_api_base = resolved.api_base
        new_model_id = resolved.model_id
        new_path_error = None
    except Exception as exc:
        new_model_name = None
        new_api_base = None
        new_model_id = None
        new_path_error = type(exc).__name__

    # 对比并落 llm_shadow_diff
    record_shadow_diff(
        task_name=task_name,
        capability=capability,
        old_model=old_effective.model_name,
        old_api_base=old_effective.api_base,
        old_source=old_effective.source,       # session / DB / task / env / code
        new_model_id=new_model_id,
        new_model=new_model_name,
        new_api_base=new_api_base,
        match=(
            old_effective.model_name == new_model_name
            and old_effective.api_base == new_api_base
        ),
        new_path_error=new_path_error,
    )
    # **不写 llm_call_audit**（feature flag != true）

    return old_response
```

**Shadow 退出标准（v8 重新定义，7 项必须全过）**：

| 指标 | 阈值 | 测量 |
|---|---|---|
| **effective 配置一致率** | ≥ 99.9% | `llm_shadow_diff.match=true` 占比；old side 必须来自 `resolve_old_effective_llm_config` |
| **resolver 错误率** | ≤ 0.1% | `llm_shadow_diff.new_path_error IS NOT NULL` 占比 |
| **shadow 覆盖率** | ≥ 99% | shadow 期间老路径调用次数 vs `llm_shadow_diff` 行数 |
| **老路径 LLM 成功率** | shadow 期间不下降 | 与 shadow 启动前 7 天对比（**不**反映新路径，仅证明 shadow 副作用为零） |
| **capability health suite** | 100% 采样组合通过 | 每日真实调用新 registry 路径：1 个 hello、1 个 sentinel Pydantic 结构化输出、1 个 `<think>` reasoning split case、1 个 ≥4k token 长上下文 completion |
| **MFE-1/M2.7 子集新路径回归** | 分数 ≥ shadow 前 baseline，且无结构化解析失败 | shadow 期间每日离线跑 1 次独立 fixture，不写生产 finding/report，不影响用户流量 |
| **回滚演练通过** | R1 / R2 / R3 在该环境再演练 | runbook 归档证据 |

**v3/v4/v5 错误已修正**：仅 resolve 或 hello 模式不能证明新路径真实可用于 review，所以 v6 将「配置一致」「能力健康」「离线评测回归」拆成三个门槛；任一失败都不能升 true。

**baseline 与成本规则（v9）**：

- 老路径 LLM 成功率 baseline：staging/prod 必须使用 shadow 启动前 7 天；dev 首次环境如无 7 天负载，可退化为 shadow 前 24h 或最近一次稳定 fixture run，退化原因必须归档。
- capability health 采样：每个 `(provider, capability)` 至少跑 active default model；另加最近 7 天被新增 / 设为 default / 发生 resolver 输出相关修改的 model。不得对所有历史 enabled model 无上限全扫。
- 「resolver 输出相关修改」只包括会影响实际 LLM 调用的字段：provider `api_base` / `api_key_kid` / `status`，model `model_name` / `provider_id` / `capabilities` / `status` / default 标记，task routing 绑定；不包括 `display_name` / `sort_order` / `updated_by` / 备注等展示或审计字段。
- daily budget cap：默认每天最多 40 次 health 调用；超过 cap 时优先 default / 最近变更 / clinical task 相关模型，cap 外组合标记 `health_skipped_budget_cap`。
- daily budget cap 单位 = logical call / case（一次 hello、一次 Pydantic、一次 reasoning split、一次长上下文各算 1 次）；retry attempt 不重复消耗 gate cap。physical attempt 数只用于 `llm_call_audit` 行数、token/cost 审计和 provider 稳定性分析。
- 退出标准的「100%」只统计当日采样范围内组合；cap 外组合不计入分母。若某组合属于 default / 最近变更 / clinical task 相关模型但仍被 cap 跳过，则该日 health suite 不合格，不能升 true。
- 频率：dev/staging shadow 每日一次；prod true 后改为每日一次轻量 hello + 每周一次完整 suite，除非 7 天内有 provider/model 变更。

`llm_shadow_diff` 表：

```sql
CREATE TABLE IF NOT EXISTS llm_shadow_diff (
  diff_id          VARCHAR PRIMARY KEY,
  source_kind      VARCHAR,
  source_id        VARCHAR,
  task_name        VARCHAR NOT NULL,
  capability       VARCHAR NOT NULL,
  old_model        VARCHAR,
  old_source       VARCHAR,
  new_model        VARCHAR,
  new_model_id     VARCHAR,
  old_api_base     VARCHAR,
  new_api_base     VARCHAR,
  match            BOOLEAN NOT NULL,
  new_path_error   VARCHAR,
  config_version   BIGINT,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_llm_shadow_diff_match ON llm_shadow_diff(match, created_at);
CREATE INDEX IF NOT EXISTS idx_llm_shadow_diff_source ON llm_shadow_diff(source_kind, source_id);
```

### 8.10 Feature flag

`MODEL_REGISTRY_ENABLED`（v7 加进 Settings schema，**详见 §22**）：

| 值 | 行为 |
|---|---|
| `false`（默认） | 全走老路径，不写 audit / shadow_diff |
| `shadow` | 生产流量老路径 + resolve-only 对比 + 写 `llm_shadow_diff`；离线 capability health / MFE 子集走新路径；生产流量不写 `llm_call_audit` |
| `true` | resolver 主路径 + 写 `llm_call_audit` |

`/api/v1/features` endpoint 暴露当前值（仅 admin 可见）。

灰度顺序：dev shadow 7d → dev true → staging shadow 7d → staging true → prod。

### 8.11 Phase 2 验收

回归用例：

- 现有 chat / review / skill 试跑功能不退化（shadow 跑同 fixture，断言 trace 一致）
- pre-flight：切 `true` 前必须在隔离/离线 fixture 上跑 registry 新路径 `MFE-1` / M2.7 regression gate，并跑完整 capability health suite；两者都通过才允许切 true
- post-flight：切 `true` 后 24h 内必须再跑一次 registry 新路径 `MFE-1` / M2.7 regression gate，并跑完整 capability health suite；任一失败触发 R1（`MODEL_REGISTRY_ENABLED=false` 回滚）
- 切换 default → **跨进程最多 30s** 所有 worker 节点切换
- 删除 model（archive）→ **跨进程最多 30s** 从 chat 下拉消失
- `is_bootstrap=true` 不允许 archive
- 删除 / disable default 必须带 `fallback_default_model_id`
- `llm_call_audit` 每次 LLM 调用一行；source_kind / source_id 必填且非空
- clinical review/qc：`audit_runs.config_version` 在 run start 冻结，run 内所有 `llm_call_audit.config_version` 必须等于该 frozen version
- 管理员在 review run 中途切 default → 当前 run 不漂移，新 run 使用新 config_version
- API key 在 DB 是密文，UI 显示打码
- `SETTINGS_ENCRYPTION_KEY` 缺失 → fail-closed
- 临时 key 模式读旧 kid 密文报错
- 并发改 default 触发 412
- shadow 7 项退出标准全部归档，含 capability health suite + MFE-1/M2.7 子集新路径证据
- audit 写失败语义按 §17 定义生效（clinical fail-closed 等）
- chat session 创建后 `chat_sessions.model_id` 已写入

新功能用例：

- Admin UI 新增 provider + model + 设默认 → 不重启 → chat 下拉 30s 内看到
- API key 轮换流程跑通（runbook R4）
- `provider/{id}/test` capability health suite 调通（hello + structured output + reasoning split + ≥4k context）
- 切换 default 中途强 kill backend → 重启后 active default exactly-one 断言通过

---

## 9. Phase 3 — Task 级路由 UI（2-3 天）

### 9.1 Schema

```sql
CREATE TABLE IF NOT EXISTS llm_task_routing (
  task_name        VARCHAR PRIMARY KEY,
  model_id         VARCHAR REFERENCES llm_model_registry(model_id) ON DELETE RESTRICT,
  description      VARCHAR,
  is_bootstrap     BOOLEAN NOT NULL DEFAULT FALSE,
  updated_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by       VARCHAR
);
```

### 9.2 Bootstrap（v6 严格化：alias / bootstrap provider 显式映射）

```python
def _resolve_legacy_to_model_id(conn, legacy_model_name: str) -> tuple[str | None, str | None]:
    """legacy hardcode → alias preferred → bootstrap provider's exact model_name fallback."""
    row = fetch_one(conn, """
        SELECT m.model_id
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.model_alias = %s
          AND m.status = 'enabled'
          AND p.status = 'enabled'
    """, (legacy_model_name,))
    if row:
        return row["model_id"], None

    rows = fetch_all(conn, """
        SELECT m.model_id
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE p.is_bootstrap = TRUE
          AND m.model_name = %s
          AND m.status = 'enabled'
          AND p.status = 'enabled'
    """, (legacy_model_name,))
    if len(rows) == 1:
        return rows[0]["model_id"], None
    if len(rows) > 1:
        return None, "ambiguous"
    return None, "missing"

def _seed_task_routing_from_code(conn):
    from app.llm.model_router import _DEFAULT_TASK_MODELS
    expected = len(_DEFAULT_TASK_MODELS)
    existing = fetch_one(conn, "SELECT count(*) AS c FROM llm_task_routing")["c"]
    if existing == expected:
        return

    missing = []
    ambiguous = []
    resolved_rows = []

    # 先全量 resolve，任何缺失/歧义都不写 DB，避免 partial seed。
    for task_name, legacy_model_name in _DEFAULT_TASK_MODELS.items():
        model_id, error = _resolve_legacy_to_model_id(conn, legacy_model_name)
        if error == "ambiguous":
            ambiguous.append((task_name, legacy_model_name))
            continue
        if error == "missing":
            missing.append((task_name, legacy_model_name))
            continue
        resolved_rows.append((task_name, model_id))

    if existing not in (0, expected):
        # 该分支只用于升级兜底：v5/v6 partial seed 脏数据或人工 INSERT 造成非 0/expected 行数。
        # 当前 seed 自身在单事务内写入，正常不会产生 partial existing rows。
        raise RuntimeError(
            f"Phase 3 seed found partial existing task_routing rows: {existing}/{expected}. "
            f"Run repair script or clear partial seed before retry."
        )

    if ambiguous:
        raise RuntimeError(
            f"Phase 3 seed failed: ambiguous legacy model names {ambiguous}. "
            f"Assign model_alias or explicit model_id mapping before seeding."
        )
    if missing:
        # 阻塞 Phase 3 验收，不允许悄悄漂移到 default，也不允许 partial INSERT。
        raise RuntimeError(
            f"Phase 3 seed failed: tasks {missing} reference models not in registry. "
            f"Add these models to llm_model_registry first, then re-run seed."
        )

    # 全量通过后再单事务写入。
    with conn.transaction():
        for task_name, model_id in resolved_rows:
            execute(conn, """
                INSERT INTO llm_task_routing (task_name, model_id, description, is_bootstrap)
                VALUES (%s, %s, %s, TRUE)
                ON CONFLICT (task_name) DO NOTHING
            """, (task_name, model_id, "Migrated from _DEFAULT_TASK_MODELS"))
        cnt = fetch_one(conn, "SELECT count(*) AS c FROM llm_task_routing")["c"]
        if cnt != expected:
            raise RuntimeError(f"Phase 3 seed incomplete after insert: {cnt}/{expected}")
```

意图：升级前 9 个 task 跑 M2.7（今天 PR 后），升级后行为不变；缺失或歧义模型时直接阻塞，不漂移；seed 要么 9 个全写入，要么 0 写入。

### 9.3 model_router 改造

```python
def resolve_task_model(task_name, *, fallback=None, settings=None):
    resolver = get_provider_resolver()
    try:
        resolved = resolver.resolve_for_capability("chat", task_name=task_name)
        return resolved.model_name
    except (ProviderNotConfigured, ProviderResolverNotInitialized):
        return fallback or (settings or get_settings()).llm_model_name
```

### 9.4 UI

Admin → 模型管理 → 「任务路由」tab：

- 表格列：task_name / 当前模型（下拉，带「跟随 default」选项）/ 描述 / 上次修改人 / 上次修改时间
- 「跟随 default」= `model_id = NULL`
- 改完跨进程最多 30s 生效

### 9.5 Phase 3 验收

- 升级后默认行为与 Phase 2 一致
- 切换某 task 路由 → **跨进程最多 30s** 生效
- `llm_call_audit` 显示该 task 走了配置的新 model
- model 被 archive 时如果有 task 引用 → `ON DELETE RESTRICT` 拒绝，UI 提示
- bootstrap seed 缺模型时**阻塞启动**（不漂移）

---

## 10. 范围之外（Phase X，env 保留）

以下**不在 v1 落地**，env 仍由现有方式管理：

| 服务 | env 列表 | 状态 |
|---|---|---|
| Embedding | `EMBEDDING_API_BASE` / `EMBEDDING_API_KEY` / `EMBEDDING_MODEL_NAME` / `EMBEDDING_DIM` / `EMBEDDING_TIMEOUT_SECONDS` | 保留 |
| Reranker | `RERANKER_ENABLED` / `RERANKER_MODEL_NAME` / `EVIDENCE_RERANK_LLM_FALLBACK_ENABLED` | 保留 |
| VLM_OCR | `VLM_OCR_ENABLED` / `VLM_OCR_API_BASE` / `VLM_OCR_API_KEY` / `VLM_OCR_MODEL` / `VLM_OCR_MAX_PAGES` / `VLM_OCR_TIMEOUT_SECONDS` | 保留 |

### 10.1 Embedding plan
- 涉及向量维度（与 Qdrant collection 一致性）
- 切 embedding 模型 = collection rebuild
- 需要独立 plan

### 10.2 VLM_OCR plan
- 走 `/layout_parsing` 不是 `/chat/completions`
- 参数与 chat 模型不同源
- 需要 `provider_type=vlm_ocr_compatible` 单独 adapter

### 10.3 Reranker plan
- 当前是本地 BGE，不是远程 API
- 与 LLM provider 完全不同的运行时
- 不应进同一 registry

---

## 11. 风险与缓解

| 风险 | 缓解 |
|---|---|
| DB 冷启动空表 | bootstrap fail-closed；env 也空时启动失败 |
| 多 worker 缓存不一致 | version TTL + resolved TTL；SLA 显式「跨进程最多 30s 生效」 |
| API key 明文泄漏 | DB 密文 + UI 打码 + log 中间件脱敏 + key 不进 GraphState |
| 加密密钥误丢 | 启动 fail-closed；rollback runbook R4 + R5 |
| 临时 key 读历史密文 | 强制 `kid` 校验 → `EncryptionKeyMismatch` |
| clinical run 中途配置变更 | run start 冻结 `config_version`；resolver 使用 `llm_config_snapshot` |
| 升级时 DB 还没建新表 | `CREATE TABLE IF NOT EXISTS`；启动顺序见 §18 |
| Phase 2 改造遗漏调用点 | 保存 combined `rg` artifact + feature flag `shadow` ≥7 天 + 7 项退出标准 |
| Settings 改造导致循环依赖 | 不动 Settings，新增独立 resolver |
| Task routing 静悄改默认 | 缺模型时阻塞 seed |
| 加密治理未就绪开 admin write | Phase 0 硬门槛 + 503 兜底 |
| active default 0 个 / 多于 1 个 | partial unique + provider join 健康检查 + 事务断言 + API 守卫 + 修复脚本（§20） |
| 多 provider 同名 model_name | model_alias 全局唯一（§5） |
| chat_session 老数据无 model_id | 兼容 `resolve_by_model_name_legacy` |
| Audit 写失败 | 按场景分类（§17） |
| R6 删 audit | 禁止 drop，仅冻结 |
| api_base 落 audit 暴露 | 默认 fingerprint；raw 先 sanitize（去 query/userinfo），仅 admin 角色查询 |
| MODEL_REGISTRY_ENABLED 散落 env | 进 Settings schema + `/api/v1/features` 暴露 |

---

## 12. 工期重估

| Phase | 编码工时（一人） | 风险 |
|---|---|---|
| Phase 0（Foundation 独立 PR） | 2 天 | 中 |
| Phase 1（env 收敛） | 0.5 天 | 低 |
| Phase 2（Registry + Resolver + 143 行/18 文件基线迁移 + UI + snapshot + capability health） | 11-14 天 | 高 |
| Phase 2 灰度（dev/staging shadow + true） | 自然 14 天 | 中 |
| Phase 3（Task 路由 + 严格 seed） | 2-3 天 | 中 |
| Phase X | 不在本 plan | — |

合计 **编码工时 15.5-19.5 个工作日 + 灰度自然 14 天**。比 v6 再增 2 天，用于 clinical audit guard 改造、capability health suite、MFE-1/M2.7 pre/post gate、TLS 426 与 Settings key-material 收敛。

Phase 2 子任务拆分：

- clinical audit guard 改造：2-3 天（`extract_patient_facts.py` / `run_reasoning_units.py` / `chart_draft_service.py` / qc manifest 等 clinical callsite）
- registry/resolver/schema/snapshot：3-4 天
- Admin API/UI + TLS + feature flags：2-3 天
- shadow diff + capability health + MFE gate：2-3 天
- 测试与回滚 runbook：2 天

---

## 13. 测试矩阵

### 13.1 单测

| 模块 | 用例 |
|---|---|
| `provider_resolver` | resolve_for_capability / preload_run_context / frozen run 内不查 DB / resolve_by_model_id / resolve_by_model_alias / resolve_by_model_name_legacy / cache hit / version cache TTL / version bump 失效 / 错误模型分支 |
| `key_encryption` | 加密 / 解密 / kid 轮换 / wrong key 失败 / 临时 key 拒解历史 |
| `bootstrap_seed` | env 全配齐 / env 缺 base / env 缺 key / DB 已有数据不覆盖 / default 不在 available 时强制补 / alias 冲突自动加后缀 |
| `state_machine` | enabled→disabled / disabled→enabled / archive bootstrap 拒绝 / archive default 拒绝 / disable default 必须带 fallback / provider disable default 必须带 fallback / 事务化切换 / 事务后断言 |
| `task_routing_seed` | hardcode 全 seed 成功 / 缺 model 时**阻塞且 0 写入** / alias 歧义时阻塞 / partial existing rows 阻塞并提示 repair |
| `default_defense` | active default 启动健康检查（§20） / 事务后断言 / API 守卫 |
| `audit_write_failure` | LLM 失败仍写 error audit 后 re-raise / LLM 成功但 audit 失败时响应不进 GraphState / LLM 失败且 audit 也失败时抛 AuditWriteFailed 并保留 cause / chat best-effort / admin ignore（§17） |

### 13.2 集成测

| 场景 | 用例 |
|---|---|
| Admin API CRUD | provider / model / task routing 全 CRUD + ETag 412 并发 + 错误码全覆盖 |
| 灰度 shadow | resolver 输出与老路径 effective config 一致；capability health suite 通过；MFE-1/M2.7 子集新路径通过；`llm_shadow_diff` 完整；生产流量不写 `llm_call_audit` |
| 跨进程缓存 | worker A 改默认 → 等 30s → worker B 看到新值 |
| Audit 链路 | review run → freeze config_version + preload run context → multiple LLM calls → `llm_call_audit` 行数 == 成功写入 audit 的 provider attempt 数；retry 产生同一 `logical_call_id` 的 N 行且 `retry_index` 递增；LLM 5xx/timeout 且 audit 成功时也有 error audit 行；source_kind / source_id 全非空；clinical 模式下 audit 写失败抛错且无半成品 finding |
| Audit 双失败 | mock LLM 5xx + mock audit insert 失败 → graph node 抛 `AuditWriteFailed`，cause/context 保留原 LLM 异常 → run.status=`blocked`，run.error_code=`audit_and_llm_both_failed_no_audit_record`，`llm_call_audit` 无新增行 |
| Bootstrap 幂等 | 启动两次 → DB 状态相同 |
| 默认切换原子性 | promote 中强 kill backend → 重启后 active default exactly-one |
| chat_session 兼容 | 老 session（无 model_id）调 resolver → fallback path 走通 |

### 13.3 e2e

| 场景 | 用例 |
|---|---|
| 新增 provider + model | UI → chat 下拉 30s 内出现 → 调通 |
| 切换 default | UI → 新 chat session 用新 model_id |
| API key 轮换 | runbook R4 |
| 灾难恢复 | runbook R5 |
| R6 回滚保留 audit | feature flag false 后 `llm_call_audit` 行数不变 |

### 13.4 性能 / 安全

| 维度 | 用例 |
|---|---|
| Resolver 性能 | TTL 命中 ≤100µs；DB 查询 + 解密 ≤5ms p95；run context preload ≤10ms p95；frozen run resolve ≤100µs |
| 密钥泄漏 | log / sentry / API 响应不含解密后 api_key 全文；Settings repr/asdict 不含 `SETTINGS_ENCRYPTION_KEY` 材料 |
| api_base raw 访问 | 非 admin 角色查 `llm_call_audit` 返 fingerprint，不返原文 |
| Admin TLS | 生产环境 HTTP 调 provider/model 写接口 → 426，且不记录 request body |
| Audit 保留策略 | created_at/config_version 索引存在；retention 配置不影响 clinical review/qc audit |
| 启动失败 Stage 1 | 缺 `SETTINGS_ENCRYPTION_KEY` / key 格式错误 → ≤5s `sys.exit(78)` |
| 启动失败 Stage 2 | DB registry 空且无 bootstrap env → startup 非零退出 + structured log `event=startup_failed code=llm_bootstrap_env_missing stage=stage2`；不断言 exit 78 |

---

## 14. 已确认决策（v9）

| # | 决策 | 落点 |
|---|---|---|
| 1 | 加密 fail-closed + 临时 key 不可解历史 | §6.2 + §6.6 |
| 2 | v1 仅 openai_compatible | §8.1 schema CHECK |
| 3 | 默认切换事务化 + fallback 强制 + at-least-one 防御 | §8.2 + §20 |
| 4 | env.example 收窄（仅 LLM 三项） | §7.1 |
| 5 | SLA 文案「跨进程最多 30s 生效」 | 全文 |
| 6 | shadow 7 项退出标准（effective config + capability health + MFE 新路径 gate；不双调用生产流量） | §8.9 |
| 7 | `llm_call_audit` per-attempt 必含字段 + source_kind | §6.3 |
| 8 | Phase 0 硬门槛独立 PR | §4 + §6.6 + §21 |
| **v4 新增 9** | **模型身份 model_id / model_alias / model_name 三层** | §5 |
| **v4/v6 新增 10** | **Shadow 生产流量仅 resolve 对比，离线能力套件走新路径** | §8.9 |
| **v4 新增 11** | **R6 不删 audit，只冻结** | §6.5 |
| **v4/v5 新增 12** | **Active default 恰好一个：四层防御** | §20 |
| **v4 新增 13** | **Audit 写失败按场景分类** | §17 |
| **v4/v5 新增 14** | **调用点完整扫描：combined rg artifact 当前 143 行 / 18 文件** | §19 |
| **v5 新增 15** | **clinical run 冻结 config_version + llm_config_snapshot** | §6.3 + §8.8 |
| **v5 新增 16** | **Admin 写接口统一 global config ETag** | §8.5 |
| **v6 新增 17** | **clinical audit fail-closed 副作用对账：audit 成功前不落 GraphState/finding/report** | §6.3 + §17 |
| **v6 新增 18** | **Stage 1/2 启动失败验收拆分，不再把 Stage 2 断言为 exit 78** | §13.4 + §18 |
| **v7 新增 19** | **LLM 调用失败也写 error audit 行，再 re-raise** | §17 |
| **v7 新增 20** | **task routing seed 全量预解析 + 单事务写入，禁止 partial seed** | §9.2 |
| **v7 新增 21** | **true gate 拆成 pre-flight / post-flight，post 失败走 R1** | §8.11 + §15 |
| **v7 新增 22** | **capability health 有采样策略与 daily budget cap** | §8.9 |
| **v8 新增 23** | **Phase 0 startup/runtime check 双字段，写 API 只看 runtime** | §22 |
| **v8 新增 24** | **LLM+audit 双失败使用独立 error_code 并覆盖测试** | §13 + §17 |
| **v8 新增 25** | **post-flight gate = MFE 子集 + capability suite 双门槛** | §8.11 |
| **v9 新增 26** | **临时 key 模式 Admin 写接口允许但必须 warning，写入数据重启后不可用** | §8.5 + §22 + §23 |
| **v9 新增 27** | **audit 表按 physical attempt 记行，并用 logical_call_id / retry_index 串联 retry** | §6.3 + §17 |
| **v9 新增 28** | **capability health 最近变更只计算 resolver 输出相关字段；cache 256 为下限** | §8.4 + §8.9 |

---

## 15. 推荐落地节奏

| 时间 | 做什么 | 产物 |
|---|---|---|
| Day 1-2 | Phase 0：密钥 + audit schema + resolver stub + 启动校验拆分 + 回滚 runbook | Phase 0 PR |
| Day 2.5 | Phase 1：env 收敛（仅 LLM）+ 文档 | Phase 1 PR |
| Day 3-16 | Phase 2 主体：Registry + Resolver + 143 行/18 文件基线迁移 + clinical audit guard + snapshot freeze + Admin API + Admin UI + shadow/capability health 实现 | Phase 2 PR |
| Day 16 | dev 切 shadow | feature flag |
| Day 16-23 | dev shadow 7 天，每日检查 7 项 | runbook 归档 |
| Day 24 | dev true pre-flight gate → 切 true → post-flight gate | dev 验证 |
| Day 25 | staging 切 shadow | 灰度推进 |
| Day 25-32 | staging shadow 7 天 | runbook 归档 |
| Day 33 | staging true pre-flight gate → 切 true → post-flight gate | staging 验证 |
| Day 34 | 生产 pre-flight gate → 切 true | 生产可用 |
| Day 35 | 生产 post-flight gate；失败走 R1 | 生产回归证据 |
| Day 36-38 | Phase 3：Task 路由 UI + 严格 seed | Phase 3 PR |

**最早 admin 能在 UI 加模型生效（dev）≈ Day 24**；**生产 ≈ Day 34**。

---

## 16. 不做项

- 不把 Settings 类改成 DB lazy property；允许新增静态 env 字段（`settings_encryption_key_present` / `model_registry_enabled`）
- 不接 Anthropic / MiniMax_native（schema CHECK 强制）
- 不做 embedding / VLM / reranker 治理（独立 plan）
- 不做模型 latency / token 计费聚合
- 不做模型 fallback 链
- 不做 % 灰度
- 不替换 `instructor` 结构化输出能力
- 不自动化密钥轮换
- 不改 `qc_llm_mode` / `evidence_rerank_llm_fallback_enabled` / `document_section_llm_classifier_enabled`
- 不动 `audit_runs` 现有列结构（仅新增 `config_version`）
- 不引入 Redis pub/sub
- 不删 `llm_call_audit`（任何回滚场景）
- 不在 shadow 模式对生产流量做真实双调用；允许离线 capability health / MFE fixture 走新路径
- 文案禁用「立即生效」（仅可写「同进程立即」/「跨进程最多 30s 生效」）

---

## 17. 附录 A — Audit 写失败矩阵（v4 新增）

| 调用上下文 | source_kind | 写失败行为 | 业务表现 | 用户感知 |
|---|---|---|---|---|
| review_run（临床） | `review_run` | **fail-closed**：抛 `AuditWriteFailed` → run 标记 blocked | review 失败，反应 audit 不可信 | 用户看到 review 失败 + 错误提示 |
| qc_run（chart_qc） | `qc_run` | 同上 | 同上 | 同上 |
| chat_session | `chat_session` | best-effort：log + Sentry，吞错 | chat 继续 | 用户无感知（事后审计可能有缺漏） |
| general_run | `general_run` | best-effort：log + Sentry | run 完成 | 用户无感知 |
| admin_test | `admin_test` | ignore：log warning | 测试完成 | 无影响 |
| sandbox | `sandbox` | ignore：log warning | sandbox 完成 | 无影响 |

**理由**：

- 临床场景 audit 是法定要求，缺审计 = 报告无效 → fail-closed
- chat / general task 是用户体验优先，单条 audit 缺漏不致命，事后可补 outbox（不在本 plan）
- admin / sandbox 是测试用途，audit 缺漏不影响生产

**实现**：

```python
class AuditWriteFailed(Exception): ...

def record_llm_call_with_policy(*, source_kind: str, **fields):
    try:
        record_llm_call(**fields, source_kind=source_kind)
    except Exception as exc:
        if source_kind in ("review_run", "qc_run"):
            raise AuditWriteFailed(...) from exc
        elif source_kind in ("chat_session", "general_run"):
            logger.exception("audit write failed (best-effort)", extra={...})
            sentry_capture(exc)
        else:  # admin_test, sandbox, unknown
            logger.warning("audit write failed (ignored)", extra={...})
```

**clinical 副作用对账（v9）**：

- clinical LLM wrapper 的返回类型必须是 `AuditedLLMResult`；裸 `LLMResponse` 禁止返回给 graph node。
- wrapper 必须在 retry loop 之前生成 `logical_call_id`；每次 provider attempt 写一行 `llm_call_audit`，`retry_index` 从 0 递增，禁止把多次 attempt 合并成一行。
- `call_llm_with_audit_guard` 成功路径顺序固定：外部 LLM 调用 → 组装 audit fields → 写 `llm_call_audit` → audit 成功后返回 `AuditedLLMResult`。
- LLM 调用本身失败（5xx / timeout / 协议错误 / 结构化解析前的传输错误）时，wrapper 仍必须写 `llm_call_audit` error 行（`error_kind` / `status_code` / `elapsed_ms` / provider snapshot），audit 写成功后再 re-raise 原异常。
- LLM 失败且 audit 也写失败时，按 §17 矩阵处理；clinical 场景抛 `AuditWriteFailed` 并把原 LLM 异常挂到 cause/context，chat/general 仍 best-effort。
- retry 场景的 run error_code 按**最终 attempt** 的 audit 写入结果判定；同一 `logical_call_id` 下前序 attempt 已有 audit 行只用于 trace，不改变最终 error_code。
- graph node 只有拿到 `AuditedLLMResult` 后才允许解析响应、更新 GraphState、写 finding/report。
- 若 retry 后成功，`AuditedLLMResult.audit_call_id` 指向最终成功 attempt，`AuditedLLMResult.logical_call_id` 保留整次逻辑调用链；finding/report trace 必须保留二者，方便追溯前序失败 attempt。
- 对于会写 DB 的 node，finding/report 写入必须发生在 audit 成功之后，并包在节点自己的业务事务内；audit 写失败时该事务不得开始。
- audit 写失败后只允许在单独 failure transaction 中把 run 标为 `blocked`，并写错误码 `audit_write_failed_after_llm_response`；不得保存未审计 LLM 输出。
- 重试会重新调用 LLM、可能重复扣费；禁止复用未审计响应做 replay。
- v1 不为 clinical audit 失败做 outbox replay；缺审计即响应作废，这是为了守住「无审计不落结论」不变量。

clinical run error_code 约定：

| 场景 | audit 行 | run.error_code |
|---|---|---|
| LLM 失败 → audit 写成功 → re-raise | 有 error audit 行 | `llm_call_failed_audited` |
| LLM 成功 → audit 写失败 → 丢弃响应 | 无本次 audit 行 | `audit_write_failed_after_llm_response` |
| LLM 失败 → audit 也写失败 | 无本次 audit 行 | `audit_and_llm_both_failed_no_audit_record` |

若同一 `logical_call_id` 下前序 attempt 已成功写入 audit，但最终 attempt 是「LLM 失败 + audit 也写失败」，仍使用 `audit_and_llm_both_failed_no_audit_record`；前序 audit 行只证明历史 attempt，不代表最终失败 attempt 已审计。

---

## 18. 附录 B — DB 启动 / 迁移顺序（v4 新增）

```
Stage 1（pre-import，env 阶段）
  1. _load_env_file(root .env)
  2. _load_env_file(backend/.env)
  3. validate_encryption_key(SETTINGS_ENCRYPTION_KEY)
  4. preflight_check_env_and_keys()
     - 不检查 LLM bootstrap env 是否存在（Stage 1 禁访问 DB）
     - root vs backend overlap warning
     - 失败 → sys.exit(78)

Stage 2（FastAPI startup hook）
  5. init_pool(settings)
  6. init_db()
     a. CREATE TABLE IF NOT EXISTS（含 Phase 0 表 + Phase 2 表）
     b. ALTER TABLE ADD COLUMN IF NOT EXISTS（audit_runs.config_version, chat_sessions.model_id）
     c. CREATE INDEX IF NOT EXISTS（所有索引）
     d. INSERT ... ON CONFLICT DO NOTHING（幂等 seed）
	  7. bootstrap_llm_registry()（Phase 2 接入后；Phase 0 期间 no-op；必须在 startup advisory lock 内）
	     a. 检查 llm_provider 是否空
	     b. 非空 → 不要求 LLM env，直接跑 active default 断言
	     c. 空 → 此时才要求 LLM_API_BASE / LLM_API_KEY / LLM_MODEL_NAME；缺失则抛 BootstrapConfigurationError(code="llm_bootstrap_env_missing")
	     c2. env 存在 → seed bootstrap provider + models
     d. 总是跑 _ensure_at_least_one_default()（active default 语义）
     e. 确保当前 llm_config_version 有对应 llm_config_snapshot
  8. init_provider_resolver()（注入 conn_factory + keyring）
  9. run_post_init_health_checks()
     a. active default exactly-one 断言（join provider.status）
	     b. resolver smoke：resolve_for_capability("chat") 不抛
	     c. MODEL_REGISTRY_ENABLED=true 时失败 → readiness unhealthy / 启动失败
	     d. MODEL_REGISTRY_ENABLED=shadow 时失败 → log error + degraded，禁止升 true

  Stage 2 失败码约定：
     - 不断言 exit 78；uvicorn lifespan 下 startup hook 异常通常表现为非零退出（常见 1）
     - 必须输出稳定结构化日志：event=startup_failed code=<code> stage=stage2
     - code 示例：llm_bootstrap_env_missing / active_default_missing / resolver_smoke_failed
     - e2e 只断言非零退出 + structured event/code，不 grep 自由文本，不断言具体进程 exit code

Stage 3（请求处理）
  10. 写接口检查 Phase 0 验收状态：未通过 → 503
```

---

## 19. 附录 C — 调用点完整扫描规则（v7 机器清单）

四类扫描模式（实现 PR 用 `rg`，并保存 stdout artifact）：

```bash
rg -n "settings\.(llm_|embedding_|chat_available|reranker_|vlm_)|get_settings\(\)\.(llm_|chat_available|embedding_)|\.settings\.(llm_|chat_available|embedding_)|resolve_task_model|_DEFAULT_TASK_MODELS|default_task_model_map" backend/app -g "*.py"
rg -l "settings\.(llm_|embedding_|chat_available|reranker_|vlm_)|get_settings\(\)\.(llm_|chat_available|embedding_)|\.settings\.(llm_|chat_available|embedding_)|resolve_task_model|_DEFAULT_TASK_MODELS|default_task_model_map" backend/app -g "*.py" | sort
```

v7 复核命令（combined `rg`）当前基线：**143 行 / 18 文件**。实现 PR 必须把命令输出保存为 review artifact。

**当前命中 18 文件**：

| 文件 | 处理策略 | v1 范围 |
|---|---|---|
| `app/llm/client.py` | ~12 | ✓ |
| `app/llm/chat_stream.py` | ~7 | ✓ |
| `app/llm/embedding.py` | ~8 | ✗（Phase X） |
| `app/llm/integration.py` | ~7 | ✓ |
| `app/llm/model_router.py` | ~5 | ✓ |
| `app/api/v1/chat.py` | ~18 | ✓ |
| `app/api/v1/skill_studio.py` | ~12 | ✓ |
| `app/api/v1/skill_test.py` | ~7 | ✓ |
| `app/services/chat_service.py` | ~5 | ✓ |
| `app/services/general_task_service.py` | ~9 | ✓ |
| `app/services/chart_draft_service.py` | ~6 | ✓ |
| `app/services/skill_run_service.py` | ~4 | ✓（v4 新覆盖） |
| `app/graph/nodes/extract_patient_facts.py` | ~10 | ✓ |
| `app/graph/nodes/run_reasoning_units.py` | ~12 | ✓ |
| `app/qc_runtime/run_manifest.py` | ~3 | ✓ |
| `app/retrieval/reranker.py` | ~6 | ✗（Phase X） |
| `app/retrieval/vector_qdrant.py` | ~1 | ✗（Phase X embedding） |
| `app/services/system_settings_service.py` | ~1 | ✓（legacy DB override 收敛） |

**历史风险候选 4 文件（当前 combined `rg` 未命中，但实施 PR 必须人工确认是否仍相关）**：

| 文件 | 原因 | v1 范围 |
|---|---|---|
| `app/api/v1/settings.py` | 历史 Admin settings API | ✓（若仍暴露 LLM 设置） |
| `app/services/document_section_service.py` | feature flag 可能触发 LLM classifier | ✗（feature flag） |
| `app/services/deep_agent_tool_runtime_service.py` | agent 协议可能另有模型字段 | ✗（agent 协议） |
| `app/parsing/pdf_router.py` | VLM OCR 路径 | ✗（Phase X VLM） |

**v1 实际迁移**：以保存的 `rg -l` 文件为准；除去 embedding / reranker / VLM / feature flag / agent 协议后，仍必须显式列出 included/excluded 文件和理由。

**Phase 2 单元测试要求**：每个迁移文件至少 1 个集成测试覆盖 `record_llm_call` 落 `llm_call_audit`。

---

## 20. 附录 D — Active Default 「恰好一个」防御（v6 修正）

四层防御：

### 20.1 DB 层

```sql
CREATE UNIQUE INDEX uq_llm_model_default_chat
  ON llm_model_registry((true))
  WHERE is_default_chat = true AND status = 'enabled';
-- 保证 model-level default ≤1；provider 状态由启动/事务/API 层保证
```

### 20.2 启动层

mock / dev 临时 key 模式下，active default exactly-one 只证明 provider/model 状态可用，不证明历史 `api_key_cipher` 可解；若 default provider 的 `kid` 不是当前临时 `kid`，startup/readiness 应标记 `ProviderTemporaryKeyCannotDecrypt` degraded，并由 §23 临时 key 黄条引导重配。生产模式没有该降级分支，缺持久化 key 已在 Stage 1 fail-closed。

```python
def _ensure_at_least_one_default(conn):
    cnt = fetch_one(conn, """
        SELECT count(*) AS c
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.is_default_chat = true
          AND m.status = 'enabled'
          AND p.status = 'enabled'
    """)["c"]
    if cnt == 1:
        return
    if cnt > 1:
        # 不可能（unique index 拦截），但兜底报警
        logger.error("llm_model_registry active default exactly-one violated: count=%d", cnt)
        sentry_capture("default_exactly_one_violated", count=cnt)
        return
    # cnt == 0 → 修复
    execute(conn, """
        UPDATE llm_model_registry m
        SET is_default_chat = false
        FROM llm_provider p
        WHERE p.provider_id = m.provider_id
          AND m.is_default_chat = true
          AND (m.status != 'enabled' OR p.status != 'enabled')
    """)
    row = fetch_one(conn, """
        SELECT m.model_id
        FROM llm_model_registry m
        JOIN llm_provider p ON p.provider_id = m.provider_id
        WHERE m.status = 'enabled' AND p.status = 'enabled'
        ORDER BY m.is_bootstrap DESC, m.sort_order ASC
        LIMIT 1
    """)
    if not row:
        raise RuntimeError("Cannot ensure default: no active enabled provider/model exists")
    execute(conn, """
        UPDATE llm_model_registry SET is_default_chat = true
        WHERE model_id = %s
    """, (row["model_id"],))
    logger.warning("Auto-fixed default to model_id=%s", row["model_id"])
```

### 20.3 事务层

每个写 API 事务结束前断言：

```sql
SELECT count(*) FROM llm_model_registry
JOIN llm_provider ON llm_provider.provider_id = llm_model_registry.provider_id
WHERE llm_model_registry.is_default_chat = true
  AND llm_model_registry.status = 'enabled'
  AND llm_provider.status = 'enabled';
-- != 1 → ROLLBACK + 抛错
```

### 20.4 修复脚本

`backend/scripts/repair_llm_default.py`：

```bash
python -m scripts.repair_llm_default --dry-run         # 检查
python -m scripts.repair_llm_default --auto-fix        # 自动修复
```

---

## 21. 附录 E — Phase 0 vs Phase 2 PR 边界（v6 更新）

| 项 | Phase 0 PR | Phase 2 PR |
|---|---|---|
| 加密代码 | ✓ 完整实现 | — |
| 加密单测 | ✓ | — |
| `SETTINGS_ENCRYPTION_KEY` 启动校验 | ✓ | — |
| `cryptography` / `cachetools` 依赖 | ✓ | — |
| `llm_call_audit` 表 CREATE | ✓（schema only） | — |
| `llm_provider` / `llm_model_registry` / `llm_config_version` / `llm_config_snapshot` 表 CREATE | ✓（schema only） | — |
| `audit_runs.config_version` 列 ALTER | ✓ | — |
| `chat_sessions.model_id` 列 ALTER | — | ✓ |
| `ProviderResolver` stub | ✓（抛 `ProviderResolverNotInitialized`） | — |
| `ProviderResolver` 实现 | — | ✓ |
| `record_llm_call` helper | ✓（封装 + 单测） | — |
| 调用点接入 `record_llm_call` | — | ✓ |
| clinical `call_llm_with_audit_guard` 副作用顺序 | — | ✓ |
| clinical run config freeze | — | ✓ |
| 写事务生成 `llm_config_snapshot` | — | ✓ |
| Bootstrap seed | — | ✓ |
| Admin API | — | ✓ |
| Admin UI | — | ✓ |
| Shadow 实现 | — | ✓ |
| capability health suite + MFE 新路径 gate | — | ✓ |
| `llm_shadow_diff` 表 | — | ✓ |
| 回滚 runbook 文档 | ✓ | — |
| R1-R3 演练截图 | ✓ | — |
| `MODEL_REGISTRY_ENABLED` 进 Settings schema | ✓（默认 false，stub 不读） | — |
| `phase0_startup_check_passed` / `phase0_runtime_check_passed` derived checks | ✓ | ✓（继承） |
| 写 API 503 兜底 | ✓ | ✓（继承） |

Phase 0 PR 验收能独立于 Phase 2 / Phase 1 通过，且不引入业务行为变化。

---

## 22. 附录 F — 依赖与 Settings schema（v8 更新）

### 22.1 依赖

`backend/pyproject.toml` 新增：

```toml
[project]
dependencies = [
    # ...existing...
    "cryptography>=42.0,<46",      # AES-256-GCM
    "cachetools>=5.3,<6",          # TTLCache
]
```

**仓库锁文件策略**：backend 当前**仅** 用 `pyproject.toml`，不维护 `requirements*.txt`。CI 通过 `pip install -e .` 安装，依赖锁定通过 git 锁定 `pyproject.toml` 版本号。

### 22.2 Settings schema

`backend/app/core/config.py` 新增字段；**禁止在 Settings 中保存解码后的密钥材料**：

```python
@dataclass
class Settings:
    # ...existing...
    settings_encryption_key_present: bool # 仅用于状态展示；不持有明文/解码后 key
    model_registry_enabled: str           # "false" | "shadow" | "true"
```

`get_settings()` 中：

```python
settings_encryption_key_present=bool(os.getenv("SETTINGS_ENCRYPTION_KEY", "").strip()),
model_registry_enabled=_validated_enum_env(
    "MODEL_REGISTRY_ENABLED", "false", {"false", "shadow", "true"}
),
```

`KeyManager` 使用模块常量 `SETTINGS_ENCRYPTION_ENV_VAR = "SETTINGS_ENCRYPTION_KEY"`，在 Stage 1 直接从 `os.environ` 读取、base64 decode、round-trip 校验；`Settings.__repr__` / `asdict` 不得暴露 key material，也不保存 env var name 字段。

`/api/v1/features` 暴露（仅 admin 可见）：

```json
{
  "model_registry_enabled": "shadow",
  "phase0_startup_check_passed": true,
  "phase0_runtime_check_passed": true,
  "settings_encryption_key_present": false,
  "key_mode": "temporary_mock",
  "temporary_key_data_volatile": true
}
```

Phase 0 check 结果均由 runtime checks 生成，不是 env / DB 手工 flag。

- `phase0_startup_check_passed`：startup hook 计算一次的 latched 历史值，只用于溯源和 UI 展示，启动后不再改变。
- `phase0_runtime_check_passed`：readiness 周期复检的当前值，可变；Admin 写 API 的 503 兜底只看该字段。
- `key_mode` 枚举固定为 `persistent_v1` / `persistent_v2` / `rotating_v1_v2` / `temporary_mock`；不得返回 `null` 或省略。
- readiness probe 每 60s 周期性复检 `cryptography` import、key round-trip、`llm_call_audit` / `llm_provider` / `llm_model_registry` / `llm_config_version` / `llm_config_snapshot` 表存在、resolver stub 可加载。
- 如果周期复检失败：readiness unhealthy，写 API 返回 503，`/api/v1/features` 返回 `phase0_runtime_check_passed=false` 和 missing items；startup latched 值保持原状。
- mock 模式（`LLM_MOCK_MODE=true`）下，`KeyManager` 使用进程内临时 key 执行 round-trip，`phase0_runtime_check_passed` 可为 true；`settings_encryption_key_present=false` 仍只表示 env 未设置，`key_mode="temporary_mock"` 与 `temporary_key_data_volatile=true` 表示不能解历史 provider 密文，且本次 Admin 写入的 provider 密钥重启后失效。

---

## 23. 附录 G — Admin UI 状态矩阵（v4 新增 P2-5）

| 状态 | 触发 | UI 表现 | 用户操作 |
|---|---|---|---|
| **正常** | 所有就绪 | provider / model 正常 CRUD | 编辑 |
| **重复 display name** | 新建 / 编辑时 display_name 撞库（同 provider 内） | 红色 hint「同 provider 已存在同名 display name」 | 改名 |
| **alias 冲突** | 新建 model 时 alias 撞全局唯一 | 红色 hint「全局已存在此 alias，建议加后缀」+ 自动建议「-2」 | 接受建议或手改 |
| **provider 探活失败** | 点「测试连通性」失败 | toast「连通失败：{error_kind}」+ provider 卡片角标⚠️ | 检查配置 |
| **临时密钥模式** | 启动用临时 key | 顶部黄条「临时密钥已启用，无法解密历史 provider 密文；本次新增或修改的 provider 密钥重启后失效」+ 受影响 provider 列表；Admin 写响应如含 `X-Warning: temporary-key-data-volatile-after-restart` 必须 toast | 配置持久化密钥后重启 |
| **Phase 0 未通过** | 写 API 返 503 | 整页禁用编辑 + 顶部红条「Phase 0 验收未通过：{missing items}」 | 联系运维 |
| **active default 缺失** | 启动健康检查发现 0 active default（model/provider 任一不可用） | 顶部红条「未配置可用默认模型」+ 引导自动修复 | 点「自动修复」或手动设置 default |
| **Shadow 模式** | feature flag = shadow | 顶部蓝条「灰度模式：对比 effective config，真实调用仍走老路径」+ shadow diff / health viewer 入口 | 查看 diff / health / 升级到 true |
| **Provider 被引用无法 archive** | model 引用、task_routing 引用 | 弹窗列出引用列表 + 引导先解除引用 | 解除引用后重试 |
| **加密密钥轮换中** | 双 keyring 加载 | 顶部蓝条「密钥轮换进行中（kid v1 → v2）」 | 等待 / 查看 runbook |
| **legacy fallback 偏高** | 最近 7 天 `legacy_model_fallback_to_default_total / chat_session_open_total > 1%` | 顶部黄条「仍有老会话回退到默认模型」+ 趋势入口 | 延后硬约束 / 触发回填 |
| **并发冲突（PATCH）** | provider/model/task routing PATCH 返回 412 `etag_mismatch` | 弹窗「配置已被他人修改，请刷新」；自动 GET 当前配置，保留用户未提交表单输入并展示 diff | 用户确认后重新提交 |
| **并发冲突（动作）** | promote-default / disable / archive 返回 412 `etag_mismatch` | 自动 GET 当前配置，保留原动作参数；promote 可一键重试，disable/archive 必须重新确认 fallback 与影响面后重试 | 确认后重试动作 |

---

## 24. 附录 H — v1→v2→v3→v4→v5→v6→v7→v8→v9→v10 diff

| 维度 | v1 | v2 | v3 | v4 |
|---|---|---|---|---|
| 范围 | chat + 全部 | chat / reasoning | 同 v2 | **同 v2** |
| Settings | lazy DB | 不动 | 同 v2 | 同 v2 |
| Provider type | 多种 | openai_compatible | CHECK 强制 | 同 v3 |
| 默认切换 | 简单 | partial unique | 事务化 | **+ 启动健康 + 事务后断言 + API 守卫 + 修复脚本** |
| 模型身份 | model_name | model_name | model_name | **三层（model_id/alias/name）** |
| Audit | Phase 4 | Phase 2 | + per-call 字段 | **+ source_kind/source_id/user_id；写失败矩阵** |
| 加密治理 | 待确认 | Phase 0 | + 临时 key 不可解 | **+ 启动时序拆分** |
| Schema 约束 | 无 | 状态机 | + ck_capabilities_v1 | **+ idempotent seed + chat_sessions.model_id** |
| Task seed | NULL | hardcode 跳过 | hardcode 跳过 | **缺模型阻塞** |
| 缓存 SLA | 立即 | 30s TTL | 立即生效 | **TTL 分层 + 5/30s 显式** |
| Shadow | 无 | flag + 1w | 5 标准（不可测） | **v4/v5 resolve-only；v6 增加 capability health + MFE 新路径 gate** |
| 回滚 | 无 | 提及 | R1-R6 | **R6 不删 audit** |
| Scope vs env | / | 删全部 LLM | 删全部 LLM | **保留 embedding/rerank/VLM env** |
| 调用点 | 8 | 12 | 12 | **v6 以 artifact 为准，当前 18 文件 / 143 行 + 4 历史候选** |
| Phase PR 边界 | 含糊 | 提及 | 提及 | **§21 完整矩阵** |
| Audit drop | / | / | drop in R6 | **禁止 drop** |
| API 错误码 | / | / | 部分 | **完整 §8.5 + §23 UI 状态** |
| 工期 | 4-5 天 | 9-12 天 | 9-12 天 | **13.5-17.5 天 + 14 天灰度** |

**v5 增量**：

- Stage 1 不再要求 LLM bootstrap env；DB registry 已存在时可无 LLM env 重启。
- default 语义改为 active default（model enabled + provider enabled）。
- shadow 增加 old effective config 对比和初版 health gate（v6 已强化为 capability suite）。
- clinical run 使用 `llm_config_snapshot` 冻结 config_version。
- Admin 写接口统一 global config ETag。
- Task routing seed 禁止裸 `model_name` 全局匹配。

**v6 增量**：

- Stage 1/Stage 2 启动失败验收拆分：只有 Stage 1 key 错误断言 exit 78，Stage 2 断言非零退出 + structured error code。
- shadow health 从 hello 升级为 capability health suite，并新增 MFE-1/M2.7 子集新路径 gate。
- clinical audit fail-closed 明确副作用对账：audit 成功前不落 GraphState/finding/report。
- frozen snapshot 改为 run-scoped preload，run 内 resolve 不再 N+1 读 DB。
- 删除 row-level config_version，避免 stale token。
- legacy chat `model_name` fallback 改为精确匹配 active default provider。

**v7 增量**：

- LLM 调用失败也写 error audit 行，audit 成功后 re-raise。
- task routing seed 全量预解析 + 单事务写入，禁止 partial INSERT。
- shadow baseline 对 dev 首次环境有 fallback，staging/prod 仍要求 7 天。
- true gate 拆成 pre-flight / post-flight，post-flight 失败触发 R1。
- capability health suite 增加采样策略和 daily budget cap。
- Phase 0 readiness 初步明确 startup latched + readiness 周期复检 + write API 503 行为。
- legacy fallback 增加 metric 和 UI 黄条阈值。

**v8 增量**：

- `phase0_acceptance_passed` 删除，改为 `phase0_startup_check_passed`（latched）+ `phase0_runtime_check_passed`（readiness current）；Admin 写 API 只看 runtime。
- post-flight gate 明确为 registry 新路径 `MFE-1` / M2.7 子集 + capability health suite，两个结果都必须独立归档。
- 补齐「LLM 调用失败 + audit 写失败」双失败路径：clinical 抛 `AuditWriteFailed`，保留原 LLM 异常 cause/context，run error_code=`audit_and_llm_both_failed_no_audit_record`。
- capability health daily cap 只把采样范围内组合计入 100% 退出标准；cap 外组合不进入分母。
- mock 模式明确使用临时 key round-trip，`settings_encryption_key_present=false` 仍只表示 env 未配置。
- Admin UI 状态矩阵新增 412 `etag_mismatch` 并发冲突处理。

**v9 增量**：

- mock / dev 临时 key 模式下 Admin 写接口允许但必须返回 warning；UI 明示本次 provider 密钥配置重启后失效。
- `llm_call_audit` 增加 `logical_call_id` / `retry_index`，把 retry 的多条 physical attempt 行串成一次逻辑调用。
- 集成测新增 LLM 失败 + audit 写失败双失败路径，断言 run.status / error_code / audit 行缺失。
- `/api/v1/features` 删除固定 `phase0_check_source`，补 `key_mode` 枚举与 `temporary_key_data_volatile`。
- 412 并发冲突拆为 PATCH 表单保留输入，与 promote / disable / archive 动作类重试确认。
- capability health 的「最近变更」只包含 resolver 输出相关字段；`_resolved_cache.maxsize=256` 明确为下限。

**v10 封板增量**：

- retry error_code 明确按最终 attempt 的 audit 写入结果判定；前序 attempt audit 行只用于 trace。
- 非 clinical / 无 retry 调用点允许 `record_llm_call` 默认生成 `logical_call_id`，retry wrapper 必须显式复用。
- capability health daily budget 单位固定为 logical call / case，physical attempt 只进入 audit/cost。
- §13.2 audit 行数断言改为成功写入 audit 的 provider attempt 数，避免与双失败场景冲突。
- P2 记录：mock 临时 key active default degraded；`AuditedLLMResult` 保留审计追踪字段契约。

---

## 25. 附录 I — codex re-review 检查清单

提交 codex review 时附以下信息：

1. 本 plan 文件本身（v10）
2. v9 → v10 修订对照（§24 diff）
3. 已确认 28 项决策（§14）+ v10 closure P1/P2 修正
4. 关键文件扫描 artifact（combined `rg` 当前 143 行 / 18 文件 + 4 历史候选 / env 优先级核验）

期望 codex 检查：

- [ ] 启动时序 Stage 1 / 2 拆分是否在所有调用路径上一致
- [ ] Phase 1 是否真的只删 LLM 相关 env，没有误删 embedding/rerank/VLM
- [ ] 模型身份 model_id / alias / name 三层在所有 schema / API / UI / session 都贯通
- [ ] 是否还有「立即生效」遗留文案
- [ ] 是否所有 anthropic / native 提及已清除
- [ ] 默认切换四层防御是否有漏洞（active default: provider + model；DB / 启动 / 事务 / API / 修复脚本）
- [ ] Shadow 设计是否真的能用 effective config + capability health + MFE 新路径 7 项标准证明可切 true
- [ ] R6 回滚是否真的不删 audit（runbook 写明）
- [ ] llm_call_audit 写失败按场景分类是否在所有迁移调用点一致
- [ ] §19 调用点清单是否完整（4 类 `rg` 扫描）
- [ ] Phase 0 PR 是否能独立验收（§21 矩阵）
- [ ] Settings schema 是否包含 `model_registry_enabled`，且不持有 `SETTINGS_ENCRYPTION_KEY` 明文/解码材料
- [ ] `requirements*.txt` 假设是否已删除（仓库只用 `pyproject.toml`）
- [ ] Admin UI 状态矩阵（§23）是否覆盖所有异常态
- [ ] 是否漏了某个调用点会绕过 audit 写入
- [ ] chat_sessions.model_id 老数据兼容是否有完整 fallback 路径
- [ ] alias 冲突自动加后缀策略是否在 API / UI / seed 三处一致
- [ ] clinical review/qc 是否真正冻结 config_version，且 run 内所有 LLM call 均使用同一 snapshot
- [ ] Admin 写接口是否只使用 global config_version 做 If-Match
- [ ] clinical audit 写失败时是否没有半成品 GraphState/finding/report 副作用
- [ ] Phase 0 是否已拆成 `phase0_startup_check_passed` / `phase0_runtime_check_passed`，且写 API 只看 runtime current value
- [ ] LLM 调用失败是否仍写 error audit 行后再 re-raise
- [ ] LLM 调用失败 + audit 写失败双失败路径是否抛 `AuditWriteFailed`，并保留原 LLM 异常 cause/context
- [ ] task routing seed 是否无 partial INSERT 风险
- [ ] true gate 是否区分 pre-flight / post-flight，且 post-flight 同时跑 MFE 子集和 capability suite，并在任一失败时走 R1
- [ ] capability health 是否有预算上限、采样策略，且 cap 外组合不进入 100% 退出标准分母
- [ ] mock 模式是否明确 `settings_encryption_key_present=false` 与 `key_mode=temporary_mock` 的区别
- [ ] mock / 临时 key 模式下 Admin 写接口是否有 warning header/body，且 UI 明确提示本次配置重启后失效
- [ ] retry 场景是否用 `logical_call_id` / `retry_index` 串起多条 audit 行，并能判定最终有效 attempt
- [ ] retry 双失败 error_code 是否按最终 attempt audit 结果判定，而不是按该 logical_call_id 是否曾有 audit 行判定
- [ ] 非 clinical / 无 retry 调用点是否有默认 `logical_call_id` 生成策略
- [ ] Admin UI 是否覆盖 412 `etag_mismatch` 的 PATCH 表单冲突与动作类冲突流程
- [ ] capability health 的「最近变更」是否只统计 resolver 输出相关字段
- [ ] capability health daily budget 是否按 logical call / case 计数，retry attempt 不影响 gate cap
- [ ] Stage 2 启动失败 e2e 是否断言 structured event/code，而非自由文本
