# 资料库与文档知识入口、复用和返回路径最小闭环计划

> 状态：已按首轮只读评审修订，待闭环复审，未授权实施
> 日期：2026-07-25
> 当前锚点：`branch=main`，`HEAD=main=origin/main=bd5e93cc4c0f77b9c7e06482fd829f3ddea51273`
> 关联主计划：`tasks/document-rag-first-targeted-derived-document-plan-2026-07-25.md`
> 本计划性质：只补充资料库与现有文档知识功能之间的入口、文件复用和导航合同；不改动已经闭合的原文 RAG、定向整理、审核和发布架构。
> 工作区排除项：不得触碰现有 6 个 `tasks/chat-ui-conversation-first-evidence/*.png` 修改和 `tasks/sidebar-task-first-navigation-and-lazy-task-creation-plan-2026-07-25.md` 修改。
> 首轮评审修订：补齐精确 file binding、提交后 enqueue 恢复、资料库通用 KB 状态/动作和 archive/delete 非级联语义；不新增表、分布式事务或状态平台。

## 1. 原始问题与完成条件

### 1.1 已确认的问题

当前产品存在三处用户认知断点：

1. 从文档知识页面上传的原文件已经写入统一 `files` 表，但不出现在资料库“我的文件”中，用户会误以为系统维护了两套文件。
2. 资料库中已有文件没有“建立/打开文档知识”的入口，用户必须重新上传才能进入原文问答和按目标整理流程。
3. 单文档详情页当前固定返回文档知识列表，无法尊重用户从资料库进入的真实来源。

另有一个入口层级问题：

- 资料库现有“预览切片内容”是通用资料库索引的技术辅助能力。
- “建立文档知识”“原文问答”“按目标整理”是用户任务。
- 两者不应作为同级主入口，也不能让用户误以为资料库切片就是文档知识问答和定向整理所使用的唯一源切片。

### 1.2 本轮唯一目标

在不新增存储体系和工作流体系的前提下，让用户能够：

1. 在资料库看到从文档知识入口上传的原文件。
2. 直接复用资料库中的一份现有文件建立或打开文档知识，不重复上传或复制文件。
3. 从资料库进入单文档详情后返回资料库；从文档知识列表进入后返回文档知识列表。
4. 从资料库的独立入口进入文档知识列表，集中查看所有已经进入文档处理流程的文档。
5. 上传或建立文档知识后先获得原文问答能力，只有用户主动填写目标和授权后才进行摘要或其他定向整理。

### 1.3 可测量完成条件

- 文档知识上传产生的 `source_channel=document_distillation` 文件出现在当前所有者的资料库“我的文件”中。
- 从资料库建立文档知识时，原 `file_id` 被复用，`files` 表不新增第二条上传记录。
- 同一文件重复执行“建立文档知识”时打开已有文档，不创建第二个文档或重复 source-ingest。
- queued 新版本在 parse row 产生前仍通过现有 run manifest 的精确
  `source_file_id + document_id` 解析到原文档；相同 hash 但不同 file/authority/owner
  不得被当成精确关联。
- 数据库文档身份已提交但 enqueue 失败、prepared 无 job 或 retryable failed 时，
  后续操作能复用原 document 和原 run 恢复；只有运行工件确实不存在的 identity-only
  orphan 才能在精确文件锁内创建一次恢复 source-ingest。
- 资料库和文档知识列表进入同一详情页时，返回目标分别正确，且切换页签、运行批次、进入审核后不会丢失来源。
- 原文解析完成但用户未主动整理时，`targeted_derivation=0`、current derived version 仍为空。
- 资料库切片预览被明确标识为资料库通用索引详情，不成为摘要或问答的前置步骤。
- 已建立文档知识但没有 `kb_documents` 的文件不得显示成“文档不可检索”；
  `document_distillation` 来源文件不得触发资料库通用 KB reprocess。
- 归档/soft delete 资料库文件不级联停用或删除已有文档知识，确认文案必须明确这一事实。

## 2. 必须遵守的决策准则

### 2.1 必要性优先

每项改动必须直接关闭 1.1 中的一个问题。不能说明当前失败链路和验收变化的内容不进入实施。

### 2.2 最小复用

必须复用：

- 统一 `files` 文件记录和现有存储引用。
- 现有 `distilled_documents` 文档身份。
- 现有 `source_ingest`、Document IR 和 `document_source` 原文 RAG。
- 现有定向整理、人工审核、current derived 和发布链路。

不得新增：

- 数据库表或新文件资产主数据。
- 通用文件—业务对象关系平台。
- 新运行状态平台。
- 新的向量数据库、解析器或检索框架。

### 2.3 分层不混淆

| 层级 | 用户对象 | 责任 |
|---|---|---|
| 资料库 | 所有可管理文件 | 上传、查找、预览、下载、文件夹和文件生命周期 |
| 文档知识列表 | 已进入文档处理流程的文档 | 跨文档查看原文状态、整理状态、待审核、反馈和失败 |
| 单文档详情 | 当前一份文档 | 原文结构、原文问答、按目标整理、审核和当前结果 |

文档知识列表不是资料库的第二份文件列表，也不是“只做过摘要的文档列表”。

### 2.4 上传不等于整理

