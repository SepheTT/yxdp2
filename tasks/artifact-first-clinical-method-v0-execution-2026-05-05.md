# Artifact-First Clinical Method v0 执行 Plan

## 0. 文档定位

本文档是 **v0 实际执行依据**，不是完整产品蓝图。

完整蓝图见 `tasks/artifact-first-clinical-method-fast-plan-2026-05-05.md`，其中以下条目已**推迟到 v1+**，v0 不做：

- NL → blueprint 自动生成（v0 全部 hardcode blueprint）
- 浏览器内 in-place 结构化编辑器（v0 仅 raw JSON 编辑 + Markdown 离线编辑）
- 审查型 skill artifact 化（v0 不动现有 generate_report 路径）
- artifact_template 表集成（v0 不碰这张表）
- generator 自动重试 / evidence 强校验 / 列约束校验
- PDF / Word 高保真导出（v0 仅 Markdown）

v0 唯一目标：**4 周内跑通"创建 → 上传病例 → 生成 artifact → 医生看到 / 下载"完整闭环**。

> **本版本（rev 2.4）已应用 codex review 五轮 P0+P1 代码事实校正。**
> - 第一轮：`review_run_id NOT NULL`、`platform_document_outputs` 持久化链路、前端真实接入点、`dumps_json/loads_json` 边界、`section.title` 强制、`_meta` 七字段。
> - 第二轮：`from-blueprint` 必须创建 published 可运行 skill、workflow router 单一 node-name 映射、generator JSON 失败 status 语义统一、PATCH 锁 blueprint_id、`artifactStatusLabel` 加 `confirmed`、W4 自定义入口降级 stretch。
> - 第三轮：W1 seed script 同样必须创建 published runnable skill、`applicable_review_type` / `capability_type` 钉死复用现有值、generator 必须写最小 `state.report` 让 finalize / UI summary 不空、`_artifact_row` 完全不改、`from-blueprint` 是 v0 工具旁路绕开 publish gate。
> - 第四轮：artifact-only skill 必须排除在 review_type auto-fallback 之外（避免劫持老用药分析路径）；skills 表 INSERT 完整字段契约（`skill_code` UNIQUE / `skill_category` / `status='published'`）；`final_outcome`/`overall_risk_level` 改为合法枚举（`normal`/`low` 而非 `completed`/`info`）；`load_skill_version.py` 4 个 SELECT 分支统一加 `output_object_types_json`；接口加 admin guard；Markdown 导出必须新写 artifact-aware renderer 不能纯 fallback。
> - 第五轮：auto-fallback 隔离扩展到 4 个 helper（含 bound-doc fallback + review_service 预校验），不仅 `_find_auto_published_skill`；router 二级保险读 `state["runtime_options"]["selected_skill_ids"]`（非顶层）；接口表 body 仅 3 字段，多传 400；v0 blueprint 数量统一为 4 + 1 stretch；PR6 强制重复完整 INSERT 字段契约；W3 markdown renderer 不再纯 fallback；`compiled_dsl_json` 占位理由修正为"reader 兼容"而非"NOT NULL"。
>
> 决策记录 §12 末尾分五段列出修订条目。

## 1. v0 范围与边界

### 1.1 部署 / 用户上下文

按用户已确认：

- 单医院私有化部署，院内算力。
- 仅在试点医院试用，**不给真实患者**。
- admin 可同时扮演药师 / 医生角色，无 RBAC 复杂化。
- 病例 PDF 由用户主动上传。
- 输出可下载 Markdown，或通过接口回吐给院内系统（接口对齐另一份 plan）。

### 1.2 v0 必做

- **4 个 hardcoded artifact_kind blueprint**（3 个 prompt 稳定 + 1 个 blueprint 就位；第 5 个 `care_monitoring_plan` 为 W4 stretch，不计入 v0 验收）
- 1 个通用 generator 节点 + 最小校验。
- review_artifact 持久化（复用三件套）。
- 前端 ai-create 加产物类型选择器（跳过 NL 描述）。
- 前端 `/skill-runs/{runId}` 加只读 artifact 渲染。
- Markdown 导出接口。
- raw JSON 编辑接口（admin 用）。

### 1.3 v0 明确不做

| 砍 | 推到 |
|---|---|
| NL → blueprint | v1 |
| in-place 结构化编辑器 | v1.5 |
| 审查型 skill 同时输出 artifact | v2 |
| artifact_template 表整合 | v2 |
| generator 重试 / fallback | v1 |
| 患者用药教育单 / 集采评价 / 科研思路 | 独立产品线 / v2+ |
| PDF / Word 高保真导出 | v2 |
| 评分公式引擎 / AHP | v2+ |

## 2. 数据模型决策

### 2.1 复用三件套，不新建表

仓库已有：

- `skill_versions.authoring_bundle_json`（Text，存 blueprint）
- `skill_versions.output_object_types_json`（Text，标记输出对象）
- `review_artifact`（artifact_id / review_run_id / case_skill_run_id / artifact_kind / template_id / title / status / content_json / created_at / updated_at）
- `artifact_template`（v0 不用）

### 2.2 review_artifact 字段填法（固定约定）

> **代码事实**：`backend/app/core/database_pg.py:1260` `review_run_id` 是 `nullable=False`；`backend/app/skill_runtime/artifacts.py:307` 现有 `_artifact_row()` 写的 `status` 是 `'completed'`（成功）/ `'blocked'`（错误），**不是 `'draft'`**。下表已按代码事实修订。

| 列 | v0 填法 |
|---|---|
| `artifact_id` | 现有 `_artifact_row()` 自动生成：`{review_run_id}::{case_skill_run_id}::artifact::{index}` |
| `artifact_kind` | 从 `blueprint.artifact_kind` 直接取，必填 |
| `review_run_id` | **必填**（DB NOT NULL）。固定取 `state.run_id`。**v0 不允许写孤立 artifact** |
| `case_skill_run_id` | 必填，固定取当前 active case_skill_run（同审查型路径） |
| `template_id` | NULL（v0 不用 artifact_template 表） |
| `title` | 从 `blueprint.title` 取 |
| `status` | 复用现有 `_artifact_row()`：成功写 `'completed'`、错误写 `'blocked'`；医生确认后 → `'confirmed'`；编辑保存不变 status |
| `content_json` | 见 §2.3 结构 |

**v0 状态机（仅三态，不新增枚举）**：

- `'completed'` → "已生成"语义（前端显示"已生成"或"待确认"）
- `'blocked'` → 生成失败但有 raw_output 留底（前端显示红色警告）
- `'confirmed'` → 医生点击"标记已确认"后

**关键决策**：v0 **不改** `_artifact_row()` 的 status 写入逻辑，**不引入** `'draft'` 状态。前端把 `'completed'` 显示为"已生成"，避免后端代码改动扩散到现有审查型 artifact 路径。

### 2.3 content_json 顶层结构（强制约定）

```json
{
  "_meta": {
    "blueprint_id": "inpatient_medication_record",
    "blueprint_version": 1,
    "generated_at": "2026-05-05T12:00:00Z",
    "model_name": "MiniMax-M2.5",
    "source_case_id": "...",
    "source_run_id": "...",
    "source_case_skill_run_id": "..."
  },
  "_warnings": [
    {"code": "missing_required_section", "section_id": "therapy_assessment"}
  ],
  "sections": [
    {
      "section_id": "patient_summary",
      "block_type": "structured_fields",
      "title": "患者基本信息",
      "data": { "patient_name": "...", "...": "..." }
    },
    {
      "section_id": "medication_timeline",
      "block_type": "table",
      "title": "用药时间轴",
      "data": { "rows": [ ] }
    }
  ]
}
```

**约束**：

- `_meta` **7 个字段必填**；缺则 generator 失败。这是 audit / 回归 / Markdown 导出脱离 DB 上下文后追溯的最小保命标记。
- `sections` 是 list 不是 dict（保持 blueprint 顺序）。
- 每个 section 顶层 4 个键：`section_id` / `block_type` / **`title`（人类可读，强制）** / `data`，data 内部由 block_type 决定。
- `_warnings` 可空，但字段必须存在。

**为什么 section.title 强制**：现有 `_artifact_markdown_lines`（`backend/app/services/review_service.py:2772-2795`）和 `ReviewArtifactsPanel`（`frontend/src/components/review-detail/ReviewDetailPageView.tsx:1037-1043`）都按 `title / heading / section_id` 顺序取标题。如果只有 `section_id`，导出 Markdown 和前端预览会显示 `medication_timeline` 这种机器 ID，医生观感差。**title 由 blueprint 写死，generator 直接复制即可，零成本**。

