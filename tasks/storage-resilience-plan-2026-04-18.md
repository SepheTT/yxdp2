# 用户上传文件"丢失"事故复盘 + 生产防线 Plan

**日期**：2026-04-18
**触发事件**：dev 环境发现用户之前上传的病历 PDF（`山东省_济南市儿童医院_1223249_20260131.pdf`，file_id=`47e4f527-c603-4544-a5f9-c334ca6da3d7`）在 UI 丢失；DB 里 3 条 active 记录 `storage_status=available`、`lifecycle_status=active`，但盘上真实不存在。
**目的**：同类事故在生产发生将是重大事故（证据链断裂、审计失效）。本 plan **不是**临时修复今天的 dev 数据，而是排查系统性漏洞 + 落生产防线。

---

## 1. 事实（可复现查证的）

### 1.1 DB 状态（files 表）
```
file_id                               | original_name       | storage_backend | storage_key                              | stored_path                                                         | lifecycle | storage_status
47e4f527-c603-4544-a5f9-c334ca6da3d7  | 山东省...20260131.pdf | local          | uploads/47e4f527-c603-4544-a5f9-c334ca6da3d7.pdf | /Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage/uploads/47e4f527-c603-4544-a5f9-c334ca6da3d7.pdf | active  | available
c721f8ad-74ce-4016-a0f0-a469b9734d7e  | 山东省...20260131.pdf | local          | uploads/c721f8ad-...pdf                  | /Users/ryan/.../storage/uploads/c721f8ad-...pdf                    | deleted | available
3f96490d-d27a-4731-b33e-1327c197a0e3  | 山东省...20260131.pdf | local          | uploads/3f96490d-...pdf                  | /Users/ryan/.../storage/uploads/3f96490d-...pdf                    | active  | available
```

**观察 1**：`stored_path` 是 **host 绝对路径**（`/Users/ryan/...`）。这意味着上传时 backend 是**本地 venv 跑的**，不在 docker 里（docker 里 container 路径是 `/data/storage/uploads/...`）。

### 1.2 文件系统状态
- **host `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage/` 整个 `uploads/` 子目录不存在**（`ls storage/` 只有 app.db、artifacts、backend.log、bundles、local.db、mcp、parsed、reports、sandbox_staged）
- **docker named volume `yxdp2_storage_data` 里 `uploads/` 存在**，但只有 7 个 `.md` 文件，**无一个 `.pdf`**
- 两处都搜不到 `47e4f527` / `c721f8ad` / `3f96490d` 任何一个 UUID

### 1.3 应用代码排除（不是 app bug 删的）
1. **`upload_service.cleanup_stale_uploads`**（backend/app/services/upload_service.py:544）
   - Phase 1 只删 `.upload_*.part` 临时文件
   - Phase 2 只删 "UUID 命名 + DB 里无 `storage_key` 或 `stored_path` 匹配"的孤儿文件
   - 目标 3 个文件 DB 里 `storage_key='uploads/<uuid>.pdf'` 跟 cleanup 算的 `f"uploads/{p.name}"` 一致，**不会被误删**
   - 且只删单文件（`p.unlink()`），**不删目录**
2. **`_cleanup_finalized`**（line 201, 240）：仅在上传事务 rollback 时触发；目标记录 DB 里都是 active，说明 INSERT 成功了，**不会触发**
3. **Dockerfile 不 rm storage**：grep 过所有 Dockerfile、scripts、Makefile、entrypoint，**无任何 `rm -rf storage` / `rm -rf uploads` 指令**
4. **没有定时任务清 uploads**：arq worker / scheduler / janitor 代码都没有"按时间清 uploads 目录"的逻辑

