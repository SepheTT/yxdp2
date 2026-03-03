# Phase 3 实现计划：HMAC Proxy + 管理端配置 + 前端页面

> **Codex Review 修订版 v3.25** — 已修复 R1–R27 共 82 项发现。详细记录见 `nanobot-phase3-proxy-review-log.md`。

## Context

Phase 1（MCP 鉴权 + 7 工具 + 68 单测）和 Phase 2（nanobot 容器化 + Admin API + 10 单测）已合入 main。Phase 3 目标：打通 nanobot→MCP 全链路（签名注入）、管理端配置读取与部分更新、前端管理页面。

依据：`tasks/nanobot-integration-canonical-2026-03-01.md` Phase 3。

**分支**：`feat/nanobot-phase3-proxy` 从 `main` 创建。

**核心问题**：nanobot 原生 MCP 客户端不会注入 `_meta` 签名字段，后端 `HmacAuthMiddleware` 会拒绝所有未签名请求。需要一个 HMAC Proxy 在中间层完成签名注入。

**身份模型**：固定网关身份。Proxy 使用 `im_platform=nanobot, im_user_id=gateway` 签名所有请求。需在 `im_user_bindings` 中预置对应绑定记录（role=reviewer）。Phase 4 再做 per-user 身份透传。

**Phase 3 范围说明**：canonical Phase 3 还包括"SSE→IM 推送 + IM_REPORT_STRICT_MODE"，这部分依赖 nanobot IM 长连接实际接入，本次先聚焦 Proxy + 配置管理 + 前端页面三件基础设施。SSE→IM 推送作为 Phase 3.5 单独交付（需 nanobot SDK callback 或 webhook 方案调研）。

---

## 架构总览

```
IM 用户 → nanobot 容器
                ↓ (未签名 JSON-RPC tools/call)
         [HMAC Proxy 容器]  ← MCP_HMAC_SECRET + 固定身份
                ↓ (注入 _meta + HMAC 签名)
         backend:8000/mcp
                ↓ (HmacAuthMiddleware 验签)
         MCP 工具执行
```

Proxy 自动根据 tool_name 反查 source_skill（tool_gate.py SOURCE_SKILL_MATRIX 的反向映射）。

---

## 文件清单

### 新建文件（10 个）

| # | 文件 | 职责 |
|---|------|------|
| 1 | `infra/hmac-proxy/proxy.py` | HMAC 签名代理（aiohttp，~150 行） |
| 2 | `infra/hmac-proxy/Dockerfile` | proxy 容器镜像 |
| 3 | `infra/hmac-proxy/requirements.txt` | aiohttp 依赖 |
| 4 | `backend/app/services/nanobot_config_service.py` | 配置文件读写 + 格式验证 |
| 5 | `backend/app/api/v1/nanobot_config.py` | 配置管理 API（GET config, PUT env, PUT agent, POST reload） |
| 6 | `backend/tests/unit/test_hmac_proxy.py` | proxy 签名逻辑单测 |
| 7 | `backend/tests/unit/test_nanobot_config.py` | 配置服务单测 |
| 8 | `backend/tests/unit/test_nanobot_config_api.py` | 配置 API 单测 |
| 9 | `backend/tests/unit/test_dedup_migration.py` | 去重迁移场景单测 |
| 10 | `frontend/src/app/(admin)/nanobot-config/page.tsx` | 前端管理页面 |

### 更新文件（2 个，已存在）

| # | 文件 | 变更内容 |
|---|------|---------|
| 11 | `infra/nanobot/config/agents/main.md` | system prompt 增强（异步轮询指引） |
| 12 | `infra/nanobot/config/mcp-servers.yaml` | URL 改为 proxy（`http://hmac-proxy:9000/`） |

### 修改文件（8 个）

| 文件 | 修改内容 |
|------|---------|
| `docker-compose.yml` | 新增 hmac-proxy 服务 + backend 挂载 nanobot 配置卷 + NANOBOT_CONFIG_DIR |
| `backend/app/core/config.py` | 新增 `im_report_strict_mode`, `nanobot_config_dir` |
| `backend/app/core/database_pg.py` | ADD CONSTRAINT 前插入去重 SQL（清理历史重复行） |
| `backend/app/main.py` | 注册 nanobot_config router（feature_mcp gate） |
| `backend/app/services/bootstrap.py` | 预置 nanobot-gateway 身份绑定（UPSERT） |
| `backend/app/api/v1/nanobot_admin.py` | 返回值用 `ok()`/`fail()` 包装（匹配前端 ApiEnvelope 协议） |
| `frontend/src/components/Sidebar.tsx` | ADMIN_ITEMS 追加"IM 助手"导航项 |
| `frontend/src/lib/api.ts` | 新增 nanobot config API 方法 |

---

## 实现顺序

