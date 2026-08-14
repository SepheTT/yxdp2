# 文档重传关联与流程图裁剪根因修复计划

> 状态：Claude 三轮闭环 `APPROVE`，已冻结并进入开发
> 分支：`codex/document-reupload-visual-repair`
> 日期：2026-08-14
> 当前目标文件：`咽喉反流性疾病诊断与治疗专家共识.pdf`

## 1. 决策摘要

本轮只关闭两个已经由页面、PostgreSQL、模型调用审计和原 PDF 共同证明的根因：

1. 同一用户删除资料库文件后重新上传完全相同的字节，会产生新的 `file_id` 和新的 canonical `kb_documents`；已有 `distilled_documents` 仍精确绑定旧的已删除文件。只读 resolver 因此正确地返回 `identity_unproven`，但系统缺少在新 canonical 解析成功后安全迁移绑定的写路径。
2. MinerU 给出的第 9 页图形 bbox 过紧，生产视觉输入裁掉了流程图最下方节点。qwen3.6-27b 已成功返回 HTTP 200，但两个节点的 crop-relative bbox 超出 `0..1000`，Pydantic 严格校验拒绝整张图，最终持久化为 `parse_failed`、0 节点、0 边、`qa_eligible=false`。

本轮不通过放宽身份校验、在 GET 中写数据、截断模型坐标、忽略结构校验或把未经人工复核的图形直接开放问答来“消除红灯”。

## 2. 当前事实与因果链

### 2.1 当前活动文件和 canonical 解析

- 当前活动 `file_id`：`fed2a3a7-7522-42ef-8cd4-70cca989f387`。
- 当前 canonical `doc_id`：`e93ad130-fe7a-49e5-80a9-65d41f464d28`。
- 当前活动 `parse_run_id`：`prun_ec18e738a2507b1f7f2b0e76b94259cb`。
- `parse_status=success`、`index_status=success`、`is_searchable=true`、`availability_state=ready_with_warnings`。
- 522 个 Document IR block、1 张表、18 个单元格、466 个 PG/Qdrant 检索投影。

这些事实证明基础 ingest、索引和激活成功；不能把问题归类为“文件没有解析”。

### 2.2 重传关联失败

- 新旧文件 SHA256 均为 `d4a8824e05c06085398c0c5b54304e267b9c1b44973421f36cfe7b33d2defa80`。
- 旧 `file_id=ede1b96b-aa69-4b38-b2b0-a9bd9be849eb`，`lifecycle_status=deleted`。
- 旧 canonical `doc_id=cd4e9797-fe55-4299-9810-c8cdf04ed05c`。
- 活跃 workbench document `doc_b2d9f52d1f2432d9022b63e12e6925bd` 的 `source_document_id` 仍为旧 canonical doc。
- 新文件没有 exact document-knowledge binding，只能命中相同内容哈希候选；resolver 按安全契约返回 `identity_unproven`。

因果链：

`软删除保留文档知识` → `重传创建新 file/canonical doc` → `旧 workbench document 仍绑定旧 canonical doc` → `新文件只有 hash candidate` → `identity_unproven` → 页面显示“原文问答：未建立 / 需要核对关联”。

### 2.3 流程图失败

- 视觉路由：`document_visual_structure_extract_v1`，能力 `vision`。
- 实际模型：qwen3.6-27b；HTTP 200；耗时约 10.9 秒。
- MinerU figure bbox：`[366, 520, 895, 872]`，`mineru_normalized_1000`。
- 生产裁图截断最下方右侧流程节点。
- 模型返回的两个节点 bbox 分别为 `[203,997,426,1050]` 和 `[426,997,679,1050]`。
- 当前持久化：`graph_extraction_status=parse_failed`、0 nodes、0 edges、coverage `excluded_with_reason/visual_structure_parse_failed`。
- 第 9 页普通 `kb_chunks` 只有附近正文和图题，没有流程节点及连接关系。

因果链：

`parser figure bbox 过紧` → `按原 bbox 精确裁图` → `节点被裁断` → `模型产生越界 bbox` → `结构 schema 拒绝整个 payload` → `图结构不进入 IR/检索` → `流程图问答不可靠`。

