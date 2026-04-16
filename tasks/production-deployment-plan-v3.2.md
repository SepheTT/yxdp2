# MedAI OS 生产部署方案（v3.2，Linux `nsjail` 修订稿）

> 目标：单台 Linux 服务器，`docker compose` 一键部署。
>
> 优先级：**部署方便 > 稳定性高 > 安全加固**。
>
> 环境假设：封闭内网，允许维护窗口，不要求零停机。
>
> 本版新增硬约束：**Linux 生产环境必须启用 `nsjail`，不再沿用 Docker sandbox 作为生产默认后端。**

---

## 1. 本次修订的根决策

### 1.1 保留 v3.1 的取舍

- 单机部署
- 有维护窗口
- backend 保持单 worker
- 独立 `docker-compose.prod.yml`
- TLS 可选
- 安全头 / 限流 / 监控不是本次上线阻断项

### 1.2 本版新增决策

#### 决策 A：Linux 生产的 sandbox backend 固定为 `nsjail`

原因：

- 当前代码已经具备 `nsjail` 双后端适配、启动检查和 strict fail-closed 机制
- 你明确要求：mac 上无法启用，Linux 部署后必须启用 `nsjail`
- 如果生产仍默认 `SANDBOX_BACKEND=docker`，那等于没有真正完成这件事

结论：

- 生产 `.env.production` 固定：

```bash
SANDBOX_BACKEND=nsjail
SANDBOX_NSJAIL_STRICT=true
```

- 自动验收必须确认 backend 的 effective sandbox backend 为 `nsjail`

#### 决策 B：采用“容器内 `nsjail`”而不是“宿主机原生 `nsjail + /opt/rootfs`”链路

原因：

- 你当前目标是部署简单、稳定、方便交给同事
- 宿主机原生链路会引入：
  - `systemd`
  - `/opt/skill-runtime`
  - rootfs tar 包分发
  - host 级 `nsjail` 安装
  - canary/rootfs 切换/runbook
- 这些更接近长期生产硬化方案，不适合本次最小可交付

结论：

- 新增 **生产专用 backend 镜像**：`backend/Dockerfile.nsjail`
- `skill-runtime:latest` 仍作为 sandbox rootfs 来源
- backend 镜像构建时把 `skill-runtime:latest` 复制到 `/opt/skill-runtime`
- backend 容器以：
  - `privileged: true`
  - `cgroup: host`
 运行
- 不采用 `/opt/skill-runtime` 宿主机部署流程作为本次 P0

#### 决策 C：`sandbox-build-worker` 和“在线 sandbox 包管理”不纳入本次生产主链路

原因：

- 当前代码里 sandbox package management 仅在 effective backend 为 `docker` 时可用
- 生产切到 `nsjail` 后，这部分接口会返回 `sandbox_backend_unsupported`
- 如果仍把它当作主链路，会让部署和验收复杂化

结论：

- 本次生产 compose **不默认启动** `sandbox-build-worker`
- `FEATURE_SKILL_STUDIO=true` 仍然可用，但验收范围只覆盖：
  - Skill Studio 基础创建/编辑/发布
  - deep_agent/sandbox 真执行
- 不把 `/sandbox-settings` 的包管理能力纳入本次验收

---

## 2. 发布模型

- 发布类型：**单机 + 维护窗口**
- 升级流程：**停机备份 -> 构建 `skill-runtime` -> 构建 `backend-nsjail` -> 启动 -> 自动验收**
- 回滚流程：**停机 -> 恢复备份 -> 切回上一版本镜像 -> 启动 -> 自动验收**
- 镜像策略：
  - `skill-runtime:${GIT_SHA}`
  - `backend-nsjail:${GIT_SHA}`
  - 其他应用镜像按 `${GIT_SHA}` 打 tag
- 并发策略：backend 单 worker

### 2.1 明确不承诺

- 不承诺零停机升级
- 不承诺多机 HA
- 不承诺宿主机原生 `nsjail` 发布
- 不承诺在线 sandbox 包管理

---

## 3. 交付物

| 优先级 | 交付物 | 路径 | 说明 |
|--------|--------|------|------|
| P0 | 统一配置模板 | `.env.production.template` | 生产唯一配置入口 |
| P0 | 独立生产 compose | `docker-compose.prod.yml` | 不继承开发 compose |
| P0 | backend nsjail 镜像定义 | `backend/Dockerfile.nsjail` | 生产 backend 专用 |
| P0 | nginx 配置 | `infra/nginx/nginx.conf` + `infra/nginx/conf.d/default.conf` | 统一反代 |
| P0 | 部署脚本 | `scripts/deploy.sh` | `deploy/update/rollback/status` |
| P1 | 备份脚本 | `scripts/backup.sh` | 停写备份 |
| P1 | 恢复脚本 | `scripts/restore.sh` | 一键恢复 |
| P2 | 部署文档 | `docs/DEPLOYMENT.md` | 给部署同事 |

