# 文档预览与证据定位统一实施规格

> 实施状态：**本文件是当前唯一有效的实现规格。**
> 如与以下旧文档冲突，以本文件为准：
> - `tasks/kb-document-preview-plan.md`
> - `tasks/document-preview-and-locate.md`

## 1. 目标

本期把“文档预览”收敛为两类明确能力，并提供一套可直接开发的统一实施方案：

1. `解析结果预览`
   - 面向 admin
   - 在 KB 管理页查看 OCR / chunk / Markdown / HTML 解析结果
   - 用于检查导入质量、OCR 质量、分块质量、索引状态

2. `原文定位预览`
   - 面向 reviewer
   - 在 review detail 页点击 evidence，打开原始文档并跳转到对应页码
   - 首期支持 KB 文档与 case 文档的 PDF 预览和页码定位

本文件的目标不是重新设计已完成功能，而是：

- 保留并冻结已落地的 KB 解析结果预览
- 补齐 reviewer 侧“从证据跳回原文”的缺口
- 统一文档标识、接口命名、权限、缓存和前端组件分层

---

## 2. 当前仓库基线

以下能力**已经存在**，实现时应直接复用，不要重做：

### 2.1 已存在的 KB 解析结果预览

- 后端：
  - `GET /api/v1/kb/documents/{doc_id}/chunks`
  - `GET /api/v1/kb/documents/{doc_id}/download`
  - 文件位置：`backend/app/api/v1/kb.py`
- 前端：
  - `frontend/src/components/kb/KbPreviewDrawer.tsx`
  - `frontend/src/app/(admin)/kb/page.tsx`
  - `frontend/src/lib/api.ts` 已有 `getKbDocumentChunks()` / `downloadKbDocument()`

### 2.2 已存在的 review evidence 展示

- review detail 页当前已展示：
  - `doc_title`
  - `page_no`
  - `paragraph_id`
  - `quote_text`
  - `source_scope`
