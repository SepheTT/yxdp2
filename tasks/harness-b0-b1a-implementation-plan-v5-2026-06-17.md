# Harness B0/B1a 实现计划 v5（可执行终版）

> REQUIRED SUB-SKILL = subagent-driven-development / executing-plans，逐任务 TDD。环境：main `205917cc` 新建 worktree；`LLM_MOCK_MODE=true`；Python ≥3.10。
> v4 经 Codex round-8（无 P0、一 P1 HOST_DB fail-closed + 三 P2）；v5 修死。§A 全核实。

**Goal**：4 沙箱工具经统一注册表分发、**行为等价**；冻结 `RunToolContext`/`SandboxDispatchContext`/`ToolSpec`/`ToolBuilder`/`ToolDispatchResult`。零新增能力、目标零行为变化。

**Architecture**：`build_runtime_tool_set(specs, catalog, run_ctx, dispatch_ctx)`——**B0/B1a 阶段只接受 `Realm.SANDBOX`，其余 realm 一律 fail-closed 拒绝**；`catalog: dict[name, ToolBuilder]` 提供 schema+executor。`dispatch_ctx.counters` 是计数器唯一 source of truth。只改 `run_tool_runtime_agent`，不碰 default。

---

## Codex round-8 → 任务映射

| 项 | 修在 | 验收 |
|---|---|---|
| P1 HOST_DB 非 fail-closed | B0-3 | `if spec.realm is not Realm.SANDBOX: raise`；测 HOST_DB **和** HOST_PROCESS 都 →ValueError |
| P2 counters 漏 :2493 yibao finalizer | B1a-0a / §A | 迁移清单补 `tool_calls_executed = _finalize_yibao_appeal_result(...)` :2493 |
| P2 schema golden 同源自证 | B1a-2 | 加**冻结 literal fixture**，非"自己比自己" |
| P2 Task0 先提交后 baseline | Task 0 | 先跑 baseline，再 docs commit |

---

## Task 0：前置（先 baseline，再搬文档）

- [ ] **Step 1**：main `205917cc` 建 worktree。
- [ ] **Step 2（先 baseline，修 P2）**：
  ```
  LLM_MOCK_MODE=true PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
    backend.tests.unit.test_deep_agent_runtime \
    backend.tests.unit.test_ecl_runtime_passthrough \
    backend.tests.unit.test_ecl_posture_injection -v
  ```
  记录绿数；每 commit 前复跑。
- [ ] **Step 3**：v5 蓝图 + 本计划复制进 `tasks/`，**单独 commit** `docs(harness): move blueprint+plan into tasks`（`__init__.py` 留 B0-1）。
- [ ] **Step 4**：核对 §A 与当前代码；不符先停改计划。

---

## Task B0-1：`RunToolContext`（+ 包初始化）

**Files**：Create `backend/app/services/tool_runtime/__init__.py` + `run_tool_context.py`；Test `test_run_tool_context.py`

- [ ] **Step 1：失败测试**——`@dataclass(frozen=True)`：`run_id/user_id/is_admin/department_id`；留位 `case_id/...=None`；`supports_field`(已声明)vs `has_context_value`(有值)语义注释钉死。
- [ ] **Step 2-3**：实现 + `RunToolContext.from_run(...)` 把空 `user_id` normalize 为 `"system"`。
- [ ] **Step 4-5**：跑通过→commit `feat(harness-b0): RunToolContext + package init`

---

## Task B0-2：`SandboxDispatchContext`（counters 唯一源 + yibao）

**Files**：Create `.../tool_runtime/sandbox_dispatch_context.py`；Test `test_sandbox_dispatch_context.py`

> counters 契约：`dispatch_ctx.counters` 唯一 source of truth，循环与 dispatch 都读写它，无局部计数器残留。

- [ ] **Step 1-3**：非 frozen dataclass：`session/warnings/trace_steps/emit/strategy/version_meta/prewarmed_scan_bundle/yibao_runtime_active: bool/counters`。counters 含 §A 全部计数器（get/set/bump）。
- [ ] **Step 4-5**：commit `feat(harness-b0): SandboxDispatchContext (single-source counters, yibao flag)`

---

