# yxdp2 v2 Frontend Refactor Plan

## Goal

Move from functional navigation to AI Workspace navigation.

## New Navigation

- 工作台
- 工作空间
- 智能体
- 知识
- 任务
- AI应用中心
- 管理中心

## Keep

- Existing ChatView
- Skill Workspace capability
- Skill Editor capability

## Add

### Context

WorkspaceProvider

Provides:
- current organization
- current workspace
- permissions

### Components

```
components/layout/
  WorkspaceSwitcher
  CommandBar

features/agent/
  AgentList
  AgentCard
  AgentWorkspace
  AgentBuilder

features/knowledge/
  KnowledgeCenter

features/task/
  TaskCenter
```

## Migration principle

Do not rewrite routes at once. Keep compatibility and migrate gradually.
