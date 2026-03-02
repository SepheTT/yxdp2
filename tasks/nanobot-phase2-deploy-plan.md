# Phase 2 实现计划：Nanobot 部署与容器化

## Context

Phase 1（MCP Server + HMAC 鉴权 + 7 工具 + 68 项单测）已完成并合入 main。现执行 Phase 2：将 nanobot 容器化部署，通过 Docker Compose 编排，挂载配置卷，为后续 IM 接入做好基础设施准备。

依据：`tasks/nanobot-integration-canonical-2026-03-01.md` Phase 2 + `tasks/nanobot-mcp-impl-plan.md` Phase 2 交付物清单。

**范围**：容器化 + 配置模板（IM 凭据占位，不实际接入飞书/钉钉）。

**分支**：`feat/nanobot-phase2-deploy`，从 `main` 创建。

**唯一生效配置格式**：nanobot-ai 实际使用目录模式（`agents/main.md` + `mcp-servers.yaml`），CLI 命令 `nanobot run /app/config`。

**与 canonical/impl-plan 的术语映射**：
- canonical（`nanobot-integration-canonical-2026-03-01.md:231,285`）和 impl-plan（`nanobot-mcp-impl-plan.md:513,519`）使用的 `NANOBOT.md` 是 nanobot 早期术语/泛称。实际 nanobot-ai 0.1.4 的标准格式是 `agents/main.md`（YAML front-matter + markdown body），功能等价。
- `config.json` → 对应 `mcp-servers.yaml`（MCP Server 连接定义）
- `nanobot gateway` → 对应 `nanobot run /app/config`（目录模式启动）

本文件为 canonical（`nanobot-integration-canonical-2026-03-01.md`，唯一生效规范）的 Phase 2 实施补充，不得与 canonical 冲突。上述术语映射仅为落地时的格式适配说明，不改变 canonical 的架构约束和 Red Lines。

---

## _meta 签名生成责任与字段映射

### 问题背景

后端 `HmacAuthMiddleware`（`auth.py:243`）从 JSON-RPC 请求体 `params._meta` 中读取签名字段做验签。nanobot 原生 MCP 客户端**不会**自动生成这些字段。因此需要一个适配层在 nanobot 发出的 MCP 调用中注入 `_meta`。

### 后端期望的 `_meta` 字段（auth.py:243-294）

```json
{
  "params": {
    "name": "search_kb",
    "arguments": {"query": "阿莫西林"},
    "_meta": {
      "im_platform": "feishu",
      "im_user_id": "ou_abc123",
      "source_skill": "kb-search",
      "gateway_timestamp": "1709337600",
      "gateway_nonce": "uuid-v4",
      "gateway_signature": "hmac-sha256-hex"
    }
  }
}
```

### 签名计算公式（auth.py:98-118）

```
args_hash = SHA256(canonical_json(arguments))
string_to_sign = "\n".join([
    tool_name, im_platform, im_user_id, source_skill,
    timestamp, nonce, args_hash
])
signature = HMAC-SHA256(MCP_HMAC_SECRET, string_to_sign)
```

### Phase 2 方案：网关适配层（`infra/nanobot/config/agents/main.md` 中的 skill 指令）

**Phase 2 不实现自动签名注入**。原因：
- nanobot 原生 MCP 客户端不支持请求拦截/中间件
- 自动签名需要修改 nanobot 源码或写 proxy

**Phase 2 交付物仅含容器化 + 配置模板**。MCP 调用的签名注入在 Phase 3 通过以下方案之一解决：

| 方案 | 描述 | 复杂度 | 状态 |
|------|------|--------|------|
| A. HMAC Proxy | backend 前置一个轻量 HTTP proxy，拦截 nanobot→MCP 请求并注入 `_meta` 签名 | 中 | **推荐** |
| ~~B. 后端 bypass 模式~~ | ~~IP 白名单降级鉴权~~ | ~~低~~ | **禁止采用** — canonical Red Line #5 要求"未绑定身份用户禁止调用 MCP 工具"，bypass 会绕过 `_meta` 中的身份+签名校验 |
| C. nanobot plugin | 编写 nanobot MCP transport plugin，在发送前注入签名 | 高 | 备选 |

