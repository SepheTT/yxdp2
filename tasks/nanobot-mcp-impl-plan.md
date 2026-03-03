# Nanobot MCP 集成实现计划（V2）

Status: `ACTIVE_IMPL_BASELINE`
Last Updated: `2026-03-01`
Canonical Spec: `tasks/nanobot-integration-canonical-2026-03-01.md`
Branch: `feat/nanobot-mcp-integration`

> **V2 生效声明**：本文件已按 2026-03-01 决策全量修订，替代旧版所有冲突条款。开发以本文件为唯一实现规范，canonical spec 为架构总规范。两者冲突时以 canonical 为准。

---

## Public APIs / Interfaces（V2 锁定）

本次实现必须满足以下公开契约，HTTP API 与 MCP 共用同一 service 入口：

1. `GeneralTaskRequest.skill_id: Optional[str] = None` — schema 层可选，service 层统一解析（显式 `explicit` / 自动 `auto`）。
2. `create_general_task(conn, payload)` — `skill_id` 有值走显式匹配，无值走自动匹配（`_resolve_general_skill`）。HTTP API 和 MCP tool 共用此函数，无特化分支。
3. `FEATURE_MCP=true && MCP_HMAC_SECRET` 为空或纯空白 → 应用启动失败（`RuntimeError`），不静默降级。校验使用 `.strip()` 后判空。
4. MCP 工具调用审计状态统一：`ok | forbidden | auth_failed | error`，单次调用仅尝试单点写入一次审计；DB 故障时 best-effort 不阻断主流程。

---

## 文件清单

### 新建文件（8 + 5 测试）

| 文件 | 职责 |
|------|------|
| `backend/app/mcp/__init__.py` | 包初始化 |
| `backend/app/mcp/server.py` | FastMCP 实例 + auth middleware 组装 + ASGI app 导出 |
| `backend/app/mcp/auth.py` | HMAC-SHA256 签名验证 ASGI 中间件（HTTP 401） |
| `backend/app/mcp/identity.py` | `im_user_bindings` 查询 + `McpIdentity` dataclass |
| `backend/app/mcp/tool_gate.py` | 全局白名单 + 角色门控 + source_skill→allowed_tools 矩阵 |
| `backend/app/mcp/acl.py` | 对象 ACL（owner_im_subject 匹配） |
| `backend/app/mcp/audit.py` | `mcp_audit_log` 写入（容错：失败仅记 logger） |
| `backend/app/mcp/tools.py` | 7 个 MCP tool 定义 + 公共前置检查 wrapper |
| `backend/tests/unit/test_mcp_auth.py` | 验签 6 项（AC 13-18） |
| `backend/tests/unit/test_mcp_tool_gate.py` | 门禁 9 项（AC 1-9） |
| `backend/tests/unit/test_mcp_list_reviews.py` | list_reviews ACL 2 项（AC 10-11） |
| `backend/tests/unit/test_mcp_general_task.py` | auto-match + 一致性（AC 12 + V2 扩展） |
| `backend/tests/unit/test_mcp_object_acl.py` | IDOR 2 项（AC 19-20） |

### 修改文件（7 个）

| 文件 | 修改内容 |
|------|---------|
| `backend/app/core/database_pg.py` | 新增 `mcp_audit_log` + `im_user_bindings` 表定义；迁移新增 `owner_im_subject` 列 + UNIQUE/CHECK 约束 |
| `backend/app/core/config.py` | Settings 新增 3 字段：`feature_mcp`、`mcp_hmac_secret`、`mcp_timestamp_tolerance_sec` |
| `backend/app/main.py` | feature gate + fail-closed 校验 + 条件挂载 MCP |
| `backend/app/services/review_service.py` | `list_reviews()` 新增可选参数 `owner_im_subject` |
| `backend/app/schemas/general_tasks.py` | `GeneralTaskRequest.skill_id` 改为 `Optional[str] = None` |
| `backend/app/services/general_task_service.py` | `create_general_task()` 统一 skill 解析 + 新增 `_resolve_general_skill()` |
| `backend/app/api/v1/general_tasks.py` | 适配 `skill_id=None`（Pydantic 已允许，endpoint 无需改动但需确认 422 行为） |

---

## 实现顺序

