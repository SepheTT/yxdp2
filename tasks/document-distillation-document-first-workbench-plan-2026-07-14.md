# 文档蒸馏「文档优先」工作台重构计划

日期：2026-07-14  
基线：`origin/main@60deea1c6396ef33b523e4a62b3c945dfbcc8421`  
计划分支：`codex/document-distillation-ux-plan`  
交付方式：一个实现分支、一个开发周期、三个内部 checkpoint、开发后一次完整对抗性 Review

## 0. 决策摘要

### 0.1 要解决的真实问题

当前安全机制基本成立，但用户工作模型错误：管理员面对的是一份文档及其知识，而页面要求用户理解并操作 `run_id`、collection、staging、内部 item type 和多段隐藏状态转换。

由此直接产生四个可复现问题：

1. 页面虽会给新运行生成默认标识，但恢复已有运行仍要求用户知道并输入它；用户不应承担这种内部身份管理。
2. 候选审核与“同步暂存”“批准所选 N 条”“Chat 验收”之间的关系不清楚。
3. Chat 反馈虽然被记录，但管理员必须先找到对应运行，无法从文档或反馈直接进入处理。
4. 反馈处理中没有先核对既有候选的清晰路径，容易过早进入人工补写或整篇重新蒸馏。

### 0.2 本期唯一产品目标

让管理员只围绕“文档”完成下面这条主路径：

```text
上传或选择文档
  -> 自动创建/找到文档与后台运行
  -> 确认范围
  -> 查看蒸馏进度
  -> 逐条审核候选
  -> 发布已接受知识为当前版本
  -> 在 Chat 验收或发布到 Skill
  -> 从 Chat 反馈直接进入该文档的反馈处理
  -> 先核对既有候选，再选择局部修复或相关章节重蒸馏
  -> 用原问题重新验证并关闭反馈
```

### 0.3 明确决策

1. `/document-distillation` 改为“文档列表 + 待办”，不再是单个运行的巨型表单。
2. 新增文档详情页，以“概览 / 内容审核 / 反馈与修复 / 版本与发布”四个页签承载工作。
3. `run_id` 仍作为内部审计和文件存储身份存在，但由服务端生成，常规 UI 不显示、不输入、不复制。
4. 审核动作中的 `accept` 直接表示“进入本次待发布版本”；删除第二轮“勾选已接受项，再批准所选 N 条”的重复选择。
5. 发布审核结果由一个服务端编排动作完成，复用现有 import、review、version lifecycle 服务，并保证同一 DB 事务中成功或回滚。
6. Skill 发布仍是当前版本上的独立显式动作，不与“发布审核结果到文档 Chat”混成一个按钮。
7. 反馈处理优先核对已有 approved、revise、reject 或未采用候选；仅在其不足时才进入局部修复或重蒸馏。
8. 局部修复继续要求创建者与批准者独立；反馈本身不得自动修改知识。
9. 重蒸馏默认只选择与反馈相关的结构节点；无法安全定位时要求人工选择，绝不静默退化为全文重跑。
10. 普通 Chat、默认 Agent、Skill Chat、多文档临时问答不改变行为。

### 0.4 为什么这是最短路径

本计划不重建蒸馏引擎、知识模型、审核模型或检索框架。它只增加：

- 一个只读工作台聚合服务；
- 一个服务端生成身份的 intake 入口；
- 一个复用现有 building blocks 的“发布已审核版本”编排服务；
- 文档级反馈查询、候选辅助处理和重测入口；
- 一套按用户任务拆分的前端路由与组件。

不新增业务表。文档、版本、反馈、修复 revision、Chat 会话和知识条目继续使用现有表；运行继续使用 allowlisted workbench root。

这也直接落实 `00_READ_FIRST_FOR_CODER_CLAUDE.md` 的 Document-first 管理路径。本期只整理当前“文档知识蒸馏”产品闭环，不把它包装成完整 Method Bundle 编译能力。

## 1. 已核实的当前事实

### 1.1 视觉证据

只读现场审计：`/Users/ryan/.codex/document-distillation-ux-audit-2026-07-14/audit.md`

