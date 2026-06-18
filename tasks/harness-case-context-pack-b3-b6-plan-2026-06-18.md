# Harness Case/Context Pack (B3 + B6-min) Plan

> 日期：2026-06-18  
> 目标分支建议：`codex/harness-case-context-b3-b6min`  
> 基线：`main` after `d5356b82 feat(harness): add tool runtime evidence tokens`  
> 范围：给 `tool_runtime_v1` 增加最小、只读、显式授权的 case/context 读取能力，并让 eval 能用 synthetic context snapshot 做回归。  
> 非目标：不接真实 PHI 默认流、不做 required checks、不退 ECL、不新增语义 verifier、不改变 finding status。

## 0. 结论先行

这包应该做，但只能做 **B3+B6-min**，不能一口气扩成完整病例工具平台。

本包要验证的 harness 主线是：

1. skill 通过 `tool_runtime_tools_json` 显式声明需要平台 context 工具；
2. runtime 用 `RunToolContext` 挂载平台提供的 context snapshot；
3. agent 通过一个只读 host tool 读取 context；
4. eval case 可以携带同一类 snapshot，形成可重复回归；
5. 本包只接受 synthetic case context，不接真实病例 context，不引入 PHI 外发风险。

换句话说，本包是“运行环境给 agent 提供上下文工具”，不是“输出端再审判 agent 答案”。

## 1. 现状代码锚点

已核实的当前事实：

- `RunToolContext` 已有 `case_id`、`review_run_id`、`data_scope`、`rule_scope` 等字段，但没有 `case_context_snapshot` 这类可直接供工具返回的上下文载体：`backend/app/services/tool_runtime/run_tool_context.py`。
- `tool_runtime_tools_json` 是 owner-only 私有技能元数据，B1b 已用于声明 `search_skill_kb`，并在 create/materialize/eval-improve clone 等路径保留。
- registry 目前只允许 `HOST_DB/read/search_skill_kb`，其它 host 工具 fail-closed；realm 当前只有 `SANDBOX/HOST_DB/HOST_PROCESS`，本包要新增只读上下文 realm：`backend/app/services/tool_runtime/registry.py`。
- general scope 的 `/skill-runs` 明确拒绝 `case_id`，不能为本包偷偷放开：`backend/app/services/skill_run_router_service.py::_validate_general_request`。
- editor test 的 `tool_runtime_v1` 分支已在 worker thread 内打开 `get_conn()` 并构造 `RunToolContext`：`backend/app/api/v1/skill_test.py`。
- eval case 当前只有 `input_text/input_files/expected_output/assertions`，没有 context snapshot：`backend/app/services/skill_eval_service.py` 与 `backend/app/core/database_pg.py::skill_eval_cases`。

## 2. 产品边界

### 做

- 新增一个平台上下文工具：`read_case_context`。
- 该工具只读、无副作用、不 mint evidence token。
- 工具只返回 runtime 已挂载的 `case_context_snapshot`，不让 agent 自己传 `case_id` 去任意查 DB。
- eval case 支持保存 synthetic `context_snapshot_json`，用于无 PHI 回归。
- `run_skill_sync` 增加内部参数，并经 `_execute_deep_agent` 把 context snapshot 传到 `RunToolContext`。
- 默认全部关闭，现有 skill 零行为变化。

### 不做

- 不修改 public general `/skill-runs` 的 `case_id_not_allowed` 规则。
- 不在默认路径里从真实 `review_cases` 自动加载 PHI。
- 不把 PDF 原文、页面 OCR、文件路径、storage key 直接暴露给 agent。
- 不新增 `read_patient_record`、`read_medication_orders`、`read_labs` 等一堆细工具。
- 不把 context tool 产物当 evidence token，也不接 B2 finalizer。
- 不做必查清单、coverage required checks、ECL 退场。

## 3. 核心设计

### 3.1 Context Snapshot Contract

新增最小 schema：`case_context_snapshot_v1`。

建议形态：

