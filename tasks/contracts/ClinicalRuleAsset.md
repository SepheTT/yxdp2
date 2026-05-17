# ClinicalRuleAsset Contract — KB 指南 vs 规则资产边界

> 状态：**aligned-with-TermsLock-v1（第 21 轮 scope-map 收口，2026-05-09）**
> 日期：2026-05-09
> 来源：第 15 轮 codex review P0-4 — "指南 KB 与可执行规则资产边界没讲清"
> 依赖：LaunchContract v2（needs_kb_docs / needs_rule_assets 字段）+ EvidenceItem v2（kb_chunk vs table_cell 双源）
>
> ⚠️ **第 16 轮 reviewer 锁定**：本文档**受 `_TermsLock-v1.md` 约束**。
> - **rule_assets 物理模型**（TermsLock §3）：实测表**没有** version / source_doc_id / kb_evidence_required / actionable / payload_json 列；rule 的所有版本/触发/绑定字段全部塞 `rule_card_json` JSON；KB 绑定走 `rule_asset_sources.kb_doc_id`（不是 rule_assets.source_doc_id）；published_rule_id 在 candidate_rows 是导入流程中间态，**不是** skill_versions ↔ rule_assets 绑定关系；正文 §2.1 / §3.2 / §5.1 必须按这个修
> - **skill ↔ rule 绑定**（TermsLock §3.5）：通过 `skill_dsl_bundle.{review_type}.rules[].rule_id` JSON 引用；不加新表 / 不加 FK 列
> - **LaunchContract 字段**（TermsLock §2）：用 `needs_kb_docs` + `needs_rule_assets` + `generates_rule_assets`，正文 §3 needs_kb_docs / needs_rule_assets / generates_rule_assets 中 `needs_rule_assets` 改名 `needs_rule_assets`

---

## §1 目的

**事实约束**（reviewer 第 15 轮实测）：
- `rule_assets` 是**独立表**（database_pg.py:873），与 `kb_documents` / `kb_chunks` 不同源
- LaunchContract v2 写 `needs_rule_assets=true`（PPI table batch），但实际 PPI 绑定的是 7 个 PPI 指南 KB 文件（不是 rule_assets 行）
- 如果 publish gate 真按 rule_assets 卡 → 现有 PPI 指南绑定不够；如果不按 → needs_rule_assets 是空字段

→ **问题本质**：临床知识在系统中存在两种形态，但概念边界没讲清：
1. **KB Guidelines**（规范性文档）：PPI 治疗共识 / 抗凝指南 / 用药手册 PDF + 对应 chunks
2. **Rule Assets**（可执行规则）：rule_assets 表，含 deterministic 规则的结构化定义（如 DDI yaml / 重复用药算法 / 剂量范围表）

LaunchContract v2 的 `needs_kb_docs` / `needs_rule_assets` 必须分开校验：
- needs_kb_docs：要求 skill 绑定 KB 文档（用户上传的指南）
- needs_rule_assets：要求 skill 绑定 rule_assets 行（系统内置 / 系统生成的可执行规则）
- 二者**独立**：可同时为 true（PPI 既需指南又需规则）/ 单一为 true / 都为 false

本契约钉死：
- 三者（KB Guideline / Rule Asset / Skill DSL）在系统中的关系
- LaunchContract v2 字段细分（needs_kb_docs / needs_rule_assets / generates_rule_assets）
- publish gate 校验路径
- rule_assets 来源（人工录入 / KB 抽取 / 系统内置 yaml）
- evidence binding 中 kb_chunk 与 rule_asset 的关系

---

## §2 三层概念边界

