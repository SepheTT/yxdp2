# LaunchContract v2 — 执行契约

> 状态：**aligned-with-TermsLock-v1（第 18 轮 lint pass，2026-05-09）**
> 日期：2026-05-09
> 来源：v3 plan 第 11 轮 P1-vi 决策（复用现有 launch_contract，不新建 input_contract）+ 第 12 轮 reviewer 指示
> 依赖：被 SelectedSkillSnapshot v1 嵌入（`authoring_bundle_snapshot.launch_contract`）
>
> ⚠️ **第 16 轮 reviewer 锁定**：本文档**受 `_TermsLock-v1.md` 约束**。
> - **字段名最终版**见 TermsLock §2.1（`needs_kb_docs` / `needs_rule_assets` / `generates_rule_assets` / `uses_legacy_rule_reasoner` / `needs_case_pdf`）；正文残留 `needs_kb_docs` / `needs_rule_assets`/ `needs_rules` 必须按 TermsLock §2.2 砍
> - **mime check 顺序**：TermsLock §4 锁定移到 graph 外（router/service 层），ingest_case **不**读 launch_contract；正文 §5.3 ingest_case 读 launch_contract 描述作废
> - **lazy migration 边界**：仅在派生路径升 v2，不回写 DB，不改已冻结 snapshot（TermsLock §1 + §2）
>
> 上游 plan：`tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md`（已封顶为方向草案）

---

## §1 目的与范围

### 1.1 为什么必须先钉死这份契约

v3 plan 第 11 轮 reviewer 指出："plan 借 authoring_bundle_json 暂存 input_contract——但代码已有 default_launch_contract_json + launch_contract_json + launch_contract_service.py 派生逻辑，重复造概念"。

第 12 轮再指出："launch_contract 迁移没有闭合"——demo JSON 仍写 skill_config.run_contract / publish gate 仍校验 run_contract.supports_case_upload / 前端 UnifiedSkillRunPage:375 直接读 skillConfig.run_contract / launch_contract_service:23 不接受 table_batch_report。

LaunchContract v2 必须把以下问题一次性闭合：
- run_contract → launch_contract 全链迁移（4 处触面）
- 加表格批量必需的 8 个字段（accepts_file_types / runner_scope / needs_kb_docs 等）
- 暴露之前 _resolve_runner_scope 内部派生的字段
- result_surface 加 `table_batch_report` enum

### 1.2 范围

**In scope**：
- LaunchContract v1 → v2 schema 演进（字段定义 + 校验规则）
- `launch_contract_service.py` 派生逻辑修订
- `validate_launch_contract` 修订
- skill_config.run_contract → launch_contract 全链 migration
- publish gate 校验项变更
- 前端 UnifiedSkillRunPage 消费契约

**Out of scope**：
- selected_skills_json 顶层 schema → 见 `SelectedSkillSnapshot-v1.md`（v1 嵌入 v2 整体）
- evidence kind / table_cell merge → 见 `EvidenceItem-v2-table_cell.md`
- KB / rules 内容（needs_kb_docs / uses_legacy_rule_reasoner / needs_rule_assets 仅是 boolean gate，不定义 KB/rules schema）

---

## §2 v1 vs v2 schema 对比

### 2.1 v1 现状（实测 launch_contract_service.py:30-37）

```json
{
  "mode": "job",                       // Literal["job", "chat", "workspace"]
  "entry_label": "开始分析",
  "result_surface": "review_detail",   // Literal: see _VALID_SURFACES
  "supports_inline_edit": false,
  "export_formats": [],
  "history_mode": "runs"               // Literal["runs", "session"]
}
```

`_VALID_SURFACES`（line 23-27）：
```
job   -> {review_detail, artifact_preview}
chat  -> {chat_session}
workspace -> {workspace_editor}
```

**v1 隐含问题**：
- `runner_scope` 在 `_resolve_runner_scope:139` 派生但**不入 contract** → 下游消费方各自重新派生 → 漂移
- 缺 `accepts_file_types` → 前端无法做上传校验
- 缺 `requires_upload` / `max_files_per_run` / `max_file_size_mb` → 前端 UnifiedSkillRunPage 用 hardcoded 校验
- 缺 `needs_kb_docs` / `uses_legacy_rule_reasoner` / `needs_rule_assets` / `needs_case_pdf` → graph runtime gating 各处 derive
- `result_surface` 没有 `table_batch_report` → 表格批量点评不能走 launch_contract（v3 plan 第 11 轮 P1-vi 已识别）

### 2.2 v2 扩展（本契约定义，**第 13 轮 P1-5 修订：needs_rules 拆字段**）

v2 在 v1 上扩展 9 字段 + 修 1 个 enum（第 13 轮 P1-5：原 needs_rules 单字段拆为 uses_legacy_rule_reasoner + needs_rule_assets）：

```json
{
  // === v1 沿用（不动语义）===
  "mode": "job",                       // Literal["job", "chat", "workspace"]
  "entry_label": "开始分析",
  "supports_inline_edit": false,
  "export_formats": [],
  "history_mode": "runs",              // Literal["runs", "session"]

  // === v1 修订 ===
  "result_surface": "table_batch_report",
  // ↑ Literal 加 "table_batch_report"（v2 新增枚举值）：
  //   job   -> {review_detail, artifact_preview, table_batch_report}
  //   chat  -> {chat_session}
  //   workspace -> {workspace_editor}

  // === v2 新增（输入形态轴）===
  "runner_scope": "case",              // Literal["case", "general"]
  "accepts_file_types": ["xlsx", "xls", "csv"],
  "requires_upload": true,
  "max_files_per_run": 1,
  "max_file_size_mb": 50,

  // === v2 新增（runtime gating）===
  "needs_kb_docs": true,
  "uses_legacy_rule_reasoner": false,    // 第 13 轮 P1-5 拆字段：是否走旧 run_skill_reasoning 路径（PPI table batch=false，走 prescription_review_engine）
  "needs_rule_assets": true,          // 第 13 轮 P1-5 拆字段：是否需要 KB rule 资产（PPI table batch=true）
  "needs_case_pdf": false,

  // === v2 新增（schema 演进）===
  "contract_schema_version": "v2"
}
```

