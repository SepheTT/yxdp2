# Claude 开发终审（第 1 轮）

- 日期：2026-08-14
- 模型：Claude Opus
- 权限：只读 `plan`
- 结论：`READY`

## 完整审查结果

我已独立取证复核完毕（只读，未修改任何文件、数据库或运行状态）。

## 阻断问题

**无 P0/P1。**

## 证据分级

**真实 DB / 真实渲染（我自己跑的，非转述）**

- `distilled_documents.doc_b2d9f52d…source_document_id = e93ad130…`（新 canonical），0 个 version；`ede1b96b…=deleted`、`fed2a3a7…=active`，owner/scope/channel/sha 全一致。
- 两条 receipt：`dir_31e85df7…` = `rebound`（old/new source + old/new file + sha 齐全，无文档内容）；`dir_f1fef258…` = `already_bound`。幂等成立。
- 我用 venv 直接调 `resolve_document_knowledge_for_file`：当前文件 `ready / exact_document_count=1`，旧文件 `identity_unproven`；`resolve_current_source_run` = `prun_6caaf54d…` / 466 chunks。
- 我用 `render_pdf_figure_crop` 实渲两条 run：新 run（v2 padded）78575 字节、旧 run（v1）65238 字节，**两条都成功**——等价于 asset route 200，且证明 v1 语义未被改动。我看了两张实图：v1 底部两个节点被切断，v2 完整；padding 只带进半行图注文字，18 个节点文本全部来自图内（我逐条读过）。
- `document_figures`：v2 kind、`source_bbox[366,520,895,872]`→`effective[350,520,911,904]`、18 nodes/18 edges、`needs_human_review/unreviewed/qa_eligible=f`、0 条 review；ambiguities = `decision_branch_label_missing` + `duplicate_node_text`。第 2 页表 `needs_human_review/untrusted`。
- `llm_call_audit`：task=`document_visual_structure_extract_v1`、capability=`vision`、qwen3.6-27b、200、11174ms（非禁用模型）。
- **我实跑了 QA 门禁**：对当前 IR 问流程图路径 → `figure_structure_unavailable`；问表格取值 → `table_structure_untrusted`。两条都 fail closed。
- rollback 脚本：rebound receipt dry-run 返回 `ready`（exit 0）、already_bound receipt `rebound_receipt_required`（exit 2）、缺 `--reverse` 直接拒绝。

**测试证据**：我重跑定向后端 9 个模块 **154 tests OK**；`npm run test:library-document-knowledge` 9 项全过；变更 Python 文件 `py_compile` OK；`git diff --check` 干净。并发用例是真双连接 + `pg_stat_activity.wait_event_type='Lock'` 断言，不是 mock。

**静态推断**：锁序与死锁分析、消费者枚举。

## 六项必查为何闭合