- 资料库上传只完成现有资料库上传/通用索引流程。
- “建立文档知识”只启动现有 `source_ingest`，不创建 targeted draft。
- 摘要只是“按目标整理”的一种目标，必须由用户在单文档详情页主动发起。
- 不在资料库增加直接“摘要”按钮。

### 2.5 不改变现有权限

- `/document-distillation` 和建立文档知识继续保持管理员权限。
- 资料库中的“文档知识”入口和“建立/打开文档知识”动作只向管理员显示。
- 不在本轮把文档知识能力开放给 member，也不显示一个点击后必然 403 的假入口。

## 3. 当前代码事实

### 3.1 文件已经共用统一存储，但列表过滤断开

- `backend/app/api/v1/document_distillation.py:935-943` 已通过 `save_uploaded_files()` 写入统一 `files` 表，并设置 `source_channel=document_distillation`、`visibility_scope=user`。
- `backend/app/services/library_file_service.py:100-110` 的“我的文件”条件未包含 `document_distillation`，所以这类文件被资料库 UI 隐藏。

### 3.2 资料库上传和文档知识 intake 尚未复用同一文件

- `backend/app/api/v1/library.py:271-387` 的资料库上传会创建 `library_upload` 文件并走通用 KB ingest。
- `backend/app/api/v1/document_distillation.py:907-1004` 的 intake 只接受新的 `UploadFile`，没有接受已有 `file_id` 的入口。

### 3.3 文档列表和单文档详情已经存在

- `frontend/src/app/(admin)/document-distillation/page.tsx:62-75` 已是多文档工作台。
- `frontend/src/components/document-distillation/DocumentDistillationWorkspaceList.tsx:55-67` 已展示原文、定向整理、当前结果和待办状态。
- 列表范围应继续包含只有原文 RAG、尚未整理、整理中、待审核、已发布和失败的文档。

### 3.4 返回路径当前被硬编码

- `frontend/src/app/(admin)/document-distillation/documents/[documentId]/page.tsx:203-209` 固定返回 `/document-distillation`。
- 同页 `openTab()`、`selectRun()`、定向整理启动和新版本 intake 的 `router.replace()` 会重新构造查询参数，若增加入口来源但不统一保留，会在页签切换后丢失。

### 3.5 资料库切片预览属于通用 KB 索引

- `frontend/src/components/library/FileDetailPanel.tsx:351-403` 的“预览切片内容”由 `file.doc_id` 和现有 KB preview 组件驱动。
- 文档知识详情中的原文问答和定向整理走 `document_parse_runs`、Document IR 和 `document_source` 检索合同。
- `FileDetailPanel` 当前展示的解析状态、索引状态、`is_searchable` 和“重新处理”也都属于
  `kb_documents` 通用 KB 责任域；不能继续无差别描述文档知识来源文件。
- `library_file_service.reprocess_file()` 会创建或重跑通用 KB ingest，不是文档知识
  source-ingest。
- 现有 archive/soft delete 只改变 `files.lifecycle_status`；当前 source resolver 和历史
  pinned source 校验不会因此停用已有文档知识。
- 本轮只收口真实文案和动作边界，不统一两套索引，也不新建生命周期体系。

### 3.6 queued 精确绑定和 enqueue 失败已经由现有运行工件表达

- source-ingest manifest 在 parse row 产生前已经保存 `source_file_id`，其
  `document_governance.document_id` 保存精确文档绑定。
- `document_distillation_workspace_service._read_run()` 已能读取上述身份以及
  `stage/status/next_action`。
- `enqueue_document_distillation()` 已能复用现有 job、识别 orphaned job，并把 enqueue
  冲突写成 retryable failed。
- 当前 intake 在数据库 commit 后 enqueue；enqueue 抛错时会删除 run 目录，但已经提交的
  `distilled_documents` 不会回滚，因此必须显式处理 identity-only orphan。

## 4. 冻结后的信息架构与用户流程

### 4.1 两个独立入口

```mermaid
flowchart TD
    L["资料库"] --> F["选择一份文件"]
    F --> A["建立/打开文档知识"]
    A --> D1["单文档详情"]
    D1 --> L

    L --> W["独立入口：文档知识"]
    W --> WL["文档知识列表"]
    WL --> D2["单文档详情"]
    D2 --> WL
```

“返回”按进入来源执行，不把文档知识列表当成所有单文档详情的强制父页面。

### 4.2 从资料库建立文档知识

```text
资料库“我的文件”
→ 选择 PDF / DOCX / MD / TXT
→ 建立文档知识
→ 补充标题、来源机构、文档类型、许可范围和解析方式
→ 复用现有 file_id 启动 source_ingest
→ 进入单文档详情（entry=library）
→ 查看解析状态
→ 原文可问答
→ 用户可选：按目标整理
```

Library 模式不提供“作为已有文档的新版本”选择。已有文档的新版本仍只在该单文档详情页中上传，避免把版本归属选择扩散到资料库。

### 4.3 从资料库打开已有文档知识

```text
资料库选择文件
→ 打开文档知识
→ 进入已有单文档详情（entry=library）
→ 返回资料库并重新选中原文件
```

如果一份历史文件异常关联到多份文档知识，资料库只显示“关联多份文档知识，前往列表查看”，不猜测打开哪一份。

