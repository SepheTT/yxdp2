# 多租户 Skill + 知识库 + 市场化能力改造总方案（面向 yxdp2）

> 日期：2026-02-28  
> 作者：Codex（供 Claude 继续评审与实施）  
> 目标：在不破坏现有医疗点评核心质量的前提下，升级为“可分类执行、可共享安装、可灵活绑定知识库”的统一 Skill 平台。

---

## 0. 阅读约定（防歧义，强制执行）

为避免实现偏差，本文中的关键词含义固定如下：

1. `必须`：本期必须实现，属于验收条件。  
2. `应`：推荐实现，若不实现需在评审中给出替代方案。  
3. `可选`：后续扩展项，本期可不做，不影响本期验收。  
4. `本期不做`：明确排除在当前开发范围之外。  
5. `红线/禁止`：绝对不能做，违背则视为方案错误。  
6. 所有“红线/禁止”条目优先级高于其他任何建议条目。  
7. 本文不包含“用 deer-flow 替换医疗主流程”这类可执行建议；相关描述仅会出现在红线区用于禁止。  

---

## 1. 目标定义（最终产品形态）

本次改造的产品目标是：

1. 一个统一的 Skill 平台，支持多种 Skill 类型与执行模式。  
2. 用户可在创建 Skill 时选择类别，系统按类别走不同执行流程。  
3. 医疗类 Skill 走证据约束的严格流程；普通类 Skill 走灵活流程。  
4. 用户可从外部公开市场、系统内部共享市场安装 Skill。  
5. 用户创建的 Skill 可共享给其他用户安装使用。  
6. 知识库管理更灵活：上传即绑定、从已有库选择绑定、跨来源绑定。  
7. 全过程可审计、可回滚、可逐步灰度上线。

---

## 2. 核心设计原则（必须坚持）

1. 医疗质量优先：医疗链路的证据门控、审计、可复现不能退化。  
2. 统一资产模型：Skill/KB/安装实例必须有统一元数据与权限语义。  
3. 执行与资产解耦：Skill 是资产，执行由 `execution_profile` 路由。  
4. 最小风险演进：先扩模型与路由，不先重写主流程。  
5. 外部生态“选择性融合”：吸收 deer-flow 的包装/安装能力，不替换医疗核心引擎。  

---

## 3. 顶层架构（目标态）

### 3.1 分层

1. `Skill Registry`（统一技能资产层）  
2. `KB Registry`（统一知识资产层）  
3. `Profile Router`（执行路由层）  
4. `Medical Engine`（现有证据约束点评引擎）  
5. `General Engine`（通用 Agent/Workflow 引擎）  
6. `Marketplace`（发布、分发、安装、版本治理）  

### 3.2 执行路由

1. `execution_profile=medical_strict`  
2. `execution_profile=general_flexible`  
3. `execution_profile=mixed`（可选；仅后续扩展；本期不做）  

---

## 4. Skill 分类与运行语义

### 4.1 分类（本期范围）

1. `medical`：医疗点评/规则类（高约束）  
2. `general`：通用工作流类（中约束）  
3. `template`：仅模板类（低约束；可选；本期不做）  

### 4.2 执行策略（系统内部）

1. `medical` -> `medical_strict`  
2. `general` -> `general_flexible`  
3. `template` -> `general_flexible`（仅后续扩展时启用；本期不做）  

---

## 5. 数据模型改造（DB 方案）

以下为本期最小必要字段改造（必须落地）。字段名可按现有命名规范微调，但语义不可缺失。

### 5.1 `skills` 新增字段

1. `owner_id`：Skill 归属用户（系统官方可用 `system`）  
2. `visibility`：`private | org | public | system`  
3. `skill_category`：`medical | general | template`  
4. `execution_profile`：`medical_strict | general_flexible | mixed`  
5. `source_type`：`local | internal_market | external_market | admin_seed`  
6. `source_uri`：外部来源地址/包地址（可空）  
7. `trust_level`：`trusted | restricted | untrusted`  
8. `is_verified`：是否平台审核通过  

### 5.2 `skill_versions` 新增字段

