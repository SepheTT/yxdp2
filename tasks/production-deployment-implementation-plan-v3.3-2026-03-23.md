# MedAI OS 生产部署实施计划（v3.3，2026-03-23）

> 基线方案：`tasks/production-deployment-plan-v3.3.md`
>
> 目标：把 v3.3 方案落成仓库中的真实部署资产，交付一套可在单台 Linux 服务器上执行的生产部署、更新、回滚、备份、恢复方案。

---

## 1. 目标与完成定义

### 1.1 实施目标

- 新增一套**独立于开发环境**的生产部署文件
- 不修改当前开发用 `docker-compose.yml`
- 不改变当前 `npm run dev` / `uvicorn --reload` 的本地开发流程
- 首发继续使用 **Docker sandbox**
- 上线前完成 `skill-runtime:latest` 预构建
- 交付可执行的：
  - 生产 compose
  - nginx 配置
  - 部署脚本
  - 备份脚本
  - 恢复脚本
  - 部署文档

### 1.2 完成定义（Definition of Done）

满足以下条件才算实施完成：

- 仓库中存在以下产物：
  - `.env.production.template`
  - `docker-compose.prod.yml`
  - `infra/nginx/nginx.conf`
  - `infra/nginx/conf.d/default.conf`
  - `scripts/deploy.sh`
  - `scripts/backup.sh`
  - `scripts/restore.sh`
  - `docs/DEPLOYMENT.md`
- 现有文件仅修改：
  - `.gitignore`
  - `backend/.dockerignore`
  - `frontend/Dockerfile`
- 生产部署命令只依赖：
  - `docker compose -f docker-compose.prod.yml --env-file .env.production ...`
- 不再依赖开发 `docker-compose.yml` 的 `env_file: ./backend/.env`
- 文档和脚本中的 PostgreSQL 备份/恢复格式完全一致
- 首发部署前能够确保：
  - `skill-runtime:latest` 已存在，或可被 `deploy.sh` 自动构建
- 具备最小自动验收能力：
  - `/health`
  - `/api/v1/features`
  - `admin` 登录
  - 前端首页可达

---

## 2. 交付范围

### 2.1 本次会新增/修改的文件

#### 修改

- `.gitignore`
- `backend/.dockerignore`
- `frontend/Dockerfile`

#### 新增

- `.env.production.template`
- `docker-compose.prod.yml`
- `infra/nginx/nginx.conf`
- `infra/nginx/conf.d/default.conf`
- `scripts/deploy.sh`
- `scripts/backup.sh`
- `scripts/restore.sh`
- `docs/DEPLOYMENT.md`

### 2.2 本次明确不做

- 不改 `backend/app/core/config.py`
- 不改 `backend/app/main.py`
- 不改 `backend/app/services/bootstrap.py`
- 不改 `frontend/src/lib/api.ts`
- 不改 `scripts/smoke-test.sh`
- 不新增 `backend/Dockerfile.nsjail`
- 不引入宿主机 `/opt/skill-runtime` 部署链
- 不引入 `nsjail` canary / rootfs 切换流程
- 不引入 TLS 自动签发
- 不引入监控告警系统
- 不引入蓝绿部署/双机高可用

---

## 3. 实施顺序

### Phase 0：实施前确认

目标：锁死实现边界，避免施工中继续改方案。

执行内容：

- 以 `tasks/production-deployment-plan-v3.3.md` 作为唯一设计基线
- 生产部署方式固定为“独立 prod compose，不与开发 compose 合并”
- 首发 `SANDBOX_BACKEND` 固定为 `docker`
- `skill-runtime:latest` 作为首发 Docker sandbox 运行时
- PostgreSQL 备份/恢复固定为：
  - 备份：`pg_dump | gzip`
  - 恢复：`gunzip | psql`

完成标志：

- 不再把 `nsjail` 写进首发实施主链
- 不再把 `pg_restore` 写进任何脚本或文档

### Phase 1：先打通构建与配置隔离

目标：确保生产镜像和开发配置分离，并让前端镜像支持生产 API 地址。

执行内容：

1. 修改根 `.gitignore`
   - 在现有 `.env.*` 忽略规则后，显式增加：
     - `!.env.production.template`
   - 目标是让生产模板文件可提交到 git

2. 修改 `backend/.dockerignore`
   - 增加：
     - `.env`
     - `.env.*`
   - 保留现有排除项不动

