# 资料库原文问答解耦与管理员界面精简计划

**日期：** 2026-08-17  
**状态：** Claude closure-only 已 APPROVE，进入开发  
**视觉基准：** 用户选择的效果图 1

## 1. 唯一目标与完成条件

让管理员对其当前可读、且 canonical 活动解析与检索投影已经可用的资料库文件，在**不创建或启动文档整理任务**的情况下即可进入单文档原文问答；同时把资料库列表状态、右侧详情和“查看解析内容”界面改成普通管理员能直接理解的文档视图。本期覆盖管理员可读的个人文件与系统知识库文件；member 入口不在本期。

完成条件：

1. 资料库列表选中文件后，右侧详情顶部显示“已可用于问答”和主操作“问原文”。
2. “查看解析内容”顶部也显示同一个“问原文”入口；两个入口创建同一种会话并进入 `/chat/{session_id}`。
3. “按目标整理”保持可选，未整理、整理中或整理失败都不影响原文问答。
4. 问答创建与每轮回答都重新校验当前用户可读权限，以及 exact active `doc_id + parse_run_id + projection_id`；权限撤销、活动版本变化或投影失效时 fail closed。
5. 默认管理员界面不再展示检索切片数、父级上下文数、ruleset/projection ID 和原始错误码；这些内容只进入折叠的“高级信息（技术）”。
6. 系统知识库文件不再被 `my_files + personal owner` 条件挡住；原文问答入口只受管理员当前可读权限和原文问答状态控制。

## 2. 已确认的因果链

- canonical 上传已经在 `kb_documents` 上形成活动解析与活动检索投影。
- `FileDetailPanel` 当前先用 `showDocumentKnowledge` 把文档知识限制为管理员自己的 `my_files` 个人文件，再用 `document_knowledge_summary.document_id` 与 distilled-document availability 计算 `knowledgeReady`；任一条件为 false 都隐藏“问原文”。
- `createCurrentDocumentChatSession(documentId)` 只接受 distilled document ID，后端 `/document-distillation/documents/{document_id}/chat-session` 也通过 `resolve_chat_context()` 查 distilled document。
- 所以“开始文档整理”意外成为问答入口的前置条件。这是身份/状态耦合，不是 RAG 的能力要求；只显示按钮不能闭合问题。

## 3. Now / Later / Not needed

### Now

- 建立资料库文件原文问答的服务端权威 readiness 与会话创建入口；摘要和点击都取 `file visibility ∩ resolve_readable_doc_ids()`，不使用两套 ACL。
- 复用现有 `document_source_qa` 回答链，但为 library-owned canonical source 增加明确 owner 类型和 exact projection pin。
- 右侧详情与解析内容两个入口统一调用新接口。
- 按效果图 1 精简两个管理员界面；保留结构/原文两种视图与必要的核对提醒。
- 覆盖权限、身份漂移、不可用状态和两个 UI 入口。

### Later

- 多文档资料库勾选后统一问答。
- member 端原文问答入口与管理员高级诊断权限分层。
- 用真实管理员行为数据继续调整信息密度。

### Not needed

- 不自动创建空的 `distilled_documents` 记录来伪装解耦。
- 不修改切片、检索排序、embedding、模型路由或文档整理流程。
- 不做数据库 schema 迁移，不清理历史数据，不运行 reset rehearsal 或 120 条人工 Gold；本次不改变检索质量算法。
- 不提交、推送、部署；这些是独立授权阶段。

## 4. 实施设计

### 4.1 服务端状态与会话

新增一个资料库原文问答服务，输入 `file_id + authenticated admin`，输出两种用途共用的权威结果。文件 visibility 只负责定位可读的 file→doc；最终 readiness 与会话创建还必须把该 doc 与 `resolve_readable_doc_ids(conn, user_id, is_admin)` 取交集，保证创建侧与每轮回答侧使用同一 KB ACL：

- **摘要：** 复用现有 source-QA 词表 `none | processing | available | available_with_limits | failed`，仅用于 UI 展示；不得返回内部身份给浏览器作为授权凭据。结构限制复用现有 `_batch_structure_limitations` 的批量判定，不新造第二套限制代码。
- **创建上下文：** 从当前可读文件反查 canonical `kb_documents`，要求 active file、searchable、成功索引、非空活动 parse/projection、成功 parse、active projection 与 exact searchable chunks。生成 server-owned `document_source_qa` 上下文。