1. `pack_format`：`native_json | skill_md_package | hybrid`  
2. `compatibility`：兼容能力声明（模型、工具、最小平台版本）  
3. `release_channel`：`alpha | beta | stable`  
4. `signature`：包签名/摘要（可选；本期不做）  

### 5.3 `kb_documents` 新增字段

1. `owner_id`  
2. `visibility`：`private | org | public | system`  
3. `source_type`：`upload | imported | system_seed`  
4. `trust_level`：`trusted | restricted | untrusted`  
5. `domain_tags`：如 `stroke`, `infectious`, `cardio`  

### 5.4 `skill_kb_bindings` 新增字段

1. `binding_source`：`upload_now | select_existing | auto_recommend`  
2. `binding_scope`：`owner | org | public | system`  
3. `enabled`：绑定是否生效  
4. `priority`：同 skill 多 KB 的优先级  
5. `snapshot_policy`：运行时快照策略（默认开启）  

### 5.5 新表：`skill_market_listings`

1. `listing_id`  
2. `skill_id`, `version_id`  
3. `publisher_id`  
4. `market_scope`：`internal | external_mirror`  
5. `status`：`draft | pending_review | approved | rejected | archived`  
6. `install_count`, `rating`（后续增强；本期不做）  

### 5.6 新表：`skill_installs`

1. `install_id`  
2. `tenant_user_id`（安装者）  
3. `source_listing_id` / `source_uri`  
4. `installed_skill_id`, `installed_version_id`  
5. `pin_version`（锁版本）  
6. `installed_at`, `updated_at`  

### 5.7 新表：`run_snapshots`（推荐）

1. `run_id`  
2. `skill_snapshot_json`（skill/version/hash）  
3. `kb_snapshot_json`（doc ids/version/hash）  
4. `engine_profile`  
5. `policy_flags`  

---

## 6. 权限与可见性模型

### 6.1 访问规则

1. `private`：仅 owner 可见可用。  
2. `org`：同组织可见可安装。  
3. `public`：全平台可见可安装。  
4. `system`：管理员维护，默认全员可见。  

### 6.2 操作权限矩阵（最小版）

1. 普通用户：创建私有 skill、发布到内部市场（需审核）、上传私有 KB。  
2. 组织管理员：审批组织内共享、管理组织 KB。  
3. 平台管理员：管理 system skill/KB、审核外部导入。  

---

## 7. 知识库管理改造方案

### 7.1 绑定入口（前端必须同时支持）

1. `上传并绑定`：用户上传文献后直接绑定当前 skill。  
2. `从现有库选择`：从“我的 KB / 组织 KB / 系统 KB”筛选绑定。  

### 7.2 检索边界

1. `medical_strict` 仅允许 `trusted` 且有权限的 KB。  
2. `general_flexible` 可使用 `restricted/untrusted`，但需风险标记。  
3. 运行前做 `KB preflight`：绑定数量、索引就绪、权限一致性。  

### 7.3 运行时快照

每次 run 固化 skill+kb 快照，支持复盘和结果可重现。

---

## 8. Skill 市场与安装体系

### 8.1 来源类型

1. 内部市场：本系统用户与管理员共享。  
2. 外部公开市场：互联网 skill 源（镜像/代理导入，不直接信任）。  

### 8.2 包格式与适配

1. 支持 `.skill` 包（含 `SKILL.md` + `manifest` + assets/references/scripts）。  
2. 提供 `adapter`：deer-flow 风格 Skill 仅映射为 `general`。  
3. 医疗类外部 Skill 必须补齐结构化规则并通过医疗校验后，才允许标记为 `medical`。  

### 8.3 安装流程（统一）

1. 拉取包 -> 校验 manifest -> 安全检查 -> 解析元数据。  
2. 生成平台内部 skill 记录与版本。  
3. 建立 `skill_installs` 记录。  
4. 默认禁用高风险工具权限。  

### 8.4 安全检查

1. 路径穿越、恶意脚本、超限依赖检查。  
2. 工具权限白名单（按 profile）。  
3. 外部来源默认 `untrusted`。  

---

## 9. 双执行引擎详细方案

