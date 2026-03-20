# KB PDF 解析引擎升级方案（修订版）：OpenDataLoader + GLM-OCR

> 状态：**修订版 v17（待 PoC 后冻结）** — 主链路已收口，经 12 轮 Codex 评审
> 更新时间：2026-03-20

---

## 1. 目标与范围

本次升级**只替换知识库（KB）上传链路中的 PDF 解析实现**，不改动以下范围：

- 非 PDF 文档（`.doc/.docx/.txt/.md/.rtf`）继续走现有 `parse_document()`
- 非 KB 场景对 `parse_document()` 的调用保持不变，例如文件预览、其他图节点、脚本工具
- 不做历史文档的自动批量重解析；历史文档先保留 legacy 路由

**受影响的上传入口**（两条都创建 `kb_documents` 并入队 `index_kb_document`，必须同步改造）：

| 入口 | 路由 | 现有创建方式 | 现有入队方式 |
|------|------|-------------|-------------|
| KB 页面上传 | `POST /api/v1/kb/documents` | `create_kb_document_async()` | 内部 enqueue + 同步 fallback |
| Library 上传 | `POST /api/v1/library/files/upload` | `create_pending_kb_document()` + `enqueue_library_ingest()` | commit-then-enqueue + 同步 fallback |

两条入口的改造规则完全一致：写 `parse_strategy`、走 `arq:kb_ingest` 队列、删除同步 fallback。

目标是为 KB 的 PDF 文档提供两条可控链路：

| 链路 | 用途 | 默认 | 特点 |
|------|------|------|------|
| `opendataloader` | 本地结构化 OCR/版面解析 | 是 | 离线、本地部署、成本低、适合常规 PDF |
| `vlm_ocr` | 远程多模态 OCR | 否 | 付费、慢、对极端扫描件更强 |

本次方案**不再把“当前全局设置”直接作为执行时真相**。真正执行哪个引擎，由每个文档自己的 `parse_strategy` 决定。

---

## 2. 核心契约（先冻结语义）

### 2.1 数据语义

| 字段/概念 | 定义 | 取值 |
|----------|------|------|
| `parse_status` | 解析生命周期状态 | `pending` / `running` / `success` / `failed` |
| `index_status` | 索引生命周期状态 | `pending` / `queued` / `running` / `success` / `failed` |
| `parse_strategy` | 文档实际使用的 PDF 解析策略；只对 PDF 有意义 | `legacy` / `opendataloader` / `vlm_ocr` / `NULL` |
| `parse_sources_json` | 实际解析来源明细，用于审计和兼容旧数据 | 例如 `["legacy","ocrmypdf"]`、`["opendataloader"]`、`["vlm_ocr"]` |
| `kb_default_pdf_parse_strategy` | 管理员配置的“新上传 PDF 默认策略” | `opendataloader` / `vlm_ocr` |

约束如下：

- `parse_status` 不再承载“用了哪个引擎”的语义，只表示状态
- `parse_strategy` 是 PDF 文档的**执行真相**，在文档创建时写入，后续 worker 和重解析都只读这个字段
- 非 PDF 文档 `parse_strategy = NULL`，继续走现有 `parse_document()`
- 历史 PDF 文档回填为 `parse_strategy = 'legacy'`
- 现网兼容：当前库里可能仍存在 `success_docling`、`success_textlayer_ocrmypdf`、`success_paddle_ocr` 等复合 `parse_status`；新契约生效前必须先把它们归一化成纯状态 + `parse_sources_json`

### 2.2 全局设置与文档策略的关系

- 管理员在 KB 页面修改“默认 PDF 解析引擎”，只影响**之后新上传的 PDF**
- 已存在文档的 `parse_strategy` 不会因为全局设置变化而自动变更
- `POST /api/v1/kb/documents/{doc_id}/reparse` 默认按该文档自身的 `parse_strategy` 重解析
- 本期**不提供**“重解析时强制改用当前默认引擎”的按钮，避免语义混乱；如需迁移旧文档，使用单独脚本/后续管理动作

### 2.3 失败与 fallback 规则

- 选中 `opendataloader` 后，如果 ODL 不可用、超时或返回空结果，则该次任务 `parse_status = failed`
- 选中 `vlm_ocr` 后，如果 API 不可用、超过页数上限、全部页识别失败，则该次任务 `parse_status = failed`
- **不做静默跨引擎 fallback**，不能因为主引擎失败就偷偷改走 `legacy` 或另一条链路

### 2.4 投递语义与入队失败契约（冻结）

#### 跨系统投递模型：commit-then-enqueue + repair

PG 和 Redis 是两个独立系统，无法真正原子提交。把 enqueue 放在 PG commit 之前会导致"worker 先消费、行还没提交"的可见性竞态（现有 `enqueue_library_ingest()` L36 的注释就明确说了"commits so the ARQ worker can see the row"）。

**冻结唯一方案：commit-then-enqueue + startup repair**

三种入队场景的状态写入各不相同：

| 场景 | COMMIT 前写入的状态 | enqueue 失败回写 |
|------|-------------------|-----------------|
| **新上传** | `parse_status='pending', index_status='queued'` | `parse_status='failed', index_status='failed'` |
| **reparse** | `parse_status='pending'`（**不碰** `index_status`/`is_searchable`） | 恢复旧 `parse_status`（index_status 未被改过，不需要恢复） |
| **reindex** | `index_status='queued'`（**不碰** `parse_status`） | 恢复旧 `index_status` |

通用流程（以 reparse 为例）：

```text
1. 保存旧状态 + 生成预生成唯一 job_id
2. UPDATE kb_documents SET parse_status='pending', active_job_id=job_id
3. COMMIT  ← 先让行对 worker 可见
4. enqueue ARQ job（用同一 _job_id）
5. enqueue 成功 → 正常返回 202
6. enqueue 失败 → 新事务回写旧 parse_status + active_job_id=NULL → 返回 503
```

**故障窗口**：步骤 3 和 4 之间存在极小窗口——DB 已标记 pending 但 job 还没入队。处理方式：

| 故障点 | 处理 |
|--------|------|
| 步骤 4 enqueue 成功 | 正常 |
| 步骤 4 enqueue 失败 | 按上表回写（reparse 恢复旧状态，新上传标记 failed）。返回 503 |
| 步骤 3 之后进程崩溃 | 由 startup repair 处理：通过 `active_job_id` + `Job.status()` 对账发现 job 不存在，重新入队 |

**唯一规则**：

1. KB 解析/索引任务 **不做同步 fallback**
2. enqueue 失败时**不调用** `parse_document()` / `_index_document_chunks()`
3. 现有 `create_kb_document_async()` L420 的同步 fallback 分支**删除**
4. 现有 `enqueue_library_ingest()` L52 的同步 fallback 分支**删除**
5. 所有入队失败统一返回 **503**（新上传和 reparse/reindex 一致）

#### enqueue 失败唯一状态表（冻结）

文档行在 COMMIT 后已持久化。enqueue 失败时**不删除/回滚文档行**，而是回写失败状态：

| 场景 | parse_status | index_status | is_searchable | last_parse_error_text | HTTP 响应 | 响应体包含 doc_id? |
|------|-------------|-------------|---------------|----------------------|-----------|:--:|
| 新上传 enqueue 失败 | **failed** | **failed** | false | "任务队列不可用" | 503 | **是**（用户可在列表看到并手动 reparse）|
| reparse enqueue 失败 | **旧值不变** | **旧值不变** | **旧值不变** | 不变 | 503 | 是 |
| reindex enqueue 失败 | **旧值不变** | **旧值不变** | **旧值不变** | — | 503 | 是 |
| Library 上传 enqueue 失败 | **failed** | **failed** | false | "任务队列不可用" | 逐文件记入 failed[] | 是 |

**关键**：
- 新上传失败后，文档行保留（`parse_status=failed`, `index_status=failed`），用户可在 KB 列表看到并手动 reparse
- reparse/reindex 失败后，文档状态**不变**（旧数据仍可用），用户可重试
- doc_id 始终在响应体中返回，前端可据此展示具体哪个文档失败
- startup repair 通过 `active_job_id` + `Job.status()` 对账发现丢失 job 的文档（§2.4 startup repair），但 enqueue 失败的文档是 `failed` 状态，不会被误 repair

#### startup repair 扩展

##### repair 去重机制（冻结）

不能只靠"超时年龄"判断 job 是否丢失——合法排队任务可能在 Redis 中等超过 10 分钟（max_jobs=2，单任务最坏 17 分钟）。

**冻结方案：预生成唯一 `_job_id` + 先写 DB 再 enqueue**

`kb_documents` 新增字段 `active_job_id VARCHAR`（见 §4.2）。

**消除空窗期的关键**：在 enqueue 之前就生成 job_id 并写入 DB，然后用同一个 `_job_id` 调用 `enqueue_job()`。这样即使 enqueue 后进程崩溃，DB 中的 `active_job_id` 和 Redis 中的 job_id 一定一致。

```python
import uuid

def _generate_job_id(doc_id: str, action: str) -> str:
    """生成 预生成唯一 job ID，用于 DB 和 ARQ 双向对账。"""
    return f"kb:{action}:{doc_id}:{uuid.uuid4().hex[:8]}"
```

**commit-then-enqueue 完整流程**：
```text
1. 生成 job_id = _generate_job_id(doc_id, "parse")
2. UPDATE kb_documents SET ..., active_job_id = job_id
3. COMMIT（DB 先持久化 job_id）
4. enqueue_job(..., _job_id=job_id)
5. enqueue 成功 → 正常返回
6. enqueue 失败 → 新事务回写旧状态 + active_job_id = NULL
```

这样不存在"enqueue 成功但 active_job_id 为空"的窗口——job_id 在 COMMIT 时就已经写入 DB。

**repair 判断逻辑**：
1. 文档处于 pending/queued/running 状态
2. `active_job_id IS NOT NULL` → 调用 `get_ingest_job_state(active_job_id)` 查询 Redis
3. 返回 `queued` 或 `running` → **跳过**
4. 返回 `missing` → 认定为丢失，执行 repair
5. 返回 `unknown`（Redis 不可达）→ **跳过**（不在 Redis 异常时盲目补投）
6. `active_job_id IS NULL`（极端场景：commit 前崩溃）→ 文档应仍为旧状态，不需要 repair

这样不再需要 `status_updated_at` 超时兜底——`active_job_id` 机制本身已闭环。

**get_ingest_job_state() helper 契约（冻结）**：

```python
from enum import Enum

class JobState(str, Enum):
    QUEUED = "queued"      # job 在 Redis 队列中等待执行
    RUNNING = "running"    # job 正在被 worker 执行
    MISSING = "missing"    # job 不在 Redis 中（已完成/过期/从未入队）
    UNKNOWN = "unknown"    # Redis 不可达，无法判断

async def get_ingest_job_state(job_id: str) -> JobState:
    """使用 ARQ 公开 API 查询 job 状态。"""
    try:
        from arq import create_pool
        from arq.connections import RedisSettings
        from arq.jobs import Job
        pool = await create_pool(redis_settings)
        job = Job(job_id, pool)
        status = await job.status()  # ARQ 公开 API：JobStatus enum
        await pool.close()
        if status == status.__class__.queued:
            return JobState.QUEUED
        if status == status.__class__.in_progress:
            return JobState.RUNNING
        # complete / not_found / deferred → treat as done/missing
        return JobState.MISSING
    except Exception:
        return JobState.UNKNOWN
```

**关键决策**：
- 使用 ARQ 的公开 `Job.status()` API，不直接读 Redis 内部 key 格式
- `Job.status()` 返回 `arq.jobs.JobStatus` enum（`queued`/`in_progress`/`complete`/`not_found`/`deferred`）——这是 ARQ 的稳定公开接口
- `UNKNOWN` 时 repair **必须跳过**该文档（不在 Redis 异常时盲目补投）

**PoC 验证要求**（在 Step 0 中一并验证）：
1. 确认当前 `arq` 版本（pyproject.toml: `arq>=0.26.0`）支持 `Job.status()` API
2. 验证 `_job_id` 参数在 `enqueue_job()` 中正确设置后，`Job(job_id, pool).status()` 能返回预期状态
3. 验证 job 完成后 `status()` 返回 `complete` 或 `not_found`（ARQ 的 job 结果默认有 TTL）
4. 如果 ARQ 版本不支持此 API，回退到直接查询 Redis key 并在 plan 中记录具体 key 格式和版本约束

