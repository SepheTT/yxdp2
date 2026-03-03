# Phase 4：生产加固（健康检查 + 优雅关闭 + 升级回归 + 回滚）

## Context

Phase 1-3 已完成。当前系统在 Docker Compose 下可运行，但生产加固仍缺三类能力：

1. 健康探针与启动顺序门控不完整
2. hmac-proxy 缺少独立健康端点
3. nanobot 升级/回滚与一键 smoke 回归未固化

部署模型：本地/内网 Docker Compose（非 K8s）。

---

## 决策锁定（本轮执行口径）

### D1：healthcheck 采用分阶段，不做“一步全覆盖”

Phase 4A（本次）只覆盖核心链路服务：
- `postgres`
- `redis`
- `backend`
- `hmac-proxy`

`worker/qdrant/frontend/nanobot` 本次不强行加容器内 healthcheck，只保留依赖门控与 smoke 验证，放到 Phase 4B。

### D2：smoke 测试必须走真实链路（经 hmac-proxy）

MCP 连通性检查必须发送 `tools/call` 到 `http://localhost:9000/`，
不允许只测 `backend:8000/mcp` 或只测 `tools/list`。

---

## Part 1：健康检查 + 优雅关闭

### 1.1 docker-compose.yml（Phase 4A）

目标：在不改镜像系统包的前提下完成核心探针。

关键约束：
- 不依赖 `curl`（当前 `python:3.11-slim` 镜像未安装）
- `backend/hmac-proxy` 使用 `python -c` 发本地 HTTP 探针

建议改造片段（示意）：

```yaml
services:
  postgres:
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 10s
      timeout: 3s
      retries: 5

  redis:
    healthcheck:
      test: ["CMD", "redis-cli", "ping"]
      interval: 10s
      timeout: 3s
      retries: 5

  backend:
    healthcheck:
      test:
        [
          "CMD",
          "python",
          "-c",
          "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2); sys.exit(0)",
        ]
      interval: 10s
      timeout: 5s
      retries: 5
      start_period: 20s
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy
      qdrant:
        condition: service_started

  hmac-proxy:
    healthcheck:
      test:
        [
          "CMD",
          "python",
          "-c",
          "import urllib.request,sys; urllib.request.urlopen('http://127.0.0.1:9000/health', timeout=2); sys.exit(0)",
        ]
      interval: 10s
      timeout: 5s
      retries: 5
      start_period: 10s
    depends_on:
      backend:
        condition: service_healthy

  nanobot:
    depends_on:
      hmac-proxy:
        condition: service_healthy

  worker:
    depends_on:
      postgres:
        condition: service_healthy
      redis:
        condition: service_healthy
      qdrant:
        condition: service_started
```

备注：`depends_on: condition` 需 Docker Compose v2。

### 1.2 hmac-proxy：加 `/health`，保持现有优雅关闭语义

当前 `infra/hmac-proxy/proxy.py` 已有 `on_cleanup` 关闭 `ClientSession`。

本次仅做两件事：
1. 新增 `GET /health` 返回 `{"status": "ok"}`
2. `on_cleanup` 做空值保护，保证幂等关闭

不新增自定义 `GracefulExit` handler（避免与 `web.run_app` 默认信号处理重复）。

示意：

```python
async def health(request):
    return web.json_response({"status": "ok"})

app.router.add_get("/health", health)
```

### 1.3 backend `/health`

保持轻量：`/health -> {"status":"ok"}`。

不在 Phase 4A 引入 `/health/ready` 深探针，避免启动期依赖抖动造成误判。

---

## Part 2：升级回归 + 回滚

### 2.1 nanobot 版本管理

当前：`infra/nanobot/Dockerfile` pin `nanobot-ai==0.1.4.post3`。

新增 `infra/nanobot/UPGRADE.md`，明确：
- 当前 pin 版本
- 升级步骤：改 pin -> rebuild -> smoke -> commit
- 回滚步骤：恢复旧 pin -> rebuild -> smoke
- 升级验收项（见 smoke 脚本）