### 3.1 现有文件修改

| 文件 | 改动 | 原因 |
|------|------|------|
| `backend/.dockerignore` | 增加 `.env`、`.env.*` | 防止开发配置打进镜像 |
| `frontend/Dockerfile` | build stage 增加 `ARG NEXT_PUBLIC_API_BASE_URL` | 前端同源 `/api/v1` |

### 3.2 新增文件

- `backend/Dockerfile.nsjail`
- `.env.production.template`
- `docker-compose.prod.yml`
- `infra/nginx/nginx.conf`
- `infra/nginx/conf.d/default.conf`
- `scripts/deploy.sh`
- `scripts/backup.sh`
- `scripts/restore.sh`
- `docs/DEPLOYMENT.md`

### 3.3 明确不改的现有业务代码

- 不改 `backend/app/core/config.py`
- 不改 `backend/app/main.py`
- 不改 `backend/app/services/bootstrap.py`
- 不改 `frontend/src/lib/api.ts`
- 不改 `scripts/smoke-test.sh`

理由：

- `nsjail` 主路径已在代码里具备
- 本次问题不在业务逻辑，而在生产交付链没接上

---

## 4. `.env.production.template`

### 4.1 基础必填项

```bash
APP_ENV=production
DOMAIN_NAME=192.168.1.100

JWT_SECRET=
INITIAL_ADMIN_PASSWORD=

POSTGRES_PASSWORD=
REDIS_PASSWORD=

LLM_API_BASE=
LLM_API_KEY=
LLM_MODEL_NAME=kimi-k2.5

EMBEDDING_API_BASE=
EMBEDDING_API_KEY=
EMBEDDING_MODEL_NAME=bge-m3
EMBEDDING_DIM=1024
```

### 4.2 必须固定值

```bash
AUTH_DEBUG_MODE=false
LLM_MOCK_MODE=false
SANDBOX_BACKEND=nsjail
SANDBOX_NSJAIL_STRICT=true
SANDBOX_IMAGE=skill-runtime:latest
NSJAIL_BIN=/usr/local/bin/nsjail
NSJAIL_CFG=/etc/nsjail/skill-sandbox.cfg
NSJAIL_ROOTFS=/opt/skill-runtime
SANDBOX_TIMEOUT_SECONDS=120
SANDBOX_HOST_STORAGE_ROOT=
NEXT_PUBLIC_API_BASE_URL=/api/v1
API_INTERNAL_URL=http://backend:8000/api/v1
```

### 4.3 Feature Flags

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

### 4.4 条件必填

```bash
# FEATURE_SKILL_STUDIO=true 或 FEATURE_MCP=true 时必填
MCP_HMAC_SECRET=

# FEATURE_MCP=true 且接 Telegram 时必填
TELEGRAM_BOT_TOKEN=
```

### 4.5 Feature → 服务 → 说明

| Feature | 附加服务 | 额外配置 | 说明 |
|---------|----------|----------|------|
| `FEATURE_CHAT=true` | 无 | 无 | 正常启用 |
| `FEATURE_SKILL_STUDIO=true` | 无 | `MCP_HMAC_SECRET` | 基础 Studio 可用，不含 sandbox package 管理 |
| `FEATURE_MCP=true` | `hmac-proxy` + `nanobot` | `MCP_HMAC_SECRET` + IM 平台配置 | 正常启用 |
| `FEATURE_SCHEDULER=true` | `scheduler` + `scheduled-worker` | 无 | 正常启用 |

---

## 5. `backend/Dockerfile.nsjail`

### 5.1 设计目标

- 用于生产 backend
- 不使用 `--reload`
- 把 `skill-runtime:latest` 复制为 rootfs
- 安装 `nsjail`
- 内置 `infra/nsjail/skill-sandbox.cfg`

### 5.2 构建方式

- build context：仓库根目录
- 多阶段构建：
  - Stage 1：`FROM skill-runtime:latest AS rootfs`
  - Stage 2：backend + `nsjail`

### 5.3 运行命令

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### 5.4 与 `backend/Dockerfile.nsjail-dev` 的区别

- `Dockerfile.nsjail-dev` 保留给 macOS/Colima 验证
- 新的 `Dockerfile.nsjail` 只服务生产
- 生产版不挂源码，不开 reload，不做 dev profile