上下文至少封印：

- `source_owner_type=library_document`
- `document_id=source_document_id=canonical doc_id`
- `source_file_id/source_file_sha256`
- `parse_run_id/document_ir_hash`
- `retrieval_projection_id`
- 当前权威标题

新增 `POST /api/v1/library/files/{file_id}/chat-session`。路由先按现有 library visibility 解析文件，再由服务构造上下文并调用既有 `create_session()`。

扩展 `validate_pinned_source_context()`：

- 旧 distilled-owned/legacy source context 行为保持不变。
- `source_owner_type=library_document` 时，不查询 `distilled_documents`；必须从当前 `files + kb_documents + document_parse_runs + document_retrieval_projections` 重新证明 ACL 外的 exact active identity。
- exact parse/projection、文件 hash、IR hash 任一漂移即拒绝；不能降级到全库问答或旧投影。
- 每轮回答继续由现有 gateway 重新做用户/session ACL 交集。
- library-owned context 只进入单文档 `document_source_qa` 路径；本期禁止把 canonical doc ID 当 distilled document ID 送入 document-set 或 legacy context upgrade。用合同测试固定这一隔离边界。
- 身份漂移复用 `document_source_context_mismatch` / `document_source_index_unavailable`；权限撤销补入 Chat 的可识别错误映射，给出“权限或文档状态已变化，请重新从资料库打开”的明确文案，不落入“生成回答时出错，请重试”。

### 4.2 Library API 投影

Library list/detail 返回独立的 `document_source_qa_summary`，其来源是上述服务端状态，不再用 `document_knowledge_summary` 推断原文问答。列表一页只执行一次批量解析并按 `file_id` 建 map，禁止逐行 COUNT/N+1。

- `document_knowledge_summary` 只表示目标整理/派生知识状态，保留兼容。
- `document_source_qa_summary` 只表示原文问答状态。
- API 点击时仍重新校验，避免列表读取后的竞态。
- 列表“文档知识”列的第一行改读 `document_source_qa_summary`，第二行继续读目标整理投影；词表与详情完全一致。

### 4.3 前端入口与状态

- `api.ts` 新增 `createLibraryDocumentChatSession(fileId)`。
- Library page 的统一 handler 接受 `file_id`；右侧详情与解析内容 drawer 都调用它。
- `FileDetailPanel` 顶部展示原文问答状态与“问原文”；原文问答区块从 `showDocumentKnowledge` 和 `knowledgeReady` 中拆出，系统知识库文件也可显示。`showDocumentKnowledge` 仅继续约束管理员自己的文档整理操作。
- “按目标整理（可选）”继续使用 distilled document/workbench 身份；没有整理文档时仍走现有创建/恢复动作，但不遮挡问答。
- 问答创建失败显示明确、可恢复的当前文件错误，不伪装为整理失败。点击后的状态竞态统一返回 409；前端保留当前文件、刷新详情状态并显示服务端普通语言提示。

### 4.4 效果图 1 的界面落地

右侧详情：

- 文件名下只显示“已可用于问答”或一条普通语言限制。
- 主操作为“问原文”；“预览/下载/查看内容”为次操作。
- 单列的“按目标整理（可选）”说明“用于提取规则，不影响原文问答”。
- 重命名、移动、归档、删除进入较低层级；技术诊断折叠。

解析内容：

- 保留当前 `ViewTab`/tablist 与现有未提交实现，在其上定点调整为效果图 1：顶部增加“问原文”；Tab 文案固定为“文档结构 / 原文内容”，强化选中态但不整块重写组件。
- “文档结构”默认只显示章节目录、选中章节正文与普通语言核对提醒。
- “原文内容”采用按页连续阅读；普通文本不再逐块卡片化，表格/图形与异常单元才保留边界和提醒。
- 默认区只展示：可问答状态、章节/页码、选中正文、受影响内容数量与普通语言限制。检索切片、父级上下文、来源单元、coverage 比率、ruleset/projection identity 和原始错误码统一进入“高级信息（技术）”。

## 5. 预计修改范围

生产文件：

