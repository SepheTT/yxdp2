# Pharmacy Review MVP

Phase 1 bootstrap implementation is now in place with a runnable backend and UI skeleton.

## Implemented Scope (Phase 1 bootstrap)
- Backend: FastAPI + PostgreSQL workflow
- Workflow: ingest -> parse -> chunk -> extract facts -> load skill -> run rules -> retrieve evidence -> bind evidence -> report -> audit -> finalize
- Hard gate: non-`insufficient_info` findings without evidence are forced to `status=blocked`
- LLM integration: `backend/app/llm` with layered prompts (`system/task/context`) and structured output validation
- APIs: `/api/v1/files`, `/api/v1/reviews`, `/api/v1/skills`, `/api/v1/kb/documents`, `/api/v1/sandbox/runs`, `/api/v1/audits`
- Frontend: reviewer/admin page scaffolds under `frontend/src/app`

## Quick Start（本机实际用法）

本机约定：**基础设施用 Docker Compose，应用进程用宿主机脚本**。不要和「全原生」路径混用同一套数据目录。

端口约定不变：Postgres `5432`、Redis `6379`、Qdrant `6333`、OCR `8090`、Backend `8000`、Agent Runtime `8091`、Frontend `3000`。

### 1) 基础设施（Docker）

```bash
# 只起基础设施（推荐日常）
docker compose up -d postgres redis qdrant

# 健康检查
docker compose ps
redis-cli -h 127.0.0.1 -p 6379 ping   # 期望 PONG
```

数据目录（gitignore）：

| 服务 | 宿主机目录 | 说明 |
|------|------------|------|
| Postgres | `infra/postgres` | Docker 与原生都可能指向同一路径，勿混用 |
| Redis | `infra/redis` | **见下方 Redis 注意** |
| Qdrant | `infra/qdrant` | 同上 |

只重建空 Redis（会丢掉队列 / 撰写会话等 Redis 状态，Postgres/Qdrant 不动）：

```bash
docker compose stop redis
# 如需保留旧数据：mv infra/redis storage/redis-backup-$(date +%Y%m%d-%H%M%S)
rm -rf infra/redis && mkdir -p infra/redis
docker compose up -d --no-deps redis
```

### 2) 应用进程（宿主机，从仓库根 `package.json` 启动）

先确认已有 `.env`、`backend/.env`，以及 `backend/.venv`。日常在**项目根目录**用 npm scripts（内部转调 `scripts/dev/*.sh`）：

```bash
# 一键起 OCR / backend / agent-runtime / 全部 worker / frontend
# （不启动 infra；要求 Docker 的 PG/Redis/Qdrant 已在规范端口就绪）
npm run dev

# 只起 backend / 只起 frontend
npm run dev:backend
npm run dev:frontend

# 状态 / 停应用（数据库继续跑）
npm run status
npm run stop
```

进程日志与 pid：`storage/dev-processes/`。

本地启动脚本隔离应用 HOME：Agent Runtime 的版本探测、构建和服务启动统一使用
`storage/agent-runtime-home/`；后端、workers、scheduler、OCR、前端（包括
`npm run dev:frontend`）和 `scripts/dev/run-with-local-env.sh` 使用
`storage/dev-local/app-home/`。XDG、npm、Hugging Face、Transformers、Torch
缓存路径随应用 HOME 一起隔离；守护进程使用不加载用户配置的 Bash。
只 source 脚本库、运行 doctor/status 不创建这些 HOME 目录。

上传资料是持久数据例外：切换 HOME 前，`STORAGE_ROOT` 按原宿主环境解析为绝对路径；
未配置时仍使用原来的 `~/.yxdp2/storage`，仓库内存储保护继续生效。
显式 `JWT_SECRET` 保持原值；未配置时，启动器将已有 `~/.medai_jwt_secret`
原子复制到应用 HOME（权限 `0600`，不覆盖已有目标，也不改动原文件），
复用失败会阻止该应用启动。首次生成密钥只写入应用 HOME。

