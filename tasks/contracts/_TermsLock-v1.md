# TermsLock v1 — 8 份契约的唯一真相源

> 状态：**aligned-v1（第 20 轮 lint pass，2026-05-09；含 round 17-20 全部 P0/P1 修订）**
> 日期：2026-05-09
> 来源：第 16 轮 reviewer 指出"几条核心契约互相打架，落到代码会分叉实现"——必须先锁术语 + 字段名 + 物理模型，再回头同步 8 份契约
> 修订：round 17（§3.5 compiled_dsl_json/§6.2 final_outcome/§7 7→8 flag/§8 resolver dispatch/§13 LaunchInputValidator/§14 RegistryReadOnlyView/§15 lint），round 18（§3.6 rule_asset_sources.kb_doc_id），round 19（§3.6 `_rule_refs[]` 禁止 source_kind=rule_ref 污染、Check 14-19 加 6 项新检查、Check 18 第 2 子 `\|` 真 bug 修复），round 20（snapshot immutable / capacity fail-closed / case_id effective files / rule_assets.scope=case|general / table_cell preview-only）
>
> **使用规则**：所有 8 份契约（SelectedSkillSnapshot v1 / LaunchContract v2 / EvidenceItem v2 / ClinicalTableBatchWorkflow / TableBatchReportSchema / ProductRegistryAndCreator / ClinicalRuleAsset / Implementation-Order）与本文档冲突时，**以本文档为准**。8 份契约的细节修订必须先在本文档反映。

---

## §1 三轴术语锁定（实测 registry.py 真实语义，**第 16 轮 P0-3 收口**）

### 1.1 实测三轴（registry.py:155+ + canonical_method_types() at line 436）

```python
@dataclass(frozen=True)
class MethodTypeRegistryEntry:
    review_type: str       # 业务点评类型（如 ppi_medication_review）
    method_type: str       # 方法层（与 review_type 对应；canonical 时 review_type==method_type）
    domain_variant: Optional[str]  # 领域变体；canonical method 可为空，PPI 的 domain_variant 为 ppi_medication_review
    ...
```

实测 PPI registry 行：
```
review_type     = "ppi_medication_review"
method_type     = "medication_analysis_case_review"   ← 不是 ppi_medication_review！
domain_variant  = "ppi_medication_review"
```

`canonical_method_types()` 只返回 `review_type == method_type` 的项 → PPI **不是 canonical method**，是 medication_analysis 下的 domain_variant。

### 1.2 v3 三轴新增 + 与现有 registry 关系

v3 三轴术语映射：

| v3 概念 | 锁定字段 | PPI table batch 取值 | 与 registry.py 关系 |
|---|---|---|---|
| 业务类型（v3 axis 1） | `review_type` | `ppi_medication_review` | 沿用现有 registry 行 |
| 输入形态（v3 axis 2） | `runtime_adapter` | `clinical_table_batch` | **新增**到 RuntimeAdapter Literal + ALLOWED_RUNTIME_ADAPTERS |
| 用户产品（v3 axis 3） | `product_id` | `clinical_table_batch_review` | **新增**到 product_registry（与 registry.py 不冲突；product_registry 是 UI 维度） |
| 方法层（registry 既有） | `method_type` | `medication_analysis_case_review` | 沿用现有 registry，**不被 v3 三轴改动** |
| 领域变体（registry 既有） | `domain_variant` | `ppi_medication_review` | 沿用现有 registry |

**三轴独立性测试**：
- product_id 切换不切 review_type：`anticoagulation_table_batch_review` 也可对应 review_type=`anticoagulation_review`（如有）
- runtime_adapter 切换不切 review_type：PPI 也可有 PDF 单 case 版本（`ppi_medication_review` × `clinical_case`）
- review_type 切换不切 runtime_adapter：抗凝表格批量与 PPI 表格批量都用 `clinical_table_batch`

### 1.3 锁定规则

- **不**把 PPI 升格为 method_type（会撞 canonical_method_types() 语义）
- product_registry 与 method_type registry 是**职责分层**（UI vs 方法），各自独立
- 所有契约引用 method_type / domain_variant 时，必须读 registry.py 实测值，**不**编造

---

## §2 LaunchContract 字段名锁定（**第 16 轮 P0-2 收口**）

### 2.1 字段名最终一览

```typescript
type LaunchContractV2 = {
  // === v1 沿用 ===
  contract_schema_version: "v2";
  mode: "job" | "chat" | "workspace";
  result_surface: "review_detail" | "artifact_preview" | "table_batch_report" | "chat_session" | "workspace_editor";
  entry_label: string;
  supports_inline_edit: boolean;
  export_formats: string[];
  history_mode: "runs" | "session";

  // === v2 输入形态 ===
  runner_scope: "case" | "general";
  accepts_file_types: string[];
  requires_upload: boolean;
  max_files_per_run: number;
  max_file_size_mb: number;

  // === v2 runtime gating（**第 16 轮 P0-2 锁定字段名**）===
  needs_kb_docs: boolean;            // 要求 skill 绑定 KB 文档（kb_documents 行）
  needs_rule_assets: boolean;        // 要求 skill 绑定 rule_assets 行
  generates_rule_assets: boolean;    // skill 是否会生成新 rule_asset（Creator import 路径）
  uses_legacy_rule_reasoner: boolean; // 是否走旧 run_skill_reasoning（PPI=false）
  needs_case_pdf: boolean;
};
```

