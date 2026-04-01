# MedAI OS 生产部署方案（修订版 v2）

> 目标：在单台 Linux 服务器上，以 `docker compose` 方式部署当前系统，达到“可上线、可升级、可恢复、可运维”的最低生产标准。
>
> 本方案替代 `tasks/production-deployment-plan.md` 中不成立或未闭环的部分，作为第二轮评审基线。

---

## 1. 发布目标与明确边界

### 1.1 本次要保证的能力

- 单机生产部署，统一入口为 `nginx`，仅暴露 `80/443`
- 所有核心服务可通过 `docker compose` 拉起并通过最小验收
- 发布过程可重复执行，失败后有明确恢复路径
- 生产容器**不读取本地开发 `.env`**
- 有可执行的备份、恢复、版本记录和上线后巡检

### 1.2 本次明确不承诺的能力

- **不承诺零停机升级**
- **不承诺高可用 / 多机容灾**
- **不承诺应用级秒级回滚**
- **不承诺无外部网络构建**

### 1.3 本次选择的发布模型

- 发布类型：**有维护窗口的单机发布**
- 升级方式：**停机窗口内更新，不做“滚动更新无中断”承诺**
- 回滚方式：**以“备份恢复 + 上一版本镜像/代码重新部署”为准**
- 镜像策略：在目标机上按 `git SHA` 打版本 tag，并在每次更新前保留上一版本地镜像 tag

这四条是本方案的根决策，后续脚本、compose、验收、文档都必须围绕这四条展开，不能再写成“看起来像零停机”的表述。

---

## 2. 当前系统事实基线

### 2.1 当前默认服务清单

当前默认 compose 服务为：

- 基础设施：`postgres`、`redis`、`qdrant`
- Web/API：`backend`、`frontend`
- 后台任务：`worker`、`kb-worker`、`scheduled-worker`、`sandbox-build-worker`、`scheduler`
- MCP/IM：`hmac-proxy`、`nanobot`

### 2.2 当前代码中的关键生产风险

- `backend/app/core/config.py` 会主动加载仓库根 `.env` 和 `backend/.env`
- `backend/.dockerignore` 未排除 `.env*`，后端镜像可能把本地密钥和开发配置打进去
- backend 启动时会执行 `init_db()`、`ensure_seed_data()`、`ensure_kb_chunk_index()`；若直接改成多 worker，首发空库有并发初始化风险
- 当前 schema 由应用启动时自动执行 DDL，不能把“应用回滚”误写成稳定能力
- 前端浏览器侧 API 地址当前依赖 `NEXT_PUBLIC_API_BASE_URL`，会增加 TLS 首次部署和域名切换复杂度
- 当前 smoke test 把 MCP 链路写成必测，不适合作为按 feature 裁剪的生产验收脚本

---

## 3. 修订后的交付物

### 3.1 新增文件

| 交付物 | 路径 | 说明 |
|--------|------|------|
| 生产环境模板 | `.env.production.template` | 统一生产配置 |
| 生产 compose overlay | `docker-compose.prod.yml` | 生产网络、资源、healthcheck、日志 |
| nginx 全局配置 | `infra/nginx/nginx.conf` | 全局 worker/log/http 配置 |
| nginx 站点配置 | `infra/nginx/conf.d/default.conf` | TLS、反代、SSE、限流 |
| 部署脚本 | `scripts/deploy.sh` | `deploy/update/rollback/status` |
| 备份脚本 | `scripts/backup.sh` | 一致性备份 |
| 恢复脚本 | `scripts/restore.sh` | 恢复 runbook 落地 |
| 部署文档 | `docs/DEPLOYMENT.md` | 安装、升级、恢复、排障 |
| 发布元数据目录 | `.deploy/` | 保存最近成功版本、最近备份、镜像 tag 信息 |

### 3.2 必须修改的现有文件