worker 完成/失败时清空 `active_job_id`（设为 NULL）。

##### repair 规则（冻结）

```text
前提：仅对"active_job_id 为空或 job 不在 Redis 中"的文档执行

a. 卡在 pending（commit 后 enqueue 前崩溃）：
   parse_status = 'pending' AND (active_job_id IS NULL OR job not in Redis)
   → 重新入队 index_kb_document

b. 卡在 parse running（解析阶段 worker 崩溃）：
   parse_status = 'running' AND index_status NOT IN ('running') AND (active_job_id IS NULL OR job not in Redis)
   → 回写 parse_status = 'failed', last_parse_error_text = '任务异常中断'
   → 不重新入队（需要用户手动 reparse）

c. 卡在 index running（远端刷新阶段崩溃）：
   index_status = 'running' AND (active_job_id IS NULL OR job not in Redis)
   → 回写 parse_status = 'success'（远端刷新阶段意味着解析+本地替换已成功）
   → 回写 index_status = 'failed', is_searchable = false, active_job_id = NULL
   → 入队 reindex_kb_document
   注意：必须同步把 parse_status 从 'running' 复位为 'success'，否则 _check_doc_ingest_lock() 和 reindex 前置条件都会拒绝后续操作

d. 卡在 index queued（enqueue 后 worker 未消费）：
   index_status = 'queued' AND parse_status NOT IN ('pending','running') AND (active_job_id IS NULL OR job not in Redis)
   → 重新入队 reindex_kb_document
```

**规则 b 和 c 互斥判定**：远端刷新阶段状态是 `parse_status='running' AND index_status='running'`。规则 b 通过 `index_status NOT IN ('running')` 排除此场景，确保只有规则 c 匹配。具体地：
- 解析阶段卡住：`parse_status='running'` + `index_status` 仍是旧值（不是 `running`）→ 命中规则 b
- 远端刷新阶段卡住：`index_status='running'`（不管 parse_status）→ 命中规则 c
- 两者不会同时命中

##### repair 全局互斥（冻结）

backend startup 和 kb-worker startup 可能同时执行 repair。必须保证只有一个进程做 repair，否则会重复补投。

**冻结方案：`pg_try_advisory_lock`**

```python
KB_REPAIR_LOCK_ID = 20260320  # 固定 advisory lock ID

def ensure_kb_chunk_index(conn, *, force=False):
    # 尝试获取全局 repair 锁
    row = fetch_one(conn, "SELECT pg_try_advisory_lock(%s) AS acquired", (KB_REPAIR_LOCK_ID,))
    if not (row and row["acquired"]):
        logger.info("KB repair: another process holds the lock, skipping")
        return 0
    try:
        return _do_repair(conn, force=force)
    finally:
        fetch_one(conn, "SELECT pg_advisory_unlock(%s)", (KB_REPAIR_LOCK_ID,))
```

这样无论多少个进程同时启动，只有一个会执行 repair。

##### repair 触发位置（冻结）

| 触发点 | 执行内容 | 理由 |
|--------|---------|------|
| backend startup（`main.py`） | 尝试获取 advisory lock → 执行规则 a-d | 覆盖所有场景 |
| kb-worker startup（`kb_worker.py`） | 同上（争不到锁则跳过） | kb-worker 是 ingest 主体，最可能崩溃/重启 |
| worker job 异常退出 | `finally` 块清理 `active_job_id` + 回写失败状态 | 防止 steady-state 卡死（不走 repair，直接清理） |
| admin 手动触发 | `POST /api/v1/kb/repair`（admin-only）| Redis 恢复后手动补偿，不需要重启服务 |

**admin 手动 repair API**：

```
POST /api/v1/kb/repair   (require_role("admin"))
```

功能与 startup repair 相同（含 advisory lock），返回 repair 结果摘要。用于 Redis 故障恢复后手动触发。

##### worker job 异常清理（冻结）

`index_kb_document` 和 `reindex_kb_document` 各自有独立的 try/except/finally：

**index_kb_document**（parse + index 全流程）：

```python
async def index_kb_document(ctx, doc_id: str):
    """只接收 doc_id，worker 内部查 DB 取 stored_path + parse_strategy。
    阶段化异常处理：解析失败 vs 索引失败分开回写。"""

    def _execute(did):
        with get_conn() as conn:
            row = fetch_one(conn, """
                SELECT d.parse_strategy, f.stored_path
                FROM kb_documents d JOIN files f ON f.file_id = d.source_file_id
                WHERE d.doc_id = %s""", (did,))

            # ── 阶段 1：解析 ──
            execute(conn, "UPDATE kb_documents SET parse_status = 'running', status_updated_at = NOW() WHERE doc_id = %s", (did,))
            conn.commit()
            try:
                parsed = parse_kb_document(Path(row["stored_path"]), parse_strategy=row["parse_strategy"])
                chunks = _build_document_chunks(did, parsed)
            except Exception as exc:
                # 解析失败：parse_status=failed，index_status/is_searchable 不变
                execute(conn, """UPDATE kb_documents SET parse_status = 'failed',
                    active_job_id = NULL, last_parse_error_text = %s,
                    status_updated_at = NOW() WHERE doc_id = %s""",
                    (str(exc)[:500], did))
                conn.commit()
                raise

            # ── 阶段 2：本地 chunk 替换（savepoint） ──
            # ... _replace_kb_chunk_rows 内 savepoint 保护 ...

            # ── 阶段 3-4：远端刷新 ──
            execute(conn, """UPDATE kb_documents SET parse_status = 'success',
                index_status = 'running', is_searchable = FALSE,
                status_updated_at = NOW() WHERE doc_id = %s""", (did,))
            conn.commit()
            try:
                delete_kb_chunks_by_doc(did)
                index_kb_chunks(new_chunks)
            except Exception as exc:
                # 索引失败：parse_status=success，index_status=failed
                execute(conn, """UPDATE kb_documents SET index_status = 'failed',
                    is_searchable = FALSE, active_job_id = NULL,
                    last_index_error_text = %s,
                    status_updated_at = NOW() WHERE doc_id = %s""",
                    (str(exc)[:500], did))
                conn.commit()
                raise

            # ── 全部成功 ──
            execute(conn, """UPDATE kb_documents SET index_status = 'success',
                is_searchable = TRUE, active_job_id = NULL,
                last_parse_error_text = NULL, last_index_error_text = NULL,
                status_updated_at = NOW() WHERE doc_id = %s""", (did,))
            conn.commit()

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _execute, doc_id)
```

**reindex_kb_document**（index-only，不碰 parse_status）：

```python
async def reindex_kb_document(ctx, doc_id: str):
    """只接收 doc_id，仅执行远端刷新（步骤 3-4），不重新解析。"""

    def _execute(did):
        with get_conn() as conn:
            # 标记开始
            execute(conn, """UPDATE kb_documents SET index_status = 'running',
                is_searchable = FALSE, status_updated_at = NOW() WHERE doc_id = %s""", (did,))
            conn.commit()

            try:
                # 从本地 kb_chunks 读取 → 远端删旧 + 写新
                chunks = fetch_all(conn, "SELECT * FROM kb_chunks WHERE doc_id = %s ORDER BY chunk_order", (did,))
                delete_kb_chunks_by_doc(did)
                index_kb_chunks(chunks)
            except Exception as exc:
                # 索引失败
                execute(conn, """UPDATE kb_documents SET index_status = 'failed',
                    is_searchable = FALSE, active_job_id = NULL,
                    last_index_error_text = %s,
                    status_updated_at = NOW() WHERE doc_id = %s""",
                    (str(exc)[:500], did))
                conn.commit()
                raise

            # 成功
            execute(conn, """UPDATE kb_documents SET index_status = 'success',
                is_searchable = TRUE, active_job_id = NULL,
                last_index_error_text = NULL,
                status_updated_at = NOW() WHERE doc_id = %s""", (did,))
            conn.commit()

    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, _execute, doc_id)
```

**关键**：`reindex_kb_document` **只更新 `index_status`、`last_index_error_text`、`is_searchable`、`active_job_id`**，不碰 `parse_status`（与 index-only 语义一致）。成功时清空 `active_job_id` + `last_index_error_text`。

### 2.5 多文件上传失败契约（冻结）

`POST /kb/documents` 和 `POST /library/files/upload` 都支持批量上传。文件逐个处理时，前几个可能已经成功入队、后一个 enqueue 失败。

**冻结方案：逐文件结果 + partial success**

```text
for each file in uploaded_files:
    1. INSERT kb_documents + COMMIT
    2. enqueue ARQ job
    3. if enqueue fails:
       - 回写该文档 parse_status=failed, last_parse_error_text="任务队列不可用"
       - 将该文件记入 failed[]
       - 继续处理下一个文件（不中断批次）
```

**响应体**：

```json
{
  "doc_ids": ["ok-1", "ok-2"],
  "index_statuses": ["queued", "queued"],
  "failed": [{"doc_id": "fail-1", "file_name": "xxx.pdf", "error": "任务队列不可用"}],
  "partial_success": true
}
```

**规则**：
- 已入队成功的文件**不回滚**（files 行和 kb_documents 行保留）
- 入队失败的文件：kb_documents 行保留但标记 `parse_status=failed`（非孤儿，用户可在列表看到并手动 reparse）
- `failed[]` 中**必须包含 `doc_id`**，前端可据此定位已保留的失败文档
- files 行和磁盘文件**不清理**（`save_uploaded_files()` 已 commit 且已写盘，回滚成本高且无必要——文件本身是有效的，只是入队失败）
- HTTP 状态码：全部成功 → 201；部分失败 → 207 Multi-Status；全部入队失败 → 503
- **Library 入口**同理：`enqueue_library_ingest()` 失败不中断批次，失败文件记入 `result.failed`（含 doc_id）

**HTTP 实现方式（冻结）**：

当前 `ok()` helper 只返回 dict，不设置 HTTP 状态码。上传接口必须用 `JSONResponse` 显式设置：

```python
from fastapi.responses import JSONResponse

# KB 上传
if all_failed:
    return JSONResponse(status_code=503, content=fail("任务队列不可用", code="queue_unavailable"))
elif has_failed:
    return JSONResponse(status_code=207, content=ok({..., "partial_success": True, "failed": [...]}))
else:
    return JSONResponse(status_code=201, content=ok({...}))

# reparse/reindex 入队成功
return JSONResponse(status_code=202, content=ok({...}))

# reparse/reindex 入队失败
return JSONResponse(status_code=503, content=fail("任务队列不可用", code="queue_unavailable"))
```

**503 envelope 唯一契约（冻结）**：

503 使用 `fail()` 而非 `ok()`。不同场景的 body shape：

**单文档接口**（reparse/reindex 入队失败）：
```json
{"success": false, "data": {"doc_id": "xxx"}, "error": {"code": "queue_unavailable", "message": "任务队列不可用"}}
```

**批量上传全部失败**：
```json
{"success": false, "data": {"failed": [{"doc_id": "a", "file_name": "x.pdf", "error": "任务队列不可用"}, ...]}, "error": {"code": "queue_unavailable", "message": "全部入队失败"}}
```

实现：扩展 `fail()` 支持可选 `data` 参数：
```python
def fail(message: str, code: str = "bad_request", data: Any = None) -> dict:
    return {"success": False, "data": data, "error": {"code": code, "message": message}}
```

- 201/207 继续使用 `ok()`
- Library 上传同理

不能只 `return ok(...)` 后期望框架自动设置非 200 状态码。

---

## 3. 架构设计

### 3.1 总体链路

#### 新上传 PDF

**KB 页面上传**（`POST /api/v1/kb/documents`）：

```text
-> 读取默认设置 kb_default_pdf_parse_strategy
-> INSERT kb_documents（写入 parse_strategy, parse_status=pending, index_status=queued）
-> COMMIT（让 worker 可见）
-> enqueue ARQ job: index_kb_document（到 arq:kb_ingest 队列）
-> enqueue 成功 → 返回 201
-> enqueue 失败 → 回写 DB parse_status=failed, index_status=failed + 返回 503（含 doc_id，见 §2.4 状态表）
-> kb-worker 按文档 parse_strategy 解析 → 分块 + 索引 → 更新状态
```

**Library 上传**（`POST /api/v1/library/files/upload`）：