### 2.2 砍掉的字段（不再使用，所有契约必须删）

| 字段名 | 状态 | 替代 |
|---|---|---|
| `needs_kb` | ❌ 砍 | 拆为 `needs_kb_docs`（指南文档）+ `needs_rule_assets`（规则资产）|
| `needs_rules` | ❌ 砍（第 13 轮已拆）| `uses_legacy_rule_reasoner` + `needs_rule_assets` |
| `requires_rule_assets` | ❌ 砍（第 14 轮临时名）| 改为 `needs_rule_assets` 与 `needs_kb_docs` 对称 |

### 2.3 锁定规则

- 8 份契约引用上述字段时**必须**用 §2.1 字段名；**禁**用历史名 `needs_kb` / `needs_rules` / `requires_rule_assets`
- TermsLock 是字段名唯一仲裁；契约 PR 时 reviewer 需 grep 校验

---

## §3 rule_assets 物理模型锁定（**第 16 轮 P0-1 收口**）

### 3.1 实测 rule_assets 表（database_pg.py:873-892）

```sql
rule_assets (
  rule_id           PK,
  collection_id     FK → rule_collections,
  rule_code,
  rule_name         (NOT NULL),
  capability_type,
  scope             (NOT NULL),
  severity          (NOT NULL),
  rule_card_json    TEXT NOT NULL,    -- ← 规则的 deterministic 定义全部塞进 JSON
  status            DEFAULT "published",
  owner_user_id     DEFAULT "system",
  created_at, updated_at
)
```

**关键事实**：
- ❌ 没有 `version` 列
- ❌ 没有 `source_doc_id` 列
- ❌ 没有 `kb_evidence_required` / `actionable` 列
- ❌ 没有 `payload_json` 列（实际是 `rule_card_json`）
- ✅ rule 的物理详情**全部**塞 `rule_card_json` (JSON Text)

### 3.2 实测 rule_asset_sources 表（database_pg.py:910+）

```sql
rule_asset_sources (
  source_id           PK,
  rule_id             FK → rule_assets,
  source_file_id      FK → files,
  kb_doc_id           FK → kb_documents,    -- ← KB 绑定在这里
  source_sheet_name,
  source_row_number,
  source_text         TEXT,
  source_trace_json   TEXT NOT NULL,
  created_at
)
```

**这是 rule_asset 与 KB 文档的真实绑定关系**——一对多（一条 rule 可关联多个 KB doc / 多个 source 行）。

### 3.3 实测 rule_asset_candidate_rows 表

候选行 → published_rule_id 是**导入流程**的中间态（rule_asset_service.py:406 publish_rule_candidates），**不是** skill_versions ↔ rule_assets 绑定关系。

### 3.4 锁定方案：方案 B（落到 rule_card_json + rule_asset_sources.kb_doc_id）

**第 16 轮 P0-1 决策**：reviewer 给的两选项（A 加 schema migration / B 落到 rule_card_json + rule_asset_sources.kb_doc_id），选 **B**。理由：rule_asset 表已成熟，加 DDL 列影响现有数据；rule_card_json 是 schema-less JSON 已是事实承载点。

```python
# rule_card_json 内部 schema（V0 PPI table batch）
{
  "version": "v1",                          # rule 内部版本
  "kind": "deterministic" | "llm",          # V0 仅 deterministic
  "kb_evidence_required": true,             # publish gate 强制项
  "actionable": true,                        # V0 全部 actionable
  "trigger_logic": {...},                    # 业务触发条件
  "rule_kind": "duplicate_medication" | "dose_out_of_range" | "ddi_pair_hit" | ...,
  ...
}
```

### 3.5 skill_versions ↔ rule_assets 绑定锁定（**第 17 轮 P0-4 修正命名**）

**实测**：
- 持久化字段：`skill_versions.compiled_dsl_json` (TEXT)（database_pg.py:332）
- runtime GraphState 字段：`state["skill_dsl_bundle"]`（load_skill_version.py:755 展开后写入）
- 两者同源不同名；publish gate 阶段读持久化字段，runtime 读 GraphState

锁定规则：
- v3 沿用 `compiled_dsl_json` JSON 引用（不加新表，不加 FK 列）
- **持久化层**：`skill_versions.compiled_dsl_json.{review_type}.rules[].rule_id` 引用 `rule_assets.rule_id`
- **runtime 层**：`state["skill_dsl_bundle"].{review_type}.rules[].rule_id`（load_skill_version 节点展开后）
- publish gate 校验时 `SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=? AND ...` → parse JSON → `SELECT * FROM rule_assets WHERE rule_id IN (引用 list)`

### 3.6 锁定规则