### 2.4 authoring_bundle_json 结构

```json
{
  "artifact_blueprint": { ... },
  "blueprint_id": "inpatient_medication_record",
  "blueprint_version": 1,
  "input_asset_roles": [],
  "renderer_hint": { "format": "markdown" },
  "minimum_structure_checks": ["json_valid", "required_sections_present"]
}
```

v0 `input_asset_roles` 允许为空（不强制资产管理）。

### 2.5 output_object_types_json

v0 全部产物型 skill 写：`["review_artifact"]`。

审查型 skill 不动，保持原值。

### 2.6 JSON 字段读写边界（强制）

`authoring_bundle_json` 与 `output_object_types_json` 在 `database_pg.py:354,357` 是 **Text** 列，不是 JSON 列。读写必须遵守：

- **写入**：所有路径（from-blueprint API / seed 脚本 / 测试 fixture）必须使用 backend 现有 `dumps_json` 工具（与 `load_skill_version.py:724` 的 `loads_json` 配对）。**禁止直接 psycopg execute 时塞 dict**。
- **读取**：所有路径必须用 `loads_json`，不得假设值已经是 dict。

不守这条 → 写入侧偶发存成 `"{...}"` 双层转义，读取侧 `loads_json` 返回字符串而非 dict，bug 极隐蔽。

## 3. 后端代码地图

### 3.1 新增文件

```
backend/app/skill_runtime/blueprints/
├── __init__.py                              # BLUEPRINT_REGISTRY 字典
├── _common.py                               # block_type 常量、validate 工具
├── inpatient_medication_record.py           # W1 必交付
├── medication_review_report.py              # W2
├── treatment_plan_assessment.py             # W2
├── medication_reconciliation.py             # W2
├── care_monitoring_plan.py                  # W2 可选
└── templates/
    ├── inpatient_medication_record.md.j2    # W3 markdown 导出模板
    ├── medication_review_report.md.j2
    ├── treatment_plan_assessment.md.j2
    ├── medication_reconciliation.md.j2
    └── care_monitoring_plan.md.j2

backend/app/graph/nodes/
└── generate_artifact_from_blueprint.py      # W1 通用 generator 节点

backend/app/api/v1/
├── skills_from_blueprint.py                 # W2 POST /api/v1/skills/from-blueprint
└── review_artifacts.py                      # W3 GET / PATCH / POST confirm / GET export
```

### 3.2 修改文件

> **代码事实**：
> - `backend/app/skill_runtime/artifacts.py:31-37` `persist_platform_document_outputs` 只读 `state["platform_document_outputs"]`，**不会读** `state["artifact_instance_json"]`。
> - `backend/app/graph/workflow.py:341-360` 现有路由按 `skill_meta_bundle[review_type].reasoning_mode`（`platform_prompt` vs `rule_based`），**没有**按 `output_object_types_json` 路由的现成数据流。
> - `backend/app/graph/nodes/load_skill_version.py:743-760` 构造 `skill_meta_bundle` 时**没有**放 `output_object_types_json`。

| 文件 | 改动 |
|---|---|
| `backend/app/skill_runtime/artifacts.py` | **完全不改**。现有 `_artifact_row()`（`backend/app/skill_runtime/artifacts.py:264`）已按 `output.error` 决定 `'completed'` / `'blocked'`。generator 只需产出符合 `persist_platform_document_outputs` 约定的 `platform_document_outputs` item，自然落库。 |
| `backend/app/graph/nodes/load_skill_version.py` | **(a) 4 处 SELECT 分支全部加 `sv.output_object_types_json` 列**（pinned line ~465 / selected line ~495 / auto line ~527 / explicit_version_for_run line ~569）+ `loads_json` 写入 `skill_meta_bundle[review_type]["output_object_types"]`。**(b) auto 与 bound-doc fallback 两个 helper SQL 加排除条件**：`AND (sv.output_object_types_json IS NULL OR sv.output_object_types_json NOT LIKE '%review_artifact%')`，对应 `_find_auto_published_skill`（line ~527）和 `_find_bound_doc_fallback_skill`（line ~595，调用点 line ~692）。详见 §3.4.2 |
| `backend/app/services/review_service.py` | **2 个 helper 同步加排除条件**：`_find_auto_published_skill_for_review_type`（line 1313）和 `_find_bound_doc_fallback_skill_for_review_type`（line 1337）。这是 review 创建前的 KB readiness 预校验路径，遗漏会让 review 启动阶段就误选 artifact-only skill |
| `backend/app/graph/workflow.py` | 在 `derive_skill_views` 之后新增 `_select_output_path` router：单 skill 且 `output_object_types == ["review_artifact"]` → `generate_artifact_from_blueprint` → `finalize`；其他维持旧 `_select_reasoning_engine` 路径不变。**v0 不支持 mixed `[finding, review_artifact]`** |
| `backend/app/graph/state.py` | `GraphState` 加 `artifact_blueprint`（只读缓存）一个键；**不加** `artifact_instance_json` |

### 3.2.1 路由实现细节（伪代码）

> **代码事实**：现有 `workflow.py:356` 是 `graph.add_conditional_edges("derive_skill_views", _select_reasoning_engine, {"rules_only": "run_skill_reasoning", "platform_then_rules": "run_reasoning_units"})`。`conditional_edges` 第三个参数的 dict **必须映射到 graph node name，不是函数名**。原伪代码把目标设为 `_select_reasoning_engine`（函数名）会导致图编译失败。

**正确实现**：把现有 `_select_reasoning_engine` 与新增的 artifact 判断**合并成单一 router**，返回三类目标 node name。

```python
# workflow.py 替换原来的 _select_reasoning_engine 路由：
def _select_skill_path(state: GraphState) -> str:
    """
    单一 router，按以下优先级判定：
      1. v0 artifact-only skill 且显式 selected → "artifact"
      2. 任意 review_type 的 reasoning_mode == "platform_prompt" → "platform_then_rules"
      3. 其他 → "rules_only"
    """
    meta_bundle = state.get("skill_meta_bundle") or {}
    review_types = state.get("review_types") or []
    # 注意：selected_skill_ids 在 runtime_options 子键里，不在顶层
    selected_skill_ids = (state.get("runtime_options") or {}).get("selected_skill_ids") or []

    # 1. v0 artifact-only 判定（仅单 skill 且 selected_skill_ids 显式）
    if len(review_types) == 1:
        rt = review_types[0]
        output_types = (meta_bundle.get(rt) or {}).get("output_object_types") or []
        if output_types == ["review_artifact"] and selected_skill_ids:
            return "artifact"

    # 2. 维持现有 platform_prompt 优先逻辑
    for rt in review_types:
        mode = (meta_bundle.get(rt) or {}).get("reasoning_mode", "rule_based")
        if mode == "platform_prompt":
            return "platform_then_rules"
    return "rules_only"

graph.add_conditional_edges(
    "derive_skill_views",
    _select_skill_path,
    {
        "artifact": "generate_artifact_from_blueprint",
        "rules_only": "run_skill_reasoning",
        "platform_then_rules": "run_reasoning_units",
    },
)
graph.add_edge("generate_artifact_from_blueprint", "finalize")
```

artifact 路径**完全跳过** retrieve_evidence / bind_evidence / generate_report / 等审查型节点。

**v0 限制**：mixed `[finding, review_artifact]` 不支持。多 skill review_types 一定走旧 reasoning 路径。

### 3.3 不动文件（明确边界）

- `backend/app/graph/nodes/generate_report.py` —— v0 完全不动，审查型 skill 老路径继续跑。
- `backend/app/services/skill_normalizer/pipeline.py` —— v0 不改，NL → blueprint 推到 v1。
- `backend/app/core/database_pg.py` —— v0 不加列、不加表、不加索引。

### 3.4 接口清单

> **代码事实**：`backend/app/services/review_service.py:2465-2470` 已 `load_review_artifacts(conn, run_id)`，`:2573` 已把 artifacts 放入 detail。`frontend/src/lib/api.ts:1472-1473` 的 `getReviewDetail(runId)` 已经能拿到 artifacts。**W1 不需要新建 list API**。
>
> **接口鉴权约定（v0 简化）**：所有新增 review-artifact 接口（GET / PATCH / confirm / export）必须复用现有 `check_review_read_access` 或至少加 admin-only guard。**禁止裸 `artifact_id` 直读**——v0 不做 RBAC 复杂化，但鉴权门也不能完全敞开。

