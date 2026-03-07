# Admin 资料导入中心方案

> **修订记录**：已合并评审文档 `library-import-center-review.md` 中 F1-F28 全部修正。

## Summary

在现有 `library + ingest + reprocess` 基础上，新增一个 **admin-only 的资料导入中心**，用于从**服务器本地目录**批量导入 **system scope** 资料，并在同一页面完成：

- 目录扫描与预检查
- 批量导入与进度追踪
- parse / index / graph 构建结果验证
- 导入结果与失败明细展示

第一版只做 **系统资料导入**，只支持 **服务器本地目录**。PR14 评测剥离到独立页面（见 §6）。

## Key Changes

### 1. 后端：导入批次模型（F1 修正：砍掉 import_items）

只建一张 `library_import_jobs` 表，**不建** `library_import_items`：

- `library_import_jobs`
  - `job_id` (PK)
  - `source_path` — 扫描的本地目录绝对路径
  - `target_folder_id` — 目标 folder
  - `default_doc_type` — 导入文件的文档类型（guideline / consensus / paper / other）
  - `recursive` — 是否递归子目录
  - `status` — `scanned → importing → completed | failed | cancelled | archived`
  - `scan_result_json` — scan 阶段的预览结果（候选文件列表、统计）
  - `imported_file_ids text[]` — 本次导入成功创建的 file_id 列表
  - `skipped_files jsonb` — 跳过的文件及原因（`[{path, reason, existing_file_id?}]`）
  - `failed_files jsonb` — 导入失败的文件及错误（`[{path, error}]`）
  - `stats_json` — 统计计数（total, imported, skipped, failed）
  - **F28**：scan 阶段必须限制最大候选文件数（`IMPORT_MAX_SCAN_FILES`，默认 500）。超出时 scan 返回错误，提示管理员缩小目录范围或分批导入。进度更新使用 `array_append` / `jsonb_concat` 增量写入，避免每次重写整行大 payload：
    ```sql
    UPDATE library_import_jobs
    SET imported_file_ids = array_append(imported_file_ids, %s),
        stats_json = jsonb_set(stats_json, '{imported}', ...)
    WHERE job_id = %s
    ```
  - `created_by`, `created_at`, `started_at`, `ended_at`

查看 job 详情时，JOIN `files` + `kb_documents` 获取每个已导入文件的**实时状态**：
```sql
SELECT f.file_id, f.file_name, f.lifecycle_status,
       kd.doc_type, kd.parse_status, kd.index_status, kd.is_searchable
FROM files f
LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
WHERE f.file_id = ANY(job.imported_file_ids)
```

**理由**：系统已有 `files.lifecycle_status` + `kb_documents.{parse_status, index_status, is_searchable}` 两套状态追踪。再引入 import_items 会形成三套并行系统，且 ARQ worker 完成 ingest 后不会回调 import_items 表，状态必然漂移。

### 2. 后端：新增导入中心 API

新增 admin-only 接口，统一挂在 `library` 域下：

- `POST /api/v1/library/import-jobs/scan`
  - 输入：`source_path`、`target_folder_id`、`recursive`、`default_doc_type`
  - 输出：扫描预览（候选文件数、总大小、重复文件、不可导入文件），结果存入 job 表（`status=scanned`）
  - 预检查：
    - 路径白名单校验（见 §7 安全约定）
    - 扩展名必须符合现有 library 上传支持范围
    - 去重：**只在 system scope 内** SHA256 去重决定是否跳过（F9 修正）；跨 scope 重复仅在预览中提示"已存在于用户 XXX 资料库"，不阻止导入
- `POST /api/v1/library/import-jobs/{job_id}/start`
  - 用户确认 scan 结果后触发导入（`status: scanned → importing`）
  - **F19 修正：原子幂等启动**。状态转换必须使用 CAS（compare-and-swap）：
    ```sql
    UPDATE library_import_jobs SET status='importing', started_at=now()
    WHERE job_id = %s AND status = 'scanned'
    ```
    若 affected rows = 0，说明 job 已不在 `scanned` 状态（重复点击、并发请求），立即返回 409 Conflict。保证同一 job 只有一个 runner 实例。
  - **F13 + F14 修正：启动时快照验证**。scan 阶段已为去重计算了每个候选文件的 SHA256，在 `scan_result_json` 中存储 `{path, size, sha256}`。start 执行时 `import_local_file()` 流式 copy 过程中自然计算出 SHA256，与快照比对：
    - SHA256 不一致 → 标记 `failed`（reason: `"changed_after_scan"`），删除已 copy 的临时文件，不导入
    - 文件缺失 → 标记 `failed`（reason: `"missing_after_scan"`）
    - 一致 → 正常导入
  - 不额外增加 I/O 开销（SHA256 在 copy 时顺带完成），且比 size+mtime 更可靠（防 same-size 替换和 mtime 保留）