### 4.4 从文档知识列表进入

```text
资料库
→ 文档知识
→ 文档知识列表
→ 选择文档
→ 单文档详情（entry=workspace）
→ 返回文档知识列表
```

### 4.5 从文档知识列表直接上传

保留当前快捷入口，但文案改为“上传并建立文档知识”：

```text
文档知识列表
→ 上传并建立文档知识
→ 文件写入统一 files
→ 启动 source_ingest
→ 进入单文档详情（entry=workspace）
→ 该原文件同时可在资料库“我的文件”中看到
```

## 5. 后端合同

### 5.1 资料库可见性

只修改“我的文件”查询条件，使当前所有者的 `document_distillation` 文件可见。

约束：

- 不把它加入对话附件、AI 生成或系统知识库。
- 不改变 `object_access_policy`。
- 不顺带扩大重复文件自动归档范围；现有 `_PERSONAL_LIBRARY_SOURCE_SQL` 的清理语义保持不变，除非实施中证明列表查询必须共用该常量，否则不得为了命名整齐修改清理范围。

### 5.2 文件到文档知识的只读解析

新增最小服务函数：

```text
resolve_document_knowledge_for_file(
    conn,
    workbench_root,
    file_id,
    owner_user_id,
    source_authority=None,
)
```

解析必须把“精确文件绑定”和“仅内容身份候选”分开，不能混成一个 count。

#### 精确绑定

以下两类都证明精确 `file_id + document_id`：

1. `document_parse_runs.source_file_id=file_id`。
2. 现有非 targeted-derivation run manifest 的：
   - `manifest.source_file_id=file_id`
   - `manifest.document_governance.document_id=document_id`
   - `run_kind` 为 `source_ingest`、缺失或被现有 `_read_run()` 兼容读取为
     `legacy_full`；只排除 `targeted_derivation`

第二类必须复用 `document_distillation_workspace_service` 已有的安全 run-dir 扫描和
`_read_run()` 身份，不重新实现一套任意路径扫描；它负责覆盖 parse row 尚未产生的
initial intake 和 queued 新版本。

两类精确绑定都必须再次读取 `distilled_documents` 并校验：

- `status='active'`
- `owner_user_id=当前 owner_user_id`
- manifest 中 document/file 身份与 DB/文件行一致

parse row 指向其他 owner、manifest 与 DB 身份冲突或同一 file 精确指向多个 active
document 时都必须 fail closed，不能返回任意一项。

#### 仅内容身份候选

`distilled_documents.logical_source_key=source-file:{file_sha256 或 file_id}` 只能作为
identity 候选和 orphan 恢复依据，不能证明当前 `file_id` 已关联该文档。

候选必须同时校验：

- `owner_user_id`
- `source_authority`（只有 intake 已提供该字段时才允许判定精确 identity）
- `status='active'`

规则：

- 同 hash、不同 file_id 且已有其他精确 source binding：不能直接打开、复用或创建，
  返回 identity-unproven。
- 同 hash、不同 source_authority：不能复用，也不能静默创建第二个身份。
- 没有 source_authority 的资料库只读查询不得用 hash 候选显示“打开文档知识”。
- 只有“owner + authority + logical key 唯一匹配，且该 document 没有任何精确
  parse/manifest binding”的情况才定义为 `identity_only_orphan`，由 5.4 执行最小恢复。

返回冻结为：

```json
{
  "relationship_status": "unlinked",
  "document_id": null,
  "run_id": null,
  "run_state": null,
  "exact_document_count": 0,
  "hash_candidate_count": 0
}
```

`relationship_status` 只允许：

| 状态 | 含义 | API/UI 动作 |
|---|---|---|
| `unlinked` | 无精确绑定、无 identity 候选 | 允许建立 |
| `ready` | 精确绑定文档已有可用 current source | 打开已有文档 |
| `active_run` | 精确 source run 的 ARQ job 已验证为 queued/deferred/in_progress | 打开并查看进度，不再 enqueue |
| `recoverable_run` | 精确 run 为 prepared 无 job、orphaned job、retryable failed，或持久状态为 queued/running 但对应 job 不存在 | 复用同一 run 重试 |
| `identity_only_orphan` | 唯一 owner+authority+logical key 文档，但没有任何精确 parse/manifest | 在原 document 上创建一次恢复 run |
| `identity_unproven` | 只有 hash 候选，file/authority 无法证明一致 | fail closed，前往文档列表 |
| `ambiguous` | 多个精确文档、多个 identity 或 manifest/DB 冲突 | fail closed |

run 状态判定必须使用现有 `redacted_status()`、job_id、retryable、active/terminal stage
和 ARQ `Job.status()`；只有真实 job 状态为 queued/deferred/in_progress 才能判定
`active_run`。资料库只读 references 若不查询 Redis，必须返回
`run_state=needs_verification`，由 intake 动作调用现有幂等 enqueue 路径完成验证/恢复；
不得仅凭 state 文件中的 `stage=queued` 宣称处理仍在运行。不得新增第二套运行状态表。

### 5.3 扩展现有文件引用响应

`GET /api/v1/library/files/{file_id}/references` 在现有技能、对话、分析数量之外增加：