- ClinicalRuleAsset 契约引用"version / source_doc_id / kb_evidence_required / actionable / payload_json"等字段时**必须**写明：这些是 `rule_card_json` 内部 JSON 字段，**不是** rule_assets 表列
- "skill ↔ rule 绑定"持久层走 `skill_versions.compiled_dsl_json`（TEXT, JSON-encoded），运行时由 `load_skill_version` 解码注入 `state["skill_dsl_bundle"]`；**不是** 通过 published_rule_id 列、**也不是** 通过 skill_versions 上的 skill_dsl_bundle 列（该列不存在）
- "rule ↔ KB 绑定"必须通过 `rule_asset_sources.kb_doc_id`（不是 rule_assets.source_doc_id —— rule_assets 表本身没有该列）
- `rule_assets.scope` 继续使用现有平台枚举 `case` / `general`（见 `rule_asset_service.ALLOWED_RULE_SCOPES`）；PPI / 抗凝等业务适用范围必须写入 `rule_card_json.applies_to.review_types`、`rule_card_json.applies_to.domain_variant` 或 compiled DSL rule refs。**禁止**写 `scope="ppi_medication_review"`。
- run_prescription_review_engine 如需把 rule 传给 retrieve_evidence，必须用非 evidence 字段 `_rule_refs: list[str]`；**禁止**写 `source_kind="rule_ref"`，因为 EvidenceItem v2 的 source_kind enum 只描述真实证据来源

---

## §4 workflow ingest/preload 顺序锁定（**第 16 轮 P0-4 收口**）

### 4.1 实测 workflow.py:355-370

```python
graph.set_entry_point("ingest_case")

graph.add_conditional_edges(
    "ingest_case",
    _check_ingest_blocked,
    {"blocked": "blocked_ingest", "continue": "parse_pdf"},  # ← 直接到 parse_pdf
)
graph.add_edge("parse_pdf", "chunk_and_index")
...
```

ingest_case 是 entry point，**直接** → parse_pdf；没有任何前置节点。

### 4.2 矛盾点

- ClinicalTableBatchWorkflow §3.1 写：`ingest_case → preload_skill_config → route_input_kind → parse_table | parse_pdf`
- LaunchContract §5.3 写："ingest_case 读 state.launch_contract.accepts_file_types 做 mime check"
- 矛盾：ingest_case 在 preload_skill_config **之前**，怎么读已 preload 的 launch_contract？

### 4.3 锁定方案：launch_contract 派生提到 graph 外（router/service 层）

**第 16 轮 P0-4 决策**：file_types 校验**不**在 graph 内做；提到 skill_run_router_service / review_service 层（创建 run 之前）。

```
[graph 外：skill_run_router_service / review_service]
  resolve LaunchContract（按 skill_id + version）
  ↓
  解析 effective_input_files（payload.input_files 或 case_id → review_case_files）
  ↓
  校验 effective_input_files 文件类型 vs launch_contract.accepts_file_types
  ↓
  校验 effective_input_files 数量 / 大小 vs launch_contract.max_files_*
  ↓
  通过则 create_review_queued + 写 selected_skills_json snapshot（含 launch_contract）
  ↓
[graph 入口：ingest_case]
  从 selected_skills_json snapshot 读 runtime_adapter / launch_contract
  （ingest_case 不再做 mime check；那一步已在 router 层完成）
  ↓
preload_skill_config（修订职责：仅做 skill_dsl_bundle / parser_preset 提前展开，不再做 launch_contract 派生）
  ↓
route_input_kind
  ├── runtime_adapter == "clinical_case" → parse_pdf → ...
  └── runtime_adapter == "clinical_table_batch" → parse_table → ...
```

### 4.4 锁定规则

- ingest_case **不**做 launch_contract 派生 / mime check（已在 graph 外的 router 层做）
- ingest_case 仅做 case 元数据加载（沿用 v1）
- preload_skill_config 仅展开 parser_preset / column_mapping（不重派生 launch_contract，已在 snapshot 里）
- 文件类型 / 数量 / 大小校验在 skill_run_router_service / review_service 层，**早于 graph**
- LaunchContract lazy migration 只允许发生在 live DB/default contract 的 infer / publish / new-run 派生路径；**已冻结的 `selected_skills_json` snapshot 永不 lazy patch**。retry/replay 必须继承原 snapshot；缺 launch_contract 或缺关键字段时走显式 backfill，否则 fail-closed blocked。

---

## §5 ProductRegistry 接入现有 ProductTypeSelector（**第 16 轮 P1-5 收口**）

### 5.1 实测 ProductTypeSelector.tsx

```
frontend/src/components/skill-studio/ProductTypeSelector.tsx
  line 12: export type ProductTypeOption = {...}
  line 26: export const PHASE1_INPATIENT_PRODUCT_OPTION: ProductTypeOption = {...}
  line 34: const OPTIONS: ProductTypeOption[] = [...]   ← hardcoded 入口选项
  line 72: const SPECIALTY_OPTIONS = [...]
```

新契约（ProductRegistryAndCreator）只加 skill-creator/ 新组件 + skill-platform API，**没说**接管现有 ProductTypeSelector。

### 5.2 锁定方案：渐进迁移，不立即替换

**第 16 轮 P1-5 决策**：
- Phase 1（v3 范围）：ProductRegistry **新建**，但仅供新 Creator stub 消费；ProductTypeSelector 保持 hardcoded（不破坏现有创建流程）
- Phase 2（Phase E 启用 Creator 完整 UX）：ProductTypeSelector 改读 `GET /api/v1/skill-platform/products`，hardcoded OPTIONS 删除

