# 方案 6 问评审（Claude，基于代码校验）

> 日期：2026-02-28
> 评审对象：`tasks/multitenant-skill-kb-marketplace-plan-2026-02-28.md`
> 方法：逐项对照代码现状，给出可执行判断

---

## Q1: 是否有任何地方违反红线？

**结论：方案文本层面未违反红线，但有 2 处实现时极易滑坡的灰区。**

### 1.1 方案文本层面：安全

红线 §16.2 + §20 表述清晰：
- `medical` profile 只走医疗严格链路 ✅
- 外部 Skill 不可直接标记 `medical` ✅
- 不绕过证据门控/blocked/insufficient ✅

### 1.2 灰区 A：`execution_profile=mixed`（§3.2）

方案标注"本期不做"，但 **数据模型已预留了 `mixed` 枚举值**（§5.1 第 4 项）。

**风险**：一旦 `mixed` 启用，意味着同一个 run 内既有 medical 节点又有 general 节点，evidence gate 的边界会模糊。`mixed` 到底是"先 medical 后 general 补充"还是"两条并行取并集"？方案没定义语义。

**建议**：DB 枚举中 **不要预留 `mixed`**，`execution_profile` 值域限定为 `medical_strict | general_flexible`。需要时加值比预留空值安全。

### 1.3 灰区 B：§9.2 General Engine "保留可观测与审计"

"保留可观测与审计"不等于"保留证据门控"。但 general engine 的 `run` 结果会写入同一张 `review_runs` 表，前端展示时如果不按 `engine_profile` 区分，用户可能把 general run 的无证据结论当作医疗结论。

**建议**：`review_runs` 表必须记录 `engine_profile`，前端必须在结果页**显著标注** `general` 结论不受证据约束。这应写入红线补充条款。

### 1.4 灰区 C：§21.2-B MCP 工具注入 workflow.py

方案建议在 `workflow.py` 中"按 profile 注入工具集"。当前 `workflow.py` 是 medical 图的唯一构建点（`_build_graph()`，L113-191）。如果在这里加 MCP 工具注入逻辑，稍有不慎就会把 MCP 工具暴露给 medical 图。

**建议**：MCP 工具注入必须放在 general engine 的独立图构建函数中，**绝不改 `ReviewWorkflow._build_graph()`**。

### 1.5 红线补充建议（3 条追加）

| # | 补充红线 |
|---|---------|
| R5 | `execution_profile` 枚举不预留 `mixed`，需要时显式加值 |
| R6 | `review_runs` 必须持久化 `engine_profile`，前端必须显著区分 medical/general 结论 |
| R7 | `ReviewWorkflow._build_graph()` 禁止注入 MCP/general 工具节点 |

---

## Q2: Wave 1 能否不改 medical 主链路独立上线？

**结论：可以，但需要调整 Wave 1 范围。原方案的 W1-4（权限/审计/回滚链路打通）依赖 auth 系统，必须拆出。**

### 2.1 可独立上线的部分

| 子项 | 是否独立于 medical | 说明 |
|------|-------------------|------|
| W1-1 `.skill` 包导入 | ✅ 独立 | 新增 `skill_package_service.py`，复用 `skill_service.py` 的版本创建能力，不改现有 import-markdown 流程 |
| W1-2 扩展配置 | ✅ 独立 | 新增 `extensions_config.py`，JSON 配置文件，不改 `config.py` 中的现有开关 |
| W1-3 MCP registry | ⚠️ 条件独立 | 必须确保 MCP 工具**仅注入 general 图**，不改 `ReviewWorkflow._build_graph()` |
| W1-4 权限/审计/回滚 | ❌ 依赖 auth | 当前无 user 表、无 JWT、无 auth middleware，权限链路无法打通 |

### 2.2 调整后的 Wave 1 范围

```
Wave 1a（无 auth 依赖，可立即开工）:
  - skills 表加 skill_category + execution_profile 字段（默认 medical_strict）
  - Profile Router 骨架（Feature Flag 控制，默认关闭，开启后按 category 路由）
  - .skill 包解析 + 导入（仅 admin 操作，无需 owner_id）
  - extensions_config.json + MCP registry（仅 general profile 可用）
  - skill_kb_bindings 加 enabled + priority 字段
  - KB "从已有库选择绑定" API

Wave 1b（依赖 auth，后续做）:
  - user 表 + JWT auth middleware
  - owner_id / visibility / trust_level
  - 内部市场 listing + install
```

### 2.3 对 medical 主链路的零影响证明