- 文件位置：
  - `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
  - `frontend/src/lib/api.ts`

### 2.3 当前缺口

- evidence 里**没有持久化的稳定原文标识**
  - 对 KB 而言，retrieval hit 中已存在 `doc_id`
  - 但尚未落到 `evidence_links`
- reviewer 侧没有 PDF 预览组件
- case evidence 当前没有稳定的文件级 provenance
- 没有 review-scope 的安全原文元数据/下载端点

---

## 3. 术语冻结

后续实现、代码注释、PR 描述统一使用以下术语：

### 3.1 `解析结果预览`

- 英文建议：`parsed-content preview`
- 对象：KB chunks / OCR 产物 / Markdown / HTML / 文本
- 入口：admin KB 页面
- 目的：排查解析质量

### 3.2 `原文定位预览`

- 英文建议：`source-document preview`
- 对象：原始文件，首期聚焦 PDF
- 入口：review detail evidence
- 目的：定位 evidence 对应原文页码

### 3.3 `source_scope`

- 现有证据业务语义字段
- 值：`kb | case`
- 用途：review detail 分组、标签、文案展示
- 在本期的新 evidence 写入中，`source_scope` 与 `source_kind` 预期保持同值同步
- 但两者**不是同一语义字段**
  - `source_scope` 回答“这条证据在业务上属于哪个来源域”
  - `source_kind/source_id` 回答“预览时到底打开哪个稳定对象”
- 前端**禁止**根据 `source_scope` 自行推导 `source_kind`
- 未来若出现“业务上归类为 KB，但原文定位到 case file / 生成附件”的衍生证据，两者可能分歧；本期不实现该场景，但保留语义分层

### 3.4 `source_kind`

- 新增稳定定位字段
- 值：`kb | case`
- 与 `source_id` 一起组成 reviewer 原文定位主键

### 3.5 `source_id`

- 新增稳定定位字段
- 当 `source_kind = kb` 时：值为 `kb_documents.doc_id`
- 当 `source_kind = case` 时：值为 `files.file_id`
- `doc_version` 仅用于展示，不参与 reviewer 侧 ACL 或预览定位
- 对 KB 而言，当前仓库中每条 `kb_documents` 记录都有独立 `doc_id`
  - 即使 `doc_title` 相同、`version_label` 不同，预览仍以 `doc_id` 唯一定位

### 3.6 `page_no`

- reviewer 侧 evidence 的 `page_no` 统一使用**1-indexed**
- `react-pdf` 的 `pageNumber` 也是 1-indexed，直接对齐
- 没有稳定页码时，`page_no = null`
- 不允许把“无页码”编码成 `0`

---

## 4. 范围与非范围

### 4.1 本期范围

- 保持并冻结现有 KB 解析结果预览
- reviewer 侧新增 evidence 点击打开原文
- 首期支持 PDF 预览与页码跳转
- 支持 KB evidence 与 case evidence
- 为 evidence 增加稳定原文标识字段
- 为 case evidence 补齐文件级 provenance
- 增加 review-scope 的安全原文元数据接口与下载接口

### 4.2 明确不做

- 不重写 KB chunks 预览架构
- 不把 admin 的 chunks 预览和 reviewer 的 PDF 预览混成一个组件
- 不做段落级精确高亮
- 不做字符偏移定位
- 不做非 PDF 的 inline rich preview
- 不做“凭 doc_title 模糊匹配原文”的弱定位
- 不做全站通用文件浏览器

---

## 5. 冻结决策

### D1: 两类预览能力分开实现，不合并 UI

- admin 侧保留 `KbPreviewDrawer`
- reviewer 侧新增 `DocumentSourcePreviewDialog`
- 两者共享的是“文档标识与下载能力”，不是同一个渲染器

### D2: 现有 KB 解析结果预览视为已交付基线

- `backend/app/api/v1/kb.py` 中的：
  - `/kb/documents/{doc_id}/chunks`
  - `/kb/documents/{doc_id}/download`
  继续保留
- `frontend/src/components/kb/KbPreviewDrawer.tsx` 继续保留
- 除非为统一类型或命名修小补丁，**不要重构这条线**

### D3: reviewer 原文定位首期只做 PDF + 页码跳转

- reviewer 侧 PDF 预览使用 `react-pdf`
- PDF 通过 review-scope 下载 URL + `userHeaders()` 直接加载
- **不要**先 `fetch -> blob` 再交给 viewer
- 打开即跳到 `page_no`
- 若 `page_no` 缺失但 `source_kind/source_id` 存在：
  - 仍允许打开原文
  - 从第 1 页开始
- 弹窗首期只渲染当前页
  - 页码变化时重新渲染单页
  - 不挂整本页面列表，避免 100+ 页 PDF 卡顿
- `paragraph_id` 本期只显示，不做高亮定位

### D4: 非 PDF 文件不做 inline 渲染，直接降级为下载

- reviewer 侧先调用轻量 `meta` 接口判断 `preview_supported`
- 若不是 PDF：
  - 弹窗内显示“该文件类型暂不支持在线预览”
  - 提供“下载原文件”按钮
- 不允许为了判断类型先把整份大文件下载到前端

### D5: reviewer 原文访问必须走 review-scope 接口

不能直接给 reviewer 复用 admin 的 KB 下载接口。原因：

- admin 接口权限是 `require_role("admin")`
- reviewer 访问必须绑定到具体 `run_id`
- case 文件访问必须校验 review ACL
- KB 文件访问也必须限制为“当前 run 实际引用过的文档”

### D6: evidence 字段扩展必须拆成 `2a / 2b / 3`

- `2a`：只做 schema / migration / response schema 扩展
  - 新列允许为空
  - 不改写入链路
- `2b`：只补 KB 侧写入
  - `source_kind = "kb"`
  - `source_id = kb_documents.doc_id`
- `3`：补 case provenance，并完成 case 侧写入
  - `source_kind = "case"`
  - `source_id = files.file_id`
- 在 `2b/3` 完成前：
  - `source_kind/source_id` 为空是合法状态
  - 不得阻塞 review 执行
  - 不得让前端报错

### D7: evidence 继续保留 `source_scope`，同时新增稳定定位字段

在 evidence 持久化与返回结构中新增：

- `source_kind: "kb" | "case" | null`
- `source_id: string | null`

本期写入规则：

- KB evidence：
  - `source_scope = "kb"`
  - `source_kind = "kb"`
  - `source_id = kb_documents.doc_id`
- case evidence：
  - `source_scope = "case"`
  - `source_kind = "case"`
  - `source_id = files.file_id`

### D8: case evidence 必须补文件级 provenance，且页码必须是文件内页码

这是本期 reviewer 定位 case 原文的关键前提。

当前 case pipeline 的问题：

- `parse_pdf` 只有 `file_name`
- `chunk_and_index` 没有稳定 `file_id`
- `parse_pdf` 目前把多文件页码拼成全局连续页码
  - 这对 reviewer 打开单个 PDF 是错误的

本期必须改成：

- `state["files"]` 保留稳定 `file_id` 与文件顺序
- `state["parsed_pages"]` 中：
  - `page_no` = 文件内页码
  - 可选增加 `global_page_no` 供内部串联文本使用
  - 必带 `file_id`
- `state["chunks"]` 中：
  - `page_no` = 文件内页码
  - 可选保留 `global_page_no`
  - 必带 `file_id`
- 最终 evidence 持久化的 `page_no` 必须是**文件内页码**
- 若某些内部消费方仍需要跨文件连续页序，单独使用 `global_page_no`
  - 不允许再复用 evidence 的 `page_no`
- `manual_notes` 这类非物理页内容：
  - `file_id = null`
  - `page_no = null`
  - 不提供“打开原文”

### D9: 旧 evidence 记录不做强制回填

- 历史 `evidence_links` 行允许 `source_kind/source_id` 为空
- 前端对空值兼容
- 若缺少稳定标识，则 review detail 不显示“打开原文”操作
- reviewer 接口**不做** `doc_title` 回退匹配
- 允许后续做 KB 的尽力回填
  - 仅当 `retrieval_trace` / 现有追踪信息能无歧义反查 `doc_id`
  - 这不是本期主验收前置

---

## 6. 统一对象模型

### 6.1 EvidenceItem 新结构

在现有字段基础上新增：

```json
{
  "evidence_id": "ev_xxx",
  "doc_title": "中国卒中指南",
  "doc_version": "2024",
  "page_no": 12,
  "paragraph_id": "p12_3",
  "quote_text": "……",
  "source_scope": "kb",
  "source_kind": "kb",
  "source_id": "doc_xxx",
  "retrieval_score": 0.82
}
```

说明：

- `source_scope`：保留现有业务/展示语义
- `source_kind + source_id`：新增稳定定位语义
- reviewer 打开原文时依赖：
  - `source_kind`
  - `source_id`
  - `page_no`（可选）
- 若 `page_no` 缺失但其余两者存在：
  - 仍允许打开原文
  - 默认从第 1 页开始

### 6.2 review-scoped 原文引用对象

前端不单独建复杂对象，直接由 evidence 组装：

```ts
type ReviewDocumentRef = {
  runId: string;
  sourceKind: "kb" | "case";
  sourceId: string;
  docTitle: string;
  initialPage?: number | null;
  paragraphId?: string | null;
};
```

### 6.3 reviewer 原文元数据对象

前后端统一返回：

```ts
type ReviewDocumentSourceMeta = {
  source_kind: "kb" | "case";
  source_id: string;
  original_name: string;
  content_type: string;
  preview_supported: "pdf" | "download";
  etag: string;
  content_length?: number | null;
};
```

---

## 7. 后端实施规格

### 7.1 保留不动的接口

以下接口继续保留原语义：

- `GET /api/v1/kb/documents/{doc_id}/chunks`
- `GET /api/v1/kb/documents/{doc_id}/download`

允许的改动仅限：

- 返回字段命名小修
- 类型补全
- 测试补齐
- 文案对齐

不允许把它们改造成 reviewer 通用接口。

### 7.2 新增 reviewer 原文元数据接口

新增接口：

`GET /api/v1/reviews/{run_id}/document-sources/{source_kind}/{source_id}/meta`

#### 参数

- `run_id`
- `source_kind`
  - 只允许 `kb | case`
- `source_id`
  - `kb` 时表示 `kb_documents.doc_id`
  - `case` 时表示 `files.file_id`

#### 权限

- 使用 review detail 相同 ACL
- 必须先校验当前用户对 `run_id` 有查看权限

#### 成功响应

- `200`
- JSON body：
  - `source_kind`
  - `source_id`
  - `original_name`
  - `content_type`
  - `preview_supported`
    - `pdf`
    - `download`
  - `etag`
  - `content_length`

#### 错误响应

- `403`：无权访问该 review
- `404`：run 不存在 / source 不存在 / source 不属于该 run / 磁盘文件缺失
- `422`：`source_kind` 非法

#### 设计要求

- 该接口必须是轻量 metadata 查询
- 不返回文件 body
- 前端先调它决定走 PDF 预览还是下载降级

### 7.3 新增 reviewer 原文下载接口

新增接口：

`GET /api/v1/reviews/{run_id}/document-sources/{source_kind}/{source_id}/download`

#### 参数

- 与 `meta` 接口一致

#### 成功响应

- `200`
- Body：原始文件二进制
- Header：
  - `Content-Type`
  - `Content-Disposition`
  - `Cache-Control: private, max-age=300`
  - `ETag`
  - `X-Preview-Supported: pdf | download`
  - 中文文件名继续使用 RFC 5987 `filename*`

#### Range / 大文件要求

- 保持 `FileResponse` 的字节范围能力
- 前端通过 URL 直连时可利用 Range 请求
- 不要在后端再套一层把文件整读进内存

#### 错误响应

- `403`：无权访问该 review
- `404`：run 不存在 / source 不存在 / source 不属于该 run / 磁盘文件缺失
- `422`：`source_kind` 非法

### 7.4 `document_source_service` 必须负责 ACL、定位和索引路径

新增：

- `backend/app/services/document_source_service.py`

建议主方法签名：

```python
def resolve_review_document_source(
    conn,
    *,
    run_id: str,
    source_kind: str,
    source_id: str,
    user_id: str,
    is_admin: bool,
) -> dict:
    ...
