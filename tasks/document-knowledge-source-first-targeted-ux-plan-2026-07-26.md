# 文档知识原文优先与后台定向整理 UI/UX 最小闭环计划

> 状态：实施完成；Claude 修复闭环与 Codex 独立复核均通过，待用户决定提交/推送
> 日期：2026-07-26
> 分支：`codex/document-knowledge-source-first-ux`
> 锚点：`HEAD=main=origin/main=b9f720fc142e26cce7a03250bc2b0cc7c614e1c3`
> 关联既有计划：
> - `tasks/document-rag-first-targeted-derived-document-plan-2026-07-25.md`
> - `tasks/library-document-knowledge-entry-navigation-plan-2026-07-25.md`
>
> 本计划只收口已经实现的“原文 RAG + 可选定向整理”在 UI 层的展示、状态接线和多文档进度入口。
> 不重做原文解析、向量索引、问答、定向摘取、人工审核、发布或后台队列。

## 1. 原始问题与唯一目标

### 1.1 已验证的问题

以文档
`doc_f0fbed99b708f90681006c7df1ae5a2d`
为当前复现样本：

- 当前成功源运行：
  `distill-20260724-87ad372b38`。
- 当前成功解析：
  `parse_run_c82fa525708a615b65eb5b0125d6b9ed`。
- 当前原文检索块：
  314 个。
- 当前 targeted draft：
  0。
- 当前派生版本：
  0。

后端已经支持：

- 当前源身份解析。
- 原文切片读取。
- source-only Chat。
- 定向范围预览、范围确认和模型授权。
- targeted run 创建、后台入队、进度状态、失败重试。
- 人工审核、发布和 current derived 读取。
- 文档知识列表中的定向状态、进度和目标文本。

但当前单文档详情页仍存在以下产品断点：

1. “原文”页只显示状态数字，看不到原文 PDF 和真实原文切片。
2. “原文结构”把旧的全量覆盖账本暴露为普通用户主流程，显示
   `207 项待处理`、`等待人工判断`、`剩余表格内容`，让用户误以为
   原文 RAG 或定向整理必须先完成全量人工处理。
3. “整理草稿”“当前整理结果”“发布版本”无条件显示，即使没有对应数据。
4. 定向整理入口混在顶部操作中，用户难以理解它是原文之上的可选动作。
5. targeted run 入队成功后，当前页面跳到空的“整理草稿”页，形成被动等待感。
6. 用户同时发起多个定向整理后，现有文档知识列表虽有“进行中”筛选和进度字段，
   但没有清晰展示整理目标、筛选数量和后台任务认知。

### 1.2 本轮唯一目标

把单文档详情改成“原文优先工作区”：

- 默认可查看 PDF 和当前源的真实原文切片。
- 原文问答始终是基础能力。
- 用户按需填写自然语言“整理目标”，确认范围后启动后台整理。
- 启动成功后立即恢复原文页面可操作状态。
- 用户可在文档知识列表统一查看所有后台整理的文档、目标和进度。
- 只有真实存在审核内容或已发布结果时，才显示相应页面入口。

### 1.3 可测量完成条件

1. 当前复现文档默认进入“原文”，显示当前源的 PDF 预览和
   `314 个原文切片已可检索`，切片内容来自
   `/documents/{document_id}/source-chunks`。
2. 普通导航不再出现“原文结构”“整理草稿”“当前整理结果”“发布版本”空页签。
3. 普通原文页不显示 `207 项待处理`、`等待人工判断` 或“剩余表格内容”。
4. 点击“按目标整理”打开右侧抽屉，用户只填写自然语言整理目标，不填写技术提示词。
5. 用户确认范围和授权后点击“开始整理”；入队成功即关闭抽屉，不跳到空审核页，
   原文、切片、问答和导航仍可操作。
6. 运行中的详情页显示非阻塞进度条、目标和“任务在后台继续”的说明，并自动刷新。
7. `/document-distillation` 的“整理中”筛选显示数量；每行展示文档、整理目标、
   完成单元数和更新时间。
8. targeted run 完成后自动进入“待审核”；发布后才显示“整理结果”入口。
9. source-only Chat、定向 publish gate、模型授权 fail-closed、现有资料库返回路径均不回归。