3. 修改 `frontend/Dockerfile`
   - 在 build stage 的 `COPY . .` 之后、`RUN npm run build` 之前增加：
     - `ARG NEXT_PUBLIC_API_BASE_URL=/api/v1`
     - `ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL`
   - 保持不传参时的默认行为不变
   - 不修改 `RUN npm run build`
   - 保持 `package.json` 中现有 `NEXT_DIST_DIR=.next-build` 构建链路不变
   - 不修改运行阶段 `npm start`

4. 新增 `.env.production.template`
   - 仅写生产需要的变量
   - 所有密钥默认留空
   - 所有 feature flag 给明确默认值
   - 固定 `SANDBOX_BACKEND=docker`
   - 不在模板中拼接 `PG_DSN` / `REDIS_URL`
   - 首发不把 `CORS_ALLOW_ORIGINS` 设为必填项；当前客户端请求走同源 `/api/v1`

完成标志：

- `.env.production.template` 不再被根 `.gitignore` 误忽略，可被提交到 git
- backend Docker build 不再把 `backend/.env` 带入镜像
- frontend Docker build 可接受 `/api/v1` 作为构建参数

### Phase 2：实现独立生产 compose

目标：形成一份不依赖开发 compose 的生产启动文件。

执行内容：

1. 新增 `docker-compose.prod.yml`
   - 独立定义全部生产服务
   - 不 `extends`、不 overlay、不错用开发 compose

2. `docker-compose.prod.yml` 中固定包含的服务：
   - `postgres`
   - `redis`
   - `qdrant`
   - `backend`
   - `frontend`
   - `worker`
   - `kb-worker`
   - `nginx`

3. 按 feature 启用的服务：
   - `scheduler`
   - `scheduled-worker`
   - `hmac-proxy`
   - `nanobot`
   - `sandbox-build-worker`（仅当显式需要在线 sandbox 包管理时）

4. compose 设计要求
   - 不使用 `./backend/.env`
   - 通过 `environment:` 显式注入核心变量
   - 除 `nginx` 外全部不暴露 `ports`
   - 为 `postgres`、`redis`、`qdrant`、`backend` 配 healthcheck
   - 为 `frontend`、workers 使用 `running` 语义，不强加伪 healthcheck
   - `redis` 使用密码启动时，healthcheck 必须带认证
   - 若 `redis` healthcheck 在 compose `CMD-SHELL` 中引用容器环境变量，使用 `$$REDIS_PASSWORD`
   - 镜像构建区分保持与当前仓库一致：
     - `backend`、`scheduled-worker`、`sandbox-build-worker` 使用 `backend/Dockerfile`
     - `worker`、`kb-worker`、`scheduler` 使用 `backend/Dockerfile.worker`
   - 不能把 `worker` / `kb-worker` / `scheduler` 统一切回 `backend/Dockerfile`
     - 原因：`backend/Dockerfile.worker` 含 Java 11 与 ODL PDF 依赖

5. 关键变量拼接位置
   - `PG_DSN` 在 compose `environment:` 中拼接
   - `REDIS_URL` 在 compose `environment:` 中拼接
   - `API_INTERNAL_URL` 在 compose `environment:` 中写死为 `http://backend:8000/api/v1`
   - `NEXT_PUBLIC_API_BASE_URL` 通过 build arg 传 `/api/v1`
   - `SANDBOX_BACKEND=docker`
   - compose 中只引用 `${SANDBOX_HOST_STORAGE_ROOT}`
   - `SANDBOX_HOST_STORAGE_ROOT` 由 `deploy.sh` 在启动前补齐并 export

6. 数据挂载
   - `postgres` -> `./infra/postgres:/var/lib/postgresql/data`
   - `redis` -> `./infra/redis:/data`
   - `qdrant` -> `./infra/qdrant:/qdrant/storage`
   - app/worker -> `./storage:/data/storage`
   - Docker sandbox 相关保留 `/var/run/docker.sock:/var/run/docker.sock:ro`

完成标志：

- `docker compose -f docker-compose.prod.yml --env-file .env.production config` 可解析
- 生成配置中不出现开发 `backend/.env` 注入痕迹

### Phase 3：实现 nginx 生产反代

目标：把前后端统一收口到 nginx，保证 SSE 和上传可用。

执行内容：

1. 新增 `infra/nginx/nginx.conf`
   - 全局 `worker_processes auto`
   - `events { worker_connections ... }`
   - `http` 段内加载 `conf.d/*.conf`
   - 开启基础日志

2. 新增 `infra/nginx/conf.d/default.conf`
   - upstream `frontend_upstream`
   - upstream `backend_upstream`
   - `/` -> frontend
   - `/api/` -> backend
   - `/health` -> backend `/health`

