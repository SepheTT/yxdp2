# Skill 与通用 Workflow 产品冻结合同

- 状态：`FROZEN_V2`
- 日期：2026-08-05
- 用户确认：2026-08-05，正式冻结
- 二次冻结：2026-08-06，纳入受控 Build Agent、Apply 前持续对话修改、既有通用 Skill 新版本创建及 `general_workflow_v1` 对话改图
- 当前阶段：已授权按本合同重新评审并在隔离 worktree 连续开发；不授权数据库 schema、commit、push、merge 或部署
- 目标用户：不理解 Runtime、Schema、脚本或节点变量的普通业务用户

## 1. 唯一目标

普通用户先明确选择“创建 Skill”或“创建 Workflow”，再用自然语言描述想实现的能力；系统生成对应的、可检查但尚未发布的草稿。用户能在 Apply 前持续对话修改草稿，也能从既有通用 Skill 或 `general_workflow_v1` 的指定版本发起对话修改；系统逐轮展示差异和验证结果，Apply 始终创建新的未发布版本，真实测试通过后再由用户明确发布。

本项目同时完成 Skill 创建闭环和通用 Workflow 基础闭环，但按独立里程碑实现和验收，不在一个不可拆分的大改动中混做。

## 2. 用户不需要理解的内容

普通用户不需要预先选择或填写：

- `runtime_mode` / `runtime_adapter`
- Skill 包格式与脚本目录
- Workflow 节点 JSON、变量表达式或版本冻结字段
- 知识库 chunk、receipt 或 citation token
- 模型凭据值和环境密钥值

入口用简短说明和示例帮助用户区分 `Skill` 与 `Workflow`，但不让模型替用户静默决定类型。选错时允许返回入口重新选择，不在草稿内部隐式转换类型。

## 3. 产品对象边界

### 3.1 Skill

Skill 是一项可独立运行、可版本化和复用的原子能力。Skill Draft 只包含所选 Runtime 真正需要的内容：

- 指令、输入输出契约与模型配置
- 必要时的脚本、工具和运行配置
- 知识库、普通参考文件、样例和数据源的绑定计划
- 非敏感环境变量要求和现有模型 Provider 凭据状态
- 草稿校验结果和真实预览入口

并非每个 Skill 都必须生成脚本；Prompt 型 Skill 不得为了“完整”而制造无用脚本。

第一阶段通用 Skill 入口只允许 Authoring Model 在现有、已接通的 `default` 与 `deep_agent` Runtime 中选择；`workflow` 只能从独立 Workflow 入口创建。`deep_agent` 复用现有无网络沙箱和代码执行能力，不授权新建 Runtime、外部网络或任意 secret 注入；需要这些新增能力时应阻断并说明配置不受支持。

### 3.2 Workflow

Workflow 是由基础节点和 Skill 节点组成的固定执行图。Skill 是 Workflow 的一种节点，不再是唯一可执行节点。

第一阶段只支持以下六种精确节点类型，不把“分类”解释成可继续扩展的节点集合：

1. `start_input`：声明文本、结构化字段和文件输入
2. `knowledge_retrieval`：从已授权、已绑定且可检索的知识源返回内容与来源 receipt
3. `llm`：按固定 Prompt 和平台模型路由处理上游输入
4. `skill`：调用一个当前用户可用的已发布 Skill，并冻结其版本
5. `condition`：对已存在的结构化字段执行确定性的 yes/no 条件
6. `output`：选择最终输出并携带已验证的来源信息

通用 `tool`、HTTP、Code、Loop、Agent 和人工审批节点均不在第一阶段；需要工具的复杂动作先通过已发布 Skill 复用，避免同时扩展 Tool Runtime 协议。

现有 `workflow_v1` 继续代表 Skill 编排流程并保持兼容；新的通用执行图使用独立版本标识。具体版本格式在技术合同阶段冻结，本合同不预设数据库迁移。

### 3.3 Agent

Agent 在运行时动态选择工具或 Skill，不等同于固定 Workflow。本项目不重做 Agent Runtime，只保证 Skill 和 Workflow 可被现有 Agent 能力发现或调用时不破坏既有契约。

## 4. 分离的创建入口

“创建能力”页面直接提供两个并列入口：

- `创建 Skill`：创建一项可以独立运行、复用和版本化的能力。
- `创建 Workflow`：把基础节点和现有 Skill 连接为固定的多步骤流程。

```text
选择创建 Skill 或 Workflow
→ 在对应入口描述想实现什么
→ 平台受控的 Authoring Model 生成草稿
→ 用户查看完整变更
→ Discard 或 Apply
→ Preview / Test
→ Publish
```

