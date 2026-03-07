# `/library` 上传统一化 Plan

## Summary

把现有 `http://localhost:3000/library` 从“资料浏览/管理页”升级为“资料上传 + 状态管理页”，但底层仍复用统一资料链，不新增独立导入系统。

本期固定决策如下：

- 上传入口加在现有 admin `/library` 页面。
- 支持单文件、多文件、文件夹上传。
- 支持上传到 `system` 和当前登录用户自己的 `user` 资料库。
- 文件夹上传保留目录层级，并映射成资料库子文件夹。
- 重复文件按同 scope 的 `SHA256` 去重：`system` 内全局去重，`user` 内按当前 owner 去重；跨 scope 允许重复。
- 上传类型只有两个前端选项：
  - `通用文件` -> 内部 `doc_type=other`
  - `医疗文献` -> 内部 `doc_type=paper`
- 上传后统一走现有 `files -> kb_documents -> async ingest -> chunk -> PG FTS/Qdrant -> LinearRAG(满足条件时)`。
- Chat 继续支持未完成索引文件的 inline fallback；Skill 继续要求 `is_searchable=true` 后才能绑定。
- v1 不引入 upload job/import job 表；前端按批次顺序上传，后端逐文件入库并异步 ingest。

## Key Changes

### 1. `/library` 页面升级为正式上传入口

- 在页面顶部新增上传入口，只有在选中了 `系统文件`、`个人文件` 或某个具体文件夹时可上传；选中“全部文件”时禁用上传。
- 新增上传弹窗，字段固定为：
  - 上传方式：`文件上传` / `文件夹上传`
  - 上传目标：当前选中的 scope 或 folder
  - 文件类型：`通用文件` / `医疗文献`
- 当前页面是 admin 页面，因此：
  - 上传到 `system` 需要 admin 权限
  - 上传到 `user` 仅上传到当前管理员自己的个人资料库，不支持替别人上传
- 文件夹上传保留相对路径，根节点映射到当前选中的 folder；如果当前选中的是 `系统文件` 或 `个人文件` 根，则直接从对应根开始创建子文件夹。
- **文件夹创建必须用 get-or-create 语义**（P2-1 + P2-8 修正）：当前 `create_folder()` 每次直接 INSERT，无 SELECT-or-INSERT，且 `library_folders` 表无 `(parent_folder_id, folder_name, visibility_scope)` 联合唯一约束。同一批次上传同目录的多个文件会生成重复文件夹节点。修正方案：
  - **DB 级**（P2-10 + P1-11 修正）：唯一约束必须匹配真实 folder identity，且 system/user scope 的 identity 规则不同。system scope 文件夹是全局共享的，但当前 `create_folder()` 仍将 caller 的 `user_id` 写入 `owner_user_id`——如果唯一约束包含 `owner_user_id`，两个管理员仍可创建同名重复 system 文件夹。user scope 文件夹是 per-owner 的，唯一约束必须包含 `owner_user_id`。同时 folder 支持软删除（`deleted_at`），无条件约束会阻止重建同名已删文件夹。正确做法是**分 scope 建两个 partial unique index**：
    - system：`CREATE UNIQUE INDEX uq_folders_system ON library_folders(COALESCE(parent_folder_id, ''), folder_name) WHERE visibility_scope = 'system' AND deleted_at IS NULL`
    - user：`CREATE UNIQUE INDEX uq_folders_user ON library_folders(COALESCE(parent_folder_id, ''), folder_name, owner_user_id) WHERE visibility_scope = 'user' AND deleted_at IS NULL`
    - 同时 `create_folder()` 对 system scope 应将 `owner_user_id` 设为 NULL 或固定常量（如 `'system'`），避免不同管理员写入不同值
  - **迁移前置步骤**（P2-13 + P1-12 修正）：当前 schema 从未强制文件夹唯一性，admin UI 已允许创建重复 active folder。直接 `CREATE UNIQUE INDEX` 可能因已有重复数据而失败。迁移脚本必须包含 preflight 步骤，且**去重分组规则必须与最终唯一索引完全一致**（上线阻断项）：
    - system scope：按 `(COALESCE(parent_folder_id, ''), folder_name) WHERE visibility_scope='system' AND deleted_at IS NULL` 分组
    - user scope：按 `(COALESCE(parent_folder_id, ''), folder_name, owner_user_id) WHERE visibility_scope='user' AND deleted_at IS NULL` 分组
    - 如果 preflight 只按"同 scope 同 parent 同名"分组而忽略 `owner_user_id`，会把不同用户的私有文件夹错误合并
    - 每组保留最早创建的行，将重复 folder 的子 folder 和 file 引用 re-point 到保留行，多余 folder 标记 `deleted_at=now()`
    - **必须自底向上或迭代执行直到无重复**（P2-17 修正）：一轮 re-point 可能在下层产生新重复——例如两个重复父 folder 各有同名子 folder，re-parent 后保留的父 folder 下出现两个同名子 folder。单次 pass 无法清理这种级联冲突。迁移脚本应从最深层级开始向上合并（bottom-up），或循环执行 detect-merge 直到某轮发现 0 个重复组
    - 之后再创建 unique index。此步骤在迁移脚本中实现，不依赖应用层逻辑
  - **应用级**：新增 `get_or_create_folder()` 函数，使用 `INSERT ... ON CONFLICT DO NOTHING RETURNING *`，冲突时 fallback 到 SELECT
  - 这样即使两个并发上传（两个标签页、两个管理员、重试竞态）同时 miss SELECT，也不会插入重复行