```json
{
  "document_knowledge_count": 1,
  "document_knowledge_document_id": "doc_xxx",
  "document_knowledge_relationship_status": "ready",
  "document_knowledge_run_id": null
}
```

- `document_knowledge_document_id` 只在唯一精确绑定时返回；无 source_authority 的
  references 查询不能把 hash 候选冒充为已关联。
- `document_knowledge_count` 只计算精确 file binding；hash candidate 使用
  `relationship_status=identity_unproven` 表达，不计入精确引用。
- 删除确认文案增加“文档知识 n”，并明确“归档或删除这里只影响资料库中的文件记录，
  不会删除或停用已经建立的文档知识和历史问答”。
- 现有 soft-delete、技能、对话、分析引用行为保持不变。

### 5.4 从现有资料库文件建立文档知识

新增：

```text
POST /api/v1/document-distillation/library-files/{file_id}/intake
```

权限：

- `require_role("admin")`。
- 文件必须属于当前用户、`visibility_scope=user`、`lifecycle_status=active`。

请求体复用现有 source intake 字段：

```json
{
  "source_title": "文档标题",
  "source_doc_type": "guideline",
  "source_authority": "来源机构",
  "source_clearance": "local_only",
  "parse_strategy": "fast",
  "ocr_transmission_authorized": false
}
```

不接受：

- `document_id`：资料库入口不负责上传已有文档的新版本。
- `model_id`、`reviewer_model_id`、`model_transmission_authorized`。
- 摘要目标或 targeted scope。

处理顺序：

1. 以 `FOR UPDATE` 锁定精确 `files` 行。
2. 校验所有权、生命周期、扩展名、存储可用性、许可和 OCR 授权。
3. 使用请求中的 `source_authority` 调用 5.2 resolver。
4. `ready`：返回已有 document，不创建 run、不 enqueue。
5. `active_run`：只有 ARQ job 已验证为 active 时才返回已有 document/run 和真实 stage，
   不重复 enqueue。
6. `recoverable_run`：对同一 `run_id` 调用现有
   `enqueue_document_distillation(run_id, retry=true)`，不创建新 run。
7. `identity_only_orphan`：在同一文件行锁内，为唯一原 document 创建一个新的恢复
   source-ingest；不得创建第二个 document。
8. `identity_unproven` 或 `ambiguous`：稳定失败，不猜测。
9. `unlinked`：使用现有 `create_document()`、`create_run_manifest()`、
   `bind_document_governance()` 和 `enqueue_document_distillation()` 创建
   `run_kind=source_ingest`。
10. 所有新建/恢复 manifest 必须绑定原 `file_id`，不得调用
    `save_uploaded_files()`，不得复制文件。

`identity_only_orphan` 的最小判定必须同时满足：

- owner、source_authority、logical key 唯一匹配。
- document 没有任何 parse row。
- workbench 中没有任何可读的、非 `targeted_derivation` 的 run manifest 绑定该
  document。
- 不存在同 hash、不同 authority 的候选。

任一条件不满足都不得用 hash 猜测恢复。

响应：

```json
{
  "document_id": "doc_xxx",
  "run_id": "distill-xxx",
  "stage": "queued",
  "next_action": "open_document",
  "reused_existing_document": false
}
```

复用已有文档时：

```json
{
  "document_id": "doc_xxx",
  "run_id": "distill-xxx",
  "stage": "source_ready",
  "next_action": "open_document",
  "reused_existing_document": true,
  "recovery_action": "none"
}
```

补充约束：

- ready 且没有相关 active run 时 `run_id` 可以为 null，但 stage 必须是
  `source_ready`，不能使用无法证明处理可用性的笼统 `existing`。
- active/recoverable 必须返回实际 run_id 和实际 stage。
- 恢复成功返回 `recovery_action=retried_existing_run|created_orphan_recovery_run`。
- enqueue 抛异常时保留可重试 run 目录和 state；不得再次删除已经绑定 document 的
  run 目录而把它退化成不可诊断 orphan。
- Redis 暂时不可达时保留原 run/state 并返回稳定可重试错误，不能把“无法验证 job”
  当成 active，也不能创建第二个 run。

### 5.5 共用 source-ingest 创建逻辑

当前 multipart 上传入口和新增 Library-file 入口必须复用同一个内部 helper，区别仅为文件来源：

- multipart 模式：先保存上传文件，再传入 `file_row`。
- Library 模式：锁定并读取现有 `file_row`。

helper 只负责：

- 精确 file binding/identity 候选解析。
- 文档身份创建或 identity-only orphan 恢复。
- parent current version 解析。
- source manifest 与 document governance 绑定。
- 事务提交前准备。

enqueue 仍使用现有 pipeline 函数；本轮只调整调用方失败语义：

- 数据库提交后 enqueue 失败时，保留已经准备好的 run manifest/state，并让其成为
  `recoverable_run`。
- 后续同一文件请求在文件锁内复用该 run 重试。
- 不引入 outbox、分布式事务、新表或后台修复平台。

不得借此重构通用上传服务、运行平台或模型路由。

### 5.6 稳定错误

至少冻结：

