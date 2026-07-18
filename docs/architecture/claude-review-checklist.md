# yxdp2 v2.1 架构评审清单

## 使用方式

评审者必须先阅读：

1. `docs/00_READ_FIRST_FOR_CODER_CLAUDE.md`
2. `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`
3. 本目录全部 v2.1 架构文档
4. 与变更直接相关的当前 `main` 代码和测试

如文档与真实代码冲突，以高优先级规范、当前代码事实和已确认业务前提为准。

评审目标不是让架构图更整齐，而是判断方案是否以最小代价形成真实用户闭环。

## 1. 业务前提

- [ ] 是否明确一套部署只服务一家医院或一家企业？
- [ ] 是否避免把系统设计成多租户 SaaS？
- [ ] 是否没有新增 Organization、Organization Member、`organization_id`？
- [ ] 医院名称、Logo 和品牌是否仍属于部署/系统配置？
- [ ] 是否明确 `external_tenants` 只表示外部 API 接入方，而不是医院主体？

任何一项不满足，评审结论应为阻断。

## 2. 过度设计检查

- [ ] 新增对象是否解决了已存在、可复现的当前问题？
- [ ] 是否说明“不新增该对象会发生什么真实故障”？
- [ ] 是否先验证现有对象和服务无法满足需求？
- [ ] 是否避免为未来假想场景提前建设完整领域模型？
- [ ] 是否避免仅为了命名统一或 ER 图整齐而新建表？
- [ ] 是否避免同时改造身份、权限、导航、运行和存储？

出现“未来可能需要”“企业平台通常都有”但没有当前证据，应判为过度设计。

## 3. Department 与 Workspace

- [ ] 是否确认当前已有 Department、用户部门归属和部门负责人语义？
- [ ] 是否确认文件、KB 和 Run 已在不同程度上使用 Department？
- [ ] “工作区”是否被定义为产品聚合视图，而不是默认持久化实体？
- [ ] 是否没有新增 `workspaces`、`workspace_members`、`workspace_id`？
- [ ] 是否没有创建第二套资源归属或权限边界？
- [ ] Admin 跨部门查看是否使用显式筛选，而不是切换虚构 Workspace 身份？

如果提案要求 Workspace 实体，必须完整回答：

1. Department 无法表达的真实业务场景；
2. 不新增 Workspace 的具体故障；
3. Workspace 与 Department 的基数关系；
4. 资源归属和权限主对象；
5. 现有数据迁移方案；
6. 双重归属的避免方式；
7. 回滚方式；
8. 收益为何大于复杂度。

缺少任何一项，不批准 Workspace 实体。

## 4. Agent / Skill 边界

- [ ] Agent 是否是普通用户看到的产品入口？
- [ ] Skill 是否继续作为技术执行能力？
- [ ] 第一阶段是否明确为单 Agent → 单 Published Skill → 单 resolved Skill Version？
- [ ] 是否避免第一阶段引入自主多 Agent或任意多 Skill 编排？
- [ ] Agent 启动是否复用现有 Runtime 和 Skill Run/Chat 链路？
- [ ] 是否保留 `underlying_skill_id` 和具体 `skill_version_id`？
- [ ] 普通用户响应是否隐藏 Prompt、Policy、Tool Authority、Compiled DSL 等内部字段？
- [ ] Default Agent 的隐藏运行底座是否没有被误当作业务 Agent？
- [ ] Agent 是否没有扩大用户、Department、Skill 的知识和工具权限？

## 5. Agent 持久化决策

第一阶段默认不新增 `agents` 表。

如果提案要求新增：

- [ ] 是否证明同一 Skill 需要多个独立业务 Agent？
- [ ] 或证明 Agent 必须有独立于 Skill 的审批、发布和停用？
- [ ] 或证明需要独立部门分发和默认配置？
- [ ] 或证明多 Skill 编排无法由现有 Workflow Skill 表达？
- [ ] 是否定义 Agent Version → Skill Version 的固定绑定？
- [ ] 是否定义历史 Run 的 Agent/Skill 双快照？
- [ ] 是否复用现有权限而非创建 Agent Membership？
- [ ] 是否避免创建第二套 Knowledge、Run、Artifact 所有权？
- [ ] 是否提供数据迁移和回滚？

