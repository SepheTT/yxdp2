# yxdp2 统一集成方案：Agent Skills + 自建市场 + LinearRAG + deer-flow 兼容

> 日期：2026-02-28（v2 — 含自建市场）
> 作者：Claude（供 Codex 评审）
> 定位：覆盖 yxdp2 现有系统 + Agent Skills 生态 + 自建 Skill 市场 + LinearRAG + deer-flow 兼容的**完整**集成方案

---

## 0. 阅读约定

沿用 Codex 原方案的约定体系：

1. `必须`：本期验收条件。
2. `应`：推荐实现，不做需给替代方案。
3. `可选`：后续扩展。
4. `本期不做`：明确排除。
5. `红线/禁止`：绝对不能做，优先级最高。

**版本关系**：本文件替代 `multitenant-skill-kb-marketplace-plan-2026-02-28.md` 中的技术方案部分。Codex 原方案中的红线条款（§16.2 / §20）全文保留并扩展。

---

## 1. 集成对象清单与定位

| 组件 | 是什么 | 在 yxdp2 中的定位 |
|------|--------|------------------|
| **yxdp2 现有系统** | 医疗证据约束点评引擎（LangGraph 16 节点） | 核心底座，不可替代 |
| **Agent Skills 规范** | Anthropic 发起的开放标准，30+ 平台支持 | **general skill 的格式标准** |
| **GitHub Skill 源** | OpenSkills / n-skills / anthropics/skills / deer-flow / 任意 GitHub 仓库 | 外部 skill 上游来源（**管理员可见**） |
| **自建 Skill 市场** | yxdp2 内部市场（DB 管理） | **普通用户唯一可见的 skill 来源** |
| **deer-flow** | 字节跳动的 SuperAgent 框架（LangGraph + 沙箱） | 其 skill 格式 = Agent Skills 标准，可作为 GitHub 源导入 |
| **LinearRAG** | ICLR'26，关系无关的图检索增强（Tri-Graph + 两阶段检索） | **替换 medical engine 的检索层** |

### 1.1 集成关系图

```
  外部 GitHub 生态                    yxdp2 内部
  ────────────                     ──────────

  ┌─────────────┐
  │ n-skills    │
  │ anthropics/ │     ┌──────────────────────────────────────────────┐
  │ deer-flow   │────→│  管理员: GitHub Skill 浏览器                    │
  │ 自定义仓库   │     │  (浏览/预览/选择 → 导入内部市场)                  │
  └─────────────┘     └──────────────┬───────────────────────────────┘
                                     │ 导入
                                     ▼
                      ┌──────────────────────────────────────────────┐
                      │         自建 Skill 市场                        │
                      │  skill_market_listings + skill_installs       │
                      │  (管理员发布/审核, 普通用户浏览/安装)              │
                      └──────────────┬───────────────────────────────┘
                                     │ 安装
                                     ▼
                      ┌──────────────────────────────────────────────┐
                      │         Profile Router                        │
                      │  medical_strict ──→ Medical Engine             │
                      │                     │ LinearRAG (检索层)        │
                      │                     │ PG + Qdrant (存储层)      │
                      │                                               │
                      │  general_flexible ─→ General Engine             │
                      │                     │ SKILL.md 提示词注入        │
                      │                     │ MCP 工具 (可选)            │
                      └───────────────────────────────────────────────┘
```

### 1.2 关键用户角色与视野

| 角色 | 能看到什么 | 能做什么 |
|------|-----------|---------|
| **管理员** | GitHub Skill 源 + 自建市场 + 全部 skills | 浏览 GitHub → 导入到市场 → 发布/下架 → 管理审核 |
| **普通用户** | 仅自建市场中已发布的 skills | 浏览市场 → 安装 → 使用 → 卸载 |

### 1.3 各组件交互边界

| 交互 | 方式 | 备注 |
|------|------|------|
| 管理员 ↔ GitHub 源 | 后端代理浏览 GitHub 仓库内容（API / git clone） | 管理员操作，不暴露给普通用户 |
| GitHub 源 → 自建市场 | 管理员选中后，解析 SKILL.md + 写入 market_listings | 导入即入库，可审核后再发布 |
| 普通用户 ↔ 自建市场 | 浏览 listings → 安装 → 写 skill_installs | 用户仅看到 `status=published` 的 listing |
| Medical Engine ↔ LinearRAG | 内部替换：retrieve_evidence 节点内部换检索算法 | 不改节点接口 |
| Medical Engine ↔ General Engine | **完全隔离**：Profile Router 路由，无交叉调用 | 红线 |

---

## 2. 红线条款（全文保留 + 扩展）

### 2.1 原红线（来自 Codex 方案 §16.2/§20，全文保留）

1. **R1**：禁止使用 deer-flow 替代 yxdp2 医疗主流程。
2. **R2**：禁止将医疗点评改为通用 agent 自由推理模式。
3. **R3**：禁止将外部 Skill 直接标记为 `medical` 并上线生产。
4. **R4**：禁止绕过医疗证据门控、blocked/insufficient、审计快照机制。

### 2.2 扩展红线（本方案新增）

5. **R5**：`execution_profile` 枚举不预留 `mixed`，需要时显式加值。
6. **R6**：`review_runs` 必须持久化 `engine_profile`，前端必须显著区分 medical/general 结论。
7. **R7**：`ReviewWorkflow._build_graph()` 禁止注入 MCP/general 工具节点。
8. **R8**：LinearRAG 替换仅限 medical engine 的检索层内部，不改变 retrieve_evidence 节点的输入输出接口（`GraphState` 契约不变）。
9. **R9**：Agent Skills 格式的 SKILL.md 禁止用于 medical profile 的规则定义。medical skill 必须走编译型 DSL 流水线（compile → validate → publish）。

---

## 3. 双 Skill 模型（核心架构）

### 3.1 两种 Skill 的本质差异

| 维度 | Medical Skill（编译型） | General Skill（Agent Skills 标准） |
|------|----------------------|--------------------------------|
| 格式 | rule_templates_json + compiled_dsl_json（DB） | SKILL.md + scripts/ + references/（文件系统） |
| 执行 | LangGraph 16 节点图，固定流程 | LLM 读指令后自由推理 + 调用工具 |
| 证据 | 必须绑定 KB，evidence gate 强制 | 无证据要求 |
| 版本 | DB 版本链 + is_published + validation | metadata.version 字段（可选） |
| 来源 | 内部 import-markdown → compile → publish | Git 仓库 / 本地目录 / n-skills 市场 |
| 质量保障 | compile → validate → publish 门禁 | 靠 skill 作者质量 + 市场策划筛选 |

