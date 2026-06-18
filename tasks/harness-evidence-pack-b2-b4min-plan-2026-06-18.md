# Harness Evidence Pack 计划：B2 + B4-min

> 基线：`main @ f330bcaa`（已合并 B0/B1a、B1b+B5-min，并已 push 到 origin/main）。  
> 目标：让 `tool_runtime_v1` 的平台工具开始产出可审计 evidence token，并冻结"最终 evidence 只能引用平台 token、平台凭 token 展开原文"的最小输出契约。  
> 口径：这是 harness 的证据运行时基础，不是 ECL 继续扩张。B4-min 只做结构 coverage，不做语义 verifier、不做必查地基、不改 finding status。

---

## 0. 为什么这一包存在

B1b 已把第一个只读 host tool `search_skill_kb` 接进 `tool_runtime_v1`，但它仍只是在工具返回里给 agent 一段 KB 文本。只要 agent 仍能自由把 `quote_text/doc_title/ref_id` 写进 `/output/result.json`，就没有真正堵住"最终证据可被 agent 改写/编造"的问题。

所以 B2 的第一原则不是"给工具结果加一个 token 字段就完事"，而是：

> agent 可以看到证据摘要/片段用于推理；最终输出只能引用平台铸造的 token；最终 `quote_text/doc_title/page_no/ref_id` 由平台根据 token 展开。

B4-min 只回答结构问题：

- 运行时铸造了哪些 token？
- 最终输出引用了哪些 token？
- 是否引用了不存在的 token？
- 是否在受保护 evidence 字段里手写了 quote/ref？

它不回答：

- 这个 quote 是否真的支持结论；
- agent 有没有漏查某个必须查询项；
- 阴性/推断类结论该如何处理；
- ECL 能不能退场。

这些留给后续 Evidence/coverage 增量。

---

## 1. 总边界

### 本包只做

1. **B2：EvidenceToken 最小闭环**
   - `search_skill_kb` 在 `tool_runtime_v1` 中返回平台铸造的 `evidence_token_id`。
   - token 只在当次 run 内有效，最终输出引用 token，平台展开 canonical evidence。
   - agent 手写的 `quote_text/doc_title/ref_id` 在受保护 evidence 字段中不能作为最终证据来源。

2. **输出契约冻结**
   - 对启用 evidence token 的 run，`/output/result.json` 里的 evidence item 必须用 token 引用。
   - 平台 finalizer 在 artifact 收集前读取 `/output/result.json`，把 token-only evidence 展开成 canonical evidence，再写回同一路径。
   - invalid token / legacy hand-written evidence 在契约激活时 fail-closed。
   - 本包只保护 `/output/result.json` 中 key 名为 `evidence` 的数组；其它产物文件或其它键名不在 B2/B4-min 的 token 契约覆盖内。

3. **B4-min：结构 coverage**
   - 统计 minted / referenced / unused / invalid / legacy evidence counts。
   - 写入 trace 的 `tool_runtime_evidence`，不写大段原文。
   - 不修改 finding status、不降级、不 block finding。

4. **动态工具提示词修正**
   - 当前 `_build_tool_runtime_prompt()` 仍有"仅 4 个工具"的历史文案；B2 必须改成按实际 `RuntimeToolSet.schemas`/可用工具生成工具说明，否则 `search_skill_kb` 和 token 使用会被 prompt 自己误导。

### 本包明确不做

- 不接 case/PHI 工具。
- 不开放 `HOST_PROCESS`，不接 `run_script`。
- 不把 `query_data_table/read_reference_file/read_uploaded_file` 接进 `tool_runtime_v1`。
- 不做必查地基/required checks。
- 不做 LLM verifier / 语义支撑判断。
- 不退 ECL，不改 `evidence_convergence_service.py`。
- 不新增让用户手写复杂 JSON 规则的 authoring 面；本包的 token/coverage 是平台运行时内部契约。
- 不承诺保护 `report.md`、`audit_result.json`、`citations`、`sources`、`evidences` 等非 `/output/result.json + evidence[]` 形态；输出契约 schema 标准化留后续包。

---

## 2. 关键设计决定

### D1：默认零行为变化，EvidenceToken 用全局开关保护