- `GET /api/v1/library/import-jobs`
  - 返回批次列表与摘要
- `GET /api/v1/library/import-jobs/{job_id}`
  - 返回 job 详情 + JOIN 查询已导入文件的实时状态
- `POST /api/v1/library/import-jobs/{job_id}/retry-failed`
  - 仅重试 `failed_files` 中的项
- `POST /api/v1/library/import-jobs/{job_id}/archive`（F7 + F17 修正：批次回滚）
  - 将该 job 导入的 files 标记为 `lifecycle_status='archived'`
  - 将关联的 kb_documents 设为 `is_searchable=false`
  - **F17 + F20**：归档必须覆盖**所有检索路径**。当前 fallback 路径 `list_retrieval_chunks_for_skills()` 读的是 `kb_chunks` 表（不是 `retrieval_chunks`），且不检查 `kb_documents.is_searchable` 或 `files.lifecycle_status`。因此 archive 必须同时：
    - 删除关联的 `kb_chunks` 行（fallback 检索源）
    - 删除关联的 `retrieval_chunks` 行（主检索栈 FTS 源）
    - 删除 Qdrant 中对应的向量点（如已索引）
    - 仅设 `is_searchable=false` 不够——必须物理移除 chunk 数据，或在所有 chunk 查询路径加 JOIN 过滤（但后者侵入面太广，v1 推荐直接删 chunks）
  - **F25 + F26**：同时删除或禁用关联的 `skill_kb_bindings` 行（`SET enabled=false` 或 `DELETE`）。此外，将关联 `kb_documents.index_status` 降级为 `'archived'`（新增状态值），使其从 `get_selectable_kb()`（过滤 `index_status='success'`）的结果集中消失。`bind_existing_doc()` 也必须拒绝 `index_status='archived'` 的文档。这样即使清理绑定后，已归档文档也无法通过 KB 选择/重绑 UI 复活
  - job 状态转为 `archived`
  - 不做物理删除文件本体，逻辑归档即可

权限固定为：

- 全部接口 `require_admin`
- 只允许导入 `system scope`
- 目录读取仅允许位于 `LIBRARY_IMPORT_ROOTS` 白名单内的路径

### 3. 后端：导入 service 层（F3 + F6 修正）

不要新写一套导入处理器，直接复用已有链路，但新增 `import_local_file()` 入口：

```python
# 在 upload_service.py 或新建 import_service.py
def import_local_file(conn, *, source_path: Path, user_id: str,
                      folder_id: str = None,
                      doc_type: str = "unknown",
                      expected_sha256: str = None) -> dict:
    file_id = generate_id()
    final_dest = uploads_dir / f"{file_id}{source_path.suffix}"
    # F16 修正：先写临时文件，成功后 atomic rename
    tmp_dest = uploads_dir / f".tmp_{file_id}{source_path.suffix}"
    sha256 = hashlib.sha256()
    try:
        with source_path.open("rb") as src, tmp_dest.open("wb") as dst:
            while chunk := src.read(8 * 1024 * 1024):  # 8MB, F11
                sha256.update(chunk)
                dst.write(chunk)
        digest = sha256.hexdigest()
        # F14：如果提供了 scan 时的 SHA256，校验一致性
        if expected_sha256 and digest != expected_sha256:
            tmp_dest.unlink(missing_ok=True)
            return {"status": "failed", "reason": "changed_after_scan"}
        # 1. system scope SHA256 去重检查（F9：仅 system scope）
        #    若重复则删除 tmp_dest，返回 skipped
        # 2. atomic rename: tmp_dest → final_dest
        tmp_dest.rename(final_dest)
        try:
            # 3. INSERT files 行（source_channel='directory_import'）
            # 4. create_pending_kb_document(doc_type=doc_type)  ← 必须透传 doc_type
            # 5. enqueue_library_ingest()
            return {"file_id": ..., "doc_id": ...}
        except Exception:
            # F21：rename 成功但 DB 失败 → 清理 final_dest（不是 tmp_dest）
            final_dest.unlink(missing_ok=True)
            raise
    except Exception:
        # copy 阶段失败 → 清理 tmp_dest
        tmp_dest.unlink(missing_ok=True)
        raise
```