## Task B0-3：registry（**仅 SANDBOX，其余 fail-closed**，修 P1）

**Files**：Create `.../tool_runtime/registry.py`；Test `test_tool_registry.py`

```python
@dataclass
class ToolBuilder:
    schema: dict
    build_executor: Callable[[SandboxDispatchContext], Callable[[dict], "ToolDispatchResult"]]

def build_runtime_tool_set(specs, catalog, *, run_ctx, dispatch_ctx):
    schemas, executors = [], {}
    for spec in specs:
        if spec.realm is not Realm.SANDBOX:           # B0/B1a fail-closed（B1b 再放开 host_db）
            raise ValueError(f"realm {spec.realm} not allowed in tool_runtime first cut")
        b = catalog[spec.name]
        schemas.append(b.schema)
        executors[spec.name] = b.build_executor(dispatch_ctx)
    return RuntimeToolSet(schemas, executors)
```

- [ ] **Step 1：失败测试**——①**`HOST_DB` spec → ValueError**；②**`HOST_PROCESS` spec → ValueError**（两者都拒，修 P1）；③未知工具 `dispatch`→安全 payload 不 KeyError；④`ToolDispatchResult(payload, blocked_after_bootstrap=False)`；⑤catalog 缺 name→明确错误。
- [ ] **Step 2-3**：实现（`Realm`{SANDBOX,HOST_DB,HOST_PROCESS}、`ToolSpec`、`ToolBuilder`、`ToolDispatchResult`、`RuntimeToolSet.dispatch` 用 `.get` 兜底）。
- [ ] **Step 4-5**：commit `feat(harness-b0): registry catalog, SANDBOX-only fail-closed`

---

## Task B0-4：身份调用链（默认值 + ECL seam）

**Files**：Modify `general_task_service.py`（§A 三处）、`deep_agent_tool_runtime_service.py`；Test `test_run_tool_context_wiring.py`

- [ ] **Step 1-3**：`_execute_deep_agent` 加带默认值 `run_user_id=""/run_is_admin=False/run_department_id=None`；sync(:1473)/queued(:3923) 传真值；queued 查询(:3787) 补 `gr.department_id`；外层造 `RunToolContext`(经 `from_run`)传入；runtime 不自查 DB。
- [ ] **Step 4**：baseline（含 ECL passthrough/posture）复跑证 seam 不坏。
- [ ] **Step 5：commit** `feat(harness-b0): thread identity (optional-default) into RunToolContext`

---

## Task B1a-0a：counters 局部变量迁移到 dispatch_ctx（机械，零变化）

**Files**：Modify `deep_agent_tool_runtime_service.py`

- [ ] **Step 1**：循环前实例化 `dispatch_ctx`；把局部计数器(§A:1764) + dispatch 读(read_file block:2010、stdout offload 用 tool_calls_executed:2172) + post-dispatch 写(:2243-2258) + **yibao finalizer 重赋值 `tool_calls_executed = _finalize_yibao_appeal_result(...)` :2493（修 P2）** 全部改成 `dispatch_ctx.counters.X`。**无局部计数器残留。**
- [ ] **Step 2-3**：baseline 证零变化→commit `refactor(harness-b1a): migrate counters to dispatch_ctx single source (incl. :2493)`

## Task B1a-0b：抽 `_dispatch_sandbox_tool`→ToolDispatchResult（机械，零变化）

- [ ] **Step 1**：抽 §A:2005-2220 if/elif；read_file 的 `blocked_after_bootstrap`(:2023)经返回值带出；循环 OR-累积、每轮(:1981)重置。
- [ ] **Step 2-3**：baseline 证零变化→commit `refactor(harness-b1a): extract _dispatch_sandbox_tool (mechanical)`

---

## Task B1a-1：helper 走注册表 + dispatch golden

**Files**：Modify `deep_agent_tool_runtime_service.py`；Test `test_tool_runtime_dispatch_golden.py`