### 1.4 推断（无直接证据，但指向性强）
**盘被操作层面清理了**，最可能的三条路径：
1. `git clean -fdx` — `.gitignore:39` 有 `storage/uploads/*`，git clean -fdx 会删整个 uploads/ 目录（里面全是 ignored 文件 → git clean 视为孤儿）
2. 手动 `rm -rf storage/uploads/`
3. docker compose 切换/迁移时某一步清了 host 侧的 `./storage/uploads`

---

## 2. 系统性漏洞（真正要修的）

本次不是 bug，而是**没有防御**。**即使这次是人为操作**，生产必然会再遇到：磁盘故障、volume 意外重建、迁移、误操作。系统必须做到"**盘被清 → 系统能检测 → 有审计 trail → 可以恢复**"。

当前状态：
- ❌ 盘被清，DB 不感知（`storage_status` 仍然 `available`）
- ❌ UI 照常展示"文件可用"，用户点进去才报 404
- ❌ 没有盘-DB 对账机制
- ❌ 没有冷备（local backend + bind mount，丢了就是丢了）
- ❌ `.gitignore` 设计导致 `git clean -fdx` 能一锅端用户数据

---

## 3. 提议的 4 道防线

### 防线 1 — 启动时盘-DB 对账（**代码改动，马上做**）

**现状**：`main.py` lifespan 跑 `cleanup_stale_uploads`（只清盘上孤儿 → DB），缺**反向对账**（DB → 盘）。

**改动**：
- 新增 `backend/app/services/upload_service.py::reconcile_db_against_disk()` 
- 在 `main.py` lifespan `cleanup_stale_uploads()` 调用**之后**跑
- 逻辑：
  ```python
  def reconcile_db_against_disk() -> None:
      """批量扫 files 表中 active + available 的本地文件，
      盘上不存在 → storage_status='missing'，记录 storage_missing_detected_at。
      不删 DB 记录（保留审计）；UI 侧看 storage_status 决定是否展示。
      """
      for batch of files where
          lifecycle_status='active'
          AND storage_status='available'
          AND storage_backend='local':
          path = normalize_stored_path(row.stored_path or
                                       f"{storage_root}/{row.storage_key}")
          if not Path(path).exists():
              UPDATE files SET storage_status='missing',
                               storage_missing_detected_at=now()
              WHERE file_id=...
              logger.warning("reconcile: file missing on disk", file_id=...)
  ```

**设计细节**：
- 使用 `normalize_stored_path`（已有 helper at config.py:494）跨环境处理绝对路径
- 批处理（例如每批 500 条）避免大表阻塞启动
- 用 advisory lock（`backend/app/core/advisory_locks.py`）防并发多个 backend 实例同时跑
- 记录 missing 但**不删 DB 记录**，保留 file_id / original_name / sha256 供后续恢复查证
- **Async 触发点**：除了启动时，还可以加"每次读文件 FileNotFoundError → 立即置 missing"的 middleware（防线 1.5）

**影响范围**：
- 所有本地存储（`storage_backend='local'`）的 files 记录
- 对远程存储记录（`storage_backend='s3'` 等）不操作
- UI 层需要读 `storage_status` 决定是否展示 + 给用户明确提示"此文件已丢失"

**单元测试**：
- 盘在 + DB 在 → `storage_status` 不变
- 盘不在 + DB 在 → 置 `missing`
- 盘在 + DB 不在 → 走 Phase 2 cleanup（已有）
- 批大小边界 / advisory lock 竞争测试

**预计工作量**：3-4h 编码 + 测试

---

### 防线 2 — 生产存储配置硬化

**现状（`docker-compose.yml`）**：
```yaml
backend:
  environment:
    STORAGE_ROOT: /data/storage
  volumes:
    - ./storage:/data/storage  # bind mount to host
```

**风险**：bind mount 让 host 上任何人（包括 `git clean`）能删 `./storage/uploads`。

**生产要做的**（`docker-compose.prod.yml` 已存在，需检视）：