- `00-entry.png`：入口同时展示版本面板、运行标识、上传与模型配置。
- `01-run-loaded-review.png`：已有运行加载后，候选列表主要显示内部类型，发布动作藏在顶部状态按钮中。
- `03-feedback-triage.png`：反馈工作区只在手动加载正确运行后出现。
- `04-chat-feedback-origin.png`：Chat 反馈来源明确，但返回入口只到工作台首页，未定位具体文档与 case。

### 1.2 前端事实

- `frontend/src/app/(admin)/document-distillation/page.tsx`
  - `runId` 是顶层状态，页面要求管理员手工输入或记住。
  - 同一页面同时承担上传、范围、运行、审核、暂存、批准、Chat 和反馈修复。
  - 审核列表以 `item_type` 为主标题；摘要文字只在进入详情后可见。
  - `accept` 后还要勾选 `selectedApprovalIds`，再执行“批准所选 N 条”。
- `frontend/src/components/document-distillation/DocumentVersionPanel.tsx`
  - 文档版本是独立面板，但与当前运行没有清晰的对象关系。
  - Chat 验收和 Skill 发布已经是可复用动作。
- `frontend/src/components/document-distillation/DocumentRepairWorkspace.tsx`
  - claim correction、citation replacement、omission、retraction 已有可操作 UI。
  - 已支持另一位管理员批准并启用、原文检索、完成反馈。
  - `redistill` 当前只记录分诊，不创建新运行。

### 1.3 后端事实

- `backend/app/api/v1/document_distillation.py`
  - `_resolve_run_dir()` 已把运行限制在固定 `WORKBENCH_ROOT`，并阻止 traversal/symlink escape。
  - 当前上传 API 仍要求 URL 中提供 `run_id`。
  - 文档、版本、Chat、Skill 发布、feedback/repair API 已存在。
- `backend/app/services/document_distillation_lifecycle_service.py`
  - 已有 deterministic document/version identity、current version、rollback、version-pinned Chat 与 drift guard。
- `backend/app/services/document_distillation_pipeline.py`
  - `redacted_status()` 已提供页面所需阶段和 `next_action`。
  - `review_items_summary()` 未提供可扫描的知识陈述摘要，因此 UI 只能突出内部类型。
- `backend/app/services/document_grounded_chat_service.py`
  - Chat downvote 会保存 message-scoped feedback，并创建 remediation case。
  - remediation case 已记录 `run_id`、`version_id`、Chat session/message、问题 hash、答案状态和 item/source/block identities。
- `backend/app/services/document_distillation_repair_service.py`
  - 局部修复、独立复核、激活、投影刷新和 case 完成机制已经存在，应复用而不是重写。

### 1.4 当前断点

1. 新上传运行不会自动成为用户可理解的文档工作对象。
2. 通用前端没有完成 create document -> register version -> activate 的正常编排；现有版本主要由历史 pilot 迁移建立。
3. feedback 查询按 `run_id`，而用户只知道文档和问题。
4. redistill 只是分诊标签，没有后续动作。
5. “已有未采用候选”与“原文存在但完全未蒸馏”没有在 UI 中先行区分。

## 2. 产品信息架构

### 2.1 `/document-distillation`：文档与待办

第一视口只展示：

- 页面标题“文档蒸馏”；
- 主操作“上传文档”；
- 待办筛选：待确认范围、蒸馏中、待审核、有反馈、发布失败；
- 文档表格：标题、来源、当前版本、当前任务、待审核数、未处理反馈数、Chat 状态、Skill 状态、更新时间。

点击文档标题或当前任务进入详情。内部 `run_id`、collection ID、manifest/hash 不在列表出现。

旧的、尚未关联文档的合法 workbench run 不丢失：聚合服务将其列在“待登记文档”分组，以来源标题和阶段展示；管理员可点击“登记为文档”，无需输入运行标识。仅 `scope_driven_v1` 且 coverage/review gates 完整的运行可继续发布；legacy artifact 只允许查看并明确提示“需按当前流程重新蒸馏”，不得登记后绕过覆盖门直接发布。

### 2.2 `/document-distillation/documents/{document_id}`：文档详情

页头：

