# `/library` 上传统一化方案评审

> **评审对象**：`tasks/library-upload-page-plan.md`
> **评审日期**：2026-03-07
> **评审方法**：2 个并行 code-reviewer agent 对照代码库实际实现审查
> **状态**：全部修正已合并回 `tasks/library-upload-page-plan.md`（修订版）。

## 评审结论

方案方向正确，复用统一资料链路的思路好。但存在 **13 高风险 + 17 中风险**（P1-14 与 P1-12 重复不单独计数），核心问题集中在：上传端点缺少权限守卫和新参数、流式上传未实现、doc_type 硬编码未打通、表格解析完全缺失、返回值兼容性破坏 Chat/Review/KB 流程、去重语义在 `/library/files/upload` 端点内部不自洽、文件夹唯一性迁移安全性、部分上传失败的 index 对齐问题、Chat 前端批量上传需显式改为逐文件且返回值需输入对齐。

---

## P1 高风险

### P1-1：上传端点无 admin 权限守卫，system scope 上传对任何用户开放

**§2** 要求"上传到 system 需要 admin 权限"。

**当前代码**：`backend/app/api/v1/library.py:63-99` 的 `upload_library_files` 只注入了 `get_user_id`，没有 `_is_admin` 或 `require_admin`。对比同文件中的 folder 创建、patch、delete、reprocess、file-bindings 全部都注入了 `_is_admin`——上传是唯一没有 admin 检查的写操作。

且当前端点完全没有 `visibility_scope` 参数，`save_uploaded_files()` 虽已有此形参（`upload_service.py:22`）但调用时被省略（固定 `"user"`）。

**风险**：方案实现后如果新增 `visibility_scope` 表单字段而忘记加 admin 门禁，任何认证用户都可以写入 system scope。

**建议**：端点加 `is_admin: bool = Depends(_is_admin)`，函数体内 `if visibility_scope == "system" and not is_admin: raise 403`。

---

### P1-2：`relative_paths[]` 路径遍历——后端零校验

**§Test Plan** 明确列出"拒绝绝对路径和 `..`"测试项，但这是待实现的防护，当前代码中完全不存在 `relative_paths` 参数和任何路径规范化代码。

**风险**：攻击者可提交 `relative_paths=["../../etc/passwd"]` 等路径。虽然当前只影响 folder 名字（不直接写文件系统路径），但恶意 folder 名仍然有滥用风险。

**建议**：实现时作为上线阻断项。校验规则：拒绝绝对路径、`..` 分量、null 字节和控制字符。可参考 `skill_service.py:1188-1199` 的 `resolve().is_relative_to()` 模式。

---

### P1-3：上传服务整文件 `read()` 到内存 + 后端无文件大小限制

**§3** 明确要求重构为流式写入，但当前 `upload_service.py:45` 仍是 `content = file.file.read()`。

且 `main.py` 中没有 `LimitUploadSize` 中间件，FastAPI/Starlette 对 multipart body 默认无大小上限。方案的前端限制（100MB 单文件/200MB 批次）后端完全不执行，恶意用户可绕过前端直接 POST 多 GB 文件导致 OOM。

**建议**：
- 实现流式写入（边写 `.part` 边 `hashlib.sha256().update(chunk)`）
- 后端加文件大小限制（Starlette 中间件或 `save_uploaded_files` 内部检查）
- 这是上线阻断项

---

### P1-4：`create_pending_kb_document` 硬编码 `doc_type='unknown'`，方案核心目标无法实现

**§4** 明确要求"不能再走 `create_pending_kb_document(... doc_type='unknown')` 旧路径"。

**当前代码**：`upload_service.py:127` 硬编码 `"unknown"`，函数签名 `create_pending_kb_document(conn, *, file_record: dict)` 没有 `doc_type` 参数。`file_record` dict（第 85-96 行）也无 `doc_type` key。