```

返回最少包含：

```python
{
    "run_id": run_id,
    "source_kind": source_kind,
    "source_id": source_id,
    "stored_path": "...",
    "original_name": "...",
    "content_type": "application/pdf",
    "preview_supported": "pdf",
    "etag": "kb:doc_xxx",
    "content_length": 12345,
}
```

#### KB 校验查询路径

KB reviewer 访问必须先证明：该 `doc_id` 的确出现在当前 `run_id` 的 evidence 中。

建议查询：

```sql
SELECT 1
FROM evidence_links ev
JOIN findings f ON f.finding_id = ev.finding_id
WHERE f.run_id = %s
  AND ev.source_kind = 'kb'
  AND ev.source_id = %s
LIMIT 1
```

通过后再解析物理文件：

```sql
SELECT f.file_id, f.stored_path, f.original_name
FROM kb_documents d
JOIN files f ON f.file_id = d.source_file_id
WHERE d.doc_id = %s
LIMIT 1
```

#### case 校验查询路径

case reviewer 访问必须先证明：该 `file_id` 属于当前 `run_id` 对应的 `case_id`。

建议查询：

```sql
SELECT f.file_id, f.stored_path, f.original_name
FROM review_runs rr
JOIN review_case_files rcf ON rcf.case_id = rr.case_id
JOIN files f ON f.file_id = rcf.file_id
WHERE rr.run_id = %s
  AND f.file_id = %s
