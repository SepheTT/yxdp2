# MedAI OS 生产部署方案（v3 定稿）

> 目标：单台 Linux 服务器，`docker compose` 一键部署。**优先级：部署简单 > 稳定性 > 安全加固**。
>
> 封闭内网环境，安全不是当前重点。TLS、限流、安全头等列为可选项。

---

## 1. 发布模型

- **有维护窗口的单机部署**，不承诺零停机
- **升级**：停机 → 备份 → 更新 → 重启 → 验收
- **回滚**：停机 → 恢复备份 → 切回上一版本镜像 → 重启
- **镜像策略**：目标机本地构建，按 git SHA 打 tag，保留上一版本

---

## 2. 交付物

| 优先级 | 交付物 | 路径 | 预估 |
|--------|--------|------|------|
| P0 | 统一配置模板 | `.env.production.template` | 1.5h |
| P0 | 生产 compose overlay | `docker-compose.prod.yml` | 3h |
| P0 | nginx 配置 | `infra/nginx/nginx.conf` + `conf.d/default.conf` | 2h |
| P0 | 部署脚本 | `scripts/deploy.sh` | 3h |
| P1 | 备份/恢复 | `scripts/backup.sh` + `scripts/restore.sh` | 2h |
| P2 | 部署文档 | `docs/DEPLOYMENT.md` | 2h |

**总预估：13.5h**

### 现有文件修改（仅 2 个）

| 文件 | 改动 | 原因 |
|------|------|------|
| `backend/.dockerignore` | 加 `.env`、`.env.*` | 防止本地开发配置被 `COPY . .` 打进镜像（已验证确实缺失） |
| `frontend/Dockerfile` | build stage 加 `ARG NEXT_PUBLIC_API_BASE_URL` | Next.js `NEXT_PUBLIC_` 变量构建时内联，运行时 env 对客户端无效 |

### 不改的东西（对比 v2 裁剪）

| v2 要求改的 | v3 决定 | 理由 |
|------------|---------|------|
| `config.py` 禁读本地 .env | **不改** | `_load_env_file` 已有 `if name in os.environ: continue`，compose 注入的环境变量优先；修 `.dockerignore` 即可确保容器内无 .env 文件 |
| `main.py` 拆 init job | **不改** | `init_db()` 用 `CREATE TABLE IF NOT EXISTS` 天然幂等；`ensure_seed_data` 检查 `COUNT(*)=0` 后才写入；MVP 保持单 worker，无竞态风险 |
| `bootstrap.py` 加锁/UPSERT | **不改** | 同上，单 worker 无并发问题 |
| `api.ts` 改相对路径 | **不改** | build arg 传 `NEXT_PUBLIC_API_BASE_URL=/api/v1` 已够用，当前代码不用动 |
| `smoke-test.sh` feature 裁剪 | **推迟** | deploy.sh 中可直接跳过 MCP 检查，不需要改原脚本 |

---

## 3. `.env.production.template`

### 设计原则

- 单一文件，替代 3 个 `.env.example`
- `deploy.sh` 预检时校验必填项非空
- 封闭环境不需要复杂密码策略，但仍需显式设置（避免自动生成的不确定性）

### 变量分组

#### REQUIRED — 必填

```bash
# ── 基础 ──────────────────────────────────────────────────
APP_ENV=production
DOMAIN_NAME=                          # 服务器 IP 或域名，如 192.168.1.100 或 medai.local

# ── 数据库密码 ────────────────────────────────────────────
POSTGRES_PASSWORD=medai2026            # PostgreSQL 密码
REDIS_PASSWORD=medai2026               # Redis 密码

# ── 管理员 ────────────────────────────────────────────────
JWT_SECRET=                           # openssl rand -base64 48 生成
INITIAL_ADMIN_PASSWORD=admin123       # 首次部署创建的管理员密码

# ── LLM ───────────────────────────────────────────────────
LLM_API_BASE=                         # 如 https://aiapi.chocwell.com/v1
LLM_API_KEY=
LLM_MODEL_NAME=kimi-k2.5

# ── Embedding ─────────────────────────────────────────────
EMBEDDING_API_BASE=
EMBEDDING_API_KEY=
EMBEDDING_MODEL_NAME=bge-m3
EMBEDDING_DIM=1024
```