方案说"优先复用 `create_kb_document_async`"，但该函数（`kb_service.py:325-333`）还要求 `version_label`、`effective_date` 且会立即 `conn.commit()`，语义不对齐，不能无缝替换。

**建议**：最简修正——`create_pending_kb_document` 加 `doc_type: str = "other"` 参数，路由层从表单字段穿透传入。不要让 `create_kb_document_async` 承担此职责。

---

### P1-5：解析器和 `extract_inline_context` 完全不支持 Excel/CSV/TSV

**§5** 要求扩展解析器支持 `.xlsx/.xls/.csv/.tsv`。

**当前代码**：
- `docling_parser.py:304-419` 的 `parse_document()` 无任何表格分支。`.xlsx/.xls` 走最后的 `else` → `path.read_text(encoding="utf-8")`，对二进制文件得到乱码，结果为 `success_placeholder`
- `ingest_service.py:108-125` 的 `extract_inline_context()` 对非 PDF 也直接 `read_text()`，同样对 xlsx/xls 返回乱码

**影响**：§5 中"刚上传但尚未 searchable 的表格资料仍能被临时注入 Chat 上下文"的保证无法实现。

**建议**：在 `parse_document()` 和 `extract_inline_context()` 中新增表格分支（`openpyxl`/`xlrd`/`csv`），位于最后的 else 之前。

---

### P1-6：新返回结构破坏 Chat 附件索引映射

**§2** 返回结构升级声称"现有调用方不会坏"，但 Chat 流程 `uploadChatFiles()` 假设 `result.files` 与输入 `files[]` 1:1 按序对齐，按 index 赋回 `file_id`。一旦 skip/fail 导致 `files[]` 省略某些位置，后续文件左移，附件行绑错 `file_id`。

**建议**：`save_uploaded_files` 新增 `skip_dedup: bool` 参数。`/library` 传 `True` 启用去重跳过；`/files`（Chat/Review）和 `/kb` 传 `False`，重复文件返回 `existing_file_id` 而非省略，保持 1:1 对齐。

---

### P1-7：共享去重回归 `/files` case-upload 流程

**§3** 的去重逻辑推入共享 upload service 后，`/api/v1/files`（review、batch-review、sandbox）的瞬态 case-file 上传也会被影响。这些流程期望每个选中文件都返回一个 `file_id`，skip 语义会导致缺失 `file_id` 或静默复用旧输入。

**建议**：去重行为通过 `skip_dedup` 参数控制（与 P1-6 联动），仅 `/library` 调用方启用。

---

### P1-8：Chat 兼容修正挂错端点

P1-6 的 `skip_dedup` 修正将 non-dedup 行为挂在 `/api/v1/files` 上，但 `uploadChatFiles()` 实际调用的是 `uploadLibraryFiles()` → `/api/v1/library/files/upload`。如果 `skip_dedup` 开关只在 `/files` 端生效，Chat 仍走去重/跳过路径，原始 index-alignment bug 不变。

**建议**：`skip_dedup` 必须作为 `/library/files/upload` 端点本身的可选表单字段。Chat 前端调用时传 `skip_dedup=false`。

---

### P1-9：`/kb` 上传复用 existing_file_id 违反唯一约束

P1-7 把 `/kb` 放在 `skip_dedup=false`（不跳过，返回 existing_file_id）路径上。但 `/kb/documents` 对返回的每个 file record 调 `create_kb_document_async(file_id=...)`，而 `kb_documents` 表有 `source_file_id` 唯一索引。复用已有 `file_id`（该 file 已关联 kb_document）会导致 INSERT 违反唯一约束。

**建议**：`/kb` 上传必须始终 mint 新 file 行，保持当前行为。不能走去重复用路径。

---

### P1-10：`skip_dedup=false` 仍留有 existing_file_id 歧义，导致 kb_documents 唯一约束冲突

