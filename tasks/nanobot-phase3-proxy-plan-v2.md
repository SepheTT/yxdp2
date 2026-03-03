# Phase 3 实现计划：HMAC Proxy + 管理端配置 + 前端页面

> **Codex Review 修订版** — 已修复 3 P0 + 5 P1 + 1 P2 共 9 项发现。

## Context

Phase 1（MCP 鉴权 + 7 工具 + 68 单测）和 Phase 2（nanobot 容器化 + Admin API + 10 单测）已合入 main。Phase 3 目标：打通 nanobot→MCP 全链路（签名注入）、管理端配置 CRUD、前端管理页面。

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

### 新建文件（11 个）

| # | 文件 | 职责 |
|---|------|------|
| 1 | `infra/hmac-proxy/proxy.py` | HMAC 签名代理（aiohttp，~120 行） |
| 2 | `infra/hmac-proxy/Dockerfile` | proxy 容器镜像 |
| 3 | `infra/hmac-proxy/requirements.txt` | aiohttp 依赖 |
| 4 | `backend/app/services/nanobot_config_service.py` | 配置文件读写 + 格式验证 |
| 5 | `backend/app/api/v1/nanobot_config.py` | 配置管理 API（GET/PUT config, GET/PUT env） |
| 6 | `backend/tests/unit/test_hmac_proxy.py` | proxy 签名逻辑单测 |
| 7 | `backend/tests/unit/test_nanobot_config.py` | 配置服务单测 |
| 8 | `backend/tests/unit/test_nanobot_config_api.py` | 配置 API 单测 |
| 9 | `frontend/src/app/(admin)/nanobot-config/page.tsx` | 前端管理页面 |
| 10 | `infra/nanobot/config/agents/main.md` | 更新：system prompt 增强（异步轮询指引） |
| 11 | `infra/nanobot/config/mcp-servers.yaml` | 更新：URL 改为 proxy |

### 修改文件（7 个）

| 文件 | 修改内容 |
|------|---------|
| `docker-compose.yml` | 新增 hmac-proxy 服务 + backend 挂载 nanobot 配置卷 + NANOBOT_CONFIG_DIR |
| `backend/app/core/config.py` | 新增 `im_report_strict_mode`, `nanobot_config_dir` |
| `backend/app/main.py` | 注册 nanobot_config router（feature_mcp gate） |
| `backend/app/services/bootstrap.py` | 预置 nanobot-gateway 身份绑定（UPSERT） |
| `backend/app/api/v1/nanobot_admin.py` | 返回值用 `ok()` 包装（匹配前端 ApiEnvelope 协议） |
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
  Step 9: test_nanobot_config.py + test_nanobot_config_api.py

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

async def _forward(body: bytes) -> web.Response:
    """Forward raw body to upstream with timeout + error handling."""
    try:
        async with session.post(UPSTREAM, data=body,
                                headers={"Content-Type": "application/json"},
                                timeout=UPSTREAM_TIMEOUT) as resp:
            return web.Response(body=await resp.read(), status=resp.status,
                                content_type="application/json")
    except Exception as exc:
        logger.error("upstream error: %s", exc)
        err = {"jsonrpc": "2.0", "id": None,
               "error": {"code": -32603, "message": f"proxy upstream error: {type(exc).__name__}"}}
        return web.Response(body=json.dumps(err).encode(), status=502,
                            content_type="application/json")

async def handle(request):
    body = await request.read()
    try:
        rpc = json.loads(body)
    except json.JSONDecodeError:
        return await _forward(body)

    if rpc.get("method") != "tools/call":
        return await _forward(body)

    # Inject _meta + signature
    params = rpc.get("params", {})
    tool_name = params.get("name", "")
    arguments = params.get("arguments", {})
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

    return await _forward(json.dumps(rpc).encode())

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
- 超时 30s + 上游错误返回 JSON-RPC error（`-32603`），不暴露内部细节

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
    build:
      context: ./infra/hmac-proxy
      dockerfile: Dockerfile
    container_name: yxdp2-hmac-proxy
    depends_on:
      - backend
    ports:
      - "9000:9000"  # 开发调试用，生产可移除
    environment:
      MCP_UPSTREAM_URL: http://backend:8000/mcp
      MCP_HMAC_SECRET: ${MCP_HMAC_SECRET}
      IM_PLATFORM: nanobot
      IM_USER_ID: gateway
      PROXY_PORT: "9000"
    restart: unless-stopped
```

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

在 `ensure_seed_data()` 末尾追加。使用 UPSERT 确保已有但 stale/inactive 的记录被修复：

```python
# Nanobot gateway identity binding (for HMAC proxy fixed identity)
# UPSERT: if exists but stale (wrong role, inactive), fix it
gw = fetch_one(conn, "SELECT binding_id, role, is_active FROM im_user_bindings "
               "WHERE im_platform = %s AND im_user_id = %s",
               ("nanobot", "gateway"))