## 2. 已批准的产品决策

### 2.1 页面定位

这不是资料库列表，也不是独立的“定向整理页面”。

```mermaid
flowchart LR
    L["资料库"] --> D["单文档知识详情"]
    W["文档知识列表"] --> D
    D --> S["原文 PDF + 原文切片 + 原文问答"]
    S --> T["可选：按目标整理"]
    T --> Q["后台整理"]
    Q --> R["人工审核"]
    R --> P["当前整理结果"]
```

- `/library`：管理所有文件。
- `/document-distillation`：查看所有进入文档知识流程的文档和状态。
- `/document-distillation/documents/{document_id}`：处理当前一份文档。
- “按目标整理”是单文档详情中的可选动作，不新建独立一级页面。

### 2.2 用户填写的是目标，不是提示词

UI 字段统一称为：

> 这次要整理什么？

示例：

> 提取诊断标准、评估量表、治疗方案与监测要求。

不得要求用户书写角色、JSON、输出格式或模型指令。
稳定提示词和结构化输出合同继续由现有后端负责。

### 2.3 定向整理必须是后台任务

右侧抽屉只负责：

1. 输入目标。
2. 定位相关范围。
3. 调整并确认范围。
4. 确认模型传输授权。
5. 发起后台任务。

入队成功后：

- 抽屉立即关闭。
- 页面不得被模态层、loading overlay 或 disabled 状态阻塞。
- 不自动跳到尚未产生审核内容的页面。
- 用户可以继续阅读、检索切片、问文档、返回列表或离开页面。
- 运行状态通过轻量进度条和文档知识列表表达。

只有入队失败时抽屉可以保持打开并显示错误。
若 draft 已创建但入队失败，重试必须复用同一 run，不得重复创建 draft。

### 2.4 不把旧全量覆盖账本作为普通用户前置步骤

targeted publish 已使用 selected target ledger，不要求源文档所有 coverage unit
先变成 processed。

因此：

- 从普通页签中移除“原文结构”入口。
- 不删除 `DocumentCoverageReview` 或相关后端能力。
- 既有 `tab=coverage` 深链接继续可用，供已有审核证据跳转和诊断使用。
- 定向预览中结构不可信的表格范围继续被禁用，并显示重新解析提示。
- 本轮不建设新表格编辑器，也不扩展人工覆盖平台。

### 2.5 不新建任务中心

多文档后台整理统一入口继续是：

```text
资料库
→ 独立按钮“文档知识”
→ 文档知识列表
→ 筛选“整理中”
```

不新增：

- 全局后台任务中心。
- 新任务表。
- 新队列。
- 新状态服务。
- 新通知平台。

## 3. 已批准效果图

效果图只作为信息层级和交互状态参考；本计划中的文字合同是唯一验收依据。
不得为了逐像素复刻而引入新设计系统或无关组件。以下效果图细节不构成需求：

- 图中的章节标题只是示意；API 没有真实标题时不得生成标题。
- 图中的缩放按钮和 `/总页数` 不在本轮范围；总页数未知时只显示当前页。
- 多文档效果图虽画成第二张专用表，实际必须复用同一份文档知识列表及其筛选。
- 效果图中的侧边栏与当前产品不一致，本轮不得修改 Sidebar。

### 3.1 按目标整理抽屉

![按目标整理抽屉](document-knowledge-source-first-targeted-ux-evidence/01-targeted-drawer-confirmed.png)

### 3.2 入队后的非阻塞原文页

![后台整理状态](document-knowledge-source-first-targeted-ux-evidence/02-background-running-confirmed.png)

### 3.3 多文档统一进度

![多文档统一进度](document-knowledge-source-first-targeted-ux-evidence/03-cross-document-progress-confirmed.png)

## 4. 当前代码事实与最小改动理由

### 4.1 原文切片读取已经存在

- API：
  `GET /api/v1/document-distillation/documents/{document_id}/source-chunks`
- 后端：
  `backend/app/services/document_source_retrieval_service.py`
  的 `read_current_source_chunks()`。
- 前端：
  `frontend/src/components/document-distillation/DocumentSourceChunkDrawer.tsx`。

现有读取严格绑定数据库解析出的 current source identity，
并同时约束 `run_id + source_scope + file_id`。
本轮不得改变这一安全边界。

