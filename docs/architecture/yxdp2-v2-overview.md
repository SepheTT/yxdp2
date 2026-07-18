# yxdp2 v2.0 Enterprise AI Workspace Architecture

## 1. 定位

yxdp2 v2.0 是面向医院和企业私有化部署的 AI 工作平台。

目标：从 Skill Platform 演进为 Enterprise AI Workspace。

核心原则：

- Skill 是底层能力组件。
- Agent 是用户可使用的产品对象。
- Workspace 是业务资源边界。
- 保留现有 Skill Runtime，不做推倒式重构。

## 2. 核心领域模型

```
Organization
  |
Workspace
  |
Membership
  |
User / Role / Permission
  |
Agent
  |
Skill / Workflow / Tool
  |
Run
  |
Artifact
```

## 3. 产品导航

目标导航：

- 工作台
- 工作空间
- 智能体
- 知识
- 任务
- AI应用中心
- 管理中心

## 4. 改造原则

采用渐进式迁移：

现有 Skill、Chat、Workflow 能力继续保留，通过 Enterprise Domain Layer 增强。