if not gw:
    execute(conn, """
        INSERT INTO im_user_bindings(
            binding_id, im_platform, im_user_id, platform_user_id,
            role, display_name, is_active, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, true, %s, %s)
    """, (str(uuid.uuid4()), "nanobot", "gateway", "nanobot-gateway",
          "reviewer", "Nanobot Gateway", now, now))
elif gw["role"] != "reviewer" or not gw["is_active"]:
    execute(conn, """
        UPDATE im_user_bindings SET role = 'reviewer', is_active = true, updated_at = %s
        WHERE binding_id = %s
    """, (now, gw["binding_id"]))
```

### Step 5: `test_hmac_proxy.py`

测试 proxy 的签名逻辑（不需要启动 aiohttp，直接测 `compute_signature` 函数）：

1. 签名与 `auth.py:compute_signature` 输出一致
2. `TOOL_TO_SKILL` 映射覆盖所有 GLOBAL_WHITELIST 工具
3. _meta 注入包含全部 6 个字段
4. 非 tools/call 请求不注入 _meta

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
import logging, os, shutil, tempfile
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
    # 输入验证：key 必须为合法 env var 名（字母/数字/下划线），value 不含换行
    if not key or not all(c.isalnum() or c == "_" for c in key):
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
    """原子化写入：写临时文件 → rename（同文件系统）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    closed = False
    try:
        os.write(fd, content.encode("utf-8"))
        os.close(fd)
        closed = True
        shutil.move(tmp, path)
    except Exception:
        if not closed:
            os.close(fd)
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise

def _parse_env_file(path: Path) -> dict:
    """解析 .env，返回键值对（敏感值脱敏）。"""
    result = {}
    SENSITIVE = {"LLM_API_KEY", "MCP_HMAC_SECRET", "FEISHU_APP_SECRET",
                 "DINGTALK_APP_SECRET"}
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        v = v.strip().strip("'\"")
        result[k] = "***" if k in SENSITIVE else v
    return result
```

### Step 8: `nanobot_config.py` API

```python
"""Nanobot config management API."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from app.api.deps import require_admin
from app.schemas.common import ok  # 复用项目标准 ApiEnvelope 包装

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
    code = str(e)
    msg, status = _ERROR_MAP.get(code, ("Operation failed", 500))
    raise HTTPException(status_code=status, detail={"error_code": code, "message": msg})

@router.get("")
def get_config(_admin: str = Depends(require_admin)):
    from app.services.nanobot_config_service import get_config_snapshot
    try:
        return ok(get_config_snapshot())
    except ValueError as e:
        _handle_error(e)

@router.put("/env")
def update_env(req: UpdateEnvRequest, _admin: str = Depends(require_admin)):
    from app.services.nanobot_config_service import update_env_var
    try:
        update_env_var(req.key, req.value)
        return ok({"updated": True, "key": req.key})
    except ValueError as e:
        _handle_error(e)

@router.put("/agent")
def update_agent(req: UpdateAgentMdRequest, _admin: str = Depends(require_admin)):
    from app.services.nanobot_config_service import update_agent_md
    try:
        update_agent_md(req.content)
        return ok({"updated": True})
    except ValueError as e:
        _handle_error(e)

@router.post("/reload")
def reload_config(_admin: str = Depends(require_admin)):
    """更新配置后重启 nanobot 容器应用新配置。"""
    from app.services.nanobot_admin_service import restart_nanobot
    try:
        return ok(restart_nanobot())
    except ValueError as e:
        code = str(e)
        if code == "CONTAINER_NOT_FOUND":
            raise HTTPException(status_code=404, detail={"error_code": code})
        raise HTTPException(status_code=502, detail={"error_code": code})
```

`main.py` 注册（在现有 `if settings.feature_mcp:` 块内追加）：

```python
from app.api.v1.nanobot_config import router as nanobot_config_router
app.include_router(nanobot_config_router, prefix=settings.api_prefix)
```

**`nanobot_admin.py` 修复**（P0-2: 响应协议对齐）：

现有 `nanobot_admin.py` 返回裸 dict，前端 `requestJson()` 期望 `{success, data, error}` 信封格式。修改所有 return 为 `ok()` 包装：

```python
from app.schemas.common import ok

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
        ...  # 保持原有 HTTPException 逻辑不变
```

### Step 9: 测试

