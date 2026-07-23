# 导入 Skill 运行失败收口修复计划

> 状态：Implemented，计划范围验收通过
> 日期：2026-07-23
> 范围：平台宿主运行时、任务状态收口、输出净化、会话执行记录权限
> 明确不做：修改、迁移、重发或逐个适配 `pptx-generator2` 及未来从 GitHub 导入的 Skill
> 验收说明：相关 428 个聚焦测试通过；真实运行同时保留既有成功 artifact 证据，并用修正后的代码完成 child failed → parent failed 的浏览器验收。完整后端共运行 6344 个测试，失败/错误数量与修复前当前工作树报告一致，但仍受 `origin/main` 既有顺序污染影响，不宣称全仓测试全绿。

## 核心决策

本次应修平台，不修单个 Skill。

用户下一步会批量安装第三方 Skill，因此平台必须提供统一的失败语义和可诊断性：子 Skill 成功就交付真实结果；子 Skill 失败就如实失败；没有实际执行的动作不得被表述为已经执行；模型生成的内部工具协议文本不得泄漏到用户界面或被当作工具调用执行。

本计划不承诺让任意第三方 Skill 的代码都能正确运行。第三方依赖缺失、代码缺陷、平台能力不支持，仍应由导入兼容性扫描或运行结果如实阻断。修复目标是让这些失败可恢复、可解释、可追踪，并且不会被宿主伪装成成功。

不新增 runtime adapter，不新增数据库状态，不做数据库迁移。

## 需求理解

### 原始问题

在会话 `9ed7dcb8-99b2-4f2c-8dd4-0e9ff596b946` 中，默认 Agent 调用了已发布的 `pptx-generator2`。子运行真实失败，但父运行最终被持久化为成功，并向用户声称会“直接用 Python 在沙箱中生成 PPT”，随后输出了没有实际派发的全角 DSML 工具调用文本。页面的执行记录又因管理员跨用户访问逻辑不一致而显示“无权访问该会话”。

这不是前端页面崩溃，也不是本地基础设施不可用。问题由四层宿主行为叠加而成：

1. `code_block_v1` 子运行中的 Python 命令失败后，错误上下文不足，后续模型输出连续触顶并最终为空。
2. `run_skill` 已经返回终态失败，但默认 Agent 又启动了一轮无工具的模型“总结”，让模型有机会虚构备用执行路径。
3. 同步运行状态收口没有统一尊重 deep-agent 的失败状态，父任务仍可能被写为成功。
4. 输出净化未识别全角 DSML 控制标记；执行记录接口的管理员授权又与会话读取接口不一致。

### 任务类型

- 平台运行时缺陷修复
- 失败恢复与诊断增强
- 任务状态一致性修复
- 防御性输出净化
- 会话执行记录授权一致性修复

不属于 Skill 创作、Skill 内容改造、临床方法接线或 PPT 设计优化。

### 输入、输出与正确性标准

输入：

- 已安装并已发布的通用 Skill
- 默认 Agent 对 `run_skill` 的调用
- deep-agent 的代码执行结果
- 会话和执行记录查询请求

输出：

- 成功：仅在子 Skill 真正成功时返回真实文本或已登记 artifact。
- 失败：保留子运行失败事实、稳定错误分类和足够的诊断摘要，父运行不得标记成功。
- UI：不得出现 DSML 或其他内部工具协议文本，不得声称未实际发生的备用执行。
- 权限：管理员可读取其有权访问会话的执行记录；普通成员仍受所有权约束。

硬性正确性标准：

1. 终态子运行失败不能被父运行改写为成功。
2. 没有真实工具派发记录时，用户可见文本不得声称已执行备用工具。
3. 内部 DSML 工具调用块不得进入 API 最终输出或 DOM，也不得被解释执行。
4. 会话详情与会话执行记录使用同一套管理员访问语义。

非硬性目标：

- 不保证任意第三方 Skill 生成的业务代码都能执行成功。
- 不把这次单次运行直接归因于 Skill 设计或模型能力；现有历史 trace 已被截断，无法确认原始 Python 异常类型。

### 证据约束

本次不是临床判断任务，因此知识库、规则库和临床证据机制均为 N/A。

验收证据来自：

