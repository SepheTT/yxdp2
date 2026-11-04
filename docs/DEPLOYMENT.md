# MedAI OS 生产部署手册

面向运维同事的完整操作手册。覆盖首次部署、升级、回滚、备份恢复、日常巡检与故障排查。

部署模型：**离线发布包** + **Docker Compose** + **单机部署**。
- 构建机（有网）打包出 `medai-release-<sha>.tar.gz`，里面包含全部业务镜像、基础设施镜像、`docker-compose.prod.yml` 和运行时脚本。
- 生产机（可离线）只需要 Docker 环境，所有镜像通过 `docker load` 离线加载，**不需要 git / pip / npm / 外网**。
- 数据库 schema 升级由 backend 启动时跑 `init_pg_tables()` 的 `ALTER ... IF NOT EXISTS` 兜底完成，**不依赖 alembic**。覆盖范围以 `backend/app/core/database_pg.py` 当前声明和 backend preflight 校验为准。

约定：除非特别注明，下文所有 shell 命令都假设当前目录是 `/opt/medai`（生产机工作目录）。

---

## 1. 环境要求

### 1.1 生产机（Linux）

| 项 | 要求 |
|---|---|
| 操作系统 | Linux（推荐 Ubuntu 22.04+，详见 `docs/DEPLOYMENT_UBUNTU.md`） |
| Docker Engine | 24.0+ |
| Docker Compose | V2（`docker compose version` 至少 2.20，老的 `docker-compose` v1 不支持） |
| Python | 3.9+（仅给 deploy.sh / backup.sh 等 shell 脚本调用，业务不依赖宿主机 Python） |
| 工具 | `curl` `tar` `gzip` `gunzip` `openssl` `find` `awk` `psql`(容器内提供，无需宿主机) |
| 磁盘 | ≥ 50 GB 可用（业务镜像约 8 GB + 备份保留量） |
| 入站 | TCP 80（nginx）；HTTPS 自行加 reverse proxy / 云 LB |
| 出站 | 访问外部 LLM / Embedding API 网关 |
| 运维账号 | 加入 `docker` 组或具备 `sudo docker ...` 权限 |
| SELinux/AppArmor | 若开启，确保允许 docker bind-mount `/var/yxdp2/storage` 到容器（CentOS/RHEL 系可能需要 `setenforce 0` 或 `chcon -Rt svirt_sandbox_file_t`） |
| 离线环境 | 若生产机无外网且需访问内网 LLM 网关：检查 DNS / HTTP_PROXY，必要时在 `.env.production` 配置 LLM/Embedding 网关的内网 IP |

### 1.2 构建机（有网 Linux 或 Mac）

| 项 | 要求 |
|---|---|
| Docker | Engine 支持 buildx |
| Git | 能 clone 仓库 |
| 网络 | 能拉 `python:3.11-slim` / `node:20-alpine` / `postgres:16-alpine` / `redis:7-alpine` / `qdrant/qdrant:v1.11.0` / `nginx:1.27-alpine` |

---

## 2. 首次部署（fresh install）

总览：
1. 构建机出包 →
2. scp tarball 到生产机 →
3. 生产机准备宿主目录 →
4. 临时解包拿到 `deploy.sh` →
5. 用 `deploy.sh install <tarball>` 完成安装。

### 2.1 构建机：构建离线发布包

