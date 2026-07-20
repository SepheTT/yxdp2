# yxdp2 v2.1 架构总览

> 架构硬决策以 [`architecture-decisions.md`](./architecture-decisions.md) 为唯一权威来源。本文只说明产品目标、最小闭环、实施门禁和页面方向，不重复维护完整决策。

## 1. 最终定位

yxdp2 是面向医院或企业私有化独立部署的 AI 工作平台。

产品目标：

> 在现有 Skill、Skill Version、Method、Evidence-constrained Runtime、Knowledge、Chat、Run 和 Artifact 基础上，为普通业务用户提供少量、可信、可执行、可追溯的业务 Agent。

不是目标：

- 多租户 SaaS；
- Organization/Workspace/Membership 领域模型；
- 重建 Runtime；
- 重新设计一套权限；
- 物理合并 Run、Task、Artifact；
- 自主多 Agent 系统。

## 2. 对上一版的硬判断

### 正确

- Agent 是普通用户看到的业务入口；
- Skill/Skill Version 是正式执行能力；
- 页面应保留 Chat、文件、运行进度、证据、产物和历史；
- 应渐进复用现有 Runtime、Workflow、Chat 和 Evidence 链路。

### 过度设计

- Organization → Workspace → Membership；
- Workspace 作为第二套资源和权限边界；
- Agent 独立持久化和独立生命周期；
- 通用 Task、Run、Artifact 主表；
- 第一阶段支持动态多 Skill Agent。

### 第二轮 Review 发现的真实缺口

- Published Skill 不等于可以直接展示的业务 Agent；
- 当前没有可靠的业务名称、简介、场景和产品分类唯一来源；
- 当前 Skill 权限不存在普通成员的同 Department 分发；
- Agent 版本不能自行取 latest Published Version；
- Case Workspace 现有页面携带动态伴随 Skill 行为；
- 各 Runtime 的版本、Method、Evidence 和 Artifact 字段来源不一致；
- Feature Flag、回滚和 WorkContext 安全边界此前未形成可执行契约。

## 3. 本版冻结的最小模型

### 3.1 持久化对象

```text
User ───────────── Department
 │                     │
 │                     ├── Department Knowledge
 │                     └── Department-visible Runs/Artifacts（按现有权限）
 │
 ├── Personal Files / Knowledge
 ├── Chat Sessions
 ├── Scheduled Tasks
 └── Existing Physical Runs

Skill
 ├── agent_product_profile_json  ← 轻量产品元数据
 └── Skill Version
      ├── Method Version / Compile Hash
      ├── Runtime / Workflow / Tool Authority
      ├── Launch Contract / Entry Shell
      ├── Output Object Types
      └── Knowledge Bindings
```

### 3.2 产品读取对象

```text
Agent
 = agent_key(skill_id)
 + valid Product Profile
 + resolve_runtime_policy result
 + resolved Skill Version Contract

Agent Workspace
 = Agent Context
 + existing Chat or Case execution shell
 + single-Skill enforcement
 + Progress / Evidence / Artifact

WorkContext
 = independently authorized section summaries
```

## 4. Agent Exposure 最短方案

不新增 Agent 表，但在 `skills` 增加：

```text
agent_product_profile_json JSONB NULL
```

Product Profile 只保存：

- `agent_enabled`；
- 业务展示名称；
- 简介；
- 使用场景；
- 产品分类；
- 标签。

输入、输出、文件类型、Entry Shell 和 Runtime 必须从经 `resolve_runtime_policy` 解析出的 Skill Version Contract 获取。

准入原则：

```text
Published Skill
+ valid Product Profile
+ existing visibility authorization
+ resolve_runtime_policy.can_run
+ valid resolved contracts
= visible Agent
```

缺 Profile、Profile 非法、Contract 不完整或 Runtime 不可用时，不进入普通用户目录；禁止自动编造业务文案。

当前已确定首个真实 Agent 产品需求为 PPI 表格批量点评，Catalog/Detail 代码已合并，但 Profile 和默认 Catalog Flag 保持关闭，生产激活仍受结果/证据语义及产品、药师验收门禁约束。其他历史 Skill 不得因此被包装成试点；后续每批仍按真实需求人工选择，最多不超过 5 个。

