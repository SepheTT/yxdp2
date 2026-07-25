# 文档原文 RAG + 可选定向整理实施计划（修订版）

> 状态：已按第三轮评审修订，待最终闭环复审，未授权实施
> 日期：2026-07-25
> 修订依据：三轮只读评审及“上传后不应立即蒸馏”的用户流程确认
> 范围约束：只完成原文 RAG、可选定向摘取、人工审核和当前派生文档发布；不扩建通用知识治理平台。

## 1. 目标

用户上传文档后，系统先独立完成解析、Document IR、原文切片和检索索引，使文档立即可用于 RAG。只有用户提出明确的信息整理目标时，系统才定位相关原文、请求模型授权、执行有限摘取，并在人工审核后形成一份当前派生文档。

默认路径是“上传后直接问文档”，不是“上传后立即蒸馏”。

## 2. 本轮冻结的产品决策

### 2.1 两条路径彼此独立

```mermaid
flowchart LR
    A["上传文档"] --> B["解析并建立原文索引"]
    B --> C["原文可直接问答"]

    C --> D["用户可选：创建定向整理"]
    D --> E["填写整理目标"]
    E --> F["系统建议相关章节、表格和页面"]
    F --> G["用户确认范围"]
    G --> H["授权并只摘取确认范围"]
    H --> I["逐条核对原文"]
    I --> J["发布当前派生文档"]

    C --> K["双层 RAG"]
    J --> K
```

- `source_ingest` 不依赖摘取模型，不创建知识条目。
- `targeted_derivation` 必须由用户主动发起。
- 向量检索只用于定位，摘取模型必须回读原始 Document IR。
- 未审核内容不得进入 RAG。
- 发布派生文档后，原文检索层仍然存在。

### 2.2 本次只维护一份当前派生文档

为控制范围，本次不实现一份原文对应多份同时生效的派生文档。

- 一份原文最多有一个正在进行的定向整理草稿。
- 创建草稿必须在文档行锁内检查现有非终态 `targeted_derivation`；存在时返回 `409 targeted_draft_already_active`。
- targeted 状态冻结为：
  - 非终态：`prepared`、`running`、`review_pending`、`partially_failed`、`source_stale`。
  - 终态：`published`、`discarded`、`cancelled`。
  - 可重试失败使用 `partially_failed`，不能因为写入笼统 `failed` 就绕过单草稿约束；用户明确放弃后才进入 `discarded` 或 `cancelled`。
- 首次发布后形成当前派生文档。
- 再次定向整理属于“重新整理”，发布时替换当前派生文档。
- 重新整理前必须展示旧内容将被替换的明确提示和当前条目数量。
- 已存在 current version 时，创建草稿和发布请求都必须携带非空且匹配的 `expected_current_version_id`；缺失或过期均返回 409。只有首次发布允许显式 `null`。
- 复用现有版本与回滚能力保存旧结果，但旧结果不同时参与 RAG。
- 不做自动追加、自动合并、冲突合并或多派生文档管理。

这是 MVP 的显式限制，不能静默覆盖。

### 2.3 派生文档不是第二套主数据

- 数据库中的批准知识条目、current version 和现有投影是唯一事实来源。
- “派生文档”是从当前批准条目按章节组装出的页面视图。
- 不新增 canonical `derived_document.json`。
- 如现有发布链路需要运行快照，只允许生成可重建的审计产物，不能作为 UI 或 RAG 的主读取源。

### 2.4 表格只做最小必要支持

本次不建设表格编辑器，也不重建可编辑表格。

- 原文索引继续使用现有表格行、表头路径、表题和表注。
- 表格摘取结果转换为可审核的归一化陈述。
- 只有 `structure_status=structured` 的表格可以进入模型摘取。
- `needs_human_review`、`parse_failed`、`placeholder` 表格必须在模型调用前阻断，并引导用户重新解析或完成人工结构确认。
- source reference 必须密封保留 `table_id`、`row_id`、`cell_ids`、`cell_header_paths` 和页码。
- 发布时重新从源解析记录核对这些字段及其 hash。
- 审核时必须能看到相关表头、行内容和原文表格位置。

这解决表格内容难以直接切片理解的问题，但不扩展为通用表格重构产品。

### 2.5 “当前源运行”只有一个确定解析规则

新增共享只读合同：

```text
resolve_current_source_run(document_id, lock=false)
```

候选与选择规则：

1. 只考虑绑定到该文档的 `source_ingest`，以及兼容的历史“自身拥有 parse row”的旧运行；`targeted_derivation` 永远不是源运行。
2. parse row 必须属于该文档，`parse_status=success`，源文件 hash 和 Document IR hash 必须有效。
3. 按 `document_parse_runs.created_at DESC, parse_run_id DESC` 从成功候选中确定唯一当前源运行，不使用运行目录的 `updated_at`。
4. 较新的失败上传不会替换最近一次成功源运行；列表同时显示“新版本处理失败，当前仍使用上一成功版本”。
5. 没有成功候选时返回明确的 `source_run_not_ready`，不得回退到任意最新运行。

所有 source-only chat、范围预览、索引重试、定向运行创建和 workspace 状态必须调用同一个 resolver。

这里的“成功源”指 parse 成功。若新源 parse 已成功但索引失败，它仍成为当前内容身份，问答暂时阻断并提供索引重试；不得继续用旧源回答而让用户误以为答案来自新文件。

“新源成功提交”与“新建问答会话固定源身份”必须共享同一个线性化边界：

- `persist_parse_run()` 在让新的 parse row 进入可提交事务前，必须锁定对应 `distilled_documents` 文档行，并持锁到 parse row、结构记录和事务提交完成。
- `POST /documents/{document_id}/chat-session` 必须调用 `resolve_current_source_run(..., lock=true)`，并在持有同一文档行锁、同一数据库事务和同一连接期间生成 context、写入 `chat_sessions.document_context_json` 并提交。
- 不得先用 `lock=false` 解析源身份、释放连接后再创建 session。

