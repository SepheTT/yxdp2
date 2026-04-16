# MedAI OS 生产环境部署 — Seed 数据导入指南

本文档指导部署人员将开发环境的技能、知识库和基础配置导入到全新的生产环境。

---

## 一、开发者操作（导出 Seed 包）

### 前置条件

- 开发环境的所有服务正在运行（docker-compose up -d）
- Skills、KB 文档等数据状态正确

### 导出步骤

在项目根目录执行：

```bash
cd /path/to/yxdp2

# 1. 复制导出脚本到 backend 容器并运行
docker cp scripts/export_seed.py yxdp2-backend-1:/app/export_seed.py && \
docker exec yxdp2-backend-1 python /app/export_seed.py

# 2. 查看输出的包文件名（注意日期时间）
docker exec yxdp2-backend-1 ls /deploy-seed/

# 3. 把包从容器复制到本地
mkdir -p deploy-seed
docker cp yxdp2-backend-1:/deploy-seed/seed-package-XXXX.tar.gz ./deploy-seed/
#                                       ^^^^^^^^^^^^ 替换为实际文件名
```

输出示例：
```
deploy-seed/seed-package-20260329-1430.tar.gz
```

### 交付给部署同事的文件

| 文件 | 说明 |
|------|------|
| `seed-package-XXXX.tar.gz` | Seed 数据包（含数据库记录 + 文件） |
| `scripts/import_seed.py` | 导入脚本 |
| `scripts/reindex_kb.py` | KB 重建索引脚本 |
| `scripts/healthcheck.sh` | 健康检查脚本 |
| 本文档 | 操作指南 |

> 提示：`import_seed.py`、`reindex_kb.py`、`healthcheck.sh` 已包含在代码仓库中，部署同事拉取代码即可获得。只需额外传递 seed-package tar.gz 包。

---

## 二、部署人员操作（导入 Seed 包）

### 完整操作流程

按以下顺序执行，**不要跳步**。

---

### 步骤 1：准备环境

确保以下组件已安装：
- Docker + Docker Compose
- Python 3.9+（或使用容器内的 Python）
- 项目代码已拉取到服务器

```bash
# 拉取代码
git clone <repo-url> /opt/yxdp2
cd /opt/yxdp2
```

### 步骤 2：配置环境变量

复制并编辑 `.env` 文件：

```bash
cp .env.example .env
vi .env
```

**必须配置的变量：**

```env
# 数据库
PG_DSN=postgresql://postgres:你的密码@postgres:5432/pharmacy_review

# Redis
REDIS_URL=redis://redis:6379

# Qdrant
QDRANT_URL=http://qdrant:6333

# LLM API（必须配置，否则 AI 功能不可用）
LLM_API_BASE=https://your-llm-api.com/v1
LLM_API_KEY=your-api-key
LLM_MODEL_NAME=your-model-name

# Embedding API
EMBEDDING_API_BASE=https://your-embedding-api.com/v1
EMBEDDING_API_KEY=your-embedding-key
EMBEDDING_MODEL_NAME=bge-m3

# 存储路径（Docker 容器内的绝对路径）
STORAGE_ROOT=/data/storage

# 宿主机上 STORAGE_ROOT 的绝对路径（Docker 挂载需要）
SANDBOX_HOST_STORAGE_ROOT=/opt/yxdp2/storage

# 安全：生产环境必须关闭
AUTH_DEBUG_MODE=false

# CORS：改为实际域名
CORS_ALLOW_ORIGINS=https://your-domain.com

# 功能开关（按需开启）
FEATURE_CHAT=true
FEATURE_SKILL_MARKET=true
FEATURE_SKILL_STUDIO=true
FEATURE_MCP=true
MCP_HMAC_SECRET=（生成一个：openssl rand -hex 32）
```

### 步骤 3：启动基础设施

```bash
# 启动数据库、Redis、Qdrant
docker-compose up -d postgres redis qdrant

# 等待数据库就绪（约 5-10 秒）
sleep 10

# 验证
docker-compose exec postgres pg_isready
docker-compose exec redis redis-cli ping
```

### 步骤 4：启动 Backend（自动建表）

```bash
# 启动 backend（会自动执行 init_db，创建所有表）
docker-compose up -d backend

# 查看日志确认启动成功
docker-compose logs backend | tail -20
# 应看到 "Application startup complete"
```

### 步骤 5：导入 Seed 数据

将 `seed-package-XXXX.tar.gz` 上传到服务器。

```bash
# 进入 backend 目录
cd /opt/yxdp2/backend

# 激活 Python 环境（如果用的是本地 Python）
source .venv/bin/activate

# 查看包内容（可选，确认数据量）
python ../scripts/import_seed.py --package /path/to/seed-package-XXXX.tar.gz --dry-run

# 正式导入
python ../scripts/import_seed.py --package /path/to/seed-package-XXXX.tar.gz
```

**如果是在 Docker 容器中操作：**

```bash
# 将 tar.gz 包复制到容器可访问的位置
cp /path/to/seed-package-XXXX.tar.gz /opt/yxdp2/

# 在容器内执行
docker-compose exec backend python /app/scripts/import_seed.py \
  --package /app/seed-package-XXXX.tar.gz
```

> 注：如果 scripts 目录没有挂载到容器内，需要先将脚本复制进去，或在宿主机直接用 Python 运行（需要连接容器内的 PG）。

