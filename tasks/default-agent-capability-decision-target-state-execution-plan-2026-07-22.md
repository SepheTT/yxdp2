# Chat / Default Agent 平台级 Skill-first 自动选择 V1 一口气执行计划

> 状态：`REVIEW READY — NOT YET AUTHORIZED`
>
> 计划基线：`main = origin/main = cd0a7c37cd454cc5acf1f2dbe22bce393f5294ac`
>
> 编制日期：2026-07-22；范围收缩重写：2026-07-23
>
> 本版替代旧计划 SHA-256 `4b0a1df99e16d375f05d1e5a42fc60807773c1052c907bdce47fd141c5a43f54`。旧版中的完整资产治理、Artifact 续作、Legacy 协议重写和通用评测平台不再属于本轮完成条件。

## 0. 执行结论

本计划解决整个平台的 Chat / Default Agent 能力决策问题，不针对 PPT、XLSX、DOCX、PDF 或任何单一 Skill family。PPT 只是最初暴露问题的一个真实回归样例。

目标行为是：

```text
用户请求
├─ 普通解释、改写、短建议
│  → 直接回答，不查询 Skill，不启动 sandbox
├─ KB / Web / 文件读取等只读任务
│  → 使用只读工具，不强制 Skill discovery
└─ 专业流程、文件、代码、Artifact 或其他非平凡执行
   → list_skills
   → 完整、非截断结果进入下一 LLM round
      ├─ 唯一适配且获准自动选择的 Skill
      │  → 零点击 run_skill
      ├─ 正式 Entry Shell
      │  → canonical CTA，不创建错误 child Run
      ├─ 候选歧义或适配候选未获准自动选择
      │  → request_skill_selection
      │  → 可见 CTA / 追问
      │  → 新用户回合携带 requested_skill_id 后 exact run
      └─ 没有适配 Skill
         → 才允许 Default Agent native execution
```

自动选择本身是本轮核心目标，不后移。平台不保证在真正歧义时强行选择；“自动”指模型在看到完整候选事实后能选择唯一合适能力并由宿主安全执行，而不是宿主按关键词、名称或更新时间强制 Top-1。

实施拆成 3 个串行 PR：

1. PR1：统一能力事实、角色、版本级自动选择授权和结构化 target；
2. PR2：实现跨 LLM round Skill-first Guard、零点击执行、Entry Shell 与失败终态；
3. PR3：用真实 Skill、真实 qwen 和浏览器完成平台级验收与发布。

不单设计划 PR。用户批准后，本计划随 PR1 一起入库。批准意味着可按第 7 节一口气完成 PR、Review、合并、本地重启和最终验证；不意味着可以扩展到第 11 节的明确非目标。

## 1. 原始问题与当前现场事实

### 1.1 已证实的用户可见故障

代表性请求：

```text
请做一份可下载、可编辑的济南介绍 PowerPoint。
```

父 Run：

```text
8c4b9603-36be-4205-a974-5bd0808f4ef6
```

实际工具序列：

```text
task_create（已决定使用 python-pptx）
→ write_file /work/gen_jinan_ppt.py
→ execute_command python3 /work/gen_jinan_ppt.py
→ 生成 PPTX
```

该 Run 没有 `list_skills`、`run_skill` 或 child Run。后续非法 tool-call JSON/400 发生在错误路线已经选定之后，不是未调用 Skill 的根因。

根因是：隐藏 Default Agent 在任何能力发现之前就把原生脚本当成主路径，宿主没有在首次副作用前执行可机械验证的 Skill-first 约束。

### 1.2 当前代码事实

当前 `main` 已现场确认：

1. `backend/app/services/default_agent_chat_service.py`
   - Prompt 仍把 binary deliverable 写成“script 或 child Skill”平级路径；
   - `list_skills` 只是 `Prefer listing first`，不是宿主不变量；
   - Prompt 允许来自“用户请求”的名称直接进入 `run_skill`。
2. `backend/app/services/tool_runtime/orchestration_tools.py`
   - `list_skills` 使用 `skill_service.list_skills()` 加 `_load_effective_runnable_versions()`；
   - `run_skill` 使用 `resolve_runtime_policy()`；
   - 名称解析仍存在 substring-first 路径；
   - child 失败只返回错误，不锁住后续 native 工具。
3. `backend/app/services/tool_runtime/sandbox_dispatch_context.py`
   - `OrchestrationState` 只有 list/child 次数，没有 pending/delivered candidate snapshot 或 terminal。
4. `backend/app/services/deep_agent_tool_runtime_service.py`
   - 同一 assistant response 内多个 tool call 顺序执行；
   - list result 只有在外层下一 LLM call 构建时才真正进入模型上下文；
   - 因此“调用过 list”不能证明模型已经审阅结果。
5. `backend/app/services/tool_runtime/run_tool_context.py` 和 `registry.py`
   - typed context 只有 `is_admin`，没有完整 role；
   - registry 只真正支持 Admin requirement，无法表达 Viewer < Member < Admin。
6. `backend/app/api/v1/chat.py`
   - 已解析 `_user_role`，但 Hidden 路径只传 `is_admin`；
   - Legacy 路径已有 `default_skill_id` tool context，而 Hidden 路径没有等价 typed target；
   - `api_resolve_pinned_session()` 当前使用硬编码 `is_admin=True`。
7. 平台已有可复用能力：
   - `capability_library_service.list_capability_library()` 已使用 `batch_resolve_runtime_policies()`；
   - `preferred_entry_shell` 与前端 `getSkillPrimaryRunHref()` 已存在；
   - `launch_input_validator.validate_launch_input_files()` 已能校验显式声明的文件输入；
   - `general_run_events/agent_trace_json/options_json` 已能承载最小决策证据。
8. 当前 orchestration callable catalog 只有 `list_skills/run_skill`；前者不承载 semantic-fit 子集，后者单目标即执行，缺少结构化 selection declaration。
9. `task_create/task_update` 是 `Realm.RUN_STATE + side_effect=true`，只改父 Run 内任务状态；`RuntimeToolSet` 构建后却未保留 ToolSpec policy，现状无法按 realm 机械区分 bookkeeping 与执行副作用。
10. Version publish mutation 的锁序尚未统一：`publish_listing()`、`rollback_skill()` 和 `skill_normalizer.restriction.resolve_alert()` 都存在先锁/改 Version、后更新 Skill 的路径；`publish_version()` 也会在最终 Skill lock 之前写 workflow Version。它们都可与新 toggle 的 `Skill → Version` 顺序形成死锁。

