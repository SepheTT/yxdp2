# Default Agent 能力决策 Host Recovery 修复计划

> 状态：`APPROVED — IMPLEMENTATION AUTHORIZED`
>
> 基线：`main = origin/main = 8b7f224f5031d2983e4233e3337a9dff0bd03499`
>
> 日期：2026-07-24
>
> 范围：只关闭 Default Agent 已交付能力候选后，模型连续返回自由文本造成的用户死路；
> 不重开已经落地的能力发现、授权、Entry Shell、child Run 或 Evidence Pack 架构。

## 1. 原始问题与验收目标

原始复现：

- Session：`76c6c3fa-8c79-41fd-b023-107357c42050`
- Parent Run：`7b0a12b2-e6d9-443f-ae86-acad164024de`
- 用户输入：`帮我做个PPT`
- `list_skills(keyword="PPT 制作")` 已返回 6 个可运行候选；
- discovery 后的正常轮和唯一一次结构化 nudge 均只得到自由文本；
- 页面最终显示“未能完成结构化能力决策，请重试”。

产品验收目标不是让宿主猜中 PPT Skill，而是消除死路，同时保持真实决策 provenance：

```text
模型未提交结构化能力决策
→ 宿主重新校验本轮已交付候选
→ 页面显示显式候选 CTA
→ 用户点击后才形成真实 requested_skill_id
→ 下一 Parent Run 按既有 requested-target 链路启动真实 child Run
```

## 2. Required Tool Gate 结论

曾验证用 `tool_choice=required` 把第二轮 nudge 升级为 provider 协议约束，但当前生产网关
对两条实际模型路由均返回 HTTP 400：

| 模型路由 | 审计证据 | 结果 |
|---|---|---|
| DeepSeek | audit `llma_1670ec644c4643ebbdce4f7acfa47495` / logical `llml_466ab60cbf0248e2b76a54a99eec1b95` | thinking mode 不支持 required |
| Qwen | audit `llma_72ee1f1d455f497c9c650e5bd70e8f09` / logical `llml_31868f2ad4ec49c9b799322b5ee043c7` | thinking mode 不支持 required |

网关也未接受本轮尝试的 caller-local thinking override。继续增加 provider 探针、模型分支或
全局 thinking 配置，会扩大改动面，但仍不能解决用户当前的死路。因此 Gate A/B 不再作为
本修复的发布门槛，未提交的 required-tool/probe 实验全部撤回。

## 3. 冻结设计

### D1 — 保留现有模型决策边界

- discovery 后第一轮仍使用 `tool_choice=auto`；
- 模型未提交结构化动作时，最多保留一次现有 nudge；
- 不增加重试次数；
- 不修改模型、provider、Prompt 或全局 thinking 配置。

### D2 — 第二次无工具响应转为 host-owned selection CTA

第二次无工具响应后，宿主调用独立的 host recovery builder：

1. 读取当前 Parent Run 的 exact delivered candidate snapshot；
2. 重新查询当前 capability projection；
3. 只保留 `skill_id` 与 `resolved_version_id` 都和 delivered snapshot 一致，且当前仍
   `can_launch=true` 的候选；
4. 返回候选选择 CTA 并把 capability decision state 终态化；
5. 不读取或解析模型自由文本，不选择某个候选，不调用 `run_skill`。

稳定 provenance：

```text
decision_source = host_recovery_after_capability_non_decision
model_action = false
terminal_reason = host_recovery_selection_required
```

若所有 delivered 候选均已 stale 或不可运行，则返回
`capability_decision_recovery_unavailable`，提示用户重试，不展示过期 CTA。

### D3 — 用户点击仍是唯一 dispatch 授权

Host recovery 只投影候选。用户点击后，前端沿既有 selection follow-up 写入
`requested_skill_id`；下一 Parent Run 重新校验 exact target，然后才允许：

```text
requested target → real run_skill → real child Run
```

点击前不得创建 child Run、启动 sandbox 或自动执行候选。Host recovery 不伪装成
`request_skill_selection` 模型 tool call。

### D4 — UI 复用现有选择组件

进度事件继续使用既有 `selection` payload，让 Chat 活动投影展示候选按钮。Default Agent
一次 discovery 最多返回 20 个候选，因此 UI selection projection 同步保留最多 20 个，
避免原始 6 个候选被截成 5 个。

UI 不展示内部 provenance 字段；这些字段只进入 trace/progress evidence。

## 4. 明确非目标

- 不引入 `tool_choice=required`、provider capability probe 或模型路由器；
- 不根据“PPT”、候选名称、候选顺序或模型自由文本自动选择；
- 不合成模型 tool-call provenance；
- 不自动 dispatch 单候选；
- 不改 Skill 内容、Skill 作者协议或 Default Agent 平台级能力语义；
- 不增加版本、治理、历史或通用工作流机制。

## 5. Owner、断言与验证命令

| Owner | 断言 | 主要测试 |
|---|---|---|
| `orchestration_tools.py` | 只重放 exact delivered 且当前可运行候选；不提交 decision path | host recovery snapshot/stale 单测 |
| `deep_agent_tool_runtime_service.py` | 只在一次 nudge 后触发；不生成模型动作或自动 dispatch | runtime 定向单测 |
| `agentActivity.ts` | 完整投影最多 20 个候选，隐藏内部 provenance | mapper 单测 |
| 真实 Chat E2E | 原始 PPT 场景出现候选 CTA；点击前无 child Run；点击后走真实 requested target | 浏览器 + Run/trace 证据 |

验证命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_default_agent_capability_decision_protocol \
  backend.tests.unit.test_deep_agent_runtime \
  backend.tests.unit.test_general_engine \
  backend.tests.unit.test_default_agent_chat_service -v

cd frontend
npx tsx src/components/chat/agentActivity.test.ts
npx tsx src/components/chat/ChatView.capabilitySelection.test.ts
npx tsc --noEmit
```

发布前再执行：

- `git diff --check`
- 原始 PPT 场景真实端到端；
- 浏览器控制台检查；
- 精确暂存本轮文件，不纳入本地环境标记；
- commit、push、PR、merge 后确认 `main = origin/main`。

## 6. 发布门槛

本修复的发布门槛只有三项：

1. host recovery provenance/status 单测通过；
2. 前端选择 CTA 投影与 follow-up 单测通过；
3. 一次真实 PPT 场景 E2E 证明页面不再死路，并且点击前没有自动 child dispatch。

不再要求 Gate A/B provider-required 验证。