- 文档标题、来源机构、文档类型；
- 当前版本与状态；
- 一句明确的当前任务；
- 恰好一个主操作；
- “技术详情”折叠区才显示 run/version/collection/hash。

四个页签：

1. **概览**：运行阶段、范围、覆盖状态、下一步和阻断原因。
2. **内容审核**：候选检索、筛选、详情、原文证据和审核决定。
3. **反馈与修复**：按文档聚合反馈、核对候选、局部修复、重蒸馏与重测。
4. **版本与发布**：current/superseded/archived 版本、Chat 验收、Skill 发布、rollback。

页签可通过 query 参数直接定位：

```text
/document-distillation/documents/{document_id}?tab=review&item={item_id}
/document-distillation/documents/{document_id}?tab=feedback&case={case_id}
```

### 2.3 上传与新版本

“上传文档”打开紧凑对话框，而不是整页表单：

第一层必填：文件、标题、来源机构、文档类型、是否作为已有文档的新版本。  
第二层“高级设置”折叠：解析方式、模型、第二模型建议、许可与传输授权。

提交后服务端生成 `run_id`。新文档立即有 `document_id`；已有文档的新上传立即绑定同一 `document_id`。页面跳转到详情概览并显示下一步“开始预检”。

### 2.4 内容审核

列表每行主标题改为知识陈述摘要，次要信息显示类别、页码、证据数和审核状态。内部 item type 不作为主标题。

顶部提供：

- 搜索陈述/主题；
- 状态筛选：未审核、接受、修订、拒绝；
- 类别筛选；
- “只看与当前反馈相关”快捷筛选（从 feedback deep link 进入时出现）。

右侧详情继续显示完整陈述、完整原文证据、页码/locator、PDF 核对和 accept/revise/reject。

底部使用固定操作栏：

```text
已审核 302/302 · 接受 190 · 修订 18 · 拒绝 94
                                  [发布 190 条已接受知识]
```

`accept` 本身就是进入发布批次的决定，不再出现 checkbox 和“批准所选 N 条”。未全部完成决定、coverage 非 ready、quote/hash 漂移或 go-qualified=false 时，发布按钮禁用并显示具体原因。

### 2.5 反馈与修复

文档级反馈队列每行显示：问题摘要、问题类型、来源版本、处理状态、提交时间。点击后显示当时问题、回答和引用。

处理顺序固定为：

1. **先核对已有候选**：显示与原问题相关的 approved、revise、reject、未采用候选。
2. 如果 approved 知识已正确覆盖，只是没召回或回答组织有误：归为“检索或回答问题”，不改知识。
3. 如果未采用候选内容和证据正确：以该候选创建“补充遗漏知识”草案，仍进入独立复核，不直接激活。
4. 如果结论或引用错误：进入现有 claim/citation 局部修复。
5. 如果没有合格候选且局部修复不足：创建“相关章节重蒸馏”运行。
6. 修复生效或新版本发布后，用原问题建立新的 version-pinned Chat 进行重测。
7. 管理员确认重测通过后，显式“完成此反馈”。

“核对已有候选”是处理步骤，不扩展 remediation `triage_action` CHECK 枚举，不新增业务状态。

### 2.6 重蒸馏

选择“需要重新蒸馏”后提供两个动作：

- 主操作“重新蒸馏相关章节”；
- 次操作“重新蒸馏全文”，带明显范围和成本提示。

相关章节由 case 中的 item IDs、source refs、structural block IDs 和原 run structure map 推导。若无法得到唯一安全范围，要求管理员选择结构节点；不得自动选择全文。

创建新运行后：

- 沿用同一 `document_id`；
- 记录 parent/current version；
- 服务端生成 run ID；
- 不自动启动模型；
- 先进入范围确认；
- 新版本在完成审核和发布前不影响 current 版本。

### 2.7 Chat 回链与重测

管理员在单文档验收 Chat 提交 downvote 后：

- 保持现有可取消、可修改反馈行为；
- 成功后显示“查看处理进度”，链接到精确 document/case；
- 普通 member 只看到“反馈已记录”，不暴露 admin 工作台入口。