效果图包含切片搜索，当前接口只有 offset/limit。
因此本轮只增加一个可选的只读 `q` 参数，不增加检索系统：

- `q` 为空：保持当前读取行为。
- `q` 非空：在同一 current source identity 条件下对 `chunk_text` 做参数化文本过滤。
- 先在未应用 `q` 的同一 current source identity 下计算 `source_total`。
- 只有 `source_total=0` 才沿用当前“原文索引不可用”的 409 fail-closed 语义。
- 应用 `q` 后计算 `matched_total`；零命中返回 HTTP 200 和空 `items`，不得进入重建索引动作。
- 响应新增 `source_total` 与 `matched_total`。
- 保留既有 `total` 字段作为 `matched_total` 的兼容别名，供现有分页调用继续使用。
- `q` 为空时 `source_total=matched_total=total`。
- 原文页顶部固定数量使用 `source_total`；搜索结果和分页使用 `matched_total/total`。
- 结果仍按 parse run 的原始顺序排列。
- 不调用向量检索、不调用模型、不写数据库。

### 4.2 PDF 预览能力已经存在

- `LibraryFilePreviewDialog` 已使用 `fetchLibraryFileBlob()`。
- `PdfPageViewer` 已支持 blob URL 和页码定位。
- 单文档详情已经能通过 current source 的 `source_file_id` 获取 `LibraryFile`。

本轮只在原文页复用上述能力：

- PDF 且本地源可读：显示内嵌 PDF 单页预览。
- 点击切片“定位原文”：切换到该切片页码。
- 页码改变时以 `key={pageNumber}` 或等价方式强制重挂载 PDF iframe，
  保证连续从第 3 页定位到第 12 页时真实更新，而不只改变 React props。
- `PdfPageViewer` 未返回总页数时只显示当前页，不伪造 `/N`。
- 非 PDF、源文件不可读或内嵌预览失败：切片列表仍可使用，并提供现有预览/下载入口。
- 不新增 PDF 渲染器。
- 不增加缩放、目录同步或新的 PDF 工具栏。

### 4.3 targeted 后台入队已经存在

`TargetedDerivationDialog.start()` 当前已经按顺序调用：

1. `createTargetedDocumentDerivation()`。
2. `startDocumentDistillationRun()`。

`POST /runs/{run_id}/start` 只负责 ARQ 入队并返回，不等待模型任务完成。

当前问题不仅是成功回调跳转到 `tab=review`，还包括 create 成功而 start
失败后的单草稿恢复。本轮冻结为：

- create 返回后，抽屉保存 `createdRunId`。
- start 成功：关闭抽屉，刷新 workspace，保持 `tab=overview`，
  显示一次“已开始整理，可离开当前页面”提示。
- start 失败：不得再次调用 create；调用非导航型父级回调刷新 workspace，
  关闭并卸载本次抽屉，显示“草稿已保存，可重新开始”的错误提示。
- 父页面刷新后立即显示该 prepared/failed run 的现有“开始整理”或“重试”动作。
- 后续恢复只使用现有 run 的 start/retry API，不创建第二个 draft。
- `resetForObjective` 只允许在尚未 create 时重新预览；一旦存在
  `createdRunId`，不得回到会再次 create 的路径。

实施复核补充了一个已证明的状态顺序问题：现有
`enqueue_document_distillation()` 会先把 state 写成 `queued`，再连接 Redis。
因此 Redis 连接失败时，API 虽返回失败，workspace 却仍把 run 读成 active。
本轮允许对现有 enqueue helper 做唯一一项最小修订：

- 先成功取得 Redis 连接，再把 state 写成 `queued` 并 enqueue。
- Redis 连接在任何 queued 写入前失败时，run 保持原 `prepared` 状态和同一 run id。
- 不新增 outbox、状态表、队列、重试框架或分布式事务。
- 对已经进入 `enqueue_job` 后才发生的未知网络结果，继续沿用现有 job-id
  幂等与 liveness 校验，不扩大本轮语义。

### 4.4 workspace 已经包含目标和进度

`document_distillation_workspace_service._read_run()` 已返回：

- `objective_text`
- `completed_units`
- `total_units`
- `progress_percent`
- `targeted_status`

