# 通用 Skill 平台 vNext Phase 1 DDL 草稿（2026-04-12）

## 1. 目的

这份文档是 Phase 0 通过后进入 Phase 1 的第一份落库草稿。

它的目标不是一次性写完全部迁移脚本，而是把 V2 方案里已经锁定的 canonical model 与 package substrate，
翻译成**贴近当前代码现实**的 PostgreSQL 增量 DDL 方案。

本草稿直接对齐当前实现基线：

- `backend/app/core/database_pg.py`
- `backend/app/schemas/skills.py`
- `frontend/src/lib/api.ts`

并遵守 Phase 0 已冻结的样板结论：

- Phase 0 基线允许进入 Gate Review
- `STROKE-BLEED-02` 在“家属拒绝治疗 + restart plan 缺失”场景下，当前先冻结为 `issue`
- 该临床边界不影响 Phase 1 DDL 设计

---

## 2. Phase 1 范围

Phase 1 现在正式按 **双轨执行**：

- **Track A：canonical/package 基建**
- **Track B：production candidate 的 model-fit evaluation**

本文件只负责描述 **Track A** 的数据库与接口骨架。  
Track B 的正式计划见：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-model-fit-eval-plan.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-model-fit-eval-plan.md)

Track A 只做以下三类结构工作：

1. 给 `skills` / `skill_versions` 增加 canonical fields
2. 新增 `skill_packages`，把导入包变成一等对象
3. 给运行记录表预留统一 trace 承载位

Track B 则负责：

1. 用 `Qwen3.5 27B`、`Qwen3.5 35B A3B`、`MiniMax 2.5` 跑模型适配评测
2. 评估 `L1 patient_facts`、`L2 event_graph / episodes`、`L3b hybrid signals`
3. 给出 Clinical 自动化 runtime 的上线边界与默认模型建议

Phase 1 **不做**：

- Clinical Engine V2 正式 runtime 表
- `clinical_event` 相关表
- 统一 `skill_runs` 总表
- 删除旧字段
- 把所有 JSON TEXT 一次性迁成 `JSONB`
- 改写现有 review/general 运行链
- 在没有 model-fit 结论前，拍死 Clinical 自动化 runtime 的默认模型与 L2 实现方式

---

## 3. 当前代码基线

### 3.1 已存在的核心表

当前代码里已经有这几个关键锚点：

- `skills`
- `skill_versions`
- `review_runs`
- `general_runs`
- `skill_market_listings`
- `skill_installs`
- `system_settings`

其中：

- `skills` 已承载产品卡级信息，但还混着旧概念：`execution_profile`、`skill_scope`、`capability_type`
- `skill_versions` 已承载版本、bundle、runtime 相关信息，但还没有 canonical runtime bundle 结构
- `skill_market_listings` / `skill_installs` 已可支撑市场与安装，不必在 Phase 1 推倒重建
- `review_runs` / `general_runs` 已是现实存在的两条运行记录线，Phase 1 只做 trace 预留，不做统一总表

### 3.2 当前实现约束

当前仓库的现实约束必须正视：

1. `database_pg.py` 以 SQLAlchemy Core 定义表，再辅以 `ALTER TABLE ... IF NOT EXISTS` 风格做增量迁移
2. 绝大多数结构化 payload 目前以 `TEXT` 存储 JSON 串，而不是 `JSONB`
3. 前端 `api.ts` 已有 `LaunchContract` 类型，但 Skill metadata 仍主要围绕：
   - `execution_profile`
   - `skill_scope`
   - `capability_type`
   - `runtime_mode`
4. 当前 general / clinical 运行记录是分表现实，不适合在 Phase 1 硬并成一张总表

因此，Phase 1 DDL 必须遵守：

- **增量式**
- **兼容式**
- **允许双写**
- **允许旧字段继续工作**

---

## 4. DDL 设计原则

### 4.1 Expand-only

Phase 1 只做：

- 新增表
- 新增列
- 新增索引
- 新增软约束

不做：

- 删列
- 改列名
- 改主键
- 改旧表语义

### 4.2 Canonical fields 先 nullable

对历史 Skill 数据，不要求在 DDL 一落地时就全部补齐 canonical fields。

策略是：

- 数据库层先允许 `NULL`
- 新建 / 新发布流程再强制要求非空
- 读路径优先读 canonical；缺失时从旧字段推断

### 4.3 JSON 继续先用 `TEXT`

虽然从 PostgreSQL 角度看 `JSONB` 更理想，但当前代码广泛使用 `TEXT` + JSON dump/load。

因此 Phase 1 的现实选择是：

- 新增 JSON payload 列继续使用 `TEXT`
- 在文档与服务层强制 schema 版本
- 如后续确实需要数据库级 JSON 查询，再在 Phase 2/3 讨论迁 `JSONB`

