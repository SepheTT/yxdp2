# MedAI OS 生产部署方案（方案B）

> 目标：单台 Linux 服务器，`docker-compose` 一键部署，生产级安全与运维。

---

## 0. 当前状态与差距

### 已有资产
- `docker-compose.yml` 含 11 个服务（PG/Redis/Qdrant + backend/frontend + 4 worker + hmac-proxy/nanobot）
- 全部服务已 Docker 化，5 个 Dockerfile
- `scripts/smoke-test.sh` 部署验证、`scripts/build-skill-runtime.sh` 沙箱构建
- `backend/app/core/config.py` 定义 ~100 个配置字段

### 关键差距
1. 所有端口对外暴露（5432/6379/6333/8000/3000/9000）
2. PG 密码硬编码 `postgres:postgres`，Redis 无密码
3. 危险默认值：`AUTH_DEBUG_MODE=true`、`LLM_MOCK_MODE=true`、`CORS=localhost`
4. JWT_SECRET 容器内自动生成（重启不稳定）
5. 无反向代理 / TLS
6. 无备份恢复方案
7. 无一键部署脚本
8. 配置散落在 3 个 `.env.example` 文件

---

## 1. 交付物与实施顺序

| 优先级 | 交付物 | 文件路径 | 预估 | 依赖 |
|--------|--------|----------|------|------|
| P0 | D2: 统一配置模板 | `.env.production.template` | 2h | 无 |
| P0 | D1: 生产 compose overlay | `docker-compose.prod.yml` | 4h | D2 |
| P0 | D5: nginx 反向代理 | `infra/nginx/nginx.conf` + `conf.d/default.conf` | 3h | D1 |
| P1 | D3: 部署脚本 | `scripts/deploy.sh` | 4h | D1+D2+D5 |
| P1 | D4: 备份/恢复 | `scripts/backup.sh` + `scripts/restore.sh` | 3h | D1 |
| P2 | D6: 部署文档 | `docs/DEPLOYMENT.md` | 3h | 全部 |

**总预估：19h**，实施顺序：D2 → D1 → D5 → D3+D4（并行） → D6

---

## 2. D2: `.env.production.template` — 统一配置模板

### 设计原则
- **单一文件**替代当前 3 个 `.env.example`
- 变量分 4 组：MUST CHANGE / MUST CONFIGURE / REVIEW / SAFE DEFAULTS
- REQUIRED 变量留空，`deploy.sh` 预检时强制校验非空

### Group 1 — MUST CHANGE（不改=安全漏洞）

| 变量 | 当前默认 | 生产要求 |
|------|---------|---------|
| `JWT_SECRET` | 自动生成到 `~/.medai_jwt_secret` | 显式设置，`openssl rand -base64 48` |
| `AUTH_DEBUG_MODE` | `.env.example` 写 `true` | **必须 `false`** |
| `LLM_MOCK_MODE` | `.env.example` 写 `true` | **必须 `false`** |
| `INITIAL_ADMIN_PASSWORD` | 空（自动生成到日志） | 显式设置强密码 |
| `CORS_ALLOW_ORIGINS` | `localhost` | 改为 `https://${DOMAIN_NAME}` |
| `POSTGRES_PASSWORD` | 硬编码 `postgres` | 使用强密码 |
| `REDIS_PASSWORD` | 无 | 新增，设置密码 |

### Group 2 — MUST CONFIGURE（无有效默认值）

| 变量 | 说明 |
|------|------|
| `LLM_API_BASE` | LLM API 端点 |
| `LLM_API_KEY` | LLM API 密钥 |
| `EMBEDDING_API_BASE` | Embedding API 端点 |
| `EMBEDDING_API_KEY` | Embedding API 密钥 |
| `DOMAIN_NAME` | 生产域名（nginx + CORS + certbot） |
| `MCP_HMAC_SECRET` | HMAC 签名密钥（启用 MCP 时必需，代码 fail-closed） |

### Group 3 — REVIEW AND DECIDE

| 变量 | 默认 | 说明 |
|------|------|------|
| `FEATURE_CHAT` | false | AI Chat |
| `FEATURE_SKILL_STUDIO` | false | Skill Studio |
| `FEATURE_MCP` | false | MCP 集成（启用需配 hmac-proxy + nanobot） |
| `FEATURE_SCHEDULER` | false | 定时任务 |
| `FEATURE_SKILL_MARKET` | false | 技能市场 |
| `RERANKER_ENABLED` | true | BGE 重排序，需额外 ~2GB RAM |
| `SANDBOX_BACKEND` | docker | MVP 用 docker，后续可切 nsjail |
| `VLM_OCR_ENABLED` | false | GLM-OCR（需额外 API） |