### 2.3 v1 → v2 兼容矩阵

| 字段 | v1 | v2 | v1 contract 升 v2 行为 |
|---|---|---|---|
| mode | ✓ | ✓ | 兼容 |
| entry_label | ✓ | ✓ | 兼容 |
| result_surface | ✓（4 enum）| ✓（5 enum，加 table_batch_report）| 兼容（v1 enum 仍合法） |
| supports_inline_edit | ✓ | ✓ | 兼容 |
| export_formats | ✓ | ✓ | 兼容 |
| history_mode | ✓ | ✓ | 兼容 |
| runner_scope | ❌（仅内部派生）| ✓ | infer 时 _resolve_runner_scope 写入；缺时 fallback latest 派生 |
| accepts_file_types | ❌ | ✓ | infer 时按 runtime_adapter 派生；缺时按 mode/scope 默认 |
| requires_upload | ❌ | ✓ | infer 时按 mode + runner_scope 派生；缺默认 false |
| max_files_per_run | ❌ | ✓ | 缺默认 1 |
| max_file_size_mb | ❌ | ✓ | 缺默认 50 |
| needs_kb_docs | ❌ | ✓ | infer 时按 runtime_adapter / domain_engine 派生 |
| ~~needs_rules~~ | - | - | **第 13 轮 P1-5 + 第 14 轮 P1-5 砍**：拆为下两字段，不再有 needs_rules 单字段 |
| uses_legacy_rule_reasoner | ❌ | ✓ | infer 时按 runtime_adapter 派生（runtime_adapter==clinical_table_batch → false）|
| needs_rule_assets | ❌ | ✓ | infer 时按 runtime_adapter / capability_type 派生 |
| needs_case_pdf | ❌ | ✓ | infer 时按 runner_scope + accepts_file_types 派生（case + 仅 pdf → true） |
| contract_schema_version | ❌ | ✓ | 缺当 v1 处理 |

---

## §3 字段语义详解

### 3.1 mode（沿用 v1）

| 取值 | 含义 | UI 表现 |
|---|---|---|
| `job` | 后台 run（异步任务）| review_runs 列表 / 详情 |
| `chat` | 实时对话 | chat sessions |
| `workspace` | 编辑器 | artifact workspace |

**约束**：mode 是 launch 形态轴，与 SelectedSkillSnapshot v1 的 review_type / runtime_adapter / product_id 三轴**正交**：
- mode=job + runner_scope=case + runtime_adapter=clinical_table_batch → PPI 表格批量
- mode=job + runner_scope=case + runtime_adapter=clinical_case → 病历审核
- mode=chat + runner_scope=general → chat skill

### 3.2 result_surface（v1 + v2 新增 1 enum）

| mode | v1 合法 surface | v2 新增 |
|---|---|---|
| job | `review_detail`, `artifact_preview` | **`table_batch_report`** |
| chat | `chat_session` | - |
| workspace | `workspace_editor` | - |

**`table_batch_report`** 的 UI 渲染契约：
- 列表形式（每患者一行）+ 总览 metrics
- 每条 finding 含 cell anchor + KB rule reference
- 不渲染 LLM 文本字段（V0 P0-β）
- 强制顶部 "Pilot - 临床方未签核" banner

### 3.3 runner_scope（v2 显式化）

v1 在 `_resolve_runner_scope:139` 内部派生，但消费方看不到。v2 把派生结果显式写入 contract。

| 取值 | 含义 | graph dispatch |
|---|---|---|
| `case` | 走 LangGraph case path（review_runs）| `clinical_case` / `clinical_table_batch` runtime_adapter |
| `general` | 走 general path（无 LangGraph 主路径）| `prompt` / `workflow` / `deep_agent` / `clinical_event` runtime_adapter |

**派生规则**（沿用 v1 _resolve_runner_scope，写入 contract）：
- runtime_adapter == clinical_event → general
- runtime_adapter == clinical_case 或 domain_engine == clinical → case
- runtime_adapter in {prompt, workflow, deep_agent} 或 domain_engine == general → general
- runtime_adapter == clinical_table_batch → **case**（v2 新增；与 SelectedSkillSnapshot v1 §3.1 表格批量走 case scope 一致）
- 其他 → fallback `infer_skill_scope`

### 3.4 accepts_file_types（v2 新增）

类型：`list[str]`（小写 mime ext，如 `["xlsx", "xls", "csv", "pdf"]`）

**派生规则**：
- runtime_adapter == clinical_table_batch → `["xlsx", "xls", "csv"]`
- runtime_adapter == clinical_case → `["pdf"]`
- runtime_adapter == clinical_event → `[]`（不支持上传）
- 其他 → `[]`

**约束**：
- 前端 UnifiedSkillRunPage 必须按此字段做上传校验
- 后端校验在 **service layer**（`LaunchInputValidator`，TermsLock §13），**不**在 graph/ingest_case 内
- ingest_case 仅做读文件 / parse 调度，不再 mime check（service layer 已 fail-fast 422）

### 3.5 requires_upload（v2 新增）

类型：`bool`

**派生规则**：
- runner_scope == case 且 accepts_file_types 非空 → true
- runner_scope == general → false
- 其他 → false

**约束**：
- requires_upload=true 时，create_run 时 `input_files` 不可为空（**publish 时不校验，runtime 校验**）
- requires_upload=false 时，输入走 `general_input` / `input_text` 路径

### 3.6 max_files_per_run / max_file_size_mb（v2 新增）

类型：`int / int`

**默认值**：
- max_files_per_run: 1（PPI table batch V0 仅支持单文件）
- max_file_size_mb: 50

**约束**：
- 前端 + 后端**双重校验**（前端 UX，后端安全）
- max_files_per_run > 1 在 V0 不支持，留待 Phase H

### 3.7 needs_kb_docs / uses_legacy_rule_reasoner / needs_rule_assets / needs_case_pdf（v2 新增 + **第 13 轮 P1-5 拆字段**）

