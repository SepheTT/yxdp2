# Skill / Workflow 对话式创建计划——Codex 第一轮正式评审

- 评审对象：`tasks/skill-and-general-workflow-authoring-executable-development-plan-2026-08-06.md`
- 评审范围：计划结构、现有代码可达性、版本/资源副作用、模型门禁、UI/API 可执行性
- 评审方式：只读核对当前隔离 worktree、数据库表定义和实际 service owner；未把计划断言当成实现事实

## 1. 总体判断

方向正确，Now/Later 已明显收窄，Skill Build Agent、Workflow Planner/Builder、确定性图工具和版本化 Apply 的职责边界基本完整。但当前计划仍有四个会导致实现歧义或破坏核心完成条件的 P1，不能直接进入开发。

结论：`CHANGES REQUIRED`

## 2. P0

无。

## 3. P1

### P1-1：revise 资源变化与“基线发布版本不受影响”冲突

- 计划同时允许 `set_resource_plan`、修改场景的资源目录，并要求 revise Apply 创建“Version 所需资源快照”（计划第 174、191、250 行附近）。
- 当前生产 owner 的 `skill_kb_bindings`、`skill_data_tables` 都以 `skill_id` 绑定，不以 `skill_version_id` 绑定；Runtime 也按 `skill_id` 取资源。
- 因而 revise 时新增/删除/改角色会立即改变同一 Skill 的旧 published Version 行为，违反第 20 行“当前发布状态不变”的完成条件。
- 必须在不改 DB schema 的冻结边界下二选一。最小安全方案：create 可规划绑定；revise 只继承并只读展示现有 skill-level 资源，不允许增加、删除或改角色。未来版本级资源绑定单独立项。

### P1-2：`authoring_model_unqualified` 没有持久化 owner 和 readiness 查询合同

- 计划要求六个 live fixture 通过才“标记 route 合格”（第 157、162 行附近），但没有说明标记写在哪里、按什么 fingerprint 失效、readiness 如何查询。
- 当前仓库已有 `llm_capability_health` 表，若不复用，开发者可能新增状态文件、Redis 临时标志或直接把测试结论硬编码进模型名，产生第三套模型健康语义。
- 必须明确：资格脚本把 suite 结果写入现有表，按 exact route 的 provider/model/config_version 查询；route/config 变化后自动失效；readiness 只接受最新完整通过记录。

### P1-3：UI 要求画布与对话共享 revision，但 API 没有手工候选写回端点

- 计划第 310 行要求保存画布也走 validator/CAS；API 表只有 turn、undo、discard、apply（第 275–282 行）。
- 若不补端点，前端只能把整张图伪装成自然语言消息、直接改业务 Version，或维护第二套本地状态，均违反统一 owner。
- 必须增加对象类型受限的 `PUT /sessions/{id}/candidate`，带 expected_revision，走同一 normalize/validate/commit；Skill 右栏的受控手工字段也使用它。

### P1-4：create session 首轮失败时的 current/revision 语义与 route 漂移处理未定义

- 计划的每轮算法假定已有 current（第 139–142 行），但 create 首次生成前不存在有效 snapshot；`POST /sessions` 与首次 turn 的职责也未冻结。
- 同时第 156 行说 session 冻结 provider fingerprint，却没有说明后续如何取得 secret、route 变化时继续还是阻断。
- 必须明确：create session 初始 revision=0/current=null；POST 只建 session，首次 turn 成功才产生 revision=1，失败仍为 0；revise session 从基线初始化 revision=1。每轮重新解析 exact route，只使用服务端凭据，并与冻结 provider/model/config/fingerprint 比较，不一致返回固定冲突并要求新 session。

## 4. P2

### P2-1：`set_condition_branch` 与 `connect_workflow_nodes` 的职责需避免双写

保留两个工具可以提升模型稳定性，但 executor 必须让 `set_condition_branch` 成为 condition 出边的原子替换操作；通用 connect 对 condition 必须要求明确且唯一的 yes/no handle。否则同一分支可能出现重复边。

### P2-2：验证报告应区分静态、Apply preflight 和真实 Runtime

计划已写明 Apply 前不声称真实运行成功，实施和 UI 文案需继续保持三层状态，避免把 schema pass 显示为“测试通过”。

## 5. 缺失内容

- revise 资源只读边界在产品合同、UI 合同、API 和测试中的一致声明。
- authoring fixture 资格记录写入现有 `llm_capability_health` 的精确查询条件。
- 手工 candidate commit API。
- create/revise 初始 revision、首次失败、route change reason code。

## 6. 最容易返工的 4 点

1. 先做 revise 资源编辑，最后才发现绑定是 skill-level，导致旧 published Version 行为被改变。
2. 前端先写一套本地画布草稿，后端对话再写一套 Redis 草稿，revision 无法统一。
3. 把“千问曾经测过”当成运行时 qualification，Registry route 一变仍错误放行。
4. 首次 turn 没有有效 current，却复用修改轮算法，导致失败后出现可 Apply 的半成品。

## 7. 建议修订顺序

1. 先冻结 revise 资源只读边界，并同步三份合同。
2. 明确现有 capability health 复用和 route 漂移语义。
3. 补 candidate commit API 与初始 revision 状态机。
4. 修订 reason code、测试和真实闭环，再做 closure-only 评审。

## 8. Closure-only 复核

- **P1-1 CLOSED**：三份合同已一致冻结 create 可规划资源、revise 只读继承 skill-level 绑定；计划明确 revise Apply 不写绑定，并补 `resource_change_requires_new_object` 与回归测试。
- **P1-2 CLOSED**：已点名现有 `llm_capability_health` 为唯一资格记录 owner，固定 suite、exact provider/model/config 查询和 route/config 变化失效语义。
- **P1-3 CLOSED**：API 增加 `PUT /sessions/{id}/candidate`，手工字段和画布与对话共用 validator/CAS/revision。
- **P1-4 CLOSED**：create revision 0、首次成功 revision 1、revise 基线 revision 1，以及每轮重新解析并比对 exact route 的语义已经冻结。
- **P2-1 CLOSED**：condition branch 原子替换与通用 connect 的 handle/唯一性职责已明确。
- **P2-2 CLOSED**：计划继续区分静态验证、Apply preflight 和 Apply 后真实 Runtime。

未重新打开架构或增加新节点、DB schema、RAG、证据协议范围。

结论：`APPROVE`，可进入 Claude 对抗评审；该结论不代表代码已完成，也不授权 commit/push/merge/deploy。