```
┌─ Layer 1: KB Documents ────────────────────────┐
│   外部规范文档（PDF / Word / Markdown）         │
│   - 表：kb_documents / kb_chunks                │
│   - 例：《PPI 临床应用共识 2023》PDF + chunks   │
│   - evidence kind: kb_chunk                     │
│   - 用途：临床证据、guideline 引用              │
└─────────────────────────────────────────────────┘
                  ↓ 抽取（人工 / LLM）
┌─ Layer 2: Rule Assets ─────────────────────────┐
│   可执行的结构化规则                            │
│   - 表：rule_assets（TermsLock §3.1 实测列）     │
│   - 例：DDI yaml / 重复用药逻辑 / 剂量范围表    │
│   - 实测列：rule_id / collection_id / rule_code  │
│             / rule_name / capability_type        │
│             / scope / severity / status          │
│             / rule_card_json (TEXT, SSOT JSON)   │
│   - scope 只取平台枚举 case/general；PPI 业务范围   │
│     写入 rule_card_json.applies_to / compiled DSL │
│   - rule_card_json 内含：trigger / clinical_action │
│             / kb_evidence_required / actionable  │
│             / version 等所有版本/触发/绑定字段   │
│   - KB 绑定：rule_asset_sources.kb_doc_id       │
│             （单独的关联表，非 rule_assets 列）  │
│   - 用途：deterministic 规则触发；结果含 KB ref │
└─────────────────────────────────────────────────┘
                  ↓ 编译（Creator）
┌─ Layer 3: Compiled Skill DSL ──────────────────┐
│   持久化：skill_versions.compiled_dsl_json TEXT │
│           （TermsLock §3.5 DB 列名）             │
│   运行时：load_skill_version 解码后注入         │
│           GraphState.skill_dsl_bundle           │
│   - 引用 rule_assets.rule_id                    │
│   - 含运行时分类逻辑、阈值、归一映射            │
│   - 用途：graph 节点（run_skill_reasoning /     │
│            run_prescription_review_engine）输入 │
└─────────────────────────────────────────────────┘
```

### 2.1 PPI 实例（具体说明）

```
KB Documents:
  - PPI_clinical_consensus_2023.pdf        → kb_documents row
  - PPI_PUD_treatment_guideline.pdf        → kb_documents row
  - PPI_GERD_management.pdf                → kb_documents row
  - 抗凝-PPI联合用药共识.pdf                → kb_documents row
  - DDI_pharmacology_textbook.pdf          → kb_documents row
  - 中国国家处方集_2018.pdf                 → kb_documents row
  - 院内 PPI 用药规范.docx                  → kb_documents row
  ... 共 7 个 PPI 指南 KB 文档

Rule Assets:
  - rule_id="ppi_duplicate_medication"     → 同一通用名 ≥2 条 deterministic 逻辑
    KB 绑定经 rule_asset_sources.kb_doc_id → PPI_clinical_consensus_2023
  - rule_id="ppi_dose_range_omeprazole"    → 奥美拉唑剂量范围 [10, 80] mg
    KB 绑定经 rule_asset_sources.kb_doc_id → PPI_clinical_consensus_2023
  - rule_id="ddi_omeprazole_clopidogrel"   → DDI 药物对 + clinical_action
    KB 绑定经 rule_asset_sources.kb_doc_id → 抗凝-PPI联合用药共识
  ... 共约 20 条 PPI 五维规则

Compiled Skill DSL（持久 → 运行时）:
  # 持久化（DB 列）
  skill_versions.compiled_dsl_json = (TEXT, JSON-encoded)

  # 运行时（GraphState；load_skill_version 解码后注入）
  state.skill_dsl_bundle.ppi_medication_review = {
    "rules": [
      {"rule_id": "ppi_duplicate_medication", ...},
      {"rule_id": "ppi_dose_range_omeprazole", ...},
      {"rule_id": "ddi_omeprazole_clopidogrel", ...},
      ...
    ],
    "bound_kb_doc_count": 7,
    ...
  }
```

---

## §3 LaunchContract v2 字段细分（修订）

**原 v2 草案**（LaunchContract-v2.md §3.7）：
```
needs_kb_docs: bool
needs_rule_assets: bool
uses_legacy_rule_reasoner: bool
```

**第 15 轮 P0-4 修订**：拆 `needs_kb_docs` 为两个语义不同字段：