因此两者并发时按文档行锁顺序线性化：若新 parse 先提交，新会话必须固定新源；若会话先提交，它可以固定旧源，并作为既有历史会话继续保持不漂移。

当新的源运行成功后：

- 新建问答会话使用新源运行。
- 已存在的 source-only 会话继续固定在原 `source_run_id`，不静默漂移历史答案。
- 尚未创建运行的 scope preview 立即失效。
- 已创建的定向草稿标记为 source stale，禁止继续执行或发布，要求重新定位范围。

## 3. 用户完整操作流程

### 3.1 上传

上传弹窗标题为“上传文档”，常用区只包含：

- 文件。
- 文档标题。
- 权限范围。
- 文档类型。

解析策略放入“高级设置”。

- 本地快速解析不要求任何模型授权。
- 只有选择需要外部 OCR/VLM 的解析策略时，才显示对应解析传输授权。
- 上传阶段不选择摘取模型、不填写整理目标、不授权定向摘取。

主按钮为“上传并解析”。

### 3.2 原文准备

系统自动完成：

1. 解析文档。
2. 生成并持久化 Document IR。
3. 建立段落和表格行原文索引。
4. 根据索引回执确定是否可问答。

用户看到独立状态：

```text
上传中 → 解析中 → 建立索引 → 可问答
                         └→ 索引失败
```

原文 readiness 规则：

- `chunk_count > 0` 且 `retrieval_mode=hybrid`：可问答。
- `chunk_count > 0` 且 `retrieval_mode=lexical_only`：可问答，显示“当前使用关键词检索”。
- `chunk_count=0` 或 `retrieval_mode=failed`：不可问答，显示“重新建立索引”。

### 3.3 直接问文档

原文可用后，主操作为：

- “问这份文档”。
- “创建定向整理”。

用户可以永久只使用原文问答，不需要创建派生文档。

问答同时展示原文页码和摘录，不把“未检索到”解释为“文档不存在”。

source-only 会话行为：

- 会话创建时固定 `source_run_id`、`parse_run_id`、`document_ir_hash`、`source_file_id` 和源文件 hash。
- 后续源文档更新不会把历史会话静默切换到新版本；用户从文档页新建会话才使用新源运行。
- 历史消息继续使用消息中已固定的原文候选与来源身份。
- 点击来源时优先按 `source_run_id + paragraph_id` 从数据库原文检索块或解析记录读取；运行目录存在时可以补充完整结构块，但运行目录不是回答和来源点击的唯一依赖。
- 点赞/点踩继续复用现有文档消息反馈表。
- source-only 点踩只记录原文检索反馈、问题类型和来源身份，不创建要求 `version_id` 的派生版本 remediation case，也不自动触发蒸馏。

### 3.4 可选：创建定向整理

用户点击“创建定向整理”后填写自然语言目标，例如：

> 只整理慢性酒精相关性脑损害的诊断标准、评估量表、治疗与监测要求。

目标不能为空。

系统使用该文档的原文索引分别定位目标中的相关主题，合并并去重建议范围。建议列表默认选中，每项显示：

- 章节或表格名称。
- 页码。
- 命中预览。
- 是否纳入本次整理。

系统必须显示：

> 这是系统建议范围，可能遗漏未召回内容。你可以查看全文目录并补充。

用户可以：

- 直接按建议范围开始。
- 取消无关范围。
- 从全文目录手动添加章节或表格。
- 修改目标并重新定位。

目标一旦修改，旧建议范围立即失效。空范围不能开始，也不得回退全文。

### 3.5 授权并开始

用户确认目标和范围后才展示摘取模型授权。

- 使用现有 `document_distillation_extract` 任务路由选择平台配置模型。
- targeted MVP 固定 `review_mode=human_only`；人工审核就是质量门禁，不额外启动 `document_distillation_review` 第二模型。
- UI 不新增模型选择器。
- 不得路由到或保留 `MiniMax-M2.7`。
- 授权快照只绑定本次定向整理，不回写源文档上传授权。

开始前显示：

- 将处理多少个章节、表格和执行单元。
- 模型请求的最大数量。
- “可以离开页面，任务会继续运行”。

### 3.6 审核

审核页复用现有 `DocumentContentReview`，不另建审核中心。

桌面端使用“候选列表 + 原文证据面板”；窄屏使用“候选列表 + 原文抽屉”。

每条内容展示：

- 整理后的陈述。
- 所属章节。
- 页码与原文定位。
- 原文摘录。
- 表格来源时的表头路径与相关行。
- “查看原文”。

审核动作：

- 保留。
- 编辑后保留。
- 不采用。

“编辑后保留”只允许修改陈述文本，不允许修改或删除 source reference。确认时必须勾选：

> 我已核对原文，修改后的陈述仍由所示原文直接支持。

批量“不采用”可以保留；本次不新增绕过原文核对的批量“保留”。

### 3.7 发布和重新整理

发布前显示：

- 保留条目数。
- 编辑后保留条目数。
- 不采用条目数。
- 当前目标和来源版本。

只有所有候选已有最终决策、所有目标单元均为终态时才能发布。

如果已经存在当前派生文档：

- 入口文案改为“重新定向整理”。
- 开始前提示“发布新结果会替换当前整理结果”。
- 发布前再次显示将被替换的当前条目数量。
- 创建草稿和发布都要求客户端提交页面读取到的 `expected_current_version_id`。
- 服务端在文档行锁内拒绝第二份非终态草稿，并对缺失或过期 expected 值 fail closed。

## 4. 核心数据与身份关系

### 4.1 源运行

`source_ingest` 拥有：

- 上传文件绑定。
- `parse_run_id`。
- Document IR 和结构映射。
- 原文检索索引及回执。

最小 manifest 字段：