**Phase 2 验证 MCP 连通性的方法**：通过验证章节 Step 7 的 inline Python 脚本构造带签名的 JSON-RPC 请求，验证端到端链路。

---

## 文件清单

### 新建文件（6 个 + 2 测试 = 8 个）

| 文件 | 职责 |
|------|------|
| `infra/nanobot/Dockerfile` | nanobot 容器镜像（`python:3.11-slim` + `nanobot-ai`） |
| `infra/nanobot/config/agents/main.md` | nanobot 主 agent：YAML front-matter（model、mcpServers）+ system prompt |
| `infra/nanobot/config/mcp-servers.yaml` | MCP Server 连接配置（仅 URL，签名不在此层注入） |
| `infra/nanobot/config/.env.example` | 环境变量模板（IM 凭据占位、HMAC secret、LLM 配置） |
| `backend/app/services/nanobot_admin_service.py` | 容器管理服务：重启 nanobot、查状态（Docker SDK） |
| `backend/app/api/v1/nanobot_admin.py` | Admin API：POST /restart、GET /status（`require_admin` 鉴权） |
| `backend/tests/unit/test_nanobot_admin.py` | nanobot admin service 单测（4 项） |
| `backend/tests/unit/test_nanobot_admin_api.py` | nanobot admin API 层单测（3 项：403/404/502） |

### 修改文件（4 个）

| 文件 | 修改内容 |
|------|---------|
| `docker-compose.yml` | 新增 `nanobot` 服务 + backend 挂载 Docker socket |
| `backend/app/main.py` | 注册 nanobot_admin router（feature gate: `feature_mcp`） |
| `backend/app/core/config.py` | 新增 `nanobot_container_name: str`（默认 `"yxdp2-nanobot"`） |
| `backend/pyproject.toml` | dependencies 新增 `docker>=7.0.0` |

---

## 实现顺序

```
Step 1: config.py 新增 nanobot_container_name
Step 2: pyproject.toml 新增 docker 依赖
Step 3: infra/nanobot/Dockerfile
Step 4: infra/nanobot/config/ (agents/main.md + mcp-servers.yaml + .env.example)
Step 5: docker-compose.yml 新增 nanobot 服务 + backend Docker socket
Step 6: backend/app/services/nanobot_admin_service.py
Step 7: backend/app/api/v1/nanobot_admin.py + main.py 注册
Step 8: backend/tests/unit/test_nanobot_admin.py (service 层 4 项)
Step 9: backend/tests/unit/test_nanobot_admin_api.py (API 层 3 项)
```

---

## 各步骤详细设计

### Step 1: `config.py` 新增配置

在 `Settings` dataclass 中追加：
```python
nanobot_container_name: str  # NANOBOT_CONTAINER_NAME, default "yxdp2-nanobot"
```

在 `get_settings()` 返回值中追加：
```python
nanobot_container_name=os.getenv("NANOBOT_CONTAINER_NAME", "yxdp2-nanobot").strip(),
```

### Step 2: `pyproject.toml` 新增依赖

在 `dependencies` 列表中追加：
```toml
"docker>=7.0.0",
```

然后在 backend venv 中执行 `pip install .` 安装。

### Step 3: `infra/nanobot/Dockerfile`

```dockerfile
FROM python:3.11-slim
RUN pip install --no-cache-dir nanobot-ai==0.1.4.post3
WORKDIR /app
# Config directory mounted at runtime via volume
ENTRYPOINT ["nanobot", "run", "/app/config"]
```

要点：
- 不把配置打进镜像（通过 volume 挂载）
- 轻量镜像，仅安装 nanobot-ai
- ENTRYPOINT 为 `nanobot run /app/config`（目录模式，读取 agents/ + mcp-servers.yaml）

### Step 4: nanobot 配置文件（锁定 schema）

nanobot 使用目录模式配置，结构如下：

```
infra/nanobot/config/
├── agents/
│   └── main.md          # 主 agent（YAML front-matter + markdown instructions）
├── mcp-servers.yaml     # MCP Server 连接定义
└── .env.example         # 环境变量模板
```

