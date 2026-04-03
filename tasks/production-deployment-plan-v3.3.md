# MedAI OS 生产部署方案（v3.3，首发 Docker sandbox 版）

> 目标：单台 Linux 服务器，`docker compose` 一键部署。
>
> 优先级：**部署方便 > 用户体感速度 > 稳定性高 > 安全加固**。
>
> 环境假设：封闭内网，允许维护窗口，不要求零停机。
>
> 本版核心决策：**首发生产继续使用 Docker sandbox；`nsjail` 作为第二阶段优化与切换方案，不作为首发阻断项。**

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

#### 决策 A：首发生产 sandbox backend 固定为 `docker`

原因：

- 你当前最关心的是：
  - 部署简单
  - 用户体感够快
  - 先上线、再优化
- 当前代码里的 Docker sandbox 并不是“每一步都重建容器”，而是：
  - 每次 deep_agent run 启一个 sandbox 容器
  - 后续步骤复用该容器
- 对首发阶段的大多数真实请求，用户感知瓶颈更可能是：
  - LLM 调用
  - 文件处理
  - 多轮 deep_agent 执行
  - SSE 等待
- 如果首发就强推 `nsjail`，会增加部署复杂度、镜像复杂度和验收复杂度，但用户体感未必有显著提升

结论：

- 生产 `.env.production` 固定：

```bash
SANDBOX_BACKEND=docker
SANDBOX_IMAGE=skill-runtime:latest
```

- 首发方案不把 `nsjail` 作为上线阻断条件

#### 决策 B：`nsjail` 保留为第二阶段优化项

原因：

- 仓库已经有 `nsjail` 代码基础和迁移方案
- 但你现在优先级不是“立刻切更复杂的运行时”，而是“尽快稳定上线，确保体感够快”
- 更合适的方式是：
  - 先上线
  - 观察真实 `sandbox_start_ms`
  - 看用户是不是确实被 sandbox 启动拖慢
  - 再决定是否切换

结论：

- `nsjail` 不从方案中删除
- 但从“首发主链路”降级为“二阶段切换路线”
- 首发部署文档不要求部署同事处理 `nsjail`

#### 决策 C：首发重点优化“用户体感”，而不是 sandbox 冷启动极限

体感优化重点按优先级排序：

1. 首屏和登录可用
2. `/health`、`/api/v1/features`、登录链路稳定
3. chat SSE 不被 nginx 缓冲
4. `skill-runtime` 预构建，避免首次 deep_agent 现场构建
5. deep_agent 能稳定运行

不把以下内容作为首发重点：

- `nsjail` 冷启动优化
- seccomp / capability 硬化
- 在线 sandbox 包管理

---

## 2. 发布模型

- 发布类型：**单机 + 维护窗口**
- 升级流程：**停机备份 -> 拉代码 -> 构建镜像 -> 启动 -> 自动验收**
- 回滚流程：**停机 -> 恢复备份 -> 切回上一版本镜像 -> 启动 -> 自动验收**
- 镜像策略：目标机本地构建，按 `git SHA` 打 tag，保留上一版本 tag
- 并发策略：backend 单 worker

### 2.1 明确不承诺

- 不承诺零停机升级
- 不承诺多机 HA
- 不承诺首发即切 `nsjail`
- 不承诺在线 sandbox 包管理

---

## 3. 交付物

| 优先级 | 交付物 | 路径 | 说明 |
|--------|--------|------|------|
| P0 | 统一配置模板 | `.env.production.template` | 生产唯一配置入口 |
| P0 | 独立生产 compose | `docker-compose.prod.yml` | 不继承开发 compose |
| P0 | nginx 配置 | `infra/nginx/nginx.conf` + `infra/nginx/conf.d/default.conf` | 统一反代 + SSE |
| P0 | 部署脚本 | `scripts/deploy.sh` | `deploy/update/rollback/status` |
| P1 | 备份脚本 | `scripts/backup.sh` | 停写备份 |
| P1 | 恢复脚本 | `scripts/restore.sh` | 一键恢复 |
| P2 | 部署文档 | `docs/DEPLOYMENT.md` | 给部署同事 |