- [ ] **Step 1**：B1a `catalog`——schema 取自现有 `_build_tool_schemas()` 4 条，`build_executor` 包 `_dispatch_sandbox_tool` 分支。
- [ ] **Step 2**：录 golden（4 工具 × 成功/失败/特例 yibao write:2037·execute:2116/direct-report:2049/result 预校验:2069/warnings/trace/blocked_after_bootstrap；yibao_runtime_active 两路）。
- [ ] **Step 3**：循环改 `runtime_tool_set.dispatch(name,args)`；post-dispatch 状态机留循环。
- [ ] **Step 4-5**：golden + baseline + 状态场景断言→commit `refactor(harness-b1a): route via registry catalog`

---

## Task B1a-2：安全 + schema golden（**非同源**，修 P2）

**Files**：Test `test_tool_runtime_security_boundary.py` + `test_tool_runtime_schema_golden.py`

- [ ] **Step 1：schema golden（非自证）**——把**当前 `_build_tool_schemas()` 输出冻成 literal fixture**（4 条完整 schema 抄进测试文件），断言 ① registry 产出 == fixture ② `_build_tool_schemas()` == fixture；**外加关键字段 literal 断言**：execute_command description 含 timeout cap、各工具 `required`、default 值。这样 schema 函数或 registry 任一漂移都报警（修 P2 同源）。
- [ ] **Step 2：安全断言**——schema 名集=={4}无 run_script；`HOST_DB`/`HOST_PROCESS` spec→ValueError；伪造 run_script/未知工具→安全 payload 不抛不 host-exec；allowed-tools 不当 authority。
- [ ] **Step 3：commit** `test(harness-b1a): non-tautological schema golden + safety boundary`

---

## Task B1a-3：回归冒烟

**Files**：Test `test_harness_b1a_smoke.py`

- [ ] **Step 1**：
  ```
  LLM_MOCK_MODE=true python3 -m unittest \
    backend.tests.unit.test_deep_agent_runtime \
    backend.tests.unit.test_ecl_runtime_passthrough \
    backend.tests.unit.test_ecl_posture_injection \
    backend.tests.unit.test_tool_runtime_dispatch_golden \
    backend.tests.unit.test_tool_runtime_schema_golden \
    backend.tests.unit.test_harness_b1a_smoke -v
  ```
  断言 trace_steps/artifacts/warnings == 基线。
- [ ] **Step 2**：PPI Agentic v2 flag-off 行为回归。
- [ ] **Step 3**：断言可达工具集==4。
- [ ] **Step 4：commit** `test(harness-b1a): behavior-equivalence smoke`

---

## 验收（DoD）
- 五接口冻结；registry **SANDBOX-only fail-closed**（HOST_DB/HOST_PROCESS 均拒）；schema golden 非同源、dispatch golden + 状态场景 + yibao 两路绿。
- 安全断言绿；`_build_skill_runtime_tools`/default **diff 为空**；**无局部计数器残留**（含 :2493）。
- baseline（deep_agent + ECL passthrough/posture）不退；integration e2e 列入；冒烟 + PPI flag-off 绿。

## 围栏（不做）
❌ host 工具（含 HOST_DB，本刀硬拒）｜❌ manifest authority｜❌ 改 default｜❌ case 工具/EvidenceToken/必查地基/ECL 退场。

## 附录 §A（已核实于 main `205917cc`）
| 符号 | 事实 |
|---|---|
| 测试 | `test_deep_agent_runtime`；ECL 直调 `test_ecl_runtime_passthrough`(4)/`test_ecl_posture_injection`(2)/`test_ecl_convergence_e2e`(1) |
| `_execute_deep_agent` | 无身份参数(:3573)；sync:1473/queued:3923；queued 未选 department_id(:3787) |
| schema 源 | `_build_tool_schemas()`(:1134)；execute_command 含 timeout cap 文案+default(:1201) |
| 分发/未知工具 | if/elif :2005-2220；未知工具 payload :2220 |
| counters 局部 | :1764；dispatch 读 :2010 / stdout offload(tool_calls_executed):2172；post-dispatch 写 :2243-2258；**yibao finalizer 重赋值 :2493** |
| blocked_after_bootstrap | 置 :2023 / 重置 :1981 / 消费 :2271 |
| yibao_runtime_active | 设 :1679 / write :2037 / execute :2116 |
| write_file 特例 | yibao:2037 / direct-report:2049 / result 预校验:2069 |
| 默认 5 工具含 run_script(host) | general_task_service.py:2783/2861（不改 default） |