### 5.3 锁定规则

- ProductRegistryAndCreator 契约 §2.2 加 9 个 entry 时**必须**对照 ProductTypeSelector OPTIONS + SPECIALTY_OPTIONS 字段，避免重复定义
- v3 范围内 ProductTypeSelector **不动**（现有创建入口保留）
- "下次创建 skill 仍搞不清平台能力"问题在 v3 先用只读能力矩阵页局部收口；完整 Creator UX / ProductTypeSelector 替换留待 Phase E
- v3 验收里加："ProductTypeSelector 与 product_registry 一致性检查"测试（grep OPTIONS 中 product_id vs registry entry product_id）

---

## §6 review_runs.analysis_result_json 容量约束的真实路径（**第 16 轮 P1-6 收口**）

### 6.1 实测

`review_runs.analysis_result_json` 是 PostgreSQL `TEXT` 列（database_pg.py:644）。TEXT 列：
- 无字段级大小限制（PostgreSQL TEXT 上限是 1GB）
- 但单行写入 > 工具链 / API gateway 限制（typical 8MB request body）
- `>5MB 分页`不是 DB 层概念，是 API 响应分页

### 6.2 锁定方案：parse 阶段提前估算 + 写入端 fail-closed + 读取端 API 分页（**第 17 轮 P1-8 修正：不能等 engine 跑完才发现报告过大**）

**FinalOutcome 实测合法值**（state.py:6 + reviews.py:22）：`normal` | `insufficient_info` | `blocked`。**`blocked_capacity_exceeded` / `blocked_persist_failed` 不是合法 final_outcome**——这两值放 `errors[].error_type` 或 report.payload.block_reason。

| 维度 | 约束 | 行为 |
|---|---|---|
| **parse 阶段提前估算**（**第 17 轮 P1-8 必加**）| parse_table 输出 expanded_table_sheet 后立即估算 patients × prescriptions × rules（保守上限）| 估算 > 容量上限 → run.final_outcome=`"blocked"` + errors[].error_type=`"capacity_exceeded_pre_engine"` + report.block_reason=具体维度 |
| 写入大小 | analysis_result_json 写入超 5 MB | run.final_outcome=`"blocked"` + errors[].error_type=`"capacity_exceeded_at_persist"` |
| 写入失败 | DB 写入异常 | run.final_outcome=`"blocked"` + errors[].error_type=`"persist_failed"` |
| 读取分页 | API 层分页 | GET /reviews/{run_id}/report?patients_offset=&patients_limit= 分页 patients[] |
| findings 查询上限 | findings 表层 | > 10000 finding 时 run blocked；读取 / 管理查询可 SELECT LIMIT 做 UI 分页，但 report 持久化内容 **不**截断（已在 parse 阶段提前 block）|

**关键**：用户报告的"engine 跑完才失败"问题通过 parse 阶段估算 + 提前 block 解决；写入端只是兜底（防御性）。

### 6.3 锁定规则

- TableBatchReportSchema §5.3 容量约束**改写**：从历史"分页 / 截断 / blocked 三选一"收敛为：
  - 写入侧：超限 → blocked（不静默截断）
  - 读取侧：API 强制分页（不一次性返回全 patients[]），这是 successful report 的读取视图，不是写入侧拆分
- `5 MB`是写入硬上限；超过 = run blocked + 提示用户"拆分 Excel 为多个 run"

---

## §7 feature flag 落地路径锁定（**第 16 轮 P1-9 收口**）

### 7.1 实测 config.py FeatureFlags 模式

```python
# config.py:448-517
feature_skill_studio = os.getenv("FEATURE_SKILL_STUDIO", "false").lower() in {"1", "true", "yes", "on"}
feature_chat = os.getenv("FEATURE_CHAT", "false").lower() in {"1", "true", "yes", "on"}
... 共 ~20 个字段
```

**实际机制**：每个 flag = `Settings` 上一个**显式字段**（不是 dict）+ 显式 `os.getenv()` 调用 + features.py 里**显式列出**返回（line 13-30）。

### 7.2 锁定方案：每个新 flag 必须四处显式落地

新增 flag 必须改 4 处（v3 范围内 **8 个新 flag，共 32 处** —— 第 18 轮 P1-8 修订，加 LAUNCH_INPUT_VALIDATOR）：

| 位置 | 改动 | 每个 flag 行数 |
|---|---|---|
| `backend/app/core/config.py:137 周边`（Settings dataclass）| 字段声明 `feature_xxx: bool` | 1 行 |
| `backend/app/core/config.py:468 周边`（构造 Settings）| `os.getenv("FEATURE_XXX", "false").lower() in {...}` | 1 行 |
| `backend/app/api/v1/features.py:13 周边` | payload dict 加键值 | 1 行 |
| `frontend/src/lib/api.ts` 对应 FeatureFlags type | union / dict key | 1 行 |

### 7.3 v3 范围内 **8 个**新 flag（第 18 轮 P1-8 与 Implementation-Order §5.1 对齐）

每个 flag 都有明确 Step 归属，与 Implementation-Order.md §5.1 一致；这两份文档的 flag 列表必须 1-1 同步。