新增 setting，默认关：

```text
TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED=false
```

Evidence contract 激活条件：

1. 全局开关为 true；
2. `runtime_mode == "deep_agent"` 且 `execution_protocol == "tool_runtime_v1"`；
3. 当前版本通过 B1b authority 显式启用了 `search_skill_kb`；
4. 当前 run 实际构造出了 `search_skill_kb` tool。

这样现有 deep_agent / tool_runtime_v1 技能默认不变；测试中显式打开开关验证新链路。

### D2：不改默认 runtime 的 `search_skill_kb` 返回形态

B1b 抽出了共享 helper：

- `build_search_skill_kb_payload_executor(...)` 被默认 runtime 和 `tool_runtime_v1` 共享；
- `build_search_skill_kb_runtime_tool(...)` 是 tool_runtime 包装层。

B2 只在 tool_runtime 包装层 mint token，不改共享 payload executor 的基础返回形态，避免默认 runtime 一起被改。默认 runtime 继续返回 `{doc_title,page_no,content,score}`。

### D3：token 只认运行时 ledger，不认格式

新增内存 ledger：

```python
EvidenceTokenLedger
  mint(tool_name, query, result_index, hit) -> EvidenceToken
  resolve(token_id) -> EvidenceToken | None
  public_trace_summary() -> dict
```

Token ID 可以是 opaque per-run ID，例如：

```text
evtk_<sha256(run_id | tool_step | result_index | doc/chunk/hash)[:20]>
```

安全原则：

- finalizer 只接受 ledger 中真实存在的 token；
- agent 猜一个形似 token 的字符串无效；
- token 不跨 run 生效；
- trace 里不存 full quote，只存 `token_id/doc_title/page_no/source_chunk_id/quote_hash` 和计数。

### D4：tool response 给 agent 可推理片段，但最终 quote 由平台展开

`search_skill_kb` 在 evidence-token active 时，单条 result 形态最小扩展：

```json
{
  "evidence_token_id": "evtk_...",
  "doc_title": "...",
  "page_no": 8,
  "content": "用于推理的原文片段/摘要，最多 500 字",
  "score": 0.42
}
```

保留 `content` 是为了 agent 能推理；最终 evidence 中的 `quote_text` 不能由 agent 手写决定，必须由平台按 token 展开。

### D5：最终输出的受保护 evidence 字段只做结构校验

最小泛化规则：递归扫描 JSON 中 key 名为 `evidence` 的数组。数组元素若是 dict，则按 evidence item 处理。

在 evidence contract active 时：

- 合法：
  - `{"evidence_token_id": "evtk_..."}`；
  - `{"token_id": "evtk_..."}`；
  - `{"provenance": {"evidence_token_id": "evtk_..."}}`。
- 平台展开后写回：
  - `source_type: "platform_kb_token"`
  - `doc_title`
  - `page_no`
  - `quote_text`
  - `source_chunk_id`（若有）
  - `retrieval_score`（若有）
  - `provenance.channel: "tool_runtime_evidence_token"`
  - `provenance.evidence_token_id`
  - `provenance.tool_name`
- 写回合并语义：
  - 平台只覆盖/补齐 evidence item 的来源字段（如 `source_type/doc_title/page_no/quote_text/source_chunk_id/retrieval_score/provenance`）。
  - 保留 agent 在同一 evidence item 内写的非来源字段（如 `note`、`usage`、`rationale`、`evidence_role`），避免把合法的逐条说明洗掉。
  - 若非来源字段与平台保留字段重名或嵌套冲突，以平台 canonical 字段为准。
- 非法：
  - 引用不存在 token；
  - evidence item 里出现 `quote_text/doc_title/ref_id/source_chunk_id` 等证据来源字段，但没有有效 token；
  - token 引用有效但同时手写 `quote_text/doc_title/ref_id/source_chunk_id` 等来源字段：**fail-closed**。本包不做"静默忽略手写字段"的宽松模式，避免 agent 以为手写 quote 是允许路径。

> 注意：B4-min 不判断 finding status，也不要求每个 non-insufficient finding 必须有 evidence。这不是 ECL 的 G1。

### D6：finalizer 是硬保证，early validation 是恢复体验