#### `agents/main.md`（YAML front-matter + system prompt）

```markdown
---
name: 药学点评 IM 助手
model: ${LLM_MODEL_NAME}
mcpServers:
  - yxdp2
temperature: 0.1
---

你是药学点评系统的 IM 助手。你可以通过 MCP 工具帮助用户完成以下任务：

## 能力

1. **知识库搜索**：查询药品信息、用药指南、临床指南（search_kb）
2. **创建审评**：上传处方/病历文件后发起药学点评（create_review）
3. **查询审评状态**：查看审评进度（get_review_status）
4. **获取审评报告**：获取完成的审评详细报告（get_review_report）
5. **查看审评列表**：查看历史审评记录（list_reviews）
6. **通用任务**：翻译、总结、分析等通用处理（run_general_task）

## 规则

- 审评创建后需轮询状态直到完成，再获取报告返回给用户
- 涉及患者信息时提醒用户注意隐私保护
- 不确定时引导用户使用知识库搜索获取准确信息
```

#### `mcp-servers.yaml`

```yaml
yxdp2:
  url: http://backend:8000/mcp
```

注：此配置仅定义 MCP Server URL。nanobot 原生客户端会按标准 MCP 协议发送 `tools/call` 请求，但**不会**自动注入后端要求的 `_meta` 签名字段。Phase 2 仅验证容器启动和网络连通性，签名注入在 Phase 3 通过网关适配层解决（见上方"_meta 签名生成责任"章节）。

#### `.env.example`

```env
# === LLM ===
LLM_API_BASE=https://aiapi.chocwell.com/v1
LLM_API_KEY=your-api-key
LLM_MODEL_NAME=qwen3.5-27b

# === MCP ===
MCP_HMAC_SECRET=change-me-in-production

# === IM: Feishu (飞书) — Phase 3 启用 ===
# FEISHU_APP_ID=
# FEISHU_APP_SECRET=
# FEISHU_VERIFICATION_TOKEN=

# === IM: DingTalk (钉钉) — Phase 3 启用 ===
# DINGTALK_APP_KEY=
# DINGTALK_APP_SECRET=

# === Nanobot ===
NANOBOT_LOG_LEVEL=INFO
```

### Step 5: `docker-compose.yml`

**新增 nanobot 服务**（在 `frontend` 服务之后）：

```yaml
  nanobot:
    build:
      context: ./infra/nanobot
      dockerfile: Dockerfile
    container_name: yxdp2-nanobot
    depends_on:
      - backend
    env_file:
      - ./infra/nanobot/config/.env
    volumes:
      - ./infra/nanobot/config:/app/config:ro
    restart: unless-stopped
```

**backend 服务追加 Docker socket 挂载**：

```yaml
    volumes:
      - storage_data:/data/storage
      - /var/run/docker.sock:/var/run/docker.sock:ro
```

**Docker socket 安全风险声明**：
- 挂载 `/var/run/docker.sock` 赋予 backend 对宿主 Docker daemon 的控制能力
- 风险缓解措施：
  1. `:ro` 只读挂载（降低但不消除风险，Docker API 通过 socket 仍可读写）
  2. Admin API 仅 `require_admin`（X-Admin-Token）鉴权，拒绝匿名访问
  3. 服务层硬编码白名单：仅允许操作 `nanobot_container_name` 指定的容器（默认 `yxdp2-nanobot`），拒绝操作其他容器
  4. 所有操作写审计日志（复用 `mcp_audit_log` 或 backend 标准 logger）
- **风险接受**：此方案是 Docker SDK 管理容器的标准做法。如需更高安全性，可改为通过 SSH 或 Docker TCP API + TLS 远程管理，但增加部署复杂度。当前阶段接受此风险。

### Step 6: `nanobot_admin_service.py`