3. SSE 配置
   - `proxy_buffering off`
   - `proxy_cache off`
   - `proxy_http_version 1.1`
   - `proxy_set_header Connection ""`
   - `proxy_read_timeout 300s`

4. 上传配置
   - `client_max_body_size 100m`

5. TLS 策略
   - 默认只开 80
   - 如果证书目录存在再开 443
   - 不在本次实现 certbot

完成标志：

- review/chat SSE 不被 nginx 截断
- 上传大文件时不因默认 body 限制失败

### Phase 4：实现部署脚本

目标：交付一个可直接给部署同事使用的主入口脚本。

执行内容：

1. 新增 `scripts/deploy.sh`
   - 支持：
     - `deploy`
     - `update`
     - `rollback`
     - `status`

2. `deploy` 子命令实现
   - 检查：
     - Linux 宿主机
     - Docker
     - Compose V2
     - git
     - Python 3.9+
     - 磁盘可用空间 >= 50GB（维持该门槛，不降到 20GB）
     - `.env.production` 存在
     - 必填变量非空
     - `AUTH_DEBUG_MODE=false`
     - `LLM_MOCK_MODE=false`
     - `SANDBOX_BACKEND=docker`
   - 加载运行时配置：
     - 在当前 shell 读取 `.env.production`
     - 推荐实现：`set -a; source .env.production; set +a`
   - 创建目录：
     - `storage/uploads`
     - `storage/parsed`
     - `storage/reports`
     - `storage/sandbox_staged`
     - `infra/postgres`
     - `infra/redis`
     - `infra/qdrant`
     - `.deploy`
   - 自动补全：
     - 若未设置，则在当前 shell 执行 `export SANDBOX_HOST_STORAGE_ROOT="$PWD/storage"`
   - 构建镜像：
     - 若 `skill-runtime:latest` 缺失，则调用 `scripts/build-skill-runtime.sh`
     - 默认不在每次 `update` 都重建 `skill-runtime`
     - `docker compose -f docker-compose.prod.yml --env-file .env.production build`
     - 为关键镜像按 git SHA 打 tag
   - 启动顺序：
     - `postgres redis qdrant`
     - 等待 healthy
     - `backend`
     - 等待 `/health`
     - `frontend worker kb-worker`
     - 按 feature 启 `scheduler` / `scheduled-worker`
     - 按 feature 启 `hmac-proxy` / `nanobot`
     - 仅在显式要求时启 `sandbox-build-worker`
     - `nginx`
   - 自动 gate：
     - `GET /health`
     - `GET /api/v1/features`
     - `POST /api/v1/auth/login`
       - 用户名取 `INITIAL_ADMIN_USERNAME`，未设置时默认 `admin`
       - 密码取 `INITIAL_ADMIN_PASSWORD`
     - 前端首页返回 200
     - `docker image inspect skill-runtime:latest` 成功
   - 写入：
     - `.deploy/last_successful_release.json`

3. `update` 子命令实现
   - 调 `backup.sh`
   - 备份当前 release 信息到 `previous_release`
   - `git pull`
   - 重新 build
   - 停应用层
   - 启动新版本
   - reload nginx
   - 执行自动 gate
   - 成功覆盖 `last_successful_release`
   - 失败退出并提示 `rollback`

4. `rollback` 子命令实现
   - 读取 `previous_release`
   - 停应用层
   - 调 `restore.sh`
   - 优先使用本地上一版本镜像 tag
   - 缺失时 fallback 到 `git checkout <sha> + build`
   - 启动服务
   - 执行自动 gate

5. `status` 子命令实现
   - 输出：
     - 当前版本
     - 上一版本
     - 最近备份
     - feature 状态
     - sandbox backend 目标值
     - 容器状态
     - `healthy/unhealthy/running/exited`

完成标志：

- 部署同事只需 `cp .env.production.template .env.production && ./scripts/deploy.sh deploy`
- 不需要自己手写 `docker compose` 命令

### Phase 5：实现备份脚本

目标：提供一次停写、全量、可恢复的备份。

执行内容：

1. 新增 `scripts/backup.sh`
2. 支持参数：
   - 无参全量
   - `--db-only`
   - `--retention N`
3. 备份流程固定为：
   - 停止应用层写入
   - `pg_dump -U postgres pharmacy_review | gzip > postgres.sql.gz`
   - Qdrant snapshot
   - `redis-cli -a "$REDIS_PASSWORD" BGSAVE`
   - 复制 `dump.rdb`
   - 打包 `storage/`
   - 写 `manifest.json`
   - 恢复应用层
   - 清理过期备份