`DocumentWorkspaceSummary.derivation_run` 已携带该结构。

所以列表展示整理目标不需要：

- 新数据库字段。
- 新 manifest。
- 新 API 端点。
- 新状态聚合服务。

只需读取 `item.derivation_run.objective_text`。

## 5. 冻结后的页面状态合同

### 5.1 单文档页签

| 数据状态 | 可见页签 |
|---|---|
| 只有原文 RAG | 原文、问题反馈 |
| targeted 正在运行 | 原文、问题反馈 |
| targeted 已产生可审核内容 | 原文、整理与审核、问题反馈 |
| 已发布 current derived | 原文、整理结果、问题反馈 |
| 同时有新草稿和旧 current derived | 原文、整理与审核、整理结果、问题反馈 |

规则：

- “原文”始终是默认页。
- “整理与审核”只在真实存在可审核内容时出现。
- “整理结果”只在 `current_version` 存在时出现。
- “发布版本”不再是普通顶级页签。
- `tab=coverage`、`tab=versions` 的既有深链接不得 404；
  可以继续渲染旧组件，但不进入普通导航。
- 原 `DocumentDistillationOverview` 承载的 legacy full run
  预检、范围确认、resolution 保存、启动和重试不得删除；
  迁移到隐藏的 `tab=legacy`（或等价内部路由），不出现在普通导航。
- 只有当前选中的 `legacy_full` run 仍存在可执行动作时，才在技术详情中显示
  次要入口“处理旧任务”；普通 source-first 文档不得显示该入口。
- 对指向当前不可见页签的旧 URL，页面应稳定回到“原文”，
  不显示空白页或死入口。

### 5.2 原文页

桌面布局：

- 左侧：当前源文件预览。
- 右侧：当前源切片。

移动或窄屏：

- 纵向排列。
- 切片仍是可访问内容。
- 不要求本轮实现新的移动端 Sheet 体系。

切片区域显示：

- 当前总数。
- 搜索框。
- 页码。
- 原文摘录。
- “定位原文”。
- 上一页/下一页。

不得凭空生成章节标题。若当前 source chunk 没有结构标题字段，
只显示页码和真实摘录。

### 5.3 定向整理抽屉

抽屉触发文案：

- 首次：`按目标整理`
- 已有当前结果：`重新按目标整理`

抽屉步骤仍复用现有一次性流程，不建设新的 stepper 框架：

1. 填写目标。
2. 点击“定位相关范围”。
3. 默认只显示系统建议范围。
4. 点击“查看完整目录”后才展开完整目录。
5. 用户调整并确认。
6. 用户确认模型传输授权。
7. 点击“开始整理”。

失败语义：

- 范围预览失败：抽屉保持打开。
- draft 创建失败：抽屉保持打开。
- draft 创建成功、入队失败：保存 created run id，刷新父级 workspace，
  关闭并卸载抽屉；父页显示该 run 的“开始整理/重试”动作。
- 上述失败后再次点击恢复动作，只调用现有 run 的 start/retry，不再 create。
- 用户不得在同一抽屉中通过修改目标或重置流程绕回第二次 create。
- 入队成功：关闭抽屉并恢复原文页。

### 5.4 运行中状态

详情页顶部显示一条非阻塞信息：

```text
正在按目标整理
已完成 {completed_units}/{total_units} 个原文单元
任务会在后台继续，你可以继续阅读、问文档或离开页面
```

- 使用 `aria-live="polite"`。
- 不覆盖页面。
- 不禁用原文和问答操作。
- 详情页只在 `derivation_run.stage` 属于现有 pipeline
  `ACTIVE_STAGES={queued, parsing, ingestion_gate, unitizing, distilling,
  reviewer_suggestion, validating}` 时轮询 workspace，建议间隔 3 秒。
- 单独的 `prepared` 表示等待用户开始，不得无限轮询；页面直接显示“开始整理”动作。
- 状态进入 `review_pending/partially_failed/source_stale/published` 后停止轮询。
- “查看进度”只展开当前页内的目标和进度详情，不打开阻塞模态窗口。

状态转移：