```json
{
  "run_kind": "source_ingest",
  "run_id": "source_run_id",
  "document_id": "...",
  "parse_run_id": "...",
  "document_ir_hash": "..."
}
```

原文索引回执必须绑定同一身份：

```json
{
  "document_id": "...",
  "source_run_id": "...",
  "parse_run_id": "...",
  "document_ir_hash": "...",
  "chunk_count": 314,
  "retrieval_mode": "hybrid"
}
```

### 4.2 定向整理运行

`targeted_derivation` 只拥有：

- 用户目标。
- 用户确认范围。
- 模型调用与回执。
- 候选条目。
- 人工审核决策。

最小绑定：

```json
{
  "run_kind": "targeted_derivation",
  "targeted_status": "prepared",
  "document_id": "...",
  "source_run_id": "...",
  "source_parse_run_id": "...",
  "source_document_ir_hash": "...",
  "objective_text": "...",
  "objective_hash": "...",
  "expected_current_version_id": "..."
}
```

定向运行通过只读 resolver 读取源运行的 Document IR，不复制、不重解析、不修改源运行产物。

创建定向运行时，后端必须在文档行锁内：

1. 调用 `resolve_current_source_run(document_id, lock=true)`。
2. 校验请求绑定仍等于当前成功源运行。
3. 检查不存在另一份非终态 `targeted_derivation`。
4. 检查 `expected_current_version_id` 的 fail-closed 语义。
5. 通过后才创建运行目录和 manifest。

### 4.3 发布后的原文定位

派生 version 的 `parse_run_id` 必须继续指向源解析运行。

文档问答和默认 Agent 均按以下关系解析原文层：

```text
distilled_document_versions.parse_run_id
  → document_parse_runs.distillation_run_id
  → source_run_id
  → document_source 索引
```

不得再把派生 version 的 `run_id` 直接当作原文索引运行。

### 4.4 执行单元持久化合同

每个执行单元必须保存：

```json
{
  "unit_id": "...",
  "input_hash": "...",
  "status": "pending|running|completed_with_items|completed_no_relevant_content|failed",
  "normal_receipt_hash": "...",
  "repair_receipt_hash": "...",
  "call_count": 0,
  "candidate_item_ids": [],
  "error_code": ""
}
```

保存位置为运行目录内的 `targeted_unit_state.json`；所有读取、判定和原子写回均复用现有 `run_lock()`，不新增数据库表或通用调度状态机。该文件是未发布运行的恢复账本，不是发布后 current derived 的事实来源。

精确复用条件：

- `unit_id`、`input_hash`、`source_run_id`、`source_document_ir_hash`、`objective_hash`、prompt hash 和模型解析快照全部一致。
- 正常收据存在且 hash/audit 验证通过时不得重复正常调用。
- 修复收据仅在同一正常收据失败原因下复用。
- `call_count` 在任何重启、重试和恢复后都不得超过 2。

运行级稳定去重键为：

```text
hash(item_type + normalized_statement + sorted(evidence_span_ids))
```

不得只依赖单执行单元内的 `source_record_id` 去重。

## 5. 后端修改

### 5.1 拆分上传解析与摘取模型预检

当前 `prepare_preflight()` 同时承担解析、IR、原文索引和摘取模型解析。修改为两个明确阶段：

#### `prepare_source_ingest`

- 校验上传文件和解析授权。
- 解析并持久化 Document IR。
- 持久化 parse row 和结构记录时取得文档行锁，直到该 source identity 提交可见。
- 建立结构映射。
- 建立原文检索索引。
- 写入 source readiness。
- 不调用 `resolve_attempt_targets()`。
- 不要求 `model_transmission_authorized`。

#### `prepare_targeted_derivation`

- 校验目标、范围和源运行绑定。
- 此时才调用 `resolve_attempt_targets()`。
- 绑定模型授权快照。
- 生成目标执行单元。

兼容要求：

- 保留旧 full distillation API 和内部调用路径。
- 不改变 legacy/full 运行的授权语义。
- 不把这次拆分扩展成通用管线框架。

### 5.2 当前源运行 resolver

在现有 lifecycle/workspace 责任域内新增并共享：

```python
resolve_current_source_run(conn, document_id, *, lock=False)
```

返回至少包含：

- `document_id`
- `source_run_id`
- `parse_run_id`
- `document_ir_hash`
- `source_file_id`
- `source_file_sha256`
- `parse_status`
- `source_index_status`

实现必须以 `document_parse_runs` 为排序和身份主链，再校验源运行分类与索引状态；不得继续使用 workspace 中所有运行的 `updated_at` 推测当前源。

当 `lock=true` 时先锁定 `distilled_documents` 对应文档行，再完成：

- 当前成功源解析。
- current derived version。
- 非终态 targeted draft。

创建草稿和发布都使用这一个锁边界。不得在检查完成后释放锁、再创建运行或激活版本。

新 parse identity 的提交与 source-only session 创建也使用该文档行锁，但只覆盖各自短事务；不得在文档解析、模型调用或索引构建全过程长期持锁。

### 5.3 source-only 问答上下文

保留现有：

```text
POST /api/v1/document-distillation/documents/{document_id}/chat-session
```

该入口必须在单一数据库事务中：

1. 调用 `resolve_current_source_run(conn, document_id, lock=true)`。
2. 从锁内解析结果构造 source-only 或 published dual-layer context。
3. 使用同一 `conn` 写入 `chat_sessions.document_context_json`。
4. 提交 session 后才释放文档行锁。

扩展 `resolve_chat_context()`：

- 没有 current derived version，但有可用源运行时，返回 source-only context。
- 有 current derived version 时，保留 `context_type=distilled_document_validation`，但通过 `version.parse_run_id` 增加精确 `source_run_id + source_parse_run_id + source_document_ir_hash`，返回 source run + approved projection 的 dual-layer context。
- published context 可保留派生 `run_id` 供兼容审计，但任何原文检索和定位都只能使用新增的 source 身份，不能把派生 run 当源运行。