- 父子 `general_runs` 的终态与错误字段
- agent trace、工具派发记录和 sandbox 执行事件
- artifact 是否真实登记
- API 响应、浏览器 DOM 与控制台
- 权限接口的 HTTP 状态

## 当前现场证据

### 运行与进程

- `main`、`origin/main` 与当前 `HEAD` 均为 `51eb8d2914ad5a298e91d2210f234966d583b51e`。
- 3000/8000 监听进程均来自当前工作区。
- 本地完整栈健康；精确会话路由返回 200；浏览器控制台无页面错误。
- 因此不需要通过重启服务或修改前端渲染来掩盖问题。

### 父运行

- run id：`7a40236f-dccf-4bab-9cb0-b70ef24422e0`
- Skill：`platform-default-agent-chat-v2`
- runtime：`deep_agent`
- execution protocol：`tool_runtime_v1`
- 当前持久化状态：`success`
- 真实行为：调用 `list_skills` 后通过 `run_skill` 选择 PPT Skill；没有启动父级 sandbox，没有产生 artifact，也没有真实执行父级 `execute_command`。
- 用户可见输出包含“直接用 Python 在沙箱中生成 PPT”以及全角 DSML 工具调用文本，和真实 trace 不一致。

### 子运行

- run id：`8aa2ea3e-f50e-4a5f-ab58-ccc8731d5224`
- Skill：`pptx-generator2`
- version：`6f90020a-68a1-48cc-8f86-a8a00d56aa3d`
- runtime：`deep_agent`
- execution protocol：`code_block_v1`
- 终态：`failed`
- 错误：`LLM returned empty response`
- 第一段代码执行成功，第二段代码执行失败；持久化详情只保留了截断后的 traceback。
- 失败后模型连续触及约 2048 completion-token 上限，最终净化后输出为空。

### 当前 Skill 库存

`pptx-generator2` 是现有已发布的 `general_flexible` Skill：

- package format：`agent_skill_bundle`
- runtime mode：`deep_agent`
- published version protocol：`code_block_v1`
- compatibility：`compatible`
- required capability：`code_execution`
- launch contract：chat / general runner / no required upload / no KB / no rules

平台已经具备代码执行、sandbox、artifact 登记、子运行编排和导入兼容性扫描能力。无需新增 Skill、package、模板或运行时适配器。

存在一个未发布的 `tool_runtime_v1` 草稿版本，但本计划不切换、不发布、不把迁移协议当作修复手段。

## 平台路由

当前正确路由是：

```text
Default Agent
  tool_runtime_v1
    -> run_skill
      -> 已发布第三方 Skill
        -> 由该版本现有 execution_protocol 执行
           本次为 code_block_v1
```

平台导入兼容性扫描会根据 bundle 的 scripts、工具声明和工作流特征选择现有协议：

- 有明确脚本清单、工具调用声明或工作流特征时可进入 `tool_runtime_v1`。
- 其余需要代码执行的 bundle 可进入 `code_block_v1`。

因此修复分两层：

- `code_block_v1` 的错误恢复和 trace 增强，直接改善本次 PPT 子运行及同协议导入 Skill。
- `run_skill` 终态传播、父任务状态收口、DSML 防泄漏和权限修复位于宿主层，对不同导入协议都有效。

不把两层修复夸大成“任意 GitHub Skill 都兼容”。平台不具备的依赖和能力仍由兼容性扫描或真实运行失败暴露。

## 库存与复用决策

### 复用

- 复用现有 `deep_agent` runtime。
- 复用现有 sandbox 与 `code_execution` 能力。
- 复用现有 `run_skill` 子运行和 terminal decision。
- 复用现有 `general_runs`、trace、event、artifact 数据结构。
- 复用现有 `_require_session_access` 管理员访问规则。
- 复用现有输出净化入口。

### 不创建、不修改

- 不创建或修改 Skill。
- 不创建 package 或 artifact template。
- 不修改 `pptx-generator2` 的提示词、资源、脚本、版本或发布状态。
- 不改变导入兼容性扫描的协议选择规则。
- 不增加新的数据库表、状态枚举或治理层。

### N/A

- 知识文档：N/A
- 规则资产：N/A
- 临床证据机制：N/A
- Skill 发布门禁：N/A，本次不发布 Skill

## 根因与修复边界