#### MUST BE FALSE — 安全底线

```bash
AUTH_DEBUG_MODE=false
LLM_MOCK_MODE=false
```

#### Feature Flags — 按需开启

```bash
FEATURE_CHAT=false
FEATURE_SKILL_STUDIO=false
FEATURE_MCP=false                     # 启用需额外配置 MCP_HMAC_SECRET + IM 平台
FEATURE_SCHEDULER=false
FEATURE_SKILL_MARKET=false
FEATURE_CHAT_ARTIFACTS=true
CHAT_ORCHESTRATION_V2=true
DEEP_AGENT_PLANNING=true
DEEP_AGENT_CONTEXT_COMPRESSION=true
```

#### 条件必填 — 开启对应 feature 时填

```bash
# FEATURE_MCP=true 时必填
MCP_HMAC_SECRET=
# IM 平台配置（按需）
TELEGRAM_BOT_TOKEN=
```

#### Safe Defaults — 通常不改

```bash
# 数据库（使用 compose service name，不需要改）
PG_DSN=postgresql://postgres:${POSTGRES_PASSWORD}@postgres:5432/pharmacy_review
REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379
QDRANT_URL=http://qdrant:6333

# 检索
RETRIEVAL_STACK=pg_qdrant
RERANKER_ENABLED=false                # 启用需额外 ~2GB RAM 下载模型，默认关闭
EVIDENCE_RERANK_STRATEGY=hybrid

# 沙箱
SANDBOX_BACKEND=docker
SANDBOX_IMAGE=skill-runtime:latest
SANDBOX_TIMEOUT_SECONDS=120

# LLM 参数
LLM_TEMPERATURE=0.1
LLM_TOP_P=0.9
LLM_MAX_TOKENS=2500
LLM_TIMEOUT_SECONDS=90
LLM_REASONING_SPLIT=true

# 前端（nginx 反代后用相对路径）
NEXT_PUBLIC_API_BASE_URL=/api/v1
API_INTERNAL_URL=http://backend:8000/api/v1

# CORS（封闭环境可放宽）
CORS_ALLOW_ORIGINS=*
```

### Feature → 服务 → 配置矩阵

| Feature | 需要额外启动的服务 | 额外必填配置 |
|---------|-------------------|-------------|
| `FEATURE_CHAT=true` | 无（backend+worker 已含） | 无 |
| `FEATURE_SKILL_STUDIO=true` | sandbox-build-worker | 无 |
| `FEATURE_MCP=true` | hmac-proxy + nanobot | `MCP_HMAC_SECRET` + IM 平台配置 |
| `FEATURE_SCHEDULER=true` | scheduler + scheduled-worker | 无 |
| `RERANKER_ENABLED=true` | 无（backend 内加载） | 需 16GB+ RAM，首次启动下载 2.1GB 模型 |

---

## 4. `docker-compose.prod.yml`

### 使用方式

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.production up -d
```

### 通用覆盖

- 除 nginx 外移除所有 `ports`
- 统一 `restart: always`
- 统一日志：`json-file`, max-size 50m, max-file 5

### 逐服务

#### postgres
- 移除 `ports: "5432:5432"`
- `POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}`（变量化，当前硬编码 `postgres`）
- 保留 healthcheck

#### redis
- 移除 `ports: "6379:6379"`
- `command: redis-server --appendonly yes --requirepass ${REDIS_PASSWORD}`
- healthcheck 改为 `redis-cli -a ${REDIS_PASSWORD} ping`

#### qdrant
- 移除 `ports: "6333:6333"`
- 增加 healthcheck：`curl -sf http://127.0.0.1:6333/healthz`（当前缺失）