**对外交付 / 医院部署前检查：**在最终待交付代码的源码仓库根目录运行现有
`stale_acceptance` 检查（研发本机脚本，不随发布包分发）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python ~/.yxdp2/ops/stale_acceptance.py
```

输出非空表示这些已批准能力在当前代码上待重新验收。交付前按
[真实取证方法](../tasks/platform-capability/acceptance/record-real-acceptance-2026-11-03.md)
重新取证、审核并更新登记，再复查至输出为空。日常开发、合并及用户创建 / 保存 /
试跑 / 发布只提示“这项能力在当前代码上尚未重新验收”，不因指纹过期阻断；
从未批准过的 trial 能力继续按原权限限制。登记中的历史证据不代表当前代码已通过验收。
若构建机没有该本机脚本，由研发在相同交付代码上完成检查并随交付附检查结果。

```bash
git clone <repo-url> yxdp2-deploy && cd yxdp2-deploy
./scripts/build.sh              # 默认构建 HEAD；也可 ./scripts/build.sh <git-ref>
```

产物在 `releases/medai-release-<sha>.tar.gz`，**只**包含以下脚本（其它脚本仅源码仓库可用，见 9.2）：
```
deploy.sh  backup.sh  restore.sh  healthcheck.sh
post-deploy-check.sh  smoke-test.sh  validate-bundles.sh  sync-bundles.sh
prepare-reranker-offline-assets.sh  install-reranker-offline-assets.sh
```

同时打入：`RELEASE.json`、`images.tar`（全部镜像，含已预取的 BGE reranker 模型）、`docker-compose.prod.yml`、`infra/nginx/`、`infra/nanobot/config/`、`.env.production.template`。

如需了解 reranker 离线模型、`FlagEmbedding` 依赖和无网源码安装路径，见
`docs/RERANKER_OFFLINE_DEPLOYMENT.md`。

把 tarball scp 到生产机即可。

### 2.2 生产机：准备宿主机目录

```bash
sudo mkdir -p /var/yxdp2/storage
```

**说明**：当前 backend / worker / frontend Dockerfile **没有 `USER` 指令，容器默认以 root 运行**，所以 storage 目录无需特殊 chown。

`docker compose up` 触发的 bind-mount 行为下，该目录会被 docker 接管。如果未来 backend 镜像切换到非 root（推荐做法是 UID:GID=1000:1000），同步执行：
```bash
sudo chown -R 1000:1000 /var/yxdp2/storage
```

> 为什么强调"在 repo 之外"：早期把 storage 放在 repo 树下，2026-04-18 被一次误操作 `git clean -fdx` 抹掉了用户上传文件。`deploy.sh install` 的 `ensure_storage_host_path` 会 fail-fast 校验该目录存在。

### 2.3 生产机：创建工作目录、解压发布包

```bash
sudo mkdir -p /opt/medai && sudo chown $USER /opt/medai
cd /opt/medai
cp /path/to/medai-release-<sha>.tar.gz .          # ← 关键：tarball 必须留在 /opt/medai
tar -xzf medai-release-<sha>.tar.gz --strip-components=1
```

此时 `/opt/medai/` 下应该有：
```
docker-compose.prod.yml
RELEASE.json
images.tar
scripts/
infra/
.env.production.template
medai-release-<sha>.tar.gz       # ← deploy.sh install 还要再用一次
```

**不要删 tarball**，下一步 `deploy.sh install` 还要把它作为输入再解一次。

### 2.4 生产机：准备 `.env.production`

```bash
cp .env.production.template .env.production
chmod 600 .env.production                         # 防止其他用户读到密钥
$EDITOR .env.production
```

#### deploy.sh 强校验的必填项

`validate_required_env` 会强制要求以下 **12 个变量非空**：

```
DOMAIN_NAME
JWT_SECRET
INITIAL_ADMIN_PASSWORD
POSTGRES_PASSWORD
REDIS_PASSWORD
LLM_API_BASE
LLM_API_KEY
LLM_MODEL_NAME
EMBEDDING_API_BASE
EMBEDDING_API_KEY
EMBEDDING_MODEL_NAME
EMBEDDING_DIM
```

以及以下强约束：
- `AUTH_DEBUG_MODE` 必须 `false`
- `LLM_MOCK_MODE` 必须 `false`
- `LLM_MOCK_MODE=false` 时，`SETTINGS_ENCRYPTION_KEY` 必填且必须 base64 解码后正好 32 字节
- `MODEL_REGISTRY_ENABLED` 必须是 `false` / `shadow` / `true` 三选一
- `FEATURE_SKILL_STUDIO=true` 或 `FEATURE_MCP=true` 时，`MCP_HMAC_SECRET` 必填

生成密钥的推荐方式：
```bash
openssl rand -hex 32                              # JWT_SECRET
openssl rand -base64 32                           # SETTINGS_ENCRYPTION_KEY (必须 32 字节)
openssl rand -base64 24                           # POSTGRES_PASSWORD / REDIS_PASSWORD
```

#### 生产推荐固定值（脚本不校验，但偏离会出问题）

```
APP_ENV=production
SANDBOX_BACKEND=docker
SANDBOX_IMAGE=skill-runtime:latest
NEXT_PUBLIC_API_BASE_URL=/api/v1
API_INTERNAL_URL=http://backend:8000/api/v1
STORAGE_HOST_PATH=/var/yxdp2/storage
RERANKER_MODEL_NAME=/opt/medai/models/bge-reranker-v2-m3
RERANKER_USE_FP16=false
EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false
HF_HUB_OFFLINE=1
TRANSFORMERS_OFFLINE=1
```

Reranker gate 默认对 `worker` service 执行
`python -m app.cli.reranker_check --load-model`。如果现场通过
`docker-compose.override.yml` 改了 worker service 名称，需要同步调整部署和巡检脚本。

#### 关于 `SETTINGS_ENCRYPTION_KEY`（关键，丢了不可恢复）

- 它用于加密 DB 中存放的 provider API key 等敏感设置
- 非 mock 模式下 backend 启动 preflight 强制校验，缺失/格式错误会让 backend 容器 `exit(78)`，`deploy.sh` 会卡在等 `/health` 阶段超时
- DB 中已加密的 provider 密钥都依赖它解密。**密钥应当存进密码库 / 堡垒机密钥管理，禁止提交 git，禁止写进运维笔记**
- 轮换流程：用旧 key 解出全部 provider 密钥 → 改 env → 重启 → 用新 key 重新加密写回。**没有快捷路径**

#### 完整变量参考

完整字段、注释、可选 feature flag 见 `.env.production.template`（包括 2026-05 新增的 External Facade / Product Registry / Chart QC 段，全部 commented-out，默认值即可）。

### 2.5 生产机：执行首次安装

```bash
cd /opt/medai
./scripts/deploy.sh install medai-release-<sha>.tar.gz
```

deploy.sh 内部执行顺序：
1. `check_prereqs` — Linux 平台、docker / python3 / curl / tar 存在、磁盘 ≥10 GB
2. `extract_package` — 解压新 tarball 到临时目录
3. `install_files`（first_install=true）— 覆盖 docker-compose.prod.yml / scripts/ / infra/nginx/；只在 .env.production 不存在时复制 template
4. `load_env` — 读 `.env.production`
5. `load_image_tag_from_release` — 从 RELEASE.json 读 image_tag
6. `validate_required_env` — env 强校验（见 2.4）
7. `ensure_directories` + `ensure_storage_host_path` — 宿主目录预检
8. `load_images` — `docker load < images.tar`，校验当前 feature flag 会启动的全部服务镜像 + 基础设施镜像 + `skill-runtime:latest` 齐全
9. `stop_optional_services_if_disabled` — 关闭按 feature flag 禁用的可选服务
10. `start_stack` — 依次拉起 postgres → redis → qdrant → backend → 应用层 → nginx
11. `run_acceptance_gates` — 自动验收：
    - 当前期望服务状态（postgres / redis / qdrant / backend / frontend / worker / kb-worker / external-worker / nginx，以及按 feature flag 启用的可选服务）
    - `GET /health`
    - `GET /api/v1/features`
    - `POST /api/v1/auth/login`（用 env 里的 admin 密码）
    - 前端首页
    - `skill-runtime:latest` 镜像存在
    - 服务状态复查（避免 worker / kb-worker 刚启动即 crash-loop）
    - `validate-bundles.sh` skill bundle 完整性（warn-only，不阻断）

首次部署成功后，backend 启动会自动 bootstrap：创建默认管理员（用户名/密码取自 env）+ 创建默认 skills。

> **重要：按部署脚本选择服务。** `docker-compose.prod.yml` 定义 17 个服务。Agent Runtime 使用独立 profile；scheduler / sandbox-build-worker / hmac-proxy / nanobot 等仍由脚本按 feature flag 控制。不要用不带服务名的 `docker compose up -d` 代替部署脚本。

### 2.6 部署后验收

```bash
./scripts/post-deploy-check.sh
./scripts/healthcheck.sh --env .env.production
```

第一个是严格门禁，第二个是生产 compose 口径的诊断面板。详见第 6 节。

如果希望线上一开始就带历史 KB / 自定义 skills / 预置账号，看第 5 节 **恢复** 或源码仓库的 `scripts/import_seed.py`。

---

## 3. 升级（update）

升级路径：构建新版发布包 → scp 到生产机 → 执行 `deploy.sh update <tarball>`。

### 3.1 构建机出新包

```bash
cd yxdp2-deploy
git pull
./scripts/build.sh
scp releases/medai-release-<new-sha>.tar.gz prod-host:/opt/medai/
```

### 3.2 生产机执行升级

```bash
cd /opt/medai
./scripts/deploy.sh update medai-release-<new-sha>.tar.gz
```

deploy.sh **`update` 子命令的实际执行顺序**：

1. `check_prereqs` + `migrate_legacy_state`
2. `load_env`（旧版 env）
3. `load_image_tag_from_release`（从当前 RELEASE.json，仍是旧 tag）
4. `validate_required_env` — 校验现有 env
5. `ensure_directories`
6. **`backup.sh`** — 升级前自动备份（产物路径写入 `.deploy/last_backup_path.txt`）
7. `copy_current_to_previous` — 记录上一版本到 `.deploy/previous_release.json`（含 backup_dir）
8. `extract_package` — 解新 tarball
9. `install_files`（first_install=false）— 覆盖 compose / scripts / nginx / nanobot 配置；**不会覆盖你的 `.env.production`**
10. `load_env` + `load_image_tag_from_release` — 重新加载（取新 image_tag）
11. `load_images` — 加载并校验新镜像（覆盖当前配置会启动的全部服务）
12. `stop_application_layer` + `stop_optional_services_if_disabled`
13. `start_stack` — 拉起新版本。backend 启动时跑 `init_pg_tables()` 的增量 `ALTER`，自动给老库加上新列/新表
14. `run_acceptance_gates`
15. `record_release_state` — 写入 `.deploy/current_release.json`

升级期间会有短暂应用层不可用（约 30-90 秒），**基础设施容器不停机**。

若 acceptance gate 失败，脚本非 0 退出，立刻进入第 4 节 **rollback**。

### 3.3 关于 schema 升级

本仓库 schema 演进**不走 alembic**。所有新列、新表、新索引都需要在 `backend/app/core/database_pg.py::init_pg_tables()` 里同步添加 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS ...`（已覆盖范围以该函数当前声明 + backend preflight 校验为准）。backend 容器启动会自动应用。**运维侧无需手动跑 migration 命令。**