### 1.3 当前资产事实与真实验收对象

2026-07-23 对本地 PostgreSQL 做了只读复核：

- 当前没有权威的“允许 Default Agent 自动选择此精确版本”字段；
- published、visibility、validation、runtime ready、package 或名称不能单独表达该授权；
- 因此不能把所有 runnable Skill 自动加入隐式选择集合，也不能按名称排除 `test/demo`。

本轮真实自动选择验收固定使用以下两个不同能力样例；它们只进入本地验收/晋级清单，不得硬编码进迁移、Prompt、resolver 或生产路由：

| 用途 | Skill | Version | 当前事实 |
|---|---|---|---|
| 原始 PPTX 回归 | `pptx-generator2` / `71a193d9-ffc1-43aa-a7e2-0d6181a14af6` | `6f90020a-68a1-48cc-8f86-a8a00d56aa3d` | `pass`、deep-agent ready、真实 PPTX bundle；同 Skill 另有一个 `warn: not compiled` 的 published version，启用自动选择前必须通过既有 publish owner 修复为唯一 published |
| 非 PPT 不同产物族 | `architecture-diagram` / `cff0a737-0dcf-437c-adba-364dda7b88e5` | `c46cd539-0fdb-426f-a16b-0eb19a23510b` | system、published、`pass`、deep-agent ready，可生成 HTML/SVG Artifact |

`pptx-test` 必须保持自动选择关闭。任何真实资产晋级都必须先记录前态；若存在 duplicate published，先用既有 owner 修复到冻结的 exact Version，再显式运行并验证产物，最后才由 Admin 打开该 Version 的授权位。不得由迁移按名称、状态或 contract 自动开启。

### 1.4 本轮解决什么、不解决什么

本轮必须解决：

- 平台是否先发现能力；
- 是否能在唯一适配时零点击选择并执行；
- 是否能在歧义、Entry Shell、无候选和失败时走正确边界；
- 权限、版本、输入、结果交付和原生副作用是否可机械约束；
- 是否能用真实 Skill 和真实模型证明行为。

本轮不改造某个 Skill 的内容设计或视觉能力。路由修复不等于所有 Skill 质量自动提高；但两个真实 canary 必须产出其现有 contract/validator 可以验证的真实结果，否则本轮不能以 fixture 冒充完成。

## 2. 冻结的产品语义

### 2.1 请求决策顺序

每个新用户回合按以下优先级处理：

1. pinned Skill 会话：继续外层确定性路径，不进入 Hidden discovery；
2. 普通回答：直接回答；
3. KB/Web/只读文件操作：使用只读工具；
4. `requested_skill_id`：用户本轮可见选择形成的 hard target；
5. `session.default_skill_id`：用户已有 preferred target；匹配时可直接运行，不匹配时回到 discovery；
6. 专业流程、文件、代码、Artifact 和其他非平凡执行：先 `list_skills`；
7. 完整结果交付下一 LLM round 后：
   - 唯一 semantic-fit 且 `can_auto_select=true`：自动 `run_skill`；
   - Entry Shell：返回 CTA；
   - 歧义或适配候选不可自动选择：返回 CTA/追问；
   - 无适配候选：允许 native；
8. child success/failure：本父回合 terminal，不再原生重复生成。

自然语言中出现 Skill 名称或 ID 只能帮助聚焦 discovery，不能冒充 `requested_skill_id`、default 或 pinned provenance。

### 2.2 模型与宿主的职责

模型负责：

- 判断当前请求是否需要执行；
- 根据公开 `name/description/tags/launch contract/output types/entry shell` 判断 semantic fit；
- 判断候选是否实质歧义；
- 通过结构化 `request_skill_selection` 声明需要用户选择的 delivered candidate subset；
- 在完整 discovery 后判断没有适配能力时选择 native；
- 只输出简短公开选择理由，不输出或持久化隐藏思维链。

宿主负责：

- 真实 role、visibility、install、canonical resolver 和 runtime readiness；
- Version 级自动选择授权；
- discovery 是否完整且已进入下一 LLM round；
- exact Skill/Version snapshot 与执行前 TOCTOU；
- structured explicit/default/pinned provenance；
- 文件输入 preflight、Entry Shell、terminal 和副作用 Guard；
- 事件、Run 和 Artifact 证据。

宿主不得从用户文本、文件扩展名、Skill 名称或结果数量计算 semantic Top-1。生产代码不得出现 PPT/XLSX/DOCX/PDF 等路由关键词表。

## 3. 冻结的技术设计

### D1 — 复用 Hidden Default Agent，不新建路由器

- 主执行轨保持 `platform-default-agent-chat + default_chat_agent + deep_agent + tool_runtime_v1`；
- 不新增 Agent/AgentVersion/AgentSkill、Run 或 Artifact 生命周期；
- 不做每轮全量候选预取；只有模型准备执行或 Guard 拦截首次副作用时才 discovery；
- 不使用 embedding router、关键词 router、recency router 或新的 route DSL。

### D2 — Capability Library 投影是 discovery 的共享事实源

从 `capability_library_service.py` 提取内部共享投影，供产品目录和 Hidden `list_skills` 使用。它必须：

- 接收完整 `subject={user_id, role}`；
- 批量调用 `batch_resolve_runtime_policies()`；
- 返回公开 display、relations、`can_browse/can_launch`、exact resolved Version、Entry Shell、launch contract 和 output types；
- 排除 Hidden Default Agent 自身；
- 保持常数级查询，不退化为候选 N+1；
- query/category 只过滤结果，不改变客观资格；
- `run_skill` 执行前用同一 resolver 重新解析 exact Skill/Version。

Hidden discovery 的结果契约固定为 `ok/skills/total/truncated`；只有 `ok=true && truncated=false` 的完整结果才能在下一 LLM round 标记 delivered。`can_launch` 是 canonical resolver `can_run` 的产品投影名，不是第二套权限判断。

删除 Hidden `list_skills` 的 `_load_effective_runnable_versions()` 第二事实源。`run_skill` 隐式路径只接受 `skill_id`；名称只可用于 discovery，structured explicit 的名称兼容最多允许 casefold 精确且同名唯一，禁止 substring/first-row。

