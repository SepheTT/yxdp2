# ClinicalTableBatchWorkflow Contract — graph 拓扑契约

> 状态：**aligned-with-TermsLock-v1（第 18 轮 lint pass，2026-05-09）**
> 日期：2026-05-09
> 来源：第 15 轮 codex review P0-1 — "table_batch graph 拓扑契约缺失，没有可执行主链"
> 依赖：runtime_adapter 注册（Implementation-Order Step 0'）+ LaunchContract v2 + SelectedSkillSnapshot v1
>
> ⚠️ **第 16 轮 reviewer 锁定**：本文档**受 `_TermsLock-v1.md` 约束**。
> - **ingest 顺序**（TermsLock §4）：file_types / mime check 必须在 **graph 外的 router/service 层**完成；ingest_case 不读 launch_contract；正文 §3.1 / §3.4 写 ingest_case 读 launch_contract 描述作废
> - **preload_skill_config 职责**：仅展开 parser_preset / column_mapping，**不重派生** launch_contract（已在 selected_skills_json snapshot 中冻结）
> - **LLM assess / generate_report 不调用**：`runtime_adapter == clinical_table_batch` 时 `_select_skill_path` 走 table_batch 分支，不进 `run_skill_reasoning`、不进 `assess_findings_with_llm`、不进 `generate_report`；仅复用 evidence bind / deterministic guardrail / aggregate / table report 节点。

---

## §1 目的

**实测事实**：当前 `workflow.py:390` `_select_skill_path` dispatch 仅 3 路：
```
artifact / rules_only / platform_then_rules
```

LaunchContract v2 / EvidenceItem v2 都假设 `runtime_adapter=clinical_table_batch` 走第 4 路 `table_batch`，**但当前 workflow 没有这个分支**——契约看似齐了，实际没有可执行主链。

本契约钉死：
- 第 4 路 dispatch 接线方式
- 新增 graph 节点（preload_skill_config / parse_table / extract_table_facts / synth_clinical_facts_for_table / run_prescription_review_engine / generate_table_batch_report）+ route_input_kind conditional edge
- 新增 GraphState 字段
- 节点间 conditional edges 与 blocked 路径
- table_batch 路径如何复用 / 旁路现有主链（复用 retrieve_evidence / bind_evidence / postprocess_findings / aggregate_findings，旁路 assess_findings / generate_report）

---

## §2 v1 现状（实测 workflow.py:321-415）

```
ingest_case → parse_pdf → chunk_and_index → extract_patient_facts
  → extract_clinical_facts_v1 → load_skill_version → ...
  → derive_skill_views
       ├── artifact            → generate_artifact_from_blueprint → finalize
       ├── rules_only          → run_skill_reasoning → retrieve_evidence → bind_evidence
       │                       → assess_findings → postprocess_findings
       │                       → evaluate_catalog_shadow → aggregate_findings
       │                       → generate_report → build_report_inputs
       │                       → compile_chart_qc_report → project_compiler_shadow → finalize
       └── platform_then_rules → run_reasoning_units → run_skill_reasoning → ...同上
```

**v1 隐含约束**：
- ingest_case 假设 PDF；parse_pdf 解析 PDF 文本；extract_patient_facts 从 PDF 抽事实
- derive_skill_views 是 dispatch 唯一前置；前序节点对 runtime_adapter 不感知
- finding 走完整主链：retrieve_evidence → bind_evidence → assess_findings → postprocess_findings → aggregate_findings → generate_report
- generate_report 输出"问题/合理/待完善"（generate_report.py:75）含临床判断语义

---

## §3 v2 拓扑（本契约定义）

### 3.1 完整 graph topology