4. 备份目录格式固定为：

```text
backups/YYYY-MM-DD_HHMMSS/
  postgres.sql.gz
  qdrant-snapshots/
  redis.rdb
  storage.tar.gz
  manifest.json
```

完成标志：

- 一次备份可直接被 `restore.sh` 消费
- 脚本结束后应用层自动恢复

### Phase 6：实现恢复脚本

目标：让 `rollback` 和人工恢复都有明确可执行路径。

执行内容：

1. 新增 `scripts/restore.sh`
2. 支持参数：
   - 目录路径
   - `--latest`
3. 恢复流程固定为：
   - 停所有服务
   - 必要时 drop/recreate `pharmacy_review`
   - `gunzip -c postgres.sql.gz | psql -U postgres -d pharmacy_review`
   - 恢复 Qdrant snapshots
   - 恢复 Redis `dump.rdb`
   - 恢复 `storage/`
   - 依据 `manifest.json` 切版本
   - 启动全部服务
   - 执行自动 gate

完成标志：

- 恢复命令和备份产物严格匹配
- 不再出现 `pg_restore` 之类不兼容命令

### Phase 7：实现部署文档

目标：让非研发同事可独立完成部署和运维。

执行内容：

1. 新增 `docs/DEPLOYMENT.md`
2. 必须包含：
   - 环境要求
   - 三步部署
   - `.env.production` 填写说明
   - feature 开关说明
   - `skill-runtime` 预构建说明
   - 常用运维命令
   - update / rollback / backup / restore
   - 常见故障排查

3. 文档视角要求
   - 面向部署同事
   - 不要求阅读 `tasks/production-deployment-plan*.md`
   - 命令全部可复制执行
   - 明确说明：首发使用 Docker sandbox，不要求处理 `nsjail`

完成标志：

- 部署同事只看 `docs/DEPLOYMENT.md` 就能完成部署

### Phase 8：验证与交付

目标：确认这套部署资产真的可交接。

执行内容：

1. 配置验证
   - `docker compose -f docker-compose.prod.yml --env-file .env.production config`
2. 构建验证
   - backend 镜像中不包含 `backend/.env`
   - frontend build arg 生效
   - `skill-runtime:latest` 可用
3. 流程验证
   - `deploy`
   - `status`
   - `backup`
   - `restore`
   - `update`
   - `rollback`
4. 功能验证
   - admin 登录
   - review
   - chat SSE
   - 文件上传
   - skill sandbox
   - 若启用 MCP，再验证 MCP 真链路

完成标志：

- 实施完成后可交付给部署同事的材料齐备

### Phase 9：上线后指标观察

目标：为后续是否切 `nsjail` 提供真实依据。

执行内容：

1. 上线后观察：
   - deep_agent 总耗时
   - `sandbox_start_ms`
   - LLM API 响应时长
   - chat SSE 首包延迟
   - 大文件处理耗时
2. 形成简单观察结论：
   - Docker sandbox 是否已“够快”
   - `sandbox_start_ms` 是否显著拖累用户体感
3. 若确实存在明显瓶颈，再单独立项：
   - `nsjail` 迁移项目

完成标志：

- `nsjail` 切换不再靠主观判断，而有真实运行数据支撑

---

## 4. 文件级实施规格

### 4.1 `.gitignore`

必须新增：

```text
!.env.production.template
```

要求：

- 不改变现有 `.env.*` 忽略规则
- 只为生产模板增加白名单例外

### 4.2 `backend/.dockerignore`

必须新增：

```text
.env
.env.*
```

不删除现有条目。

### 4.3 `frontend/Dockerfile`

在 build stage 中增加：

```dockerfile
ARG NEXT_PUBLIC_API_BASE_URL=/api/v1
ENV NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL
```

要求：

- `ARG/ENV` 必须放在 `COPY . .` 之后、`RUN npm run build` 之前
- 默认不传 build arg 时仍可正常 build
- 保持 `RUN npm run build` 不变，继续复用 `NEXT_DIST_DIR=.next-build`
- 不改 runner 阶段启动方式

### 4.4 `.env.production.template`

要求：

- 所有密钥默认空
- 所有 feature flag 明确 true/false 默认值
- 不放真实示例密钥
- 明确 `SANDBOX_BACKEND=docker`
- 不依赖开发 `.env`
- 配合根 `.gitignore` 中的 `!.env.production.template` 例外规则，确保模板可提交到 git
- 首发不把 `CORS_ALLOW_ORIGINS` 设为必填项；当前浏览器请求走同源 `/api/v1`

