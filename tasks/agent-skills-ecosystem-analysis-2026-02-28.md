# Agent Skills 生态分析与融合建议（Claude）

> 日期：2026-02-28
> 背景：用户提出是否应融合 OpenSkills + n-skills 来替代 Codex 方案中的自建市场

---

## 1. 生态全景（事实校验）

### 1.1 Agent Skills 开放标准

[Agent Skills](https://agentskills.io/) 是 **Anthropic 发起的开放规范**，已被 30+ 平台原生支持：

| 平台 | 支持方式 |
|------|---------|
| Claude Code | 原生 `/skill` + `.claude/skills/` |
| OpenAI Codex | `/home/oai/skills/` 原生加载 |
| GitHub Copilot | AGENTS.md 发现 |
| Cursor | `.cursor/skills/` |
| Gemini CLI | 原生支持 |
| VS Code | 原生支持 |
| JetBrains Junie | 原生支持 |
| deer-flow | `skills/public/` + `skills/custom/`（同格式） |

**规范核心**：

```
skill-name/
├── SKILL.md          # 必须：YAML frontmatter + Markdown 指令
├── scripts/          # 可选：可执行脚本
├── references/       # 可选：参考文档（按需加载）
└── assets/           # 可选：静态资源
```

SKILL.md frontmatter:
```yaml
---
name: skill-name          # 必须，小写+连字符，≤64 字符
description: ...          # 必须，≤1024 字符
license: Apache-2.0       # 可选
compatibility: ...        # 可选，环境要求
metadata:                 # 可选，扩展元数据
  author: example-org
  version: "1.0"
allowed-tools: Bash Read  # 可选（实验性），预授权工具
---

[Markdown 指令体]
```

**Progressive Disclosure（三级加载）**：
1. **元数据**（~100 tokens）：启动时加载所有 skill 的 name + description
2. **指令体**（<5000 tokens）：激活时加载 SKILL.md 全文
3. **资源**（按需）：references/scripts/assets 仅在需要时读取

### 1.2 OpenSkills

[OpenSkills](https://github.com/numman-ali/openskills) — 通用 skill 安装 CLI：

```bash
npx openskills install anthropics/skills     # 从 Anthropic 官方仓库
npx openskills install numman-ali/n-skills   # 从 n-skills 市场
npx openskills install ./local-skills/       # 本地路径
npx openskills install git@github.com:org/private.git  # 私有仓库
npx openskills list                          # 已安装列表
npx openskills sync                          # 同步更新
```

核心能力：从任意 Git 仓库拉取 SKILL.md → 放入 `.claude/skills/`（或 `.agent/skills/`）→ 生成 `<available_skills>` XML 注入系统提示词。

### 1.3 n-skills

[n-skills](https://github.com/numman-ali/n-skills) — 策划精选的 skill 市场：

- 分类：workflow / tools / automation / development / productivity / data / documentation
- 质量门槛：仅收录"high-quality, real value-add"项目
- 安装：`openskills install numman-ali/n-skills` 或 Claude Code `/plugin install`

### 1.4 vercel-labs/skills

[vercel-labs/skills](https://github.com/vercel-labs/skills) — 另一个 CLI 实现：

```bash
npx skills add owner/repo        # 安装
npx skills find "query"          # 搜索
npx skills list                  # 列表
npx skills init my-skill         # 创建模板
```

支持 40+ agent，安装方式支持 symlink（推荐）或文件复制。

### 1.5 deer-flow 的 skill 系统

deer-flow 的 skill 就是 `skills/public/` 和 `skills/custom/` 目录下的 SKILL.md 文件。**格式与 Agent Skills 规范基本一致**，但 deer-flow 没有实现安装/市场/版本管理 — 它只是从目录读文件。

---

## 2. 关键洞察：两种完全不同的 "Skill"

**这是整个分析最重要的结论。**

| 维度 | Agent Skills（行业标准） | yxdp2 Medical Skill（现有） |
|------|------------------------|---------------------------|
| 本质 | **提示词注入** — SKILL.md 内容作为 LLM context | **编译型 DSL** — rule_templates → compiled_dsl → 引擎执行 |
| 执行方式 | LLM 读指令后自由推理 + 调用工具 | LangGraph 固定图节点顺序执行 |
| 证据要求 | 无 | 必须绑定 KB、检索证据、evidence gate |
| 持久化 | 文件系统目录 | PostgreSQL（skills + skill_versions + bindings） |
| 版本管理 | metadata.version 字段（可选） | 数据库版本链 + is_published + validation_result |
| 质量保障 | 靠 skill 作者写好指令 | compile → validate → publish 流水线 |
| 输出约束 | 无结构约束 | finding_type + risk_level + evidence[] + blocked 语义 |

**结论：Agent Skills 格式适合 `general` profile，但绝不能替代 `medical` profile 的编译型 skill。**

---

## 3. 对 Codex 方案的影响

### 3.1 可以砍掉的自建部分

| Codex 方案自建项 | 替代方案 | 节省 |
|-----------------|---------|------|
| §5.5 `skill_market_listings` 表 | 不需要。"市场"就是 GitHub 仓库（n-skills 等） | 省 1 张表 + listing 审核流 |
| §5.6 `skill_installs` 表 | 不需要。安装 = 从 Git 拉取 SKILL.md 到本地目录 | 省 1 张表 + install 状态机 |
| §8 整个市场体系 | OpenSkills/vercel-skills 已做好，直接复用 | 省 ~2 周工作量 |
| §21.2-A `skill_package_service.py` 安装状态机 | 后端调用 `openskills install` 或自行 git clone + 解析 SKILL.md frontmatter | 大幅简化 |
| §21.2-E Progressive Loading 自建 | Agent Skills 规范已内建三级加载，照搬即可 | 省 `skill_runtime_loader.py` |
| §8.2 "deer-flow 适配器" | 不需要。deer-flow 的 skill 本身就是 Agent Skills 格式 | 省适配层 |

### 3.2 必须保留的自建部分

| 保留项 | 理由 |
|--------|------|
| `medical` skill 的编译型 DSL 流水线 | Agent Skills 格式无法表达结构化医疗规则 |
| skill_versions 表 + 发布流程 | medical skill 需要版本控制 + 质量门禁 |
| skill_kb_bindings | medical skill 的证据绑定，Agent Skills 没有此概念 |
| Profile Router | 区分 medical/general 的核心路由 |
| evidence gate / blocked / insufficient | 红线，不可替代 |

### 3.3 需要新建的桥接部分

| 新建项 | 说明 |
|--------|------|
| `general` skill 目录管理 | 管理 `.skills/general/` 目录下的 SKILL.md 文件 |
| Agent Skills → DB 元数据同步 | 从 SKILL.md frontmatter 提取 name/description/version 写入 `skills` 表 |
| General Engine | 简单的 LLM + Tools 图，注入 SKILL.md 内容作为 system prompt |

---

## 4. 重构后的架构建议

### 4.1 双 Skill 模型

```
┌─────────────────────────────────────────────┐
│              Skill Registry (统一)            │
│                                             │
│  ┌──────────────────┐  ┌──────────────────┐ │
│  │  Medical Skills   │  │  General Skills  │ │
│  │  (编译型 DSL)      │  │  (Agent Skills)  │ │
│  │                  │  │                  │ │
│  │  - DB 版本管理     │  │  - SKILL.md 文件  │ │
│  │  - KB 绑定        │  │  - scripts/refs  │ │
│  │  - compile/valid  │  │  - 三级加载       │ │
│  │  - evidence gate  │  │  - 无证据约束     │ │
│  └──────┬───────────┘  └──────┬───────────┘ │
│         │                     │             │
│         ▼                     ▼             │
│  Medical Engine         General Engine      │
│  (现有 LangGraph)        (LLM + Tools)      │
└─────────────────────────────────────────────┘
```

### 4.2 General Skill 生命周期

```
安装来源                    本地管理              运行时
─────────                 ──────              ────

GitHub repo              .skills/general/     General Engine
(n-skills/               ├── research/        ┌─────────┐
 anthropics/skills/       │   └── SKILL.md    │ 1. 加载   │
 自建私有仓库)      ──→    ├── report-gen/     │ metadata │
                         │   ├── SKILL.md    │          │
openskills install       │   ├── scripts/    │ 2. 注入   │
npx skills add           │   └── references/ │ 指令到    │
后端 API 安装      ──→    └── data-analysis/  │ prompt   │
                              └── SKILL.md   │          │
手动放文件         ──→                         │ 3. LLM   │
                                             │ 推理执行  │
                                             └─────────┘
```

### 4.3 Medical Skill 生命周期（不变）

```
导入                  编译发布               运行时
────                 ──────               ────

Markdown 文档         skill_service         ReviewWorkflow
import-markdown ──→  compile ──→           (16 节点 LangGraph)
                     validate ──→          ├── load_skill_version
                     publish ──→           ├── run_skill_reasoning
                                           ├── retrieve_evidence
                     DB: skills/           ├── bind_evidence
                     skill_versions/       ├── evidence gate
                     skill_kb_bindings     ├── assess_findings
                                           └── generate_report
```

### 4.4 统一注册表

两种 skill 都注册到 `skills` 表，但字段使用不同：

| 字段 | medical | general |
|------|---------|---------|
| `skill_category` | `medical` | `general` |
| `execution_profile` | `medical_strict` | `general_flexible` |
| `skill_versions.compiled_dsl_json` | 编译结果 | NULL |
| `skill_versions.rule_templates_json` | 规则模板 | NULL |
| `skill_versions.pack_format` | `native_json` | `agent_skill` |
| skill_kb_bindings | 有绑定 | 无绑定（或可选弱绑定） |
| **SKILL.md 路径** | 不适用 | `.skills/general/{name}/SKILL.md` |

新增字段：`skill_versions.skill_md_path`（general only，指向 SKILL.md 文件路径）

---

## 5. 回答核心问题

### "融合 OpenSkills + n-skills 是否让 deer-flow 融合更好？"

**是的，而且它从根本上改变了方案定位。**

| 维度 | Codex 原方案 | 融合 Agent Skills 生态后 |
|------|------------|----------------------|
| 市场 | 自建 market_listings + installs（~3 周） | 直接用 n-skills / GitHub 仓库作为源（0 周） |
| 安装 | 自建 skill_package_service 状态机（~2 周） | 后端封装 `git clone` + 解析 frontmatter（~2 天） |
| 包格式 | 自定义 `.skill` 格式 | Agent Skills 标准格式（SKILL.md + scripts/ + refs/） |
| deer-flow 兼容 | 需要"适配器" | **原生兼容**，deer-flow 的 skill 就是 Agent Skills 格式 |
| 生态广度 | 仅 yxdp2 内部 | 30+ 平台的 skill 生态，开箱可用 |
| Progressive Loading | 自建 loader + prompt_builder | 规范内建三级加载，照抄即可 |
| 质量保障 | 需自建审核流 | n-skills 已有策划筛选；anthropics/skills 有官方质量 |

### 核心收益

1. **砍掉 ~60% 的自建工作量** — 不再需要自建市场、安装状态机、包格式、适配器
2. **原生兼容 deer-flow** — 不需要专门"融合"，因为 deer-flow 用的就是同一个规范
3. **站在行业标准上** — 30+ 平台的 skill 可直接使用，未来生态持续扩展
4. **清晰的双 skill 边界** — medical 保持自研 DSL，general 采用行业标准，不再混淆

### 需要注意的边界

1. **Agent Skills 是给 AI 编码助手设计的**，不是给医疗 pipeline 设计的。不要试图用 SKILL.md 格式重写 medical skill
2. **OpenSkills 是 CLI 工具**（`npx openskills install`），yxdp2 是 Web 应用。需要后端封装安装逻辑（API 调用 git clone），而不是直接跑 npx
3. **n-skills 的 skill 类型**（workflow/tools/automation）与医疗无关。general engine 需要判断哪些 skill 对你的用户有价值

---

## 6. 修订后的 PR 序列

基于 Agent Skills 生态融入，原 6 PR → 5 PR，总工期缩短。

### PR1: DB migration + 双 skill 模型基座（不变）
- `skills` 表加 `execution_profile`
- `skill_versions` 表加 `pack_format` + `skill_md_path`
- `skill_kb_bindings` 加 `enabled` + `priority`
- `review_runs` 加 `engine_profile`

### PR2: Profile Router（不变）
- `profile_router.py` — category → engine 路由
- Feature Flag 控制

### PR3: KB 绑定增强（不变）
- bind-existing + selectable + enabled/priority

### PR4: Agent Skills 安装 + 管理（替代原 PR4 ".skill 导入"）
- **新增** `backend/app/services/agent_skill_service.py`
  - `install_from_git(repo_url, skill_name)` — git clone → 解析 SKILL.md frontmatter → 注册到 skills 表（category=general）
  - `install_from_local(path)` — 本地目录导入
  - `list_available_sources()` — 返回预配置的 skill 源（n-skills 等）
  - `sync_installed()` — 同步 .skills/general/ 目录与 DB
- **新增** `POST /api/v1/skills/install-agent-skill` — 安装 general skill
- **新增** `GET /api/v1/skills/agent-skill-sources` — 可用 skill 源列表
- 测试：正常安装 / 无效 SKILL.md 拒绝 / frontmatter 缺字段拒绝

### PR5: General Engine MVP（替代原 PR5+PR6）
- **新增** `backend/app/graph/general_workflow.py`
  - 三级加载：metadata → SKILL.md 指令 → references/scripts
  - 简单图：inject_skill_prompt → llm_execute → format_output
  - MCP 工具在此图中注入（不碰 ReviewWorkflow）
- review_service.py 路由到 GeneralWorkflow
- 测试：general run 执行 + medical 零回归

### 砍掉的 PR
- ~~PR5 MCP Registry~~ → 合并到 PR5 General Engine，简单的 `extensions_config.json` 加载
- ~~skill_market_listings 表~~ → 不需要
- ~~skill_installs 表~~ → 不需要
- ~~skill_package_service.py 安装状态机~~ → 简化为 git clone + frontmatter 解析
- ~~deer-flow 适配器~~ → 不需要

---

## 7. 与 LinearRAG 的兼容性

用户提到接下来要融入 LinearRAG 提升能力。Agent Skills 生态与 LinearRAG 正交：

- LinearRAG 改造的是 **medical engine 的检索层**（retrieve_evidence 节点内部）
- Agent Skills 影响的是 **general engine 的 skill 加载层**
- 两者不冲突，可以并行推进

唯一需要注意：如果 LinearRAG 改变了 `retrieve_evidence` 的接口签名，Profile Router 需要确保 medical 路径正确调用新接口。

---

## 参考资料

- [Agent Skills 规范](https://agentskills.io/specification)
- [Agent Skills 概览](https://agentskills.io/home)
- [Anthropic 官方 Skills 仓库](https://github.com/anthropics/skills)
- [OpenSkills CLI](https://github.com/numman-ali/openskills)
- [n-skills 市场](https://github.com/numman-ali/n-skills)
- [vercel-labs/skills CLI](https://github.com/vercel-labs/skills)
- [deer-flow 仓库](https://github.com/bytedance/deer-flow)
- [DeepWiki: DeerFlow MCP 集成](https://deepwiki.com/bytedance/deer-flow/4.3-prompt-system)