```
ingest_case
  ↓ [_check_ingest_blocked]
  └─ continue ↓
preload_skill_config  ← 新增（读 SelectedSkillSnapshot v1，写 state.runtime_adapter / launch_contract / preloaded_skill_config）
  ↓
[route_input_kind]    ← 新增 conditional edge（按 runtime_adapter 分流）
  ├── runtime_adapter == "clinical_case"
  │     → parse_pdf → chunk_and_index → extract_patient_facts → extract_clinical_facts_v1 ↓
  └── runtime_adapter == "clinical_table_batch"
        → parse_table → extract_table_facts → synth_clinical_facts_for_table ↓
                                                                                ↓
load_skill_version                                                              ←
  ↓ [_check_skills_blocked]
  └─ continue ↓
（沿用现有 build_document_sections / populate_chart_assets / build_extension_facts）
  ↓
derive_skill_views
  ↓ [_select_skill_path]    ← v2 加第 4 路
  ├── artifact            → generate_artifact_from_blueprint → finalize
  ├── rules_only          → run_skill_reasoning → ...（v1 主链）
  ├── platform_then_rules → run_reasoning_units → run_skill_reasoning → ...
  └── table_batch         → run_prescription_review_engine ← 新增
                              ↓
                          retrieve_evidence  ← 复用主链
                              ↓ [_check_kb_blocked]
                              ↓ continue
                          bind_evidence      ← 复用主链
                              ↓
                          postprocess_findings  ← G2（含 PPI 专属强化，§5.4 EvidenceItem v2）
                              ↓
                          evaluate_catalog_shadow
                              ↓
                          aggregate_findings ← G3（_apply_evidence_gate 沿用，§5.0/5.2 EvidenceItem v2）
                              ↓
                          generate_table_batch_report ← 新增（旁路 generate_report）
                              ↓
                          finalize
```

### 3.2 dispatch 优先级（_select_skill_path 修订）

```python
def _select_skill_path(state):
    # 第 14 轮 P0-3 + 第 15 轮 P0-1：runtime_adapter 优先级最高
    if state.get("runtime_adapter") == "clinical_table_batch":
        return "table_batch"   # ← 新增
    if state.get("blueprint_artifact_present"):
        return "artifact"
    if state.get("has_platform_skills"):
        return "platform_then_rules"
    return "rules_only"
```

**关键约束**：runtime_adapter 检查必须放在 `has_platform_skills` 之前——否则同时是 platform skill + clinical_table_batch 的情况会走错分支。

### 3.3 新增节点契约

| 节点 | 位置 | 输入 GraphState | 输出 GraphState | 失败语义 |
|---|---|---|---|---|
| `preload_skill_config` | `backend/app/graph/nodes/preload_skill_config.py` | `selected_skills` | `runtime_adapter / launch_contract / preloaded_skill_config / product_id` | snapshot 缺字段 → blocked |
| `route_input_kind` | conditional edge function `_select_input_kind` | `runtime_adapter` | dispatch key | 未知 runtime_adapter → blocked |
| `parse_table` | `backend/app/graph/nodes/parse_table.py` | `files[0] / preloaded_skill_config.parser_preset` | `expanded_table_sheet`（含 cell provenance）| xlsx 解析失败 → blocked |
| `extract_table_facts` | `backend/app/graph/nodes/extract_table_facts.py` | `expanded_table_sheet / parser_preset` | `table_patient_facts: list[dict]`（含 6 类归一字段）| patient grouping 失败 → blocked |
| `synth_clinical_facts_for_table` | `backend/app/graph/nodes/synth_clinical_facts_for_table.py` | `table_patient_facts` | `clinical_decision_facts`（兼容下游共用节点；按当前 patient 切片或扩展）| - |
| `run_prescription_review_engine` | `backend/app/graph/nodes/run_prescription_review_engine.py` | `table_patient_facts / preloaded_skill_config / skill_dsl_bundle` | `findings: list[dict]`（每条带 `_evidence_candidates` 含 table_cell entries）| table_patient_facts 空 → blocked |
| `generate_table_batch_report` | `backend/app/graph/nodes/generate_table_batch_report.py` | `findings / table_patient_facts / per_patient_summary` | `table_batch_report`（见 TableBatchReportSchema）| - |

### 3.4 现有节点的 runtime_adapter 兼容修订