```typescript
type LaunchContractV2RuleFields = {
  needs_kb_docs: bool;             // 要求 skill 绑定 KB 文档（kb_documents 行）；PPI = true
  needs_rule_assets: bool;      // 要求 skill 绑定 rule_assets 行；PPI = true
  generates_rule_assets: bool;     // skill 是否会生成新 rule_asset（Creator import 路径，PPI = false）
  uses_legacy_rule_reasoner: bool; // 是否走旧 run_skill_reasoning（PPI = false）
};
```

### 3.1 派生规则

| runtime_adapter | needs_kb_docs | needs_rule_assets | generates_rule_assets | uses_legacy_rule_reasoner |
|---|---|---|---|---|
| clinical_case (chart_qc) | true | true | false | true |
| clinical_table_batch (PPI) | **true** | **true** | false | **false** |
| clinical_event | false | false | false | false |
| prompt | false | false | false | false |
| workflow / deep_agent | false | false | false | false |

### 3.2 publish gate 校验

```python
def validate_clinical_table_batch_publish(skill, version):
    contract = infer_launch_contract(skill=skill, version=version)

    # 必校验项（修订）
    if not contract.get("needs_kb_docs"):
        raise canonical_contract_violation("PPI table batch must needs_kb_docs=true")
    if not contract.get("needs_rule_assets"):
        raise canonical_contract_violation("PPI table batch must needs_rule_assets=true")

    # KB 文档绑定校验
    bound_kb_docs = _count_bound_kb_documents(skill_id=skill["skill_id"])
    if bound_kb_docs == 0:
        raise canonical_contract_violation("must bind ≥1 KB document for PPI rule citation")

    # rule_assets 绑定校验
    bound_rule_assets = _count_bound_rule_assets(skill_id=skill["skill_id"])
    if bound_rule_assets < 5:        # PPI 五维至少 5 条 rule
        raise canonical_contract_violation("PPI table batch must bind ≥5 rule_assets")

    # 各 rule_asset 必须至少有一条 KB 绑定（rule_asset_sources.kb_doc_id 实测列，TermsLock §3.1）
    # rule_assets 表本身没有 source_doc_id 列；KB 关联走 rule_asset_sources 单独表（database_pg.py:910）
    for rule_id in fetch_bound_rule_asset_ids(skill_id=skill["skill_id"]):
        sources = fetch_all(
            "SELECT kb_doc_id FROM rule_asset_sources WHERE rule_id = %s AND kb_doc_id IS NOT NULL",
            (rule_id,),
        )
        if not sources:
            raise canonical_contract_violation(
                f"rule_asset {rule_id} missing KB binding (rule_asset_sources.kb_doc_id)"
            )
        for src in sources:
            if src["kb_doc_id"] not in bound_kb_doc_ids:
                raise canonical_contract_violation(
                    f"rule_asset {rule_id} kb_doc_id={src['kb_doc_id']} "
                    f"not in skill-bound KB documents"
                )

    # 沿用第 14 轮 P1-9 其他校验（accepts_file_types / runner_scope / column_mapping / ...）
```

---

## §4 Rule Asset 来源策略（V0 范围）

### 4.1 三种来源

| 来源 | 路径 | V0 状态 |
|---|---|---|
| 系统内置 yaml | `backend/app/skills_runtime/prescription_review_engine/data/*.yaml` 加载到 rule_assets | ✓ V0 支持（PPI 五维 + DDI）|
| Creator 从 KB 自动抽取 | LLM 解析 KB 文档生成 rule | ❌ V0 不支持（需 LLM intent resolution）|
| 人工录入 | 平台 admin 手工创建 rule_asset 行 | ⚠ V0 仅 admin 后台支持（无完整 UI）|

### 4.2 V0 PPI rule_assets 加载流程