1. **reconciliation 仅在 verified activation**：`activate_parse_run` 是唯一调用点（`canonical_ingest_service.py:556`），位于 `_verify_three_way` 之后、shadow/`ocr_policy_not_configured` 早退之后、`kb_documents` 已 `is_searchable=TRUE` 之后。身份门齐全（`document_distillation_lifecycle_service.py:222-374`）：新 doc active+searchable、旧 file 必须 `deleted`、owner/scope/channel/sha 四项 old↔new 全等、候选恰好一个、`status='active'`、`competing_active` 冲突拒绝。持锁 `FOR UPDATE` 后**再查** version（:349-360），只有 0 version 才走 CAS（:145-160，带 `expected old` + `status='active'`）。**已绑定新 doc 的分支同样持锁重查 version 并返回 `version_pinned`**（:281-299）——这条我专门核了，实现符合要求。SAVEPOINT 包住候选锁/重查/CAS/receipt，`except` 只 `ROLLBACK TO SAVEPOINT`，随后 `record_stage`/`finish_request` 照常执行。
2. **与 `register_version` 的锁序**：`register_version` 先 `get_document(lock=True)`（distilled_documents）再锁 `knowledge_item_collections`；reconciliation 是 kb_documents(canonical) → distilled_documents。我逐条查了全部 7 处 `kb_documents … FOR UPDATE`：`lifecycle:26` 和 `skill_projection:350/505` 锁的都是 `distilled_kb_doc_*` 投影 doc，永远不等于 canonical doc_id；`persist_parse_run` 的 distilled_documents 锁在自己的短事务里立即 commit。无反向获取，无锁环。任意 version 都 `version_pinned`。
3. **crop v1/v2**：v1 走原 bbox，v2 只读持久化 `effective_bbox`，不在读取时重算；未知 kind → `figure_asset_unavailable`（`document_parsed_content_service.py:502-528`）。padding 按各自归一化轴施加，无量纲混用。schema 我实际打印过：`{"minimum":0,"maximum":1000}`。贴边检测阈值 5（`document_visual_structure_service.py:195-204`）语义正确——padding 使原图边缘映射到 crop 坐标约 28，只有真被 crop 切到才触发。越界仍整图 `parse_failed`。
4. **接受门禁**：`GRAPH_REVIEWABLE_STATUSES` 单点定义，五个消费者一致——`graph_qa_eligible`、`review_figure_structure`、`_answer_flow`、`validate_structural_source`、`grounded_extraction/sources.py`。`graph_qa_eligible` 仍强制 `accepted` + 非空 `graph_hash` + `review.graph_hash == figure.graph_hash`。后端 `require_role("admin")` + owner 校验，前端 `user?.role === "admin"`。figure nodes/edges 只落专表，不进 `kb_chunks`（新 run 仍是 466，与加图前一致），所以未复核图文无法从 prose RAG 泄漏。
5. **rollback**：默认 dry-run，`--reverse` 必填，只认 `REQUEST_SUCCESS` + `receipt_matches` 校验过的 activated receipt + `status=="rebound"` + old≠new，apply 前重读当前 binding 必须等于 receipt 的 new source，复用同一 CAS。
6. **未把不可信内容当事实**：见上面两条实跑限制返回。

## Later（不阻断本轮发布）

- `document_distillation_workspace_service.py:472` 仍用 `!= "structured"`，管理员接受 `needs_human_review` 图后，workbench 能力面板仍会报 `figure_structure_unavailable`。方向是**更严**，不产生安全洞，但与抽屉/QA 显示不一致。
- `document_parsed_content_service.py:513-516` 把 padding 常量字面量复制了一份做校验。若将来调 `FIGURE_CROP_PADDING_NORMALIZED`，所有已持久化 v2 figure 的 asset 会静默变 422。最小改法：改成 import 常量，或把 padding profile 编进 kind 字符串。
- `document_distillation_lifecycle_service.py:176` 的 `SAVEPOINT` 语句在 try 之外。实际影响为零（此处失败意味着事务已 abort，activation 本就注定失败），但把它挪进 try 才真正兑现“绝不中断 activation”的措辞。
- rollback 脚本反向前未重查 `distilled_document_versions`。

## 一处事实更正（先存在于 main，与本 diff 无关）

计划 §6.4 验收第 2 条“限定该 doc_id 的检索命中只来自新 active run”**与真实库不符**：`retrieval_chunks` 中该 doc 有 4 个 parse run × 466 = **1864 行全部 `is_searchable=t`**。`activate_parse_run` 只把新 run 翻成 searchable，`_stage_remote_projection` 的清理按注释刻意只回收*同一 run* 的废弃 epoch，全仓库没有任何把旧 active run 取消 searchable 的路径。工作区无提交、`pg_fts.py` 未改动，因此这是 main 上的既有行为，本轮不应算回归，也不阻断——但计划里那句验收结论不能照写。文档知识 `资料来源` 计数走 `resolve_current_source_run`（466，正确），受影响的是通用 KB 检索去重。

其余 8575 全量套件的 89 failures/198 errors 我未逐条排查——我没能把其中任何一条与本 diff 建立调用链，本次改动的调用面（canonical activation、figure crop/review、五处门禁常量、一个新脚本）与你列出的失败域（skill fixtures、PPI docker、registry golden、workbench artifacts、外部模型）不相交。

READY