导入成功后会显示：
```
Import complete!

Next steps:
  1. Start all services: docker-compose up -d
  2. Run KB reindex: python scripts/reindex_kb.py
  3. Verify: bash scripts/healthcheck.sh
```

### 步骤 6：初始化 Qdrant 向量数据库

Qdrant 需要创建 collection 并匹配正确的 embedding 维度。脚本会自动探测实际维度：

```bash
# 将脚本复制到容器并执行
docker cp scripts/init_qdrant.py <backend-container>:/tmp/init_qdrant.py
docker exec <backend-container> python /tmp/init_qdrant.py
```

脚本会自动：
- 连接 embedding API 探测实际向量维度
- 如果 collection 不存在则创建
- 如果 collection 维度不匹配则重建（并提示更新 EMBEDDING_DIM 配置）
- 清理可能损坏的 ARQ 队列 key

> 如果 EMBEDDING_DIM 配置与实际模型维度不一致，脚本会打印警告，请按提示更新 `.env` 文件并重启服务。

### 步骤 7：构建 Sandbox 镜像

技能执行需要 sandbox Docker 镜像：

```bash
cd /opt/yxdp2
docker build -f Dockerfile.sandbox -t skill-runtime:latest .
```

### 步骤 8：启动所有服务

```bash
docker-compose up -d
```

确认所有容器运行正常：
```bash
docker-compose ps
```

应看到以下服务全部 running/healthy：
- postgres
- redis
- qdrant
- backend
- frontend
- worker
- kb-worker
- scheduled-worker
- scheduler

### 步骤 9：触发 KB 重建索引

```bash
cd /opt/yxdp2/backend
source .venv/bin/activate
python ../scripts/reindex_kb.py
```

脚本会将所有待处理的 KB 文档入队，kb-worker 会自动消费并完成解析和索引。

**监控索引进度：**
```bash
docker-compose logs -f kb-worker
```

> KB 文档较多时，索引可能需要 5-30 分钟。在索引完成前，知识库检索功能可能返回不完整的结果。

### 步骤 10：健康检查

```bash
cd /opt/yxdp2
bash scripts/healthcheck.sh
```

检查所有项均为 `[PASS]` 或可接受的 `[WARN]`。如果有 `[FAIL]`，按提示修复。

### 步骤 11：验证功能

1. 访问前端页面（`https://your-domain.com`）
2. 使用 admin 账户登录（默认：admin / admin123，如果你导出了自定义密码则使用自定义密码）
3. 检查以下功能：
   - **技能管理**：所有技能显示且状态正确
   - **技能市场**：listing 正常展示，可安装
   - **知识库**：文档列表正常（索引完成后可检索）
   - **AI 对话**：能正常对话并调用技能
   - **Skill 执行**：随便跑一个 skill 确认 sandbox 正常

---

## 三、常见问题

### Q1: 导入时报 "connection refused"
数据库未启动。确认 `docker-compose up -d postgres` 已执行，且 PG_DSN 中的地址和端口正确。

### Q2: KB 索引一直不动
检查 kb-worker 是否在运行：`docker-compose ps kb-worker`。
检查 Redis 是否可达：`docker-compose exec redis redis-cli ping`。

### Q3: Skill 执行报 "sandbox image not found"
忘记构建 sandbox 镜像。执行：`docker build -f Dockerfile.sandbox -t skill-runtime:latest .`

### Q4: 前端页面空白 / 502
检查 frontend 容器日志：`docker-compose logs frontend`。
检查 backend 是否 healthy：`curl http://127.0.0.1:8000/health`。

### Q5: 导入后技能市场是空的
检查 skill_market_listings 是否导入：
```sql
docker-compose exec postgres psql -U postgres -d pharmacy_review \
  -c "SELECT count(*) FROM skill_market_listings WHERE status = 'published'"
```

### Q6: 用户登录失败
确认 admin 用户已导入：
```sql
docker-compose exec postgres psql -U postgres -d pharmacy_review \
  -c "SELECT username, role FROM users WHERE role = 'admin'"
```

### Q7: 想要重新导入（覆盖）
加 `--force` 参数：
```bash
python ../scripts/import_seed.py --package /path/to/seed-package.tar.gz --force
```

---

## 四、导入内容清单

| 数据 | 说明 | 导入行为 |
|------|------|---------|
| Admin 用户 | 管理员账户（含密码哈希） | upsert（已存在则跳过或覆盖） |
| 部门 | 部门结构 | upsert |
| 系统设置 | PDF 解析策略、LLM 模型等 | upsert |
| Skills | 技能定义 | 按 skill_id 去重 |
| Skill Versions | 已发布的版本（含 DSL、策略） | 按 version_id 去重 |
| Skill Bundles | 脚本文件（Python/Node.js） | 复制到 storage/bundles/ |
| Market Listings | 市场上架信息 | 按 listing_id 去重 |
| Skill Installs | 用户安装记录 | 仅导入已有用户的安装 |
| KB 文档 | 知识库文档元数据 | 按 doc_id 去重 |
| KB 原文件 | PDF/docx 等原始文件 | 复制到 storage/uploads/ |
| KB 绑定 | 技能与知识库的绑定关系 | 仅导入两端都存在的绑定 |

**不导入的数据：**
- 运行历史（general_runs）
- 聊天记录（chat_sessions / chat_messages）
- KB 切分数据（kb_chunks / retrieval_chunks）— 由 reindex_kb.py 重建
- Qdrant 向量 — 由 kb-worker 重建
