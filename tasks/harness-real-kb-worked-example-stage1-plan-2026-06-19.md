# Harness Real KB Worked Example Stage 1 Plan

日期: 2026-06-19
基线: `main @ 09b7e563`
上游范围文档: `tasks/harness-skill-authoring-next-7-plan-2026-06-19.md`

## 0. 目标

本计划只做 Stage 1: 用真实平台 KB 跑通 `search_skill_kb + Evidence Token`
worked example。

要证明的不是"医学正确", 也不是"弱模型可用", 而是这条 harness-native
证据路径在真实生命周期里成立:

```text
existing bundle -> import/materialize -> publish/runtime_status=ready
  -> ingest searchable KB -> bind to skill
  -> real run calls search_skill_kb
  -> tool result mints evidence_token_id
  -> /output/result.json uses token-only evidence
  -> platform finalizer expands quote/doc/page/provenance
```

## 1. 本轮纪律

这一刀是 **真实链路 spike**, 不是新框架开发。

先不做:

- 不写通用 lifecycle runner。
- 不写完整 cleanup 框架。
- 不写 Validator v1。
- 不写 Data Source Pattern Pack。
- 不产品化 required-check。
- 不跑弱模型验收。
- 不新建重复 bundle, 除非现有 bundle 真跑不通。

必须保留:

- 正确 flag: `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED`, 不是
  `EVIDENCE_CONVERGENCE_ENABLED`。
- 真实平台 KB, 不 mock KB payload。
- KB 文档必须 synthetic / public / 无敏。这是硬约束, 不是偏好: tool result、
  `/output/result.json` 和 run trace 都可能持久化 KB 原文片段。
- KB ingest/index 异步等待, 不能假设 upload 后立刻可搜。
- 若目标是 production, 必须先 inventory 受影响 skill, 并考虑 flag 生效是否需要
  backend/worker 重启。
- counts-only closeout, 用证据决定后续是否需要工具化。

## 2. 已核代码事实

这些机制已存在, 本计划不重新实现:

- KB 绑定:
  - `skill_kb_bindings`
  - `kb_service.bind_existing_doc(...)`
  - `kb_service.bind_docs_to_skill(...)`
  - `POST /api/v1/kb/skills/{skill_id}/kb-bindings`
  - `POST /api/v1/kb/skills/{skill_id}/kb-bindings/bind`
- `search_skill_kb` 真实执行:
  - `build_search_skill_kb_runtime_tool(...)`
  - `build_search_skill_kb_payload_executor(...)`
  - 解析当前 skill 绑定且 run 用户可读的 doc ids, 再走 retrieval。
- Evidence Token 链路:
  - `_build_tool_runtime_tool_set(...)` 在 token flag 开启时创建
    `EvidenceTokenLedger`。
  - `search_skill_kb_tool.py` 对结果 mint `evidence_token_id`。
  - run 末尾 `finalize_result_json_evidence_contract(...)` 展开 token-only
    evidence。
- deep_agent ready 门:
  - publish/runtime preflight 会设置 `runtime_status`。
  - deep_agent run 遇到非 `runtime_status='ready'` 会 `RUNTIME_NOT_READY`。
- KB ingest 是异步生命周期:
  - 上传/创建 KB 文档不等于已经可搜。
  - `kb_worker` 会异步 parse / chunk / embedding / index。
  - 放行硬门以 `is_searchable=TRUE` + 真实 search smoke 命中为准。
  - `parse_status` / `index_status` 用于诊断; 不把 `parse_status='success'`
    当成唯一死等条件。

## 3. 环境决策

优先走 **local/test**。只有用户明确要求, 才走 guarded production。

### Local/Test 路径

先确认或启动一套可抛弃环境:

- backend
- PostgreSQL
- Qdrant
- embedding / retrieval 依赖
- `kb_worker`
- 可用 LLM 端点
- `skill-runtime:latest`

若 local/test 不存在, Stage 1 第一件事是决定是否先搭 local/test, 而不是直接切到
production。

### Guarded Production 路径

仅在用户明确确认后执行。production 上的"轻量手动 spike"也必须保留纪律:

- 先 read-only inventory 是否已有其它
  `tool_runtime_v1 + search_skill_kb` published skill。