- 前端按批次顺序上传，默认限制：
  - 单文件 `100MB`
  - 单批最多 `20` 个文件
  - 单批总大小 `200MB`
- 每批上传后立即刷新资料库列表；上传弹窗显示每文件结果、重复/失败原因。
- **上传进度策略**（P2-5 修正）：原生 `fetch` API 不支持上传字节级进度（`onprogress` 是 `XMLHttpRequest` 专属）。采用**逐文件上传**策略——每完成一个文件更新 UI 进度，与"前端按批次顺序上传"一致，不需要切换到 XMLHttpRequest。

### 2. 统一上传接口扩展，但保持兼容

- 扩展 `POST /api/v1/library/files/upload`，新增可选表单字段：
  - `visibility_scope?: user | system`
  - `doc_type?: other | paper`
  - `relative_paths[]?: string[]`
- **端点加 admin 守卫**（P1-1 修正）：
  - 路由注入 `is_admin: bool = Depends(_is_admin)`
  - `if visibility_scope == "system" and not is_admin: raise HTTPException(403)`
  - 当前上传端点是唯一缺少 admin 检查的写操作，必须补齐
- **`relative_paths[]` 路径安全校验**（P1-2 + P2-6 修正）：
  - 拒绝绝对路径、含 `..` 分量、null 字节、控制字符、空段的路径
  - **使用纯语法校验**（`PurePosixPath`），不用 `resolve().is_relative_to()`——`relative_paths[]` 来自浏览器的逻辑路径，不是服务器本地文件系统路径，`resolve()` 依赖实际文件系统解析语义在此场景不适用
  - 校验通过后再用于创建 library folder 节点
  - 此校验为上线阻断项
- 兼容默认值：
  - 未传 `visibility_scope` 时默认 `user`
  - 未传 `doc_type` 时默认 `other`
  - 未传 `relative_paths` 时按普通多文件上传处理
- 如果传了 `folder_id`：
  - 后端校验 folder 存在、可写、scope 与 `visibility_scope` 一致
  - 具体 folder 的 scope 优先于页面传入 scope
- 返回结构升级为（P2-2 修正）：
  - 定义 `UploadBatchResult(uploaded: list, skipped: list, failed: list)` 结构化返回类型
  - `save_uploaded_files()` 返回值从 `list[dict]` 重构为 `UploadBatchResult`
  - 所有调用方（`library.py`、`files.py`、`kb.py`）同步适配新返回类型
  - 保留现有 `files[]`（兼容）
  - 新增 `summary`
  - 新增 `skipped[]`
  - 新增 `failed[]`