硬保证必须在 artifact 收集前执行：

1. 读取 `/output/result.json`；
2. 若不存在，跳过（不强制所有 tool_runtime skill 都产 result.json）；
3. 若存在且 evidence contract active，运行 token contract finalizer；
4. 有 contract violation：抛 `DeepAgentError`，run failed；
5. 无 violation：写回展开后的 `/output/result.json`，再收 artifact。

为了 agent 可恢复，推荐同时给 `write_file("/output/result.json")` 加早期预校验：

- 发现 invalid token / legacy evidence 时，`write_file` 返回 `ok=false` 和明确错误；
- `execute_command` 改写 `/output/result.json` 时，沿用现有 snapshot diff 模式做同样校验。

如果实现期发现 early validation 牵涉太大，不能牺牲 finalizer；finalizer 是本包硬门，early validation 可拆成同包后半步。

### D7：B4-min coverage 只进 trace，不进输出对象

写入 `result["trace"]["tool_runtime_evidence"]`：

```json
{
  "schema_version": "tool_runtime_evidence_coverage_v1",
  "active": true,
  "minted_token_count": 8,
  "referenced_token_count": 3,
  "unused_token_count": 5,
  "invalid_token_ref_count": 0,
  "legacy_evidence_without_token_count": 0,
  "expanded_evidence_count": 3,
  "status": "passed"
}
```

不把 full quote 写进 trace，避免 DB trace 膨胀和不必要文本残留。

---

## 3. 任务拆分

### Task E0：前置基线与动态 prompt 风险确认

1. 从干净 `origin/main @ f330bcaa` 新建 worktree/分支：

```bash
git worktree add .claude/worktrees/harness-evidence-pack-b2-b4min -b codex/harness-evidence-pack-b2-b4min origin/main
```

2. 先跑 B1b/B5-min 门禁：

```bash
LLM_MOCK_MODE=true PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_deep_agent_runtime \
  backend.tests.unit.test_ecl_runtime_passthrough \
  backend.tests.unit.test_ecl_posture_injection \
  backend.tests.unit.test_run_tool_context \
  backend.tests.unit.test_sandbox_dispatch_context \
  backend.tests.unit.test_tool_registry \
  backend.tests.unit.test_run_tool_context_wiring \
  backend.tests.unit.test_tool_runtime_schema_golden \
  backend.tests.unit.test_tool_runtime_registry_security \
  backend.tests.unit.test_tool_runtime_dispatch_helper \
  backend.tests.unit.test_harness_b1a_smoke \
  backend.tests.unit.test_tool_runtime_tools_authority \
  backend.tests.unit.test_tool_runtime_tools_plumbing \
  backend.tests.unit.test_search_skill_kb_tool_builder \
  backend.tests.unit.test_tool_runtime_host_search_kb \
  backend.tests.unit.test_skill_eval_service.TestCloneVersionWithOverlay \
  backend.tests.unit.test_local_skill_package_service.TestLocalSkillPackageService
```

3. 加一个失败测试证明当前 prompt 文案仍固定"4 个工具"，然后改成按实际 tool schemas 生成可用工具列表。

验收：

- 无 host tool 时仍提示 4 个 sandbox tools；
- 有 `search_skill_kb` 时提示包含 `search_skill_kb`，不再说"仅 4 个工具"；
- 代码块拒绝/纠偏消息也不能继续写死只允许 `read_file/write_file/list_files/execute_command`；若保留工具名列表，必须由同一份实际 tool set 渲染；
- schema golden 不漂。

Commit：

```text
fix(harness-evidence): render tool runtime prompt from actual tool set
```

---

### Task E1：新增 evidence token setting + ledger

#### 生产改动

1. `backend/app/core/config.py`
   - 加 `tool_runtime_evidence_tokens_enabled: bool = False`。

2. 新增 `backend/app/services/tool_runtime/evidence_tokens.py`
   - `EvidenceToken` dataclass；
   - `EvidenceTokenLedger`；
   - `canonicalize_search_hit_to_token_payload(...)`；
   - `expand_token_to_evidence_item(...)`；
   - `quote_hash` helper。