| 字段 | 含义 | PPI table batch 值 | clinical_case (chart_qc) 值 |
|---|---|---|---|
| `needs_kb_docs` | runtime 是否需要 retrieve KB chunk | true | true |
| `uses_legacy_rule_reasoner` | 是否走旧 `run_skill_reasoning` / `run_reasoning_units` graph 节点（v1 行为）| **false**（PPI 走 run_prescription_review_engine） | true |
| `needs_rule_assets` | publish 时是否要求 skill 绑定 KB rule（rule_id 引用必填）| **true**（PPI 五维 deterministic 规则需 rule_id 引用 KB）| true |
| `needs_case_pdf` | ingest 时是否必须 PDF case | false | true |

**第 13 轮 P1-5 拆字段动机**（reviewer 指出原单字段 needs_rules 语义混乱）：
- 原文档 LaunchContract:219 PPI 默认 needs_rules=true
- 原文档 SelectedSkillSnapshot:99 示例 PPI 写 needs_rules=false
- 同一字段在两份契约写不同值——根因是"是否跑 legacy reasoner"和"是否需要 rule 资产"是两件事
- v2 拆 2 字段后语义清晰：PPI 是 `uses_legacy_rule_reasoner=false + needs_rule_assets=true`

**派生规则**：
- needs_kb_docs：runtime_adapter ∈ {clinical_case, clinical_table_batch} 或 facts_contract_preset.requires_kb → true
- uses_legacy_rule_reasoner：runtime_adapter == clinical_case 且 reasoning_schema 含规则单元 → true；runtime_adapter == clinical_table_batch → **false**（走 prescription_review_engine 不走 legacy）
- needs_rule_assets：runtime_adapter ∈ {clinical_case, clinical_table_batch} 或 capability_type == "clinical_rule_reasoner" → true
- needs_case_pdf：runner_scope == case 且 accepts_file_types ⊇ {"pdf"} 且 ⊉ {"xlsx", "csv"} → true

**用途**：
- needs_kb_docs=false 时跳过 retrieve_evidence KB chunk 路径
- uses_legacy_rule_reasoner=false 时 graph dispatch 跳过 run_skill_reasoning / run_reasoning_units（PPI table batch 走 run_prescription_review_engine）
- needs_rule_assets=true 时 publish gate 校验 skill 必须绑定至少 1 条 rule
- needs_case_pdf=false 时 ingest_case 不要求 PDF（接受 xlsx）

### 3.8 contract_schema_version（v2 新增）

类型：`Literal["v1", "v2"]`

**用途**：未来演进时区分；v2 阶段固定 "v2"。

---

## §4 派生与冻结时机

### 4.1 infer_launch_contract 修订（launch_contract_service.py:50-124）

v2 修订要点：

```python
def infer_launch_contract(*, skill, version, reasoning_schema=None) -> dict:
    runner_scope = _resolve_runner_scope(skill, version)

    # 1-2. Explicit contract（v1 沿用，但 validate 升级到 v2）
    if version:
        explicit = loads_json(version.get("launch_contract_json"), None)
        if isinstance(explicit, dict):
            validated = validate_launch_contract_v2(explicit, runner_scope=runner_scope)
            if validated:
                return validated

    explicit_default = loads_json(skill.get("default_launch_contract_json"), None)
    if isinstance(explicit_default, dict):
        validated = validate_launch_contract_v2(explicit_default, runner_scope=runner_scope)
        if validated:
            return validated

    # 3. Infer（v2 增加新字段派生）
    runtime_adapter = (version or {}).get("runtime_adapter") or ""
    runtime_mode = (version or {}).get("runtime_mode") or ""

    base = _infer_v1_base(runtime_mode, runtime_adapter, reasoning_schema)
    base = _enrich_v2_fields(base, runtime_adapter=runtime_adapter, runner_scope=runner_scope)
    return base


def _enrich_v2_fields(base: dict, *, runtime_adapter: str, runner_scope: str) -> dict:
    """v2 新增字段派生"""
    accepts = []
    if runtime_adapter == "clinical_table_batch":
        accepts = ["xlsx", "xls", "csv"]
    elif runtime_adapter == "clinical_case":
        accepts = ["pdf"]

    base.update({
        "contract_schema_version": "v2",
        "runner_scope": runner_scope,
        "accepts_file_types": accepts,
        "requires_upload": runner_scope == "case" and bool(accepts),
        "max_files_per_run": 1,
        "max_file_size_mb": 50,
        "needs_kb_docs": runtime_adapter in {"clinical_case", "clinical_table_batch"},
        "uses_legacy_rule_reasoner": runtime_adapter == "clinical_case",  # PPI table batch 走 prescription_review_engine 不走 legacy
        "needs_rule_assets": runtime_adapter in {"clinical_case", "clinical_table_batch"},
        "needs_case_pdf": (runner_scope == "case" and "pdf" in accepts and "xlsx" not in accepts),
    })

    # table_batch 的 result_surface 升 table_batch_report
    if runtime_adapter == "clinical_table_batch":
        base["result_surface"] = "table_batch_report"

    return base
```

### 4.2 validate_launch_contract_v2 修订（launch_contract_service.py:39-46）

v2 校验：

```python
_VALID_SURFACES_V2 = {
    "job": {"review_detail", "artifact_preview", "table_batch_report"},  # v2 加 table_batch_report
    "chat": {"chat_session"},
    "workspace": {"workspace_editor"},
}

_VALID_RUNNER_SCOPES = {"case", "general"}

def validate_launch_contract_v2(contract: dict, *, runner_scope: str | None = None) -> dict | None:
    """v2 校验：mode + result_surface + runner_scope + 字段类型"""
    mode = str(contract.get("mode", "")).strip()
    if mode not in _VALID_SURFACES_V2:
        return None

    surface = str(contract.get("result_surface", "")).strip()
    if surface not in _VALID_SURFACES_V2[mode]:
        return None

    # v2 新增校验
    if "runner_scope" in contract:
        if contract["runner_scope"] not in _VALID_RUNNER_SCOPES:
            return None

    if "accepts_file_types" in contract:
        if not isinstance(contract["accepts_file_types"], list):
            return None

    if "max_files_per_run" in contract:
        if not isinstance(contract["max_files_per_run"], int) or contract["max_files_per_run"] < 1:
            return None

    if "max_file_size_mb" in contract:
        if not isinstance(contract["max_file_size_mb"], int) or contract["max_file_size_mb"] < 1:
            return None

    return _normalise_v2(contract, mode, surface, runner_scope=runner_scope)
```