| 文件 | 必改内容 | 原因 |
|------|---------|------|
| `backend/.dockerignore` | 增加 `.env`、`.env.*` | 防止本地敏感配置进镜像 |
| `backend/app/core/config.py` | 生产模式禁用自动加载本地 `.env`；仅 dev 显式开启 | 防止生产容器吃到开发配置 |
| `backend/app/main.py` | 去掉非只读启动副作用，或改为只在 init job 中执行 | 避免多 worker / 多容器并发初始化 |
| `backend/app/services/bootstrap.py` | seed 逻辑改成显式 init 流程或加全局锁/UPSERT | 消除首发空库竞态 |
| `frontend/src/lib/api.ts` | 浏览器侧 API 基地址改为同源 `/api/v1`；SSR 用 `API_INTERNAL_URL` | 简化域名和 TLS 切换 |
| `frontend/Dockerfile` | 支持 `NEXT_PUBLIC_API_BASE_URL` build arg，保留 `API_INTERNAL_URL` runtime env | 保证前后端容器内地址正确 |
| `scripts/smoke-test.sh` | 改为按 feature 执行可选检查，不再默认要求 MCP | 适配生产 feature 组合 |

如果这些现有文件不改，本方案不能成立。

---

## 4. 关键架构决策

### 4.1 配置加载策略

- 生产唯一入口配置文件：项目根 `.env.production`
- `docker compose -f docker-compose.yml -f docker-compose.prod.yml --env-file .env.production ...`
- backend / worker / scheduler / hmac-proxy / nginx 只读容器环境变量，不读取仓库内 `.env`
- nanobot 继续保留独立 `infra/nanobot/config/.env`，但仅存放 IM 平台配置；LLM/MCP 相关配置由 compose `environment` 传入

### 4.2 初始化与迁移策略

- 新增一个**一次性 init job**，只在部署阶段执行一次
- init job 负责：
  - 数据目录初始化
  - `init_db()`
  - seed admin 用户
  - seed 默认 skills
  - `ensure_kb_chunk_index()`
- web backend 自身启动后只做：
  - 连接池初始化
  - 只读型依赖检查
  - router / middleware / feature gate 注册
- **不允许**再把“写库初始化逻辑”留在多 worker web 进程启动路径里

### 4.3 backend 并发策略

- v1 默认 `BACKEND_WEB_CONCURRENCY=2`
- 只有在 init job 独立完成后，backend 才允许多 worker
- 若首发阶段 init job 尚未拆出，则 backend 生产必须临时保持单 worker，直到该改造完成

### 4.4 回滚策略

- 权威回滚：`停止应用 -> 恢复最近一次更新前备份 -> 切回上一成功版本 -> 重启 -> 验收`
- 应用级快速回退只作为加速手段，不作为承诺能力
- 若更新中涉及 schema 变化，默认按“需要数据恢复”处理

### 4.5 前端 API 路径策略

- 浏览器端统一使用相对路径 `/api/v1`
- SSR / server-side fetch 统一使用 `API_INTERNAL_URL=http://backend:8000/api/v1`
- `NEXT_PUBLIC_API_BASE_URL` 仅保留兼容能力，生产默认值为 `/api/v1`

这样可避免“第一次发证前是 HTTP、发证后又变 HTTPS”导致前端构建参数失真。

---

## 5. 生产拓扑与服务矩阵

### 5.1 对外暴露

- `nginx:80`
- `nginx:443`

### 5.2 仅内部网络

- `postgres:5432`
- `redis:6379`
- `qdrant:6333`
- `backend:8000`
- `frontend:3000`
- `hmac-proxy:9000`
- 所有 worker / scheduler / nanobot

### 5.3 服务分组

#### 核心必开

- `postgres`
- `redis`
- `qdrant`
- `backend`
- `frontend`
- `worker`
- `kb-worker`
- `sandbox-build-worker`
- `nginx`

#### 按 feature 开启

- `scheduler` + `scheduled-worker`
  - 条件：`FEATURE_SCHEDULER=true`
- `hmac-proxy` + `nanobot`
  - 条件：`FEATURE_MCP=true`

### 5.4 健康定义

- `healthy`
  - compose healthcheck 通过
- `ready`
  - 对外接口可访问且关键依赖联通
- `accepted`
  - 通过 `smoke-test.sh` 对应该 feature 组合的所有检查

`status` 命令必须同时输出这三个层次，不能只看容器是否在运行。

---

## 6. `.env.production.template` 设计

### 6.1 REQUIRED：必须填写

- `APP_ENV=production`
- `JWT_SECRET`
- `INITIAL_ADMIN_PASSWORD`
- `POSTGRES_PASSWORD`
- `REDIS_PASSWORD`
- `DOMAIN_NAME`
- `LLM_API_BASE`
- `LLM_API_KEY`
- `EMBEDDING_API_BASE`
- `EMBEDDING_API_KEY`