证据不足时，结论应为“继续使用 Agent Projection”。

## 6. Method Distillation

- [ ] 是否继续以 Method Distillation 为构建阶段核心？
- [ ] 是否保留原始文档、Method Version、Source Doc 和 Compile Hash？
- [ ] 是否保持人工校核和发布门禁？
- [ ] 是否没有将 Method 简化为普通 Prompt 文案？
- [ ] 是否没有让 Agent 产品层覆盖或改写 Method 版本？
- [ ] 历史 Run 是否能还原当时 Method Bundle？

任何导致 Method 版本不可追溯的改动应阻断。

## 7. Evidence-constrained Runtime

- [ ] 是否继续使用 Thinking/Method Track + Evidence Track？
- [ ] 非 `insufficient_info` Finding 无证据时是否仍然 blocked？
- [ ] Evidence Citation 是否指向用户有权访问的真实来源？
- [ ] Retrieval Trace 是否继续写入审计？
- [ ] 是否区分 `failed`、`blocked`、`insufficient_info` 和 `review_needed`？
- [ ] UI 是否没有把证据不足显示成普通成功？
- [ ] Adapter 是否没有伪造底层不存在的证据或步骤？

破坏 Evidence Gate 的改动必须拒绝。

## 8. Knowledge

- [ ] 是否复用 system、department、personal 现有范围？
- [ ] Agent 的有效知识是否为用户权限、Department、Skill Binding 和本次选择的交集？
- [ ] Agent 是否只能缩小、不能扩大知识权限？
- [ ] 是否继续以 PostgreSQL + Qdrant 主链为 Source of Truth？
- [ ] 是否没有无必要迁移主知识库？
- [ ] QMD/OpenViking 等增强层是否仍可回退？
- [ ] 普通用户是否不需要理解 Chunk、索引和向量库技术细节？

## 9. Task、Run、Scheduled Task

- [ ] 是否明确一次人工执行由现有 Run 表达？
- [ ] 是否明确 `scheduled_tasks` 是计划执行定义？
- [ ] 是否没有新增含义模糊的通用 Task 表？
- [ ] 是否没有将 Chat 内部 run-local task plan 提升为平台领域模型？
- [ ] 是否保留 review/general/chat/external Run 的真实 `source_kind`？
- [ ] 是否优先统一读取 DTO，而不是物理合并 Run 表？
- [ ] 任务中心 UI 是否能区分 Run 和 Scheduled Task？

## 10. Artifact

- [ ] 是否盘点了受影响的现有 Artifact 实现？
- [ ] 是否优先使用 ArtifactReference 统一展示和引用？
- [ ] 是否没有无理由新增通用 Artifact 主表？
- [ ] 是否没有复制已有文件或产物记录？
- [ ] Artifact 是否保留来源 Run？
- [ ] 医疗 Artifact 是否能回到 Skill Version、Method 和 Evidence？
- [ ] 预览/下载能力是否基于真实底层能力？

## 11. 权限与数据隔离

- [ ] 是否继续使用 User、Role、Access Profile、Department 和 capability flags？
- [ ] 是否复用 owner、visibility、department 和 object access policy？
- [ ] 是否没有新增 Membership？
- [ ] Viewer、Member、Department Head、Admin 的差异是否明确？
- [ ] Department Head 是否仍是 capability，而不是偷偷创建新角色体系？
- [ ] Admin 跨部门查看是否显式且可审计？
- [ ] 前端隐藏是否没有被当作后端权限控制？
- [ ] 外部 API Tenant 是否继续独立隔离？

## 12. API 设计

- [ ] 新 API 是否解决明确的前端产品问题？
- [ ] 是否优先复用现有创建/运行 API？
- [ ] Agent API 是否以读取投影为主，而非复制 Skill CRUD？
- [ ] `/skill-runs` 是否继续作为统一产品运行入口？
- [ ] 新字段是否只增不删？
- [ ] Adapter 是否返回 `source_kind`？
- [ ] 不支持的字段是否显式 null/unsupported，而不是伪造？
- [ ] API 是否不会泄漏内部 Skill 配置和患者敏感信息？