- **返回数组必须保持输入对齐**（P1-6 + P1-8 修正，上线阻断项）：当前 Chat 流程 `uploadChatFiles()` 假设 `result.files` 是与输入 `files[]` 1:1 按序对齐的数组，按 index 将 `file_id` 赋回附件行。如果 skip/fail 导致 `files[]` 中某些位置被省略，后续文件左移，附件行会绑错 `file_id`。**关键事实**：`uploadChatFiles()` 实际调用的是 `uploadLibraryFiles()` → `/api/v1/library/files/upload`，而非 `/api/v1/files`。因此 `skip_dedup` 开关必须在 `/library/files/upload` 端点本身生效，不能只在 `/files` 端做豁免。**解决方案**：
  - `/library/files/upload` 端点新增可选表单字段 `skip_dedup?: bool`，默认 `true`
  - `/library` 页面上传传 `skip_dedup=true`（默认），启用去重+跳过语义
  - Chat 前端 `uploadChatFiles()` 调用时传 `skip_dedup=false`，保持每个输入文件都产出一个 `file_id`
  - **`skip_dedup=false` 时必须始终 mint 新 file 行**（P1-10 修正，上线阻断项）：不能返回 `existing_file_id`——因为 `/library/files/upload` 端点对每个返回的 file record 都会调 `create_pending_kb_document()`，而 `kb_documents` 表有 `source_file_id` 唯一索引，复用已有 file_id 会导致 INSERT 冲突。因此 `skip_dedup=false` 的语义是：即使 SHA256 相同也新建独立 file 行，每个输入一定产出一个新 `file_id`
  - **`skip_dedup=false` 模式下部分失败也会破坏 index 对齐**（P1-13 修正，上线阻断项）：即使去重问题解决了，超大文件被后端 size 限制拒绝、不支持的扩展名、存储写入失败等情况仍会导致中间某项进入 `failed[]` 而不出现在 `files[]`，后续 file_id 左移。**解决方案**：`skip_dedup=false` 模式采用**全批原子语义**——任何一个文件失败则整批回滚，返回 4xx 错误。
  - **Chat 前端必须显式改为逐文件上传**（P2-15 修正）：当前 `uploadChatFiles()` 将所有选中文件打包为一次 `uploadLibraryFiles(files)` 请求。在全批原子语义下，一个超大或不支持的文件会导致整批附件全部失败。**实现要求**：`uploadChatFiles()` 必须改为循环逐文件调用 `uploadLibraryFiles([file], { skip_dedup: false })`，每次只传一个文件，单文件失败不影响其他附件。外部 Chat 发送接口不变。
  - **`uploadChatFiles()` 返回值必须保持输入对齐**（P2-16 修正）：当前 chat page 按 `fileIds[idx]` 用 input index 映射附件。`uploadChatFiles()` 逐文件上传时，如果只 `push()` 成功的 ID，失败项缺位后 index drift 仍会复现。**要求**：`uploadChatFiles()` 返回与输入同长度的数组，成功位置放 `file_id`，失败位置放 `null`。chat page 据此对每个附件独立处理（成功绑定 / 失败标红提示），不再依赖"返回数组全部成功且长度相等"的隐含假设
  - 返回的 `files[]` 在 `skip_dedup=false` 模式下始终与输入一一对齐
- 这样 `/library` 页面可以展示完整上传结果，Chat/Review 流程不受影响。

### 3. 上传存储链路改为”流式 + 临时文件 + 原子落盘”

- 重构上传服务，不能继续整文件 `read()` 到内存（P1-3 修正，上线阻断项）。
- **后端强制文件大小限制**：当前 `main.py` 无 `LimitUploadSize` 中间件，FastAPI/Starlette 对 multipart body 默认无大小上限。必须在后端层面也执行限制（Starlette 中间件或 `save_uploaded_files` 内部 chunk 累计检查），防止恶意用户绕过前端直接 POST 超大文件导致 OOM。
- 每个文件按流式写入 `uploads_dir/.upload_<uuid><ext>.part`，边写边 `hashlib.sha256().update(chunk)` 计算哈希和累计大小，超限时立即中断并清理 `.part` 文件。
- 写完后先做重复判断：
  - `system` 上传：检查 active system 文件是否已有相同 `sha256`
  - `user` 上传：检查当前 owner 的 active user 文件是否已有相同 `sha256`
  - 同一批次内重复也要跳过后续重复项
- **新增去重支撑索引**（P2-3 + P2-11 修正）：当前 `files` 表无任何索引定义，去重查询会全表扫描。索引必须匹配实际查询谓词：
  - system scope 去重：`CREATE INDEX idx_files_dedup_system ON files(file_sha256, lifecycle_status) WHERE visibility_scope = 'system'`
  - user scope 去重（per-owner）：`CREATE INDEX idx_files_dedup_user ON files(file_sha256, owner_user_id, lifecycle_status) WHERE visibility_scope = 'user'`
  - 不使用单一 `(file_sha256, visibility_scope, lifecycle_status)` 索引——它缺少 `owner_user_id`，user scope 查询仍需扫描所有用户的行，且如果有人误将其升级为唯一约束会跨用户阻断上传。