#### backend
- 移除 `ports: "8000:8000"`
- `env_file: .env.production`
- 覆盖 `PG_DSN`、`REDIS_URL`（使用变量化密码）
- 保持单 worker（不加 `--workers`，避免 init 竞态，MVP 够用）
- `SANDBOX_HOST_STORAGE_ROOT` 设为宿主机 storage 绝对路径（deploy.sh 自动推断）

#### worker / kb-worker / sandbox-build-worker
- `env_file: .env.production`
- 变量化 `PG_DSN`、`REDIS_URL`
- sandbox-build-worker 保留 `docker.sock` 挂载

#### scheduler / scheduled-worker
- 默认不启动
- deploy.sh 根据 `FEATURE_SCHEDULER=true` 决定是否拉起

#### frontend
- 移除 `ports: "3000:3000"`
- build args：`NEXT_PUBLIC_API_BASE_URL=/api/v1`
- runtime env：`API_INTERNAL_URL=http://backend:8000/api/v1`

#### hmac-proxy / nanobot
- 默认不启动
- deploy.sh 根据 `FEATURE_MCP=true` 决定是否拉起

#### 新增：nginx
```yaml
nginx:
  image: nginx:1.27-alpine
  container_name: medai_nginx
  ports:
    - "80:80"
    - "443:443"         # 可选，有证书时启用
  volumes:
    - ./infra/nginx/nginx.conf:/etc/nginx/nginx.conf:ro
    - ./infra/nginx/conf.d:/etc/nginx/conf.d:ro
    - ./infra/nginx/certs:/etc/nginx/certs:ro      # 可选
  depends_on:
    backend:
      condition: service_healthy
    frontend:
      condition: service_started
  restart: always
```

---

## 5. nginx 配置

### 核心需求

封闭环境下 nginx 的首要任务是**反向代理**，TLS 为可选项。

### upstream 路由

```
/         → frontend:3000
/api/     → backend:8000
/health   → backend:8000/health
```

### SSE 支持（必须）

系统多处使用 SSE（review progress、chat streaming），nginx 必须：
```nginx
proxy_buffering off;
proxy_cache off;
proxy_http_version 1.1;
proxy_set_header Connection "";
proxy_read_timeout 300s;
```

### 上传支持
```nginx
client_max_body_size 100m;     # PDF 上传
```

### 透传头
```nginx
proxy_set_header Host $host;
proxy_set_header X-Real-IP $remote_addr;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;
```

### TLS（可选）

- 有域名 + 公网：Let's Encrypt certbot
- 有域名 + 内网：自签名证书
- 纯 IP 内网访问：**可以不配 TLS，直接 HTTP 80 端口**

deploy.sh 判断：如果 `infra/nginx/certs/` 下有证书文件则启用 443，否则仅 80。

### 安全头 / 限流（可选）

封闭环境下不强制。模板中注释掉，需要时取消注释即可。

---

## 6. `scripts/deploy.sh`

### 命令

```bash
./scripts/deploy.sh deploy      # 首次部署
./scripts/deploy.sh update      # 更新
./scripts/deploy.sh rollback    # 回滚
./scripts/deploy.sh status      # 查看状态
```

### deploy 流程

```
1. 预检
   ├── Docker >= 24.0，Compose V2
   ├── 磁盘 >= 20GB
   ├── .env.production 存在
   ├── 必填变量非空（JWT_SECRET, LLM_API_KEY, EMBEDDING_API_KEY, ...）
   └── AUTH_DEBUG_MODE=false, LLM_MOCK_MODE=false

2. 构建镜像
   ├── docker compose -f ... build
   ├── 按 git SHA 打 tag（medai-backend:${SHA} 等）
   └── 构建 skill-runtime:latest（调用 build-skill-runtime.sh）

3. 创建数据目录
   ├── infra/postgres, infra/redis, infra/qdrant
   └── storage/uploads, storage/parsed, storage/reports, storage/sandbox_staged

4. 自动推断 SANDBOX_HOST_STORAGE_ROOT
   └── 写入 $(pwd)/storage 到 .env.production（如未设置）

5. 启动基础设施
   ├── postgres + redis + qdrant
   └── 等待 healthy

6. 启动应用
   ├── backend → 等待 healthcheck（init_db + seed 在首次启动时自动执行）
   ├── frontend + worker + kb-worker + sandbox-build-worker
   ├── 如果 FEATURE_SCHEDULER=true → scheduler + scheduled-worker
   └── 如果 FEATURE_MCP=true → hmac-proxy + nanobot

7. 启动 nginx

8. 验收
   ├── curl http://${DOMAIN_NAME}/health → 200
   ├── curl http://${DOMAIN_NAME}/api/v1/features → 200
   └── curl http://${DOMAIN_NAME}/ → 200（前端可达）

9. 记录版本
   └── 写入 .deploy/last_successful_release.json
       { "sha": "xxx", "timestamp": "xxx", "services": [...] }
```