- `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED` 是全局开关。若已有受影响 skill,
  暂停让用户拍板。
- 改 `.env` 不代表运行中 backend 已生效。必须确认 effective setting, 必要时先问用户是否允许重启 backend/worker。
- demo skill/doc/run 全部带一次性 marker。
- cleanup 默认 disable/unpublish/标记; 不默认硬删 production rows。

## 4. 手动 Spike Checklist

### S0. Read-only preflight

不写 DB, 不调 LLM, 不创建资源。只确认:

- 当前分支和 commit。
- 目标环境是 local/test 还是 production。
- DB 可连, 但不写入。
- `LLM_MOCK_MODE` 与真实 LLM 端点状态。
- `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED` effective 状态。
- `EVIDENCE_CONVERGENCE_ENABLED` 只反查记录, 不使用。
- `skill-runtime:latest` 是否存在。
- `kb_worker` 是否运行或可用。
- 当前是否已有受影响 skill:
  - published deep_agent
  - `execution_protocol='tool_runtime_v1'`
  - enabled tools 包含 `search_skill_kb`

如果 S0 发现 production 风险、flag 未生效、worker 不存在、或无法确认目标环境,
停下, 写阻断说明, 不进入真实 run。

### S1. 复用现有 bundle

默认复用:

`storage/skill-templates/search-kb-evidence-token-demo-v1/`

它已经是本轮需要的形态:

- `deep_agent_bundle`
- `tool_runtime_v1`
- `tool_runtime_tools: ["search_skill_kb"]`
- token-only evidence contract
- 不带本地 SQLite

只有当真实 preflight 证明这个 bundle 无法承载 real KB run 时, 才允许新增 bundle,
并必须在 closeout 解释原因。

### S2. Import / Materialize / Publish

用现有 repo/service/API 路径完成:

- import/materialize bundle
- publish version
- 确认:
  - `runtime_mode='deep_agent'`
  - `execution_protocol='tool_runtime_v1'`
  - `tool_runtime_tools_json` 包含 `search_skill_kb`
  - `runtime_status='ready'`

若 publish preflight 失败或 version 非 ready, 停在这一层, 不继续 KB/run。

### S3. KB ingest / index / bind

使用 synthetic / public / 无敏文档。示例内容可很短:

```text
Title: Stage1 Demo PPI Reference
Content: Omeprazole is a proton pump inhibitor. For this stage-one demo,
omeprazole is described as reducing gastric acid secretion. This text is
synthetic and contains no patient information.
```

顺序:

1. ingest/create KB doc。
2. 等待异步 ingest/index 完成:
   - `is_searchable=TRUE` 作为放行硬门
   - search smoke 命中作为放行硬门
   - `parse_status` / `index_status` 仅作为诊断信号
   - 有对应 chunks 或等价 search smoke 命中
3. bind doc to demo skill。
4. 确认 binding 存在且目标 run 用户可读。
5. 做一次 bound-doc search smoke。

若 search 为空, 不直接归因 runtime 失败。先查:

- worker 是否跑过
- doc 是否 searchable
- chunks/retrieval index 是否存在
- binding 是否成功
- run 用户是否可读

### S4. Real run

执行条件:

- S0-S3 全过。
- token flag 对运行进程有效。
- 若 production, 用户已确认全局 flag 风险。

运行入口选择最轻真实路径:

1. 优先 `POST /api/v1/skill-runs` 或等价 published-skill run 路径, 因为它能带真实
   run 用户并经过 `runtime_status` 门。
2. 只有确认 skill-test/sandbox 入口使用的用户也能读到绑定文档时, 才把它作为次选。
   否则 `search_skill_kb` 可能解析不到可读绑定文档, 进而不会构造 tool/ledger。
3. 不用 mocked KB payload。
4. 不把真实 run 包进"事务回滚"假象; LLM、Docker sandbox、artifact 都不是事务性副作用。

检查:

- run status success。
- trace/report 显示调用 `search_skill_kb`。
- tool result 至少一个 item 有 `evidence_token_id`。
- `/output/result.json` 存在。
- final evidence 由平台展开:
  - `source_type="platform_kb_token"`
  - `quote_text`
  - `doc_title`
  - `page_no`
  - `provenance.channel="tool_runtime_evidence_token"`
  - `provenance.evidence_token_id`
  - 可选 `source_chunk_id`
  - 可选 `retrieval_score`
- warnings 不含 `tool_runtime_evidence_contract_failed`。
- agent 没手写 quote/doc/ref 来源字段导致 violation。

失败处理:

- 模型不调用 tool: 先修 demo skill prompt, 不改 runtime。
- tool 无 results: 查 KB ingest/bind/searchable/readable。
- 有 token 但 finalizer 失败: 查 output contract 和 evidence shape。
- run 未 ready: 查 publish/runtime preflight。

### S5. Closeout

新增:

`tasks/harness-real-kb-worked-example-stage1-closeout-2026-06-19.md`

内容:

- 环境: local/test 或 guarded production。
- flag 状态。
- production inventory 结果, 若适用。
- demo skill/version/doc/run ids。
- `runtime_status`。
- KB ingest/index/search/bind 证据。
- token minted/referenced/finalized counts。
- final result evidence shape。
- cleanup 状态或保留理由。
- 下一步建议: stop / authoring pack / validator v1 / runtime fix。

不得包含:

- PHI。
- full sensitive prompt。
- 不必要的 full KB text。

### S6. 文档升级

只有 S4/S5 成功后才允许升级:

- `docs/skill-authoring/CAPABILITIES.md`
- `docs/skill-authoring/SEARCH_KB_EVIDENCE_TOKEN_WALKTHROUGH.md`
- `docs/skill-authoring/README.md`
- `storage/skill-templates/search-kb-evidence-token-demo-v1/README.md`

口径:

- mocked demo: plumbing-level example。
- real KB demo: real worked example。
- 仍不证明医学正确。
- 仍不证明弱模型可用。
- ECL 决策不变。

## 5. 什么时候才写脚本

本轮默认不写 `scripts/harness/*`。

只有出现以下情况之一, 才开一个后续小计划写脚本:

- Stage 1 需要在多个环境重复跑。
- 手动步骤产生不可接受的人为错误。
- closeout 发现某一步必须变成可重复验收门。
- production guarded 路径需要严格 dry-run/execute 工具化。

如果写脚本, 也只围绕已经跑通过的真实路径做最小自动化, 不提前做通用 lifecycle runner。

## 6. 风险与防线

| 风险 | 防线 |
| --- | --- |
| 错开 ECL flag | 只使用 `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED`; ECL flag 只记录不使用 |
| 全局 token flag 影响其它 skill | production 前先 inventory `tool_runtime_v1 + search_skill_kb` |
| 改 env 但 backend 未生效 | 区分 env 文件值与运行进程 effective setting; 必要时先问用户是否允许重启 |
| publish 后 runtime not ready | `runtime_status='ready'` 作为硬门 |
| KB ingest 异步未完成 | 以 `is_searchable=TRUE` + search smoke 为硬门; parse/index status 用于诊断 |
| KB 绑定成功但不可检索 | bind 后做 readable + bound-doc search smoke |
| run 入口用户读不到文档 | 优先真实 published-skill run 路径; 入口用户必须能读取绑定文档 |
| LLM 不调用 search tool | 先修 demo prompt, 不改 runtime |
| agent 手写 quote/doc | Evidence Contract fail-closed; output contract 保持 token-only |
| 误把 Stage 1 说成医学验证 | docs/closeout 明确非医学正确性 |
| 生产污染 | 默认 local/test; production 必须显式确认, 并优先 disable/unpublish/标记清理 |

## 7. Claude Review 重点

请重点审:

1. 这是否仍是 Stage 1 手动 spike, 没重新膨胀成 runner/cleanup 框架?
2. local/test 与 guarded production 的分叉是否清楚?
3. 是否正确处理 KB ingest 异步和 search smoke?
4. 是否正确使用 `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED`, 没混 ECL?
5. 是否复用现有 bundle, 避免重复模板?
6. production 的全局 flag / 重启 / inventory / cleanup 风险是否说清?
7. closeout 是否足够支撑后续再决定要不要写工具或升级 docs?