文档反馈页的“用原问题重新验证”创建新的 current-version-pinned Chat，会话记录 case ID，并把原问题放入输入框草稿。它不自动发送问题，避免无意触发模型调用。

局部 repair 可能仍处于同一 version ID，但新的会话必须固定更新后的 collection content hash；重蒸馏则固定新激活版本。旧会话不静默 rebind。

## 3. 后端设计

### 3.1 工作台聚合服务

新增只读 service，例如 `document_distillation_workspace_service.py`，提供：

- `list_workspace_documents(conn, workbench_root)`；
- `get_document_workspace(conn, document_id, workbench_root)`；
- `list_document_remediation_cases(conn, document_id)`。

聚合内容来自：

- `distilled_documents` / `distilled_document_versions`；
- `document_distillation_remediation_cases` 通过 `version_id` 关联文档；
- allowlisted `WORKBENCH_ROOT` 下合法 manifest/state 的 redacted summary。

约束：

- 必须复用 `_resolve_run_dir` 等价的 inside-root 检查；
- 不返回绝对路径、source packet、quote/claim 原文、review note、provider URL 或 secret；
- 单个损坏 run 形成 `needs_attention` 摘要，不拖垮整个文档列表；
- GET 不写文件、不补 artifact、不更新 DB。

新增 admin API：

```text
GET /api/v1/document-distillation/workspace
GET /api/v1/document-distillation/documents/{document_id}/workspace
GET /api/v1/document-distillation/documents/{document_id}/remediation-cases
```

### 3.2 服务端 intake

新增 admin multipart API：

```text
POST /api/v1/document-distillation/intakes
```

输入为当前上传字段，加可选 `document_id`。服务端：

1. 生成 `distill-YYYYMMDD-<random>`；
2. 保存上传文件并创建现有 run manifest；
3. 无 `document_id` 时，先生成并持久化 `logical_source_key`，再严格复用现有 `create_document(owner_user_id, source_authority, logical_source_key)` 建立 deterministic document identity；source file SHA-256 可作为首次 intake 生成 logical source key 的输入，但不是绕过 `logical_source_key` 直接改写 document ID 公式；
4. 有 `document_id` 时锁定并验证目标文档；
5. 把 `document_id`、parent/current version identity 写入 manifest 的治理元数据；
6. 返回 redacted `{document_id, run_id, source_title, stage, next_action}`。

旧 `/runs/{run_id}/source` 保留为兼容和测试 building block，但 routine UI 不再调用。

### 3.3 运行与文档关联

manifest 中增加治理字段不改变蒸馏 hash 所覆盖的源内容语义。若这些字段会进入已有 canonical hash，必须显式纳入 schema version，并通过 drift 测试；不得在实现中临时跳过 hash 校验。

旧 run 的 document identity 解析顺序：

1. manifest.document_id；
2. `distilled_document_versions.run_id` 反查；
3. 两者都没有则标记 `unregistered`，只提供显式登记动作。

### 3.4 候选摘要

扩展 `review_items_summary()` 返回 model-derived `statement_text` 或等价安全摘要，供列表扫描和搜索。不得把 `quote_text`、raw source、描述性 section 原文放入列表响应。

已有 `/review-items/{item_id}/evidence` 继续作为管理员查看完整核验证据的唯一详情入口。

### 3.5 发布已审核版本编排

新增 service，例如 `publish_reviewed_distillation_version(...)`，以及 API：

```text
POST /api/v1/document-distillation/documents/{document_id}/runs/{run_id}/publish-reviewed-version
body: { apply, expected_current_version_id?, expected_scope_hash?, expected_decisions_hash? }
```

服务复用现有 building blocks，顺序固定：

1. 锁 document/current version；
2. 验证 run 属于 document，coverage ready、human decisions complete、go-qualified=true；
3. `accept` 是唯一导入集合；revise/reject 不导入；
4. import accepted subset 到确定性 collection；
5. 用 drift-guarded decision pack 批准刚导入的 accepted items；
6. register version；
7. 先 supersede old current，再 activate target；
8. 写现有 version events；
9. `apply=false` 全部 rollback 并返回 preview；`apply=true` 才 commit。

