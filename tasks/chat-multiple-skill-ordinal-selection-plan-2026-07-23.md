# Chat 多 Skill 候选选择最短路径计划

> 状态：DRAFT，供 Review；本文不授权修改生产代码、提交、推送、合并、数据库变更或服务重启。
> 日期：2026-07-23
> 目标分支：`main`
> 冻结基线：`51eb8d2914ad5a298e91d2210f234966d583b51e`

计划编写时已核对：

- cwd：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2`
- `HEAD = main = origin/main = 51eb8d2914ad5a298e91d2210f234966d583b51e`
- `origin/main...main = 0 / 0`
- 初始工作区原有未跟踪文件只有 `.qdrant-initialized`；本文是本任务唯一新增文件
- 编写结束前并发出现无关未跟踪文件 `tasks/imported-skill-runtime-failure-convergence-plan-2026-07-23.md`；本任务未读取、未修改、未纳入范围
- Claude Review 期间并发出现后端及后端测试 tracked 修改；它们不属于本计划，本计划不读取其 diff、不修改、不纳入后续 PR
- General Engine + Tool Protocol：`51/51 OK`
- 现有 Chat selection test：`1/1 OK`
- 现有 Agent Activity test：`11/11 OK`

## 1. 目标与结论

解决一个明确问题：

> 当 Chat 已经找到多个真正适合当前请求的 Skill 时，主动让用户选择；用户既可以点击候选，也可以只回复“2 / 第 2 个 / 选第 2 个”，平台随后按该候选的精确 Skill ID 继续执行。

最短路径是一个前端单 PR：

- 复用现有 `request_skill_selection` 结构化候选；
- 复用现有 CTA 和单请求 `requested_skill_id`；
- 只增加候选稳定序号、严格序号解析和提交时的一次性映射；
- 不修改数据库、Skill、Version、自动选择 flag、后端决策协议或运行时。

本计划不是 PPT 专项。它对所有经现有 Default Agent capability-decision 链路产生的 Skill 候选生效。

## 2. 当前事实与缺口

### 2.1 已经存在，无需重做

当前生产链路已经实现：

1. 模型完成 `list_skills` 后，只能在下一 LLM round 使用候选；
2. 一个语义适配且允许自动选择的 Skill：直接 `run_skill`；
3. 多个真正适配的 Skill：模型调用 `request_skill_selection(reason="ambiguous")`；
4. 宿主只接受 delivered candidate subset，并生成脱敏结构化候选；
5. Chat 从结构化事件渲染 CTA；
6. 点击 child-run CTA 时，只在本次请求携带 `requested_skill_id`；
7. 后端用真实用户角色和 canonical resolver 冻结精确 Skill/Version，再执行；
8. Entry Shell 候选使用 canonical href 导航，不创建错误 child Run。

当前 owner：

- 决策规则：`backend/app/services/default_agent_chat_service.py:262-272`
- 结构化候选校验：`backend/app/services/tool_runtime/orchestration_tools.py:413-489`
- exact target 冻结：`backend/app/api/v1/chat.py:2816-2855`
- 当前请求 target 接线：`backend/app/api/v1/chat.py:2898-2920`
- Chat 请求白名单：`frontend/src/components/chat/ChatView.tsx:181-185, 418-421`
- CTA one-shot 提交：`frontend/src/components/chat/ChatView.tsx:450-461`
- 候选事件投影：`frontend/src/components/chat/agentActivity.ts:247-276`
- CTA 展示：`frontend/src/components/chat/ChatView.tsx:1372-1410`

### 2.2 唯一缺口

候选按钮当前没有稳定可见序号；普通输入框提交“第 2 个”时也不会携带 `requested_skill_id`。

因此，虽然用户可以点击 CTA，但文字回复“第 2 个”仍会作为普通自然语言进入下一轮模型，不能机械证明它绑定的是刚才结构化候选中的第二项。

这不是 capability discovery、Skill 排序或后端授权缺陷；它只是现有结构化选择 UI 缺少一个等价的键盘/文字入口。

## 3. 冻结产品规则

平台继续按以下规则决策，不因本计划改变：

| 当前请求的实质适配结果 | 行为 |
|---|---|
| 无需执行能力 | 直接回答 |
| 恰好一个适配且允许自动选择 | 自动执行，不询问 |
| 多个真正适配、选择会影响结果 | 结构化列出候选，请用户选择 |
| 目录中看似相近但只有一个真正适配 | 自动执行唯一适配项，不因“名称相近”过度询问 |
| 适配项需要用户确认 | 保留现有 confirmation CTA |
| 没有适配 Skill | 保留现有 discovery 后 native 路径 |

“多个”指模型基于完整候选事实判断出的 semantic-fit subset，不是 `list_skills.total > 1`。宿主不得按名称、关键词、更新时间或目录顺序自行判定哪些 Skill 相似。

## 4. 最小交互契约

### 4.1 唯一合法的序号来源

冻结一个位于 `ChatView` 邻近 owner 的无副作用纯函数：

```text
currentCapabilitySelection(
  messages,
  runProgressByToolCall
) -> AgentActivitySelection | null
```

机械边界固定为：

1. 先用 ES2020 兼容索引取得 `const lastMessage = messages[messages.length - 1]`；`lastMessage?.role !== "assistant"` 时立即返回 `null`；
2. 只读取最后一条 assistant message 自身的 `parts`；
3. 只处理其中带 `toolInvocation.toolCallId` 的 `tool-invocation` part；
4. 按 part 原始顺序，用该 `toolCallId` 精确读取 `runProgressByToolCall[toolCallId]`；
5. 每个关联 progress 复用现有 `buildAgentActivityView()` 安全投影；存在多个 selection 时返回 part 顺序中的最后一个；
6. 没有结构化 `selection` / `entry_shell` 时返回 `null`。

禁止：

- 复用仅“向前寻找最近 assistant”的 `lastAssistantIdx` 作为 owner；
- 扫描 `Object.values(runProgressByToolCall)`；
- 按 Run 时间、seq、Skill 名称或全局目录寻找旧候选；
- 新增 React/session 持久 selection state。

因此 selection assistant 后只要已经出现新的 user message，即使 progress map 仍保留旧 selection，也必须返回 `null`。页面 reload 后，只有 hydration 恢复的最后 assistant message 及其精确 toolCallId 关联 progress 可以恢复选择。

### 4.2 接受的最小语法

只接受“纯选择”回复：

```text
2
第2个
第 2 个
选2
选第2个
选择第 2 个
```

候选上限沿用现有协议的 5 项，因此只接受 `1..5`，并在解析后再次检查 `N <= 当前候选数`。

以下内容不自动映射：

```text
第2个做成10页
我觉得第2个可能更好
用PPT生成器
最后一个
第二个
6
```

附带新要求、中文数字、相对位置和 Skill 名称解析均不进入本 PR。用户可以先选择，再在后续回合补充要求；也可以直接点击 CTA。

### 4.3 执行动作

点击 CTA 与文字序号必须调用同一个 selection dispatcher，并复用现有同步锁：

```text
capabilitySelectionSubmittingRef
```

dispatcher 只有在 `statusRef.current === "ready"` 且 ref 为 `false` 时才可继续；必须在任何异步调用或导航前同步把 ref 设为 `true` 并更新现有 submitting UI。锁已占用时阻止本次 submit，不创建消息、POST、Run 或第二次导航。

解析命中后的动作固定为：

- `executionRoute="child_run"`：
  - 保留用户可见消息原文；
  - 清空输入框；
  - 使用现有 `append(visibleUserMessage, {body: {requested_skill_id}})`，不另走无返回值的 `handleSubmit`；
  - `append()` 的 Promise 在成功、error 或 stop/cancel 结束后的 `finally` 统一释放锁；
  - 继续由 `experimental_prepareRequestBody` 附加当前 uploads/references/pinned inputs，并只把本次 request body 的 candidate exact ID 透传为 `requested_skill_id`；
  - 不写 React 持久 state、session default、localStorage 或数据库；
  - 后端继续执行现有 role、visibility、Version、launch contract 和 runtime readiness 复核。
- `executionRoute="entry_shell"`：
  - 阻止普通 Chat submit；
  - 清空本次纯序号输入；
  - 使用现有 `getSkillPrimaryRunHref()` 和 Next router 导航；
  - 成功导航前不释放同步锁，由组件卸载结束其生命周期；若导航调用同步抛错，立即释放锁并显示错误；
  - 不伪装成 child target。

当前 Default Agent 输入已经包含近期 Chat 历史，因此“第 2 个”绑定 exact target 后，原始任务仍由既有 `_build_default_agent_input_text()` 带入运行上下文；本 PR 不得另建任务快照或复制用户原始输入。

### 4.4 一次性与失效

- 页面刷新后，如果结构化选择仍是最后一个 assistant turn，用户可以继续点击或回复序号；
- 一旦出现新的 user/assistant turn，旧选择不再是序号解析来源；
- 普通提交、失败、取消和下一次请求不得继承上一次 `requested_skill_id`；
- CTA、提交按钮、Shift+Enter 和 key repeat 必须共享同一个同步 selection lock，单次选择最多产生一个动作；
- 越界、无当前选择或不符合严格语法时，按普通 Chat 消息处理，不静默选择任何 Skill。

## 5. 为什么只改前端

当前前端已经拿到宿主生成并脱敏的候选顺序，也已经负责把 CTA 点击转换为本次请求的 `requested_skill_id`。序号回复只是同一个 UI 动作的键盘/文字入口。

后端已把 `requested_skill_id` 视为不可信输入，并在首次 LLM call 前重新解析权限和精确 Version。因此本次前端映射不会扩大授权边界。

如果改成后端读取历史 Run、重建 pending-selection 状态或解析自然语言，将额外引入：

- 新的跨轮状态 owner；
- 数据库/Event 查询与消费语义；
- stale/并发处理；
- API schema 或 migration；
- 与现有 CTA 两套事实源。

这些都不是解决当前 Chat 交互缺口所必需。

## 6. 单 PR 实施

建议 PR：

```text
fix: support ordinal replies for skill selection
```

### 6.1 生产文件

`frontend/src/components/chat/ChatView.tsx`

1. 增加第 4.1 节冻结的纯函数：
   - 输入只允许 `messages` 与 `runProgressByToolCall`；
   - 输出固定为当前 `AgentActivitySelection | null`；
   - 最后一条 message 非 assistant 立即返回 `null`；
   - 只通过最后一条 message 自身的 toolCallId 关联 progress，并按 part 顺序取最后一个结构化 selection；
   - 禁止复用 `lastAssistantIdx` 或扫描全局 progress map；
   - 用严格正则把纯序号回复解析为 1-based ordinal；
   - 将 ordinal 映射为 candidate，不返回模糊匹配结果。
2. `wrappedHandleSubmit` 在普通提交前调用该纯函数：
   - 命中时调用 CTA 共用的 dispatcher 和同步 one-shot lock；
   - child-run：`append(..., {body: {requested_skill_id}}).finally(releaseLock)`；
   - Entry Shell：`preventDefault()`、同步上锁、清空输入后只导航一次；
   - 未命中：保持现有提交路径不变。
3. `CapabilitySelectionActions`：
   - 按结构化 payload 原顺序显示 `1. 名称`、`2. 名称`；
   - 多候选提示改为“点击候选，或回复编号”；
   - CTA 点击与 ordinal 共用一个 dispatcher、一个 ref 和一个 submitting UI；
   - 保留现有 description tooltip、禁用态和同步防双击。
4. 不把 selection 或 target 复制进新的 component/session 持久状态。

`frontend/src/components/chat/agentActivity.ts`

- 原则上不改生产逻辑；现有投影已经保序并限制最多 5 项。
- 只有在提取“最后一个 assistant turn 的结构化 selection”确实需要复用现有安全投影时，才允许导出已有纯函数；不得新增第二套 payload parser。

### 6.2 测试文件

优先扩展：

- `frontend/src/components/chat/ChatView.capabilitySelection.test.ts`
- `frontend/src/components/chat/agentActivity.test.ts`

如纯函数需要独立文件，只允许新增一个紧邻 Chat 的小型 helper/test，不建立通用 router 或 selection framework。

### 6.3 不修改

- `backend/app/**`
- 数据库 schema/data
- Skill/Version/Listing/auto-select flag
- Default Agent prompt 和 Hidden Version
- `request_skill_selection` schema
- Capability Library 排序、检索或推荐

## 7. 必测矩阵

### 7.1 纯函数与前端

1. table-driven 正例逐项覆盖：`2`、`第2个`、`第 2 个`、`选2`、`选第2个`、`选择第 2 个`；
2. table-driven 负例逐项覆盖：`0`、`6`、越过当前候选数、`第二个`、`最后一个`、Skill 名称、`第2个做成10页`、`我觉得第2个可能更好`；
3. 用 `messages[messages.length - 1]` 取得的最后消息不是 assistant 时立即返回 `null`，包括 selection assistant 后存在 trailing user；禁止使用需要 ES2022 lib 的 `.at(-1)`，不得为此修改 `tsconfig`；
4. 最新 assistant 没有 selection 时，即使更早 assistant 和 progress map 中保留 selection，也返回 `null`；
5. 最后 assistant 有多个 tool parts 时，只按自身 part/toolCallId 顺序返回最后一个结构化 selection；
6. 禁止扫描无关 progress entry；旧 map 残留不能命中；
7. reload hydration 形态的最后 assistant + 精确关联 progress 可以恢复 selection；
8. child-run 返回精确 candidate Skill ID；
9. Entry Shell 返回 canonical href，不生成 `requested_skill_id`；
10. candidate 显示序号与 payload 顺序一致；
11. CTA 点击与 ordinal 连续同步调用两次，只产生一次 `append`；
12. submit button、Shift+Enter/key repeat 共享同一 lock；
13. Entry Shell 连续调用两次只导航一次，并产生零 Chat POST；
14. child Promise 成功、error、stop/cancel 后释放锁，随后允许用户主动重试一次；
15. 普通消息不携带 `requested_skill_id`；
16. uploads/references/pinned inputs 保持既有 request preparation；
17. 当前请求结束后 target 不泄漏到下一次提交。

### 7.2 现有回归

```bash
cd frontend
npx tsx src/components/chat/ChatView.capabilitySelection.test.ts
npx tsx src/components/chat/agentActivity.test.ts
npm run test:artifacts
npx tsc --noEmit --pretty false
npm run build
```

虽然本 PR 不改后端，仍复跑既有协议基线，证明没有把前端变化误归因于后端漂移：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_general_engine \
  backend.tests.unit.test_tool_call_protocol \
  -v
```

期望：既有 General Engine + Tool Protocol `51/51`。

### 7.3 真实浏览器验收

从最终分支启动 canonical local stack，核对 3000/8000 listener cwd 与 commit 后，用新的 Chat session 验证：

1. 输入一个确有多个适配 Skill 的通用请求；
2. 真实 `qwen3.6-27b` 产生 `request_skill_selection`，父 Run terminal，零 child/native；
3. 页面显示与 payload 同序的编号候选；
4. 回复“第 2 个”；
5. 快速重复触发提交，浏览器网络记录必须恰好只有 1 个 Chat POST；
6. 该唯一请求只携带第二项 exact `requested_skill_id`；
7. child-run 候选：后端审计显示恰好 1 个 parent、1 个 exact child、`source=requested`、精确 Skill/Version、零重复 discovery；
8. Entry Shell 另测：快速重复触发仍为 0 个 Chat POST、1 次 canonical navigation、零 child；
9. 再发一条普通消息，确认不继承 target；
10. 新 session 验证唯一适配 Skill 仍自动执行、不出现多余询问；
11. 检查 `console.error`、`pageerror`，确认无 validation-owned active Run 遗留。

验收不绑定 PPT Skill ID；可使用任何当前真实、可运行且能稳定形成多候选的 Skill family。

## 8. 执行顺序

1. 记录 `HEAD/main/origin/main`、ahead/behind、worktree 和 listener 前态；
2. 新建单一 `codex/` 分支；
3. 先补纯函数测试，再做最小生产改动；
4. 跑第 7.1、7.2 节门禁；
5. 从该分支启动本地栈并完成第 7.3 节真实验收；
6. 创建一个 PR，Review 只处理与本计划不变量直接相关的问题；
7. 合并后从最新 `main` 重启 canonical stack；
8. 再验证一次编号选择、普通消息无 target 泄漏、listener cwd/commit；
9. 最终要求 `HEAD=main=origin/main`，工作区只保留执行前已披露的无关文件。

不拆多个 PR：生产变化集中在一个 Chat owner，拆分只会增加中间不可用状态和 Review 成本。

## 9. Stop Conditions

遇到以下任一情况立即停止，不现场扩大设计：

- 必须新增数据库列、pending-selection 表或消费状态才能完成；
- 必须让后端从自然语言、Skill 名称或全局目录猜 target；
- 必须修改 `request_skill_selection` 或 capability-decision 状态机；
- 序号会解析到非最后 assistant turn 的旧候选；
- 序号与 CTA 使用不同的 candidate 顺序或不同 target owner；
- CTA 与 ordinal 未共用同一个同步 one-shot lock；
- 快速重复选择会产生多于一个 Chat POST、child 或导航；
- child 启动丢失原始任务上下文；
- 普通下一轮请求会继承 `requested_skill_id`；
- 为完成验收需要修改任何 Skill 内容、Version、Listing 或 flag。

若命中 Stop Condition，报告 `INCOMPLETE` 和证据，另行讨论，不把新机制吸入本 PR。

## 10. 明确非目标

- 不做通用 Skill Router、LLM pre-router、embedding 排序或推荐系统；
- 不做“最佳 Skill”评分、默认推荐、置顶或自动 Top-1；
- 不按 Skill 名称相似度决定是否询问；
- 不支持“最后一个 / 第二个 / 用某某 Skill / 第 2 个并做成 10 页”等自然语言解析；
- 不新增 API、数据库迁移、审计表或 selection DSL；
- 不修改 Skill authoring、发布、安装、权限或资产治理；
- 不批量整理现有 PPT/DOCX/XLSX 等 Skills；
- 不处理具体 Skill 的产物美观度或内容质量；
- 不为非 Chat API 客户端提供自然语言序号协议；
- 不重做当前已经通过的自动选择、CTA、Entry Shell 和 exact target 链路。

## 11. 完成定义

只有同时满足以下条件才可报告 `COMPLETE`：

- 多个 semantic-fit Skill 仍通过真实结构化 `request_skill_selection` 主动询问；
- 候选具有稳定、可见、与 payload 同序的编号；
- 点击和严格序号回复都复用同一候选与既有执行边界；
- “第 N 个”只解析最后 assistant turn 的当前结构化快照；
- child-run 精确执行第 N 项，Entry Shell 精确导航第 N 项；
- CTA 与 ordinal 共享同步 one-shot lock，快速重复操作至多产生一次 POST/child 或一次导航；
- 越界、附带额外文本、过期选择均不产生隐式 target；
- 唯一适配 Skill 仍自动执行，不因目录中存在近似 Skill 而过度询问；
- 现有前端、51 项后端协议基线、真实 qwen、浏览器和 listener 验收全部通过；
- 无数据库、Skill 资产、后端协议或范围外生产改动。

否则报告 `INCOMPLETE`，不得用“核心已完成”代替。