| 节点 | 修订 |
|---|---|
| `parse_pdf` | 当 runtime_adapter == clinical_table_batch（不应到达这里，但防御）→ return state；当文件 mime 是 xlsx/xls/csv → return state（让 route_input_kind 已分流） |
| `ingest_case` | REVIEW_TYPE_SET 不变（沿用 ppi_medication_review，第 12 轮 P0-i）；不读 launch_contract、不做 file type / size / count 校验，输入契约统一交给 graph 外 LaunchInputValidator |
| `build_document_sections` / `populate_chart_assets` / `extract_chart_sections` | 当 runtime_adapter == clinical_table_batch → 提前 return state（不走 chart_qc 文档段路径）|
| `derive_skill_views` | 沿用现有；新增 dispatch 第 4 路（§3.2）|
| `retrieve_evidence` | append（不覆盖）`_evidence_candidates`（EvidenceItem v2 §4.2）|
| `bind_evidence` | source_kind 分流 merge（EvidenceItem v2 §4.3）|
| `assess_findings` | clinical_table_batch **必须旁路**；该节点会调用 LLM 并改写 finding_type / recommendation，不符合 V0 "仅规则筛查、待药师复核"口径 |
| `postprocess_findings` | clinical_table_batch 时强化校验（EvidenceItem v2 §5.4）|
| `aggregate_findings._apply_evidence_gate` | 沿用现有分层 gate；通过 evidence_utils 自动接纳 table_cell（EvidenceItem v2 §5.2）|
| `generate_report` | clinical_table_batch 时**不**调用（走 generate_table_batch_report 替代）|

---

## §4 GraphState 字段扩展

| 字段 | 类型 | 来源 | 用途 |
|---|---|---|---|
| `runtime_adapter` | str | preload_skill_config | dispatch / runtime gating |
| `product_id` | str | preload_skill_config | banner / report renderer |
| `launch_contract` | dict | preload_skill_config | runtime gating（needs_kb_docs / uses_legacy_rule_reasoner / needs_rule_assets / accepts_file_types）|
| `preloaded_skill_config` | dict | preload_skill_config | parse_table / extract_table_facts 读 parser_preset |
| `expanded_table_sheet` | dict | parse_table | extract_table_facts 输入（含 cell provenance）|
| `table_patient_facts` | list[dict] | extract_table_facts | run_prescription_review_engine 输入 |
| `per_patient_summary` | dict | run_prescription_review_engine | generate_table_batch_report 输入 |
| `table_batch_report` | dict | generate_table_batch_report | finalize 持久化 |

**约束**：
- 这些字段不写入 review_runs.runtime_options_json（避免与 LaunchContract v2 / SelectedSkillSnapshot v1 冲突）
- preload_skill_config 写入后，下游节点直读 GraphState 顶层字段
- retry/replay 通过 SelectedSkillSnapshot v1 重新冻结这些字段（不做 GraphState 持久化）

---

## §5 conditional edge 与 blocked 路径

### 5.1 _select_input_kind（新增）

```python
def _select_input_kind(state):
    runtime_adapter = state.get("runtime_adapter") or ""
    if runtime_adapter == "clinical_table_batch":
        return "table_batch"
    if runtime_adapter == "clinical_case":
        return "pdf_case"
    # 未知 runtime_adapter → blocked
    state["flags"]["blocked"] = True
    state["errors"].append({
        "node": "route_input_kind",
        "message": f"unknown_runtime_adapter: {runtime_adapter}",
    })
    return "blocked"
```

### 5.2 blocked 节点拓扑

```
preload_skill_config → snapshot 缺字段 → blocked_snapshot → finalize
route_input_kind     → 未知 runtime_adapter → blocked_route → finalize
parse_table          → xlsx 解析失败 → blocked_parse → finalize
extract_table_facts  → patient grouping 失败 → blocked_facts → finalize
run_prescription_review_engine → table_patient_facts 空 → blocked_engine → finalize
```

各 blocked 节点设置 `flags["blocked"]=True` + `errors[]`，跳到 finalize（沿用 v1 模式）。

---

## §6 与三份运行时契约的边界

| 维度 | 本契约 | SelectedSkillSnapshot v1 | LaunchContract v2 | EvidenceItem v2 |
|---|---|---|---|---|
| 关注点 | graph 拓扑 / 节点接线 | run 维度三轴冻结 | publish 维度配置 | evidence 数据流 |
| GraphState 写入 | 是（新增字段）| 通过 _build_workflow_state 派生 | 通过 preload_skill_config 写入 launch_contract | 通过 _evidence_candidates → evidence 写入 |
| 与 generate_report 关系 | clinical_table_batch 旁路 | - | result_surface=table_batch_report | finding 含双源 evidence |

---

## §7 触面清单

### 7.1 写入触面

