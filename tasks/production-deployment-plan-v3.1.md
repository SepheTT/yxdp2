# MedAI OS 生产部署方案（v3.1 修订稿）

> 目标：单台 Linux 服务器，`docker compose` 一键部署。
>
> 优先级：**部署方便 > 稳定性高 > 安全加固**。
>
> 环境假设：封闭内网，允许维护窗口，不要求零停机，不把 TLS / 限流 / 安全头作为本次上线阻断项。

---

## 1. 本次修订的根决策

### 1.1 保留 v3 的取舍

- 单机部署
- 有维护窗口
- backend 保持单 worker
- TLS 可选
- 安全加固不是本次重点

### 1.2 修正 v3 的两个阻断点

#### 修正 A：不再使用“开发 compose + 生产 overlay”合并模式

原因：

- 当前 `docker-compose.yml` 为多个应用服务写了 `env_file: ./backend/.env`
- 实际验证中，简单 overlay 并不能稳定消除这些 dev env 注入
- 对生产来说，最简单且最稳的方案是：**生产使用独立的 compose 文件，不继承开发 compose**

结论：

- `docker-compose.yml` 继续只服务开发
- 新增 **独立生产文件** `docker-compose.prod.yml`
- 生产命令统一为：

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d
```

#### 修正 B：备份格式与恢复格式必须一致

原因：

- `pg_dump -> postgres.sql.gz` 对应的恢复方式应为 `gunzip -c ... | psql`
- 不再使用 `pg_restore`，避免格式不匹配

结论：

- PostgreSQL 备份采用 **plain SQL + gzip**
- PostgreSQL 恢复采用 **psql 导入**

---

## 2. 发布模型

- 发布类型：**单机 + 维护窗口**
- 升级流程：**停机备份 -> 拉代码 -> 构建 -> 启动 -> 自动验收**
- 回滚流程：**停机 -> 恢复备份 -> 切回上一版本 -> 启动 -> 自动验收**
- 镜像策略：目标机本地构建，按 `git SHA` 打 tag，保留上一版本 tag
- 并发策略：backend **单 worker**

### 2.1 明确不承诺

- 不承诺零停机升级
- 不承诺多机 HA
- 不承诺秒级应用回滚
- 不承诺无公网构建

---

## 3. 交付物

| 优先级 | 交付物 | 路径 | 说明 |
|--------|--------|------|------|
| P0 | 统一配置模板 | `.env.production.template` | 生产唯一配置入口 |
| P0 | 独立生产 compose | `docker-compose.prod.yml` | 不继承开发 compose |
| P0 | nginx 配置 | `infra/nginx/nginx.conf` + `infra/nginx/conf.d/default.conf` | 内网反代 + SSE |
| P0 | 部署脚本 | `scripts/deploy.sh` | `deploy/update/rollback/status` |
| P1 | 备份脚本 | `scripts/backup.sh` | 停写备份 |
| P1 | 恢复脚本 | `scripts/restore.sh` | 一键恢复 |
| P2 | 部署文档 | `docs/DEPLOYMENT.md` | 环境要求、运维、排障 |

### 3.1 现有文件修改

| 文件 | 改动 | 原因 |
|------|------|------|
| `backend/.dockerignore` | 增加 `.env`、`.env.*` | 防止 `backend/.env` 被打入镜像 |
| `frontend/Dockerfile` | build stage 增加 `ARG NEXT_PUBLIC_API_BASE_URL` | 让 `/api/v1` 在构建期生效 |

### 3.2 明确不改的现有代码

- 不改 `backend/app/core/config.py`
- 不改 `backend/app/main.py`
- 不改 `backend/app/services/bootstrap.py`
- 不改 `frontend/src/lib/api.ts`
- 不改 `scripts/smoke-test.sh`

理由：

- 独立生产 compose 已切断开发 `env_file` 继承
- backend 镜像中移除 `backend/.env` 后，容器内不会再读到该文件
- 前端代码已支持将 `NEXT_PUBLIC_API_BASE_URL` 设置为 `/api/v1`
- 单 worker 下，当前启动自初始化逻辑可接受
- 自动验收直接写在 `deploy.sh` 中，不强依赖现有 smoke 脚本

---

## 4. `.env.production.template`

### 4.1 设计原则

- 单文件
- 只保留生产真正需要填的变量
- `deploy.sh` 在启动前做非空和布尔值校验
- 不在模板里拼复杂 DSN；DSN 统一在 compose 里组装

### 4.2 必填项

```bash
# ── 基础 ───────────────────────────────────────────────
APP_ENV=production
DOMAIN_NAME=192.168.1.100