### 3.1 现有文件修改

| 文件 | 改动 | 原因 |
|------|------|------|
| `.gitignore` | 增加 `!.env.production.template` | 确保生产模板文件可提交到 git |
| `backend/.dockerignore` | 增加 `.env`、`.env.*` | 防止开发配置打进镜像 |
| `frontend/Dockerfile` | build stage 增加 `ARG NEXT_PUBLIC_API_BASE_URL` | 前端同源 `/api/v1` |

### 3.2 本次明确不新增

- 不新增 `backend/Dockerfile.nsjail`
- 不新增宿主机 `/opt/skill-runtime` 部署链
- 不新增 `nsjail` 专用生产脚本

### 3.3 明确不改的现有业务代码

- 不改 `backend/app/core/config.py`
- 不改 `backend/app/main.py`
- 不改 `backend/app/services/bootstrap.py`
- 不改 `frontend/src/lib/api.ts`
- 不改 `scripts/smoke-test.sh`

理由：

- 当前 Docker sandbox 主路径已能满足首发需要
- 本次核心在部署资产和运维链，而不是业务逻辑重构

---

## 4. `.env.production.template`

补充约束：

- 由于仓库根 `.gitignore` 已包含 `.env.*`，必须显式增加 `!.env.production.template`
- 目标是让部署模板可以入库、可被部署同事 `clone` 后直接看到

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
SANDBOX_BACKEND=docker
SANDBOX_IMAGE=skill-runtime:latest
SANDBOX_TIMEOUT_SECONDS=120
SANDBOX_HOST_STORAGE_ROOT=
NEXT_PUBLIC_API_BASE_URL=/api/v1
API_INTERNAL_URL=http://backend:8000/api/v1
```

说明：

- 首发不把 `CORS_ALLOW_ORIGINS` 列为必填项
- 当前浏览器侧请求走同源 `NEXT_PUBLIC_API_BASE_URL=/api/v1`
- 若未来改成前后端分域部署，再按实际域名显式设置 `CORS_ALLOW_ORIGINS`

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

### 4.5 可选项

```bash
# 若宿主机已安装 gVisor 等 Docker runtime，可后续启用；首发默认留空
SANDBOX_RUNTIME=
```

### 4.6 Feature → 服务 → 额外配置

| Feature | 需要启动的附加服务 | 额外配置 | 说明 |
|---------|-------------------|---------|------|
| `FEATURE_CHAT=true` | 无 | 无 | 正常启用 |
| `FEATURE_SKILL_STUDIO=true` | `sandbox-build-worker` 可选 | `MCP_HMAC_SECRET` | 基础 Studio 可用；若要在线重建 sandbox 运行时，再启 `sandbox-build-worker` |
| `FEATURE_MCP=true` | `hmac-proxy` + `nanobot` | `MCP_HMAC_SECRET` + IM 平台配置 | 正常启用 |
| `FEATURE_SCHEDULER=true` | `scheduler` + `scheduled-worker` | 无 | 正常启用 |

---

## 5. `docker-compose.prod.yml` 设计

### 5.1 关键原则

- **独立文件**，不与开发 `docker-compose.yml` 合并
- 生产只使用：

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production ...
```

- 不引用 `./backend/.env`
- 不挂载源码目录
- 仅挂载数据目录、配置目录和必要 socket

### 5.2 常驻核心服务

- `postgres`
- `redis`
- `qdrant`
- `backend`
- `frontend`
- `worker`
- `kb-worker`
- `nginx`

镜像构建约束：

- `backend`、`scheduled-worker`、`sandbox-build-worker` 使用 `backend/Dockerfile`
- `worker`、`kb-worker`、`scheduler` 使用 `backend/Dockerfile.worker`
- 原因：`backend/Dockerfile.worker` 包含 Java 11 与 ODL PDF 依赖，不能在 prod compose 中丢失

### 5.3 按 feature 启动

- `scheduler`
- `scheduled-worker`
- `hmac-proxy`
- `nanobot`
- `sandbox-build-worker`（仅当你要启用在线 sandbox 包管理时）

### 5.4 Redis 服务约束

- 启动命令使用：