### Group 4 — SAFE DEFAULTS（通常不改）

数据库 URL（使用 compose service name）、超时、队列配置、检索策略参数等。模板中列出但注释标记 "通常无需修改"。

### 模板文件结构示意

```bash
# ============================================================
# MedAI OS 生产环境配置
# 复制为 .env.production 后按说明修改
# ============================================================

# ── [REQUIRED] 安全敏感项 ──────────────────────────────────
JWT_SECRET=                           # openssl rand -base64 48
INITIAL_ADMIN_PASSWORD=               # 管理员初始密码
POSTGRES_PASSWORD=                    # PostgreSQL 密码
REDIS_PASSWORD=                       # Redis 密码
AUTH_DEBUG_MODE=false                 # 永远不要在生产设 true
LLM_MOCK_MODE=false                  # 永远不要在生产设 true

# ── [REQUIRED] 域名 ───────────────────────────────────────
DOMAIN_NAME=                          # 如 medai.example.com
CORS_ALLOW_ORIGINS=https://${DOMAIN_NAME}

# ── [REQUIRED] LLM ────────────────────────────────────────
LLM_API_BASE=                        # 如 https://aiapi.chocwell.com/v1
LLM_API_KEY=
LLM_MODEL_NAME=kimi-k2.5

# ── [REQUIRED] Embedding ──────────────────────────────────
EMBEDDING_API_BASE=
EMBEDDING_API_KEY=
EMBEDDING_MODEL_NAME=bge-m3

# ── [OPTIONAL] Feature Flags ──────────────────────────────
FEATURE_CHAT=false
FEATURE_SKILL_STUDIO=false
FEATURE_MCP=false
# ...
```

### nanobot 配置处理

当前 nanobot 从 `infra/nanobot/config/.env` 独立读取。生产方案中：
- `docker-compose.prod.yml` 通过 `environment` 将统一模板中的 LLM/MCP 变量传递给 nanobot
- 仅 IM 特有变量（TELEGRAM_BOT_TOKEN 等）保留在 `infra/nanobot/config/.env`

---

## 3. D1: `docker-compose.prod.yml` — 生产 overlay

### 使用方式

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d
```

保持原 `docker-compose.yml` 不变（开发继续工作），overlay 只覆盖差异。

### 逐服务覆盖

#### 3.1 postgres
- 移除 `ports: "5432:5432"`（仅内部网络）
- `POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}`（变量化）
- `restart: always`
- 资源限制：memory 2G
- 日志：json-file, max-size 50m, max-file 5

#### 3.2 redis
- 移除 `ports: "6379:6379"`
- 添加密码：`command: redis-server --appendonly yes --requirepass ${REDIS_PASSWORD}`
- 同步更新所有服务 `REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379`
- `restart: always`，memory 1G

#### 3.3 qdrant
- 移除 `ports: "6333:6333"`
- 添加 healthcheck（当前缺失）：`curl -f http://localhost:6333/healthz`
- `restart: always`，memory 2G

#### 3.4 backend
- 移除 `ports: "8000:8000"`（通过 nginx 访问）
- `env_file: .env.production`
- `PG_DSN=postgresql://postgres:${POSTGRES_PASSWORD}@postgres:5432/pharmacy_review`
- 多 worker 启动：`command: ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "4"]`
- `restart: always`，memory 4G

> 注：当前 Dockerfile CMD 不含 `--reload`，pyproject.toml 的 `[tool.uvicorn] reload=true` 不影响 Dockerfile CMD 启动方式。

#### 3.5 所有 worker
- `env_file: .env.production`
- 变量化 PG_DSN / REDIS_URL
- `restart: always`，各 2G
- sandbox-build-worker 保留 docker.sock 挂载

#### 3.6 frontend
- 移除 `ports: "3000:3000"`
- build args 传入 `NEXT_PUBLIC_API_BASE_URL=https://${DOMAIN_NAME}/api/v1`
- `restart: always`，memory 512M

> **需修改 `frontend/Dockerfile`**：在 build stage 添加 `ARG NEXT_PUBLIC_API_BASE_URL`，因为 `NEXT_PUBLIC_` 变量在 Next.js 构建时内联到客户端代码中，运行时环境变量对客户端无效。