```
Step 1: config.py 新增 3 个配置项（含 fail-closed 约束）
Step 2: database_pg.py 新增 2 张表 + 迁移（owner_im_subject + UNIQUE + CHECK）
  ↓
Step 3: mcp/audit.py（审计写入）
Step 4: mcp/identity.py（身份查询）
Step 5: mcp/tool_gate.py（门禁逻辑）
Step 6: mcp/acl.py（对象 ACL）
  ↓
Step 7: mcp/auth.py（HMAC 中间件，依赖 audit）
Step 8: mcp/tools.py（7 个工具，依赖 identity/gate/acl/audit + 现有 service）
Step 9: mcp/server.py（组装 FastMCP + middleware）
  ↓
Step 10: 现有文件修改
  - main.py 挂载（fail-closed：secret 为空则启动失败）
  - review_service.py 改 list_reviews 签名
  - general_tasks schema: skill_id → Optional[str] = None
  - general_task_service.py: 统一 skill 解析（显式/自动）
  - general_tasks API endpoint: 确认兼容
  ↓
Step 11: 测试文件（canonical 20 项 + V2 扩展 5 项 = 25 项验收）
```

---

## 各步骤详细设计

### Step 1: `backend/app/core/config.py` 新增配置项

在 `Settings` dataclass 中新增 3 个字段，在 `get_settings()` 中读取环境变量：

```python
feature_mcp: bool               # FEATURE_MCP, default False
mcp_hmac_secret: str            # MCP_HMAC_SECRET, default ""
mcp_timestamp_tolerance_sec: int # MCP_TIMESTAMP_TOLERANCE_SEC, default 300
```

**Fail-closed 硬约束**：`FEATURE_MCP=true` 时 `MCP_HMAC_SECRET` 必须非空（`.strip()` 后判空，防止纯空白绕过）。校验在 `main.py` startup 阶段执行，不满足则抛出 `RuntimeError` 终止应用启动。不允许静默降级（不挂载但继续运行）。

### Step 2: `backend/app/core/database_pg.py` 新增表 + 迁移

**`im_user_bindings` 表**：
- `binding_id` (PK), `im_platform`, `im_user_id`, `platform_user_id`, `role`(viewer/reviewer/admin), `display_name`, `is_active`, `created_at`, `updated_at`
- UNIQUE(im_platform, im_user_id)

**`mcp_audit_log` 表**：
- `audit_id` (PK), `im_platform`, `im_user_id`, `mcp_tool_name`, `source_skill`, `params_hash`, `result_status`, `error_code`, `run_id`, `matched_skill_id`, `skill_match_method`, `duration_ms`, `created_at`
- CheckConstraint: `result_status IN ('ok','forbidden','auth_failed','error')`

**迁移**（插入位置：`_migrations` 列表末尾，PR7 迁移之后）：

```python
# 追加到 _migrations 列表末尾
"ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS owner_im_subject VARCHAR",
```

在 `conn.commit()` 前、PR7 索引创建之后，新增两段显式 DDL 块（与现有 `ck_skills_execution_profile` / `uq_installs_user_listing` 风格一致）：

```python
# MCP: im_user_bindings UNIQUE constraint
conn.execute(text("""
    DO $$ BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conname = 'uq_im_bindings_platform_user'
              AND conrelid = 'im_user_bindings'::regclass
        ) THEN
            ALTER TABLE im_user_bindings
                ADD CONSTRAINT uq_im_bindings_platform_user
                UNIQUE(im_platform, im_user_id);
        END IF;
    END $$;
"""))

# MCP: mcp_audit_log result_status CHECK constraint
conn.execute(text("""
    DO $$ BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM pg_constraint
            WHERE conname = 'ck_audit_result_status'
              AND conrelid = 'mcp_audit_log'::regclass
        ) THEN
            ALTER TABLE mcp_audit_log
                ADD CONSTRAINT ck_audit_result_status
                CHECK (result_status IN ('ok', 'forbidden', 'auth_failed', 'error'));
        END IF;
    END $$;
"""))
```

### Step 3: `backend/app/mcp/audit.py`

**只暴露一个函数** `write_audit_log_safe`，所有审计写入均使用独立连接：

```python
def write_audit_log_safe(*, im_platform, im_user_id, mcp_tool_name,
                         source_skill=None, params_hash=None, result_status,
                         error_code=None, run_id=None, matched_skill_id=None,
                         skill_match_method=None, duration_ms=None) -> None:
    """用独立 DB 连接写审计日志，立即 commit。

    不接受请求级 conn 参数——避免被 deps.get_db() 的异常回滚吞掉。
    失败仅记 logger.exception，不抛异常。
    """
```

**设计理由**：`deps.get_db()` 在异常路径会 `conn.rollback()`（见 `deps.py:40-41`）。若审计写入复用请求连接，forbidden/error 路径的审计会被回滚丢失。统一使用 `get_conn()` 获取独立连接 + 立即 `commit()`，确保审计记录不受业务事务影响。

### Step 4: `backend/app/mcp/identity.py`

