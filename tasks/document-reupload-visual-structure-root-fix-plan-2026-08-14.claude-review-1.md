# Claude 首轮严格评审

> 评审对象：`tasks/document-reupload-visual-structure-root-fix-plan-2026-08-14.md`
> 方式：Claude Code Opus，`xhigh`，只读 `plan` 权限
> 结论：`CHANGES REQUIRED`

## 1. 总体判断

方向成立，但条件不闭环。Claude 独立复核了页面对应的数据状态、resolver、canonical activation、Document IR、figure renderer、模型 schema、人工 review gate 和当前 PostgreSQL 数据，并实际用 PyMuPDF 渲染了 v1 与计划中的 padded crop。

确认事实：

- 新旧文件 owner/SHA 一致，新文件 active、旧文件 deleted；workbench document 仍绑定旧 canonical doc。
- 新 file_id 没有 exact binding，`get_file_references()` 不传 authority，因此 resolver 正确返回 `identity_unproven`。
- 现网 v1 crop 确实截断最底部“检查用药依从性/更换另一种 PPI/增加 PPI 剂量”节点。
- 计划中的 32 padding 能补全底部节点，但会带入图上方正文和图下方注释。
- 一次正式 reprocess 可以触发新 parse；只要 activation reconciliation 正确，新文件可以收敛为 exact binding。

## 2. 严重问题（P0）

### P0-1：rebind 条件遗漏已存在的 distilled versions

问题：计划允许已有版本的 workbench document 自动改 `source_document_id`。

原因：`distilled_document_versions.parse_run_id` 钉在旧 canonical parse run。版本回读 `document_distillation_lifecycle_service.py:_source_for_version()` 依赖 `(p.document_id=document_id OR p.source_document_id=d.source_document_id)`；canonical parse row 的 `document_id` 为空。rebind 后 `d.source_document_id` 指向新 canonical doc，旧 version parse row 不再命中。

影响：版本问答会抛 `source_run_not_ready`，availability 可能永久显示 building，pinned context 会变成 `document_source_context_mismatch`。

要求：本轮保守 fail closed。候选 document 只要存在任何 staged/current/superseded/archived/blocked version 就返回 `version_pinned`，不得自动 rebind；补 current version 和 staged version 用例。

证据：

- `backend/app/services/document_distillation_lifecycle_service.py:428-438`
- `backend/app/services/document_distillation_lifecycle_service.py:465-472`
- `backend/app/services/document_knowledge_availability_service.py:65-68`
- `backend/app/services/document_distillation_lifecycle_service.py:677-678,855-865`

### P0-2：可选 reconciliation 异常会回滚整个 activation

问题：计划把多表查询/锁/helper 直接放在 canonical activation 事务内，却承诺“不阻断 ingest”。

原因：psycopg 任一 SQL 异常会中止当前事务；普通 Python `try/except` 无法恢复事务。`canonical_ingest_service.py` 的外层异常路径会 rollback 并把 request 记录为失败。

影响：已通过三方 verification 的 ingest 可能因为可选关联修复而失败，甚至把无旧 active run 的文档置为 unavailable。

要求：使用显式 SAVEPOINT 隔离 reconciliation；预判只读，事务内只保留一条带完整谓词的 CAS UPDATE。异常时 `ROLLBACK TO SAVEPOINT`，输出 error receipt，继续 record_stage/finish_request。冻结锁顺序，避免跨文档死锁。

证据：

- `backend/app/services/canonical_ingest_service.py:511-565`
- `backend/app/services/canonical_ingest_service.py:953-973`
- `backend/app/services/canonical_ingest_service.py:1023-1035`

## 3. 重要问题（P1）

### P1-1：`needs_human_review` 当前没有可关闭路径

问题：真实流程图很可能因无文字分支线进入 `needs_human_review`，但人工接受接口和前端接受按钮只支持 `structured`。

影响：计划的验收条件可以全绿，但流程图仍永远不能进入 QA。

要求：计划必须明确二选一：接受“本轮只做到可展示、不可问答”为终态，或者把 review 入口安全放宽到 `structured|needs_human_review`。若目标是关闭原始问题，应选择后者，并保持 accepted 后才 `qa_eligible=true`。

证据：

- `backend/app/services/document_visual_structure_service.py:186-197`
- `backend/app/services/document_parsed_content_service.py:481-482`
- `frontend/src/components/library/DocumentParsedContentDrawer.tsx:194`
- `backend/app/services/document_structural_qa_adapter.py:543-549`

