# SelectedSkillSnapshot v1 — 执行契约

> 状态：**aligned-with-TermsLock-v1（第 18 轮 lint pass，2026-05-09）**
> 日期：2026-05-09
> 来源：v3 plan 第 12 轮 reviewer 指示——"先把三份执行契约钉死再进 Phase D 实施"
> 依赖：无（其他两份契约依赖此份）
>
> ⚠️ **第 16 轮 reviewer 锁定**：本文档**受 `_TermsLock-v1.md` 约束**；与 TermsLock 冲突时以 TermsLock 为准。TermsLock §11 仅保留人工复核关注点，不再作为未同步 backlog。
>
> 上游 plan：`tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md`（已封顶为方向草案）

---

## §1 目的与范围

### 1.1 为什么必须先钉死这份契约

v3 plan 12 轮 review 反复折腾，根本病根是**运行时三轴（review_type / runtime_adapter / product_id）没有运行时单一事实来源（SSOT）**。banner / publish gate / preload / report renderer / Creator 各自从不同位置 derive，最终漂移。

SelectedSkillSnapshot 是把三轴在 **run 维度**冻结的载体。这份契约不闭合：
- preload_skill_config 不知道从哪读 column_mapping
- banner 不知道从哪读 product_id
- retry/replay 读 live skill_versions 行为飘
- Phase D-α 真实 Excel e2e 跑不通

### 1.2 范围

**In scope**：
- `selected_skills_json` 字段定义（v0 → v1 schema 演进）
- 三轴在 run 维度的冻结时机和路径
- preload_skill_config / _build_workflow_state 的读取契约
- retry/replay 行为
- 历史 v0 run 兼容策略

**Out of scope**：
- LaunchContract v2 字段细节 → 见 `LaunchContract-v2.md`（v1 仅嵌入 LaunchContract v2 整体作为子文档）
- EvidenceItem v2 / table_cell → 见 `EvidenceItem-v2-table_cell.md`
- KB snapshot 冻结（KB 域自有 snapshot 机制）
- skill DSL bundle 冻结（已在 load_skill_version 处理）

---

## §2 v0 vs v1 schema 对比

### 2.1 v0 现状（review_service.py:1567-1614）

当前 `_resolve_selected_skill_snapshots()` 写入 `selected_skills_json`，每条 skill 6 字段：

```json
{
  "skill_id": "...",
  "skill_version_id": "...",      // 来源：LATERAL JOIN latest published version
  "version_label": "...",
  "capability_type": "...",       // s.capability_type or 'legacy_case_review'
  "review_type": "...",           // s.applicable_review_type
  "sequence_no": 0,
  "attempt_no": 1
}
```

**v0 隐含问题**：
- LATERAL JOIN 选 latest version → 同一 run 在 publish 后 retry 可能拿到不同 version_id（虽然 _resolve 写入时已固化，但下游若有人查 live 表会走偏）
- 不冻结 `runtime_adapter` → graph dispatch 必须查 live `skill_versions.runtime_adapter`
- 不冻结 `product_id` → banner / publish gate 没 SSOT
- 不冻结 `authoring_bundle_snapshot` → preload_skill_config 必须查 live → 与 publish 后变更产生竞态

### 2.2 v1 扩展（本契约定义）

v1 在 v0 上扩展 4 个字段：

```json
{
  // === v0 沿用（不动）===
  "skill_id": "...",
  "skill_version_id": "...",
  "version_label": "...",
  "capability_type": "...",
  "review_type": "...",
  "sequence_no": 0,
  "attempt_no": 1,

  // === v1 新增 ===
  "snapshot_schema_version": "v1",
  "product_id": "clinical_table_batch_review",
  "runtime_adapter": "clinical_table_batch",
  "authoring_bundle_snapshot": {
    "// 完整冻结 skill 端编辑期常量": "...",
    "facts_contract_preset": "ppi_prescription_facts_v1",
    "report_template_preset": "ppi_table_batch_v1",
    "section_schema_preset": null,
    "execution_profile": "medical_strict",
    "parser_preset": {
      "sheet_strategy": "user_select",
      "column_mapping": {"...": "..."},
      "merged_cell_handling": "fill_down_then_right_with_layer_separation",
      "header_row_count_auto_detect": true,
      "max_header_rows": 3,
      "patient_grouping_strategy": "by_patient_id"
    },
    "launch_contract": {
      "// LaunchContract v2 完整字段（见 LaunchContract-v2.md）": "...",
      "kind": "case",
      "needs_kb_docs": true,
      "uses_legacy_rule_reasoner": false,
      "needs_rule_assets": true,
      "accepts_file_types": ["xlsx", "xls", "csv"],
      "runner_scope": "case",
      "result_surface": "table_batch_report",
      "requires_upload": true,
      "max_files_per_run": 1,
      "max_file_size_mb": 50
    }
  }
}
```

### 2.3 v1 → v0 兼容矩阵

