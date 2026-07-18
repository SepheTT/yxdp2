# yxdp2 v2.1 Agent 产品层设计

## 1. Agent 的职责

Agent 是业务用户选择和使用的 AI 产品入口，不是新的 Runtime，也不是 Skill 的替代品。

业务用户选择 Agent，是因为 Agent 用业务语言回答以下问题：

- 它能解决什么问题；
- 需要输入什么文字或文件；
- 会使用哪些院内知识范围；
- 运行过程中会发生什么；
- 最终会产生什么结果；
- 结果是否有证据、能否下载、能否追溯。

Skill 和 Skill Version 继续解决技术问题：

- 如何执行；
- 使用哪个 Method；
- 调用哪些工具；
- 采用什么 Runtime/Workflow；
- 如何校验证据；
- 输出满足什么 Schema 和 Artifact Contract。

因此关系不是“Agent 替代 Skill”，而是：

```text
Agent Product Projection
  └── Published Skill
        └── Resolved Skill Version
              └── Existing Runtime / Workflow / Evidence Chain
```

## 2. 第一阶段范围

第一阶段只支持最小、确定性的 Agent：

```text
one Agent
  → one published Skill
  → one resolved Skill Version per launch
  → one existing execution path
```

允许底层 Skill 自身使用现有 Workflow 或受控 Tool Runtime，但 Agent 产品层不负责自由组合多个 Skill。

明确不做：

- 自主多 Agent；
- Agent 之间相互委派；
- 无限规划和循环；
- 一个 Agent 临时选择任意多个 Skill；
- 绕过现有生命周期、权限、Evidence Gate 的直接模型调用；
- 将 Default Agent 的内部 task plan 当作平台 Task 领域模型。

## 3. Agent 第一阶段不是新表

Agent 第一阶段是读取投影，不新增 `agents` 表。

投影来源：

```text
skills
+ resolved published skill_versions
+ launch_contract_json / entry_shell_policy
+ output_object_types_json
+ skill_kb_bindings
+ product-facing metadata
+ current user access result
```

Agent 的稳定键可以先使用 Skill 的稳定标识进行产品映射。API 对外使用 `agent_key`，但服务端必须保留 `underlying_skill_id`，防止产品语言掩盖真实执行对象。

这样做解决当前问题：

- 普通用户不再面对技术型 Skill 页面；
- 不引入第二套生命周期和权限体系；
- 直接复用已经发布、验证和可运行的能力；
- 历史 Run 仍由现有 Skill Version Snapshot 保证可复现。

## 4. Agent 目录模型

### 4.1 AgentSummary

Agent 列表页返回业务化字段：

```json
{
  "agent_key": "<stable product key>",
  "name": "处方点评助手",
  "description": "根据院内规则和指南生成带证据的处方点评结果",
  "use_cases": ["住院处方点评", "用药风险复核"],
  "input_summary": "支持文字、处方表或病例文件",
  "output_summary": "结构化点评、证据引用和可下载报告",
  "entry_shell": "chat | case_workspace",
  "status": "available | unavailable | maintenance",
  "readiness": {
    "can_run": true,
    "reason": null
  },
  "scope": "system | department | personal",
  "department_label": null,
  "last_updated_at": "..."
}
```

普通用户不应看到：

- Skill Code；
- Prompt；
- Compiled DSL；
- `agent_policy_json`；
- Tool Authority；
- Runtime Bundle；
- Evidence Convergence 私有配置。

### 4.2 AgentDetail

详情页在 AgentSummary 基础上增加：

- 适用对象和不适用场景；
- 示例输入；
- 必填输入和文件类型；
- 可选择的知识范围；
- 预期输出类型；
- 证据和审计说明；
- 最近更新时间；
- 当前可运行性和阻断原因。

详情页只展示必要的产品说明，不复制 Skill Studio。

## 5. 启动时版本解析

Agent 不永久指向“最新版本”而不留记录。

每次启动必须完成：

```text
Agent Key
  → resolve accessible published Skill
  → resolve active published Skill Version
  → validate lifecycle/readiness
  → freeze launch/runtime/method/knowledge snapshot
  → create existing Run
```

运行记录至少必须保留：

- Agent 产品键和展示名称快照；
- `skill_id`；
- `skill_version_id`；
- Skill Version Snapshot；
- `method_version`；
- `method_source_doc_id`；
- `method_compile_hash`；
- Launch Contract Snapshot；
- 有效知识范围或 KB Snapshot；
- Tool/Runtime 配置摘要或审计引用；
- 模型配置版本；
- Retrieval Trace 和 Evidence Citation。

Agent 更新后，历史 Run 继续读取当时的快照，不能用当前 Agent/Skill 文案覆盖历史事实。

## 6. 知识范围

### 6.1 来源

Agent 使用的知识来自现有机制：

- system KB；
- 当前 Department KB；
-当前用户 personal KB；
- Skill KB Binding；
- 本次 Session 上传或引用的文件。

### 6.2 有效范围

```text
Effective Knowledge
  = User Authorized Knowledge
    ∩ Department Boundary
    ∩ Skill/Agent Allowed Knowledge
    ∩ Launch Selection
```

Agent 配置只允许进一步限制范围，不允许扩大范围。

### 6.3 前端表达

普通用户看到：

- “使用系统知识”；
- “使用药学部知识”；
- “使用我的资料”；
- 本次已选择文件。

普通用户不需要看到 Chunk、向量库、Qdrant、Graph Domain 或 Retrieval 参数。

## 7. 工具、运行策略和输出约束

Agent 的工具和策略不在前端自由编辑。

它们继续由 Skill Version 中已有字段决定，例如：