LIMIT 1
```

#### 迁移期兼容规则

- 老 evidence 若 `source_id IS NULL`：
  - 前端不显示打开入口
  - 后端不做 `doc_title` fallback
- 若用户手写 URL 命中未被该 run 稳定引用的 `source_id`：
  - 返回 `404`

#### 索引要求

当前仓库已存在：

- `findings(run_id)`，索引名 `idx_findings_run_id`

本期新增：

- `CREATE INDEX IF NOT EXISTS idx_evidence_links_source_ref ON evidence_links(source_kind, source_id) WHERE source_id IS NOT NULL`
- `CREATE INDEX IF NOT EXISTS idx_review_case_files_case_file ON review_case_files(case_id, file_id)`

### 7.5 evidence schema migration 与空值策略

在 `evidence_links` 增加列：

- `source_kind TEXT`
- `source_id TEXT`

要求：

- migration 使用 `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`
- migration 同步创建新增索引
- 本期**不要**把这两个字段改成 `NOT NULL`
- `2a` 阶段只改结构，不改写入链路
- 不做强制历史数据回填脚本

同步更新：

- `backend/app/core/database_pg.py`
- `backend/app/schemas/reviews.py`
- review detail 的 response 构造逻辑
- `backend/app/services/review_service.py`

### 7.6 Step 2b: KB evidence 的 source 标识传递

在 retrieve / bind / persist 流程中把 `doc_id` 带到最终 evidence：

- 来源：KB retrieval hit 已有 `doc_id`
- 新 run 写入时持久化：
  - `source_kind = "kb"`
  - `source_id = doc_id`
- review detail 返回结构要把这两个字段带出

这一阶段的独立验收标准：

- KB 新 run 的 evidence 都能稳定落 `source_kind = kb`
- `source_id = kb_documents.doc_id`
- case 侧仍允许为空，不视为失败

### 7.7 Step 3: case provenance 补齐与 case evidence 写入

这是本轮工作量最大的步骤，建议独立 PR。

#### 必做链路

1. `review_service` 装载 `state["files"]` 时保留：
   - `file_id`
   - `original_name`
   - `stored_path`
   - `file_order`
2. `parse_pdf` 生成的 `state["parsed_pages"]` 保留：
   - `file_id`
   - `file_name`
   - `file_order`
   - `page_no`（文件内页码）
   - `global_page_no`（仅当内部确有需要时）
   - `text`
   - `source`
3. `chunk_and_index` / `chunker` 产出的 `state["chunks"]` 保留：
   - `chunk_id`
   - `file_id`
   - `file_name`
   - `file_order`
   - `page_no`（文件内页码）
   - `global_page_no`（可选）
   - `paragraph_id`
   - `text`
   - `doc_title`
   - `doc_version`
   - `source_scope`
4. case retrieval hit 保留：
   - `file_id`
   - `page_no`（文件内页码）
5. 最终 evidence 持久化：
   - `source_kind = "case"`
   - `source_id = file_id`

#### 设计要求

- 不允许再用 `doc_title` 反推 case 文件
- 多文件 case 必须能准确定位到对应原文
- 多文件 case 的 reviewer 跳页必须跳到**文件内页码**，不能跳全局偏移页
- `manual_notes` / 非物理页证据不得伪造 `page_no = 0`

### 7.8 审计与加固项

以下属于推荐一并完成的工程加固，默认纳入本轮实现；若时间不足，可放同系列 follow-up PR，但不应改变主接口契约：

- reviewer 成功访问 `meta` 或 `download` 时写一条最小审计记录
  - 推荐字段：
    - `access_id`
    - `run_id`
    - `user_id`
    - `source_kind`
    - `source_id`
    - `requested_page_no`
    - `access_type`（`meta | download`）
    - `created_at`
- 若仓库内无合适现成表，可新增 `review_document_access_log`

---

## 8. 前端实施规格

### 8.1 保留不动的组件

以下组件继续作为 admin 解析结果预览方案：

- `frontend/src/components/kb/KbPreviewDrawer.tsx`

允许的改动仅限：

- 类型对齐
- 文案小修
- bug fix

不允许把它改造成 reviewer PDF 预览组件。

### 8.2 reviewer PDF 预览基础设施

新增依赖：

- `react-pdf`

worker 决策：

- 使用本地 worker，不走 CDN
- 目标静态路径固定为：
  - `frontend/public/pdfjs/pdf.worker.min.mjs`
- 若仓库当前没有复制流程：
  - 新增一个轻量 copy script
  - 在 `npm install` / `npm run build` / `npm run dev` 前保证 worker 存在

渲染方式：

- `react-pdf` 使用：
  - `file={{ url, httpHeaders: userHeaders() }}`
- 不要走 `fetch -> blob`
- 这样可以直接利用后端的 Range 能力

### 8.3 新增 reviewer 原文预览弹窗

新增：

- `frontend/src/components/review-detail/DocumentSourcePreviewDialog.tsx`

组件职责：

- 接收 `runId/sourceKind/sourceId/initialPage/docTitle`
- 打开时先请求 `meta`
- 若 `preview_supported = "pdf"`：
  - 用 `react-pdf` 渲染
  - 默认跳转到 `initialPage ?? 1`
  - 文档加载后把页码 clamp 到 `1..numPages`
- 若 `preview_supported = "download"`：
  - 展示“该文件类型暂不支持在线预览”
  - 提供“下载原文件”按钮
- 若服务端返回 `404`：
  - 显示“原文已不可用”
  - 提供关闭按钮

基本交互：

- 打开弹窗
- loading 态
- 错误态
- 页码显示
- 上一页 / 下一页
- 跳到证据页
- 下载原文件

首期不做：

- 段落高亮
- 文本命中框
- 多证据联动高亮
- 全文缩略图侧栏

### 8.4 review detail 页接入规则

文件：

- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`