最小 source-only context：

```json
{
  "context_type": "document_source_qa",
  "document_id": "...",
  "source_run_id": "...",
  "parse_run_id": "...",
  "document_ir_hash": "...",
  "source_file_id": "...",
  "source_file_sha256": "...",
  "retrieval_mode": "document_source"
}
```

`build_document_grounded_answer()` 必须使用显式 `source_run_id`，不再隐式把 `context.run_id` 当作原文运行。

同时修改 `backend/app/api/v1/chat.py` 的真实 Chat 分发：

- `_document_context()` 接受 `document_source_qa` 与现有 `distilled_document_validation`。
- `_prepare_document_context_for_stream()` 按 `context_type` 显式分发：
  - `document_source_qa` → `validate_pinned_source_context()`
  - `distilled_document_validation` → 现有 `validate_pinned_context()`
- `_handle_document_grounded_turn()` 不再无条件要求 current version，也不把派生 `run_id` 当作源目录。
- source-only 回答直接用数据库中精确 `source_run_id` 的 retrieval chunks；运行目录缺失不能导致已索引文档无法回答。
- `_document_run_dir()` 对 source-only 只解析 `source_run_id`，且仅作为可选的完整原文补充来源。

新增 `validate_pinned_source_context()`：

- 校验文档和文件可见性。
- 校验 `source_run_id`、`parse_run_id`、`document_ir_hash` 的精确 DB 绑定。
- 校验该源运行的检索块仍存在。
- 不要求它仍是“当前源运行”，从而保证历史会话固定版本可继续使用。
- 不升级或改写历史 source-only context。

来源点击：

- 继续使用消息 artifact 中已经密封的 `source_key`、quote hash 和 paragraph identity。
- 完整块优先从 `document_blocks`、`document_tables`、`document_table_cells` 或精确 `retrieval_chunks` 读取。
- 运行目录存在时可补充 locator，但运行目录缺失时仍能返回消息中已验证的摘录或 DB 原文块。

反馈：

- 点赞/点踩继续写入现有 `document_chat_message_feedback`。
- `document_source_qa` 点踩不调用要求 `version_id` 的 `create_remediation_case()`；`remediation_case_id=null`。
- 保留 issue type、note、message/source identity，供后续人工诊断检索或解析问题。
- 不自动创建蒸馏、修复或重解析任务。

### 5.4 原文索引恢复

增加一个文档级严格重试入口：

```text
POST /api/v1/document-distillation/documents/{document_id}/source-index/retry
```

不得直接复用当前会重建 Document IR 的宽松 `ensure_document_source_index()` 路径。新增严格模式或独立函数：

```python
retry_document_source_index(conn, source_run_id, parse_run_id, document_ir_hash)
```

规则：

- 先调用 `resolve_current_source_run()` 并核对请求身份。
- `document_ir.json`、manifest、DB parse row 或 hash 任一缺失/漂移时返回 `409 source_reparse_required`。
- 成功旧收据只有在 `document_id + source_run_id + parse_run_id + document_ir_hash` 全部一致且 DB chunks 存在时才可复用。
- 重试只根据已验证且不可修改的 Document IR 重建 PG/Qdrant 索引。
- 禁止从 `source_packet.json` 重建或写回 Document IR。
- 不重新解析文档、不开始定向整理。

### 5.5 定向范围预览

在创建运行之前提供只读范围预览，避免用户关闭弹窗后留下空草稿：

```text
POST /api/v1/document-distillation/documents/{document_id}/targeted-scope-preview
```

请求：

```json
{
  "objective_text": "..."
}
```

响应至少包含：

- `source_run_id`
- `parse_run_id`
- `document_ir_hash`
- `expected_current_version_id`，无 current 时显式为 `null`
- `objective_hash`
- 建议结构节点及命中预览
- 建议章节、表格和执行单元计数

建议范围生成规则：

1. 将包含多个明确子目标的输入拆成有限查询单元。
2. 对每个查询单元使用现有原文混合检索。
3. 根据 `block_id`、`table_id`、`row_id` 映射回结构节点。
4. 做有限相邻扩展。
5. 合并去重，不调用额外 LLM。

如果无命中，返回可理解的空结果，不创建运行。

### 5.6 创建定向整理

用户确认范围后调用：

```text
POST /api/v1/document-distillation/documents/{document_id}/targeted-derivations
```

请求包含：

- `objective_text`
- `objective_hash`
- `source_run_id`
- `parse_run_id`
- `document_ir_hash`
- `selected_structure_node_ids`
- `model_transmission_authorized`
- `expected_current_version_id`

后端重新校验全部 hash 和文档归属后才创建运行。

创建操作必须在文档行锁中重新执行当前源解析、current version CAS 和活动草稿检查。不能相信 preview 时的状态。

创建和发布请求 schema 中 `expected_current_version_id` 必须是“字段必传、值可为 null”，从协议层区分“首次操作显式 null”和“调用方遗漏字段”。

范围合同复用现有 `selected` 语义：

- 目标必填。
- 选中节点必填。
- 完整性仍使用现有 `selected_accounting`，UI 称“确认范围处理完成”。
- 不修改现有 `custom` 空选择回退行为，避免扩大兼容影响。

### 5.7 有限摘取

执行器只处理选中范围经过现有 token 预算拆分出的执行单元。

每个执行单元：

- 一次正常摘取调用。
- 只有 JSON/schema/evidence 校验失败时允许一次修复调用。
- 不因为“可能还有更多知识”继续调用。
- 最大模型调用数为 `执行单元数 × 2`。

节点终态：

- `completed_with_items`
- `completed_no_relevant_content`
- `failed`

持久化要求：