```python
# Step 0.5 起步：先落 rule asset 边界与 PPI yaml bootstrap；真实 PPI vertical publish 留到 Step 4
def bootstrap_ppi_rule_assets():
    """从 yaml 加载 PPI 五维规则到 rule_assets 表"""
    yaml_files = [
        "ppi_duplicate_medication.yaml",
        "ppi_dose_ranges.yaml",
        "ppi_indication_tags.yaml",
        "ppi_drug_classes.yaml",
        "ddi_core.yaml",          # 第 7 轮 P2-5
    ]
    for yaml_file in yaml_files:
        rules = load_yaml(yaml_file)
        for rule in rules:
            # 1. 写 rule_assets 行（实测列：rule_id / collection_id / rule_code / rule_name /
            #    capability_type / scope / severity / status / rule_card_json / owner_user_id /
            #    created_at / updated_at —— TermsLock §3.1 / database_pg.py:873）
            #    所有 version / 触发条件 / KB 绑定要求 / 评判结果字段全部塞 rule_card_json JSON
            upsert_rule_asset(
                rule_id=rule["rule_id"],
                rule_code=rule["rule_id"],
                rule_name=rule["name"],
                capability_type=rule["capability_type"],   # e.g., "duplicate_medication"
                scope="case",
                severity=rule.get("severity", "medium"),
                status="published",
                rule_card_json=json.dumps({
                    "version": rule["version"],
                    "applies_to": {
                        "review_types": ["ppi_medication_review"],
                        "domain_variant": "ppi_medication_review",
                    },
                    "trigger": rule["trigger"],
                    "kb_evidence_required": True,
                    "actionable": True,
                    "clinical_action": rule.get("clinical_action"),
                    "thresholds": rule.get("thresholds"),
                    "normalization": rule.get("normalization"),
                }),
            )
            # 2. 写 rule_asset_sources（KB 绑定走单独关联表；TermsLock §3.1 / database_pg.py:910）
            #    实测列：rule_id / source_file_id / kb_doc_id / source_sheet_name /
            #            source_row_number / source_text / source_trace_json
            for kb_doc_id in rule["kb_doc_ids"]:
                upsert_rule_asset_source(
                    rule_id=rule["rule_id"],
                    kb_doc_id=kb_doc_id,
                    source_text=rule.get("source_quote"),
                )
```

### 4.3 rule_asset 与 evidence 的关系

每条 finding 由 rule_asset 触发时，evidence 含双源：
- table_cell evidence（来自 cell provenance）
- kb_chunk evidence（按 rule_asset_sources 关联表查 kb_doc_id 对应 KB chunk；TermsLock §3.1）

```python
# run_prescription_review_engine 内部
def _emit_finding_for_rule_hit(rule_asset, hit_data, source_cell):
    return {
        "finding_id": generate_id(),
        "rule_id": rule_asset["rule_id"],               # 引用 rule_assets.rule_id
        "trigger_description": f"命中规则 {rule_asset['rule_id']}",
        "_evidence_candidates": [
            # table_cell evidence（来自 cell）
            {
                "source_kind": "table_cell",
                "source_id": f"{file_id}:{sheet_b64u}:{cell_coord}",
                "provenance": {...},
            },
        ],
        # 非 evidence 字段：retrieve_evidence 读取后按 rule_asset_sources.kb_doc_id 抓 KB chunk。
        # 禁止把 rule 引用塞进 source_kind（EvidenceItem v2 source_kind enum 不含 rule_ref）。
        "_rule_refs": [rule_asset["rule_id"]],
    }
```

retrieve_evidence 节点按 `_rule_refs[]` → `SELECT kb_doc_id FROM rule_asset_sources WHERE rule_id = ?` → 查 kb_chunks → append 到 `_evidence_candidates`。

---

## §5 持久化策略

### 5.1 rule_assets 表沿用（不改 schema）

实测 rule_assets 表已存在（database_pg.py:873-904）。本契约**不改 schema**，仅规范使用：
- skill_versions ↔ rule_assets 持久绑定通过 `skill_versions.compiled_dsl_json.{review_type}.rules[].rule_id`
- runtime 层由 `load_skill_version` 解码到 `state["skill_dsl_bundle"].{review_type}.rules[].rule_id`
- `published_rule_id` 仅属于 `rule_asset_candidate_rows` 导入中间态，不是 skill ↔ rule_assets 绑定关系

### 5.2 KB 文档绑定沿用现有 skill_kb_bindings（如有）