**`test_nanobot_config.py`**（6-7 项）：
- get_config_snapshot 读取正常目录
- get_config_snapshot 目录不存在 → ValueError
- update_env_var 更新已有 key
- update_env_var 追加新 key
- update_env_var 非法 key（含空格/=）→ INVALID_ENV_KEY
- update_env_var value 含换行 → INVALID_ENV_VALUE
- _parse_env_file 敏感值脱敏

**`test_nanobot_config_api.py`**（3-4 项）：
- GET /config 无 token → 403
- GET /config 目录未配置 → 501
- PUT /env 正常更新
- POST /reload 复用 restart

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

在 `ADMIN_ITEMS` 数组末尾追加：

```typescript
{
  label: "IM 助手",
  href: "/nanobot-config",
  icon: (/* robot SVG icon */),
},
```

### Step 12: `nanobot-config/page.tsx`

页面结构（3 个 Card）：

1. **容器状态** — Tag 显示 running/stopped、启动时间、重启按钮
2. **环境变量** — Table 显示 key/value（敏感值显示 ***）、行内编辑、保存
3. **Agent 配置** — TextArea 编辑 agents/main.md 内容、保存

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
# 1. 安装无新依赖（backend 无变更）
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend

# 2. 新增单测
PYTHONPYCACHEPREFIX=/tmp/pycache .venv/bin/python3 -m unittest \
  tests.unit.test_hmac_proxy \
  tests.unit.test_nanobot_config \
  tests.unit.test_nanobot_config_api -v

# 3. 全量测试无回归
PYTHONPYCACHEPREFIX=/tmp/pycache .venv/bin/python3 -m unittest discover -s tests -p 'test_*.py' -v

# 4. Docker 构建
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
docker-compose build hmac-proxy

# 5. 端到端验证（需 .env 配置）
docker-compose up -d backend hmac-proxy nanobot
# Proxy 日志应显示启动成功
docker-compose logs hmac-proxy

# 6. 签名链路验证（通过 proxy 发请求，端口 9000 已映射到宿主机）
curl -X POST http://localhost:9000/ \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"search_kb","arguments":{"query":"test","top_k":3}}}'
# 期望：proxy 注入签名 → backend 验签通过 → 返回 JSON-RPC 结果

# 7. Admin API 验证
export ADMIN_TOKEN=dev-admin-token
curl -H "X-Admin-Token: $ADMIN_TOKEN" http://localhost:8000/api/v1/nanobot/config
curl -X PUT -H "X-Admin-Token: $ADMIN_TOKEN" -H "Content-Type: application/json" \
  http://localhost:8000/api/v1/nanobot/config/env \
  -d '{"key":"NANOBOT_LOG_LEVEL","value":"DEBUG"}'
curl -X POST -H "X-Admin-Token: $ADMIN_TOKEN" http://localhost:8000/api/v1/nanobot/config/reload

# 8. 前端验证
cd frontend && npm run dev
# 访问 http://localhost:3000/nanobot-config，验证页面加载和交互
```

---

## Codex Review 修复记录

| # | 级别 | 发现 | 修复方式 |
|---|------|------|---------|
| 1 | P0 | backend 缺少 nanobot 配置卷挂载，CRUD 不可用 | compose backend 新增 `./infra/nanobot/config:/app/nanobot_config` + `NANOBOT_CONFIG_DIR` 环境变量 |
| 2 | P0 | 前后端响应协议不一致（裸 dict vs ApiEnvelope） | nanobot_admin.py + nanobot_config.py 所有 return 使用 `ok()` 包装（`app.schemas.common`） |
| 3 | P0 | hmac-proxy 无端口映射，验证 curl 不可达 | compose hmac-proxy 新增 `ports: ["9000:9000"]` |
| 4 | P1 | `TOOL_TO_SKILL` 含 `list_skills`（不在 GLOBAL_WHITELIST） | 移除 `list_skills` 条目，注释说明仅映射 GLOBAL_WHITELIST 6 个工具 |
| 5 | P1 | proxy 无超时/异常处理 | 提取 `_forward()` 辅助函数，`ClientTimeout(total=30)`，异常返回 JSON-RPC error |
| 6 | P1 | `_atomic_write` fd 处理 bug（`os.get_inheritable` 误用） | 改为 `closed` 布尔标记，保证 fd 不泄漏 |
| 7 | P1 | `update_env_var` 无输入验证 | 新增 key 格式校验（字母/数字/下划线）+ value 禁换行 |
| 8 | P1 | gateway 绑定只 INSERT 不修复 stale 记录 | 改为 UPSERT：存在但 role/is_active 不对时 UPDATE |
| 9 | P2 | 计划未覆盖 SSE→IM 推送 + IM_REPORT_STRICT_MODE | Context 节明确标注 Phase 3.5 延后交付 |
