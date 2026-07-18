# yxdp2 v2.1 Architecture Overview

## 1. 定位

yxdp2 是面向医院/企业私有化独立部署的 AI 工作平台。

当前目标不是建设多租户 SaaS 平台，而是在现有 Skill Platform 基础上，演进为面向业务用户的 AI 工作平台。

核心方向：

- 普通用户使用 Agent 完成业务任务。
- Agent 复用现有 Skill、Runtime、Knowledge 和证据链能力。
- 保留现有 Method Distillation、Evidence-constrained Runtime、运行审计和结果可追溯能力。

## 2. 架构纠偏

上一版存在过度 SaaS 化设计：

删除以下默认领域对象：

- Organization
- Workspace Entity
- Membership
- organization_id

原因：

yxdp2 当前部署模式是一套系统服务一个医院/企业，不需要多组织隔离。

医院主体属于部署配置，不作为核心业务领域对象。

## 3. 最小核心模型

```
User
 |
Department
 |
 +----------------+
 |                |
Agent          Knowledge
 |
Skill Version
 |
Runtime / Workflow
 |
Run
 |
Artifact
```

## 4. 核心原则

- Department 继续作为医院业务边界和资源隔离边界。
- Agent 是业务用户看到的产品对象。
- Skill 是 Agent 背后的执行能力。
- 不复制已有 Run、Task、Artifact 数据模型。
- 优先建立统一读取协议和产品视图。

## 5. 产品导航

保留产品方向：

- 工作台
- 工作空间（产品视图，不代表数据库实体）
- 智能体
- 知识
- 任务
- AI应用中心
- 管理中心

## 6. 迁移原则

采用渐进式迁移：

1. Agent 产品层
2. Agent Workspace体验
3. Execution统一展示
4. 必要的数据模型增强

不推倒重构现有：

- Skill Runtime
- Chat
- Workflow
- Evidence链路