`backend/alembic/versions/` 下的迁移文件只作历史档案，**不参与**生产升级。如果某个 DDL 漏写在 `init_pg_tables()` 里，请提 issue 给开发，不要自行手动 ALTER 数据库。

---

## 4. 回滚（rollback）

```bash
cd /opt/medai
./scripts/deploy.sh rollback
```

脚本读取 `.deploy/previous_release.json`，从中拿到上一版本的 `image_tag` 和对应 `backup_dir`，然后调 `restore.sh <previous_backup_dir>` 完整恢复并把 `current_release.json` 替换回上一版本。

### 4.1 前置条件

- **上一版镜像还在本地**。脚本会根据 `.deploy/previous_release.json` 里记录的上一版服务列表，预检上一版业务镜像、基础设施镜像和 `skill-runtime:latest`；缺任意一个都会在 restore 前失败
- **上一版备份目录还存在**（`backup.sh` 默认保留 7 份；改 retention 见 5.2）

> **稳妥做法**：rollback 前仍建议手动 `docker images | grep medai-` 确认上一版全部业务镜像都还在。如果缺，把对应的旧 release tarball 重新 `docker load -i images.tar` 再 rollback。

### 4.2 升级失败 + rollback 也失败的应急路径

按以下顺序排查：

1. **看 deploy.sh 失败在哪一步**：
   ```bash
   ./scripts/deploy.sh status
   ```
2. **手动看错误**：
   ```bash
   docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 backend
   ```
3. **找上上次备份**：
   ```bash
   ls -lt backups/ | head -5
   ```
4. **找上上次 release 的镜像 tag**：在源码仓库的 `releases/` 目录里翻历史 tarball，挑一个 `docker load -i` 进生产机
5. **显式调 restore.sh**（不通过 rollback）：
   ```bash
   ./scripts/restore.sh backups/<older-timestamp>
   ```
6. **不要手动改 `.deploy/current_release.json` 或 `previous_release.json`**——状态机会乱

---

## 5. 备份与恢复

### 5.1 全量备份

```bash
./scripts/backup.sh
```

产物：
```
backups/YYYY-MM-DD_HHMMSS/
├── postgres.sql.gz          # pg_dump | gzip（恒在）
├── qdrant-snapshots/        # 可能不存在（Qdrant 无 collection 或 snapshot 全空时跳过）
├── redis.rdb                # BGSAVE 后拷出（--db-only 模式下没有）
├── storage.tar.gz           # $STORAGE_HOST_PATH 全量 tar（--db-only 模式下没有）
└── manifest.json            # created_at / git_sha / image_tag / 实际包含哪些文件
```

`backups/` 的目录路径同时写入 `.deploy/last_backup_path.txt`，供 `restore.sh --latest` 使用。

### 5.2 备份选项

| 命令 | 用途 |
|---|---|
| `./scripts/backup.sh` | 全量备份（默认保留 7 份） |
| `./scripts/backup.sh --db-only` | 只备份 PostgreSQL；跳过 Qdrant / Redis / storage |
| `./scripts/backup.sh --retention 14` | 自定义保留份数（按时间戳新→旧，超出删除） |

备份期间脚本先 `stop_application_layer`（停 backend / frontend / worker / kb-worker / nginx 等），保证一致性快照；备份完成或失败都会自动重启应用层。

### 5.3 灾难恢复

```bash
./scripts/restore.sh backups/2026-05-10_140000   # 指定目录
./scripts/restore.sh --latest                    # 取 .deploy/last_backup_path.txt
```

⚠️ **`restore.sh` 是破坏性操作**，按以下顺序执行：