### 4.5 `docker-compose.prod.yml`

要求：

- 独立完整文件
- 不复用开发 compose
- 不出现 `env_file: ./backend/.env`
- feature 服务由 `deploy.sh` 控制是否启动，不用 compose profiles
- `sandbox-build-worker` 默认为“可选服务”，不是首发必启服务
- `backend`、`scheduled-worker`、`sandbox-build-worker` 使用 `backend/Dockerfile`
- `worker`、`kb-worker`、`scheduler` 使用 `backend/Dockerfile.worker`
- compose 中不得写 `SANDBOX_HOST_STORAGE_ROOT=$(pwd)/storage`
- compose 中只引用 `${SANDBOX_HOST_STORAGE_ROOT}`，实际默认值由 `deploy.sh` export

### 4.6 `scripts/*.sh`

共同要求：

- `#!/usr/bin/env bash`
- `set -euo pipefail`
- 输出清晰、可读
- 失败时非 0 退出
- 所有 compose 命令显式带：

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production ...
```

### 4.6 `docs/DEPLOYMENT.md`

要求：

- 与脚本行为一致
- 不出现已被否决的 overlay 方案
- 不出现 `pg_restore`
- 不把 `nsjail` 写成首发必需项

---

## 5. 验收矩阵

### 5.1 自动验收

- `/health` 200
- `/api/v1/features` 200
- `/api/v1/auth/login` 成功
- 前端首页 200
- `skill-runtime:latest` 存在

### 5.2 人工验收

- review 成功
- chat SSE 成功
- 上传成功
- sandbox skill 成功
- scheduler 启用时可触发
- MCP 启用时真链路成功

### 5.3 失败判定

以下任一情况视为实施未完成：

- prod compose 仍依赖开发 compose
- backend 镜像仍打入 `backend/.env`
- 恢复链路仍存在备份/恢复格式不匹配
- `skill-runtime:latest` 仍需要等首个用户请求时才临时处理
- 部署同事仍需要阅读方案稿才能部署
- `deploy.sh` 不能在一台干净 Linux 主机上完成首发部署

---

## 6. 交付给部署同事的最终材料

实施完成后，对外交付应固定为：

1. 一份明确版本的代码
   - git tag / commit SHA
2. 一份部署文档
   - `docs/DEPLOYMENT.md`
3. 一份配置模板
   - `.env.production.template`
4. 一份单独传递的密钥/环境信息
   - LLM
   - Embedding
   - 域名/IP
   - feature 开关
   - 若启用 MCP，再给 IM 平台配置

部署同事不需要阅读：

- `tasks/production-deployment-plan.md`
- `tasks/production-deployment-plan-v2.md`
- `tasks/production-deployment-plan-v3.md`
- `tasks/production-deployment-plan-v3.1.md`
- `tasks/production-deployment-plan-v3.2.md`
- `tasks/production-deployment-plan-v3.3.md`

---

## 7. 实施风险与控制

### 风险 1：生产 compose 仍残留开发配置

控制：

- 独立 prod compose
- 不引用开发 compose
- build 后检查镜像内是否含 `.env`

### 风险 2：恢复脚本不可用

控制：

- 备份/恢复格式先统一
- 在文档和脚本中只保留一种 PostgreSQL 恢复方法

### 风险 3：部署脚本“看似成功，业务不可用”

控制：

- 自动 gate 至少覆盖登录
- 人工验收明确覆盖 review/chat/upload/sandbox

### 风险 4：首个 deep_agent 请求体感很差

控制：

- `skill-runtime` 首发前预构建
- 不允许把运行时构建推迟到用户请求路径

### 风险 5：过早为 `nsjail` 增加不必要复杂度

控制：

- 首发不把 `nsjail` 纳入实施主链
- 上线后用真实指标再决定是否立项切换

---

## 8. 里程碑

### M1：构建与配置隔离完成

- `.dockerignore`
- `.gitignore`
- `frontend/Dockerfile`
- `.env.production.template`

### M2：prod compose 与 nginx 完成

- `docker-compose.prod.yml`
- nginx 配置

### M3：deploy/status 完成

- `deploy.sh`

### M4：backup/restore/rollback 完成

- `backup.sh`
- `restore.sh`

### M5：文档与演练完成

- `docs/DEPLOYMENT.md`
- 首发演练
- update/rollback 演练

### M6：上线后观察完成

- 真实指标收集
- 是否进入 `nsjail` 二阶段的判断
