# yxdp2 v2.1 Agent 产品层设计

## 1. 最终结论

Agent 是业务用户看到和使用的产品视图，不是新的领域实体、Runtime 或编排器。

已经确认：

- 一个 Agent 对应一个 Published Skill；
- Agent 不需要独立于 Skill 的审批、发布、停用和版本生命周期；
- 多能力确定性编排由现有 Workflow Skill 表达；
- 不新增 `agents`、`agent_versions`、`agent_skills` 表；
- Agent 产品层不得绕过 Skill Version、Method、Evidence、权限和审计。

关系：

```text
Agent Product Projection
  ↔ one Published Skill
       └── one resolved Published Skill Version per launch
             └── Existing Runtime / Workflow / Evidence Chain
```

## 2. 用户为什么选择 Agent

普通用户选择 Agent，而不是直接运行技术型 Skill，是因为 Agent 用业务语言说明：

- 能解决什么问题；
- 适用和不适用场景；
- 需要输入什么文字或文件；
- 使用哪些系统、部门或个人知识；
- 会产生什么结果；
- 当前是否可运行；
- 结果是否有证据、能否下载、能否追溯。

Skill/Skill Version 继续负责：

- 如何执行；
- 使用哪个 Method；
- 使用哪些工具；
- 采用什么 Runtime/Workflow；
- 如何约束证据；
- 输出满足什么 Schema 和 Artifact Contract。

## 3. Agent 一对一投影

### 3.1 数据来源

Agent 第一阶段以及当前架构长期形态均由以下对象投影：

```text
skills
+ resolved published skill_versions
+ launch_contract_json
+ entry_shell_policy
+ output_object_types_json
+ skill_kb_bindings
+ product-facing metadata
+ current user access and readiness
```

不写入 Agent 主数据。

### 3.2 稳定标识

```text
agent_key ↔ skill_id
```

对外 API 使用 `agent_key` 作为产品语义字段，但必须保留 `underlying_skill_id`，确保运行、审计和管理能够回到真实 Skill。

### 3.3 生命周期

```text
Skill draft       → 不进入 Agent 目录
Skill published   → readiness 通过后 Agent 可用
Skill archived    → Agent 停用，历史 Run 仍可读
Skill drift/error → Agent 不可用并显示真实原因
```

不存在独立 Agent Draft、Published、Disabled 或 Version。

## 4. 多能力编排

Agent 层不允许自由组合多个 Skill。

需要多个能力时，必须创建或使用一个正式 Workflow Skill：

```text
Workflow Skill
 └── versioned deterministic orchestration
      ├── fixed child capabilities/tools
      ├── fixed inputs
      ├── fixed execution order/conditions
      ├── fixed Method and Evidence policy
      └── fixed output contract
```

这样可以继续获得：

- Skill Version 快照；
- 发布和回滚；
- Method Version；
- Evidence Gate；
- Tool Authority；
- 审计和可复现性。

禁止：

- `agent_skills` 动态关系；
- 用户在运行时任意勾选多个 Skill；
- Agent 自主发现并无限调用 Skill；
- Agent 之间相互委派；
- Agent Team、Agent Network 或 Agent 社交模型。

## 5. AgentSummary

Agent 列表页使用业务化 DTO：

```json
{
  "agent_key": "<stable key mapped to skill_id>",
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
  "last_updated_at": "...",
  "underlying_skill_id": "..."
}
```

普通用户不看到：

- Skill Code；
- Prompt；
- Compiled DSL；
- `agent_policy_json`；
- Tool Authority；
- Runtime Bundle；
- Evidence Convergence 私有配置。

## 6. AgentDetail

详情页增加：

- 适用对象和不适用场景；
- 示例输入；
- 必填输入和支持文件类型；
- 可选择的知识范围；
- 输出类型；
- 证据和审计说明；
- 当前可运行性和阻断原因；
- 最近更新时间；
- 最近运行入口。

Admin 可以看到“在管理中心查看底层 Skill”的入口，普通用户不显示 Skill 编辑入口。

## 7. 启动时版本解析

每次启动必须：

```text
Agent Key
 → resolve accessible Published Skill
 → resolve active Published Skill Version
 → validate lifecycle and readiness
 → freeze launch/runtime/method/knowledge snapshot
 → create existing Chat or Skill Run
```

运行记录至少保存或可追溯：

- Agent Key 和展示名称快照；
- `skill_id`；
- `skill_version_id`；
- Skill Version Snapshot；
- `method_version`；
- `method_source_doc_id`；
- `method_compile_hash`；
- Launch Contract Snapshot；
- 有效知识范围或 KB Snapshot；
- Runtime/Tool 配置审计引用；
- 模型配置版本；
- Retrieval Trace；
- Evidence Citation。

Skill 更新后，历史 Run 继续使用当时快照，不能用当前文案或版本覆盖历史事实。