3. `SandboxDispatchContext`
   - 加 `evidence_ledger: EvidenceTokenLedger | None = None`，默认 None。

#### 测试

新增 `backend/tests/unit/test_tool_runtime_evidence_tokens.py`：

- mint token 后可 resolve；
- 伪造 token 不 resolve；
- 同 run 内 token_id stable enough / opaque；
- public trace summary 不含 full quote/content；
- expand 输出 canonical evidence 字段；
- source fields 为空时仍有安全默认。

Commit：

```text
feat(harness-evidence): add runtime evidence token ledger
```

---

### Task E2：`search_skill_kb` 在 tool_runtime 中 mint token

#### 生产改动

1. 修改 `build_search_skill_kb_runtime_tool(...)`
   - 继续复用 `build_search_skill_kb_payload_executor(...)`；
   - 仅当 `dispatch_ctx.evidence_ledger is not None` 时，为每条 result mint token；
   - 给 result 添加 `evidence_token_id`；
   - 不改默认 runtime helper 的基本返回。

2. 修改 `_build_tool_runtime_tool_set(...)`
   - 读 setting + version authority；
   - 当 active 时初始化 `dispatch_ctx.evidence_ledger`；
   - `ToolSpec.mints_evidence=True` 保持；B2 开始实际消费这个字段。

#### 测试

扩展：

- `test_search_skill_kb_tool_builder.py`
  - 默认 payload executor 仍不返回 token；
  - tool_runtime executor 在 ledger active 时返回 token；
  - error payload 不 mint token；
  - empty query 不 mint token；
  - `ok=true` 仍正确。

- `test_tool_runtime_host_search_kb.py`
  - flag off：`search_skill_kb` 暴露但无 token 字段；
  - flag on：同样查询返回 token 字段，ledger 计数增加。

Commit：

```text
feat(harness-evidence): mint tokens from search_skill_kb results
```

---

### Task E3：输出契约 finalizer（硬保证）

#### 生产改动

新增 `backend/app/services/tool_runtime/evidence_contract.py`：

```python
def contract_active(settings, version_meta, runtime_tool_set, dispatch_ctx) -> bool: ...

def finalize_result_json_evidence_contract(
    *,
    session,
    ledger,
    result_path="/output/result.json",
) -> EvidenceContractResult:
    ...
```

行为：

1. `/output/result.json` 不存在：返回 inactive/no_result，不失败。
2. result 不是 JSON object：合同 active 时失败，错误明确。
3. 递归扫描所有 `evidence` arrays。
4. 有 token：resolve 后替换为 canonical evidence。
5. invalid token：contract violation。
6. legacy source fields without token：contract violation。
7. 成功时写回同一个 `/output/result.json`。

接线点：

- 在 `run_tool_runtime_agent()` 中放在现有 ECL hook 之前、artifact 收集之前。
- 这不是为了支持 both-on；both-on 会在运行前拒绝。这个位置只是保证 token 展开发生在最终产物收集前，并避免未来误把 token-only result 交给后续 hook。

Both-on 策略：

- 本包不支持 EvidenceToken contract 与 ECL 同时开启。原因：token 展开后的 evidence 形态是 `source_type=platform_kb_token` + `provenance.evidence_token_id`，并不保证满足 ECL 现有 G2/G3 的 `ref_id`/bundle KB 形态。
- Guard 粒度必须是 **`evidence_contract_active_for_this_run && _ecl_active_config(version)`**，不是全局 evidence flag 与 ECL flag 的简单相与。`contract_active(...)` 应包含全局开关、版本声明 `search_skill_kb`、本 run 实际构造出会 mint token 的 tool/ledger 等条件。
- 只有当本 run 真的会铸 token 且 ECL 也 active 时，运行前 fail-closed（建议在 `_execute_deep_agent` 或 runtime setup 层拒绝并给出明确错误）。纯 ECL、未声明 `search_skill_kb`、不会激活 token 契约的技能不应被全局 evidence 开关误杀。
- ECL 兼容/退场是后续决策，不属于 B2/B4-min。

#### 测试

新增 `backend/tests/unit/test_tool_runtime_evidence_contract.py`：