- `review_pending`：出现“整理与审核”页签和“审核整理结果”动作。
- `partially_failed`：显示“只重试失败范围”。
- `source_stale`：显示现有放弃失效草稿动作。
- `published`：出现“整理结果”页签。

### 5.5 文档知识列表

现有入口保持：

- 资料库右上角独立按钮“文档知识”。
- 路由 `/document-distillation`。

筛选改为带数量：

- 全部。
- 整理中。
- 待审核。
- 有反馈。
- 需处理。

筛选必须使用结构化状态，不依赖中文 `current_task`：

- 整理中筛选可以包含 `prepared/running`；只有 `derivation_run.stage`
  属于现有 `ACTIVE_STAGES` 才触发自动轮询。
- 展示状态以 `derivation_run.stage` 为准，覆盖滞后的 `derivation_status`：
  stage 属于 `ACTIVE_STAGES`（含入队后的 `queued`）时显示“整理中”和真实进度；
  只有 `derivation_status=prepared` 且 stage 不在 `ACTIVE_STAGES` 才显示“等待开始”。
- 待审核：`derivation_status=review_pending` 或 `pending_review_count>0`。
- 有反馈：`open_feedback_count>0`。
- 需处理：
  `derivation_status in {partially_failed, source_stale}`，
  或 source/active run 为失败且需要处理。

列表列保持一套，不为“整理中”创建第二张表：

- 文档。
- 原文状态。
- 整理目标。
- 定向整理/进度。
- 当前整理结果。
- 现在要做。
- 更新时间。

列表规则：

- 目标读取 `derivation_run.objective_text`。
- 进度读取 `completed_units/total_units`；
  total 不可用时回退 `progress_percent`。
- 原文仍可问答时明确显示“可问答”。
- 当前筛选结果按 `updated_at` 倒序。
- 存在 `derivation_run.stage` 属于现有 `ACTIVE_STAGES` 的任务时，
  列表建议每 5 秒静默刷新；只有
  prepared 或无运行中任务时停止。
- 初次加载和用户点击“刷新”可以显示全表 loading；自动轮询必须调用
  `refresh({ silent: true })` 或等价路径，保留现有行，不闪回全表 loading。
- 完成后自动从“整理中”移到“待审核”。

## 6. 实施任务

### A. 原文切片可选搜索

允许修改：

- `backend/app/api/v1/document_distillation.py`
- `backend/app/services/document_source_retrieval_service.py`
- `backend/tests/unit/test_document_distillation_api.py`
- `backend/tests/unit/test_document_source_retrieval_service.py`
- `frontend/src/lib/api.ts`

要求：

1. API 增加可选 `q`，最大 200 字符，并在查询前 trim。
2. 查询必须参数化；通配符必须安全处理。
3. 先计算未过滤 `source_total`，再以完全相同的 `q` 条件计算
   `matched_total` 和 page；`total=matched_total`。
4. `q` 零命中返回 200 空列表；只有真实 `source_total=0` 才返回现有索引不可用 409。
5. current source identity 和 read-only rollback 合同不变。
6. 前端搜索只在 Enter 或明确搜索动作时请求，避免每个按键触发后端。

### B. 新建原文优先视图组件

建议新增：

- `frontend/src/components/document-distillation/DocumentSourceWorkspace.tsx`

允许复用：

- `PdfPageViewer`
- `fetchLibraryFileBlob`
- `getLibraryFile`
- `LibraryFilePreviewDialog`
- `getCurrentDocumentSourceChunks`

要求：

1. 只读取 `detail.current_source/source_run` 给出的 file identity。
2. PDF blob 只在 source file id 改变时加载，并正确 revoke object URL。
3. 切片搜索、分页、错误重试彼此独立。
4. “定位原文”更新 PDF 页码并强制重挂载 iframe；无 PDF 时打开现有预览对话框。
5. 连续定位两个不同页码必须真实改变 iframe；总页数未知时不显示 `/N`。
6. 顶部源数量使用 `source_total`，搜索结果与分页使用 `matched_total/total`。
7. 原文索引失败时显示现有“重新建立索引”；重建 API 成功后切片区必须立即
   重新读取当前查询，不要求用户再点一次“重试”。
8. 搜索零命中只显示空结果，不显示重建索引动作。

### C. 定向整理改为右侧抽屉并闭合入队错误

修改：

