# 系统知识库 Tab 开发计划

> 创建日期：2026-04-29  
> 最近修订：2026-04-29  
> 状态：路线 A，轻量优先；需求方已确认管理员直传不需要审批，Slice 1 审计强度降级为 structured log  
> 目标：在资料库中新增“系统知识库”Tab，让系统管理员维护全局共享基础资料，减少用户重复上传。

## 修订记录 2026-04-29

本次修订确认采用路线 A，先做轻量闭环，不做部门级共享和强引用阻断。

继续修订补充：

- `lifecycle_status='active'` retrieval 过滤明确为全局 KB retrieval 行为变更，必须先做影响评估，并优先收口到共享可读文档解析层。
- dedup 命中统一为成功响应：`200 OK` + `dedup_hit=true`，不抛 `409`。
- 操作审计先做载体评估；业务变更审计与权限拒绝/security log 分层。
- 需求方已确认系统管理员直传不需要审批，跳过 `kb_upload_requests`；若组织仍要求正式合规签字，必须在合并/上线前补齐。
- Slice 1 审计强度按最新决策降低：本期不新增审计表/字段，不要求同事务 before/after 强审计，先写 grep-friendly structured log。
- 测试计划与 Slice 验收绑定，避免后置补测。

5 条决策：

| # | 决策 | 选定 |
|---:|---|---|
| 1 | 角色范围 | 仅系统管理员写权限；部门管理员、部门级共享、`is_department_head` 全部砍掉。`department_id` 字段只保留 schema 预留，本期 UI 不暴露，服务层不读不写部门维度。 |
| 2 | 删除策略 | 只做 soft delete；统一使用 `lifecycle_status='deleted'`，前端文案一律叫“删除”。不做引用扫描、不做强约束、不做引用阻断专用 409。 |
| 3 | 使用方入口 | 与 Tab 同步上线：Chat 文件选择器、Skill 编辑器 KB 绑定弹窗、Review 资料选择器三处联动。 |
| 4 | 上线策略 | 必须有 feature flag、灰度、错误码契约和 kill switch。 |
| 5 | Phase 切分 | 按 slice 切，不按 layer 切；每个 slice 独立可上线、可回滚。 |

旧到新映射：

| 旧章节 | 新章节 | 处理 |
|---|---|---|
| 旧 §3.2 部门管理员上传 | 新 §3.2 | 删除部门分支，仅保留全局共享归属 |
| 旧 §3.3 权限矩阵 | 新 §3.3 | 简化为普通用户 / 系统管理员两列 |
| 旧 §4.1 权限辅助 | 新 §4.1 | 删除部门相关函数，仅保留 admin/global 判断 |
| 旧 §4.3 文件夹接口 | 新 §4.3 | 删除部门文件夹与后端虚拟根 |
| 旧 §4.4 上传接口 | 新 §4.4 | 删除 `department` target 与 `department_id` 表单 |
| 旧 §4.5 删除强约束 | 新 §4.5 | 降级为 soft delete 一致化 |
| 旧 §4.6 检索可见性 | 新 §4.6 | 聚焦 active 过滤 |
| 新增 | 新 §4.7 | 使用方入口联动 |
| 新增 | 新 §4.8 | deleted 对存量绑定的容忍策略 |
| 新增 | 新 §4.9 | 操作审计 |
| 旧 §5 前端计划 | 新 §5 | 删除部门 UI、第二状态按钮和目标选择 |
| 旧 §6.3 去重策略 | 新 §6.3 | 简化为系统知识库全局去重 |
| 旧 §7 测试计划 | 新 §7 | 删除部门与强约束 case，补矩阵/e2e/flag/dedup |
| 旧 §8 Phase | 新 §8 | 重写为 Slice 1-4 |
| 旧 §9 风险 | 新 §9 | 删除部门相关风险，保留轻量路线风险 |
| 新增 | 新 §11 | 上线策略 |
| 新增 | 新 §12 | 错误码契约 |

## 1. 需求摘要

当前资料库有三个 Tab：

- 我的文件
- 对话附件
- AI 生成

新增第四个 Tab：

- 系统知识库