- 每次调用前先持久化 4.4 定义的 `unit_id + input_hash + status + receipt_hash + call_count`。
- 已完成单元重试时不得重新调用；`completed_no_relevant_content` 也是可复用成功终态。
- 失败重试只处理失败单元。
- 已存在且完整身份、prompt、模型解析快照均匹配的模型回执必须精确复用。
- 正常调用与修复调用的累计 `call_count` 在进程重启和队列重投后仍不得超过 2。
- 候选写入前使用运行级稳定去重键去重；`source_record_id` 只作为来源身份，不能作为唯一去重合同。

并发或进程崩溃恢复时，执行器必须先锁定执行单元记录再判定“复用、修复或失败”，避免同一单元获得两次正常调用。

### 5.8 编辑后保留

扩展现有人工审核决策，不建立通用编辑模型：

```json
{
  "item_id": "...",
  "action": "accept",
  "revised_statement_text": "可选；为空表示原文保留",
  "reviewer_attested_source_support": true,
  "pdf_spot_check_passed": true,
  "expected_item_hash": "...",
  "expected_source_refs_hash": "..."
}
```

规则：

- 只有 `action=accept` 可以携带 `revised_statement_text`。
- 修改文本不能为空，不能与原文完全相同。
- source references 不可由客户端提交覆盖。
- 修改后必须重新计算批准条目的内容哈希。
- 原始陈述、修改陈述、审核人和时间均保留。
- 发布导入时将最终陈述写入 `knowledge_items.claim_text`，并把 `action`、原始陈述、修改陈述、attestation、审核人和时间写入现有 `knowledge_items.review_decision_json`；不新增审核表。
- `revise` 继续保留旧流程“稍后处理”的兼容语义，不作为本次“编辑后保留”。

### 5.9 发布

复用 `publish_reviewed_distillation_version()`、现有 collection/version 和批准知识投影。

不得让定向运行直接复用当前按 `derivation_run_id` 查询 parse row、并要求全文 `coverage_complete` 的 `_validate_db_coverage_gate()`。保留该门禁给 legacy/full 路径，并新增窄入口：

```python
_validate_targeted_publish_gate(
    conn,
    *,
    document_id,
    derivation_run_id,
    source_run_id,
    source_parse_run_id,
    source_document_ir_hash,
)
```

定向门禁只校验两类事实：

1. **源身份有效**
   - 用 `source_parse_run_id` 读取 `document_parse_runs`，而不是用 `derivation_run_id` 查 parse row。
   - parse row 必须属于 `document_id + source_run_id`，且解析成功。
   - `source_file_id`、源文件 hash、`source_document_ir_hash` 必须与草稿绑定一致。
   - 表格 source reference 必须能映射到该 source parse 的结构化记录。
2. **本次目标范围完成**
   - 读取定向运行自己的 `scope_contract`、`selected_accounting`、target coverage ledger 和 4.4 的执行单元状态。
   - 所有用户选中单元均为成功终态，所有候选均有最终审核决策，至少一条被保留。
   - 接受条目必须属于该 target ledger 并具有可验证 source refs。
   - 不读取或要求源运行的全文 `source_coverage.coverage_complete`。

发布事务必须先锁定 `distilled_documents` 文档行，然后在同一事务内：

1. 调用共享 current source resolver，并要求结果与草稿固定的 source/parse/IR 身份完全一致；否则将草稿标记 `source_stale` 并拒绝发布。
2. 重跑 `_validate_targeted_publish_gate()`。
3. 读取 current version。
4. current 已存在时，`expected_current_version_id` 缺失或不匹配均返回 `409 current_version_conflict`；首次发布只接受显式 `null`。
5. 再次确认当前草稿是该文档唯一非终态 targeted draft。
6. 创建/激活 version，并将 version 的 `parse_run_id` 写为 `source_parse_run_id`。

发布导入同时把 `objective_text + objective_hash + source_run_id + source_parse_run_id + source_document_ir_hash` 写入现有 `knowledge_item_collections.source_summary_json`。这是 current-derived DTO 所需的最小发布元数据，不新增表或第二份 canonical 文件。

发布后：

- 只有批准条目进入当前知识投影。
- 草稿和不采用条目不可检索。
- 当前派生文档页面从批准条目组装。
- 原文索引通过源 `parse_run_id` 继续参与双层 RAG。
- 不把派生文档再次作为普通原文索引。

### 5.10 数据库驱动的当前派生文档视图

增加一个只读 DTO/入口：

```text
GET /api/v1/document-distillation/documents/{document_id}/current-derived
```

读取链路固定为：

```text
distilled_documents
  → current distilled_document_version
  → approved collection items
  → persisted source references / source parse rows
```

响应只包含页面展示所需字段：

- current version 身份和发布时间。
- 当前目标摘要。
- 按章节排序的批准条目。
- 原始陈述、审核后陈述、审核动作。
- 页码、原文摘录及段落或表格定位。
- 表格条目的 `table_id + row_id + cell_ids + cell_header_paths`。

约束：

- 当前视图不能读取运行目录中的 candidate JSON 作为事实来源。
- 运行目录不存在时，当前页面、来源查看和双层 RAG 仍必须工作。
- `DocumentContentReview` 只读取和修改非终态草稿；current version 使用单独的只读视图组件，不把已发布内容伪装成可继续审核的 run。
- 本次不增加导出、富文本编辑或第二份 canonical 派生文件。

## 6. 前端修改

### 6.1 页面与文案

- 保留 `/document-distillation` 路由和现有页面结构。
- 页面名称统一为“文档知识”。
- 不迁移导航，不新增顶层菜单。
- 保留既有版本与反馈页，不重做历史管理。

### 6.2 文档列表

分别显示：

- 原文状态：解析中 / 建索引中 / 可问答 / 关键词检索 / 失败。
- 定向整理状态：未创建 / 待确认 / 整理中 / 待审核 / 已发布 / 失败。

不再显示统一百分比。