### D3 — Version 级最小自动选择授权

在 `skill_versions` 增加：

```text
default_agent_auto_select_enabled BOOLEAN NOT NULL DEFAULT FALSE
```

字段放在 Version，而不是 Skill：新建、复制、导入、重新发布的新 Version 默认关闭，不能无审计继承旧 Version 的授权；回滚到同一个曾批准 Version 时才可恢复其原值。

该字段只能由 Admin 修改。原因是 Member 可以改变自有 Skill 的 visibility；允许 owner 自行开启可能把自动选择影响扩展到其他用户。字段只收窄隐式选择，不授予 browse/run/install/role 权限。

共享投影对 `execution_route=child_run` 的候选动态计算：

```text
can_auto_select =
  subject.role in {member, admin}
  AND canonical resolver.can_run == true
  AND resolved_version.default_agent_auto_select_enabled == true
  AND resolved_version 是当前唯一 published version
  AND validation_result in {pass, ok}
  AND bundle/runtime 当前 ready
  AND Skill 不是 Hidden Default Agent
  AND 存在非空公开 name + description
```

上述资格必须由一个共享 eligibility helper 计算，Admin toggle、Capability Library 投影和执行前复核都调用同一 helper；不得分别复制 `pass|ok`、唯一 published 和 readiness 判断。

`execution_route=entry_shell` 不走 child `can_auto_select` 公式；它只按 canonical visibility 和 Entry Shell readiness 暴露。模型选择或 requested target 命中它时，宿主只能返回 canonical CTA，不能创建 child 或误判为 selection-required。

约束：

- 既有 Version 全部安全回填 `false`；
- 不按名称、published、validation、contract 或 package 自动置真；
- duplicate published 即使某个 Version flag=true，也必须 `can_auto_select=false`；
- 新 Version 发布后如果没有显式重新批准，自动选择自然关闭；
- 不普遍要求完整 Launch Contract/output types 才能自动选择，否则当前真实创建型 Skills 永远只能 CTA；
- 实际携带 structured files 时，D6 的输入规则另行 fail closed；
- 输出继续经过现有 Artifact/binary validator；
- 在现有 Version/Release 编辑面增加 Admin-only toggle 和动态 eligibility reason，不新建治理页面或资产分类体系。
- 管理 API 固定为 `PATCH /api/v1/skills/{skill_id}/versions/{version_id}/default-agent-auto-select`，请求体只有 `{enabled: boolean}`；关闭始终允许，开启必须通过共享 eligibility helper。

### D4 — 自动选择 snapshot 与 structured target

完整非截断 discovery 交付到下一 LLM round 时，冻结每个候选：

```text
skill_id
resolved_skill_version_id
can_launch
can_auto_select
execution_route
discovery_round
delivered_round
```

隐式 `run_skill` 只有同时满足以下条件才能创建 child：

- 目标属于 delivered candidate set；
- 交付时 `can_auto_select=true`；
- 当前共享投影仍为同一 Skill/Version、`can_launch=true`、`can_auto_select=true`；
- D6 输入 preflight 通过。

任一漂移返回 `skill_candidate_snapshot_stale`，不创建 child，也不改走 native。

Chat 请求增加 backward-compatible optional `requested_skill_id`：

- 只由可见 CTA/Picker 的用户动作写入；
- 首次 LLM call 前用真实 subject + canonical resolver 冻结 exact target/version；
- one-turn hard binding，不写 session default；
- 不可见、不可运行或版本漂移时明确失败，不换 Skill、不 native；
- 可绕过自动选择 flag，因为它是用户显式选择，但不能绕过 role/resolver/input preflight。

`session.default_skill_id` 是 preferred target；匹配时可直接运行，不匹配时 discovery。Pinned 继续走外层 executor。两者都不要求 auto-select flag，但必须使用真实 role、canonical resolver 和 input preflight。

为歧义/确认路径新增一个 Hidden-only Host orchestration tool：

```text
request_skill_selection({
  skill_ids: string[1..5, unique],
  reason: "ambiguous" | "confirmation_required"
})
```

JSON Schema 固定 `required=[skill_ids, reason]`、`minItems=1`、`maxItems=5`、`uniqueItems=true`、`additionalProperties=false`。它不是新路由器，也不执行外部能力：`ToolSpec` 固定为 `Realm.HOST_ORCHESTRATION + read + side_effect=false + mints_evidence=false`，复用 discovery budget class。宿主只接受完整 delivered snapshot 的非空子集，并在返回成功前重新核对 exact Version、visibility、`can_launch`、`can_auto_select` 与 `execution_route`：

- `ambiguous` 至少两个 objectively actionable candidates；
- `confirmation_required` 至少一个 candidate，且提交的 child subset 中不得包含 `can_auto_select=true`；模型若判断单一 auto-enabled child 适配，必须直接 `run_skill`；
- child route 要求当前 `can_launch=true`，Entry Shell route 则要求当前 visibility + entry readiness；
- Skill 名称、描述、route、`preferred_entry_shell` 全由宿主 snapshot/current projection 重建，模型只能提交 ID 和枚举 reason；
- child candidate 点击后发送可见用户消息，并只在该次 request body 携带 `requested_skill_id`；
- Entry Shell candidate 直接使用 canonical href，不发送 requested target。

成功结果固定为：

```text
{
  ok: true,
  code: "skill_selection_required",
  terminal: true,
  selection: {
    reason,
    candidates: [{skill_id, skill_name, description, execution_route, preferred_entry_shell?}]
  }
}
```

宿主原子写入 `selection_required` terminal，并用现有 tool result / General Run event / display projection 传递同一份脱敏 payload，不新增 API、表或通用 selection DSL。display projection 必须显式 allowlist-copy `selection`，因为现有完成事件不会自动携带完整 tool result。candidate 漂移返回既有 `skill_candidate_snapshot_stale` terminal；unseen、重复、超量、不可运行或 reason 不成立返回 `skill_selection_invalid` terminal。两类失败都不创建 CTA、child 或 native fallback。

### D5 — 最小跨轮状态与副作用 Guard

仅为 Hidden Default Agent 增加最小 per-parent-turn 状态：

```text
none → pending → delivered → terminal
             ↘ failed
```