### 3.2 统一注册表

两种 skill 共用 `skills` 表，但字段使用不同：

```
skills 表
├── skill_id (PK)
├── skill_name
├── skill_code
├── skill_category          ← 扩展值域：medical | general
├── execution_profile       ← 新增：medical_strict | general_flexible
├── applicable_review_type  ← medical 继续使用；general 设 NULL
├── status                  ← 现有
├── created_at / updated_at ← 现有
└── updated_by              ← 现有

skill_versions 表
├── ... (现有字段不变)
├── pack_format             ← 新增：native_json | agent_skill
├── skill_md_path           ← 新增：general only，指向 SKILL.md 文件
└── ... (其余现有字段，general skill 时 compiled_dsl_json 等为 NULL)
```

### 3.3 Agent Skills 规范适配

yxdp2 对 Agent Skills 规范的支持范围：

| 规范特性 | 支持情况 | 说明 |
|---------|---------|------|
| SKILL.md frontmatter（name + description） | 必须 | 解析后写入 skills 表 |
| scripts/ 目录 | 应 | General Engine 可读取执行 |
| references/ 目录 | 应 | 按需加载到 LLM context |
| assets/ 目录 | 可选 | 本期不做 |
| Progressive Disclosure 三级加载 | 必须 | 元数据 → 指令体 → 资源 |
| allowed-tools 字段 | 可选 | 本期不做（实验性字段） |
| metadata.version | 应 | 写入 skill_versions.version_label |

### 3.4 Skill 目录结构

```
.skills/
├── general/                          # General Skills（Agent Skills 格式）
│   ├── research/
│   │   ├── SKILL.md
│   │   └── references/
│   ├── report-generation/
│   │   ├── SKILL.md
│   │   └── scripts/
│   └── data-analysis/
│       └── SKILL.md
└── _sources.json                     # 安装来源记录
```

Medical skills 不在文件系统中，完全在 DB 中管理（现有行为不变）。

---

## 4. LinearRAG 集成方案（Medical Engine 检索层替换）

### 4.1 为什么选 LinearRAG

| 维度 | 现有检索栈 | LinearRAG |
|------|-----------|-----------|
| 架构 | BM25 (PG FTS) + 向量 (Qdrant) → RRF merge → BGE rerank | Tri-Graph（Entity-Sentence-Passage）→ 两阶段检索 |
| 多跳推理 | 无（单次相似度匹配） | 原生支持（语义桥接迭代，≤4 轮） |
| 构建成本 | 低（tsvector + embedding） | 低（spaCy NER + 语义链接，零 LLM token） |
| 检索精度 | 依赖 rerank 质量（heuristic fallback 时下降） | 81-86% 上下文相关性，87-89% 召回率 |
| 医疗适配 | 通用分词，中文 bigram | 支持 `en_core_sci_scibert`（医疗 NER） |

**关键收益**：run-f1abe5da 审计暴露的"检索命中池过宽（40/63）、重排不稳定"问题，LinearRAG 的 Tri-Graph 结构天然解决 — 通过实体激活精准定位相关段落，而非全库向量搜索后再 rerank。

### 4.2 Tri-Graph 构建（离线/索引时）

**触发时机**：KB 文档上传并完成 parse 后（现有 `parse_status=done` → `index_status=indexing` 阶段），新增 Tri-Graph 构建步骤。

**构建流程**：

```
KB 文档 chunks
    │
    ▼
┌──────────────────────┐
│ 1. 实体提取（spaCy）    │  ← en_core_sci_scibert（医疗）
│    chunk → entities    │     或自定义中文医疗 NER
│    chunk → sentences   │
└──────────┬───────────┘
           │
           ▼
┌──────────────────────┐
│ 2. 构建邻接矩阵        │
│    C: passage↔entity  │  ← 稀疏矩阵（contain）
│    M: sentence↔entity │  ← 稀疏矩阵（mention）
└──────────┬───────────┘
           │
           ▼
┌──────────────────────┐
│ 3. 持久化              │
│    PG: entity 表       │
│    PG: 稀疏矩阵序列化   │
│    Qdrant: entity embedding │
└──────────────────────┘
```

**存储方案**：

| 数据 | 存储位置 | 格式 |
|------|---------|------|
| 实体列表 | PG 新表 `trigraph_entities` | entity_id, text, entity_type, doc_id |
| Contain 矩阵 C | PG 新表 `trigraph_edges` | passage_chunk_id, entity_id, edge_type='contain' |
| Mention 矩阵 M | PG 新表 `trigraph_edges` | sentence_chunk_id, entity_id, edge_type='mention' |
| 实体 embedding | Qdrant 新 collection `trigraph_entities` | entity text → embedding |

### 4.3 两阶段检索（运行时）

**替换位置**：`retrieve_evidence.py` 的 `_retrieve_for_finding()` 内部。

**现有流程**（将被替换）：
```
query → PG FTS search + Qdrant vector search → RRF merge → rerank → top_k
```

**新流程**：
```
query
  │
  ▼
┌─────────────────────────────────┐
│ Stage 1: Entity Activation       │
│ 1a. query → spaCy NER → query entities │
│ 1b. query entities → Qdrant similarity → 激活种子实体 │
│ 1c. query → sentence embedding similarity → σ 向量 │
│ 1d. 迭代传播 aᵗ = MAX(Mᵀ(σ⊙(Maᵗ⁻¹)), aᵗ⁻¹) │
│     ≤4 轮，动态剪枝（阈值 δ）              │
│ 输出：激活实体集合 + 分数                    │
└─────────────────────┬───────────┘
                      │
                      ▼
┌─────────────────────────────────┐
│ Stage 2: Passage Retrieval       │
│ 2a. 激活实体 → Contain 矩阵 C → 候选 passages │
│ 2b. Personalized PageRank on entity-passage subgraph │
│ 2c. 综合分数 = λ·sim(q,passage) + entity_importance │
│ 输出：ranked passages                        │
└─────────────────────┬───────────┘
                      │
                      ▼
┌─────────────────────────────────┐
│ Post: Source Coverage + Format   │
│ - ensure_source_coverage(case≥1, kb≥1) │
│ - 截断至 top_k=8                        │
│ - 格式化为现有 hit dict 结构              │
└──────────────────────────────────┘
```