```
Part A: HMAC Proxy（打通链路）
  Step 1: infra/hmac-proxy/ (proxy.py + Dockerfile + requirements.txt)
  Step 2: docker-compose.yml 新增 hmac-proxy 服务
  Step 3: nanobot mcp-servers.yaml 指向 proxy
  Step 4: bootstrap.py 预置 gateway 身份绑定
  Step 5: test_hmac_proxy.py

Part B: 管理端配置 API
  Step 6: config.py 新增配置项
  Step 7: nanobot_config_service.py
  Step 8: nanobot_config.py API + main.py 注册
  Step 9: test_nanobot_config.py + test_nanobot_config_api.py + test_dedup_migration.py + 迁移 test_nanobot_admin_api.py 断言

Part C: 前端管理页面
  Step 10: api.ts 新增 nanobot API 方法
  Step 11: Sidebar.tsx 追加导航
  Step 12: nanobot-config/page.tsx
```

---

## Part A: HMAC Proxy

### Step 1: `infra/hmac-proxy/proxy.py`

轻量 aiohttp 反向代理，核心逻辑：

```python
"""HMAC signing proxy for nanobot → yxdp2 MCP Server.

Intercepts JSON-RPC tools/call requests from nanobot,
injects _meta fields with HMAC-SHA256 signature, forwards to backend.
Non-tools/call requests are passed through unchanged.
"""
import hashlib, hmac, json, logging, os, time, uuid
from aiohttp import web, ClientSession, ClientTimeout

logger = logging.getLogger("hmac-proxy")

# Config from env
UPSTREAM = os.environ["MCP_UPSTREAM_URL"]        # http://backend:8000/mcp
SECRET = os.environ["MCP_HMAC_SECRET"]
if not SECRET:
    raise SystemExit("FATAL: MCP_HMAC_SECRET is empty, refusing to start")
IM_PLATFORM = os.environ.get("IM_PLATFORM", "nanobot")
IM_USER_ID = os.environ.get("IM_USER_ID", "gateway")

# Reverse mapping: tool_name → source_skill
# 精确镜像 backend/app/mcp/tool_gate.py SOURCE_SKILL_MATRIX（仅 GLOBAL_WHITELIST 工具）
# list_skills 不在 GLOBAL_WHITELIST 中（默认关闭），故不映射
TOOL_TO_SKILL = {
    "create_review": "review-assistant",
    "get_review_status": "review-assistant",
    "get_review_report": "review-assistant",
    "list_reviews": "review-assistant",
    "search_kb": "kb-search",
    "run_general_task": "general-task",
}

UPSTREAM_TIMEOUT = ClientTimeout(total=30)

def compute_signature(tool_name, arguments, source_skill, ts, nonce):
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"))
    args_hash = hashlib.sha256(canonical.encode()).hexdigest()
    sts = "\n".join([tool_name, IM_PLATFORM, IM_USER_ID, source_skill, ts, nonce, args_hash])
    return hmac.new(SECRET.encode(), sts.encode(), hashlib.sha256).hexdigest()

def _jsonrpc_error(rpc_id, code, message, http_status=502):
    """Build a JSON-RPC error response."""
    err = {"jsonrpc": "2.0", "id": rpc_id,
           "error": {"code": code, "message": message}}
    return web.Response(body=json.dumps(err).encode(), status=http_status,
                        content_type="application/json")

async def _forward(body: bytes, rpc_id=None) -> web.Response:
    """Forward raw body to upstream with timeout + error handling."""
    try:
        async with session.post(UPSTREAM, data=body,
                                headers={"Content-Type": "application/json"},
                                timeout=UPSTREAM_TIMEOUT) as resp:
            return web.Response(body=await resp.read(), status=resp.status,
                                content_type="application/json")
    except Exception as exc:
        logger.error("upstream error: %s", exc)
        return _jsonrpc_error(rpc_id, -32603, "upstream unavailable")

async def handle(request):
    body = await request.read()
    try:
        rpc = json.loads(body)
    except json.JSONDecodeError:
        return await _forward(body)

    # 防御：非 dict 的 JSON 体（如 [] 或标量）直接透传
    if not isinstance(rpc, dict):
        return await _forward(body)

    rpc_id = rpc.get("id")

    if rpc.get("method") != "tools/call":
        return await _forward(body, rpc_id)

    # 防御：params 非 dict
    params = rpc.get("params", {})
    if not isinstance(params, dict):
        return _jsonrpc_error(rpc_id, -32600, "invalid params", http_status=400)

    tool_name = params.get("name", "")
    arguments = params.get("arguments", {})
    if not isinstance(arguments, dict):
        arguments = {}
    source_skill = TOOL_TO_SKILL.get(tool_name, "general-task")
    ts = str(int(time.time()))
    nonce = str(uuid.uuid4())
    sig = compute_signature(tool_name, arguments, source_skill, ts, nonce)

    params["_meta"] = {
        "im_platform": IM_PLATFORM,
        "im_user_id": IM_USER_ID,
        "source_skill": source_skill,
        "gateway_timestamp": ts,
        "gateway_nonce": nonce,
        "gateway_signature": sig,
    }
    rpc["params"] = params

    return await _forward(json.dumps(rpc).encode(), rpc_id)

session = None

async def on_startup(app):
    global session
    session = ClientSession(timeout=UPSTREAM_TIMEOUT)

async def on_cleanup(app):
    await session.close()

app = web.Application()
app.router.add_post("/", handle)
app.router.add_post("/{path:.*}", handle)
app.on_startup.append(on_startup)
app.on_cleanup.append(on_cleanup)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    web.run_app(app, port=int(os.environ.get("PROXY_PORT", "9000")))
```