```text
-> save_uploaded_files() → files 行
-> create_pending_kb_document() 写入 parse_strategy（PDF 读默认，非 PDF 写 NULL）
-> COMMIT（让 worker 可见）
-> enqueue_library_ingest() → enqueue 到 arq:kb_ingest 队列
-> enqueue 成功 → 正常返回
-> enqueue 失败 → 回写 DB parse_status=failed, index_status=failed + 记入 failed[]（见 §2.4 状态表）
```

**两条入口统一规则**：不做同步 fallback。enqueue 失败时不调用任何解析函数。

#### 重解析

```text
POST /api/v1/kb/documents/{doc_id}/reparse
  -> 不同步做解析
  -> 只将 parse_status 置为 pending（不改 index_status/is_searchable）
  -> 清空 last_parse_error_text，写入 active_job_id
  -> COMMIT → enqueue ARQ job: index_kb_document
  -> worker 读取该文档已有 parse_strategy
  -> 重新解析 + 替换 chunks + 进入远端刷新 + 更新状态
```

### 3.2 解析路由

新增一个 KB 专用路由层，例如：

`backend/app/parsing/kb_pdf_parser.py`

```python
def parse_kb_document(path: Path, *, parse_strategy: str | None) -> ParseResult:
    if path.suffix.lower() != ".pdf":
        return parse_document(path)

    if parse_strategy == "opendataloader":
        return parse_pdf_with_opendataloader(path)
    if parse_strategy == "vlm_ocr":
        return parse_pdf_with_vlm(path)

    return parse_document(path)  # legacy
```

设计原则：

- KB 的 PDF 解析升级只通过这个入口生效
- 其他代码仍可继续调用 `parse_document()`，不受影响
- `legacy` 直接走现有 `docling_parser.parse_document()`

### 3.3 ODL 与 VLM 的职责边界

- `OpenDataLoader`：**进程内库调用**（`opendataloader_pdf.convert()` 写文件到临时目录，读取后构造 `ParseResult`）。优先作为默认 PDF 解析器
- `GLM-OCR`：逐页渲染 PNG 后调用远程 Vision API，返回每页 Markdown/纯文本，聚合为 `ParseResult`
- downstream 分块逻辑保持复用现有 `chunk_pages()` / `semantic_chunk_pages()`

---

## 4. 后端改动

### 4.1 配置项

在 [config.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/core/config.py) 增加：

```python
# 总开关
kb_pdf_engine_router_enabled: bool      # 默认 true，false 时所有 KB PDF 回退到 legacy

# 默认 PDF 策略（仅新上传 PDF 使用；DB 可覆盖）
pdf_parse_engine_default: str           # "opendataloader" | "vlm_ocr"，默认 "opendataloader"

# OpenDataLoader（进程内库模式，不是 HTTP sidecar）
odl_force_ocr: bool                    # 默认 true
odl_ocr_lang: str                      # 默认 "zh,en"

# VLM OCR
vlm_ocr_enabled: bool                  # 默认 false
vlm_ocr_api_base: str                  # 空则复用 LLM_API_BASE
vlm_ocr_api_key: str                   # 空则复用 LLM_API_KEY
vlm_ocr_model: str                     # 默认 "glm-4v-flash"
vlm_ocr_render_dpi: int                # 默认 200
vlm_ocr_max_pages: int                 # 默认 50（见下方预算计算）
vlm_ocr_timeout_seconds: int           # 单页超时，默认 60
vlm_ocr_concurrency: int               # 默认 3
vlm_ocr_render_max_mb: int             # 单页 PNG 最大 MB，默认 5，超限自动降 DPI
```

环境变量：

```bash
KB_PDF_ENGINE_ROUTER_ENABLED=true
PDF_PARSE_ENGINE_DEFAULT=opendataloader

ODL_FORCE_OCR=true
ODL_OCR_LANG=zh,en

VLM_OCR_ENABLED=false
VLM_OCR_API_BASE=
VLM_OCR_API_KEY=
VLM_OCR_MODEL=glm-4v-flash
VLM_OCR_RENDER_DPI=200
VLM_OCR_MAX_PAGES=50
VLM_OCR_TIMEOUT_SECONDS=60
VLM_OCR_CONCURRENCY=3
VLM_OCR_RENDER_MAX_MB=5
```

规则：

- env 中的 `PDF_PARSE_ENGINE_DEFAULT` 只是**默认值**
- 运行时实际默认策略由数据库 `system_settings` 覆盖；若 DB 无值，再回退 env

### 4.2 数据模型与迁移

#### `kb_documents` 新字段

```sql
ALTER TABLE kb_documents
  ADD COLUMN IF NOT EXISTS parse_strategy VARCHAR,
  ADD COLUMN IF NOT EXISTS last_parse_error_text TEXT,
  ADD COLUMN IF NOT EXISTS last_index_error_text TEXT,
  ADD COLUMN IF NOT EXISTS status_updated_at TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS active_job_id VARCHAR;
```

**`status_updated_at` 规则**：
- **类型**：`TIMESTAMPTZ`
- 每次 `parse_status` 或 `index_status` 变化时更新为 `NOW()`
- **用途**：仅用于审计和观测告警，**不作为 repair 判定依据**（repair 完全依赖 `active_job_id` + Redis 对账，见 §2.4）
- 历史数据回填：`UPDATE kb_documents SET status_updated_at = created_at::timestamptz WHERE status_updated_at IS NULL`

**`active_job_id` 规则**（唯一真相，与 §2.4 一致）：
- 存储预生成的唯一 job ID
- **在 COMMIT 前写入 DB**（不是 enqueue 成功后写入——§2.4 冻结的模型是"先写 DB 再 enqueue"）
- worker 完成/失败时清空（设为 NULL）
- repair 通过查询 Redis 验证 job 是否仍存在（见 §2.4 repair 判断逻辑）
- 历史数据回填为 NULL

字段语义：

- PDF 文档：
  - 历史数据回填为 `legacy`
  - 新上传数据写 `opendataloader` 或 `vlm_ocr`
- 非 PDF 文档：
  - `parse_strategy = NULL`

#### `system_settings` 表

新增一张轻量配置表：

```sql
CREATE TABLE IF NOT EXISTS system_settings (
  setting_key VARCHAR PRIMARY KEY,
  setting_value_json TEXT NOT NULL,
  updated_at VARCHAR NOT NULL,
  updated_by VARCHAR
);
```

本期只使用一个 key：

- `kb_default_pdf_parse_strategy`

#### 历史数据回填

在 [database_pg.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/core/database_pg.py) 的幂等迁移里补充：

1. 新增 `parse_strategy`、`last_parse_error_text`
2. 若历史数据中仍有复合 `parse_status` 且 `parse_sources_json` 为空，先做一次归一化迁移
3. 对历史 PDF 文档回填 `parse_strategy = 'legacy'`；这里必须通过 `source_file_id` 关联 `files` 表判断文件后缀，不能假设 `kb_documents` 自带 `stored_path`
4. 对非 PDF 文档保留 `NULL`
5. 如果 `system_settings` 中没有 `kb_default_pdf_parse_strategy`，初始化为 env 默认值

#### 历史 `parse_status` 归一化

现有代码里 `parse_status` 不是纯状态，可能是以下复合值：

| 历史值 | 迁移后 `parse_status` | 迁移后 `parse_sources_json` |
|--------|------------------------|-----------------------------|
| `success_docling` | `success` | `["docling"]` |
| `success_textlayer_ocrmypdf` | `success` | `["textlayer","ocrmypdf"]` |
| `success_paddle_ocr` | `success` | `["paddleocr"]` |
| `success_placeholder` | `success` | `[]` |

**迁移拆成两步**（顺序不可颠倒）：

**步骤 A：归一化 parse_status（所有复合值→纯状态值）**

对**所有** `parse_status LIKE 'success_%'` 的记录统一归一，**不以 `parse_sources_json IS NULL` 为前提条件**（可能存在 parse_sources_json 已有值但 parse_status 仍是复合值的脏数据）：

```sql
UPDATE kb_documents
SET parse_status = 'success'
WHERE parse_status LIKE 'success_%';
```

已经是纯状态值（`pending/running/success/failed`）的记录不受影响。

**步骤 B：补填 parse_sources_json（仅对缺失记录）**

只在 `parse_sources_json IS NULL` 时回填，不覆盖已存在的审计来源。这一步需要 Python 迁移逻辑（复用 `_decompose_parse_status()` 的拆解规则），因为原始复合值在步骤 A 后已丢失——所以**步骤 B 必须在步骤 A 之前读取原始值**。

**实际执行顺序**：
1. 先用 Python 脚本逐行读取 `parse_status LIKE 'success_%' AND parse_sources_json IS NULL` 的记录
2. 对每条记录用 `_decompose_parse_status()` 拆解，得到 `(normalized_status, sources_list)`
3. 更新 `parse_status = normalized_status, parse_sources_json = json.dumps(sources_list)`
4. 然后再对剩余 `parse_status LIKE 'success_%'`（有 parse_sources_json 但 status 仍复合）的记录单独 `SET parse_status = 'success'`

这样保证：
- 纯状态值不变式 100% 达成
- 有审计来源的记录不被覆盖
- 无审计来源的记录从复合值恢复出来源信息

**`_decompose_parse_status()` 归属**：

当前该 helper 在 `kb_service.py`（service 层）。迁移逻辑在 `database_pg.py`（core 层），直接 import service 会导致循环依赖（`core.database` → `database_pg`，`kb_service` → `core.database`）。

**冻结方案**：将 `_decompose_parse_status()` 下沉到新文件 `backend/app/core/parse_status_util.py`。`kb_service.py` 和 `database_pg.py` 都从 `app.core.parse_status_util` import，消除循环依赖。

**唯一迁移入口**：在 `init_pg_tables()` 中调用 `_migrate_kb_parse_status(conn)`，该函数：
1. 幂等：重复执行无副作用（已是纯状态的跳过，已有 parse_sources_json 的不覆盖）
2. 使用 `app.core.parse_status_util.decompose_parse_status()` 拆解复合值
3. 成功判定：迁移后 `SELECT COUNT(*) FROM kb_documents WHERE parse_status LIKE 'success_%'` = 0
4. 写入审计日志：`logger.info("Migrated %d kb_documents parse_status to pure values")`

建议冻结为 PostgreSQL 可直接执行的回填 SQL：

```sql
UPDATE kb_documents AS d
SET parse_strategy = 'legacy'
FROM files AS f
WHERE d.parse_strategy IS NULL
  AND d.source_file_id = f.file_id
  AND LOWER(f.stored_path) LIKE '%.pdf';
```

非 PDF 文档不做更新，`parse_strategy` 继续保持 `NULL`。

### 4.3 运行时设置服务

新增：

- `backend/app/services/system_settings_service.py`
- `backend/app/api/v1/settings.py`

提供两个 service：

```python
def get_kb_default_pdf_parse_strategy(conn) -> str
def set_kb_default_pdf_parse_strategy(conn, *, strategy: str, updated_by: str) -> str
```

取值校验：

- 只允许 `opendataloader` / `vlm_ocr`
- 若请求 `vlm_ocr` 但 `VLM_OCR_ENABLED=false`，返回 400

### 4.4 API 契约

#### 获取/修改默认策略

```http
GET   /api/v1/settings/pdf-parse-engine
PATCH /api/v1/settings/pdf-parse-engine
```

返回格式：

```json
{
  "default_engine": "opendataloader",
  "available_engines": ["opendataloader", "vlm_ocr"],
  "vlm_ocr_enabled": false
}
```

更新请求：

```json
{
  "default_engine": "vlm_ocr"
}
```

权限：

- `GET` 为 `member+` 只读访问
- `PATCH` 为 admin only

#### 上传 KB 文档

`POST /api/v1/kb/documents` **不新增参数**。

行为改为：

- 如果文件是 PDF：创建文档时写入当前默认 `parse_strategy`
- 如果文件不是 PDF：`parse_strategy = NULL`

#### 重解析

保留原路由：

`POST /api/v1/kb/documents/{doc_id}/reparse`

但改为**异步排队**，返回 HTTP **202 Accepted**（使用 `JSONResponse(status_code=202, content=ok(...))`，不能只改 body 不改状态码）：

```json
{
  "doc_id": "...",
  "doc_title": "...",
  "parse_strategy": "opendataloader",
  "parse_status": "pending"
}
```

**关键**：reparse 入队时**只改 `parse_status='pending'`**，不提前覆盖 `index_status` 和 `is_searchable`。`index_status` 只在 worker 真正进入远端刷新阶段时才改为 `running`。这样"解析失败时旧索引仍可用"才是真实可实现的。

