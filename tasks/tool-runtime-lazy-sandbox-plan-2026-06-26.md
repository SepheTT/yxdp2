# Tool Runtime Lazy Sandbox Plan

日期: 2026-06-26

## 一、目标

让 `tool_runtime_v1` 不再为每一次 run 一开始就启动 sandbox。

当前 `run_tool_runtime_agent()` 在进入 LLM loop 前就执行 `create_sandbox_session(...)`。这对需要 `read_file`、`write_file`、`list_files`、`execute_command` 的技能是合理的，但对只使用以下能力的 run 是浪费:

- `task_create` / `task_update` / `task_list` / `task_get`
- Default Agent 的 `list_skills` / `run_skill`
- `web_search` / `web_fetch`
- `search_skill_kb`
- `read_case_context`
- 纯规划后直接回答

本计划的目标是:

- 只有第一次真正调用 sandbox 工具，或进入明确依赖 sandbox 的 runtime 分支时，才启动 sandbox。
- 不改变任何工具权限、网络授权、URL safety、医疗门禁、证据门禁、launch contract、yibao/document/PPI/Chart-QC 边界。
- 对用户可见的变化是:不需要容器的 Agent/Skill run 更快、更省资源；需要容器的 run 行为不变。

## 二、当前代码事实

### 1. eager sandbox 入口

`backend/app/services/deep_agent_tool_runtime_service.py::run_tool_runtime_agent`

当前在函数前半段:

- `stage_input_files(...)`
- `sandbox_session_id = str(uuid.uuid4())`
- `with create_sandbox_session(...) as session:`
- 在这个 `with` 内完成:
  - yibao runtime 检测
  - document runtime prewarm
  - `SandboxDispatchContext(session=session, ...)`
  - `_build_tool_runtime_tool_set(...)`
  - LLM loop
  - sandbox tool dispatch
  - document/yibao/ECL/evidence token finalize
  - artifact collection

因此即使 run 只调用 host-side `web_search`，也会先启动容器。

### 2. sandbox 工具

`_sandbox_tool_specs()` 定义 4 个 `Realm.SANDBOX` 工具:

- `read_file`
- `write_file`
- `list_files`
- `execute_command`

`_build_sandbox_tool_catalog()` 让这 4 个工具都走:

```python
_dispatch_sandbox_tool(tool_name, args, dispatch_ctx=dispatch_ctx)
```

`_dispatch_sandbox_tool()` 内部直接读取 `dispatch_ctx.session`，并通过 `session.read_text_file/write_text_file/list_directory/execute_command` 操作容器。

### 3. host-side 工具不需要 sandbox

这些工具现在不应该因为 lazy sandbox 被改权限或改行为:

- `Realm.RUN_STATE`: task tools
- `Realm.HOST_ORCHESTRATION`: `list_skills`, `run_skill`
- `Realm.HOST_NETWORK`: `web_fetch`, `web_search`
- `Realm.HOST_DB`: `search_skill_kb`
- `Realm.HOST_CONTEXT`: `read_case_context`

它们都通过 `build_runtime_tool_set()` 的 registry fail-closed 校验，不依赖容器 session。

### 4. 不能粗暴延迟的分支

以下代码现在显式依赖 `session`，需要单独处理:

- `_yibao_appeal_runtime_active(version_meta, session)` 通过 `/skill/scripts/assemble_external_result.py` 判断 yibao finalizer 是否 active。
- document runtime prewarm 会把预热文件写入 `/work`。
- constrained HTML auto-bootstrap 会写 `/output/result.html`。
- document report autofill 会读取 `/work/result_*.json` 并写 `/output/report.md`。
- yibao finalizer 会读取/写入 `/output`。
- evidence token finalize 会读写 `/output/result.json`。
- ECL finalize 会读写 `/output/result.json`。
- `_finalize_required_coverage()` 只读取 bundle 配置、`dispatch_ctx.coverage_events` 和 `version_meta`，不依赖 sandbox session；虽然当前物理上在 eager `with` 内，但 lazy 后必须仍然无条件执行，不能被 `sandbox_started` 门控。
- artifact collection 从 sandbox `/output` 复制到 host `output_dir`。
- `/work` rescue 逻辑需要 sandbox。