### 9.1 Medical Engine（保留现有链路）

1. 继续使用当前 LangGraph 医疗流程。  
2. 保留证据检索、绑定、门控、`insufficient/blocked` 机制。  
3. 保留运行审计与 P0/P1 guardrails。  
4. 新增：按 skill owner/visibility 过滤可用 KB。

### 9.2 General Engine（新增）

1. 面向通用任务执行（工具编排 + LLM + 可选子任务）。  
2. 支持 deer-flow 风格 skill 的 progressive loading。  
3. 不强制医疗证据门控，但保留可观测与审计。  
4. `general` 引擎仅用于 `general` profile，禁止用于 `medical` profile。  

### 9.3 Router（新增关键节点）

1. 根据 `execution_profile` 决定进入哪个 engine。  
2. profile 缺失时按 `skill_category` 推断。  
3. profile 不合法时 fail fast + 审计警告。  

---

## 10. API 改造清单（本期必须）

### 10.1 Skill API

1. `POST /api/v1/skills`：新增 `skill_category`, `execution_profile`, `visibility`。  
2. `POST /api/v1/skills/import`：支持 `.skill` 包导入。  
3. `POST /api/v1/skills/{id}/publish`：支持发布到内部市场。  
4. `POST /api/v1/skills/install`：支持内部/外部来源安装。  
5. `GET /api/v1/market/skills`：市场检索。  
6. `POST /api/v1/market/skills/{listing_id}/install`：一键安装。  

### 10.2 KB API

1. `POST /api/v1/kb/upload-and-bind`：上传并绑定。  
2. `POST /api/v1/skills/{id}/kb/bind-existing`：从已有 KB 绑定。  
3. `GET /api/v1/kb/selectable`：按权限返回可选 KB 列表。  
4. `PATCH /api/v1/skills/{id}/kb/bindings/{binding_id}`：启停/优先级。  

### 10.3 Review API

1. `POST /api/v1/reviews`：记录 profile 路由信息。  
2. 运行输出增加：`engine_profile`, `skill_snapshot`, `kb_snapshot`。  

---

## 11. 前端改造清单（本期必须）

### 11.1 Skill 创建/编辑

1. 新增字段：类别、执行模式、可见性、共享范围。  
2. 显示来源：本地/内部市场/外部导入。  

### 11.2 Skill 市场

1. 市场列表页（内部 + 外部镜像源分区）。  
2. 详情页（版本、权限、依赖、评分、安装量）。  
3. 安装向导（权限确认 + 版本锁定）。  

### 11.3 KB 绑定体验

1. 单一入口卡片：`上传并绑定` + `从已有库选择`。  
2. 可见性过滤：我的/组织/系统。  
3. 绑定状态展示：启用、优先级、来源、信任级。  

---

## 12. 分阶段落地计划（可执行）

### Phase A（基础建模与兼容，1-1.5 周）

1. DB migration：新增字段与新表。  
2. 后端实体模型和 schema 兼容升级。  
3. 默认值兼容：存量 skill 自动映射到 `medical_strict`。  

**验收标准：**

1. 存量流程不受影响。  
2. 新字段可读可写。  
3. 回滚脚本可用。  

### Phase B（路由与双引擎接入，1-2 周）

1. 新增 `Profile Router`。  
2. 医疗链路无行为回归。  
3. 通用链路 MVP 打通（至少支持基础工具流）。  

**验收标准：**

1. medical run 与改造前输出差异可控。  
2. general run 可独立执行并落审计。  

### Phase C（KB 灵活绑定，1 周）

1. 实现“上传并绑定 + 选择已有库绑定”。  
2. 增加可选 KB 查询 API 与权限过滤。  
3. 增加 binding 优先级/启停策略。  

**验收标准：**

1. 用户能在单界面完成两类绑定。  
2. 跑批日志可见绑定来源与快照。  

### Phase D（内部市场，1-1.5 周）

1. 发布 listing、审核、安装链路。  
2. `skill_installs` 与版本锁定。  
3. 安装后可直接启用并可回滚。  

**验收标准：**

1. A 用户发布，B 用户可安装并运行。  
2. 卸载/升级/回滚路径完整。  