# ── 管理员 / 认证 ──────────────────────────────────────
JWT_SECRET=
INITIAL_ADMIN_PASSWORD=admin123

# ── 数据库密码 ─────────────────────────────────────────
POSTGRES_PASSWORD=medai2026
REDIS_PASSWORD=medai2026

# ── LLM ────────────────────────────────────────────────
LLM_API_BASE=
LLM_API_KEY=
LLM_MODEL_NAME=kimi-k2.5

# ── Embedding ──────────────────────────────────────────
EMBEDDING_API_BASE=
EMBEDDING_API_KEY=
EMBEDDING_MODEL_NAME=bge-m3
EMBEDDING_DIM=1024
```

### 4.3 必须固定值

```bash
AUTH_DEBUG_MODE=false
LLM_MOCK_MODE=false
```

### 4.4 Feature Flags

```bash
FEATURE_CHAT=false
FEATURE_SKILL_STUDIO=false
FEATURE_MCP=false
FEATURE_SCHEDULER=false
FEATURE_SKILL_MARKET=false

FEATURE_CHAT_ARTIFACTS=true
CHAT_ORCHESTRATION_V2=true
DEEP_AGENT_PLANNING=true
DEEP_AGENT_CONTEXT_COMPRESSION=true
```

### 4.5 条件必填

```bash
# FEATURE_MCP=true 或 FEATURE_SKILL_STUDIO=true 时必填
MCP_HMAC_SECRET=

# FEATURE_MCP=true 且使用 Telegram 时必填
TELEGRAM_BOT_TOKEN=
```

这里明确沿用现有代码行为：

- `FEATURE_SKILL_STUDIO=true` 时，不单独引入 `STUDIO_TOKEN_SECRET`
- 直接要求 `MCP_HMAC_SECRET` 非空，复用当前后端 fallback 逻辑

### 4.6 推荐默认值

```bash
# 前端 / nginx
NEXT_PUBLIC_API_BASE_URL=/api/v1
API_INTERNAL_URL=http://backend:8000/api/v1
CORS_ALLOW_ORIGINS=http://${DOMAIN_NAME},https://${DOMAIN_NAME}

# 检索
RETRIEVAL_STACK=pg_qdrant
RERANKER_ENABLED=false
EVIDENCE_RERANK_STRATEGY=hybrid

# 沙箱
SANDBOX_BACKEND=docker
SANDBOX_IMAGE=skill-runtime:latest
SANDBOX_TIMEOUT_SECONDS=120
SANDBOX_HOST_STORAGE_ROOT=

# LLM 参数
LLM_TEMPERATURE=0.1
LLM_TOP_P=0.9
LLM_MAX_TOKENS=2500
LLM_TIMEOUT_SECONDS=90
LLM_REASONING_SPLIT=true
```

### 4.7 Feature → 服务 → 额外配置

| Feature | 需要启动的附加服务 | 额外配置 |
|---------|-------------------|---------|
| `FEATURE_CHAT=true` | 无 | 无 |
| `FEATURE_SKILL_STUDIO=true` | `sandbox-build-worker` | `MCP_HMAC_SECRET` |
| `FEATURE_MCP=true` | `hmac-proxy` + `nanobot` | `MCP_HMAC_SECRET` + IM 平台配置 |
| `FEATURE_SCHEDULER=true` | `scheduler` + `scheduled-worker` | 无 |
| `RERANKER_ENABLED=true` | 无 | 建议 16GB+ RAM |

---

## 5. `docker-compose.prod.yml` 设计

### 5.1 关键原则

- **独立文件**，不与 `docker-compose.yml` 合并
- 生产只使用：

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production ...
```