说明：

- 本期不接受请求体参数，不支持在这次调用里临时切引擎
- 若文档是历史 PDF，则按 `legacy` 重解析
- 若文档是非 PDF，则继续走 legacy/现有解析逻辑
- 这是一次**显式行为变更**：当前实现是同步阻塞，用户点击后等待解析完成才返回；改造后接口应立即返回 `parse_status=pending`，由前端刷新/轮询状态，不再同步返回 `chunk_count`

#### 重索引（语义冻结）

本期**分离** reparse 和 reindex 的语义：

| 接口 | 语义 | 触发条件 | 前端入口 |
|------|------|---------|---------|
| `POST .../reparse` | 重新解析 + 重新索引（完整重跑） | 用户主动点击 | “重新解析”按钮（始终可见） |
| `POST .../reindex` | **仅重试远端索引**（步骤 3-4），不重新解析 | `parse_status='success' AND index_status='failed'` | “重建索引”按钮（仅 `parse_status='success' AND index_status='failed'` 时显示） |

**reparse 改造**：
- 按文档 `parse_strategy` 路由解析器
- 异步排队返回 202
- 执行完整 5 步流程

**reindex 改造**：
- **不重新调用 parse_document**（当前代码实际会重新解析，这是 bug）
- 从本地 `kb_chunks` 读取已有 chunks，只重做步骤 3-4（远端删旧 + 写新）
- 异步排队返回 202
- **前提条件**（API 层 + service 层都要检查）：仅在 `parse_status='success' AND index_status='failed'` 时允许调用，否则返回 400。解析失败的文档不允许 reindex（没有有效 chunks 可推送）

**reindex worker job 设计（冻结）**：

新增 ARQ job `reindex_kb_document`（与 `index_kb_document` 分开）：

```python
async def reindex_kb_document(ctx, doc_id: str) -> dict:
    """Index-only retry: read local kb_chunks, push to PG FTS + Qdrant."""
```

| 属性 | index_kb_document | reindex_kb_document |
|------|-------------------|---------------------|
| 触发 | 上传 / reparse | reindex（index_status=failed 补偿） |
| 是否解析 | 是 | **否** |
| 读取来源 | `parse_kb_document()` → parsed | 本地 `kb_chunks` |
| 操作 | 解析 + 本地替换 + 远端刷新 | **仅远端刷新（步骤 3-4）** |
| 状态流 | parse_status=running → success/failed | **index_status=running → success/failed** |

**幂等规则**：复用 §4.5 的 `_check_doc_ingest_lock()` 统一 doc 级互斥。同一 doc_id 任一 ingest job 活跃时拒绝入队（409）。

**前端**：
- 默认只显示”重新解析”按钮
- **仅在 `parse_status='success' AND index_status='failed'` 时**额外显示”重建索引”按钮（补偿入口）
- 解析失败的文档不显示”重建索引”（没有有效 chunks 可推送）

#### 运维 API（冻结）

**`POST /api/v1/kb/repair`**

手动触发 startup repair 同逻辑（`active_job_id` + `Job.status()` 对账）。用于 Redis 恢复后手动补偿，不需要重启服务。

| 属性 | 值 |
|------|-----|
| 权限 | `require_role(“admin”)` |
| 执行 | 含 `pg_try_advisory_lock`，同步扫描 + 入队（扫描本身 <5 秒，修复由后续异步 job 执行） |
| 成功 | `200 + ok({repaired: N, skipped: N, errors: [...]})` |
| 锁冲突 | `409 + fail(“另一个 repair 正在执行”)` |
| Redis 不可达 | `200 + ok({repaired: 0, skipped_unknown: N, message: “Redis 不可达，已跳过 job 对账”})` |

**`POST /api/v1/kb/rebuild-remote-index`**

按本地 kb_chunks 全量重建远端索引。用于 PG FTS/Qdrant 运维事故后远端索引丢失。

| 属性 | 值 |
|------|-----|
| 权限 | `require_role(“admin”)` |
| 执行 | 含 advisory lock；**异步入队**：筛选文档 → 调用 `_enqueue_rebuild_reindex()` 逐个入队，不同步执行远端写入 |
| 成功 | `202 + ok({total, enqueued, skipped_active, skipped_no_chunks, failed_enqueue, has_more, errors[]})` |
| 锁冲突 | `409 + fail(“另一个 repair/rebuild 正在执行”)` |
| 活跃文档 | 跳过（`active_job_id IS NOT NULL`），计入 `skipped_active` |
| 节流 | 见下方扫描算法 |
| 部分失败 | 单个 enqueue 失败不中断批次，记入 `failed_enqueue` 和 `errors[{doc_id, error}]` |

**执行模型**：rebuild **不是同步全量 HTTP 操作**——它只负责筛选 + 入队，真正的远端重建由 kb-worker 异步执行 `reindex_kb_document` job（复用完整的 doc 级状态机：`index_status='running' → success/failed`）。

**扫描/节流算法（冻结）**：

```text
1. 查询候选：parse_status='success' AND active_job_id IS NULL
   ORDER BY created_at ASC（稳定顺序，重复调用不会命中同一批）
   LIMIT 300（过扫，因为其中一部分会被 skipped）
2. 逐个处理：
   - 无本地 chunks → skipped_no_chunks，继续下一个
   - _check_doc_ingest_lock() 锁定 → skipped_active，继续下一个
   - 尝试入队 → enqueued++（成功）或 failed_enqueue++（失败），继续下一个
   - 当 enqueued 达到 200 → 停止扫描
3. has_more = (候选总数 > 已处理数) OR (enqueued == 200)
4. has_more=false 不等于所有 job 已执行完成，只表示本轮已全部入队
```

管理员重复调用直到 `has_more=false`；已入队文档 `index_status` 从 `queued` → `running` → `success`/`failed`，不会在下次调用中重复命中（`active_job_id IS NOT NULL` 被跳过）。

**内部 helper 伪代码（冻结）**：

```python
def _enqueue_rebuild_reindex(conn, doc_id: str) -> str:
    """rebuild 专用入队。区别于常规 _enqueue_reindex()：不要求 index_status='failed'。
    Returns: 'enqueued' | 'skipped_active' | 'failed_enqueue'
    """
    if _check_doc_ingest_lock(conn, doc_id):
        return "skipped_active"

    # 保存旧状态
    old_row = fetch_one(conn,
        "SELECT index_status, active_job_id FROM kb_documents WHERE doc_id = %s", (doc_id,))
    old_index = old_row["index_status"]

    # 生成 job_id + 写入 DB + COMMIT
    job_id = _generate_job_id(doc_id, "rebuild")
    execute(conn,
        """UPDATE kb_documents SET index_status = 'queued',
           active_job_id = %s, status_updated_at = NOW() WHERE doc_id = %s""",
        (job_id, doc_id))
    conn.commit()

    # enqueue
    try:
        _sync_enqueue("reindex_kb_document", doc_id, _job_id=job_id, _queue_name="arq:kb_ingest")
        return "enqueued"
    except Exception:
        # 回滚旧状态
        execute(conn,
            """UPDATE kb_documents SET index_status = %s,
               active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
            (old_index, doc_id))
        conn.commit()
        return "failed_enqueue"
```

### 4.5 KB 服务与 worker

需要修改以下入口：

- [kb_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/kb_service.py)
- [worker.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/worker.py)
- [upload_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/upload_service.py) 中任何创建 `kb_documents` 的辅助函数

现状差异必须先承认并修正：

- 当前 `reparse_kb_document()` 是同步阻塞实现，直接在 API 请求里 `parse_document()` + `_index_document_chunks()`
- 当前 `reindex_kb_document()` 也会同步阻塞并重新调用 `parse_document()`
- 当前 `index_kb_document` worker 只是直接调用 `_index_document_chunks()`，并不会读取 `parse_strategy`
- 当前 `_replace_kb_chunk_rows()` 是先 `DELETE` 再逐条 `INSERT`

具体规则：

1. `create_kb_document()` / `create_kb_document_async()` 创建文档时写入 `parse_strategy`。统一走 commit-then-enqueue；enqueue 失败时回写状态（见 §2.4），**不 ROLLBACK 整个 INSERT**——文档行保留但标记失败
2. `index_kb_document` worker 开始执行时：
   - 先查询 `kb_documents` 行，读取 `parse_strategy`
   - 调用新的 `parse_kb_document(path, parse_strategy=...)` 路由，而不是直接裸调 `parse_document()`
   - 将 `parse_status = running`（`index_status` 保持旧值，直到进入远端刷新阶段才改）
   - 清空 `last_parse_error_text`

#### 封死 `_index_document_chunks(parsed=None)` 旁路

当前 `_index_document_chunks()` 在 `parsed is None` 时会内部调 `parse_document()`（L165），绕过 `parse_strategy`。以下入口都可能走这条路：
- `ensure_kb_chunk_index()`（L434）
- `reindex_all_kb_documents()`（L983）
- `/kb/reindex-all`（kb.py L130）

**本期改造规则**：
- `_index_document_chunks()` 的 `parsed` 参数改为**必填**（去掉 `Optional`，去掉 `= None` 默认值）
- 所有调用方必须显式传入 `parsed`（通过 `parse_kb_document()` 获得）
- `ensure_kb_chunk_index()` 改为**轻量发现 + 后台入队**（见下方独立章节）
- `reindex_all_kb_documents()` 改为 `batch_enqueue_failed_reindex()`（见 §12 批量入口）
- 这彻底消除了"内部兜底绕过 parse_strategy"的旁路
3. 解析成功后：
   - 生成 chunks
   - 调用现有索引流程
   - 更新 `parse_status = success`、`index_status = success`
4. 解析失败后（**未进入本地 chunk 替换**）：
   - `parse_status = failed`
   - `index_status` **保持旧值不变**（旧索引仍可用）
   - `is_searchable` **保持旧值不变**
   - `last_parse_error_text` 写入截断后的错误消息
   - 保留旧 chunks，不做破坏性删除
   - **不写 `index_status=failed`**——只有"解析成功、远端刷新失败"才写

#### 完整状态机（冻结）

| 场景 | parse_status | index_status | is_searchable | 前端按钮 |
|------|-------------|-------------|---------------|---------|
| 新上传入队 | pending | queued | false | 无 |
| worker 开始执行（解析阶段） | running | **旧值不变** | **旧值不变** | 无 |
| 解析失败（未进入 chunk 替换） | **failed** | **旧值不变** | **旧值不变** | "重新解析" |
| 解析成功 + 本地替换成功 + 进入远端刷新 | running | **running** | **false** | 无 |
| 远端刷新成功 | success | success | true | "重新解析" |
| 远端刷新失败 | success | **failed** | **false** | "重新解析" + **"重建索引"** |
| 本地替换失败（savepoint rollback） | **failed** | **旧值不变** | **旧值不变** | "重新解析" |
| enqueue 失败（新上传） | **failed** | **failed** | false | "重新解析" |
| reparse 入队成功 | pending | **旧值不变** | **旧值不变** | 无 |
| reparse enqueue 失败 | **旧值不变** | **旧值不变** | **旧值不变** | "重新解析" |

**关键规则**：
- `index_status=failed` **仅在**"解析已成功、本地已替换、远端刷新失败"时设置
- 前端"重建索引"按钮**仅在** `parse_status='success' AND index_status='failed'` 时显示
- 解析失败的文档**不显示**"重建索引"（因为没有新 chunks 可以推送到远端）

#### 异步任务幂等与并发控制（冻结）

**统一 doc 级互斥**：同一 `doc_id` **任一 ingest job**（parse 或 index）处于活跃状态时，其他 ingest job 一律拒绝：

```python
def _check_doc_ingest_lock(conn, doc_id: str) -> bool:
    """Return True if doc is locked (has active ingest job)."""
    row = fetch_one(conn,
        "SELECT parse_status, index_status FROM kb_documents WHERE doc_id = %s FOR UPDATE",
        (doc_id,))
    if not row:
        return True  # doc not found, treat as locked
    return (row["parse_status"] in ("pending", "running")
            or row["index_status"] in ("queued", "running"))
```

`_enqueue_reparse` 和 `_enqueue_reindex` 都先调此函数。锁定时返回 409。