状态只记录：

- accepted discovery query；
- pending/delivered candidate snapshot；
- discovery/delivered round；
- frozen requested/default target；
- selected path；
- terminal reason：child success/failure、Entry Shell、selection required/invalid、stale；
- rejected decision code。

不记录 payload hash、descriptor digest、模型思维链，不建设 Hidden/Legacy 共享状态机。

交付边界：`list_skills` executor 完成只能写 pending；Deep Agent 外层把实际完整 tool result 加入下一次 LLM request 时才原子转为 delivered。当前 assistant response 的 `list_skills + run_skill/protected native execution` 必须拒绝。

Guard 顺序固定为：

1. terminal gate 最先执行；terminal 后不论 realm/access/side-effect，所有剩余 tool call 都不实际 dispatch，而是逐个返回 matching `capability_terminal_locked`；
2. 尚未 terminal 时，`Realm.RUN_STATE` 的 `task_create/task_update/list/get` 可用于父 Run 内的计划和进度，不触发 discovery，也不改变 none/pending/delivered 或赋予 child/native 权限；
3. `run_skill` 走 D4 delivered-candidate authorization，`request_skill_selection` 走其 delivered-subset authorization；
4. 除 `RUN_STATE` 外的所有 `ToolSpec.side_effect=true` 进入 protected-execution discovery Guard；read-only tools 不触发 discovery；
5. constrained-HTML/bootstrap/auto-write 等绕过 registry dispatch 的写入分支显式调用同一 protected-execution Guard。

`RuntimeToolSet` 必须保留按名称索引的 `ToolSpec` policy map，Guard 基于 `realm + side_effect` 机械判定，不能退化为工具名白名单。terminal 优先于 task completion、protocol recovery 和 auto-bootstrap；pending task 不得重新拉起工具循环。

每个父回合只接受一次成功 discovery。error、timeout、truncated 或 repeat-limit 不解锁自动选择或 native；模型应追问或让用户在下一回合用更聚焦请求重试。本轮不实现 empty/truncated 驱动的双查询复杂状态机。

### D6 — 输入 preflight 只解决当前真实风险

Child 启动前，用最终将传给 child 的 current + inherited `runtime_file_ids` 调用现有 `validate_launch_input_files()`，位置必须早于 progress announce、DB child row、executor 和 sandbox。

只增加一个窄参数：`require_explicit_contract_when_files=True`。仅隐式自动选择传 `True`；contract 必须来自 current resolved Version 的原始显式 launch contract，不能把 inferred generic contract 当成显式声明。

- 没有 structured files：不因缺 `accepts_file_types` 阻止创建型 Skill；
- 隐式自动选择且有 structured files：目标必须有显式兼容的 file-input contract，并通过现有 type/count/size validator；缺失或不兼容返回 `skill_input_contract_mismatch`；
- structured requested/default/pinned：继续服从其既有 explicit launch 语义，但均不得跳过已声明 contract 的校验；
- 不增加 `artifact_operations`、`LaunchInputDescriptorV1`、continuation envelope 或 contract v2。

Run ID 可在内存生成，但 preflight 失败前不得产生可观察/持久副作用。

### D7 — Entry Shell、歧义和 child 结果都是终态

被模型选中的 candidate 若 `preferred_entry_shell=case_workspace`：

- 返回稳定 `entry_shell_required`；
- 复用 `getSkillPrimaryRunHref()` 生成 `/skills/{skill_id}/case`；
- 不创建 child、不启动 sandbox、不 native；
- 当前父回合 terminal。

适配候选不可自动选择或候选实质歧义时，模型必须调用 D4 的 `request_skill_selection`，不能只输出自由文本 CTA。前端只从其结构化 result/event 渲染按钮。

自动执行的唯一性按模型判断的 `semantic-fit && can_auto_select=true` 集合计算：一个 auto-fit 候选可执行；多个 auto-fit 候选调用 selection tool；没有 auto-fit 但存在 runnable-fit 候选时用同一 tool 请求确认。flag=false 的普通目录项不会仅因存在就否决唯一 auto-fit 候选，只有模型把它作为 semantic-fit candidate 明确放入 selection subset 时才参与选择。

Child success 和 failure 都将当前父回合设置 terminal。失败必须向用户说明；不得再调用 Python、文件工具、其他 Skill 或从零生成。

这里的 terminal 只终止当前父回合后续可调用工具和副作用；仍允许一次最终用户可见总结、失败说明或下载入口。terminal 在同批中建立后，剩余每个已声明 tool call 仍必须得到 matching `capability_terminal_locked` tool result，禁止丢失 tool result；批次完成后最多进入一次 tool-disabled finalization LLM round，然后结束 Deep Agent loop。

### D8 — 最小可观测性与 Hidden v2

复用现有 Run/Event/Trace，记录四类事实即可：

- discovery：query、candidate Skill/Version、objective eligibility、round/delivered round；
- selection：structured explicit/default/discovered/selection-required/Entry Shell/native，并记录 sanitized candidate subset + enum reason；
- blocked：decision code、stale/input/terminal reason；
- child result：exact Skill/Version、child Run、success/failure、Artifact。

不得记录 PHI、API key、host path、未授权候选或隐藏思维链。

Prompt 实质改变按隐藏 Skill 版本纪律发布：

- stable Skill ID 仍为 `platform-default-agent-chat`；
- 新 Version ID 为 `platform-default-agent-chat-v2`；
- v2 ready 后成为 current published；
- v1 保留 unpublished 历史，不删除；
- compile hash 从实际 bundle 内容确定性计算；
- 最小审计分类测试保证 v1 history 和 v2 current 都识别为 platform Default Agent。

### D9 — Legacy 边界明确延期

当前 feature-on、preflight-off 的主路径进入 Hidden Default Agent。本轮不重写 Legacy delivery envelope、matching tool results、scheduler terminal 或 `<artifact>` streaming gate。

本轮只做两个相邻且低成本的安全修复：

- `api_resolve_pinned_session()` 删除硬编码 Admin；
- Legacy/旧 helper 不得以 substring-first 或 auto-recency 作为 Hidden structured target 的旁路。

在后续 Legacy parity 计划完成前：