| Method | Path | 用途 | 周次 |
|---|---|---|---|
| POST | `/api/v1/skills/from-blueprint` | body: `{target_artifact_kind, name, description}`（**仅这三个字段**；若 body 含 `applicable_review_type` / `capability_type` / `execution_profile` / `skill_scope` / `status` 等任一 → 返回 400 `unsupported_field`，避免前后端契约理解漂）。**创建可立即运行的 published skill**（详见 §3.4.1） | W2 |
| ~~GET `/api/v1/review-artifacts?case_skill_run_id=`~~ | ~~列表查询~~ | **删除：W1 复用 `getReviewDetail(runId).artifacts`** | — |
| GET | `/api/v1/review-artifacts/{artifact_id}` | 返回单 artifact 完整 content_json + 元数据（PATCH/confirm/export 的前置） | W3 |
| PATCH | `/api/v1/review-artifacts/{artifact_id}` | body: `{content_json}`，先跑 §6.3 校验再覆盖保存；**同时刷新 `updated_at = NOW()`**（详情页按 updated_at 排序，不刷会让医生编辑后展示错乱） | W3 |
| POST | `/api/v1/review-artifacts/{artifact_id}/confirm` | status → `confirmed` | W3 |
| GET | `/api/v1/review-artifacts/{artifact_id}/export?format=md` | **必须新写 artifact-aware markdown renderer**（按 §2.3 sections 结构 + block_type 分发）。现有 `_artifact_markdown_lines()` 只读 `section.content/body/text`，**不读 `data.rows`**，不能直接 fallback。`block_type='table'` 必须输出 GFM markdown table（pipe + `---` 表头分隔）；`structured_fields` 输出 `key: value` 列表；`recommendation_list` 输出有序列表；`narrative` 输出段落文本 | W3 |

### 3.4.1 from-blueprint 创建契约（强制）

> **代码事实**：`backend/app/services/review_service.py:1217-1219` 在运行 review 前会强制 `execution_profile == "medical_strict"` 且 `applicable_review_type != "general_task"`；`:1264-1271` 校验 `has_published >= 1`。**创建出来的 draft skill 直接跑会被拒**，破坏 v0 闭环。

`from-blueprint` 接口创建的 skill 必须**立即可运行**：

> **代码事实补充**：`backend/app/services/review_service.py:1157` `_assert_review_types` 硬编码 7 个合法 `review_type`：`stroke_medication_review` / `pneumonia_medication_review` / `ppi_medication_review` / `antibiotic_medication_review` / `medication_analysis_case_review` / `pharma_education_case_review` / `chart_qc_case_review`。**v0 不能新增 review_type 字面量**——会触碰这个白名单。

> **代码事实补充 2**：`backend/app/core/database_pg.py:248-268` `skills` 表 `skill_name` / `skill_code` / `skill_category` / `applicable_review_type` 都是 `nullable=False`；`skill_code` 还有 UNIQUE 约束；`status` 默认 `'draft'`，UI 列表只查 `status='published'`（`backend/app/services/skill_service.py:874`）；正常 `publish_version` 会同时更新 `skills.status='published'`（`backend/app/services/skill_service.py:2422`）。**直接 INSERT 时漏字段 → INSERT 失败；漏 status 升级 → UI 列表看不到**。

**skills 表 INSERT 完整契约**：

| 列 | v0 强制值 |
|---|---|
| `skill_id` | UUID 生成 |
| `skill_name` | body 传入（即 ai-create / seed 输入的中文名） |
| `skill_code` | `f"{target_artifact_kind}_{short_uuid}"`（保证 UNIQUE） |
| `skill_category` | `"drug"`（v0 全部 4 个 artifact 都属于药学产物；二选一并写死） |
| `applicable_review_type` | `"medication_analysis_case_review"`（**v0 全部 4 个 artifact_kind 都用此值**，靠 `output_object_types_json` + `artifact_blueprint.artifact_kind` 区分产物） |
| `skill_scope` | `"case"` |
| `capability_type` | `"medication_analysis"`（**复用现有，不新增字面量**） |
| `status` | `"published"`（**必须显式写**，不能依赖 default `'draft'`，否则 `skill_service.list_skills(... status='published')` 看不到） |
| `execution_profile` | `"medical_strict"`（不可省，否则 `_resolve_skills` 直接抛 `not an analysis skill`） |
| `updated_by` | `"system"` 或当前 admin user_id |
| `publish_restricted` | `false`（默认值即可，但显式写出避免歧义） |
| `created_at` / `updated_at` | `utc_now_iso()` |

**skill_versions 表 INSERT 必填**：

| 列 | v0 强制值 |
|---|---|
| `skill_version_id` | UUID |
| `skill_id` | 关联到上面 INSERT 的 skill_id |
| `version_label` | `"v1"`（首版） |
| `is_published` | `1`（**必须 published**，不能只 draft） |
| `authoring_bundle_json` | 用 `dumps_json` 写入 §2.4 结构 |
| `output_object_types_json` | 用 `dumps_json` 写入 `["review_artifact"]` |
| `reasoning_schema_json` | NULL 或 `dumps_json({})`（artifact-only skill 不走 reasoning_units） |
| `compiled_dsl_json` / `validation_result` / `method_compile_hash` | 给最小占位（这三列 schema 上**可空**，但保持现有 reader 兼容 / 便于列表展示，从 `skill_service.py:1450` 附近样例参考占位值） |
| `created_at` | `utc_now_iso()` |

**v0 不允许**：

- 创建 draft-only skill
- 引入新 `review_type` 或新 `capability_type` 字面量
- 走 `publish_version` 的 publish gate（**v0 是 admin 工具旁路，直接 INSERT skills + skill_versions 行，is_published=1**）
- 复用 `skill_service.create_version`（默认 `is_published=0`，会绕回到 draft 路径）
- `from-blueprint` 接口接受 body 传入 `applicable_review_type` / `capability_type` 覆盖后端常量（**v0 后端写死，body 字段忽略**）

不守这条 → ai-create 旁路一键建出的 skill 上传病例运行会立刻被 `_resolve_skills` 或 `_assert_selected_skills` 拒掉，或者被 publish gate 卡住。

### 3.4.2 artifact-only skill auto-fallback 隔离规则（强制）

> **代码事实**：v0 把 4 个 artifact skill 都设成 `medication_analysis_case_review`。如果不做隔离，**4 个自动解析 helper** 都会把 artifact-only skill 当成普通用药分析 skill 选中：
> - `backend/app/graph/nodes/load_skill_version.py::_find_auto_published_skill`（line ~527）
> - `backend/app/graph/nodes/load_skill_version.py::_find_bound_doc_fallback_skill`（line ~595，调用点 line ~692，当 auto-row 无绑定文献时触发）
> - `backend/app/services/review_service.py::_find_auto_published_skill_for_review_type`（line 1313）
> - `backend/app/services/review_service.py::_find_bound_doc_fallback_skill_for_review_type`（line 1337）
>
> 老用药分析 review 即使不显式选 skill，bound-doc fallback 也会因为 artifact skill 绑定输入资产而劫持。

**v0 强制规则**：

1. **所有 4 个非 selected/explicit 的自动解析 helper SQL 全部加排除条件**：
   ```sql
   AND (sv.output_object_types_json IS NULL
        OR sv.output_object_types_json NOT LIKE '%review_artifact%')
   ```
   遗漏任一 helper → 老路径仍可能被劫持。

2. **router 二级保险**：`_select_skill_path` 同时检查 `state["runtime_options"]["selected_skill_ids"]`：

   ```python
   selected_skill_ids = (state.get("runtime_options") or {}).get("selected_skill_ids") or []
   if output_types == ["review_artifact"] and selected_skill_ids:
       return "artifact"
   # output_types 是 review_artifact 但没 selected_skill_ids
   # → 走 reasoning（这种情况理论上不会发生，因为 SQL 已源头隔离，留作 belt-and-suspenders）
   ```

   **必须读 `state["runtime_options"]["selected_skill_ids"]`，不能写顶层 `state["selected_skill_ids"]`**——后者不存在，会让显式选中的 artifact skill 也被挡掉。worker.py:245 与 load_skill_version.py:375 都按 `runtime_options.selected_skill_ids` 写读。