```python
def _enqueue_reparse(conn, doc_id: str) -> bool:
    """commit-then-enqueue + 预生成唯一 job_id（§2.4 唯一模型）"""
    if _check_doc_ingest_lock(conn, doc_id):
        return False  # 409

    # 1. 保存旧状态（含 last_parse_error_text，用于 enqueue 失败时完整恢复）
    old_row = fetch_one(conn,
        "SELECT parse_status, last_parse_error_text FROM kb_documents WHERE doc_id = %s", (doc_id,))
    old_parse = old_row["parse_status"]
    old_error = old_row["last_parse_error_text"]

    # 2. 生成 job_id + 只改 parse_status（不碰 index_status/is_searchable）+ COMMIT
    #    注意：last_parse_error_text 也只在此时清空，失败时恢复
    job_id = _generate_job_id(doc_id, "parse")
    execute(conn,
        """UPDATE kb_documents SET parse_status = 'pending',
           last_parse_error_text = NULL, active_job_id = %s, status_updated_at = NOW()
           WHERE doc_id = %s""",
        (job_id, doc_id))
    conn.commit()  # DB 先持久化 job_id；index_status 保持旧值

    # 3. enqueue（同步调用，不用 await——外层做 asyncio.run 或 loop.run_until_complete）
    try:
        _sync_enqueue("index_kb_document", doc_id, _job_id=job_id, _queue_name="arq:kb_ingest")
        return True
    except Exception:
        # 4. enqueue 失败：新事务完整恢复旧状态（含 last_parse_error_text）
        execute(conn,
            """UPDATE kb_documents SET parse_status = %s, last_parse_error_text = %s,
               active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
            (old_parse, old_error, doc_id))
        conn.commit()
        return False  # 503

def _enqueue_reindex(conn, doc_id: str) -> bool:
    """commit-then-enqueue + 预生成唯一 job_id（§2.4 唯一模型）"""
    if _check_doc_ingest_lock(conn, doc_id):
        return False  # 409

    # 前置条件
    row = fetch_one(conn, "SELECT parse_status, index_status FROM kb_documents WHERE doc_id = %s", (doc_id,))
    if not row or row["parse_status"] != "success" or row["index_status"] != "failed":
        return False  # 400

    old_index = row["index_status"]

    # 生成 job_id + 更新状态 + COMMIT
    job_id = _generate_job_id(doc_id, "reindex")
    execute(conn,
        """UPDATE kb_documents SET index_status = 'queued', active_job_id = %s,
           status_updated_at = NOW() WHERE doc_id = %s""",
        (job_id, doc_id))
    conn.commit()

    try:
        _sync_enqueue("reindex_kb_document", doc_id, _job_id=job_id, _queue_name="arq:kb_ingest")
        return True
    except Exception:
        execute(conn,
            """UPDATE kb_documents SET index_status = %s, active_job_id = NULL,
               status_updated_at = NOW() WHERE doc_id = %s""",
            (old_index, doc_id))
        conn.commit()
        return False  # 503

def _sync_enqueue(func_name: str, *args, _job_id: str, _queue_name: str):
    """同步包装 ARQ enqueue（处理 sync/async 边界）。"""
    import asyncio
    from arq import create_pool
    from arq.connections import RedisSettings
    settings = get_settings()
    parsed_url = urlparse(settings.redis_url)
    redis_settings = RedisSettings(host=parsed_url.hostname or "127.0.0.1", port=parsed_url.port or 6379)

    async def _do():
        pool = await create_pool(redis_settings)
        await pool.enqueue_job(func_name, *args, _job_id=_job_id, _queue_name=_queue_name)
        await pool.close()

    try:
        loop = asyncio.get_running_loop()
        # 如果已在 async 上下文中，创建 task 并同步等待
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor() as executor:
            executor.submit(asyncio.run, _do()).result(timeout=5)
    except RuntimeError:
        asyncio.run(_do())
```

API 端返回：
- 入队成功 → 202 + `{parse_status: "pending"}`
- 已在队列/执行中 → 409 + `{"detail": "该文档正在处理中，请稍后重试"}`
- reindex 前提不满足 → 400 + `{"detail": "仅在解析成功且索引失败时可重建索引"}`

这避免了重复 VLM 成本、状态覆盖、同一文档多任务并跑，且 reparse 和 reindex 互斥。

事务要求：

- 必须先完成解析、拿到完整 `ParseResult` 和完整 `chunks`，再进入任何破坏性写阶段
- 不允许在解析开始前删除旧 `kb_chunks`
- chunk 替换要改成“先生成 -> 事务内替换”，不能继续保留当前“先删后插”的裸流程
- 推荐实现：
  1. 在内存中生成完整 `chunks`
  2. 开启显式事务或 savepoint（例如 `kb_chunk_replace`）
  3. 在该事务内执行 `DELETE old rows -> INSERT new rows -> UPDATE kb_documents`
  4. 只要任一 `INSERT/UPDATE` 失败，立刻 `ROLLBACK TO SAVEPOINT`，保留旧 chunks
  5. 事务内替换成功后，再继续外部索引刷新
- 不允许”一边解析一边删旧 chunks”或”删完旧 chunks 后再慢慢生成新 chunks”
- `reparse` 失败时，旧文档仍保持可搜索

#### 外部检索索引替换协议

现有检索写入只有 upsert（`pg_fts.py`、`vector_qdrant.py`），没有按 doc_id 删除旧 chunk 的路径。重解析后如果 chunk 数减少，旧 retrieval/Qdrant 记录会残留。

**必须在本期补齐的替换流程**：

```text
1. 内存中生成完整 new_chunks
2. 事务内替换本地 kb_chunks（DELETE old → INSERT new）
3. 删除远端旧 chunks：
   - PG FTS: DELETE FROM retrieval_chunks WHERE doc_id = %s AND source_scope = 'kb'
   - Qdrant: delete points by filter {doc_id: xxx}
4. 写入远端新 chunks：
   - PG FTS: upsert_retrieval_chunks(new_chunks)
   - Qdrant: upsert_semantic_chunks(new_chunks)
5. 更新 kb_documents 状态
```

**失败处理**：

| 失败点 | 处理 | 文档状态 |
|--------|------|---------|
| 步骤 2 本地替换失败 | ROLLBACK savepoint，旧 chunks 保留 | `parse_status=failed`, `index_status` 不变 |
| 步骤 3 远端删除失败 | 本地已替换成功，记录 `index_status=failed` + `last_index_error_text` | `parse_status=success`, `index_status=failed`, `is_searchable=false` |
| 步骤 4 远端写入失败 | 同上 | 同上 |
| 步骤 3+4 都成功 | 正常 | `parse_status=success`, `index_status=success`, `is_searchable=true` |

**刷新期间 `is_searchable` 状态机**：

外部索引替换是"先删远端旧 chunks，再写远端新 chunks"（步骤 3-4）。步骤 3 执行后旧远端数据已被删除，**不可能**继续搜到旧结果。因此刷新期间必须接受短暂搜索下线。

```text
开始 reparse
  → parse_status = 'running'
  → index_status 不变（保持旧值）
  → is_searchable 不变（解析阶段远端数据未被触碰，旧结果仍可搜）
步骤 2 本地 chunk 替换成功
  → is_searchable 仍不变（远端还是旧数据）
进入远端刷新阶段（步骤 3）
  → index_status = 'running'
  → is_searchable = false  ← 远端旧数据即将被删除，主动下线搜索
步骤 3-4 远端刷新成功
  → index_status = 'success', is_searchable = true
步骤 3-4 远端刷新失败
  → index_status = 'failed', is_searchable = false
```

**关键决策**：
- 解析阶段（步骤 1-2）：`is_searchable` 保持旧值，用户仍可搜旧结果
- 远端刷新阶段（步骤 3-4）：`is_searchable = false`，接受短暂搜索下线（通常 <10 秒）
- 不做版本化 staging/swap（复杂度不值得，KB 文档数量有限）

**影响范围**：
- 短暂下线窗口仅存在于步骤 3 开始到步骤 4 完成之间，通常 <10 秒
- `check_kb_readiness()` 和搜索在此窗口内会受影响
- 对 review workflow 的影响：如果恰好在此窗口内跑 review，KB 检索可能返回空；但 review 本身有 retry 机制，实际影响极小

#### check_kb_readiness() 适配（冻结）

当前 `check_kb_readiness()` 依赖 `d.index_status='success'` 判断文档就绪（`kb_service.py:752`）。

**冻结处理方案**：不改 `check_kb_readiness()` 的判定逻辑。理由：

- 解析阶段 `index_status` 保持旧值（`success`），readiness 不受影响
- 远端刷新阶段 `index_status='running'` + `is_searchable=false`，readiness 正确报告"未就绪"
- 这是真实状态——远端数据确实不可用，readiness 应该如实反映
- 远端刷新通常 <10 秒，readiness 的短暂 false 不会导致实际问题

**决策**：进入远端刷新阶段（步骤 3）时**主动下线搜索**（`is_searchable = false`），因为"先删再写"无法保证旧结果可用。刷新成功后恢复（`is_searchable = true`），刷新失败则保持下线。短暂下线窗口通常 <10 秒，影响可接受。

**补偿**：
- **手动**：`index_status=failed` 的文档前端显示”重建索引”按钮 → 调用 `POST .../reindex` → 仅重试步骤 3-4
- **自动**：`ensure_kb_chunk_index()` 启动时发现并入队（见下方独立章节）

#### ensure_kb_chunk_index() 改造（冻结）

startup 中 `ensure_kb_chunk_index()` 改为**轻量发现 + 入队**，**不在 app ready 前执行任何解析或远端刷新**：

```text
1. 查询需要补偿的文档（5 类，完整规则见 §2.4 startup repair）：
   a. 无 chunks → 入队 `index_kb_document`
   b. `index_status='failed'` + `parse_status='success'` → 入队 `reindex_kb_document`
   c. stale pending（`active_job_id` IS NULL 或 job 不在 Redis）→ 重新入队
   d. stale parse running（`index_status != 'running'` + job 不在 Redis）→ 回写 failed
   e. stale index running（job 不在 Redis）→ 入队 reindex
2. 最多入队 20 个（防止 Redis 瞬时打满）
3. 入队使用 best-effort：失败 → log warning，不阻塞启动
4. 不调用 parse_kb_document()、parse_document()、或任何远端索引函数
5. 执行时间 best-effort 通常 <5 秒（含 Redis job 存在性查询）；Redis 不可达时跳过 repair 规则 a-d 中的 job 查询，仅处理无 chunks 和 `index_status=failed` 的补偿
6. 触发位置：backend startup + kb-worker startup（两处都调用此函数）
```

**注意**：此处入队是 startup 补偿的 best-effort，不适用 §2.4 的严格事务模型（startup 不需要向用户返回错误）。入队失败只记日志，不影响服务启动。

main.py startup 中保持调用 `ensure_kb_chunk_index(conn)`，该函数本身只做发现 + 入队。

#### 错误字段清理规则（冻结）

| 事件 | `last_parse_error_text` | `last_index_error_text` |
|------|------------------------|------------------------|
| reparse 成功（全流程） | 清空 | 清空 |
| reparse 失败（解析阶段） | 写入错误 | 不变 |
| reparse 失败（索引阶段） | 清空（解析已成功） | 写入错误 |
| reindex 成功 | 不变 | 清空 |
| reindex 失败 | 不变 | 写入错误 |
| 启动补偿成功 | 不变 | 清空 |
| 启动补偿失败 | 不变 | 写入错误 |

**需要在 `pg_qdrant_stack.py` 新增的函数**：

```python
def delete_kb_chunks_by_doc(doc_id: str) -> None:
    “””Delete all retrieval_chunks + qdrant points for a KB doc.”””
    delete_pg_fts_by_doc(doc_id)      # DELETE FROM retrieval_chunks WHERE doc_id = %s AND source_scope = 'kb'
    delete_qdrant_by_doc(doc_id)      # Qdrant: delete points by filter
```

### 4.6 OpenDataLoader 解析器

新增：

- `backend/app/parsing/opendataloader_parser.py`

实现要求：

1. 必须按 `opendataloader_pdf.convert()` 的**文件 I/O 模式**接入，不能假设它直接返回内存对象
2. 标准执行流程固定为：
   - 创建临时目录
   - 调用 `convert(input_path=[pdf], output_dir=tmpdir, format="markdown,json")`
   - 读取 `tmpdir` 中输出的 `.md` / `.json`
   - 从文件内容重构 `ParseResult`
   - 清理临时目录