```json
{
  "schema_version": "case_context_snapshot_v1",
  "source": "synthetic_eval",
  "case_id": "synthetic-case-001",
  "case_version": 1,
  "patient_context": {
    "age": 72,
    "sex": "F",
    "department": "cardiology"
  },
  "patient_facts": {},
  "clinical_facts": {},
  "documents": [
    {"doc_id": "doc-1", "title": "synthetic discharge summary", "kind": "summary"}
  ],
  "warnings": []
}
```

规则：

- `schema_version` 必须是 `case_context_snapshot_v1`。
- `source` 第一版只允许 `synthetic_eval`。
- `synthetic_eval` 是唯一允许持久化到 eval case 的 source。
- `explicit_internal` 本包不接受。它是未来真实病例授权包的候选 source，不在本期实现。
- `patient_context/patient_facts/clinical_facts` 必须是对象，默认 `{}`。
- `documents` 只允许元数据，不允许 raw text、storage path、file path。
- snapshot 上限：建议 64KB，超过 fail-closed。
- 本包只保证 synthetic snapshot 路径；任何非 `synthetic_eval` source 都 fail-closed。真实 PHI/真实病例 snapshot 只能走未来独立授权 + cleanup/runbook。

### 3.2 Tool: `read_case_context`

工具目的：

> Return the platform-provided case context snapshot attached to this run. Use this when the skill needs patient/case facts supplied by the platform. This tool does not search the knowledge base, does not read raw PDF text, and does not validate conclusions.

参数：

```json
{
  "section": {
    "type": "string",
    "enum": ["all", "patient_context", "patient_facts", "clinical_facts", "documents", "metadata"],
    "default": "all"
  }
}
```

返回：

```json
{
  "ok": true,
  "section": "all",
  "schema_version": "case_context_snapshot_v1",
  "case_id": "synthetic-case-001",
  "case_version": 1,
  "context": {...},
  "warnings": []
}
```

错误必须可恢复：

- `case_context_missing`：本 run 没挂载 context snapshot。
- `case_context_disabled`：全局开关未启用。
- `case_context_invalid`：snapshot schema 不合法。
- `case_context_section_invalid`：section 参数非法。

注意：这里选择一个综合工具，而不是多个细工具，是为了减少 agent 工具选择歧义。后续如果真实 case data 变大，再考虑 section/page 化。

## 4. 安全决策

### D1：全局开关默认 OFF

新增：

```text
TOOL_RUNTIME_CASE_CONTEXT_ENABLED=false
```

默认 OFF 时：

- 即使 skill 声明了 `read_case_context`，runtime 也 fail-closed，并在 LLM 调用前报清楚“case context tools disabled”。
- 不在 prompt 暗示可用 context。
- 不影响现有 `search_skill_kb` 和 B2 evidence token。

### D2：声明源仍用 `tool_runtime_tools_json`

扩展 `SUPPORTED_TOOL_RUNTIME_HOST_TOOLS`：

```python
{"search_skill_kb", "read_case_context"}
```

仍只允许字符串工具名。realm/access/server handler 由平台决定。Manifest 不能伪造 `host_process` 或写权限。

### D3：tool 只读 snapshot，不收 `case_id`

`read_case_context` 参数里不允许 `case_id`。  
tool 只能读取 `RunToolContext.case_context_snapshot`。

理由：

- 防止 agent 枚举或猜测病例 ID；
- 避免把 RBAC 复杂度放进 LLM 可控输入；
- eval 可以传 synthetic snapshot；
- 真病例接入必须先经过独立 PHI/合规授权。

### D4：registry 两层 fail-closed + 独立上下文 realm

上游声明 gate：

- 只有 `tool_runtime_tools_json.enabled_tools` 包含 `read_case_context` 才尝试构造。

registry 兜底：