接入方式：

- 在 evidence 表中新增“打开原文”动作
- 推荐把 `doc_title` 渲染成按钮或加独立图标列

显示规则：

- 当 `source_kind` 和 `source_id` 都存在，且 `page_no` 存在时：
  - 显示“打开原文（跳到第 X 页）”
- 当 `source_kind` 和 `source_id` 都存在，但 `page_no` 缺失时：
  - 显示“打开原文（从第 1 页开始）”
- 当缺少稳定标识时：
  - 保持当前纯文本显示
  - 不报错

### 8.5 前端 API 客户端新增

在 `frontend/src/lib/api.ts`：

1. 扩展 `EvidenceItem`

```ts
source_kind?: "kb" | "case" | null;
source_id?: string | null;
```

2. 新增 metadata 类型

```ts
export type ReviewDocumentSourceMeta = {
  source_kind: "kb" | "case";
  source_id: string;
  original_name: string;
  content_type: string;
  preview_supported: "pdf" | "download";
  etag: string;
  content_length?: number | null;
};
```

3. 新增 metadata 请求函数

```ts
export async function getReviewDocumentSourceMeta(
  runId: string,
  sourceKind: "kb" | "case",
  sourceId: string,
): Promise<ReviewDocumentSourceMeta>
```

4. 新增下载 URL 构造函数