Authoring Model 不得默默继承最终 Skill/Workflow 的运行模型，而应使用平台 Model Registry 的 authoring task route。route 缺失、模型不可用或输出未通过结构校验时，不产生可 Apply 草稿并明确显示失败；不得用被禁模型或静默弱模型生成后直接发布。技术合同必须证明该 route 在已有非空 Registry 中也能被显式装配，且 authoring 调用点不会经过全局 fallback 静默降级；不得为了本项目改变其他 task 的全局模型回退语义。具体 task name、模型配置和少量固定 fixture 在技术合同中冻结，不开展大范围模型 benchmark。

## 4.1 草稿状态与副作用

第一阶段同时支持以下受控入口，且都只作用于 `general_flexible`：

1. 新建 Skill/Workflow，并在 Apply 前持续对话修改 generated 草稿。
2. 从一个未发布 Skill Version 发起修改，Apply 后创建新的未发布 Version，不原地覆盖基线。
3. 从一个已发布 Skill Version 发起修改，Apply 后创建新的未发布 Version，当前发布版本保持活动。
4. 从 `general_workflow_v1` 的未发布或已发布 Version 发起对话改图，Apply 后创建新的未发布 Workflow Version。

`medical_strict`、旧 `workflow_v1` 与现有手工编辑器保持原路径；本项目不为它们增加自然语言修改。

```text
generated
→ discarded（结束，无业务对象）

generated
→ applied_unpublished
→ tested
→ published
```

- `Build/generated`：只允许保存在 authoring session / 临时草稿载荷和必要审计中；不得创建 `skills`、`skill_versions`、资源绑定或发布版本。
- 每个 revise session 必须冻结 `base_skill_id/base_version_id/base_snapshot_hash`；模型只修改候选副本，Host 校验通过后才以 CAS 提交新 draft revision。
- 某轮修改或校验失败时保留上一有效 revision；用户可查看本轮 Diff 并撤销最近一次有效修改。
- `Discard`：仅作用于未 Apply 的 generated 草稿；关闭草稿，不留下 Skill/Version/Binding。
- `Apply`：新建场景创建 Skill/Workflow 业务对象与未发布 Version；修改场景只创建新的未发布 Version。任何场景都不得原地改写基线 Version 或自动发布。
- `Preview/Test`：只运行已 Apply 的未发布版本，不自动发布。
- `Publish`：只有用户明确操作且所有 gate 通过后才发布。
- canonical write owner 的归并只适用于本项目的 `general_flexible` 通用 authoring。技术合同必须在通用创建路径中确定一个 canonical write owner，其他通用入口只能迁移到该 owner 或保留为明确的 legacy 路径，不得继续产生第三套写语义。`medical_strict` Product Registry 是独立的在役临床创建 owner，按第 8 节保持原状，不迁移、不标记为 legacy，也不纳入本次归并。

## 5. 资源、环境与证据边界

### 5.1 文件和知识库

- 新建草稿必须展示文件和知识库的绑定计划及变化。
- Skill/Workflow 保存 `file_id`、`doc_id`、`kb_id`、角色、版本策略和权限/索引状态等引用，不复制整套知识库原文或切片进入包。
- 小型、稳定、属于执行体的模板或资产可以进入 Skill 包；用户文档和可变知识库保留为外部资源绑定。
- 当前 `skill_kb_bindings` 与数据表资源是 `skill_id` 级，不是 Version 级。在“不改 DB schema”边界下，revise session 只能继承并只读展示既有 Skill/Workflow 的资源绑定，不允许新增、删除或改变角色；否则会同时改变当前 published Version 的运行行为。需要不同资源时 Now 选择新建对象，版本级资源绑定进入 Later。

### 5.2 环境变量和密钥

- 草稿可以包含非敏感变量名称、用途、必填性和默认值。
- 草稿只显示由服务端派生并随草稿返回的现有模型 Provider 凭据“已连接 / 缺失”布尔状态；不得为此向普通用户开放 Model Registry 的 admin 端点、Provider 清单或凭据元数据。
- 密钥实际值不得进入草稿、版本快照、差异视图、日志或 Skill 包。
- 第一阶段不新增任意 Skill/Workflow 的通用 secret-reference 存储或运行时注入。需要任意外部密钥的 Tool、HTTP、Code 等能力与通用 secret reference 一并进入 Later。

### 5.3 引用和证据