### 4.3 publish gate 校验项

`validate_clinical_table_batch_publish(skill, version)`（v3 plan §7.4 新增）：

```python
def validate_clinical_table_batch_publish(skill, version) -> ValidationResult:
    runtime_adapter = str(version.get("runtime_adapter") or "").strip()
    if runtime_adapter != "clinical_table_batch":
        raise canonical_contract_violation("expected clinical_table_batch runtime_adapter")

    # 派生 v2 contract（同 _resolve_selected_skill_snapshots 路径）
    contract = infer_launch_contract(skill=skill, version=version)

    # v2 publish 必校验项
    if contract.get("runner_scope") != "case":
        raise canonical_contract_violation("clinical_table_batch must have runner_scope=case")

    if contract.get("result_surface") != "table_batch_report":
        raise canonical_contract_violation("clinical_table_batch must use result_surface=table_batch_report")

    accepts = set(contract.get("accepts_file_types") or [])
    if not accepts.issuperset({"xlsx", "xls", "csv"}):
        raise canonical_contract_violation("must accept xlsx/xls/csv")

    if not contract.get("requires_upload"):
        raise canonical_contract_violation("clinical_table_batch must require_upload=True")

    # facts_contract_preset / report_template_preset 来自 authoring_bundle_json，不是 launch_contract
    bundle = loads_json(version.get("authoring_bundle_json"), {})
    if not bundle.get("facts_contract_preset"):
        raise canonical_contract_violation("facts_contract_preset required")
    if not bundle.get("report_template_preset"):
        raise canonical_contract_violation("report_template_preset required")

    parser_preset = bundle.get("parser_preset") or {}
    if not parser_preset.get("column_mapping"):
        raise canonical_contract_violation("parser_preset.column_mapping required and non-empty")
    if not parser_preset.get("patient_grouping_strategy"):
        raise canonical_contract_violation("parser_preset.patient_grouping_strategy required")

    # ❌ 不校验 input_files（runtime 字段，publish 时不可知）— 第 12 轮 P0-ii 强制
    return ValidationResult(ok=True)
```

### 4.5 skill_run_router 改读 launch_contract（**第 13 轮 P0-2 强制修补**）

**事实约束**（reviewer 第 13 轮实测）：
- `skill_run_router_service.py:91 _load_skill_route_meta` 用 LATERAL JOIN 拿 latest published version + 自己 normalize runtime_adapter
- `skill_run_router_service.py:134 _resolve_runner_scope` 独立派生 runner_scope（不读 launch_contract）
- 这意味着即使 launch_contract 已存 default_launch_contract_json，router 仍走自己派生路径 → case/general dispatch 漂移

**v2 决策（router 也走 launch_contract）**：

router 是 launch_contract 的 **消费者**，不应独立派生。修订 `skill_run_router_service`：

```python
def _load_skill_route_meta(conn, skill_id):
    # v1 SQL 沿用（LATERAL JOIN latest published）
    row = fetch_one(conn, """
        SELECT s.skill_id, s.skill_scope, s.capability_type, s.execution_profile,
               s.domain_engine, s.default_launch_contract_json,        -- v2 新增
               latest.skill_version_id, latest.runtime_adapter,
               latest.runtime_mode, latest.launch_contract_json,        -- v2 新增
               latest.authoring_bundle_json                             -- v2 新增（含 product_id）
        FROM skills s
        LEFT JOIN LATERAL (...) AS latest ON TRUE
        WHERE s.skill_id = %s
    """, (skill_id,))

    # v2 修订：通过 infer_launch_contract 派生（与 _resolve_selected_skill_snapshots 同源）
    skill_dict = {**row, "default_launch_contract_json": row.get("default_launch_contract_json")}
    version_dict = {
        "skill_version_id": row.get("skill_version_id"),
        "runtime_adapter": row.get("runtime_adapter"),
        "runtime_mode": row.get("runtime_mode"),
        "launch_contract_json": row.get("launch_contract_json"),
    }
    contract = infer_launch_contract(skill=skill_dict, version=version_dict)

    return {
        **row,
        "_launch_contract": contract,
        "runner_scope": contract.get("runner_scope"),  # 显式从 contract 读
        "runtime_adapter": row.get("runtime_adapter"),
    }


def _resolve_runner_scope(skill_or_meta):
    """v2 修订：只读 _launch_contract.runner_scope，不重派生"""
    contract = skill_or_meta.get("_launch_contract") or {}
    if "runner_scope" in contract:
        return contract["runner_scope"]
    # fallback：仅 v0/v1 数据无 _launch_contract 时走旧逻辑
    raise RuntimeError(
        f"_resolve_runner_scope called without _launch_contract; "
        f"caller must inject contract via _load_skill_route_meta"
    )
```

**契约**：
- `_resolve_runner_scope` v2 之后**只在** launch_contract_service 内部使用（派生 contract.runner_scope 时）
- skill_run_router_service 调用方必须先调 `_load_skill_route_meta`（已注入 _launch_contract）再调 `_resolve_runner_scope`
- 任何其他模块如要派生 runner_scope，必须先派生 launch_contract 整体（不允许仅取 runner_scope 子字段独立派生）

### 4.4 SelectedSkillSnapshot v1 嵌入

LaunchContract v2 整体 dict 嵌入 `authoring_bundle_snapshot.launch_contract`：