## 3. 冻结目标与完成条件

### 3.1 目标 A：安全收敛同内容重传的文档知识绑定

当且仅当下面事实全部成立时，在新的 canonical parse 已验证并即将激活的同一事务中，把唯一 workbench document 的 `source_document_id` 从旧 canonical doc 迁移到新 canonical doc：

- 新旧文件属于同一 `owner_user_id`、同一 user scope、同一 source channel；
- 新旧文件 SHA256 完全一致；
- 新文件为 `active`，旧文件为 `deleted`；
- workbench document 为 `active`，其 `logical_source_key` 精确等于 `source-file:{SHA256}`；
- workbench document 当前精确绑定旧 canonical doc；
- 候选 workbench document 恰好一个；
- 候选 workbench document 不存在任何 `distilled_document_versions`；有 staged/current/superseded/archived/blocked 任一版本都返回 `version_pinned`，本轮不自动迁移版本锚点；
- 不存在另一份活跃文件已精确拥有该 document；
- 更新使用锁和 compare-and-set，重放幂等。

完成条件：

- 新 canonical parse 失败或未激活时，不改变原绑定；
- 唯一安全候选在 activation 事务内完成 rebind；
- 多候选、存在任意 version、跨 owner、跨 scope、跨 channel、哈希不一致、旧文件仍 active/archived 均 fail closed；
- reconciliation 位于显式 SAVEPOINT 内；任何查询、锁或 CAS 异常只回滚该 SAVEPOINT，绝不回滚已验证的 canonical activation；
- activation receipt 记录 `document_id`、旧/新 `source_document_id`、旧/新 `file_id`、判定结果；不记录文件内容；
- 重复 reprocess 不产生第二次迁移；
- 当前目标文件 reprocess 后，resolver 返回 `ready`，页面不再出现“需要核对关联”。

### 3.2 目标 B：为视觉模型提供完整且可复现的流程图裁图

新生成的 MinerU figure 使用版本化的 padded crop transform，不改变旧 parse run 的裁图语义：

- v1：保留现有 `normalized_1000_to_pdf_page_rect`，严格按旧 bbox 渲染；
- v2：新增版本化 transform，持久化 original bbox、effective crop rect 和 padding；
- padding 使用经当前真实图和边界 fixture 冻结的轴向常量，effective rect 截断到物理页面边界；不混用横纵轴量纲；
- renderer 只读取持久化后的 effective rect，不在读取时重新推导，保证 asset hash 可复现；
- 模型返回坐标仍是相对实际裁图的 `0..1000`，JSON schema 显式携带数值上下界；
- 越界结果继续 fail closed，禁止 clamp 后当作结构事实；
- 返回节点或边 bbox 贴近 crop 边界时追加 `node_touches_crop_edge` / `edge_touches_crop_edge` ambiguity，避免 schema bounds 掩盖截断信号；
- `structured` 和 `needs_human_review` 都允许进入现有人工 review，但 accepted 前始终 `qa_eligible=false`；只有 `structured|needs_human_review + accepted + graph_hash` 才能进入结构问答。

完成条件：

- 当前第 9 页新 parse run 的实际裁图不再截断底部节点；
- exact vision audit 为 HTTP 200；
- figure 不再是 `parse_failed`，并持久化非零 nodes/edges；
- 图形在人工接受前仍 `qa_eligible=false`；
- `needs_human_review` 可在 drawer 中查看节点/边并执行接受/拒绝，接受后才 `qa_eligible=true`；
- 人工核对确认节点文字全部来自图内，未把 padding 带入的邻近正文或图注当作节点；
- v1 fixture 的图片字节/hash 不因新代码改变；
- 普通图片或无法可靠读取的图仍保持 `unsupported` 或 `parse_failed`，不会伪造流程结构。

## 4. 范围

### Now