- 非重复时再 `os.replace()` 原子重命名到最终路径。
- DB 写入失败时：
  - 事务回滚
  - best-effort 删除最终文件
- 启动恢复补一条轻量清理：
  - 清理 stale `.part` 临时文件
  - 清理无 `files` 表记录、且超过保守时限的 finalized orphan 文件
- 这条重构不只服务 `/library`，应成为统一上传底座，`/kb` 和 Chat 上传继续复用。
- **去重仅限 library 调用方**（P1-7 修正，上线阻断项）：`/api/v1/files`（review、batch-review、sandbox 流程）是瞬态 case-file 上传，期望每个选中文件都返回一个 `file_id`。如果在共享 upload service 层默认启用 SHA256 去重跳过，这些流程会出现缺失 `file_id` 或静默复用旧输入的问题。去重+跳过行为通过 `skip_dedup` 参数控制（见 §2 P1-6/P1-8），`/files` 调用方不启用，仅 `/library` 启用。
- **`/kb` 上传必须始终新建 file 行**（P1-9 修正，上线阻断项）：`/kb/documents` 流程对返回的每个 file record 调 `create_kb_document_async(file_id=...)`，而 `kb_documents` 表有 `source_file_id` 唯一索引。如果去重模式下复用已有 `file_id`（该 file 已有关联的 kb_document），第二次 INSERT 会违反唯一约束。因此 `/kb` 上传**不能走去重复用 existing_file_id 路径**——必须始终 mint 新 file 行，保持当前行为不变。

### 4. `doc_type` 必须在上传链路里真正打通

- `/library` 上传不能再走 `create_pending_kb_document(... doc_type='unknown')` 这条旧占位路径。
- **最简修正**（P1-4 修正）：`create_pending_kb_document` 新增 `doc_type: str = "other"` 参数，路由层从表单字段穿透传入。不复用 `create_kb_document_async`（该函数还要求 `version_label`、`effective_date` 且会立即 `conn.commit()`，语义不对齐）。同时在 `file_record` dict 中补充 `doc_type` key。
- `通用文件 -> other`：
  - 可解析、可向量化、可检索
  - 默认不因为类型触发首轮 LinearRAG 构图
- `医疗文献 -> paper`：
  - 可解析、可向量化、可检索
  - 在 `feature_linearrag=true` 且 chunk 数足够时，首轮 ingest 具备构图资格
- 资料库列表和详情接口补出 `doc_type`，前端展示对应标签和筛选项。

### 5. 增加 Excel/表格解析，并保持 Chat/Skill 可引用

- 解析器扩展支持：
  - `.xlsx`：`openpyxl`，`read_only=True`、`data_only=True`
  - `.xls`：`xlrd`
  - `.csv` / `.tsv`：stdlib `csv`
- 表格统一转成稳定文本格式进入现有 chunk/index 流程：
  - 以 sheet 为标题
  - 每行转成文本行
  - 空行跳过
  - 只取单元格值，不保留样式、公式表达式、宏、嵌入图形
- 上传支持的正式类型清单固定为：
  - `.pdf .doc .docx .rtf .txt .md .csv .tsv .xlsx .xls`
  - 保留现有图片 OCR 类型：`.png .jpg .jpeg .bmp .tif .tiff`
- 不支持的扩展名按文件级 `skipped_unsupported` 返回，不整批失败。
- **解析器和 `extract_inline_context` 必须新增表格分支**（P1-5 修正，上线阻断项）：
  - `docling_parser.py:parse_document()` 当前无任何表格分支，`.xlsx/.xls` 走 `else` → `path.read_text()` 对二进制文件得到乱码。必须在最后的 `else` 之前新增 `openpyxl`/`xlrd`/`csv` 分支。
  - `ingest_service.py:extract_inline_context()` 对非 PDF 也直接 `read_text()`，同样对 xlsx/xls 返回乱码。必须同步新增表格分支。
- 扩展后，刚上传但尚未 searchable 的表格资料，仍能在 Chat 显式引用时被临时注入上下文。
- Skill 绑定规则不变：只有 `is_searchable=true` 的文件可以绑定。

## Public Interfaces / Types