| 字段 | v0 | v1 | retry 历史 v0 run 行为 |
|---|---|---|---|
| skill_id | ✓ | ✓ | ✓ 兼容 |
| skill_version_id | ✓ | ✓ | ✓ 兼容 |
| capability_type | ✓ | ✓ | ✓ 兼容 |
| review_type | ✓ | ✓ | ✓ 兼容 |
| product_id | - | ✓ | **缺 → blocked** |
| runtime_adapter | - | ✓ | **缺 → blocked** |
| authoring_bundle_snapshot | - | ✓ | **缺 → blocked** |
| snapshot_schema_version | - | ✓ | 缺时按 v0 处理 |

---

## §3 字段语义详解

### 3.1 三轴字段（互不依赖，独立 SSOT）

| 字段 | 轴 | 含义 | 来源 | 取值 |
|---|---|---|---|---|
| review_type | 轴 1 业务类型 | 做什么业务问题（PPI 用药点评 / 病历审核 / 抗凝点评 ...）| `skills.applicable_review_type` 列 | Literal: `ppi_medication_review` / `chart_qc_case_review` / ... |
| runtime_adapter | 轴 2 输入形态 | 数据怎么进来（PDF case / xlsx batch / free text ...）| `skill_versions.runtime_adapter` 列（**v3 plan §3.2 已定 schema 加列**）或 authoring_bundle_json 内含字段 | Literal: `clinical_case` / `clinical_table_batch` |
| product_id | 轴 3 用户产品 | 用户看到什么产品入口 | `skill_versions.authoring_bundle_json.product_id` | 与 product_registry entry id 一致，如 `clinical_table_batch_review` |

**关键独立性测试**（v1 验收必须过）：
- 切换 product_id 不切 review_type：是否真做不同业务？
- 切换 runtime_adapter 不切 review_type：同业务能换输入形态？
- 切换 review_type 不切 runtime_adapter：换业务但保留输入形态？

### 3.2 authoring_bundle_snapshot 字段

**冻结源**：`skill_versions.authoring_bundle_json`（已有列，无 DDL 变更）

**Immutability**：snapshot 一旦写入 selected_skills_json，**任何节点不可修改**；retry / replay 必须读相同 snapshot。

**子字段嵌套**：

```
authoring_bundle_snapshot
├── facts_contract_preset      (string)  → preset_id (引用 chart_platform/presets/facts_contracts/)
├── report_template_preset     (string)  → preset_id (引用 chart_platform/presets/report_templates/)
├── section_schema_preset      (string|null)
├── execution_profile          (string)  → e.g., "medical_strict"
├── parser_preset              (object)  → 编辑期 parser 常量（仅 runtime_adapter=clinical_table_batch 必填）
│   ├── sheet_strategy         (string)
│   ├── column_mapping         (object)
│   ├── merged_cell_handling   (string)
│   ├── header_row_count_auto_detect (bool)
│   ├── max_header_rows        (int)
│   └── patient_grouping_strategy (string)
└── launch_contract            (object)  → LaunchContract v2 完整内容（见 LaunchContract-v2.md）
    ├── mode / needs_kb_docs / uses_legacy_rule_reasoner / needs_rule_assets
    ├── accepts_file_types
    ├── runner_scope
    ├── result_surface
    ├── requires_upload
    ├── max_files_per_run
    └── max_file_size_mb
```

### 3.3 snapshot_schema_version 字段

- 类型：`Literal["v1"]`（v1 阶段固定值；v2 后改）
- 用途：未来演进时区分 schema 版本
- 缺失语义：缺值 → 按 v0 处理（即缺 product_id / runtime_adapter / authoring_bundle_snapshot → blocked）

---

## §4 冻结时机和路径

### 4.1 主路径：create_run 时 _resolve_selected_skill_snapshots

**位置**：`backend/app/services/review_service.py:1567-1614`

**v1 修订要点**：