路线 A 的产品语义：

- 所有已登录用户最终都能看到该 Tab。
- 普通用户只能浏览、预览、下载、引用可见文件。
- 只有系统管理员能上传、删除、重命名、移动、重新处理系统知识库文件。
- 系统管理员上传的系统知识库文件对所有用户可见。
- 删除只做 soft delete：文件不再出现在列表、选择器和新检索结果中，但物理记录保留。
- 本期不做部门级共享、不做部门管理员写权限、不做引用阻断删除。

## 2. 当前代码基础

已有能力：

- `files` 已有 `visibility_scope`、`owner_user_id`、`folder_id`、`source_channel`、`lifecycle_status`，并已有 `department_id` 迁移预留。
- `library_folders` 已有 `visibility_scope`、`owner_user_id`、`parent_folder_id`、`deleted_at`，并已有 `department_id` 迁移预留。
- `kb_documents` 已有 `kb_tier: system | department | personal` 与 `department_id`。
- `object_access_policy.py` 已支持 admin 全量、owner 可见、system-owned global 对所有用户可见。
- `library_access_service.py` 已支持 `kb_tier='system'` 所有人可读。
- `/library/files/upload` 已能上传文件、创建 `kb_documents` 占位、触发异步 ingest。
- `/library/files/{file_id}/references` 已有部分引用统计，可用于删除确认提示，不作为删除阻断。
- 前端 `/library` 页面已有 Tab、文件夹树、上传弹窗、文件详情、删除/重新处理等基础 UI。

关键缺口：

- `/library` 当前是 admin 路由，普通用户进不来。
- 前端当前只展示三个 Tab。
- 上传端点没有 `library_category=system_knowledge_base`。
- `upload_service._find_existing_file()` 当前 system scope dedup 过宽，需要按 `source_channel` 收窄。
- retrieval 入口对 `lifecycle_status='active'` 的过滤不一致，deleted 文件可能仍被检索命中。
- 系统知识库写操作需要审计与错误码契约。

## 3. 产品与权限模型

### 3.1 Tab 定义

新增资料库分类：

- `category=system_knowledge_base`
- UI 文案：`系统知识库`

该 Tab 不等同于旧 `/kb` 审批页。它是统一资料库里的全局共享资料视图，底层仍走：

`files -> kb_documents -> ingest -> kb_chunks/retrieval_chunks/Qdrant`

### 3.2 数据归属规则

系统管理员上传的系统知识库文件：

- `files.visibility_scope = 'system'`
- `files.owner_user_id = 'system'`
- `files.source_channel = 'system_kb_upload'`
- `files.lifecycle_status = 'active'`
- `kb_documents.kb_tier = 'system'`

说明：

- 本期不读写部门维度；`department_id` 只作为现有 schema 预留保留。
- 新增系统知识库文件统一使用 `owner_user_id='system'`，不使用 `default` / `legacy_default` 写入新数据。
- `object_access_policy.py` 中 `_SYSTEM_OWNERS = ('system', 'default', 'legacy_default')` 是 legacy 兼容读取口径，本期不收窄；新代码只写入 `system`。
- 上传人追溯放在审计 payload 中，不新增上传人字段。
- 不引入新角色、新权限字段、新业务表。

### 3.3 权限矩阵

| 操作 | 普通用户/member/viewer | 系统管理员 |
|---|---:|---:|
| 看到“系统知识库”Tab | 是，Slice 2 后开放 | 是 |
| 浏览全局系统知识库 | 是，Slice 2 后开放 | 是 |
| 上传全局系统知识库文件 | 否 | 是 |
| 维护全局系统知识库文件：重命名、移动、重新处理、删除 | 否 | 是 |

默认规则：

- 未列出的系统知识库写操作一律拒绝。
- 前端隐藏按钮只是体验优化；后端必须兜底校验。

### 3.4 与 `/kb` 审批流的边界

路线 A 默认：

- 系统管理员从“系统知识库”Tab 上传全局共享资料，不进入 `kb_upload_requests`，直接创建 `files/kb_documents` 并触发 ingest。
- `/kb` 继续服务原有审批流，不在本期改造。