所以正确方案不是“删除 sandbox”，而是引入 `ensure_sandbox_session(reason)`。

### 5. 非本计划范围的 eager sandbox

`backend/app/services/general_agent_runtime_service.py` 里也有一个 legacy/general agent sandbox 生命周期，但本计划只处理 `tool_runtime_v1` 的 `run_tool_runtime_agent()`。

不要把本计划解读为“所有 agent runtime 都 lazy”。本轮只优化 tool runtime；legacy/default general agent 若要优化，应另开计划。

## 三、核心设计

### 1. 引入 LazySandboxSessionManager

新增一个很小的内部对象，放在 `deep_agent_tool_runtime_service.py` 或 `tool_runtime/sandbox_session_manager.py`。

职责:

- 保存创建 sandbox 所需参数:
  - `image`
  - `input_dir`
  - `skill_dir`
  - `timeout`
  - `network_disabled`
  - `run_id`
  - `sandbox_session_id`
- 提供:
  - `ensure(reason: str) -> SandboxSession`
  - `started: bool`
  - `session_id: str | None`
  - `close()`
- 第一次 `ensure()` 时才 import/call `create_sandbox_session(...)`，执行 `__enter__()`，记录启动耗时，emit `sandbox_session_started`。
- 后续 `ensure()` 返回同一个 session。
- `finally` 里统一 `close()`，确保异常/取消时清理容器。

建议状态:

```python
class LazySandboxSessionManager:
    started: bool
    session_id: str | None
    session: SandboxSession | None

    def ensure(self, reason: str) -> SandboxSession: ...
    def close(self) -> None: ...
```

`sandbox_session_id` 不再在 run 开始时生成。只有真正启动 sandbox 时才生成。没有启动时，最终 result 里的 `sandbox_session_id` 应为 `None`。

原因: DB 的 `general_runs.sandbox_session_id` 是 nullable；写一个从未启动过的 UUID 会误导审计。

### 2. 改造 SandboxDispatchContext

当前:

```python
class SandboxDispatchContext:
    session: Any
```

实现要求:

```python
class SandboxDispatchContext:
    session: Any | None
    sandbox_manager: Any | None = None

    def require_session(self, reason: str) -> Any:
        ...
```

- 保留 `session` 构造参数，但允许传 `None`。
- 新增 `sandbox_manager: Any | None = None` 或 `ensure_sandbox_session: Callable[[str], Any] | None = None`。
- `require_session()` 通过 manager ensure，并把返回 session 回填到 `dispatch_ctx.session`。
- `_dispatch_sandbox_tool()` 不直接读 `dispatch_ctx.session`，而是调用 `dispatch_ctx.require_session("tool:<name>")`。

注意: `SandboxDispatchContext.session` 当前是第一个无默认字段，后面还有 `warnings/trace_steps/emit/strategy/version_meta` 等无默认字段。直接写成 `session: Any | None = None` 会破坏 dataclass 字段顺序。推荐保持 `session` 为构造参数但传 `None`，新增的 manager 字段放到有默认值字段区。这样 registry 和 host tools 不需要知道 lazy sandbox。

### 3. sandbox 工具触发启动

`_dispatch_sandbox_tool()` 开头改为:

```python
session = dispatch_ctx.require_session(f"tool:{tool_name}")
```

首次调用任一 sandbox 工具时启动容器:

- `read_file`
- `write_file`
- `list_files`
- `execute_command`

启动后，其余逻辑保持原样。

### 4. 运行时分支触发启动

以下分支应主动 `ensure()`:

- document prewarm:
  - `prewarm = _build_document_runtime_prewarm(...)` 命中时，立即 `ensure("document_runtime_prewarm")`。
  - 因为 prewarm 必须在 prompt/LLM loop 之前完成。
- yibao runtime active:
  - 必须把 `_yibao_appeal_runtime_active(...)` 改为 host-side bundle path 判断:
    - 用 `_skill_dir / "scripts/assemble_external_result.py"` 判断，不必为了检测而启动 sandbox。
  - 如果 active，且需要写 notice 或 finalizer 时，再 `ensure("yibao_runtime")`。
  - 这不是可选优化。当前 yibao 检测本身调用 `session.read_text_file(...)`；如果不改成 host-side 检测，每个 run 仍会为了“判断是否 yibao”而启动容器，lazy sandbox 目标会直接失败。