### 已确认根因

1. 子运行执行失败后的模型恢复路径缺少稳定的限次重试与可用错误上下文；执行错误未被后续成功执行清除时，普通文本终止和循环耗尽还可能绕过失败语义。
2. 子 `run_skill` 已得出终态失败后，父运行仍依赖模型重述终态，破坏了“工具结果是事实源”的原则。
3. 同步父任务的状态映射对 workflow 与 deep-agent 不一致。
4. 输出净化器没有覆盖全角 DSML 控制块。
5. 执行记录接口绕过了已有的统一会话访问检查，且管理员跨用户查看 `scope=skill` 时使用了查看者而非会话所有者作为查询范围。

### 尚未确认且不应猜测

- 第二段 Python 的完整异常类型。旧 trace 只持久化了截断片段。
- 同一生成请求在换模型或改 Skill 提示词后是否必然成功。
- 某个 Skill 的生成代码质量是否是主要根因。

因此本计划先修复确定的宿主缺陷，不据一次失败改造 Skill，也不通过更换模型掩盖状态与协议错误。

## 接线设计

### 工作包 A：`code_block_v1` 有界恢复与诊断

目标文件：

- `backend/app/services/general_agent_runtime_service.py`
- 必要时复用 `backend/app/services/general_task_service.py` 的现有调用入口，不进行宽泛接口重构

设计：

1. 代码执行失败时，在现有 agent trace 中持久化有界的 `stderr_excerpt`、`stderr_truncated`、exit code 和恢复尝试序号。
   - 用户进度详情继续保持短摘要，避免把大段异常直接推到 UI。
   - 给下一轮模型的错误观察保留足够的异常尾部，默认上限沿用现有约 2000 字符。
   - 不落原始提示词、完整模型输出或无限长度 stderr。
2. 失败后的模型输出若存在未闭合显式代码块，只允许一次专用恢复轮：
   - 提示模型只修正并重新输出完整代码块。
   - 使用一次性、受配置上限约束的 completion 预算提升，避免原有 2048 token 再次截断；默认实现可将该轮预算提升至 4096，但不得突破 Skill 或平台已有硬上限。
3. 失败后的第一轮模型响应若为空，只允许一次专用恢复轮：
   - 明确提供最近一次执行失败摘要。
   - 要求返回完整可执行代码块或明确终止说明。
4. 专用恢复后仍为空或仍未闭合，立即以稳定错误分类结束，例如 `model_output_unusable_after_execution_error`。
5. 恢复次数写入现有 trace；不得形成无限循环或通用自动重试风暴。
6. 只要最近一次执行错误尚未被后续成功执行清除，普通文本终止、max-step 和 loop-exhaustion 都必须 fail closed：
   - 可保留模型的失败说明作为诊断上下文。
   - 必须抛出稳定类型化错误并持久化 `failed`，不得回退到此前的成功输出。

边界：

- 不尝试自动修正任意 Python 语义错误。
- 不把 stderr 回传给最终用户作为大段原始输出。
- 不为了区分“provider 原始空响应”和“净化后空响应”而先做宽泛的 LLM 返回类型迁移；只有实现时发现现有接口无法满足上述稳定分类，才做最小的内部字段补充，并补回归测试。

### 工作包 B：子运行终态与父任务状态确定性收口

目标文件：