当前入口链路：
```
create_review_with_progress → _assert_selected_skills → _build_workflow_state → ReviewWorkflow(conn).run(state)
```

Wave 1a 改动不碰这条链路中的任何函数。Profile Router 在 `FEATURE_SKILL_PROFILE_ROUTER=false`（默认）时，`create_review_with_progress` 行为完全不变。只有显式开启 Feature Flag + 创建 `general` 类型 skill 时，才会走新路径。

---

## Q3: 数据模型最小可行性，哪些字段可后移？

**结论：方案 §5 共提出 28 个新字段 + 3 张新表。最小可行只需 7 个字段 + 0 张新表。**

### 3.1 本期必须（7 个字段）

| 表 | 字段 | 理由 |
|----|------|------|
| `skills` | `skill_category` | **已存在！** 当前值域是 review_type 相关，需扩展为 `medical \| general` |
| `skills` | `execution_profile` | 路由核心字段，`medical_strict \| general_flexible` |
| `skill_versions` | `pack_format` | 区分 `native_json`（现有）和 `skill_md_package`（.skill 导入） |
| `skill_kb_bindings` | `enabled` | KB 启停控制，当前无此能力 |
| `skill_kb_bindings` | `priority` | 多 KB 优先级，检索质量收敛直接需要 |
| `review_runs` | `engine_profile` | 审计必须字段，区分 medical/general 结论 |
| `review_runs` | `skill_snapshot_json` | 运行快照，已在 canonical §7 计划中 |

### 3.2 可后移到 auth 阶段（13 个字段）

| 表 | 字段 | 后移理由 |
|----|------|---------|
| `skills` | `owner_id` | 无 auth 则无 owner |
| `skills` | `visibility` | 无 auth 则无权限边界 |
| `skills` | `source_type` | 内部/外部市场区分，市场上线前不需要 |
| `skills` | `source_uri` | 同上 |
| `skills` | `trust_level` | 需要权限体系配合 |
| `skills` | `is_verified` | 需要审核流配合 |
| `kb_documents` | `owner_id` | 无 auth |
| `kb_documents` | `visibility` | 无 auth |
| `kb_documents` | `source_type` | 当前仅 upload |
| `kb_documents` | `trust_level` | 需要权限体系 |
| `kb_documents` | `domain_tags` | 好功能但非阻塞 |
| `skill_kb_bindings` | `binding_source` | 可用 API 路由隐式表达 |
| `skill_kb_bindings` | `binding_scope` | 无 auth |

### 3.3 可后移到市场阶段（8 个字段 + 3 张表整体延后）

| 项目 | 后移理由 |
|------|---------|
| `skill_versions.compatibility` | 无外部包则无兼容性问题 |
| `skill_versions.release_channel` | alpha/beta/stable 区分在单团队阶段无意义 |
| `skill_versions.signature` | 方案已标"可选" |
| `skill_kb_bindings.snapshot_policy` | 可硬编码默认开启 |
| **整张** `skill_market_listings` | 市场阶段建表 |
| **整张** `skill_installs` | 市场阶段建表 |
| **整张** `run_snapshots` | `review_runs.skill_snapshot_json` 已满足 MVP 需求 |

### 3.4 migration 策略

```sql
-- Wave 1a migration（7 个字段，幂等）
ALTER TABLE skills ADD COLUMN IF NOT EXISTS execution_profile VARCHAR DEFAULT 'medical_strict';
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS pack_format VARCHAR DEFAULT 'native_json';
ALTER TABLE skill_kb_bindings ADD COLUMN IF NOT EXISTS enabled BOOLEAN DEFAULT TRUE;
ALTER TABLE skill_kb_bindings ADD COLUMN IF NOT EXISTS priority INTEGER DEFAULT 0;
ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS engine_profile VARCHAR DEFAULT 'medical_strict';
ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS skill_snapshot_json TEXT;
-- skill_category 已存在，需更新值域约束（如有）
```

回滚：这些字段全是 `ADD COLUMN + DEFAULT`，回滚只需代码回退，不需 DROP COLUMN。

---

## Q4: API 端点优先级排序

**结论：方案 §10 列了 12 个新端点。先做 5 个，延后 7 个。**

### 4.1 第一批（Wave 1a，无 auth 依赖）