3. **PR2 必跑回归测试**（强化）：
   - artifact-only skill 无 bound docs + 老 reasoning skill 无 bound docs，不传 selected_skill_ids → 自动选中老 reasoning skill
   - artifact-only skill 有 bound docs + 老 reasoning skill 无 bound docs，不传 selected_skill_ids → **仍然**自动选中老 reasoning skill（验证 bound-doc fallback 排除生效）
   - 显式选 artifact-only skill（`runtime_options.selected_skill_ids=[artifact_skill_id]`）→ 进 artifact 路径

**v0 fast-path 标注**：用 Text 列 + `NOT LIKE` 匹配是 v0 的速度妥协。`output_object_types_json` 是 Text，不是 JSONB，做不到结构化判断。**v1+ 当迁移到 JSONB 或集成 artifact_template 时，应改为 `loads_json` 后在 Python 层判断**，避免 v1 出现 `not_review_artifact` / 双层转义 / 多输出等情况导致字符串误匹配。

不守这三条 → v0 上线第一天，所有不显式选 skill 的老用药分析 review run 都会被劫持，直接破坏旧路径承诺。

### 3.5 generator 节点最小职责

> **代码事实**：`load_skill_version.py:724` 已 `loads_json(authoring_bundle_json)`，`:743` 写入 `state["skill_authoring_bundle"][review_type]`。generator 直接从这里读 blueprint，**不要发明** `state.artifact_blueprint` 作为 source of truth。

`generate_artifact_from_blueprint` 节点输入 / 输出：

```python
def generate_artifact_from_blueprint(state: GraphState) -> GraphState:
    """
    输入：
      state["skill_authoring_bundle"][review_type]["artifact_blueprint"]   # source of truth
      state["patient_facts"], state["parsed_pages"]
      state["run_id"]                                                       # → _meta.source_run_id
      当前 active case_skill_run_id（与审查型路径同源）                     # → _meta.source_case_skill_run_id
    动作：
      1. 解析 review_type（v0 单 skill）→ 取 artifact_blueprint
      2. 缓存到 state["artifact_blueprint"]（仅当前节点用）
      3. 拼 prompt（blueprint.sections 直接 inline 进 system / user message）
      4. 单次 LLM call，要求输出 §2.3 结构 JSON（含 section.title 复制自 blueprint）
      5. §6.3 校验：JSON 合法 + required section 存在
         - JSON 解析失败 / 完全无法构造 wrapper → 包装 raw_output：
             content = {"_meta": {...}, "_warnings": [...], "raw_output": "..."}
             item.error = True   # → _artifact_row() 写 status='blocked'
         - JSON 解析成功但缺 required section → content 仍合法（§2.3 结构）：
             _warnings 增条目，section.data = {"_missing": true}
             item.error 不设   # → _artifact_row() 写 status='completed'
      6. 写 _meta 7 字段
      7. 包装为 platform_document_outputs item：
         {
           "artifact_kind": blueprint.artifact_kind,
           "title": blueprint.title,
           "output": <content_json>,         # §2.3 结构（或 raw_output 包装）
           "skill_id": current_skill_id,
           "error": <bool>,                  # 仅 wrapper 完全失败时 True
         }
      8. append 到 state["platform_document_outputs"]
      9. **写最小 state["report"]**（v0 必做，避免 finalize / UI summary 空）：
         注意：FinalOutcome 仅允许 normal / insufficient_info / blocked
              （backend/app/schemas/reviews.py:22）；
              RiskLevel 仅允许 high / medium / low（schemas/reviews.py:28）。
              不得使用 "completed" / "info" 等非法字面量。
         - 成功：state["report"] = {
             "final_outcome": "normal",
             "overall_summary": f"已生成{blueprint.title} artifact",
             "overall_risk_level": "low",
           }
         - section 缺失但仍生成（warnings 非空）：state["report"] = {
             "final_outcome": "insufficient_info",
             "overall_summary": f"{blueprint.title} 部分章节缺失，请医生补充",
             "overall_risk_level": "medium",
           }
         - wrapper 完全失败：state["report"] = {
             "final_outcome": "blocked",
             "overall_summary": "artifact 生成失败：JSON 无法构造合法结构",
             "overall_risk_level": "high",
           }
    输出：仅修改 state["platform_document_outputs"] + state["report"]；
          finalize 阶段 persist_platform_document_outputs 自然落 review_artifact 表，
          finalize_run 自然把 state["report"] 落 review_runs 表。
    """
```

**关键**：

- generator 不直接写 DB，不调用 `persist_*` 函数。仅改 `state["platform_document_outputs"]` + `state["report"]`。
- 由现有 `finalize` → `persist_platform_document_outputs` → `_artifact_row()` 链路完成 artifact 落库。
- 由 `finalize_run`（`backend/app/graph/nodes/finalize_run.py:155-220`）读 `state["report"]` 写 `review_runs.overall_summary` / `final_outcome`。**不写 state.report → review_runs 这两个列为空 → review 详情页头部摘要空白**。

**不做**：自动重试、列约束校验、evidence 抽取、grounded 字段比对。这些 v1 再说。

## 4. 前端代码地图

### 4.1 新增文件

```
frontend/src/components/review-detail/artifacts/
├── ArtifactRenderer.tsx          # W1 只读渲染，4 种 block 各 ~30 行
├── ArtifactBlockNarrative.tsx
├── ArtifactBlockTable.tsx
├── ArtifactBlockStructuredFields.tsx
├── ArtifactBlockRecommendationList.tsx
└── ArtifactJsonEditor.tsx        # W3 textarea 装 content_json

frontend/src/components/skill-studio/
└── ProductTypeSelector.tsx       # W2 ai-create 模板创建旁路
```

> **目录决策**：ArtifactRenderer 紧邻 `ReviewArtifactsPanel`（`frontend/src/components/review-detail/ReviewDetailPageView.tsx`），同目录便于查找；ProductTypeSelector 属于创作中心域，放 skill-studio 子目录。**禁止散到 page 文件里**。

### 4.2 修改文件

> **代码事实**：
> - 实际页面在 `frontend/src/app/skill-runs/[runId]/page.tsx`（**无** `(reviewer)/` 目录），仅渲染 `frontend/src/components/skill-run/SkillRunDetailPage.tsx:13` 的 `ReviewDetailPageView`。
> - `frontend/src/components/review-detail/ReviewDetailPageView.tsx:1052-1095` 已有 `ReviewArtifactsPanel`，已在 `:1911` 挂载。**主接入点是这里，不是 page.tsx**。
> - `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx:327-346` 使用 `useChat` 调 `STUDIO_AI_CREATE_API`，`:371-380` 依赖 `create_skill_from_chat` tool result，`:796-836` 是聊天输入表单。**不能"插在第一步"**，必须做模板创建旁路。

| 文件 | 改动 | 周次 |
|---|---|---|
| `frontend/src/components/review-detail/ReviewDetailPageView.tsx` | 把 `ReviewArtifactsPanel` 内的 preview 卡片升级为 `ArtifactRenderer`；数据源仍用 `getReviewDetail(runId).artifacts` | W1 |
| `frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` | 在 `messages.length === 0 && !skillId` 时显示 `ProductTypeSelector` 旁路；点击后调 `/api/v1/skills/from-blueprint`，成功后复用现有 `updateSkillSession(skill_id, token)` 切到右侧 `InlineSkillEditor`；**不改** `useChat` / `create_skill_from_chat` 老路径 | W2 |
| `frontend/src/lib/api.ts` | W3 加单 artifact GET / PATCH / confirm / export 方法。**W1 不加 list 方法**（用现有 `getReviewDetail.artifacts`） | W1/W3 |
| `frontend/src/app/skill-runs/[runId]/page.tsx` | **不改**（仅路由文件，业务逻辑在 `ReviewDetailPageView`） | — |

### 4.3 UI 决策

