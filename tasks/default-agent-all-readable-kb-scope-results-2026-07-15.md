# Default Agent 默认检索全部可读正式 KB — 实现结果

Date: 2026-07-15
Branch: codex/tool-runtime-max-steps-simplified-plan
Base HEAD: 929a78a2
Plan: tasks/default-agent-all-readable-kb-scope-plan-2026-07-15.md

## 实现摘要

给隐藏的 `platform-default-agent-chat` substrate 一个**专属可读 KB 范围解析器**，取代
`skill_kb_bindings` 边界。普通聊天默认检索"用户可读 ∩ 正式来源"的全部 KB 文档；显式引用/显式
kb_scope 时收窄到指定文档；无可读正式 KB 时隐藏 `search_skill_kb` 并保留原 warning。普通 skill
路径完全不变（仍走绑定表）。范围摘要写入 trace 的 `default_agent_kb_scope`（只含 mode/doc_count/
sample titles/excluded reason counts，不落 chunk 原文）。

## 修订记录（Codex review round-1 后，基于 live DB 核实）

前一版结果文档有两处基于 `database_pg.py` 静态定义的错误判断，经 live DB probe 纠正：

1. **`chat_sessions.document_context_json` 列真实存在**（前版误称不存在——只查了 Table 定义，没查 live
   DB/migration）。它由并行 worktree 分支 `skill-authoring-prb-rerun-closeout` 的 `ADD COLUMN
   IF NOT EXISTS` 加入共享 DB；那套 document-distillation 路由代码**未合进本分支**，所以文档会话会
   落到 Default Agent。**关键**：`document_context_json.document_id`（如 `doc_c72b...`）存在
   `distilled_documents`，**不是 `kb_documents.doc_id`**，search_skill_kb 无法定位它。故正确处理
   ≠"收窄到该 doc"，而是**文档会话检测到后不再回落全库检索**（`mode=document_context_session`，
   doc_ids=[] → 隐藏 search_skill_kb），防止"问一篇蒸馏文献退化成全 KB"。列缺失时静默降级（不崩）。
2. **正式 KB 过滤改回 allowlist**（前版用排除清单，理由"legacy 是多数"是凭 schema 默认值臆测，**错**）。
   live DB probe：searchable 中 `library_upload`=63/`api`=32 才是多数且都在 plan allowlist，`legacy`
   只有 1 篇。排除清单会漏放 `harness_stage1_demo`、`user_uploaded_flowchart`、`system_kb_repair`
   等非正式来源。改用 **allowlist**（plan §5.2 原始列表），非 allowlist 的来源按 channel 名计入
   `excluded_reason_counts` 供运维观测/扩列。live probe 复验：admin 默认 scope 46 篇全部正式来源，
   零非正式泄漏；文档会话 mode=document_context_session。

## 与 plan 的其他偏差（尊重真实代码）

3. **`audit_source_context.runtime_file_ids` 是"继承+当前"混合**。直接当收窄信号会让残留会话文件
   悄悄把默认全库缩掉。故生产接线 `runtime_file_ids=None`，只用 `kb_scope`（当前 turn 显式引用）收窄。
   resolver 仍支持 `runtime_file_ids` 参数并单测覆盖，供直调方使用。
4. **`chat_session_id` 已在 `run_ctx.audit_source_context`**，无需给 RunToolContext 加字段。
5. **当前 turn 上传文件（req.file_ids）不进入 KB 收窄**——**有意为之**，遵循现有架构：上传文件作为
   full-text 注入 prompt（chat.py `inject_snapshots`），只有**引用文件**（req.referenced_file_ids）
   的 searchable KB doc 进检索并驱动收窄。若产品要让上传文件也进 KB 检索，是独立增强，不在本次范围。
6. 前端范围展示（plan Task 4 UI 部分）未做——不在本次 6 点实现清单内，trace 元数据已就绪，留后续。

## 关键代码改动

| 文件 | 改动 |
|---|---|
| `backend/app/services/default_agent_kb_scope_service.py` | 新增 resolver：`resolve_default_agent_kb_doc_ids(...)` + **formal-source allowlist** + explicit 收窄 + **document_context 会话检测**（防降级全库） |
| `backend/app/services/deep_agent_tool_runtime_service.py` | Default Agent 分支调 resolver，把 doc_ids 作 `bound_doc_ids` 传给 builder；scope 写入成功/取消/partial trace |
| `backend/app/services/tool_runtime/sandbox_dispatch_context.py` | 新增 `default_agent_kb_scope` 字段 |
| `backend/app/api/v1/chat.py` | Default Agent turn 把当前 turn `referenced_doc_ids` 作 `kb_scope` 传入 |
| `backend/tests/unit/test_default_agent_kb_scope_service.py` | resolver 单测（17，含 allowlist + document-context + 权限） |
| `backend/tests/unit/test_tool_runtime_default_agent_kb_scope.py` | 接线单测（4） |
| `backend/tests/unit/test_default_agent_kb_scope_integration.py` | smoke 集成（6，真 resolver+真 builder+真接线，含文档会话抑制） |
| `backend/tests/unit/test_deep_agent_runtime.py` | 给 fake host conn 补 `fetchall()`（resolver 新增 DB 读） |

## 行为契约

- `mode=all_readable_formal_kb`：无显式上下文、非文档会话 → 用户可读 ∩ **正式来源 allowlist**（library_upload/kb_upload/kb_submission/system_kb_upload/document_distillation/distillation/manual_distillation/seed/codex_db_seed/api）。非 allowlist 来源按 channel 名计入 `excluded_reason_counts`。
- `mode=explicit_docs`：有显式 kb_scope.doc_ids/collection_ids 或 runtime_file_ids → 收窄到其 ∩ readable（显式引用可绕过 allowlist，如引用的 chat_upload doc）。
- `mode=document_context_session`：会话有 `document_context_json`（问蒸馏文献）→ doc_ids=[]，**不回落全库**（该 doc 在 distilled_documents 而非 kb_documents，search_skill_kb 无法定位；隐藏工具）。列缺失时静默降级。
- `mode=no_readable_kb`：无可读正式 KB，或显式范围为空/不可读 → doc_ids=[]，**不静默回落全库**；builder 收 `bound_doc_ids=[]` → 返回 None → 隐藏工具 + `tool_runtime_search_skill_kb_no_readable_docs` warning。
- 权限：resolver 先调 `resolve_readable_doc_ids`（含 kb_tier/visibility + is_searchable + active file），只收窄不越权。

## Live DB 复验（round-1 修复后）

admin 默认 scope 46 篇全部正式来源（library_upload/seed/manual_distillation/kb_upload/distillation/codex_db_seed），零非正式泄漏；withheld: chat_upload=22/harness_stage1_demo=1/user_uploaded_flowchart=1/system_kb_repair=2/not_indexed=1；真实 `distilled_document_set_qa` 会话 → mode=document_context_session。

## 未覆盖风险

- 全库 doc_ids 可能很大 → `search_kb_hybrid(doc_ids=[...])` 的 IN 列表规模；当前依赖检索层承载，后续可做 user-selectable scope。
- 前端未展示范围（trace 已具备数据）。
- 文档会话在本分支只做到"不污染"（隐藏 KB 搜索）；真正"从该蒸馏文献作答"依赖未合并的 document-grounded 服务（worktree 分支）。
- allowlist 需随新正式 channel 手动扩列；未列入者按 channel 名进 excluded_reason_counts 可观测（如出现 `system_kb_repair` 需人工判定是否正式）。
- resolver 覆盖"能检索到该 doc"，不解决"某篇文献投影不全"——后者走文档蒸馏链路。
