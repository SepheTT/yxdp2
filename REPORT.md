# 局部表格修复落库

分支为 `fix/local-table-target-parse`，基线为 `origin/main` 的 `5d5271a5d`（已含 #1673）。

确认接口把旧解析 ID 同时写进了底稿字段和目标字段。worker 创建新解析后写回目标字段，触发身份冲突，导致请求在 `request_created` 失败。局部表格确认现在沿用原候选表格修复的语义，排队时目标解析留空，由 worker 回填新 ID。底稿解析、底稿投影和身份校验照常生效。

## 落库字段逐项对照

| 字段 | 对照结果 |
| --- | --- |
| `target_parse_run_id` | [原候选表格确认](backend/app/services/document_structure_repair_service.py#L496)不传目标。[局部确认](backend/app/services/document_local_table_repair.py#L603)移除了误传的旧 ID。两条路径都在[创建新解析时](backend/app/services/canonical_ingest_service.py#L3536)由 worker 回填。 |
| `expected_old_active_parse_run_id`、`expected_old_active_retrieval_projection_id` | 两条路径都用同一[请求服务](backend/app/services/document_ingest_request_service.py#L110)锁定读写旧活跃指针。局部确认还会传入预览绑定的旧指针对，落库前核对它们仍有效。 |
| `source_document_id`、`source_file_id`、`source_file_sha256`、`base_parse_run_id`、`base_document_ir_hash`、`raw_artifact_hash` | 原分支从候选和原件绑定，局部分支从预览底稿绑定。真实 worker 读回修复记录、原件和底稿后核对。 |
| `repair_id`、`source_item_id`、`source_blocks_json`、`candidate_hash`、`repair_kind`、`repair_payload_json`、`source_span_receipts_json`、`repair_hash`、`created_by`、`created_at` | 均写同一修复记录表。原分支记录解析器候选及其文本或图像确认凭证。局部分支记录人工编辑，使用内容派生 ID、空候选块列表及裁图确认凭证。两份实物在 worker 中通过了[局部记录校验](backend/app/services/document_local_table_repair.py#L518)，并读回了新表、原始解析产物和覆盖账本。 |
| `operation_kind`、`structure_repair_id`、`queue_job_id`、`created_by`、状态与阶段凭证 | 两条路径走同一入队和状态机。局部使用自己的任务名前缀，重试沿用原确认人。实测从隔离 Redis 读到真实任务参数，成功后重复确认返回同一请求。 |
| `requested_identity_hash`、三个细分身份哈希、`target_structure_annotation_id`、`target_projection_id` | 确认时沿用相同初值。worker 按阶段记录解析、结构标注及投影身份，激活前用真实文件、PG 和投影读回再次核对。两份成功回放的三个目标 ID 均已写入。 |

未发现第二处错写落库字段。恒格列净的冻结底稿有一项与当前规则不同的检索证据，详见实物回放。

## 隔离 PostgreSQL 回放

从原排练导入两份冻结文档与产物。修前逐字段核对两份确认请求的编辑、底稿及哈希。两条请求均 HTTP 202，PG 中目标已被误填为旧解析，worker 均报 `request_identity_conflict:<request_id>:target_parse_run_id`（对外 `index_failed`），活跃指针仍指向原版。[原排练报告](/Users/ryan/.yxdp2/ops/page-repair-v3-20261216/table-rehearsal/REPORT.md)

| 样本 | 修后结果 |
| --- | --- |
| 阿比特龙表 4 挂注 | 原请求直接通过。PG 确认时目标为 `NULL`，worker 写入新解析并激活。原表 ID 保留，表脚注落库，新投影 336 条 PG 可检索证据。 |
| 恒格列净表 5 建表 | 原请求在旧冻结投影上走到 `verified`，被 `local_table_unaffected_evidence_changed` 拦下，活跃指针未切换。在隔离库按当前规则刷新底稿投影，复用原解析 ID，再以同一份编辑重新预览、确认。新解析及投影成功激活，PG 读回 24 行 × 6 列、119 个单元格及 391 条可检索证据。 |

恒格列净旧投影的 367 条证据中有一条第 1 页二维码 OCR 自述。当前主干规则（`e9c93c64e`）将该单元标为 `projection_policy_parser_self_description` 并排除，刷新后的底稿投影有 366 条证据。原始解析中的该单元仍在。对历史底稿继续使用现有的证据校验，当前规则生成的底稿可正常处理同一份修复编辑。

回放使用真实 HTTP 路由、隔离 Redis 中的 ARQ 任务、worker 入口、PG 及文件产物读回。Qdrant 未启用，检索写入核对范围是 PG。全程复用已有 OCR 产物，模型调用 0。本机知识库未写入，服务未重启，未接触两台测试机。

## 回归验证

- 新增真实 PG 集成测试，覆盖 HTTP 预览与确认、Redis 入队、worker、激活读回和重复确认。合成原件的初始 OCR 使用固定数据，修复过程走实际代码。加载基线的确认实现时，该测试按预期因 `target_parse_run_id` 冲突失败。改动后通过。[回归测试](backend/tests/integration/test_local_table_repair_pg.py#L49) · [修前日志](/tmp/ltparse-pg.RXkKyZ/pg-red.log) · [修后日志](/tmp/ltparse-pg.RXkKyZ/pg-test.log)
- 局部表格、原候选表格、页文字修复、canonical ingest、worker 请求和新增 PG 集成测试合计 82 项全部通过。[相关测试日志](/tmp/ltparse-pg.RXkKyZ/related.log)
- 两份原样回放及刷新底稿后的复测均保留日志。[原样修前](/tmp/ltparse-pg.RXkKyZ/rehearsal-before.log) · [原样修后](/tmp/ltparse-pg.RXkKyZ/rehearsal-after.log) · [刷新后](/tmp/ltparse-pg.RXkKyZ/rehearsal-refreshed.log)