- `backend/app/services/tool_runtime/orchestration_tools.py`
- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/general_task_service.py`

设计：

1. `run_skill` 的 terminal payload 保持唯一事实源，明确携带：
   - child run id
   - child status
   - terminal reason
   - 有界错误摘要
   - 已登记 artifact 信息（仅成功时）
2. 默认 Agent 收到 `child_skill_failed` 等终态失败后：
   - 不再启动无工具的 LLM“终态总结轮”。
   - 由宿主从真实 tool payload 生成确定性的简短失败结果。
   - 结果不得发明备用路径，不得声称继续执行。
3. `run_tool_runtime_agent` 对终态子失败统一返回失败状态和结构化错误，或走现有类型化异常边界；调用方不得把失败 payload 当作普通成功文本。
4. `run_skill_sync` 与异步 `_run_task` 使用同一状态映射：
   - deep-agent 返回 `failed` 时写入父任务 `failed`。
   - `cancelled` 保持取消语义。
   - 只有 runtime 真正成功才写入 `success`。
5. 正常成功路径使用宿主事实投影：
   - 子 Skill 成功后仍由现有 artifact bridge 登记并返回真实 artifact。
   - 只有 bridge 返回的 `artifact_metas` 才能证明文件“已生成并登记”；只有子运行原始 `artifacts` 时最多说明“已生成”。
   - bridge 返回空列表、内部持久化失败或抛出异常时，不得声称“已登记”，也不得再启动无工具终态模型轮或描述未来的 `create_rich_artifact` 调用。
   - 文本型成功保留子运行的真实文本结果。
6. `failed` / `cancelled` terminal payload、terminal snapshot 和 bridge 均不携带部分 artifact；artifact 信息只允许出现在真实 `success` 终态。
7. 父运行只在 `terminal_status=success` 时发送 `completed/done` 事件；failed/cancelled 由上层持久化匹配的终态事件，不得先发成功语义事件。

关键原则：

- 终态工具结果高于模型叙述。
- 子失败后 fail closed。
- 不允许“失败后静默改走平台原生代码执行”，因为这改变了用户选择的能力路径，也没有真实授权和执行证据。

### 工作包 C：内部工具协议文本防泄漏

目标文件：

- `backend/app/llm/output_sanitizer.py`
- 所有最终输出继续复用同一净化入口，不在前端重复修补

设计：

1. 在现有内部工具标记净化规则上增加全角 DSML block 的防御性移除。
2. 移除整个工具调用控制块及其参数正文，不能只删开始和结束标签而保留命令文本。
3. 覆盖不完整结束标记的保守处理，避免半截协议进入最终输出。
4. DSML 文本永远只作为不可信模型输出被删除：
   - 不解析。
   - 不转换成宿主工具调用。
   - 不执行其中的命令。
5. 该净化是最后一道防线，不能替代工作包 B 的确定性终态收口。

### 工作包 D：执行记录权限与会话权限对齐

目标文件：

- `backend/app/api/v1/chat.py`

设计：

1. `GET /api/v1/chat/sessions/{session_id}/runs` 改用完整 `CurrentUser`。
2. 统一调用现有 `_require_session_access`，与会话详情接口保持一致：
   - owner 可访问。
   - admin 可跨用户访问。
   - 非 owner 普通成员返回 403。
3. `scope=skill` 查询在管理员跨用户场景下使用会话真实 owner id，而不是当前查看者 id。
4. 保持响应 schema 不变，优先只改后端；除非联调证明现有前端对 200 响应仍处理错误，否则不修改前端。

## 数据与兼容性

- 无数据库迁移。
- 无新状态枚举；继续使用现有 `success`、`failed`、`cancelled`。
- 不回写或篡改历史消息和历史运行。
- 不触碰已安装 Skill 的 package、版本和发布状态。
- `code_block_v1` 的恢复增强只作用于该协议。
- 父子状态、terminal payload、输出净化和授权修复属于宿主公共层，可覆盖更多协议。
- 兼容性扫描判定为不支持的第三方 Skill 继续在导入或运行前阻断，不降低门禁。

## 实施顺序

1. 先根据本次真实父子 trace 建立回归测试夹具，锁定当前错误行为。
2. 实施工作包 A：有界 stderr trace、一次未闭合代码恢复、一次空响应恢复、稳定失败分类。
3. 实施工作包 B：终态 child payload 确定性投影与同步/异步状态一致性。
4. 实施工作包 C：全角 DSML block 防御性净化。
5. 实施工作包 D：执行记录授权统一。
6. 运行聚焦单元测试、完整相关回归和真实浏览器 smoke。
7. 若生产文件发生变更，实施完成后重新核对当前 `main`、运行进程工作目录、精确会话 API、DOM、console 和父子运行证据。

## 测试设计

### `backend/tests/unit/test_deep_agent_runtime.py`

- 命令失败后 trace 保存有界 stderr 摘要与截断标记。
- 失败后未闭合代码块只触发一次专用恢复。
- 失败后空响应只触发一次专用恢复。
- 第二次仍为空或未闭合时返回稳定失败，不再循环。
- 命令失败后模型返回普通失败说明时，运行仍为 `failed`。
- 命令失败后到达 max-step 或 loop-exhaustion 时，不得回退到此前成功输出。
- 正常多步代码执行不受影响。

### `backend/tests/unit/test_general_engine.py`

- deep-agent 同步结果为 `failed` 时，父任务最终状态为 `failed`。
- `success` 和 `cancelled` 语义保持不变。
- 未解决执行错误抛出的稳定异常会一直映射到 `run_skill_sync` 持久化 `failed`。
- 全角 DSML 完整块、无结束标记块及参数正文都不会进入净化结果。
- 普通中文文本和合法代码片段不被误删。

### `backend/tests/unit/test_tool_runtime_orchestration_tools.py`

- child failure payload 包含 child run id、失败状态、terminal reason 和有界错误。
- failed/cancelled child 即使已产生部分 artifact，也不返回、不桥接 artifact；测试必须 mock bridge 并断言零调用。
- terminal failure 不能回到普通 Agent 工具循环。
- child success 仍返回 artifact 和成功状态。
- bridge 返回空列表或抛异常时，成功投影只说明文件“已生成”，不说明“已登记”。

### `backend/tests/unit/test_default_agent_capability_decision_protocol.py`

- `run_skill` 终态失败后不再调用终态总结模型轮。
- 最终文本只来自确定性错误投影。
- 不产生虚构的备用执行声明或父级工具调用。
- `run_skill` 终态成功后也不再调用终态总结模型轮；`artifact_metas` 存在时投影为“已生成并登记”，只有原始 artifact 时投影为“已生成”。
- failed 终态不得在上层 failed 事件前发出 `completed/done`；success 仍保留一个 completed 事件。

### `backend/tests/unit/test_chat.py`

- session owner 获取 runs 返回 200。
- admin 获取其他用户 session runs 返回 200。
- 普通成员获取其他用户 session runs 返回 403。
- admin 使用 `scope=skill` 时以 session owner 作为查询范围。

### `backend/tests/unit/test_unified_chat_artifacts.py`

- 会话访问规则保持 owner/admin/member 一致。
- 成功 Skill 的真实 artifact 仍可被会话查询和下载。

## 验证命令

先运行聚焦测试：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_deep_agent_runtime \
  backend.tests.unit.test_general_engine \
  backend.tests.unit.test_tool_runtime_orchestration_tools \
  backend.tests.unit.test_default_agent_capability_decision_protocol \
  backend.tests.unit.test_chat \
  backend.tests.unit.test_unified_chat_artifacts \
  -v
```