任一步失败必须回滚全部 DB 写入，不允许留下“已导入但未登记版本”或“版本已激活但知识未批准”的部分状态。service 本身不 commit。

幂等规则必须写死：同一 run + 同一 decision hash + 同一 collection content hash 重试返回 `already_applied`；同一 run 已登记版本后又改变 human decisions 或 accepted 集合必须 fail closed，并引导走局部 repair 或新 redistillation run，不得用同一 `source_manifest_id` 静默改写既有版本。

该动作只发布到文档 Chat 消费边界。Skill projection 仍通过现有 `publish-skill-kb` 独立执行。

### 3.6 相关候选辅助

扩展 repair context 或新增只读子资源：

```text
GET /documents/{document_id}/remediation-cases/{case_id}/related-candidates?q=...
```

候选只来自该 case 固定 run/version 的文件型 artifact 与已批准 collection，不存在名为 `knowledge_item_drafts` 的数据库表。派生规则写死：

- 候选全集读取 `run_dir/knowledge_item_drafts.json`；
- 审核决定读取该 run 对应的 `reviewer_decisions/{source_id}.reviewer_decisions.json`；
- `accept/revise/reject` 来自固定 decision artifact；没有 decision 的 draft 标为“未审核”；
- 已批准状态从固定 collection 的 knowledge item/review status 读取，并按 stable identity 与 draft 对齐；
- 每个返回项携带并重算 candidate hash；artifact 或 decision hash 漂移即 fail closed。

响应只返回安全陈述摘要、原审核决定、页码、证据数量和 candidate hash。不得跨文档搜索，不使用 raw block 作为正式知识。

若管理员选择未采用候选创建补充草案：

- 扩展 evidence selection JSON 支持 `candidate_ref`；
- 当前 `resolve_repair_evidence_selections()` 不认识该 kind，实现必须显式新增并默认拒绝其他未知 kind；
- 后端从 immutable `knowledge_item_drafts.json` 重新读取 item/ref，不信客户端提交的 claim/quote；
- 按请求中的 expected candidate hash 做 drift guard，重算 quote hash，验证 source role allow-list、scope/structure ownership 和 document/run/version binding；
- 创建普通 `omission` repair revision；
- revision 仍是 awaiting review，创建者不能批准；
- 不直接改原 human decision artifact，也不直接写 approved item。

如果 candidate 已 approved，只允许转为 `retrieval_followup` 或继续人工判断，不重复创建知识。

### 3.7 相关章节重蒸馏

新增 admin API：

```text
POST /documents/{document_id}/remediation-cases/{case_id}/redistill
body: { mode: "related" | "full", selected_structure_node_ids?: [] }
```

服务必须锁定 case/version/document 并验证：

- case 属于当前文档；
- current version 未漂移；
- source file 仍可访问；
- related 模式能够从已固定 identities 得到安全节点，或管理员明确提供节点；
- 新 run 与 current collection 完全隔离。

创建后只返回新 run 的 `next_action=confirm_scope`，不自动调用模型、不自动批准、不自动激活。

### 3.8 重测会话

新增：

```text
POST /documents/{document_id}/remediation-cases/{case_id}/retest-session
```

服务端先用现有 `resolve_chat_context()` 解析 current-version-pinned context，再调用 `create_session()` 创建会话。两者缺一不可。

case `context_json` 是 Text/JSON 且已有 `scope_hash`、`source_manifest_id`。追加 `retest_session_id`、`retest_version_id`、`retest_collection_content_hash` 时必须在锁内 read-modify-write，复用一个 merge helper 并保留所有既有键；不得整体覆盖 context JSON，也不得覆盖原问题/原回答审计字段。

API 返回 session ID 和原问题文本。前端把问题作为 composer draft，不自动发送。

## 4. 前端实现

### 4.1 路由与组件

新增：

- `frontend/src/app/(admin)/document-distillation/documents/[documentId]/page.tsx`
- `DocumentDistillationWorkspaceList`
- `DocumentDistillationIntakeDialog`
- `DocumentDistillationOverview`
- `DocumentContentReview`
- `DocumentFeedbackWorkspace`
- 复用并收敛 `DocumentVersionPanel`、`DocumentRepairWorkspace`