1. 在 canonical activation 内增加受锁保护、唯一候选、CAS 的重传绑定 reconciliation。
2. 在 Document IR figure contract 中加入版本化 padded crop transform。
3. 让 figure renderer 同时支持 v1 和 v2，旧 parse run 继续按 v1 渲染。
4. 把 `0..1000` 坐标约束放进发给模型的 JSON schema，同时保留服务端校验。
5. 将 figure review 入口从仅 `structured` 安全扩展为 `structured|needs_human_review`，继续要求人工 accepted 才可问答。
6. 增加正反共用的 source-document CAS primitive 和 admin-only 本地 dry-run/apply 脚本，作为可执行回滚路径。
7. 增加单测、PG 集成覆盖和当前真实 PDF 的本机验收。
8. 通过当前文件的一次正式 `reprocess` 触发新 parse 和安全 reconciliation；不手工修改 pointer，不直接改数据库。

### Later

1. 通用图形检测器对多图、跨页图、统计图的自适应 crop 研究。
2. 将安全重传 lineage 做成管理员可视化审计页面。
3. 对已有全库历史 duplicate lineage 做批量 dry-run 报告。
   - `doc_a66944fd21c2c4ebd42cf3c220f42d15`（口服抗栓药物相关消化道损伤防治专家共识）和 `doc_9f3de6bf77a9e3832ac81cb554e82b30`（质子泵抑制剂临床应用指导原则）当前也绑定 deleted source file，但没有同哈希 active file，因此本轮 verified-activation reconciliation 不会触发，也不宣称修复。

### Not needed

1. 修改表格抽取、表格矩阵 review 或第 2 页表格状态。
2. 修改 LangExtract、AnyDoc 或目标整理算法。
3. 取消人工图结构 review gate。
4. 新增数据库表、消息队列或第三方服务。
5. 自动合并多个 document-knowledge 候选。
6. 自动迁移已经存在的 distilled versions、target results 或 pinned chat context。

## 5. 设计与实现任务

### T1. 版本化 padded crop contract

涉及：

- `backend/app/services/document_distillation_ir_service.py`
- `backend/app/services/document_parsed_content_service.py`
- `backend/app/services/document_visual_structure_service.py`

设计：

1. 新 figure 默认写入 v2 transform，例如：

   ```json
   {
     "kind": "normalized_1000_to_pdf_page_rect_padded_v1",
     "source_extent": [1000, 1000],
     "source_bbox": [366, 520, 895, 872],
     "effective_bbox": [350, 520, 911, 904],
     "padding_normalized": {"left": 16, "top": 0, "right": 16, "bottom": 32},
     "node_bbox_space": "crop_normalized_1000"
   }
   ```

2. 本轮冻结轴向常量为 `left=16, top=0, right=16, bottom=32`。当前真实 probe 已证明截断发生在底部，预计至少需要约 18 个 page-normalized unit；`bottom=32` 留有余量，`top=0` 避免 Claude probe 已观察到的上方正文混入，左右 16 只给边框留安全区。通用自适应算法留在 Later。
3. `effective_bbox` 在写 IR 时完成页面边界 clamp；读取时不重新计算。
4. renderer 对 v1 使用原 bbox，对 v2 使用 `effective_bbox`；未知 kind fail closed。
5. 模型 context 只发送 `effective_bbox`、`crop_transform` 和 `image_coordinate_space=crop_normalized_1000`，不再并列发送会与返回坐标混淆的原 page bbox。
6. receipt 保留 crop transform、asset hash、模型和 prompt hash，以便复现；node/edge bbox 语义由 `node_bbox_space` 明确为 crop-relative。

失败语义：

- transform 缺字段、非有限数、非法范围、空 rect：`figure_asset_unavailable`；
- 模型越界、空图、悬空边：维持 `parse_failed/qa_eligible=false`；
- 不做坐标截断或默认补边。

### T2. 在 schema 中表达坐标上下界

涉及：

- `backend/app/services/document_visual_structure_service.py`

设计：

1. 用带 `ge=0`、`le=1000` 的坐标类型构成 4 元 bbox，使 `model_json_schema()` 明确输出 bounds。
2. 继续校验 `x0 < x1`、`y0 < y1`。
3. 在 `_normalize_graph()` 对 node bbox 和 edge `source_bbox` 做贴边检测：任一坐标 `<=5` 或 `>=995` 时追加对应 ambiguity；保留 payload，但状态只能是 `needs_human_review`。
4. 不改变节点/边数量上限和现有 graph validation。