Slice 1 启动前必须得到产品/合规确认：系统管理员直传全局共享资料可以跳过 `kb_upload_requests`。如果不能确认，Slice 1 不应开工，需要先改计划接入审批流或 auto-approve 记录。

## 4. 后端实施计划

### 4.1 权限与目标解析

新增或扩展轻量 policy helper：

- `can_manage_global_system_kb(current_user) -> bool`
  - 仅 `current_user.role == 'admin'` 返回 true。
- `resolve_system_kb_upload_target(current_user) -> dict`
  - 非 admin 抛 `SYSTEM_KB_WRITE_DENIED`。
  - admin 返回固定全局目标：`visibility_scope='system'`、`owner_user_id='system'`、`source_channel='system_kb_upload'`、`kb_tier='system'`。

不做：

- 不新增 `department_admin` 角色。
- 不新增 `can_manage_department_kb` 权限字段。
- 不使用 `is_department_head` 授权。
- 不实现任何部门目标。

### 4.2 资料库列表接口

修改 `library_file_service.py:list_library_files()`：

- 新增 `category == 'system_knowledge_base'`。
- 过滤条件：
  - `f.source_channel = 'system_kb_upload'`
  - `f.visibility_scope = 'system'`
  - `f.lifecycle_status = 'active'`
- 继续复用现有 read policy，确保所有登录用户在 Slice 2 后可读 global system KB。
- 返回字段补充 `kb_tier`、`source_channel`、`lifecycle_status`。

修改 `api/v1/library.py:GET /library/files`：

- 允许 `category=system_knowledge_base`。
- flag 关闭时返回 `FEATURE_DISABLED`。

### 4.3 文件夹接口

目标：系统知识库 Tab 可以按目录组织全局共享资料。

后端规则：

- 仍使用 `library_folders`，不新增表。
- 系统知识库文件夹写入：
  - `visibility_scope='system'`
  - `owner_user_id='system'`
- 本期不读写部门维度。

API 协议：

- `GET /library/folders?scope=system_kb`
- `scope=system_kb` 只是接口参数，不落库为新字段。
- API 只返回真实 `library_folders` 行。
- 前端如需固定分组，由前端渲染；后端不返回虚拟 root。

写接口：

- `create_folder()` / `get_or_create_folder()` / `rename_folder()` / `delete_folder()` 复用现有 system-owned folder 能力。
- 只有 admin 可写。
- 删除非空文件夹返回 `409 FOLDER_NOT_EMPTY`。

### 4.4 上传接口

修改 `POST /library/files/upload`。

新增表单字段：

- `library_category?: my_files | system_knowledge_base`

路线 A 行为：

- 未传 `library_category` 时保持旧逻辑。
- `library_category='system_knowledge_base'` 时忽略前端传来的 `visibility_scope`。
- 只有 admin 可以上传。
- 后端固定写入全局系统知识库目标。
- 非 admin 返回 `403 SYSTEM_KB_WRITE_DENIED`。

落库要求：

- `save_uploaded_files()` 支持传入 `source_channel='system_kb_upload'`。
- `create_pending_kb_document()` 写入 `kb_tier='system'`。
- 不新增、不传入、不暴露 `department_id` 表单字段。

dedup 必改：

- 修改 `backend/app/services/upload_service.py:_find_existing_file()`。
- 系统知识库文件按 `file_sha256 + visibility_scope + source_channel + lifecycle_status='active'` 去重。
- 不能继续只看 `file_sha256 + visibility_scope`。
- 不与个人资料、对话附件、AI 生成、旧 `/kb` 上传互相去重。
- 命中 dedup 时不创建新 active 记录，也不返回错误。
- API 返回 `200 OK`，并在结果中带 `dedup_hit=true`、`existing_file_id`、已存在文件摘要。
- 响应 summary 拆分 `uploaded`（真实新上传）、`deduped`（复用已有文件）与 `accepted`（两者合计），避免把 dedup 命中伪装成新上传。
- 批量上传中某个文件 dedup 命中时，该文件按成功项处理，不让整批上传变成失败。