关键设计：
- 仅拦截 `tools/call`，其他方法（`tools/list` 等）直接透传
- `TOOL_TO_SKILL` 精确映射 `GLOBAL_WHITELIST` 中的 6 个工具（不含 `list_skills`，它默认关闭不在白名单中）
- 签名算法与 `auth.py:compute_signature()` 完全一致
- 固定身份：`IM_PLATFORM=nanobot`, `IM_USER_ID=gateway`
- 超时 30s + 上游错误返回 JSON-RPC error（`-32603`），消息固定为 `"upstream unavailable"`（不泄露实现细节）
- 防御性解析：非 dict JSON 体直接透传；params/arguments 非 dict 时返回 `-32600`
- 错误响应保留原始 `rpc.id`，确保客户端可正确匹配请求

### `infra/hmac-proxy/Dockerfile`

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY proxy.py .
ENTRYPOINT ["python", "proxy.py"]
```

### `infra/hmac-proxy/requirements.txt`

```
aiohttp>=3.9.0
```

### Step 2: `docker-compose.yml` 变更

新增 hmac-proxy 服务 + backend 挂载 nanobot 配置卷：

```yaml
  hmac-proxy:
    image: yxdp2-hmac-proxy:latest  # 显式固定镜像名，确保 docker tag 目标稳定
    build:
      context: ./infra/hmac-proxy
      dockerfile: Dockerfile
    # 生产环境：替换 image 为 registry tag，移除 build
    # image: registry.example.com/yxdp2-hmac-proxy:${HMAC_PROXY_TAG:-latest}
    container_name: yxdp2-hmac-proxy
    depends_on:
      - backend
    ports:
      - "9000:9000"  # 开发调试用，生产可移除
    environment:
      MCP_UPSTREAM_URL: http://backend:8000/mcp
      MCP_HMAC_SECRET: ${MCP_HMAC_SECRET:?MCP_HMAC_SECRET is required}
      IM_PLATFORM: nanobot
      IM_USER_ID: gateway
      PROXY_PORT: "9000"
    restart: unless-stopped
```

> **Phase 3 交付范围**：本阶段 compose 使用 `build` 构建，适用于开发和测试环境。compose 中已预留 `image:` 注释行供生产启用。
> **生产 image:tag 切换**属于 Phase 4（生产加固）范围，包含：registry 推送流程、CI 集成、版本 tag 规范。Phase 3 不阻塞于此。

backend 服务新增卷挂载 + 环境变量：

```yaml
  backend:
    volumes:
      # ... 已有挂载 ...
      - ./infra/nanobot/config:/app/nanobot_config  # 新增：配置管理 CRUD
    environment:
      # ... 已有变量 ...
      NANOBOT_CONFIG_DIR: /app/nanobot_config       # 新增
```

nanobot 的 `depends_on` 改为 `hmac-proxy`（proxy 依赖 backend）。

### Step 3: `mcp-servers.yaml` 改为指向 proxy

```yaml
yxdp2:
  url: http://hmac-proxy:9000/