| # | 端点 | 优先级 | 理由 |
|---|------|--------|------|
| 1 | `PATCH /api/v1/skills/{id}` 扩展 | P0 | 现有 create 端点扩展 `skill_category` + `execution_profile` 参数，改动最小 |
| 2 | `POST /api/v1/skills/import-package` | P0 | `.skill` 包导入，Wave 1 核心交付 |
| 3 | `POST /api/v1/skills/{id}/kb/bind-existing` | P0 | "从已有库选择绑定"，最高频 UX 改进 |
| 4 | `GET /api/v1/kb/selectable` | P0 | 配合 bind-existing 的候选列表 |
| 5 | `PATCH /api/v1/skills/{id}/kb/bindings/{binding_id}` | P1 | 启停/优先级调整 |

### 4.2 延后（Wave 1b+ / 市场阶段）

| # | 端点 | 延后理由 |
|---|------|---------|
| 6 | `POST /api/v1/skills/{id}/publish` 市场发布 | 依赖 market_listings 表 + auth |
| 7 | `POST /api/v1/skills/install` | 依赖 skill_installs 表 + auth |
| 8 | `GET /api/v1/market/skills` | 依赖市场表 |
| 9 | `POST /api/v1/market/skills/{listing_id}/install` | 同上 |
| 10 | `POST /api/v1/kb/upload-and-bind` | 当前已有 `POST /kb/documents` + `POST /skills/{id}/kb-bindings` 两步组合，合并为一步是 UX 优化非阻塞 |
| 11 | `POST /api/v1/reviews` profile 路由信息 | Profile Router 上线后自动携带，不需要新端点 |
| 12 | 运行输出增加 snapshot | 内部逻辑，不需要新端点 |

### 4.3 现有端点改造（比新建更重要）

| 端点 | 改造内容 |
|------|---------|
| `POST /api/v1/skills`（已有） | 接受 `skill_category` + `execution_profile` 参数，默认 `medical` + `medical_strict` |
| `GET /api/v1/skills`（已有） | 支持 `?category=general` 筛选 |
| `GET /api/v1/skills/{id}/versions`（已有） | 返回 `pack_format` 字段 |
| `POST /api/v1/reviews`（已有） | Router 开启后，内部按 `execution_profile` 选图 |

---

## Q5: 测试清单覆盖度评估

**结论：方案 §14 覆盖了 4/6 关键维度，缺 2 个必须维度。**

### 5.1 方案已覆盖 ✅

| 维度 | 方案测试项 | 覆盖度 |
|------|-----------|--------|
| 路由正确性 | "Profile Router 单元测试（类别到引擎映射）" | ✅ 够用 |
| 权限 | "权限测试（visibility + owner + org）" | ⚠️ 延后到有 auth 时再测 |
| 安装安全 | "市场安装测试（内部/外部/恶意包）" | ✅ 够用 |
| 质量回归 | "医疗点评结果质量不下降" | ✅ 但需量化 |

### 5.2 方案缺失 ❌

| 缺失维度 | 必须补充的测试 | 理由 |
|----------|--------------|------|
| **红线隔离** | `test_medical_profile_cannot_use_general_engine`：传入 `medical` skill 但 profile 被篡改为 `general_flexible` 时必须 fail fast | 这是红线的代码化验证，最关键的测试 |
| **Feature Flag 回滚** | `test_feature_flag_off_medical_unchanged`：所有新 Feature Flag 关闭时，medical 流程输出与改造前 bit-identical | 验证回滚安全性 |

### 5.3 补充测试矩阵（建议）

```
T1  Profile Router 映射
    T1a  medical skill → medical_strict engine    ✅ 方案有
    T1b  general skill → general_flexible engine  ✅ 方案有
    T1c  medical skill + profile 篡改 → fail fast ❌ 方案缺
    T1d  unknown category → fail fast             ❌ 方案缺

T2  Feature Flag 隔离
    T2a  FEATURE_SKILL_PROFILE_ROUTER=false → 全部走 medical  ❌ 方案缺
    T2b  FEATURE_GENERAL_ENGINE=false → general skill 创建成功但运行被拒  ❌ 方案缺

T3  .skill 包安全
    T3a  正常包 → 安装成功          ✅ 方案有
    T3b  路径穿越包 → 拒绝          ✅ 方案有
    T3c  恶意脚本包 → 拒绝          ✅ 方案有
    T3d  缺 manifest 包 → 拒绝      ❌ 方案缺

T4  KB 绑定
    T4a  bind-existing 成功          ✅ 方案有
    T4b  enabled=false 的绑定不参与检索  ❌ 方案缺
    T4c  priority 排序影响检索结果     ❌ 方案缺

T5  Medical 回归（最关键）
    T5a  改造前后同一病历 run 输出对比  ✅ 方案有
    T5b  evidence gate 语义不漂移     ✅ 方案有（§14.2）
    T5c  blocked/insufficient 计数一致  ✅ 方案有
    T5d  所有现有 204 个单测通过       ❌ 方案隐含但未明确

T6  快照可复现
    T6a  run_snapshots 内容与运行参数一致  ✅ 方案有
```

