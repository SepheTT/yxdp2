# 文档 RAG + 定向整理计划闭环复审提示词

请对下面这份开发计划做一次**严格、只读、闭环复审**：

```text
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/document-rag-first-targeted-derived-document-plan-2026-07-25.md
```

工作区锚点：

```text
repo=/Users/ryan/Documents/dev/vscodeprjs/yxdp2
branch=codex/chat-ui-conversation-first
HEAD=74fadc2c776af02e9db8dbeb6a1fa0a97ae35e5f
origin/main=8a94a1853563a3ecb982559d055bb82902d9894a
```

要求：

1. 全程只读。不要修改计划、代码、数据库、运行目录或 Git 状态，不要启动实现。
2. 开始时重新核验当前 branch、HEAD、工作区状态和以下代码事实；不要把计划中的描述当作代码事实。
3. 本轮只复审上一轮唯一未关闭的 P1，不重新打开已 CLOSED 的其他 finding：
   - `POST /documents/{document_id}/chat-session` 是否调用 `resolve_current_source_run(..., lock=true)`，并在持有 `distilled_documents` 文档行锁的同一连接和同一事务内构造 context、写入 session 并提交。
   - 新 parse identity 提交是否取得同一文档行锁并持锁到 parse row、结构记录和事务提交完成。
   - 两者并发时是否具有明确线性化语义：新 parse 先提交则新 session 固定新源；session 先提交则允许固定旧源，并作为历史会话保持不漂移。
   - 阶段 A 完成标准和后端测试是否包含该竞态。
4. 同时检查这些闭环是否保持最小范围：
   - 上传后默认只解析和建立原文 RAG，不自动蒸馏。
   - targeted MVP 只允许一份活动草稿、一份 current derived，固定人工审核，不新增第二模型评审。
   - 不新增数据库表、通用任务框架、多派生文档、自动合并、富文本/表格编辑器、模型选择 UI 或无关 router 改造。
   - `DocumentContentReview` 只负责草稿；已发布当前结果从数据库 current version + approved items + source records 读取。
5. 重点核验以下现有实现边界：
   - `backend/app/api/v1/chat.py`
   - `backend/app/services/chat_service.py`
   - `backend/app/services/document_distillation_lifecycle_service.py`
   - `backend/app/services/document_grounded_chat_service.py`
   - `backend/app/services/document_distillation_workspace_service.py`
   - `backend/app/services/document_source_retrieval_service.py`
   - `backend/app/services/document_parse_orchestrator_service.py`
   - `backend/app/services/document_distillation_publish_service.py`
   - `backend/app/services/document_distillation_pipeline.py`
   - `backend/app/services/document_distillation_ir_service.py`
   - `frontend/src/app/(admin)/document-distillation/documents/[documentId]/page.tsx`
   - `frontend/src/components/document-distillation/DocumentContentReview.tsx`
6. 若本地数据仍存在，只读核验核心场景：

```text
document_id=doc_f0fbed99b708f90681006c7df1ae5a2d
```

预期评审场景是“源解析和原文检索块已就绪，但没有 current derived version”。若数据已变化，只报告当前事实，不做写操作恢复场景。
7. 计划不是代码。只判断计划是否把实现者必须遵守的身份、并发、失败、读取主链和验收条件写清；不要因为实现尚未发生而判定失败。
8. 只有会阻断本计划核心路径、造成错误源绑定/静默覆盖/不可信内容发布，或迫使实现者自行决定关键合同的问题，才列为 P0/P1。措辞、命名偏好和非必要增强不要阻断。

请按固定结构输出：

```text
1. Closure Findings
   - 只列仍 OPEN/PARTIAL 的问题；每项包含级别、问题点、触发条件、影响、计划证据、代码证据、最小修订。
   - 如果没有阻断项，明确写“无阻断 finding”。

2. Closure Matrix
   - source-only session linearization
   - current source resolver lock boundary
   每项给出 CLOSED / PARTIAL / OPEN 和一句理由。

3. Scope Verdict
   - IN SCOPE / SCOPE EXPANSION

4. UX Verdict
   - APPROVE / NEEDS CHANGES

5. Implementation Contract Verdict
   - READY / NOT READY

6. Test and Rollback Verdict
   - SUFFICIENT / INSUFFICIENT

7. Final Decision
   - 只能是 APPROVE 或 CHANGES REQUIRED
```

若结论为 `CHANGES REQUIRED`，只给能关闭现存 finding 的最小改动，不提出新平台、新功能或未来增强。