```python
"""Nanobot container management via Docker SDK.

Security: Only operates on the container named by settings.nanobot_container_name.
Docker socket (/var/run/docker.sock) must be mounted in the backend container.
"""
import logging
from app.core.config import get_settings

logger = logging.getLogger(__name__)

_ALLOWED_STATUS_FIELDS = ("container_name", "status", "running", "started_at")


def _get_container():
    """Get the nanobot container by configured name. Raises docker.errors.NotFound."""
    import docker
    client = docker.from_env()
    name = get_settings().nanobot_container_name
    return client.containers.get(name)


def get_nanobot_status() -> dict:
    """查询 nanobot 容器状态。"""
    import docker
    name = get_settings().nanobot_container_name
    try:
        container = _get_container()
        return {
            "container_name": name,
            "status": container.status,
            "running": container.status == "running",
            "started_at": container.attrs.get("State", {}).get("StartedAt"),
        }
    except docker.errors.NotFound:
        return {"container_name": name, "status": "not_found", "running": False}
    except Exception:
        logger.exception("Failed to query nanobot container status")
        return {"container_name": name, "status": "error", "running": False}


def restart_nanobot() -> dict:
    """重启 nanobot 容器（~2-3s 停机）。Raises on failure."""
    import docker
    name = get_settings().nanobot_container_name
    try:
        container = _get_container()
        container.restart(timeout=10)
        logger.info("Nanobot container '%s' restarted", name)
        return {"container_name": name, "restarted": True}
    except docker.errors.NotFound:
        raise ValueError("CONTAINER_NOT_FOUND")
    except docker.errors.APIError:
        logger.exception("Docker API error restarting nanobot '%s'", name)
        raise ValueError("RESTART_FAILED")
```

要点：
- 懒导入 `docker`（仅在调用时需要，避免启动时强依赖 Docker SDK）
- 白名单机制：仅操作 `nanobot_container_name` 指定的容器
- 异常使用固定错误码（`CONTAINER_NOT_FOUND`、`RESTART_FAILED`），不暴露内部细节
- `get_nanobot_status` 容错：任何异常返回 `status="error"` 而非 500

### Step 7: `nanobot_admin.py` API + `main.py` 注册

**`backend/app/api/v1/nanobot_admin.py`**：

```python
"""Nanobot admin API — container status + restart."""
from fastapi import APIRouter, Depends, HTTPException
from app.api.deps import require_admin

router = APIRouter(prefix="/nanobot", tags=["nanobot-admin"])

# 固定错误码映射（不透传 ValueError 文本）
_ERROR_MAP = {
    "CONTAINER_NOT_FOUND": ("Container not found", 404),
    "RESTART_FAILED": ("Failed to restart container", 502),
}


@router.get("/status")
def nanobot_status(_admin: str = Depends(require_admin)):
    from app.services.nanobot_admin_service import get_nanobot_status
    return get_nanobot_status()


@router.post("/restart")
def nanobot_restart(_admin: str = Depends(require_admin)):
    from app.services.nanobot_admin_service import restart_nanobot
    try:
        return restart_nanobot()
    except ValueError as e:
        error_code = str(e)
        message, status = _ERROR_MAP.get(error_code, ("Operation failed", 502))
        raise HTTPException(status_code=status, detail={"error_code": error_code, "message": message})
```

鉴权：复用现有 `require_admin`（`backend/app/api/deps.py:14`），通过 `X-Admin-Token` header 传递。

错误处理：service 层 raise `ValueError("CONTAINER_NOT_FOUND")` 等固定错误码，API 层通过 `_ERROR_MAP` 映射为标准 HTTP 错误，**不透传异常文本**。

**`main.py`** 修改：在模块级 `include_router` 区域追加（与 main.py:86-93 现有风格一致）：
```python
# 模块级条件注册（与其他 router 同位置，main.py:86-93 之后）
if settings.feature_mcp:
    from app.api.v1.nanobot_admin import router as nanobot_router
    app.include_router(nanobot_router, prefix=settings.api_prefix)
```

注意：使用模块级 `settings`（main.py:25 已初始化），不需要放在 `startup()` 内。

### Step 8: 测试

**`backend/tests/unit/test_nanobot_admin.py`**：

