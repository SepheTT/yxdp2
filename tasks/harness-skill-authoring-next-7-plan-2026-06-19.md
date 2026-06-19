# Harness / Skill Authoring Stage 1 + Backlog Plan

日期: 2026-06-19
基线: `main @ 09b7e563`
状态: 取代上一版"next 7 执行计划"。本版只承诺 Stage 1, 其余列为按需 backlog。

## 0. 为什么改成 Stage 1 + Backlog

上一版把接下来工作排成 7 个阶段, 方向没有偏, 但范围偏大。它把一些本来应该由真实 skill 暴露后再决定的工作, 提前包装成了固定工程队列:

- Validator v1
- Data Source Pattern Pack
- Required-check 产品化
- Weak Model Smokes
- ECL closeout

这和当前 authoring 线已经建立的纪律冲突: **先用真实 worked example 打掉 mock 缺口, 再按暴露出来的缺口决定下一刀**。

因此本版只把 **Real KB Worked Example** 定为下一步执行项。其它内容保留为 backlog, 但必须满足触发条件后再开计划。

## 1. 当前真实状态

已经具备:

- `tool_runtime_v1` sandbox tools。
- `search_skill_kb` host tool authority 与 runtime plumbing。
- Evidence Token finalizer。
- Required-check observe-only spike, 当前主要覆盖 PPI command invocation。
- `read_case_context` synthetic context tool。
- `docs/skill-authoring/` 能力目录、数据源说明、PPI/Chart-QC 分族、validator v0、弱模型静态检查、ECL 退场矩阵。

最大缺口:

- `search_skill_kb + Evidence Token` 仍然只有 mocked KB payload 的 demo。
- 还没有一个真实平台 KB、真实 query、真实 runtime finalizer 串起来的 worked example。

这意味着现在不能把 `search_skill_kb + Evidence Token` 说成生产默认。它只能说是架构优先方向。

## 1.1 代码事实核验

以下事实已按当前 `main @ 09b7e563` 代码核验, Stage 1 不需要新建这些机制:

- KB 绑定已有现成表/API/service:
  - `skill_kb_bindings`
  - `kb_service.bind_existing_doc(...)`
  - `kb_service.bind_docs_to_skill(...)`
  - `POST /api/v1/kb/skills/{skill_id}/kb-bindings`
  - `POST /api/v1/kb/skills/{skill_id}/kb-bindings/bind`
- `search_skill_kb` 的真实执行器会解析当前 skill 绑定且当前用户可读的 KB 文档, 然后走 retrieval 检索:
  - `build_search_skill_kb_runtime_tool(...)`
  - `build_search_skill_kb_payload_executor(...)`
- Evidence Token 链路在真实 runtime 中存在:
  - `_build_tool_runtime_tool_set(...)` 在 `search_skill_kb` 可用且 token flag 开启时创建 `EvidenceTokenLedger`。
  - `search_skill_kb_tool.py` 在返回结果上 mint `evidence_token_id`。
  - run 末尾 `finalize_result_json_evidence_contract(...)` 展开 `/output/result.json` 的 token-only evidence。
- deep_agent run 有 `runtime_status='ready'` 硬门:
  - publish/runtime preflight 失败会让 version 不是 ready。
  - general run 遇到 deep_agent version 非 ready 会 `RUNTIME_NOT_READY`。
- 正确开关是 `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED`, 不是 `EVIDENCE_CONVERGENCE_ENABLED`。Stage 1 不应启用或依赖 ECL flag。

## 2. 下一步唯一执行项: Real KB Worked Example

### 目标

把 `search_skill_kb + Evidence Token` 从"架构优先但未真实证明"推进到
"真实平台 KB 可跑通的 worked example"。

### 开工前先确认

必须先确认当前环境能真跑:

1. 本地或测试环境 backend 可运行。
2. PostgreSQL / Qdrant / embedding 相关服务可用。
3. 至少一个可绑定的真实 KB 文档已入库并可被 `search_skill_kb` 搜到。
4. 有可用 LLM 端点。可先用强模型跑 Stage 1, 不要求弱模型。
5. 不使用真实 PHI。输入和 KB 文档都必须使用 synthetic / public / 无敏样本,
   因为 tool result、result.json 和 trace 都可能持久化 KB 原文片段。
6. `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED=true` 能在目标运行环境生效。
7. 目标环境中是否已有其它 `tool_runtime_v1 + search_skill_kb` skill。因为 token flag 是全局开关, 如果已有其它此类 skill, 需要先确认打开后不会误伤它们。

如果以上条件不满足, Stage 1 的第一步就是做一次 **read-only 手动
preflight/checklist**。先不要写通用 runner 或 cleanup 框架, 也不要继续写更多
authoring 文档。

默认优先在本地或测试环境完成 Stage 1。若必须在生产栈执行, 需要先做一次明确决策:

- skill / KB 文档必须使用一次性 demo 命名, 且无敏样本。
- 先 inventory 现有 `tool_runtime_v1 + search_skill_kb` skill。
- 再决定是否可以打开全局 `TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED`。
- 不碰 `EVIDENCE_CONVERGENCE_ENABLED`。

### 真实操作链路

计划不能只写"做个 skill / 绑 KB / 跑"。Stage 1 必须覆盖完整生命周期:

1. 复用现有最小 bundle:
   - `deep_agent_bundle`
   - `tool_runtime_v1`
   - `tool_runtime_tools: ["search_skill_kb"]`
   - token-only output contract
   - 默认使用 `storage/skill-templates/search-kb-evidence-token-demo-v1/`;
     只有真实 preflight 证明它无法承载 real KB run 时才新增 bundle。
2. import / materialize:
   - 从 bundle 建 skill/version。
   - 确认 `tool_runtime_tools_json` 穿进 `skill_versions`。
3. publish:
   - 发布 version。
   - 确认 deep_agent runtime preflight 成功。
   - 确认 `runtime_status='ready'`。
4. KB 生命周期:
   - ingest 一篇 synthetic / public / 无敏 KB 文档。
   - 等待异步 KB worker 完成 parse / chunk / embedding / index。
   - 以 `is_searchable=TRUE` 和一次 search smoke 命中作为可搜硬门。
   - `parse_status` / `index_status` 只作为诊断信号, 不作为唯一死等条件。
   - 用现有绑定 API 或 service 绑定到该 skill。
   - 确认文档 searchable, 且目标 run 用户可读。
5. run:
   - 优先使用 `POST /api/v1/skill-runs` 或等价 published-skill run 路径执行该 skill。
   - 只有确认 skill sandbox/test 入口的用户也能读到绑定文档时, 才把它作为次选。
   - 输入使用 synthetic / public / 无敏问题。
6. 产物检查:
   - host tool 真实调用 `search_skill_kb`。
   - tool result 中出现 `evidence_token_id`。
   - `/output/result.json` 最终 evidence 只由平台 token finalizer 展开来源字段。
   - trace / warnings 能说明是否 minted / referenced / unused / invalid。

### 要做

- 复用现有 `search-kb-evidence-token-demo-v1` bundle; 不新建重复 bundle, 除非现有 bundle 真跑不通。
- 声明 `tool_runtime_tools: ["search_skill_kb"]`。
- 绑定真实平台 KB 文档, 不 mock KB payload。
- 真实调用 `search_skill_kb`, 得到 `evidence_token_id`。
- 最终 `/output/result.json` 只引用 token。
- 平台 Evidence Token finalizer 展开 `quote_text/doc_title/page/provenance`。
- 写 closeout, 明确:
  - 使用的 KB / skill / run 环境。
  - 是否真实触发 host search。
  - 是否真实 mint token。
  - final result 是否由平台展开证据。
  - 遇到的失败和边界。

### 验收

- preflight 报告记录目标环境、正确 flag、KB 文档、LLM 端点、现有受影响 skill inventory。
- bundle 完成 import / materialize / publish, 且 version `runtime_status='ready'`。
- KB 文档完成 ingest / async index / searchable / bind / readable 检查。
- 至少一个真实 KB 查询 run 成功。
- `result.json` evidence 由平台 token 展开, 至少包含 `source_type`,
  `quote_text`, `doc_title`, `page_no`, `provenance.evidence_token_id`;
  agent 没手写 quote/ref。
- `CAPABILITIES.md` 和 walkthrough 只在证据足够时升级状态。
- 原 mocked demo 与 real worked example 分层清楚。
- 不改 ECL 退场判断。

### 不做

- 不接真实 PHI。
- 不证明弱模型可用。
- 不产品化 required-check。
- 不写完整 validator v1。
- 不做普通用户 UI。
- 不删除 ECL。
- 不把全局 token flag 当成无影响开关; 开启前必须 inventory 现有受影响 skill。
- 不先写通用 lifecycle runner 或 cleanup 框架。真实路径跑通且需要重复执行时, 再单独规划最小脚本化。

## 3. Stage 1 后的决策点

Stage 1 跑完后再决定下一刀。不得在 Stage 1 之前承诺完整 7 阶段工程。

需要回答:

1. `search_skill_kb + Evidence Token` 是否真的跑通?
2. 失败如果发生, 是环境/KG/KB/LLM/prompt/output contract 哪一层?
3. 强模型按现有 docs 写这个 skill 时, 是否还需要读大量源码?
4. validator v0 抓到了哪些问题, 又漏掉了哪些真实问题?
5. 是否有足够证据把 `CAPABILITIES.md` 中的状态升级?
6. 下一步最短路径是补 authoring pack、validator seam, 还是先修 runtime?

## 4. Backlog A: Authoring Validator v1

