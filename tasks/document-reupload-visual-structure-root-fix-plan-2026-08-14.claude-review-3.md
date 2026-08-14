# Claude 最终 closure-only 复审（第三轮）

> 评审对象：计划 v3 + 第二轮评审
> 方式：Claude Code Opus，`high`，只读，无 Bash
> 结论：`APPROVE`

## 结论

`NEW-P1-1` 已关闭，两处精度修正与现有契约一致，v3 未直接引入新的 P0/P1。

## 关闭证据

### NEW-P1-1：CLOSED

- 计划 v3 在 SAVEPOINT 内先 `SELECT ... FROM distilled_documents ... FOR UPDATE`，持锁后重查 `distilled_document_versions`，只有 0 条才 CAS。
- `register_version()` 通过 `get_document(..., lock=True)` 争用同一个 document 行锁，因此两条路径被串行化：
  - version 事务先提交：reconciliation 持锁后的新语句快照看到 version，返回 `version_pinned`；
  - reconciliation 先持锁：register_version 等到当前事务结束，CAS 已由 expected old source 保护。
- 锁顺序无环：activation 已锁 canonical `kb_documents`，再锁 `distilled_documents`；register_version 的第二把锁是 `knowledge_item_collections`，不会反向锁 canonical doc。
- 并发测试已列入计划。

代码证据：

- `backend/app/services/document_distillation_lifecycle_service.py:155,176,201-212`
- `backend/app/services/canonical_ingest_service.py:484-489,511-565`
- `tasks/document-reupload-visual-structure-root-fix-plan-2026-08-14.md:198,266,317-318`

### PREC-1：CLOSED

计划已使用生产真实格式 `source-file:{SHA256}`，与 resolver/intake 一致。

代码证据：

- `backend/app/services/document_distillation_workspace_service.py:1416,1419-1422`
- `backend/app/api/v1/document_distillation.py:1567,1839`

### PREC-2：CLOSED

计划已点名并要求一致修改第五道门 `grounded_extraction/sources.py`。放宽仅覆盖 extraction status，仍保留 admin accepted review 和 exact graph hash，不破坏 QA gate。

代码证据：

- `backend/app/services/grounded_extraction/sources.py:235-241`
- `backend/app/services/document_structure_contract.py:218-227`
- `backend/app/services/document_parsed_content_service.py:481`
- `backend/app/services/document_structural_qa_adapter.py:545-549,771`
- `frontend/src/components/library/DocumentParsedContentDrawer.tsx:194`

APPROVE