### 4.4 开放注册表不落硬 enum

`capability_family` 已明确改为开放注册表，不能写成数据库硬枚举。

因此数据库层：

- 只存 `VARCHAR`
- 不做 `CHECK (... IN (...))`
- 注册表存放在 `system_settings`

### 4.5 Package 可以先于 Skill 物化

`skill_packages` 不是某个 Skill 的附庸文件夹，而是导入管道中的一等对象。

因此：

- `skill_packages` 可以在 materialize 前独立存在
- 不要求一开始就绑定 `skill_id`
- 用 `materialized_skill_id` / `materialized_version_id` 反向记录结果

---

## 5. 变更总览

| 对象 | 变更类型 | 说明 |
| --- | --- | --- |
| `skills` | 加列 | 补 canonical metadata |
| `skill_versions` | 加列 | 补 canonical runtime bundle metadata |
| `skill_packages` | 新表 | 统一导入包真源 |
| `review_runs` | 加列 | 预留统一 trace |
| `general_runs` | 加列 | 预留统一 trace |
| `system_settings` | 新 key，不新表 | capability registry 与 schema version 种子 |

---

## 6. DDL 草稿

以下 SQL 是 Phase 1 的建议草稿。

实现时建议继续沿用 `database_pg.py` 当前模式：

- 表定义加到 SQLAlchemy Core
- 再在 `init_pg_tables()` 的增量迁移列表里补 `ALTER TABLE IF NOT EXISTS`

### 6.1 `skills` 增列

```sql
ALTER TABLE skills ADD COLUMN IF NOT EXISTS skill_kind VARCHAR;
ALTER TABLE skills ADD COLUMN IF NOT EXISTS domain_engine VARCHAR;
ALTER TABLE skills ADD COLUMN IF NOT EXISTS capability_family VARCHAR;
ALTER TABLE skills ADD COLUMN IF NOT EXISTS domain_profile_json TEXT;
ALTER TABLE skills ADD COLUMN IF NOT EXISTS default_launch_contract_json TEXT;

CREATE INDEX IF NOT EXISTS idx_skills_domain_engine ON skills(domain_engine);
CREATE INDEX IF NOT EXISTS idx_skills_skill_kind ON skills(skill_kind);
CREATE INDEX IF NOT EXISTS idx_skills_capability_family ON skills(capability_family);
```

说明：

- `skill_kind`：`prompt | package | workflow`
- `domain_engine`：`general | clinical`
- `capability_family`：开放注册表，不做 DB 硬约束
- `domain_profile_json`：Tier 2 领域特定 metadata
- `default_launch_contract_json`：Skill 层默认启动契约

### 6.2 新表 `skill_packages`

```sql
CREATE TABLE IF NOT EXISTS skill_packages (
    package_id VARCHAR PRIMARY KEY,
    owner_user_id VARCHAR NOT NULL,
    source_type VARCHAR NOT NULL,
    source_ref TEXT,
    source_repo TEXT,
    source_path TEXT,
    source_branch TEXT,
    source_commit_sha TEXT,
    pack_format VARCHAR,
    bundle_root_path TEXT,
    manifest_json TEXT,
    file_manifest_json TEXT,
    compatibility_status VARCHAR,
    compatibility_report_json TEXT,
    import_status VARCHAR NOT NULL DEFAULT 'detected',
    materialized_skill_id VARCHAR REFERENCES skills(skill_id),
    materialized_version_id VARCHAR REFERENCES skill_versions(skill_version_id),
    created_at VARCHAR NOT NULL,
    updated_at VARCHAR NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_skill_packages_owner_status
    ON skill_packages(owner_user_id, import_status, updated_at);

CREATE INDEX IF NOT EXISTS idx_skill_packages_materialized_skill
    ON skill_packages(materialized_skill_id);

CREATE INDEX IF NOT EXISTS idx_skill_packages_source_type
    ON skill_packages(source_type, updated_at);
```

说明：

- 这里故意不用 `skill_id` 作为必填外键，因为 package 在 detect / scan 阶段就应该能独立存在
- `pack_format` 允许 Phase 1 支持：
  - `prompt_md`
  - `prompt_bundle`
  - `script_bundle`
  - `tool_runtime_bundle`
  - `deep_agent_bundle`
  - `workflow_bundle`
  - `clinical_method_bundle`

### 6.3 `skill_versions` 增列