### update 流程

```
1. 生成备份（调用 backup.sh）
2. 记录当前版本为 previous_release
3. git pull
4. 构建新镜像 + 打新 SHA tag
5. 停止应用层（backend, frontend, workers, optional services）
6. 启动新版本应用层
7. 启动 / reload nginx
8. 验收
9. 成功 → 写入新 last_successful_release
   失败 → 提示执行 rollback
```

### rollback 流程

```
1. 读取 .deploy/previous_release.json
2. 停止应用层
3. 恢复备份（调用 restore.sh）
4. 切回上一版本 git SHA
5. 重新构建/使用本地缓存的上一版本镜像 tag
6. 启动全部服务
7. 验收
```

### status 输出

```
当前版本: abc1234 (2026-03-23 14:30)
上一版本: def5678
最近备份: backups/2026-03-23_143000/
服务状态:
  postgres     healthy
  redis        healthy
  qdrant       healthy
  backend      healthy (1 worker)
  frontend     running
  worker       running
  kb-worker    running
  nginx        running
  hmac-proxy   not started (FEATURE_MCP=false)
  nanobot      not started (FEATURE_MCP=false)
  scheduler    not started (FEATURE_SCHEDULER=false)
```

---

## 7. 备份/恢复

### backup.sh

```bash
./scripts/backup.sh                  # 完整备份
./scripts/backup.sh --db-only        # 仅数据库
./scripts/backup.sh --retention 7    # 保留天数（默认 7）
```

#### 流程

```
1. 停止应用层写入（backend, workers）
2. 备份各组件：
   ├── pg_dump → postgres.sql.gz
   ├── qdrant snapshot API → qdrant-snapshots/
   ├── redis BGSAVE → redis.rdb
   └── storage/ → storage.tar.gz
3. 写入 manifest.json（版本、时间戳、git SHA、文件列表）
4. 恢复应用层服务
5. 清理过期备份
```

输出目录：
```
backups/YYYY-MM-DD_HHMMSS/
  ├── postgres.sql.gz
  ├── qdrant-snapshots/
  ├── redis.rdb
  ├── storage.tar.gz
  └── manifest.json
```

**注意**：备份期间应用不可用（预计 2-10 分钟），建议在低峰期执行。

### restore.sh

```bash
./scripts/restore.sh backups/2026-03-23_143000/
./scripts/restore.sh --latest
```

#### 流程

```
1. 停所有服务
2. 恢复 PostgreSQL（dropdb + pg_restore）
3. 恢复 Qdrant（snapshot restore API）
4. 恢复 Redis（覆盖 dump.rdb）
5. 恢复 storage/（解压覆盖）
6. 按 manifest.json 切回对应版本
7. 启动全部服务
8. 验收
```

---

## 8. 部署文档 `docs/DEPLOYMENT.md`

### 大纲