### 4.5 Soft Delete 一致化

删除语义：

- 删除 = `lifecycle_status='deleted'`。
- 物理记录、源文件、历史引用保留。
- 前端文案一律叫“删除”，不展示第二种生命周期状态按钮。
- 不做引用扫描。
- 不返回引用阻断专用 409。

行为要求：

- `soft_delete_file()` 对系统知识库执行 admin 写权限检查。
- deleted 文件不出现在系统知识库默认列表。
- deleted 文件不会在任何使用方入口被新选择。
- retrieval 入口统一加 `lifecycle_status='active'` 过滤。
- 已存在的 `skill_kb_bindings` / `chat_messages` / `review_case_files` 指针不破坏。
- retrieval 阶段遇到 deleted backing file 时 silently skip，并写 structured log。

### 4.6 检索过滤

`lifecycle_status='active'` 过滤不是系统知识库专属改动，而是 KB retrieval 的全局行为变更。它会影响个人文件、对话附件、AI 生成文件、旧 `/kb` 文件等所有进入 KB retrieval 的资料。

目标语义：

- active 文件保持现有 retrieval 行为。
- deleted 文件不能进入任何新检索结果。
- 如果现网存在非 active 文件仍被 retrieval 命中的边缘路径，必须在 Slice 0 评估后确认是否接受行为变化。

实施前评估：

- 统计现网 `files.lifecycle_status != 'active'` 的数量，按 `source_channel`、`visibility_scope`、是否有关联 `kb_documents` 分组。
- 抽样检查这些非 active 文件是否仍有 `retrieval_chunks`、`kb_chunks`、Qdrant points。
- 检查最近运行的 Chat / Skill / Review retrieval trace 中是否命中过非 active 文件。
- 如 retrieval trace 没有持久化或保留期不足，以代码审计 + 构造样本回归测试替代，不让 Slice 0 卡死在不可取得的历史 trace 上。
- 产出结论：非 active 命中是 bug、兼容需求，还是需要迁移清理。

必须审计并修正入口：

- FTS
- hybrid search
- Qdrant/vector search
- Skill runtime retrieval
- Chat retrieval
- Review 资料检索

实现原则：

- 优先收口到共享 eligibility 层，例如 `library_access_service.resolve_readable_doc_ids*()` 或等价的 readable/searchable doc resolver，而不是 6 个入口各自手写一份过滤。
- 各 retrieval 入口应复用同一个“readable + active/searchable docs”集合；无法复用时必须说明原因并加对应测试。
- 对 KB 检索默认强制 `lifecycle_status='active'`，不依赖调用方记得传 `require_searchable=True`。
- 本期 Qdrant/vector search 不加 `lifecycle_status/is_searchable` payload must 过滤，避免旧 points 缺 payload 时整批 semantic 结果失踪；只使用 `doc_id` query-time filter。active/searchable 资格由上游 readable doc resolver 与 PG FTS 分支兜底。
- 未来若要在 Qdrant 层启用 lifecycle/searchable payload filter，必须先完成旧 points payload backfill 或重建索引，并补上线前验证脚本。
- Slice 1 回归必须覆盖：active 的非系统知识库文件 retrieval 行为不变；非 active 的非系统知识库文件如果被过滤，必须与 Slice 0 评估结论一致。

### 4.7 使用方入口联动

系统知识库 Tab 不能孤立上线，以下三处必须同步接入。

1. Chat 文件选择器

- 文件选择弹窗增加“系统知识库”分类。
- 调用 `/library/files?category=system_knowledge_base`。
- 所有登录用户在 Slice 2 后可读。
- 只展示 `lifecycle_status='active'` 文件。

2. Skill 编辑器 KB 绑定弹窗

- KB 文档选择增加“系统知识库”分类筛选。
- 继续走 `library_access_service.resolve_readable_doc_ids_for_skill()`。
- deleted 文件不可新增绑定。
- 系统知识库文档全局可读；任何用户调用绑定了系统知识库文档的 Skill 时，retrieval 都能命中该文档，不依赖调用者是否为上传者或管理员。

3. Review 资料选择器