### 4.4 与现有检索栈的共存策略

**不是全量替换，而是分层叠加**：

| 层 | 现有 | LinearRAG 后 |
|----|------|-------------|
| 存储层 | PG FTS + Qdrant | **保留**（Tri-Graph 数据也存 PG + Qdrant） |
| 索引层 | tsvector + vector upsert | **保留** + 新增 Tri-Graph 构建 |
| 检索层 | hybrid search + RRF merge | **替换为** Tri-Graph 两阶段检索 |
| 重排层 | BGE/LLM 3-strategy rerank | **简化**：LinearRAG 的 PageRank 已做全局重排，BGE rerank 降级为可选精排 |
| Case 检索 | 同上 | **保留现有方式**（case chunks 量小，不需要 Tri-Graph） |

**关键决策**：
- KB 检索用 LinearRAG（文献量大，多跳推理有价值）
- Case 检索保留现有 hybrid search（单病历 chunks 少，BM25+vector 足够）
- Feature Flag `FEATURE_LINEARRAG` 控制切换，默认关闭

### 4.5 中文医疗 NER 适配

LinearRAG 原始实现使用 spaCy `en_core_sci_scibert`（英文医疗）。中文医疗场景需要：

| 需求 | 方案 |
|------|------|
| 中文分词+NER | spaCy `zh_core_web_trf` + 自定义医疗实体规则 |
| 药物实体 | 药物名词典（现有 medication aliases 机制可复用） |
| 疾病/症状/检查实体 | ICD-10 / SNOMED 子集词典 |
| 实体 embedding | 复用现有 `qwen3-embedding` 模型 |

**最小可行**：先用 spaCy `zh_core_web_trf` 基础 NER + 药物词典，后续迭代加专科实体。

### 4.6 接口契约不变性（红线 R8）

`retrieve_evidence` 节点的输入输出接口不变：

```python
# 输入（从 GraphState 读取）
state["findings"]          # 待检索证据的 findings
state["chunks"]            # case chunks
state["skill_ids"]         # 用于 KB 作用域

# 输出（写回 GraphState）
state["findings"]          # 每个 finding 附加 evidence[]
state["retrieval_trace"]   # 检索元数据
state["flags"]             # blocked 标记（若 KB 不可用）
```

内部替换检索算法不影响下游节点（bind_evidence, assess_findings 等）。

---

## 5. General Engine 方案

### 5.1 General Engine 架构

```
GeneralWorkflow (LangGraph StateGraph)
┌─────────────────────────────────────────┐
│                                         │
│  load_skill ─→ inject_prompt ─→ execute │
│                                    │    │
│                              ┌─────┘    │
│                              ▼          │
│                         format_output   │
│                              │          │
│                              ▼          │
│                          finalize       │
│                                         │
└─────────────────────────────────────────┘
```

**节点说明**：

| 节点 | 作用 |
|------|------|
| `load_skill` | 三级加载：读 SKILL.md frontmatter → 读 body → 按需读 references/scripts |
| `inject_prompt` | 将 SKILL.md 指令体注入 system prompt，附加用户输入 |
| `execute` | 调用 LLM（可选注入 MCP 工具），单轮或多轮推理 |
| `format_output` | 格式化输出（Markdown / JSON / 文件） |
| `finalize` | 写审计记录到 `review_runs`（engine_profile=general_flexible） |

### 5.2 MCP 工具集成（仅 general engine）

```python
# extensions_config.json
{
  "mcp_servers": [
    {
      "name": "web-search",
      "transport": "stdio",
      "command": "npx",
      "args": ["-y", "@anthropic/mcp-server-web-search"],
      "enabled": true,
      "allowed_profiles": ["general_flexible"]   # 红线 R7 的代码化
    }
  ]
}
```

**加载逻辑**：GeneralWorkflow 构建时读 `extensions_config.json`，按 `allowed_profiles` 过滤。Medical Engine 永远看不到这些工具。

### 5.3 Skill 市场与安装流程（两阶段）

#### 阶段一：管理员从 GitHub 导入到内部市场

```
管理员操作                          后端服务                          存储
────────                          ──────                          ────

1. 浏览 GitHub Skill 源    ──→  GET /market/github-sources
   (n-skills / anthropics/        │
    deer-flow / 自定义仓库)         ├→ git ls-remote / GitHub API
                                  │   列出仓库中所有 skill 目录
                                  ▼
2. 查看 skill 详情         ──→  GET /market/github-sources/{repo}/skills/{name}
   (预览 SKILL.md 内容)           │
                                  ├→ 读取 SKILL.md 原文 + frontmatter
                                  ▼
3. 选中并导入              ──→  POST /market/import-from-github
                                  │
                                  ├→ git clone（浅克隆，仅目标 skill 目录）
                                  ├→ 安全校验（见下方）
                                  ├→ 解析 SKILL.md frontmatter
                                  ├→ 写 .skills/general/{name}/ （文件系统）
                                  ├→ 写 skills 表 (category=general)
                                  ├→ 写 skill_versions 表 (pack_format=agent_skill)
                                  └→ 写 skill_market_listings 表 (status=draft)
                                       │
4. 审核并发布              ──→  PATCH /market/listings/{id}  status → published
```

#### 阶段二：普通用户从内部市场安装

```
用户操作                            后端服务                          存储
────────                          ──────                          ────

1. 浏览市场                ──→  GET /market/listings?status=published
                                  │
                                  └→ 返回已发布 listings（名称/描述/类型/版本）

2. 查看详情                ──→  GET /market/listings/{id}
                                  │
                                  └→ 返回详情 + SKILL.md 内容预览

3. 安装                    ──→  POST /market/listings/{id}/install
                                  │
                                  ├→ 复制 skill 文件到用户安装目录
                                  ├→ 写 skill_installs 表 (user_id, listing_id)
                                  └→ 用户可在"我的 skills"中看到

4. 使用（创建 review）     ──→  POST /reviews（选择已安装的 skill）
                                  │
                                  └→ Profile Router 按 category 路由到对应 engine
```

