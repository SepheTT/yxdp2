# 多租户统一资料库与 Chat / Skill / LinearRAG 融合方案

## 1. 目标摘要

本方案的目标是把当前分裂的 `files`、`kb_documents/kb_chunks`、`chat attachment`、`review case retrieval` 四条文件链路，收敛成一套统一的多租户资料库体系。

本期采用以下明确决策：

- 租户模型只做两层：`system` 和 `user`
- 系统资料仅管理员可发布
- Skill 默认资料绑定首期只支持文件级，不支持文件夹级和规则级
- Chat 采用“自动检索 + 显式引用”的混合模式
- 文件删除采用软删除归档，不做硬删除

核心结果是：

- 所有上传的文件都进入统一资料资产层
- Chat 上传文件也走完整解析、切片、检索链路
- 用户上传过的文件持续保存在个人资料库中
- 系统公共资料与个人资料都能被 Skill 和 Chat 合法消费
- LinearRAG 从“review 特定增强”升级为统一资料检索的二级图召回增强器

## 2. 当前代码现状

### 2.1 当前已有能力

- `backend/app/api/v1/files.py`
  - 当前只负责原始文件保存
  - 文件写到 `uploads_dir`
  - 数据库存到 `files(file_id, original_name, stored_path, file_sha256, file_size_bytes, uploaded_by, created_at)`

- `backend/app/services/kb_service.py`
  - 已经有比较完整的 KB 摄入链路
  - 支持 `parse_document -> chunk -> kb_chunks -> PG FTS + Qdrant`
  - 支持异步索引、重建、重解析

- `backend/app/api/v1/chat.py`
  - Chat 已支持附件上传后的引用
  - 但当前主路径不是检索，而是直接把文件文本截断后拼进 prompt

- `backend/app/graph/nodes/parse_pdf.py`
- `backend/app/graph/nodes/chunk_and_index.py`
- `backend/app/graph/nodes/retrieve_evidence.py`
  - Review 链路已经能做病例解析、切块、case retrieval、KB retrieval 混合检索

- `backend/app/retrieval/linearrag/*`
  - 已有实体抽取、Tri-Graph 构建、实体激活、passage retrieval
  - 但当前仅在 review evidence retrieval 中按 feature flag 使用

### 2.2 当前核心问题

- 现在不是一套统一文件平台，而是“一层原始文件仓库 + 多条并行消费链路”
- `files` 只有 `uploaded_by`，没有：
  - 系统级/用户级作用域
  - 文件夹结构
  - 文件生命周期
  - 统一引用关系视图

- Chat 上传文件没有真正走 KB 链路：
  - PDF 用 `fitz` 抽文本
  - 其他文件直接 `read_text(utf-8)`
  - 然后按字符数截断后注入 prompt
  - 这意味着 Chat 没有复用现有解析器、切块器、向量索引和图检索

- Review 文件会被切块和检索，但它是 run-scoped case 数据
  - 不沉淀为用户长期资料资产
  - 不进入用户资料库管理

- `skill_kb_bindings` 目前只在 review/skill 检索中生效
  - Chat 的 `search_knowledge_base` 仍然默认扫全部已索引 KB 文档
  - 没有体现“Skill 默认资料文件”的产品语义

- 当前 LinearRAG 更像实验增强层
  - 只有实体和 contain/mention edge
  - 没有租户隔离
  - 没有 community summary
  - 没有统一 query router
  - 也没有进入 Chat

## 3. 外部研究结论

### 3.1 Qdrant 多租户

根据 Qdrant 官方文档，当前这类多租户场景更适合：

- 单 collection
- 用 payload 记录租户和组信息
- 查询时用 filter 做隔离
- 对高频过滤字段建立 payload index

这意味着不应该做“每个用户一个 collection”的方案，而应该延续现有统一集合设计，在 payload 中补齐：

- `visibility_scope`
- `owner_user_id`
- `file_id`
- `doc_id`
- `folder_id`

参考：

- https://qdrant.tech/documentation/guides/multitenancy/
- https://qdrant.tech/documentation/concepts/indexing/