### 6.2 REQUIRED WHEN FEATURE ENABLED：条件必填

- `MCP_HMAC_SECRET`
  - 条件：`FEATURE_MCP=true` 或 `FEATURE_SKILL_STUDIO=true` 且未设置 `STUDIO_TOKEN_SECRET`
- `STUDIO_TOKEN_SECRET`
  - 条件：`FEATURE_SKILL_STUDIO=true` 且不复用 `MCP_HMAC_SECRET`
- `TELEGRAM_BOT_TOKEN` / 飞书 / 钉钉等
  - 条件：启用对应 IM 集成

### 6.3 MUST BE FALSE IN PRODUCTION

- `AUTH_DEBUG_MODE=false`
- `LLM_MOCK_MODE=false`

### 6.4 明确默认值

- `FEATURE_CHAT=false`
- `FEATURE_SKILL_STUDIO=false`
- `FEATURE_MCP=false`
- `FEATURE_SCHEDULER=false`
- `FEATURE_SKILL_MARKET=false`
- `RERANKER_ENABLED=false`
- `SANDBOX_BACKEND=docker`
- `BACKEND_WEB_CONCURRENCY=2`
- `CORS_ALLOW_ORIGINS=https://${DOMAIN_NAME}`
- `API_INTERNAL_URL=http://backend:8000/api/v1`
- `NEXT_PUBLIC_API_BASE_URL=/api/v1`

### 6.5 feature -> 服务 -> 必填配置矩阵

| Feature | 需要服务 | 额外必填配置 |
|---------|---------|-------------|
| `FEATURE_CHAT` | backend、frontend、worker | 无新增 |
| `FEATURE_SKILL_STUDIO` | backend、frontend、worker、sandbox-build-worker | `STUDIO_TOKEN_SECRET` 或 `MCP_HMAC_SECRET` |
| `FEATURE_MCP` | backend、hmac-proxy、nanobot | `MCP_HMAC_SECRET` + IM 平台配置 |
| `FEATURE_SCHEDULER` | backend、scheduler、scheduled-worker、redis | 无新增 |

---

## 7. `docker-compose.prod.yml` 设计

### 7.1 通用要求

- 使用项目根 `.env.production`
- 除 `nginx` 外全部移除 `ports`
- 统一 `restart: always`
- 统一 `logging.driver=json-file`
- 统一 `logging.options.max-size=50m`
- 统一 `logging.options.max-file=5`

### 7.2 基础设施服务

#### postgres

- 密码来自 `${POSTGRES_PASSWORD}`
- 挂载独立数据目录
- 保留 healthcheck
- 不对外暴露端口

#### redis

- `command: redis-server --appendonly yes --requirepass ${REDIS_PASSWORD}`
- healthcheck 改为带认证 `redis-cli -a ... ping`
- 所有服务 `REDIS_URL` 改为 `redis://:${REDIS_PASSWORD}@redis:6379`

#### qdrant

- 不对外暴露端口
- 增加 `curl -f http://127.0.0.1:6333/healthz` healthcheck

### 7.3 应用服务

#### app-init

- 使用 backend 镜像
- `restart: "no"`
- 由 `deploy.sh` 显式执行
- 成功后 backend/worker 才允许启动

#### backend

- 不执行写库初始化
- `command` 使用 `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${BACKEND_WEB_CONCURRENCY:-2}`
- healthcheck 继续检查 `/health`
- 必须挂载：
  - `./storage:/data/storage`
  - `/var/run/docker.sock:/var/run/docker.sock:ro`

#### worker / kb-worker / sandbox-build-worker

- 统一使用 `.env.production`
- 统一变量化 `PG_DSN`、`REDIS_URL`、`QDRANT_URL`

#### scheduler / scheduled-worker

- 默认不启动
- 仅在 `FEATURE_SCHEDULER=true` 时启动

#### frontend

- 不对外暴露端口
- runtime env 保留 `API_INTERNAL_URL=http://backend:8000/api/v1`
- 构建参数 `NEXT_PUBLIC_API_BASE_URL=/api/v1`

#### hmac-proxy / nanobot