#### 安全校验（导入时执行）

1. SKILL.md frontmatter 完整性（name + description 必须）
2. name 格式校验（小写 + 连字符，≤64 字符，匹配目录名）
3. 路径穿越检查（scripts/ 和 references/ 中的文件不得包含 `..`）
4. 文件大小限制（SKILL.md ≤ 50KB，总包 ≤ 5MB）
5. 外部来源默认 `trust_level=untrusted`，管理员可升级为 `trusted`

---

## 6. Profile Router

### 6.1 路由逻辑

```python
def route_by_profile(skill_category: str, execution_profile: str) -> str:
    """返回 engine 名称，或 raise ValueError。"""

    # 红线 R9：medical skill 只能走 medical engine
    if skill_category == "medical":
        if execution_profile != "medical_strict":
            raise ValueError(f"medical skill 不允许使用 {execution_profile}")
        return "medical"

    # general skill 走 general engine
    if skill_category == "general":
        if execution_profile != "general_flexible":
            raise ValueError(f"general skill 不允许使用 {execution_profile}")
        return "general"

    raise ValueError(f"未知 skill_category: {skill_category}")
```

### 6.2 接入点

在 `review_service.py` 的 `create_review_with_progress` 中：

```python
if get_settings().feature_skill_profile_router:
    engine = route_by_profile(skill.skill_category, skill.execution_profile)
    if engine == "medical":
        # 现有 ReviewWorkflow（不变）
        final_state = ReviewWorkflow(conn, progress_callback=_callback).run(state)
    elif engine == "general":
        if not get_settings().feature_general_engine:
            raise ValueError("General Engine 未启用")
        final_state = GeneralWorkflow(conn, progress_callback=_callback).run(state)
else:
    # Feature Flag 关闭：全部走 medical（向后兼容）
    final_state = ReviewWorkflow(conn, progress_callback=_callback).run(state)
```

---

## 7. 数据模型变更（最小可行）

### 7.1 现有表改动

```sql
-- skills 表
ALTER TABLE skills ADD COLUMN IF NOT EXISTS execution_profile VARCHAR DEFAULT 'medical_strict';
-- skill_category 已存在，值域扩展为 medical | general

-- skill_versions 表
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS pack_format VARCHAR DEFAULT 'native_json';
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS skill_md_path TEXT;

-- skill_kb_bindings 表
ALTER TABLE skill_kb_bindings ADD COLUMN IF NOT EXISTS enabled BOOLEAN DEFAULT TRUE;
ALTER TABLE skill_kb_bindings ADD COLUMN IF NOT EXISTS priority INTEGER DEFAULT 0;

-- review_runs 表
ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS engine_profile VARCHAR DEFAULT 'medical_strict';
ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS skill_snapshot_json TEXT;
```

### 7.2 自建市场新表

```sql
-- 市场 listing 表（管理员管理，用户可见）
CREATE TABLE IF NOT EXISTS skill_market_listings (
    listing_id TEXT PRIMARY KEY,
    skill_id TEXT NOT NULL REFERENCES skills(skill_id),
    version_id TEXT REFERENCES skill_versions(skill_version_id),
    publisher_id TEXT NOT NULL DEFAULT 'system',    -- 发布者（管理员 ID 或 'system'）
    source_type TEXT NOT NULL DEFAULT 'github',     -- github | local | admin_seed
    source_repo TEXT,                               -- GitHub 仓库 URL（如 'numman-ali/n-skills'）
    source_path TEXT,                               -- 仓库内路径（如 'skills/workflow/orchestration'）
    status TEXT NOT NULL DEFAULT 'draft',            -- draft | published | archived
    trust_level TEXT NOT NULL DEFAULT 'untrusted',  -- untrusted | trusted
    display_name TEXT,                              -- 市场展示名（可覆盖 SKILL.md name）
    display_description TEXT,                       -- 市场展示描述（可覆盖）
    tags TEXT,                                      -- 逗号分隔标签（如 'workflow,research'）
    install_count INTEGER DEFAULT 0,
    published_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX idx_listings_status ON skill_market_listings(status);

-- 用户安装记录表
CREATE TABLE IF NOT EXISTS skill_installs (
    install_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL DEFAULT 'default',        -- 安装者（auth 前用 'default'）
    listing_id TEXT NOT NULL REFERENCES skill_market_listings(listing_id),
    installed_skill_id TEXT NOT NULL REFERENCES skills(skill_id),
    installed_version_id TEXT REFERENCES skill_versions(skill_version_id),
    pin_version BOOLEAN DEFAULT FALSE,              -- 是否锁定版本
    status TEXT NOT NULL DEFAULT 'active',           -- active | disabled | uninstalled
    installed_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);
CREATE INDEX idx_installs_user ON skill_installs(user_id);
CREATE INDEX idx_installs_listing ON skill_installs(listing_id);
```

**auth 前过渡策略**：`user_id` 和 `publisher_id` 暂用固定值（`'default'` / `'system'`）。auth 上线后改为真实用户 ID，无需改表结构。

### 7.3 LinearRAG 新表

```sql
-- Tri-Graph 实体表
CREATE TABLE IF NOT EXISTS trigraph_entities (
    entity_id TEXT PRIMARY KEY,
    entity_text TEXT NOT NULL,
    entity_type TEXT,            -- DRUG / DISEASE / SYMPTOM / PROCEDURE / OTHER
    doc_id TEXT REFERENCES kb_documents(doc_id),
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- Tri-Graph 边表（稀疏矩阵存储）
CREATE TABLE IF NOT EXISTS trigraph_edges (
    edge_id SERIAL PRIMARY KEY,
    source_chunk_id TEXT NOT NULL,   -- passage or sentence chunk_id
    entity_id TEXT NOT NULL REFERENCES trigraph_entities(entity_id),
    edge_type TEXT NOT NULL,         -- 'contain' (passage→entity) or 'mention' (sentence→entity)
    doc_id TEXT,
    UNIQUE(source_chunk_id, entity_id, edge_type)
);
CREATE INDEX idx_trigraph_edges_entity ON trigraph_edges(entity_id);
CREATE INDEX idx_trigraph_edges_chunk ON trigraph_edges(source_chunk_id);
CREATE INDEX idx_trigraph_edges_doc ON trigraph_edges(doc_id);
```