```python
"""Nanobot admin service tests — Mock Docker SDK."""
import unittest
from unittest.mock import patch, MagicMock


class TestNanobotAdminService(unittest.TestCase):

    @patch("app.services.nanobot_admin_service.get_settings")
    @patch("docker.from_env")
    def test_get_status_running(self, mock_docker_env, mock_settings):
        """Running container → status='running', running=True."""
        mock_settings.return_value.nanobot_container_name = "yxdp2-nanobot"
        mock_container = MagicMock()
        mock_container.status = "running"
        mock_container.attrs = {"State": {"StartedAt": "2026-03-02T00:00:00Z"}}
        mock_docker_env.return_value.containers.get.return_value = mock_container

        from app.services.nanobot_admin_service import get_nanobot_status
        result = get_nanobot_status()
        self.assertTrue(result["running"])
        self.assertEqual(result["status"], "running")

    @patch("app.services.nanobot_admin_service.get_settings")
    @patch("docker.from_env")
    def test_get_status_not_found(self, mock_docker_env, mock_settings):
        """Missing container → status='not_found', running=False."""
        import docker.errors
        mock_settings.return_value.nanobot_container_name = "yxdp2-nanobot"
        mock_docker_env.return_value.containers.get.side_effect = docker.errors.NotFound("gone")

        from app.services.nanobot_admin_service import get_nanobot_status
        result = get_nanobot_status()
        self.assertFalse(result["running"])
        self.assertEqual(result["status"], "not_found")

    @patch("app.services.nanobot_admin_service.get_settings")
    @patch("docker.from_env")
    def test_restart_success(self, mock_docker_env, mock_settings):
        """Restart calls container.restart(timeout=10)."""
        mock_settings.return_value.nanobot_container_name = "yxdp2-nanobot"
        mock_container = MagicMock()
        mock_docker_env.return_value.containers.get.return_value = mock_container

        from app.services.nanobot_admin_service import restart_nanobot
        result = restart_nanobot()
        self.assertTrue(result["restarted"])
        mock_container.restart.assert_called_once_with(timeout=10)

    @patch("app.services.nanobot_admin_service.get_settings")
    @patch("docker.from_env")
    def test_restart_not_found_raises(self, mock_docker_env, mock_settings):
        """Restart on missing container → ValueError."""
        import docker.errors
        mock_settings.return_value.nanobot_container_name = "yxdp2-nanobot"
        mock_docker_env.return_value.containers.get.side_effect = docker.errors.NotFound("gone")

        from app.services.nanobot_admin_service import restart_nanobot
        with self.assertRaises(ValueError):
            restart_nanobot()
```

**`backend/tests/unit/test_nanobot_admin_api.py`**（API 层，FastAPI TestClient）：

```python
"""Nanobot admin API tests — auth + error code mapping.

Strategy: Construct a standalone FastAPI app with the nanobot router mounted
directly, bypassing main.py's module-level `if settings.feature_mcp:` gate.
This avoids module-cache issues (main.py evaluates feature_mcp once at import
time; patching afterwards has no effect on already-registered routes).

Mock path for auth: patch app.api.deps.get_settings (where require_admin
reads admin_token at deps.py:10,22), NOT app.core.config.get_settings.
"""
import unittest
from unittest.mock import patch, MagicMock

from fastapi import FastAPI
from fastapi.testclient import TestClient

# Shared mock settings: admin_token configured
_MOCK_SETTINGS = MagicMock(admin_token="test-token")


def _make_app() -> FastAPI:
    """Build a minimal FastAPI app with nanobot_admin router mounted."""
    from app.api.v1.nanobot_admin import router as nanobot_router
    app = FastAPI()
    app.include_router(nanobot_router, prefix="/api/v1")
    return app


class TestNanobotAdminAPI(unittest.TestCase):

    def setUp(self):
        self.app = _make_app()
        self.client = TestClient(self.app, raise_server_exceptions=False)

    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_no_token_returns_403(self, _mock_settings):
        """Missing X-Admin-Token → 403."""
        resp = self.client.get("/api/v1/nanobot/status")
        self.assertEqual(resp.status_code, 403)

    @patch("app.services.nanobot_admin_service.restart_nanobot",
           side_effect=ValueError("CONTAINER_NOT_FOUND"))
    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_restart_not_found_returns_404(self, _mock_settings, _mock_restart):
        """CONTAINER_NOT_FOUND → 404 + error_code."""
        resp = self.client.post(
            "/api/v1/nanobot/restart",
            headers={"X-Admin-Token": "test-token"},
        )
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.json()["detail"]["error_code"], "CONTAINER_NOT_FOUND")

    @patch("app.services.nanobot_admin_service.restart_nanobot",
           side_effect=ValueError("RESTART_FAILED"))
    @patch("app.api.deps.get_settings", return_value=_MOCK_SETTINGS)
    def test_restart_failed_returns_502(self, _mock_settings, _mock_restart):
        """RESTART_FAILED → 502 + error_code."""
        resp = self.client.post(
            "/api/v1/nanobot/restart",
            headers={"X-Admin-Token": "test-token"},
        )
        self.assertEqual(resp.status_code, 502)
        self.assertEqual(resp.json()["detail"]["error_code"], "RESTART_FAILED")
```