### Phase E（外部市场接入，1-2 周）

1. 外部包导入适配器。  
2. 包安全扫描与信任分级。  
3. deer-flow `.skill` 兼容接入（先 general）。  

**验收标准：**

1. 至少一个外部 skill 源稳定导入。  
2. `untrusted` skill 不可越权访问敏感资源。  

---

## 13. Feature Flag 与回滚策略

本期新增开关（必须）：

1. `FEATURE_SKILL_PROFILE_ROUTER`  
2. `FEATURE_GENERAL_ENGINE`  
3. `FEATURE_KB_FLEX_BINDING`  
4. `FEATURE_SKILL_MARKET_INTERNAL`  
5. `FEATURE_SKILL_MARKET_EXTERNAL`  

回滚原则：

1. 任意新能力可独立关闭，不影响 medical 主流程。  
2. 市场安装失败时不污染已发布版本。  
3. DB 新字段只增不改，避免破坏性迁移。  

---

## 14. 测试与质量门禁

### 14.1 后端测试

1. Profile Router 单元测试（类别到引擎映射）。  
2. 权限测试（visibility + owner + org）。  
3. KB 绑定组合测试（上传绑定/选择绑定/越权绑定）。  
4. 市场安装测试（内部/外部/恶意包）。  
5. 快照一致性测试（run 可复现）。  

### 14.2 回归重点

1. 医疗点评结果质量不下降。  
2. 证据引用完整性不下降。  
3. blocked/insufficient 语义不漂移。  

---

## 15. 风险清单与缓解

1. 风险：外部 skill 引入不可信逻辑。  
   方案：默认 `untrusted` + 工具白名单 + 审核流。  

2. 风险：多租户权限穿透。  
   方案：统一权限中间层，所有查询带 tenant/owner 过滤。  

3. 风险：医疗与通用执行链路混用导致质量漂移。  
   方案：router 强校验 + medical 独立 guardrails。  

4. 风险：迁移期间线上波动。  
   方案：Feature Flag 灰度 + 双写审计 + 快速回滚。  

---

## 16. deer-flow 融合策略（明确边界）

### 16.1 可吸收项（允许实施）

1. `.skill` 包格式与安装体验。  
2. 技能目录组织与 progressive loading 设计思路。  
3. MCP 扩展接入框架（用于通用能力扩展）。  

### 16.2 绝对禁止（红线）

1. 红线：禁止使用 deer-flow 替代 yxdp2 医疗主流程。  
2. 红线：禁止将医疗点评改为通用 agent 自由推理模式。  
3. 红线：禁止将外部 Skill 直接标记为 `medical` 并上线生产。  
4. 红线：禁止绕过医疗证据门控、blocked/insufficient、审计快照机制。  

---

## 17. 近期执行计划（供 Claude 直接开工）

### Sprint 1（先做）

1. 完成 Phase A 的 migration + model/schema 改造。  
2. 提交 Router 骨架，不切流量。  
3. 补齐关键单元测试。  

### Sprint 2（再做）

1. 打通 Phase C：KB 双入口绑定。  
2. 打通 Phase D：内部市场发布/安装最小闭环。  

### Sprint 3（最后）

1. 接入外部市场适配器（先白名单源）。  
2. 接入 `.skill` 包导入和扫描。  

---

## 18. 成功标准（Definition of Done）

1. 用户可创建 `medical/general` 两类 skill，且运行路由正确。  
2. 用户可在绑定 KB 时自由选择上传或从库中选择。  
3. 用户可发布 skill 到内部市场，其他用户可安装并使用。  
4. 可接入外部公开 skill，且有安全分级和权限隔离。  
5. 医疗链路核心指标不下降（质量、证据、稳定性）。  

---

## 19. 结论

该方案能同时满足“能力扩展”和“医疗质量控制”两条线：

1. 对外：获得市场化与生态扩展能力。  
2. 对内：保住现有医疗证据引擎优势。  
3. 对工程：以路由与数据模型为核心，低风险渐进上线。

---

## 20. 红线重申（给评审与实施）

