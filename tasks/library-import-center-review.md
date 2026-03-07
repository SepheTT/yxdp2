# Admin 资料导入中心方案评审

> **状态**：全部修正已合并回 `tasks/library-import-center-plan.md`（修订版）。

## 评审对象
`tasks/library-import-center-plan.md`

## 评审结论
方案整体方向正确，复用现有 ingest 链路的思路很好。共 **10 高 + 18 中** 风险，已全部合入方案修订版。

---

## F1（高风险）: `library_import_items` 与 `files` + `kb_documents` 形成不可同步的并行追踪

方案引入 `library_import_items` 表，状态机 `discovered → skipped_duplicate → import_pending → uploaded → enqueued → indexed | failed`。

**问题**：系统已有 `files.lifecycle_status` + `kb_documents.{parse_status, index_status, is_searchable}` 两套状态追踪。再加 import_items 形成**三套并行系统**。关键矛盾：ARQ worker 完成 ingest 后直接更新 `kb_documents.index_status='success'`（`kb_service.py:142-267`），不会回调通知 import_items 表。要保持同步要么侵入 worker（影响全局），要么轮询补偿（不可靠）。

**建议**：砍掉 `library_import_items`。`library_import_jobs` 只存：
- 批次元数据（source_path, target_folder_id, recursive, stats）
- `imported_file_ids text[]` — 本次导入创建的 file_id 列表
- `skipped_files jsonb` — 跳过的文件及原因

查看 job 详情时 JOIN `files` + `kb_documents` 获取实时状态：
```sql
SELECT f.*, kd.parse_status, kd.index_status, kd.is_searchable
FROM files f LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
WHERE f.file_id = ANY(job.imported_file_ids)
```

---

## F2（高风险）: PR14 评测放在导入中心 UI 概念错位

方案 §5 明确写"PR14 评测是全局评测，不是这批导入文件的逐文档打分"。但 UI 仍把"运行评测"按钮和结果展示放在导入 job 的"结果与评测区"。

**问题**：用户在 job 详情页点"运行评测" → 自然期望看到**这批文件**的质量评分。实际跑的是全局 NER gold set 评测，与刚导入的文件无关。且评测结果绑定到 job（`job_eval_json`），但两次运行可能因其他 job 也在导入而结果不同。

**建议**：PR14 评测从导入中心剥离。两个选项：
- **A. 独立页面**（推荐）：`/admin/eval` — 管理员运行全局基线评测的独立入口
- **B. 只读引用**：导入中心底部显示"系统最近一次评测结果"摘要 + 链接，不提供触发按钮

---

## F3（中风险）: 本地文件导入的 service 入口未定义

方案说"复用 upload_service，不伪造 UploadFile"。但 `save_uploaded_files()` 签名是 `async def save_uploaded_files(conn, *, files: list[UploadFile], ...)`，内部调 `await f.read()` 读取上传内容。本地文件不走 UploadFile。

**建议**：新增 `import_local_file()` 函数（在 `upload_service.py` 或新建 `import_service.py`）：
```python
def import_local_file(conn, *, source_path: Path, user_id: str,
                      folder_id=None, doc_type="unknown") -> dict:
    content = source_path.read_bytes()
    sha256 = hashlib.sha256(content).hexdigest()
    # 去重检查
    # copy 到 uploads_dir/{file_id}{ext}
    # INSERT files 行
    # create_pending_kb_document()
    # enqueue_library_ingest()
```
复制到 uploads_dir 保证 stored_path 与现有 ingest 流程一致，不做原地引用。

---

## F4（中风险）: 目录→folder 自动映射对 v1 过重

自动递归创建 folder 层级需处理：并发创建同名 folder 冲突、多层 parent 链、幂等性。现有 `create_folder()` 没有 `get_or_create` 语义。

**建议**：v1 简化为**平铺到 target_folder**。用户选一个目标 folder，所有文件无论原始目录层级都导入到该 folder。管理员通常是批量导入同类文件（指南、共识），不需要保留原始目录结构。后续版本再加映射。

---