---

## Q6: 最小开发切片 PR 序列

**共 6 个 PR，每个可独立合并、独立回滚。**

---

### PR1: DB migration + skill category 扩展
**分支**：`feat/skill-category-profile`

| 文件 | 操作 |
|------|------|
| `backend/app/core/database_pg.py` | 加 `execution_profile`(skills), `pack_format`(skill_versions), `enabled`+`priority`(skill_kb_bindings), `engine_profile`+`skill_snapshot_json`(review_runs) |
| `backend/app/core/config.py` | 加 `FEATURE_SKILL_PROFILE_ROUTER` (默认 false) |
| `backend/app/services/skill_service.py` | create_skill / update_skill 接受新字段 |
| `backend/app/api/v1/skills.py` | POST/PATCH skills 接受 `skill_category` + `execution_profile` |
| `backend/tests/unit/test_skill_category_migration.py` | 新增：T1a/T1b 映射测试 + 存量默认值验证 |

**验收标准**：
1. `init_db()` 幂等执行，新列存在且有默认值
2. 存量 skill 自动获得 `execution_profile=medical_strict`
3. 创建新 skill 可指定 `general` 类型
4. 全量 204+ 现有单测通过（零回归）

**预估**：0.5 天

---

### PR2: Profile Router 骨架
**分支**：`feat/profile-router`
**依赖**：PR1

| 文件 | 操作 |
|------|------|
| `backend/app/graph/profile_router.py` | 新增：`route_by_profile(skill_category, execution_profile) → engine_name`，包含 fail-fast 校验 |
| `backend/app/services/review_service.py` | `create_review_with_progress` 中，Feature Flag 开启时调用 router；关闭时原样走 `ReviewWorkflow` |
| `backend/app/graph/workflow.py` | 不改（红线 R7） |
| `backend/tests/unit/test_profile_router.py` | 新增：T1a-T1d + T2a-T2b |

**验收标准**：
1. `FEATURE_SKILL_PROFILE_ROUTER=false` 时行为 bit-identical
2. `=true` + `medical` skill → 走 `ReviewWorkflow`（现有图）
3. `=true` + `general` skill → 返回 `501 Not Implemented`（general engine 未实现时的安全降级）
4. `medical` skill + profile 被篡改为 `general_flexible` → `400 Bad Request`
5. `review_runs.engine_profile` 写入正确值

**预估**：1 天

---

### PR3: KB 绑定增强（enabled + priority + bind-existing）
**分支**：`feat/kb-flex-binding`
**依赖**：PR1

| 文件 | 操作 |
|------|------|
| `backend/app/services/kb_service.py` | `get_selectable_kb(skill_id)` 新增；绑定查询加 `enabled` 过滤 + `priority` 排序 |
| `backend/app/api/v1/kb.py` | 新增 `GET /kb/selectable`、`POST /skills/{id}/kb/bind-existing`、`PATCH /skills/{id}/kb/bindings/{binding_id}` |
| `backend/app/retrieval/retrieve_evidence.py` | KB 检索时按 `enabled` 过滤 + `priority` 排序（如果当前未做） |
| `backend/tests/unit/test_kb_flex_binding.py` | 新增：T4a-T4c |
| `frontend/src/app/(admin)/skills/[skillId]/page.tsx` | KB 绑定卡片增加"从已有库选择"入口 |

**验收标准**：
1. `GET /kb/selectable` 返回当前可绑定的 KB 列表
2. `POST /skills/{id}/kb/bind-existing` 创建绑定
3. `PATCH .../bindings/{id}` 可切换 enabled / 调整 priority
4. `enabled=false` 的 KB 不参与 `retrieve_evidence` 检索
5. 现有绑定默认 `enabled=true, priority=0`

**预估**：1.5 天

---

### PR4: .skill 包导入
**分支**：`feat/skill-package-import`
**依赖**：PR1

| 文件 | 操作 |
|------|------|
| `backend/app/services/skill_package_service.py` | 新增：包解析状态机（validate manifest → extract SKILL.md → security scan → register skill + version） |
| `backend/app/api/v1/skills.py` | 新增 `POST /skills/import-package`（上传 .zip/.tar.gz） |
| `backend/tests/unit/test_skill_package_import.py` | 新增：T3a-T3d（正常包/路径穿越/恶意脚本/缺 manifest） |
| `backend/tests/fixtures/` | 新增：测试用 .skill 包样本（valid + 3 种 malicious） |