- 只有答案实际使用知识库或绑定文档内容时才展示来源引用。
- LLM 自身生成但没有知识来源的内容不伪造 KB 引用。
- 知识检索节点产出的来源 receipt 必须由 host-owned 执行层铸造，能沿 Workflow 向下游传递，并由统一输出层展示。技术合同必须点名铸造点和合法的 `runtime_owner`（复用现有 owner 或做最小枚举扩展），证明通过现有冻结 validator；模型不得自行制造 receipt。
- 现有临床 finding 证据门禁、`DocumentGroundedAnswer` 及各 Runtime 的既有证据验证器不在本项目中重写或合并。

## 6. UI 产品合同

### 6.1 普通用户默认界面

- Skill 与 Workflow 分别有明确入口；进入后默认展示对应的自然语言 Build 面板和易读变更摘要。
- 第 3 步固定为“构建与确认”：左侧持续对话，右侧同步展示当前 Skill 配置或 Workflow 图、基线版本、draft revision、本轮 Diff 与验证状态。
- 已有通用 Skill 编辑器和 `general_workflow_v1` 画布提供“用对话修改”入口；进入后先创建临时 authoring session，不直接写 Version。
- 对话修改失败不得污染上一有效 revision；UI 必须明确显示“本轮未应用”。修改既有对象时主操作文案为“应用更改”，并说明“将创建新的未发布版本，不影响当前发布版本”。
- Skill 草稿按“逻辑 / 文件与知识 / 环境与凭据 / 验证”分组。
- Workflow 草稿默认展示简单步骤视图；画布作为高级编辑入口。
- 所有草稿都使用 `Discard / Apply / Preview or Test / Publish` 的一致状态语义。
- UI 阶段统一冻结中文主文案“放弃草稿 / 应用草稿 / 预览或测试 / 发布”；英文仅作为内部状态 key 和对照 Dify 的说明，不直接混入最终主操作文案。
- UI IA 可以决定双入口位于现有“创建能力”页之上还是作为其一级选择，但不得移除、改写或用通用入口覆盖现有临床 `ProductTypeSelector`；选择“创建 Skill”后仍须保留临床结构化 Method 与通用 Skill 的清晰分流。

### 6.2 高级 Workflow 画布

- 复用 yxdp2 现有画布、节点选择、属性面板、草稿、版本和运行轨迹能力。
- 参考 Dify 的添加节点、节点配置、变量选择、单节点测试和运行定位交互。
- 使用 yxdp2 现有设计系统重新表达，不复制 Dify 前端组件、品牌或受保护外观。
- UI 必须在开发前冻结可复现的信息架构、布局、状态和主文案；当前隔离 worktree 不存在此前低保真二进制，因此它们不作为不可复现的像素 gate。开发后按 UI 合同的基线 ID 与状态清单生成真实浏览器截图验收。
- 信息架构冻结后必须完成一次只读技术可行性核对，关闭 Draft lifecycle/canonical owner、六节点 contract 与新版本分派、receipt 铸造/传播/合法 owner、`workflow_v1` compatibility、authoring route fail-closed 五项。

## 7. Dify Adopt / Adapt / Reject 矩阵

| Dify 能力 | 决策 | yxdp2 边界 |
|---|---|---|
| 自然语言生成草稿 | Adapt | 采用生成未应用草稿的行为，但使用 yxdp2 受控 authoring route、Runtime 边界和六节点目录，不直接发布 |
| 对话式 Build Agent | Adapt | 复用 yxdp2 现有 Skill Studio Function Calling 外壳，工具只写临时草稿，不引入 Dify CLI、Agent Soul 或实时业务文件副作用 |
| 持续对话修改配置与图 | Adapt | Skill 使用受控草稿工具；Workflow 使用确定性图编辑工具；每轮先验证再提交 revision |
| 草稿变更与 Apply/Discard | Adopt | Skill 与 Workflow 使用一致语义 |
| Test/Preview 后 Publish | Adopt | 接 yxdp2 真实 Runtime 与发布 gate |
| Workflow 画布和右侧节点配置 | Adapt | 复用现有 yxdp2 `@xyflow/react` 画布 |
| 节点注册/工厂模式 | Adapt | 只实现六种已冻结节点，接现有 yxdp2 owner |
| 知识检索节点 | Adapt | 保留 ACL、receipt、citation 和 Evidence 约束 |
| 环境变量与 secret reference | Adapt | Now 只采用非敏感环境声明和现有模型 Provider 凭据状态；通用 secret reference 进入 Later |
| Dify 前端源码和像素级外观 | Reject | 许可证、耦合和产品风格均不适合直接融合 |
| Dify 完整节点目录 | Reject | Tool、HTTP、Code、Loop、Agent、协作等不进入 Now |
| Dify Workflow 后端整套引擎 | Reject | 不引入 Graphon/Flask 运行体系 |
| 多租户、插件市场、协作编辑 | Reject | 不属于当前私有单组织目标 |