1. 本文任何位置出现“通用引擎、外部 Skill、deer-flow 能力”均仅可作用于 `general` profile。  
2. `medical` profile 只能走医疗严格链路，不可切到通用自由推理链路。  
3. 若实现方案与以上红线冲突，以红线为准，必须退回重做。  

---

## 21. deer-flow 能力融合详细蓝图（本节细化并覆盖第 17 节）

### 21.1 融合方法（固定策略）

1. `协议兼容`：兼容 deer-flow 的 `.skill` 与扩展配置协议。  
2. `选择性移植`：移植高 ROI 的安装、扩展、编排能力。  
3. `核心自研`：医疗核心链路继续保留 yxdp2 自研实现。  

该策略等价于：不是“整库并入”，也不是“纯仿写”，而是“兼容协议 + 定向集成”。

### 21.2 高 ROI 能力包（必须优先落地）

#### A. `.skill` 包安装与校验链路（P0）

1. 目标：建立 Skill 市场可安装能力，支持用户共享/复用。  
2. 实现范围：
   - 包解析：`SKILL.md` + `manifest` + 资源目录。  
   - 安装流程：校验 -> 解包 -> 元数据入库 -> 版本创建 -> install 记录。  
   - 安全策略：路径穿越、危险脚本、依赖白名单校验。  
3. 代码落点（建议）：
   - `backend/app/services/skill_package_service.py`（新增）
   - `backend/app/api/v1/skills.py`（新增导入/安装端点）
   - `backend/app/services/skill_service.py`（复用版本创建能力）
4. 数据依赖：
   - `skill_market_listings`, `skill_installs`（本方案第 5 节）  
5. 验收标准：
   - 内部市场安装成功率 >= 99%。  
   - 恶意包拦截率 100%（基于规则样本集）。  
   - 安装失败不污染现有已发布版本。  

#### B. MCP 多源工具接入与动态加载（P0）

1. 目标：快速扩展第三方工具能力，不改核心业务代码。  
2. 实现范围：
   - 支持 stdio/http/sse 三类 MCP server。  
   - 支持运行期 reload 与可观测日志。  
   - 工具按 profile 授权：`general` 可用扩展工具，`medical` 默认禁用。  
3. 代码落点（建议）：
   - `backend/app/core/extensions_config.py`（新增）
   - `backend/app/tools/mcp_registry.py`（新增）
   - `backend/app/graph/workflow.py`（按 profile 注入工具集）  
4. 验收标准：
   - 配置变更后 5 秒内生效（reload 成功）。  
   - MCP 不可用时不影响 medical 主链路。  
   - 所有 MCP 调用可审计（tool name / input hash / latency / status）。  

#### C. 统一扩展配置（Skills + MCP + Tool Policy）（P0）

1. 目标：统一管理扩展能力，减少配置散落和不可控变更。  
2. 实现范围：
   - 单一配置源：skill 开关、MCP server、工具白名单策略。  
   - 支持版本化与回滚（配置快照）。  
3. 代码落点（建议）：
   - `backend/app/core/extensions_config.py`（同上）
   - `backend/app/services/config_service.py`（新增）
   - `backend/app/api/v1/config.py`（新增）  
4. 验收标准：
   - 配置快照可回滚。  
   - 配置审计记录完整（谁改、何时改、改了什么）。  

#### D. 子代理并发编排（仅 general，P1）

1. 目标：提升通用任务复杂流程执行能力与吞吐。  
2. 实现范围：
   - `task` 类能力：子任务拆分、并发执行、超时控制、结果汇总。  
   - 并发上限与预算控制（防止资源失控）。  
3. 代码落点（建议）：
   - `backend/app/graph_general/`（新增通用执行子图）
   - `backend/app/tools/task_tool.py`（新增）
   - `backend/app/services/subagent_executor.py`（新增）  
4. 强约束：
   - `medical` profile 禁止启用 subagent。  
5. 验收标准：
   - 并发场景可稳定执行，超时可回收。  
   - 任一子任务失败不影响系统稳定（有降级输出）。  

#### E. Skill Progressive Loading（仅 general，P1）