```

### Step 4: `bootstrap.py` 预置 gateway 身份（UPSERT）

分两处修改：

**Step 4a: `database_pg.py` — 去重放在 ADD CONSTRAINT 之前**

启动顺序是 `init_db()` → `ensure_seed_data()`。去重必须在 `ADD CONSTRAINT UNIQUE` 之前执行，否则有重复行时 ALTER TABLE 直接失败。在 `database_pg.py` 的 `uq_im_bindings_platform_user` 约束代码块**前面**插入：

```python
# 清理 im_user_bindings 历史重复行（每组保留最优一条）
# 每次启动执行，唯一约束建立后为 no-op
# 保留策略：活跃优先 → 最近更新 → 最近创建 → binding_id 稳定 tie-break
conn.execute(text("""
    DELETE FROM im_user_bindings
    WHERE binding_id NOT IN (
        SELECT DISTINCT ON (im_platform, im_user_id) binding_id
        FROM im_user_bindings
        ORDER BY im_platform, im_user_id,
                 is_active DESC NULLS LAST,
                 updated_at DESC NULLS LAST,
                 created_at DESC NULLS LAST,
                 binding_id DESC
    )
"""))
```

> 保留策略（4 级）：
> 1. `is_active DESC NULLS LAST` — 优先保留活跃绑定；NULL 视为最低优先级，排在 false 之后
> 2. `updated_at DESC NULLS LAST` — 同为 active 时优先保留最近更新的记录
> 3. `created_at DESC NULLS LAST` — updated_at 也相同/NULL 时回退到创建时间
> 4. `binding_id DESC` — 最终确定性 tie-break，不再主导业务语义
>
> 对于 gateway 行，Step 4b 的 UPSERT 会覆盖全部字段，去重保留哪条不影响最终结果。对于非 gateway 的其他用户绑定，此策略确保保留"最新活跃记录"。

**Step 4b: `bootstrap.py` — UPSERT gateway 身份**

在 `ensure_seed_data()` 末尾追加：

```python
# Nanobot gateway identity binding (原子 UPSERT)
execute(conn, """
    INSERT INTO im_user_bindings(
        binding_id, im_platform, im_user_id, platform_user_id,
        role, display_name, is_active, created_at, updated_at
    ) VALUES (%s, 'nanobot', 'gateway', 'nanobot-gateway',
              'reviewer', 'Nanobot Gateway', true, %s, %s)
    ON CONFLICT (im_platform, im_user_id) DO UPDATE SET
        role = 'reviewer',
        is_active = true,
        platform_user_id = EXCLUDED.platform_user_id,
        display_name = EXCLUDED.display_name,
        updated_at = EXCLUDED.updated_at
""", (str(uuid.uuid4()), now, now))
```

### Step 5: `test_hmac_proxy.py`

测试 proxy 的签名逻辑（不需要启动 aiohttp，直接测 `compute_signature` 和 `handle` 逻辑）：

**签名正确性（4 项）：**
1. 签名与 `auth.py:compute_signature` 输出一致
2. `TOOL_TO_SKILL` 映射覆盖所有 GLOBAL_WHITELIST 工具
3. _meta 注入包含全部 6 个字段
4. 非 tools/call 请求不注入 _meta

**防御性解析（4 项，v3 新增）：**
5. JSON body 为数组 `[]` → 直接透传，不 500
6. `params` 为非 dict（如字符串）→ 返回 JSON-RPC error `-32600`
7. `arguments` 为非 dict → 降级为空 dict，签名正常
8. 上游超时/异常 → 返回 JSON-RPC error `-32603` + 固定消息 `"upstream unavailable"` + 保留原始 `rpc.id`

---

## Part B: 管理端配置 API

### Step 6: `config.py` 新增配置项

```python
# Settings dataclass 新增：
im_report_strict_mode: bool      # IM_REPORT_STRICT_MODE, default true
nanobot_config_dir: str           # NANOBOT_CONFIG_DIR, default ""

# get_settings() 新增：
im_report_strict_mode=os.getenv("IM_REPORT_STRICT_MODE", "true").lower() in {"1", "true", "yes", "on"},
nanobot_config_dir=os.getenv("NANOBOT_CONFIG_DIR", "").strip(),
```

`nanobot_config_dir` 默认空字符串，表示不启用配置管理。非空时指向 nanobot config 目录（如 `./infra/nanobot/config` 或 `/app/nanobot_config`）。

### Step 7: `nanobot_config_service.py`

```python
"""Nanobot config file management — read/write config volume."""
import logging, os, re, shutil, tempfile
from pathlib import Path
from app.core.config import get_settings

logger = logging.getLogger(__name__)

def _config_dir() -> Path:
    d = get_settings().nanobot_config_dir
    if not d:
        raise ValueError("CONFIG_DIR_NOT_SET")
    p = Path(d)
    if not p.is_dir():
        raise ValueError("CONFIG_DIR_NOT_FOUND")
    return p

def get_config_snapshot() -> dict:
    """读取配置快照：agents/main.md + mcp-servers.yaml + .env 键值对。"""
    d = _config_dir()
    result = {}
    # agents/main.md
    agent_path = d / "agents" / "main.md"
    result["agent_md"] = agent_path.read_text(encoding="utf-8") if agent_path.exists() else ""
    # mcp-servers.yaml
    mcp_path = d / "mcp-servers.yaml"
    result["mcp_servers_yaml"] = mcp_path.read_text(encoding="utf-8") if mcp_path.exists() else ""
    # .env (parse key=value, mask secrets)
    env_path = d / ".env"
    result["env_vars"] = _parse_env_file(env_path) if env_path.exists() else {}
    return result