**验收标准**：
1. 上传合法 `.skill` 包 → 创建 skill + version（`pack_format=skill_md_package`）
2. 路径穿越 → 400 + 明确错误信息
3. 恶意脚本 → 400 + 明确错误信息
4. 缺 manifest → 400 + 明确错误信息
5. 导入失败不产生任何 DB 脏数据（事务回滚）

**预估**：2 天

---

### PR5: MCP Registry（仅 general profile）
**分支**：`feat/mcp-registry`
**依赖**：PR2（需要 router 区分 profile）

| 文件 | 操作 |
|------|------|
| `backend/app/core/extensions_config.py` | 新增：加载 `extensions_config.json`，定义 MCP server 配置 schema |
| `backend/app/tools/mcp_registry.py` | 新增：`MCPRegistry` 类，管理 MCP server 连接/reload/工具发现 |
| `backend/app/core/config.py` | 加 `FEATURE_MCP_REGISTRY` (默认 false) |
| `backend/app/graph/workflow.py` | **不改**（红线 R7） |
| `backend/tests/unit/test_mcp_registry.py` | 新增：配置加载/reload/profile 隔离/MCP 不可用不影响 medical |

**验收标准**：
1. `extensions_config.json` 可配置 MCP server（name/transport/endpoint）
2. `MCPRegistry.get_tools(profile="general_flexible")` 返回工具列表
3. `MCPRegistry.get_tools(profile="medical_strict")` 返回空列表
4. MCP server 不可用时 → warning 日志，不影响系统启动
5. `ReviewWorkflow._build_graph()` 无任何改动

**预估**：2 天

---

### PR6: General Engine MVP
**分支**：`feat/general-engine-mvp`
**依赖**：PR2 + PR5

| 文件 | 操作 |
|------|------|
| `backend/app/graph/general_workflow.py` | 新增：简单 LangGraph 子图（plan → execute → summarize），注入 MCP 工具 |
| `backend/app/services/review_service.py` | router 分支：`general` profile → `GeneralWorkflow(conn).run(state)` |
| `backend/app/core/config.py` | 加 `FEATURE_GENERAL_ENGINE` (默认 false) |
| `backend/tests/unit/test_general_engine.py` | 新增：general run 可执行 + 审计记录 + medical 无回归 |

**验收标准**：
1. `FEATURE_GENERAL_ENGINE=true` + `general` skill → 执行 general 图
2. General run 写入 `review_runs`，`engine_profile=general_flexible`
3. General run 不经过 evidence gate / blocked / insufficient 逻辑
4. `FEATURE_GENERAL_ENGINE=false` 时 general skill → 501 Not Implemented
5. 全量 medical 单测通过（零回归）

**预估**：3 天

---

### PR 序列总览

```
PR1 ─────────┬──── PR2 ──── PR5 ──── PR6
（DB+分类）   │   （路由）   （MCP）  （通用引擎）
              │
              └──── PR3
              │   （KB绑定）
              │
              └──── PR4
                  （.skill导入）
```

- PR1 是基座，所有后续 PR 依赖它
- PR2/PR3/PR4 互不依赖，可并行开发
- PR5 依赖 PR2（需要 profile 区分）
- PR6 依赖 PR2 + PR5

**总预估**：~10 天（含测试），其中 PR1-PR4 可在 5 天内完成

---

### 与原方案 Phase 映射

| 原方案 Phase | 对应 PR | 差异 |
|-------------|---------|------|
| Phase A (DB + 兼容) | PR1 | 大幅精简字段（28→7） |
| Phase B (路由 + 双引擎) | PR2 + PR6 | 拆为骨架和引擎两步 |
| Phase C (KB 绑定) | PR3 | 去掉权限过滤（无 auth） |
| Phase D (内部市场) | **延后** | 依赖 auth，不在本批 |
| Phase E (外部市场) | **延后** | 依赖市场 + auth |
| Wave 1 (.skill + MCP) | PR4 + PR5 | 拆为独立 PR |

---

## 附：本评审与前次评审的关系

本文件回答用户指定的 6 个具体问题。前次评审（`multitenant-skill-kb-marketplace-review-2026-02-28.md`）提供 deer-flow 技术事实校验和总体架构意见。两份文件互补，不重复。
