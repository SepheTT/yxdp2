# yxdp2 v2.0 Codex Execution Plan

## Execution Order

### Epic 001 Workspace Domain

目标：引入 Organization、Workspace、Membership。

约束：
- 不修改 Skill Runtime。
- 不破坏现有用户登录。

### Epic 002 Auth Membership

目标：从 User Role 升级为 Workspace Membership Role。

### Epic 003 Navigation Refactor

目标：将功能导航升级为 AI Workspace 导航。

### Epic 004 Agent Domain

目标：引入 Agent 产品层。

关系：

Agent -> Skill

Skill 保留作为执行能力。

### Epic 005 Agent Workspace

目标：将现有 Skill Workspace 演进为 Agent Workspace。

保留：
- Chat
- Session
- Run History

增加：
- Execution Timeline
- Artifact Panel

## Codex规则

每个任务必须：

1. 先分析代码。
2. 输出实施方案。
3. 限定修改范围。
4. 执行测试。
5. 输出变更总结。

禁止一次性执行全量重构。