### T3. 激活时安全 reconciliation

涉及：

- `backend/app/services/document_distillation_lifecycle_service.py`
- `backend/app/services/canonical_ingest_service.py`
- `backend/app/services/document_ingest_request_service.py`（仅当 receipt 合同需要）

设计：

1. 新增纯 CAS primitive：`rebind_source_document(document_id, expected_source_document_id, new_source_document_id)`。正向 reconciliation 和反向 rollback 共用它；primitive 不 commit。
2. 候选只读查询以 `distilled_documents.owner_user_id + logical_source_key + active status` 为第一层；scope/channel/hash/lifecycle 从新旧 `kb_documents → files` 读取，因为 `distilled_documents` 不包含 scope/channel。
3. file 侧没有 `source_authority` 可比较。多 authority 仍由 `(owner_user_id, source_authority, logical_source_key)` 唯一约束产生多个 document candidate，并由“候选必须恰好一个”fail closed；不得按任一 authority 猜选。
4. 候选 document 若存在任意 `distilled_document_versions`，返回 `version_pinned`；本轮不改 `_source_for_version`、pinned context 或历史 evidence anchor。
5. activation 已锁定目标 canonical doc。只读预判只缩小候选，不能作为最终 version gate。写阶段建立 SAVEPOINT，先 `SELECT source_document_id FROM distilled_documents WHERE document_id=%s FOR UPDATE` 锁定唯一候选 document；持锁后用第二条语句重新查询 `distilled_document_versions`。存在任意 version 时回滚/释放 SAVEPOINT 并返回 `version_pinned`；只有持锁重查仍为 0 才执行下面的 CAS。不得只在 CAS WHERE 中加入 `NOT EXISTS` 代替持锁重查。
6. 唯一安全候选执行 CAS：

   ```sql
   UPDATE distilled_documents
      SET source_document_id=:new_doc, updated_at=:now
    WHERE document_id=:document
      AND source_document_id=:old_doc
      AND status='active'
   ```

7. SAVEPOINT 覆盖候选 document 行锁、持锁 version 重查、CAS 和 receipt 组装；任一异常执行 `ROLLBACK TO SAVEPOINT` 并返回 `error_isolated`，随后继续 canonical activated `record_stage` 和 `finish_request`。可选 reconciliation 绝不把 ingest 变为 failed。
8. helper 返回结构化 receipt：`rebound | already_bound | no_candidate | ambiguous | version_pinned | identity_mismatch | active_owner_conflict | cas_lost | error_isolated`。
9. 调用点固定在 `activate_parse_run()` 已更新目标 `kb_documents` 为 searchable 之后、activated `record_stage` 之前、`finish_request` 之前。`record_stage` 既有对 `kb_documents.current_ingest_request_id` 的附带 UPDATE 在 pointer 已清空时不会命中，但 request receipt 本身仍必须持久化；本轮不顺带改变该既有行为。
10. activated stage outputs 增加 `document_knowledge_reconciliation` receipt；整个事务由现有 caller commit。
11. rebind 只在新投影已 verified、目标 doc 已切到 searchable 的 activation 事务内发生；此前失败或 shadow mode 不执行。
12. 这是对既有 “never repoint already-bound document” 的受限规则变更。实现必须同步更新 `create_document()` 相邻注释和 `test_identity_already_owned_by_another_file_is_unproven` 的说明：read-only/hash-only resolver 仍绝不 repoint，只有 verified activation 的受限 reconciliation 可以。

### T4. UI/API 语义回归

不增加新的入口按钮。现有页面由 resolver 和 availability projection 自动收敛，并扩展既有图结构复核按钮的允许状态：

- activation 前允许暂时显示处理中/需核对；
- activation 后 exact binding 建立，`/files/{id}/references` 返回 `ready`；
- 文件详情显示原文问答可用；
- `review_figure_structure()`、`graph_qa_eligible()`、结构 QA adapter、`grounded_extraction/sources.py` 和 `DocumentParsedContentDrawer` 一致允许已接受的 `structured|needs_human_review`；`parse_failed|unsupported` 仍不可 review；
- 图形仍显示“待结构复核”，不能因 source QA 可用而绕过 figure gate；只有 exact graph hash 的 admin accepted review 才使 QA eligible。