**关键修正**：
- **F6**：`create_pending_kb_document()` 当前硬编码 `doc_type='unknown'`。必须修改该函数接受 `doc_type` 参数（默认 `'other'` 保持向后兼容，F22：对齐现有 KB 枚举），导入时透传 job 的 `default_doc_type`。否则 guideline/consensus 文档会跳过 LinearRAG 图谱构建。
- **F3**：不伪造 `UploadFile`，copy 到 `uploads_dir` 保证 `stored_path` 与现有 ingest 流程一致。
- **F11**：使用流式读取（8MB 分块）同时计算 SHA256 并写入目标文件，避免大文件全量加载到内存。
- **F14**：scan 时已计算的 SHA256 作为 `expected_sha256` 传入，copy 完成后校验一致性。
- **F16 + F21**：先写入 `.tmp_` 前缀临时文件，全部完成后 `rename()` 到最终路径。rename 后 DB 步骤失败则清理 `final_dest`（不是 `tmp_dest`）。启动恢复时清理 `uploads_dir/.tmp_*` 孤儿文件，以及扫描 `uploads_dir` 中无对应 `files` 行的 finalized 文件并清理。

其他复用：
- 异步 ingest：复用 `enqueue_library_ingest`
- inline context：目录导入默认不做 chat fast path，直接走正式资料链路
- reprocess：继续复用现有 `/library/files/{id}/reprocess`
- **F23**：`reprocess_file()` 必须检查 `files.lifecycle_status`，拒绝 archived 文件的 reprocess 请求（返回 409）。否则管理员可通过 reprocess 将已归档文档重新写入检索索引，破坏 archive 回滚保证。ingest/index 链路也应在写入 `is_searchable=true` 前检查 file 是否 archived

重复策略第一版固定为（F9 修正）：

- **去重判定范围：仅 system scope**。只有 system scope 内已存在相同 SHA256 且文件仍有效时才标记为 `skipped_duplicate`
- 用户 scope 存在相同文件**不阻止**系统导入（因为 visibility_scope 不同，用户文档不能替代系统文档）
- scan 预览中跨 scope 重复作为信息提示（"该文件已存在于用户 XXX 资料库"），不影响导入决策
- 第一版不做覆盖更新，不做版本替换

### 4. 后端：目录映射策略（F4 修正：v1 平铺）

v1 简化为**平铺到 target_folder**：

- 用户选一个目标 folder，所有文件无论原始目录层级都导入到该 folder
- 管理员通常是批量导入同类文件（指南、共识），不需要保留原始目录结构
- 后续版本再加目录→folder 自动映射

### 5. 前端：新增导入中心页面

新增 admin 页面，路由：`(admin)/import-center/page.tsx`（S4：避免与 `library/page.tsx` 嵌套冲突）

页面结构固定为 3 区（F2 修正：评测剥离）：

- **导入配置区**
  - `source_path`
  - `target_folder`（选择器）
  - `recursive`
  - `default_doc_type`（guideline / consensus / paper / other）
- **扫描预览区**
  - 可导入文件数
  - 重复文件数（含"已存在于 XXX 资料库"提示）
  - 不支持文件数
  - 文件清单预览
- **导入执行与结果区**
  - 确认后启动 job
  - 进度轮询（`setInterval` 3s，S1）
  - parse/index/graph 成功率（JOIN 实时查询）
  - 失败明细 + 重试按钮
  - 归档（archive）按钮

前端交互固定为：

- 先扫描（`status=scanned`），确认后才导入（`status=importing`）（S2）
- 扫描失败要显示明确错误，不静默吞掉
- 导入过程中使用 3s 轮询刷新 job 详情

### 6. PR14 评测：剥离到独立页面（F2 修正）

PR14 评测从导入中心剥离，放到独立页面 `/admin/eval`：

- 管理员运行全局基线评测的独立入口
- `POST /api/v1/eval/run` — 触发全局 NER gold set 评测
- `GET /api/v1/eval/latest` — 获取最近一次评测结果
- 评测结果存入独立 `eval_runs` 表（不绑定 import job）
- 导入中心底部可显示"系统最近一次评测结果"摘要 + 链接（只读引用，不提供触发按钮）

### 7. 安全约定（F5 + F8 修正）

**白名单配置**：
- 环境变量：`LIBRARY_IMPORT_ROOTS=/data/imports,/data/kb`（逗号分隔）
- 默认空 = 导入功能禁用（安全默认）
- 在 `config.py` 解析为 `import_roots: list[Path]`

**路径校验**（防穿越 + 防 symlink 逃逸）：
```python
resolved = Path(source_path).resolve()  # 解析 symlink
for root in config.import_roots:
    resolved_root = root.resolve()
    if resolved.is_relative_to(resolved_root):
        break
else:
    raise ValueError("path not in allowed import roots")
```
必须对 source_path **和** 配置 roots 都调用 `resolve()`，raw path-prefix 检查不够。