- constrained HTML auto-bootstrap:
  - 两处写 skeleton 前都要 `ensure("constrained_html_autobootstrap")`。
- document report autofill:
  - 只有 prewarm 命中时才可能执行；此时 session 已存在。
- evidence token finalize:
  - 只有 `dispatch_ctx.evidence_ledger is not None` 时执行，finalize 前 `ensure("evidence_token_finalize")`。
- ECL finalize:
  - `evidence_convergence` 命中时，finalize 前 `ensure("evidence_convergence_finalize")`。
- required coverage finalize:
  - `_finalize_required_coverage()` 必须留在 `sandbox_manager.started` 判断之外，无条件运行。
  - 它是 host-side 结算逻辑，不应因为本次 run 没有启动 sandbox 而消失。
- artifact collection/rescue:
  - 只有 `sandbox_manager.started` 时才 collect/rescue。
  - 未启动 sandbox 时 artifacts 直接为空，不启动容器只为扫描空 `/output`。

### 5. prompt 不先启动 sandbox

`_build_tool_runtime_prompt(...)` 可以继续写“沙箱环境”规则，因为 sandbox 工具仍然存在，只是按需启动。

需要注意:

- 如果 runtime tool set 里有 sandbox 工具，prompt 可以保持原样。
- 如果未来想进一步优化，可以按工具集动态写“如果使用文件/命令工具，系统会启动隔离运行环境”，但不作为本次目标。

### 6. result/trace 语义

最终 result 新增或明确:

```python
result["sandbox_session_id"] = sandbox_manager.session_id
result["trace"]["sandbox_started"] = sandbox_manager.started
```

可选:

```python
result["trace"]["sandbox_start_reason"] = first_reason
result["trace"]["sandbox_start_ms"] = start_ms
```

事件:

- sandbox 启动时 emit:
  - `event_type="sandbox_session_started"`
  - `status="running"` 或 `"done"`
  - `display_title="已启动隔离运行环境"`
  - `display_summary` 用普通用户语言，不出现 Docker/container。

不建议对未启动 sandbox 也发一个用户可见事件；这会制造噪音。未启动只进 trace。

## 四、推荐实施方式: 一次原子 cut + 分步测试门

lazy sandbox 不能按“先移除外层 `with`，再补 runtime 分支”的方式分两次落地。

原因:

- 一旦移除 `with create_sandbox_session(...) as session:`，`run_tool_runtime_agent()` 内多处 `session` 局部变量引用会立即失效。
- yibao/prewarm/bootstrap/autofill/evidence-token/ECL/artifact 这些路径必须和 manager 一起迁移，否则中间态不可编译或不可运行。

因此开发应是一笔原子改动，但验证按测试门推进。

### Gate LS-0: 基线确认，只读

目的: 先证明当前性能问题和验证目标。

动作:

- 记录一个 host-only run 的当前耗时:
  - Default Agent 使用 `web_search` 但不读写文件。
  - task tools-only。
  - list_skills-only。
- 记录一个 sandbox run 的当前耗时:
  - `write_file` 生成一个小 HTML。
- 确认 `general_runs.sandbox_session_id` 当前每次都有值。

输出:

- `tasks/tool-runtime-lazy-sandbox-baseline-2026-06-26.md` 或直接在实现结果文档记录。

### Gate LS-1: 原子 cut 编译通过

同一次代码改动内完成:

- 新增 lazy manager。
- 改 `SandboxDispatchContext` 支持 `require_session(...)`。
- 改 `_dispatch_sandbox_tool()` 通过 `require_session()` 获取 session。
- 移除 `run_tool_runtime_agent()` 外层 eager `with create_sandbox_session(...)`。
- yibao active 检测改 host-side bundle path。
- document prewarm 命中时 ensure。
- yibao notice/finalizer 命中时 ensure。
- constrained HTML 两处 auto-bootstrap 写入前 ensure。
- document report autofill 依赖 prewarm；prewarm 已 ensure。
- evidence token finalize 命中时 ensure。
- ECL finalize 命中时 ensure。
- `_finalize_required_coverage()` 无条件运行，不被 `sandbox_manager.started` 包住。
- artifact collection/rescue 仅在 `sandbox_manager.started` 时执行。
- 正常返回和取消返回都写 `sandbox_manager.session_id`。
- `finally` 幂等调用 `sandbox_manager.close()`。