```sql
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS package_id VARCHAR REFERENCES skill_packages(package_id);
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS runtime_adapter VARCHAR;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS runtime_bundle_json TEXT;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS authoring_bundle_json TEXT;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS launch_contract_json TEXT;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS output_object_types_json TEXT;

CREATE INDEX IF NOT EXISTS idx_skill_versions_package_id
    ON skill_versions(package_id);

CREATE INDEX IF NOT EXISTS idx_skill_versions_runtime_adapter
    ON skill_versions(runtime_adapter);

CREATE INDEX IF NOT EXISTS idx_skill_versions_published_runtime
    ON skill_versions(is_published, runtime_adapter, created_at);
```

说明：

- `runtime_adapter` 是 canonical 运行方式
- `runtime_bundle_json` 是真正的运行时真源
- `authoring_bundle_json` 承载草稿态 / Studio authoring 结构
- `launch_contract_json` 从推断结果升级为正式发布契约
- `output_object_types_json` 显式标记 `finding / artifact / consult_answer` 等结果类型

### 6.4 `review_runs` / `general_runs` 预留统一 trace

```sql
ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS trace_json TEXT;
ALTER TABLE review_runs ADD COLUMN IF NOT EXISTS trace_version VARCHAR;

ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS trace_json TEXT;
ALTER TABLE general_runs ADD COLUMN IF NOT EXISTS trace_version VARCHAR;
```

说明：

- 当前已有：
  - `audit_runs.retrieval_trace_json`
  - `general_runs.agent_trace_json`
  - `general_runs.workflow_trace_json`
- Phase 1 不删旧字段，只预留统一 trace 承载位
- Phase 4 再把实际 trace 写入逻辑统一起来

### 6.5 `system_settings` 种子配置（不新增表）

沿用现有 `system_settings` 表，写入以下 key：

```sql
INSERT INTO system_settings(setting_key, setting_value_json, updated_at, updated_by)
VALUES
  ('capability_family_registry', '{
    "version":"1.0",
    "values":["utility","evaluate","analyze","plan","educate","render","consult","automate","research","compliance"]
  }', NOW()::text, 'system')
ON CONFLICT (setting_key) DO NOTHING;

INSERT INTO system_settings(setting_key, setting_value_json, updated_at, updated_by)
VALUES
  ('launch_contract_schema_version', '{"version":"1.0"}', NOW()::text, 'system')
ON CONFLICT (setting_key) DO NOTHING;
```

说明：

- Phase 1 不单独建 `capability_family_registry` 表
- 注册表低写频、平台级，放 `system_settings` 更符合当前仓库现实

---

## 7. Backfill 草案

### 7.1 `skills` 回填

建议用“高置信回填 + 低置信留空”的策略。

#### `domain_engine`

| 现有值 | 回填 |
| --- | --- |
| `execution_profile = medical_strict` | `clinical` |
| `execution_profile = general_flexible` | `general` |

#### `skill_kind`

| 条件 | 回填 |
| --- | --- |
| `runtime_mode = workflow` | `workflow` |
| 其他现有 skill | `package` |

说明：

- 现有系统里真正“md-only prompt skill”与“bundle package”并没有完全显式分开
- 为避免误判，Phase 1 对旧 skill 默认回填为 `package`
- 真正的 `prompt` 由 Phase 2 的 import/authoring 流程为新 skill 显式写入

#### `capability_family`

建议回填策略：

| 条件 | 回填 |
| --- | --- |
| `execution_profile = medical_strict` | `evaluate` |
| `runtime_mode = workflow` | `automate` |
| `runtime_mode = deep_agent` | `utility` |
| 其他 general skill | `utility` |

说明：

- 这是 Phase 1 的保守回填，只为让 badge 与过滤可工作
- 不是业务语义最终判定

### 7.2 `skill_versions` 回填

#### `runtime_adapter`

| 条件 | 回填 |
| --- | --- |
| `execution_profile = medical_strict` | `clinical_case` |
| `runtime_mode = workflow` | `workflow` |
| `runtime_mode = deep_agent` | `deep_agent` |
| `execution_profile = general_flexible AND runtime_mode = default` | `prompt` |

说明：

- 这里把 general default 先映射成 `prompt`
- 即使底层有脚本/资源文件，也不影响 Phase 1 的兼容读路径
- Phase 2 导入 Package Studio 后，新导入 skill 再精细区分 `prompt` 与 `tool_runtime`

#### `launch_contract_json`

建议：

- 用现有 `launch_contract_service` 的推断逻辑批量生成初始值
- 写回数据库后，新的 publish path 必须显式保存，不再只靠推断

#### `output_object_types_json`

建议保守回填：

| 条件 | 回填 |
| --- | --- |
| `execution_profile = medical_strict` | `["finding"]` |
| `runtime_mode = deep_agent` | `["artifact"]` |
| `runtime_mode = workflow` | `["artifact"]` |
| 其他 general default | `["consult_answer"]` |

### 7.3 `skill_packages`

