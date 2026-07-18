# yxdp2 v2.1 Architecture Review Checklist

## 1. Review 前提

Review 必须首先接受以下已确认业务事实，不得再次按 SaaS 通用模型自行推导：

- yxdp2 是单机构私有化部署；
- 一套部署只服务一家医院或企业；
- Department 已是现有组织上下文；
- Agent 是 Published Skill 的业务化投影；
- `agent_key ↔ skill_id` 一对一；
- Agent 生命周期完全复用 Skill；
- 多能力确定性编排由 Workflow Skill 表达；
- 不需要一个 Skill 对应多个 Agent；
- 不需要 Agent 独立审批、发布或停用；
- 不存在 Workflow Skill 无法表达的确定性多 Skill 流程。

## 2. 自动驳回条件

方案出现以下任一项，应直接判定为架构方向错误，除非附有业务负责人批准的新 RFC：

- 新增 Organization、Organization Member 或 `organization_id`；
- 把 `external_tenants` 当作医院 Organization；
- 新增 Workspace、Workspace Member 或 `workspace_id`；
- 新增 Membership 替换 User/Role/Department；
- 新增 `agents`、`agent_versions`、`agent_skills`；
- 设计一个 Skill 对多个 Agent；
- 设计 Agent 独立 lifecycle；
- 在 Agent 层动态组合多个 Skill；
- 绕过 Workflow Skill 建立另一套编排；
- 新增通用 Task、Run、Artifact 表；
- 物理合并现有 review/general/chat/external Run；
- 迁移或替换主知识库而无当前必要性；
- 绕过 Skill Version、Method、Evidence 或 Audit；
- 向普通用户暴露 Prompt、Runtime、Tool Policy 等技术配置；
- 第一阶段引入自主多 Agent、无限规划或 Agent 社交网络。

## 3. 单机构与 Department

- 是否明确一套部署只服务一家医院/企业？
- 医院名称和 Logo 是否作为系统配置，而非领域实体？
- 是否继续复用现有 Department？
- 是否避免建立与 Department 平行的资源边界？
- Admin 跨部门查看是否只是筛选，而非身份/Workspace 切换？
- 无部门用户是否能使用个人视图？

## 4. Workspace

正确答案应是：Workspace 为前端 WorkContext 视图，不是持久化实体。

检查：

- 是否无 `workspaces` 表？
- 是否无 `workspace_id`？
- 是否无 Workspace Member？
- 是否不让 Workspace 拥有资源？
- 是否不让 Workspace 参与权限判断？
- 是否不提供 Workspace Switcher？
- WorkContext 是否动态聚合 User、Department、Agent、Knowledge、Run 和 Artifact？

## 5. Agent/Skill 边界

### 必须满足

- Agent 是否严格一对一映射 Published Skill？
- `agent_key` 是否能稳定回到 `skill_id`？
- Agent 状态是否来自 Skill lifecycle + readiness？
- Agent 启动是否解析具体 Skill Version？
- 历史 Run 是否保存 Agent 文案快照和 Skill Version 快照？
- 普通用户是否只看到业务名称、用途、输入、输出、状态和证据说明？
- Admin 是否仍通过 Skill/Method 管理底层能力？

### 不得出现

- Agent 主数据表；
- Agent Version；
- Agent 独立审批；
- Agent 独立停用；
- 一个 Skill 多个 Agent；
- Agent 多 Skill 动态关系。

## 6. Workflow Skill

- 多能力编排是否由 Workflow Skill 表达？
- Workflow 是否固定输入、子能力/工具、条件、顺序和输出？
- Workflow 是否由 Skill Version 版本化？
- Workflow Run 是否保存 Method、Evidence 和 Audit？
- Agent 是否只映射整个 Workflow Skill，而不是拆分子 Skill？
- 是否避免 `agent_skills`？

## 7. Skill Version 与可复现性

每次 Run 是否能够追溯：

- `skill_id`；
- `skill_version_id` 或完整 Snapshot；
- `method_version`；
- `method_source_doc_id`；
- `method_compile_hash`；
- Launch Contract；
- Runtime/Tool 配置引用；
- KB Snapshot 或有效范围；
- 模型和配置版本；
- Retrieval Trace；
- Evidence Citation；
- 结果/Artifact 来源。

检查历史 Run 是否不依赖当前 Skill 的最新状态或文案。

## 8. Method Distillation + Evidence Runtime

