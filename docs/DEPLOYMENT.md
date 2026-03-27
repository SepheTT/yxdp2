# 生产部署说明

本文面向部署同事，目标是在单台 Linux 服务器上完成 MedAI OS 首发生产部署。

首发固定方案：

- 使用 `docker compose -f docker-compose.prod.yml --env-file .env.production ...`
- 使用 Docker sandbox
- 不要求处理 `nsjail`
- 允许维护窗口，不承诺零停机

## 环境要求

- Linux 服务器
- Docker Engine + Docker Compose V2
- `git`
- `python3` 3.9+
- `curl`
- 至少 50GB 可用磁盘
- 可访问外部 LLM / Embedding API

## 交付文件

- 配置模板：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-deploy/.env.production.template`
- 生产编排：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-deploy/docker-compose.prod.yml`
- 部署脚本：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-deploy/scripts/deploy.sh`
- 备份脚本：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-deploy/scripts/backup.sh`
- 恢复脚本：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-deploy/scripts/restore.sh`
- nginx 配置：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-deploy/infra/nginx/nginx.conf`

## 三步部署

1. 拉代码并填写生产配置

```bash
git clone <repo-url>
cd yxdp2-deploy
cp .env.production.template .env.production
```

2. 编辑 `.env.production`

必须填写的最少项目：

- `DOMAIN_NAME`
- `JWT_SECRET`
- `INITIAL_ADMIN_PASSWORD`
- `POSTGRES_PASSWORD`
- `REDIS_PASSWORD`
- `LLM_API_BASE`
- `LLM_API_KEY`
- `LLM_MODEL_NAME`
- `EMBEDDING_API_BASE`
- `EMBEDDING_API_KEY`
- `EMBEDDING_MODEL_NAME`
- `EMBEDDING_DIM`

必须保持固定值：

- `AUTH_DEBUG_MODE=false`
- `LLM_MOCK_MODE=false`
- `SANDBOX_BACKEND=docker`
- `SANDBOX_IMAGE=skill-runtime:latest`
- `NEXT_PUBLIC_API_BASE_URL=/api/v1`
- `API_INTERNAL_URL=http://backend:8000/api/v1`

离线部署额外建议：

- `OFFLINE_DEPLOY_MODE=true`
- `IMAGE_PULL_POLICY=never`
- `IMAGE_TAG` 要和导入到离线机的业务镜像 tag 一致

3. 执行首发部署

```bash
./scripts/deploy.sh deploy
```

离线 Linux 首发时：

- 先在有网机器构建并导出所有必需镜像
- 导入到离线机后，把 `.env.production` 额外设置成：
  - `OFFLINE_DEPLOY_MODE=true`
  - `IMAGE_PULL_POLICY=never`
  - `IMAGE_TAG` 与导入镜像 tag 保持一致，默认 `latest`
- 然后仍然执行 `./scripts/deploy.sh deploy`

离线模式下脚本会：

- 跳过业务镜像构建
- 启动前检查本地镜像是否齐全
- 自动使用一个去掉 `build` 段的临时 compose 文件，避免离线机误触发重新构建

脚本会自动完成：

- 环境检查
- 目录初始化
- `skill-runtime:latest` 检查；缺失时自动构建
- 生产镜像构建
- 启动 `postgres -> redis -> qdrant -> backend -> frontend/worker -> nginx`
- 自动验收：
  - `GET /health`
  - `GET /api/v1/features`
  - `POST /api/v1/auth/login`
  - 前端首页
  - `skill-runtime:latest`

如果是空库首启，后端启动时还会自动补齐：

- 默认管理员账号（用户名来自 `INITIAL_ADMIN_USERNAME`）
- 4 个默认 skills：`stroke-med-v1`、`pneumonia-med-v1`、`ppi-med-v1`、`abx-med-v1`

注意：如果你希望线上直接带上“已有数据库里的预置账号、历史账号、自定义 skills、KB 文档”等完整业务数据，仍然需要使用备份恢复，而不是指望空库启动自动生成。

## 推荐的部署前检查