P1-8 修正后，`skip_dedup=false` 在 `/library/files/upload` 端点生效，但描述中仍允许"重复文件新建 file 行**或**返回 `existing_file_id`"。该端点对每个返回的 file record 都会调 `create_pending_kb_document()`，如果走 existing_file_id 分支且该 file 已关联 kb_document，INSERT 会违反 `source_file_id` 唯一约束。

**建议**：`skip_dedup=false` 的语义必须确定为**始终 mint 新 file 行**，不允许返回 existing_file_id。即使 SHA256 相同也新建独立 file 行。

---

### P1-12：Folder 去重 preflight 分组规则可合并不同用户的私有文件夹

P2-13 的 preflight 步骤描述为"检测同 scope 同 parent 同名的重复 active folder"，但 user scope 的 folder identity 还包含 `owner_user_id`。按字面实现会把不同用户的同名私有文件夹视为重复并合并到一个 owner 下，破坏隔离。

**建议**：preflight 分组规则必须与最终唯一索引完全一致：system 按 `(parent, name)`，user 按 `(parent, name, owner_user_id)`，均只考虑 active 行。

---

### P1-13：`skip_dedup=false` 未覆盖部分上传失败导致的 index 偏移

P1-6/P1-8/P1-10 解决了去重和 existing_file_id 歧义，但 `skip_dedup=false` 模式下中间文件因超大/不支持类型/存储失败进入 `failed[]` 而不出现在 `files[]` 时，后续 file_id 仍会左移，Chat 附件映射仍会绑错。

**建议**：`skip_dedup=false` 模式采用全批原子语义——任何一个文件失败则整批回滚返回 4xx。与 Chat 逐文件上传策略（P2-5）天然兼容，每次只传一个文件不存在部分失败。

---

### P1-14：~~与 P1-12 重复~~

Preflight 分组规则问题已在 P1-12 修正中完整定义（system 按 `(parent, name)`，user 按 `(parent, name, owner_user_id)`）。

---

## P2 中风险

### P2-1：`create_folder()` 无 get-or-create 语义，文件夹批量上传会重复建节点

方案要求"自动创建/复用嵌套 folder"。

**当前代码**：`library_folder_service.py:99-107` 每次调用直接 INSERT，无 SELECT-or-INSERT。`library_folders` 表无 `(parent_folder_id, folder_name, visibility_scope)` 联合唯一约束。

同一批次上传同目录的多个文件会生成重复的中间文件夹节点。

**建议**：新增 `get_or_create_folder()` 函数，先 SELECT 再 INSERT。

---

### P2-2：`save_uploaded_files` 返回值结构与方案的 `summary/skipped/failed` 不兼容

方案 §2 说"现有调用方不会坏"，但新返回结构需要 `summary`、`skipped[]`、`failed[]`。

**当前代码**：`upload_service.py:44-48` 空文件 `continue` 无记录；`build_upload_response()`（第 152-187 行）只处理已入库文件，无 skipped/failed 汇总。`library.py:98-99` 返回 `ok({"files": response_files})`。

**影响**：`save_uploaded_files()` 返回值需从 `list[dict]` 重构为带分类的 result 对象，所有调用方（`library.py`、`files.py`、`kb.py`）都需适配。

**建议**：先确定数据结构（如 `UploadBatchResult(uploaded, skipped, failed)`），再同步改所有调用点。

---

### P2-3：`files` 表无 `file_sha256 + visibility_scope` 联合索引，去重查询全表扫描

方案要求"同 scope 的 SHA256 去重"。

**当前代码**：`database_pg.py:39-56` 的 `files` 表无任何 `Index(...)` 定义。

**建议**：新增 `CREATE INDEX idx_files_sha256_scope ON files(file_sha256, visibility_scope, lifecycle_status)`。

---

### P2-4：前端 `uploadLibraryFiles` 使用 `userHeaders()` 不携带 admin token