```python
def _resolve_selected_skill_snapshots(conn, selected_skill_ids):
    # v0 SQL 沿用（LATERAL JOIN 选 latest published）
    # v1 增加 SELECT 列：sv.runtime_adapter, sv.authoring_bundle_json
    rows = fetch_all(
        conn,
        f"""
        SELECT s.skill_id,
               s.applicable_review_type,
               COALESCE(s.capability_type, 'legacy_case_review') AS capability_type,
               latest.skill_version_id,
               latest.version_label,
               latest.runtime_adapter,            -- v1 新增
               latest.authoring_bundle_json       -- v1 新增
        FROM skills s
        LEFT JOIN LATERAL (
            SELECT sv.skill_version_id, sv.version_label,
                   sv.runtime_adapter, sv.authoring_bundle_json
            FROM skill_versions sv
            WHERE sv.skill_id = s.skill_id
            ORDER BY ...  -- v0 沿用
            LIMIT 1
        ) AS latest ON TRUE
        WHERE s.skill_id IN ({placeholders})
        """,
        ...
    )
    snapshots = []
    for sequence_no, skill_id in enumerate(selected_skill_ids):
        row = by_id.get(str(skill_id)) or {}
        bundle = loads_json(row.get("authoring_bundle_json"), {}) if row else {}
        snapshots.append({
            # v0 字段沿用
            "skill_id": skill_id,
            "skill_version_id": row.get("skill_version_id"),
            "version_label": row.get("version_label"),
            "capability_type": row.get("capability_type"),
            "review_type": row.get("applicable_review_type"),
            "sequence_no": sequence_no,
            "attempt_no": 1,

            # v1 新增字段
            "snapshot_schema_version": "v1",
            "product_id": bundle.get("product_id"),
            "runtime_adapter": _resolve_runtime_adapter(row, bundle),
            # 第 13 轮 P2-10 修正：runtime_adapter 派生不能简单默认 clinical_case；
            # 必须按 skill_service.py:148 现有规则——根据 runtime_mode / execution_profile
            # 推导 prompt / workflow / deep_agent / clinical_case；缺失时 raise（不静默 fallback）
            "authoring_bundle_snapshot": {
                "facts_contract_preset": bundle.get("facts_contract_preset"),
                "report_template_preset": bundle.get("report_template_preset"),
                "section_schema_preset": bundle.get("section_schema_preset"),
                "execution_profile": bundle.get("execution_profile"),
                "parser_preset": bundle.get("parser_preset"),
                "launch_contract": infer_launch_contract(skill=row, version=row),  # 现有函数（launch_contract_service.py:50）；**第 14 轮 P2 修正函数名**
            },
        })
    return snapshots
```

**关键变更**：
- SELECT 列增加 `sv.runtime_adapter` + `sv.authoring_bundle_json`
- 派生字段：`runtime_adapter` 优先读 column（v3 plan 已定义新增 column），fallback 读 bundle
- launch_contract 通过单独 helper 派生（参照 `launch_contract_service.py:50` 现有逻辑）

### 4.2 派生路径：bootstrap demo skill 时

**位置**：`backend/app/services/bootstrap.py:611 PLATFORM_DEMO_SKILL_FILES + :696 _ensure_platform_demo_skill`

**v1 要求**：
- demo skill JSON 必须含 `runtime_adapter` 顶层字段（用于回填 skill_versions.runtime_adapter 列）
- demo skill JSON 必须含 `product_id` 顶层字段或 authoring_meta.product_id（用于回填 authoring_bundle_json）
- `_ensure_platform_demo_skill()` INSERT skill_versions 时必须写入：
  - `runtime_adapter` 列
  - `authoring_bundle_json` JSON 内含 product_id / parser_preset / launch_contract
  - `default_launch_contract_json`（skills 表，从 demo JSON 拷贝）
  - `launch_contract_json`（skill_versions 表，从 demo JSON 拷贝）

### 4.3 GraphState 注入路径（沿用 v0）

**位置**：`backend/app/services/review_service.py:2437 _build_workflow_state`

**v1 要求**：
- selected_skills 解析后，必须为 GraphState 派生顶层快捷字段：
  - `state["product_id"] = selected_skills[0]["product_id"]`（PPI 表批 V0 单 skill）
  - `state["runtime_adapter"] = selected_skills[0]["runtime_adapter"]`
  - `state["preloaded_skill_config"]` ← `selected_skills[0]["authoring_bundle_snapshot"]`
- 这些字段供 graph 节点直读，不再各处 derive

---

### 4.4 retry/replay 路径继承契约（**第 13 轮 P0-1 强制修补**）

**事实约束**（reviewer 第 13 轮实测）：
- 当前 retry 路径：`review_service._build_retry_review_payload` (line 2380+) → 重构 `CreateReviewRequest` 传 `skill_ids=saved_skill_ids` → `retry_review_queued` → `create_review_queued` → 新 run_id 创建时**重新调** `_resolve_selected_skill_snapshots()` (line 1717)
- 这意味着即使原 run.selected_skills_json 已冻结 v1 snapshot，retry 时新 run 仍会从 live skill_versions 重新派生 → publish 新版本后 retry **结果可能漂移**
- 契约 §4.1 / §6.1 写的"snapshot 一旦冻结不变"在 retry 路径**不成立**

**v1 必须补的契约**：retry 复制（不重派生）原 run snapshot

#### 4.4.1 修订 _build_retry_review_payload（**第 14 轮 P0-1 修正：snapshot 不走 RuntimeOptions**）

**事实约束（reviewer 第 14 轮实测）**：
- `SkillRunRuntimeOptions` (schemas/skill_runs.py:22) 和 `RuntimeOptions` (reviews.py:38) 都是 Pydantic model 固定字段
- `create_review_queued` 在 review_service.py:2006 调 `payload.runtime_options.model_dump()` —— **额外字段会被过滤丢弃**
- 把 `_inherited_selected_skills_snapshot` 塞进 runtime_options.model_extra 不可靠（取决于 model_config extra 设置）