### 3.2 GraphRAG / Local Search

Microsoft GraphRAG 的 local search 本质是：

- 从 query 中找实体
- 用实体映射到 text units
- 再把结构化信息和原始 chunk 一起压入上下文

这和你当前 LinearRAG 的思路接近，但你当前实现只做到：

- entity extraction
- mention co-occurrence activation
- chunk retrieval

还没有做到：

- community report
- global summary
- graph-aware context builder

所以本期最合理的做法不是让 LinearRAG 取代 hybrid retrieval，而是把它升级成：

- “实体/关系类问题”的二级召回增强器
- 用于提升命中率和解释性
- 不承担全库总结能力

参考：

- https://microsoft.github.io/graphrag/query/local_search/
- https://microsoft.github.io/graphrag/query/overview/
- https://arxiv.org/abs/2404.16130

## 4. 目标架构

### 4.1 统一资产层

`files` 表成为唯一的资料资产主表。

无论来源是：

- 资料库上传
- Chat 上传
- 系统公共资料上传
- 未来外部导入

最终都先归入 `files`。

### 4.2 统一检索文档层

保留现有 `kb_documents` 和 `kb_chunks` 表，不做大规模重命名，但语义扩展为：

- `kb_documents` = 可检索文档投影
- `kb_chunks` = 统一检索切片

目标是做到：

- `1 file -> 0/1 active kb_document`

不是所有文件都必须可检索，但所有“资料库文件”和“Chat 上传文件”都应默认尝试进入检索层。

### 4.3 统一权限边界

权限只由以下两个字段决定：

- `visibility_scope`：`system` 或 `user`
- `owner_user_id`

本期不引入组织级 scope，也不做文件夹级 ACL。

### 4.4 统一消费入口

文件可以进入以下场景：

- 资料库浏览与管理
- Skill 默认资料绑定
- Chat 自动检索
- Chat 显式引用
- Review 继续保留 case retrieval，但底层检索基础设施与资料库体系对齐

## 5. 数据模型设计

### 5.1 扩展 `files`

在现有 `files` 表上新增字段：

- `visibility_scope`：`system` / `user`
- `owner_user_id`
- `folder_id`
- `display_name`
- `mime_type`
- `file_ext`
- `source_channel`
  - `library_upload`
  - `chat_upload`
  - `system_seed`
  - `legacy`
- `lifecycle_status`
  - `active`
  - `archived`
  - `deleted`
- `archived_at`
- `deleted_at`
- `last_used_at`

保留 `uploaded_by` 一版兼容周期，用于历史迁移和审计。

### 5.2 新增 `library_folders`

新增 `library_folders`：

- `folder_id`
- `visibility_scope`
- `owner_user_id`
- `parent_folder_id`
- `folder_name`
- `path_key`
- `sort_order`
- `created_at`
- `updated_at`
- `deleted_at`

文件夹只承担组织和筛选功能，不承担权限功能。

### 5.3 扩展 `kb_documents`

在现有 `kb_documents` 上做两类改造：

现有字段值域重构：

- `parse_status`
  - `pending`
  - `running`
  - `success`
  - `failed`
- `index_status`
  - `pending`
  - `queued`
  - `running`
  - `success`
  - `failed`

新增字段：

- `visibility_scope`
- `owner_user_id`
- `source_channel`
- `parse_sources_json`
  - 有序数组
  - 允许多来源并存，例如 `["docling", "ocrmypdf"]`
  - 第一个元素视为主来源，用于 UI 展示
- `graph_status`
  - `pending`
  - `skipped`
  - `running`
  - `success`
  - `failed`
- `graph_built_at`
- `is_searchable`
- 对 `source_file_id` 建唯一约束

这样 `kb_documents` 就可以从“管理员 KB 文档”扩成“统一资料检索文档”。

当前代码里 `success_docling`、`success_ocrmypdf` 这类复合状态属于遗留实现；本方案将其拆为：

- `parse_status=success`
- `parse_sources_json=[<来源1>, <来源2>, ...]`