**执行拓扑约定**（F8 + F10 + F12 + F15 + F18 修正）：
- v1 假设**单节点部署**
- `POST .../start` 接口立即返回（`status=importing`），文件 copy + enqueue 在**同节点后台线程**中执行，避免大批量导入阻塞 HTTP 请求导致网关超时
- **F18 + F27**：导入工作是阻塞文件 I/O + 同步 psycopg 调用，不能直接跑在 asyncio 事件循环中。必须使用**模块级 `ThreadPoolExecutor.submit()`**，与 `general_task_service._run_task()` 保持一致（当前路由是同步 `def` handler，不适合 `asyncio.get_event_loop().run_in_executor()`）：
  ```python
  import_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="import")

  def _run_import_job_sync(job_id: str):
      """在线程池中执行，使用同步 DB 连接"""
      with get_sync_connection() as conn:
          # 所有 job 状态更新、文件/doc 插入都用这个独立同步连接
          ...

  # 在路由中启动（F24：必须先 commit 再 dispatch）
  conn.execute("UPDATE library_import_jobs SET status='importing' ...")
  conn.commit()  # CAS 结果必须先持久化
  try:
      import_executor.submit(_run_import_job_sync, job_id)
  except Exception:
      # F27：submit 失败时回退 job 状态
      conn.execute("UPDATE library_import_jobs SET status='failed', ...")
      conn.commit()
      raise
  ```
- **F24**：CAS 状态更新（`scanned → importing`）必须**先 commit 再 dispatch** 后台线程。当前 `get_db()` 在请求 teardown 才 commit；如果先 dispatch 线程、后 commit，后台线程的独立连接可能读到旧状态。路由中应显式 commit CAS 更新后再调 `submit()`
- **F15**：后台线程必须获取独立 DB 连接，不得复用请求作用域的 `get_db()` 连接
- 每处理完一个文件即更新 job 的 `imported_file_ids` / `failed_files` / `stats_json`，前端 3s 轮询可看到实时进度
- copy 到 `uploads_dir` 后才 enqueue ingest 到 ARQ worker
- 多节点部署需要 `LIBRARY_IMPORT_ROOTS` 和 `uploads_dir` 均为共享挂载点（NFS/共享卷）

**中断恢复**（F12 修正）：
- 进程崩溃/重启后，`status=importing` 的 job 成为"孤儿"。应用启动时执行恢复扫描：
  - 查找 `status='importing'` 且 `started_at` 超过 `IMPORT_JOB_TIMEOUT`（默认 30 分钟）的 job
  - 对已有 `imported_file_ids` 的部分保留（文件已 copy 并 enqueue，ingest 会正常完成）
  - `scan_result_json` 中剩余未处理的文件移入 `failed_files`（reason: `"interrupted"`）
  - job 状态转为 `completed`（部分成功）或 `failed`（全部未处理）
  - 管理员可通过 `retry-failed` 接口重试被标记为 interrupted 的文件
- 不做自动恢复执行（避免启动时长不可控），只做状态收敛 + 提供重试入口
- **F16 + F21 补充**：启动时清理 `uploads_dir/.tmp_*` 孤儿临时文件；同时扫描 `uploads_dir` 中无对应 `files` 表行的 finalized 文件并清理（处理 rename 后 DB 插入失败的情况）

## Test Plan

必须覆盖：

- 后端单元测试
  - 白名单目录校验（含 symlink 逃逸、`../` 穿越）
  - 扫描预览统计
  - SHA256 去重仅限 system scope（跨 scope 不阻止导入）
  - `import_local_file()` 正确透传 `doc_type`
  - job 状态流转（scanned → importing → completed）
  - start 时快照验证（size+mtime 变化 → failed）
  - 中断恢复（importing 超时 → 状态收敛 + retry-failed）
  - archive 归档（files archived + kb_documents non-searchable）
  - failed item retry
  - admin 权限拒绝
- 后端集成测试
  - 从临时目录导入样例文件
  - 成功生成 `files + kb_documents`，`imported_file_ids` 正确记录
  - 成功 enqueue ingest
  - job 详情 JOIN 查询返回实时状态
- 前端测试/验证
  - 扫描 → 确认 → 导入 → 查看结果主流程
  - 扫描失败/路径非法错误态
  - 导入失败项重试
  - 归档操作
- 回归测试
  - 不破坏现有 `/library/files/upload`
  - 不破坏现有 `library` 页面和 `reprocess`
  - `create_pending_kb_document()` 新增 `doc_type` 参数向后兼容

## Assumptions And Defaults

- 第一版只服务管理员
- 第一版只导入 `system scope`
- 第一版只支持服务器本地目录，不支持浏览器本地目录直读
- 第一版重复文件默认跳过（仅 system scope 内 SHA256 去重），不做覆盖更新
- 第一版目录平铺到 target_folder，不保留原始目录层级
- 第一版假设单节点部署，多节点需共享存储
- PR14 评测在独立页面 `/admin/eval`，不在导入中心内