### 7.5 GitHub 源配置（环境变量 / 配置文件）

```python
# config.py
SKILL_MARKET_GITHUB_SOURCES = [
    {"name": "Anthropic Official", "repo": "anthropics/skills", "description": "Anthropic 官方 Skills"},
    {"name": "n-skills", "repo": "numman-ali/n-skills", "description": "策划精选 AI Skills 市场"},
    {"name": "deer-flow", "repo": "bytedance/deer-flow", "skills_path": "skills/public", "description": "字节跳动 DeerFlow 内置 Skills"},
]
```

管理员也可通过 API 添加自定义 GitHub 源（如医院内部私有仓库）。

### 7.6 不建的表（对比 Codex 原方案）

| 原方案提出的表 | 本方案决策 | 理由 |
|--------------|----------|------|
| `run_snapshots` | **不建** | `review_runs.skill_snapshot_json` 已满足需求 |

---

## 8. API 设计

### 8.1 市场 API（新增，`/api/v1/market`）

#### 管理员端（GitHub 源浏览 + 导入）

| # | 端点 | 用途 | 说明 |
|---|------|------|------|
| 1 | `GET /market/github-sources` | 返回预配置的 GitHub skill 源列表 | 如 n-skills, anthropics/skills, deer-flow 等 |
| 2 | `GET /market/github-sources/{repo}/skills` | 浏览某仓库中的可用 skills 列表 | 解析仓库目录结构，返回 name + description |
| 3 | `GET /market/github-sources/{repo}/skills/{name}` | 预览某 skill 详情 | 返回 SKILL.md 全文 + frontmatter 解析结果 |
| 4 | `POST /market/import-from-github` | 从 GitHub 导入 skill 到内部市场 | body: `{repo, skill_name, trust_level?}` → 创建 listing (draft) |
| 5 | `PATCH /market/listings/{id}` | 更新 listing（发布/下架/改信息） | 管理员设 status=published 时 skill 对普通用户可见 |

#### 普通用户端（市场浏览 + 安装）

| # | 端点 | 用途 | 说明 |
|---|------|------|------|
| 6 | `GET /market/listings` | 浏览市场（仅 published） | 支持 `?category=&tags=&q=` 筛选 |
| 7 | `GET /market/listings/{id}` | listing 详情 | 含 SKILL.md 内容预览、安装数、信任级 |
| 8 | `POST /market/listings/{id}/install` | 安装 skill | 写 skill_installs 表，用户"我的 skills"可见 |
| 9 | `DELETE /market/installs/{install_id}` | 卸载 skill | 标记 status=uninstalled |
| 10 | `GET /market/my-installs` | 我安装的 skills 列表 | 用于"我的 skills"页面 |

### 8.2 KB API（新增）

| # | 端点 | 用途 |
|---|------|------|
| 11 | `POST /api/v1/skills/{id}/kb/bind-existing` | 从已有 KB 绑定 |
| 12 | `GET /api/v1/kb/selectable` | 按权限返回可选 KB 列表 |
| 13 | `PATCH /api/v1/skills/{id}/kb/bindings/{binding_id}` | 启停/优先级调整 |

### 8.3 现有端点改造

| 端点 | 改造 |
|------|------|
| `POST /api/v1/skills` | 接受 `skill_category` + `execution_profile`，默认 medical + medical_strict |
| `GET /api/v1/skills` | 支持 `?category=general` 筛选 |
| `GET /api/v1/skills/{id}/versions` | 返回 `pack_format` + `skill_md_path` |
| `POST /api/v1/reviews` | 内部按 profile 路由，结果含 `engine_profile` |

---

## 9. 前端页面设计

### 9.1 管理员端：GitHub Skill 浏览器

```
┌────────────────────────────────────────────────────┐
│  Skill 源管理                               [管理员] │
├────────────────────────────────────────────────────┤
│                                                    │
│  GitHub 源列表                                      │
│  ┌──────────────────┬───────────┬────────┐         │
│  │ 源名称            │ Skills 数  │ 操作    │         │
│  ├──────────────────┼───────────┼────────┤         │
│  │ anthropics/skills │ 12        │ [浏览]  │         │
│  │ numman-ali/n-skills│ 5        │ [浏览]  │         │
│  │ bytedance/deer-flow│ 8        │ [浏览]  │         │
│  │ + 添加自定义源                            │         │
│  └──────────────────┴───────────┴────────┘         │
│                                                    │
│  ──── 浏览 anthropics/skills ────                   │
│                                                    │
│  ☐ pdf-processing    "Extract text from PDFs..."   │
│  ☐ data-analysis     "Analyze datasets and..."     │
│  ☑ report-generation "Generate structured..."      │
│  ☑ code-review       "Review code for bugs..."     │
│                                                    │
│  [导入选中的 2 个 Skills 到内部市场]                    │
│                                                    │
└────────────────────────────────────────────────────┘
```

### 9.2 管理员端：内部市场管理

```
┌────────────────────────────────────────────────────┐
│  市场管理                                    [管理员] │
├────────────────────────────────────────────────────┤
│  [全部] [草稿] [已发布] [已下架]                       │
│                                                    │
│  ┌─────────────────┬──────────┬───────┬────────┐  │
│  │ Skill 名称       │ 来源      │ 状态   │ 操作    │  │
│  ├─────────────────┼──────────┼───────┼────────┤  │
│  │ report-generation│ anthropics│ 草稿   │ [发布]  │  │
│  │ code-review      │ anthropics│ 已发布  │ [下架]  │  │
│  │ research         │ n-skills  │ 已发布  │ [下架]  │  │
│  │ brain1-v2-lite   │ 本地医疗   │ 已发布  │ [—]    │  │
│  └─────────────────┴──────────┴───────┴────────┘  │
│                                                    │
└────────────────────────────────────────────────────┘
```

### 9.3 普通用户端：Skill 市场