### 5.4 检索索引元数据

PG retrieval chunks 和 Qdrant payload 统一增加：

- `visibility_scope`
- `owner_user_id`
- `file_id`
- `folder_id`
- `doc_type`
- `source_channel`
- `lifecycle_status`
- `is_searchable`

这样服务端就可以不依赖客户端传来的任意 `doc_ids`，直接按授权范围过滤。

### 5.5 状态与生命周期的单一事实来源

- `files`
  - 负责资料资产本体
  - 负责所有权、作用域、文件夹、生命周期

- `kb_documents`
  - 负责可检索投影
  - 负责解析、索引、图构建状态
  - 负责 `is_searchable`

- 资料库页面通过 `files LEFT JOIN kb_documents ON source_file_id` 聚合展示
- 归档或软删除时，不立即物理删除文件，也不要求马上 purge 索引；而是统一把：
  - `files.lifecycle_status` 改为非 `active`
  - `retrieval_chunks.lifecycle_status` 同步更新
  - Qdrant payload 中的 `lifecycle_status` 同步更新
  - Qdrant payload 更新按 `file_id` 批量执行，不做逐点更新
- 所有新检索只允许 `lifecycle_status=active AND is_searchable=true`

## 6. API 设计

### 6.1 新增资料库 API

- `GET /api/v1/library/folders`
- `POST /api/v1/library/folders`
- `PATCH /api/v1/library/folders/{id}`
- `DELETE /api/v1/library/folders/{id}`

- `GET /api/v1/library/files`
  - 支持 `scope`、`folder_id`、`q`、`lifecycle_status`、`linked_skill_id`、`index_status`

- `POST /api/v1/library/files/upload`
  - 上传即落库
  - 触发统一 ingest pipeline
  - 仅接受文件本体与通用资料属性：`scope`、`folder_id`
  - 返回稳定响应：
    - `files[]`
    - 每项至少包含 `file_id`、`original_name`、`visibility_scope`、`folder_id`、`source_channel`
    - 以及 `doc_id | null`、`parse_status`、`index_status`、`is_searchable`

- `PATCH /api/v1/library/files/{id}`
  - 重命名
  - 移动文件夹
  - 归档
  - 恢复
  - 管理端可补充 `doc_type`、`doc_title`、`version_label` 等检索元数据

- `DELETE /api/v1/library/files/{id}`
  - 语义为软删除

- `GET /api/v1/library/files/{id}/references`
  - 返回关联 skills
  - 返回被多少 Chat / Review 引用

- `POST /api/v1/library/files/{id}/reprocess`
  - 支持重新解析
  - 重新切块
  - 重新向量化
  - 重新构图

### 6.2 Skill 文件绑定 API

新增 facade：

- `GET /api/v1/skills/{skill_id}/file-bindings`
- `POST /api/v1/skills/{skill_id}/file-bindings`
- `DELETE /api/v1/skills/{skill_id}/file-bindings/{binding_id}`

绑定契约固定为：

- facade 请求体只接受 `file_id`
- 服务端只允许绑定当前用户可读、且 `is_searchable=true` 的文件
- 绑定时通过 `source_file_id=file_id` 解析到 `kb_documents.doc_id`
- 若文件尚未完成 ingest，则返回 `409 FILE_NOT_READY_FOR_BINDING`
- v1 不做“预绑定”，前端需在资料状态为可检索后再允许绑定

底层仍复用现有 `skill_kb_bindings`，但产品语义统一叫“文件绑定”。

### 6.3 Chat 接口调整

当前 `SendMessageRequest` 里的 `file_ids` 不够表达“本轮上传文件”和“引用已有资料文件”的差异。

建议新增：

- `referenced_file_ids`

兼容策略：

- `file_ids` 保留一版兼容期，只表示本轮新上传文件
- 前端逐步切到：
  - `file_ids`
  - `referenced_file_ids`

### 6.4 兼容与切换策略

- Phase 1
  - 后端新增 `/api/v1/library/*`
  - `/api/v1/files` 仍保留，并在内部委托到统一上传服务