```python
# config.py（每个 flag 在 line 137 周边声明 + line 468 周边构造）
feature_product_registry_v1: bool           # FEATURE_PRODUCT_REGISTRY_V1            (Step 0')
feature_launch_input_validator: bool        # FEATURE_LAUNCH_INPUT_VALIDATOR         (Step 0.5)
feature_launch_contract_v2_infer: bool      # FEATURE_LAUNCH_CONTRACT_V2_INFER       (Step 1)
feature_selected_skill_snapshot_v1: bool    # FEATURE_SELECTED_SKILL_SNAPSHOT_V1     (Step 2)
feature_retry_inherit_snapshot: bool        # FEATURE_RETRY_INHERIT_SNAPSHOT         (Step 2，独立 flag 防回滚)
feature_evidence_item_v2_table_cell: bool   # FEATURE_EVIDENCE_ITEM_V2_TABLE_CELL    (Step 3)
feature_clinical_table_batch: bool          # FEATURE_CLINICAL_TABLE_BATCH           (Step 4)
feature_clinical_table_batch_llm_dims: bool # FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS  (Step 5，永久 False)
```

总计 **8 flag × 4 处 = 32 处触面**。

### 7.4 锁定规则

- Implementation-Order §5.1 feature flag 列表**必须**与本节列表 1-1 同步（数量 / 名字 / Step 归属）
- 每个 flag 必须四处显式落地（config.py 字段声明 + 构造 / features.py / frontend api.ts）
- 任何契约引用 flag 时不仅提名字，还要点出 Step 归属（防止后续讨论时出现"5 步 / 8 步" 这类错位）

---

## §8 cell preview 双 route 同步（**第 16 轮 P1-7 收口**）

### 8.1 实测两套 endpoint

```
backend/app/api/v1/skill_runs.py:512
  GET /skill-runs/{run_id}/document-sources/{source_kind}/{source_id}/meta
  source_kind: Literal["kb", "case"]

backend/app/api/v1/reviews.py:288
  GET /reviews/{run_id}/document-sources/{source_kind}/{source_id}/meta
  source_kind: Literal["kb", "case"]
```

两个**同构 endpoint**，分别在 skill_runs / reviews 域。前端 `frontend/src/lib/api.ts:2160` 的 `buildReviewDocumentSourceMetaPath` 也是 `"kb" | "case"` Literal。

### 8.2 锁定规则

- EvidenceItem v2 §6.6.1 触面**必须**双 route 同步加 `"table_cell"` meta 支持（漏一处 = 半途）
- 共 4 处 Literal：
  - skill_runs.py:512
  - reviews.py:288
  - api.ts:2160 buildReviewDocumentSourceMetaPath
  - api.ts:对应 type alias（如有）
- backend resolver `resolve_review_document_source` (review_evidence_preview_service.py:221) 也要同步
- download endpoint 对 `table_cell` **不得返回原 xlsx FileResponse**：允许不加 Literal，或显式返回 405 `table_cell_download_not_allowed`

### 8.3 resolver dispatch 改造（**第 17 轮 P1-7 必加，"加 Literal 不够"**）

**实测**（review_evidence_preview_service.py:243）：

```python
if source_kind == "kb":
    file_row = _resolve_kb_source_file(conn, run_id=run_id, source_id=source_id)
else:
    file_row = _resolve_case_source_file(conn, run_id=run_id, source_id=source_id)  # ← 非 kb 全走 case
```

**问题**：仅扩 Literal 加 `"table_cell"`，dispatch 仍走 else 分支 → 调 `_resolve_case_source_file(source_id)` 把 composite key `{file_id}:{sheet_b64u}:{cell_coord}` 当 file_id 查 → 404。

**v2 必须**：

```python
if source_kind == "kb":
    file_row = _resolve_kb_source_file(conn, run_id=run_id, source_id=source_id)
elif source_kind == "table_cell":
    file_row = _resolve_table_cell_source(conn, run_id=run_id, source_id=source_id)  # ← 新建
else:
    file_row = _resolve_case_source_file(conn, run_id=run_id, source_id=source_id)
```

`_resolve_table_cell_source` 必须做：
1. parse `source_id` → (file_id, sheet_b64u, cell_coord) 三段，base64url 解码 sheet_name；任一段失败 → 400 invalid_source_id
2. 校验 file_id 属于 run（review_runs.case_id → review_case_files → file_id）；不属于 → 403 not_owned_by_run
3. 用 openpyxl 打开文件 + 取 sheet → 获取 cell ±5 row × ±2 col 范围（preview 视图，不返回完整 sheet）
4. 返回结构化 JSON：`{file_id, sheet_name, cell_coord, raw_value, preview_window: [...]}`（不返回 raw 文件路径，与 kb/case 文件下载语义不同）
5. 审计由 meta endpoint 统一写一次 `record_review_document_access(access_type="table_cell_preview")`；resolver 内不得再写第二条 audit

### 8.4 cell preview API 返回 schema（**第 17 轮 P1-7 缺失补**）

```typescript
type TableCellPreviewResponse = {
  source_kind: "table_cell";
  source_id: string;          // {file_id}:{sheet_b64u}:{cell_coord}
  file_id: string;
  sheet_name: string;         // base64url 解码后
  cell_coord: string;         // 如 "J5"
  raw_value: string;          // 该 cell 原始值
  merged_from_coord?: string;
  preview_window: Array<{     // ±5 row × ±2 col 范围
    row_idx: number;
    col_letter: string;
    raw_value: string;
    is_target: boolean;       // 是否就是 cell_coord
    is_merged: boolean;
  }>;
};
```