1. `compose down --remove-orphans` — 停**全部**服务
2. 拷贝 `redis.rdb` 到 `infra/redis/dump.rdb`
3. **清空** `$STORAGE_HOST_PATH/{uploads,parsed,reports,sandbox_staged,artifacts,bundles}`
4. `tar -xzf storage.tar.gz --strip-components=1 -C $STORAGE_HOST_PATH` 还原 storage
5. **清空** `infra/qdrant/` 运行时目录下除 README.md 以外的全部文件 ←（容易被忽略）
6. 启动基础设施（postgres / redis / qdrant）
7. **DROP DATABASE** `pharmacy_review` → CREATE → `gunzip -c postgres.sql.gz | psql`
8. 通过 `/collections/{name}/snapshots/upload` 上传 Qdrant snapshots
9. 启动应用层 + 跑 acceptance gate

仅在确实需要灾难恢复 / 回滚到某个备份点时使用。日常修复个别文件用 `scripts/restore_missing_upload.py`（仅源码仓库，见 9.2）；只补 bundle 用 `sync-bundles.sh`。

### 5.4 Bundle 同步（只补磁盘文件，不动 DB）

适用场景："DB 里 skill 是 `ready+published`，但磁盘 bundle 缺失"。这种 mismatch 用 restore 太重，用 sync-bundles：

```bash
./scripts/sync-bundles.sh /path/to/bundles.tar.gz
./scripts/sync-bundles.sh /path/to/data-export-dir/   # 自动找 storage.tar.gz
```

特性：
- 只覆盖 `$STORAGE_HOST_PATH/bundles/`，不动 DB / Qdrant / Redis
- 现有 bundles 自动备份为 `bundles.bak.<ts>/`
- 自动 `chown 1000:1000` + `chmod a+rX`
- 完成后自动跑 `validate-bundles.sh`
- 自动剥离 macOS AppleDouble (`._*`) 元数据

源端打 tar（在 Mac 上）：
```bash
COPYFILE_DISABLE=1 tar -czf /tmp/bundles.tar.gz \
  --exclude='.tmp' --exclude='.DS_Store' --exclude='._*' \
  -C <repo>/storage bundles/
```

---

## 6. 健康检查与日常巡检

### 6.1 部署后严格门禁（install / update 后跑）

```bash
./scripts/post-deploy-check.sh
```

检查项：全部期望存活的容器健康状态、`/health`、`/api/v1/features`、admin 登录、默认 skills、前端首页、BGE reranker 模型加载、可选 MCP 代理。严格校验，有任何 fail 退出非 0。

### 6.2 全面诊断（任何时候可跑）

```bash
./scripts/healthcheck.sh --env .env.production
```

> 推荐显式传 `--env .env.production`。当前脚本默认会优先找 `/opt/medai/.env.production`，但显式传参能避免在多环境目录里误读其它 env。

检查维度：生产必填 env、`SETTINGS_ENCRYPTION_KEY` 格式、storage 权限、Docker daemon、compose 配置、期望服务状态、容器内 PostgreSQL/Redis/Qdrant 连通性、nginx HTTP 入口、LLM/Embedding 网关、BGE reranker 模型加载、sandbox 镜像。脚本按 `docker-compose.prod.yml` 的生产口径检查，**不要求宿主 `.env.production` 里手写 `PG_DSN` / `REDIS_URL` / `QDRANT_URL`**。

### 6.3 快速烟测

```bash
./scripts/smoke-test.sh
```

生产快速烟测默认读取 `.env.production`，检查期望 compose 服务状态、nginx 暴露的 `/health` / `/api/v1/features` / 前端首页，以及 `skill-runtime` 镜像。需要改入口地址时：

```bash
SMOKE_BASE_URL=http://<内网域名或IP> ./scripts/smoke-test.sh
```

### 6.4 Bundle 完整性专项

```bash
./scripts/validate-bundles.sh             # 静默，只报问题
./scripts/validate-bundles.sh --verbose   # 列出每个 skill 的检查结果
```

退出码：
- `0` — 全部 OK
- `2` — 有 published skill 的 `bundle_root_path` 不存在 / 为空目录 / 落在 dev 路径残留
- `3` — 连不上 DB 或配置错误

### 6.5 状态查看（不变更状态）

```bash
./scripts/deploy.sh status
```

打印 current/previous release sha、最近备份目录、image_tag、各 feature flag、全部容器健康状态。

### 6.6 日志巡检 runbook

```bash
# 实时跟最近 200 行
docker compose -f docker-compose.prod.yml --env-file .env.production logs -f --tail=200 backend

# 多服务一起看
docker compose -f docker-compose.prod.yml --env-file .env.production logs -f \
  --tail=100 backend worker kb-worker external-worker

# 容器全部日志的物理位置（root 权限）
docker inspect --format='{{.LogPath}}' <container-id>
```

建议在 `/etc/docker/daemon.json` 配 logrotate：
```json
{ "log-driver": "json-file", "log-opts": { "max-size": "100m", "max-file": "5" } }
```
改动需要重启 docker daemon（`systemctl restart docker`），随后所有容器都会按新策略 rotate。

### 6.7 磁盘 / 资源巡检 runbook

```bash
# Docker 占用总览（镜像、容器、卷、构建缓存）
docker system df

# 业务侧关键目录
sudo du -sh /opt/medai/backups /opt/medai/infra /var/yxdp2/storage 2>/dev/null

# 备份目录是大头时，先确认 retention 合理
ls -ltdh /opt/medai/backups/*/ | head -10

# 谨慎清理：prune 不会动业务镜像，但会清退役镜像 + 悬空层
docker system prune -f          # 不会删 named volume / 在用镜像
docker volume prune              # 慎用，会删孤儿 volume；先确认 storage_data 不在列表里
```

Qdrant / Postgres 持续增长时：
- Postgres：定期 `docker compose exec postgres psql -U postgres -c '\l+'` 看库大小；大表用 `VACUUM ANALYZE` / `REINDEX`
- Qdrant：collection 大小见 6.5 status；vector 数据膨胀时考虑增加 retention 策略
- Storage：用 `scripts/scan_storage_integrity.py`（源码仓库脚本，9.2）扫描孤儿文件