```python
@dataclass
class McpIdentity:
    binding_id: str
    im_platform: str
    im_user_id: str
    platform_user_id: str
    role: str           # viewer | reviewer | admin
    display_name: str | None
    im_subject: str     # f"{im_platform}:{im_user_id}"

def resolve_identity(conn, *, im_platform: str, im_user_id: str) -> McpIdentity | None:
    """查询 im_user_bindings，返回 McpIdentity 或 None（未绑定）。"""
```

### Step 5: `backend/app/mcp/tool_gate.py`

硬编码 3 张配置表 + 一个检查函数：

```python
GLOBAL_WHITELIST = {"search_kb", "create_review", "get_review_status",
                    "get_review_report", "list_reviews", "run_general_task"}
# list_skills 默认关闭

ROLE_GATE = {  # tool -> minimum_role
    "search_kb": "viewer", "get_review_status": "viewer",
    "get_review_report": "viewer", "list_reviews": "viewer",
    "create_review": "reviewer", "run_general_task": "reviewer",
    "list_skills": "viewer",
}

SOURCE_SKILL_MATRIX = {
    "review-assistant": {"create_review","get_review_status","get_review_report","list_reviews"},
    "kb-search": {"search_kb"},
    "general-task": {"run_general_task"},
}
# list_skills 故意不在任何 source_skill 的 allowed_tools 中。
# 它是管理性工具（全局默认关闭 + 不在白名单），当前 Phase 1 的 3 个 nanobot skill
# 均无权调用。未来 Phase 3 管理端 skill 可按需新增矩阵条目。
# check_tool_gate 对 list_skills 的拦截路径：不在 GLOBAL_WHITELIST → FORBIDDEN（先于矩阵检查）。

ROLE_HIERARCHY = {"viewer": 0, "reviewer": 1, "admin": 2}

def check_tool_gate(*, tool_name: str, role: str, source_skill: str | None) -> str | None:
    """返回 None=通过，否则返回 error_code 字符串。

    检查顺序：
    1. 全局白名单 → FORBIDDEN
    2. source_skill 有效性 → UNKNOWN_SOURCE_SKILL（None 或空也触发）
    3. source_skill→tool 矩阵 → SKILL_TOOL_MISMATCH
    4. 角色门控 → FORBIDDEN
    """
```

### Step 6: `backend/app/mcp/acl.py`

```python
def check_review_access(conn, *, run_id: str, identity: McpIdentity) -> str | None:
    """检查当前身份是否有权访问指定 review_run。

    规则：
    - admin 角色：总是通过
    - owner_im_subject == identity.im_subject：通过
    - owner_im_subject IS NULL（历史 Web run）：仅 admin 可通过 IM 访问
    - 其他：返回 OWNER_MISMATCH
    """
```

### Step 7: `backend/app/mcp/auth.py` — HMAC 签名验证中间件

ASGI 中间件，包裹在 MCP ASGI app 外层：

1. 仅处理 POST（MCP `tools/call` 是 JSON-RPC over POST）
2. 读 body → 解析 JSON-RPC → 提取 `params._meta`
3. 校验 timestamp（±300s）→ `TIMESTAMP_EXPIRED`
4. 校验 nonce（内存 dict + 5min TTL，定期清理）→ `NONCE_REPLAYED`
5. 计算签名 → 比对 → `SIGNATURE_MISMATCH`
6. 失败：`write_audit_log_safe(result_status='auth_failed')` → HTTP 401 + 纯 JSON（非 JSON-RPC）
7. 通过：注入 `scope["state"]["mcp_meta"]` → 调用下游 ASGI app

**签名计算** (`compute_signature`)：
```python
string_to_sign = "\n".join([TOOL_NAME, IM_PLATFORM, IM_USER_ID, SOURCE_SKILL,
                            TIMESTAMP, NONCE, SHA256(canonical_json(args))])
# canonical_json = json.dumps(args, sort_keys=True, separators=(",", ":"))
signature = HMAC-SHA256(secret, string_to_sign)
```

**畸形请求体容错**：JSON 解析失败时所有字段填 `"unknown"`，`params_hash = SHA256(raw body)`。

**body 重读**：middleware 读完 body 后缓存，重新包装为可重读的 ASGI receive callable。

**非 tools/call 请求**（如 `initialize`、`tools/list`）：不验签，直接放行。

### Step 8: `backend/app/mcp/tools.py` — 7 个 MCP 工具