```
┌────────────────────────────────────────────────────┐
│  Skill 市场                                  [用户]  │
├────────────────────────────────────────────────────┤
│  搜索: [____________] 分类: [全部▾] [医疗▾] [通用▾]   │
│                                                    │
│  ┌──────────────────────┐  ┌──────────────────────┐│
│  │ 🏥 brain1-v2-lite    │  │ 📊 report-generation │││
│  │ 脑卒中抗栓药学点评      │  │ Generate structured  │││
│  │ 类型: medical         │  │ 类型: general         │││
│  │ 信任: trusted         │  │ 信任: trusted         │││
│  │ 安装数: 15            │  │ 安装数: 8             │││
│  │                      │  │                      │││
│  │ [已安装 ✓]            │  │ [安装]                │││
│  └──────────────────────┘  └──────────────────────┘│
│                                                    │
│  ┌──────────────────────┐  ┌──────────────────────┐│
│  │ 🔍 code-review       │  │ 🔬 research          │││
│  │ Review code for bugs  │  │ Deep research and    │││
│  │ 类型: general         │  │ 类型: general         │││
│  │ 信任: untrusted       │  │ 信任: trusted         │││
│  │ 安装数: 3             │  │ 安装数: 12            │││
│  │                      │  │                      │││
│  │ [安装]                │  │ [安装]                │││
│  └──────────────────────┘  └──────────────────────┘│
└────────────────────────────────────────────────────┘
```

### 9.4 普通用户端：我的 Skills

```
┌────────────────────────────────────────────────────┐
│  我的 Skills                                 [用户]  │
├────────────────────────────────────────────────────┤
│                                                    │
│  已安装 (3)                                         │
│  ┌─────────────────┬──────────┬───────┬────────┐  │
│  │ Skill 名称       │ 类型      │ 版本   │ 操作    │  │
│  ├─────────────────┼──────────┼───────┼────────┤  │
│  │ brain1-v2-lite   │ medical   │ 1.0   │ [使用]  │  │
│  │ report-generation│ general   │ 1.2   │ [使用] [卸载]│
│  │ research         │ general   │ 2.0   │ [使用] [卸载]│
│  └─────────────────┴──────────┴───────┴────────┘  │
│                                                    │
│  [浏览市场安装更多 Skills →]                          │
│                                                    │
└────────────────────────────────────────────────────┘
```

**注意**：medical skill 不可由普通用户卸载（系统级），仅管理员可管理。

---

## 10. Feature Flags

```python
# config.py 新增
feature_skill_profile_router: bool = False    # FEATURE_SKILL_PROFILE_ROUTER
feature_general_engine: bool = False          # FEATURE_GENERAL_ENGINE
feature_linearrag: bool = False               # FEATURE_LINEARRAG
feature_kb_flex_binding: bool = False         # FEATURE_KB_FLEX_BINDING
feature_skill_market: bool = False            # FEATURE_SKILL_MARKET
```

**回滚原则**：
1. 所有 Flag 关闭时，系统行为与改造前 bit-identical。
2. 各 Flag 可独立开关。
3. `feature_linearrag` 关闭时 KB 检索走原有 hybrid search + rerank。

---

## 11. 测试策略

### 10.1 红线隔离测试（最高优先级）

```
T-R1  medical skill + profile 篡改为 general_flexible → 400 Bad Request
T-R2  general skill + profile 篡改为 medical_strict → 400 Bad Request
T-R3  所有 Feature Flag 关闭 → medical 流程输出与改造前一致
T-R4  ReviewWorkflow._build_graph() 不含任何 MCP/general 工具节点
T-R5  LinearRAG flag 关闭 → retrieve_evidence 走原有 hybrid search
```

### 10.2 LinearRAG 测试

```
T-L1  Tri-Graph 构建：给定 KB 文档 → 实体提取 + 边表正确
T-L2  两阶段检索：给定 query → 返回相关 passages（precision ≥ 现有基线）
T-L3  Case 检索不受影响：case chunks 仍走 hybrid search
T-L4  KB 重索引：delete trigraph + rebuild 幂等
T-L5  中文 NER：药物名 / 疾病名 / 检查项正确提取
```

### 10.3 市场 + Agent Skills 测试

```
T-M1  管理员浏览 GitHub 源 → 返回 skill 列表
T-M2  管理员导入 skill → listing 创建 (status=draft)
T-M3  管理员发布 listing → status=published
T-M4  普通用户浏览市场 → 仅看到 published listings
T-M5  普通用户安装 skill → skill_installs 记录创建
T-M6  普通用户卸载 skill → status=uninstalled
T-M7  导入缺 name 的 SKILL.md → 400 拒绝
T-M8  导入路径穿越 → 400 拒绝
T-M9  General Engine 执行已安装 skill → review_runs.engine_profile = general_flexible
T-M10 三级加载：metadata → body → references 按需读取
T-M11 未安装的 skill 不能用于创建 review → 400
```

### 10.4 KB 绑定测试

```
T-K1  bind-existing 成功
T-K2  enabled=false 的 KB 不参与 retrieve_evidence
T-K3  priority 排序影响检索结果
```

### 10.5 回归测试

```
T-REG  全量现有 204+ 单测通过（零回归）
```

---

## 12. PR 序列（可执行）

### PR1: DB migration + 双 skill 模型基座
**分支**：`feat/dual-skill-model`

| 文件 | 操作 |
|------|------|
| `backend/app/core/database_pg.py` | 加 execution_profile, pack_format, skill_md_path, enabled, priority, engine_profile, skill_snapshot_json |
| `backend/app/core/config.py` | 加 4 个 Feature Flag |
| `backend/app/services/skill_service.py` | create/update skill 接受新字段 |
| `backend/app/api/v1/skills.py` | POST/GET skills 扩展参数 |
| `backend/tests/unit/test_dual_skill_model.py` | 存量默认值 + 新字段读写 |

**验收**：存量流程不变，新字段可读写，全量单测通过。

---

### PR2: Profile Router
**分支**：`feat/profile-router`
**依赖**：PR1

| 文件 | 操作 |
|------|------|
| `backend/app/graph/profile_router.py` | 新增路由函数 + 红线校验 |
| `backend/app/services/review_service.py` | Feature Flag 控制下调用 router |
| `backend/tests/unit/test_profile_router.py` | T-R1 ~ T-R3 |

**验收**：Flag off = 行为不变；Flag on + medical = ReviewWorkflow；Flag on + general = 501（engine 未实现）。

---

### PR3: KB 绑定增强
**分支**：`feat/kb-flex-binding`
**依赖**：PR1