现有 monolithic page 中的业务逻辑拆入上述组件；不复制 API 状态机。

### 4.2 UI 纪律

- 页面区段不做浮动卡片墙；用表格、分栏、tabs 和 sticky action bar。
- 卡片圆角不超过现有设计系统标准。
- 每个页面/页签恰好一个视觉 primary action。
- 次要动作使用 icon button、菜单或低强调按钮。
- 不使用超大 pill 按钮、营销 hero、功能说明大段文字。
- 中文状态先讲用户含义，再在技术详情显示机器码。
- 列表长文本可截断，但 hover/focus 或详情必须能看到完整陈述；证据详情显示完整可滚动原文，不用无意义的短 excerpt 替代。
- 桌面和移动端均不得出现按钮溢出、文字遮挡或三栏强塞。

### 4.3 URL 状态

`tab`、`case`、`item` 和可选 `query` 写入 URL，刷新和从 Chat 回跳后保持定位。`run_id` 不写入用户可编辑 query；路由从 document workspace 响应解析当前 run。

### 4.4 普通 Chat 隔离

- 当前反馈栏主要依赖 `single_document_validation` context，不能把“该 context 只能由 admin 创建”当作前端权限门。新反馈回链必须同时显式检查 `single_document_validation` 和当前用户 `role === "admin"`。
- 普通 Chat、default Agent、pinned Skill、文件 Chat、多文档临时问答不渲染 admin 处理入口。
- 新的 prefill draft 只由显式 retest session 响应触发，不能读取任意 URL 文本并自动发送。

## 5. 权限与安全不变量

以下任何一条失败都必须停止开发或判定不可合并：

1. routine UI 仍要求用户输入 run ID、collection ID、manifest ID 或 item ID。
2. 未认证或非 admin 请求能访问 intake、审核、反馈修复、redistill、发布版本或 Skill 发布。
3. 工作台聚合响应泄露本机绝对路径、source packet、raw model output、quote/claim excerpt、review note、provider URL 或 secret。
4. pending/revise/rejected/stale/evidence-incomplete knowledge 能进入 current 文档 Chat 或 Skill。
5. raw structural block 被显示成正式答案或正式 citation。
6. feedback、related candidate 或 redistill 动作能自动批准、激活或修改知识。
7. candidate-assisted repair 信任客户端提交的 claim/quote，而不从固定 artifact 重读并校验 hash。
8. repair 创建者能批准自己的 revision。
9. 发布已审核版本出现部分提交。
10. redistill 无法确定相关范围时自动退化为全文。
11. 新版本或 repair 让旧 Chat 会话静默切换版本/content hash。
12. Chat 发布与 Skill 发布被合并成一个不可区分动作。
13. 普通 Chat/Agent/Skill/多文档问答出现蒸馏审核控件或行为变化。

## 6. 非目标

本期明确不做：

- 新 PDF 解析引擎、OCR 重构或表格识别研究；
- 检索公式、embedding、reranker、GraphRAG 或准确率评测；
- 自动 LLM 判定反馈或自动修复知识；
- 通用工单系统、通知中心、SLA 或复杂任务分派；
- 新的知识表、反馈表、版本表或权限平台；
- 多文档知识融合或冲突裁决；
- 完整 Method Bundle / 决策流程编译；
- clinical hard finding、rule_assets、rule publishing；
- 非管理员正式医院共享权限证明；
- 全站设计系统重构。

## 7. 实施任务

### T0：基线和契约

- 固定 `origin/main`、当前页面截图和关键 API response fixtures。
- 为 workspace/intake/publish/related-candidate/redistill/retest 定义 source-safe schema。
- 记录现有 DB counts、rule counts、current document/version、现有 open feedback 数。
- 写普通 Chat、Skill、版本 pinning 和 approved-only 不变量的回归测试骨架。

### T1：工作台聚合与 intake（Checkpoint A）

- 实现只读 workspace service 和三条 GET API。
- 实现服务端生成 run identity 的 intake API。
- 在 manifest 中建立 document governance binding。
- 兼容现有 run，并把 unregistered run 作为可发现的文档任务显示。
- 测 traversal/symlink、损坏 run 隔离、响应脱敏、GET 零副作用。