3. 请求 ODL 输出 Markdown；如果 ODL 同时提供 JSON，则作为页级辅助信息使用
4. 以 Markdown 作为 `ParseResult.text` 的首选来源
5. 若能从 JSON 稳定提取页号，则构造 `pages`
6. 若页级信息不可用，则退化为单页 `pages=[{"page_no": 1, ...}]`
7. `parse_status` 返回 `success`，`parse_sources_json` 记录 `["opendataloader"]`
8. `parse_failed_pages = 0`

注意：

- 不在方案里假设 ODL JSON 的具体字段名，先做样本 PoC 冻结 schema
- 在 PoC 完成前，不把表格 Markdown 转换逻辑写死为特定 `kids/cell_position` 结构
- 解析器需要显式处理“生成了文件但内容为空”“只生成 Markdown 没有 JSON”“只生成 JSON 没有 Markdown”这三类输出差异

### 4.7 ParseResult 扩展

当前 `ParseResult` dataclass 只有 5 个字段，不含 `parse_failed_pages`。需要扩展：

```python
@dataclass
class ParseResult:
    text: str
    pages: list[dict]
    total_pages: int
    ocr_pages: int
    parse_status: str                        # 纯状态值："success" / "failed"
    parse_failed_pages: int = 0              # 新增：VLM 部分页失败时记录
    parse_sources: list[str] | None = None   # 新增：["opendataloader"] / ["vlm_ocr"] / ["textlayer","ocrmypdf"]
```

**runtime contract**：
- `parse_sources` 由每个解析器自己填充（不再从 `parse_status` 后缀拆解）
- `parse_kb_document()` 返回的 `ParseResult` 必须带 `parse_sources`
- `_index_document_chunks()` 读取 `parsed.parse_sources` 写入 `kb_documents.parse_sources_json`
- legacy 路径（`parse_document()`）保持返回 `parse_sources=None`，`_index_document_chunks()` 中用现有 `_decompose_parse_status()` 兜底
- 现有所有 `ParseResult` 构造点（`docling_parser.py` 中 6 处）默认值为 None/0，无需改动

### 4.8 GLM-OCR 解析器

新增：

- `backend/app/parsing/vlm_ocr.py`

实现要求：

1. 使用 `pymupdf` 按页渲染 PNG
2. 每页单独调用 Vision API，请求模型只返回该页的 Markdown/纯文本，不返回解释
3. 限制总页数 `vlm_ocr_max_pages`
4. 支持并发，但必须有限流（默认 3）
5. 记录页级失败数，能部分成功时：
   - 成功页照常入 `pages`
   - `parse_failed_pages = 失败页数`
   - 只要有可用文本，整份文档仍可标记为 `success`
6. 若全部页失败，则整份文档 `failed`
7. 单页渲染大小保护：若单页 PNG 超过 `vlm_ocr_render_max_mb`（默认 5MB），自动降低 DPI 重渲染一次；仍超限则跳过该页并计入 `parse_failed_pages`
8. 错误分类：在 `last_parse_error_text` 中区分以下错误类型：
   - `pdf_encrypted` — PDF 加密需要密码，`fitz.open()` 失败
   - `pdf_corrupted` — PDF 损坏，无法打开
   - `rendering_failed` — 页面渲染失败（单页级别）
   - `api_error` — VLM API 返回非 200（记录 status_code）
   - `api_timeout` — 单页超时
   - `all_pages_failed` — 所有页都失败

#### VLM 任务时长预算（冻结）

| 参数 | 值 | 说明 |
|------|-----|------|
| `vlm_ocr_max_pages` | **50** | 单文档上限 |
| `vlm_ocr_timeout_seconds` | 60 | 单页超时 |
| `vlm_ocr_concurrency` | 3 | 并发页数 |
| 最坏路径耗时 | ceil(50/3) × 60 = **1000s** | ~17 分钟 |

**队列隔离策略（冻结）**：

KB ingest 使用**独立 ARQ 队列**，与 review workflow 物理隔离：

| Worker | 队列名 | functions | job_timeout | max_jobs |
|--------|--------|-----------|-------------|----------|
| worker（现有） | `arq:queue`（默认） | `run_review_workflow` | 600 | 4 |
| kb-worker（新增） | `arq:kb_ingest` | `index_kb_document`, `reindex_kb_document` | 1800 | 2 |

**job payload 契约（冻结）**：

两个 job 都**只接收 `doc_id`**，worker 内部统一查 DB 获取 `stored_path` 和 `parse_strategy`：

```python
async def index_kb_document(ctx, doc_id: str) -> dict:
    """Worker 内部查 DB 取 stored_path + parse_strategy，不依赖调用方传入。"""

async def reindex_kb_document(ctx, doc_id: str) -> dict:
    """Worker 内部查 DB 取 doc 状态，只做远端刷新。"""
```

**理由**：
- 调用方（`_enqueue_reparse`、`enqueue_library_ingest`、startup repair）都不需要预查 `stored_path`
- 避免 repair 入队时还要先查 files 表拿路径
- Worker 启动时 DB 行已 COMMIT 可见（§2.4 保证），所以自查一定能拿到完整数据

**实现**：
- 新增 `backend/app/kb_worker.py`，定义 `KBWorkerSettings`（`queue_name='arq:kb_ingest'`）
- docker-compose 新增 `kb-worker` 服务，复用 `Dockerfile.worker`，command 改为 `arq app.kb_worker.KBWorkerSettings`
- 所有 KB ingest enqueue 时指定 `_queue_name='arq:kb_ingest'`
- `worker.py` 的 `WorkerSettings` 只保留 `run_review_workflow`，`job_timeout` 保持 600

**理由**：KB 索引量不大但单任务耗时长（VLM 最坏 17 分钟），2 个 slot 足够。review workflow 的 SLA 更高，不能被 KB 任务阻塞。

**保护措施**：
- VLM 解析器自身有 `max_pages=50` + 单页 `timeout=60s` 的双重限制
- ODL 路径本地处理 ~0.43s/页，100 页也只需 43 秒，不受影响
- 超过 50 页快速失败：`last_parse_error_text = "PDF 超过 50 页上限"`

### 4.9 `/features` 扩展

[features.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/api/v1/features.py) 增加：

```python
{
    ...
    "kb_pdf_engine_router_enabled": s.kb_pdf_engine_router_enabled,
    "vlm_ocr_enabled": s.vlm_ocr_enabled,
}
```

说明：

- 当前默认引擎不要放到 `/features`
- KB 管理页单独调用 `/settings/pdf-parse-engine` 获取当前默认值

### 4.10 VLM OCR 运营约束（冻结）

VLM OCR 会将 PDF 页面渲染为 PNG 后发送到外部 Vision API，存在成本和数据外发风险。

**管理员切换警示**：

- 当管理员将默认引擎从 `opendataloader` 切换到 `vlm_ocr` 时，前端**必须弹出确认对话框**：
  - 标题："切换到 GLM-OCR（在线模式）"
  - 内容："GLM-OCR 会将 PDF 页面图片发送到外部 API 进行识别。每页产生一次 API 调用，可能产生费用。请确认已配置正确的 API 密钥和额度。"
  - 按钮：**"确认切换"** / "取消"
- 不需要二次确认就能切回 `opendataloader`

**日志与指标**：

| 指标/日志 | 用途 | 告警条件 |
|----------|------|---------|
| `kb_vlm_ocr_calls_total` | VLM API 调用总数 | 日调用 >500 时 warn |
| `kb_vlm_ocr_errors_total` | VLM API 错误数 | 错误率 >20% 时 warn |
| `kb_vlm_ocr_cost_pages_daily` | 日解析页数 | 日解析 >1000 页时 warn |
| 管理员审计日志 | `system_settings.updated_by` | — |

**回切条件**（运维手册级，不自动触发）：

- VLM API 连续 5 个文档全页失败 → 建议管理员切回 ODL
- 日调用量异常飙升（>预设阈值 3 倍）→ 建议管理员检查
- 本期**不做自动回切**，只做日志告警

---

## 5. 前端改动

### 5.1 KB 管理页：新增“解析配置”Card

位置：上传卡片上方。

展示内容：

- 当前默认 PDF 解析引擎
- `OpenDataLoader` 选项
- `GLM-OCR` 选项
- 一行说明：**“仅影响后续新上传的 PDF；已有文档重解析仍按文档自身记录的解析引擎执行。”**

交互规则：

- 进入页面时：
  - 调用 `/features`
  - 调用 `GET /api/v1/settings/pdf-parse-engine`
- 修改时：
  - 调用 `PATCH /api/v1/settings/pdf-parse-engine`
  - 成功后刷新当前默认值
- 若 `vlm_ocr_enabled=false`：
  - GLM 选项 disabled
  - 文案显示“管理员未配置 VLM OCR”

### 5.2 文档列表新增列

[frontend/src/app/(admin)/kb/page.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/app/(admin)/kb/page.tsx) 和 [frontend/src/lib/api.ts](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/src/lib/api.ts) 增加字段：

- `parse_strategy?: "legacy" | "opendataloader" | "vlm_ocr" | null`
- `last_parse_error_text?: string | null`
- `last_index_error_text?: string | null`

列表新增“解析引擎”列：

| 值 | 展示 |
|----|------|
| `opendataloader` | `OpenDataLoader` |
| `vlm_ocr` | `GLM-OCR` |
| `legacy` | `Legacy` |
| `NULL` | `-` |

状态列继续展示：

- `upload_status`
- `parse_status`
- `index_status`

如果 `parse_status = failed` 且有 `last_parse_error_text`，在列表或 tooltip 中展示解析错误摘要。
如果 `index_status = failed` 且有 `last_index_error_text`，在列表或 tooltip 中展示索引错误摘要。

### 5.3 上传结果 UX（含 207 partial success）

KB 页面和 Library 上传都可能返回三种状态码：

| HTTP 状态 | 含义 | 前端处理 |
|-----------|------|---------|
| 201 | 全部成功 | toast "上传成功，N 个文件已加入解析队列" + 刷新列表 |
| 207 | 部分成功 | toast warning "N 个文件已入队，M 个失败" + 展示 failed 文件名列表 + 刷新列表 |
| 503 | 全部失败（队列不可用） | toast error "任务队列不可用，请稍后重试" + **刷新列表**（失败文档已保留在 DB，用户可看到并手动 reparse）|

**207 响应体展示**：
- 成功文件正常出现在列表（`parse_status=pending`）
- 失败文件也出现在列表（`parse_status=failed`），用户可看到错误摘要并手动 reparse
- toast 中列出失败文件名（最多显示 3 个 + "等 N 个文件"）

### 5.4 重解析与重建索引交互

- 上传表单本期**不增加每次上传单独选引擎**的控件
- `重解析` 按钮点击后：
  - 不再等待同步完成
  - toast 显示“已加入重解析队列”
  - 刷新文档列表，看到 `parse_status=pending`
- 这是显式 UX 变更：当前用户会在按钮点击后等待几秒并直接看到“重解析完成”；改造后用户只会先看到“已入队”，完成态依赖列表刷新或轮询
- 按钮文案建议改为：`按原引擎重解析`
- "重新解析"按钮：始终可见，触发完整 reparse（parse + index）
- "重建索引"按钮：**仅在 `parse_status='success' AND index_status='failed'` 时显示**，触发 index-only 补偿（不重新解析）
- 两个按钮都改为异步（toast "已入队" + 刷新列表）
- 两个按钮在文档处于活跃 ingest 状态（`parse_status in (pending,running)` 或 `index_status in (queued,running)`）时 disabled

---

## 6. OpenDataLoader 部署方案

### 6.1 PoC 验证项（进程内库模式）

ODL 已冻结为进程内库，不是 HTTP sidecar。PoC 需要确认：

1. `pip install “opendataloader-pdf[hybrid]”` 在 Docker 容器内（Debian slim + Java 11）能成功安装
2. `opendataloader_pdf.convert()` Python SDK 调用方式、参数名、返回行为
3. 输出临时目录中 `.md` / `.json` 文件的命名规则
4. JSON 是否带稳定页级信息（`page number` 字段）
5. 单页耗时、JVM 冷启动时间、内存峰值
6. 中文 OCR 效果（`--force-ocr --ocr-lang “zh,en”` 对应的 Python 参数）

PoC 样本至少包含：

- 1 份数字版中文 PDF
- 1 份扫描件 PDF
- 1 份带表格的 PDF

PoC 通过后冻结：
- Dockerfile 中的 Java + ODL 安装命令
- `opendataloader_parser.py` 中的 JSON schema 解析逻辑