新增管理员本地回滚脚本 `scripts/dev/rebind-document-source.py`：

- 默认 dry-run，必须显式 `--apply`；
- 输入为 `--ingest-request-id --reverse`，只从 activated receipt 读取 exact document/old/new source IDs，不接受模糊 hash 候选；
- apply 前重读当前 binding，调用同一个 CAS primitive；当前值不是 receipt 的 new source 时拒绝；
- 输出不含文档内容，只含 IDs、哈希和结果；不新增 HTTP API 或页面。

### T5. 当前文件正式 reprocess

1. 使用现有 `POST /api/v1/library/files/{file_id}/reprocess`，指定 `mineru_table_first`。
2. 不清理 `active_job_id`，不手改 `active_parse_run_id`，不删除旧 parse run。
3. 等待 ingest request 到 `success/activated`。
4. 读取新 active run 的 Document IR、PG/Qdrant 投影、figure nodes/edges、visual audit 和 reconciliation receipt。
5. 浏览器核验 `/library` 当前文件详情和 parsed-content drawer。
6. 不代替临床人员点击“接受图结构”；工程验收只证明结构可审阅且问答门禁正确。
7. reprocess 会生成新的 `(parse_run_id, figure_id)`，旧 run 的人工 figure review 不自动继承；当前目标文件没有 review。该行为在 UI/验收中明确展示，禁止按 bbox/hash 自动迁移人工决定。

## 6. 测试矩阵

### 6.1 Crop contract 单测

- v1 transform 继续精确使用原 bbox；fixture bytes/hash 不变。
- v2 transform 生成确定的 padding/effective bbox。
- 靠近页面四边时正确 clamp。
- 非法/未知 transform fail closed。
- v2 render 的图片尺寸大于原精确 crop，且相同输入 hash 稳定。
- schema 中 coordinate items 含 `minimum=0`、`maximum=1000`。
- 模型仍返回越界时整图 `parse_failed`，不产生 nodes/edges。
- node/edge bbox 贴边时保留 graph，但状态为 `needs_human_review` 且 ambiguity 可见。
- `structured` 与 `needs_human_review` 均可提交 exact-hash review；accepted 前均不可 QA，accepted 后可 QA；`parse_failed/unsupported` 始终拒绝 review。

### 6.2 Reconciliation 单测/PG 集成

- 唯一同 owner/scope/channel/hash、旧 deleted、新 active：成功 rebind。
- 新 parse 未激活或 shadow：不 rebind。
- 旧文件 active 或 archived：不 rebind。
- owner/scope/channel/hash 任一不一致：不 rebind。
- 两个 workbench candidates：`ambiguous`，不更新。
- 有 current version：`version_pinned`，不更新。
- 只有 staged version：`version_pinned`，不更新。
- 并发用例：锁外预判读到 0 version 后，另一事务 `register_version` 并提交；reconciliation 必须等待 document 行锁、持锁重查后返回 `version_pinned`，`source_document_id` 保持旧值。
- 另一活跃文件已经 exact bind：不更新。
- CAS 竞争丢失：`cas_lost`，不覆盖新值。
- 已绑定新 doc：`already_bound`，重复激活幂等。
- activated stage receipt 含 rebind 结果且不含文档内容。
- reconciliation SQL 异常在 SAVEPOINT 内回滚，canonical activation/request 仍成功并记录 `error_isolated`。
- 反向脚本默认 dry-run；只有 exact receipt + 当前 binding 匹配时 `--apply --reverse` 成功，重复/漂移均拒绝。

### 6.3 现有回归

- `backend.tests.unit.test_document_visual_structure_service`
- `backend.tests.unit.test_document_parsed_content_service`
- `backend.tests.unit.test_document_knowledge_file_resolver`
- `backend.tests.unit.test_library_lifecycle_document_knowledge_isolation`
- canonical ingest activation/request tests
- `frontend/src/lib/document-knowledge-file-action.test.ts`
- `frontend/src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx`
- `frontend/src/components/library/DocumentParsedContentDrawer` 对应 DOM test
- `git diff --check`