| HTTP | code | 用户动作 |
|---|---|---|
| 400 | `source_type_unsupported` | 选择 PDF、DOCX、MD 或 TXT |
| 403/404 | 复用现有文件可见性错误 | 返回资料库刷新 |
| 409 | `source_file_inactive` | 恢复文件后重试 |
| 409 | `source_file_unavailable` | 处理存储缺失后重试 |
| 409 | `document_knowledge_file_ambiguous` | 前往文档知识列表处理 |
| 409 | `document_knowledge_file_identity_unproven` | 前往文档知识列表核对，不自动复用 |
| 409 | `document_knowledge_binding_drift` | 刷新文件详情，检查 manifest/DB 身份 |
| 409 | `document_knowledge_run_not_recoverable` | 打开文档详情查看失败状态 |
| 503 | `document_knowledge_run_status_unavailable` | 保留原 run，稍后重试 |
| 403 | `source_clearance_blocked` | 修改许可范围 |
| 409 | 复用现有 OCR 授权错误 | 确认解析授权 |

文件、权限、identity 和授权错误必须在创建新 run 目录和发送文档内容前返回。
已有 run 的状态验证/恢复错误不得删除或覆盖原 run 工件，也不得发送文档内容。

## 6. 前端合同

### 6.1 资料库独立入口

在资料库 hero 操作区增加管理员可见的次级按钮：

```text
[文档知识] [上传文件]
```

- `文档知识` 跳转 `/document-distillation`。
- 不新增顶层菜单。
- 不加入“我的文件 / 对话附件 / AI 生成 / 系统知识库”标签，因为这些标签是文件分类，文档知识是工作台。
- 不新增数量卡片、统计看板或新首页。

### 6.2 文件详情中的文档知识区

只在以下条件成立时展示：

- 当前用户是管理员。
- 当前来自“我的文件”。
- 文件属于当前用户且处于 active。
- 扩展名为 PDF、DOCX、MD 或 TXT。

状态与动作：

| resolver 状态 | UI |
|---|---|
| `unlinked` | `建立文档知识` |
| `ready` | `打开文档知识` |
| `active_run` | `查看文档知识处理进度` |
| `recoverable_run` | `恢复文档知识处理` |
| `identity_only_orphan` | 完成 intake 字段确认后恢复原 document |
| `identity_unproven` | `需要核对关联` + `前往文档知识列表` |
| `ambiguous` | `关联异常` + `前往文档知识列表` |
| 源文件不可用 | 禁用建立并显示原因 |

“建立文档知识”打开现有 intake 表单的 Library-file 模式：

- 展示已选文件名，不出现新的文件选择器。
- 默认标题取去扩展名后的文件名。
- 保留来源机构、文档类型、许可范围、解析方式和必要 OCR 授权。
- 隐藏“作为已有文档的新版本”。
- 成功后进入：
  `/document-distillation/documents/{document_id}?entry=library&library_file_id={file_id}`。

`recoverable_run` 的恢复动作必须复用已有 run；`identity_only_orphan` 的恢复必须复用已有
document。前端不得通过再次点击制造新的 document 或 run。

不新建一个功能重复的完整表单；应扩展现有
`DocumentDistillationIntakeDialog` 支持 `upload` 和 `existing_file` 两种输入模式，
或提取两者实际共用的最小字段组件。

### 6.3 资料库通用索引和文件生命周期层级

资料库文件详情：

1. 主任务：建立/打开文档知识。
2. 普通查看：预览原文件、下载原文件。
3. 技术辅助：资料库通用索引状态和切片。

通用 KB 状态必须 source-aware 展示：

- `解析状态` 改为 `资料库解析状态`。
- `索引状态` 改为 `资料库索引状态`。
- `可检索` 改为 `资料库可检索`。
- 没有 `kb_documents` 时显示“未建立资料库索引”，不能显示成“文档不可检索”。
- 文档知识 readiness 只在独立“文档知识”区显示，不复用 `file.is_searchable`。

通用 KB 动作必须 source-aware：

- “预览切片内容”改为“查看资料库索引切片”，置于原文件预览和下载之后，保持次级样式。
- 普通资料库文件保留 reprocess 时，文案改为“重建资料库索引”。
- `source_channel=document_distillation` 的文件隐藏通用 KB reprocess，不能通过此入口
  创建 `kb_documents` 或触发 `index_kb_document`。
- 文档知识的重试/重新解析只能从文档知识区或单文档详情进入。

必须增加辅助说明：

> 这里展示资料库通用索引切片；文档问答和按目标整理使用文档知识的原文处理结果。

archive/delete 语义冻结为：

- 仍复用现有资料库 archive 和 soft-delete，不新增级联。
- 归档只让文件退出默认资料库列表。
- soft delete 只把资料库文件记录标记为 deleted。
- 两者都不删除、不停用已有 `distilled_documents`、source parse、文档问答、当前整理结果
  或历史问答。
- 当 `document_knowledge_count>0` 时，归档和删除确认框必须明确显示上述非级联后果。
- restore 只恢复资料库可见性，不重建或切换文档知识源。

本轮不增加第二个原始切片管理页面，不在单文档详情页增加新的 source-chunk 调试器。

### 6.4 文档知识列表

保留 `/document-distillation`，定位为独立的跨文档工作台。

列表继续包含：

- 只有原文 RAG、从未整理的文档。
- 正在解析或索引的文档。
- 正在按目标整理、待审核的文档。
- 已有 current derived 的文档。
- 处理失败或有反馈的文档。