### 2.2 配置回滚机制

配置写入发生在 service 层，不应改 API 层。

修改文件：`backend/app/services/nanobot_config_service.py`
- `update_env_var` / `update_agent_md` 写入前生成备份
- 备份命名：`<filename>.bak.<timestamp>`
- 自动保留最近 3 份，超出删除最旧

### 2.3 schema 迁移安全（本轮最小口径）

Phase 4 不引入 Alembic。

仅要求：
- DDL 保持幂等：`CREATE TABLE IF NOT EXISTS` / `ADD COLUMN IF NOT EXISTS`
- 新增/修改表结构时，PR 必须附带“重复执行 init_db 不报错”的验证结论

不引入无消费方的 `SCHEMA_VERSION` 常量（避免形式化字段）。

### 2.4 可执行 smoke 脚本

新建：`scripts/smoke-test.sh`

要求脚本可直接执行（无占位符），并严格验证核心链路。

参考实现：

```bash
#!/usr/bin/env bash
set -euo pipefail

containers=(
  pharmacy_review_pg
  pharmacy_review_redis
  yxdp2-backend-1
  yxdp2-hmac-proxy
)

echo "=== 1) 核心容器健康状态 ==="
for c in "${containers[@]}"; do
  st=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$c")
  echo "$c => $st"
  [[ "$st" == "healthy" ]]
done

echo "=== 2) backend /health ==="
curl -fsS http://localhost:8000/health | jq -e '.status=="ok"' >/dev/null

echo "=== 3) hmac-proxy /health ==="
curl -fsS http://localhost:9000/health | jq -e '.status=="ok"' >/dev/null

echo "=== 4) MCP 真实链路（必须经 hmac-proxy + tools/call） ==="
code=$(curl -sS -o /tmp/mcp_smoke.json -w '%{http_code}' \
  -X POST http://localhost:9000/ \
  -H 'Content-Type: application/json' \
  -d '{
    "jsonrpc":"2.0",
    "id":1,
    "method":"tools/call",
    "params":{
      "name":"search_kb",
      "arguments":{"query":"阿司匹林","top_k":1}
    }
  }')

[[ "$code" == "200" ]]
jq -e '.jsonrpc=="2.0" and (has("result") or has("error"))' /tmp/mcp_smoke.json >/dev/null

echo "=== 5) 前端可达性 ==="
curl -fsS http://localhost:3000 >/dev/null

echo "Smoke test passed"
```

---

## 文件清单

### 修改文件

| 文件 | 修改内容 |
|------|---------|
| `docker-compose.yml` | 核心服务（postgres/redis/backend/hmac-proxy）healthcheck + 依赖门控 |
| `infra/hmac-proxy/proxy.py` | 新增 `GET /health`，cleanup 幂等化 |
| `backend/app/services/nanobot_config_service.py` | 配置写入前备份 + 仅保留最近 3 份 |

### 新建文件

| 文件 | 职责 |
|------|------|
| `infra/nanobot/UPGRADE.md` | nanobot 升级/回滚标准步骤 |
| `scripts/smoke-test.sh` | 可执行端到端 smoke 检查（强制走 hmac-proxy tools/call） |

---

## 验证方式

```bash
# 1) 后端单测
cd backend
PYTHONPYCACHEPREFIX=/tmp/pycache .venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v

# 2) 编排启动
cd ..
docker compose up -d --build

# 3) 核心容器应 healthy
# postgres/redis/backend/hmac-proxy

# 4) 运行 smoke
bash scripts/smoke-test.sh

# 5) 配置回滚验证
# - 调用 /api/v1/nanobot/config/agent 修改配置
# - 检查 backup 文件生成
# - 回滚到上一版本并 reload
# - 验证 nanobot 行为恢复
```

---

## Phase 4B（后续）

后续再补：
- `qdrant/frontend/nanobot/worker` 容器级 healthcheck
- backend `ready` 深探针（DB/Redis/Qdrant）
- 更严格的升级前后性能对比（延迟、错误率）