保持不变:

- `_sandbox_tool_specs()`
- registry fail-closed
- task/orchestration/network tools
- URL safety
- network_enabled 语义

验收:

- `py_compile` 通过。
- `rg "session\\." backend/app/services/deep_agent_tool_runtime_service.py` 后，每个直接使用 session 的点都能证明已经 ensure，或是 host-side 不需要 session。
- no-sandbox 路径不会创建 sandbox。
- sandbox 路径仍能创建并清理 sandbox。

### Gate LS-2: host-only 工具不启动 sandbox

验收:

- host-only `web_search` run 不调用 `create_sandbox_session`。
- `web_fetch` blocked URL run 不调用 `create_sandbox_session`。
- task tools only run 不调用 `create_sandbox_session`。
- `list_skills` only run 不调用 `create_sandbox_session`。
- `read_case_context` only run 不调用 `create_sandbox_session`。
- `search_skill_kb` only run 不调用 `create_sandbox_session`。

### Gate LS-3: sandbox/finalizer 路径不回归

验收:

- sandbox tool run 仍调用一次 `create_sandbox_session`，且工具行为不变。
- document runtime 技能仍能预热并生成报告。
- yibao 技能不被破坏。
- ECL 技能仍能对 `/output/result.json` gate/finalize。
- evidence token finalize 不回归。
- required coverage 即使没有 sandbox 也仍然结算。
- 无 sandbox 的 host-only run 不再为了 artifact collection 启动容器。

### Gate LS-4: 状态写回、事件和 UI 不回归

改动:

- `sandbox_session_id` 可以为 `None`。
- `trace.sandbox_started` 明确记录。
- 当前前端没有读取 `sandbox_session_id`；不需要新增 UI。
- `AgentActivityCard` / run progress 不需要新增复杂 UI；最多显示“已启动隔离运行环境”事件。

验收:

- no-sandbox run 在 `general_runs.sandbox_session_id` 为 null。
- 有 sandbox run 仍写入 session id。
- run progress 不出现技术词或空 id。

### Gate LS-5: smoke / pilot

必跑 case:

1. `web_search` only
   - 期望: success；不启动 sandbox；`sandbox_session_id IS NULL`。
2. `web_fetch` blocked URL
   - 期望: URL safety 文案仍清楚；不启动 sandbox。
3. task tools only
   - 期望: task events 正常；不启动 sandbox。
4. list_skills only
   - 期望: 能列技能；不启动 sandbox。
5. run_skill child
   - 父 Default Agent 不因 `run_skill` 自身启动 sandbox。
   - child run 是否启动 sandbox 取决于 child 自己是否用 sandbox 工具。
6. write_file 生成 HTML
   - 期望: 第一次 `write_file` 时启动 sandbox；artifact 正常。
7. execute_command
   - 期望: 启动 sandbox；stdout/offload 行为不变。
8. document runtime prewarm 技能
   - 期望: 仍 eager/按需启动 sandbox，报告契约不破。
9. ECL 技能
   - 期望: gate/finalize 不破。
10. required coverage 技能
   - 期望: 即使只调用 host 工具，也有 required coverage trace。
11. cancel
   - 取消发生在 sandbox 启动前: 不启动 sandbox。
   - 取消发生在 sandbox 启动后: 容器被清理，run 落 `cancelled`。

## 五、代码改动范围

建议涉及文件:

- `backend/app/services/deep_agent_tool_runtime_service.py`
  - 主要改动点。
  - 引入 manager、重构 `run_tool_runtime_agent()` 的 session 生命周期。
  - `_dispatch_sandbox_tool()` 改用 `require_session()`。
- `backend/app/services/tool_runtime/sandbox_dispatch_context.py`
  - `session` 可传 `None`。
  - 新增 `require_session()` 或 `ensure_sandbox_session` 字段。