```json
{
  // SelectedSkillSnapshot v1
  "snapshot_schema_version": "v1",
  "product_id": "...",
  "runtime_adapter": "clinical_table_batch",
  "authoring_bundle_snapshot": {
    "launch_contract": {
      // 完整 LaunchContract v2 字段（§2.2 全部）
      "contract_schema_version": "v2",
      "mode": "job",
      "result_surface": "table_batch_report",
      "runner_scope": "case",
      "accepts_file_types": ["xlsx", "xls", "csv"],
      "requires_upload": true,
      ...
    }
  }
}
```

冻结点：`_resolve_selected_skill_snapshots` 调用 `infer_launch_contract(skill, version)` 派生后写入 snapshot（与 SelectedSkillSnapshot v1 §4.1 同源）。

---

## §5 消费方（读取契约）

### 5.1 前端 UnifiedSkillRunPage 消费契约

**位置**：`frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:375 + :789`（v3 plan 第 12 轮 P2 路径修正）

**v1 现状**：直接读 `skillConfig.run_contract.supports_case_upload` / `needs_case` 等。

**v2 修订**（**第 13 轮 P1-6 修正**）：

前端**不**读 raw DB 字段（default_launch_contract_json / launch_contract_json），改读已 normalized 的 launch_contract。后端配置接口已返回 normalized（`backend/app/services/skill_run_service.py:370` + `frontend/src/lib/api.ts:859`）：

```tsx
// v1 错误做法（第 13 轮 P1-6 砍）：
// const launchContract = skill.default_launch_contract_json
//   ?? skill_version.launch_contract_json
//   ?? infer_launch_contract_client(skill, version);

// v2 正确做法：直接读后端返回的 normalized launch_contract
const launchContract = skillRunConfig.launch_contract;  // 来自 GET /api/v1/skills/{skill_id}/run-config 返回

// 上传校验
if (launchContract.requires_upload) {
  if (uploadedFiles.length === 0) {
    return { error: "must_upload_file" };
  }
  if (uploadedFiles.length > launchContract.max_files_per_run) {
    return { error: "too_many_files" };
  }
  for (const f of uploadedFiles) {
    if (!launchContract.accepts_file_types.includes(getExt(f.name))) {
      return { error: "invalid_file_type", expected: launchContract.accepts_file_types };
    }
    if (f.size > launchContract.max_file_size_mb * 1024 * 1024) {
      return { error: "file_too_large", max_mb: launchContract.max_file_size_mb };
    }
  }
}

// case_id required check（v1 误判）
const needsCaseId = launchContract.runner_scope === "case"
                 && launchContract.requires_upload === false
                 && launchContract.needs_case_pdf === true;
// PPI table batch: runner_scope=case + requires_upload=true → needs_case_id=false ✓
```

### 5.2 publish gate

见 §4.3。publish gate 校验时**派生 v2 contract**，不直接 SELECT skills.default_launch_contract_json（防止 SELECT JSON 字段后忘了走 validate）。

### 5.3 graph runtime gating

**preload_skill_config**（v3 plan §5.1 新建）：
- 从 SelectedSkillSnapshot v1 读 `launch_contract`
- 写入 `state["launch_contract"]`（GraphState 新增字段）

**ingest_case**（DEPRECATED 入图前 mime check；TermsLock §13 改为 service-layer LaunchInputValidator）：
- ingest_case 内**不**再做 mime / 大小 / 数量校验
- 入口校验集中在 `backend/app/services/launch_input_validator.py`，由 `/skill-runs` / `/reviews` / retry 在进入 graph **之前**调用 `validate_launch_input_files()` —— 任何不合规的 file_id 在 422 阶段就被拒，graph 永远不会启动
- 进入 graph 后 ingest_case 仅负责读 file 内容、调度 parse；accepts_file_types 在 graph 内仅作 audit 字段（不再 raise）

**route_input_kind**（v3 plan §5.1 新建）：
- 按 `state["runtime_adapter"]` 分流（与 launch_contract 无关，runtime_adapter 是 SSOT）

**parse_table / parse_pdf**：
- parse_pdf：当 mime 是 xlsx 时 return state（依赖 launch_contract.accepts_file_types 已 pass）
- parse_table：从 `state["files"][0]` 读（不读 skill_data_tables）

**run_skill_reasoning** / **run_reasoning_units**：
- 当 `state["launch_contract"]["uses_legacy_rule_reasoner"] == false` 时跳过 run_skill_reasoning / run_reasoning_units（第 14 轮 P1-5 修正）

**retrieve_evidence**：
- 当 `state["launch_contract"]["needs_kb_docs"] == false` 时跳过 KB chunk retrieve（仅保 table_cell candidates）

### 5.4 SkillCreationPlan / Creator 消费

Phase E Creator 输出 SkillCreationPlan 时必须填全 LaunchContract v2 字段（不省略 runner_scope / accepts_file_types 等）；create_skill_from_plan 写入 default_launch_contract_json + launch_contract_json。

---

## §6 v1 → v2 migration（**完整闭合，第 12 轮 P0-ii 强制**）

### 6.1 全链 6 处迁移触面（**第 13 轮 P1-8 扩展**）

第 12 轮 P0-ii + 第 13 轮 P1-8 实测后，run_contract → launch_contract 迁移**6 处同时改**才算闭合：