- 创建 / 编辑 Review 时支持选系统知识库文件作为关联文件。
- 关联关系仍写入现有 `review_case_files`。
- deleted 文件不可新增关联。

### 4.8 Deleted 对存量绑定的容忍策略

系统知识库文件被删除后，不主动破坏既有指针。

规则：

- 已发布 Skill 绑定的文档被删除后，runtime retrieval 阶段 silently skip，不抛错。
- skip 时记录 structured log：
  - `event=kb_doc_skipped_due_to_lifecycle`
  - `skill_id`
  - `kb_document_id`
  - `file_id`
  - `lifecycle_status`
- 历史 Review 报告里的证据引用走快照或历史审计链，不依赖现行 file active 状态。
- Slice 4 可在 admin 删除确认弹窗展示该文件被多少 Skill / Chat / Review 引用，作为风险提示；该提示不阻断删除。

### 4.9 操作日志与安全日志

系统管理员对系统知识库文件的业务变更写操作本期记录 structured application log，作为轻量审计线索：

- 上传
- 删除
- 重命名
- 移动
- 重新处理
- 文件夹创建 / 重命名 / 删除

路线 A 不新增审计表/字段。当前仓库没有通用文件操作审计基建，`mcp_audit_log` 属于 MCP 工具调用审计，不作为系统知识库业务审计载体。本期 structured log 至少包含：

- `user_id`
- `file_id`
- `event`
- `operation`
- `before_state`
- `after_state`
- `ts`
- `result_status`
- `error_code`

`before_state` / `after_state` 如可取得则为 JSON，只记录变化字段；完整元数据通过 `file_id` 关联查询。上传可用 `before_state=null`，重命名只记文件名差异，重新处理只记 ingest/reprocess 状态差异。拿不到精确 before/after 时，不阻塞业务操作，但日志必须包含 `operation`、`file_id`、`user_id`、`result_status`。

安全事件与普通路径：

- 权限拒绝不写业务变更审计，写 structured security log，字段包含 `event=system_kb_write_denied`、`user_id`、`operation`、`error_code`。
- dedup 命中是成功路径，不写成错误事件；返回 `result_status='dedup_hit'`，并写 structured log 或业务审计摘要，便于追踪复用了哪个 `existing_file_id`。

后续增强：

- 如果产品/合规要求可追溯强审计，需要单独允许新增 `library_admin_audit` 或等价载体，再把业务操作与审计写入提升到同事务。
- 本期不得把“新审计表/字段”夹带进系统知识库实现。

## 5. 前端实施计划

### 5.1 路由开放

保留 `/library` URL，不移动 route group。

实施顺序：

- Slice 1：仅 admin 可见系统知识库 Tab。
- Slice 2：修改 `auth-context.tsx` 的 admin-only route 判定，让 viewer/member 可进入 `/library`。
- 如果 `(admin)` layout 内有强 admin 假设，再拆共享 layout。

### 5.2 新增 Tab

修改 `/library` 页面：

- 增加 `system_knowledge_base` Tab。
- `FEATURE_SYSTEM_KB_TAB=false` 时不渲染。
- Slice 1 仅 admin 可见。
- Slice 2 后对所有登录用户可见。

### 5.3 目录树

修改 `FolderTree.tsx`：

- 增加 `mode='system_kb'`。
- 调用 `GET /library/folders?scope=system_kb`。
- 只渲染全局系统知识库文件夹。
- 不渲染“本部门共享”。

### 5.4 上传弹窗

路线 A：

- admin 在系统知识库 Tab 点击上传时，直接上传到全局系统知识库。
- 不展示目标选择。
- 不展示部门选择。
- 非 admin 不显示上传入口。

### 5.5 文件详情操作

路线 A：

- 普通用户只显示预览、下载、切片预览。
- admin 显示重命名、移动、重新处理、删除。
- Slice 4 后删除确认框可展示引用计数提示，但不阻断删除。
- 不展示第二种生命周期状态按钮。

## 6. 数据迁移与兼容

### 6.1 字段补齐

保留并对齐已有 schema：

- `files.department_id`
- `library_folders.department_id`

要求：