### 6.4 真实文件验收

必须同时满足：

1. 新 `active_parse_run_id == latest_parse_run_id`。
2. ingest request `success/activated`，PG/Qdrant 当前 `doc_id` 范围内的新 run 数量一致，限定该 `doc_id` 的检索命中只来自新 active run；旧 deleted file 的 canonical doc 保留不等于当前 doc 检索串线。
3. 第 9 页 crop 无截断；visual audit HTTP 200。
4. figure nodes/edges 均非零，`graph_extraction_status != parse_failed`。
5. 未人工接受前 `qa_eligible=false`。
6. `distilled_documents.source_document_id` 指向当前 canonical doc，旧文件仍 `deleted`。
7. `/files/{id}/references` 为 `ready`，`/library` 不再显示“需要核对关联”。
8. 第 2 页表格仍明确显示 `untrusted/needs_human_review`；本轮不伪装它已修复。
9. activated receipt 实际包含 `rebound` 的旧/新 source identity；第二次正式 reprocess 返回 `already_bound` 且不重复改绑。
10. 图结构节点文本逐项核对，没有把 padded crop 带入的邻近正文/图注变成节点。
11. 若文档已有 target result，source anchor 变化后显示 `source_anchor_changed/stale` 是预期安全失效，不得静默沿用；当前目标文件没有则记录为“不适用”。

当前目标 `doc_b2d9f52d1f2432d9022b63e12e6925bd` 已只读核对为 0 个 distilled version、0 个 target result，因此满足本轮自动 rebind 的 version gate；此现状必须在真实 reprocess 前再次读取，若已变化则停止并返回 `version_pinned`。

## 7. 失败恢复、并发与回滚

### 7.1 失败恢复

- 视觉子阶段失败继续降级为 warning，不中断正文和索引激活。
- 新 canonical parse 未通过 verification 时，旧 source binding 保持不变。
- reconciliation no-op 或 ambiguous 不阻断 ingest；receipt 保留原因，页面继续 fail closed。
- reconciliation 自身发生 SQL/lock 错误时只回滚 SAVEPOINT，receipt=`error_isolated`，canonical activation 继续完成。
- worker 重试同一 request 时，CAS/already-bound 保证幂等。

### 7.2 并发

- 沿用 ingest lease `(owner_token, epoch)` 和目标 `kb_documents FOR UPDATE`。
- 锁外候选查询只用于缩小范围；最终 gate 在 SAVEPOINT 内显式锁目标 `distilled_documents` 行并持锁重查 versions，随后同一事务 CAS。不额外锁新旧 files/KB docs。
- 固定锁顺序为：既有 activation 先锁目标 `kb_documents`，之后锁目标 `distilled_documents`；不得反向获取或同时锁旧 canonical doc。`register_version` 只锁 `distilled_documents`，因此不会形成反向获取目标 canonical `kb_documents` 的锁环。
- CAS 的 expected old source 防止并发人工/其他任务已经改绑后被覆盖。
- 不在 read-only resolver、文件列表或 GET references 中执行修复。

### 7.3 回滚

- v1 parse run 和旧 canonical doc/file 均保留，不删除旧投影。
- 旧代码不能读取新的 v2 transform kind。发布回滚顺序必须是：先用现有 parse-run rollback 把当前 canonical doc 指针恢复到保留的 v1 run；再用 `scripts/dev/rebind-document-source.py --ingest-request-id <id> --reverse --apply` 调用共用 CAS 把 source binding 恢复到 receipt 的 old source；验证 resolver/asset；最后才回滚代码。
- 如果未先切回 v1 就回滚代码，v2 figure asset 会返回 422；此限制必须写进交付说明，不能声称向后兼容。
- source binding 的正反操作都必须使用 exact receipt、相同 CAS 和当前值校验，禁止手工 SQL。
- 本轮不实现通用管理员 rollback UI。
- rebind 后既有 target result 因 source anchor 变化而 stale 是预期安全行为；本轮不自动迁移或重新发布它们。