```ts
export function buildReviewDocumentSourceDownloadUrl(
  runId: string,
  sourceKind: "kb" | "case",
  sourceId: string,
): string
```

说明：

- PDF 预览组件直接消费下载 URL
- 鉴权 header 直接复用现有 `userHeaders()`
- 不新增 `fetchReviewDocumentSource(): Promise<Response>` 这种 blob 导向接口

---

## 9. Claude 实施顺序

必须按以下顺序开发，避免返工：

### Step 1: 冻结并回归现有 KB 解析结果预览

目标：

- 确认现有 `/kb/documents/{doc_id}/chunks`
- 确认现有 `/kb/documents/{doc_id}/download`
- 确认 `KbPreviewDrawer` 行为与现有实现一致

原则：

- 只修不重写

### Step 2a: 扩展 evidence 持久化结构，但不改数据流

改动：

- `evidence_links` 增加 `source_kind/source_id`
- 增加索引：
  - `idx_evidence_links_source_ref`
  - `idx_review_case_files_case_file`
- `backend/app/schemas/reviews.py`
- review detail 返回结构

验收：

- 老 run 不报错
- 新老 run 都允许 `source_kind/source_id = null`
- 这一步不要求 KB / case 已写入新字段

### Step 2b: 补齐 KB 侧 write path

改动：

- KB retrieval hit -> evidence item -> `workflow._persist_findings`
- review detail response 透出 `source_kind/source_id`

验收：

- KB 新 run 的 evidence 稳定写出：
  - `source_kind = kb`
  - `source_id = doc_id`
- case 侧仍可为空

### Step 3: 补齐 case 文件级 provenance 与 case write path

改动：

- `review_service` 的 `state["files"]`
- `parse_pdf`
- `chunker`
- `chunk_and_index`
- case retrieval hit
- final evidence 持久化

验收：

- 多文件 case 的 evidence 能明确指向某个 `file_id`
- `page_no` 为对应文件的文件内页码，不是全局偏移页
- `manual_notes` 不产生伪页码

说明：

- 这是本轮最重步骤，建议独立 PR

### Step 4: 新增 review-scope 元数据服务与下载服务