- 是否遵守最高优先级文档？
- 是否保持 Document-first Method Distillation？
- 是否保持 Thinking + Evidence 双轨？
- 非 `insufficient_info` Finding 无证据是否 blocked？
- Evidence 是否引用真实 doc/chunk/source？
- 是否保存 Retrieval Trace？
- Agent 页面是否区分 failed、blocked、insufficient_info、review_needed？
- 产品包装是否没有弱化 Evidence Gate？

## 9. Knowledge

- 是否复用 system、department、personal？
- 是否复用 Skill KB Binding？
- 有效知识是否为权限交集？

```text
User Authorized Scope
∩ Department Boundary
∩ Skill Allowed Scope
∩ Current Session Selection
```

- Agent 是否只能缩小范围？
- 是否避免 Agent Knowledge 主表？
- 是否避免迁移 PostgreSQL + Qdrant 主链？
- 检索增强层是否仍可降级和回滚？

## 10. Permission

- 是否继续使用 CurrentUser、Role、Access Profile、Department 和 Capability Flags？
- 是否继续使用 owner、visibility、department 和 object policy？
- Department Head 是否继续作为 capability，而非新 Role/Membership？
- Viewer/Member/Admin 的读写边界是否清晰？
- Agent Projection 是否先做权限过滤再生成 DTO？
- 是否隐藏普通用户无权知道的 Agent/Skill 信息？

## 11. Task、Run、Artifact

### Task

- 是否明确人工执行是 Run？
- 是否明确 `scheduled_tasks` 是计划定义？
- 是否避免通用 Task 表？
- 是否避免把 Default Agent run-local task plan 升级为领域 Task？

### Run

- 是否保留不同物理 Run？
- 是否通过 Adapter/`/skill-runs` 统一读取？
- 是否保留 `source_kind`？
- 是否能回到正确原始详情？

### Artifact

- 是否保留现有存储和下载链？
- 是否仅增加 ArtifactReference？
- 是否避免复制文件和迁移数据？
- Artifact 是否能回到 Run、Skill Version、Method 和 Evidence？

## 12. Backend API

- Agent API 是否只有读取接口？

```text
GET /api/v1/agents
GET /api/v1/agents/{agent_key}
```

- 是否无 Agent create/update/publish endpoint？
- Agent 启动是否继续使用现有 Chat 或 `/skill-runs`？
- WorkContext 是否为读取 API？
- `/skill-runs` 是否只追加兼容字段？
- 是否无数据库迁移？
- 是否有 feature flag 和回滚路径？

## 13. Frontend

- 是否保留工作台、工作区、智能体、知识、任务、AI 应用中心、管理中心的产品方向？
- “工作区”是否准确解释为聚合视图？
- 是否没有 Organization/Workspace Switcher？
- Agent Card 是否展示业务字段而非技术字段？
- Agent Detail 是否不复制 Skill Studio？
- Agent Work 是否最大程度复用 ChatView、SkillWorkspace、RunHistory、ArtifactPanel 和 Evidence 组件？
- Chat Shell 和 Case Workspace 是否允许不同布局？
- Skill Studio、Method Studio 是否只进入管理中心？
- 旧 URL 和深链接是否保持可用？

## 14. 状态和错误体验

必须检查：

- loading；
- empty；
- queued；
- running；
- success；
- failed；
- cancelled；
- blocked；
- insufficient_info；
- review_needed；
- maintenance；
- permission denied。

不得把证据不足显示为系统失败，也不得把 blocked 显示为正常完成。

## 15. 渐进性与回滚

- 每阶段是否有独立用户价值？
- 是否限定代码范围？
- 是否列出非目标？
- 是否有验收条件？
- 是否有 feature flag？
- 是否无需回滚数据迁移？
- 是否保留旧 API、旧页面和原 Runtime？
- 是否避免一次性导航、路由和数据库重写？

## 16. Review 输出格式

Review 必须输出：

1. 结论：通过 / 有条件通过 / 驳回；
2. 与已冻结业务决策的冲突；
3. 与当前代码重复的对象；
4. 对 Method/Evidence/Audit 的影响；
5. 权限和 Department 风险；
6. Agent/Skill 一对一是否保持；
7. Workflow Skill 边界是否保持；
8. Task/Run/Artifact 是否重复建模；
9. 页面和交互是否可复用现有组件；
10. 必须修改项和可选优化项。

不得仅给出泛泛的“架构合理”结论。