**v1 决策（snapshot 走 retry tuple，不走 CreateReviewRequest）**：

snapshot 作为 `_build_retry_review_payload` 的**独立返回值**，由 `retry_review_queued` 直接传给 `create_review_queued` 的新 keyword argument，绕开 Pydantic schema：

```python
def _build_retry_review_payload(conn, run_id, *, reason, runtime_options_patch, user_id):
    base = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = %s", (run_id,))
    case = fetch_one(conn, "SELECT * FROM review_cases WHERE case_id = %s", (base["case_id"],))
    files = fetch_all(conn, "SELECT file_id FROM review_case_files WHERE case_id = %s", (base["case_id"],))

    runtime_opts = loads_json(base["runtime_options_json"], {})
    if isinstance(runtime_options_patch, dict) and runtime_options_patch:
        runtime_opts.update(runtime_options_patch)
    runtime_opts["retry_reason"] = reason
    runtime_opts["retry_parent_run_id"] = run_id

    # === v1 关键修订（第 14 轮 P0-1）===
    # snapshot 不进 runtime_opts（会被 Pydantic 过滤）；作为独立返回值
    saved_snapshot = loads_json(base.get("selected_skills_json"), [])
    if saved_snapshot and saved_snapshot[0].get("snapshot_schema_version") == "v1":
        inherited_snapshot = saved_snapshot
    elif saved_snapshot:
        raise SnapshotSchemaError(
            f"retry blocked: original run {run_id} has v0 selected_skills_json. "
            f"Backfill to v1 first or create a new run from scratch."
        )
    else:
        raise SnapshotSchemaError(f"retry blocked: original run {run_id} has no selected_skills_json")

    saved_skill_ids = loads_json(base.get("skill_ids_json"), [])
    saved_review_types = loads_json(base["review_types_json"], [])

    payload = CreateReviewRequest(
        case_name=case["case_name"],
        # ... v0 字段沿用（不含 inherited_snapshot）
        skill_ids=saved_skill_ids,
        review_types=saved_review_types if not saved_skill_ids else None,
        runtime_options=runtime_opts,
    )

    # 返回 4-tuple：payload + user_id + case_id + inherited_snapshot
    return payload, effective_user_id, str(base["case_id"]), inherited_snapshot


async def retry_review_queued(conn, run_id, *, reason, runtime_options_patch, user_id, role):
    payload, effective_user_id, case_id, inherited_snapshot = _build_retry_review_payload(
        conn, run_id, reason=reason, runtime_options_patch=runtime_options_patch, user_id=user_id,
    )
    return await create_review_queued(
        conn, payload,
        user_id=effective_user_id,
        role=role,
        case_id_override=case_id,
        inherited_snapshot=inherited_snapshot,  # ← v1 新增 keyword argument
    )
```

#### 4.4.2 修订 create_review_queued

```python
async def create_review_queued(
    conn, payload,
    *, user_id, role, case_id_override,
    inherited_snapshot: Optional[list[dict]] = None,  # ← v1 新增
):
    if inherited_snapshot is not None:
        # v1 retry 路径：直接用原 run snapshot，跳过 _resolve
        snapshot = _bump_snapshot_attempt(inherited_snapshot)
    else:
        # v1 新建 run 路径：走 _resolve_selected_skill_snapshots（§4.1）
        snapshot = _resolve_selected_skill_snapshots(conn, payload.skill_ids)

    # 写 review_runs.selected_skills_json = snapshot
    ...


def _bump_snapshot_attempt(inherited_snapshot: list[dict]) -> list[dict]:
    """retry 时复制 snapshot，仅 attempt_no +1"""
    return [
        {**entry, "attempt_no": (entry.get("attempt_no") or 1) + 1}
        for entry in inherited_snapshot
    ]
```

**关键**：snapshot 作为函数 keyword argument 传递，不经过 Pydantic schema 序列化；保证 retry 必继承原 snapshot。

#### 4.4.3 retry 行为契约总结

| 场景 | 行为 |
|---|---|
| retry v1 run | 复制原 snapshot 到新 run，attempt_no +1，**不**重派生；不读 live skill_versions |
| retry v0 run | **blocked**（强制 backfill 升 v1 或重发起 run，§6.3）|
| retry 缺 selected_skills_json | blocked（数据损坏，需运维介入）|
| retry 时 publish 了新版本 | 新 run 走老 snapshot，**结果与原 run 一致**（这是 SSOT 核心目标）|
| 新建 run（非 retry）| 正常走 _resolve_selected_skill_snapshots（§4.1），拿当前 publish 版本 |

#### 4.4.4 case_skill_run attempt retry vs review_run retry（**第 13 轮 P2 缺失内容补**）

平台有两种 retry 语义，本契约必须区分：

