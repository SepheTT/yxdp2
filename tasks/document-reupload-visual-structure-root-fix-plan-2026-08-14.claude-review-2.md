# Claude closure-only 复审（第二轮）

> 评审对象：计划 v2 + 首轮评审
> 方式：Claude Code Opus，`xhigh`，只读，无 Bash
> 结论：`CHANGES REQUIRED`

## 已关闭

| Finding | 状态 | 关闭证据 |
|---|---|---|
| P0-1 versions 被 rebind 破坏 | CLOSED | 计划新增任意 version 即 `version_pinned` 的硬门、current/staged 测试和真实 reprocess 前复核 |
| P0-2 optional reconciliation 回滚 ingest | CLOSED | 计划新增 SAVEPOINT、单 CAS、`error_isolated`、固定 activation 插入点和异常测试 |
| P1-1 `needs_human_review` 无 review 路径 | CLOSED | 计划要求 backend contract、parsed-content service、QA adapter 和 frontend drawer 一致允许 exact-hash review |
| P1-2 schema bounds 掩盖截断 | CLOSED | 计划新增 node/edge 贴边 ambiguity，任一 ambiguity 强制 `needs_human_review` |
| P1-3 无反向回滚 | CLOSED | 计划新增正反共用 CAS primitive 和 receipt 驱动的 admin-only dry-run/apply 脚本 |
| P1-4 旧代码不识别 v2 | CLOSED | 计划改为 pointer → binding → code 的 data-first 回滚顺序，不再声称兼容 |

## 新发现（P1）

### NEW-P1-1：version gate 存在 TOCTOU

问题：计划 v2 把 version 检查放在“不加行锁”的只读预判中，CAS 的 WHERE 只有 `document_id/source_document_id/status`，不能保证检查与改绑原子。

真实并发对手：`register_version()` 先通过 `get_document(..., lock=True)` 锁定同一 `distilled_documents` 行，再插入 staged version。可能出现：

1. reconciliation 预读 0 version；
2. 另一事务注册 version 并持有/释放行锁；
3. reconciliation CAS 等待后继续，WHERE 仍成立；
4. 已注册 version 立即失去旧 canonical parse 回读路径。

仅把 `NOT EXISTS(version)` 放入 UPDATE 也不够，因为 PostgreSQL READ COMMITTED 的 EvalPlanQual 对其他表子查询可能仍使用原快照。

最小修正：

1. SAVEPOINT 后先 `SELECT source_document_id FROM distilled_documents WHERE document_id=%s FOR UPDATE`；
2. 持锁状态下另起一条语句重查 `distilled_document_versions`；
3. 存在任意 version 时 rollback/release savepoint 并返回 `version_pinned`；
4. 否则执行 CAS；
5. 增加“预读为 0、CAS 前并发 register_version 提交”的 PG 并发用例，必须得到 `version_pinned` 且 binding 不变。

代码证据：

- `backend/app/services/document_distillation_lifecycle_service.py:155,176,201-212`
- `backend/app/services/document_distillation_lifecycle_service.py:434-440`

## 非阻断精度修正

1. 生产 `logical_source_key` 是 `source-file:{sha256}`，不是裸 SHA256；计划必须按真实格式写，否则永远 no candidate。
2. `backend/app/services/grounded_extraction/sources.py` 还有第五道 `graph_extraction_status == structured` 门；接受后的 `needs_human_review` 也必须纳入，否则 grounded extraction 与 source QA 行为不一致。

CHANGES REQUIRED