## F5（中风险）: `LIBRARY_IMPORT_ROOTS` 白名单配置机制不明确

方案只说"配置项"，没定义格式、默认值、路径穿越防护。

**建议**：
- 格式：`LIBRARY_IMPORT_ROOTS=/data/imports,/data/kb`（逗号分隔 env var）
- 默认空 = 导入功能禁用（安全默认）
- 校验：`Path(source_path).resolve().is_relative_to(root)` 防 `../` 穿越和 symlink
- 在 `config.py` 解析为 `import_roots: list[Path]`

---

## F6（高风险）: 复用 `create_pending_kb_document()` 会丢弃用户选择的 `doc_type`

方案携带 `default_doc_type`，并说"复用 `create_pending_kb_document()`"。但该函数硬编码 `kb_documents.doc_type = 'unknown'`。而 ingest 阶段 trigraph 资格检查依赖 `kb_documents.doc_type`（guideline/consensus 才走 LinearRAG graph build）。

**问题**：导入的指南/共识/论文文档会因 `doc_type='unknown'` 跳过 LinearRAG 图谱构建，第一次 ingest 只完成向量索引而缺少图谱，与方案声称的"完整 vector + graph 管线"不符。

**建议**：两个选项：
- **A.** 修改 `create_pending_kb_document()` 接受 `doc_type` 参数，默认仍为 `'unknown'`（向后兼容）
- **B.** 使用已经接受 `doc_type` 的异步 KB-document 创建路径

导入 service 中必须将 job 的 `default_doc_type` 透传到 placeholder 创建。

---

## F7（中风险）: 缺少批次回滚机制，误导入不可逆

方案定位为实用的管理员批量导入工具，但 API 集中没有 job 级别的撤销/归档路径。一次错误的 system scope 批量导入需要逐文件手动清理，在方案目标的批量规模下不现实。

**建议**：新增 `POST /api/v1/library/import-jobs/{job_id}/archive` 接口：
- 将该 job 导入的 files 标记为 `lifecycle_status='archived'`
- 将关联的 kb_documents 设为 `is_searchable=false`
- 确保归档后的文档对 Chat 和 Skill 流程不可见
- job 状态转为 `archived`

v1 不需要物理删除，逻辑归档即可。

---

## F8（中风险）: 异步导入执行缺少源路径拓扑约定

方案从"服务器本地目录"导入并创建后台 job，但未定义 job 在哪个节点执行。多实例部署中，scan 在节点 A 成功（能看到挂载目录），但 import 被分发到节点 B 执行时可能无法访问同一路径。

**建议**：v1 明确约束：
- 导入 job 在 API 请求所在进程同步执行（不走 ARQ worker 分发），文件 copy 到 `uploads_dir` 后才 enqueue ingest
- 或要求 `LIBRARY_IMPORT_ROOTS` 指向所有节点共享的挂载点（NFS/共享卷）
- 在方案中注明：v1 假设单节点部署，多节点需共享存储

---

## 非阻塞建议

| # | 建议 |
|---|------|
| S1 | 进度轮询用 `setInterval` 3s 即可，不需要 SSE（导入 job 生命周期分钟级） |
| S2 | scan 结果存到 job 表（status=scanned），用户确认后才 status=importing |
| S3 | ~~去重范围扩大为全局 SHA256~~ → F9 修正：仅 system scope 去重，跨 scope 只提示不阻止 |
| S4 | 前端路由建议 `(admin)/import-center/page.tsx`，避免与 `(admin)/library/page.tsx` 嵌套冲突 |

---

## 评审总结