- 不引用 `./backend/.env`
- 不挂载源码目录
- 仅挂载数据目录、配置目录和必要 socket

### 5.2 服务清单

#### 常驻核心服务

- `postgres`
- `redis`
- `qdrant`
- `backend`
- `frontend`
- `worker`
- `kb-worker`
- `sandbox-build-worker`
- `nginx`

#### 按 feature 启动

- `scheduler`
- `scheduled-worker`
- `hmac-proxy`
- `nanobot`

### 5.3 统一要求

- 除 nginx 外全部不暴露 `ports`
- 统一 `restart: always`
- 统一日志轮转：
  - `json-file`
  - `max-size: 50m`
  - `max-file: 5`

### 5.4 逐服务约束

#### postgres

- `POSTGRES_PASSWORD=${POSTGRES_PASSWORD}`
- 挂载数据目录
- 保留 healthcheck

#### redis

- `redis-server --appendonly yes --requirepass ${REDIS_PASSWORD}`
- healthcheck 使用带密码命令

#### qdrant

- 增加 healthcheck
- 不对外暴露端口

#### backend

- 不对外暴露端口
- 保持单 worker
- 环境变量由 compose `environment:` 显式注入
- `PG_DSN`、`REDIS_URL` 在 compose 中组装
- 挂载：
  - `./storage:/data/storage`
  - `/var/run/docker.sock:/var/run/docker.sock:ro`
  - `./infra/nanobot/config:/app/nanobot_config` 仅在启用 MCP 时使用

#### worker / kb-worker / sandbox-build-worker

- 与 backend 一样使用显式 `environment:`
- 不使用 `env_file`
- `sandbox-build-worker` 保留 `docker.sock`

#### scheduler / scheduled-worker

- 仅在 `FEATURE_SCHEDULER=true` 时启动
- 同样使用显式 `environment:`

#### frontend

- 不对外暴露端口
- build arg：

```bash
NEXT_PUBLIC_API_BASE_URL=/api/v1
```

- runtime env：

```bash
API_INTERNAL_URL=http://backend:8000/api/v1
```

#### hmac-proxy / nanobot

- 仅在 `FEATURE_MCP=true` 时启动
- hmac-proxy 不对外暴露端口
- nanobot 继续挂载 `infra/nanobot/config:/app/config:ro`

#### nginx

- 唯一对外端口：
  - `80:80`
  - `443:443` 可选
- upstream：
  - `/` -> `frontend:3000`
  - `/api/` -> `backend:8000`
  - `/health` -> `backend:8000/health`

### 5.5 启动命令

#### 最简启动

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d
```

#### 启用 scheduler

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d \
  postgres redis qdrant backend frontend worker kb-worker sandbox-build-worker scheduler scheduled-worker nginx
```

#### 启用 MCP

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production up -d \
  postgres redis qdrant backend frontend worker kb-worker sandbox-build-worker hmac-proxy nanobot nginx
```

`deploy.sh` 负责自动组装上述服务列表，用户无需手写。

---

## 6. nginx 配置

### 6.1 必须项

```nginx
proxy_buffering off;
proxy_cache off;
proxy_http_version 1.1;
proxy_set_header Connection "";
proxy_read_timeout 300s;

proxy_set_header Host $host;
proxy_set_header X-Real-IP $remote_addr;
proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;