## 5. Department 的准确边界

v2.1 不支持 Department Agent。

当前 Agent 分发范围只使用真实 Skill visibility：

```text
system
shared
user
```

Department 继续用于：

- Department Knowledge；
- Run 和 Artifact 的现有部门访问；
- Department Head 的现有读取能力；
- WorkContext 部门摘要。

不得将 Knowledge 或 Run 的 `department_id` 推导为 Skill/Agent 分发权限。

## 6. 唯一版本解析

Agent 列表、详情、启动和诊断必须共用：

```text
skill_runtime_policy.resolve_runtime_policy
```

`agent_key` 明确等于 `skill_id`。

不得：

- 自行查询 latest Published Version；
- 忽略用户安装版本；
- 忽略 system pin；
- 忽略 bundle/runtime readiness；
- 用当前版本回填历史 Run。

Run 创建时的 resolver 结果是最终权威版本。

## 7. Agent Workspace 单 Skill 边界

Agent 启动请求必须带：

```text
launch_source = agent
agent_key = skill_id
```

此模式下：

- 隐藏 Case Workspace 的“组合运行能力”；
- 强制 `skill_ids=[]`；
- 后端拒绝非空伴随 Skill；
- 多能力流程只能启动一个正式 Workflow Skill。

## 8. Run、Artifact 与可追溯性

不物理合并 Run 和 Artifact。

统一读取必须诚实保留：

- `source_kind`；
- 原始物理对象和权限函数；
- 原始状态；
- Canonical 状态；
- 字段来源；
- 字段可用性。

Canonical 状态包含：

```text
enqueueing
queued
running
cancel_requested
success
partial_failed
blocked
failed
cancelled
```

历史字段缺失时返回：

```text
value = null
availability = legacy_unavailable | unsupported | partial
reason_code = stable code
```

不得用当前 Skill Version、Method、Evidence 或 Product Profile伪造历史完整性。

## 9. 页面与导航

目标导航保留：

```text
工作台
工作区
智能体
知识
任务
AI 应用中心
管理中心
```

含义：

- 工作台：常用 Agent、最近运行和结果；
- 工作区：当前个人/部门摘要，不是 Workspace 实体；
- 智能体：当前已授权、已准入、可启动的 Agent；
- AI 应用中心：尚未安装或待启用的产品能力；
- 管理中心：Skill、Method、Product Profile、KB、权限、审计和诊断。

不提供 Workspace Switcher 或 Organization Switcher。

## 10. 实施前置门禁

Epic 001 编码前必须完成 Phase 0：

1. Agent Product Profile Schema 和发布校验设计；
2. 真实数据审计：Profile、visibility、Published Version、pin、Contract；
3. Runtime Matrix；
4. 稳定 reason code；
5. 单 Skill Agent Workspace 请求契约；
6. Feature Flag、监控和回滚机制；
7. WorkContext PHI、分页、限量和失败隔离；
8. 记录 `product_pilot_status=deferred_until_real_business_requirement`；历史 Skill 只做兼容性回归。

上述产物未审核通过，不得开始 Agent 页面或 Agent Projection API。

## 11. 最短价值闭环

```text
管理员为一个已发布 Skill 补齐 Product Profile 并启用曝光
  → 系统用 resolve_runtime_policy 验证真实可运行版本
  → 用户在智能体目录只看到已授权、已准入 Agent
  → 用户进入单 Skill Agent Workspace
  → 输入文字或文件
  → 现有 Runtime 执行
  → 显示真实进度、Evidence 和 Artifact
  → Run 保存启动时 Product Profile 与版本快照
  → 历史字段缺失时诚实降级
```

## 12. 非目标

本阶段不做：

- Department Agent；
- Agent 表或 Agent 写 API；
- 一个 Skill 对应多个 Agent；
- Agent 独立审批/发布/停用；
- Agent 动态组合 Skill；
- Run/Artifact 物理统一；
- 公网 Marketplace；
- 全量 268 个 Published Skill 自动进入 Agent 目录；
- 自动生成或猜测 Product Profile；
- 在 Runtime Matrix 完成前承诺所有历史 Run 完整可复现。