### 6.8 OOM / 容器异常诊断

```bash
# 看是否 OOMKilled
docker inspect --format='{{.State.OOMKilled}} restartCount={{.RestartCount}}' <container>

# 实时资源占用
docker stats --no-stream

# 系统 dmesg 找 OOM killer 痕迹（root）
sudo dmesg | grep -iE 'killed|memory|oom'
sudo journalctl -k | grep -iE 'oom|killed process'
```

经验：
- backend / kb-worker 处理大 PDF / 大 embedding 时容易 OOM。优先加内存（修改 `docker-compose.prod.yml` 加 `mem_limit` 或 docker daemon 默认值）
- frontend 一般不吃内存，频繁 OOM 一定是配置问题
- 容器 `RestartCount` 持续上涨 + healthy → unhealthy 切换，多半是滚动 OOM

---

## 7. 关键配置参考

完整变量见 `.env.production.template`。这里列**生产部署最常用的开关**。

### 7.1 基础 / 鉴权 / 数据库

```
APP_ENV=production
DOMAIN_NAME=<your-domain-or-ip>
JWT_SECRET=<openssl rand -hex 32>
INITIAL_ADMIN_USERNAME=admin
INITIAL_ADMIN_PASSWORD=<strong-password>
AUTH_DEBUG_MODE=false                # 生产必须 false
POSTGRES_PASSWORD=<random>
REDIS_PASSWORD=<random>
```

### 7.2 LLM / Embedding

```
LLM_ENABLED=true
LLM_MOCK_MODE=false                   # 生产必须 false
LLM_API_BASE=<your-llm-gateway>
LLM_API_KEY=<key>
LLM_MODEL_NAME=<deployed-model-id>
SETTINGS_ENCRYPTION_KEY=<openssl rand -base64 32>   # 不可丢，存密钥库
MODEL_REGISTRY_ENABLED=false          # 默认关；shadow / true 灰度切换

EMBEDDING_API_BASE=<your-emb-gateway>
EMBEDDING_API_KEY=<key>
EMBEDDING_MODEL_NAME=bge-m3
EMBEDDING_DIM=1024
```

#### LLM/Embedding 网关切换流程

1. 改 `.env.production` 中相关字段
2. 重启业务容器（基础设施不动）：
   ```bash
   docker compose -f docker-compose.prod.yml --env-file .env.production \
     restart backend worker kb-worker
   # 若启用了 scheduler / scheduled-worker：再 restart 它们
   ```
3. 验证：`curl localhost/api/v1/features` + 试跑一次小请求看日志
4. 切换 embedding 模型且向量维度变化（`EMBEDDING_DIM`）时**必须重建 Qdrant collection**：先备份，再 `scripts/init_qdrant.py --recreate`（源码仓库脚本）

外部 LLM/Embedding 不可达时系统行为：
- LLM 调用走 `instructor` + httpx，超时由 `LLM_TIMEOUT_SECONDS` 控制（默认 90s）；失败由当前默认助手、工具运行或工作流 v2 的执行 owner 记录；以对应运行状态和错误为准
- Embedding 调用失败会让 KB ingest job 失败、检索阶段降级
- 启用 `MODEL_REGISTRY_ENABLED=true` 后，**模型路由配置来自 DB**（`llm_model_registry` 表），env 中的 `LLM_MODEL_NAME` 只作 fallback。registry 模式下要在 admin UI 改

### 7.3 存储

```
STORAGE_HOST_PATH=/var/yxdp2/storage  # 必须在 repo 外
SANDBOX_HOST_STORAGE_ROOT=            # 留空 → 自动取 STORAGE_HOST_PATH
```

**容器权限**：当前 Dockerfile 没有 `USER`，容器以 root 跑，所以宿主目录无需特殊 chown。后续若切非 root，按 2.2 节描述同步 `chown 1000:1000`。

### 7.4 Feature 开关

| flag | 默认 | 启用条件/影响 |
|---|---|---|
| `FEATURE_CHAT` | false | 启用聊天页面 |
| `FEATURE_CHAT_ARTIFACTS` | true | Chat 文档/PDF/Word 产物渲染 |
| `FEATURE_SKILL_STUDIO` | false | 启用需 `MCP_HMAC_SECRET` |
| `FEATURE_MCP` | false | 启用需 `MCP_HMAC_SECRET` + 渠道凭证；拉起 hmac-proxy + nanobot |
| `FEATURE_SCHEDULER` | false | 启用会拉起 `scheduler` / `scheduled-worker` 容器 |
| `FEATURE_PRODUCT_REGISTRY_V1` | true | 关闭让 `/api/v1/skill-platform` 降级到 v0 |
| `CHART_QC_RULE_GATE_V2` | false | Chart QC 新规则引擎；按 skill 开 |
| `ENABLE_SANDBOX_BUILD_WORKER` | false | 启用会拉起 `sandbox-build-worker` 容器 |

更改 feature flag 后需要 `deploy.sh update` 或手动 `docker compose ... up -d` 让对应可选容器起来。

### 7.5 MCP / Nanobot（仅 `FEATURE_MCP=true` 时）

```
MCP_HMAC_SECRET=<random>
TELEGRAM_BOT_TOKEN=
FEISHU_APP_ID=
DINGTALK_APP_KEY=
# ...
```

---

## 8. 安全合规

### 8.1 文件权限

```bash
chmod 600 /opt/medai/.env.production              # 防止其他用户读
chmod 600 /opt/medai/.deploy/*.json               # 状态文件含 sha / image_tag
umask 077                                          # 当前 shell 后续新建文件默认 600
```

`.env.production.template` 从 tarball 解包出来默认是 644，但 `.env.production` 必须 600。

### 8.2 密钥管理

- `SETTINGS_ENCRYPTION_KEY` / `JWT_SECRET` / `POSTGRES_PASSWORD` / `REDIS_PASSWORD` / `LLM_API_KEY` / `MCP_HMAC_SECRET` **必须**进密码库 / 堡垒机 / 云厂商 secret manager
- 禁止把 `.env.production` 提交到 git；运维仓库即使私有也不要存
- 密钥强度：JWT_SECRET / 数据库密码 ≥ 32 字符随机；用 `openssl rand` 生成
- `INITIAL_ADMIN_PASSWORD` 只在首次启动 bootstrap admin 用一次；上线后**立刻在 UI 改强密码**（见 9.4 改密码流程）