- `runtime_mode`；
- `execution_protocol`；
- `runtime_adapter`；
- `agent_policy_json`；
- `tool_runtime_tools_json`；
- `launch_contract_json`；
- `entry_shell_policy`；
- `output_object_types_json`；
- `evidence_convergence_json`。

产品层的职责是把这些技术配置翻译为：

- 可接受的输入；
- 是否允许联网；
- 是否会运行代码；
- 预计步骤和超时提示；
- 可产生的输出；
- 对证据不足的处理方式。

普通用户不得在一次运行中临时扩大 Tool Authority。

## 8. Agent Workspace

Agent Workspace 是页面壳，不是数据库对象。

### 8.1 页面职责

- 保持 Session 上下文；
- 接收文字、文件和知识引用；
- 展示运行进度；
- 展示 Method/Workflow 的业务化执行步骤；
- 展示证据状态；
- 预览、保存和下载 Artifact；
- 回到历史 Run；
- 显示失败和阻断原因。

### 8.2 入口模式

Agent 根据现有 Entry Shell 使用两种壳：

#### Chat Shell

适合咨询、写作、研究和通用任务。

复用：

- `ChatView`；
- `ChatSessionSidebarNav`；
- 文件上传和资料引用；
- Run Progress；
- `RunHistoryDrawer`；
- `ArtifactPanel`。

#### Case Workspace

适合结构化病例、处方点评和病历质控。

复用：

- 现有统一 Skill Run 创建接口；
-病例/文件输入组件；
- Skill Run Detail；
- Findings、Evidence、Case Processing Inspector；
- 报告导出。

产品层统一名称和导航，但不强迫两种运行壳共享完全相同的 UI。

## 9. 执行时间线

时间线来自真实运行事件和轨迹，不由前端猜测。

建议展示的业务阶段：

```text
准备输入
解析文件
加载方法
选择知识范围
检索证据
执行分析/工作流
证据校验
生成结果
保存产物
```

不同运行类型只返回其实际支持的阶段。

状态：

- queued；
- running；
- success；
- failed；
- cancelled；
- blocked；
- insufficient_info；
- review_needed。

“证据不足”与“系统失败”必须区分：

- 证据不足：系统正常执行，但无法形成有证据的结论；
- blocked：规则要求阻断输出；
- failed：运行、工具、模型或文件处理失败。

## 10. Artifact 和证据

Agent 生成的产物继续存储在现有运行链路中。

Agent Workspace 使用统一 `ArtifactReference` 展示：

- 标题和类型；
- 来源 Run；
- 预览和下载能力；
- 证据状态；
- 生成时间；
- 可复现引用。

医疗产物必须能回到：

```text
Artifact
  → Run
  → Skill Version Snapshot
  → Method Version / Compile Hash
  → Evidence Citations / Retrieval Trace
```

没有证据的非 `insufficient_info` Finding 不能因为 Agent 页面包装而被显示为完成结果。

## 11. 生命周期

第一阶段 Agent 直接复用 Skill 生命周期：

```text
Skill draft       → 不进入普通用户 Agent 目录
Skill published   → 满足 readiness 后作为 Agent 可用
Skill archived    → Agent 停用，历史 Run 仍可读
Skill drift/error → Agent 显示不可用和具体原因
```

不新增独立 Agent Draft/Published/Archived 表状态。

产品层可以提供业务文案草稿，但正式可运行性必须以 Skill/Skill Version 发布状态为准。

## 12. 权限

Agent 权限直接复用现有身份和对象访问策略。

### Viewer

- 浏览允许访问的 Agent 和说明；
- 浏览有权查看的历史 Run 和 Artifact；
- 不发起新运行。

### Member

- 发起 Agent 运行；
- 上传文件和选择有权访问的知识；
- 查看自己的 Run；
- 保存或下载允许的 Artifact；
- 使用现有计划执行能力。

### Department Head

- 拥有 Member 能力；
- 按现有部门负责人规则查看部门运行、知识和统计；
- 不是新的 Role 或 Membership。

### Admin

- 跨部门管理；
- 管理 Skill/Method、知识库、用户、部门、模型和审计；
- 决定哪些已发布能力进入 Agent 目录；
- 查看内部技术配置。

## 13. 与 Default Agent Chat 的关系

当前代码已有隐藏的 Default Agent Chat，它是默认 Chat 的平台执行底座，具备 Tool Runtime、run-local task plan 和可选子 Skill 调用能力。

该对象与本设计中的业务 Agent 目录不是同一个概念：

- Default Agent 是系统内置运行底座；
- 业务 Agent 是用户选择的产品入口；
- 第一阶段业务 Agent 不继承 Default Agent 的无限泛化能力；
- Default Agent 的内部 task plan 不升级为通用 Task 领域对象；
- 若业务 Agent 未来使用 Default Agent Runtime Adapter，也必须固定 Tool Authority、Skill Version 和输出约束。

## 14. 何时新增 Agent 表

完成第一阶段真实使用验证后，只有出现以下需求才立项：

- 同一 Skill 需要多个业务 Agent 身份；
- Agent 独立审批和上下线；
- Agent 独立分发给部门；
- Agent 独立默认知识/输入模板无法合理表达在现有 Skill 产品元数据中；
- 需要确定性多 Skill 编排且现有 Workflow Skill 无法表达。

新增前必须给出：

- 无 Agent 表会导致的真实故障；
- Agent Version 与 Skill Version 的绑定方式；
- 历史 Run 的双重快照方案；
- 与权限、Knowledge、Run、Artifact 的非重复边界；
- 数据迁移和回滚方案。

没有这些证据，不新增实体。