公共模式（每个 tool 内部）：
```
1. 从 ctx.request_context 获取 mcp_meta（auth middleware 通过 scope["state"] 注入）
2. resolve_identity → IDENTITY_NOT_BOUND → 抛 McpToolError
3. check_tool_gate → 对应 error_code → 抛 McpToolError
4. [如需] check_review_access → OWNER_MISMATCH → 抛 McpToolError
5. 调用现有 service 函数（HTTP API 与 MCP 共用同一 service 入口与同一 skill resolver）
6. 返回结果
```

**审计单点写入规则**：

审计 **只在 wrapper 层写入一次**，不在 precheck 内部写。`_mcp_tool_precheck` 拒绝时仅抛 `McpToolError`（携带 `result_status` + `error_code`），由 wrapper 统一 catch 后写审计。流程如下：

```python
def mcp_tool_wrapper(tool_name: str):
    """装饰器工厂：tool_name 通过闭包绑定为常量，避免依赖 meta 提取。
    用法：@mcp_tool_wrapper("create_review")"""
    def decorator(tool_func):
        async def wrapped(ctx, conn, **kwargs):
            # audit_params 在 try 外初始化为全 unknown 兜底值
            audit_params = {
                "im_platform": "unknown", "im_user_id": "unknown",
                "mcp_tool_name": tool_name,  # 闭包常量，不依赖 meta
                "source_skill": None,
                "result_status": "error", "error_code": "WRAPPER_INIT_FAILED",
            }
            try:
                meta = _get_mcp_context(ctx)  # 在 try 内，异常走 except
                audit_params.update(
                    im_platform=meta.get("im_platform", "unknown"),
                    im_user_id=meta.get("im_user_id", "unknown"),
                    source_skill=meta.get("source_skill"),
                )
                identity = _mcp_tool_precheck(ctx, conn, meta)  # 抛 McpToolError
                result = await tool_func(ctx, conn, identity=identity, **kwargs)
                audit_params.update(result_status="ok", error_code=None)
            except McpToolError as e:
                audit_params.update(result_status=e.result_status, error_code=e.error_code)
                # 返回 JSON-RPC error
            except Exception as e:
                audit_params.update(result_status="error", error_code=type(e).__name__)
                # 返回 JSON-RPC error
            finally:
                write_audit_log_safe(**audit_params)  # 独立连接，不受业务回滚影响

        return wrapped   # decorator 返回 wrapped
    return decorator      # 工厂返回 decorator
```

关键保证：
- `audit_params` 在 `try` 外以全 `"unknown"` 初始化，即使 `_get_mcp_context` 抛异常也能在 `finally` 写出兜底审计
- `_get_mcp_context` 在 `try` 内执行，异常走 `except Exception` 分支
- 审计写入在 `finally` 块中，路径唯一，不会双写也不会漏记
- 使用 `write_audit_log_safe`（独立连接 + 立即 commit），不会被 `deps.get_db()` 的异常回滚吞掉
- `McpToolError` 携带 `result_status`（`"forbidden"`）和 `error_code`（如 `"IDENTITY_NOT_BOUND"`）

提取公共逻辑为 `_mcp_tool_precheck(ctx, conn, meta)` 函数 + 自定义 `McpToolError(result_status, error_code, message)` 异常类。

**7 个工具详细**：

| 工具 | 调用的 service 函数 | 特殊逻辑 |
|------|-------------------|---------|
| `create_review` | `review_service.create_review_with_progress(conn, payload)` | 返回 `(run_id, status)` 后，在同一请求内立即执行 `UPDATE review_runs SET owner_im_subject = %s WHERE run_id = %s` + `conn.commit()`。时序：service 内部已 commit INSERT → MCP tool UPDATE owner → commit。存在极小窗口（INSERT 到 UPDATE 之间）owner 为 NULL，可接受（查询侧已兼容 NULL 语义）。记录 `matched_skill_id` + `skill_match_method` |
| `get_review_status` | `fetch_one(conn, "SELECT ... FROM review_runs WHERE run_id = %s")` | `check_review_access` ACL 前置 |
| `get_review_report` | `review_service.get_review_detail(conn, run_id)` | `check_review_access` ACL 前置 |
| `list_reviews` | `review_service.list_reviews(conn, owner_im_subject=identity.im_subject)` | 非 admin 自动注入 `owner_im_subject` 过滤；admin 不传（查全部） |
| `search_kb` | `retrieval.search_kb_hybrid(query, doc_ids, top_k)` | 返回精简结果（chunk_text, doc_title, score） |
| `list_skills` | `skill_service.list_skills(conn)` | **Phase 1 不可调用**：不在 GLOBAL_WHITELIST，tool gate 返回 FORBIDDEN。工具代码仍注册（预留 Phase 3 管理端 skill 开启），但 Phase 1 验收预期为拦截 |
| `run_general_task` | `general_task_service.create_general_task(conn, payload)` | `skill_id` 可选：有值走显式 `explicit`，无值走自动 `auto`（统一由 service 层 `_resolve_general_skill` 处理） |