注意此 schema 与 kb / case preview 的"文件下载 + meta"模式**不同**——table_cell 不返回原 xlsx 下载链接（PHI 受控），只返回结构化 cell 周围数据。

### 8.5 table_cell endpoint / audit 单写锁定

- `/meta`：支持 `source_kind="table_cell"`，返回 `TableCellPreviewResponse`
- `/download`：不支持 `table_cell`，不得复用现有 `FileResponse(resolved_path)` 下载原 xlsx
- audit：table_cell preview 只写一条 `review_document_access_log`，`access_type="table_cell_preview"`；不得同时写 v1 的 `access_type="meta"`
- raw_value：允许在 owner/admin preview 内返回目标 cell 与窗口值；PDF / shared-safe / audit metadata 不得嵌入 raw_value

---

## §9 dry-run planner stub 范围锁定（**第 16 轮 P1-10 收口**）

### 9.1 reviewer 指出问题

ProductRegistryAndCreator §3.2 写 stub：
```python
if "PPI" in intent or "处方" in intent:
    return _ppi_hardcoded_plan(intent)
```

reviewer 指出："任何'处方'诉求都会被硬编码成 PPI" → 与 Creator "判断任务类型"目标相反。

### 9.2 锁定方案：V0 stub 仅支持 hint 模式

```python
def dry_run_skill_plan(intent: str, hint: Optional[dict] = None) -> SkillCreationPlan:
    """V1 stub：必须传 hint；不接受 free text intent."""
    if not hint or not hint.get("product_id"):
        raise NotImplementedError(
            "V1 stub: free-text intent resolution requires LLM (Phase E). "
            "Pass hint={'product_id': '...'} explicitly."
        )

    product = product_registry.get(hint["product_id"])
    if not product:
        raise ValueError(f"unknown product_id: {hint['product_id']}")

    return SkillCreationPlan(
        user_intent=intent,
        recommendation=ProductRecommendation(
            product_id=product.product_id,
            method_type=product.method_type,
            runtime_adapter=product.runtime_adapter,
            confidence=1.0,
            rationale="hint-based; LLM intent resolution in Phase E",
            suggested_capability_bundle={...},
        ),
        ...
    )
```

### 9.3 锁定规则

- V1 stub **不**做 hardcoded "PPI" / "处方" 关键词识别
- V1 stub 入参必须含 hint.product_id
- Phase E 启用 LLM 后才接受 free text intent
- ProductRegistryAndCreator §3.2 / §3.3 必须改

---

## §10 锁定术语 / 字段 / 模型变更流程

任何契约 PR 涉及以下变更，**必须先改 TermsLock，再改契约**：

1. 新增 / 改名 / 删除字段（LaunchContract / SelectedSkillSnapshot / EvidenceItem / TableBatchReport schema）
2. 新增 graph 节点 / 新增 conditional edge
3. 新增 source_kind / evidence_kind enum
4. 新增 method_type / runtime_adapter / product_id 取值
5. 改 rule_assets / skill_versions / review_runs 物理 schema
6. 改 feature flag 名 / 数量

PR 审查 checklist：
- [ ] grep 8 份契约 + TermsLock，字段名一致
- [ ] grep 实测代码（registry.py / database_pg.py / workflow.py 等），与 TermsLock §1-§9 实测事实一致
- [ ] reviewer review TermsLock（不一定 review 8 份契约细节）

---

## §13 LaunchInputValidator 单一服务契约（**第 17 轮 P0-3 必加**）

### 13.1 实测当前文件校验现状

| 入口 | 实测路径 | 当前校验 |
|---|---|---|
| `/skill-runs` | skill_run_router_service.py:304 `_validate_case_request` | 仅校验 `case_id` xor `input_files` 互斥；**不**校验文件类型 / 数量 / 大小 |
| `/reviews` 创建（traditional） | review_service.py:1999 `create_review_queued` | _resolve_selected_skill_snapshots 后直接 `_load_files(payload.file_ids)`；**不**校验文件类型 |
| retry | review_service.py:2380 `_build_retry_review_payload` | 复用原 case_id 文件；**不**重校验 |
| case file upload（独立） | files.py 上传 endpoint | 校验 mime / 大小（与 launch_contract 无关）|

**问题**：3 个 launch 入口（/skill-runs、/reviews、retry）没人按 launch_contract.accepts_file_types / max_files_per_run / max_file_size_mb 校验；case file upload 只能做通用 mime / size 校验，因为上传时没有 skill 上下文。

### 13.2 锁定方案：单一 validate_launch_input_files() 服务

**位置**：`backend/app/services/launch_input_validator.py`（新建）

**接口**：