1. 目标：减少上下文开销，降低 token 成本。  
2. 实现范围：
   - 一级仅加载 Skill 元数据（name/description/入口）。  
   - 二级按需加载 `SKILL.md` 主体。  
   - 三级按需加载 references/scripts/assets。  
3. 代码落点（建议）：
   - `backend/app/services/skill_runtime_loader.py`（新增）
   - `backend/app/llm/prompt_builder_general.py`（新增）  
4. 验收标准：
   - 同类任务 token 使用下降（目标 >= 25%）。  
   - 输出质量不下降（人工评审 + 自动回归）。  

### 21.3 可借鉴但建议自研（P2，后续增强）

1. 长期记忆与摘要中间件：建议先做可插拔接口，再逐步启用。  
2. Plan/Todo 中间件：先用于 general profile 的复杂任务。  
3. 多沙箱 provider 抽象：本期不改医疗链路，后续单独治理。  

---

## 22. 能力对比与决策（为什么这样集成）

### 22.1 deer-flow 相对更强（适合集成）

1. Skill 安装/分发生态与协议成熟。  
2. MCP 扩展接入效率高。  
3. 子代理并发工程化成熟。  
4. Prompt 侧 progressive loading 体系完整。  

### 22.2 yxdp2 相对更强（必须保留）

1. 医疗证据门控与 `blocked/insufficient` 语义闭环。  
2. 医疗 RAG + rerank + evidence binding + audit 链路。  
3. 医疗 run 可复盘能力（快照、审计、回归）。  

### 22.3 最终决策

1. 在 yxdp2 上加 deer-flow 能力，而不是反向迁移底座。  
2. deer-flow 能力默认先落 `general` profile。  
3. `medical` profile 只接受“非侵入增强”（配置治理、可观测增强），不接受执行语义替换。  

---

## 23. 分阶段实施 WBS（按你给的优先级）

### Wave 1（本期必须）：`.skill` + 扩展配置 + MCP

1. W1-1：`.skill` 包导入/安装服务落地。  
2. W1-2：统一扩展配置服务落地（skills + mcp + policy）。  
3. W1-3：MCP registry 与动态 reload 落地。  
4. W1-4：权限/审计/回滚链路打通。  

**输出物：**

1. 可用安装 API。  
2. 可用扩展配置 API。  
3. MCP 动态工具可在 general 任务中调用。  

### Wave 2（次优先）：general 引擎 + progressive loading

1. W2-1：Profile Router 正式切流 general。  
2. W2-2：general prompt builder + skill runtime loader。  
3. W2-3：token/延迟/质量基线对比。  

### Wave 3（增强）：subagent 并发编排（仅 general）

1. W3-1：task tool + executor。  
2. W3-2：并发配额、超时、失败隔离。  
3. W3-3：SSE 进度与审计事件。  

### Wave 4（后续增强）：记忆/摘要/Todo/多沙箱

1. 按 general 业务价值逐项灰度，避免一次性引入复杂度。  

---

## 24. 代码级交付清单（给 Claude 的直接任务）

1. 新增 `skill_package_service`，实现包安装状态机（validate/extract/register/install）。  
2. 新增 `extensions_config` 与 `mcp_registry`，实现 profile 级工具授权。  
3. 新增 `general` 运行通道及 `prompt_builder_general`。  
4. 新增 `subagent_executor`（预留开关，默认关闭）。  
5. 新增测试：
   - `test_skill_package_install_pipeline.py`
   - `test_extensions_config_reload.py`
   - `test_mcp_registry_profile_guard.py`
   - `test_general_progressive_loading.py`
   - `test_subagent_executor_limits.py`  

---

## 25. 量化验收指标（新增）

1. Medical 质量回归：  
   - 与基线对比，关键质量指标不得下降。  
2. 安装能力：  
   - `.skill` 安装成功率 >= 99%。  
3. 扩展能力：  
   - MCP reload 成功率 >= 99%，平均生效时间 <= 5 秒。  
4. 资源效率：  
   - progressive loading 后 general 任务 token 成本下降 >= 25%。  
5. 稳定性：  
   - 新能力故障不影响 medical 主流程可用性（强隔离）。  