- Phase 2
  - Chat 前端切到 `/api/v1/library/files/upload`
  - `/api/v1/files` 保留为兼容 facade
  - `/api/v1/kb/documents` 若仍接收入参中的 `doc_type` 等 KB 元数据，则内部先委托统一上传，再补写 KB 元数据

- Phase 3
  - Skill 绑定前端切到 `file-bindings` facade
  - `/api/v1/kb/documents` 只保留给管理员诊断与重处理入口

- Phase 4
  - 产品侧不再直接依赖 `/api/v1/files`
  - `/api/v1/files`、`/api/v1/kb/documents` 标记 deprecated，但继续保留一版兼容期

- 兼容期结束后再统一清理旧入口，不在本期范围内

## 7. 前端入口与用户流程

### 7.1 资料库页面

所有用户都能看到“资料库”入口。

页面结构：

- 左侧：文件夹树
- 中间：文件列表
- 右侧：详情面板

详情面板展示：

- 文件基本信息
- 所属作用域
- 解析/索引/图状态
- 被哪些 Skills 关联
- 最近使用时间
- 软删除/归档状态

管理员额外看到：

- `系统资料库`
- `我的资料库`

普通用户看到：

- 系统资料库只读
- 我的资料库可写

### 7.2 Skill 编辑器

Skill 编辑器新增“默认资料文件”选择器：

- 可选范围为用户可读文件
- 包括系统公共资料和自己的个人资料
- 不可见其他用户文件

### 7.3 Chat

Chat 输入区保留上传按钮，但其行为变化为：

- 上传后立即写入个人资料库
- 默认加入 active refs
- 立即触发 Chat fast path 轻量提取，保证本轮可用
- 同时异步启动统一 ingest pipeline

Chat 另增“引用资料”入口：

- 从资料库选择已有文件
- 形成显式引用 chips
- 可增删

Chat 默认仍做自动检索，但显式引用文件优先级更高。

## 8. 统一摄入链路

统一摄入流程固定为：

1. 保存物理文件
2. 写 `files`
3. 对 Chat 上传文件执行 fast path：
   - 立即做轻量文本提取
   - 生成仅当前轮使用的 `inline_context`
   - 不把 fast path 结果当成正式检索索引
   - `inline_context` 只在本轮请求内有效，不落为长期检索结果
4. 创建或更新 `kb_documents`
   - `parse_status=pending`
   - `index_status=queued`
   - `graph_status=pending`
   - `is_searchable=false`
5. 入异步 ingest job
6. 解析文档
7. 生成 chunks
8. 写 `kb_chunks`
9. 写 PG FTS
10. 写 Qdrant
11. 若文档满足图检索条件，则构建 Tri-Graph
12. 成功后更新：
   - `parse_status=success`
   - `index_status=success`
   - `graph_status=success/skipped`
   - `is_searchable=true`
13. 失败时更新失败态并保留重处理入口

本期图构建触发条件建议固定为：

- `doc_type in {guideline, paper, consensus}`
- 或者该文件已被 Skill 绑定
- 并且 `parse_status=success`
- 并且 chunk 数达到最小阈值

## 9. Chat 检索与引用策略

Chat 的默认检索层次固定为：

1. 显式引用文件
2. 本轮新上传文件
3. 当前 Skill 默认绑定文件
4. 个人资料库
5. 系统资料库

针对第 2 层“本轮新上传文件”，规则固定为：

- 若文件 `is_searchable=true`，则按正式 Hybrid retrieval 查询该文件 chunks
- 若文件 `is_searchable=false`，则不做“查不到就跳过”，而是直接使用该文件 fast path 生成的 `inline_context` 作为本轮检索替代
- 同一文件一旦 ingest 完成，后续轮次只走正式检索，不再复用旧 `inline_context`

所有 Chat / MCP / Skill / Review 的资料检索入口都必须先经过统一的“可读文档解析器”：