---

## 依赖变更

`backend/pyproject.toml` 新增 `"docker>=7.0.0"` 到 `dependencies` 列表。

Backend 镜像通过 `pip install .` 构建（`Dockerfile:11`），自动安装所有 pyproject.toml 依赖。

nanobot 容器内的 `nanobot-ai` 仅在 `infra/nanobot/Dockerfile` 中安装，与 backend 依赖无关。

---

## 验证方式

**前置条件**：backend 需注入以下环境变量才能启用 MCP + Admin API：
```
FEATURE_MCP=true
MCP_HMAC_SECRET=test-secret
ADMIN_TOKEN=dev-admin-token
```

Docker daemon 前置条件（避免“本机无可用 docker socket，只能 mock”）：
- **本地直接跑 backend（macOS + colima）**：必须额外设置  
  `DOCKER_HOST=unix:///Users/ryan/.colima/default/docker.sock`
- **Docker Compose 跑 backend**：保持 `docker-compose.yml` 中  
  `- /var/run/docker.sock:/var/run/docker.sock:ro` 挂载即可（容器内使用 `/var/run/docker.sock`）

注入方式按运行场景区分：
- **本地直接跑 backend**（`uvicorn app.main:app --reload`）：写入 `backend/.env`，`config.py` 会自动加载。
- **Docker Compose**（`docker-compose up -d backend`）：写入 `docker-compose.yml` 的 `backend.environment` 或通过 `env_file` 引用。compose 场景下 `backend/.env` 不会被自动读取（容器内没有该文件），必须通过 compose 配置注入。