- token-only evidence 被展开；
- agent 手写 quote/doc_title 无 token -> violation；
- invalid token -> violation；
- token + agent 手写 quote/ref -> violation；
- contract-active EvidenceToken + ECL both-on -> explicit fail-closed；
- global evidence flag on + ECL active + no `search_skill_kb` declaration/no contract active -> allowed to run（不误杀纯 ECL）；
- token 展开保留 evidence item 内非来源字段；
- no `/output/result.json` -> no-op；
- no evidence arrays -> passed with zero referenced；
- nested records/findings/evidence 可递归处理；
- finalizer 不修改 finding status。

Commit：

```text
feat(harness-evidence): finalize result evidence from platform tokens
```

---

### Task E4：早期 write/execute 预校验（恢复体验）

> 若 E3 已证明硬保证成立，E4 只改善 agent 当轮可恢复性；但建议同包完成，避免真实 run 到最后才失败。

#### 生产改动

1. 新增 `_evidence_contract_result_json_path(path, version_meta)`：
   - 最小只保护 `/output/result.json`；
   - 不复用 document runtime 的 `/work/result_*.json` 规则，避免互相污染。

2. `write_file` 分支：
   - 当 evidence contract active 且 path 是 `/output/result.json`，写前跑结构预校验；
   - invalid 时不写文件，返回 `ok=false` + actionable error。

3. `execute_command` 分支：
   - 当 evidence contract active，快照 `/output/result.json`；
   - 命令成功且文件变化后跑结构预校验；
   - invalid 时返回 `ok=false`，标 warning。

#### 测试

扩展 `test_tool_runtime_dispatch_helper.py` 或新增文件：

- `write_file` invalid token -> payload ok false，文件未写；
- `write_file` valid token-only -> payload ok true；
- `write_file` token + 手写 quote/ref -> payload ok false，文件未写；
- `execute_command` 改出 invalid evidence -> payload ok false；
- `execute_command` 改出 token + 手写 quote/ref -> payload ok false；
- 关闭 evidence flag 时完全沿用旧行为。

Commit：

```text
feat(harness-evidence): prevalidate protected result evidence writes
```

---

### Task E5：B4-min structural coverage trace

#### 生产改动

1. `EvidenceContractResult` 输出 coverage counts。
2. `run_tool_runtime_agent()` 最终 result trace 增加：

```python
result["trace"]["tool_runtime_evidence"] = coverage_summary
```

3. summary 只含 counts/hash/token ids，不含 full quote。
4. `warnings` 加最小 warning：
   - `tool_runtime_evidence_contract_active`
   - `tool_runtime_evidence_tokens_expanded`
   - `tool_runtime_evidence_contract_violation`（失败前）

#### 测试

- trace summary active/passed；
- minted 3 / referenced 2 / unused 1；
- invalid token violation 不产生 success trace；
- trace 中不含 quote_text/content 原文；
- no token active 时 trace 无该字段，零行为变化。

Commit：

```text
feat(harness-evidence): record structural evidence coverage
```

---

### Task E6：回归与 smoke

#### 必跑单测

```bash
LLM_MOCK_MODE=true PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_deep_agent_runtime \
  backend.tests.unit.test_ecl_runtime_passthrough \
  backend.tests.unit.test_ecl_posture_injection \
  backend.tests.unit.test_run_tool_context \
  backend.tests.unit.test_sandbox_dispatch_context \
  backend.tests.unit.test_tool_registry \
  backend.tests.unit.test_run_tool_context_wiring \
  backend.tests.unit.test_tool_runtime_schema_golden \
  backend.tests.unit.test_tool_runtime_registry_security \
  backend.tests.unit.test_tool_runtime_dispatch_helper \
  backend.tests.unit.test_harness_b1a_smoke \
  backend.tests.unit.test_tool_runtime_tools_authority \
  backend.tests.unit.test_tool_runtime_tools_plumbing \
  backend.tests.unit.test_search_skill_kb_tool_builder \
  backend.tests.unit.test_tool_runtime_host_search_kb \
  backend.tests.unit.test_tool_runtime_evidence_tokens \
  backend.tests.unit.test_tool_runtime_evidence_contract \
  backend.tests.unit.test_skill_eval_service.TestCloneVersionWithOverlay \
  backend.tests.unit.test_local_skill_package_service.TestLocalSkillPackageService
```

