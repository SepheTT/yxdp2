# 严格只读代码评审：能力中心、创作中心与 Workflow 运行体验

你是本轮唯一的 Claude 审查者。请在当前 worktree 中自行取证，严格只读，不修改任何文件、数据库、运行进程、Git index、分支或计划。

## 审查对象

- worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-capability-workflow`
- branch: `codex/capability-studio-workflow-experience`
- base commit: `0caf08c4149b989ea19b0c7c2173760db37a75aa`
- approved plan: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/capability-studio-workflow-experience-development-plan-2026-08-11.md`
- implementation diff: `git diff 0caf08c4149b989ea19b0c7c2173760db37a75aa --`

不要接受 `tasks/*acceptance*`、`design-qa.md`、Codex 总结或测试输出的断言；它们只能作为待核线索。请直接读取当前 Git 状态、生产调用链、权限门、schema、运行路由、事件投影、前端状态消费者和测试，并在必要时执行只读检查或测试。

## 冻结目标

1. `/my-skills` 同时展示当前账户有权使用/管理的 Skill 与 Workflow，包括本人草稿；顶级类型为 全部/Skill/Workflow。
2. `/skill-studio` 只有新建 Skill、新建 Workflow、导入能力三个同级主入口；member 真正可创建 Workflow、导入个人草稿和继续编辑本人对象。
3. Workflow 是独立可运行能力，从 `/my-skills` 进入 `/skills/[skillId]/run`；草稿不可运行，已发布+新草稿仍运行发布版。
4. Workflow 结果按真实输出模块化展示；执行记录为连续业务文字，不画拓扑，不向普通运行者泄露原始事件、命令、路径、完整 payload、内部异常或模型思维。
5. 原始技术事件必须同时满足 run ACL 与 ability author/admin；普通详情和 progress 不得泄漏。
6. V1/V2/Chart 编辑器与 case-review/专用结果不得回归；feature flag 关闭必须安全回退或 fail closed。

## 必查链路

- capability library 的查询、去重、分页、kind/lifecycle facet、owner draft、published+draft 双版本、editor contract 和权限矩阵；检查是否 N+1。
- member local/remote import 的 detect/materialize 两阶段、owner canonical dedupe、事务性、无 publish/listing/system visibility、逐跳 SSRF/redirect/大小/格式限制，以及旧 admin import 回归。
- general authoring Skill/Workflow apply 后的 owner、visibility、runtime/format、editor URL 与路由 registry 一致性。
- `/my-skills` 和 `/skill-studio` 的真实生产动作、role/flag、URL 恢复、Workflow 运行 href 与不重复职责。
- `/skill-runs/{id}/progress` 的 allowlist 投影、增量 after_seq、聚合查询、raw `/events` 双重门禁，以及所有生产调用者是否已从 raw events 迁移。
- Workbench 在运行中/成功/失败/blocked/cancelled/刷新恢复/API 暂时失败时的状态；模块结果顺序、警告去重、技术详情懒加载和再次运行。
- 既有 API/TypeScript 契约、测试路由 ledger 和 feature flags 是否一致。

## 评审纪律

- 只报告本 diff 引入或使当前冻结目标无法完成的问题；不要借评审扩张架构。
- P0/P1 必须直接阻断当前目标、安全、数据一致性或可发布性；P2 为明确缺口，若不阻断请说明。
- 每个 finding 必须给出：严重度、`文件:行号`、触发条件、完整因果链、用户/安全影响、最小修复建议、缺失的验证。
- 区分静态推断、单元测试、真实运行、数据库与浏览器证据，不能把一种证明成另一种。
- 如果没有 actionable finding，明确说明未发现 P0/P1/P2。

最终只给一个明确 verdict：

- `APPROVE`：当前范围无 actionable P0/P1/P2，可进入开发完成态。
- `CHANGES REQUIRED`：存在 actionable finding。

把 verdict 放在最后一行。