### 8.3 容器身份

当前 backend / worker / frontend Dockerfile 未设置 `USER`，**容器以 root 运行**。这是已知的安全债，但短期被 Docker namespace 隔离住，未对外暴露 host。规划中通过 backend 镜像加 `USER 1000:1000` + 同步 storage chown 来修复。

---

## 9. 日常运维操作

### 9.1 改管理员密码（线上 admin 改强密码）

`.env.production` 里的 `INITIAL_ADMIN_PASSWORD` **只在首次启动 bootstrap 时往 DB 里写一次**。上线后改密码必须双向同步：

1. **改 DB 中的密码**：登录后台 UI（admin 账号），到"用户管理" → "修改密码"
2. **同步回 `.env.production`**：把新密码填回 `INITIAL_ADMIN_PASSWORD`
3. 必要时改 `chmod 600 .env.production`

如果不同步：
- `deploy.sh update` 和 `rollback` 都会跑 `run_acceptance_gates` 的 admin 登录 gate，env 里的密码与 DB 不一致会导致**升级/回滚整体失败**

### 9.2 加新用户 / 重置密码

通过后台 UI 完成：
- 后台 admin → 用户管理 → 新建用户 / 重置密码
- 当前**没有**专用 CLI 工具；如必须脚本化，进 backend 容器跑 python：
  ```bash
  docker compose -f docker-compose.prod.yml --env-file .env.production exec backend python -c "
  from app.services.user_service import create_user
  create_user(username='alice', password='...', roles=['reviewer'])
  "
  ```

### 9.3 扩容 / 迁移 STORAGE_HOST_PATH

需要停应用层 + 完整搬迁。流程：

```bash
# 1. 停应用层（保留基础设施容器）
docker compose -f docker-compose.prod.yml --env-file .env.production \
  stop backend worker kb-worker frontend nginx

# 2. 全量备份兜底
./scripts/backup.sh

# 3. 物理搬迁（用 rsync 保留权限）
sudo rsync -aHAX /var/yxdp2/storage/ /new/path/storage/

# 4. 权限修复（若需要）
# 当前 root 跑容器 → 一般不需要 chown；future 切非 root 时：
# sudo chown -R 1000:1000 /new/path/storage

# 5. 改 .env.production
sed -i 's#^STORAGE_HOST_PATH=.*#STORAGE_HOST_PATH=/new/path/storage#' .env.production

# 6. 整体重启（compose 会重新创建具名卷绑定）
docker compose -f docker-compose.prod.yml --env-file .env.production down
docker compose -f docker-compose.prod.yml --env-file .env.production up -d

# 7. 完整性验证
./scripts/post-deploy-check.sh
./scripts/validate-bundles.sh --verbose
```

> 当前 release 包**不包含** `scan_storage_integrity.py` 等深度扫描工具（源码仓库才有）。若需要，临时从源码仓库 scp 过来用一次。

---

## 10. 故障排查

### 10.1 `deploy.sh install` 在 `ensure_storage_host_path` 报错

提示 `STORAGE_HOST_PATH 目录不存在`。
```bash
sudo mkdir -p /var/yxdp2/storage
```

### 10.2 backend 启动后立刻 exit / `/health` 等不到

最常见原因：`SETTINGS_ENCRYPTION_KEY` 没设或格式错误。
```bash
docker compose -f docker-compose.prod.yml --env-file .env.production logs backend | tail -50
```
找 `SettingsEncryptionKey` / `exit(78)` / `preflight` 字样。修好 env → `docker compose ... up -d backend`。

其他可能：`MODEL_REGISTRY_ENABLED` 拼错（必须 `false`/`shadow`/`true`）、数据库连不上（密码错 / postgres 容器没起）。

### 10.3 admin 登录验收失败

参见 9.1。最常见是线上密码改过但没同步回 `.env.production`。

### 10.4 `validate-bundles.sh` 退出码 2

退出码 2 = 有 published skill 缺 bundle / bundle 目录为空 / 落在 dev 路径残留。
```bash
./scripts/validate-bundles.sh --verbose                            # 看具体哪些 skill
./scripts/sync-bundles.sh /path/to/bundles.tar.gz                  # 补齐
```
不影响 `deploy.sh` 通过（warn-only），但缺 bundle 的 skill 调用拿不到真实产物。

### 10.5 Chat SSE 长时间无输出 / 大文件上传 413

确认 nginx 加载的是仓库里的 `infra/nginx/nginx.conf` + `infra/nginx/conf.d/default.conf`（生产配置已关闭 `/api/` 反向代理缓冲、`client_max_body_size 100m`）。`deploy.sh update` 会覆盖这两个文件，跑一次即可。

### 10.6 `skill-runtime:latest` 缺失

通常发布包就已经包含。若没有，从源码仓库构建：
```bash
# 在构建机（源码仓库）：
./scripts/build-skill-runtime.sh
docker save skill-runtime:latest | gzip > /tmp/skill-runtime.tar.gz
# scp 到生产机，docker load 即可
```

升级后如果默认 sandbox 包列表发生变化，`init_pg_tables()` 会更新
`sandbox_desired_packages`，使沙箱包状态变为 dirty。此时必须在管理端触发
sandbox 镜像重建并 activate，或手工执行 `./scripts/build-skill-runtime.sh`
后将新的 `skill-runtime:latest` 导入目标环境；只重启业务容器不会让新增
Python 包进入 skill 沙箱。

PDF 转 Word 依赖变更后，建议在目标机额外执行：
```bash
./scripts/verify-skill-runtime-pdf-word.sh
```
该脚本会在当前 `skill-runtime` 镜像内生成一页 PDF，并用 `pdf2docx`
转换为 docx，避免只通过 import 检查遗漏运行时 API 兼容问题。

### 10.7 storage 写不进

当前 root 跑容器时一般不会发生。若未来切非 root：
```bash
sudo chown -R 1000:1000 $STORAGE_HOST_PATH
```