skill 与 KB 文档的绑定通过现有机制（v3 plan §5.1 / KB 服务）。本契约**不引入新表**。

---

## §6 触面清单

### 6.1 写入触面

| # | 文件 | 改动 |
|---|---|---|
| W1 | `backend/app/services/launch_contract_service.py` | infer_launch_contract 加 needs_kb_docs / generates_rule_assets 派生 |
| W2 | `backend/app/services/skill_normalizer/publish_gate.py:validate_clinical_table_batch_publish` | 加 KB doc + rule_asset 双绑定校验（§3.2 完整伪代码）|
| W3 | `backend/app/skills_runtime/prescription_review_engine/data/*.yaml` | 新建 PPI 五维 yaml + DDI yaml |
| W4 | `backend/app/services/bootstrap.py` 或新建 `bootstrap_rule_assets.py` | 启动时 yaml → rule_assets 行 + rule_asset_sources 行（KB 绑定）|
| W5 | `backend/app/graph/nodes/run_prescription_review_engine.py` | 按 rule_asset 触发；emit finding 含 `_rule_refs[]` 非 evidence 字段（retrieve 时按 rule_asset_sources.kb_doc_id 抓 KB）|
| W6 | `backend/app/graph/nodes/retrieve_evidence.py` | 按 `_rule_refs[]` → `SELECT kb_doc_id FROM rule_asset_sources WHERE rule_id = ?` → kb_chunks（与 EvidenceItem v2 §4.2 协同）|

### 6.2 测试触面

| # | 文件 | 改动 |
|---|---|---|
| T1 | `tests/contracts/test_rule_asset_kb_binding.py` | 每个 rule_asset 在 rule_asset_sources 表至少 1 条 kb_doc_id 指向 skill-bound KB doc；publish gate 校验 |
| T2 | `tests/integration/test_ppi_rule_assets_bootstrap.py` | PPI yaml 加载后 rule_assets 行 ≥5 + rule_asset_sources 行 ≥5（每条 rule 至少 1 KB 绑定）|
| T3 | `tests/integration/test_finding_double_evidence.py` | finding 触发后 evidence 含 ≥1 table_cell + ≥1 kb_chunk（kb_chunk 来源经 rule_asset_sources.kb_doc_id 解析）|

---

## §7 land 前 reviewer 审查重点

1. **needs_kb_docs vs needs_rule_assets 是否过于细分**：用户能不能一眼区分；是否合并为 `requires_rule_kb_pair`（强制 KB + rule 共绑定）
2. **rule_assets 表沿用 vs 改 schema**：实测 rule_assets 仅 rule_card_json TEXT 一列承载所有版本/触发/绑定字段（database_pg.py:873）；是否够 PPI 用，还是需要把 trigger / version 等抽出为独立列以便索引
3. **KB doc 绑定数量阈值**：PPI 必须绑 ≥1 KB doc 是否合理；其他 vertical 可能不需要 KB（如纯 deterministic）
4. **rule_asset bootstrap from yaml**：yaml 改动后如何更新 rule_assets（覆盖 / 版本化）；rule_assets 表本身**没有**独立 version 列（database_pg.py:873），版本走 rule_card_json.version；是否需要再加独立 version 列以便 unique index
5. **_rule_refs 非 evidence 字段**：retrieve_evidence 中的 `_rule_refs[]` 是否足够清晰；不得把 rule 引用写成 `source_kind="rule_ref"`，避免污染 EvidenceItem v2 source_kind enum
6. **Creator 从 KB 抽取 rule（V0 不支持）**：什么时候启用；是 Phase E 范围还是 Phase G

---

## §8 不在范围

- Creator 从 KB 自动抽取 rule（Phase E / G）
- rule_assets 平台 UI（V0 仅 admin 后台）
- 跨 skill 共享 rule_assets（V0 每 skill 独立绑定）
- rule_assets 版本演进与 rollback
- KB 文档自动更新触发 rule_asset 重抽取
- 临床方人工审核 rule_asset 流程（属于临床合理性层范畴）