```bash
redis-server --appendonly yes --requirepass ${REDIS_PASSWORD}
```

- healthcheck 必须带密码认证
- 若 healthcheck 在 compose `CMD-SHELL` 中引用容器环境变量，使用 `$$REDIS_PASSWORD`
  - 原因：避免 compose 在宿主机侧提前展开变量

### 5.5 backend 服务约束

- 使用现有 `backend/Dockerfile`
- 不对外暴露端口
- 保持单 worker
- 挂载：
  - `./storage:/data/storage`
  - `/var/run/docker.sock:/var/run/docker.sock:ro`
  - `./infra/nanobot/config:/app/nanobot_config` 仅在启用 MCP 时使用
- 环境变量显式注入：
  - `PG_DSN`
  - `REDIS_URL`
  - `QDRANT_URL`
  - `SANDBOX_BACKEND=docker`
  - `SANDBOX_IMAGE=skill-runtime:latest`
  - `SANDBOX_HOST_STORAGE_ROOT=${SANDBOX_HOST_STORAGE_ROOT}`

说明：

- 这条链路与当前代码天然兼容
- 部署复杂度最低
- 首发对用户体感通常已经够用
- `SANDBOX_HOST_STORAGE_ROOT` 的默认值由 `deploy.sh` 在启动前补齐并 export，不能在 compose 中写 `$(pwd)`

### 5.6 frontend 服务约束

- build arg：

```bash
NEXT_PUBLIC_API_BASE_URL=/api/v1
```

- runtime env：

```bash
API_INTERNAL_URL=http://backend:8000/api/v1
```

- `frontend/Dockerfile` 中新增的 `ARG/ENV` 必须放在 `COPY . .` 之后、`RUN npm run build` 之前
- 不改 `RUN npm run build` 本身，继续复用 `package.json` 中已有的 `NEXT_DIST_DIR=.next-build`

### 5.7 nginx 服务约束

- 唯一对外端口：
  - `80:80`
  - `443:443` 可选
- `/` -> `frontend:3000`
- `/api/` -> `backend:8000`
- `/health` -> `backend:8000/health`

---

## 6. `scripts/deploy.sh`

### 6.1 命令

```bash
./scripts/deploy.sh deploy
./scripts/deploy.sh update
./scripts/deploy.sh rollback
./scripts/deploy.sh status
```

### 6.2 deploy 流程

1. 预检
   - 宿主机是 Linux
   - Docker >= 24
   - Compose V2
   - git 可用
   - Python 3.9+
   - 磁盘可用空间 >= 50GB（不降到 20GB，需覆盖镜像、运行数据、备份余量）
   - `.env.production` 存在
   - 必填 env 非空
   - `AUTH_DEBUG_MODE=false`
   - `LLM_MOCK_MODE=false`
   - `SANDBOX_BACKEND=docker`

2. 准备运行时路径
   - `storage/uploads`
   - `storage/parsed`
   - `storage/reports`
   - `storage/sandbox_staged`
   - `infra/postgres`
   - `infra/redis`
   - `infra/qdrant`
   - `.deploy/`

3. 自动补全
   - 若 `SANDBOX_HOST_STORAGE_ROOT` 为空，则在当前 shell 中 `export SANDBOX_HOST_STORAGE_ROOT="$PWD/storage"`

4. 构建镜像
   - 读取当前 `git SHA`
   - 若 `skill-runtime:latest` 缺失，先执行 `scripts/build-skill-runtime.sh`
   - 默认 **不在每次 update 都重建 `skill-runtime`**
   - `docker compose -f docker-compose.prod.yml --env-file .env.production build`
   - 为 backend/frontend/worker/kb-worker/hmac-proxy/nanobot 按 `SHA` 打 tag

5. 启动顺序
   - `postgres redis qdrant`
   - 等待 healthy
   - `backend`
   - 等待 `/health`
   - `frontend worker kb-worker`
   - 若 `FEATURE_SCHEDULER=true`，再启 `scheduler scheduled-worker`
   - 若 `FEATURE_MCP=true`，再启 `hmac-proxy nanobot`
   - 若显式启用 sandbox 包管理，再启 `sandbox-build-worker`
   - `nginx`

