# Default Agent 默认检索全部可读正式 KB 改造计划

Date: 2026-07-15
Status: draft
Owner: Codex

## 1. 背景与问题

当前普通聊天会路由到隐藏的 `platform-default-agent-chat`。它本质上仍是一个 `general_flexible` skill，`search_skill_kb` 只检索“用户可读 AND 当前 skill 已绑定”的 KB 文档。

这导致两个实际问题：

1. 用户已经把文献蒸馏/投影成 KB，但 Default Agent 不一定能检索到，因为没有绑定到隐藏 skill。
2. 隐藏 skill 不在普通技能列表中，且现有“资源”页主要走 file binding；`source_file_id IS NULL` 的虚拟/投影 KB doc 很难通过 UI 绑定。

结论：不要把“自动批量绑定所有 KB 到 `platform-default-agent-chat`”作为长期方案。绑定表是普通 skill 的资源边界；Default Agent 应该有自己的“默认可读 KB 范围解析器”。

## 2. 目标

Default Agent 普通聊天默认检索当前用户可读的正式 KB。

更精确地说：

- 普通聊天：默认检索全部可读、已索引、可搜索、正式来源的 KB 文档。
- 文档/资料上下文聊天：优先限定到当前文档或用户明确引用的文档。
- 普通 skill：继续使用显式 `skill_kb_bindings`，不被这个改造影响。
- Trace/前端要显示本次检索范围，避免“没找到”时用户不知道到底搜了哪里。

## 3. 非目标

- 不把所有 KB rows 自动写入 `skill_kb_bindings`。
- 不让普通 skill 默认检索全库。
- 不检索未审核的蒸馏候选、pending/rejected knowledge items、未成功索引文档。
- 不默认检索一次性 chat upload、chat artifact、external facade 文件；这些只在用户明确引用/上传到当前会话时进入范围。
- 不用这次改造解决某篇文献“投影内容不全”的问题；那是蒸馏审核/重新投影链路的问题。

## 4. 当前代码事实

| 事实 | 当前锚点 |
|---|---|
| Default Agent turn 调用 `run_skill_sync` 时只传 `_source/chat_session_id/chat_tool_call_id`，没有 KB scope | `backend/app/api/v1/chat.py` around `_run_skill_in_thread` |
| `search_skill_kb` 默认通过 `_resolve_bound_doc_ids` 取可读且已绑定文档 | `backend/app/services/tool_runtime/search_skill_kb_tool.py` |
| `resolve_readable_doc_ids_for_skill` 是“用户可读 ∩ skill 已绑定” | `backend/app/services/library_access_service.py` |
| tool runtime builder 已支持显式 `bound_doc_ids`，可以绕过绑定表并传入已解析范围 | `backend/app/services/tool_runtime/search_skill_kb_tool.py::build_search_skill_kb_runtime_tool` |
| `run_ctx.kb_scope` 已存在，但现状是收窄已绑定集合，不会扩展到未绑定 doc | `backend/app/services/general_task_service.py::_extract_explicit_kb_scope` |

## 5. 新行为契约

### 5.1 Default Agent KB scope mode

每次 Default Agent run 解析出一个 scope summary：

```json
{
  "mode": "all_readable_formal_kb | explicit_docs | no_readable_kb",
  "doc_count": 12,
  "sample_doc_titles": ["..."],
  "excluded_reason_counts": {
    "chat_upload": 3,
    "not_searchable": 1,
    "not_readable": 2
  }
}
```

### 5.2 普通聊天默认范围

默认范围 = `resolve_readable_doc_ids(...)` 结果再叠加正式 KB 过滤：

- `kb_documents.is_searchable = TRUE`
- `kb_documents.index_status = 'success'`
- 有 backing file 时，file 必须 active
- 来源允许：
  - `library_upload`
  - `kb_upload`
  - `kb_submission`
  - `system_kb_upload`
  - `document_distillation`
  - `distillation`
  - `manual_distillation`
  - `seed`
  - `codex_db_seed`
  - `api`
- 默认排除：
  - `chat_upload`
  - `chat_artifact`
  - `external_facade`
  - harness/test fixture 来源

### 5.3 显式上下文优先

如果当前聊天有明确上下文，则不默认扫全库：

- 用户在“问文档/问资料”会话中：限定到 `document_context_json` 指向的 KB/distilled docs。
- 用户当前消息明确引用文件：限定到这些 file 对应的 searchable KB docs。
- 用户显式选择 KB scope：限定到该 scope。

如果显式 scope 为空或不可读，返回 `no_readable_kb`，而不是静默回落全库。

## 6. 实施切片

### Task 0: 基线复核与失败用例

- [ ] 复核隐藏 Default Agent 当前可检索 doc 数：读取 `skill_kb_bindings WHERE skill_id='platform-default-agent-chat'`。
- [ ] 复核至少一篇 `source_file_id IS NULL` 的 searchable distilled KB doc 不在资源 file picker 路径中。
- [ ] 新增失败测试：未绑定但可读的正式 KB doc，在 Default Agent 普通聊天中应可被 `search_skill_kb` 搜到。
- [ ] 新增守卫测试：普通非 Default Agent skill 仍只能检索自身绑定 KB。