### T2：文档列表与详情骨架

- 重写 `/document-distillation` 为文档/待办列表。
- 新建 document detail route 和四个 tabs。
- 实现 intake dialog、URL state、technical details disclosure。
- 删除 routine UI 的 run ID 输入和巨型混合表单。

### T3：内容审核与发布编排（Checkpoint B）

- review summary 增加安全陈述摘要。
- 实现搜索/筛选、可扫描列表、完整证据详情和 sticky footer。
- 删除 `selectedApprovalIds` 和“批准所选 N 条”。
- 实现 publish-reviewed-version preview/apply 与原子 rollback。
- 发布后刷新 current version，并保留独立 Chat 验收和 Skill 发布动作。

### T4：文档级反馈与候选核对（Checkpoint C）

- 文档级 feedback list/deep link。
- related candidate 查询和状态展示。
- approved 候选走 retrieval/answer follow-up；未采用候选可创建 omission repair draft。
- 复用现有 repair workspace 的 claim/citation/omission/retraction、独立复核和完成反馈。

### T5：相关章节重蒸馏与重测

- 实现 redistill API、范围推导和人工 fallback。
- 新 run 自动绑定同一 document，但不自动启动或发布。
- 实现 retest session，原问题进入 composer draft。
- 从 Chat feedback 显示 admin-only exact-case deep link。

### T6：前端体验与可访问性

- 验证桌面 1440/1280、平板 768、移动 390 viewport。
- 键盘可达 tabs、candidate list、evidence selection、sticky action。
- 检查所有按钮文本、confirm dialog、loading、empty、error、partial failure 状态。
- 确保完整陈述和完整证据在 hover/focus/detail 中可访问。

### T7：端到端验收与 closeout

- 用真实非 PPI 文档跑完整主链：intake -> scope -> distill -> review -> publish -> Chat。
- 对一条 Chat 反馈跑：deep link -> related candidate -> local repair -> independent approval -> retest -> close。
- 对另一条反馈跑：related section redistill -> review -> new version -> retest。
- 验证 Skill publish 仍是独立动作，旧绑定不自动迁移。
- 输出 source-safe closeout，明确证明与未证明内容。

### 7.1 Checkpoint 纪律

这三个 checkpoint 是同一分支内的承重停机点，不是新增三个 Phase：

- **A：文档入口成立**。workspace/intake/list/detail 测试全绿，routine UI 已不需要 run ID，才进入 B。
- **B：原子发布成立**。preview/apply、already-applied、decision drift、注入失败 rollback 全绿，才进入 C。
- **C：反馈闭环成立**。candidate drift/role/document guard、redistill fail-closed、context JSON merge、retest pinning 全绿，才做最终 E2E。

每个 checkpoint 完成即运行目标测试并记录结果，但不单独合并、不另开分支、不要求一轮完整 Claude Review。最终交付只进行一次覆盖全部 checkpoint 的开发后对抗性 Review。

## 8. 测试门

### 8.1 后端

- workspace list 不泄露 forbidden content，损坏 run 不拖垮列表。
- intake 自动生成合法 run ID，创建/复用正确 document，客户端不能指定路径。
- 同一 logical source key intake 得到同一 document ID，不同 logical source key 得到不同 document ID；已有文档的新版本必须由显式 document selection 绑定，不能仅凭新文件 hash 猜测。
- existing document intake 不新建错误逻辑文档。
- legacy/non-scope run 可发现但不可进入 publish-reviewed-version。
- review summary 有安全 statement，不含 quote/raw。
- publish preview 零写入；apply 原子完成 import/approval/register/activate；注入任一步失败全回滚。
- 未完成审核、coverage blocked、hash drift、go=false 均不能发布。
- document feedback 只返回该文档版本链的 cases。
- related candidates 的 accept/revise/reject/未审核桶由 draft + reviewer decision artifacts 确定性派生。
- candidate hash 漂移、未知 evidence kind、非 allow-listed source role、跨文档 candidate ref 均拒绝。
- related candidates 不跨文档、不信客户端 evidence。
- candidate-assisted repair 仍 pending + independent review。
- redistill 相关范围不明时 fail closed，不自动全文。
- retest 固定 current version 和 content hash，旧 session 不 rebind；context JSON merge 后原 `scope_hash`、`source_manifest_id` 仍存在。
- rule_assets/rule_collections/production retrieval indexes 无新增写入。