- 新增 `Realm.HOST_CONTEXT = "host_context"`，语义是“只读本 run 已挂载的平台上下文，不查 DB、不碰宿主进程、不读沙箱文件”。
- 只允许 `(Realm.HOST_CONTEXT, access="read", name="read_case_context")`。
- `required_context=("case_context_snapshot",)`。
- 若缺 context，构造 runtime tool set 时 fail-closed，不能进入 LLM。
- `read_case_context` 不允许用 `HOST_DB` 伪装；`HOST_DB` 仍只保留给真正查库的 `search_skill_kb`。

### D5：不碰 ECL/B2 finalizer

`read_case_context` 不是 evidence tool：

- `mints_evidence=False`；
- 不生成 `evidence_token_id`；
- 不参与 `/output/result.json` finalizer；
- 不改 finding status；
- 不跑 verifier。
- 若 B2 evidence token 同时开启，prompt/测试必须明确：case facts 可用于 reasoning/conclusion，不要写入 `finding.evidence[]`；本包不支持 case-facts-as-evidence。

### D6：context 不进持久化 trace/options

`read_case_context` 的工具返回会给 agent 看完整 synthetic context，但持久化 trace 不能照抄工具结果：

- `trace.steps[].result_preview` 对 `read_case_context` 必须使用 redacted summary，例如 `{tool, section, schema_version, source, doc_count, patient_context_keys, patient_fact_keys, clinical_fact_keys, context_redacted:true}`。
- 不记录 `patient_context/patient_facts/clinical_facts/documents` 的值。
- `case_context_snapshot` 是内存专用参数，不能塞进 `options_override`、`options_json`、`inputs_snapshot_json`。

这条即使本包只允许 synthetic 也必须做，避免留下“上下文工具默认把 context 原样落库”的坏架构先例。

## 5. 实施任务

### Task C0：计划落地前置检查

执行前确认：

- 当前 `main` 是最新本地 main；
- 工作树脏改动与本包无关，不纳入 commit；
- 不跑真实患者数据；
- 不修改 public general `/skill-runs` 的 `case_id` 规则。

### Task C1：Context schema + Settings

文件：

- `backend/app/core/config.py`
- 新增 `backend/app/services/tool_runtime/case_context_snapshot.py`
- 测试 `backend/tests/unit/test_tool_runtime_case_context_snapshot.py`

实现：

- `tool_runtime_case_context_enabled: bool`，env 为 `TOOL_RUNTIME_CASE_CONTEXT_ENABLED`，默认 false。
- `normalize_case_context_snapshot(raw) -> dict | None`。
- `normalize_eval_case_context_snapshot(raw) -> dict | None` 或等价 helper：复用通用 normalize；保留这个 helper 是为了让 eval 持久化边界在代码里显式可见。
- 校验 schema version、对象字段、documents 元数据形态、大小上限。
- 不记录 raw text。

测试：

- 默认 OFF；
- env true 生效；
- valid synthetic snapshot 通过；
- raw text/path/storage_key 出现在 documents 时拒绝；
- 超大小拒绝；
- unknown schema 拒绝。
- `explicit_internal` 或任何非 `synthetic_eval` source 均拒绝。

### Task C2：RunToolContext 承载 snapshot

文件：

- `backend/app/services/tool_runtime/run_tool_context.py`
- `backend/tests/unit/test_run_tool_context.py`

实现：

- 增加 `case_context_snapshot: dict[str, Any] | None = None`。
- 加入 `_SUPPORTED_FIELDS`。
- `has_context_value("case_context_snapshot")` 仅当非 None。

测试：

- field support；
- None 不算 present；
- synthetic snapshot 算 present；
- 现有 from_run 默认行为不变。

### Task C3：Authority + Registry 支持 `read_case_context`

文件：

- `backend/app/services/tool_runtime/tool_authority.py`
- `backend/app/services/tool_runtime/registry.py`
- 相关 tests：
  - `test_tool_runtime_tools_authority.py`
  - `test_tool_registry.py`
  - `test_tool_runtime_registry_security.py`

实现：

- `normalize_tool_runtime_tools` 接受 `read_case_context`。
- object-shaped entry 仍拒绝。
- wrong runtime 仍拒绝。
- 新增 `Realm.HOST_CONTEXT`。
- registry 允许 `HOST_CONTEXT/read/read_case_context`。
- required_context 强制生效。

