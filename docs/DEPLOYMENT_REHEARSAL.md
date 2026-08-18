# Deployment Rehearsal

日期：2026-03-23

## 范围

- 已生成仓库根目录 `.env.production` 草稿文件，填入了可启动演练环境所需的生产变量骨架。
- 使用隔离数据目录 `./.deploy/rehearsal-data/` 和临时编排文件 `./.deploy/rehearsal/docker-compose.prod.rehearsal.yml` 完成了一次本机部署演练。
- 演练入口端口为 `http://127.0.0.1:18080`，避免与现有开发环境冲突。

## 演练环境

- 宿主机：macOS
- Docker Engine：29.2.0
- Docker Compose：v2.40.1-desktop.1

说明：`scripts/deploy.sh` 按设计仅允许在 Linux 宿主机执行，因此本次验证采用与生产编排等价的 Compose 演练模式，而不是直接执行 `deploy.sh deploy`。

## 实测通过

- `docker compose -f docker-compose.prod.yml --env-file .env.production config`
- `bash -n scripts/deploy.sh`
- `bash -n scripts/backup.sh`
- `bash -n scripts/restore.sh`
- 生产镜像构建
  - `medai-backend:latest`
  - `medai-frontend:latest`
  - `medai-worker:latest`
  - `medai-kb-worker:latest`
- 编排启动后服务状态
  - `postgres`: healthy
  - `redis`: healthy
  - `qdrant`: healthy
  - `backend`: healthy
  - `frontend`: running
  - `worker`: running
  - `kb-worker`: running
  - `nginx`: running
- 网关健康检查
  - `GET /health` -> `200 OK`
- 前端首页
  - `GET /` -> `200 OK`
- 后端特性接口
  - `GET /api/v1/features` -> `200 OK`
- 管理员登录
  - `POST /api/v1/auth/login` 使用 `.env.production` 中的初始化管理员密码登录成功

## 本次发现并修复的问题

### 1. 历史问题：原 `backend/Dockerfile.worker` 在 Debian 基础镜像下无法稳定构建

> 当前发布链路已统一使用 `backend/Dockerfile`，不再单独构建 worker 镜像；
> 以下内容仅保留为当时演练记录。

问题：
- `openjdk-11-jre-headless` 在当前基础镜像仓库中不可用。
- 默认 Debian 源在当前网络环境下拉取失败。

修复：
- 切换到清华 Debian 镜像源。
- 保留 `openjdk-11-jre-headless` 优先安装逻辑。
- 当 `openjdk-11-jre-headless` 不可用时自动回退到 `default-jre-headless`。

结果：
- `docker build -f backend/Dockerfile.worker -t medai-worker:test backend` 实测构建成功。

### 2. `qdrant` 健康检查错误地依赖镜像内不存在的 `wget`

问题：
- 原健康检查命令使用 `wget` 访问 `/healthz`。
- `qdrant/qdrant:v1.11.0` 镜像内不包含 `wget`，导致容器一直处于 `health: starting`，后续依赖服务无法继续启动。

修复：
- 将健康检查改为基于 `bash` 的 TCP 探测，不再依赖额外工具。

结果：
- `qdrant` 在演练环境中进入 `healthy`，`backend`、`worker`、`frontend`、`nginx` 均可继续启动。

## 上线前仍需替换的真实参数

- `.env.production` 中的 `LLM_API_KEY`
- `.env.production` 中的 `EMBEDDING_API_KEY`
- `.env.production` 中的 `DOMAIN_NAME`
- 如线上管理员密码策略不同，需要确认 `INITIAL_ADMIN_PASSWORD` 是否仍作为首发值使用

## 建议上线前最后一次确认

- 在目标 Linux 服务器执行一次 `./scripts/deploy.sh deploy`
- 首次上线前执行一次 `./scripts/backup.sh`
- 若启用 `FEATURE_MCP` 或 `FEATURE_SKILL_STUDIO`，补齐 `MCP_HMAC_SECRET`
- 若服务器对外开放访问，补齐 TLS/反向代理域名配置