- ArtifactRenderer 不上重型组件库（不引入 Tiptap / Slate / AG Grid）。原生 HTML + tailwind。
- ProductTypeSelector v0 只露 4 个卡片：住院药历 / 用药点评审查报告 / 治疗方案综合评估 / 用药重整。监护计划与自定义 W4 加。
- 编辑流程：详情页右上角"编辑 raw JSON"按钮 → 弹 modal → textarea → 保存调 PATCH。这是 admin 调试通道，不是医生主流程。
- 医生主流程：详情页"下载 Markdown"按钮 → 离线编辑（Word / Markdown 编辑器）→ 不回传。
- "标记已确认"按钮：调 POST /confirm，status 变 confirmed，仅 UI 标识用，无下游门禁。

### 4.4 现有 label map 改造（codex review 增补）

> **代码事实**：`ReviewDetailPageView.tsx:1014-1017` 的 `artifactKindLabel` 只特殊处理 `pharma_education_card`；`:1022-1028` 的 `artifactStatusLabel` 只映射 `completed/succeeded/ready → 已生成`、`approved → 已确认`、`blocked → 已阻断`、`failed → 失败`、`draft → 草稿`，**没有 `confirmed` 映射**。

W3 PR8 必须改造（5 行代码）：

```tsx
// frontend/src/components/review-detail/ReviewDetailPageView.tsx

function artifactKindLabel(value?: string | null): string {
  if (value === "pharma_education_card") return "用药教育卡";
  if (value === "inpatient_medication_record") return "住院药历";
  if (value === "medication_review_report") return "用药点评审查报告";
  if (value === "treatment_plan_assessment") return "治疗方案综合评估";
  if (value === "medication_reconciliation") return "用药重整";
  if (value === "care_monitoring_plan") return "个性化监护计划";
  return value || "Artifact";
}

function artifactStatusLabel(value?: string | null): string {
  if (value === "completed" || value === "succeeded" || value === "ready") return "已生成";
  if (value === "confirmed" || value === "approved") return "已确认";  // 新增 confirmed
  if (value === "blocked") return "已阻断";
  if (value === "failed") return "失败";
  if (value === "draft") return "草稿";
  return value || "未知";
}
```

不改 → confirm API 即使写库成功，前端 badge 显示英文 `confirmed`，§9 验收第 8 条直接挂。

## 5. Week 1~4 执行拆分

### Week 1：单产物骨架打通

**交付**：admin 选住院药历 demo skill → 上传病例 PDF → 在 `/skill-runs/{runId}` 看到结构化药历。

任务：

- [ ] 写 `inpatient_medication_record.py` blueprint（≤ 50 行 dict，每个 section 含 `title` 字段）
- [ ] 写 `BLUEPRINT_REGISTRY` 注册表 + `_common.py` 工具
- [ ] 写 `generate_artifact_from_blueprint.py` 节点（按 §3.5，输出到 `state["platform_document_outputs"]`，**不写**新 state 键）
- [ ] 修改 `load_skill_version.py` 写 `skill_meta_bundle[review_type].output_object_types`
- [ ] 修改 `workflow.py` 加 `_select_output_path` router（按 §3.2.1 伪代码）
- [ ] 修改 `state.py` 加 `artifact_blueprint` 缓存键（仅 generator 节点用）
- [ ] 写 seed 脚本 `scripts/seed_inpatient_medication_record_skill.py`：**严格按 §3.4.1 完整契约创建 published runnable skill**——`skills` 表所有 NOT NULL 列填全（`skill_name` / `skill_code` UNIQUE / `skill_category='drug'` / `applicable_review_type='medication_analysis_case_review'` / `skill_scope='case'` / `capability_type='medication_analysis'` / `status='published'` / `execution_profile='medical_strict'` / `updated_by='system'` / created/updated_at），首个 `skill_versions.is_published=1`，`output_object_types_json=['review_artifact']`，用 `dumps_json` 写入。**禁止复用 `skill_service.create_version`**（默认 draft）。**seed 完后必须能立即在 UI 选中此 skill 并跑通 1 例 demo PDF**
- [ ] 写 ArtifactRenderer + 4 个 block 组件
- [ ] **升级** `ReviewDetailPageView.tsx` 的 `ReviewArtifactsPanel`：preview 卡片改用 ArtifactRenderer；数据源仍走 `getReviewDetail(runId).artifacts`
- [ ] 联调：1 份脱敏病例 PDF 跑通

**W1 明确不做**：

- 不新建 `GET /api/v1/review-artifacts?case_skill_run_id=` list 接口（复用 `getReviewDetail.artifacts`）
- 不改 `frontend/src/app/skill-runs/[runId]/page.tsx`
- 不改 `_artifact_row()` 的 status 写入逻辑
- 不动 `generate_report.py`

**验收**：选 demo skill → 上传 PDF → 等待 → 在 ReviewArtifactsPanel 看到 4 个 section 渲染（含中文 title）。

### Week 2：扩到 3 个产物（+1 备选）+ ai-create 模板创建旁路

**交付**：admin 在 ai-create 选产物类型，旁路一键建 skill。

> **codex 工期校核**：原 W2 列 3 个新 blueprint × 各自 prompt 调试 + from-blueprint API + ai-create 改造，一周偏紧。**调整为：W2 必交付 2 个稳定产物，第 3 个 blueprint 就位但 prompt 稳定性可顺延 W3**。

任务（按优先级）：

- [ ] 写 `medication_review_report.py` blueprint + prompt（W2 必交付，prompt 稳定）
- [ ] 写 `treatment_plan_assessment.py` blueprint + prompt（W2 必交付，prompt 稳定）
- [ ] 写 `medication_reconciliation.py` blueprint（W2 交付 blueprint，prompt 稳定性可顺延 W3）
- [ ] prompt 调试：必交付的 2 个产物用 2~3 份真实病例测稳定性
- [ ] 写 `POST /api/v1/skills/from-blueprint` 接口（**严格按 §3.4.1 + §3.4.2 创建 published runnable skill**：所有钉死字段（`execution_profile='medical_strict'` / `skill_scope='case'` / `capability_type='medication_analysis'` / `applicable_review_type='medication_analysis_case_review'` / `skills.status='published'`）由后端写死，**忽略 body 同名字段**；body 仅接受 `target_artifact_kind` / `name` / `description`；首个 version `is_published=1`；用 `dumps_json` 写 `authoring_bundle_json` / `output_object_types_json`；填全 `skill_code` / `skill_category` 等 NOT NULL 列）
- [ ] 前端 `ProductTypeSelector` 组件（4 个卡片）
- [ ] 修改 `ai-create/page.tsx`：在 `messages.length === 0 && !skillId` 状态下显示 ProductTypeSelector 旁路；点击调 from-blueprint 后用 `updateSkillSession` 切到 InlineSkillEditor。**不改 useChat / create_skill_from_chat 老路径**
- [ ] 联调：3 个产物各跑 1 例

**验收**：W1 住院药历 + W2 用药点评 + W2 治疗评估 共 3 个稳定产物可从 ai-create 旁路建成 skill 并跑出 artifact；用药重整 blueprint 已注册。

**风险点 / 工期保护**：prompt 不稳。如果某个产物 3 例里 2 例输出有问题，**简化 blueprint 减 section**，不要在 prompt 上调试一周。第 3 个产物 prompt 稳定性顺延 W3，不阻塞 W2 验收。

### Week 3：医生反馈通道（导出 + raw JSON 编辑）

**交付**：医生能拿到 Markdown，admin 能修内容；W2 顺延的第 3 个产物 prompt 稳定。

任务：

- [ ] **新写 artifact-aware markdown renderer**（按 §2.3 sections + block_type 分发，§3.4 export 接口规范）；3~4 个 jinja2 模板覆盖各 artifact_kind 的样式定制；**仅当 artifact 不符合 §2.3 结构（兼容老审查型 artifact）时才回退到 legacy `_artifact_markdown_lines()`**
- [ ] 写 `GET /api/v1/review-artifacts/{id}` 单 artifact 接口
- [ ] 写 `GET /api/v1/review-artifacts/{id}/export?format=md`
- [ ] 写 `PATCH /api/v1/review-artifacts/{id}`（body: content_json，**先跑 §6.3 校验再覆盖**；校验失败返回 422 不写库）
- [ ] 写 `POST /api/v1/review-artifacts/{id}/confirm`
- [ ] ArtifactJsonEditor 组件 + modal
- [ ] 详情页"下载 Markdown" / "编辑 raw JSON" / "标记已确认"按钮
- [ ] `ReviewDetailPageView.tsx` 改造 `artifactKindLabel` + `artifactStatusLabel`（按 §4.4，加 4 个 kind 中文 + `confirmed → 已确认`）
- [ ] 接口回吐：与院内系统 plan 对齐 auth，复用 `GET /api/v1/review-artifacts/{id}` 即可
- [ ] 完成 W2 顺延的 `medication_reconciliation` prompt 稳定性调试