```bash
# 1. 安装新依赖（backend 目录）
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend
source .venv/bin/activate
pip install .

# 1.1 本机 Docker SDK 连通性自检（macOS + colima，本地直跑 backend 场景）
export DOCKER_HOST=unix:///Users/ryan/.colima/default/docker.sock
python3 -c "import docker; print(docker.from_env().ping())"
# 期望输出 True；否则不要继续做 restart 端到端验证

# 2. 单测（从 backend 目录，service + API 层）
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest tests.unit.test_nanobot_admin tests.unit.test_nanobot_admin_api -v

# 3. 全量测试无回归（从 backend 目录）
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s tests -p 'test_*.py' -v

# 4. Docker 构建验证（回到仓库根目录）
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2
docker-compose build nanobot

# 5. 启动验证（需要 nanobot .env + backend 环境变量已配置）
cp infra/nanobot/config/.env.example infra/nanobot/config/.env
# 编辑 infra/nanobot/config/.env 填入 LLM/MCP 实际值
docker-compose up -d backend nanobot
docker-compose logs nanobot

# 6. Admin API 验证（ADMIN_TOKEN 须与 backend 配置一致）
export ADMIN_TOKEN=dev-admin-token
curl -H "X-Admin-Token: $ADMIN_TOKEN" http://localhost:8000/api/v1/nanobot/status
curl -X POST -H "X-Admin-Token: $ADMIN_TOKEN" http://localhost:8000/api/v1/nanobot/restart

# 7. MCP 端到端签名验证（需 backend 已启动且 FEATURE_MCP=true + MCP_HMAC_SECRET=test-secret）
#    使用 Python 脚本构造带签名的 JSON-RPC 请求，验证 HMAC 鉴权链路
python3 -c "
import hashlib, hmac, json, time, uuid, urllib.request

SECRET = 'test-secret'  # 与 MCP_HMAC_SECRET 一致
TOOL = 'search_kb'
PLATFORM = 'feishu'
USER = 'test_user_001'
SKILL = 'kb-search'
ARGS = {'query': 'test', 'top_k': 3}

ts = str(int(time.time()))
nonce = str(uuid.uuid4())
args_hash = hashlib.sha256(json.dumps(ARGS, sort_keys=True, separators=(',',':')).encode()).hexdigest()
string_to_sign = '\n'.join([TOOL, PLATFORM, USER, SKILL, ts, nonce, args_hash])
sig = hmac.new(SECRET.encode(), string_to_sign.encode(), hashlib.sha256).hexdigest()

body = json.dumps({
    'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
    'params': {
        'name': TOOL,
        'arguments': ARGS,
        '_meta': {
            'im_platform': PLATFORM, 'im_user_id': USER,
            'source_skill': SKILL, 'gateway_timestamp': ts,
            'gateway_nonce': nonce, 'gateway_signature': sig,
        },
    },
}).encode()

req = urllib.request.Request('http://localhost:8000/mcp', data=body,
    headers={'Content-Type': 'application/json'})
try:
    resp = urllib.request.urlopen(req)
    print('Status:', resp.status)
    print('Body:', resp.read().decode()[:500])
except urllib.error.HTTPError as e:
    print('HTTP', e.code, e.read().decode()[:500])
"
# 期望：有效签名 → 200（可能返回业务错误如 IDENTITY_NOT_BOUND，但不是 401）
# 无效签名 → 401 SIGNATURE_MISMATCH
```

---

## Codex 评审修正记录

### Round 1

| # | 发现 | 修正 |
|---|------|------|
| 1 | 鉴权写成 `require_admin_token` + `Authorization: Bearer` | 改为 `require_admin`（deps.py:14）+ `X-Admin-Token` header |
| 2 | 依赖通过手工 `pip install docker` 安装 | 加入 `pyproject.toml` dependencies，Dockerfile `pip install .` 自动安装 |
| 3 | Docker socket 安全面未充分描述 | Step 5 新增安全风险声明：只读挂载 + admin 鉴权 + 白名单容器 + 审计 + 风险接受 |
| 4 | `HTTPException(detail=str(e))` 暴露内部错误 | service 层捕获 `docker.errors.APIError` 转为通用消息，API 层只捕获 `ValueError` |
| 5 | 测试命令 `cd backend` 后跑 `backend.tests...` 路径错误 | 修正为从 backend 目录用 `tests.unit...`，或从根目录用绝对路径 |
| 6 | NANOBOT.md 格式为"语义模板"未锁定 | 锁定为 nanobot 真实 schema：`agents/main.md`（YAML front-matter）+ `mcp-servers.yaml` |

### Round 2

| # | 级别 | 发现 | 修正 |
|---|------|------|------|
| 7 | P1 | MCP 鉴权契约不一致：mcp-servers.yaml 只配静态 header，后端从 `_meta` 读签名字段 | 新增"_meta 签名生成责任与字段映射"章节，明确 Phase 2 不实现自动签名，Phase 3 通过网关适配层解决 |
| 8 | P1 | 配置口径冲突：本文档 `agents/main.md` vs 旧文档 `NANOBOT.md + config.json + nanobot gateway` | Context 区域声明唯一生效格式，旧文档已废弃 |
| 9 | P2 | main.py 路由注册放 startup 内，与现有模块级风格不一致 | 改为模块级 `include_router`（与 main.py:86-93 同位置） |
| 10 | P2 | API 层 `detail=str(e)` 仍有泄露风险 | service 层改用固定错误码（`CONTAINER_NOT_FOUND`/`RESTART_FAILED`），API 层通过 `_ERROR_MAP` 映射，不透传异常文本 |

### Round 3