测试：

- `["read_case_context"]` canonicalize；
- `["search_skill_kb", "read_case_context"]` 去重保序；
- wrong runtime fail；
- missing `case_context_snapshot` fail；
- host_process/read_case_context、HOST_DB/read_case_context、HOST_CONTEXT/write 均 fail。

### Task C4：实现 `read_case_context` tool

新增：

- `backend/app/services/tool_runtime/case_context_tool.py`
- `backend/tests/unit/test_tool_runtime_case_context_tool.py`

实现：

- `READ_CASE_CONTEXT_SCHEMA`。
- `build_read_case_context_runtime_tool(snapshot)`。
- 支持 `section` 参数。
- 返回 JSON-safe payload。
- 不访问 DB。
- 不 mint evidence。
- 提供/配套一个 trace redaction helper，供 runtime 记录 `read_case_context` 摘要而不是原始 payload。

测试：

- section=all 返回完整 context；
- section=patient_facts 只返回对应字段；
- section=documents 不含 raw text/path；
- invalid section 返回 `{ok:false,error:...}`，不抛未捕获异常；
- snapshot invalid 时 builder 或 dispatch fail-closed。
- trace redaction 输出只含 section/schema/source/counts/keys/redacted marker，不含 context 值。

### Task C5：接入 tool_runtime_v1

文件：

- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/tool_runtime/sandbox_dispatch_context.py` 如需要
- `backend/tests/unit/test_tool_runtime_host_case_context.py`

实现：

- `_build_tool_runtime_tool_set` 加 `read_case_context` 分支。
- 若声明了 `read_case_context`：
  - settings flag OFF -> raise `DeepAgentError("tool_runtime case context tools disabled")` before LLM；
  - 不要求 `host_conn`，因为工具是 `HOST_CONTEXT`，只读 `RunToolContext.case_context_snapshot`；
  - `run_ctx.case_context_snapshot` 缺失 -> fail-closed before LLM；
  - snapshot invalid -> fail-closed before LLM；
  - 成功时加入 `ToolSpec(realm=Realm.HOST_CONTEXT, access="read", required_context=("case_context_snapshot",))`。
- prompt 使用真实 schema 动态展示工具名。不要额外写“必须读病例”之类诱导。
- 标准 queued general task 和 editor test 默认不挂 context；若 skill 声明 `read_case_context`，它们会在 LLM 前 fail-closed。这是本包的有意边界，不是回归。
- tool trace 记录时，`read_case_context` 必须走 redacted preview；不能使用通用 `json.dumps(tool_payload)[:800]` 原样预览。

测试：

- 未声明 -> 仍只有四个 sandbox 工具；
- 声明但 flag OFF -> LLM 前 fail-closed；
- flag ON 但 snapshot missing -> LLM 前 fail-closed；
- flag ON + snapshot valid -> tool 出现在 schema，dispatch 成功；
- 与 `search_skill_kb` 同时声明时两个工具都可用；
- B2 evidence token 开关互不影响。
- dispatch `read_case_context` 后 trace 中不含 context 字段值。

### Task C6：内部运行入口经 `_execute_deep_agent` 传 context

文件：

- `backend/app/services/general_task_service.py`
- `backend/app/api/v1/skill_test.py`
- `backend/tests/unit/test_run_tool_context_wiring.py`

实现建议：

- `run_skill_sync(..., tool_runtime_context: dict[str, Any] | None = None)`。
- 只读取 `tool_runtime_context.get("case_context_snapshot")`。
- `case_context_snapshot` 绝不从 `options_override` 读取，也不允许写入 `options_override`。
- normalize 后传给 `_execute_deep_agent(..., case_context_snapshot=...)`。
- `_execute_deep_agent` 新增 keyword-only 参数 `case_context_snapshot: dict[str, Any] | None = None`。
- 在 `_execute_deep_agent` 内的 `RunToolContext.from_run(...)` 构造点传入 `case_context_snapshot=case_context_snapshot`。
- editor test 分支可传空/None，不改变现有行为。
- queued general task 不新增 public case 参数，本包不接；`_run_task` 调 `_execute_deep_agent` 时显式传 `case_context_snapshot=None` 或保持默认 None。

测试：

- `run_skill_sync` 传 synthetic context -> `_execute_deep_agent` 被调用时带 `case_context_snapshot`，且最终 `RunToolContext.case_context_snapshot` 非 None；
- 不传 -> None；
- `options_json` 和 `inputs_snapshot_json` 不包含 `case_context_snapshot`；
- editor `tool_runtime_v1` 分支仍能构造 RunToolContext，不带 context；
- queued `_run_task` 不从 payload/options 私自取 case context；
- general `/skill-runs` 的 `case_id_not_allowed` 现有行为不变。

### Task C7：Eval case 支持 synthetic context snapshot

文件：

- `backend/app/core/database_pg.py`
- `backend/app/services/skill_eval_service.py`
- API schema 如存在 eval case request/response，需要同步
- 测试：
  - `backend/tests/unit/test_skill_eval_service.py` 或新增 `test_skill_eval_case_context.py`

实现：

- `skill_eval_cases` 增加 `context_snapshot_json TEXT`。
- init/DDL `ADD COLUMN IF NOT EXISTS`。
- create/update/list/hydrate 支持 `context_snapshot`，但 create/update 必须代码强制 `source == "synthetic_eval"`；传任何非 synthetic source 必须拒绝。
- `_run_with_skill` 和 `previous_version` baseline 调 `run_skill_sync(..., tool_runtime_context={"case_context_snapshot": case_data.get("context_snapshot")})`。
- `skill_eval_runs.case_snapshot` 继续保存完整 eval case snapshot，其中只允许包含 synthetic context。

测试：

- create eval case with synthetic context；
- create/update eval case with non-`synthetic_eval` context is rejected；
- update context；
- list/hydrate returns context；
- `_run_with_skill` passes context to `run_skill_sync`；
- baseline previous_version passes the same context；
- context absent remains backward compatible。

### Task C8：Focused regression

建议命令：

```bash
LLM_MOCK_MODE=true PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_run_tool_context \
  backend.tests.unit.test_tool_registry \
  backend.tests.unit.test_tool_runtime_registry_security \
  backend.tests.unit.test_tool_runtime_tools_authority \
  backend.tests.unit.test_tool_runtime_tools_plumbing \
  backend.tests.unit.test_tool_runtime_host_search_kb \
  backend.tests.unit.test_tool_runtime_host_case_context \
  backend.tests.unit.test_tool_runtime_case_context_tool \
  backend.tests.unit.test_tool_runtime_case_context_snapshot \
  backend.tests.unit.test_run_tool_context_wiring \
  backend.tests.unit.test_tool_runtime_case_context_trace_redaction \
  backend.tests.unit.test_skill_eval_service.TestCloneVersionWithOverlay \
  backend.tests.unit.test_local_skill_package_service.TestLocalSkillPackageService \
  backend.tests.unit.test_deep_agent_runtime \
  backend.tests.unit.test_ecl_runtime_passthrough \
  backend.tests.unit.test_tool_runtime_evidence_tokens \
  backend.tests.unit.test_tool_runtime_evidence_contract \
  -v