#### 3.7 hmac-proxy / nanobot
- 移除 `ports: "9000:9000"`
- `restart: always`

#### 3.8 新增：nginx

```yaml
nginx:
  image: nginx:1.27-alpine
  container_name: medai_nginx
  ports:
    - "80:80"
    - "443:443"
  volumes:
    - ./infra/nginx/nginx.conf:/etc/nginx/nginx.conf:ro
    - ./infra/nginx/conf.d:/etc/nginx/conf.d:ro
    - ./infra/nginx/certs:/etc/nginx/certs:ro
    - ./infra/nginx/certbot-webroot:/var/www/certbot:ro
  depends_on:
    backend:
      condition: service_healthy
    frontend:
      condition: service_started
  restart: always
```

### 生产网络拓扑

```
Internet → nginx (80/443) ─── TLS termination
               ├── /        → frontend:3000
               ├── /api/    → backend:8000
               └── /health  → backend:8000/health

内部网络（无外部端口）：
  postgres:5432, redis:6379, qdrant:6333
  backend:8000, hmac-proxy:9000, nanobot
  worker, kb-worker, scheduled-worker, sandbox-build-worker
```

---

## 4. D5: nginx 反向代理

### 文件结构

```
infra/nginx/
  nginx.conf              # 全局配置
  conf.d/
    default.conf          # 站点配置（upstream + server blocks）
  certs/                  # TLS 证书（.gitignore）
  certbot-webroot/        # Let's Encrypt 验证目录
```

### 关键配置要点

#### SSE 支持（最重要）

系统多处使用 SSE 流：
- `/api/v1/reviews/{run_id}/progress` — review 进度
- `/api/v1/chat/...` — chat 流式输出
- general task streaming

nginx 必须：
```nginx
proxy_buffering off;        # 关闭缓冲，否则 SSE 被聚合
proxy_cache off;            # 不缓存流式响应
proxy_read_timeout 300s;    # SSE 长连接可持续数分钟
proxy_http_version 1.1;
proxy_set_header Connection "";
```

#### 安全头

```nginx
add_header X-Frame-Options DENY always;
add_header X-Content-Type-Options nosniff always;
add_header X-XSS-Protection "1; mode=block" always;
add_header Referrer-Policy strict-origin-when-cross-origin always;
```

#### 限流

```nginx
limit_req_zone $binary_remote_addr zone=api:10m rate=30r/s;
limit_req_zone $binary_remote_addr zone=upload:10m rate=5r/s;
```

- `/api/` → api zone，burst=50
- `/api/v1/files/upload` → upload zone，burst=10，`client_max_body_size 100m`

#### TLS 方案

| 场景 | 方案 |
|------|------|
| 公网部署 | Let's Encrypt（certbot），deploy.sh 集成 |
| 内网部署 | openssl 自签名证书 |

初次部署：先 HTTP-only 启动 → certbot 获取证书 → 切换到 HTTPS。

---

## 5. D3: `scripts/deploy.sh` — 一键部署脚本

### 操作模式

```bash
./scripts/deploy.sh deploy     # 首次部署
./scripts/deploy.sh update     # 更新（备份 → 拉代码 → 重建 → 滚动重启）
./scripts/deploy.sh rollback   # 回滚到上一个版本
./scripts/deploy.sh status     # 查看服务状态
```

### deploy 流程

```
1. 预检 (preflight)
   ├── Docker >= 24.0，Compose V2
   ├── 磁盘 >= 20GB
   ├── 端口 80/443 可用
   ├── .env.production 存在
   └── REQUIRED 变量非空：JWT_SECRET, INITIAL_ADMIN_PASSWORD, LLM_API_KEY, ...

2. 安全验证
   ├── AUTH_DEBUG_MODE != true
   ├── LLM_MOCK_MODE != true
   ├── POSTGRES_PASSWORD != "postgres"
   └── JWT_SECRET 长度 >= 32

3. 构建镜像
   ├── docker compose -f ... build --parallel
   └── ./scripts/build-skill-runtime.sh

4. 创建数据目录
   ├── infra/postgres, infra/redis, infra/qdrant
   ├── storage/uploads, storage/parsed, storage/reports, storage/sandbox_staged
   └── infra/nginx/certs, infra/nginx/certbot-webroot

5. TLS 证书
   ├── 有 DOMAIN_NAME → certbot Let's Encrypt
   └── 无 DOMAIN_NAME → openssl 自签名

6. 分阶段启动
   ├── Phase 1: postgres + redis + qdrant → 等待 healthy
   ├── Phase 2: backend → 等待 healthcheck
   ├── Phase 3: frontend + 所有 worker
   ├── Phase 4: hmac-proxy + nanobot（如果 FEATURE_MCP=true）
   └── Phase 5: nginx

7. 健康检查
   └── smoke-test.sh（适配生产 URL）

8. 记录版本
   └── git SHA → .deploy_version
```