---

## 6. `docker-compose.prod.yml` 设计

### 6.1 关键原则

- 仍然是**独立文件**
- 不与开发 `docker-compose.yml` 合并
- 不引用 `./backend/.env`
- 生产唯一入口：

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production ...
```

### 6.2 常驻核心服务

- `postgres`
- `redis`
- `qdrant`
- `backend`
- `frontend`
- `worker`
- `kb-worker`
- `nginx`

### 6.3 按 feature 启动

- `scheduler`
- `scheduled-worker`
- `hmac-proxy`
- `nanobot`

### 6.4 本版明确不纳入

- `sandbox-build-worker`

说明：

- `nsjail` 生产链路下，不把在线 sandbox 包管理作为主部署能力

### 6.5 backend 服务约束

- 使用 `backend/Dockerfile.nsjail`
- `privileged: true`
- `cgroup: host`
- 不挂源码
- 不暴露端口
- 挂载：
  - `./storage:/data/storage`
  - `./infra/nanobot/config:/app/nanobot_config` 仅在启用 MCP 时使用
- healthcheck 保留
- 环境变量显式注入：
  - `PG_DSN`
  - `REDIS_URL`
  - `QDRANT_URL`
  - `SANDBOX_BACKEND=nsjail`
  - `SANDBOX_NSJAIL_STRICT=true`
  - `NSJAIL_BIN`
  - `NSJAIL_CFG`
  - `NSJAIL_ROOTFS`

### 6.6 frontend 服务约束

- build arg：

```bash
NEXT_PUBLIC_API_BASE_URL=/api/v1
```

- runtime env：

```bash
API_INTERNAL_URL=http://backend:8000/api/v1
```

### 6.7 nginx 服务约束

- 唯一对外端口：
  - `80:80`
  - `443:443` 可选
- `/` -> `frontend:3000`
- `/api/` -> `backend:8000`
- `/health` -> `backend:8000/health`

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
   - 宿主机必须是 Linux
   - Docker >= 24
   - Compose V2
   - git 可用
   - Python 3.9+
   - 磁盘 >= 50GB
   - `.env.production` 存在
   - 必填 env 非空
   - `AUTH_DEBUG_MODE=false`
   - `LLM_MOCK_MODE=false`
   - `SANDBOX_BACKEND=nsjail`
   - `SANDBOX_NSJAIL_STRICT=true`

2. 准备目录
   - `storage/uploads`
   - `storage/parsed`
   - `storage/reports`
   - `storage/sandbox_staged`
   - `infra/postgres`
   - `infra/redis`
   - `infra/qdrant`
   - `.deploy/`

3. 构建镜像
   - 读取当前 `git SHA`
   - 先构建 `skill-runtime:${SHA}`
   - tag 为 `skill-runtime:latest`
   - 再构建 `backend-nsjail:${SHA}`
   - 再构建 frontend/worker 等镜像

4. 启动顺序
   - `postgres redis qdrant`
   - 等待 healthy
   - `backend`
   - 等待 `/health`
   - `frontend worker kb-worker`
   - 若 `FEATURE_SCHEDULER=true`，再启 `scheduler scheduled-worker`
   - 若 `FEATURE_MCP=true`，再启 `hmac-proxy nanobot`
   - `nginx`

5. 自动 gate
   - `GET /health`
   - `GET /api/v1/features`
   - `POST /api/v1/auth/login`
   - 前端首页返回 200
   - `docker compose exec -T backend ... resolve_effective_backend()` 返回 `nsjail`

6. 写 release 记录
   - `.deploy/last_successful_release.json`
   - `.deploy/previous_release.json`

### 7.3 update 流程

1. 调 `backup.sh`
2. 保存当前 release 为 `previous_release`
3. `git pull`
4. 重新构建 `skill-runtime` 和 `backend-nsjail`
5. 停应用层
6. 启动新版本
7. 自动 gate
8. 成功则覆盖 `last_successful_release`
9. 失败则提示执行 `rollback`

### 7.4 rollback 流程

1. 读取 `.deploy/previous_release.json`
2. 停应用层
3. 调用 `restore.sh`
4. 优先切回：
   - `skill-runtime:${previous_sha}`
   - `backend-nsjail:${previous_sha}`
   - 其他应用镜像 `${previous_sha}`
5. 若本地镜像缺失，再 fallback：
   - `git checkout <previous_sha>`
   - 重新 build
6. 启动服务
7. 自动 gate

### 7.5 status 输出

- 当前版本 SHA
- 上一版本 SHA
- 当前 sandbox backend 目标值
- 最近备份路径
- 已启用 feature
- 容器状态
- 对有 healthcheck 的服务显示 `healthy/unhealthy`
- 对无 healthcheck 的服务显示 `running/exited`

---

## 8. `backup.sh` / `restore.sh`

### 8.1 备份内容

- PostgreSQL：`pg_dump | gzip`
- Qdrant snapshot
- Redis `dump.rdb`
- `storage/`
- `manifest.json`
- 当前 release SHA

### 8.2 恢复内容

- `gunzip -c postgres.sql.gz | psql`
- Qdrant snapshot restore
- Redis `dump.rdb`
- `storage/`
- 切回 manifest 记录的镜像版本

### 8.3 关键差异

本版不再需要额外恢复宿主机 `/opt/skill-runtime`，因为 rootfs 已打进 `backend-nsjail` 镜像版本里。

---

## 9. nginx

### 9.1 必须项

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

### 9.2 TLS 策略

- 默认只开 80
- 如果证书目录存在再开 443
- 不把 certbot 纳入本次 P0

---

## 10. 部署文档 `docs/DEPLOYMENT.md`

必须写清楚：

- Linux-only
- 三步部署
- `.env.production` 填写
- `nsjail` 已内置在 backend 生产镜像中
- `sandbox-build-worker` / sandbox package 管理不在本次范围
- `deploy/update/rollback/backup/restore/status`
- 常见故障：
  - backend 健康检查失败
  - backend effective sandbox backend 不是 `nsjail`
  - `skill-runtime` 构建失败
  - LLM 不通
  - SSE 中断

---

## 11. 实施顺序

### Phase 1：打通 nsjail 主链

1. 修改 `backend/.dockerignore`
2. 修改 `frontend/Dockerfile`
3. 新增 `backend/Dockerfile.nsjail`
4. 编写 `.env.production.template`
5. 编写独立 `docker-compose.prod.yml`

### Phase 2：打通部署入口

6. 编写 nginx 配置
7. 编写 `deploy.sh`
8. 跑通首发 deploy

### Phase 3：补恢复链

9. 编写 `backup.sh`
10. 编写 `restore.sh`
11. 跑通 update + rollback

### Phase 4：补文档

12. 编写 `docs/DEPLOYMENT.md`
13. 做一次全新 Linux 主机演练

---

## 12. 验收标准

### 12.1 部署验收

- [ ] 全新 Linux 主机上 `deploy.sh deploy` 一步完成
- [ ] 生产启动命令不依赖开发 `docker-compose.yml`
- [ ] backend 镜像中不包含 `backend/.env`
- [ ] backend 启动后 effective sandbox backend 为 `nsjail`

### 12.2 功能验收

- [ ] admin 可登录
- [ ] review 可完成
- [ ] chat SSE 不被 nginx 截断
- [ ] 文件上传成功
- [ ] skill sandbox 成功

### 12.3 明确不纳入本版验收

- [ ] `/sandbox-settings` 在线包管理
- [ ] `sandbox-build-worker`
- [ ] 宿主机原生 rootfs 切换
- [ ] certbot 自动签发

### 12.4 运维验收

- [ ] `backup.sh` 产物完整
- [ ] `restore.sh` 恢复后功能正常
- [ ] `update` 后功能正常
- [ ] `rollback` 后功能正常
- [ ] `status` 输出版本、服务状态、feature 状态

---

## 13. 本版与 v3.1 的差异

- 生产 sandbox backend 从 `docker` 改为 `nsjail`
- 新增 `backend/Dockerfile.nsjail`，把 `nsjail` 真正接入生产镜像
- 生产 backend 改为 `privileged + cgroup: host` 的 `nsjail` 运行模式
- 不再把 `sandbox-build-worker` 视为基础生产服务
- rollback 从“恢复数据 + 切版本”扩展为“恢复数据 + 切回 `skill-runtime` / `backend-nsjail` 镜像版本”
- 自动验收新增“effective backend 必须为 `nsjail`”

---

## 14. 结论

这版方案的核心不是“补一个 Linux 备注”，而是把 **`nsjail` 从仓库里的候选能力，提升为生产部署主链的一部分**。

同时，为了保持部署简单，本版刻意不采用宿主机原生 rootfs 管理方案，而是选择：

- 容器内 `nsjail`
- 独立 prod compose
- 版本化镜像回滚

这样更符合你当前的实际目标：**同事容易部署、链路稳定、Mac 开发与 Linux 生产职责清晰分开。**