- `frontend/src/components/document-distillation/TargetedDerivationDialog.tsx`

允许保留组件名，避免无必要的全局重命名。

要求：

1. 使用现有 Sheet 组件从右侧打开。
2. 建议范围优先，完整目录按需展开。
3. 继续使用现有 preview/create/start API。
4. 保存 create 成功返回的 run id。
5. start 失败时调用非导航型 `onCreatedButNotStarted`，由父页刷新 workspace，
   随后关闭并卸载抽屉；不得再次 create。
6. 父页对 prepared/failed run 的恢复继续调用现有 start/retry。
7. 入队成功后关闭，调用非导航型 `onStarted`。
8. 不新增模型选择器、模板库或提示词编辑器。
9. start 成功后 workspace 可能短暂呈现
   `targeted_status=prepared + stage=queued`；此时按运行中展示和轮询，
   不得同时显示“开始整理”。

### D. 单文档详情动态导航和非阻塞进度

修改：

- `frontend/src/app/(admin)/document-distillation/documents/[documentId]/page.tsx`
- `frontend/src/lib/document-distillation-workbench.ts`

允许新增小型纯展示组件：

- `DocumentTargetedProgressBanner.tsx`

要求：

1. 用 `DocumentSourceWorkspace` 替换当前空的 `DocumentDistillationOverview` 主入口。
2. 用生产页面真实调用的纯函数生成可见页签、URL fallback 和运行状态判断；
   测试不得只断言未被生产代码使用的 helper。
3. coverage/version 组件和深链接兼容保留，但从普通导航移除。
4. 原 `DocumentDistillationOverview` 通过隐藏 `tab=legacy` 保留；
   仅 actionable legacy_full run 显示次要入口。
5. targeted start 与 `resumeDraft()` 成功都保持原文页，不跳到 review。
6. prepared 状态显示开始动作但不无限轮询；只在 `derivation_run.stage`
   属于现有 `ACTIVE_STAGES` 时轮询，结束即停止。
7. “开始整理”只在 `targeted_status=prepared` 且 stage 不属于
   `ACTIVE_STAGES` 时显示；queued/prepared 的成功入队过渡态只显示后台进度。
8. 完成后出现审核入口。
9. 资料库/文档知识来源参数在所有内部导航中继续保留。
10. “重新解析新版本”保留，但作为次要动作，不与问答/按目标整理争夺主层级。

### E. 多文档进度列表

修改：

- `frontend/src/app/(admin)/document-distillation/page.tsx`
- `frontend/src/components/document-distillation/DocumentDistillationWorkspaceList.tsx`

要求：

1. 筛选使用结构化状态。
2. 显示筛选数量。
3. 增加整理目标列。
4. 显示已完成/总单元或百分比。
5. `derivation_status=prepared` 且 `derivation_run.stage` 不在 `ACTIVE_STAGES`
   时显示“等待开始”，即使 `total_units>0`，不得显示“已完成 0/N”冒充执行进度；
   stage 属于 `ACTIVE_STAGES`（含 `prepared+queued` 过渡态）时显示“整理中”和
   真实进度，此时“已完成 0/N”是真实计数，允许显示。
6. 排序按更新时间倒序。
7. 仅有 `derivation_run.stage` 属于现有 `ACTIVE_STAGES` 的任务时轮询。
8. 自动轮询走 silent refresh，保留当前列表行和筛选状态，不显示全表 loading。
9. 不新增路由或任务中心。

### F. 测试

优先扩展现有测试，不创建平行测试框架。

后端：

- current source 搜索不泄漏旧 source run。
- `q` 同时约束 count 与 page。
- `q` 零命中返回 200、`source_total>0`、`matched_total=total=0` 和空 items。
- 当前源真实没有切片时仍返回现有 409 索引不可用语义。
- 空查询保持现有顺序和分页。
- 特殊字符不改变 SQL 结构。
- 搜索读取不 commit、不写数据库。
- API 权限、长度边界和稳定错误码保持。

前端 DOM：