def update_env_var(key: str, value: str) -> None:
    """更新 .env 中单个变量（原子化写入）。"""
    # 输入验证：key 必须为合法 POSIX env var 名，value 不含换行
    if not key or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
        raise ValueError("INVALID_ENV_KEY")
    if "\n" in value or "\r" in value:
        raise ValueError("INVALID_ENV_VALUE")
    d = _config_dir()
    env_path = d / ".env"
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    found = False
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k == key:
                new_lines.append(f"{key}={value}")
                found = True
                continue
        new_lines.append(line)
    if not found:
        new_lines.append(f"{key}={value}")
    _atomic_write(env_path, "\n".join(new_lines) + "\n")

def update_agent_md(content: str) -> None:
    """更新 agents/main.md（原子化写入）。"""
    d = _config_dir()
    _atomic_write(d / "agents" / "main.md", content)

def _atomic_write(path: Path, content: str) -> None:
    """原子化写入：写临时文件（高层 API，保证写满） → rename。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        # fd 已被 os.fdopen 接管并关闭
        shutil.move(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise

def _parse_env_file(path: Path) -> dict:
    """解析 .env，返回键值对（敏感值脱敏）。"""
    import re as _re
    # 模式脱敏：key 包含这些子串则隐藏值（大小写不敏感）
    _SENSITIVE_PATTERN = _re.compile(
        r"(KEY|SECRET|TOKEN|PASSWORD|CREDENTIAL)", _re.IGNORECASE)
    # 白名单：确认非敏感的匹配项可放行
    _SAFE_KEYS = {"FEATURE_KEY", "NANOBOT_LOG_LEVEL"}
    result = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        v = v.strip().strip("'\"")
        masked = bool(_SENSITIVE_PATTERN.search(k)) and k not in _SAFE_KEYS
        result[k] = "***" if masked else v
    return result
```

### Step 8: `nanobot_config.py` API

```python
"""Nanobot config management API."""
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from app.api.deps import require_admin
from app.schemas.common import ok, fail  # 复用项目标准 ApiEnvelope 包装

router = APIRouter(prefix="/nanobot/config", tags=["nanobot-config"])

class UpdateEnvRequest(BaseModel):
    key: str
    value: str

class UpdateAgentMdRequest(BaseModel):
    content: str

_ERROR_MAP = {
    "CONFIG_DIR_NOT_SET": ("Nanobot config dir not configured", 501),
    "CONFIG_DIR_NOT_FOUND": ("Nanobot config dir not found", 404),
    "INVALID_ENV_KEY": ("Invalid env key format", 400),
    "INVALID_ENV_VALUE": ("Invalid env value (contains newline)", 400),
}

def _handle_error(e: ValueError):
    """返回 fail() envelope（匹配前端 requestJson 的 payload.error.message 解析路径）。"""
    code = str(e)
    msg, status = _ERROR_MAP.get(code, ("Operation failed", 500))
    return JSONResponse(status_code=status, content=fail(msg, code))

@router.get("")
def get_config(_admin: str = Depends(require_admin)):
    from app.services.nanobot_config_service import get_config_snapshot
    try:
        return ok(get_config_snapshot())
    except ValueError as e:
        return _handle_error(e)

@router.put("/env")
def update_env(req: UpdateEnvRequest, _admin: str = Depends(require_admin)):
    from app.services.nanobot_config_service import update_env_var
    try:
        update_env_var(req.key, req.value)
        return ok({"updated": True, "key": req.key})
    except ValueError as e:
        return _handle_error(e)

@router.put("/agent")
def update_agent(req: UpdateAgentMdRequest, _admin: str = Depends(require_admin)):
    from app.services.nanobot_config_service import update_agent_md
    try:
        update_agent_md(req.content)
        return ok({"updated": True})
    except ValueError as e:
        return _handle_error(e)

@router.post("/reload")
def reload_config(_admin: str = Depends(require_admin)):
    """更新配置后重启 nanobot 容器应用新配置。"""
    from app.services.nanobot_admin_service import restart_nanobot
    try:
        return ok(restart_nanobot())
    except ValueError as e:
        code = str(e)
        msg = "Container not found" if code == "CONTAINER_NOT_FOUND" else "Failed to restart"
        status = 404 if code == "CONTAINER_NOT_FOUND" else 502
        return JSONResponse(status_code=status, content=fail(msg, code))
```

`main.py` 注册（在现有 `if settings.feature_mcp:` 块内追加）：

```python
from app.api.v1.nanobot_config import router as nanobot_config_router
app.include_router(nanobot_config_router, prefix=settings.api_prefix)
```

**`nanobot_admin.py` 修复**（响应协议对齐）：

现有 `nanobot_admin.py` 返回裸 dict，前端 `requestJson()` 期望 `{success, data, error}` 信封格式。修改所有 return 为 `ok()`/`fail()` 包装：

```python
from app.schemas.common import ok, fail
from fastapi.responses import JSONResponse

@router.get("/status")
def nanobot_status(_admin: str = Depends(require_admin)):
    from app.services.nanobot_admin_service import get_nanobot_status
    return ok(get_nanobot_status())

@router.post("/restart")
def nanobot_restart(_admin: str = Depends(require_admin)):
    from app.services.nanobot_admin_service import restart_nanobot
    try:
        return ok(restart_nanobot())
    except ValueError as e:
        code = str(e)
        msg, status = _ERROR_MAP.get(code, ("Operation failed", 502))
        return JSONResponse(status_code=status, content=fail(msg, code))
```

> 所有 nanobot API **业务**成功响应用 `ok()` 包装：`{success: true, data: ..., error: null}`
> 所有 nanobot API **业务**错误响应用 `fail()` 包装：`{success: false, data: null, error: {code, message}}`
> 例外：`require_admin` 依赖抛出的 403 仍是 FastAPI 默认错误体（`{"detail": "..."}`），前端 `requestJson` 通过 `(payload as {detail?: string})?.detail` 回退路径可正确提取。

### Step 9: 测试

**`test_nanobot_config.py`**（8-9 项）：
- get_config_snapshot 读取正常目录
- get_config_snapshot 目录不存在 → ValueError
- update_env_var 更新已有 key
- update_env_var 追加新 key
- update_env_var 非法 key（含空格/中文/=）→ INVALID_ENV_KEY
- update_env_var value 含换行 → INVALID_ENV_VALUE
- _parse_env_file 模式脱敏（4 组）：
  - `MCP_HMAC_SECRET=xxx` → `***`（命中 SECRET）
  - `FEISHU_VERIFICATION_TOKEN=xxx` → `***`（命中 TOKEN，大小写不敏感）
  - `NANOBOT_LOG_LEVEL=DEBUG` → `DEBUG`（不含敏感子串，明文放行）
  - `FEATURE_KEY=abc` → 白名单放行测试（命中 KEY 但在 `_SAFE_KEYS` 中）

**`test_dedup_migration.py`**（4 项，覆盖历史重复数据迁移完整矩阵）：
- active vs inactive：INSERT 两条 `(nanobot, gateway)`（一条 is_active=true、一条 is_active=false），去重后仅保留 is_active=true 的记录，ADD CONSTRAINT UNIQUE 成功
- active-active 冲突（updated_at 不同）：INSERT 两条 `(nanobot, gateway)` 均 is_active=true，updated_at 分别为 `2026-01-01` 和 `2026-02-01`，去重后保留 updated_at=`2026-02-01` 的记录
- updated_at 相同/NULL 回退：INSERT 两条 `(nanobot, gateway)` 均 is_active=true、updated_at=NULL，created_at 分别为 `2026-01-01` 和 `2026-02-01`，去重后保留 created_at=`2026-02-01` 的记录；若 created_at 也相同则保留 binding_id 更大的记录
- 无重复行 no-op：仅 INSERT 一条记录，去重 SQL 后记录数不变，ADD CONSTRAINT UNIQUE 成功

**`test_nanobot_config_api.py`**（4-5 项）：
- GET /config 无 token → 403
- GET /config 目录未配置 → 501 + fail envelope
- PUT /env 正常更新 → ok envelope
- PUT /env 非法 key → 400 + fail envelope
- POST /reload 复用 restart

**`test_nanobot_admin_api.py` 断言迁移**（既有测试，必须同步修改）：

`nanobot_admin.py` 改用 `ok()`/`fail()` 后，响应格式从 `{"detail": {"error_code": ...}}` 变为 `{"success": false, "error": {"code": ..., "message": ...}}`。需迁移以下断言：

```python
# 迁移前（当前）：
self.assertEqual(resp.json()["detail"]["error_code"], "CONTAINER_NOT_FOUND")

# 迁移后：
body = resp.json()
self.assertFalse(body["success"])
self.assertEqual(body["error"]["code"], "CONTAINER_NOT_FOUND")
```

涉及测试方法：
- `test_restart_not_found_returns_404` — detail → fail envelope
- `test_restart_failed_returns_502` — detail → fail envelope
- `test_no_token_returns_403` — 保持不变（FastAPI 内置 403，非业务 fail）

---

## Part C: 前端管理页面

### Step 10: `api.ts` 新增方法

```typescript
// --- Nanobot Config ---
export type NanobotConfig = {
  agent_md: string;
  mcp_servers_yaml: string;
  env_vars: Record<string, string>;
};

export type NanobotStatus = {
  container_name: string;
  status: string;
  running: boolean;
  started_at: string | null;
};

export async function getNanobotConfig(adminToken: string): Promise<NanobotConfig> {
  return requestJson<NanobotConfig>("/nanobot/config", {
    headers: { "X-Admin-Token": adminToken },
  });
}

export async function getNanobotStatus(adminToken: string): Promise<NanobotStatus> {
  return requestJson<NanobotStatus>("/nanobot/status", {
    headers: { "X-Admin-Token": adminToken },
  });
}

export async function updateNanobotEnv(adminToken: string, key: string, value: string) {
  return requestJson("/nanobot/config/env", {
    method: "PUT",
    headers: { "X-Admin-Token": adminToken },
    body: JSON.stringify({ key, value }),
  });
}

export async function updateNanobotAgent(adminToken: string, content: string) {
  return requestJson("/nanobot/config/agent", {
    method: "PUT",
    headers: { "X-Admin-Token": adminToken },
    body: JSON.stringify({ content }),
  });
}

export async function restartNanobot(adminToken: string) {
  return requestJson("/nanobot/restart", {
    method: "POST",
    headers: { "X-Admin-Token": adminToken },
  });
}

export async function reloadNanobotConfig(adminToken: string) {
  return requestJson("/nanobot/config/reload", {
    method: "POST",
    headers: { "X-Admin-Token": adminToken },
  });
}
```

### Step 11: `Sidebar.tsx` 追加导航

在 `ADMIN_ITEMS` 数组末尾**无条件追加**（菜单始终可见，降级逻辑在页面内处理）：

```typescript
{
  label: "IM 助手",
  href: "/nanobot-config",
  icon: (/* robot SVG icon */),
},
```

> **降级策略**：后端路由在 `if settings.feature_mcp:` 块内注册，`FEATURE_MCP=false` 时 API 不可达。
> 页面 `useEffect` 初始化时调 `getNanobotStatus()`：
> - 成功 → 正常渲染 3 个 Card
> - 失败（`catch(e)`）→ 显示 Alert："IM 助手功能不可用：{e.message}。如需排查请查看后端日志。"
>
> **不依赖 HTTP status code 区分错误类型**：当前 `requestJson()` 只抛 `Error(message)`，不暴露 status。页面统一用 catch + 原始错误消息降级。
> 文案模板：`"IM 助手功能不可用：{e.message}。如需排查请查看后端日志。"`
> 尾部固定兜底指引（"查看后端日志"），确保即使 `e.message` 不够可读（如原始 HTTP 状态文本 "Not Found"），管理员也有明确排障路径。

### Step 12: `nanobot-config/page.tsx`

页面结构（3 个 Card）：

1. **容器状态** — Tag 显示 running/stopped、启动时间、重启按钮
2. **环境变量** — Table 显示 key/value（敏感值显示 ***）、行内编辑、保存
3. **Agent 配置** — TextArea 编辑 agents/main.md 内容、保存

> **范围说明**：`mcp-servers.yaml` 仅展示（只读），不提供编辑接口。该文件是基础设施配置（proxy URL），正常运维无需修改。需要修改时通过手动编辑或 CI 部署。

操作流程：修改配置 → 保存 → 点击"应用并重启" → POST /config/reload。

遵循现有 admin 页面模式：
- `"use client"` + `useState` + `useEffect`
- `message.useMessage()` 反馈
- `Form` + `Table` + `Card` (Ant Design)
- `X-Admin-Token` 从 localStorage 或 Input 获取

---

## 依赖变更

### 新增
- `infra/hmac-proxy/requirements.txt`: `aiohttp>=3.9.0`（仅 proxy 容器）

### 无变更
- backend `pyproject.toml` 无新增（复用已有 docker SDK）
- frontend `package.json` 无新增（复用已有 Ant Design）

---

## 验证方式

```bash
# 0. 上线前快照（回滚方案 B 依赖此步，不可跳过）
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
# 优先从运行容器取真实 image ID 打 tag（最准确）
# 回退：容器未运行但镜像存在（stopped / removed 场景）→ 按 :latest tag
CID=$(docker-compose ps -q hmac-proxy 2>/dev/null)
if [ -n "$CID" ]; then
  IMG_ID=$(docker inspect --format='{{.Image}}' "$CID")
  docker tag "$IMG_ID" yxdp2-hmac-proxy:pre-deploy \
    || { echo "ERROR: tag failed, aborting"; exit 1; }
elif docker image inspect yxdp2-hmac-proxy:latest >/dev/null 2>&1; then
  docker tag yxdp2-hmac-proxy:latest yxdp2-hmac-proxy:pre-deploy \
    || { echo "ERROR: tag failed, aborting"; exit 1; }
else
  echo "INFO: first deploy (no container, no image), rollback B unavailable until next deploy"
fi
# 然后构建新版本
docker-compose build hmac-proxy

# 1. 安装无新依赖（backend 无变更）
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend

# 2. 新增单测
PYTHONPYCACHEPREFIX=/tmp/pycache .venv/bin/python3 -m unittest \
  tests.unit.test_hmac_proxy \
  tests.unit.test_nanobot_config \
  tests.unit.test_nanobot_config_api \
  tests.unit.test_dedup_migration \
  tests.unit.test_nanobot_admin_api -v  # 含迁移后的断言

# 3. 全量测试无回归
PYTHONPYCACHEPREFIX=/tmp/pycache .venv/bin/python3 -m unittest discover -s tests -p 'test_*.py' -v

# 4. 端到端验证（需 .env 配置）
docker-compose up -d backend hmac-proxy nanobot
# Proxy 日志应显示启动成功
docker-compose logs hmac-proxy

# 5. 签名链路验证（通过 proxy 发请求，端口 9000 已映射到宿主机）
curl -X POST http://localhost:9000/ \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search_kb","arguments":{"query":"test","top_k":3}}}'
# 期望：proxy 注入签名 → backend 验签通过 → 返回 JSON-RPC 结果

# 6. Admin API 验证（响应应为 {success, data, error} envelope）
export ADMIN_TOKEN=dev-admin-token
curl -H "X-Admin-Token: $ADMIN_TOKEN" http://localhost:8000/api/v1/nanobot/config
# 期望：{"success": true, "data": {"agent_md": "...", ...}, "error": null}

curl -X PUT -H "X-Admin-Token: $ADMIN_TOKEN" -H "Content-Type: application/json" \
  http://localhost:8000/api/v1/nanobot/config/env \
  -d '{"key":"NANOBOT_LOG_LEVEL","value":"DEBUG"}'
# 期望：{"success": true, "data": {"updated": true, "key": "NANOBOT_LOG_LEVEL"}, ...}

curl -X POST -H "X-Admin-Token: $ADMIN_TOKEN" http://localhost:8000/api/v1/nanobot/config/reload

# 7. 负例验证 — fail() envelope + proxy 防御
# 7a. 非法 env key → 400 + fail envelope
curl -X PUT -H "X-Admin-Token: $ADMIN_TOKEN" -H "Content-Type: application/json" \
  http://localhost:8000/api/v1/nanobot/config/env \
  -d '{"key":"invalid key!","value":"x"}'
# 期望：HTTP 400 + {"success": false, "error": {"code": "INVALID_ENV_KEY", "message": "..."}}

# 7b. proxy 收到非 dict params → 400 + JSON-RPC error
curl -X POST http://localhost:9000/ \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":99,"method":"tools/call","params":"bad"}'
# 期望：HTTP 400 + {"jsonrpc":"2.0","id":99,"error":{"code":-32600,"message":"invalid params"}}

# 8. 前端验证
cd frontend && npm run dev
# 访问 http://localhost:3000/nanobot-config，验证页面加载和交互
```

---

## 回滚策略

proxy 是 nanobot→backend 签名链路的唯一注入点，回滚目标是**恢复 proxy 前的正常签名链路**，而非绕过签名。

**方案 A：修复并重启 proxy（推荐，最小中断 ~2-5s）**

```bash
# 修复 proxy 代码或配置后
docker-compose build hmac-proxy
docker-compose up -d hmac-proxy
# 验证
docker-compose logs --tail=20 hmac-proxy
```

> 重建镜像 + 容器替换期间有 ~2-5s 不可用窗口，nanobot 的 MCP 客户端会收到连接错误并自动重试。

**方案 B：回退到上一个已知正常的 proxy 镜像 tag**

前提：上线前已执行镜像 tag 保存（见验证方式第 0 步）。若 `pre-deploy` tag 不存在，脚本将 exit 1 中止，提示走方案 A 或 C。

```bash
docker-compose stop hmac-proxy
docker tag yxdp2-hmac-proxy:pre-deploy yxdp2-hmac-proxy:latest \
  || { echo "ERROR: pre-deploy tag not found, cannot rollback via B"; exit 1; }
docker-compose up -d --no-build hmac-proxy
```

> 生产环境 image:tag 回滚属于 Phase 4（生产加固）范围，不在此文档定义。

**方案 C：完全移除 proxy（降级到只读探活模式）**

```bash
# 1. mcp-servers.yaml 改回直连
cat > infra/nanobot/config/mcp-servers.yaml <<'EOF'
yxdp2:
  url: http://backend:8000/mcp
EOF

# 2. 重启 nanobot + 停止 proxy
docker-compose restart nanobot
docker-compose stop hmac-proxy
```

> ⚠️ 方案 C 后果：nanobot 直连 backend 但不带 `_meta` 签名，`tools/call` 会被 `HmacAuthMiddleware` 拒绝（401）。仅 `tools/list` 等非签名方法可用（探活/诊断）。**这不是功能等价回退**，业务工具调用将不可用，仅用于紧急排障。恢复业务需回到方案 A/B。
>
> 注意：`FEATURE_MCP=false` 会完全卸载 `/mcp` 端点（不是"仅关闭验签"），不可用作回滚手段。

---

## Codex Review 修复记录

共 27 轮 82 项发现，全部已修复。

完整记录见：[`tasks/nanobot-phase3-proxy-review-log.md`](nanobot-phase3-proxy-review-log.md)