client_max_body_size 100m;
```

### 6.2 TLS 策略

- 默认：仅 HTTP 80
- 如 `infra/nginx/certs/` 下存在证书，则同时启用 443
- 不把 Let's Encrypt 集成进本次 P0

这保证内网首发最简单，不把证书流程引入主链路。

### 6.3 非阻断可选项

- 安全头
- 限流
- certbot

保留模板注释，不进入本次自动验收。

---

## 7. `scripts/deploy.sh`

### 7.1 命令

```bash
./scripts/deploy.sh deploy
./scripts/deploy.sh update
./scripts/deploy.sh rollback
./scripts/deploy.sh status
```

### 7.2 deploy 流程

1. 预检
   - Docker >= 24
   - Compose V2
   - git 可用
   - Python3 可用（`build-skill-runtime.sh` 需要）
   - 磁盘 >= 50GB
   - `.env.production` 存在
   - 必填 env 非空
   - `AUTH_DEBUG_MODE=false`
   - `LLM_MOCK_MODE=false`
2. 准备运行时路径
   - 创建 `storage/uploads`
   - 创建 `storage/parsed`
   - 创建 `storage/reports`
   - 创建 `storage/sandbox_staged`
   - 创建 `infra/postgres`
   - 创建 `infra/redis`
   - 创建 `infra/qdrant`
   - 创建 `.deploy/`
3. 自动补全 `SANDBOX_HOST_STORAGE_ROOT`
   - 若为空，则写入 `$(pwd)/storage`
4. 构建镜像
   - 读取当前 `git SHA`
   - `docker compose -f docker-compose.prod.yml --env-file .env.production build`
   - 为 backend/frontend/hmac-proxy/nanobot 按 `SHA` 打 tag
   - `skill-runtime:latest` 仅在镜像不存在或显式 `--rebuild-runtime` 时构建
5. 启动基础设施
   - `postgres redis qdrant`
   - 等待 healthy
6. 启动应用层
   - `backend`
   - 等待 `/health`
   - `frontend worker kb-worker sandbox-build-worker`
   - 若 `FEATURE_SCHEDULER=true`，再启动 `scheduler scheduled-worker`
   - 若 `FEATURE_MCP=true`，再启动 `hmac-proxy nanobot`
7. 启动 nginx
8. 自动验收
9. 写入：
   - `.deploy/last_successful_release.json`
   - `.deploy/previous_release.json`（首次部署可为空）

### 7.3 update 流程

1. 调用 `backup.sh`
2. 保存当前 release 为 `previous_release`
3. `git pull`
4. 重新 build
5. 停应用层
6. 启动新版本应用层
7. 启动 / reload nginx
8. 自动验收
9. 成功则覆盖 `last_successful_release`
10. 失败则退出并提示执行 `rollback`

### 7.4 rollback 流程

1. 读取 `.deploy/previous_release.json`
2. 停应用层
3. 调用 `restore.sh`
4. 优先切回上一版本本地镜像 tag
5. 若本地 tag 缺失，再 fallback：
   - `git checkout <previous_sha>`
   - 重新 build
6. 启动服务
7. 自动验收

### 7.5 自动验收分层

#### A. deploy.sh 内置自动 gate

- `GET /health` 返回 200
- `GET /api/v1/features` 返回 200
- `POST /api/v1/auth/login` 用 `admin / INITIAL_ADMIN_PASSWORD` 登录成功
- 前端首页返回 200

#### B. 发布后人工验收

- 创建一次 review
- 触发一次 chat SSE
- 上传一个文件
- 执行一次 skill sandbox
- 若启用 MCP，执行一次 hmac-proxy 真链路调用

这样可以兼顾“脚本够简单”和“业务链路不空心化”。

### 7.6 status 输出

输出内容：

- 当前版本 SHA
- 上一版本 SHA
- 最近备份路径
- 已启用 feature
- 容器状态
- 对于有 healthcheck 的服务显示 `healthy/unhealthy`
- 对于无 healthcheck 的服务显示 `running/exited`

---

## 8. `backup.sh`

### 8.1 命令

```bash
./scripts/backup.sh
./scripts/backup.sh --db-only
./scripts/backup.sh --retention 7
```

### 8.2 流程

1. 停止应用层写入
   - `backend`
   - `worker`
   - `kb-worker`
   - `sandbox-build-worker`
   - 若启用 scheduler，则停 `scheduler scheduled-worker`
2. 备份 PostgreSQL

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T postgres \
  pg_dump -U postgres pharmacy_review | gzip > postgres.sql.gz
```