改动：

- 新建 `document_source_service.py`
- 在 `backend/app/api/v1/reviews.py` 挂：
  - `meta`
  - `download`

验收：

- KB evidence 可拿到元数据并下载原文件
- case evidence 可拿到元数据并下载原文件
- 非当前 run 的 source 不能越权访问
- 缺盘文件返回 `404`
- 返回 `Cache-Control` 与 `ETag`

### Step 5: reviewer PDF 预览基础设施

改动：

- 引入 `react-pdf`
- 完成本地 worker 部署
- `frontend/src/lib/api.ts` 增加 `meta` / `download URL` API

验收：

- worker 不依赖外网 CDN
- PDF 走 URL + header 直连，不走 blob

### Step 6: 新增 reviewer 预览弹窗

改动：

- 新增 `DocumentSourcePreviewDialog.tsx`
- 实现 loading / error / unsupported / PDF 四态
- 实现页码跳转

验收：

- PDF 能打开到 evidence 所在页
- 无 `page_no` 时能从第 1 页打开
- 非 PDF 能优雅降级
- `404` 时显示“原文已不可用”

### Step 7: review detail 页接入

改动：

- evidence 表增加操作入口
- 缺失 `source_kind/source_id` 的历史记录兼容

验收：

- 新 run 可点击打开
- 老 run 仍正常展示
- 不存在误导性的“假可点击”入口

### 并行建议

- Step 3 建议单独 PR
- Step 4/5/6/7 在 Step 3 落地后可以并行推进
- 若要拆更细：
  - 后端接口与 ACL 一条线
  - 前端 PDF 基础设施与弹窗一条线
  - review detail 接入单独收口

---

## 10. 改动文件清单

### 10.1 必改后端

- `backend/app/core/database_pg.py`
- `backend/app/schemas/reviews.py`
- `backend/app/api/v1/reviews.py`
- `backend/app/services/review_service.py`
- `backend/app/graph/state.py`
- `backend/app/graph/workflow.py`
- `backend/app/graph/nodes/retrieve_evidence.py`
- `backend/app/graph/nodes/bind_evidence.py`
- `backend/app/graph/nodes/parse_pdf.py`
- `backend/app/graph/nodes/chunk_and_index.py`
- `backend/app/parsing/chunker.py`

### 10.2 新增后端

- `backend/app/services/document_source_service.py`
- 若实现审计加固：`review_document_access_log` 对应 schema / service

### 10.3 必改前端