聚焦测试通过后运行完整后端测试：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover \
  -s backend/tests -p 'test_*.py' -v
```

若未修改前端，不为形式完整而运行无关前端构建；真实浏览器 smoke 仍需验证 API 与 DOM。

## 真实运行验收

使用新的、可丢弃会话再次发出同类 PPT 请求，不修改或切换 `pptx-generator2`，也不更换模型作为前提。

允许的结果只有两类：

1. 子 Skill 真正成功：
   - child run 为 `success`
   - parent run 为 `success`
   - 存在真实、可下载的 `.pptx` artifact
   - 用户可见文本与 artifact 一致
2. 子 Skill仍失败：
   - child run 为 `failed`
   - parent run 也为 `failed`
   - 返回简短、真实的失败说明
   - trace 保留足以定位错误的 stderr 摘要和恢复次数
   - 不出现 DSML、虚构工具调用或“已直接生成”的声明

同时验证：

- 管理员在该会话执行记录接口得到 200，并能看到真实父子运行。
- 普通跨用户访问仍得到 403。
- API、DOM 和浏览器控制台无内部 DSML。
- 父级 trace 中若不存在工具派发，就不存在任何声称该工具已执行的最终文本。

## 验收标准

- [x] 子 Skill 终态失败时，父任务不再写为成功。
- [x] 失败恢复次数有硬上限，不出现循环或重试风暴。
- [x] 失败 trace 保留有界、可定位异常的 stderr 摘要。
- [x] 全角 DSML 工具调用块及正文不会进入 API 或 DOM。
- [x] DSML 文本不会被解析或执行。
- [x] 没有真实执行步骤时，不向用户声明已执行备用路径。
- [x] admin 跨用户读取 session runs 返回 200。
- [x] 普通成员跨用户读取 session runs 保持 403。
- [x] 正常成功的子 Skill、artifact bridge 和下载路径不回归。
- [x] 成功终态不再由模型描述未来工具调用，失败/cancelled 终态不携带部分 artifact。
- [x] “已登记”只来自 `artifact_metas`；空/异常 bridge 不虚构登记事实。
- [x] failed/cancelled 父运行不再发送成功语义的 `completed/done` 事件。
- [x] 无 Skill 内容、版本、发布状态或导入协议被修改。

## 缺口与风险

1. 历史失败的完整 Python traceback 已丢失；修复后的新运行已验证有界 stderr trace，但不能从新证据反推旧运行的完整异常类型。
2. 有界恢复只能处理输出截断、空响应和模型可自行修正的代码错误；缺失系统依赖或平台未授权能力仍会失败，这是正确行为。
3. 第三方 GitHub Skill 的结构和依赖差异很大。本次修复统一失败契约，不提供“全部可运行”的虚假保证。
4. 若 provider 在错误恢复轮仍持续返回不可用内容，运行必须稳定失败，不能继续扩大 token 或无限重试。

## 非目标

- 不改造 `pptx-generator2` 或任何其他 Skill。
- 不发布现有未发布草稿版本。
- 不切换 Skill execution protocol。
- 不更换模型或调整全局模型路由。
- 不新增 runtime adapter。
- 不新建通用治理、审计、评测或版本平台。
- 不解决 PPTX 在线预览。
- 不保证任意第三方 Skill 的业务代码、依赖和输出质量。
- 不重启服务作为根因修复。

## 回滚

本计划仅涉及代码与测试，无数据库迁移和 Skill 数据变更。若发生回归，可按工作包分别回滚对应宿主代码；历史运行和已安装 Skill 无需数据回滚。

## 实施结果

- 聚焦回归：428 tests，OK；`git diff --check` 通过。
- P1 关闭：命令失败后返回普通文本、max-step/loop-exhaustion、同步持久化三层断言均要求 `failed`，不再兼容映射为 `success`。
- P2 关闭：success/failed/cancelled 子终态均使用宿主事实投影；成功不再进入无工具终态模型轮，失败和取消不返回部分 artifact。
  - 只有 `artifact_metas` 支撑“已生成并登记”；原始 `artifacts`、空 bridge 和异常 bridge 只投影“已生成”。
  - failed/cancelled 测试显式断言 artifact bridge 零调用。
  - failed 父运行不再发 `completed/done`；success 路径仍精确保留一个 completed 事件。
- 成功 artifact 回归会话：`1905df68-2155-4006-9c63-36bb0d99ec67`。
  - Parent run：`022244a7-c3c5-4690-8349-363e1cad080d`，`success`。
  - Child run：`a6b7ac7d-fb25-4f07-b4f4-3bf4c6298bbe`，`success`，登记 1 个真实 PPTX artifact。
- 最终修正后浏览器验收会话：`8963a38e-5f07-4dec-9af4-eb46bd5a693e`，模型与 Skill 均未切换。
  - 第一次 Parent/Child：`c126f260-c69c-48f8-82f0-35aff6977c16` / `a417fdc8-96a3-4cbb-978f-07987145ae92`，均为 `failed`。
  - 重试 Parent/Child：`50b4f35c-f72d-4cfa-8b1b-7f1d31c057df` / `3182b584-efd9-41c0-9f46-81583ddab41c`，均为 `failed`；子 trace 保存 exit=1 的有界 Python stderr，后续成功执行会清除该错误上下文，最终 provider 空响应仍如实失败。
  - 两个父运行均未启动 sandbox，输出不含 `create_rich_artifact` 或 DSML，artifacts 为 `[]`；DOM 的 DSML 命中为 0，浏览器控制台无 warning/error。
- 权限验收：owner 200、admin 跨用户 200、普通成员跨用户 403。
- 完整后端测试：6344 tests，79 failures、189 errors、45 skipped；失败/错误数量与修复前当前工作树报告一致，新增 9 个测试均通过。干净 `origin/main` 基线已知存在既有失败/错误，因此不宣称全仓测试全绿；该基线治理不纳入本计划。
- 发布状态：未暂存、未提交、未推送、未合并。