| # | 风险 | 问题 | 建议动作 |
|---|------|------|----------|
| F1 | 高 | import_items 三套并行追踪不可同步 | 砍表，job 存 file_ids[]，JOIN 查实时状态 |
| F2 | 高 | PR14 评测放导入中心概念错位 | 剥离到独立页面或只读引用 |
| F3 | 中 | 本地导入 service 入口未定义 | 新增 import_local_file()，copy 到 uploads_dir |
| F4 | 中 | 目录→folder 映射过重 | v1 平铺到 target_folder |
| F5 | 中 | 白名单配置不明确 | 逗号分隔 env var + resolve() 防穿越 |
| F6 | 高 | create_pending_kb_document 硬编码 doc_type='unknown'，跳过图谱构建 | 透传 default_doc_type 到 placeholder 创建 |
| F7 | 中 | 缺少批次回滚，误导入不可逆 | 新增 archive 接口，逻辑归档 files + kb_documents |
| F8 | 中 | 异步执行未约定源路径拓扑 | v1 同步 copy 到 uploads_dir，或要求共享挂载 |
| F9 | 高 | 全局 SHA256 去重会阻止合法系统导入（用户 scope 文件不能替代系统文档） | 仅 system scope 内去重，跨 scope 只提示不阻止 |
| F10 | 高 | 同步 copy 阻塞 HTTP 请求，大批量导入会超时 | 改为同节点后台任务，逐文件更新进度 |
| F11 | 中 | read_bytes() 全量加载大文件到内存 | 流式 hash + 8MB 分块 copy |
| F12 | 高 | 后台任务崩溃后 importing 状态成孤儿，无恢复机制 | 启动时恢复扫描 + 状态收敛 + retry-failed 入口 |
| F13 | 中 | scan/start 之间源目录可能变化，导入内容与审批不一致 | start 时校验 size+mtime 快照，不一致则标记 failed |
| F14 | 中 | size+mtime 验证不够可靠（same-size 替换可绕过） | 改用 scan 时已算的 SHA256 校验，copy 时顺带计算无额外 I/O |
| F15 | 中 | 后台任务复用请求 DB 连接，请求结束后连接关闭 | 后台任务独立从连接池获取连接，参照 _run_task() 模式 |
| F16 | 中 | 直写 uploads_dir 崩溃后留孤儿文件（无 DB 行） | 先写 .tmp_ 临时文件 + atomic rename，启动时清理 .tmp_* |
| F17 | 高 | archive 未清理 retrieval_chunks，fallback 检索仍返回已归档内容 | archive 同时删除/停用关联 retrieval_chunks |
| F18 | 中 | asyncio.create_task 跑阻塞 I/O 会卡事件循环 | 改用线程池执行器 + 同步 DB 连接，参照 _run_task() |
| F19 | 中 | start 无幂等保护，重复请求启动多个 runner | CAS 状态转换（WHERE status='scanned'），冲突返回 409 |
| F20 | 高 | F17 修的是 retrieval_chunks，但 fallback 读的是 kb_chunks | archive 必须同时删除 kb_chunks + retrieval_chunks + Qdrant 向量 |
| F21 | 中 | rename 后 DB 失败，except 只删 tmp_dest（已不存在），final_dest 成孤儿 | rename 后 DB 失败清理 final_dest；启动时扫描无 DB 行的 finalized 文件 |
| F22 | 中 | doc_type 枚举 unknown 与现有 KB 的 other 不一致 | 统一为 guideline / consensus / paper / other |
| F23 | 高 | reprocess 不拒绝 archived 文件，可复活已归档文档到检索索引 | reprocess_file() 检查 lifecycle_status，archived → 409 |
| F24 | 中 | CAS 更新与 dispatch 未定序，后台线程可能读到旧状态 | 显式 commit CAS 后再 run_in_executor |
| F25 | 中 | archive 不清理 skill_kb_bindings，已归档文档在绑定 UI 仍可见/可绑 | archive 同时 disable/delete 关联 skill_kb_bindings |
| F26 | 高 | 清理绑定仍不够，get_selectable_kb 按 index_status='success' 选，archived doc 仍可选/重绑 | archive 降级 index_status 为 'archived'，bind_existing_doc 拒绝该状态 |
| F27 | 中 | run_in_executor 不匹配同步路由模式，缺 submit 失败回退 | 改为 ThreadPoolExecutor.submit() + submit 失败回退 job 状态 |
| F28 | 中 | 单行存所有 scan/progress 数据，大批量时 payload 膨胀 | scan 限制 IMPORT_MAX_SCAN_FILES=500，进度用 array_append 增量更新 |