### 8.2 前端

- 首页不存在可编辑“运行标识”。
- 文档列表可直接打开当前任务。
- 每个 surface 恰好一个 primary action。
- 内容列表主标题是 statement，不是 `item_type`。
- 接受决定无需第二次 checkbox；页面不存在“批准所选 N 条”。
- 未满足门时发布按钮禁用并说明原因。
- `?tab=feedback&case=...` 打开精确 case；`?tab=review&item=...` 打开精确 item。
- 非 admin 和非 single-document-validation Chat 不显示处理入口。
- full quote/statement 可通过 detail/expand 读取。
- 通过同一个 `ChatView` 分别覆盖 normal、default Agent、file、pinned Skill、multi-document 五种模式，均不得显示 admin 反馈处理入口或改变行为。
- single-document-validation 只有在 admin role 下才显示精确 case 深链。

### 8.3 E2E

至少证明：

1. 新用户不知道任何 ID，也能完成从上传到 Chat 验收。
2. 302 条候选场景可搜索、筛选、连续审核并清楚发布。
3. downvote 后从 Chat 一次点击到正确文档和 case。
4. 既有候选可避免无意义重蒸馏，且不能绕过独立复核。
5. 必须重蒸馏时只处理相关章节，新版本生效前 current 不变。
6. 修复后能用原问题新建 pinned Chat 重测并显式关闭 case。

## 9. 验收标准

1. `/document-distillation` 首屏不再暴露 run-level 操作表单。
2. routine UI 全程不需要用户输入或记忆任何内部 ID。
3. 用户可从文档列表看清“现在该做什么”。
4. 候选审核、接受和发布之间只有一套可解释语义。
5. Chat 反馈可定位、可追踪、可局部修复、可按章节重蒸馏、可重测。
6. feedback 不自动改变知识；repair 独立复核不变。
7. 只有 current + approved + support-only + non-stale + evidence-complete 内容可被 Chat/Skill 消费。
8. Skill 发布、Chat 验收、版本激活仍是边界清楚的独立动作。
9. 普通 Chat 和现有 Skill 工作流零行为回归。
10. 无新业务表、无新检索/解析框架、无脱离主线的平台化扩张。

## 10. Closeout 必须诚实说明

### Proven

- 文档优先主流程可用；
- 无需内部标识；
- 审核发布闭环；
- feedback -> related candidate/local repair/redistill -> retest 闭环；
- approved-only、版本固定、独立修复审核和 Chat/Skill 边界未回退。

### Not Proven

- 蒸馏本身的医学完整率或召回率；
- 检索对所有改写问法的准确率；
- OCR/复杂表格的通用能力；
- 多文档临床冲突裁决；
- 跨用户正式权限模型；
- 医院生产部署、临床签核或 hard-finding 能力。

## 11. Claude 首轮 Review 的判定重点

Claude 必须从当前代码重新验证，而不是信任本计划中的断言：

1. 文档能否从 intake 开始成为真正的主对象，而不是只在 UI 隐藏 run ID。
2. publish-reviewed-version 是否能复用现有服务并保证原子性、幂等和 drift guard。
3. 取消二次选择后，accept 语义是否足以安全定义发布集合。
4. related candidate -> repair revision 是否会绕过原始审核或独立批准。
5. redistill 是否真正按相关章节 fail-closed，且不会改 current。
6. retest 对 local repair 与 new-version redistill 两种情况是否都正确 pinning。
7. 工作台聚合是否会泄露 local-only/copyright/路径信息或产生 GET 副作用。
8. 普通 Chat、Skill、多文档问答和现有版本生命周期是否保持隔离。
9. 本期是否仍能在一个开发周期完成；如不能，指出必须拆分的承重边界，而不是按前后端机械拆分。
10. 是否存在更短且同样正确的路径；不得把本期扩成通用任务平台、检索研究或新知识架构。