## 13. 前端产品体验

### 导航

- [ ] 是否保留工作台、工作区、智能体、知识、任务、AI 应用中心、管理中心的业务方向？
- [ ] 是否没有 Organization/Workspace Switcher？
- [ ] 普通成员是否不再看到“实验室”技术分组？
- [ ] Skill Studio、Method Studio、Runtime、Prompt 是否集中到管理中心？
- [ ] AI 应用中心是否被限制为院内应用目录，而非公网市场？

### 页面

- [ ] 是否给出明确 URL？
- [ ] 是否说明列表、详情、工作页的跳转关系？
- [ ] Agent Card 是否展示用途、输入、输出、范围和 readiness？
- [ ] Agent Workspace 是否复用 ChatView、SkillWorkspace、RunHistory 和 ArtifactPanel？
- [ ] 是否保留 Chat Shell 与 Case Workspace 的合理差异？
- [ ] 是否处理 loading、empty、queued、running、failed、blocked、insufficient_info、success？
- [ ] 是否提供 Evidence 和 Artifact 的可见入口？
- [ ] 是否避免为了新导航复制整套前端？

## 14. 实施顺序

- [ ] 是否先冻结现状和契约？
- [ ] 是否先验证 Agent 最小价值闭环？
- [ ] 是否在 Agent 价值验证前避免身份权限大改？
- [ ] 是否先做产品投影，再做工作区聚合？
- [ ] 是否先统一读取，再考虑物理统一？
- [ ] 每阶段是否有用户价值、代码范围、非目标和验收条件？
- [ ] 每阶段是否有 feature flag 或明确回滚？
- [ ] 是否避免一个 PR 跨越多个 Epic？

## 15. 兼容与回滚

- [ ] 旧 `/my-skills`、`/skills/*`、`/chat`、`/skill-runs` 等深链接是否保留？
- [ ] 新产品入口关闭后旧功能是否仍可用？
- [ ] 是否没有不可逆主数据迁移？
- [ ] Knowledge 增强层故障时是否能回退主链？
- [ ] Adapter 失败时是否能回到原详情/下载接口？
- [ ] 历史 Run 是否保持只读和可复现？

## 16. 测试

至少应覆盖：

- [ ] Agent 投影字段和 readiness；
- [ ] 内部 Skill 字段隐藏；
- [ ] Viewer/Member/Department Head/Admin；
- [ ] system/department/personal Knowledge；
- [ ] review/general/chat 三类运行；
- [ ] Scheduled Task 与 Run 区分；
- [ ] Artifact 预览和下载；
- [ ] Method Version 和 Compile Hash；
- [ ] Evidence blocked/insufficient_info；
- [ ] Feature flag 回退；
- [ ] 旧路由和旧 API 兼容。

## 17. 评审结论格式

评审输出必须包含：

```text
1. 当前代码事实
2. 方案解决的真实问题
3. 正确且应保留的部分
4. 过度设计或重复模型
5. Method/Evidence/Audit 风险
6. 权限和 Department 风险
7. Run/Artifact 数据风险
8. 前端复用和兼容风险
9. 必须修改项
10. 可选优化项
11. 结论：通过 / 有条件通过 / 阻断
```

不得只给抽象意见或编码风格建议。

## 18. 自动阻断项

出现任意一项，默认阻断：

- 未经批准新增 Organization/Workspace/Membership；
- 新建通用 Task/Run/Artifact 表；
- Agent 启动不固定 Skill Version；
- 历史 Run 被当前配置覆盖；
- 绕过 Department 或 object access policy；
- Agent 扩大 Knowledge/Tool 权限；
- 无证据医疗结论被当作成功结果；
- 删除旧入口且无回滚；
- 一个变更同时重构权限、运行和存储；
- 没有真实用户闭环或验收条件。