### 10.8 升级后某些 API 报"列不存在" / "relation does not exist"

不应该发生 —— `init_pg_tables()` 兜底会自动加列。若确实出现：
```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec backend \
  python -c "from app.core.database_pg import init_pg_tables; init_pg_tables()"
```
然后到 `backend/app/core/database_pg.py` 里搜对应表名/列名，确认是否漏写 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS ...`，并提 issue 给开发。

### 10.9 容器频繁 unhealthy / restart 循环

按 6.6 / 6.7 / 6.8 三个 runbook 逐项排查（日志 / 磁盘 / OOM）。

### 10.10 外部 API 调用一直停留 `status=accepted`

**症状：** 调用方 POST `/api/v1/external/skill-runs` 拿到 `external_run_id` 后轮询 `/api/v1/external/skill-runs/{id}` 一直返回：

```json
{ "status": "accepted", "started_at": null, "completed_at": null, "result": null, "error": null }
```

**根因优先级：external-worker 没起。** `POST` 端点只 `INSERT status='accepted'`；真正把 run 从 `accepted` 认领为 `running` 并提交内部 review/general worker 的是 `python -m app.external.worker`（compose 服务名 `external-worker`），且**没有 feature flag 控制**，必须常驻。

第一步检查 worker 是否存活：

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production ps external-worker
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 external-worker
```

定位 stuck run（`accepted` 超 10 分钟未认领）：

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec backend python - <<'PY'
from app.core.database import fetch_all, get_conn

with get_conn() as conn:
    rows = fetch_all(conn, """
        SELECT external_run_id, external_skill_id, status, created_at, started_at,
               worker_id, worker_claimed_at, worker_heartbeat_at, worker_attempts
        FROM external_skill_runs
        WHERE status IN ('accepted', 'running')
        ORDER BY created_at
        LIMIT 20
    """)
for row in rows:
    print(row)
PY
```

如果上面查询返回 `status='running' AND internal_run_ref_json IS NULL` 的行，说明 worker 在 `claim_one_external_run` 后、`_store_internal_ref` 前被 SIGKILL（compose 重启 / OOM）——这是孤儿 running，应由 `janitor_cleanup_stale_external_runs` 周期清理：

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production exec backend python - <<'PY'
from app.core.database import fetch_all, get_conn

with get_conn() as conn:
    rows = fetch_all(conn, """
        SELECT external_run_id, status, worker_id, worker_claimed_at, worker_heartbeat_at
        FROM external_skill_runs
        WHERE status = 'running' AND internal_run_ref_json IS NULL
        ORDER BY created_at
        LIMIT 20
    """)
for row in rows:
    print(row)
PY
```

**临时救援（新版本部署前的应急，非长期方案）：**

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production \
  exec -d backend python -m app.external.worker
```

⚠️ 这是 backend 容器内的后台子进程，**backend 一旦重启 / `docker compose down` 救援进程随之消失**，并且无 healthcheck / restart 策略；尽快走正常发布流程让 compose 的 `external-worker` 接管。

**根本修复：** 确认 `docker-compose.prod.yml` 含 `external-worker:`，`deploy.sh` 的 `runtime_services` / `application_layer_services` / `expected_services` 都含 `external-worker`，`scripts/build.sh` 有 `medai-external-worker` retag。`post-deploy-check.sh` 会自动 FAIL 在 `external_skill_runs.status='accepted' AND created_at < now()-interval '10 minutes'` 上，避免「服务全绿但 worker 未消费」状态被发布。

---

## 11. 附录

### 11.1 服务清单（`docker-compose.prod.yml` 共 17 个 service）

| 类型 | 服务名 | 镜像 | 启用条件 |
|---|---|---|---|
| 基础 | `postgres` | `postgres:16-alpine` | 必需 |
| 基础 | `redis` | `redis:7-alpine` | 必需 |
| 基础 | `qdrant` | `qdrant/qdrant:v1.11.0` | 必需 |
| 应用 | `ocr-adapter` | `medai-ocr-adapter:${IMAGE_TAG}` | 必需 |
| 应用 | `backend` | `medai-backend:${IMAGE_TAG}` | 必需 |
| 可选 | `agent-runtime` | `medai-agent-runtime:${IMAGE_TAG}` | `AGENT_RUNTIME_ENABLED=true`，沿用现有 profile/授权配置 |
| 应用 | `worker` | `medai-worker:${IMAGE_TAG}` | 必需 |
| 应用 | `document-distillation-worker` | `medai-worker:${IMAGE_TAG}` | 必需，独立消费现有文档解析/蒸馏队列 |
| 应用 | `kb-worker` | `medai-kb-worker:${IMAGE_TAG}` | 必需 |
| 应用 | `external-worker` | `medai-external-worker:${IMAGE_TAG}` | 必需（External Facade run 消费者） |
| 应用 | `frontend` | `medai-frontend:${IMAGE_TAG}` | 必需 |
| 可选 | `scheduler` | `medai-scheduler:${IMAGE_TAG}` | `FEATURE_SCHEDULER=true` |
| 可选 | `scheduled-worker` | `medai-scheduled-worker:${IMAGE_TAG}` | `FEATURE_SCHEDULER=true` |
| 可选 | `sandbox-build-worker` | `medai-sandbox-build-worker:${IMAGE_TAG}` | `ENABLE_SANDBOX_BUILD_WORKER=true` |
| 可选 | `hmac-proxy` | `medai-hmac-proxy:${IMAGE_TAG}` | `FEATURE_MCP=true` |
| 可选 | `nanobot` | `medai-nanobot:${IMAGE_TAG}` | `FEATURE_MCP=true` |
| 网关 | `nginx` | `nginx:1.27-alpine` | 必需 |

除 Agent Runtime 的 profile 外，可选服务由部署脚本选择性启停。文档 worker 复用 backend 镜像别名，不需要第二套解析或索引服务。

#### 通用资料能力部署接线

- `document-distillation-worker` 运行 `python -m arq app.document_distillation_worker.DocumentDistillationWorkerSettings`，与 backend 共用 storage、Redis 和 `DOCUMENT_DISTILLATION_RUNTIME_ID`。更改 runtime ID 会更改队列身份，不能当作无影响的开关；旧队列任务须按既有恢复合同处理。默认留空，保留旧队列兼容。
- `scripts/deploy-main-fast.sh`、`deploy.sh`、备份/恢复和部署检查均纳入同一个 worker；后端镜像安装用于本进程身份取证的 `ps/lsof`。进程身份检查应在对应容器内运行，不拿容器间相同 PID 冒充同一进程。
- QFO、受控资料入口及表格隔离配置由 Compose 显式透传，默认值与现有代码一致，不自动开放功能或外部语义调用。环境专属 runtime ID、模型密钥、OCR 地址、历史镜像标签不进入通用配置。
- 三个 `NEXT_PUBLIC_*_ENABLED` 开关见 `.env.production.template`。快部署读取目标 env 后传给 Docker build；离线构建用构建进程环境传入。修改前端开关后须明确重建前端（快部署选择 `--scope frontend`），仅重启容器或设置容器 runtime env 无效。后端准入开关与前端展示开关各自生效。
- 备份保留按目录实际修改时间排序，不再把旧命名前缀当作新旧依据。仍使用原备份/恢复机制。

这些是部署接线，不代表功能已启用或业务验收完成；实际部署后仍须核对 worker、队列身份，以及上传→解析→启用→检索→Chat 的实际结果。

> `external-worker` 跑 `python -m app.external.worker`，是把 `external_skill_runs.status='accepted'` 认领为 `running` 并提交给内部 review/general worker 的唯一消费者。**缺这个 worker，外部调用会永远停在 `accepted`。** 没有 feature flag 开关：只要 external facade 路由可用，worker 就必须常驻。

### 11.2 脚本清单

#### Release 发布包内可用

| 脚本 | 职责 |
|---|---|
| `deploy.sh` | install / update / rollback / status |
| `backup.sh` | 全量备份 / `--db-only` / `--retention N` |
| `restore.sh` | 灾难恢复 |
| `healthcheck.sh` | 全面健康巡检（生产用 `--env .env.production`） |
| `post-deploy-check.sh` | install/update 后严格门禁 |
| `smoke-test.sh` | 生产快速烟测（默认走 nginx `http://127.0.0.1`，可用 `SMOKE_BASE_URL` 覆盖） |
| `validate-bundles.sh` | Skill bundle 完整性 |
| `sync-bundles.sh` | 只补 bundles，不动 DB |
| `prepare-reranker-offline-assets.sh` | 生成源码/venv 部署用的 FlagEmbedding wheelhouse + BGE 模型补充包 |
| `install-reranker-offline-assets.sh` | 在无网源码/venv 主机安装上述补充包并校验模型 |