6. 自动 gate
   - `GET /health`
   - `GET /api/v1/features`
   - 先加载 `.env.production`
   - `POST /api/v1/auth/login`
     - 用户名：`INITIAL_ADMIN_USERNAME`，未设置时默认 `admin`
     - 密码：`INITIAL_ADMIN_PASSWORD`
   - 前端首页返回 200
   - `docker image inspect skill-runtime:latest` 成功

7. 写入
   - `.deploy/last_successful_release.json`
   - `.deploy/previous_release.json`

### 6.3 update 流程

1. 调用 `backup.sh`
2. 保存当前 release 为 `previous_release`
3. `git pull`
4. 重新 build
5. 停应用层
6. 启动新版本应用层
7. 自动 gate
8. 成功则覆盖 `last_successful_release`
9. 失败则退出并提示执行 `rollback`

### 6.4 rollback 流程

1. 读取 `.deploy/previous_release.json`
2. 停应用层
3. 调用 `restore.sh`
4. 优先切回上一版本本地镜像 tag
5. 若本地 tag 缺失，再 fallback：
   - `git checkout <previous_sha>`
   - 重新 build
6. 启动服务
7. 自动验收

### 6.5 status 输出

- 当前版本 SHA
- 上一版本 SHA
- 当前 sandbox backend 目标值
- 最近备份路径
- 已启用 feature
- 容器状态
- 对于有 healthcheck 的服务显示 `healthy/unhealthy`
- 对于无 healthcheck 的服务显示 `running/exited`

---

## 7. `backup.sh`

### 7.1 命令

```bash
./scripts/backup.sh
./scripts/backup.sh --db-only
./scripts/backup.sh --retention 7
```

### 7.2 流程

1. 停止应用层写入
   - `backend`
   - `worker`
   - `kb-worker`
   - 若启用 scheduler，则停 `scheduler scheduled-worker`
   - 若启用 `sandbox-build-worker`，则一并停止
2. 备份 PostgreSQL

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T postgres \
  pg_dump -U postgres pharmacy_review | gzip > postgres.sql.gz
```

3. 备份 Qdrant
4. 备份 Redis

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec -T redis \
  redis-cli -a "${REDIS_PASSWORD}" BGSAVE
```

5. 备份 `storage/`
6. 写 `manifest.json`
7. 恢复应用层服务
8. 清理过期备份

### 7.3 产物格式

```text
backups/YYYY-MM-DD_HHMMSS/
  postgres.sql.gz
  qdrant-snapshots/
  redis.rdb
  storage.tar.gz
  manifest.json
```

---

## 8. `restore.sh`

### 8.1 命令

```bash
./scripts/restore.sh backups/2026-03-23_143000/
./scripts/restore.sh --latest
```

### 8.2 流程

1. 停所有服务
2. 恢复 PostgreSQL

```bash
gunzip -c postgres.sql.gz | docker compose -f docker-compose.prod.yml --env-file .env.production exec -T postgres \
  psql -U postgres -d pharmacy_review
```

3. 恢复 Qdrant
4. 恢复 Redis
5. 恢复 `storage/`
6. 按 `manifest.json` 切回对应版本
7. 启动全部服务
8. 执行自动验收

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

- 默认：仅 HTTP 80
- 如证书目录存在，则同时启用 443
- 不把证书签发流程纳入本次 P0

---

## 10. 首发阶段的“用户体感优化”重点

### 10.1 必做项

- `skill-runtime` 预构建，避免用户第一次 deep_agent 请求时现场构建
- nginx 正确支持 SSE，避免“看起来卡住”
- 自动 gate 至少覆盖登录链路
- 保证 backend/worker/kb-worker 不受开发 `.env` 污染

### 10.2 明确不把以下问题过度放大

- Docker sandbox 相比 `nsjail` 的冷启动差距

判断依据：

- 首发阶段更可能影响体感的是 LLM、文件处理和多轮执行
- 当前 Docker sandbox 方案实现更简单、排障更直接
- 用真实线上数据判断是否值得切 `nsjail`，比现在先复杂化更稳

### 10.3 上线后要观察的指标