- 仅在 `FEATURE_MCP=true` 时启动
- hmac-proxy 不对外暴露端口
- nanobot 继续挂载 `infra/nanobot/config:/app/config:ro`

### 7.4 nginx

- 唯一 published ports：`80:80`、`443:443`
- upstream：
  - `/` -> `frontend:3000`
  - `/api/` -> `backend:8000`
  - `/health` -> `backend:8000/health`
- SSE 路径必须关闭 proxy buffering
- 上传接口单独设置更高 `client_max_body_size`

---

## 8. `deploy.sh` 行为定义

### 8.1 支持的命令

- `./scripts/deploy.sh deploy`
- `./scripts/deploy.sh update`
- `./scripts/deploy.sh rollback`
- `./scripts/deploy.sh status`

### 8.2 deploy 流程

1. 预检
   - Docker / Compose 版本
   - 外网构建依赖可达性
   - 磁盘空间 `>= 50GB`
   - `.env.production` 存在
   - 必填 env 非空
2. 安全检查
   - `APP_ENV=production`
   - `AUTH_DEBUG_MODE=false`
   - `LLM_MOCK_MODE=false`
   - `POSTGRES_PASSWORD` 不是默认值
   - `backend/.env`、仓库根 `.env` 不参与容器配置
3. 版本化构建
   - 读取当前 `git SHA`
   - 构建并打 tag：`medai-backend:${SHA}`、`medai-frontend:${SHA}` 等
4. 数据目录创建
5. 启动基础设施
   - `postgres redis qdrant`
   - 等待 `healthy`
6. 执行 `app-init`
   - 成功才继续
7. 启动应用服务
   - backend / worker / kb-worker / sandbox-build-worker / frontend
   - feature 开启时再启动 scheduler / MCP 相关服务
8. 证书准备
   - 有公网域名：HTTP 挑战 + certbot
   - 无公网：自签名，仅内部环境允许
9. 启动 nginx
10. 执行 smoke test
11. 写入 `.deploy/last_successful_release.json`

### 8.3 update 流程

1. 生成更新前备份
2. 记录当前成功版本为 `previous_release`
3. 构建新版本镜像并打新 `SHA` tag
4. 停应用层服务
   - backend / frontend / workers / optional services
5. 如需 schema/init，执行 `app-init`
6. 启动新版本应用层服务
7. 启动 / reload nginx
8. 执行 smoke test
9. 成功后写入新 `last_successful_release`
10. 失败则进入 rollback 流程

### 8.4 rollback 流程

1. 停应用层服务
2. 恢复最近一次更新前备份
3. 切回 `previous_release` 对应 git SHA / 本地镜像 tag
4. 重新启动基础设施与应用
5. 执行 smoke test
6. 将回滚结果写入 `.deploy/rollback-<timestamp>.json`

### 8.5 status 输出

- 当前发布版本
- 上一个成功版本
- 容器运行状态
- health 状态
- 最近备份时间
- feature 开启状态

---

## 9. `backup.sh` / `restore.sh` 设计

### 9.1 备份原则

- 更新前必须自动备份
- 备份结果必须可被 `restore.sh` 消费
- 备份目录外的异地复制不在脚本内做，但文档必须要求运维执行

### 9.2 备份内容

```
backups/YYYY-MM-DD_HHMMSS/
  ├── postgres.sql.gz
  ├── qdrant-snapshots/
  ├── redis.rdb
  ├── storage.tar.gz
  ├── release.json
  └── manifest.json
```

### 9.3 备份前置动作

- 停止应用层写入：
  - backend
  - worker
  - kb-worker
  - scheduled-worker
  - scheduler
- 保持基础设施在线
- 备份完成后再恢复服务

这是为了避免“数据库、Qdrant、storage 各自导出成功，但相互不一致”。

### 9.4 restore 流程

1. 停所有应用服务
2. 停基础设施服务
3. 清理目标数据目录
4. 恢复 PostgreSQL
5. 恢复 Qdrant
6. 恢复 Redis
7. 恢复 `storage/`
8. 按 `release.json` 切回对应版本
9. 重新执行 `app-init`
10. 启动全部服务
11. 执行 smoke test

### 9.5 恢复后校验

- admin 可登录
- review 可创建
- chat 可连通
- SSE 正常
- 若 `FEATURE_MCP=true`，MCP 真链路通过