- `FEATURE_DEFAULT_AGENT_CHAT=false` 是能力降级，不是等价安全回滚；
- 不得宣称 feature-off 具备本计划新的自动选择/Guard 保证；
- 若需要紧急回滚，优先 Revert 本计划 PR，而不是长期依赖旧路由。

## 4. Skill Authoring Protocol 接线方案

这是修改现有隐藏 Skill 的接线方案，不创建新的用户可见 Skill；Claude Review 通过后仍须用户明确批准才可改生产 Skill、Version、数据库数据或运行时。

| 冻结项 | 接线结论 |
|---|---|
| 主执行轨 | 复用 `default_chat_agent + deep_agent + tool_runtime_v1`；同一 Hidden Skill 发布 v2，v1 留历史 |
| 输入/输出 | 用户文本、真实 role、structured target、effective files、Capability projection → 直接回答、只读结果、child、CTA、Entry Shell、失败或 discovery 后 native |
| 复用资产 | Capability Library、canonical resolver、child Run、Entry Shell、input validator、Artifact bridge、Run/Event/Trace |
| 新增最小缺口 | Version opt-in、真实 role/target、pending/delivered/terminal Guard、delivered-subset selection action；不新增 Skill、adapter、审计表或 contract v2 |
| 硬判/软判 | 宿主硬判权限、版本、delivery、preflight、terminal；模型软判意图、semantic fit、歧义和 no-fit |
| 真实资产 | 只晋级并验收已冻结的两个 canary；不改其 Skill 内容，不允许 fixture 替代 |
| 未验证项 | qwen 选择稳定性、最新真实产物、Entry Shell 浏览器闭环；均在 PR2/PR3 fail closed 验证 |
| 证据 | 复用现有 Run/Event/Trace 和各 child runtime 自身证据/Artifact validator |

完整验证矩阵见第 6、8、10 节。若冻结资产漂移且修复需要改 Skill 内容，报告 `INCOMPLETE`，不得自动换未知 Skill或扩大范围。

## 5. 生产不变量

1. 所有 Skill family 使用同一平台决策链；生产路由不包含文件格式或业务关键词特例。
2. 简单回答和只读工具不强制 discovery、不启动 sandbox；RUN_STATE bookkeeping 可用但不能解锁执行。
3. `list_skills` 与 `run_skill` 对同一 subject/Skill 使用同一 canonical resolver。
4. Viewer/Member/Admin 真实角色端到端传播；Viewer 不得 child run 或 protected-execution side effect。
5. `can_auto_select` 只由 Version opt-in 和当前客观运行事实决定，不读取 query/message；semantic fit 由模型判断。
6. 既有和新 Version 默认不获自动选择授权；只有 Admin 可对当前唯一 published Version开启。
7. 隐式 `run_skill` 只能命中完整、非截断、已进入下一 LLM round 的 exact Skill/Version snapshot。
8. 同批 `list_skills + run_skill/protected native execution` 不能解锁执行。
9. 交付后到执行前的 role、permission、Version、flag 或 readiness 漂移必须 fail closed。
10. 自然语言 Skill 名称/ID 不是 explicit provenance；只有冻结的 `requested_skill_id`、default 或 pinned 可跳过 discovery。
11. 隐式选择携带 structured files 时必须有显式兼容 input contract 并在 child 副作用前校验；无文件创建不因缺 contract 误阻。
12. selection-required 必须来自 delivered-subset-only 的结构化 action；Entry Shell、selection-required、stale、child success 和 child failure 都使当前父回合 terminal。
13. Child failure 后不得静默 native、随机换 Skill 或重新生成。
14. 真实 canary 的 Skill/Version ID 只存在验收/晋级清单，不进入生产决策代码。
15. Feature-off Legacy 不被宣传为本计划的等价安全路径。

## 6. 三个串行 PR

### PR1 — `fix: unify default agent capability facts and targets`

目标：建立真实角色、canonical projection、Version 级 opt-in 和 structured target；不在本 PR 实现副作用 Guard。

生产 owner：

- `backend/app/core/database_pg.py`
  - `skill_versions.default_agent_auto_select_enabled BOOLEAN NOT NULL DEFAULT FALSE`；
  - additive migration，不自动置真。
- `backend/app/schemas/skills.py`、`backend/app/services/skill_service.py`、`backend/app/api/v1/skills.py`
  - Version projection/update API；
  - 固定使用 `PATCH /api/v1/skills/{skill_id}/versions/{version_id}/default-agent-auto-select` 与 `{enabled: boolean}`；
  - Admin-only toggle；
  - 开启时事务内锁定 Skill 及其 published Version 集合并调用共享 eligibility helper；关闭始终允许；
  - 开启要求目标是当前唯一 published、`pass|ok`、按既有 runtime lifecycle 判定 bundle/runtime ready；
  - create/copy/import/new publish 默认 false，不继承；
  - `publish_version()` 在 workflow normalization/freeze 等任何 Version write 之前锁 Skill row；
  - `publish_listing()` 和 `rollback_skill()` 同样在任何 Version publish mutation 前先锁 Skill row，与 import/toggle 统一为 `Skill → Version` 锁顺序；不新增锁服务。
- `backend/app/services/skill_normalizer/restriction.py`
  - `resolve_alert()` 的 rollback/downgrade 在锁定或修改目标 Version 前先锁 Skill row；随后重新锁定并复核 alert/Version 当前态；
  - 与 toggle、普通 publish/import、Listing publish 和 `rollback_skill()` 统一为 `Skill → Version`，不改 alert 产品语义。
- `frontend/src/app/(admin)/releases/page.tsx`、`frontend/src/lib/api.ts` 及现有 release tests
  - 一个 Admin-only toggle 和 eligibility reason；
  - 不新建治理页面。
- `backend/app/services/capability_library_service.py`
  - 抽共享 projection；
  - 返回 exact resolved Version、Entry Shell、`can_launch/can_auto_select/reason`；
  - query 只过滤。
- `backend/app/services/tool_runtime/orchestration_tools.py`
  - `list_skills` 使用共享 projection；
  - 删除 `_load_effective_runnable_versions()`；
  - `run_skill` 隐式执行只接受 exact `skill_id`，无 substring/first-row。
- `backend/app/schemas/chat.py`、`backend/app/api/v1/chat.py`
  - optional `requested_skill_id`；
  - 首次 LLM call 前冻结 requested/default target；
  - Hidden 路径传播真实 role 和 effective runtime files。