**验收**：医生跑一份药历 → 下载 .md → 在 Word 里改 → 主任认可质量；admin 能修 raw JSON 并保存（非法结构被拒绝）。

### Week 4：试点部署（自定义入口降级 stretch）

**交付**：部署到第一家试点医院；跑通 2~3 例真实脱敏病例。

> **codex 工期校核（rev 2 二轮）**：W4 同时做"自定义入口 + 部署 + 真实病例烟雾测试"会挤爆。**自定义入口降级为 stretch goal**，主验收只看 3 个稳定产物在试点环境跑通。

主线任务（必交付）：

- [ ] 部署文档 / 配置脚本
- [ ] 试点医院环境部署 + 烟雾测试
- [ ] 跑通 2~3 例真实脱敏病例（W1+W2 共 3 个稳定产物各至少 1 例）
- [ ] 收 Bug，建立 v1 backlog（按试点反馈频次排序）

Stretch（W4 余力时做，不阻塞主验收）：

- [ ] ai-create 加"自定义"卡片：admin 在 textarea 写 JSON blueprint，后端只验 JSON 合法 + ≥1 section
- [ ] （可选）`care_monitoring_plan.py` 第 5 个产物

**验收（主线）**：试点医院环境部署成功；3 个稳定预置产物各能跑出至少 1 例脱敏真实病例的合法 artifact；监控就位等待 Week 5+ 观测期。

**验收（stretch 不计入主验收）**：自定义入口可建可跑、第 5 个产物 blueprint 注册。

## 6. 4 条工程纪律（必守）

不写这 4 条任意一条，v1 期间会回头重生成全部历史 artifact，损失 ≥ 1 周。

### 6.1 _meta 七字段必填

每份 content_json 顶层必须有：

- `blueprint_id`
- `blueprint_version`
- `generated_at`
- `model_name`
- `source_case_id`
- `source_run_id`（= state.run_id；导出 Markdown 后追溯到原 review_run）
- `source_case_skill_run_id`（= 当前 active case_skill_run_id；追溯到具体 skill 执行）

后两个字段是 codex review 增补：artifact 一旦导出 Markdown 即脱离 DB 上下文，没有这两个字段就丢失追溯链。

generator 节点写完缺任一字段直接报错。5 行代码的事，不写就是技术债。

### 6.2 blueprint 文件带 version 整数

每个 blueprint 文件顶部声明 `BLUEPRINT_VERSION = 1`。改 prompt / 改 section 结构 → version + 1。**不递增 version 直接改 prompt 是禁止操作**——会让历史 artifact 无法稳定重生。

### 6.3 最小校验（位置与触发点）

校验内容（仅两条）：

- JSON 合法（能构造 §2.3 结构 wrapper）
- 每个 `required: true` 的 section 在 sections list 中存在

**两个调用点必须用同一校验函数 `validate_artifact_content_json(content, blueprint)`**：

1. **generator 节点 persist 前**（§3.5 step 5）：
   - JSON 完全无法构造 wrapper → 包装 raw_output 到 `_meta.raw_output`，`item.error=True` → `_artifact_row()` 写 `status='blocked'`
   - JSON 合法但 required section 缺 → 写 `_warnings` 并继续；`item.error` 不设 → `status='completed'`
   - **不重试、不阻断**；前端按 status + `_warnings` 显示提示
2. **PATCH /api/v1/review-artifacts/{id} 时**：失败 → 返回 422，**不写库**。医生主动保存的非法 JSON 必须拒绝，否则 raw JSON 编辑会污染数据。

**PATCH 校验的 blueprint source of truth**（codex review 增补）：

- `review_artifact` 表无独立 `blueprint_id` 列；blueprint_id 仅存在于 `content_json._meta.blueprint_id`。
- PATCH 时校验 blueprint 的来源**固定取 DB 旧 `content_json._meta.blueprint_id`**，从 `BLUEPRINT_REGISTRY` 反查 blueprint。
- 新提交的 `content_json._meta.blueprint_id` **必须等于** 旧值；不等 → 422 `blueprint_id_immutable`。
- 同理 `_meta.blueprint_version` 与 `_meta.source_run_id` / `_meta.source_case_skill_run_id` 在 PATCH 时也不可变；只允许 `_meta.generated_at` 不变保留 + 新增 `_meta.last_edited_at`（可选）。

不锁 _meta → 用户改坏 blueprint_id 后端校验找错 blueprint，错误码与行为分叉，v1 修起来痛苦。

### 6.4 generator prompt 强制 fallback 表达

prompt 必须明确要求："任何不在病例中明确出现的字段，写为 `未在病历中明确体现`，不得编造"。这是阻止 v0 demo 第一次撞墙的最小保险。

## 7. 4 个雷区（必避）

按损失工时降序：

| 雷 | 损失 | 避法 |
|---|---|---|
| 顺手做 NL → blueprint | 2~3 周 | hardcode 5 份 blueprint，只调 prompt |
| 做"通用 in-place 编辑器" | 2 周 | v0 只做 textarea raw JSON 编辑 + Markdown 离线 |
| 重构 generate_report / 审查型兼容 | 1~2 周 | v0 不动 generate_report，审查型老路径继续 |
| LLM 输出 JSON 不合法时做 retry / repair | 1 周 | 失败时 `_meta.raw_output` 存原文 + `_warnings` 提示，前端黄条，不重试 |

## 8. 一周可见 demo 备用路径（削减版）

如果 4 周太长需要更早演示：

- Day 1：写 `inpatient_medication_record` blueprint + generator 节点 + load_skill_version / workflow router 改造（generator 输出走 `state.platform_document_outputs`，复用现有 `_artifact_row()`）
- Day 2：升级 `ReviewDetailPageView.tsx` 的 `ReviewArtifactsPanel` 用 ArtifactRenderer
- Day 3：seed 脚本写 demo skill（**严格按 §3.4.1 完整契约：`status='published'` + `skill_code` UNIQUE + `skill_category='drug'` + 全部 NOT NULL 字段**；用 `dumps_json` 写 JSON 列），跑通 1 份测试 PDF
- Day 4：jinja Markdown 模板 + 导出接口（curl 演示）
- Day 5：录屏 / 现场演示

5 天路径**严格削减**：

- **不做** `/api/v1/skills/from-blueprint` 接口
- **不做** `ProductTypeSelector` 与 ai-create 改造
- **不做** PATCH 编辑接口
- **不做** confirm 接口
- **不做** list 接口（直接复用 `getReviewDetail.artifacts`）

不削减则 5 天必定爆。

## 9. v0 验收标准

按工程闭环验收，不按业务效果验收：

1. 3 个稳定产物 + 1 个 blueprint 就位（共 4 个 artifact_kind 注册到 BLUEPRINT_REGISTRY）。
2. 每份 artifact 的 content_json 通过 §2.3 结构校验（含 section.title 强制）。
3. **_meta 七字段**在所有 artifact 中存在且非空。
4. ai-create 模板创建旁路可一键建出可跑 skill；老 NL 聊天路径不受影响。
5. `ReviewArtifactsPanel` 默认显示 ArtifactRenderer；旧 preview 不残留。
6. Markdown 导出接口对 4 个产物都能渲染（jinja 优先，fallback 到 `_artifact_markdown_lines`）。
7. raw JSON 编辑：合法保存后刷新保留；非法 422 拒绝不写库。
8. status `confirmed` 后 UI 显示已确认标识。
9. **W4 验收（不含连续 7 天试点）**：试点医院环境部署成功，跑通 2~3 例真实脱敏病例，监控就位。

**Week 5 观测项（不在 v0 范围）**：连续 7 天试点 + 反馈收集 → 决定 v1 优先级。

## 10. 与 v1+ 的衔接点

v0 完成后，v1 启动时按以下顺序解锁：

1. **v1.0**：NL → blueprint pipeline（fork `skill_normalizer`）。从 v0 的 4~5 个 hardcoded blueprint（含 W4 stretch `care_monitoring_plan` 如已交付）反推 NL prompt 训练数据。
2. **v1.5**：浏览器 in-place 编辑器（先评估 Word 离线流是否够用，不够才做）。
3. **v2.0**：审查型 skill 同时输出 review_report artifact（新增 `generate_review_report_artifact` 节点，不动 generate_report）。
4. **v2.5**：artifact_template 表整合 + 模板版本管理。
5. **v3.0**：generation_strategy 字段（容纳 diff / score / forward_plan 等非纯 narrative 策略）。