- 不删除 `department_id`。
- 本期 UI 与服务层不读写部门维度。
- 需要把 `files.department_id` / `library_folders.department_id` 补到 SQLAlchemy table metadata，和现有 `ALTER TABLE` 迁移对齐。

### 6.2 旧 system 文件兼容

系统知识库 Tab 只展示：

- `visibility_scope='system'`
- `source_channel='system_kb_upload'`
- `lifecycle_status='active'`

旧 system 文件如果 `source_channel` 不是 `system_kb_upload`，不自动进入新 Tab。需要迁移时另做显式脚本。

### 6.3 去重策略

系统知识库文件去重规则：

- `file_sha256`
- `visibility_scope='system'`
- `source_channel='system_kb_upload'`
- `lifecycle_status='active'`

要求：

- 明确修改 `backend/app/services/upload_service.py:_find_existing_file()`。
- 按 `(sha256, visibility_scope, source_channel)` 多维 dedup。
- 不能继续只看 `(sha256, visibility_scope)`。
- 不与个人文件、对话附件、AI 生成、旧 `/kb` 上传相互 dedup。
- 命中 dedup 返回 `200 OK` + `dedup_hit=true` + `existing_file_id`，不使用 `409` 表达正常重复上传。

## 7. 测试计划

### 7.1 可见性矩阵（Slice 2 验收）

表驱动跑完整矩阵：

- 角色：admin / member / viewer
- 状态：active / deleted
- 文件分类：my_files / chat_attachment / ai_generated / system_knowledge_base

核心断言：

- active 系统知识库文件对 admin 可维护。
- Slice 2 后 active 系统知识库文件对 member/viewer 只读可见。
- deleted 系统知识库文件对所有默认列表、选择器、新检索不可见。
- 系统知识库文件不出现在“我的文件”Tab。

Slice 1 只跑 admin 相关子集；完整 admin/member/viewer 矩阵必须在 Slice 2 跑完。

### 7.2 数据一致性不变量（Slice 1 验收）

SQL 巡检测试：

- `files.visibility_scope='system' AND files.source_channel='system_kb_upload'` 对应的 `kb_documents.kb_tier='system'`。
- deleted 文件不进入 active list。
- 旧 system 文件不会因为 `visibility_scope='system'` 自动进入系统知识库 Tab。

### 7.3 使用方入口集成（Slice 3 验收）

端到端覆盖：

- 上传系统知识库文件。
- ingest 完成。
- Chat 文件选择器可选中。
- Skill 编辑器 KB 绑定弹窗可绑定。
- Review 资料选择器可关联到 `review_case_files`。

### 7.4 Deleted 在 Retrieval 失踪（按断言绑定 Slice）

流程：

- S1：上传 -> ingest 完成 -> FTS/hybrid 能命中。
- S1：执行 soft delete 后，FTS/hybrid 不再命中。
- S1：active 的个人文件、对话附件、AI 生成、旧 `/kb` 文件 retrieval 行为不变。
- S1：非 active 的非系统知识库文件如被过滤，必须与 Slice 0 的现网影响评估结论一致。
- S3：Chat / Skill retrieval 不再命中 deleted 系统知识库文件。
- S3：已存在 Skill binding 仍保留，但 runtime retrieval skip，并记录 `kb_doc_skipped_due_to_lifecycle`。如 Slice 3 前需要覆盖该行为，可用测试 fixture 或 SQL 造绑定数据；产品验收放到 Slice 3。

### 7.5 Feature Flag 降级（Slice 1 起每个 Slice 验收）

- `FEATURE_SYSTEM_KB_TAB=false` 时，前端不渲染 Tab。
- flag 关闭时 list/upload/folder/delete 以及系统知识库文件/文件夹写接口返回 `503 FEATURE_DISABLED`。
- flag 关闭后旧三个 Tab 和 `/kb` 审批流行为不变。

### 7.6 Dedup（Slice 1 验收）

- admin 二次上传同一 PDF，命中 dedup，不创建新 active 记录。
- dedup 命中返回 `200 OK`，响应包含 `dedup_hit=true` 与 `existing_file_id`。
- summary 中 `uploaded=0`、`deduped=1`、`accepted=1`。
- 系统知识库上传不 dedup 到个人文件、对话附件、AI 生成、旧 `/kb` 文件。

