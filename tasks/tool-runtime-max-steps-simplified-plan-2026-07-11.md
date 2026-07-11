# Tool Runtime Max Steps 简化实施计划

日期：2026-07-11
状态：`implemented_pending_ci`
目标分支：基于 `origin/main@27f1bdf8` 的单一实施 PR

## 1. 原始问题

部分 Skill 的运行步数上限过小，复杂任务仍在正常推进时就因 `max_steps` 耗尽而失败。

本计划只解决这一问题：将 `tool_runtime_v1` 的平台默认工具调用上限统一为 `300`。`300` 是允许的最大值，不是任务必须执行的步数；模型完成任务后仍正常提前结束。

## 2. 当前真实状态

| 入口 | 当前值 | 本计划 |
|---|---:|---|
| 前端新建 Skill 模板 `frontend/src/components/skill-editor/useSkillEditorState.ts` | 300 | 保持，增加一致性验证 |
| GitHub import 上限/默认 `backend/app/services/github_import_service.py` | 300 | 保持，复用既有测试 |
| Default Agent 托管策略 `backend/app/services/default_agent_chat_service.py` | 24 | 改为 300 |
| `tool_runtime_v1` runner 缺省值 `backend/app/services/deep_agent_tool_runtime_service.py` | 60 | 改为 300，仅作未来防漂移卫生 |
| tool-runtime prompt 展示缺省值 | 60 | 与 runner 同步，仅作未来防漂移卫生 |
| PPI seed manifest 显式值 | 80 | 保持，不改 bootstrap/manifest |
| `code_block_v1` runner fallback `backend/app/services/general_agent_runtime_service.py` | 60 | 不改 |

已合并的 shadow evidence 保留用于观测，但不作为本次改值的前置 gate。D2、profile、A1b 和自适应预算全部停止扩展。

只读 DB 复核显示：69/69 个 `tool_runtime_v1` 版本均显式包含 `max_steps`，当前 published 为 50 个 300 和 1 个 PPI 80；历史耗尽记录没有 60 或 300。PPI 在 80 下无失败。因此，本计划唯一直接修复当前真实故障的改动是 Default Agent 代码策略 24→300；两处 60→300 fallback 不改变当前存量运行，只防止未来缺字段路径重新产生漂移。

当前开发 DB 的 Default Agent 虽被带外写成 300，但代码常量仍是 24，现有 ensure 会无条件用代码策略覆盖 DB。若不改代码，下一次 bootstrap 会把它写回 24；因此不能把当前 DB 的 300 当作已修复。

## 3. 冻结决策

### 3.1 默认值

- `tool_runtime_v1` 缺失或未提供 `max_steps` 时使用 `300`，这是防未来数据缺字段的卫生约束，不是当前故障修复杠杆。
- Default Agent 是平台托管策略，随 bootstrap/ensure 更新为 `300`。
- 新建和导入 Skill 继续默认 `300`。

### 3.2 显式值优先

- Skill/version 已显式保存合法正整数时，runner 原样使用该值，包括 12、24、60、80 等较小值。
- PPI repo seed manifest 显式声明 `80`，且现有运行没有耗尽失败；本计划不修改 manifest 或 bootstrap fallback。
- 不根据数值大小猜测用户意图，不批量把数据库中的小值改为 300。
- 用户可在编辑器中继续主动设置更小值。

### 3.3 协议边界

- 只改变 `deep_agent + tool_runtime_v1`。
- `code_block_v1` 的 `max_steps` 表示代码执行轮次，保持现状。
- 非 deep-agent runtime 不受影响。

## 4. 最小代码改动

### 4.1 单一默认常量

在现有 execution-budget 模块中定义一个命名明确的常量：

```python
TOOL_RUNTIME_DEFAULT_MAX_STEPS = 300
```

该常量只让 Default Agent 与 tool-runtime 防御性 fallback 使用同一平台上限，不引入 resolver、profile 或新配置层。

### 4.2 Runner

修改 `backend/app/services/deep_agent_tool_runtime_service.py`：

- runner 缺省值从 60 改为 `TOOL_RUNTIME_DEFAULT_MAX_STEPS`；
- prompt 中“最多 N 个工具步骤”使用同一个 resolved 值；
- 显式 `agent_policy.max_steps` 继续优先；
- 现有循环、批量 tool-call 扣减和 `exceeded max_steps` 终态不改。

该改动不改变当前 69 个均带显式值的版本，只是防止未来缺字段时 runner 使用 60、其他入口使用 300，并避免 prompt 与执行值再次分叉。不得在 PR 描述中把它计作对历史耗尽故障的修复。

### 4.3 Default Agent

修改 `backend/app/services/default_agent_chat_service.py`：

- `DEFAULT_AGENT_POLICY.max_steps` 从 24 改为 300；
- 不改变 Task、Discovery、child Skill、联网、超时或文件权限配置。

Default Agent 是固定 ID 的 managed mutable substrate，现有 ensure 路径会把新策略写入托管版本，无需新增 migration SQL。