| 文件 | 操作 |
|------|------|
| `backend/app/services/kb_service.py` | get_selectable_kb, bind_existing, update_binding |
| `backend/app/api/v1/kb.py` | 3 个新端点 |
| `backend/app/retrieval/pg_qdrant_stack.py` | 检索时按 enabled 过滤 + priority 排序 |
| `backend/tests/unit/test_kb_flex_binding.py` | T-K1 ~ T-K3 |
| `frontend/src/app/(admin)/skills/[skillId]/page.tsx` | "从已有库选择"UI |

**验收**：两种绑定方式可用，enabled/priority 生效。

---

### PR4: Skill 市场（管理员导入 + 用户安装）
**分支**：`feat/skill-market`
**依赖**：PR1

| 文件 | 操作 |
|------|------|
| `backend/app/core/database_pg.py` | 新增 skill_market_listings + skill_installs 表 |
| `backend/app/services/market_service.py` | 新增：GitHub 源浏览 + 导入 + listing CRUD + 安装/卸载 |
| `backend/app/services/agent_skill_service.py` | 新增：git clone + SKILL.md frontmatter 解析 + 安全校验 |
| `backend/app/api/v1/market.py` | 新增：10 个市场端点（§8.1） |
| `backend/app/core/config.py` | GitHub 源预配置（`SKILL_MARKET_GITHUB_SOURCES`） |
| `backend/tests/unit/test_skill_market.py` | T-M1 ~ T-M11 |
| `frontend/src/app/(admin)/market/` | 管理员：GitHub 浏览器 + 导入管理 |
| `frontend/src/app/(reviewer)/market/` | 用户：市场浏览 + 安装 |

**验收**：
1. 管理员可浏览 GitHub 源 → 选中导入 → 审核发布
2. 普通用户仅看到 published listings → 可安装/卸载
3. 导入时安全校验全部通过（缺字段/路径穿越/超大包 → 拒绝）
4. 未安装的 skill 不能用于创建 review

---

### PR5: General Engine
**分支**：`feat/general-engine`
**依赖**：PR2 + PR4

| 文件 | 操作 |
|------|------|
| `backend/app/graph/general_workflow.py` | 新增：GeneralWorkflow（load → inject → execute → finalize） |
| `backend/app/core/extensions_config.py` | 新增：MCP 配置加载 + profile 过滤 |
| `backend/app/services/review_service.py` | router general 分支接入 GeneralWorkflow |
| `backend/tests/unit/test_general_engine.py` | General run 执行 + 三级加载 + medical 零回归 |

**验收**：
1. 用户安装的 general skill 可通过 `POST /reviews` 执行
2. review_runs.engine_profile = general_flexible
3. General engine 不经过 evidence gate
4. medical 全量单测零回归

---

### PR6: LinearRAG 集成
**分支**：`feat/linearrag`
**依赖**：PR1（可与 PR2-PR5 并行开发）

| 文件 | 操作 |
|------|------|
| `backend/app/core/database_pg.py` | 新增 trigraph_entities + trigraph_edges 表 |
| `backend/app/retrieval/linearrag/` | 新增目录 |
| `backend/app/retrieval/linearrag/__init__.py` | |
| `backend/app/retrieval/linearrag/trigraph_builder.py` | Tri-Graph 构建（spaCy NER + 邻接矩阵） |
| `backend/app/retrieval/linearrag/entity_activation.py` | Stage 1：实体激活 + 语义桥接 |
| `backend/app/retrieval/linearrag/passage_retrieval.py` | Stage 2：PageRank + passage 排序 |
| `backend/app/retrieval/linearrag/medical_ner.py` | 中文医疗 NER 适配（spaCy + 药物词典） |
| `backend/app/graph/nodes/retrieve_evidence.py` | Feature Flag 下调用 LinearRAG 检索替代 hybrid search |
| `backend/app/services/kb_service.py` | KB 索引流程加入 Tri-Graph 构建步骤 |
| `backend/tests/unit/test_linearrag.py` | T-L1 ~ T-L5 |

**验收**：Flag on 时 KB 检索走 LinearRAG，case 检索走 hybrid；Flag off 时全走 hybrid；检索精度 ≥ 现有基线。

---

### PR 依赖图

```
PR1 (DB 基座)
 ├── PR2 (Profile Router)
 │    └── PR5 (General Engine) ←── PR4 (市场)
 ├── PR3 (KB 绑定)    [与 PR2/PR4 并行]
 ├── PR4 (Skill 市场)  [与 PR2/PR3 并行，仅依赖 PR1]
 └── PR6 (LinearRAG)   [与所有 PR 并行，仅依赖 PR1]
```

**并行开发策略**：
- PR2 / PR3 / PR4 / PR6 仅依赖 PR1，可同时开发
- PR5 (General Engine) 需要 PR2 (Router) + PR4 (市场) 先合并，是最后一个 PR

---

## 13. 与 Codex 原方案的差异对照

| 维度 | Codex 原方案 | 本方案 |
|------|------------|--------|
| Skill 格式 | 自定义 `.skill` 包 | 行业标准 Agent Skills（SKILL.md） |
| 市场 | 自建，但与 GitHub 生态脱节 | 自建 + GitHub 源浏览导入（管理员策划，用户消费） |
| 安装 | 自建 skill_package_service 复杂状态机 | git clone + frontmatter 解析（简单可靠） |
| deer-flow 融合 | 需要"适配器" | 无需适配（格式本来就一致，作为 GitHub 源之一导入） |
| DB 新表 | 3 张（market_listings + installs + snapshots） | 4 张（market_listings + installs + trigraph×2） |
| DB 新字段 | 28 个 | 7 个 |
| 新 API | 12 个 | 13 个（含市场 10 + KB 3） |
| Progressive Loading | 自建 loader + builder | Agent Skills 规范内建 |
| 检索改进 | 未涉及 | LinearRAG（Tri-Graph + 两阶段检索） |
| auth 依赖 | 全面依赖 | **可渐进**：auth 前用 default user，auth 后切真实用户 |
| 总 PR 数 | 未拆分 | 6 PR，可并行开发 |

---

## 14. 后续扩展路径（本期不做）