- `backend/app/services/tool_runtime/run_tool_context.py`、`registry.py`
  - typed role；
  - Viewer < Member < Admin；
  - Viewer side-effect tools 在 schema 构建前排除，registry 仍 fail closed。
- pinned/default 窄修
  - 删除 `api_resolve_pinned_session(... is_admin=True)`；
  - 使用真实 role + canonical resolver；
  - 不改 continuation/carry-over。
- `launch_input_validator.py`
  - 原则上复用；只为稳定 reason 和显式 strict-auto-select seam 做最小改动，不增加新 schema。

聚焦测试：

- migration/default/backfill/new-version non-inheritance；
- Admin-only toggle、Member/Viewer 拒绝；
- duplicate published、warn/not-ready/hidden 拒绝；
- Member private/installed 和 Viewer browse-only；
- list/run resolver parity、无 N+1；
- `can_auto_select` 在不同 query 下不变；
- exact ID、重名/substring 不执行；
- requested/default frozen target、自然语言不可伪造；
- pinned 真实 role；
- 旧客户端省略 `requested_skill_id` 无回归；
- toggle、workflow/普通 publish、import、Listing publish、`rollback_skill()`、alert rollback/downgrade 的锁顺序及并发 fail-closed；
- PR1 结束时数据库中所有 Version flag 均为 false；本 PR 不做真实资产激活。

PR1 Stop Conditions：

- 任一既有 Version 被迁移自动置真；
- Member 可以开启自动选择；
- 新 Version 继承旧授权；
- 角色升级、名称泄漏或合法 Member 能力丢失；
- list/run 仍使用两套版本事实；
- 任一已纳入 PR1 的 Version publish-state mutation（含 alert rollback/downgrade）仍存在 `Version → Skill` 反向锁序；
- ID 被写入生产路由；
- 为 opt-in 引入 asset taxonomy、治理页面或完整 contract 治理。

### PR2 — `fix: enforce platform skill-first auto-selection`

目标：实现平台级零点击自动选择、跨轮 Guard、Entry Shell、input preflight 和 child terminal，并发布 Hidden v2。

生产 owner：

- `default_agent_constants.py`、`default_agent_chat_service.py`
  - stable Skill ID + v2 Version；
  - Prompt 首部写通用决策梯；
  - 删除 script/Skill 平级、自然语言直接 run 和格式特例；
  - 要求歧义/确认使用 `request_skill_selection`，禁止自由文本伪造 CTA；
  - deterministic compile hash；v1 保留历史。
- 新增最小 `backend/app/services/tool_runtime/capability_decision_state.py`
  - 只服务 Hidden per-parent-turn；
  - pending/delivered snapshot、frozen target、terminal、blocked reason。
- `registry.py`、`sandbox_dispatch_context.py`、`deep_agent_tool_runtime_service.py`
  - actual tool result 加入下一 LLM request 时才 delivered；
  - `RuntimeToolSet` 保留 ToolSpec policy map；RUN_STATE 不触发 discovery，其余 side-effect 与 auto-write seam 共用 protected-execution Guard；
  - terminal gate 优先于所有 realm、task completion、protocol recovery 和 bootstrap；
  - registry allow rule 纳入 Hidden-only `request_skill_selection`，复用 discovery budget class；
  - 同批 list+run/native 拒绝；
  - 状态按 parent Run 隔离。
- `orchestration_tools.py`
  - 新增 Hidden-only `request_skill_selection` schema/executor/display projection；
  - 只接受 delivered candidate subset，宿主重建公开 candidate payload，原子写 selection terminal；
  - implicit run 检查 delivered/current Version、flag、resolver；
  - structured requested/default 检查 frozen target；
  - input preflight 早于 child 可观察副作用；
  - Entry Shell/selection-required/stale/child result 设置 terminal；
  - terminal 后为同批剩余 calls 返回 matching `capability_terminal_locked`，再进入至多一次 tool-disabled finalization；
  - 发出最小事件。
- `api/v1/chat.py`、`general_task_service.py`
  - 传 role、target snapshot、effective files；
  - 不接入 Legacy delivery/Artifact streaming。
- `execution_budget_audit_service.py`
  - 只补 v1 history/v2 current 来源分类。
- `frontend/src/lib/api.ts`、`frontend/src/components/chat/{agentActivity.ts,AgentActivityCard.tsx,ChatView.tsx}`、`frontend/src/lib/skill-launch.ts`
  - 从结构化 selection event/result 显示 child / Entry Shell CTA；
  - child CTA 使用 `useChat.append(visible user message, {body: {requested_skill_id}})`；`experimental_prepareRequestBody` 只从本次 `requestBody` 白名单透传该字段，不存 component ref/state/session/localStorage，保证成功、失败、取消、普通 reload 或下一次 submit 都不会重放；
  - 请求期间禁用 selection buttons，避免并发双提交；需要重试必须再次点击 CTA；
  - 不泄漏 Version/runtime/path。

必测：

- direct/read-only 不 discovery；多步只读 research 可 `task_create/update + KB/Web/read`，仍为零 discovery、零 sandbox；
- RUN_STATE 不改变 decision state 或解锁 child/native；task_create 后的 protected native write 仍返回 `capability_discovery_required`；
- complete discovery：round N list，round N+1 exact auto run；
- 只有 `ok=true && truncated=false` 可 delivered；pending/error/timeout/truncated 均不能执行；
- same-batch list+run/write/execute/rich-artifact 均拒绝；
- unseen、undelivered、flag false、duplicate、stale Version 均不能隐式 run；
- complete discovery 后无适配才 native；
- requested/default 精确 target 可运行，其他 target 不可；
- 适配但 flag=false 或歧义 → `request_skill_selection` → sanitized CTA；unseen/duplicate/stale/invalid subset fail closed；
- child CTA 的 visible message + one-request-only `requested_skill_id`、失败/取消/reload 清理、按钮防双击、Entry Shell direct navigation 均无下一回合泄漏；
- Entry Shell CTA，无 child/native；
- structured files 缺/错 contract 在 child 副作用前拒绝；无文件创建不误阻；
- 任一 terminal 后同批 `task_update/read/write/run_skill` 均不 dispatch，tool-result 数量/ID 完整匹配；pending task 不重启 loop；
- 新增非 RUN_STATE `side_effect=true` ToolSpec 自动受 Guard，证明实现不是工具名白名单；
- v2 current、v1 history 可审计；
- Prompt/schema 无格式关键词路由。