### 6.2 部署形态（冻结）

**ODL 是进程内库**，不是独立 HTTP sidecar。**仅 worker 镜像**安装 `opendataloader-pdf[hybrid]` + Java 11。backend 镜像不需要（不做同步解析）。

```text
worker / kb-worker Docker 镜像
  ├─ Python + opendataloader-pdf[hybrid] + Java 11（进程内调用）
  └─ 调 GLM Vision API（remote HTTPS，仅 vlm_ocr 链路）

backend Docker 镜像
  └─ 不含 ODL/Java（所有 KB PDF 解析都异步走 kb-worker）
```

**Dockerfile 改造**：`Dockerfile.worker` 需要增加 `openjdk-11-jre-headless` 和 `opendataloader-pdf[hybrid]`。backend `Dockerfile` 不需要（不做同步 fallback）。

**docker-compose.yml**：
- 不新增 `odl-hybrid` 服务。ODL 的 hybrid server 由 `opendataloader_pdf.convert(hybrid=...)` 在进程内自动管理
- 新增 `kb-worker` 服务：复用 `Dockerfile.worker`，command 改为 `arq app.kb_worker.KBWorkerSettings`

**理由**：ODL Python SDK 的 `convert()` 函数会自动启动内嵌 JVM 进程，不需要单独的 HTTP server。走 sidecar 反而增加了临时文件跨容器传输的复杂度。

---

## 7. 迁移、灰度与回滚

### 7.1 迁移策略

- 历史 PDF 文档全部回填为 `legacy`
- 不做自动批量重解析
- 新上传 PDF 从切换点开始使用新的默认策略

### 7.2 灰度策略

分两步上线：

1. 先上线 ODL，默认 `opendataloader`
2. 再在 `VLM_OCR_ENABLED=true` 后放开 GLM-OCR 选项

### 7.3 回滚策略

- 一级回滚：将默认策略切回 `opendataloader`
- 二级回滚：设置 `KB_PDF_ENGINE_ROUTER_ENABLED=false`，所有 KB PDF 回退到 `legacy`
- 已有文档的 `parse_strategy` 不自动改写；仅影响后续任务执行入口

### 7.4 运维 Runbook（冻结）

#### 场景 A：文档卡在 pending/running（Redis 故障恢复后）

```text
1. 确认 Redis 已恢复（redis-cli ping → PONG）
2. 调用 POST /api/v1/kb/repair
3. 检查返回：repaired > 0 表示已入队修复；skipped_unknown > 0 表示仍有 Redis 问题
4. 等待 kb-worker 处理完毕（观察 KB 列表状态变化）
5. 成功判定：所有文档 parse_status 非 pending/running
```

#### 场景 B：PG FTS / Qdrant 远端索引丢失

```text
阶段 1：入队
1. 确认 PG FTS / Qdrant 服务已恢复
2. 调用 POST /api/v1/kb/rebuild-remote-index
3. 检查返回：enqueued > 0 表示已入队
4. 若 has_more=true → 重复调用直到 has_more=false
5. 注意：has_more=false 只表示"已全部入队"，不表示"已全部完成"

阶段 2：等待执行完成
6. 查询 KB 文档列表，观察 index_status in ('queued','running') 的文档数
7. 等待该数归零（kb-worker 正在逐个处理）
8. 若长时间不变，检查 kb-worker 日志和 Redis 队列

阶段 3：验证
9. 成功判定：所有文档 index_status='success'，搜索抽样返回正常结果
10. 若仍有 index_status='failed'：调用 POST /kb/reindex-all 批量重试
```

#### 操作顺序

- 两者可独立执行，不需要固定先后顺序
- 如果同时出现文档卡死 + 远端丢失，建议**先 repair 再 rebuild**（repair 先清理卡死状态，rebuild 再入队重建）
- 两个 API 共享 advisory lock，不会并发执行

---

## 8. 观测与审计

至少补充以下日志字段：

- `doc_id`
- `parse_strategy`
- `file_suffix`
- `page_count`
- `duration_ms`
- `parse_failed_pages`
- `provider_status_code`（适用于远程 API）
- `error_class`

建议增加以下指标：

- `kb_pdf_parse_total{strategy,status}`
- `kb_pdf_parse_duration_ms{strategy}`
- `kb_pdf_parse_failed_pages_total{strategy}`
- `kb_pdf_reparse_queue_total`

审计要求：

- `system_settings.updated_by`
- `kb_documents.parse_strategy`
- `kb_documents.parse_sources_json`

必须足够回答两个问题：

1. 某份文档当时是用哪个引擎解析的？
2. 管理员何时把默认引擎从 A 改成了 B？

---

## 9. 改动文件清单

### 后端

- `backend/app/parsing/kb_pdf_parser.py`：**新建**
- `backend/app/parsing/opendataloader_parser.py`：**新建**
- `backend/app/parsing/vlm_ocr.py`：**新建**
- `backend/app/services/system_settings_service.py`：**新建**
- `backend/app/api/v1/settings.py`：**新建**
- `backend/app/core/config.py`：新增配置项
- `backend/app/core/database_pg.py`：新增表/列（`parse_strategy`, `status_updated_at TIMESTAMPTZ`, `active_job_id`, `last_parse_error_text`, `last_index_error_text`）+ 幂等回填
- `backend/app/services/kb_service.py`：改造清单（7 处）：
  - `_index_document_chunks()` L165：`parsed` 参数**改为必填**，删除内部兜底解析
  - `create_kb_document()` L290：**废弃**同步解析路径，改为 INSERT pending + commit + enqueue（与 async 统一）
  - `create_kb_document_async()` L422：**删除**同步 fallback 分支，统一走 commit-then-enqueue（§2.4）
  - `reparse_kb_document()` L938：改异步入队（`_enqueue_reparse()`）
  - `reindex_kb_document()` L973：改为 index-only（从本地 chunks 读取，不解析）
  - `reindex_all_kb_documents()` L983：重命名为 `batch_enqueue_failed_reindex()`，仅对 `index_status=failed` 批量入队
  - `check_kb_readiness()` L752：**不改**（远端刷新期间 `is_searchable=false` + `index_status=running`，readiness 正确报告"未就绪"）
- `backend/app/services/kb_service.py`：`_index_document_chunks()` L253 改为从 `parsed.parse_failed_pages` + `parsed.parse_sources` 读取
- `backend/app/services/kb_service.py`：`ensure_kb_chunk_index()` L434 改为轻量发现 + 入队（不再调 parse_kb_document）
- `backend/app/services/kb_service.py`：`sync_external_kb_index()` L469 **本期禁用**（见下方说明）
- `backend/app/main.py`：移除 startup 中 `_sync_kb_background()` 调用（L86-L95）
- `backend/app/services/kb_service.py`：新增 `_check_doc_ingest_lock()` + `_enqueue_reparse()` + `_enqueue_reindex()` 统一互斥入队函数
- `backend/app/services/kb_service.py`：`_decompose_parse_status()` 移至 `app.core.parse_status_util`，本文件改为 import
- `backend/app/services/kb_service.py`：新增 `rebuild_remote_index(conn)` + `_enqueue_rebuild_reindex(conn, doc_id)`（重写自 `sync_external_kb_index()`）
- `backend/app/parsing/docling_parser.py`：`ParseResult` 新增 `parse_failed_pages: int = 0` + `parse_sources: list[str] | None = None`
- `backend/app/services/upload_service.py`：`create_pending_kb_document()` 补写 `parse_strategy`（PDF 读默认，非 PDF 写 NULL）
- `backend/app/services/ingest_service.py`：`enqueue_library_ingest()` 删除同步 fallback 分支；enqueue 改走 `arq:kb_ingest` 队列；enqueue 失败回写 `parse_status=failed, index_status=failed`；返回值契约冻结为：成功 → `"queued"`，失败 → 抛 `IngestEnqueueError`（不再返回 `"success"`）
- `backend/app/services/library_file_service.py`：`reprocess_file()` L361 **两个分支明确定义**：
  - **已有 kb_document**（L389 分支）：语义与 reparse 完全对齐。改为调用 `_enqueue_reparse()` 统一入队。enqueue 失败时恢复旧状态，不标记 failed
  - **无 kb_document**（L399 分支，`create_pending_kb_document()` 新建 placeholder）：语义与新上传对齐。走 commit-then-enqueue，enqueue 失败时标记 `parse_status=failed`
  - 不再直接调 `enqueue_library_ingest()`
- `backend/app/api/v1/library.py`：library upload 循环中 enqueue 失败时记入 `result.failed`，不中断批次（§2.5）
- `backend/app/worker.py`：`functions` 只保留 `run_review_workflow`，移除 `index_kb_document`
- `backend/app/kb_worker.py`：**新建**，定义 `KBWorkerSettings`（`queue_name='arq:kb_ingest'`，functions=[`index_kb_document`, `reindex_kb_document`]，`job_timeout=1800`，`max_jobs=2`）
- `backend/app/core/parse_status_util.py`：**新建**，从 `kb_service.py` 迁入 `_decompose_parse_status()`
- `backend/app/api/v1/kb.py`：
  - `upload_kb_documents()`：改用 `JSONResponse(status_code=201|207|503)`，不再 `return ok(...)`
  - `reparse_kb()`：改用 `JSONResponse(status_code=202)`
  - `reindex_kb()`：同上
  - `reindex_all_kb()`：加 `require_role("admin")`，改用 `JSONResponse`
  - **新增** `repair_kb()`：`POST /kb/repair`，admin-only，调用 `ensure_kb_chunk_index()`
  - **新增** `rebuild_remote_index_kb()`：`POST /kb/rebuild-remote-index`，admin-only
- `backend/app/api/v1/features.py`：增加引擎能力标记
- `backend/app/main.py`：注册 `settings_router`（`app.include_router(settings_router, prefix=settings.api_prefix)`）
- `backend/Dockerfile`：**不改**（backend 不执行 KB PDF 解析，不需要 ODL 运行时）
- `backend/Dockerfile.worker`：增加 `openjdk-11-jre-headless` + `opendataloader-pdf[hybrid]`（kb-worker 是异步索引主路径，必须有 ODL 运行时）
- `backend/pyproject.toml`：增加 ODL 依赖
- `backend/app/schemas/common.py`：扩展 `fail()` 支持可选 `data` 参数
- `docker-compose.yml`：新增 `kb-worker` 服务
- `.env.example`：新增配置说明

### 前端

- `frontend/src/lib/api.ts`：新增 settings API、扩展 `KbDocument` 类型
- `frontend/src/app/(admin)/kb/page.tsx`：新增解析配置卡片、引擎列、异步重解析交互

### 基础设施

#### 部署镜像改造范围

| 镜像 | 用途 | 需要 ODL+Java? | 改动 |
|------|------|:---:|------|
| `backend/Dockerfile` | FastAPI（不做同步 fallback，ensure_kb_chunk_index 只入队） | **否** | 不加 ODL |
| `backend/Dockerfile.worker` | ARQ worker + kb-worker（异步 KB 索引） | **是** | 加 Java 11 + `opendataloader-pdf[hybrid]` |
| scheduled-worker（复用 Dockerfile） | 定时任务 worker | 否 | 不改 |
| scheduler（复用 Dockerfile.worker） | APScheduler 进程 | 是（共享 Dockerfile.worker 镜像，接受此开销；scheduler 进程不执行解析，ODL runtime 不会被加载） | 随 Dockerfile.worker 一起带上 |

**理由**：`create_kb_document_async()` 不再做同步 fallback（§2.4），`ensure_kb_chunk_index()` 只入队不解析（§4.5）——backend 进程不需要 ODL 运行时。只有 kb-worker 需要。

### 脚本/测试

- `backend/scripts/reparse_all_kb.py`：改为批量入队模式（不再同步重跑），尊重 `parse_strategy`
- `backend/tests/...`：新增设置服务、迁移、解析路由、API、worker 测试

---

## 10. 实施计划