- 先基于 `visibility_scope + owner_user_id + lifecycle_status + is_searchable` 解析当前用户可读的 `doc_ids`
- 禁止任何入口继续使用“`index_status='success'` 全表扫描所有 KB 文档”的旧逻辑
- 这一条在 Phase 2 就必须落地，不能等到 Chat UI 切换后再补

检索优先级规则：

- 不先写死分数 boost
- 先按来源分层召回
- 再按固定优先级合并候选：
  - 显式引用
  - 本轮新上传
  - Skill 默认绑定
  - 个人资料库
  - 系统资料库
- 最后统一做 rerank

执行顺序：

1. Hybrid retrieval
2. 来源优先级合并
3. 若命中图路由条件，则追加 LinearRAG 候选
4. Cross-encoder rerank
5. 把命中的 chunks 压进上下文，而不是整份文件全文

## 10. 对当前“上传后切片处理存储”的评估

### 10.1 现状里合理的部分

- `parse_document()` 的设计整体是合理的
  - PDF 有 text layer、OCRmyPDF、PaddleOCR 多重回退
  - Office 文档优先 Docling，再退回 docx/xml 或 macOS `textutil`
  - 这是目前整个仓库里最强的文件解析链路

- `kb_service._build_document_chunks()` 的策略基本合理
  - 先尝试 semantic chunk
  - 不行再退回 paragraph chunk
  - 保证不会因为 embedding 或切块能力失败而让整个文档完全不可检索

- `pg_fts.py + vector_qdrant.py + pg_qdrant_stack.py` 的 hybrid merge 是合理的
  - 有 lexical
  - 有 semantic
  - 有简单 RRF
  - 这是一个稳健的基线

### 10.2 当前主要不合理点

- Chat 上传文件没有走 `parse_document -> chunk -> retrieval`
  - 这是当前最大的能力浪费
  - 同一个系统里最强的解析链路没有服务 Chat

- `pg_fts.py` 当前中文分词非常弱
  - 主要依赖单字和双字切分
  - 对医学术语、长药名、复合病名、剂量表达并不稳定

- `vector_qdrant.py` payload 里只写了很少的元数据
  - 后续一旦做多租户、文件夹过滤、系统/个人隔离，会不够用

- `chunk_text[:6000]` 和 Qdrant payload `text[:1200]`
  - 这能控成本，但没有区分“正文索引文本”和“展示摘要文本”
  - 后续排障和高质量 rerank 会受限

- `semantic_chunker.py` 里 `text.find(chunk_text[:50], offset)`
  - 对重复句式、表格文本、中文模板文档有偏移不稳定问题
  - 会影响 page/offset 映射精度

- 当前没有统一的“文件状态机”
  - 只是在不同表里散落 `parse_status/index_status`
  - 不利于资料库页展示和运维诊断

### 10.3 优化建议

#### 优化 A：把 Chat 直接接到统一 ingest pipeline

这是第一优先级。

不要再让 Chat 单独维护一套“附件全文注入”链路作为主路径。

#### 优化 B：把 chunk 存储拆成三层语义

建议明确区分：

- `chunk_text_full`
  - 真实用于 PG FTS / rerank / trace 的完整切片文本

- `chunk_text_embed`
  - 用于 embedding 的规范化文本
  - 可以去表格噪音、去 OCR 噪音、去页眉页脚

- `chunk_preview`
  - 用于 UI 卡片和 Qdrant payload 展示的摘要

当前把一段文本同时承担全文检索、embedding、payload 展示三种职责，后续可维护性会差。

#### 优化 C：中文医学分词前置

对于中文资料，建议在 lexical 检索前加入一层领域术语 tokenization，而不是只做单字/双字。

推荐策略：

- 短期使用 `jieba + 自定义医学词典`
- 词典优先来源于：
  - 已有系统 KB 的高频术语
  - 药品别名表
  - 疾病与检验项别名字典
- 药品名、疾病名、检验项、操作名做术语切分
- 再退回单字/双字

这样可以显著改善：

- FTS query 质量
- rerank 候选质量
- LinearRAG 的 query entity 质量