- `POST /api/v1/library/files/upload`
  - form fields: `files[]`, `folder_id?`, `visibility_scope?`, `doc_type?`, `relative_paths[]?`, `skip_dedup?: bool`（P2-12 修正）
    - `skip_dedup` 默认 `true`：启用同 scope SHA256 去重，重复文件放入 `skipped[]` 不返回 file record
    - `skip_dedup=false`：禁用去重，每个输入文件始终 mint 新 file 行并返回 file record，`files[]` 与输入一一对齐（Chat 附件流程需要此语义）
    - **`relative_paths[]` 与 `files[]` 的对应规则**（P2-14 修正）：`relative_paths[i]` 对应 `files[i]`，1:1 按位置配对。如果传了 `relative_paths`，其长度必须等于 `files[]` 长度，否则返回 `400`。不按文件名匹配——同名文件可以出现在不同子目录中。未传 `relative_paths` 时所有文件视为平铺到 `folder_id` 或 scope 根
  - response:
    - `summary: { received, uploaded, skipped_duplicate, skipped_unsupported, skipped_empty, failed }`
    - `files: LibraryFileUploadResult[]`
    - `skipped: { original_name, relative_path, reason, existing_file_id? }[]`
    - `failed: { original_name, relative_path, reason }[]`
- `GET /api/v1/library/files` 与 `GET /api/v1/library/files/{id}` 增加 `doc_type`
- 前端 `LibraryFile` 与 `LibraryFileUploadResult` 增加 `doc_type`
- **前端 `uploadLibraryFiles` 扩展 admin token**（P2-4 修正）：当前函数使用 `userHeaders()` 不携带 `X-Admin-Token`。签名扩展 `adminToken?: string`，system scope 上传时传入，否则后端 admin 守卫会 403。
- **个人 scope 上传的 auth header 完整方案**（P2-7 修正）：admin library 页面的 file/folder API 当前只发 admin-only header，后端从 `Authorization`/`X-User-Id` 解析 owner。上传到个人 scope 时必须同时发送：(1) admin token（通过管理员鉴权门禁）和 (2) user identity header（确定 `owner_user_id`），否则 owner-scoped folder/file 会 401 或归属到错误用户。整个 admin library API 调用面都需要统一传递两套 header，**包括但不限于**（P2-9 修正）：listing、folder CRUD、upload、patch、delete、**file detail（`getLibraryFile`）、references（`getFileReferences`）、reprocess（`reprocessLibraryFile`）**。如果按枚举列表实现而遗漏 detail-panel 请求，这些端点在非 debug 模式下仍会 401。
- 不改 Chat 发送接口、不改 Skill file-binding API，只依赖现有可读/可检索规则自然接入

## Test Plan

- 后端单测
  - system/user 上传权限
  - folder scope 与 upload scope 不一致时拒绝
  - 流式写入 + `.part` + rename + 失败清理
  - orphan/stale temp 启动清理
  - 同 scope 去重、跨 scope 不去重、同批重复只保留首个
  - `relative_paths[]` 安全规范化，拒绝绝对路径和 `..`
  - 自动创建/复用嵌套 folder
  - `doc_type=paper/other` 正确写入 `kb_documents`
  - xlsx/xls/csv/tsv 能解析成文本并进入正式 ingest
- 后端集成
  - 单个 PDF 上传到 system -> 入 `files/kb_documents` -> queued -> success
  - 文件夹上传包含多级子目录、Excel、Word、PDF、txt、unsupported 文件 -> summary 正确
  - 上传后的 system 文件能出现在 Chat reference picker
  - 上传后的 searchable 文件能成功通过 file-binding 绑定到 Skill
- 前端/手测
  - “全部文件”下上传按钮禁用
  - 选 system root / user root / 具体 folder 时目标位置正确
  - 文件上传与文件夹上传都能展示进度和逐文件结果
  - 重复文件显示 skip，不重复入库
  - 新上传文件在资料库列表里能看到 `doc_type / parse / index / graph / searchable`

## Assumptions And Defaults

- v1 只在现有 admin `/library` 页面加上传入口，不新增 reviewer 侧资料库上传页。
- v1 保留 `/kb` 页面与 `/api/v1/kb/documents`，不做跳转；但底层上传与存储语义应复用新上传服务。
- v1 的“医疗文献”只映射到 `paper`，不在 `/library` 里暴露 `guideline/consensus` 细分选项。
- v1 的上传类型按“本次选择的整批文件”统一生效，不做逐文件单独类型编辑。
- 文件夹上传依赖浏览器目录选择能力；不支持目录上传的浏览器，退化为普通多文件上传，不保留层级。
- system 文件对所有可读用户可引用/可检索；user 文件只对 owner 可引用/可检索，这个权限模型不改变。