### update 流程

```
1. 备份（调用 backup.sh）
2. git pull
3. 重建变化的镜像
4. 滚动重启：worker → backend → frontend → nginx reload
5. 健康检查 + 记录新版本
```

### 关键实现细节

**SANDBOX_HOST_STORAGE_ROOT**：backend 容器运行 Docker sandbox（sibling container）时需要宿主机存储路径。deploy.sh 自动设置为 `$(pwd)/storage`。

**Frontend build-time 变量**：

```bash
export NEXT_PUBLIC_API_BASE_URL="https://${DOMAIN_NAME}/api/v1"
docker compose -f ... build frontend \
  --build-arg NEXT_PUBLIC_API_BASE_URL="${NEXT_PUBLIC_API_BASE_URL}"
```

---

## 6. D4: 备份/恢复脚本

### backup.sh

```bash
./scripts/backup.sh                    # 完整备份
./scripts/backup.sh --db-only          # 仅数据库
./scripts/backup.sh --retention 7      # 保留天数（默认 7）
```

备份内容：

```
backups/YYYY-MM-DD_HHMMSS/
  ├── postgres.sql.gz           # pg_dump + gzip
  ├── qdrant-{collection}.snapshot  # Qdrant snapshot API
  ├── redis.rdb                 # BGSAVE 后复制
  ├── storage.tar.gz            # storage/ 目录
  └── metadata.json             # 版本、时间戳、git SHA
```

#### PostgreSQL
```bash
docker compose exec -T postgres pg_dump -U postgres pharmacy_review | gzip > postgres.sql.gz
```

#### Qdrant
```bash
# 通过 docker compose exec 访问内部 API（端口不对外暴露）
docker compose exec -T qdrant curl -s -X POST "http://localhost:6333/collections/${col}/snapshots"
```

#### Redis
```bash
docker compose exec redis redis-cli BGSAVE
docker cp $(docker compose ps -q redis):/data/dump.rdb redis.rdb
```

#### 过期清理
```bash
find backups/ -maxdepth 1 -type d -mtime +${RETENTION_DAYS} -exec rm -rf {} \;
```

### restore.sh

```bash
./scripts/restore.sh backups/2026-03-23_143000/
./scripts/restore.sh --latest
./scripts/restore.sh --db-only backups/2026-03-23_143000/
```

流程：停止应用服务 → 恢复各组件 → 重启 → smoke-test 验证。

---

## 7. D6: 部署文档 `docs/DEPLOYMENT.md`

### 文档大纲

```
# MedAI OS 生产部署指南

## 1. 环境要求
  - 硬件：4核 / 16GB RAM（禁用 reranker 可降到 8GB）/ 50GB SSD
  - 软件：Ubuntu 22.04+, Docker >= 24.0, Compose V2
  - 网络：80/443 对外，能访问 LLM/Embedding API

## 2. 快速部署（3步）
  - git clone → cp .env.production.template .env.production → ./scripts/deploy.sh deploy

## 3. 详细配置说明
  - LLM / Embedding / Reranker / Feature Flags / Sandbox / IM 集成

## 4. TLS 证书
  - Let's Encrypt / 自签名 / 证书续期

## 5. 日常运维
  - 查看日志 / 备份恢复 / 更新部署 / 回滚

## 6. 故障排查
  - 服务不启动 / LLM 失败 / PDF 解析 / 沙箱 / SSE 断开

## 7. 安全加固
  - 防火墙 / Docker 安全 / 定期更新

## 附录
  - A: 完整环境变量参考表
  - B: 服务端口映射表
  - C: 数据目录结构
```

---

## 8. 架构决策

### 8.1 LLM / Embedding API
通过 `LLM_API_BASE` + `LLM_API_KEY` 配置，支持任意 OpenAI 兼容端点。当前用 kimi-k2.5 via chocwell 代理，模板不硬编码供应商。