`frontend/src/lib/api.ts:498-514` 的 `uploadLibraryFiles` 调用 `userHeaders()`（非 `adminHeaders()`）。system scope 上传需要 admin token（`X-Admin-Token`），但当前函数签名不接受 `adminToken` 参数。

**影响**：即使后端加了 admin 守卫，前端 system scope 上传仍会 403。

**建议**：`uploadLibraryFiles` 签名扩展 `adminToken?: string`，system scope 时传入。

---

### P2-5：`fetch` API 不支持上传字节级进度，方案需明确进度展示策略

方案 §1 要求"上传弹窗显示总体进度"。`api.ts` 的 `requestFormData` 使用原生 `fetch`，不支持 `onprogress`（这是 `XMLHttpRequest` 专属）。

**建议**：方案明确选择一种策略：
- **A（推荐）**：逐文件上传，每完成一个更新 UI——与 §Assumptions "前端按批次顺序上传"一致
- **B**：用 `XMLHttpRequest` 替换 `fetch` 实现进度

---

### P2-6：`resolve().is_relative_to()` 不适用浏览器逻辑路径

**§2 P1-2 修正**引用 `skill_service.py` 的 `resolve().is_relative_to()` 模式，但 `relative_paths[]` 来自浏览器的逻辑相对路径，不是服务器本地文件系统路径。`resolve()` 依赖实际文件系统解析语义（会解析 symlink、anchored to cwd），在此场景无意义且可能误判。

**建议**：使用 `PurePosixPath` 做纯语法校验：检查 `not is_absolute()`、无 `..` 分量、无空段、无控制字符。

---

### P2-7：个人 scope 上传的 auth header 方案不完整

**P2-4 修正**只扩展了 `uploadLibraryFiles` 的 admin token，但 admin library 页面的整个 API 面（listing、folder CRUD、upload、patch、delete）当前只发 admin-only header。后端从 `Authorization`/`X-User-Id` 解析 owner。上传到个人 scope 时必须同时传 admin token（通过管理员门禁）和 user identity（确定 `owner_user_id`），否则 owner-scoped 操作会 401 或归属错误用户。

**建议**：整个 admin library API 调用面统一传递 admin token + user identity 两套 header。

---

### P1-11：文件夹唯一约束对 system scope 过度约束 owner

P2-10 提出的 partial unique index 包含 `owner_user_id` 覆盖所有 scope。但 system scope 文件夹是全局共享的，而当前 `create_folder()` 将 caller 的 `user_id` 写入 `owner_user_id`。两个管理员创建同名 system 文件夹时 `owner_user_id` 不同，唯一约束不会拦截，仍产生重复行。

**建议**：分 scope 建两个 partial unique index——system 排除 owner，user 包含 owner。同时 system folder 的 `owner_user_id` 归一化为 NULL 或固定常量。

---

### P2-10：文件夹唯一约束不兼容 user scope 和软删除

P2-8 提出 `UNIQUE(parent_folder_id, folder_name, visibility_scope)`，但该键不匹配真实 folder identity：user scope 的 folder 是 owner-specific 的，省略 `owner_user_id` 会让不同用户争抢同一私有命名空间；且 folder 支持软删除（`deleted_at`），无条件唯一约束会阻止重建同名已删文件夹。

**建议**：使用 partial unique index：`CREATE UNIQUE INDEX ... ON library_folders(COALESCE(parent_folder_id, ''), folder_name, visibility_scope, COALESCE(owner_user_id, '')) WHERE deleted_at IS NULL`

---

### P2-11：去重索引不匹配 user scope per-owner 查询谓词

方案说 user scope 去重是 per-owner，但索引 `(file_sha256, visibility_scope, lifecycle_status)` 缺少 `owner_user_id`。user scope 去重查询仍需扫描所有用户的行；且如果后续有人误将该索引升级为唯一约束，会跨用户阻断上传。

**建议**：分别建索引——system scope 用 `(file_sha256, lifecycle_status) WHERE visibility_scope='system'`，user scope 用 `(file_sha256, owner_user_id, lifecycle_status) WHERE visibility_scope='user'`。