- `backend/tests/unit/test_deep_agent_runtime.py`
  - lazy/no-lazy 行为测试。
- `backend/tests/unit/test_tool_runtime_network_tools.py`
  - 确认 web_search/web_fetch 不启动 sandbox。
- `backend/tests/unit/test_tool_runtime_orchestration_tools.py`
  - 确认 list_skills/run_skill 不启动父 sandbox。
- 可选新增:
  - `backend/tests/unit/test_tool_runtime_lazy_sandbox.py`

不建议改:

- `backend/app/services/tool_runtime/registry.py`
  - 权限模型不变。
- `backend/app/services/tool_runtime/network_safety.py`
  - URL safety 不变。
- `backend/app/services/tool_runtime/network_tools.py`
  - web_search/web_fetch 执行逻辑不变。
- 医疗/证据/yibao/PPI/Chart-QC 业务服务。
- DB schema。

## 六、测试清单

### 单元测试

1. host-only network tool does not create sandbox
   - mock `create_sandbox_session`
   - LLM 第一次调用 `web_search`
   - 断言 create 未调用
   - result `trace.sandbox_started is False`

2. task tool does not create sandbox
   - LLM 调 `task_create/task_update`
   - 断言 create 未调用
   - task trace 存在

3. orchestration tools do not create parent sandbox
   - LLM 调 `list_skills`
   - 断言 parent create 未调用

4. sandbox tool creates exactly one sandbox
   - LLM 调 `write_file` 两次
   - 断言 create 调用一次
   - artifacts 正常

5. artifact collection skipped when sandbox never starts
   - no-sandbox run success
   - 不调用 `collect_output_artifacts`

6. ECL active starts sandbox before finalize
   - evidence_convergence 非空
   - finalize 仍执行

7. cancel before sandbox start
   - cancel check 命中
   - result cancelled
   - create 未调用

8. cancel after sandbox start
   - create 已调用
   - close 调用
   - run terminal 正确

9. required coverage host-only still finalizes
   - 构造带 required checks 的版本。
   - run 只调用 host-side 工具。
   - 断言不启动 sandbox。
   - 断言 `trace.tool_runtime_required_coverage` 仍存在。

10. yibao detection is host-side
   - 非 yibao 技能不因 active 检测启动 sandbox。
   - yibao 技能通过宿主 bundle path 判定 active。
   - notice/finalizer 路径仍只启动一次 sandbox。

11. read_case_context/search_skill_kb do not create sandbox
   - 两个 host-side 工具分别覆盖。

12. no sandbox backend + host-only run succeeds
   - 模拟 `create_sandbox_session` 如果被调用就 raise。
   - host-only run 应 success，证明没有 fail-fast。

### 回归测试

必须跑:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest \
  backend.tests.unit.test_deep_agent_runtime \
  backend.tests.unit.test_tool_runtime_network_tools \
  backend.tests.unit.test_tool_runtime_orchestration_tools \
  backend.tests.unit.test_chat_reference_retrieval \
  -v
```

`backend.tests.unit.test_deep_agent_runtime` 里有大量存量 mock `create_sandbox_session` 的用例。lazy 后 host-only 路径不再触发 `__enter__` 是预期变化，必须全跑并逐个调和，不允许只跑新增测试。

如果上述套件暴露 runtime finalizer 周边风险，再补全量:

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=backend python3 -m unittest discover -s backend/tests -p 'test_*.py' -v
```

### smoke

使用本地 Tavily key 和已发布 test skill:

- `web_search` only: no sandbox。
- `web_fetch` blocked: no sandbox + safety reason。
- `write_file`: sandbox starts + artifact downloadable。

## 七、风险

### P0 风险: session 生命周期处理不完整

如果有某个分支仍直接访问 `session`，host-only run 会崩，或 sandbox run 的 finalizer 会漏执行。

控制:

- `rg "session\\." backend/app/services/deep_agent_tool_runtime_service.py`
- 每个直接使用 session 的地方必须回答:
  - 是否一定已经 ensure?
  - 如果 sandbox never started，应该跳过、启动、还是失败?

### P1 风险: document/yibao/ECL 行为回归

这些分支不是普通工具 dispatch，容易遗漏。

控制:

- 对这些分支采用保守策略: 命中就 ensure。
- yibao active 检测必须使用宿主 bundle path，不能再通过 sandbox `read_file` 检测。
- `_finalize_required_coverage()` 必须保留在 `sandbox_manager.started` 门之外。
- 不追求它们的 lazy 收益。
- 先保证正确，再优化。

### P1 风险: artifact 消失

如果 run 写了 `/output`，但 final collection 判断错了，用户会看不到文件。

控制:

- 只有 sandbox started 才可能有 `/output`。
- sandbox started 后仍执行原 artifact collection/rescue。
- sandbox never started 时 artifacts 必须为空，这是正确语义。

### P1 风险: session_id 兼容

`sandbox_session_id` 从 always string 变成 nullable。

控制:

- DB 已 nullable。
- 当前前端没有读取 `sandbox_session_id`；仍需确认后端写回路径都使用 `result.get("sandbox_session_id")`。
- 正常返回和取消返回都使用同一个 `sandbox_manager.session_id` 语义。
- trace 明确 `sandbox_started`。

### P1 风险: 不可落地的拆分

lazy sandbox 必须作为一次原子 cut 开发，不能先移除外层 `with` 再分批补分支。

控制:

- 不提交不可编译中间态。
- 内部按 Gate LS-1/LS-2/LS-3 验证，但代码是一批完成。
- `py_compile` 和完整 `test_deep_agent_runtime` 是开发完成门。

### P2 风险: prompt 仍提 sandbox 环境

host-only run 的 prompt 仍会看到 `/work`、`/output` 等规则，模型可能调用 sandbox 工具，从而触发容器。

这是可接受的，因为:

- 需要文件/命令时启动容器是正确行为。
- 这不是安全问题。
- 如果后续需要进一步省资源，再做 prompt 级工具分组提示。

## 八、不做事项

本计划不做:

- 不改 URL safety。
- 不放松网络授权。
- 不把 web_fetch/web_search 放进 sandbox。
- 不改 `network_enabled` 默认值。
- 不改 admin-only 网络开关。
- 不改 registry realm / HOST_NETWORK / HOST_ORCHESTRATION。
- 不做 Team Agent。
- 不做 browser automation。
- 不做长期记忆。
- 不做跨 run task 表。
- 不改 medical strict、evidence convergence、launch contract、yibao/document、PPI/Chart-QC 的业务门禁。

## 九、是否可以一口气开发

可以，但必须按“保守 lazy”做，而不是大重构。

推荐一口气开发的边界:

1. Lazy manager。
2. sandbox 工具按需启动。
3. yibao 检测改宿主路径。
4. document/yibao/ECL/evidence token/finalizer 分支保守 ensure。
5. `_finalize_required_coverage()` 保持 host-side 无条件执行。
6. artifact collection 仅在 sandbox started 时执行。
7. 单元测试 + smoke。

不建议在同一批次做:

- sandbox-side web_fetch/web_search。
- prompt 动态裁剪工具。
- 移除 sandbox 工具 schema。
- runtime UI 大改。

## 十、验收结论

完成后，平台能力提升应是:

- 简单 Default Agent run 不再因为 hidden substrate 自动起容器。
- 科研调研类 Skill 如果只用 `web_search/web_fetch`，不再先起 sandbox。
- 需要写文件、执行脚本、产出 artifact 时仍自动启动 sandbox。
- 安全边界不变:
  - host path 仍不可访问。
  - sandbox 仍只挂 `/input /skill /work /output`。
  - web URL 仍走 URL safety。
  - 网络工具仍受 `network_enabled` + env 总开关 + registry 控制。

第一开发任务:

> 在 `run_tool_runtime_agent()` 中引入 `LazySandboxSessionManager`，同一次原子改动完成: yibao active host-side 检测、`SandboxDispatchContext.require_session()`、`_dispatch_sandbox_tool()` 按需启动、document/yibao/constrained HTML/evidence token/ECL 分支 ensure、`_finalize_required_coverage()` 无条件执行、artifact collection/rescue 仅在 sandbox started 时运行、正常/取消返回写 `manager.session_id`、finally 幂等 close，并配套 host-only/no-sandbox 与 sandbox-tool 单测。