| 扩展项 | 触发条件 | 依赖 |
|--------|---------|------|
| Auth 系统（user 表 + JWT） | 多用户部署 | 独立 |
| owner_id / visibility 真实化 | Auth 完成后 | Auth PR |
| 组织级权限（org） | 多科室部署 | Auth PR |
| 市场评分/评论 | 用户量增长 | Auth + 市场 |
| MCP 动态 reload | 扩展工具变多后 | General Engine |
| Subagent 并发编排 | General Engine 成熟后 | General Engine |
| 记忆/摘要中间件 | General Engine 成熟后 | General Engine |

---

## 15. 验收标准（Definition of Done）

1. **管理员**可在系统中浏览 GitHub Skill 源（n-skills / anthropics / deer-flow 等），选中后导入到内部市场。
2. **管理员**可审核并发布/下架市场中的 skill。
3. **普通用户**仅看到内部市场中已发布的 skills，可安装/卸载。
4. 用户安装的 `general` skill 可通过 `POST /reviews` 执行，路由到 General Engine。
5. Medical skill 流程完全不变，检索层可切换到 LinearRAG（Feature Flag）。
6. KB 绑定支持"从已有库选择" + enabled/priority 控制。
7. 所有现有单测通过（零回归）。
8. 红线 R1-R9 无违反（有对应测试）。
9. deer-flow 仓库可作为 GitHub 源之一，其 skill 可正常导入并使用。

---

## 参考资料

- [Agent Skills 规范](https://agentskills.io/specification)
- [Agent Skills 概览](https://agentskills.io/home)
- [Anthropic 官方 Skills 仓库](https://github.com/anthropics/skills)
- [OpenSkills CLI](https://github.com/numman-ali/openskills)
- [n-skills 市场](https://github.com/numman-ali/n-skills)
- [vercel-labs/skills CLI](https://github.com/vercel-labs/skills)
- [deer-flow 仓库](https://github.com/bytedance/deer-flow)
- [LinearRAG 论文](https://arxiv.org/abs/2510.10114)（ICLR'26）
- [LinearRAG 代码](https://github.com/DEEP-PolyU/LinearRAG)
- Codex 原方案：`tasks/multitenant-skill-kb-marketplace-plan-2026-02-28.md`
- Claude 前次评审：`tasks/multitenant-skill-kb-marketplace-review-2026-02-28.md`
- Claude 6 问评审：`tasks/multitenant-plan-6-questions-review-2026-02-28.md`
- Claude 生态分析：`tasks/agent-skills-ecosystem-analysis-2026-02-28.md`

---

## Codex 严格评审（2026-02-28，回写）

本节为对本方案的代码基线对照评审。结论：方向可行，但当前版本仍有阻断项，不能直接开工。

### A. 阻断项（P0，必须先修）

1. `general` 复用 `POST /reviews` 与现有请求契约冲突。  
   - 现状：`CreateReviewRequest.review_types` 限定为 4 个医疗枚举，且服务层强校验 selected skills 必须匹配 `applicable_review_type`。  
   - 影响：`general` skill 无法按本方案声明路径正常创建/执行。  
   - 必修：新增独立 general 请求契约与端点（或完整改造 `POST /reviews` 的 schema + 校验链，且保证 medical 零回归）。

2. `general` 声明“不走 evidence gate”，但现有流程在路由前统一执行 `_assert_kb_bindings_ready`。  
   - 现状：`create_review/create_review_with_progress` 在 workflow 启动前都会执行 KB 严格校验。  
   - 影响：`general` 会被误阻断。  
   - 必修：将 KB 严格校验移动到 medical 分支内，general 分支显式跳过。

3. 管理员/普通用户权限模型与“auth 前固定用户”矛盾。  
   - 现状：方案要求管理员独享 GitHub 导入与发布，但同时声明 auth 前 `user_id='default'`。  
   - 影响：无法形成真实权限边界，存在越权风险。  
   - 必修：本期至少引入最小管理鉴权（admin token + allowlist + 审计）；否则不得开放 GitHub 导入接口。

### B. 高风险项（P1，建议本轮修订）

1. `.skills/general` 作为运行时主存储存在多实例一致性风险。  
   - 风险：API/worker/多副本部署下目录不同步。  
   - 建议：将 Skill 资源纳入对象存储或统一持久卷，并在 DB 存储 content hash + source snapshot。

2. `skill_category` 直接改为 `medical|general`，缺少对存量 `drug|disease` 的迁移兼容策略。  
   - 风险：筛选、导入、历史数据语义混乱。  
   - 建议：本期先保留旧分类语义，新增 `execution_profile` 作为路由主依据；分类值域迁移单独立项。

3. LinearRAG 与市场/双引擎同批推进，范围耦合过大。  
   - 风险：交付不稳定，问题定位困难。  
   - 建议：LinearRAG 拆为独立里程碑（Wave 3 或单独 epic），先完成双引擎与市场闭环。

### C. 一致性问题（P2，建议修正）

1. 文档内部执行口径不一致：PR1 写“加 4 个 Feature Flag”，配置节定义 5 个。  
2. 若坚持“review_runs 持久化 `engine_profile`”，需补充响应 DTO 和导出接口字段对齐说明。

### D. 建议的修订后执行顺序（替换当前 PR 序）

1. PR1：DB 最小基座（`execution_profile`、市场表、安装表、`review_runs.engine_profile`）。  
2. PR2：Profile Router（仅 medical 通路，general 返回 501）。  
3. PR3：最小管理员鉴权与市场只读浏览（无 GitHub 导入）。  
4. PR4：市场安装闭环（内部 listing -> install）。  
5. PR5：General 独立执行端点与 workflow（不复用医疗 `CreateReviewRequest`）。  
6. PR6：GitHub 导入器（管理员专用）。  
7. PR7：LinearRAG（独立 feature flag，单独验收）。

### E. 本方案解锁条件（全部满足才可开工）

1. 明确 `general` 请求契约（独立端点或改造后的统一端点）并给出兼容策略。  
2. 明确 medical/general 的 KB 校验分支位置与伪代码。  
3. 明确本期管理员鉴权方案（即使是最小实现）。  
4. 明确 LinearRAG 是否拆期；若不拆期，需单独给出资源与风险兜底。

### F. 红线再确认（不变）

1. 禁止使用 deer-flow 替代 yxdp2 医疗主流程。  
2. 禁止将医疗点评改为通用 agent 自由推理。  
3. 禁止外部 Skill 直接标记为 `medical` 上线。  
4. 禁止绕过证据门控与审计快照。