| # | 文件 | 改动 |
|---|---|---|
| W1 | `backend/app/graph/workflow.py:321-415` | 新增 6 个节点 add_node + dispatch 第 4 路 + 新 conditional edges + blocked nodes |
| W2 | `backend/app/graph/state.py:14-95` | GraphState 加 8 个字段（§4）|
| W3 | `backend/app/graph/nodes/preload_skill_config.py` | 新建 |
| W4 | `backend/app/graph/nodes/parse_table.py` | 新建 |
| W5 | `backend/app/graph/nodes/extract_table_facts.py` | 新建 |
| W6 | `backend/app/graph/nodes/synth_clinical_facts_for_table.py` | 新建 |
| W7 | `backend/app/graph/nodes/run_prescription_review_engine.py` | 新建 |
| W8 | `backend/app/graph/nodes/generate_table_batch_report.py` | 新建 |
| W9 | `backend/app/graph/nodes/parse_pdf.py:21-41` | xlsx mime 跳过；防御 runtime_adapter |
| W10 | `backend/app/graph/nodes/build_document_sections.py` 等 chart_qc 节点 | runtime_adapter == clinical_table_batch → return state |
| W11 | `backend/app/graph/nodes/generate_report.py` 入口 | runtime_adapter == clinical_table_batch → 不调用，由 generate_table_batch_report 替代 |
| W12 | `backend/app/graph/workflow.py:409` bind 后 conditional edge | `clinical_table_batch` 走 `postprocess_findings`，其他路径仍走 `assess_findings` |

### 7.2 测试触面

| # | 文件 | 改动 |
|---|---|---|
| T1 | `backend/tests/contracts/test_workflow_table_batch_topology.py` | 验证：dispatch 第 4 路；preload 写入 GraphState 字段；blocked 路径完整 |
| T2 | `backend/tests/integration/test_table_batch_topology_e2e.py` | synthetic/stub 表格批量端到端：preload → parse_table stub → extract stub → engine stub → retrieve → bind → postprocess → aggregate → generate_table_batch_report stub → finalize；断言未调用 `assess_findings_with_llm`。真实 PPI Excel 验收归 Step 4 PPI parser/engine |
| T3 | `backend/tests/integration/test_chart_qc_unaffected.py` | 现有 chart_qc / NL skill 路径完全不破坏（dispatch 不改路由 / 节点行为一致）|

---

## §8 land 前 reviewer 审查重点

1. **dispatch 优先级**：runtime_adapter 检查放最前是否会破坏现有 has_platform_skills / artifact 路径（需在 PPI table batch 之外的所有现有 skill 上跑 retry 验证）
2. **runtime_adapter 兼容修订**：现有 chart_qc 节点（build_document_sections 等）加 `runtime_adapter == clinical_table_batch → return state` 是否影响 chart_qc 节点本身的 retry / replay
3. **load_skill_version 在 route 之后还是之前**：PoC-1 / 第 8 轮 P0-1 决策的 preload_skill_config 在 route_input_kind 之前；但 load_skill_version 在 route 之后（拓扑保留 v1 顺序）。审查 load_skill_version 是否需要 runtime_adapter 感知（如不需要 chart_qc 资产时跳过）
4. **generate_table_batch_report 不复用 generate_report**：是否真的需要新建节点（vs 让 generate_report 按 runtime_adapter 分流输出）。建议新建——report schema 完全不同（TableBatchReportSchema）
5. **conditional edge 的 typing**：route_input_kind 是 conditional edge function 还是 add_node？建议 conditional edge function（preload_skill_config 后直接分流，不增加节点数）
6. **GraphState 字段持久化**：preloaded_skill_config / table_patient_facts 等是否会导致 state 序列化体积爆炸（1000+ 行 Excel 转 dict 后多大）
7. **per_patient_summary 与 findings 的关系**：generate_table_batch_report 输入是否需要按 patient 重新 group findings（finding 是 run 级，summary 是 patient 级）

---

## §9 不在范围

- TableBatchReport schema 内部字段定义 → 见 `TableBatchReportSchema.md`
- engine 内部逻辑（五维规则、DDI、归一）→ 见 `tasks/skill-platform-capability-ppi-creator-ui-plan-v3-2026-05-08.md` §5.6
- parse_table 内部算法（合并单元格还原 / 多行表头）→ 见 v3 plan §5.3 + PoC-2
- runtime_adapter 注册到系统 allowlist → Implementation-Order Step 0