#### Smoke

用 fake LLM / fake sandbox 跑一个最小 `tool_runtime_v1` loop：

1. agent 调 `search_skill_kb`；
2. tool 返回 `evidence_token_id`；
3. agent 写 `/output/result.json`，evidence 只填 token；
4. runtime finalizer 展开 evidence；
5. trace 有 coverage summary；
6. ECL flag off 时无 `evidence_convergence` 输出污染。

Commit：

```text
test(harness-evidence): end-to-end token expansion smoke
```

---

## 4. 验收标准（DoD）

- 默认开关 OFF 时，B1b 224 门禁保持绿，`search_skill_kb` 返回形态与当前 B1b 等价。
- 开关 ON 时，`search_skill_kb` 在 `tool_runtime_v1` 返回 `evidence_token_id`。
- 最终 `/output/result.json` 只要引用有效 token，就被平台展开 canonical evidence。
- 本包 coverage 明确只覆盖 `/output/result.json` 里的 `evidence[]`；其它产物/键名未纳入保证。
- agent 手写 quote/ref/doc_title 不能作为受保护 evidence 混过契约。
- token + agent 手写 quote/ref/doc_title 必须 fail-closed。
- invalid/forged token 不能通过。
- EvidenceToken contract 真实激活且 ECL active 时必须 fail-closed 或显式不支持，不能声称顺序正确就兼容。
- 全局 evidence flag 打开但本 run 不激活 token contract 时，不应误杀纯 ECL 技能。
- `trace.tool_runtime_evidence` 只含结构计数和 token/hash，不含 full quote。
- B4-min 不改 finding status、不跑 LLM verifier、不做 G1-G6、不碰 ECL 退场。
- default runtime 的 `search_skill_kb` 不被 token shape 改动。
- `HOST_PROCESS` 仍不可达；`run_script` 仍不会进入 `tool_runtime_v1`。

---

## 5. 最容易被评审打穿的点

### R1：只给工具结果加 token，却不约束最终输出

这是 P0。必须有 finalizer 硬保证，否则 agent 仍能手写 quote/ref。

### R2：把 B4-min 写成 ECL 变种

B4-min 只能做结构 coverage。只看 minted/referenced/invalid/legacy；不判断证据是否支持结论，不降级，不 block finding。

### R3：改共享 helper 导致 default runtime 回归

`build_search_skill_kb_payload_executor(...)` 是 default/runtime 共用。B2 token 化只能发生在 `build_search_skill_kb_runtime_tool(...)` 包装层或更窄位置。

### R4：trace 持久化 full quote

token ledger 可在内存里保留 quote 以便展开结果；trace/DB 中只写 hash/counts/token ids。最终 artifact/result 本来就是用户产物，trace 不重复写原文。

### R5：动态 prompt 没改，schema 有工具但 prompt 说只有 4 个

B1b 后的真实代码仍有历史文案风险。B2 第一项必须改成按实际 tool set 渲染。

### R6：ECL both-on 被误认为兼容

本包不支持 ECL 与 EvidenceToken contract 同时开启。即使 EvidenceToken finalizer 先展开 token，展开后的 canonical evidence 也未必满足 ECL 的 `ref_id`/bundle KB 形态。必须用 `contract_active && ecl_active` hard guard，不要靠顺序兜，也不要用全局开关误杀未激活 token contract 的纯 ECL run。

---

## 6. 给 Claude/Codex review 的重点问题

1. 这个计划有没有真的堵住 agent 手写 quote/ref，还是只是 token 口号？
2. B4-min 有没有滑回 ECL 语义 gate？
3. 是否不小心改了 default runtime 的 `search_skill_kb` 返回形态？
4. token ledger 是否只认当次 run 内真实 mint 的 token？
5. trace 是否避免持久化 full quote？
6. prompt 动态工具列表是否是 B2 的硬前置？
7. EvidenceToken contract 与 ECL both-on 是否被明确拒绝，而不是误称兼容？guard 是否避免误杀纯 ECL run？
8. 是否存在 `execute_command` 写 result 绕过 `write_file` 预校验的路径？finalizer 是否兜住？