这是本计划唯一直接修复真实耗尽记录的功能改动：Default Agent 曾有 4 次 `max_steps=24` 耗尽。当前 DB 的带外 300 不稳定，代码修复可防止 ensure 将其覆盖回 24。

### 4.4 已经正确的入口

以下入口不做功能修改：

- 前端新建模板已经是 300；
- GitHub import 已默认并 clamp 到 300；
- Skill editor 继续允许用户显式编辑；
- PPI manifest 显式 80 且无耗尽失败，bootstrap 保持不变；
- `code_block_v1` runner 保持当前 fallback 和 safety loop。

## 5. 明确非目标

- 不做 D2 采样。
- 不实现或启用 quick/standard/extended profiles。
- 不启用 `EXECUTION_BUDGET_PROFILES_ENABLED`。
- 不做 A1b enforcement。
- 不增加自适应续批、token bucket、动态 P95 或新的预算 UI。
- 不批量更新所有已发布 Skill。
- 不修改 timeout、重复调用保护、child-run hard cap、权限或临床 evidence gate。

## 6. 安全性为什么仍成立

提高上限不会让正常任务强制跑满 300。任务仍可在模型返回最终答案时提前结束，并继续受到以下现有边界保护：

- sandbox/frame timeout；
- 连续重复工具调用保护；
- child Skill 数量和深度限制；
- allowed tools、路径、联网和代码执行权限；
- 取消检查与 worker/job 生命周期；
- 临床结果 evidence/terminal contract；
- 平台绝对上限仍为 300，不允许继续放大。

代价是异常但未命中重复保护的任务可能运行更久、消耗更多模型调用。该风险由现有 timeout/cancel/shadow 观测承担，不为此新增治理系统。

## 7. 测试范围

### 7.1 必须新增或更新

- Default Agent 托管策略断言 `max_steps=300`。
- Default Agent ensure 后的持久化策略断言 `max_steps=300`，锁住 managed 覆盖路径。
- `tool_runtime_v1` 缺失 `max_steps` 时 runner/prompt 均为 300；该测试只锁防漂移卫生，不作为故障闭环证据。
- 显式 `max_steps=24` 时仍严格使用 24，证明没有覆盖用户配置。
- 一个 `max_steps=300` 的短任务在产生最终答案后立即结束，不会为了达到上限继续循环。
- `code_block_v1` 既有 fallback/safety-cap 测试保持通过。

### 7.2 既有回归

至少运行：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_execution_budget \
  backend.tests.unit.test_deep_agent_runtime \
  backend.tests.unit.test_external_skill_import \
  backend.tests.unit.test_skill_editor_backend \
  -v

cd frontend && ./node_modules/.bin/tsc --noEmit
```

根据实际改动补充 Default Agent ensure 定向测试；不要求重新运行 D1/D2 LLM 样本。

## 8. 发布与回滚

### 发布

1. 单一 PR 合入代码和测试。
2. 启动现有 Default Agent ensure 后确认代码托管策略和 DB policy 均为 300。
3. 用一个短问答和一个多步 Task 做 smoke，确认均自然结束。
4. 观察既有 shadow counters、超时率和取消率，不新增 dashboard。

### 回滚

- 回退该 PR 即恢复原缺省值和 Default Agent 24。
- 因无批量 DB migration，回滚不需要数据反向迁移。
- 显式 Skill 配置从未被改写。

## 9. 验收标准

- tool-runtime 防御性 fallback 与 prompt 缺省统一为 300，但不宣称它修复当前存量版本。
- Default Agent 的托管策略为 300。
- 显式配置继续优先，数据库不存在批量改写。
- `code_block_v1` 行为零变化。
- 短任务自然提前结束；复杂任务可使用更大步数空间。
- profiles 仍关闭，D2/A1b 未启动。
- 定向后端测试、前端 typecheck 和 CI 通过。

## 10. 评审决策点

本轮只需确认三个问题：

1. 是否接受 Default Agent 从 24 直接提高到 300？
2. 是否接受“不迁移任何显式小值”，并保持无失败的 PPI 80 不变？
3. 是否同意预算治理停止在现有 shadow evidence，不继续 D2/A1b？

三个问题均确认后，可以在一个 PR 内完成实现、测试和合并。

## 11. 实施验证记录

- Default Agent ensure 本地真实读回：`max_steps=300`、`timeout_seconds=600`、`max_child_skill_runs_per_parent=2`。
- 短问答 smoke：run `99218881-af75-46a6-8202-160f6b175374`，`status=success`，配置上限 300，实际 1 个 LLM round、0 个工具调用、约 2.7 秒自然结束。
- `TestToolRuntimeRunner` 61 项通过。
- execution-budget、Default Agent ensure、tool-runtime prompt/default、import clamp 定向测试 25 项通过。
- 前端 TypeScript typecheck 通过。
- `test_skill_editor_backend` 的 7 个失败来自当前模型列表与 fixture 中 `model-a`/模型数量预期不一致，与本次 max_steps 改动无关；不在本 PR 顺带修复，由 CI 使用标准环境复核。