**选项 A（最小改动）**：生产用 named volume
```yaml
services:
  backend:
    volumes:
      - storage_data:/data/storage  # not bind mount

volumes:
  storage_data:
    driver: local
    driver_opts:
      type: none
      device: /var/yxdp2/storage  # explicit mount path, off the repo
      o: bind
```
pros：文件在 `/var/yxdp2/storage`，**不在 git repo 里**，不受 git clean 影响
cons：还是 local FS，磁盘故障还是会丢

**选项 B（推荐长期）**：对象存储（S3 / OSS / MinIO）
- 加 `storage_backend='s3'` 写盘路径（files 表已支持此字段）
- 上传走 `boto3 put_object`，读走 `get_object`
- `storage_key` 就是 S3 key
- 开冷备复制（cross-region / versioning）

**工作量估算**：
- 选项 A：1-2h 改 compose + 运维 runbook + 迁移文档
- 选项 B：1-2 天（加 S3 backend、迁移脚本、冷备策略）

**决策点（要 codex 看）**：生产拍板选 A 还是 B？如果选 B，上线时间线？

---

### 防线 3 — `.gitignore` 脆弱点消除

**当前 `.gitignore`（line 39）**：
```
storage/uploads/*
```

**脆弱点**：`git clean -fdx` 会把整个 `storage/uploads/` 目录删光（里面全是 ignored 文件，git 视为可清理的孤儿目录）。

**改法（二选一）**：

**选项 A**：保留当前布局，加 `.gitkeep` + 硬约束
```
storage/uploads/*
!storage/uploads/.gitkeep
```
加一个 `storage/uploads/.gitkeep` 文件（tracked），保证目录始终存在。但**仍然阻止不了 `git clean -fdx` 删目录内文件**（只是保目录在）。

**选项 B（推荐）**：storage 目录整体移出 repo
- dev：`./storage` → `$HOME/.local/share/yxdp2/storage` 或 `./var/storage`（repo 外）
- prod：`/var/yxdp2/storage`
- config.py:283 的 `default_storage_root` 改成 **不是 repo 内子目录**（通过 env `STORAGE_ROOT` 显式指定）
- CI/CD、dev README 同步更新
- 彻底消灭"git 能误删用户文件"的类别

**工作量**：选项 A 30min；选项 B 半天（config 改动、文档、迁移指南）

**兼容性**：
- 现有 DB 里 stored_path 用 `/Users/ryan/.../yxdp2/storage/...`（repo 内路径）。迁移需要 backend 启动时检测 **旧 stored_path 指向 repo 内路径**，如果盘上不存在、但迁移后新路径存在 → 更新 stored_path 到新位置
- `normalize_stored_path` 用 `/storage/` 作 anchor，新旧路径都能 rebase 成功，读路径层无感

---

### 防线 4 — 内容 sha256 抽样对账（可选，生产加）

INSERT files 时 DB 里已经存了 `file_sha256`（upload_service.py:223）。**现在没地方用它做 integrity check**。

**改动**：
- 新 worker task：`verify_storage_integrity_sample(n=100)`
- 每天跑一次，随机抽 100 条 active + available 记录
- 对盘上的文件重算 sha256，跟 DB 对比
- 不一致 → `storage_status='corrupted'` + 告警
- 目标：检测"**盘上文件在，但内容被改/半写入了**"的情况（bind mount 下尤其需要）

**不阻塞启动**，纯 async 对账。

**工作量**：2-3h 编码 + 测试

---

## 4. 实施顺序

| 优先级 | 防线 | 原因 | 预计 |
|-------|------|------|------|
| P0 | 防线 1（启动对账 + storage_status='missing'）| 代码改动，立刻消除"UI 说有文件点进去 404"的体验；为后续所有自愈提供入口 | 半天 |
| P1 | 防线 3 选项 B（storage 移出 repo）| 消除 `git clean` 事故类别；dev 也立即受益 | 半天 |
| P1 | 防线 2 选项 A（prod named volume）| 生产运维配置，低成本；能等选项 B 成熟再升级 | 1-2h |
| P2 | 防线 2 选项 B（对象存储）| 彻底解决本地 FS 脆弱性，但改动大 | 1-2 天 |
| P3 | 防线 4（sha256 抽样）| 锦上添花，侦测 corruption 边缘 case | 2-3h |