**`run_general_task` skill 解析**：MCP tool 传入 `{"input_text": ..., "input_files": [...]}` 时不含 `skill_id`，service 层自动匹配。传入 `{"skill_id": "xxx", ...}` 时走显式匹配。与 HTTP `POST /api/v1/general-tasks` 行为完全一致。

**关键决策**：
- 不修改 `create_review_with_progress` 签名 — MCP tool 在 service 返回后立即 UPDATE `owner_im_subject` + commit。存在 INSERT 到 UPDATE 之间的极小窗口 owner 为 NULL，但查询侧已兼容 NULL 语义（仅 admin 可通过 IM 访问 NULL owner 的 run），可接受
- `GeneralTaskRequest.skill_id` 统一改为 `Optional[str] = None`（schema 层），`create_general_task()` 内统一解析。HTTP API 和 MCP tool 共用同一条 service 路径，无特化分支，无双轨行为

### Step 9: `backend/app/mcp/server.py`

```python
from mcp.server.fastmcp import FastMCP
from app.mcp.auth import HmacAuthMiddleware
from app.mcp.tools import register_tools

def create_mcp_app():
    """创建带 auth middleware 的 MCP ASGI app。"""
    mcp = FastMCP("yxdp2-mcp", stateless_http=True, json_response=True)
    register_tools(mcp)
    mcp_asgi = mcp.streamable_http_app()
    return HmacAuthMiddleware(mcp_asgi)
```

### Step 10: 现有文件修改

**`backend/app/main.py`** — startup 阶段新增 MCP 配置校验 + 幂等条件挂载：
```python
@app.on_event("startup")
def startup() -> None:
    # ... 现有初始化 ...

    # MCP integration (feature-gated, fail-closed, idempotent)
    if get_settings().feature_mcp:
        if not get_settings().mcp_hmac_secret.strip():
            raise RuntimeError(
                "FEATURE_MCP=true but MCP_HMAC_SECRET is empty. "
                "Refusing to start without HMAC secret (fail-closed). "
                "Set MCP_HMAC_SECRET or disable FEATURE_MCP."
            )
        if not getattr(app.state, "mcp_mounted", False):
            from app.mcp.server import create_mcp_app
            app.mount("/mcp", create_mcp_app())
            app.state.mcp_mounted = True
            logger.info("MCP endpoint mounted at /mcp")
```

**幂等挂载防护**：使用 `app.state.mcp_mounted` 标记，防止测试环境或 uvicorn `--reload` 热重载时重复挂载。

**`backend/app/services/review_service.py`** `list_reviews()` — 新增参数 `owner_im_subject: Optional[str] = None`：
```python
if owner_im_subject:
    where_clauses.append("rr.owner_im_subject = %s")
    params.append(owner_im_subject)
```
Web 端不传此参数，行为完全不变。

**`backend/app/schemas/general_tasks.py`** — `skill_id` 改 Optional：
```python
class GeneralTaskRequest(BaseModel):
    skill_id: Optional[str] = None  # None 时由 service 自动匹配
    input_text: str
    input_files: list[str] = Field(default_factory=list)
    options: dict = Field(default_factory=dict)
```

**`backend/app/services/general_task_service.py`** — `create_general_task()` 统一 skill 解析：
```python
def create_general_task(conn, payload: dict) -> dict:
    skill_id = payload.get("skill_id")
    skill_match_method = "explicit"

    if not skill_id:
        # 自动匹配：查 general_flexible + published + installed 的 skill
        skill_id, skill_match_method = _resolve_general_skill(conn)
        if not skill_id:
            raise ValueError("NO_MATCHING_SKILL")

    # 后续 Gate 1-5 不变（skill exists / profile / published / installed / version）...
```
新增 `_resolve_general_skill(conn)` 函数：
```python
def _resolve_general_skill(conn) -> tuple[str | None, str]:
    """查 execution_profile='general_flexible' + status='published' + installed 的 skill。
    单个直接返回；多个按 updated_at DESC 取第一个。
    返回 (skill_id, "auto") 或 (None, "auto")。"""
```

**`backend/app/api/v1/general_tasks.py`** — Pydantic 已允许 `skill_id=None`，endpoint 代码 `payload.model_dump()` 传入 service，service 统一处理。无需改动 endpoint 代码，但需确认：不传 `skill_id` 时 HTTP 422 不再触发（改由 service 层 `NO_MATCHING_SKILL` ValueError → endpoint 返回 422）。

---

### Step 11: 测试文件（25 项验收）

