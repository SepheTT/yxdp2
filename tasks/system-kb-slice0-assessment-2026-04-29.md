# 系统知识库 Slice 0 前置评估

> 日期：2026-04-29  
> 分支：`codex/system-kb-route-a`  
> 对应计划：[system-knowledge-base-tab-plan-2026-04-29.md](./system-knowledge-base-tab-plan-2026-04-29.md)  
> 状态：前置分流已完成；管理员直传免审批已由需求方在本轮路线评审中确认，Slice 1 审计强度降级为 structured log。生产数据统计仍需在灰度/上线前复跑。

## 1. 评估结论摘要

| 项目 | 结论 | 是否阻塞 Slice 1 | 说明 |
|---|---|---:|---|
| 产品/合规：管理员直传是否可跳过 `kb_upload_requests` | 产品路线已确认直传 | 否 | Ryan 在本 Codex 对话 2026-04-29 明确“管理员直传不需要审批”。这不是独立合规签字；如果组织要求正式合规签字，需在合并/上线前补齐，不在代码里假设审批流。 |
| 文件操作审计基础设施 | 当前不存在强审计载体 | 否 | 本仓没有资料库文件操作审计基建；`mcp_audit_log` 是 MCP 工具调用审计，不适合承载系统知识库业务变更审计。本期按最新决策降级为 structured log，不新增表/字段。 |
| Retrieval active 过滤影响 | 默认收口，行为有真实影响 | 否 | 本地库存在非 active 文件及 chunks；本期接受 deleted 文件不再进入 retrieval。`search_kb_hybrid()` 默认强制 PG active/searchable；Qdrant 只按 doc_id 过滤，不加 lifecycle/searchable payload must，避免旧 points 缺字段导致 semantic 分支失踪。 |
| SQLAlchemy metadata 与迁移一致性 | 已补齐 | 否 | `files.department_id` / `library_folders.department_id` 已补 metadata Column，与现有 ALTER TABLE 迁移对齐。 |

## 2. 产品/合规确认

确认项：

- 系统管理员从“系统知识库”Tab 上传全局共享资料，本期允许跳过 `kb_upload_requests`。
- 确认来源：Ryan 在本 Codex 对话 2026-04-29 明确“管理员直传不需要审批”。
- Owner：Ryan/产品负责人负责确认产品边界；如公司流程要求合规签字，则合规负责人在合并/上线前补签。
- Deadline：代码合并或灰度开启前。

分流：

- 如果后续合规要求所有共享资料必须留审批记录，暂停当前直传上线，回到计划评审，改为接入 `kb_upload_requests` 或 auto-approve 记录。
- 代码层面不夹带审批流；当前实现只服务“管理员直传免审批”的路线 A。

## 3. 文件操作审计评估

已检查：

- `backend/app/core/database_pg.py:mcp_audit_log`
- `backend/app/api/v1/audits.py`
- `backend/app/services/audit_service.py`
- `backend/app/services/library_file_service.py`
- `backend/app/services/upload_service.py`

当前事实：

- 本仓现有资料库写操作没有统一的文件操作审计基础设施。
- `mcp_audit_log` 字段是 `audit_id/im_platform/im_user_id/mcp_tool_name/source_skill/params_hash/result_status/error_code/...`，语义是 MCP 工具调用审计。
- `mcp_audit_log` 没有通用 `before_state` / `after_state` JSON payload，也不适合复用为系统知识库业务变更审计表。
- 现有若干 best-effort audit/log 调用不是资料库业务审计，也不满足“业务操作与审计同事务”的强审计要求。

结论：

- 问题不是“现有审计表字段够不够”，而是当前没有文件操作审计基建。
- 在“不新增表/字段”的路线 A 约束下，本期不能实现强同事务 before/after 审计。
- 已按最新需求降低 Slice 1 审计强度：成功写操作、权限拒绝、dedup 命中写 grep-friendly structured log；正式业务审计表延后。

后续分流：

- 若合规要求强审计，单独允许新增 `library_admin_audit` 或等价载体，并作为独立基建 PR 处理。
- 本期系统知识库实现不得夹带新审计表/字段。

## 4. Retrieval Active 过滤影响评估

已检查代码路径：