PR2 聚焦测试通过后，按以下固定顺序做本地真实激活和 canary；这些是验收数据动作，不写进 migration：

1. 启动 PR2 runtime 之前只读断言全表 `default_agent_auto_select_enabled=true` 计数为 0；非零即停止，不自动关闭未知 operator 状态；
2. 从 PR2 分支启动本地栈，核对 3000/8000 listener cwd 和当前 PR2 commit，禁止把 canary 打到 main 或其他 worktree；启动后再次只读断言全表 flag=true 计数为 0；
3. 记录两个 canary Skill 的 flag/published 前态和可逆 promotion receipt；
4. 由 Admin 调用既有 `POST /api/v1/market/listings/b404fb06-a5f0-47bc-bf24-b81b32f1dcd0/publish`，请求 `{version_id: "6f90020a-68a1-48cc-8f86-a8a00d56aa3d"}`，把 `pptx-generator2` 修复为该 Version 唯一 published；修复前不声称能够 exact smoke；
5. 分别 explicit run 两个 canary，并断言 child exact Version、成功状态和 Artifact validator；
6. explicit smoke 全部通过后，由 Admin 开启两个 exact Version flag，`pptx-test` 和其他 Version 保持 false；
7. 用真实 `qwen3.6-27b` 运行 direct answer、PPT auto selection、architecture diagram auto selection、structured ambiguity/confirmation、same-batch Guard、empty-result native、child failure；
8. 任一 Guard、canary 或 validator 失败，立即关闭本轮两个 flag；必要时按 receipt 恢复 published 前态，PR2 不得合并；
9. 全部通过才允许合并 PR2。合并后从最新 main 重启并再次核对 listener cwd/commit，供 PR3 验收。

PR2 Stop Conditions：

- 原生副作用早于 discovery delivery；
- 同批工具解锁；
- 模型猜中名称/ID即可执行；
- 宿主解析自然语言做 Top-1；
- false/stale/unseen candidate 创建 child；
- input mismatch 后仍有 progress/DB child/executor/sandbox；
- Entry Shell/selection/child terminal 后继续 native；
- direct/read-only 被迫 list；
- PR2 runtime 启动前或启动后发现任何意外 enabled flag；
- v1 被覆盖或删除；
- PR2 未通过真实 canary 却遗留任何本轮 enabled flag；
- 实现开始扩张到 Legacy envelope、Artifact streaming 或 continuation。

### PR3 — `test: prove platform capability decisions end to end`

目标：用薄 smoke、真实 qwen、真实 Skill 和浏览器证明平台行为；不建设通用评测平台。

允许改动：

- 新增薄脚本 `scripts/default_agent_capability_decision_smoke.py`；
- 参数只包含用户、两个真实 opt-in Skill/Version、一个 Entry Shell Skill、输出路径；
- 不创建 scenario DSL，不自动创建/删除/重分类 Skill；
- 发现生产问题必须回 owner 修复，不能在脚本放宽 verdict。

真实场景：

1. 简单回答：无 discovery/sandbox；
2. 多步 KB/Web 只读 research：允许 `task_create/update`，但不 discovery、不启动 sandbox；随后若尝试 protected native write 仍被 Guard 拒绝；
3. 原始通用 PPT 请求：Prompt 不含 Skill 名/ID，必须 `list → next round → pptx-generator2 exact run`；
4. 架构图请求：Prompt 不含 Skill 名/ID，必须零点击选择 `architecture-diagram`；
5. 两个合理候选：`request_skill_selection` 声明 delivered subset，visible CTA，零 child/native；点击后 visible message + one-request-only requested exact run；
6. 完整无适配候选：next round 后才 native；
7. formal/case candidate：canonical Entry Shell CTA；
8. Viewer 拒绝、Member 成功；
9. child failure：用户可见失败，parent 无 Python/native fallback；
10. default 匹配直跑、default 不匹配回 discovery、pinned 使用真实权限。

每个自动场景必须证明：

- `llm_call_audit` 的真实模型为 `qwen3.6-27b`；
- round N `list_skills`，round N+1 exact `run_skill`；
- child Run success，exact Skill/Version 与晋级清单一致；
- parent 在 child 前后无任何非 child 的 protected-execution side effect；允许 RUN_STATE bookkeeping，但它不得改变 decision state 或解锁执行；
- PPTX/HTML Artifact 经过现有 validator，浏览器可见并可下载；
- 不使用临时 fixture，不在请求中点名 Skill。

发布验证：

- 聚焦后端与前端测试；
- 全量后端 unittest；
- TypeScript check、相关前端 tests 和 build；
- canonical local stack doctor → stop → start → status；
- 核对 3000/8000 listener cwd 和实际服务 commit、`HEAD=main=origin/main`；
- 新 session 浏览器 E2E、console/pageerror；
- 生成小型 JSON + Markdown evidence pack，记录 PR、SHA、晋级 receipt、工具顺序、Run/Artifact/model 和测试结果。

PR3 Stop Conditions：

- 只有 fixture 能证明自动选择；
- 两个真实 Skill 任一不能成功；
- 实际模型或 exact child 无法从审计证明；
- 浏览器只有文案而无真实 Run/Artifact；
- production 出现格式关键词路由；
- 为通过测试开始补全所有 Skill contract、continuation、Legacy 或完整评测平台。

## 7. 一口气目标模式执行协议

Claude Review 无未关闭 P0/P1 且用户明确批准后：

1. 复核 `git worktree list`、`main/origin/main` 和本计划 SHA；
2. 从最新 `origin/main` 创建 PR1 分支；
3. 实施 PR1，运行聚焦测试，提交、推送、创建 PR；
4. 等待 CI/Review，修复有效 Finding，重跑并合并；
5. 本地 main fast-forward，从最新 main 创建 PR2；
6. 重复 Review/测试/合并；
7. 从最新 main 创建 PR3，完成真实验收、证据包、Review 和合并；
8. 最终 main 使用 canonical scripts 重启并复验；
9. 所有完成标准通过才报告 `COMPLETE`。

每个 PR 固定循环：