---

### P2-12：Public Interface 遗漏 `skip_dedup` 表单字段

§2 将 `skip_dedup` 定义为 `/library/files/upload` 端点的关键行为开关（控制 Chat 兼容性和 library 去重语义），但 Public Interfaces 段的 form fields 列表中未包含该字段。实现者查阅最终接口定义时会遗漏此参数。

**建议**：在 form fields 中补充 `skip_dedup?: bool`，注明默认值和语义。

---

### P2-13：唯一索引需 preflight 迁移步骤清理已有重复 folder

P1-11 新增的 scope-specific partial unique index 假设可以直接在 `library_folders` 上创建，但当前 schema 从未强制文件夹唯一性，admin UI 已允许创建重复 active folder。`CREATE UNIQUE INDEX` 会因已有重复数据而失败。

**建议**：迁移脚本包含 preflight 步骤：(1) 检测同 scope 同 parent 同名的重复 active folder；(2) 合并子 folder 和 file 引用到保留行；(3) 多余 folder 标记 `deleted_at=now()`；(4) 再创建 unique index。

---

### P2-14：`relative_paths[]` 与 `files[]` 缺少 1:1 位置对应规则

API 同时暴露 `files[]` 和 `relative_paths[]`，但方案未定义它们如何配对。对文件夹上传这至关重要——同名文件可出现在不同子目录中，按文件名匹配会出错。

**建议**：明确 `relative_paths[i]` 对应 `files[i]`（按位置 1:1 配对），如果传了 `relative_paths` 则长度必须等于 `files[]`，不匹配返回 400。

---

### P2-15：Chat `uploadChatFiles()` 仍批量上传，全批原子语义下一个失败全部失败

P1-13 将 `skip_dedup=false` 改为全批原子语义，但当前 `uploadChatFiles()` 将所有选中文件打包为一次 `uploadLibraryFiles(files)` 请求。在全批原子语义下，一个超大或不支持的文件会导致整批附件全部失败。方案说"与 Chat 逐文件上传策略天然兼容"，但这是隐含假设而非显式实现要求。

**建议**：显式要求 `uploadChatFiles()` 改为循环逐文件调用 `uploadLibraryFiles([file], { skip_dedup: false })`，外部 Chat 发送接口不变。

---

### P2-16：`uploadChatFiles()` 返回值缺少输入对齐契约

P2-15 要求改为逐文件上传，但方案未定义 `uploadChatFiles()` 如何向 chat page 报告混合成功/失败。当前 chat page 按 `fileIds[idx]` 用 input index 映射附件。如果 helper 只 `push()` 成功的 ID，失败项缺位后 index drift 复现。

**建议**：`uploadChatFiles()` 返回与输入同长度的数组，成功位置放 `file_id`，失败位置放 `null`。chat page 据此独立处理每个附件。

---

### P2-17：Preflight 一轮合并可在下层产生新重复

P2-13/P1-12 的 preflight 合并算法是一轮：keep 一个 folder，re-point children。但如果两个重复父 folder 各有同名子 folder，re-parent 后保留的父 folder 下出现新重复，后续 `CREATE UNIQUE INDEX` 仍会失败。

**建议**：迁移脚本自底向上合并（从最深层级开始），或循环执行 detect-merge 直到某轮发现 0 个重复组。

---

## 评审总结表