- deep_agent 总耗时
- `sandbox_start_ms`
- LLM API 平均响应时长
- chat SSE 首包延迟
- 大文件处理耗时

如果上线后发现：

- `sandbox_start_ms` 占比明显偏高
- 并发 deep_agent 请求增多
- Docker daemon 成为瓶颈

再进入第二阶段 `nsjail` 迁移。

---

## 11. 第二阶段：`nsjail` 切换路线

本次只保留方向，不纳入首发交付。

第二阶段触发条件建议：

- sandbox 启动耗时确实影响用户体感
- deep_agent 请求量上来
- 需要更细的资源隔离
- 团队已经完成一轮生产稳定期

第二阶段再单独做：

- `backend/Dockerfile.nsjail`
- `SANDBOX_BACKEND=nsjail`
- `SANDBOX_NSJAIL_STRICT=true`
- `nsjail` 专项 canary 和切换演练

---

## 12. 部署文档 `docs/DEPLOYMENT.md`

必须写清楚：

- Linux-only
- 三步部署
- `.env.production` 填写
- 首发使用 Docker sandbox，不要求部署同事处理 `nsjail`
- 如何预构建 `skill-runtime`
- `deploy/update/rollback/backup/restore/status`
- 常见故障：
  - backend 健康检查失败
  - `skill-runtime` 缺失
  - `docker.sock` 不可用
  - LLM 不通
  - SSE 中断

---

## 13. 实施顺序

### Phase 1：先把部署主链打通

1. 修改根 `.gitignore`
2. 修改 `backend/.dockerignore`
3. 修改 `frontend/Dockerfile`
4. 编写 `.env.production.template`
5. 编写独立 `docker-compose.prod.yml`
6. 编写 nginx 配置
7. 编写 `deploy.sh`

### Phase 2：补恢复能力

8. 编写 `backup.sh`
9. 编写 `restore.sh`
10. 做一次 update + rollback 演练

### Phase 3：补文档

11. 编写 `docs/DEPLOYMENT.md`
12. 做一次全新 Linux 主机演练

### Phase 4：稳定后再评估 `nsjail`

12. 收集真实运行指标
13. 再决定是否启动 `nsjail` 切换项目

---

## 14. 验收标准

### 14.1 部署验收

- [ ] 全新 Linux 主机上 `deploy.sh deploy` 一步完成
- [ ] 生产启动命令不依赖开发 `docker-compose.yml`
- [ ] backend 镜像中不包含 `backend/.env`
- [ ] backend/worker 等服务不再继承开发 `env_file`
- [ ] `skill-runtime:latest` 在首发前已准备好

### 14.2 功能验收

- [ ] admin 可登录
- [ ] review 可完成
- [ ] chat SSE 不被 nginx 截断
- [ ] 文件上传成功
- [ ] skill sandbox 成功

### 14.3 运维验收

- [ ] `backup.sh` 产物完整
- [ ] `restore.sh` 恢复后功能正常
- [ ] `update` 后功能正常
- [ ] `rollback` 后功能正常
- [ ] `status` 输出版本、服务状态、feature 状态

### 14.4 明确不纳入本版验收

- [ ] `nsjail` 已上线
- [ ] `nsjail` canary
- [ ] `sandbox-build-worker` 在线运行时管理
- [ ] seccomp / capability 硬化
- [ ] certbot 自动签发

---

## 15. 本版与 v3.2 的差异

- 从“首发即上 `nsjail`”改为“首发继续 Docker sandbox”
- 删除 `backend/Dockerfile.nsjail` 作为首发交付物
- 删除容器内 `nsjail` 生产主链要求
- `nsjail` 从 P0 主链改为 P2 后续优化项
- 部署和验收口径重新对准“部署简单 + 用户体感够快”

---

## 16. 结论

这版方案的核心不是否认 `nsjail` 的价值，而是承认你当前真正需要的是：

- 先把系统稳定、简单地交付出去
- 先保证用户感觉“能用、响应不拖、流程顺”
- 再在真实运行数据基础上决定是否投入 `nsjail`

首发阶段，用 Docker sandbox 是一个更务实的选择。