| retry 类型 | 入口 | 行为 |
|---|---|---|
| **review_run retry**（本节 §4.4.1-4.4.3）| `retry_review_queued()` | 创建**新 review_run**，case_id 沿用，selected_skills_snapshot 复制 |
| **case_skill_run attempt retry**（任务级重试）| `case_skill_run_service.retry_attempt()` 或 worker 自动重试 | **不**创建新 review_run；同一 review_run 内 attempt_no +1；selected_skills_snapshot 不动 |

`case_skill_run` attempt retry 走的是 worker 重新执行同一 GraphState 路径，**根本不会经过 _resolve_selected_skill_snapshots**——这条路径**自动符合**契约（不漂移）。本契约 §4.4 全部针对 review_run retry。

## §5 消费方（读取契约）

### 5.1 preload_skill_config（新建 graph node）

**位置**：`backend/app/graph/nodes/preload_skill_config.py`（v3 plan §5.1 新建）

**严格契约（核心约束）**：
- **仅**从 `state["selected_skills"]` / `state["preloaded_skill_config"]` 读
- **禁** SELECT skills / skill_versions 表
- **禁** fallback 到 latest version / live authoring_bundle_json
- 缺 `authoring_bundle_snapshot` → `flags["blocked"] = True` + error="snapshot_v1_missing"，进 finalize

```python
def preload_skill_config(state: GraphState) -> GraphState:
    selected_skills = state.get("selected_skills") or []
    if not selected_skills:
        state["flags"]["blocked"] = True
        state["errors"].append({"node": "preload_skill_config", "message": "no_selected_skills"})
        return state

    primary = selected_skills[0]  # V0 仅支持单 skill table batch

    if primary.get("snapshot_schema_version") != "v1":
        state["flags"]["blocked"] = True
        state["errors"].append({
            "node": "preload_skill_config",
            "message": "snapshot_v1_required",
            "actual_version": primary.get("snapshot_schema_version") or "v0",
        })
        return state

    bundle_snapshot = primary.get("authoring_bundle_snapshot")
    if not bundle_snapshot:
        state["flags"]["blocked"] = True
        state["errors"].append({"node": "preload_skill_config", "message": "authoring_bundle_snapshot_missing"})
        return state

    # 写入 GraphState 供下游 parse_table / extract_table_facts 等读
    state["preloaded_skill_config"] = bundle_snapshot
    state["product_id"] = primary.get("product_id")
    state["runtime_adapter"] = primary.get("runtime_adapter")
    return state
```

### 5.2 _build_workflow_state（修订）

**位置**：`backend/app/services/review_service.py:2437`

**v1 修订要点**：
- 解析 selected_skills_json 后派生 GraphState 顶层字段（见 §4.3）
- retry / replay 走相同路径，不查 live skill_versions

### 5.3 publish gate

**位置**：`backend/app/services/skill_normalizer/publish_gate.py:111` (NL gate) + `validate_clinical_table_batch_publish`（v3 plan §7.4 新增）

**注**：publish gate 是 **skill 维度** 校验（skill 是否可发布），**不消费** selected_skills_json snapshot（snapshot 是 run 维度）。但 publish gate 校验的字段必须与 snapshot 字段一致（保证 publish 通过的 skill 在 _resolve 时能写出完整 v1 snapshot）：
- `skill_versions.runtime_adapter` 必须有值（否则 _resolve 后 snapshot.runtime_adapter 缺）
- `skill_versions.authoring_bundle_json` 必须含 product_id / parser_preset / launch_contract（否则 _resolve 后 snapshot.authoring_bundle_snapshot 缺字段）

### 5.4 banner / report renderer

**位置**：
- `frontend/src/components/PilotStatusBanner.tsx`（v3 plan §6.4 新建）
- `frontend/src/components/RunReportEvidence.tsx`（v3 plan §6.4 新建）

**消费契约**：
- 通过 `review_runs.selected_skills_json[0].product_id` 渲染 banner（不查 live skill）
- 通过 `selected_skills_json[0].runtime_adapter` 决定 evidence renderer 路径（table_cell vs kb_chunk）

### 5.5 Creator dispatch（Phase E）

Phase C.4/C.5 Creator 骨架前置：
- `SkillCreationPlan` 输出三元组 `(product_id, runtime_adapter, review_type)`
- create_skill_from_plan 写入 skill_versions.authoring_bundle_json + skill_versions.runtime_adapter
- 后续 _resolve 走 v1 路径

---

## §6 retry/replay 行为

### 6.1 严格 snapshot-only 读

retry / replay 路径下：
- ❌ 任何节点禁查 live `skill_versions`（除 _resolve 自身）
- ❌ 任何节点禁 fallback 到 latest version
- ❌ 任何节点禁"snapshot 缺失走默认值"
- ✅ 仅从 review_runs.selected_skills_json 读

### 6.2 缺字段 hard block 规则