#### 仅源码仓库可用（不进 release 包）

下列脚本不在发布包里，运维如需使用要从源码仓库 scp 过来：

| 脚本 | 职责 |
|---|---|
| `build.sh` | 构建离线发布包（构建机用） |
| `build-skill-runtime.sh` | 单独构建 sandbox 镜像 |
| `restore_missing_upload.py` | 单文件恢复 |
| `migrate_storage_root.py` | Storage 2A 早期迁移工具，新装机器不需要 |
| `init_qdrant.py` | Qdrant collection 维护 / 重建 |
| `cleanup_storage_legacy.py` | 清理 legacy 存储记录（需维护窗口） |
| `scan_storage_integrity.py` | 扫描 storage 孤儿/缺失文件 |
| `export_seed.py` / `import_seed.py` | 跨环境种子数据迁移 |

### 11.3 状态文件（`.deploy/`）

| 文件 | 内容 |
|---|---|
| `current_release.json` | 当前部署版本元数据（sha / branch / image_tag / deployed_at / features） |
| `previous_release.json` | 上一成功版本元数据 + 对应 backup_dir，供 rollback 用 |
| `last_backup_path.txt` | 最近一次成功备份的路径 |

**不要手动修改这些文件。** 它们由 `deploy.sh` 严格维护，乱改会让 rollback 拿到错误备份。

### 11.4 关联文档

| 文档 | 用途 | 现状 |
|---|---|---|
| `docs/DEPLOYMENT_UBUNTU.md` | Ubuntu 平台特定步骤 | ⚠️ 历史文档，停留在早期 `deploy.sh deploy` 时代，待更新 |
| `docs/DEPLOYMENT_REHEARSAL.md` | 部署演练剧本 | ⚠️ 历史文档，待更新 |
| `docs/deployment-seed-guide.md` | 跨环境种子数据导入/导出 | ⚠️ 历史文档，仍提及 `admin/admin123` 默认凭据，待更新 |
| `.env.production.template` | 完整 env 变量清单 | 当前 |
| `00_READ_FIRST_FOR_CODER_CLAUDE.md` | 开发者侧总览 | 当前 |

**本手册（DEPLOYMENT.md）是生产部署的唯一权威。** 上述历史文档与本手册冲突时，**以本手册为准**。计划在下个迭代统一更新或归并历史文档。

### 11.5 首发不包含

本套流程**不包含**以下能力，如有需要单独规划：

- `nsjail` sandbox（默认 Docker sandbox，性能足够；只在 sandbox 启动延迟成为瓶颈时才考虑切 nsjail）
- TLS 自动签发（自行加 Caddy / Traefik / 云负载均衡器）
- 蓝绿部署 / 双机高可用
- Prometheus / Grafana 监控告警平台
- 容器非 root 运行（backend Dockerfile 未设 `USER`）

---

## 12. 应急联系与升级路径速查

- **严重故障（DB 损坏 / storage 丢失 / acceptance gate 一直失败）**：
  1. `./scripts/deploy.sh status` — 看当前状态机
  2. `ls -t backups/ | head -3` — 找最近 3 份备份
  3. 决策 rollback：`./scripts/deploy.sh rollback`
  4. rollback 也失败 → 4.2 节手工恢复路径
- **配置类问题**：先 `./scripts/healthcheck.sh --env .env.production` 看哪一项 FAIL
- **容器异常**：`docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=200 <service>`
- **磁盘 / 内存**：6.7 / 6.8 节 runbook