- `frontend/src/lib/api.ts`
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`

### 10.4 保持基线的现有前端

- `frontend/src/app/(admin)/kb/page.tsx`
- `frontend/src/components/kb/KbPreviewDrawer.tsx`

### 10.5 新增前端

- `frontend/src/components/review-detail/DocumentSourcePreviewDialog.tsx`
- `frontend/public/pdfjs/pdf.worker.min.mjs`
- 若需要复制脚本：`frontend/scripts/copy-pdf-worker.mjs` 或等价构建脚本

---

## 11. 测试矩阵

### 11.1 后端单测

- [ ] `evidence_links` migration 新字段存在
- [ ] `idx_evidence_links_source_ref` 已创建
- [ ] `idx_review_case_files_case_file` 已创建
- [ ] KB evidence 持久化 `source_kind=kb` `source_id=doc_id`
- [ ] case evidence 持久化 `source_kind=case` `source_id=file_id`
- [ ] case evidence 的 `page_no` 为文件内页码
- [ ] review-scope `meta`：KB 成功
- [ ] review-scope `meta`：case 成功
- [ ] review-scope `download`：KB 成功
- [ ] review-scope `download`：case 成功
- [ ] review-scope 访问：越权 `403`
- [ ] review-scope 访问：source 不属于该 run -> `404`
- [ ] review-scope 访问：非法 `source_kind` -> `422`
- [ ] review-scope 访问：磁盘文件缺失 -> `404`
- [ ] `download` 响应带 `Cache-Control` 与 `ETag`
- [ ] 多文件 case 时 evidence 命中正确 `file_id`
- [ ] 老 evidence 无 `source_id` 时不会触发 `doc_title` fallback

### 11.2 前端单测

- [ ] `DocumentSourcePreviewDialog` loading / error / unsupported / PDF 四态
- [ ] PDF 打开后跳到 `initialPage`
- [ ] 缺少 `page_no` 时仍能从第 1 页打开
- [ ] 缺少 `source_kind/source_id` 时 review detail 不渲染打开动作
- [ ] 非 PDF 时展示下载降级
- [ ] 服务端 `404` 时显示“原文已不可用”

### 11.3 手工验收

#### 场景 A：admin 解析结果预览

- [ ] KB 页面仍可打开 chunks 预览
- [ ] HTML / Markdown / 混合内容渲染不回退
- [ ] 下载原文件正常

#### 场景 B：reviewer KB evidence 定位

- [ ] 点击 KB evidence 可打开 PDF
- [ ] 默认跳到 `page_no`
- [ ] 无 `page_no` 时从第 1 页打开
- [ ] 下载按钮可用

#### 场景 C：reviewer case evidence 定位

- [ ] 多文件 case 下点击 evidence 能打开正确原文
- [ ] 默认跳到正确的**文件内页码**

#### 场景 D：历史数据兼容

- [ ] 老 run evidence 没有稳定标识时，页面不报错
- [ ] 仅不显示“打开原文”

#### 场景 E：大文件与缺文件兜底

- [ ] 100+ 页 PDF 打开时不会尝试一次性渲染全书页
- [ ] 原文已删除 / 磁盘文件缺失时，弹窗显示“原文已不可用”

---

## 12. 验收标准

满足以下条件才算完成：

1. 现有 admin KB 解析结果预览未回退
2. 新 run 生成的 KB evidence 带 `source_kind/source_id`
3. 新 run 生成的 case evidence 带 `source_kind/source_id`
4. case evidence 的 `page_no` 为文件内页码，不是全局偏移页
5. reviewer 可从 evidence 打开 KB 原始 PDF 并跳页
6. reviewer 可从 evidence 打开 case 原始 PDF 并跳到正确文件的正确页
7. 当仅缺少 `page_no` 时，reviewer 仍可从第 1 页打开原文
8. 非 PDF 原文可优雅降级为下载
9. 历史 run 不报错
10. reviewer 无法越权访问非当前 run 的原文
11. 原文缺失时前端展示明确错误，不白屏

---

## 13. 风险与控制

### 风险 1：把已完成的 KB chunks 预览重做一遍

控制：

- 明确把 admin 解析结果预览视为基线
- 实施顺序先做回归确认，再补增量

### 风险 2：Step 2/3 边界不清，导致半成品 schema 长期悬空

控制：

- 强制拆成 `2a / 2b / 3`
- `2a` 不承诺写入
- `2b` 先独立完成 KB
- `3` 再完成 case

### 风险 3：case evidence 没有稳定文件 provenance，导致定位错误

控制：

- 把 case 文件级 provenance 补齐列为 reviewer 方案前置步骤
- 不允许用 `doc_title` 猜文件
- evidence 的 `page_no` 必须改成文件内页码

### 风险 4：reviewer 越权打开任意 KB 或 case 文件

控制：

- reviewer 统一走 `run_id` 作用域接口
- KB 必须校验“该 doc 在该 run evidence 中实际出现过”
- case 必须校验“该 file 属于该 run.case_id”
- 明确加索引，避免 ACL 查询退化

### 风险 5：PDF 大文件加载卡顿或 worker 部署遗漏

控制：

- 本地 worker 固定部署到 `public/pdfjs/`
- `react-pdf` 走 URL + header 直连
- 首期只渲染单页，不挂全量页列表

---

## 14. 给 Claude 的直接执行约束

- **不要重写** `KbPreviewDrawer`
- **不要**在 reviewer 侧复用 admin-only 的 KB 下载接口
- **不要**使用 `fetch -> blob` 作为 PDF 预览主路径
- **不要**在前端用 `source_scope` 推导 `source_kind`
- **不要**对旧 evidence 做 `doc_title` 模糊回填或运行时猜测
- **先做** `2a -> 2b -> 3`，再接 reviewer 原文预览
- **Step 3 建议单独 PR**
- **首期只交付 PDF 跳页，不交付段落高亮**