3. 备份 Qdrant
   - 使用当前版本 snapshot API，保存到 `qdrant-snapshots/`
4. 备份 Redis

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T redis \
  redis-cli -a "${REDIS_PASSWORD}" BGSAVE
```

5. 备份 `storage/`
6. 写 `manifest.json`
7. 恢复应用层服务
8. 清理过期备份

### 8.3 产物格式

```
backups/YYYY-MM-DD_HHMMSS/
  ├── postgres.sql.gz
  ├── qdrant-snapshots/
  ├── redis.rdb
  ├── storage.tar.gz
  └── manifest.json
```

---

## 9. `restore.sh`

### 9.1 命令

```bash
./scripts/restore.sh backups/2026-03-23_143000/
./scripts/restore.sh --latest
```

### 9.2 流程

1. 停所有服务
2. 恢复 PostgreSQL

```bash
gunzip -c postgres.sql.gz | docker compose -f docker-compose.prod.yml --env-file .env.production exec -T postgres \
  psql -U postgres -d pharmacy_review
```

必要时先 drop/recreate DB，再导入。

3. 恢复 Qdrant
   - 使用 snapshot restore API
4. 恢复 Redis
   - 覆盖 `dump.rdb`
5. 恢复 `storage/`
6. 按 `manifest.json` 切回对应版本
7. 启动全部服务
8. 执行自动验收

### 9.3 恢复完成判定

- admin 可登录
- `/api/v1/features` 正常
- frontend 可访问
- 若启用业务 feature，对应服务已拉起

---

## 10. 部署文档 `docs/DEPLOYMENT.md`

### 10.1 大纲

```md
# 生产部署指南

## 1. 环境要求
- Ubuntu 22.04+
- Docker >= 24
- Compose V2
- git
- Python 3
- 4C / 8GB / 50GB SSD

## 2. 三步部署
- git clone
- cp .env.production.template .env.production
- ./scripts/deploy.sh deploy

## 3. Feature 开关
- Scheduler
- MCP
- Skill Studio

## 4. 日常运维
- status
- logs
- backup
- restore
- update
- rollback

## 5. 故障排查
- 构建失败
- 健康检查失败
- LLM 不通
- SSE 中断
- 沙箱失败
```

---

## 11. 实施顺序

### Phase 1：先把部署主链打通

1. 修改 `backend/.dockerignore`
2. 修改 `frontend/Dockerfile`
3. 编写 `.env.production.template`
4. 编写 **独立** `docker-compose.prod.yml`
5. 编写 nginx 配置
6. 编写 `deploy.sh`

### Phase 2：补恢复能力

7. 编写 `backup.sh`
8. 编写 `restore.sh`
9. 做一次 update + rollback 演练

### Phase 3：补文档

10. 编写 `docs/DEPLOYMENT.md`
11. 做一次全新主机演练

---

## 12. 验收标准

### 12.1 部署验收

- [ ] 全新 Ubuntu 22.04 上 `deploy.sh deploy` 一步完成
- [ ] 生产启动命令不依赖 `docker-compose.yml`
- [ ] backend 镜像中不包含 `backend/.env`
- [ ] backend/worker/scheduler 等服务不再继承开发 `env_file`

### 12.2 功能验收

- [ ] admin 可登录
- [ ] review 可完成
- [ ] chat SSE 不被 nginx 截断
- [ ] 文件上传成功
- [ ] skill sandbox 成功

### 12.3 运维验收

- [ ] `backup.sh` 产物完整
- [ ] `restore.sh` 恢复后功能正常
- [ ] `update` 后功能正常
- [ ] `rollback` 后功能正常
- [ ] `status` 输出版本、服务状态、feature 状态

---

## 13. 本版与 v3 的差异

- 不再使用 overlay 合并，改为独立 prod compose
- PostgreSQL 恢复路径改为与备份格式一致
- Skill Studio 条件配置修正为要求 `MCP_HMAC_SECRET`
- 自动验收拆成“脚本 gate + 人工业务验收”两层
- `skill-runtime` 改为按需构建，避免每次 update 都拖慢部署