页面调整：

- 说明改为“集中查看已建立文档知识的文件；原文可直接问答，需要时再按目标整理。”
- 主按钮改为“上传并建立文档知识”。
- 列表行、箭头、登记完成和直接上传后的详情链接统一携带 `entry=workspace`。

不增加“摘要文档列表”，不把资料库全部文件复制进此列表。

### 6.5 单文档详情的返回合同

冻结查询参数：

```text
entry=library|workspace
library_file_id=<file_id>   # 只在 entry=library 时允许
```

禁止接受任意 `returnUrl`，避免开放重定向和复杂状态恢复。

返回规则：

| 进入来源 | 返回按钮 | 目标 |
|---|---|---|
| `entry=library` | 返回资料库 | `/library?category=my_files&file_id={library_file_id}` |
| `entry=workspace` | 返回文档知识 | `/document-distillation` |
| 缺失或非法 | 返回文档知识 | `/document-distillation` |

详情页以下动作必须保留 `entry` 和 `library_file_id`：

- 切换原文、原文结构、整理草稿、当前结果、反馈和版本页签。
- 选择处理批次。
- 开始/继续定向整理。
- 新版本解析完成后的 `router.replace()`。
- 失败重试后刷新当前页。

为避免每个跳转手写参数，应在现有
`frontend/src/lib/document-distillation-workbench.ts` 增加一个仅服务本页面的 URL builder；
不得扩展为全站通用导航框架。

### 6.6 资料库返回后的文件恢复

`/library` 增加只读查询参数：

```text
file_id=<file_id>
```

- 仅在 `category=my_files` 下尝试通过现有 `getLibraryFile()` 恢复文件详情。
- 无权访问、文件已删除或参数非法时静默回到普通资料库列表，并显示一次可理解提示。
- 不在本轮序列化和恢复文件夹展开、分页、筛选器等全部页面状态。

## 7. 实施阶段

### 阶段 A：文件可见性、关联解析和已有文件 intake

修改：

- 资料库“我的文件”纳入 `document_distillation`。
- 增加文件到文档知识的只读 resolver。
- 扩展文件 references DTO。
- 增加 from-library intake 和共用 source-ingest helper。
- 复用现有 run manifest/status 关闭 queued 精确绑定和 enqueue 失败恢复。
- 冻结幂等、权限和稳定错误。

阶段完成标准：

- 复用现有文件不会产生第二条 `files` 记录。
- 同一文件重复请求不会产生第二个文档或 source-ingest。
- queued 新版本在 parse 前仍精确解析到原 document。
- 同 hash 不同 file/authority/owner、manifest/DB 漂移、多关联、无权、非 active、
  文件缺失和不支持类型均 fail closed。
- ready、active、recoverable 和 identity-only orphan 分别进入第 5.2 定义的唯一动作。
- enqueue 失败后的重试复用原 document/run，identity-only orphan 恢复不新建 document。
- 新接口不会创建 targeted draft 或调用摘取模型。

### 阶段 B：资料库入口、单文件动作和来源感知导航

修改：

- 资料库增加独立“文档知识”入口。
- 文件详情增加建立/打开动作。
- intake dialog 支持 existing-file 模式。
- 文档列表文案和直接上传按钮调整。
- 详情页实现 `entry` 返回合同并在全部内部跳转中保留。
- 资料库读取 `file_id` 恢复文件详情。
- 通用 KB 状态改名/按有无 `kb_documents` 展示，切片预览改名并降低层级。
- `document_distillation` 文件隐藏通用 KB reprocess。
- archive/delete 确认明确非级联语义。

阶段完成标准：

- 两条入口路径及返回目标完全符合第 4 节。
- 切换详情页签或运行批次后返回目标不漂移。
- member 看不到不可用的文档知识入口。
- 移动端 Sheet 和桌面右侧详情面板使用同一动作合同。
- document source ready、KB doc 不存在时不显示“文档不可检索”。
- 资料库动作不会误触发文档知识文件的通用 KB ingest。

### 阶段 C：回归与真实页面验收

只做与本计划相关的测试和真实浏览器流程，不启动新的检索准确率评测、模型 benchmark 或治理计划。

阶段完成标准见第 8 节。

## 8. 测试与验收矩阵

### 8.1 后端单元/集成测试

必须覆盖：

1. “我的文件”能看到当前用户的 `document_distillation` 文件，其他分类和其他用户不可见。
2. resolver 能识别：
   - parse-run 明确绑定。
   - queued initial/new-version run manifest 的精确 file/document 绑定。
   - legacy manifest 不含 `run_kind` 时仍按精确 file/document 绑定解析，并按真实
     run 状态落到 `ready` 或 `recoverable_run`，不能落到
     `identity_unproven` / `identity_only_orphan`。
   - parse/manifest 两种精确来源去重。
   - source-ready、queued/running、prepared 无 job、retryable failed、orphaned job。
   - state 标记 queued/running 但 ARQ job 不存在或 Redis 暂不可验证时，不误报 active。
   - owner/authority/logical-key 唯一的 identity-only orphan。
   - 同 hash 不同 file、不同 authority、不同 owner 不自动复用。
   - manifest/DB 身份冲突和历史多关联歧义 fail closed。