| 缺失字段 | 行为 | error 码 |
|---|---|---|
| selected_skills_json 整列缺失 | blocked | `selected_skills_json_missing` |
| snapshot_schema_version != "v1" | blocked | `snapshot_v1_required` |
| product_id 缺 | blocked | `snapshot_product_id_missing` |
| runtime_adapter 缺 | blocked | `snapshot_runtime_adapter_missing` |
| authoring_bundle_snapshot 缺 | blocked | `authoring_bundle_snapshot_missing` |
| authoring_bundle_snapshot.launch_contract 缺 | blocked | `launch_contract_missing` |
| (table_batch only) authoring_bundle_snapshot.parser_preset 缺 | blocked | `parser_preset_missing_for_table_batch` |

所有 blocked 路径走 finalize → run 终态 `final_outcome = "blocked"`（TermsLock §6.2 Literal 仅允许 normal / insufficient_info / blocked），具体原因写入 `errors[].error_type`（见上表，如 `snapshot_v1_required` / `launch_contract_missing` / `parser_preset_missing_for_table_batch`），UI 提示用户**重新发起 run**（不允许半路升级 schema）。

### 6.3 历史 v0 run 兼容策略

v1 上线前已存在的 review_runs（selected_skills_json 是 v0 schema）面临三种处置：

**选项 A：一次性 backfill 脚本（推荐）**（**第 14 轮 P1-8 修正：实测主场景是 skill_version_id NULL**）

实测背景（database_pg.py:2653）：历史 review_runs.selected_skills_json 由迁移脚本写入，**skill_version_id 字段普遍为 NULL**——这是主场景，不是失败边界。

在 v1 部署前 / 部署中执行 `backend/scripts/backfill_selected_skills_v0_to_v1.py`：
- 扫描 `review_runs WHERE selected_skills_json IS NOT NULL`
- 对每行 selected_skills_json：
  - **主场景（skill_version_id IS NULL，多数）**：按 skill_id 反查 latest published `skill_versions`（与现有 _resolve LATERAL JOIN 同源），派生 v1 字段
  - **次场景（skill_version_id 已写）**：按该 skill_version_id 精确查 skill_versions 派生 v1
- 派生 v1 字段（product_id / runtime_adapter / authoring_bundle_snapshot）
- UPDATE review_runs SET selected_skills_json = ...
- 失败行（skill 已删除 / authoring_bundle 完全缺）写日志，标 `backfill_status='blocked'`

**选项 B：标 v0 run 为 immutable，禁 retry**

- review_runs 表加列 `snapshot_schema_compat`（默认 v1，旧 run backfill 为 v0）
- v0 run retry 时直接 blocked，提示用户"此 run 创建于旧版本，需重新上传文件并发起新 run"

**选项 C：不允许 retry 旧 run（最严格）**

- 不做 backfill，所有 v0 run 一律 immutable
- 用户重发起 run

**推荐**：选项 A + 选项 B 组合：
- 部署 v1 时跑 backfill 脚本，能 backfill 的 run 升 v1
- backfill 失败的 run 标 v0 immutable，禁 retry
- 不留 dual-mode 处理逻辑（运行时永远只见 v1）

### 6.4 attempt_no 字段语义

v0 已有 `attempt_no`（默认 1）。v1 沿用，retry 时由 review_service.create_retry_run 增加；snapshot 中的 `attempt_no` 表示该 skill 在当前 run 的第几次尝试，**不**作为 SSOT 演进字段。

---

## §7 触面清单

### 7.1 写入触面

| # | 文件 | 行号 | 改动 |
|---|---|---|---|
| W1 | `backend/app/services/review_service.py` | 1567-1614 | `_resolve_selected_skill_snapshots` 扩展 SELECT 列 + 写 v1 字段 |
| W2 | `backend/app/services/bootstrap.py` | 611, 696 | demo skill JSON 加 product_id / runtime_adapter；`_ensure_platform_demo_skill` 写 skill_versions.runtime_adapter + authoring_bundle_json + default_launch_contract_json |
| W3 | `backend/scripts/backfill_selected_skills_v0_to_v1.py` | 新建 | 一次性 backfill 脚本（选项 A）；**第 13 轮 P1-7 修正**：主场景是历史 selected_skills_json.skill_version_id IS NULL（实测 database_pg.py:2655 历史迁移产物），**不是**失败边界——backfill 必须按 skill_id 反查 latest published version 派生（明确 deterministic 规则） |
| W4 | `backend/app/core/database_pg.py` | (existing) | 确认 skill_versions 已有 runtime_adapter 列 + authoring_bundle_json 列；如缺，加 DDL（v3 plan 已定 runtime_adapter 加列） |
| W5 | `backend/app/services/launch_contract_service.py` | 50+ | **第 13 轮 P2 修正**：函数名是 `infer_launch_contract`（不是 resolve_launch_contract）；v1 snapshot 嵌入 LaunchContract v2 完整内容，详见 LaunchContract-v2.md |
| **W6** | **`backend/app/services/review_service.py`** | **2380-2435** | **第 13 轮 P0-1 + 第 14 轮 P0-1 修订**：`_build_retry_review_payload` 返回 4-tuple `(payload, user_id, case_id, inherited_snapshot)`（**不**写 runtime_opts，会被 Pydantic 过滤）；`create_review_queued` 加 keyword argument `inherited_snapshot` 显式接收（详见 §4.4） |
| **W7** | **`backend/app/services/review_service.py`** | **1717 + retry 入口** | **第 13 轮 P0-1 必加**：新建 `_bump_snapshot_attempt()` helper；retry path 不再走 _resolve |