| 阶段 | 内容 | 产出 | 工期 |
|------|------|------|------|
| Step 0 | ODL + ARQ PoC | ODL：Python SDK 调用验证 / JSON 输出 schema / 性能结论；ARQ：`Job.status()` 行为验证 / `_job_id` 对账验证 / 版本兼容结论 | 1 天 |
| Step 1 | schema + system settings + backfill | `parse_strategy`、`system_settings` | 0.5 天 |
| Step 2a | VLM OCR 解析器 + 统一 parser adapter | `vlm_ocr.py`、KB PDF 路由入口 | 0.5 天 |
| Step 2b | ODL 解析器接入（依赖 Step 0） | `opendataloader_parser.py`、ODL schema 适配 | 0.5 天 |
| Step 3 | worker 隔离 + kb_service 异步状态流 + library 共享入口 | commit-then-enqueue、kb-worker、repair、library 适配 | 1.5 天 |
| Step 4 | API + 前端配置 UI + 上传 UX（207） | settings API、KB 页面改造、partial success 展示 | 1 天 |
| Step 5 | 测试、联调、灰度、文档 | 回归测试 + repair 验证 + `.env.example` + rollout | 1.5 天 |
| **合计** |  | **约 6.5 天**（含 ARQ PoC + worker/repair/partial success 联调缓冲） | |

并行关系：

- Step 2a 可与 Step 0 并行推进
- Step 2b 需要等待 Step 0 产出的 ODL PoC 结论

---

## 11. 测试与验收

### 11.1 单元测试

- `system_settings_service`
  - 默认值读取
  - DB 覆盖 env
  - 非法 strategy 拒绝
- `kb_pdf_parser`
  - PDF + `legacy`
  - PDF + `opendataloader`
  - PDF + `vlm_ocr`
  - 非 PDF + `NULL`
- `kb_service`
  - 新上传 PDF 正确固化 `parse_strategy`
  - 历史 PDF 重解析仍走 `legacy`
  - reparse API 只入队不阻塞
  - reindex API 只做 index-only（不调解析器）
  - 同一 doc_id pending/running 时拒绝再次入队（409）

### 11.2 集成测试

- mock ODL 进程内调用成功，PDF 入库并产生 chunks
- mock ODL 进程内调用失败（Java 不可用），文档 `parse_status=failed`
- mock GLM API 部分页失败，`parse_failed_pages > 0` 且整体成功
- mock GLM API 全部失败，文档 `parse_status=failed`
- reparse API 返回 202 + `{parse_status: "pending"}`（不含 index_status=queued）
- reindex API（`parse_status=success AND index_status=failed` 时）返回 202，仅重试远端索引
- reindex API（`index_status != failed` 时）返回 400
- reparse/reindex 互斥：reindex 运行中再触发 reparse → 409
- KB 页面读取默认引擎并成功修改
- **入队失败分支**（§2.4 契约验证）：
  - mock Redis 不可用，KB 页面新上传 → 返回 503，文档行 `parse_status=failed`
  - mock Redis 不可用，Library 上传 → 返回 503，文档行 `parse_status=failed`
  - mock Redis 不可用，reparse → 返回 503，文档状态恢复到入队前
  - mock Redis 不可用，reindex → 返回 503，文档状态恢复到入队前
- **多文件上传 partial failure**（§2.5 契约验证）：
  - 3 文件上传，第 2 个 enqueue 失败 → 返回 207，第 1/3 个 `index_status=queued`，第 2 个 `parse_status=failed`
  - 全部 enqueue 失败 → 返回 503
  - 已落盘的 files 行和磁盘文件不清理
- **Library 上传共享入口**：
  - Library 上传 PDF → `create_pending_kb_document()` 写入正确的 `parse_strategy`
  - Library 上传 → `enqueue_library_ingest()` 走 `arq:kb_ingest` 队列
  - Library 上传 enqueue 失败 → 不做同步 fallback，文档 `parse_status=failed`
  - `library_file_service.reprocess_file()` enqueue 失败 → 恢复旧状态（与 reparse 一致），返回 503，不标记 failed
- **startup repair**（§2.4 补偿，基于 active_job_id + Redis 对账，不依赖时间阈值）：
  - 文档卡在 `pending` + job 不在 Redis → 重新入队
  - 文档卡在 `running` + job 不在 Redis → 回写 `parse_status=failed`
  - 文档卡在 `index_status=running` + job 不在 Redis → 复位 parse_status=success + 入队 reindex
  - 进程崩溃模拟（DB 已 commit 未 enqueue）→ 下次启动修复
  - kb-worker startup 也执行 repair（与 backend startup 同逻辑，advisory lock 互斥）
- **repair advisory lock 竞争**：
  - 两个进程并发调用 `ensure_kb_chunk_index()` → 只有一个获取锁并执行 repair，另一个跳过
  - 获取锁的进程完成后释放 → 后续进程可正常获取
- **`POST /kb/repair` API**：
  - admin 调用成功 → 返回 repair 摘要
  - 非 admin 调用 → 403
  - 锁已被占用 → 409
  - Redis 不可达 → 200 + `skipped_unknown > 0`
- **`POST /kb/rebuild-remote-index` API**：
  - 远端索引清空后调用 → 全量入队 reindex，返回 202 + enqueued 数
  - 有活跃 ingest 的文档 → 跳过，`skipped_active > 0`
  - 无本地 chunks 的文档 → 跳过，`skipped_no_chunks > 0`
  - 锁已被占用 → 409
  - **rebuild 与活跃 ingest 并发**：文档 A 正在 reparse（active_job_id IS NOT NULL）→ rebuild 跳过文档 A，不入队不修改状态
  - **rebuild 部分 enqueue 失败**：Redis 中途抖动 → 部分文档入队成功，部分失败记入 `failed_enqueue` + `errors[]`，批次不中断
  - **rebuild 节流**：250 个文档中只入队前 200 个 → `has_more=true`，再次调用入队剩余
- **远端刷新搜索可见性**：
  - 远端 delete 执行后、upsert 完成前 → 搜索该文档返回空结果（`is_searchable=false`）
  - 远端刷新全部完成 → 搜索返回新结果（`is_searchable=true`）
  - 远端刷新失败 → `is_searchable=false`，用户可重建索引
- **外部索引失败分支**：
  - PG FTS 删除失败 → `index_status=failed`, `is_searchable=false`, `last_index_error_text` 有值
  - Qdrant 删除成功但 upsert 失败 → 同上
  - 成功 reparse 后 `last_parse_error_text` 和 `last_index_error_text` 均被清空
  - 成功 reindex 后 `last_index_error_text` 被清空，`last_parse_error_text` 不变
- **启动补偿分支**：
  - `ensure_kb_chunk_index()` 发现无 chunks 文档 → 入队 `index_kb_document`，不阻塞启动
  - `ensure_kb_chunk_index()` 发现 `index_status=failed` → 入队 `reindex_kb_document`，不阻塞启动
  - Redis 不可用时 → log warning，启动正常完成
- **队列隔离验证**：
  - KB job 在 `arq:kb_ingest` 队列执行，不影响 review workflow 的默认队列

### 11.3 迁移测试

- 老库升级后：
  - 历史复合 `parse_status` 被归一化为纯状态 + `parse_sources_json`
  - 例如 `success_textlayer_ocrmypdf -> parse_status='success' + parse_sources_json=["textlayer","ocrmypdf"]`
  - 历史 PDF 文档 `parse_strategy = legacy`
  - 历史非 PDF 文档 `parse_strategy IS NULL`
  - 不破坏现有 `parse_sources_json`

### 11.4 验收标准

| 场景 | 预期 |
|------|------|
| KB 页面新上传 PDF，默认策略为 ODL | 文档创建时写入 `parse_strategy=opendataloader`，入队到 `arq:kb_ingest` |
| Library 上传 PDF | 同上，`create_pending_kb_document()` 写 `parse_strategy`，`enqueue_library_ingest()` 走 `arq:kb_ingest` |
| 上传后管理员切换默认引擎 | 已排队文档仍按创建时的 `parse_strategy` 执行 |
| 历史 PDF 点击重解析 | 仍按 `legacy` 执行 |
| `parse_status=success AND index_status=failed` 时点击重建索引 | 仅重试远端步骤 3-4，不重新解析 |
| `index_status=success` 时点击重建索引 | 返回 400，按钮前端不显示 |
| `parse_status=failed` 时点击重建索引 | 返回 400，按钮前端不显示 |
| 非 PDF 上传 | `parse_strategy=NULL`，继续走现有 `parse_document()` |
| ODL 不可用 | `parse_status=failed`，旧 chunks 保持可搜索 |
| GLM 超过页数上限 | 快速失败并记录错误摘要 |
| 修改默认引擎 | 仅影响后续新上传 PDF |
| 切换到 VLM 时 | 前端弹出确认对话框提示外发风险 |
| 多文件上传部分 enqueue 失败 | 207 + partial_success，已入队文件正常，失败文件 `parse_status=failed` |
| Redis 不可用时上传 | 503，不做同步 fallback |
| 进程崩溃后重启 | startup repair 重新入队卡住的文档 |
| 前端列表 | 可同时看到状态和实际解析引擎 |

---

## 12. 明确不做

- 不在本期让用户“每次上传都手动选引擎”
- 不在本期自动把历史 PDF 批量迁移到 ODL/VLM
- 不删除 `docling_parser.py`、`ocrmypdf_runner.py`、`paddle_ocr.py` 相关 legacy 代码路径
- 不修改非 KB 场景的 PDF 解析行为

#### sync_external_kb_index() 处理（冻结）

**本期禁用** `sync_external_kb_index()`（`kb_service.py:469`）和 `main.py` 中的 `_sync_kb_background()` 调用。

**原因**：该函数按本地/远端 chunk 总量差异做 upsert 推送，不检查 `index_status`、`is_searchable`，也不遵守新方案的"先删后写 + index_status=failed"语义。如果保留，会把本应下线搜索的文档重新推到远端索引，破坏新的状态机。

**替代方案**（旧职责由两个新机制分拆接管）：
- **repair**（`ensure_kb_chunk_index()`）：负责文档级卡死/失败补偿——发现无 chunks、`index_status=failed`、stale 状态的文档并入队修复
- **rebuild_remote_index**（`POST /kb/rebuild-remote-index`）：负责远端索引整体丢失/漂移恢复——按本地 kb_chunks 全量入队重建
- 两者都遵守新的 doc 级状态机和 `is_searchable` 语义

**改造**：
- `main.py`：删除 `_sync_kb_background()` 函数和 startup 中的 `threading.Thread(target=_sync_kb_background).start()` 调用
- `kb_service.py`：`sync_external_kb_index()` **重写**为 `rebuild_remote_index(conn)`（见下方说明），遵守新状态机

**远端索引漂移恢复**：旧职责由 `rebuild_remote_index()` + `POST /kb/rebuild-remote-index` 接管。正式契约见 §4.4 运维 API，实现 helper 见 §4.4 `_enqueue_rebuild_reindex()` 伪代码。

| | 旧 `sync_external_kb_index()` | 新 `rebuild_remote_index()` |
|--|--------|--------|
| 触发 | startup 后台线程 | admin 手动 API |
| 执行模型 | 同步 batch upsert | 异步入队，kb-worker 执行 |
| 粒度 | 总量比较 | doc 级入队 |
| 状态感知 | 不看 index_status | 跳过活跃文档 |
| 失败处理 | 静默 | 入队失败记 errors[]，worker 失败写 index_status=failed |
| 节流 | 无 | 单次最多入队 200 个 |

#### 批量/维护入口处理（冻结）

| 入口 | 当前行为 | 本期改造 |
|------|---------|---------|
| `/kb/reindex-all` | 同步逐个重解析+重索引，无权限控制 | **改为调用 `batch_enqueue_failed_reindex()`**：仅对 `index_status='failed'` 文档批量入队 reindex job，返回入队数。**加 `require_role("admin")`**。不再同步阻塞 |
| `reparse_all_kb.py` 脚本 | 同步逐个重跑 | **改为批量入队**：连接 DB 查 active 文档，逐个入队 ARQ job。脚本不做解析，只入队 |
| `ensure_kb_chunk_index()` | 启动时同步补空索引 | **改为发现+入队**（见 §4.5 ensure_kb_chunk_index 改造规则） |
| `reindex_all_kb_documents()` | 同步逐个 parse+index | **改为** `batch_enqueue_failed_reindex()`：仅对 `index_status='failed'` 文档批量入队 `reindex_kb_document` job。由 `/kb/reindex-all` 调用 |

#### 运维 API（本期新增，冻结）

运维 API 的正式契约见 §4.4"运维 API"节。此处仅说明使用场景：
- **`POST /kb/repair`**：Redis 故障恢复后手动补偿卡住文档
- **`POST /kb/rebuild-remote-index`**：PG FTS/Qdrant 运维事故后全量重建远端索引