3. references 只把精确 file binding 计为文档知识引用，不把 hash candidate 冒充关联。
4. from-library intake：
   - 不调用 `save_uploaded_files()`。
   - manifest 使用原 `file_id` 和 hash。
   - 创建的 run 必须是 `source_ingest`。
   - 不出现 targeted 或模型授权字段。
5. ready/active 只返回已有身份；recoverable 复用同一 run 重试；identity-only orphan
   测试必须显式证明 workbench 中确实不存在任何绑定该 document 的 manifest，并在同一
   document 上只创建一个恢复 run。
6. enqueue 抛异常后保留 retryable run；再次请求恢复同一 document/run。
7. 数据库已有 document 但 run 目录缺失时不能返回虚假的 `existing/source_ready`。
8. Redis 暂不可达时保留原 run/state，返回稳定可重试错误，不创建第二个 run。
9. 不支持类型、权限、生命周期、存储缺失和 OCR 授权在运行目录/transport 前失败。
10. 两个独立数据库连接同时为同一 `file_id` 建立或恢复文档知识时，文件行锁使结果线性化，只存在一个 document 和一个 active/recovery source-ingest；测试使用显式 barrier，不依赖 `sleep` 伪造竞态。
11. `document_distillation` 文件不能调用通用 `reprocess_file()`；普通资料库文件仍能明确
    执行“重建资料库索引”。
12. archive/delete 后 document source 和历史 pinned context 继续可用，restore 只恢复资料库
    可见性。
13. 当前 multipart intake、新版本 intake 和 source-only Chat 既有测试继续通过。

### 8.2 前端 DOM 测试

必须覆盖：

1. 管理员在资料库看到“文档知识”独立入口；member 不看到。
2. unlinked、ready、active、recoverable、identity-unproven 和 ambiguous 分别显示第 6.2
   冻结的动作。
3. existing-file 表单无文件选择器和“已有文档新版本”，但保留必要来源/解析字段。
4. 成功建立或打开后 URL 带
   `entry=library&library_file_id=...`。
5. 列表进入详情带 `entry=workspace`。
6. 详情页返回按钮按来源显示正确文案和目标。
7. 切换 tab、run、开始整理和重新解析后仍保留来源参数。
8. `/library?category=my_files&file_id=...` 恢复同一文件详情。
9. “查看资料库索引切片”处于次级查看区，且不与“建立文档知识”同级。
10. document source ready 但无 KB doc 时显示“文档知识可打开”和“未建立资料库索引”，
    不显示“文档不可检索”。
11. `document_distillation` 文件没有“重建资料库索引”；普通资料库文件使用该精确文案。
12. 有文档知识引用时，archive/delete 确认明确“不删除或停用文档知识和历史问答”。

### 8.3 真实浏览器验收

使用本地真实页面完成：

#### 流程一：文档知识直传

```text
/document-distillation
→ 上传并建立文档知识
→ 单文档详情
→ /library 我的文件
→ 能看到同一原文件
```

验证数据库只有一条对应上传文件记录。

#### 流程二：资料库现有文件

```text
/library
→ 选择现有文件
→ 建立文档知识
→ 单文档详情
→ 返回资料库
→ 原文件详情恢复
```

验证：

- 请求复用原 `file_id`。
- 没有第二次文件上传请求。
- 没有 targeted draft、current derived 或 `document_distillation_extract` 调用审计。

#### 流程三：独立工作台

```text
/library
→ 文档知识
→ 文档知识列表
→ 选择文档
→ 单文档详情
→ 切换页签和批次
→ 返回文档知识列表
```

#### 流程四：切片入口

- 资料库中显示“查看资料库索引切片”。
- 文档知识详情中的问答来源和审核来源仍按现有页码/原文证据工作。
- 不向用户暗示资料库通用切片就是定向整理的唯一输入。

#### 流程五：失败恢复

- 故障注入 enqueue 失败，确认 document 和可重试 run 身份保留。
- 再次从同一资料库文件进入，显示“恢复文档知识处理”并复用原 run。
- prepared/no-job、retryable failed 和 orphaned job 均恢复到同一 document。
- identity-only orphan 只创建一个恢复 source-ingest，不创建第二个 document。

#### 流程六：资料库生命周期

- document source ready、KB doc 不存在时，文档知识区显示可打开，资料库索引区显示
  “未建立资料库索引”。
- `document_distillation` 文件没有通用 KB reprocess。
- 归档/删除确认明确非级联；执行后已有文档知识、原文问答和历史 pinned context 仍可用。
- restore 后文件重新出现在资料库，不改变 current source。

浏览器验收同时检查 console error/warning、失败请求、桌面布局和移动端 Sheet。

### 8.4 建议执行命令

实施后按实际测试文件补齐精确模块名，至少执行：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_library_api \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_document_distillation_document_first_services \
  backend.tests.unit.test_document_source_session_linearization -v

cd frontend
npm run test:document-distillation-phase-c
npm run build