---

## 5. 爆炸半径

| 改动 | 影响范围 | 风险 |
|-----|---------|------|
| 防线 1 | 所有 `storage_backend='local'` 的 active 记录；启动多加 ~1s | 低。不删 DB 记录，只 UPDATE `storage_status` |
| 防线 2 选项 A | 生产 docker compose | 低，配置变更。但迁移期间要有 "把 host 上 `./storage` 内容拷到 `/var/yxdp2/storage`" 步骤，小心别漏文件 |
| 防线 3 选项 B | `config.py::default_storage_root` + dev/prod 环境配置 + 迁移 | 中。迁移过程文件移动要做好 checksum 对账 |
| 防线 4 | 每日 async 抽样 worker | 低。对线上性能可忽略 |

---

## 6. 待 codex / user 评审的决策点

1. **防线 2 到底选 A（named volume）还是 B（S3 对象存储）？**
   - 生产数据量规模是多少？每天多少上传？
   - 合规是否要求对象存储 + 版本控制 + 异地冷备？
2. **防线 3 选项 B（storage 移出 repo）会牵动 dev onboarding**
   - 是否接受 dev 本地需要额外 env 配置？
   - 还是先做选项 A（保留当前布局 + `.gitkeep`），选项 B 延后？
3. **历史 stored_path 绝对路径**的问题：
   - 本次丢失的 3 条记录 stored_path 是 host 路径。如果未来生产切换到对象存储，怎么迁移这种"stored_path 指向本地文件 + 真实文件已丢失"的记录？
   - 防线 1 会标 `missing`，但后续要不要提供 "用户重新上传 → DB 记录恢复（复用 file_id）"的自愈流程？
4. **防线 1 的 reconcile 触发时机**：
   - 启动时扫一遍（我当前建议）
   - 还是 periodic worker（定时 reconcile）
   - 还是读文件 on-demand 检测（FileNotFoundError 中间件）？
   - 三者不互斥但复杂度递增。先做启动，观察够不够？

---

## 7. 不做的事（本 plan 明确排除）

- 不去恢复 dev 环境这 3 条丢失记录（找不回了）
- 不改应用层 upload / read 流程的核心代码
- 不加任何 feature flag 控制新行为（全量开启）
- 不动前端（前端已经有 `storage_status` 字段用法，只要 UI 识别 `missing` 就行，改动另起 PR）
- 不处理 cross-region 灾备（超出 scope）

---

## 8. Rollback

| 防线 | Rollback 方式 |
|-----|---------------|
| 防线 1 | 不调用 `reconcile_db_against_disk`，单独删 `main.py` 里新加的一行即可。已被标 `missing` 的记录不自动恢复，需 SQL UPDATE 回 `available` |
| 防线 2 选项 A | 改回 `./storage:/data/storage` bind mount。迁移的数据要从 named volume 拷回 host |
| 防线 3 选项 B | 恢复 `default_storage_root=repo_root/storage`，把数据从 repo 外拷回 |
| 防线 4 | 关掉 cron |

---

## 9. 开场模板（给 codex 评审）

```
请评审 tasks/storage-resilience-plan-2026-04-18.md。

重点关注：
1. 防线 1 的 reconcile 逻辑在跨环境（host 路径 vs container 路径）
   下是否真的 robust？是否有 race condition？
2. 防线 2/3 的生产选型建议合不合理？有没有漏掉的 tradeoff？
3. 防线 4 的 sha256 抽样对性能影响评估是否足够？
4. 还有哪些"类别事故"我没列入防线？
```