## 8. 观测与安全

- 日志只记录 ID、状态和哈希，不记录 PDF 内容、模型原始图片或 API key。
- LLM audit 必须继续记录 exact task、capability、provider/model、HTTP status、elapsed、asset hash。
- activated receipt 是 rebind 的持久审计证据。
- 跨 owner、跨 scope、跨 source channel、多个候选永不自动选择。
- 不修改外部传输授权；沿用 `external_authorized` 和 exact vision route。
- 不选择或保留被禁止的模型/provider。

## 9. 开发顺序

1. 先写 crop-transform 和 reconciliation 的失败/边界测试。
2. 实现 v2 transform 及双版本 renderer。
3. 实现 bounded coordinate schema。
4. 实现 activation reconciliation 与 receipt。
5. 跑聚焦单测和 PG 集成。
6. 跑相关全量回归与 frontend DOM tests。
7. 重启/确认本地 stack，执行当前文件正式 reprocess。
8. 核对 DB、模型 audit、PG/Qdrant、browser。
9. Claude 对实际 diff、测试与真实运行证据做严格复审；只修复阻断本轮目标的问题，直到 `APPROVE/READY`。

## 10. Claude 评审门槛

Claude 必须独立读取当前代码、计划、相关测试和 Git 状态，不接受本计划中的事实作为无条件断言。评审必须回答：

1. padded crop 是否真正保留旧 run 的 asset 可复现性；
2. reconciliation 是否只在新 canonical source 可服务后发生；
3. 身份条件、锁、CAS、幂等和多候选 fail-closed 是否闭环；
4. rebind 是否会破坏已有 target result/version/evidence；
5. warning 与 QA gate 是否仍阻止未经复核的图结构进入问答；
6. 真实文件验收是否足以证明修复而不是只证明模型返回 200；
7. 回滚是否可执行而非文字承诺。

计划只有在 Claude 明确输出 `APPROVE` 后才能进入生产代码实现。

## 11. Claude 首轮问题关闭表

首轮原始评审保存在 `tasks/document-reupload-visual-structure-root-fix-plan-2026-08-14.claude-review-1.md`。

| Finding | v2 处理 |
|---|---|
| P0-1 versions 被 rebind 破坏 | 增加“任意 version 即 `version_pinned`”硬门及 current/staged 用例 |
| P0-2 reconciliation 异常回滚 ingest | SAVEPOINT 隔离；只读预判 + 单 CAS；`error_isolated` 后继续 activation |
| P1-1 `needs_human_review` 无 review 路径 | 纳入现有 exact-hash admin review；accepted 前仍不可 QA |
| P1-2 schema bounds 掩盖截断 | 增加 node/edge 贴边 ambiguity，强制 needs review |
| P1-3 无可执行反向回滚 | 正反共用 CAS + receipt 驱动的 admin-only dry-run/apply 脚本 |
| P1-4 旧代码不能读取 v2 | 改为明确的 pointer/binding/data-first 回滚顺序，不再声称兼容 |

Claude 第二轮 closure-only 复审保存在 `tasks/document-reupload-visual-structure-root-fix-plan-2026-08-14.claude-review-2.md`。首轮 6 项均为 `CLOSED`，但新增 `NEW-P1-1`：锁外 version 预判可被并发 `register_version` 穿透。v3 已把最终 version gate 移入 SAVEPOINT：锁 document 行、持锁重查 version、再 CAS，并增加真实并发用例；同时修正 `source-file:{SHA256}` 与 grounded extraction 第五道门。

Claude 最终 closure-only 复审只重新判断 `NEW-P1-1` 和 v3 直接引入的回归；不得借复审扩大本轮范围。只有结论为 `APPROVE` 才进入实现。

最终复审保存在 `tasks/document-reupload-visual-structure-root-fix-plan-2026-08-14.claude-review-3.md`：`NEW-P1-1`、`PREC-1`、`PREC-2` 均为 `CLOSED`，结论 `APPROVE`。开发范围以本 v3 为准。