全部使用 `unittest.TestCase` + `MagicMock` + `@patch` 模式，与项目现有测试约定一致。

#### Canonical 20 项（AC 1-20）

| 测试文件 | AC 编号 | 测试方式 |
|---------|--------|---------|
| `test_mcp_tool_gate.py` | 1-9 | 直接单测 `check_tool_gate()`（AC 1,3,4,6,7,8,9）+ mock tool wrapper（AC 2,5） |
| `test_mcp_list_reviews.py` | 10-11 | Mock DB + 验证 `owner_im_subject` 过滤逻辑 |
| `test_mcp_general_task.py` | 12 | Mock DB 返回 general_flexible skill，验证 auto-match |
| `test_mcp_auth.py` | 13-18 | 单测 `compute_signature()`（AC 13）+ 单测 middleware（AC 14-18） |
| `test_mcp_object_acl.py` | 19-20 | 直接单测 `check_review_access()` |

#### V2 扩展 5 项（AC 21-25）

| 测试文件 | AC 编号 | 测试内容 |
|---------|--------|---------|
| `test_mcp_general_task.py` | 21 | HTTP `POST /general-tasks` 不传 `skill_id` + 存在可用 general skill → 自动匹配成功 |
| `test_mcp_general_task.py` | 22 | HTTP `POST /general-tasks` 不传 `skill_id` + 无可用 general skill → 422 `NO_MATCHING_SKILL` |
| `test_mcp_general_task.py` | 23 | MCP `run_general_task` 与 HTTP 同输入得到同匹配语义（一致性） |
| `test_mcp_auth.py` | 24 | `FEATURE_MCP=true` + `MCP_HMAC_SECRET` 为空串或纯空白 → 启动抛 `RuntimeError` |
| `test_mcp_tool_gate.py` + `test_mcp_auth.py` | 25 | 审计覆盖完整性（DB 可写前提下）：`test_mcp_tool_gate.py` 覆盖 ok / forbidden / error 三种（wrapper 路径）；`test_mcp_auth.py` 覆盖 auth_failed（中间件路径，AC 14-16 已含落库断言，此处计入总覆盖） |

---

## 依赖

```bash
pip install "mcp[cli]"  # MCP Python SDK (fastmcp)
```

---

## 验证方式

```bash
# 1. 运行全部 MCP 单测（25 项）
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_mcp_auth \
  backend.tests.unit.test_mcp_tool_gate \
  backend.tests.unit.test_mcp_list_reviews \
  backend.tests.unit.test_mcp_general_task \
  backend.tests.unit.test_mcp_object_acl -v

# 2. 验证现有测试无回归（重点：general_task 相关）
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s backend/tests -p 'test_*.py' -v

# 3. 启动 server 验证 fail-closed（空串 + 纯空白均应失败）
FEATURE_MCP=true MCP_HMAC_SECRET="" uvicorn app.main:app --reload
# 预期：启动失败，RuntimeError
FEATURE_MCP=true MCP_HMAC_SECRET="   " uvicorn app.main:app --reload
# 预期：启动失败，RuntimeError（.strip() 后为空）

# 4. 启动 server 验证 MCP 端点
FEATURE_MCP=true MCP_HMAC_SECRET=test-secret uvicorn app.main:app --reload
# /mcp 端点应可访问（无签名返回 401）

# 5. 验证 HTTP API skill_id 可选行为
curl -X POST http://localhost:8000/api/v1/general-tasks \
  -H "Content-Type: application/json" \
  -d '{"input_text": "test"}'
# 预期：有可用 skill 则成功，无则 422 NO_MATCHING_SKILL
```

---

## 风险与应对

| 风险 | 严重度 | 应对 |
|------|--------|------|
| MCP SDK `ctx.request_context` 访问 ASGI scope 的 API 细节待验证 | 中 | 备选：使用 Python `contextvars` 传递 mcp_meta |
| `create_review_with_progress` 返回后到 UPDATE owner_im_subject 之间的窗口期 | 低 | service 内部已 commit INSERT，MCP tool 随后 UPDATE + commit。窗口期内 owner 为 NULL，查询侧已兼容（NULL owner 仅 admin 可通过 IM 访问） |
| auth middleware 读 body 后 MCP SDK 无法再读 | 中 | 缓存 body 后构造可重读的 ASGI receive |
| `skill_id` 改 Optional 后旧 HTTP 调用者行为变化 | 低 | 旧调用者必传 `skill_id`，行为不变（走显式匹配）；不传时新增自动匹配能力，向后兼容 |
| `FEATURE_MCP=true` + 空 secret 导致启动硬失败 | 低 | 回滚：`FEATURE_MCP=false` 可恢复无 MCP 启动路径；`FEATURE_MCP` 默认 `false` 确保未配置环境不受影响 |

