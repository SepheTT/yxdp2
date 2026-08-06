# Skill / Workflow 对话式创建计划——Claude 独立对抗评审

- 会话：`ee0fc663-62ff-447e-a910-f43b9623779b`
- 模型：Claude Opus 5，xhigh
- 权限：只读；无 Edit/Write、无 DB/进程/Git 变更
- 结论：`CHANGES REQUIRED`

## P1-1：deep_agent revise 缺少同一 Skill 新 Version 的新 bundle owner

- `materialize_local_skill_package` 最终走 `create_skill_from_markdown`，会新建 Skill。
- `create_skill_version` 只从 published Version 继承 `bundle_root_path`，payload 只能覆盖 `package_id`；Runtime 又优先读取 Version 自身 bundle path。
- 触发：修改已有 deep_agent bundle 后 Apply。
- 影响：可能新建第二个 Skill、运行旧 bundle、改写基线目录或在无 published 基线时降级 protocol，均违反冻结目标。
- 最小修正：`create_skill_version` 增加缺省兼容的 Host-only `bundle_root_path`；revise 只 import/stage 新 package，再以新 package/root 创建同一 Skill 新 Version；断言基线行和目录不变。

## P1-2：authoring 资格行可能污染全局 Registry gate

- `llm_capability_health` 被 `evaluate_registry_gate` 对 `daily + preflight/postflight` 行做 `bool_and`；postflight 失败可强制关闭 Registry。
- 计划未固定 authoring suite 的 gate_phase。
- 最小修正：固定写 `gate_phase=manual`；readiness 同时过滤 manual + suite + exact provider/model/config，取最新后再判断 passed；加不改变 preflight/postflight gate 的回归测试。

## P1-3：当前 worktree 没有计划引用的 7 张 UI mockup

- `tasks/ui-mockups/` 不存在，Git 历史也没有这些文件；现有 `tasks/ui-qa` 是旧实现截图，不是可复现冻结稿。
- 最小修正二选一：补齐冻结图片，或以 UI 合同正文的结构/状态条款为权威并删除死引用。

## P2

- workflow format 缺省在多个分派点不一致；当前 live DB 行均带 format，未构成阻断。
- 当前 live Registry 尚未配置 `general_capability_authoring_v1`，实现真实闭环前需显式配置已选千问 route。
- 失败轮结束后的 session 状态需明确回到 ready，不能变成不可继续的终态 failed。

## Codex 独立复核

Codex 已逐项读取当前 `skill_service.py`、`local_skill_package_service.py`、`llm_health_service.py`、`database_pg.py`、`llm_registry.py` 和 UI artifact 目录，确认三个 P1 的触发链成立。接受最小修正，不接受扩大为 DB schema、全局模型门禁重写或补做像素稿。

## 修订结果

- P1-1：计划已新增 deep_agent staged package + explicit bundle path 的独立任务、文件边界和基线不变测试。
- P1-2：计划已固定 manual、最新记录语义和全局 gate 不变测试。
- P1-3：三份合同已删除不存在图片作为执行 gate，改为七个可复现 UI 基线 ID 和真实浏览器截图。
- P2 session/route：已冻结失败轮回 ready，并在 M1 增加显式千问 route 配置与资格步骤。

## Closure-only 结果

Claude 对原 P1/P2 做了 closure-only 复核：P1-2、P1-3、session failure state 和 route setup 均 `CLOSED`；P1-1 主体关闭，但指出 `create_skill_version` 的 tool-runtime 降级判断还必须使用 `payload.bundle_root_path or prev_bundle`，否则“从未发布过”的 deep_agent 基线仍会降级。

计划已补上该精确语义，并已有“未发布且无 published 基线时 protocol 不降级”的测试要求；产品合同中残留的“效果图”和 active head 冲突措辞也已统一为可复现 UI 基线 ID 与精确不可变 base Version。

最终结论：`APPROVE`。可进入连续开发；不授权 commit、push、merge 或部署。