```python
def validate_launch_input_files(
    conn,
    *,
    skill_id: str,
    skill_version_id: str,
    file_ids: Optional[list[str]] = None,
    case_id: Optional[str] = None,
    launch_contract_snapshot: Optional[dict] = None,
) -> ValidationResult:
    """
    Validate effective input files against the resolved launch_contract.
    effective_file_ids = file_ids if provided, otherwise review_case_files(case_id).

    Raises:
        SkillRunRouteError(422, error_code="files_required") if requires_upload but effective_file_ids 空
        SkillRunRouteError(422, error_code="too_many_files") if files > max_files_per_run
        SkillRunRouteError(422, error_code="invalid_file_type", expected=...) if mime not in accepts_file_types
        SkillRunRouteError(422, error_code="file_too_large", max_mb=...) if size > max_file_size_mb
    """
    # 1. 取得 launch_contract
    # new run / publish path：infer_launch_contract(skill, version)
    # retry/replay path：优先使用 frozen snapshot 内的 launch_contract_snapshot，不重派生、不升级
    contract = launch_contract_snapshot or infer_launch_contract(skill=fetch_one(...), version=fetch_one(...))

    # 2. 解析 effective file ids
    if file_ids:
        effective_file_ids = list(file_ids)
    elif case_id:
        effective_file_ids = fetch_review_case_file_ids(conn, case_id)
    else:
        effective_file_ids = []

    # 3. 校验 requires_upload
    if contract["requires_upload"] and not effective_file_ids:
        raise SkillRunRouteError(422, ...)

    # 4. 校验 max_files_per_run
    if len(effective_file_ids) > contract["max_files_per_run"]:
        raise SkillRunRouteError(422, ...)

    # 5. 校验 mime / size
    files = fetch_files(conn, effective_file_ids)
    for f in files:
        ext = _guess_ext(f["file_name"])
        if ext not in contract["accepts_file_types"]:
            raise SkillRunRouteError(422, ...)
        if f["file_size_bytes"] > contract["max_file_size_mb"] * 1024 * 1024:
            raise SkillRunRouteError(422, ...)

    return ValidationResult(ok=True, contract=contract, effective_file_ids=effective_file_ids)
```

### 13.3 接入点（3 个 launch 接入点 + 1 个上传入口明确不接入）

| 入口 | 接入位置 | 改动 |
|---|---|---|
| `/skill-runs` | skill_run_router_service.py 在 `_validate_case_request` 后调 | `validate_launch_input_files(conn, skill_id=..., skill_version_id=..., file_ids=payload.input_files, case_id=payload.case_id)`；case_id 分支必须加载 `review_case_files`，不得误报 files_required |
| `/reviews` 创建 | review_service.py:1999 `create_review_queued` 在 `_resolve_selected_skill_snapshots` 后调 | 直接上传时传 `payload.file_ids`；若调用方已给 `case_id_override`，传 `case_id` 解析 existing files；对每个 selected_skill 跑一遍校验 |
| retry | review_service.py:2380 `_build_retry_review_payload` 在 inherited_snapshot 解析后调 | 传原 run 的 `case_id` + inherited snapshot 内的 launch_contract；不按 live DB lazy 升级 |
| case file upload | files.py 上传 endpoint | **不**接入（上传时 skill 上下文未知；上传时仍用 mime / 大小通用校验）|

### 13.4 错误码统一

| error_code | 行为 | UI 提示 |
|---|---|---|
| `files_required` | 422 | "该 skill 必须上传文件" |
| `too_many_files` | 422 | "最多上传 X 个文件" |
| `invalid_file_type` | 422 | "不支持的文件类型，预期：xlsx, xls, csv" |
| `file_too_large` | 422 | "文件大小超过 X MB" |

---

## §14 RegistryReadOnlyView：v3 最小用户可见入口（**第 17 轮 P0-2 必加**）

### 14.1 reviewer 关键判断

第 17 轮 P0-2 指出：v3 把"用户不知道能创建什么 skill"这个**用户原始痛点**推到 Phase E，TermsLock §5 又说 ProductTypeSelector 不动 → v3 范围内**没有任何**用户面闭环改进。

### 14.2 锁定方案：v3 加只读"能力矩阵"页面

**不**替换现有 ProductTypeSelector（v3 不破坏现有创建流程），但**新增**一个独立的只读页面：

| 触面 | 文件 | 改动 |
|---|---|---|
| 页面 | `frontend/src/app/(admin)/skill-platform/capabilities/page.tsx`（新建）| 列表展示 9 个 product_registry entry：title / runtime_adapter / status (supported/pilot/planned) / 缺失能力 |
| API | `backend/app/api/v1/skill_platform.py:GET /products`（新建，已在 ProductRegistryAndCreator §4.1 W6）| 返回 ProductEntry list，含 `available` / `coming_soon` 字段 |
| 入口链接 | `frontend/src/app/(admin)/layout.tsx` 或 sidebar | 加 "能力矩阵 (Pilot)" 链接，与 Skill Studio 并列 |

### 14.3 RegistryReadOnlyView 不在 v3 范围内的事情

- 不替换 ProductTypeSelector
- 不让用户从 Capability 页面**直接创建** skill（仅展示 + 跳转到 Studio）
- 不接入 LLM 推荐
- 不展示真实运行时数据（如 finding 数 / 历史 run 数）

### 14.4 验收