## 8. Slice 化实施拆分

### Slice 0：前置确认与影响评估

目标：在 Slice 1 合并/上线前消除合规、审计载体和 retrieval 全局影响的不确定性。本分支已按需求方最新决策完成分流：管理员直传不需要审批，Slice 1 审计强度降级为 structured log。

交付：

- 产品/合规确认：系统管理员直传系统知识库可以跳过 `kb_upload_requests`；当前需求方已确认，若组织要求正式合规签字，则在合并/上线前补齐。
- 审计载体评估：当前仓库没有文件操作审计基建，`mcp_audit_log` 不适合作为载体；本期采用 structured log，强审计另立计划。
- retrieval 影响评估：按 §4.6 “实施前评估”确认全局 active 过滤的影响。
- SQLAlchemy metadata 差异确认：`files.department_id` / `library_folders.department_id` 与迁移一致。
- 评估记录落到 `tasks/system-kb-slice0-assessment-YYYY-MM-DD.md`，随后续实现 PR 一起提交。

验收：

- 评估记录需要记录确认来源：需求方确认审批边界，后端负责人确认审计载体与 metadata，检索/Runtime 负责人确认 retrieval 影响。
- 如果组织合规负责人否定“管理员直传免审批”，不得合并/上线当前路线。

评估结论分流：

- 合规要求审批：暂停路线 A，回到产品决策，改为接入 `kb_upload_requests` 或 auto-approve 记录。
- 审计载体不满足：本期已选择降低 Slice 1 审计强度为 structured log；强审计另拆基建 PR。
- retrieval 评估发现现网依赖非 active 命中：调整 §4.6 默认行为，或增加更细粒度 opt-in 开关后再进入 Slice 1。

### Slice 1：admin 上传 + Tab 渲染

目标：admin 在 feature flag 下跑通核心闭环。

包含：

- 后端 `library_category=system_knowledge_base` 上传/列表。
- 写入 `source_channel='system_kb_upload'`。
- `_find_existing_file()` 改 dedup。
- 基于 Slice 0 结论收口 retrieval 入口 `lifecycle_status='active'` 过滤。
- SQLAlchemy metadata 补齐。
- 操作审计或 Slice 0 确认的同等审计载体。
- 前端 Tab 在 flag 后渲染，仅 admin 可见。

验收：

- 后端单测：§7.2、§7.5、§7.6。
- retrieval 回归：§7.4 中 active 非系统知识库行为不变。
- admin 手测上传、列表、预览、删除。
- flag 关闭可回到旧三 Tab。

### Slice 2：放开只读 + 路由调整

目标：viewer/member 能进入 `/library` 并只读查看系统知识库。

包含：

- 保留路径，调整 `auth-context.tsx` 的 `isAdminRoute` 判定。
- 普通用户只读 UI。
- 可见性矩阵测试。

验收：

- 测试：§7.1、§7.5。
- 一个内部 viewer/member 账号灰度验证。
- 无写权限按钮。
- 后端写接口仍返回 `SYSTEM_KB_WRITE_DENIED`。

### Slice 3：使用方联动

目标：系统知识库真正可被业务使用。

包含：

- Chat 文件选择器。
- Skill 编辑器 KB 绑定弹窗。
- Review 资料选择器。
- 使用方入口集成 e2e。

验收：

- 测试：§7.3、§7.4、§7.5。
- 上传 -> Chat 引用 -> Skill 绑定 -> Review 关联全链路通过。
- deleted 文件不可在三处被新选中。

### Slice 4：删除前引用计数提示（不阻塞上线）

目标：删除体验更完整，但仍不阻断删除，也不阻塞 Slice 1-3 全员开放。deleted retrieval skip 已属于 Slice 1/3 的核心行为，不放在本 Slice。

包含：

- 删除确认框展示 Skill / Chat / Review 引用计数。
- telemetry / structured log。

验收：