### 7.2 读取触面

| # | 文件 | 行号 | 改动 |
|---|---|---|---|
| R1 | `backend/app/graph/nodes/preload_skill_config.py` | 新建 | 严格读 snapshot，禁 live fallback |
| R2 | `backend/app/services/review_service.py` | 2437-2475 | `_build_workflow_state` 派生 GraphState.product_id / runtime_adapter / preloaded_skill_config |
| R3 | `backend/app/graph/state.py` | (现有) | 加字段 `product_id: str / runtime_adapter: str / preloaded_skill_config: dict` |
| R4 | `backend/app/services/skill_run_router_service.py` | 创建 GraphState 处 | 同 R2 |
| R5 | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx` | 现有 | 通过 review_runs API 读 selected_skills_json[0].product_id 渲染（不直接查 skill） |
| R6 | `frontend/src/components/PilotStatusBanner.tsx` | 新建 | 同 R5 |

### 7.3 测试触面

| # | 文件 | 改动 |
|---|---|---|
| T1 | `backend/tests/contracts/test_selected_skill_snapshot_v1.py` | 新建：覆盖 §6.2 缺字段 hard block 全路径 |
| T2 | `backend/tests/integration/test_retry_run_v1_stable.py` | 新建：v1 run 重跑 100 次，selected_skills_json 不变；live publish 后 retry 仍读旧 snapshot |
| T3 | `backend/tests/integration/test_v0_run_blocked_for_retry.py` | 新建：v0 selected_skills_json 的 run 在 retry 时 blocked |
| T4 | `backend/tests/scripts/test_backfill_selected_skills_v0_to_v1.py` | 新建：backfill 脚本 dry-run + 实测 |

---

## §8 验收 checklist（land 前必过）

- [ ] **W1 _resolve 写入**：手控创建 1 个 PPI table batch run，SELECT review_runs.selected_skills_json 验证含 v1 字段全集（含 authoring_bundle_snapshot.launch_contract）
- [ ] **W2 bootstrap**：删 review_runs 后重启服务，bootstrap 写入 demo skill_versions 行含 runtime_adapter='clinical_table_batch' + authoring_bundle_json.product_id='clinical_table_batch_review'
- [ ] **R1 preload 严格**：单测验证 preload_skill_config 不查 DB（mock SELECT 失败，preload 仍能跑通）
- [ ] **R1 缺字段 hard block**：单测验证缺 product_id / runtime_adapter / authoring_bundle_snapshot 三种情况都 blocked + 正确 error 码
- [ ] **retry 稳定**：T2 测试通过——v1 run 重跑 100 次，每次结果 finding 集合 / evidence 集合一致
- [ ] **publish 后 retry 不漂（第 13 轮 P0-1 关键验收）**：手控测试——v1 run 完成后，对应 skill publish 一个新版本，retry 老 run 必须**复制原 snapshot**（attempt_no +1，其他字段不变），SELECT 新 run.selected_skills_json 验证 skill_version_id == 原 run.selected_skills_json.skill_version_id（不是新 published version）
- [ ] **case_skill_run attempt retry 不漂**：worker 重试同一 review_run 时，selected_skills_json 完全不动（仅 attempt 计数）
- [ ] **v1 retry 不调 _resolve**：在 _resolve_selected_skill_snapshots 入口加 logger.info，retry 路径必须不出现该日志
- [ ] **v0 retry blocked**：T3 测试通过——构造 v0 selected_skills_json 的 run，retry 时立即 blocked + error="snapshot_v1_required"
- [ ] **backfill dry-run**：选项 A 脚本 dry-run 输出报告，可读 / 可审计 / 可估失败行
- [ ] **三轴独立性**：手控创建 3 个 demo skill：(ppi_medication_review, clinical_case)、(ppi_medication_review, clinical_table_batch)、(chart_qc_case_review, clinical_case)；验证 banner / publish gate / Creator dispatch 三处都能正确按 product_id 分流，不混
- [ ] **LATERAL JOIN latest 风险评估**：审查 _resolve SQL，确认 LATERAL JOIN 选 latest 在 v1 snapshot 写入后**冻结**（即使 publish 新版本也不影响已写 snapshot）
- [ ] **frontend 不查 live skill**：grep frontend 代码，banner / report renderer **不**应直接 fetch /api/v1/skills/{skill_id}（必须读 review_runs API 返回的 selected_skills_json）

---

## §9 与其他契约的边界

### 9.1 与 LaunchContract v2 的关系

```
SelectedSkillSnapshot v1
└── authoring_bundle_snapshot
    └── launch_contract  ← LaunchContract v2 完整内容