这项工作不放在 Phase 1-2，而是并入 Phase 5 和 LinearRAG 一起落地。

#### 优化 D：Qdrant payload 前置补齐租户字段

尽快在 payload 中加上：

- `visibility_scope`
- `owner_user_id`
- `file_id`
- `folder_id`
- `doc_type`
- `source_channel`

并对高频过滤字段建 payload index。

#### 优化 E：增加“重处理而非重上传”

资料库页应提供：

- 重新解析
- 重新切块
- 重新向量化
- 重新构图

而不是只能重新上传整个文件。

## 11. LinearRAG 的中文 NER 评估

### 11.1 结论

是的，当前 LinearRAG 的 NER 对中文资料明显存在问题，而且不只是“中文分词”问题，更关键的是“模型和标签体系本身就不对”。

### 11.2 当前实现的实际问题

`backend/app/retrieval/linearrag/medical_ner.py` 当前逻辑是：

- 先尝试 `spacy.load("zh_core_web_sm")`
- 再把 spaCy 的实体标签映射到：
  - `DRUG`
  - `DISEASE`
  - `SYMPTOM`
  - `LAB`
  - `PROCEDURE`
- 再补充规则 NER

问题在于：

- `zh_core_web_sm` 是通用中文 web 文本模型，不是医学 NER 模型
- 它即使能识别实体，也主要是通用实体，不是医学实体体系
- 你当前 `_map_spacy_label()` 只接受医学标签
- 这意味着 spaCy 路径大概率返回空
- 真正在工作的其实主要是 regex 规则 NER

也就是说，现在名义上是“spaCy + rules”，实际上更接近“rules-only”。

### 11.3 这会导致什么后果

- 中文药品名如果不带典型后缀，容易漏掉
- 通用名、商品名、英文缩写、联合用药表达容易漏掉
- 疾病和检验项在复杂句中容易错分或漏分
- entity activation 召回不足，导致：
  - LinearRAG 经常无实体可激活
  - 或只能激活很弱的泛化实体
  - 最终频繁 fallback 到 hybrid retrieval

### 11.4 本期优化建议

#### 优化 A：明确把当前 spaCy 路径降级为“可选补充”，不要把它当主力

当前不应继续假设 `zh_core_web_sm` 能提供可靠医学 NER。

#### 优化 B：规则 NER 升级为“词典 + 规则”主路径

本期最稳的方案不是硬上复杂模型，而是：

- 第一阶段先做药品词典和疾病词典
  - 药品词典最小可用规模：国家基本药物目录覆盖（约 700 种通用名 + 主要商品名别名），确保无后缀纯中文药名（如"阿司匹林"、"华法林"）能被识别
  - 疾病词典最小可用规模：ICD-10 常见编码对应的中文疾病名（约 500 种），确保"2型糖尿病"/"二型糖尿病"等变体能被归一
- 第二阶段再补检验项与手术/处置词典
- 现有后缀正则保留为兜底
- 别名归一化

形成一个稳定的中文医学 entity extractor。

这比当前纯后缀 regex 强很多，也比直接依赖通用 spaCy 更靠谱。

#### 优化 C：增加 entity normalization

需要把不同写法收敛到 canonical form，例如：

- 阿司匹林 / Aspirin / 拜阿司匹灵
- 血肌酐 / Scr / serum creatinine
- 冠状动脉介入 / PCI

但本期 normalization 范围要收紧：

- v1 只对 `DRUG` 做 canonicalization
- canonical form 固定为中文通用名
- 商品名、英文名、缩写只做 alias 映射，不在本期扩成全实体类型归一化
- alias 表初始来源固定为：国家基本药物目录 + 已有 KB 中人工校验后的药品别名映射
- canonicalization 在 ingest 时执行，结果写入图实体的 canonical 字段
- query 阶段只做查询词归一化，不在 query 时动态改写图结构

如果不做最小化 normalization，图里会堆出大量重复实体，LinearRAG 的图价值会被稀释。

#### 优化 D：先做“局部图”，不要做“全库大图”