### 8.2 BGE Reranker
- `backend/app/retrieval/reranker.py` 使用 `FlagReranker`，模型 `BAAI/bge-reranker-v2-m3`（~2.1GB）
- 首次加载从 HuggingFace 下载，失败后 graceful fallback
- 生产建议：内存 >= 16GB 启用，否则 `RERANKER_ENABLED=false`

### 8.3 Sandbox
- `SANDBOX_BACKEND=docker`，需要 docker.sock 挂载（backend + sandbox-build-worker）
- `SANDBOX_HOST_STORAGE_ROOT` 必须设为宿主机 storage 绝对路径
- 安全风险：docker.sock 挂载赋予容器 root 级权限。MVP 接受，后续切 nsjail

### 8.4 日志管理
所有服务统一 `json-file` + rotation（50MB x 5 files）。运维用 `docker compose logs -f <service>`。后续可升级 ELK/Loki。

---

## 9. 代码修改清单

整个方案仅需修改 **1 个现有文件**：

| 文件 | 修改内容 | 原因 |
|------|---------|------|
| `frontend/Dockerfile` | build stage 添加 `ARG NEXT_PUBLIC_API_BASE_URL` | Next.js `NEXT_PUBLIC_` 变量在构建时内联到客户端，运行时 env 对客户端无效 |

其余全部为 **新增文件**：

| 新文件 | 说明 |
|--------|------|
| `.env.production.template` | 统一生产配置模板 |
| `docker-compose.prod.yml` | 生产 compose overlay |
| `infra/nginx/nginx.conf` | nginx 全局配置 |
| `infra/nginx/conf.d/default.conf` | nginx 站点配置 |
| `scripts/deploy.sh` | 一键部署脚本 |
| `scripts/backup.sh` | 备份脚本 |
| `scripts/restore.sh` | 恢复脚本 |
| `docs/DEPLOYMENT.md` | 部署文档 |

---

## 10. 安全清单

| 检查项 | 负责交付物 |
|--------|-----------|
| 内部服务端口不对外暴露 | D1 |
| PostgreSQL 非默认密码 | D2 + D3 预检 |
| Redis 添加密码 | D1 + D2 |
| JWT_SECRET 显式配置 | D2 + D3 预检 |
| AUTH_DEBUG_MODE=false | D2 + D3 预检 |
| LLM_MOCK_MODE=false | D2 + D3 预检 |
| TLS 加密 | D5 |
| 安全头（X-Frame-Options 等） | D5 |
| API 限流 | D5 |
| .env.production 在 .gitignore | D2 |
| docker.sock 只读挂载 | 已有 `:ro` |
| CORS 限制到生产域名 | D2 |

---

## 11. 已知限制与未来改进

| 限制 | 改进方向 |
|------|---------|
| 单机无 HA | 后续 Swarm/K8s |
| 本地文件存储 | 后续 S3/MinIO |
| .env 明文密钥 | 后续 Vault/SOPS |
| docker.sock 挂载 | 后续 nsjail 替代 |
| 无 CDN | 后续接入 CDN |
| 无监控告警 | 后续 Prometheus + Grafana |
| BGE 模型首次下载慢 | 预构建含模型的镜像 |
| 无蓝绿部署 | 后续 rolling update |

---

## 12. 验证计划

### Phase 1: 配置验证
- [ ] `docker compose -f docker-compose.yml -f docker-compose.prod.yml config` 无报错
- [ ] 确认只有 nginx 有 published ports（80/443）

### Phase 2: 功能验证
- [ ] 全新 Ubuntu 22.04 上 `./scripts/deploy.sh deploy` 一步完成
- [ ] `./scripts/deploy.sh status` 所有服务 healthy
- [ ] 前端可访问，能登录 admin
- [ ] 创建 review、触发 chat、执行 skill 均正常
- [ ] SSE 流（review progress、chat）不断开

### Phase 3: 运维验证
- [ ] `./scripts/backup.sh` 生成完整备份
- [ ] `./scripts/restore.sh --latest` 恢复后 smoke-test 通过
- [ ] `./scripts/deploy.sh update` 滚动更新无中断
- [ ] 证书续期 cron 正常

### Phase 4: 安全验证
- [ ] 外部端口扫描只有 80/443
- [ ] 数据库不可从外部直连
- [ ] AUTH_DEBUG_MODE=true 时 deploy.sh 拒绝启动