## 8. 当前平台事实与复用结论

以下为 2026-08-05 现场事实，技术计划前必须再次核对：

- 本地 backend `/health` 正常，`GET /api/v1/skill-platform/products` 返回 11 个产品项，其中 supported/pilot/planned 状态并存。
- Product Registry 已有产品列表、dry-run 和 draft API：`backend/app/api/v1/skill_platform.py`。
- 当前 Runtime Adapter allowlist 已包含 `prompt`、`tool_runtime`、`deep_agent`、`workflow` 和临床 Runtime：`backend/app/schemas/skills.py`。
- 当前 Skill Studio 已能建议 `default/deep_agent/workflow`，但 workflow 创建只生成 Start→End 空壳：`backend/app/api/v1/skill_studio.py`。
- 当前 Skill Studio 已有 stateless `useChat` + 最多六轮 Function Calling 与 propose/confirm/preview 门禁；它是 Skill Build Agent 的最短复用入口，不把执行用 deep-agent Runtime改造成 authoring Runtime。
- 当前 Skill/Workflow 手工编辑保存都会创建新的未发布 Version，可直接承接 revise Apply 的版本语义；不得新增原地更新 Version 的旁路。
- 当前 `workflow_v1` 只允许 `start/end/condition/skill`：`backend/app/services/workflow_service.py`。
- 当前 Workflow 执行器运行冻结的子 Skill；它不是 Dify 类型的通用节点运行时：`backend/app/services/general_task_service.py`。
- 当前文件角色已有 `reference/sample/data_source` 绑定路径，可作为草稿资源计划的复用 owner。
- 现有 authoring templates 和知识引用演示包可用于合同测试，但样例不定义新平台架构。

库存结论：扩展现有创建入口、资源绑定、Workflow 画布、版本与发布能力；新增受限的通用节点执行能力；不平行再造第二套创建平台或画布。当前 Product Registry 继续服务临床 Product/Method 创建；本项目 Now 只改造 `general_flexible` 的通用 Skill/Workflow authoring。临床 Product Registry/Method Studio 只允许复用共享 UI shell 或底层草稿基础设施，不改变临床 facts contract、Method Bundle、人工校核和发布 gate。

## 9. Now / Later / Not needed

### Now

- Skill Draft 的生成、完整配置展示、Discard/Apply、Preview、Publish 闭环；通用 Skill authoring 只生成现有 `default/deep_agent`，不再把 `workflow` 混入 Skill 入口
- Apply 前持续对话修改新建 Skill/Workflow generated 草稿，逐轮 Diff、验证、撤销与失败保留上一有效 revision
- 从既有 `general_flexible` Skill 的未发布或已发布 Version 发起对话修改，Apply 始终创建新的未发布 Version
- 从既有 `general_workflow_v1` Version 发起对话改图；画布与对话同步，Apply 始终创建新的未发布 Version
- 新建草稿包含文件、知识库、非敏感环境声明和现有模型 Provider 凭据状态；revise 草稿的 skill-level 资源绑定只读继承
- 通用 Workflow 六种精确节点及其真实执行
- 自然语言生成可运行的 Workflow 草稿，不再只生成空壳
- 知识来源从检索节点传播到最终输出
- 分离的 Skill / Workflow 创建入口和经确认的 UI
- `workflow_v1` 与现有 Skill 运行回归保护

### Later

- Tool、HTTP、Code、Loop/Iteration、Agent、人工审批等更多节点
- 任意 Skill/Workflow 的通用 secret reference、ACL、加密、遮蔽、审计和运行时注入
- Skill/Workflow 的 Version 级知识库、文件和数据表绑定 schema 与迁移
- 旧 `workflow_v1`、`medical_strict` 与其他专用 Product 的自然语言修改
- 多人协作编辑、评论和在线光标
- Workflow 模板市场和插件生态
- 嵌套 Workflow、并行容器和复杂错误策略
- 移动端高级画布编辑

### Not needed

- 复制 Dify 前端或引入 Dify Workflow 引擎
- 重写全局 RAG、调整全局检索参数或迁移主知识库
- 合并现有多个证据验证器为一个万能 gate
- 修改临床 finding 的证据门禁
- 重做 Default Agent / deep-agent Runtime
- 为本项目新建通用多租户、Task/Run/Artifact 或密钥管理平台

## 10. 必须通过的产品验收场景

### A. Skill 创建闭环