在中文医学资料场景下，当前更适合：

- per-document graph
- per-skill scoped graph retrieval

而不是直接做跨所有文件的大图联通。

#### 优化 E：为 NER 建评测集

至少抽 100 段中文资料文本，标注：

- 药品
- 疾病
- 检验
- 操作/处置

然后衡量：

- entity recall
- entity precision
- canonicalization hit rate
- 在最小 100 段中文标注集上，v1 目标固定为：
  - `DRUG recall >= 80%`
  - `DISEASE recall >= 70%`

否则你会一直“感觉图检索没用”，但不知道问题是在 NER、激活还是 passage retrieval。

## 12. LinearRAG 的推荐定位

本期 LinearRAG 的推荐定位是：

- 不是主检索引擎
- 不是全局摘要引擎
- 不是对所有 query 都强制开启

它应该被定位为：

- 对“实体关系问题”做 recall expansion
- 对 Skill 默认资料文件做精细召回
- 对 Chat 显式引用文件做高精度检索增强

推荐路由条件：

- query 含关系型意图词
  - 禁忌
  - 相互作用
  - 适应证
  - 联合用药
  - 配伍
  - 剂量调整
  - 肝功能
  - 肾功能
  - 不良反应
  - 药代动力学
- 且 query 中至少能识别出一个 `DRUG` 或 `DISEASE` 实体
- 且候选文档 `graph_status=success`

其余问题默认继续走 hybrid retrieval。

## 13. 分阶段实施

### Phase 1：资料库基础设施

- 扩展 `files`
- 新增最小可用版 `library_folders`
  - 支持建文件夹
  - 支持移动
  - 不做拖拽、批量整理、复杂权限
- 新增 `library/*` API
- 资料库页面上线
- 系统/个人作用域和软删除落地
- `/api/v1/files` 开始转为统一上传 facade

### Phase 2：统一 ingest pipeline

- `files`、`kb_documents`、`kb_chunks` 统一接管
- Chat 上传改为“fast path + 异步 ingest”双路径
- KB 管理页迁移到资料库页
- 增加 `reprocess` 能力
- 统一状态投影到 `kb_documents`
- Chat `search_knowledge_base`、MCP `search_kb`（当前直接透传客户端 doc_ids，无任何校验）、Review `retrieve_evidence` 统一切到租户隔离后的可读文档解析器
  - MCP `search_kb` 是当前最大泄露点：允许客户端传入任意 doc_ids 或空列表（搜全部），必须改为服务端解析授权 doc_ids
- PG FTS 查询必须把 `lifecycle_status=active` 和租户过滤下推到 SQL
- Qdrant 检索必须把租户/生命周期/doc 过滤下推到 query filter，不能继续靠 Python post-filter

### Phase 3：Skill 文件绑定

- 新增 `file-bindings` facade
- Skill 编辑器接入默认资料文件
- 资料库页显示“关联 Skill 数”和详情

### Phase 4：Chat 检索升级

- 引入 `referenced_file_ids`
- 显式引用 chips
- 自动检索 + 来源优先级合并
- Chat 不再以全文注入为主路径
- 产品侧停止直接依赖 `/api/v1/files`

### Phase 5：LinearRAG 升级

- 中文词典 + 规则 NER
- `jieba + 自定义医学词典`
- entity normalization
- 图构建状态可观测
- query router
- Chat / Skill 共享图检索增强

Phase 编排说明：

- Phase 1 和 Phase 2 必须串行，先完成统一资料资产与 ingest 基座
- Phase 2 完成后，Phase 3 和 Phase 4 可以并行推进
- Phase 5 在 Phase 2 的统一 ingest 与检索过滤能力稳定后即可启动，不必等待 Chat UI 全量切换完成

## 14. 迁移、兼容与运维约束