cd ..
git diff --check
```

如果新增独立测试文件，必须显式加入命令，不能以“相关测试已通过”代替真实执行数量。

## 9. 回滚

- 不新增数据库表或迁移。
- 移除 Library-file intake、资料库动作和入口后，现有文档知识直传仍可继续使用。
- 回退“我的文件”过滤条件后，只会重新隐藏 `document_distillation` 文件，不删除文件和文档数据。
- 通过新入口创建的 `distilled_documents`、source parse 和索引均是现有合法数据，回滚 UI 时不删除。
- 通过恢复路径重新入队或新建的 orphan recovery run 仍是现有合法 source-ingest，
  回滚代码时不删除 run、document 或 source index。
- 移除 `entry` 参数处理后，详情页恢复当前固定返回文档列表行为。
- 不增加 feature flag、双写或临时兼容表。

## 10. Now / Later / Not needed

### Now

- 文档知识上传文件在资料库可见。
- 资料库现有文件建立/打开文档知识。
- 资料库独立进入文档知识列表。
- 单文档详情按来源返回。
- 精确 parse/manifest file binding 和 owner/authority fail-closed。
- ready/active/recoverable/identity-only orphan 的最小恢复。
- 资料库通用 KB 状态、切片、reprocess 与文档知识责任域分离。
- archive/delete 非级联语义和提示。
- 必要的幂等、权限、失败提示和回归测试。

### Later

只有出现真实、可测量问题后再讨论：

- 资料库通用 KB 切片与 `document_source` 切片的复用或统一。
- 批量建立文档知识。
- member 使用文档知识的权限模型。
- 恢复完整的资料库文件夹、分页和筛选现场。
- 文档知识列表的额外统计或批量操作。

这些内容不影响本轮完成条件。

### Not needed

- 合并资料库和文档知识页面。
- 新建“摘要文档列表”。
- 新建文件—文档通用关系表。
- 新建资产治理平台或状态平台。
- outbox、分布式事务或新的后台修复平台。
- 上传后自动摘要、自动穷尽知识或自动发布。
- 资料库直接增加“摘要”按钮。
- 新增模型选择 UI或修改模型路由。
- 新增 source-chunk 调试页面。
- 重做资料库目录、重复文件管理、存储完整性或系统知识库。
- 改动 current derived、版本、反馈、审核和发布架构。

## 11. 预计代码边界

允许修改：

- `backend/app/api/v1/document_distillation.py`
- `backend/app/services/document_distillation_lifecycle_service.py`
- `backend/app/services/document_distillation_workspace_service.py`，仅把现有安全 run 扫描/
  `_read_run()` 复用为精确 file binding 和恢复状态读取，不新增运行体系
- `backend/app/services/library_file_service.py`
- `backend/app/api/v1/library.py`，仅在 references DTO/API 映射确有需要时
- `frontend/src/app/(admin)/library/page.tsx`
- `frontend/src/components/library/FileDetailPanel.tsx`
- `frontend/src/app/(admin)/document-distillation/page.tsx`
- `frontend/src/app/(admin)/document-distillation/documents/[documentId]/page.tsx`
- `frontend/src/components/document-distillation/DocumentDistillationIntakeDialog.tsx`
- `frontend/src/components/document-distillation/DocumentDistillationWorkspaceList.tsx`
- `frontend/src/lib/api.ts`
- `frontend/src/lib/document-distillation-workbench.ts`
- 与上述合同直接对应的后端、前端 DOM 和浏览器测试

默认禁止修改：

- 数据库表定义和迁移。
- `backend/app/services/llm_registry_service.py`
- targeted derivation、publish gate、current-derived 事实主链。
- Chat 通用路由和 Default Agent。
- 资料库重复清理、存储完整性和文件夹服务。
- 全局 Sidebar/导航架构。

若实施发现必须修改禁止范围，必须停止并重新说明必要性，不能自行扩大计划。

## 12. 评审与实施授权条件

实施前评审只需回答以下问题：

1. 是否确实复用同一个 `file_id`，没有把已有文件下载后再上传或复制？
2. 精确 binding 是否同时覆盖 parse row 和 queued/new-version run manifest，并对两条路径
   校验 document owner、file 和 governance 身份？
3. hash/logical key 是否只作为 authority-aware identity 候选/orphan 恢复依据，而不会把同
   hash 不同 file/authority/owner 自动复用？
4. ready、active、recoverable、identity-only orphan 是否分别有唯一动作；commit 后
   enqueue 失败是否保留并复用原 document/run？
5. 并发建立和恢复是否由精确文件行锁线性化，而不是依赖前端按钮禁用？
6. document-distillation 文件是否不再暴露通用 KB reprocess；通用 KB 状态是否不会被
   描述成文档知识 readiness？
7. archive/delete 是否明确只影响资料库记录且不级联文档知识，并有对应回归测试？
8. 是否继续保持“先原文 RAG，后可选按目标整理”，没有在资料库入口自动触发模型摘取？
9. 是否只增加资料库中的独立工作台入口，没有新增顶层菜单或把文档知识做成文件分类标签？
10. 单文档详情的来源参数是否在所有内部 replace/push 中保留，且不接受任意 return URL？
11. 是否没有借机统一索引、新增表、分布式事务或状态平台？
12. 是否保持管理员权限、既有审核/发布合同和工作区排除项？

全部回答为“是”后，计划才可进入实施；实施完成并通过第 8 节验收后停止，不追加 Later 内容。