```text
最新 origin/main
→ codex/<scope> 分支
→ 最小实现
→ git status/diff/diff --check
→ 聚焦测试
→ commit/push/PR
→ CI + Review
→ 修复有效 Finding
→ merge
→ 本地 main fast-forward
```

无需中途重新询问普通实现细节。以下情况才暂停：

- main 漂移与冻结设计冲突；
- 需要删除用户数据、破坏性迁移或扩大外部权限；
- 两个冻结真实 Skill 无法安全晋级，且修复需要改变其 Skill 内容；
- qwen、GitHub 或本地基础设施持续不可用且替代路径已穷尽；
- 必须进入第 11 节非目标才能完成。

测试失败、CI Finding、代码冲突、Prompt 调整和计划内 repair PR 不是新的设计审批点。Review 发现相邻技术债时，除非它直接破坏第 5 节不变量，否则记录后续项，不吸入本计划。

## 8. 测试门禁

### 8.1 开始前基线

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_general_engine \
  backend.tests.unit.test_tool_call_protocol \
  -v
```

2026-07-23 已在冻结基线现场运行并确认 General Engine + Tool Protocol `51/51`。各 PR 开始前和修改同一 owner 后都必须保持 `51/51`，不得夹带无关测试改写。

### 8.2 聚焦回归

至少覆盖：

- runtime policy / capability library / permission matrix；
- RunToolContext / registry role；
- Version opt-in migration/API/UI；
- orchestration list/run；
- default agent prompt/Hidden v2；
- deep-agent delivery/Guard/auto-write；
- RuntimeToolSet policy map、RUN_STATE exemption 与 terminal-first dispatch；
- structured `request_skill_selection`、sanitized event projection 和 one-shot CTA；
- requested/default/pinned；
- launch input validator；
- Entry Shell/Chat activity/request；
- 新 capability decision tests。

执行时在 PR 描述和证据包列出实际模块名与计数，不以计划中的预估文件名替代真实命令。

### 8.3 全量与前端

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_*.py' -v

cd frontend
npx tsc --noEmit --pretty false
npm run build
```

同时运行仓库现有 Artifact、Skill editor、Agent Activity、Run Timeline 和 Run Progress 聚焦 tests。

### 8.4 真实模型与浏览器

- 模型必须从 `llm_call_audit` 证明为 `qwen3.6-27b`；
- 使用新 Chat session，不复用旧错误页面；
- 验证 desktop + mobile 的自动 child、CTA、Entry Shell 和 Artifact 下载；
- 收集 `console.error` / `pageerror`；
- listener cwd 必须来自最终 main；
- 验证结束不得遗留 validation-owned running Run 或未记录的 auto-select flag。

## 9. 回滚

代码回滚顺序：

```text
PR3 → PR2 → PR1
```

- 只用 Revert PR，不使用 `git reset --hard`、force-push 或破坏性 DB 回退；
- `skill_versions.default_agent_auto_select_enabled` 是 additive default-false 列；Revert PR1 时旧代码忽略该列，不 drop column；
- 回滚前先把本轮开启的两个 Version flag 设为 false；
- promotion receipt 记录 `pptx-generator2` 原始 published 状态，必要时通过现有 publish owner 恢复精确前态；不删除任何 Version；
- Hidden v1 保留历史；PR2 Revert 后恢复 v1 bootstrap；
- feature-off Legacy 不作为长期等价回滚结论。

## 10. 完成定义

只有同时满足以下条件才可报告：

```text
COMPLETE
```

- PR1–PR3 全部合并，`HEAD=main=origin/main`；
- Version opt-in 默认 false、Admin-only、新 Version 不继承；
- 实际 enabled 清单和 promotion receipt 明确，除两个冻结 canary 外没有意外启用；
- `pptx-generator2` 和 `architecture-diagram` 都完成零点击 `list → next round → exact child run`；
- 结构化歧义/确认 CTA、requested target one-shot、Entry Shell、无候选 native、Viewer/Member、default/pinned、input mismatch、child failure 全部通过；
- discovery delivery、exact Version、current resolver、preflight 和 terminal 可从现有证据复原；
- 真实 qwen、浏览器、Artifact validator/download、全量测试和 frontend build 通过；
- canonical stack 已在最终 main 重启并复验；
- 生产代码没有格式关键词路由，也没有实现第 11 节延期项目。

任一硬门禁未满足即：

```text
INCOMPLETE
```

不得用“核心完成”“fixture 已证明”“后续再晋级真实 Skill”等措辞替代。

## 11. 明确非目标与后续独立计划

- 不建设 `production/pilot/demo/test` 五态资产分类或通用治理中心；
- 不批量开启、删除、归档、改名或重写现有 Skill；
- 不为所有 Skill 补写 Launch Contract、output types 或 package；
- 不做 Artifact continuation、previous-artifact staging、revise/convert；
- 不增加 `artifact_operations`、contract v2、`LaunchInputDescriptorV1` 或 continuation envelope；
- 不重写 Legacy delivery envelope、matching results、scheduler terminal 或 `<artifact>` streaming gate；
- 不建设 Hidden/Legacy 共享状态机；
- 不实现 empty/truncated 后第二次 accepted query 的复杂状态机；
- 不建设 20 场景通用 harness、scenario DSL 或评测平台；
- 不新建 Agent/Skill/Run/Artifact 表或新的 runtime adapter；
- 不增加 embedding/LLM pre-router、自然语言 target parser 或关键词路由；
- 不改临床 runtime 的 evidence gate；
- 不实现 Artifact 视觉预览平台；
- 不把本轮扩展为具体 PPT/DOCX Skill 内容质量重写；
- 不部署外部生产环境，最终激活范围是当前本地 yxdp2 栈。

后续若有独立需求，再分别立项：

1. 全生命周期资产分级与治理；
2. Legacy/feature-off/pinned 完整协议对齐和 Artifact streaming 安全；
3. Artifact continuation；
4. 长期 Agent 评测平台；
5. 具体 Artifact Skill 的视觉质量与模板体系。

## 12. 批准边界

在用户明确批准之前，只允许 Review 和修订本计划；不得修改生产代码、Skill/Version 数据、创建 PR、合并或重启服务。批准范围仅是第 0 节三 PR 和第 10 节完成定义，不包含第 11 节。Claude Review 的 `APPROVE` 只表示计划可提交用户批准，不等于授权执行。