- 引用计数只提示不阻断。
- 引用计数查询失败时不影响删除主流程，但必须有 structured log。

每个 slice 都必须包含：后端单测、手测清单、灰度说明、回滚说明。

## 9. 风险与注意事项

- 不要引入部门管理员、部门共享、部门权限字段。
- 不要把 `is_department_head` 作为任何授权依据。
- 不要做物理删除。
- 不要做引用阻断删除。
- 不要展示第二种生命周期状态概念；前端统一叫“删除”。
- 不要后端返回虚拟 folder root。
- 不要只在 UI 隐藏 deleted 文件；retrieval 和使用方入口必须过滤。
- 不要让系统知识库 dedup 命中个人/对话/AI/旧 `/kb` 文件。
- 不要把所有验证堆到最后；每个 slice 自带测试和灰度。

## 10. 完成定义

Slice 0 完成：

- 需求方确认管理员直传可跳过 `kb_upload_requests`；如组织需要正式合规签字，需在合并/上线前补齐。
- 审计载体评估完成：当前无文件操作审计基建，本期只做 structured log，Slice 1 不隐含新增表/字段。
- retrieval active 过滤的全局影响已通过代码审计、本地数据统计和回归测试评估；生产数据统计需在灰度/上线前复跑。

Slice 1 完成：

- admin 可上传、列表、预览、删除系统知识库文件。
- 系统知识库文件写入 `source_channel='system_kb_upload'` 与 `kb_tier='system'`。
- dedup、审计、retrieval active 过滤可验证。

Slice 2 完成：

- member/viewer 可只读访问系统知识库。
- route guard 不影响旧 `/library` 三个 Tab。

Slice 3 完成：

- Chat、Skill、Review 三个使用方入口都能选择 active 系统知识库文件。
- deleted 文件不可新选。

Slice 4 完成（如实施）：

- 删除确认展示引用提示。
- 引用提示不阻断删除，查询失败可观测。

## 11. 上线策略

Feature flag：

- 后端和前端都接 `FEATURE_SYSTEM_KB_TAB`。
- flag 关闭时，前端不渲染系统知识库 Tab。
- flag 关闭时，后端 list / upload / folder / delete 以及系统知识库文件/文件夹写接口返回 `503 FEATURE_DISABLED` 或保持旧行为，不暴露新功能。
- 本期 `library_folders` 没有 `source_channel`，folder 写接口只能按 `visibility_scope='system'` 做 flag 保护；release note 必须注明：`FEATURE_SYSTEM_KB_TAB=false` 时，所有 system-scope folder 创建 / 重命名 / 删除都会返回 `503 FEATURE_DISABLED`，可能影响旧 system folder 用法。若后续需要精确 kill switch，需要另加 folder source 标记或调整 folder 权限模型。

灰度：

1. admin 单人试运行。
2. 一个内部 viewer/member 账号验证只读。
3. 小范围业务账号验证 Chat / Skill / Review 入口。
4. 全员开放。

Slice 4 删除前引用计数提示不阻塞全员开放；如果暂不实施，删除确认使用基础文案即可。

Kill switch：

- 发现可见性事故、deleted 文件仍被检索、dedup 误命中时，立刻关闭 `FEATURE_SYSTEM_KB_TAB`。
- 关闭 flag 即完成降级，不要求立即回滚 PR。
- 通过审计和 structured log 定位已写入数据，再决定是否脚本修复。

## 12. 错误码契约

| Code | HTTP | 触发条件 | 前端处理 |
|---|---:|---|---|
| `SYSTEM_KB_WRITE_DENIED` | 403 | 非 admin 调写接口 | 隐藏写按钮，后端兜底提示无权限 |
| `FOLDER_NOT_EMPTY` | 409 | 删除非空文件夹 | toast 提示先移动或删除子内容 |
| `FEATURE_DISABLED` | 503 | flag 关时调用系统知识库接口 | 前端整体降级，不渲染 Tab |

dedup 命中不是错误码：返回 `200 OK`，payload 中带 `dedup_hit=true` 与 `existing_file_id`，前端提示“文件已存在”并跳到已存在文件。

新增错误码时必须同步登记到此表。