- 运行阶段显示“已处理 n/总执行单元”。
- 审核阶段显示“已审核 n/总候选”。
- 范围变化后显示新的真实分母，不描述为任务倒退。

后端 workspace DTO 必须按 `run_kind` 分别返回 `source_run` 与 `derivation_run`，不能继续简单把最新 run 当作唯一 active run。

文档详情页同样分离两个读取对象：

- “原文”与“问这份文档”使用共享 resolver 返回的 current source。
- “整理草稿”只在存在非终态 targeted draft 时挂载 `DocumentContentReview`。
- “当前整理结果”使用 5.10 的数据库只读 DTO，不再把 current version 对应的历史 run 传给 `DocumentContentReview`。
- 运行批次选择器只用于查看历史运行状态，不决定 current source 或 current derived 的事实身份。

### 6.3 定向范围确认

- 点击“创建定向整理”先打开目标输入和只读范围预览，不创建后台草稿。
- 建议范围和全文目录位于同一确认弹窗；用户必须至少选择一项。
- 用户点击“确认范围并继续”后，才显示模型传输授权和最大调用数。
- 点击“开始整理”才创建 targeted draft；若已有活动草稿，服务端返回 409，界面引导“继续现有整理”，不允许覆盖。
- 从预览到创建期间源运行变化时，关闭旧确认态并提示重新定位；不静默换源。

### 6.4 审核与当前结果

- 草稿审核继续使用候选列表 + 原文证据面板。
- `structure_status` 非 `structured` 的表格不创建候选；范围页显示阻断原因以及“重新解析/完成结构确认”，不出现虚构的可审核结果。
- 表格候选必须展示完整表头路径、相关行、页码和查看原文入口。
- 发布成功后从草稿审核切换到“当前整理结果”只读页；再次整理通过独立按钮开始。
- 当前结果页不提供继续修改旧 run 的入口，避免用户误以为改动会直接更新已发布内容。

### 6.5 异常与恢复交互

- 解析失败：显示原因和“重新解析”。
- 索引失败：显示“重新建立索引”，不显示“可问答”。
- 新源解析失败但旧成功源仍可用：显示“新版本处理失败，当前问答仍使用上一成功版本”，并明确两者身份。
- 无范围命中：显示“修改目标”与“从全文目录选择”。
- 摘取部分失败：显示失败范围并允许只重试失败范围。
- 来源已更新：将旧草稿显示为“原文已变化，本次范围已失效”，提供“放弃旧整理并重新定位”；只有用户确认后把旧草稿标记 `discarded`，不自动删除。
- 已有整理草稿：显示“继续现有整理”，不得再创建一份。
- 发布冲突：提示“当前派生文档已被更新，请刷新后重试”。
- 全部不采用：允许结束本次整理，但不能发布空派生文档。

## 7. 权限、安全与审计

- 保持现有 document-distillation 管理员权限，不在本次扩大成员权限。
- source-only chat 和定向范围预览必须校验用户对文档及文件的现有可见性。
- 外部 OCR/VLM 解析授权与定向摘取授权分开记录。
- 日志至少记录：
  - `document_id`
  - `source_run_id`
  - `derivation_run_id`
  - `parse_run_id`
  - `objective_hash`
  - 选中执行单元数
  - 模型调用数
  - 完成、无相关内容和失败单元数
- 日志不记录完整文档、完整目标原文或模型密钥。

定向摘取启动前必须保存并在验收中证明现有模型路由解析结果：

- `task_name=document_distillation_extract`
- 实际解析到的 provider、model 和 registry/config version
- 授权快照 hash
- 每次正常/修复调用对应的单元、调用序号和 receipt hash

接受条件：

- 实际模型不得为 `MiniMax-M2.7`。
- targeted MVP 必须保持 `review_mode=human_only`，不得因当前存在 `document_distillation_review` 任务而悄悄增加第二模型调用；legacy/full 路径不变。
- 不要求本次新增 UI 模型选择器或改造通用 router。
- 若部署环境没有可用路由，或默认回退解析到被禁止模型，定向整理在任何文档内容传输前阻断并报告模型路由配置缺口；不得静默换模型。

## 8. 实施顺序

### 阶段 A：原文 RAG 独立闭环

- 拆分 source ingest 与模型预检。
- 上传时移除摘取模型选择和授权。
- 实现数据库主链的 `resolve_current_source_run()`。
- 完成 source readiness 和只接受不可变 IR 的严格索引重试。
- 修改 `backend/app/api/v1/chat.py` 的上下文解析、流式分发、历史固定、来源点击和反馈，使没有派生版本的 source-only chat 真实可达。
- 调整文档列表和概览状态。

独立完成标准：

> 在不调用 `document_distillation_extract`、没有批准 collection/current derived version 的情况下，上传文档后可以创建问答会话，并从精确 `source_run_id` 检索原文；新 parse 提交与会话创建并发时，session 固定的源身份必须与文档行锁的提交顺序一致。

阶段 A 可独立交付，不等待阶段 B/C。

### 阶段 B：定向范围与有限摘取

- 增加范围预览。
- 实现命中到结构节点映射。
- 用户确认后再创建定向运行。
- 在文档行锁内拒绝第二份活动草稿并执行 expected current CAS。
- 复用 `selected_accounting`。
- 在模型前阻断非 `structured` 表格并密封表格表头路径。
- 实现执行单元持久状态、精确回执复用、运行级去重和每单元最多两次调用。
- 固定并审计实际 `document_distillation_extract` 模型解析结果。

完成标准：

> 模型调用只覆盖用户确认的执行单元，调用上限可在运行开始前计算，非目标范围没有模型调用回执。

### 阶段 C：审核和当前派生文档

- 扩展编辑后保留合同。
- 增加证据与漂移门禁。
- 增加只按源身份和 target ledger 校验的定向发布门禁，不复用全文 coverage 门禁。
- 从数据库 current version 与批准知识组装当前派生文档只读视图。
- 让 `DocumentContentReview` 只服务草稿，不再读取 current 历史 run。
- 保证发布后原文层仍可检索。
- 增加重新整理替换提示。