用户描述一个需要绑定指南知识库的问答/点评能力并上传参考文件：

1. 系统生成未发布 Skill Draft。
2. 草稿展示实际生成的逻辑、输入输出、文件/知识角色和环境要求。
3. 用户 Discard 后不产生已发布版本或资源副作用。
4. 用户 Apply 后可以 Preview/Test。
5. 测试答案实际使用知识库时显示正确来源；未使用时不显示伪引用。
6. 用户明确 Publish 后才产生可运行发布版本。

### B. Workflow 创建闭环

用户描述“读取输入或文件，检索指定知识库，由 LLM 生成带来源答案并输出”：

1. 系统生成包含真实基础节点和连线的未发布 Workflow Draft。
2. 简单步骤视图可读，用户可进入画布检查节点配置。
3. 缺失资源、权限、索引或环境配置时，在 Apply/Test 前明确阻断对应动作。
4. Test 运行真实节点链路，运行轨迹可定位到节点。
5. 检索 receipt 能到达最终输出并正确展示引用。
6. Publish 后再次运行结果与冻结版本一致。

### C. 兼容与视觉

1. 现有 `workflow_v1` Skill 编排流程仍能查看、验证、发布和运行。
2. 现有 Skill、临床 Method 和 Default Agent 路径无行为回归。
3. UI 按冻结 IA 的七个基线 ID 在约定视口下完成真实截图验收；空白、加载、错误、缺权限和缺配置状态都有明确设计。
4. Build 和运行均有明确上限、可取消并记录必要审计；具体超时、节点数和运行预算由技术合同依据现有 Runtime 冻结，不新建调度平台。

### D. Skill 持续对话与版本闭环

1. generated Skill 草稿可通过至少两轮自然语言做局部修改；未要求修改的字段和文件保持不变。
2. 校验失败的候选不覆盖上一有效 revision；撤销恢复到上一有效 revision。
3. 从未发布和已发布 Skill Version 发起修改时，Apply 均创建新的未发布 Version；原 Version 内容不变，已发布基线继续活动。
4. Apply 前若精确基线 Version 不存在、不可访问或规范化快照变化，阻断并要求重新载入基线；同一 Skill 产生其他新 Version 不改变本 session 明确选择的不可变基线，不自动覆盖或静默 rebase。

### E. Workflow 对话改图闭环

1. `general_workflow_v1` generated/既有 Version 都可通过自然语言新增、更新、删除、连接和重连冻结六节点。
2. 每轮在候选图上运行完整 validator；非法环、缺分支、悬空引用或非法节点不产生新 revision。
3. 画布高亮本轮节点/边 Diff；撤销恢复上一有效图；Apply 创建新的未发布 Workflow Version。
4. 旧 `workflow_v1` 不出现该入口且行为无回归。

## 11. 变更控制和停止条件

- 新增六种之外的节点、数据库 schema、基础设施、全局模型/检索策略或证据门禁变更，均属于范围增长，必须说明当前验收为何无法完成并重新获得用户批准。
- Review 只能用当前验收失败、当前改动回归或安全/数据一致性问题阻止关闭；新优化进入 Later。
- 连续三次修正仍未改善同一验收目标时停止修补，重新检查根因和合同。
- A、B、C 全部通过且无当前范围 P0/P1 时停止开发，不继续做美化或未来节点。

## 12. 冻结记录

用户于 2026-08-05 确认以下四项正式冻结：

1. “创建能力”页面直接提供“创建 Skill”和“创建 Workflow”两个入口，由用户选择，不由模型静默判型。
2. Workflow 第一阶段只包含六种精确节点，现有 Skill 编排保留兼容但不再作为产品总名称。
3. Dify 只作为行为和结构参考，不直接融合其前端或整套后端引擎。
4. Skill 与 Workflow 最终都完成，但按照 Skill 闭环 → Workflow 闭环 → “创建能力”双入口整合的顺序连续实施。

用户于 2026-08-06 二次冻结以下增量：

5. Skill 采用受控 Build Agent；复用 Skill Studio 对话/工具外壳，不复用执行用 deep-agent Runtime，不引入 Dify CLI/Workspace。
6. 新建 generated 草稿、未发布 Skill、已发布 Skill 和 `general_workflow_v1` 均支持持续对话修改；既有对象 Apply 始终创建新未发布 Version。
7. Workflow 初次生成采用 Planner/Node Builder，持续修改采用确定性图编辑工具，二者不抽成万能生成框架。
8. 方案重新评审通过后可在既有隔离 worktree 连续开发；commit、push、merge 和部署仍需独立授权。