| 触面 | 文件 | v1 现状 | v2 修订 |
|---|---|---|---|
| M1 demo skill JSON | `backend/app/chart_platform/demo_skills/*.json`（**第 13 轮 P2-11 修正**：实测仅 3 个 JSON，不是 plan 写的 6 个） | 写 `skill_config.run_contract.{needs_case, supports_case_upload, accepts_file_types, ...}` | 删 `skill_config.run_contract`；改写 `default_launch_contract_json` 顶层（v2 完整字段） |
| M2 publish gate | `backend/app/services/skill_normalizer/publish_gate.py` | 校验 `run_contract.supports_case_upload` 等自造字段 | 改读 launch_contract，校验 `requires_upload` / `accepts_file_types` / `runner_scope`（见 §4.3） |
| M3 前端 launch UI | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx:375` | 读 `skillConfig.run_contract` | 改读 normalized `launch_contract`（来自 skill_run_service.py:370 返回，见 §5.1） |
| M4 launch_contract_service | `backend/app/services/launch_contract_service.py:23` | `_VALID_SURFACES["job"] = {"review_detail", "artifact_preview"}` | 加 `"table_batch_report"`；validate 升 v2（见 §4.2）|
| **M5 skill_config_service**（**第 13 轮 P1-8 新增**）| `backend/app/services/skill_config_service.py:82` `normalize_skill_config()` 仍构造 `run_contract` 字段返回给前端 | 删除 run_contract 构造代码；改返回 launch_contract（或确保 run_contract 派生自 launch_contract，**仅作为 deprecation shim 一个 release 周期**）|
| **M6 case_runner_resource_service**（**第 13 轮 P1-8 新增**）| `backend/app/services/case_runner_resource_service.py:413` 读 `run_contract.needs_data_source` | 改读 `launch_contract.requires_upload` 或新增字段 `needs_data_source`（取决于业务语义；reviewer 决定）|
| **M7 bootstrap 硬编码 run_contract**（**第 13 轮 P2-11**）| `backend/app/services/bootstrap.py` 部分 demo skill 硬编码 run_contract | 改写 default_launch_contract_json 嵌入；硬编码统一迁移 |

**任一处不改 = 迁移未闭合 = launch_contract 与 run_contract 双 schema 共存 → 漂移**。

**部署顺序建议**（避免半路 break）：
1. M4（launch_contract_service v2 派生 + validate）
2. M5（skill_config_service 改派生而非构造，加 deprecation shim 同时返回 run_contract 和 launch_contract）
3. M3（前端切换读 launch_contract）+ M6（case_runner_resource_service 切换）
4. M1 + M7（demo / bootstrap 改写）
5. M2（publish gate 改）
6. 一个 release 周期后删 M5 deprecation shim（彻底移除 run_contract 构造）

### 6.2 兼容矩阵

| 输入 | v1 sniff | v2 sniff | 处置 |
|---|---|---|---|
| 无 `launch_contract_json` 也无 `default_launch_contract_json` | infer fallback v1 default | infer + enrich v2 fields | ✓ 兼容 |
| 仅 v1 字段（缺 v2 新字段）| validate pass | validate pass + enrich v2 | ✓ 兼容（v2 新字段派生） |
| v1 字段 + 部分 v2 字段 | validate pass（v2 字段忽略）| validate v2 字段，缺值派生 | ✓ 兼容 |
| v2 完整字段 + result_surface=table_batch_report | validate FAIL（v1 不识别 table_batch_report）| validate pass | v1 → v2 升级关键差异 |
| 缺 `mode` | validate FAIL | validate FAIL | 一致 |
| `mode=job` + `result_surface=chat_session` | validate FAIL | validate FAIL | 一致 |

### 6.3 backfill 策略

**M1 demo skill JSON**：
- 现有 demo skill 文件全部更新 default_launch_contract_json（含 v2 字段）—— **第 14 轮 P2 修正**：实测 backend/app/chart_platform/demo_skills/ 仅 3 个 JSON，bootstrap 还有部分硬编码 run_contract，所有出现处统一改
- 删除 skill_config.run_contract（第 11 轮已决策）
- 上线前写测试：bootstrap 后 SELECT skills.default_launch_contract_json 验证 v2 字段全在

**M2 publish gate**：
- 改逻辑后跑测试：现有所有 published skill 必须仍能 retry pass publish gate（即 v1 launch_contract 自动升 v2 时不破坏现有 skill）
- 新建 PPI table batch skill 必须能 pass v2 publish gate

**M3 前端**：
- M3 改前先确保 review_runs API 返回 selected_skills_json[].authoring_bundle_snapshot.launch_contract（含 v2 字段）
- 改后跑 e2e：上传 xlsx → mime check pass / pdf → mime check fail / 多文件 → 拒绝

**M4 launch_contract_service**：
- enum 加值是向后兼容的（v1 contract 不会用 table_batch_report，所以 v1 contract validate 不受影响）
- validate 升级是向后兼容的（v1 字段全在 v2 字段集中）

**已存在 review_runs**（v0 / v1 selected_skills_json 没有 launch_contract）：
- 与 SelectedSkillSnapshot v1 §6.3 同步处理
- backfill 脚本同时填 selected_skills_json.authoring_bundle_snapshot.launch_contract

---

## §7 触面清单

### 7.1 写入触面

| # | 文件 | 行号 | 改动 |
|---|---|---|---|
| W1 | `backend/app/services/launch_contract_service.py` | 23-37 | `_VALID_SURFACES["job"]` 加 `"table_batch_report"`；`_DEFAULT_CONTRACT` 加 v2 字段默认值 |
| W2 | `backend/app/services/launch_contract_service.py` | 39-46 | `validate_launch_contract` → `validate_launch_contract_v2`，加 v2 字段校验 |
| W3 | `backend/app/services/launch_contract_service.py` | 50-124 | `infer_launch_contract` 加 `_enrich_v2_fields` 派生 v2 字段 |
| W4 | `backend/app/services/launch_contract_service.py` | 157-185 | `_job_contract` / `_chat_contract` / `_workspace_contract` 加 v2 字段默认值 |
| W5 | `backend/app/services/launch_contract_service.py` | 187-200 | `_normalise` → `_normalise_v2`，输出 v2 字段 |
| W6 | `backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json` | 新建 | 写 default_launch_contract_json v2 字段（含 result_surface=table_batch_report）|
| W7 | `backend/app/chart_platform/demo_skills/*.json`（**第 13 轮 P2-11 实测仅 3 个 JSON**） | 各文件 | 删 skill_config.run_contract，加 default_launch_contract_json v2 字段 |
| W8 | `backend/app/services/skill_normalizer/publish_gate.py` | 新增函数 | `validate_clinical_table_batch_publish` 实现见 §4.3 |
| W9 | `backend/app/services/bootstrap.py` | 696 + **硬编码区** | `_ensure_platform_demo_skill` 写 skills.default_launch_contract_json + skill_versions.launch_contract_json；**第 13 轮 P2-11 + P1-8 M7**：清理 bootstrap 中其他硬编码 run_contract 位置 |
| **W10** | **`backend/app/services/skill_run_router_service.py`** | **91-140** | **第 13 轮 P0-2 必加**：`_load_skill_route_meta` SELECT 加 default_launch_contract_json + launch_contract_json + authoring_bundle_json；调 `infer_launch_contract` 派生并存 `_launch_contract`；`_resolve_runner_scope` 改读 `_launch_contract.runner_scope`（见 §4.5） |
| **W11** | **`backend/app/services/skill_config_service.py`** | **82** | **第 13 轮 P1-8 M5**：`normalize_skill_config` 不再构造 run_contract（改派生自 launch_contract，或仅作为 deprecation shim）|
| **W12** | **`backend/app/services/case_runner_resource_service.py`** | **413** | **第 13 轮 P1-8 M6**：改读 launch_contract.requires_upload（或派生字段），不读 run_contract.needs_data_source |

### 7.2 读取触面

| # | 文件 | 行号 | 改动 |
|---|---|---|---|
| R1 | `backend/app/services/review_service.py` | 1567-1614 | `_resolve_selected_skill_snapshots` 调 `infer_launch_contract` 派生后写 snapshot（与 SelectedSkillSnapshot v1 §4.1 同源） |
| R2 | `backend/app/graph/nodes/preload_skill_config.py` | 新建 | 读 `state["selected_skills"][0].authoring_bundle_snapshot.launch_contract` 写 `state["launch_contract"]` |
| R3 | `backend/app/graph/nodes/ingest_case.py` | 现有 | **不**做 mime check（已移到 service-layer LaunchInputValidator，TermsLock §13）；仅读 file 内容、调度 parse |
| R3' | `backend/app/services/launch_input_validator.py` | 新建（TermsLock §13）| 3 个 launch 入口（/skill-runs / /reviews / retry）调 `validate_launch_input_files`，不通过则 422；case-file-upload 不接入（无 skill 上下文） |
| R4 | `backend/app/graph/nodes/parse_pdf.py` | 21-41 | 当 mime 不在 accepts_file_types 时跳过；当 ≠ pdf 时直接 return state |
| R5 | `backend/app/graph/nodes/run_skill_reasoning.py` / `run_reasoning_units.py` | 入口 | 读 `state["launch_contract"]["uses_legacy_rule_reasoner"]`（**第 14 轮 P1-5 修正**），false 时 skip |
| R6 | `backend/app/graph/nodes/retrieve_evidence.py` | 入口 | 读 `state["launch_contract"]["needs_kb_docs"]`，false 时 skip KB retrieve |
| R7 | `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx` | 375, 789 | 读 launch_contract（不再读 skillConfig.run_contract）|
| R8 | `frontend/src/lib/api.ts` | (新增类型) | 加 LaunchContractV2 type；read_review_run 返回的 selected_skills 含 v2 launch_contract |
| R9 | `backend/app/graph/state.py` | 现有 | 加字段 `launch_contract: dict` |

### 7.3 测试触面

| # | 文件 | 改动 |
|---|---|---|
| T1 | `backend/tests/contracts/test_launch_contract_v2_validate.py` | 新建：覆盖 §4.2 全部 validate 路径（含 v1 fallback） |
| T2 | `backend/tests/contracts/test_launch_contract_v2_infer.py` | 新建：覆盖 §4.1 派生路径全 enum 组合（4 runtime_adapter × 3 mode × 2 has_explicit）|
| T3 | `backend/tests/integration/test_publish_gate_clinical_table_batch.py` | 新建：覆盖 §4.3 publish gate 全失败路径 |
| T4 | `backend/tests/integration/test_run_routing_with_launch_contract.py` | 新建：LaunchInputValidator → graph preload → route → parse 全链按 launch_contract 派生 |
| T5 | `backend/tests/migration/test_demo_skills_v2_backfill.py` | 新建：现有 3 个 demo skill JSON + bootstrap 硬编码处全部升 v2 后 default_launch_contract_json schema 正确（**第 14 轮 P2 修正**：3 个不是 6 个）|
| T6 | `frontend/src/__tests__/UnifiedSkillRunPage.launch_contract_v2.test.tsx` | 新建：上传校验路径 |

---

## §8 验收 checklist（land 前必过）

- [ ] **W1-W5 launch_contract_service v2**：跑 T1+T2 全过；现有 v1 contract 自动升 v2（兼容性 OK）
- [ ] **W6+W7 demo skill JSON 全部升 v2**：现有 3 个 demo skill JSON + bootstrap.py 硬编码全部 grep `skill_config.run_contract` 应为空；default_launch_contract_json 含 v2 字段全集
- [ ] **W8 publish gate**：T3 全过；现有非 PPI skill retry publish 不破坏（即 v1 launch_contract 在 v2 publish gate 下仍 pass for clinical_case）
- [ ] **W9 bootstrap**：删 review_runs + skills 后重启服务，bootstrap 写入 skills.default_launch_contract_json 实测含 v2 字段
- [ ] **R1 _resolve 派生 launch_contract**：手控创建 1 个 PPI run，selected_skills_json.authoring_bundle_snapshot.launch_contract 含 v2 字段全集（contract_schema_version=v2）
- [ ] **R2 preload 写入 state**：preload_skill_config 后 `state["launch_contract"]` 非空
- [ ] **R3-R6 graph runtime gating**：T4 全过——needs_kb_docs=false 时 retrieve_evidence skip；accepts_file_types 非声明类型在 LaunchInputValidator 阶段 422 拒绝
- [ ] **R7 前端 v2 接入**：T6 全过；上传 xlsx + table batch skill → pass；上传 pdf + table batch skill → reject
- [ ] **M1-M4 全链 4 处都改**：grep `run_contract\.` 在 backend / frontend 全 0 命中（除 v0 backfill 脚本）
- [ ] **runner_scope 显式不再派生**：grep `_resolve_runner_scope` 仅在 launch_contract_service 内部使用（消费方读 contract，不再 derive）
- [ ] **三轴独立 + LaunchContract**：手控创建 (clinical_case + PDF) / (clinical_table_batch + xlsx) / (chat skill) 三种 skill，launch_contract 派生正确

---

## §9 与其他契约的边界

### 9.1 与 SelectedSkillSnapshot v1 的关系

```
SelectedSkillSnapshot v1
└── authoring_bundle_snapshot
    └── launch_contract  ← LaunchContract v2 完整内容
```

- v1 snapshot **嵌入** v2 整体（不引用，不解构）
- v2 修订时（如 v2 → v3 加新字段）：**新建** v1 snapshot 可嵌入 launch_contract v3；已冻结 snapshot 不动 schema_version，也不改内嵌 launch_contract
- v1 snapshot 创建时一次性派生 v2 contract，**冻结后不变**（即使后续 publish 改 default_launch_contract_json，已存 snapshot 不漂）

### 9.2 与 EvidenceItem v2 / table_cell 的关系

LaunchContract v2 的 `needs_kb_docs` 字段决定 EvidenceItem v2 的 retrieve_evidence 是否启用 KB chunk 路径：
- needs_kb_docs=true + runtime_adapter=clinical_table_batch → 同时拿 KB + table_cell
- needs_kb_docs=false → 仅 table_cell（罕见，PPI V0 强制 needs_kb_docs=true）

EvidenceItem v2 不直接读 launch_contract，通过 GraphState `state["launch_contract"]` 间接消费。

### 9.3 与 v3 plan §5.16 / §7.4 的关系

v3 plan §5.16 (launch_contract 复用) + §7.4 (publish gate) 已写决策方向。本契约是**该决策的可执行规范**——publish gate 的具体校验项 / launch_contract_service 的具体派生逻辑 / 前端消费契约都在本文档钉死。

---

## §10 演进策略

### 10.1 v2 → v3

**触发条件**：
- 加新 mode（如 `batch_job` 区分 PPI 表格批量 vs 单 case run）
- result_surface 大改
- 新加输入形态（如 `clinical_video` 对应视频上传）

**升级原则**：
- 加字段：升 contract_schema_version 到 v3；validate_v2 不识别 v3 新字段则 fallback 派生
- 删字段：禁
- 改 enum 语义：禁；改语义升新字段名

### 10.2 backwards compat

v1 → v2：live DB/default contract 在 `infer_launch_contract()` / publish gate / new-run 派生路径自动升 v2（缺 v2 字段时派生）。

**禁止**把这个 lazy migration 套到已冻结的 `selected_skills_json` snapshot：retry / replay 必须继承原 snapshot，不重派生、不补字段。若历史 snapshot 缺 launch_contract 或缺 v2 必需字段，执行显式 backfill 后再 retry；无法 backfill 时 fail-closed blocked。

### 10.3 dual-mode 期管理

LaunchContract v2 不像 SelectedSkillSnapshot v1 那样有"v0 strict block"——因为 v1 contract 是 v2 的子集，可以无损升级。但 dual-mode 期建议：
- v2 部署后所有新 publish 走 v2
- 已存 v1 contract（DB/default JSON 中）下次 SELECT 时**仅在派生 / publish gate / new-run 路径**升 v2（lazy migration）；**不**回写 DB；**不**改 SelectedSkillSnapshot 已冻结的 launch_contract（snapshot 内嵌 launch_contract 永久冻结，不与 lazy migration 冲突）
- retry/replay 对 frozen snapshot 发现缺字段时，不做运行中补字段；必须走显式 backfill 任务或返回 controlled blocked error
- 6 个月后清理 DB 中残留 v1 字段（如果有）

---

## §11 不在范围

- KB schema / rules schema（needs_kb_docs / uses_legacy_rule_reasoner / needs_rule_assets 仅是 boolean gate）
- 多文件并发处理（max_files_per_run > 1 留待 Phase H）
- 异步 launch（mode 仅含 job 同步类型）
- 用户自定义 result_surface（V0 由 enum 限定）
- launch_contract 加密 / 防篡改（依赖 DB 行级权限）

---

## §12 land 前 reviewer 审查重点

请 reviewer 重点审查：

1. **W1 _VALID_SURFACES 加 enum 的兼容性**：现有所有 skill 中是否有 result_surface 写错的（v1 时已定义 review_detail / artifact_preview / chat_session / workspace_editor，加 table_batch_report 不影响现有 ）
2. **§3.3 runner_scope 显式化的影响范围**：v1 时 _resolve_runner_scope 是内部函数；v2 暴露后是否有调用方依赖内部派生的 implicit runner_scope（grep 调用）
3. **§3.4 accepts_file_types 派生规则**：clinical_case → ["pdf"] 是否够（实际有些 clinical_case skill 也接受 image / docx）；需要审查现有非 PPI skill 的 accepts_file_types 真实需求
4. **§4.3 publish gate 校验严格程度**：parser_preset.column_mapping required 是否会卡住没配置的早期 PPI skill（应允许 demo skill 默认 column_mapping）
5. **§5.3 graph runtime gating**：needs_kb_docs=false 跳过 retrieve_evidence 是否影响现有 chart_qc / NL skill 的 retry（这些 skill 当前不用 launch_contract，是否要 backfill 升 v2 才能跑）
6. **§6.1 M1-M7 全链迁移**：3 个 demo skill JSON + bootstrap 硬编码 + skill_config_service deprecation shim 是否影响其他 reviewer / Creator 流程（旧 skill_config.run_contract 是否有其他消费方未识别）
7. **§7.1 W7 现有 demo skill 升级**：要不要写一个 migration 校验脚本，bootstrap 时一次性补全字段（vs lazy migration）
8. **三轴 + LaunchContract 正交性测试**：PPI table batch skill 同时是 mode=job + runner_scope=case + result_surface=table_batch_report + runtime_adapter=clinical_table_batch + review_type=ppi_medication_review + product_id=clinical_table_batch_review，五个轴是否真独立（验收 §8 第 11 项）