在正式部署前，建议先做一次 compose 解析检查：

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production config
```

## `.env.production` 填写说明

### 核心配置

- `DOMAIN_NAME`：域名或服务器 IP，仅用于运维标识和文档记录
- `JWT_SECRET`：生产必须显式填写，不能留空
- `INITIAL_ADMIN_USERNAME`：默认 `admin`
- `INITIAL_ADMIN_PASSWORD`：首发 bootstrap 和登录 gate 都会使用

注意：

- 登录自动验收使用 `.env.production` 里的管理员账号密码
- 如果线上管理员密码已经被人工改过，请同步更新 `.env.production`，否则 `update` / `restore` 的登录 gate 会失败

### Feature 开关

常用开关：

- `FEATURE_CHAT`
- `FEATURE_SKILL_STUDIO`
- `FEATURE_MCP`
- `FEATURE_SCHEDULER`
- `FEATURE_SKILL_MARKET`

默认推荐：

- `FEATURE_CHAT=false`
- `FEATURE_SKILL_STUDIO=false`
- `FEATURE_MCP=false`
- `FEATURE_SCHEDULER=false`
- `FEATURE_SKILL_MARKET=false`
- `FEATURE_CHAT_ARTIFACTS=true`
- `CHAT_ORCHESTRATION_V2=true`
- `DEEP_AGENT_PLANNING=true`
- `DEEP_AGENT_CONTEXT_COMPRESSION=true`

### 条件必填

- 当 `FEATURE_SKILL_STUDIO=true` 或 `FEATURE_MCP=true` 时，必须填写 `MCP_HMAC_SECRET`
- 当 `FEATURE_MCP=true` 且使用 Telegram 时，必须填写 `TELEGRAM_BOT_TOKEN`

### sandbox 相关

首发固定：

- `SANDBOX_BACKEND=docker`
- `SANDBOX_IMAGE=skill-runtime:latest`

可选项：

- `ENABLE_SANDBOX_BUILD_WORKER=false`
  只有在你明确需要“在线重建 sandbox 运行时”时才改为 `true`
- `SANDBOX_RUNTIME=`
  如果宿主机有 gVisor 等 runtime，可后续单独评估

## `skill-runtime` 预构建

首发不允许把 sandbox 运行时构建放到首个用户请求路径里。

手工预构建命令：

```bash
./scripts/build-skill-runtime.sh
```

如果你直接执行：

```bash
./scripts/deploy.sh deploy
```

脚本也会在镜像缺失时自动构建 `skill-runtime:latest`。

## 常用运维命令

查看当前状态：

```bash
./scripts/deploy.sh status
```

执行部署后自动验收：

```bash
./scripts/post-deploy-check.sh
```

执行全量备份：

```bash
./scripts/backup.sh
```

只备份数据库：

```bash
./scripts/backup.sh --db-only
```

保留最近 14 份备份：

```bash
./scripts/backup.sh --retention 14
```

使用指定目录恢复：

```bash
./scripts/restore.sh backups/2026-03-23_210000
```

恢复最近一次备份：

```bash
./scripts/restore.sh --latest
```

更新到最新代码：

```bash
./scripts/deploy.sh update
```

回滚到上一成功版本：

```bash
./scripts/deploy.sh rollback
```

## update / rollback / backup / restore 行为说明

### `update`

`./scripts/deploy.sh update` 会执行：

- 先调用 `backup.sh`
- 记录上一成功版本到 `.deploy/previous_release.json`
- `git pull --ff-only`
- 重新构建镜像
- 停应用层
- 启动新版本
- reload nginx
- 再跑一次自动验收

如果失败，脚本会非 0 退出，并提示执行 `rollback`。

### `rollback`

`./scripts/deploy.sh rollback` 会：

- 读取 `.deploy/previous_release.json`
- 优先使用本地已有的上一版本镜像 tag
- 本地 tag 缺失时，按上一版本 `git_sha` 重新 checkout 并重建
- 调用 `restore.sh` 恢复上一备份

### `backup`

备份目录结构固定为：

```text
backups/YYYY-MM-DD_HHMMSS/
  postgres.sql.gz
  qdrant-snapshots/
  redis.rdb
  storage.tar.gz
  manifest.json
```

PostgreSQL 备份格式固定为：

- 备份：`pg_dump | gzip`
- 恢复：`gunzip | psql`

不会使用 `pg_restore`。

### `restore`

恢复时脚本会：

- 停止全部服务
- 恢复 Redis RDB
- 恢复 `storage/`
- 启动 `postgres` / `redis` / `qdrant`
- drop/recreate `pharmacy_review`
- 执行 `gunzip -c postgres.sql.gz | psql`
- 上传 Qdrant snapshots
- 启动应用层并执行自动验收

## MCP / Nanobot 说明

如果开启 `FEATURE_MCP=true`：

- 还需要填写 `MCP_HMAC_SECRET`
- 需要按实际渠道填写 Telegram / Feishu / DingTalk 的环境变量
- `infra/nanobot/config/agents/main.md` 与 `infra/nanobot/config/mcp-servers.yaml` 仍会挂载进容器

## 常见故障排查

### `deploy.sh` 提示 `AUTH_DEBUG_MODE` 或 `LLM_MOCK_MODE` 不正确

检查 `.env.production`，生产必须是：

```bash
AUTH_DEBUG_MODE=false
LLM_MOCK_MODE=false
```

### 登录 gate 失败

优先检查：

- `.env.production` 中 `INITIAL_ADMIN_USERNAME` / `INITIAL_ADMIN_PASSWORD`
- 线上管理员密码是否已经被人工修改但没有同步回 `.env.production`

### `skill-runtime:latest` 不存在

先手工执行：

```bash
./scripts/build-skill-runtime.sh
```

然后重新部署。

### chat SSE 长时间无输出

检查 nginx 是否使用仓库中的生产配置文件：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-deploy/infra/nginx/nginx.conf`
- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-deploy/infra/nginx/conf.d/default.conf`

生产配置里已经关闭 `/api/` 反向代理缓冲。

### 大文件上传失败

确认 nginx 已加载 `client_max_body_size 100m` 的配置，并重新执行：

```bash
./scripts/deploy.sh update
```

## 首发范围说明

本次首发不包含：

- `nsjail` 切换
- TLS 自动签发
- 蓝绿部署
- 双机高可用
- 监控告警平台

如果上线后观察到 `sandbox_start_ms` 明显拖慢用户体感，再单独评估 `nsjail` 二阶段迁移。
