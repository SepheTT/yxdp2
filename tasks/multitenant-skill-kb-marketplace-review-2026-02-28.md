# 多租户 Skill + KB + 市场化方案评审意见（Claude）

> 日期：2026-02-28
> 评审对象：`tasks/multitenant-skill-kb-marketplace-plan-2026-02-28.md`
> 评审方法：深入研究 deer-flow 2.0 源码架构与文档，对照方案逐节校验

---

## 1. 总体评价

方案架构思路合理（双引擎隔离、红线设定、Feature Flag），但存在 **三个结构性问题**：

1. **对 deer-flow 的能力投射偏差** — 方案中多处描述的功能在 deer-flow 中并不存在或形态完全不同
2. **范围远超当前项目阶段** — 医疗主流程仍在质量收敛期（run-f1abe5da 审计刚发现多个系统级问题），此时引入市场化平台是过早优化
3. **缺少前置依赖** — 多租户/权限体系依赖认证系统，而 yxdp2 当前无 auth

---

## 2. deer-flow 实际能力校验（关键偏差）

经研究 [deer-flow GitHub 仓库](https://github.com/bytedance/deer-flow) 和 [DeepWiki 架构文档](https://deepwiki.com/bytedance/deer-flow/2-system-architecture)，实际情况如下：

### 2.1 deer-flow 没有"市场/安装"体系

方案 §8 描述了完整的市场流程（listing → 审核 → 安装 → 版本锁定），但 **deer-flow 的 skill 系统仅是目录加载**：

| 方案假设 | deer-flow 实际 |
|---------|--------------|
| `.skill` 包格式（manifest + assets） | Skill 就是一个 `SKILL.md` 文件，放在 `skills/public/` 或 `skills/custom/` 目录 |
| 安装状态机（validate → extract → register → install） | 没有安装概念，直接读目录 |
| `skill_market_listings` / `skill_installs` 表 | deer-flow 无数据库，所有状态存 `.deer-flow/threads/{id}/thread.json` |
| 包签名/安全扫描 | 不存在 |
| 版本治理 | 不存在（无版本概念） |

**结论**：方案 §5.5/§5.6/§8 的市场+安装体系是**全新设计**，不是从 deer-flow 融合来的。叫"融合 deer-flow"是误导性的，实际是在 yxdp2 上自建平台。

### 2.2 MCP 集成与 deer-flow 无关

deer-flow 的 MCP 集成方式：`extensions_config.json` 配置 → `MultiServerMCPClient` 加载 → 工具注入 agent。

这是 **MCP 协议标准用法**，任何 LangGraph 应用都可以独立实现，不需要"从 deer-flow 融合"。方案 §21.2-B 把 MCP 接入归为"deer-flow 高 ROI 能力包"是归因错误。

### 2.3 Progressive Loading 是提示词技术

deer-flow 的 progressive loading：
- 一级：skill 元数据（name/description）注入系统提示词
- 二级：按需加载 SKILL.md 全文
- 三级：引用资源按需注入

这是**提示词工程策略**，不是框架级能力。yxdp2 的 `skill_dsl_bundle` + `load_skill_version` 已经实现了类似分级加载。方案为此提出新建 `skill_runtime_loader.py` + `prompt_builder_general.py` 是过度抽象。

### 2.4 子代理编排是 LangGraph 原生能力

deer-flow 的 `task_tool()` 子代理本质是 LangGraph 的 subgraph 调用。方案 §21.2-D 提出新建 `subagent_executor.py` + `task_tool.py`，但 LangGraph 本身已支持子图、并发、超时。不需要"从 deer-flow 移植"。

---

## 3. 范围与优先级问题

### 3.1 当前项目未完成的 P0 工作

| 待修项 | 来源 |
|-------|------|
| KB 绑定过宽（63→10-20 篇） | run-f1abe5da 审计 |
| heuristic rerank 回退给高风险结论 | run-f1abe5da 审计 |
| recovery 注入噪声 finding | run-f1abe5da 审计 |
| RERANKER_ENABLED / GUARDRAILS_ENABLED 默认值 | Canonical §7 Phase B |
| finding_type 映射不一致（to_verify） | Canonical §7 plan |
| contextual_enrichment 死代码 | Canonical §7 plan |

**在医疗主流程跑一次真实病历还会出 2 条 insufficient 的情况下，投入 5-7 周做市场化平台不合理。**

### 3.2 缺失的前置依赖

方案全面假设了 `owner_id`、`tenant_user_id`、`visibility`、组织级权限，但：

1. yxdp2 当前 **没有认证系统**（无 auth middleware、无 user 表、无 JWT/session）
2. 没有组织/租户模型
3. 前端无登录页面

这意味着 Phase A 的"最小 DB migration"实际上要先做一个完整的认证+租户系统，工作量远超 1-1.5 周。

### 3.3 工期估算过于乐观

| Phase | 方案估算 | 实际预估（含前置依赖） |
|-------|---------|---------------------|
| A: DB + 兼容 | 1-1.5 周 | 3-4 周（含 auth + 租户模型） |
| B: 路由 + 双引擎 | 1-2 周 | 3-4 周（general engine 从零开始） |
| C: KB 绑定 | 1 周 | 1-2 周（合理） |
| D: 内部市场 | 1-1.5 周 | 2-3 周（从零自建） |
| E: 外部市场 | 1-2 周 | 2-4 周（安全扫描、适配器） |
| **合计** | **5-8 周** | **11-17 周** |

---

## 4. 方案中真正有价值的部分

以下设计值得保留，但应独立于"deer-flow 融合"叙事：

### 4.1 Skill 分类 + 执行路由（精简版）

`skill_category` 字段（medical/general）+ `execution_profile` 路由是合理的。但可以极简实现：
- `skills` 表加一个 `category` 字段（默认 `medical`）
- `review_service` 入口处按 category 路由
- General 引擎可以是一个简单的 LangGraph 子图，不需要完整的 middleware pipeline

### 4.2 KB 灵活绑定

"上传并绑定"和"从已有库选择"是好的 UX 改进，且**不依赖多租户**。可以在当前单用户模式下先实现。

### 4.3 Feature Flag 策略

`FEATURE_*` 开关 + 回滚原则是好的工程实践。

### 4.4 红线设定

§16.2 和 §20 的红线完全正确，是方案最有价值的部分。

---

## 5. 建议：分层替代方案

### Layer 0：先稳住医疗质量（1-2 周）
- 完成 Canonical §7 Phase B（reranker/guardrails/finding_type）
- 完成 run-f1abe5da 的 Phase A+B 修复
- 真实病历复跑验收

### Layer 1：Skill 分类 + 路由骨架（1 周）
- `skills` 表加 `category` 字段
- `Profile Router` 骨架（仅路由，不建 general engine）
- 存量 skill 默认 `medical`

### Layer 2：KB 绑定改进（1 周）
- "从已有库选择绑定"API + 前端
- binding 优先级/启停

### Layer 3：认证系统（2-3 周）
- User 表 + JWT auth middleware
- 前端登录/注册
- `owner_id` 关联到 skill/kb

### Layer 4：General Engine MVP（2 周）
- 简单的 LangGraph 子图（不含 medical 的 evidence gate）
- MCP 工具接入（直接用 LangGraph 标准方式，不需要 deer-flow 适配层）

### Layer 5：市场化（3-4 周，如果业务需要）
- 内部共享 + 安装
- 审核流程
- 此时再考虑外部源接入

**总计 10-13 周，但每层都有独立交付价值，Layer 0-2 可在 3-4 周内完成。**

---

## 6. 逐节具体意见

| 章节 | 评价 | 说明 |
|------|------|------|
| §0 阅读约定 | ✅ 好 | 防歧义机制值得保留 |
| §1 目标 | ⚠️ 过大 | 7 个目标应拆为 3 期 |
| §2 原则 | ✅ 好 | 尤其"执行与资产解耦" |
| §3 架构 | ⚠️ 过早 | 6 层分层在 MVP 阶段过度 |
| §4 分类 | ✅ 好 | medical/general 分类合理 |
| §5 数据模型 | ❌ 问题 | 依赖不存在的 auth 系统；字段数过多（可砍一半） |
| §6 权限模型 | ❌ 前置缺失 | 无 auth 基础 |
| §7 KB 改造 | ✅ 好 | 可独立实施 |
| §8 市场 | ❌ 归因错误 | 非 deer-flow 融合，是自建平台 |
| §9 双引擎 | ⚠️ 范围大 | General Engine 可极简化 |
| §10 API | ⚠️ 过多 | 16 个新 API 应按 Layer 拆分 |
| §11 前端 | ⚠️ 过多 | 市场页面可延后 |
| §12 落地计划 | ❌ 工期偏差 | 见 §3.3 分析 |
| §13 Feature Flag | ✅ 好 | |
| §14 测试 | ✅ 好 | |
| §15 风险 | ✅ 好 | 但缺少"前置依赖缺失"这条最大风险 |
| §16 融合策略 | ⚠️ 偏差 | 红线正确，但"可吸收项"有归因问题 |
| §17 执行计划 | ❌ 跳步 | 先做 Sprint 1 migration 而不先修医疗质量 |
| §21 融合蓝图 | ❌ 归因偏差 | 见 §2 分析 |
| §22 能力对比 | ⚠️ 部分正确 | deer-flow 的强项被高估 |
| §23-24 WBS | ❌ 工期偏差 | |
| §25 验收指标 | ✅ 好 | 量化标准合理 |

---

## 7. 总结

### 核心判断

1. **不应叫"deer-flow 融合"** — 实际从 deer-flow 可直接复用的只有 SKILL.md 格式约定和"分类路由"思路，其余（市场、安装、MCP、sub-agent）要么是通用标准能力，要么是全新自建
2. **不应现在全面启动** — 医疗主流程质量未收敛，需要先稳住
3. **应按 Layer 0-5 分层推进** — 每层有独立交付价值，避免一次性引入过多复杂度

### 建议下一步

1. 先完成 Layer 0（医疗质量收敛）
2. 再做 Layer 1-2（skill 分类 + KB 改进，低风险高价值）
3. Layer 3-5 视业务需求决定启动时机

---

## 参考资料

- [bytedance/deer-flow GitHub](https://github.com/bytedance/deer-flow)
- [DeerFlow 官网](https://deerflow.tech/)
- [DeepWiki: DeerFlow System Architecture](https://deepwiki.com/bytedance/deer-flow/2-system-architecture)
- [DeepWiki: MCP Server Integration](https://deepwiki.com/bytedance/deer-flow/4.3-prompt-system)
- [MarkTechPost: DeerFlow Overview](https://www.marktechpost.com/2025/05/09/bytedance-open-sources-deerflow-a-modular-multi-agent-framework-for-deep-research-automation/)