Phase 1 不要求为所有历史 skill 强制补 package。

策略：

- 新导入 / 新 materialize 的 skill 必须写 `skill_packages`
- 历史 skill 可暂时保留 `package_id = NULL`
- 对已有 `bundle_root_path` / `source_ref` / `compatibility_*` 字段，可逐步回灌到 `skill_packages`

---

## 8. 实现顺序建议

## 8.1 Track A：DDL / schema / API 顺序

### Step 1

先加表 / 加列，不改读写逻辑。

### Step 2

写一次性 backfill 脚本，回填高置信 canonical 字段。

### Step 3

服务层改成：

- 读 canonical 优先
- 缺失时 fallback 旧字段

### Step 4

新写路径开始双写：

- 写 canonical fields
- 继续写旧字段

### Step 5

前端只做“可读 canonical metadata”的低风险接入，不立刻重构 Studio。

## 8.2 Track B：model-fit evaluation 顺序

Track B 与上面的 Step 1–5 并行推进，不必等待 DDL 全部落地。

建议顺序：

1. 冻结 MFE-1 协议
   - gateway 可达性检查
   - `patient_facts gold`
   - L2 runtime shape
2. 跑 MFE-2 / MFE-3
   - 三个候选模型的 `L1 / L2 / L3b` 跑分
3. 产出 recommendation memo
   - 决定默认 Clinical production candidate
   - 决定 L2 是自动化、规则拼装、还是升级模型

## 8.3 两条轨道的关系

Track A 与 Track B 的边界必须保持清楚：

- Track A 不等待模型评测，继续推进 canonical model / package substrate
- Track B 不阻塞 DDL / API / 前端类型接入
- 但 **Clinical 自动化 runtime 的实现边界** 必须看 Track B 结论

也就是说：

- `skills / skill_versions / skill_packages / trace_json` 可以先落
- `event_graph` 自动构造、`required_event_types` / `required_episodes` 的正式 runtime，以及 Clinical 默认生产模型，必须在 Track B 有结论后再拍板

---

## 9. 前端/接口联动要求

虽然这是 DDL 草稿，但 Phase 1 不能只改数据库，不改接口契约。

至少要同步：

### 后端

- `backend/app/schemas/skills.py`
  - `CreateSkillRequest`
  - `CreateSkillVersionRequest`
- `backend/app/services/skill_service.py`
- `backend/app/services/launch_contract_service.py`
- `backend/app/services/skill_run_router_service.py`

### 前端

- `frontend/src/lib/api.ts`
  - `SkillItem`
  - `SkillVersion`
  - `SkillRunConfigV2`
  - `SkillRunDetail`
- `/my-skills`
- `/(admin)/skills`
- `SkillEditorPage` / `InlineSkillEditor`

Phase 1 前端最小目标：

1. 能读 canonical fields
2. 能显示 canonical badges
3. launch contract 以数据库返回值为准，而不是继续由前端猜

---

## 10. 明确不在 Phase 1 落地的项

以下内容保留到后续阶段：

- Clinical Engine V2 真实 runtime 执行器
- `clinical_event` 的输入模型
- Package Studio / Clinical Studio 的完整 UI
- `skill_runs` 总表
- 全量 trace 统一写入
- 旧字段清退

---

## 11. Phase 1 通过标准（DDL 侧）

以下条件全部满足，才算 Phase 1 DDL 侧通过：

1. `skills` / `skill_versions` / `skill_packages` 的新增结构已可在当前数据库初始化路径中创建
2. 旧接口仍可工作
3. 新 skill / version 可以显式写入 canonical fields
4. 历史 skill 即使 canonical 为空，也能通过 fallback 正常被读取
5. `review_runs` / `general_runs` 已预留统一 trace 承载位
6. 前端类型已能消费 canonical metadata，不再只依赖旧字段

补充说明：

- 本节只定义 **Track A 的通过标准**
- 不等同于整个 Phase 1 的总通过标准
- 整个 Phase 1 是否允许进入 Clinical 自动化 runtime 开发，还要同时看：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-model-fit-eval-plan.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-model-fit-eval-plan.md)
  - 其中的 recommendation memo 与 model-fit 结论

---

## 12. 一句话结论

Phase 1 的 Track A 正确姿势不是“重建 skill 表”，而是：

**在现有 `skills + skill_versions + review_runs/general_runs` 的现实基础上，增量补齐 canonical metadata、package substrate 和 run-level trace 承载位。**

与此同时，Phase 1 的 Track B 负责回答：

**`Qwen3.5 27B / 35B / MiniMax 2.5` 到底能把 Clinical 自动化安全地跑到哪一层。**

两条轨道合在一起，才构成完整的 Phase 1 执行包。