v0 的所有数据（authoring_bundle_json / review_artifact）在 v1+ 中向前兼容，无需迁移。

## 11. 工程师 PR 拆分建议

按可独立 review 切：

- **PR1（W1.1）**：blueprint 注册表 (`BLUEPRINT_REGISTRY` + `_common.py`) + `inpatient_medication_record` 一份 blueprint（含 section.title）
- **PR2（W1.2）**：`generate_artifact_from_blueprint` 节点 + `state.py` 加 `artifact_blueprint` 缓存键 + `load_skill_version` 写 `output_object_types` + `workflow.py` 用 `_select_skill_path` **替换** `_select_reasoning_engine`（合并三类目标 node name，按 §3.2.1 实现）。**不动 `_artifact_row()`**

  PR2 必跑回归（强制清单）：
  1. artifact-only skill（`output_object_types=["review_artifact"]`） + **selected_skill_ids 显式选中** → 进 `generate_artifact_from_blueprint` → `finalize`
  2. `reasoning_mode='rule_based'` 老 skill → 进 `run_skill_reasoning`（不变）
  3. `reasoning_mode='platform_prompt'` 老 skill → 进 `run_reasoning_units`（不变）
  4. 多 skill review_types → 永远不进 artifact 路径，按现有 reasoning 路径走
  5. **artifact 路径最小 state 单元测试**：构造 mock `state` 含 1 个 artifact-only skill + mock blueprint + mock LLM call，断言 `generate_artifact_from_blueprint` 返回的 state 含 `platform_document_outputs[]` 与 `report.overall_summary`，且 `report.final_outcome` ∈ {`normal`,`insufficient_info`,`blocked`}
  6. **auto-fallback 隔离测试**：review_type=`medication_analysis_case_review` + **不传 `selected_skill_ids`** + 数据库中存在最新 artifact-only skill + 老用药分析 reasoning skill → 断言**自动选中老 reasoning skill**（不进 artifact 路径）。详见 §3.4.2
- **PR3（W1.3）**：ArtifactRenderer + 4 个 block 组件 + `ReviewDetailPageView.tsx` 的 `ReviewArtifactsPanel` 升级。**复用 `getReviewDetail.artifacts`，不新增 list API**
- **PR4（W1.4）**：seed 脚本（用 `dumps_json` 写 skill_versions）+ 端到端联调
- **PR5（W2.1~W2.2）**：`medication_review_report` + `treatment_plan_assessment` blueprint + 各自 prompt（必稳定）
- **PR5.5（W2.3）**：`medication_reconciliation` blueprint（prompt 稳定可顺延 PR7.5）
- **PR6（W2.4）**：`from-blueprint` 接口（`dumps_json` 边界遵守）+ `ProductTypeSelector` + ai-create 模板创建旁路（`messages.length===0 && !skillId` 条件，`updateSkillSession` 切换；不改 `useChat`）

  **PR6 实现路径强制约定**：

  - `from-blueprint` 是 v0 admin 工具旁路，**直接 `INSERT skills + skill_versions` 行（is_published=1）**
  - **不调用** `skill_service.create_version`（默认 draft）
  - **不调用** `publish_version` / `publish_gate`（v0 工具模式不走门禁）
  - body 仅接受 `target_artifact_kind` / `name` / `description`；含其他同名字段 → 400
  - **完整字段契约见 §3.4.1，PR 实施时不得只填下面列出的几项**。最关键且最易漏的三项：
    - `skills.status = 'published'`（**不能依赖 default `'draft'`**，否则 UI 列表看不到）
    - `skills.skill_code = f"{target_artifact_kind}_{short_uuid}"`（UNIQUE 约束）
    - `skills.skill_category = 'drug'`（NOT NULL）
  - 其他钉死字段：`execution_profile='medical_strict'` / `skill_scope='case'` / `capability_type='medication_analysis'` / `applicable_review_type='medication_analysis_case_review'` / `updated_by='system'` / `publish_restricted=false`
  - skill_versions 行：`is_published=1` + `output_object_types_json=dumps_json(["review_artifact"])` + `authoring_bundle_json=dumps_json({...})` + `compiled_dsl_json` / `validation_result` 等保持现有 reader 兼容
  - 这是 v0 有意旁路，注释里写明"v0 fast path; v1+ 应改走正常 publish gate"
- **PR7（W3.1）**：单 artifact GET + Markdown 导出接口 + jinja 模板（fallback 到 `_artifact_markdown_lines`）
- **PR7.5（W3.x）**：`medication_reconciliation` prompt 稳定性
- **PR8（W3.2）**：PATCH（含 §6.3 校验 + blueprint_id 不可变 422）/ confirm 接口 + ArtifactJsonEditor + 详情页三个按钮 + **`artifactKindLabel` / `artifactStatusLabel` 改造**（按 §4.4 加 4 个 kind 中文 + `confirmed → 已确认`）
- **PR9（W4 主线）**：部署文档 + 试点烟雾测试（必交付）
- **PR9.5（W4 stretch）**：自定义 blueprint 入口（独立 PR，不阻塞 PR9 主线 ship）

每个 PR 独立可 deploy，每个 PR 后系统仍可用。

**PR2 是最危险一环**——动了 workflow 路由。Review 时务必跑现有审查型 skill 回归（reasoning_mode=`rule_based` 与 `platform_prompt` 两条路径不变）。

## 12. 决策记录

本 plan 中以下决策已经过 review，工程实施时不应回退：

**初版决策（用户三轮拍板）**：

- v0 全部 hardcode blueprint，不做 NL → blueprint
- 复用三件套不新建表，不动 artifact_template
- 不动 generate_report，审查型老路径并存
- 编辑流程：医生 Markdown 离线 + admin raw JSON 调试，**不做 in-place 结构化编辑器**
- 产物列表 v0 仅 3~5 个；教育单 / 集采 / 科研已剔除主线
- generator 节点失败时存 raw_output + warnings，不重试

**rev 2 增补（codex review 第一轮应用）**：

- `review_run_id` 必填（DB NOT NULL），固定取 `state.run_id`；**v0 不允许写孤立 artifact**
- generator **不**新增 `state.artifact_instance_json` 键；输出走 `state.platform_document_outputs[]`，由现有 `persist_platform_document_outputs` + `_artifact_row()` 自然落库
- status 状态机为 `'completed'`（已生成）/ `'blocked'`（生成失败）/ `'confirmed'`（医生确认），**不引入** `'draft'` / `'edited'`，不改现有 `_artifact_row()`
- workflow 路由实现：`load_skill_version` 写 `skill_meta_bundle[review_type].output_object_types`；`derive_skill_views` 后用 `_select_skill_path` **替换** `_select_reasoning_engine`，三类目标 node name 见 §3.2.1
- v0 **不支持** mixed `[finding, review_artifact]` 输出
- 前端 artifact 接入点是 `ReviewDetailPageView.tsx` 的 `ReviewArtifactsPanel`，**不改** `frontend/src/app/skill-runs/[runId]/page.tsx`
- W1 **不新建** `GET /api/v1/review-artifacts?case_skill_run_id=` list 接口；用现有 `getReviewDetail(runId).artifacts`
- ai-create 改造方式：`messages.length === 0 && !skillId` 状态下显示 `ProductTypeSelector` 旁路；点击调 `from-blueprint` 后用 `updateSkillSession` 切到 InlineSkillEditor；**不改 useChat / create_skill_from_chat 老路径**
- `authoring_bundle_json` / `output_object_types_json` 是 Text 列；所有读写必须 `loads_json` / `dumps_json`，**禁止直接塞 dict**
- `section.title` 强制（避免 ReviewArtifactsPanel 与 `_artifact_markdown_lines` 显示机器 ID）
- `_meta` 字段从 5 个增到 7 个（加 `source_run_id` / `source_case_skill_run_id`）
- §6.3 校验函数在 generator persist 前 + PATCH 时**两处共用**，PATCH 校验失败 422 不写库
- Markdown 导出 jinja 优先，未配模板时 fallback 到现有 `_artifact_markdown_lines()`
- W4 验收口径调整：部署 + 跑通 2~3 例真实病例；连续 7 天试点放 Week 5 观测期