---

## Phase 2: nanobot 部署与 IM 接入

**前置条件**：Phase 1 MCP Server 已部署可访问。

### 交付物

| 文件/目录 | 内容 |
|----------|------|
| `infra/nanobot/Dockerfile` | nanobot 容器镜像（基于 `python:3.11-slim`，`pip install nanobot-ai==0.1.4.post3`） |
| `infra/nanobot/config/` | 挂载卷目录：`NANOBOT.md`、`.env`、`config.json` |
| `docker-compose.yml` | 新增 `nanobot` 服务，`restart: unless-stopped`，volume 挂载 config 目录 |
| `backend/app/services/nanobot_admin_service.py` | 容器重启 API（调用 Docker API 重启 nanobot 容器） |

### 关键步骤

1. **Dockerfile**：安装 `nanobot-ai`，ENTRYPOINT 为 `nanobot gateway`
2. **NANOBOT.md 配置**：
   - LLM provider 指向共用 Qwen 实例（`LLM_API_BASE` / `LLM_API_KEY` / `LLM_MODEL_NAME`）
   - MCP Server 配置：指向 `http://yxdp2-backend:8000/mcp`（容器内网）
   - 禁用危险内置工具：`shell`、`file_write`、`file_delete`（黑名单模式）
   - `file_read` 默认禁用
   - `web_search` 保持开放
3. **飞书/钉钉 Channel 配置**：
   - 飞书：App ID + App Secret + WebSocket 长连接（无需公网 IP）
   - 钉钉：Stream 模式 AppKey + AppSecret
   - 凭据通过 `.env` 注入，不写入镜像
4. **Docker Compose 编排**：
   - `nanobot` 依赖 `backend`（`depends_on`）
   - config 目录通过 `volumes` 挂载
   - 网络：与 backend 同网段，可访问 `http://backend:8000/mcp`
5. **容器重启联动**：
   - `nanobot_admin_service.py` 通过 Docker SDK（`docker` Python 包）重启指定容器
   - 需要 Docker socket 挂载（`/var/run/docker.sock`）
   - 暴露为管理端 API endpoint（需 admin 权限）

### 验证方式

```bash
docker-compose up -d
# 飞书/钉钉发送 "你好" → nanobot LLM 直答
# 飞书/钉钉发送 "搜索阿莫西林" → 通过 MCP 调用 search_kb → 返回 KB 结果
```

---

## Phase 3: 3 个路由 Skill + SSE→IM 推送 + 管理端配置

**前置条件**：Phase 2 nanobot 已部署，IM 通道已通。

### 交付物

| 文件/目录 | 内容 |
|----------|------|
| `infra/nanobot/config/skills/review-assistant/SKILL.md` | 审评助手 skill（路由到 `create_review` + `get_review_status` + `get_review_report` + `list_reviews`） |
| `infra/nanobot/config/skills/kb-search/SKILL.md` | 知识库搜索 skill（路由到 `search_kb`） |
| `infra/nanobot/config/skills/general-task/SKILL.md` | 通用任务 skill（路由到 `run_general_task`） |
| `backend/app/mcp/sse_bridge.py` | SSE→IM 进度推送桥接（订阅审评 SSE 流，转发进度到 MCP 响应） |
| `backend/app/api/v1/nanobot_admin.py` | 管理端 API：IM 用户绑定 CRUD、工具白名单开关、容器重启触发 |
| `frontend/src/app/(admin)/nanobot/` | 管理端 UI：IM 绑定管理、工具配置、nanobot 状态监控 |

### 关键步骤

1. **3 个 Skill.md 编写**：
   - `review-assistant`：当用户上传处方/病历文件 + 要求审评/点评时激活。调用 MCP `create_review`，轮询 `get_review_status`，完成后调 `get_review_report` 返回结果。用户查历史用 `list_reviews`。
   - `kb-search`：当用户询问药物知识、用药指南、药品说明书等时激活。调用 MCP `search_kb`。
   - `general-task`：当用户上传非医疗文件或要求通用处理（翻译、总结、分析等）时激活。调用 MCP `run_general_task`。
   - 每个 skill 的 `_meta` 必须携带 `source_skill` 字段，与 `SOURCE_SKILL_MATRIX` 对齐。

2. **SSE→IM 推送桥接**：
   - 审评是异步任务（可能耗时数十秒到数分钟）
   - MCP `create_review` 返回 `run_id` + `status=queued` 后，skill 需要轮询 `get_review_status` 直到完成
   - 备选方案：MCP tool 内部阻塞等待完成（简单但占连接）vs nanobot skill 循环轮询（推荐）