模型缓存不自动搬迁。明确配置的本地模型路径在切换 HOME 前展开，保持原资产位置；
离线环境应配置现有模型的绝对路径，或预先把所需缓存放入新的应用 HOME，
避免隔离后因缺少缓存而加载失败。既有宿主缓存和资料不清理、不迁移。

前端健康入口示例：`http://127.0.0.1:3000`；backend：`curl http://127.0.0.1:8000/health`。

### Redis 注意（本机踩过的坑）

- Compose 镜像是 **`redis:7-alpine`**；Homebrew 本机常见是 **Redis 8.x**。
- Docker Redis 与 `scripts/dev/start-local-stack.sh` 起的原生 Redis **共用** `infra/redis`。
- Redis 8 写出的 RDB/AOF（格式 v15）**不能被 Redis 7 加载**，表现是 `pharmacy_review_redis` 反复 `Can't handle RDB format version 15` 后退出。
- **本机固定：只用 Docker Redis 7。** 不要在同一 `infra/redis` 上再跑原生 Redis 8；也不要在 Docker Redis 仍占用 6379 时跑 `start-local-stack.sh`（它会按「全原生」路径起 infra）。
- 若误用原生 Redis 8 写过数据：停掉原生进程 → 备份/清空 `infra/redis` → 再 `docker compose up -d --no-deps redis`。旧备份可放在已被 ignore 的 `storage/redis-backup-*`。

### 可选：全原生路径（另一条线，本机不用）

仓库脚本也支持不经过 Docker、由 `scripts/dev/start-local-stack.sh` 起原生 PG/Redis/Qdrant + 应用。与本机 Docker 路径二选一；切路径前必须清空或换数据目录，尤其是 Redis。

## Notes
- This is the first engineering baseline, focused on closing the loop end-to-end.
- OCR/Doc parsing, vector retrieval, and DSL engine are bootstrap placeholders and can be swapped with production integrations in next iterations.
- Python runtime target is `>=3.9`.
- Default LLM mode is mock (`LLM_MOCK_MODE=true`) to keep local development deterministic.
- 本机日常：`docker compose up -d postgres redis qdrant` + 根目录 `npm run dev`；Redis 固定 Docker 7，勿与原生 8 混用 `infra/redis`。

## Real LLM Quick Config
When switching from mock to a real OpenAI-compatible endpoint:

```bash
export LLM_MOCK_MODE=false
export OPENAI_BASE_URL=https://aiapi.chocwell.com/v1
export OPENAI_API_KEY=your_api_key
# optional
export LLM_MODEL_NAME=qwen3-32b
export LLM_REASONING_SPLIT=true
```

`OPENAI_BASE_URL` / `OPENAI_API_KEY` are accepted as aliases of `LLM_API_BASE` / `LLM_API_KEY`.

## Offline Verification
When network is restricted and dependencies cannot be installed, you can still run workflow-level tests:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest discover -s backend/tests -p 'test_*.py' -v
```

Skill asset import has opt-in PostgreSQL integration coverage for the real
export -> import -> verified activation path. Run it when PostgreSQL is
available and the asset import flow changes:

```bash
SKILL_ASSET_IMPORT_PG_INTEGRATION=1 PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.integration.test_skill_asset_import_service -v
```

## Pi Agent Runtime V1

The Phase 6 runtime is packaged as the `agent-runtime` service and is the only
ordinary Chat agent runtime. When it is disabled, unqualified, or not ready,
ordinary Chat creation fails closed; there is no legacy agent fallback.

Production enablement requires the dedicated `agent_runtime_app` DSN secret,
the three independent service/grant keys, the role bootstrap, and the shared
network-namespace health gate. Build and delivery validation use:

```bash
scripts/validate_agent_runtime_offline_delivery.sh
ENV_FILE=.env.production scripts/bootstrap-agent-runtime-db-role.sh --ensure-schema
scripts/healthcheck.sh --env .env.production
```