- `backend/app/services/library_access_service.py`
- `backend/app/retrieval/pg_fts.py`
- `backend/app/retrieval/pg_qdrant_stack.py`
- `backend/app/retrieval/vector_qdrant.py`
- `backend/app/graph/nodes/pre_retrieve_kb.py`
- `backend/app/graph/nodes/retrieve_evidence.py`
- `backend/app/services/general_task_service.py`
- `backend/app/llm/chat_tools.py`
- `backend/app/mcp/tools.py`

代码事实：

- `library_access_service.resolve_readable_doc_ids()` 已通过 active backing file 条件限制 `source_file_id` 对应 `files.lifecycle_status='active'`，并要求 `d.is_searchable = TRUE`。
- `resolve_readable_doc_ids_for_skill()` 会与 enabled `skill_kb_bindings` 求交集，是 Skill retrieval 的主要收口点。
- `pg_fts.search_retrieval_chunks_fts()` 只有 `require_searchable=True` 时才过滤 `retrieval_chunks.lifecycle_status='active'` 与 `is_searchable=TRUE`。
- `pg_qdrant_stack.search_kb_hybrid()` 已把 `require_searchable` 默认值改为 `True`，避免依赖各调用点手动传参。
- `vector_qdrant.search_semantic_remote()` 保留 `require_searchable` 参数用于接口对齐，但本期不添加 `lifecycle_status/is_searchable` payload must 过滤。原因：既有 Qdrant points 可能缺少这两个 payload 字段，Qdrant must 过滤会把缺字段 points 排除，导致旧 semantic 结果整体失踪。
- 新写入 Qdrant payload 仍携带 `lifecycle_status` 与 `is_searchable`，仅作为未来 backfill/重建索引后启用 payload 过滤的预留。

本地数据库抽样统计（非生产）：

| 统计项 | 结果 |
|---|---:|
| 非 active 文件总类目 | `archived user legacy=58`，`deleted system api=32`，`deleted user library_upload=22`，`deleted user chat_upload=4`，`deleted system kb_upload=1`，`deleted system library_upload=1`，`deleted user legacy=1` |
| 非 active 文件且有关联 `kb_documents` | 54 |
| 非 active 文件关联到 `retrieval_chunks` | 54 个 doc，5957 个 chunk |

结论：

- active 过滤不是系统知识库专属变更，会影响所有 KB retrieval 路径。
- 本地数据证明存在非 active 文件仍有关联 chunks，因此该变更有真实行为影响。
- 路线 A 接受该行为：deleted 文件不再进入新检索结果，存量绑定保留但 runtime retrieval silently skip。
- 当前没有证明生产数据同样安全；灰度/上线前需要由运维/DBA 在生产只读环境复跑统计 SQL。若没有 retrieval trace 持久化，以代码审计 + 构造样本回归替代。

## 5. SQLAlchemy Metadata 一致性

已检查：

- `backend/app/core/database_pg.py:files`
- `backend/app/core/database_pg.py:library_folders`
- `backend/app/core/database_pg.py:init_pg_tables()` 中的 `ALTER TABLE`

当前事实：

- `init_pg_tables()` 已执行：
  - `ALTER TABLE files ADD COLUMN IF NOT EXISTS department_id VARCHAR`
  - `ALTER TABLE library_folders ADD COLUMN IF NOT EXISTS department_id VARCHAR`
- metadata 已补：
  - `files.c.department_id`
  - `library_folders.c.department_id`

结论：

- metadata 漂移已修正。
- 本期不删除、不暴露、不读写部门维度；只保持 schema 与 metadata 一致。

## 6. Slice 1 启动结论

Slice 1 可以在以下降级约束下继续：

- 管理员直传免审批已由需求方确认；若组织要求正式合规签字，必须在合并/上线前补齐。
- 审计强度降级为 structured log，不新增审计表/字段，不承诺同事务 before/after 强审计。
- retrieval active 过滤作为全局行为变更处理，目标测试必须覆盖非系统 KB 回归。
- metadata 补齐属于低风险一致性修复，可随实现提交。

不通过分流仍保留：

- 合规否定免审批：暂停直传上线，改审批或 auto-approve 方案。
- 生产统计发现现网依赖非 active 命中：调整 retrieval 策略或增加更细粒度开关。
- 合规要求强审计：拆出审计基建 PR 后再提升审计强度。