- [ ] `/skill-platform/capabilities` 可访问，展示 9 个 entry
- [ ] 关 `FEATURE_PRODUCT_REGISTRY_V1` flag → 页面 404
- [ ] entry 点击 "supported" / "pilot" 跳转到 Skill Studio 创建页（带 hint product_id 预填）
- [ ] entry 点击 "planned" / "missing" 显示"该能力暂未开放"

---

## §15 termslock_lint 检查脚本（**第 17 轮 P0-1 + 缺失内容补**）

### 15.1 目的

防止 8 份契约正文与 TermsLock 漂移；CI / pre-commit 必跑。

### 15.2 检查项（grep-based，实际脚本为唯一实现）

实际实现文件：`tasks/contracts/scripts/termslock_lint.sh`。本文档不再内嵌完整脚本，避免 TermsLock 正文与脚本实现二次漂移。

当前脚本至少覆盖：

1. 历史 LaunchContract 字段名：`needs_kb` / `needs_rules` / `requires_rule_assets`
2. 不存在的 rule_assets 物理列：`version` / `source_doc_id` / `kb_evidence_required` / `actionable` / `payload_json`
3. PPI method_type 错值：`method_type=ppi_medication_review`
4. 非法 final_outcome 值
5. `skill_dsl_bundle` 被误当 DB 列
6. 8 份契约缺 TermsLock binding header
7. V0 forbidden clinical-judgment phrases
8. 裸 `rule.source_doc_id` / `rule_asset.source_doc_id` 等字段访问
9. function-arg 形式的不存在 rule 字段
10. hardcoded free-text PPI planner
11. stale draft status header
12. step count inconsistency
13. ingest_case file validation residue
14. table_batch 调用 `assess_findings_with_llm`
15. ProductRegistry 伪代码引用不存在的 `REGISTRY` 或把 `domain_variant` 设为必填 `str`
16. `source_kind="rule_ref"` 污染 evidence enum
17. `published_rule_id` 被误用为 skill ↔ rule_assets 绑定
18. table_cell preview / download / audit 语义漂移
19. MRS 旧 Step 0 / 真实 PPI e2e 位置漂移
20. 已冻结 selected_skills_json snapshot 被描述为 retry 时 lazy 升级 / 补字段
21. table_batch report 容量超限被描述为截断、warning 或写入侧拆分
22. ProductRegistry 伪代码误用 `from backend.app...`
23. table_cell 审计类型漂移为 `table_cell_export` / `table_cell_raw_view`
24. `rule_assets.scope` 误写业务 review_type（如 `ppi_medication_review`）
25. LaunchInputValidator 接口只接受 `file_ids: list[str]` 而不能处理 `case_id`
26. ClinicalTableBatchWorkflow 拓扑 stub 阶段误要求真实 PPI Excel 端到端

### 15.3 接入

- pre-commit hook：commit 时跑（仅扫 `tasks/contracts/`）
- CI：PR 修改 `tasks/contracts/**` 时跑
- 错误项必须 0 才允许 merge

---

## §11 当前对齐状态与人工复核清单

第 19 轮修订后，§11 不再作为"已知未同步 backlog"使用。若 8 份契约头部标记 `aligned-with-TermsLock-v1`，本节必须只保留**人工复核关注点**，不能继续列"尚未同步"项。

当前仍需 reviewer 重点复核：

| 关注点 | 涉及契约 | 锁定结论 |
|---|---|---|
| table_batch 是否绕过 LLM assess | ClinicalTableBatchWorkflow / EvidenceItem | `clinical_table_batch` 不进 `assess_findings_with_llm`，避免 V0 输出临床判断 |
| ProductRegistry 是否可执行 | ProductRegistryAndCreator | `domain_variant` 可为空；校验函数用 `get_registry_entry()`，不引用不存在的 `REGISTRY` |
| rule 引用是否污染 evidence enum | ClinicalRuleAsset / EvidenceItem | rule 引用走 `_rule_refs[]`，不写 `source_kind="rule_ref"` |
| table_cell preview / download / audit | EvidenceItem / TermsLock §8 | meta 支持 table_cell；download 禁止；audit 只写 `table_cell_preview` 一条 |
| LaunchInputValidator 是否进入实施顺序 | Implementation-Order / LaunchContract | graph 外校验必须作为 Step 0.5 明确子任务和验收 |
| frozen snapshot 是否被 lazy patch | LaunchContract / SelectedSkillSnapshot | frozen `selected_skills_json` 不升级、不补字段；retry 继承原 snapshot，缺字段走 backfill 或 blocked |
| 容量超限是否仍有截断/拆分 | TableBatchReportSchema | 写入侧统一 blocked；分页只属于读取 API |
| rule_asset scope 是否污染业务类型 | ClinicalRuleAsset | scope 只能是 `case|general`；PPI 业务适用范围写 rule_card_json / compiled_dsl_json |

**修订流程**：
- TermsLock 是 source of truth
- 新冲突项先加进本节，再修 8 份契约和 lint
- 冲突修完后，本节只能保留 reviewer 复核点，不能残留"尚未同步"措辞

---

## §12 不在范围

- LLM intent resolution (Phase E)
- ProductTypeSelector 完整替换 (Phase E)
- rule_assets schema migration (rule_card_json 已是 SSOT，无需 DDL)
- chart_qc / NL skill 现有路径修订（v3 不动）
- Phase F PPI 0508 重建后的资产清理