### 触发条件

只有当 Stage 1 完成后, 至少有两个真实/半真实样本可归纳:

- PPI v2 或已存在专业 skill。
- Real KB Worked Example。

### 目标

把 validator 从 v0 sanity checker 升级为更有用的 authoring checker, 但不要叫"门禁", 除非它真的覆盖 materialize / publish / runtime 的关键穿线。

### 可做范围

- 校验 manifest 基础字段。
- 校验 `tool_runtime_tools` 与 runtime mode / execution protocol 一致。
- 校验 output contract 存在。
- 校验 token-only evidence 文档口径。
- 校验 required-check schema observe-only。
- 增加必要的 materialize seam 字段穿透测试。

### 不做

- 不做医学正确性判断。
- 不宣称"结构合格 = 能跑"。
- 不排除未来 publish/snapshot round-trip 专项测试, 但不要在没有需求时膨胀。

## 5. Backlog B: Skill Authoring Pack / Generator Prompt

### 触发条件

Stage 1 证明真实 KB worked example 可跑后再做。否则 authoring pack 会围绕 mocked demo 继续空转。

### 目标

降低强模型写 skill 时"每次重读代码"的成本。

### 可做范围

- 写一个 repo-native authoring prompt。
- 引用现有 `CAPABILITIES.md`, `DATA_SOURCES.md`, walkthrough, validator。
- 从 Stage 1 的真实 worked example 提炼一个 KB+Token 起点。
- 明确生成后可人工或模型继续修改, 修改后必须重新跑 validator。

### 不做

- 不做普通用户 UI。
- 不承诺完全自动生成专业医学内容。
- 不做没有真实跑通过背书的 file-processing paper template。

## 6. Backlog C: Data Source Pattern 补充

### 触发条件

只有当 Stage 1 或后续真实 skill 暴露出现有 `DATA_SOURCES.md` / `RUNTIME_FILES.md` 不够用时才做。

### 当前判断

不要单列成一刀重写。现有文档已经覆盖:

- 平台 KB。
- bundle-local assets。
- uploaded runtime files。
- synthetic case context。
- future DB/view。

后续如果需要, 应并入 Authoring Pack 或 Validator 的具体检查项, 不重复造一份"pattern contract"。

## 7. Backlog D: Required-check 产品化

### 触发条件

必须有真实 checklist 型 skill 需求, 或 Stage 1 / 后续 skill 暴露"必要工作没做"这一类风险。

### 当前判断

现在不做。PPI command coverage spike 保留; Chart-QC checklist schema 不提前设计。

### 不变量

- observe-only。
- 不改 finding status。
- 不解析临床输入来判断 when 条件。
- 不做语义裁判。

## 8. Backlog E: Weak Model Execution Smokes

### 触发条件

Stage 1 跑通后, 且已有至少一个标准 worked example 可让弱模型执行。

### 目标

从"静态 artifact check"推进到"真实弱模型 smoke"。

### 不做

- 不证明医学质量。
- 不跑真实 PHI。
- 不把弱模型失败直接解释成业务逻辑错误; 先归因到 authoring contract / prompt / tool path / output contract。

## 9. Backlog F: ECL Decision Update

### 触发条件

至少 Stage 1 跑通, 且有 Evidence Token / required-check / weak-smoke 的真实证据后再更新。

### 当前判断

不提前更新退场结论。ECL 保留。只能按风险类别局部退场:

- quote/ref forgery: tokenized result path 可能局部覆盖。
- required-work-not-done: required-check 可能局部覆盖。
- semantic support: 仍未被 harness-native 机制覆盖。
- negative / missing inference: 仍未被 harness-native 机制覆盖。

## 10. 最短路径

当前最短路径不是"做完 7 刀", 而是:

1. 确认能真跑的环境和真实 KB。
2. 做 Real KB Worked Example。
3. 用 Stage 1 结果决定下一刀。

如果 Stage 1 直接暴露 runtime 或环境问题, 就先修 runtime/环境。
如果 Stage 1 跑通但强模型 authoring 仍靠读源码, 再做 Authoring Pack。
如果 Stage 1 暴露 validator 抓不住的实际错误, 再做 Validator v1。
如果 Stage 1 已经足够稳定, 可以暂时停止 harness 架构补丁, 转向具体 skill。

## 11. Claude Review 重点问题

请重点审:

1. 本版是否真正把范围收回到 Stage 1 + backlog?
2. Stage 1 的 preflight 是否足够, 是否还有必须先确认的运行环境?
3. Real KB Worked Example 是否足够小, 是否真的能证明当前最缺的东西?
4. Backlog 的触发条件是否清楚, 有没有仍然暗含"必做 7 阶段"?
5. 是否遗漏了一个比 Stage 1 更前置的地基项?
6. 是否有哪个 backlog 应该彻底删除而不是保留?