**rev 2.1 增补（codex review 第二轮应用）**：

- `from-blueprint` 必须创建 **可立即运行的 published skill**（§3.4.1）：`execution_profile='medical_strict'` + `applicable_review_type` 显式（非 `general_task`） + `is_published=1`。**不允许 draft skill**
- `workflow.py` 用单一 `_select_skill_path` 返回 `artifact / rules_only / platform_then_rules` 三类**真实 node name**，禁止把 conditional edge 指向函数（§3.2.1 修订）
- generator JSON 失败语义统一：仅 wrapper 完全无法构造时 `item.error=True → status='blocked'`；JSON 合法但缺 required section 仍 `status='completed' + _warnings`
- PATCH 时 blueprint source of truth 取 DB 旧 `_meta.blueprint_id`；新提交的 `_meta.blueprint_id` / `blueprint_version` / `source_run_id` / `source_case_skill_run_id` 不可变，违反 → 422
- 前端 `artifactKindLabel` 增 4~5 个新 kind 中文映射；`artifactStatusLabel` 加 `confirmed → 已确认`（§4.4）
- W4 自定义入口降级为 **stretch goal**，主验收只看 3 个稳定产物在试点环境跑通
- PR2 必跑 4 条回归测试（新老路径都不能炸）

**rev 2.2 增补（codex review 第三轮应用）**：

- W1 seed script 同样**必须按 §3.4.1 创建 published runnable skill**——不允许沿用 `skill_service.create_version`（默认 draft），否则第一周 demo 直接卡在 "skill 不可运行"
- `applicable_review_type` 与 `capability_type` **钉死复用现有值**：`medication_analysis_case_review` + `medication_analysis`，**不引入新字面量**（避开 `_assert_review_types` 白名单与 registry 语义改动）
- generator 必须写最小 `state["report"] = {final_outcome, overall_summary, overall_risk_level}`，让 `finalize_run`（`finalize_run.py:155-220`）能把 `overall_summary` 落到 `review_runs` 表，避免 review 详情页头部摘要空白
- `_artifact_row()` **完全不改**，§3.2 的"仅在 _artifact_row 中改 status"表述已撤回
- `from-blueprint` 是 v0 admin 工具旁路：直接 `INSERT skills + skill_versions`（is_published=1），**不走** `skill_service.create_version` / `publish_version` / `publish_gate`，注释写明 v0 fast path
- PATCH 必刷新 `updated_at = NOW()`
- Markdown 导出 `block_type='table'` 必须输出 GFM markdown table，禁止 JSON dump
- ArtifactRenderer 目录改为 `frontend/src/components/review-detail/artifacts/`（紧邻 `ReviewArtifactsPanel`）；`ProductTypeSelector` 放 `frontend/src/components/skill-studio/`
- PR2 回归清单加第 5 条：artifact 路径最小 state 单元测试

**rev 2.3 增补（codex review 第四轮应用）**：

- 新增 §3.4.2 **artifact-only skill auto-fallback 隔离规则**：`_find_auto_published_skill` SQL 加 `output_object_types_json NOT LIKE '%review_artifact%'` 排除条件；artifact 路径仅在 selected_skill_ids 显式选中时进入。**避免 v0 劫持老用药分析自动路径**
- §3.4.1 skills 表 INSERT 完整契约：补全 `skill_name` / `skill_code`（UNIQUE，`{kind}_{uuid}` 生成）/ `skill_category='drug'` / `status='published'`（**不能依赖 default `'draft'`**）/ `updated_by` / `publish_restricted` 等所有 NOT NULL 列
- skill_versions 表 INSERT 必填补全：`compiled_dsl_json` / `validation_result` / `method_compile_hash` 等给最小占位
- §3.5 generator 写 state.report 字段值改为合法枚举：成功 `final_outcome="normal"` + `overall_risk_level="low"`；warnings 非空 `final_outcome="insufficient_info"` + `overall_risk_level="medium"`；wrapper 失败 `final_outcome="blocked"` + `overall_risk_level="high"`。**不得使用 `"completed"` / `"info"`**（schemas/reviews.py:22,28 不允许）
- `from-blueprint` 接口忽略 body 同名字段（applicable_review_type / capability_type），后端常量胜出
- §3.2 修改文件表 `load_skill_version.py` 改动详细化：4 个 SELECT 分支（pinned / selected / auto / explicit_version_for_run）全部加 `sv.output_object_types_json` + `loads_json` 写入 skill_meta_bundle
- §3.4 接口清单加 admin guard 约定（复用 `check_review_read_access` 或加 admin-only guard）
- Markdown 导出必须新写 artifact-aware renderer（按 §2.3 sections + block_type 分发），**不能纯 fallback** 到 `_artifact_markdown_lines`（它不读 `data.rows`）
- §11 PR9 拆为 PR9（部署 + 烟雾，主线）+ PR9.5（自定义入口，stretch）独立 PR，避免相互阻塞
- PR2 回归清单加第 6 条：auto-fallback 隔离测试（不传 selected_skill_ids 时不能进 artifact 路径）

**rev 2.4 增补（codex review 第五轮应用）**：

- §3.4.2 隔离条件**扩展到 4 个 helper**：`load_skill_version.py::_find_auto_published_skill` + `load_skill_version.py::_find_bound_doc_fallback_skill` + `review_service.py::_find_auto_published_skill_for_review_type` + `review_service.py::_find_bound_doc_fallback_skill_for_review_type`，全部 SQL 加 `output_object_types_json NOT LIKE '%review_artifact%'`。**仅挡 auto 不挡 bound-doc fallback → 老路径仍可能被 artifact skill 劫持**
- §3.4.2 router 二级保险与 §3.2.1 伪代码统一：读 `state["runtime_options"]["selected_skill_ids"]`，**禁止写顶层** `state["selected_skill_ids"]`（worker.py:245、load_skill_version.py:375 的真实位置）
- §3.4 接口表 body 仅 3 字段（target_artifact_kind / name / description）；含其他同名字段（applicable_review_type / capability_type / status 等） → 后端返回 400 `unsupported_field`
- v0 blueprint 数量**全文统一为 4**（3 稳定 + 1 就位）；`care_monitoring_plan` 第 5 个固定为 W4 stretch，不计入 v0 验收。§1.2 / §9 / W4 三处口径一致
- §11 PR6 强制约定**重复完整 INSERT 契约**：明确指向 §3.4.1，并在 PR 条目内重复 `status='published'` / `skill_code` UNIQUE / `skill_category='drug'` 三个最易漏字段，避免 PR implementer 只看 PR 拆分
- §3.4.2 加 v0 fast-path 标注：Text + LIKE 是速度妥协，v1+ 迁 JSONB 时改 Python 层判断
- §3.4.1 `compiled_dsl_json` / `validation_result` / `method_compile_hash` 占位**理由修正**为"保持现有 reader 兼容"，**不是**"避免 NOT NULL 报错"（这三列 schema 上可空）
- §5 W3 任务行 markdown 模板说法修正：**新写 artifact-aware renderer**，仅当 artifact 不符合 §2.3 结构（兼容老审查型）时才回退 legacy `_artifact_markdown_lines()`
- §8 一周 demo Day 3 seed 脚本说法补全：明确按 §3.4.1 完整契约，重复三个最易漏字段
- PR2 回归测试第 6 条**强化**：bound-doc fallback 也必须排除 artifact-only（artifact-only 有 docs + 老 reasoning 无 docs 时仍不能 fallback 到 artifact）

**关键代码不动清单**：

- `backend/app/skill_runtime/artifacts.py` **整个文件**（含 `_artifact_row()` 与 `persist_platform_document_outputs`，v0 完全不改）
- `backend/app/graph/nodes/generate_report.py`
- `backend/app/services/skill_normalizer/pipeline.py`
- `backend/app/services/skill_service.py::create_version`（默认 draft，v0 旁路必须直接 INSERT 绕开此函数）
- `backend/app/services/skill_service.py::publish_version` 与 publish gate（v0 工具模式不走门禁）
- `backend/app/core/database_pg.py`（不加列、不加表、不加索引）
- `frontend/src/app/skill-runs/[runId]/page.tsx`
- ai-create `useChat` / `create_skill_from_chat` 老路径

如要回退任一决策，工时 / 风险须重新评估。