- 原文页显示真实切片，不显示旧覆盖主流程文案。
- 无 draft/current version 时只显示原文和问题反馈。
- 有 review/current version 时动态出现对应页签。
- 抽屉显示自然语言目标和建议范围。
- create 成功、start 成功后抽屉关闭，原文页仍存在。
- start 成功后的真实 `prepared + queued` 过渡态显示后台进度且不显示“开始整理”。
- create 成功、start 失败后父页立即出现 prepared/failed run 的恢复动作；
  再次恢复不调用 create，也不依赖整页重载。
- `resumeDraft()` 成功后仍停留在原文页。
- 运行中显示非阻塞进度且原文/问答仍可用。
- prepared 只显示“等待开始”，不会持续轮询。
- prepared 且 `total_units>0` 的列表行仍显示“等待开始”，且不轮询。
- `prepared + queued` 且 `total_units>0` 的列表行显示“整理中”“已完成 0/8”，
  并注册 5 秒静默轮询。
- 文档知识列表显示整理目标、进度和筛选数量。
- “整理中”筛选使用状态，不依赖中文任务文案。
- 自动轮询期间旧列表行保持在 DOM，不出现全表 loading 占位。
- 连续定位 PDF 第 3 页和第 12 页会重挂载/更新 iframe；
  总页数未知时不显示伪造总页数。
- `tab=legacy` 仍能渲染旧 full-run 操作；普通导航不显示该页签。
- entry/library_file_id 在页签、PDF 定位和整理状态变化后不丢失。

## 7. 文件边界

### 7.1 允许修改

仅限：

- 第 6 节明确列出的生产文件。
- 最多两个新生产组件：
  `DocumentSourceWorkspace.tsx`、`DocumentTargetedProgressBanner.tsx`。
- `frontend/src/lib/document-distillation-workbench.ts` 中供生产页面真实使用的纯函数。
- `backend/app/services/document_distillation_pipeline.py`，仅允许把 Redis
  连接成功移到 queued state 写入之前。
- `backend/tests/unit/test_document_distillation_pipeline.py`，仅允许增加上述
  enqueue 失败状态顺序的回归测试。
- 现有 DOM 测试：
  `DocumentDistillationProductUx.dom.test.tsx`、
  `DocumentDistillationPhaseC.dom.test.tsx`、
  `DocumentDistillationCoverageFlow.dom.test.tsx`、
  `LibraryFilePreviewDialog.initialPage.dom.test.tsx`。
- 最多新增一个 `DocumentSourceWorkspace.dom.test.tsx`；应纳入现有
  `test:document-distillation-phase-c` 命令。
- 若为了把上述测试纳入既有命令而确有必要，可以只修改
  `frontend/package.json` 的该测试脚本，不得增加依赖。

### 7.2 明确禁止

- 数据库 schema 和迁移。
- Redis/ARQ 队列实现；仅排除第 4.3 节已经明确允许的 enqueue 状态写入顺序修订。
- Qdrant 或 embedding。
- LLM registry、model router、模型策略和 forbidden model。
- source current resolver 和 session linearization。
- targeted publish gate、CAS 和人工审核语义。
- 资料库文件绑定、权限和返回路径合同。
- Chat UI。
- Sidebar 信息架构。
- 通用通知中心。
- 旧 coverage 后端删除或迁移。

## 8. 实施顺序

1. 后端给 source-chunks 增加只读搜索并完成单元测试。
2. 新建 `DocumentSourceWorkspace`，接入 PDF 和切片。
3. 改造 targeted 抽屉与成功/失败入队语义。
4. 改造单文档动态页签和运行中状态。
5. 改造文档知识列表目标、进度、筛选和轮询。
6. 完成前端 DOM、TypeScript 和生产构建。
7. 在本地真实页面做只读验收，不授权、不启动真实模型整理。

## 9. 验收命令

后端最小回归：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-document-knowledge-source-first-ux
PYTHONPATH=$PWD/backend PYTHONPYCACHEPREFIX=/tmp/pycache \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_document_source_retrieval_service \
  backend.tests.unit.test_document_distillation_document_first_services \
  backend.tests.unit.test_document_targeted_derivation_service \
  backend.tests.unit.test_document_targeted_publish_gate \
  backend.tests.unit.test_document_distillation_pipeline
```

前端：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-document-knowledge-source-first-ux
test -e frontend/node_modules || \
  ln -s /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules frontend/node_modules
cd frontend
npm run test:document-distillation-phase-c
npx tsc --noEmit -p tsconfig.json
npm run build
```