| # | 风险 | 问题 | 上线阻断 | 建议动作 |
|---|------|------|----------|----------|
| P1-1 | 高 | 上传端点无 admin 守卫 | 是 | 加 `_is_admin` + scope 检查 |
| P1-2 | 高 | `relative_paths[]` 零路径校验 | 是 | 实现路径规范化+拒绝遍历 |
| P1-3 | 高 | 整文件 read() + 无大小限制 | 是（OOM） | 流式写入 + 后端 size 限制 |
| P1-4 | 高 | `doc_type='unknown'` 硬编码 | 是 | `create_pending_kb_document` 加参数 |
| P1-5 | 高 | 解析器/inline_context 不支持表格 | 是 | 新增 xlsx/xls/csv/tsv 分支 |
| P1-6 | 高 | 新返回结构破坏 Chat 附件索引映射 | 是 | `skip_dedup` 参数隔离去重语义 |
| P1-7 | 高 | 共享去重回归 `/files` case-upload 流程 | 是 | 仅 library 调用方启用去重 |
| P1-8 | 高 | Chat 实际走 `/library/files/upload`，`skip_dedup` 挂错端点 | 是 | 开关放在 `/library/files/upload` 端点 |
| P1-9 | 高 | `/kb` 复用 existing_file_id 违反 `source_file_id` 唯一约束 | 是 | `/kb` 始终 mint 新 file 行 |
| P1-10 | 高 | `skip_dedup=false` 仍允许 existing_file_id，kb_documents 唯一冲突 | 是 | 必须 mint 新 file 行 |
| P2-1 | 中 | create_folder 无 get-or-create | - | 新增 get_or_create_folder() |
| P2-2 | 中 | save_uploaded_files 返回值不兼容 | - | 重构为带分类的 result 对象 |
| P2-3 | 中 | files 表无 sha256 索引 | - | 新增联合索引 |
| P2-4 | 中 | 前端上传不携带 admin token | 是 | 扩展函数签名 |
| P2-5 | 中 | fetch 不支持上传进度 | - | 明确逐文件上传策略 |
| P2-6 | 中 | `resolve().is_relative_to()` 不适用浏览器逻辑路径 | - | 改用 `PurePosixPath` 纯语法校验 |
| P2-7 | 中 | 个人 scope 上传 auth header 不完整 | 是 | 全 API 面统一传 admin token + user identity |
| P2-8 | 中 | `get_or_create_folder` SELECT-then-INSERT 仍有并发竞态 | - | DB 唯一约束 + `ON CONFLICT` |
| P2-9 | 中 | auth header 迁移遗漏 detail/references/reprocess | 是 | 覆盖全 admin library API 面 |
| P2-10 | 中 | 文件夹唯一约束缺 `owner_user_id` 且不兼容软删除 | - | partial unique index + owner |
| P2-11 | 中 | 去重索引缺 `owner_user_id`，user scope 查询仍全表扫描 | - | 分 scope 建索引 |
| P1-11 | 高 | 文件夹唯一约束含 owner 但 system folder 不按 owner 区分 | 是 | 分 scope 建 partial unique index |
| P1-12 | 高 | preflight 去重分组可合并不同用户的私有文件夹 | 是 | 分组规则必须与唯一索引一致 |
| P1-13 | 高 | `skip_dedup=false` 部分失败仍破坏 Chat index 对齐 | 是 | 全批原子语义或逐文件上传 |
| P1-14 | - | ~~与 P1-12 重复~~ | - | 已在 P1-12 修正 |
| P2-12 | 中 | Public Interface 遗漏 `skip_dedup` 表单字段 | - | 补入 form fields 定义 |
| P2-13 | 中 | 唯一索引需 preflight 迁移清理已有重复 folder | - | 迁移脚本合并重复 + 软删 |
| P2-14 | 中 | `relative_paths[]` 与 `files[]` 缺少 1:1 位置对应规则 | 是 | 明确按位置配对 + 长度校验 400 |
| P2-15 | 中 | Chat `uploadChatFiles()` 仍批量上传，全批原子下一个失败全部失败 | 是 | 显式改为逐文件上传 |
| P2-16 | 中 | `uploadChatFiles()` 返回值无输入对齐契约，index drift 复现 | 是 | 返回同长数组，失败位放 null |
| P2-17 | 中 | preflight 一轮合并可在下层产生新重复 | - | 自底向上或迭代直到 0 重复 |