---

## 10. nginx / TLS / 安全要求

### 10.1 nginx 必须项

- `proxy_buffering off`
- `proxy_cache off`
- `proxy_http_version 1.1`
- `proxy_set_header Connection ""`
- `proxy_read_timeout 300s`
- 正确透传：
  - `Host`
  - `X-Forwarded-For`
  - `X-Forwarded-Proto`

### 10.2 安全头

- `X-Frame-Options: DENY`
- `X-Content-Type-Options: nosniff`
- `Referrer-Policy: strict-origin-when-cross-origin`
- `Content-Security-Policy`
  - 至少先覆盖 `default-src 'self'`
  - 若前端确实需要额外域名，再按实际资源放开

### 10.3 限流与上传

- `/api/`：基础限流
- `/api/v1/files`：上传限流
- `/api/v1/library/files/upload`：上传限流
- `/api/v1/kb/documents`：上传限流
- 上传路径单独设置 `client_max_body_size`

### 10.4 TLS

- 公网域名：Let's Encrypt
- 证书续期：宿主机 cron 或 systemd timer
- 续期成功后必须自动 `nginx -s reload`
- 续期失败必须有告警或至少写入显式错误日志

---

## 11. 最小可观测性要求

### 11.1 日志

- 所有容器 `json-file` 轮转
- `deploy.sh status` 必须能打印最近失败容器和最近 100 行日志入口

### 11.2 指标与巡检

上线当天至少要有以下巡检项：

- 容器重启次数
- 磁盘使用率
- 内存使用率
- Redis 连通性
- PostgreSQL 连通性
- Qdrant 连通性
- backend `/health`
- frontend 可达性

### 11.3 业务验收指标

- review 创建成功
- 至少一条 review SSE 正常结束
- 至少一条 chat SSE 正常结束
- 若启用 MCP，至少一次 `tools/call` 成功返回

---

## 12. 验收标准

### 12.1 配置验收

- `docker compose ... config` 无报错
- 只有 nginx 有 published ports
- backend 镜像中不包含 `backend/.env`
- backend 容器启动时不读取本地 `.env`

### 12.2 部署验收

- 全新 Ubuntu 22.04+ 主机上可完成 `deploy`
- `app-init` 成功且可重复执行
- 所有核心服务 `healthy`

### 12.3 功能验收

- admin 可登录
- review 流程成功
- chat 流程成功
- skill run 成功
- 文件上传成功
- SSE 不被 nginx 缓冲截断

### 12.4 运维验收

- `backup.sh` 产物完整
- `restore.sh` 可在新目录恢复
- `update` 失败后可走完整 rollback
- `status` 输出版本、备份、服务健康、feature 状态

### 12.5 安全验收

- 外部端口扫描仅 80/443
- `AUTH_DEBUG_MODE=true` 时脚本拒绝部署
- `LLM_MOCK_MODE=true` 时脚本拒绝部署
- 默认密码 / 空 JWT secret 时脚本拒绝部署

---

## 13. 实施顺序

### P0：先把方案从“不安全”改成“能上线”

1. 修配置隔离
   - `backend/.dockerignore`
   - `backend/app/core/config.py`
2. 拆初始化副作用
   - `backend/app/main.py`
   - `bootstrap` / init job
3. 修前端 API 基地址策略
   - `frontend/src/lib/api.ts`
   - `frontend/Dockerfile`
4. 写 `.env.production.template`
5. 写 `docker-compose.prod.yml`

### P1：把部署闭环做完整

6. 写 nginx 配置
7. 写 `deploy.sh`
8. 写 `backup.sh` / `restore.sh`
9. 改 `smoke-test.sh`

### P2：把交付收口

10. 写 `docs/DEPLOYMENT.md`
11. 做一次全新主机演练
12. 做一次 update + rollback 演练

---

## 14. 明确假设

- 目标环境为单台 Linux 主机，Docker Engine 与 Compose V2 已安装
- 允许部署时存在短暂维护窗口
- 允许使用目标机本地 Docker 镜像作为版本产物
- 当前阶段不引入 K8s、外部 secret manager、集中日志系统
- 若后续要求零停机升级，本方案需要重新设计为双实例或蓝绿发布，不应在本方案上继续打补丁