- 数据迁移
  - 现有 `files.uploaded_by` 回填为 `owner_user_id`
  - 历史文件默认 `visibility_scope=user`
  - 历史系统 KB 文档通过迁移脚本批量标记为 `visibility_scope=system`
  - 现有复合 `parse_status` 拆分为：
    - `parse_status=success`
    - `parse_sources_json=[<来源1>, <来源2>, ...]`
    - `success_placeholder` 迁移为 `parse_status=success`, `parse_sources_json=[]`（表示降级占位，无实质解析来源）
    - `success_paddle_ocr`（图片 OCR，有下划线）统一迁移为 `paddleocr`，与 PDF OCR 的 `paddleocr` 对齐
  - 历史文件按 `uploaded_by` 的值分三类处理：
    - `uploaded_by` 对应已知用户 ID（非 `"default"`）：直接回填 `owner_user_id=uploaded_by`，`visibility_scope=user`
    - `uploaded_by='default'` 且已进入系统 KB：迁移为 `owner_user_id='system'`，`visibility_scope=system`
    - `uploaded_by='default'` 且未进入系统 KB：迁移为 `owner_user_id='legacy_default'`，`visibility_scope=user`，仅管理员可见，后续手动归属
  - 权限层对 `owner_user_id='legacy_default'` 做显式特判：只允许管理员查看和处理，普通用户不可见
  - `upload_status` 保留一版只读兼容期，仅供旧 KB 诊断页面展示；新资料库 API 与新前端不再以它作为状态来源

- API 兼容
  - `/api/v1/files`、`/api/v1/kb/documents` 不在本期直接删除
  - 先改内部实现，再逐步切前端，最后再收敛接口

- 索引与性能
  - Qdrant 必须为以下字段建立 payload index：
    - `visibility_scope`
    - `owner_user_id`
    - `lifecycle_status`
    - `doc_id`
    - `folder_id`
  - PG retrieval 表新增对应过滤列与索引
  - Qdrant 过滤必须在查询阶段下推，不允许先召回后在 Python 层按租户再过滤
  - Tri-Graph 表本期不新增租户列，仍保持 doc-scoped；权限通过“先解析授权 doc_ids，再做 entity activation / passage retrieval”保证

- 软删除与归档
  - 本期不做物理文件自动清理
  - 本期不 purge Qdrant 点和 PG chunk 行
  - 统一通过 `lifecycle_status=active` 过滤掉非活跃文件
  - 恢复文件时不需要重建索引，只需恢复生命周期状态

- 幂等与去重
  - 本期不做跨文件的逻辑去重
  - 只保证 ingest job 对同一 `file_id` 幂等
  - `file_sha256` 先用于观测和后续优化，不在本期改变用户上传语义

- 可观测性
  - ingest job 默认 3 次重试
  - 超过重试进入失败状态并可手动 `reprocess`
  - 资料库页需要展示失败原因和最近处理时间

## 15. 验收标准

- 用户 A 看不到用户 B 的资料文件
- 所有用户都能读系统资料文件
- Chat 上传文件后，文件出现在个人资料库中
- Chat 上传文件后，fast path 在 3 秒内返回本轮可用内容
- 普通 PDF 完整 ingest 在 30 秒内完成，超大文档在 120 秒内完成
- Chat 上传文件后，当轮通过 fast path 可用，后续轮次通过正式检索可用
- Skill 绑定个人文件和系统文件都可正常生效
- 资料库列表加载在 2 秒内完成，包含 `files LEFT JOIN kb_documents` 状态聚合
- 资料库页能清楚看到某文件是否被 Skill 关联、被几个 Skills 关联
- 软删除文件不参与新检索，但历史引用关系不丢
- 归档和软删除文件不会再出现在 PG/Qdrant 的有效检索结果中
- 带 Qdrant payload filter 的检索延迟在 500ms 内
- LinearRAG 在中文关系型问题上相对纯 hybrid 有可见增益
- LinearRAG 失败时系统稳定回退，不影响主流程

## 16. 明确不做

- 本期不做组织级资料库
- 本期不做文件夹级权限
- 本期不做 GraphRAG 式 community summaries
- 本期不做每用户一个 Qdrant collection
- 本期不把 Review case 文件直接并入长期资料库

---