```
# 生产部署指南

## 1. 环境要求
  - 硬件：4核 / 8GB RAM（启用 reranker 需 16GB）/ 50GB SSD
  - 软件：Ubuntu 22.04+, Docker >= 24.0, Compose V2, git
  - 网络：能访问 LLM/Embedding API + Docker 镜像源

## 2. 快速部署（3步）
  git clone → cp .env.production.template .env.production（填写必填项）→ ./scripts/deploy.sh deploy

## 3. 配置说明
  - 必填项 / Feature Flags / 条件必填矩阵

## 4. 日常运维
  - 查看状态 / 查看日志 / 备份 / 恢复 / 更新 / 回滚

## 5. 故障排查
  - 服务不启动 / LLM 失败 / SSE 断开 / 沙箱执行失败

## 附录
  - A: 完整环境变量表
  - B: 服务清单与端口
  - C: 数据目录结构
```

---

## 9. 实施顺序

### Phase 1（P0）— 能部署

1. 修 `backend/.dockerignore`（加 `.env*`）
2. 修 `frontend/Dockerfile`（加 `ARG NEXT_PUBLIC_API_BASE_URL`）
3. 写 `.env.production.template`
4. 写 `docker-compose.prod.yml`
5. 写 `infra/nginx/nginx.conf` + `conf.d/default.conf`
6. 写 `scripts/deploy.sh`

### Phase 2（P1）— 能恢复

7. 写 `scripts/backup.sh`
8. 写 `scripts/restore.sh`

### Phase 3（P2）— 有文档

9. 写 `docs/DEPLOYMENT.md`
10. 全新主机部署演练
11. update + rollback 演练

### Phase 4（后续优化，不在本次范围）

- 拆 init job（支持多 worker）
- config.py 生产模式隔离
- smoke-test.sh feature 裁剪
- TLS / Let's Encrypt 集成
- 监控告警（Prometheus + Grafana）
- 蓝绿部署

---

## 10. 验收标准

### 部署验收
- [ ] 全新 Ubuntu 22.04 上 `deploy.sh deploy` 一步完成
- [ ] 所有核心服务 `healthy`
- [ ] backend 镜像中不含 `.env` 文件

### 功能验收
- [ ] admin 可登录
- [ ] review 流程可完成
- [ ] chat SSE 不被 nginx 截断
- [ ] 文件上传成功
- [ ] skill 执行成功（sandbox）

### 运维验收
- [ ] `backup.sh` 产出完整
- [ ] `restore.sh` 恢复后功能正常
- [ ] `update` 后服务正常
- [ ] `rollback` 后服务正常
- [ ] `status` 输出版本、服务状态、feature 状态

---

## 11. v1/v2/v3 决策追溯

| 决策点 | v1 | v2 | v3（定稿） |
|--------|----|----|-----------|
| 发布模型 | 暗示滚动更新 | 显式维护窗口 | **维护窗口**（采纳 v2） |
| 现有代码改动量 | 1 个文件 | 7 个文件 | **2 个文件**（`.dockerignore` + `frontend/Dockerfile`） |
| init job 拆分 | 无 | 必须 | **推迟**（单 worker 无竞态） |
| config.py 改造 | 无 | 必须 | **不改**（`.dockerignore` 已足够） |
| api.ts 改相对路径 | 不改 | 必须 | **不改**（build arg 传 `/api/v1` 已够） |
| 前端 API 路径 | 绝对 URL build arg | 相对 `/api/v1` | **相对 `/api/v1`**（采纳 v2 思路，但通过 build arg 实现，不改源码） |
| 备份一致性 | 在线 pg_dump | 停写再备份 | **停写再备份**（采纳 v2） |
| TLS | 必须 | 必须 | **可选**（封闭环境） |
| 安全头/限流 | 必须 | 必须 | **可选**（封闭环境） |
| CORS | 限制域名 | 限制域名 | **`*`**（封闭环境） |
| RERANKER 默认 | true | false | **false**（避免意外下载 2.1GB） |
| smoke-test 改造 | 不改 | 必须改 | **推迟**（deploy.sh 内跳过 MCP 检查） |
| `.deploy/` 元数据 | 单文件 | 目录结构 | **目录结构**（采纳 v2） |
| backend 多 worker | 4 worker | 2 worker + init job | **单 worker**（MVP 够用） |