```

若本机 Python 3.9 下 route-suite 仍有 `str | None` 注解问题，不把它算作本包回归，但需要说明。

## 6. 不变量

必须满足：

1. 默认 OFF，现有 skill 零行为变化。
2. 不声明 `read_case_context` 的 skill 不看到该工具。
3. 声明但缺 context -> LLM 前 fail-closed。
4. 工具不接受 `case_id` 参数。
5. 所有本包 context snapshot 只接受 `source == "synthetic_eval"`，不要求也不允许真实 DB/PHI。
6. public general `/skill-runs` 继续拒绝 `case_id`。
7. 不新增 output gate，不改 finding status。
8. 不把 context snapshot 自动变成 evidence。
9. 不把 raw PDF/page text/file path/storage key 暴露给 agent。
10. 与 `search_skill_kb`、B2 evidence token、ECL 互不耦合；case facts 不写入 `evidence[]`。
11. `read_case_context` 的持久化 trace 只含 redacted summary，不含 context 值。
12. `case_context_snapshot` 不进入 `options_json` 或 `inputs_snapshot_json`。

## 7. 风险与对策

### R1：又变成一堆病例细工具

对策：本包只做 `read_case_context` 一个综合工具。后续只有当真实失败表明 section 参数不够用，才拆工具。

### R2：偷偷打开 PHI 外发

对策：默认 flag OFF；所有 normalize/create/update/run plumbing 都只接受 `source == "synthetic_eval"`；不从真实 `review_cases` 自动构造 snapshot；`read_case_context` trace redaction 禁止上下文值落库。真实 PHI 复测必须另走授权。

### R3：general path 被偷偷加 case_id

对策：不改 `_validate_general_request`。新增测试锁住 `case_id_not_allowed`。

### R4：context snapshot 过大污染 prompt/trace

对策：snapshot normalize 限 64KB；工具按 section 返回；trace 只记 redacted summary，不记录完整 context。

### R5：eval context 成为新 PHI 存储洞

对策：不是只靠 docs。本包整体拒绝非 `synthetic_eval` source，并覆盖 create/update/run plumbing 测试。真实 PHI eval 另行授权；若未来做，要有 cleanup/runbook。

### R6：和 B2 evidence token 混淆

对策：`read_case_context.mints_evidence=False`，输出不能直接当 final evidence token。若 skill 要引用病例事实作为 evidence，这是后续 Case Evidence Token 包，不在本期。

### R7：realm 分类失真

对策：新增 `HOST_CONTEXT`，只表示只读本 run 挂载上下文。`read_case_context` 不归入 `HOST_DB`，避免以后把不查库的上下文工具都塞进 DB realm。

### R8：工具 trace 泄漏 context

对策：为 `read_case_context` 增加专门 trace redaction，不能走通用 `result_preview=json.dumps(tool_payload)[:800]`；新增行为测试驱动一次 sync run/dispatch，断言持久化 trace 不含 context 值。

### R9：context 通过 options 旁路持久化

对策：`case_context_snapshot` 只能作为 dedicated in-memory parameter 传递，永不从 `options_override` 读取，且测试断言 `options_json/inputs_snapshot_json` 不含该字段。

## 8. DoD

- [x] 新 plan 通过对抗性 review，无 P0/P1。
- [x] `TOOL_RUNTIME_CASE_CONTEXT_ENABLED` 默认 OFF 测试通过。
- [x] `read_case_context` authority/registry/schema/dispatch 行为测试通过。
- [x] 缺 context/flag OFF 均在 LLM 前 fail-closed。
- [x] eval case CRUD + run plumbing 支持 synthetic context，且拒绝非 synthetic source 持久化。
- [x] `read_case_context` trace redaction 测试通过，持久化 trace 不含 context 值。
- [x] `case_context_snapshot` 不进入 `options_json/inputs_snapshot_json` 的测试通过。
- [x] 现有 B1b/B2/ECL focused regression 通过。
- [x] 没有真实 PHI fixture、没有真实病例运行、没有 cleanup 需求。
- [x] `git diff --check` 干净。

## 9. Claude Review Prompt 要点

让 Claude review 时重点问：

1. 这是不是仍然在 harness 主线，还是又滑到输出端治理？
2. `read_case_context` 单工具是否足够，还是过度/不足？
3. 默认 OFF 是否真的零行为变化？
4. 是否有任何路径让 agent 传 `case_id` 或枚举病例？
5. 是否误把 context 当 evidence？
6. eval context 是否引入 PHI 持久化风险？
7. queued/sync/editor/eval 哪条路径漏了 RunToolContext？
8. registry allowlist 是否又开大了 host 权限？