### Task 1: 新增 Default Agent KB scope resolver

新增服务，建议文件：

`backend/app/services/default_agent_kb_scope_service.py`

核心函数：

```python
def resolve_default_agent_kb_doc_ids(
    conn,
    *,
    user_id: str,
    is_admin: bool,
    kb_scope: dict | None,
    runtime_file_ids: list[str] | None = None,
    chat_session_id: str | None = None,
) -> tuple[list[str], dict]:
    ...
```

要求：

- 先用现有 `resolve_readable_doc_ids` 做权限底座。
- 再按 §5 的正式 KB source policy 过滤。
- 显式 scope 只做收窄，不做越权扩展。
- 返回 `doc_ids` 和 `scope_summary`。
- 单测覆盖 all-readable、explicit-doc、unreadable-doc、chat_upload 默认排除、admin 可读范围。

### Task 2: 接入 tool runtime

在 `deep_agent_tool_runtime_service` 构建 `search_skill_kb` tool 时：

- 如果是 Default Agent substrate，调用 `resolve_default_agent_kb_doc_ids(...)`。
- 将结果作为 `bound_doc_ids=` 传给 `build_search_skill_kb_runtime_tool(...)`。
- 非 Default Agent 继续原逻辑，不传 `bound_doc_ids`。
- 当 Default Agent 没有可读正式 KB 时，保留现有 `tool_runtime_search_skill_kb_no_readable_docs` warning，并在 scope summary 里写明原因。

### Task 3: 从聊天上下文传入 scope

在 Default Agent chat 调用 `run_skill_sync` 前补齐 runtime options：

- 普通聊天：不传 explicit `kb_scope`，让 resolver 走 `all_readable_formal_kb`。
- 文档会话：从 `chat_sessions.document_context_json` 解析 doc ids / collection ids，传入 `kb_scope`。
- 引用文件：把当前 turn 的 referenced/runtime file ids 交给 resolver，由 resolver 转 doc ids。

验收点：同一个问题在文档会话里只搜该文档，在普通聊天里搜全部可读正式 KB。

### Task 4: Trace 与前端可见性

后端结果中追加 allowlisted 元数据，不落 chunk 原文：

```json
{
  "default_agent_kb_scope": {
    "mode": "...",
    "doc_count": 12,
    "sample_doc_titles": ["..."],
    "excluded_reason_counts": {"chat_upload": 3}
  }
}
```

前端在 Agent activity 或工具详情中显示：

- “检索范围：全部可读正式知识库（12 篇）”
- “检索范围：当前文档”
- “检索范围：无可读正式知识库”

只显示标题/数量/模式，不显示 chunk 原文。

### Task 5: 验收 smoke

至少做 5 个 smoke case：

1. **未绑定正式 KB 可检索**：准备一个可读、searchable、未绑定到 Default Agent 的 KB doc；普通聊天能通过 `search_skill_kb` 命中。
2. **普通 skill 不受影响**：同一 doc 未绑定到普通 skill 时，该普通 skill 搜不到。
3. **文档会话限定范围**：文档会话只返回当前文档，不混入全库。
4. **chat upload 默认排除**：历史聊天上传产生的 searchable KB 不进入普通聊天默认全库；当前 turn 明确引用时可以进入。
5. **虚拟 distilled KB 可检索**：`source_file_id IS NULL` 但 `source_channel='distillation'`、`is_searchable=true` 的 KB doc 能被普通聊天默认范围覆盖。

## 7. 验收门

- `backend.tests` 中新增 resolver 单测和 tool runtime 接线单测。
- Default Agent 普通聊天 trace 显示 `mode=all_readable_formal_kb`。
- 显式文档会话 trace 显示 `mode=explicit_docs`。
- 普通 skill 的 `search_skill_kb` 行为无 diff。
- 无权限用户不能通过 Default Agent 搜到不可读 KB。
- 当前反例闭环：未绑定到 `platform-default-agent-chat` 的 searchable distilled KB doc 可被 Default Agent 普通聊天检索到；如果内容仍不命中妊娠问题，trace 必须能显示是“搜到了该 doc 但该 doc chunks 不包含相关条目”。

## 8. 风险与处理

| 风险 | 处理 |
|---|---|
| 全库检索引入无关文档噪音 | 保留 rerank/score；trace 显示命中文档；后续再做 user-selectable scope |
| 权限绕过 | resolver 必须先调用 `resolve_readable_doc_ids`；显式 scope 只收窄 |
| 临时聊天附件污染知识库 | source channel allowlist 默认排除 `chat_upload/chat_artifact` |
| Default Agent 与普通 skill 语义混淆 | 接线点只在 Default Agent substrate 分支传 `bound_doc_ids` |
| 文献蒸馏投影不完整被误判为检索失败 | smoke 中单独记录 returned docs/chunks；投影完整性问题走文档蒸馏链路修复 |

## 9. 建议提交顺序

1. `test: cover default agent all-readable kb scope contract`
2. `feat: resolve default agent readable kb scope`
3. `feat: wire default agent kb scope into search tool runtime`
4. `feat: surface default agent kb scope in chat trace`
5. `test: add default agent kb scope smoke coverage`