本轮不改变前端依赖，正常情况下复用主工作区已有 `node_modules`。
若主工作区依赖目录不存在，才在 worktree 内执行 `npm ci`。
`node_modules` 已被 Git 忽略；测试后可移除临时软链接，不属于产品改动。

静态：

```bash
git diff --check
```

真实页面：

```text
/library
/document-distillation
/document-distillation/documents/doc_f0fbed99b708f90681006c7df1ae5a2d
```

真实页面验收只允许：

- 查看原文 PDF 和切片。
- 搜索切片。
- 打开“按目标整理”。
- 调用无模型的范围预览。
- 查看列表和导航。

不得：

- 勾选真实模型传输授权。
- 启动真实 targeted run。
- 向真实模型发送文档内容。

后台运行状态用 DOM/API fixture 验证。

## 10. 回滚

- 无数据库变更，无需数据回滚。
- source-chunks 新增 `q` 为可选参数；旧调用不受影响。
- 前端可以按组件级回退到原详情页和原列表。
- 已创建的 targeted run 继续由现有后台和发布链处理。
- 不删除旧 coverage/version 组件，因此回滚不丢诊断入口。

## 11. 完成定义

只有同时满足以下条件才算完成：

1. 三张批准效果图表达的核心行为已经实现。
2. 原文 RAG 与定向整理仍是两条独立路径。
3. targeted start 成功后不阻塞、不跳空页。
4. 多文档后台整理可在现有文档知识列表统一查看。
5. 所有新增可见控件都有真实功能，不存在效果图占位按钮。
6. 指定后端测试、前端 DOM、TypeScript、build 和 `git diff --check` 达到预期。
7. 没有触碰第 7.2 节的禁止范围。

## 12. 首轮计划评审闭环合同

| Finding | 修订后的关闭条件 |
|---|---|
| P0-1 搜索零命中误报索引不可用 | `source_total` 先行；零命中 200，真实空源才 409 |
| P0-2 create 成功、start 失败无法恢复 | 刷新父 workspace、卸载抽屉、复用同一 run，不得二次 create |
| P1-3 旧 full-run UI 被移除 | 隐藏 `tab=legacy` 保留原组件和真实动作 |
| P1-4 列表轮询闪屏 | 自动轮询必须 silent refresh，保留现有行 |
| P1-5 总数语义冲突 | `source_total` 与 `matched_total` 分离，`total` 兼容后者 |
| P1-6 页面状态测试所有权不足 | 生产页面调用纯函数，现有 DOM 测试覆盖完整状态矩阵 |
| P1-7 PDF 连续定位不可靠 | 页码变化强制重挂载；未知总页数不显示 `/N` |
| P2-8 resumeDraft 跳空页 | 恢复成功保持原文页 |
| P2-9 prepared 无限轮询 | prepared 显示动作；只有 stage 属于既有 ACTIVE_STAGES 才轮询 |
| P2-10 效果图越界细节 | 明确图片非规范项，不做标题、缩放、第二张表和 Sidebar |
| P2-11 worktree 验收命令不可执行 | 使用主工作区 venv，显式复用 node_modules |

## 13. 实施后独立复核修订

| Finding | 最小修订 |
|---|---|
| P1 queued 与 prepared/partially_failed 同时显示开始（重试）与运行 | prepared 的“开始整理”与 partially_failed 的“只重试失败范围”均排除 ACTIVE_STAGES；两个真实过渡态（prepared+queued、partially_failed+queued）各有生产页面 DOM 测试 |
| P1 Redis 连接失败留下 queued 假运行 | 连接成功后才写 queued；失败保留 prepared 同一 run |
| P2 prepared 列表显示 0/N | prepared 文案优先于进度格式化 |
| P2 索引重建后切片仍停在错误态 | 重建成功后立即重读当前查询 |
| P1 多文档列表把 `prepared+queued` 显示成“待开始” | 列表展示状态与详情页同源：stage 属于 ACTIVE_STAGES 时显示“整理中”和真实进度（含 0/N），只有 prepared 且非 active 才显示“等待开始”；筛选与轮询语义不变，`prepared+queued` 生产页面 DOM 测试钉死 |