## 评审修订记录

> 本方案已根据 `tasks/library-upload-page-review.md` 的 13 P1 + 17 P2 评审意见修订（P1-14 与 P1-12 重复，不单独计数）。

| # | 风险 | 修正内容 | 涉及段落 |
|---|------|----------|----------|
| P1-1 | 高 | 上传端点加 `_is_admin` + scope 守卫 | §2 |
| P1-2 | 高 | `relative_paths[]` 路径安全校验（拒绝绝对路径/`..`/null 字节） | §2 |
| P1-3 | 高 | 流式写入 + 后端强制文件大小限制 | §3 |
| P1-4 | 高 | `create_pending_kb_document` 加 `doc_type` 参数，不复用 `create_kb_document_async` | §4 |
| P1-5 | 高 | 解析器 + `extract_inline_context` 新增 xlsx/xls/csv/tsv 分支 | §5 |
| P1-6 | 高 | 返回数组必须保持输入对齐，Chat/Review 调用方用 `skip_dedup=false` 保持 1:1 语义 | §2 |
| P1-7 | 高 | 共享去重仅限 library 调用方，`/files` 不启用 skip 语义 | §3 |
| P1-8 | 高 | Chat 实际走 `/library/files/upload`，`skip_dedup` 开关必须在该端点生效 | §2 |
| P1-9 | 高 | `/kb` 上传必须始终新建 file 行，不能复用 existing_file_id（唯一约束冲突） | §3 |
| P1-10 | 高 | `skip_dedup=false` 必须 mint 新 file 行，不能返回 existing_file_id（kb_documents 唯一约束） | §2 |
| P2-1 | 中 | `create_folder` 改为 `get_or_create_folder` 语义 | §1 |
| P2-2 | 中 | `save_uploaded_files` 返回值重构为 `UploadBatchResult` | §2 |
| P2-3 | 中 | `files` 表新增去重支撑索引（system/user 分别建） | §3 |
| P2-4 | 中 | 前端 `uploadLibraryFiles` 签名扩展 `adminToken` | Public Interfaces |
| P2-5 | 中 | 明确逐文件上传进度策略，不依赖 `fetch` 字节级进度 | §1 |
| P2-6 | 中 | `relative_paths[]` 用 `PurePosixPath` 纯语法校验，不用 `resolve()` | §2 |
| P2-7 | 中 | 个人 scope 上传需同时传 admin token + user identity header | Public Interfaces |
| P2-8 | 中 | `get_or_create_folder` 需 DB 级唯一约束 + `ON CONFLICT` 防并发竞态 | §1 |
| P2-9 | 中 | auth header 迁移覆盖全 API 面，包括 detail/references/reprocess | Public Interfaces |
| P2-10 | 中 | 文件夹唯一约束需含 `owner_user_id` 且排除已删除行（partial unique index） | §1 |
| P2-11 | 中 | 去重索引需含 `owner_user_id` 以匹配 user scope per-owner 查询谓词 | §3 |
| P1-11 | 高 | 文件夹唯一约束分 scope 建：system 不含 owner，user 含 owner；system folder 的 owner_user_id 需归一 | §1 |
| P2-12 | 中 | Public Interface 遗漏 `skip_dedup` 表单字段定义 | Public Interfaces |
| P2-13 | 中 | 唯一索引需 preflight 迁移步骤清理已有重复 folder | §1 |
| P2-14 | 中 | `relative_paths[]` 与 `files[]` 缺少 1:1 位置对应规则和长度校验 | Public Interfaces |
| P1-12 | 高 | preflight 去重分组必须与唯一索引规则一致，user scope 需按 owner 分组 | §1 |
| P1-13 | 高 | `skip_dedup=false` 部分失败仍破坏 index 对齐，需全批原子语义 | §2 |
| P1-14 | - | ~~与 P1-12 重复~~（preflight 分组规则已在 P1-12 修正中完整定义） | §1 |
| P2-15 | 中 | Chat `uploadChatFiles()` 必须显式改为逐文件上传，否则全批原子语义下一个失败全部失败 | §2 |
| P2-16 | 中 | `uploadChatFiles()` 返回值必须保持输入对齐（成功放 file_id，失败放 null） | §2 |
| P2-17 | 中 | preflight 一轮合并可能在下层产生新重复，需自底向上或迭代执行 | §1 |