完成标准：

> 用户能核对原文、保留或修改陈述、发布当前派生文档；问答同时可召回批准内容和绑定的原文层。

### 阶段 D：UI 收口和真实回归

- 完成响应式范围确认与审核交互。
- 清除修改后路径上的固定百分比。
- 覆盖旧成功源回退、活动草稿冲突、源漂移、表格阻断和发布 CAS 等异常恢复。
- 完成真实文本型与表格型文档验收。

## 9. 测试与验收

### 9.1 必须通过的后端测试

源解析与 current source：

- 无摘取模型授权完成 source ingest；需要外部 OCR/VLM 时仍正确要求解析授权。
- 同一文档有多个成功源、一个更新但失败的源以及 targeted run 时，resolver 只按 parse 主链选择最新成功源。
- 新成功源出现后，新会话使用新源，旧 source-only 会话继续使用固定旧源。
- 新成功源使旧 scope preview 和活动草稿失效，草稿不能继续执行或发布。
- 原文索引失败时 readiness 不会误报可问答。

source-only Chat 真入口：

- `chat.py` 接受 `document_source_qa`，且没有 current derived version 时可以创建会话、发送流式消息和加载历史。
- 使用两个独立数据库连接和显式测试 barrier（不得依赖 `sleep`）覆盖两个顺序：
  - 新 parse 先取得文档锁并提交后，session 创建才能继续且必须固定新源。
  - session 先取得文档锁并提交后，新 parse 才能继续；该 session 固定旧源且后续不漂移。
- 不得出现“新源已经先提交，但随后创建的新 session 仍固定旧源”。
- `_prepare_document_context_for_stream()` 不调用 current version validator，也不把 source context 改写为 version context。
- 回答检索只使用会话固定的 `source_run_id`，新源出现后历史会话不漂移。
- 来源点击在运行目录不存在时仍从 DB/消息 artifact 返回已验证摘录。
- 点赞/点踩成功写入现有反馈表；点踩不创建 version remediation case。

严格索引重试：

- 身份全部匹配且 chunks 存在时精确复用成功收据。
- chunks 缺失但不可变 IR 完整且 hash 匹配时只重建索引。
- IR、manifest、parse row 或 hash 缺失/漂移时返回 `source_reparse_required`。
- 上述路径均不重新解析、不从 source packet 写回 IR、不触发摘取模型。

定向创建与执行：

- 范围预览无命中时不创建运行；多子目标检索结果正确合并去重。
- 目标、源 hash 或 preview 身份变化时拒绝创建运行。
- 空范围被定向入口拒绝，但旧 `custom` 行为不变。
- 两个并发创建请求只有一个成功，另一个得到 `targeted_draft_already_active`。
- current version 已存在时，创建请求 expected 缺失或过期均 409；首次创建只接受显式 null。
- `needs_human_review`、`parse_failed`、`placeholder` 表格在模型前阻断，模型调用计数为 0。
- structured 表格候选完整保留 `table_id + row_id + cell_ids + cell_header_paths + page`。
- 进程重启/队列重投后精确复用已完成单元回执，`completed_no_relevant_content` 不重跑。
- 失败单元仅允许补做剩余调用，任一单元 `call_count <= 2`。
- 相同内容跨执行单元只生成一个运行级稳定去重候选。
- 审计证明 task name、实际 provider/model/config version，且未解析为 `MiniMax-M2.7`；targeted run 没有 `document_distillation_review` 调用。

审核、发布与读取：

- 编辑后保留保存原始与修改陈述，source refs 不变；未核对原文的编辑条目不能发布。
- 一个没有自身 parse row 的 targeted run 可通过 `source_parse_run_id` 的定向门禁发布。
- 定向发布只检查 target ledger 的选中范围，不要求全文 coverage complete。
- source parse/hash 漂移或 target ledger 不完整时发布失败。
- current 已存在时，发布 expected 缺失、过期或并发替换均 409；首次发布只接受显式 null。
- 创建与发布请求遗漏 `expected_current_version_id` 字段时均被协议拒绝，不能与显式 null 混同。
- 发布后 version 的 `parse_run_id` 指向源 parse，草稿和不采用条目不进入 RAG。
- 删除已发布 run 的运行目录后，current-derived DTO、来源查看和双层 RAG 仍从数据库正常工作。

### 9.2 必须通过的前端测试

- 上传弹窗不展示摘取模型选择和无条件摘取授权。
- 解析策略需要外部传输时才显示对应授权。
- 原文 readiness 与索引回执一致。
- 无派生文档时可以点击“问这份文档”。
- 建议范围默认选中且可从全文目录补充。
- 修改目标会清空旧范围建议。
- 预览阶段关闭弹窗不产生草稿；已有活动草稿时引导继续现有整理。
- 新源失败但旧成功源仍可用时，状态与继续问答入口均正确。
- 无命中、索引失败、来源变化、表格阻断、摘取部分失败有明确恢复动作。
- 审核显示陈述、页码、原文摘录及表格表头路径。
- 编辑后保留必须完成原文支持确认。
- 发布按钮与审核/节点终态一致。
- 重新整理和发布替换均有明确警告。
- current version 展示使用只读当前结果组件，历史 run 选择不会改变 current 展示。
- 页面不再显示不可验证的 15%、68% 等统一百分比。

### 9.3 真实文档验收

使用问题文档：

```text
document_id=doc_f0fbed99b708f90681006c7df1ae5a2d
```

验收前置快照为：源解析成功、314 个源检索块存在、没有 current derived version。若实施时数据已变化，先记录新的只读快照，并保持“源可检索且无派生版本”这一场景，不通过补建派生版本绕过测试。

验证：