- `backend/app/services/library_document_chat_service.py`（新增）
- `backend/app/api/v1/library.py`
- `backend/app/services/document_distillation_lifecycle_service.py`
- `backend/app/services/library_file_service.py`
- `backend/app/services/document_distillation_workspace_service.py`（只公开/复用批量结构限制判定）
- `backend/app/api/v1/chat.py`（只补权限撤销的用户可理解错误映射）
- `frontend/src/lib/api.ts`
- `frontend/src/app/(admin)/library/page.tsx`
- `frontend/src/components/library/FileDetailPanel.tsx`
- `frontend/src/components/library/DocumentParsedContentDrawer.tsx`
- `frontend/src/components/library/FileTable.tsx`
- `frontend/src/lib/library-document-knowledge-column.ts`
- 必要时仅补充已有 library 样式所在文件，不新建第二套设计系统

测试文件：

- 新增 service/API 合同测试
- `backend/tests/unit/test_document_distillation_lifecycle_service.py`
- `backend/tests/unit/test_document_grounded_chat_service.py`（仅补 library-owned context 穿透）
- `frontend/src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx`
- 新增或扩展 parsed-content drawer DOM 测试

当前工作树已有与解析 UI/文档架构相关的用户改动；实现时只在上述文件追加本任务变更，不覆盖、还原或重排无关 diff。

## 6. 验收矩阵

1. **可用、未整理：** 两个入口都出现；创建 library-owned document session；实际问题走 scoped gateway。
2. **可用且已整理：** 原文问答仍走 canonical source；目标整理入口仍可用，二者身份不混用。
3. **available_with_limits：** 允许问答，显示由批量结构限制判定产生的普通语言限制；不声称受影响章节完整。
4. **处理中/失败/无活动投影：** 不提供可点击问答；显示当前真实状态和恢复动作。
5. **系统知识库：** 管理员可读的 system-scope 文件在列表、右侧和解析内容均可问答，不受 `my_files/owner` 门限制。
6. **ACL 口径不一致样本：** 文件可见但 `resolve_readable_doc_ids` 不含该 doc 时，摘要不可用且会话创建拒绝。
7. **无权限/权限撤销：** 创建或下一轮回答拒绝；0 retrieval、0 structural/visual source read；提示“权限或文档状态已变化，请重新从资料库打开”。
8. **活动 parse/projection 在会话后变化：** 旧会话 fail closed，提示“文档已有新版本，请重新从资料库打开”。
9. **两个入口一致：** 右侧详情和解析内容创建出的 context schema、ACL、路由一致。
10. **整理独立：** 未建立/整理中/整理失败不改变 `document_source_qa_summary`。
11. **单文档隔离：** library-owned canonical context 不进入 document-set/legacy upgrade；传入这些路径时 fail closed。
12. **视觉：** 1440px 与窄右侧面板均无裁切；Tab、主次操作、键盘焦点和 aria 语义清晰。

## 7. 验证与停止条件

- Backend：新增 service/route/validator 定向单测；现有 lifecycle、grounded chat、gateway 权限回归。
- Frontend：两个入口与独立状态 DOM 测试；TypeScript/生产 build。
- Runtime：使用本地一份已完成 canonical ingest、但未建立 distilled document 的文件，创建会话并问一个可核对原文的问题；浏览器验证右侧详情与两个 Tab。
- Claude 首轮代码评审只覆盖本计划、当前 diff 和直接回归；如有 P0/P1，Codex 修复后只做 named closure review。无阻断 P0/P1、定向测试/构建/真实路径均通过即停止，不再开启第二次全域 review。

## 8. 回滚

新 library chat route 与新 UI 状态均为 additive。若验收失败，回滚本任务文件即可恢复旧 distilled-only 入口；不涉及 schema/data migration。旧 `/document-distillation/documents/{document_id}/chat-session` 与文档整理工作台保持兼容。

## 9. 开发完成记录（2026-08-17）

- 计划首轮 Claude 评审通过后进入开发；代码首轮评审提出的两项 P1 已按根因修复。
- Closure-only Claude 复核：两项均 `CLOSED`，最终 `Verdict: APPROVE`，无 P0/P1。
- 后端相关回归：202 tests passed；其中真实 PostgreSQL 回归覆盖合法 pinned context 及 file hash、active parse/projection、projection status、file lifecycle 四类漂移。
- 前端相关 DOM：4 组 passed；403/404/409 均显示普通管理员文案，不透出内部错误码。
- `npm run build`：55 routes passed；`py_compile` 与 `git diff --check` passed。
- 真实运行：资料库文件可直接建立 `library_document` 会话并完成 exact doc/parse/projection 原文问答；本地全栈最终状态 healthy。
- 未执行 commit、push、merge 或部署；这些属于独立授权阶段。