| # | 级别 | 发现 | 修正 |
|---|------|------|------|
| 11 | P1 | bypass 方案（IP 白名单降级鉴权）违反 canonical Red Line #5 | 方案 B 标注"**禁止采用**"并删除线标记，保留 A（HMAC Proxy，推荐）和 C（nanobot plugin，备选） |
| 12 | P1 | 配置格式与 canonical 双真相：本文档 `agents/main.md` vs canonical `NANOBOT.md` | 新增术语映射表：`NANOBOT.md` = `agents/main.md`、`config.json` = `mcp-servers.yaml`、`nanobot gateway` = `nanobot run`。声明以本文档为实现基准，canonical 追加 patch |
| 13 | P2 | 文件清单写 mcp-servers.yaml 含"HMAC headers"，正文只有 URL | 统一为"仅 URL，签名不在此层注入" |
| 14 | P2 | 验证章节缺可执行的签名验证命令 | Step 7 新增完整 Python 签名脚本（构造 `_meta` + HMAC-SHA256 + curl），可直接复制执行 |

### Round 4

| # | 级别 | 发现 | 修正 |
|---|------|------|------|
| 15 | P1 | "以本文档为实现基准"与 canonical"唯一生效规范"声明冲突 | 改为"本文件为 canonical 的 Phase 2 实施补充，不得与 canonical 冲突" |
| 16 | P2 | 验证命令 Step 2 路径错误：根目录执行 `tests.unit...` 会 ModuleNotFoundError | 统一改为从 backend 目录执行，删除根目录执行路径 |
| 17 | P2 | 引用不存在的 `backend/scripts/mcp_签名验证.py` | 改为"使用验证章节 Step 7 的 inline Python 脚本"，不引用外部文件 |

### Round 5

| # | 级别 | 发现 | 修正 |
|---|------|------|------|
| 18 | P1 | 验证前置条件不完整：Step 6/7 需要 FEATURE_MCP + MCP_HMAC_SECRET + ADMIN_TOKEN，但未说明如何注入 | 验证章节新增"前置条件"区块，明确 backend/.env 或 docker-compose.yml environment 两种注入方式 |
| 19 | P2 | Step 1 cd backend 后 Step 4 直接跑 docker-compose，找不到 compose 文件 | Step 4 前显式 `cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2` 回到仓库根目录 |

### Round 6

| # | 级别 | 发现 | 修正 |
|---|------|------|------|
| 20 | P2 | 文件数量描述不一致：标题写"7 个 + 1 测试"，表里含测试共 7 条 | 改为"6 个 + 2 测试 = 8 个"（新增 API 测试文件） |
| 21 | P2 | 前置条件"二选一"表述有歧义，compose 场景下 backend/.env 不会被读取 | 按运行场景区分：本地直跑用 backend/.env，compose 用 environment/env_file |
| 22 | P2 | 测试计划缺 API 层用例（403/404/502 映射） | 新增 `test_nanobot_admin_api.py`（3 项：无 token→403、CONTAINER_NOT_FOUND→404、RESTART_FAILED→502） |

### Round 7

| # | 级别 | 发现 | 修正 |
|---|------|------|------|
| 23 | P1 | API 测试 mock 路径错误：patch `app.core.config.get_settings` 但鉴权走 `app.api.deps.get_settings` | 改为 patch `app.api.deps.get_settings`（deps.py:10 import, :22 调用），每个测试方法独立 patch |
| 24 | P2 | 实现顺序缺 API 测试步骤 | 新增 Step 9: `test_nanobot_admin_api.py`（API 层 3 项） |
| 25 | P2 | 验证命令 Step 2 只跑 service 测试 | 改为同时跑 `test_nanobot_admin` + `test_nanobot_admin_api` |

### Round 8

| # | 级别 | 发现 | 修正 |
|---|------|------|------|
| 26 | P1 | API 测试 `from app.main import app` 在 FEATURE_MCP=false 时路由未注册，断言全部误判 404 | 改为独立构造 FastAPI app + 直接挂载 nanobot router（`_make_app()`），完全绕过 main.py 模块级 feature gate |
| 27 | P2 | 测试初始化应"先设 feature，再导入 app"避免模块缓存 | 采用更彻底方案：不依赖 main.py，setUp 中 `_make_app()` 构造专用 app，无模块缓存问题 |