1. 不创建派生版本，直接从文档页创建 source-only Chat 会话。
2. 原文可回答至少两个跨章节问题并显示正确页码；刷新会话后历史消息和来源点击仍可用。
3. 点踩其中一条 source-only 回答，确认只记录反馈，不创建 remediation case 或蒸馏运行。
4. 目标设为“只整理慢性酒精相关性脑损害的诊断标准、评估量表、治疗与监测要求”。
5. 系统给出有限建议范围，并允许从全文目录补选。
6. 开始前记录实际模型路由快照，证明 task name 正确且 resolved model 不是 `MiniMax-M2.7`。
7. 后端回执证明非选中范围没有模型调用；模型调用数不超过执行单元数的两倍。
8. 表格来源候选能显示表头路径、相关行和页码；非可信结构表格产生零模型调用。
9. 分别完成保留、编辑后保留和不采用。
10. 派生 run 没有自身 parse row，仍通过 source parse 身份成功发布。
11. 发布后形成数据库驱动的当前派生文档视图，派生内容未覆盖的问题仍从原文层回答。
12. 临时移走该已发布 run 的可重建运行工件，确认当前页面、来源点击和双层 RAG 仍可用；验收后原位恢复工件。
13. 重新整理时明确提示替换旧结果，不静默覆盖，并验证缺失/过期 expected 值无法发布。

另使用一份小型纯文本 fixture 验证普通段落路径，避免只对该问题文档写特例。

## 10. 回滚

- 保留旧 full distillation API 和运行语义。
- 新 UI 入口可回退为旧入口，不需要迁移或删除既有运行。
- source-only context 为新增分支，不改变已有 pinned version 会话。
- 新发布仍走现有事务、expected current version 和投影机制。
- 不新增数据库表，因此回滚不涉及数据表删除。

## 11. 明确不做

- 不在上传后自动蒸馏。
- 不对全文穷尽知识。
- 不新增向量数据库、解析引擎或检索框架。
- 不新建通用任务编排框架。
- 不新增数据库表。
- 不把派生 JSON 作为第二主数据。
- 不同时维护多份生效派生文档。
- 不做派生文档自动合并、分支或复杂版本管理。
- 不做富文本编辑器或表格编辑器。
- 不重建审核中心。
- 不新增行业模板、知识类型配置市场或工作流设计器。
- 不自动生成规则、Skill、Agent 或 Method Bundle。
- 不把检索失败自动转成蒸馏任务。
- 不让模型猜测解析失败的表格或版面。
- 不改变非默认 Skill 的知识库范围。
- 不建设通用评测、治理、告警或审计平台。
- 不新增 Word、PDF、Markdown 等导出格式。
- 不在本次扩大 document-distillation 的角色权限。
- 不顺带修改当前工作区中的 Default Agent、模型路由或其他无关改动。

## 12. 预计代码边界

允许修改的责任域：

- `backend/app/api/v1/chat.py`，仅扩展文档上下文显式分发、source-only 校验、来源点击与反馈
- `backend/app/api/v1/document_distillation.py`
- `backend/app/services/document_distillation_pipeline.py`
- `backend/app/services/document_distillation_scope.py`，仅增加定向入口所需复用，不改变 legacy `custom`
- `backend/app/services/document_source_retrieval_service.py`
- `backend/app/services/document_grounded_chat_service.py`
- `backend/app/services/document_distillation_lifecycle_service.py`
- `backend/app/services/document_parse_orchestrator_service.py`，仅复用 source parse 身份和读取覆盖账本
- `backend/app/services/document_distillation_publish_service.py`，仅增加 targeted gate 与 fail-closed CAS
- `backend/app/services/document_distillation_ir_service.py`，仅补齐表格结构状态和 header-path 传播合同
- `backend/app/services/document_distillation_workbench.py`，仅扩展编辑后保留决策
- `backend/app/services/knowledge_item_service.py`，仅把现有审核决策和 target 发布元数据持久化到现有 JSON 字段
- `backend/app/services/default_agent_kb_scope_service.py`，仅修正源运行解析
- `backend/app/services/document_distillation_workspace_service.py`
- 现有审核、collection 和投影服务中的最小合同扩展
- `frontend/src/app/(admin)/document-distillation/**`
- `frontend/src/components/document-distillation/**`
- `frontend/src/lib/api.ts`
- `frontend/src/lib/document-distillation-workbench.ts`
- 对应的后端、前端和浏览器测试

若实施需要新增数据库表、并行派生文档、自动合并、通用编辑器或新的检索体系，必须停止并重新评审。

## 13. 实施授权条件

本计划仍未授权实施。闭环复审必须确认：

1. `chat.py` 是否对 source/published 两类上下文完成显式分发，且 source-only 的历史、来源点击、反馈均不要求 current version。
2. 新 parse 提交与 source-only session 创建是否取得同一文档行锁并在各自事务内提交，从而按锁顺序固定 current source；resolver 是否对多源、失败源、新源更新和历史会话给出唯一结果。
3. targeted publish gate 是否分别校验 source parse 身份和 target ledger，且不要求派生 run 自身 parse row或全文 coverage。
4. 严格索引重试是否在 IR/hash 漂移时 fail closed，且不会从 source packet 重建 IR。
5. expected current 缺失/过期与并发双草稿是否都在文档行锁内 fail closed。
6. 当前派生文档页面与 RAG 是否只依赖数据库 current version、批准知识和源解析记录，运行工件丢失后仍可用。
7. 不可信表格是否在模型前阻断，可信表格的 header path 是否贯穿候选、审核和发布。
8. 每单元回执复用、两次调用上限与跨单元去重是否有固定持久状态和恢复测试。
9. 部署验收是否证明实际 task/model 路由且不使用 `MiniMax-M2.7`，同时没有扩展模型选择 UI 或无关 router。
10. 编辑后保留、重新整理替换和所有代码修改是否仍限制在本文最小范围内。