### P1-2：schema bounds 会掩盖原有的裁图截断信号

问题：模型收到 `minimum/maximum` 后可能把原本的 1050 静默收敛为 1000，现有 validator 不再报错。

要求：保留 schema bounds，但增加贴边检测；节点或 edge bbox 触及阈值（例如 `<=5` 或 `>=995`）时追加 `node_touches_crop_edge` / `edge_touches_crop_edge` ambiguity，进入 `needs_human_review`，不能静默成为 clean structured。

证据：`backend/app/services/document_visual_structure_service.py:57-79`。

### P1-3：回滚承诺不可执行

问题：现有 `rollback_active_parse_run()` 只切 canonical active pointer，不反向修改 `distilled_documents.source_document_id`；计划又禁止手工 SQL。

要求：把 forward/reverse 都建立在同一个参数化 CAS primitive 上，例如 `rebind_source_document(document_id, expected_source_document_id, new_source_document_id)`；增加 admin-only 本地脚本入口和 dry-run，使用 activation receipt 精确反向操作，不新增页面。

证据：

- `backend/app/services/canonical_ingest_service.py:578-639`
- `backend/app/services/document_distillation_lifecycle_service.py:119-126`
- `backend/app/api/v1/document_distillation.py:1824-1830`

### P1-4：代码回滚后旧代码无法读取 v2 transform

问题：旧 renderer 对 transform kind 做精确判断，未知 v2 kind 直接 422。

要求：不要声称旧代码能读取 v2。发布回滚必须先把 canonical pointer 回到保留的 v1 run，并按 receipt 反向 CAS source binding，再回滚代码；如果未先切回，v2 figure asset 在旧代码下不可用并需重跑。

证据：`backend/app/services/document_parsed_content_service.py:504-512`。

## 4. 一般问题与优化项（P2）

1. 单一 padding 公式混用 x/y 轴；应冻结轴向常量或分别计算。
2. padded crop 会带入邻近正文/图注；真实验收必须核对节点文本没有混入外部文字。
3. node bbox 是 crop-relative，但没有独立空间标记；至少在 crop transform/receipt 中明确。
4. 模型 context 不应同时模糊地传原始 page bbox 与 crop-relative 坐标；应传 effective crop 或删除 page bbox。
5. rebind 会让现有 target result 依 source anchor 规则变 stale，计划必须声明这是预期行为。
6. 旧 canonical doc 仍可检索；真实验收“只命中新 run”必须限定到当前 doc_id 范围。
7. reparse 会丢失基于旧 `(parse_run_id,figure_id)` 的人工 review；计划必须声明。
8. 真实验收需读取 activation receipt，并验证第二次 reprocess 为 already-bound/idempotent。

## 5. 缺失内容

1. helper 精确插入点：`kb_documents` 更新后、activated `record_stage` 前、`finish_request` 前。
2. scope/channel 只能从新旧 `files` 行读取，`distilled_documents` 没有这些列。
3. file 侧没有 authority；必须说明“唯一 document candidate + owner/logical hash”如何保持多 authority fail closed。
4. 本轮显式改变了现有 “never repoint already-bound document” 规则，必须同步更新相反注释和 resolver 测试说明。
5. 另有两个“canonical-bound + source file deleted”存量 document，但没有同哈希 active file；本轮机制不会触发，属于 Later。
6. 前端回归应点名 `frontend/src/lib/document-knowledge-file-action.test.ts`。

## 6. 最容易返工的点

1. 没有 SAVEPOINT 却承诺 reconciliation 不阻断 ingest。
2. 自动 rebind 条件漏掉 version-pinned document。
3. 不先决定 `needs_human_review` 是否可人工接受。
4. padding 先编码、后调参导致 crop/hash/golden 连续重写。
5. 回滚路径只有文字，没有可调用的反向 CAS。

## 7. 建议修订顺序

1. 增加 `version_pinned` 硬门及测试。
2. 冻结 SAVEPOINT、锁顺序、单 CAS 的事务契约。
3. 将 `needs_human_review` 纳入人工 review 入口，或明确不关闭 QA；若要关闭原问题，应纳入。
4. 增加贴边 ambiguity。
5. 增加正反共用 CAS 和 admin-only dry-run/apply 脚本。
6. 冻结 padding 常量并补图外文本人工核验。
7. 修正回滚、stale target result、current doc_id 检索范围和具体测试点。

CHANGES REQUIRED