## 8. 知识范围

Agent 使用现有知识机制：

- system KB；
- 当前 Department KB；
- 当前用户 personal KB；
- Skill KB Binding；
- 当前 Session 上传或引用文件。

有效范围：

```text
User Authorized Knowledge
∩ Department Boundary
∩ Skill Allowed Knowledge
∩ Current Launch Selection
```

Agent 只能缩小范围，不能扩大用户原本无权访问的范围。

普通用户看到：

- 使用系统知识；
- 使用当前部门知识；
- 使用我的资料；
- 本次已选择文件。

不展示 Chunk、向量库、Qdrant、Graph Domain 或 Retrieval 参数。

## 9. 工具、运行策略和输出约束

工具和策略继续由 Skill Version 决定：

- `runtime_mode`；
- `execution_protocol`；
- `runtime_adapter`；
- `agent_policy_json`；
- `tool_runtime_tools_json`；
- `launch_contract_json`；
- `entry_shell_policy`；
- `output_object_types_json`；
- `evidence_convergence_json`。

产品层只把技术配置翻译为：

- 可接受输入；
- 是否允许联网；
- 是否会运行代码；
- 预计步骤和超时；
- 输出类型；
- 证据不足时的处理方式。

普通用户不得在一次运行中扩大 Tool Authority。

## 10. Agent Workspace

Agent Workspace 是页面壳，不是数据对象。

职责：

- 保持 Session 上下文；
- 接收文字、文件和知识引用；
- 展示运行进度和真实事件；
- 展示业务化 Method/Workflow 步骤；
- 展示证据状态；
- 预览、保存和下载 Artifact；
- 回到历史 Run；
- 显示失败、阻断和证据不足原因。

### 10.1 Chat Shell

适合咨询、写作、研究和通用任务。

复用：

- `ChatView`；
- `ChatSessionSidebarNav`；
- 文件上传和资料引用；
- Run Progress；
- `RunHistoryDrawer`；
- `ArtifactPanel`。

### 10.2 Case Workspace

适合病例、处方点评和病历质控。

复用：

- `/skill-runs` 创建和详情；
- 病例/文件输入；
- Findings；
- Evidence；
- Case Processing Inspector；
- 报告导出。

两种壳统一产品语言和导航，但不强行共享完全相同的 UI。

## 11. 执行时间线

时间线必须来自真实事件和轨迹。

可展示业务阶段：

```text
准备输入
解析文件
加载方法
选择知识范围
检索证据
执行分析/Workflow
证据校验
生成结果
保存产物
```

只返回底层实际支持的阶段。

状态必须区分：

- queued；
- running；
- success；
- failed；
- cancelled；
- blocked；
- insufficient_info；
- review_needed。

其中：

- `failed`：系统、模型、工具或文件处理失败；
- `blocked`：规则或证据门禁阻断；
- `insufficient_info`：运行正常但信息/证据不足；
- `review_needed`：已有结果但需人工复核。

## 12. Artifact 和证据

产物继续存储于现有运行链路。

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

非 `insufficient_info` 的 Finding 没有证据时不能显示为正常完成。

## 13. 权限

Agent 权限直接复用现有身份和对象访问策略。

### Viewer

- 浏览允许访问的 Agent 和说明；
- 查看有权访问的历史 Run 和 Artifact；
- 不发起新运行。

### Member

- 发起 Agent 运行；
- 上传文件并选择有权访问的知识；
- 查看自己的 Run；
- 保存和下载允许的 Artifact；
- 使用现有 Scheduled Task。

### Department Head

- 拥有 Member 能力；
- 按现有部门负责人规则查看部门运行、知识和统计。

### Admin

- 跨部门管理；
- 管理 Skill/Method、知识库、用户、部门、模型和审计；
- 控制哪些 Published Skill 对普通用户可见；
- 查看内部技术配置。

## 14. 与 Default Agent Chat 的关系

当前隐藏 Default Agent Chat 是系统内置运行底座，不等于业务 Agent 目录。

- Default Agent 可拥有受控 Tool Runtime 和 run-local task plan；
- 业务 Agent 仍一对一对应 Published Skill；
- Default Agent 的内部 task plan 不升级为通用 Task；
- 业务 Agent 即使使用 Default Agent Runtime Adapter，也必须固定 Skill Version、Tool Authority、输入和输出约束。

## 15. 硬边界

实现中不得：

- 新增 Agent 主表或独立生命周期；
- 建立一个 Skill 对多个 Agent 的映射；
- 建立 Agent 到多个 Skill 的动态关系；
- 把 Workflow 编排迁移到 Agent 层；
- 绕过 Skill Version 快照；
- 放宽知识、工具或部门权限；
- 丢失 Method、Evidence 或 Audit。

若未来业务前提发生根本变化，必须重新提交架构 RFC，不能由实现任务自行扩张。