```

- v1 snapshot **嵌入** LaunchContract v2 整体（不引用，不解构）
- LaunchContract v2 字段定义见 `LaunchContract-v2.md`
- v1 snapshot 写入时通过 `launch_contract_service.infer_launch_contract(skill=..., version=...)` 派生（**第 14 轮 P2 修正函数名**：现有函数是 infer_launch_contract，不是 resolve_launch_contract）；与 publish gate / runtime gating 同源
- LaunchContract v2 演进时（v2 → v3）：新建 v2 snapshot，旧 v1 snapshot 不动

### 9.2 与 EvidenceItem v2 / table_cell 的关系

EvidenceItem v2 通过以下路径间接读 v1 snapshot：
- `state["product_id"]` 决定是否启用 table_cell evidence path
- `state["runtime_adapter"] == "clinical_table_batch"` 决定 evidence guardrail 是否要求 table_cell ≥ 1
- 不直接读 selected_skills_json

EvidenceItem v2 字段定义见 `EvidenceItem-v2-table_cell.md`。

### 9.3 与 v3 plan §5.13 / §5.15 的关系

v3 plan §5.13 (product_id SSOT) + §5.15 (preload snapshot 严格化) 已写决策方向。本契约是**该决策的可执行规范**——v3 plan 是方向草案，本契约是实施基线。

---

## §10 演进策略

### 10.1 v1 → v2

**触发条件**：以下任一发生时考虑升 v2：
- 加新轴（如"环境"轴：dev / staging / prod）
- launch_contract 大改（不向前兼容）
- preload 路径需要新冻结字段

**升级原则**：
- 加字段：通过 `snapshot_schema_version: "v2"` 标识；旧 v1 run retry 仍按 v1 schema
- 改字段语义：禁；改语义需要新版本号
- 删字段：禁（破坏 retry/replay）

**dual-mode 期**：
- v2 部署后 6 个月内，runtime 必须支持 v1 + v2 双 schema
- 6 个月后 v1 标 deprecated，所有 v1 run 走 backfill 升 v2 或 immutable
- 永久不允许 v0 / v1 / v2 三 schema 同时跑（最多 dual）

### 10.2 backwards compat

v0 → v1：
- v0 run retry：blocked（强制重发或 backfill 升 v1）
- v1 run retry：永久按 v1 schema 跑

### 10.3 schema 演进 review 流程

每次升级必须过：
1. 写入端单元测试（_resolve 输出 v_x schema）
2. 读取端单元测试（preload 处理 v_x）
3. retry 实测：v_(x-1) run / v_x run 各重跑 100 次稳定
4. backfill 脚本 dry-run 报告
5. reviewer (codex / 临床) 双轨审

---

## §11 不在范围

- KB snapshot 冻结（KB 域有自己的 snapshot 机制，与 selected_skills 不同源）
- skill DSL bundle 冻结（已在 load_skill_version 处理；DSL bundle 与 authoring_bundle_snapshot 不同——DSL 是"运行时规则集合"，bundle 是"编辑期产品定义"）
- 跨用户 / 跨团队 snapshot 共享（snapshot 是 per-run，不共享）
- snapshot 加密 / 防篡改（依赖 DB 行级权限）
- 多 skill table batch（V0 仅支持单 skill；多 skill 时 selected_skills 是 list，但 V0 仅取 selected_skills[0]）

---

## §12 land 前 reviewer 审查重点

请 reviewer 重点审查：

1. **W1 SQL 改动**：LATERAL JOIN 加 SELECT 列是否影响现有 publish 后 retry 的 immutability（之前是不是已经存在 latest 漂移问题）
2. **W2 bootstrap**：demo skill JSON schema 加 product_id 是否影响现有非 PPI demo skill（chart_qc / 用药点评等的 demo skill 是否要 backfill v1 字段）
3. **R1 preload 严格化**：禁查 live 是否影响现有 chart_qc / NL skill 的 retry 路径（这些 skill 现在没用 authoring_bundle_snapshot，是否要补全 v1 字段才能 retry）
4. **§6.3 历史 v0 run 兼容**：选项 A backfill 是否会处理失败行（skill_version 已删除）；选项 B 标 immutable 是否会遗漏边界 case
5. **§9.1 嵌入 LaunchContract**：v1 snapshot 嵌入 LaunchContract v2 是否引入 v1 / v2 字段联动升级风险
6. **三轴独立性测试**：§8 checklist 第 9 项是否覆盖足够多组合
7. **product_id 来源单一性**：authoring_bundle_json.product_id 是否会与未来某个"product_id 加 DDL 列"决策冲突（如果未来要加列，迁移路径如何）