3. **`IM_REPORT_STRICT_MODE` 配置**：
   - `true`（默认）：IM 只推送报告摘要（headline + risk_level + 问题数），详情需登录 Web 查看
   - `false`：IM 推送完整报告（含 finding 详情），附 Web 链接

4. **管理端 API + UI**：
   - IM 用户绑定 CRUD（`im_user_bindings` 表）
   - 全局工具白名单开关（如启用/禁用 `list_skills`）
   - nanobot 容器状态查看 + 手动重启
   - 配置变更后自动触发容器重启

### 验证方式

```bash
# 飞书发送处方图片 + "请审评" → 收到审评进度 → 收到报告摘要
# 飞书发送 "搜索头孢用药禁忌" → 收到 KB 搜索结果
# 飞书发送文档 + "帮我总结" → 收到通用任务处理结果
# 管理后台绑定新 IM 用户 → 该用户可通过 IM 使用平台
```

---

## Phase 4: 生产加固、升级回归、回滚

**前置条件**：Phase 3 联调完成，功能可用。

### 交付物

| 项目 | 内容 |
|------|------|
| 安全加固 | nonce 存储迁移到 Redis（多实例部署）、HMAC secret 轮转机制、审计日志归档策略 |
| 监控告警 | MCP 调用成功率/延迟监控、审计日志异常告警（auth_failed 突增）、nanobot 容器健康检查 |
| 回滚方案 | `FEATURE_MCP=false` 一键关闭 MCP 端点；nanobot 容器独立停止不影响 Web 功能 |
| 升级回归测试 | nanobot 版本升级验证清单（pin `0.1.4.post3`，升级前需通过全部验收） |
| 文档 | 运维手册（部署、配置变更、故障排查）、IM 用户使用指南 |

### 关键步骤

1. **Redis nonce 存储**：
   - Phase 1 使用内存 dict（单实例足够）
   - 生产多实例部署时改为 Redis SET + TTL
   - 配置项：`MCP_NONCE_BACKEND=memory|redis`

2. **HMAC Secret 轮转**：
   - 支持双 secret（`MCP_HMAC_SECRET` + `MCP_HMAC_SECRET_PREV`）
   - 验签时先用当前 secret，失败用 prev secret
   - 轮转流程：更新 prev → 更新 current → 重启 nanobot 容器

3. **回滚策略**：
   - **MCP 层回滚**：`FEATURE_MCP=false`，重启 backend，`/mcp` 端点消失，nanobot MCP 调用失败但 IM 对话（路径 A）仍可用
   - **nanobot 整体回滚**：`docker-compose stop nanobot`，不影响 Web 端任何功能
   - **数据库兼容**：新增的表/列均为 additive（不删除旧列），回滚无需 DB 迁移

4. **升级回归清单**（nanobot 版本升级时）：
   - 全部验收测试通过
   - 飞书/钉钉长连接重连正常
   - MCP tool 调用端到端验证
   - 内置工具黑名单生效确认
   - 性能基线对比（LLM 响应延迟、MCP 调用延迟）

---

## Implementation Guardrails

开发过程中必须遵守以下约束，违反视为实现缺陷：

1. **禁止 MCP 特化分支逻辑**：HTTP API 与 MCP tool 必须共用同一 service 函数。不允许在 service 层出现 `if source == "mcp"` 类型的分叉代码。skill 解析（显式/自动）在 service 层统一处理，调用方（HTTP endpoint 或 MCP tool）不感知匹配策略。

2. **禁止双轨描述**：本文件中不允许同时存在"旧规则 + 新规则"的并存描述。`skill_id` 在本文件中只有一种定义：`Optional[str] = None`。任何引用 `skill_id` 为必填的旧描述已被删除。

3. **任何新增条款必须与 canonical 一致**：本文件新增的 V2 扩展（AC 21-25、fail-closed 启动、审计覆盖规则）均为 canonical 要求的细化实现，不与 canonical 冲突。若发现冲突，以 canonical 为准并更新本文件。

4. **审计无盲区、无双写**：每次 MCP tool 调用（含 auth 中间件拦截）仅尝试单点写入一次审计；DB 故障时 best-effort 不阻断主流程。审计写入只在单点发生：auth 中间件层的 `write_audit_log_safe`（auth_failed）和 tool wrapper `finally` 块（ok/forbidden/error）。所有审计使用独立 DB 连接（`write_audit_log_safe`），不受请求连接的事务回滚影响。`result_status` 只允许 `ok | forbidden | auth_failed | error` 四个值，由 DB CHECK 约束强制。
