# 结构化 Findings 与平台上下文修复计划（v6-final）

## Context
reasoning_unit 链路已跑通，但结果页面多处问题导致审查结论无价值。经五轮评审迭代完成。

## 范围
- 结构化 findings 的数据契约、展示、导出
- 平台上下文丰富
- **不含** platform_document_outputs → 后续单独立项

---

## Phase 0：Finding Contract vNext

### trigger_conditions 三格式兼容矩阵

| 格式 | 来源 | 示例 |
|------|------|------|
| `dict` | run_skill_reasoning | `{"title":"xxx","target_medications":["阿司匹林"],"dedupe_key":"..."}` |
| `list[str]` | legacy | `["条件=xxx","目标用药=阿司匹林"]` |
| `list[dict]` | **新** run_reasoning_units | `[{"checkpoint_id":"1.1","check":"患者是否...","severity":"严重不合理"}]` |

**持久化**：`trigger_conditions_json` TEXT 列（JSON），三格式兼容，不 backfill。

**Schema**：
- `reviews.py` FindingItem/AggregatedFindingItem：`Optional[Union[Dict[str, Any], List[Union[str, Dict[str, Any]]]]]`
- `api.ts`：`Record<string, unknown> | Array<string | Record<string, unknown>>`

### reasoning_path 结构化（复用已有标记）

`_parse_reasoning_sections()` 和前端 `formatReasoningBlocks()` 已支持分段标记。LLM 输出使用这些标记，不新增。

### 放弃 _case_quote 独立字段

病历引用嵌入 `reasoning_path` 的 `病历具体情况：` 标记段。已有完整闭环。

### evidence_queries 保持独立

- LLM `kb_query_hints` → `evidence_queries`。fallback 从 trigger_conditions 提词。
- 病历引用不填入 evidence_queries。

### dedupe 策略

- 顶层 `dedupe_key = f"{unit_name}::{checkpoint_id}"`。
- 优先级：`f.dedupe_key > trigger.dedupe_key > trigger[0].checkpoint_id > f.rule_id`。
- list[dict] merge 规则：仅 dedupe，不合并 trigger_conditions 内部。recommendation 按现有规则追加。

### Findings Truth Source 统一策略

**已有收口**：`_get_reporting_counts()` 和 `_derive_clinical_outcome()` 已统一优先 `aggregated_findings_json`，fallback 到 `detail["findings"]`（review_service.py 行456-511）。`_build_doctor_report()` 同样优先 aggregated_findings_json（行577-588）。

**本次需对齐**：`export_review_markdown()` 当前直接读 `detail.get("findings")`（行2007），未优先聚合快照。修改为复用 `_build_doctor_report()` 的 truth source 逻辑，或直接消费 doctor_report.items 输出。

**聚合快照缺失时的统一 fallback**：所有 consumer 使用同一 dedupe 函数（即 `_build_doctor_report()` 行599-645 的 dedupe+merge 逻辑），不各自实现。export_review_markdown 改为消费 `_build_doctor_report()` 的产出（doctor_items），而非自己再做一遍 findings 遍历。

### Consumer 清单

| Consumer | 文件 | 需适配 | 说明 |
|----------|------|--------|------|
| review detail API | review_service.py | 是 | _finding_problem_title, _split_trigger_items |
| clinical_outcome | review_service.py `_derive_clinical_outcome()` | 否 | 已通过 _get_reporting_counts 统一 truth source |
| doctor_report 主路径 | review_service.py `_build_doctor_report()` 行662+ | 是 | 调用 _finding_problem_title |
| doctor_report fallback | review_service.py `_build_doctor_report()` 行599-608 | 是 | dedupe_key 读取兼容 |
| **export markdown** | review_service.py `export_review_markdown()` | **是** | 改为消费 doctor_report items，标题用 problem 字段 |
| retrieve_evidence（真实+mock） | retrieve_evidence.py | 是 | trigger_conds 提词 |
| aggregate_findings | aggregate_findings.py | 是 | _get_dedupe_key |
| postprocess_findings | finding_postprocess.py | 否 | 已核实 |
| 前端 formatTriggerConditions | page.tsx | 是 | list[dict] 渲染 |
| 前端 EvidenceTableBlock | page.tsx | 是 | 分离 case/kb、去截断 |

### PlatformContext v2 Contract

**维度策略**：保留 review_type 维度（与现有结构一致），不做扁平化合并。前端按 review_type 分组展示。理由：避免多技能 run 时信息混淆和来源丢失。

| 字段 | 位置 | 类型 | 上限 | 截断 |
|------|------|------|------|------|
| section_names | document_sections[review_type] | `{section_type, instance_name}[]` | 30/review_type | 无 |
| not_identified | document_sections[review_type] | `string[]` | 20/review_type | 无 |
| medications | patient_facts_summary（全局） | `string[]` | 20 | 无 |
| diagnoses | patient_facts_summary（全局） | `string[]` | 10 | 每条≤60字 |
| allergies | patient_facts_summary（全局） | `string[]` | 10 | 每条≤40字 |
| fields | extension_facts[review_type][ext_id] | `Record<string,string>` | 10/ext | 值≤100字 |

注：medications/diagnoses/allergies 是患者级（全局），section_names/not_identified/extension_facts 是 review_type 级。前端如果只有一个 review_type 则不显示分组标题。

---

## Phase 1：Schema + 兼容层

### 1.1 后端 Schema
**`backend/app/schemas/reviews.py`** — trigger_conditions 类型放宽

### 1.2 review_service 兼容函数
**`backend/app/services/review_service.py`**

- `_finding_problem_title()`：list[dict] 分支提取 check 文本
- `_extract_medication_name()`：不改语义，list[dict] fall through
- `_split_trigger_items()`：list[dict] 分支提取 checkpoint_id + check

### 1.3 export_review_markdown 重构
**`backend/app/services/review_service.py`**

改为消费 `_build_doctor_report()` 输出的 doctor_items，每个 item 已有 `problem`、`reason`、`recommendation`、`case_evidence`、`kb_evidence` 字段。这样：
- 标题使用 `item.problem`（已通过 _finding_problem_title 修复）
- reasoning 使用 `item.reason` / `item.plain_reason`
- 证据使用 `item.case_evidence` + `item.kb_evidence`
- truth source 与 doctor_report 完全一致

### 1.4 doctor_report fallback 聚合兼容
**`backend/app/services/review_service.py`** `_build_doctor_report()` 行599-608

dedupe_key 提取：`f.dedupe_key > tc.dedupe_key(dict) > tc[0].checkpoint_id(list[dict]) > f.rule_id`

### 1.5 retrieve_evidence 兼容（真实 + mock）
**`backend/app/graph/nodes/retrieve_evidence.py`**

`_retrieve_for_finding()` 和 `_select_mock_case_hits()` 统一 trigger_conds 提词：
```python
if isinstance(trigger_conds, dict):
    trigger_conds = [str(v) for v in trigger_conds.values() if v]
elif isinstance(trigger_conds, list) and trigger_conds and isinstance(trigger_conds[0], dict):
    trigger_conds = [str(item.get("check") or item.get("checkpoint_id") or "") for item in trigger_conds if isinstance(item, dict)]
else:
    trigger_conds = [str(item) for item in trigger_conds]
```

### 1.6 aggregate_findings dedupe 兼容
**`backend/app/graph/nodes/aggregate_findings.py`** — `_get_dedupe_key()` 增加顶层优先

### 1.7 前端 TS 类型 + formatTriggerConditions
**`frontend/src/lib/api.ts`** + **`page.tsx`** list[dict] 渲染分支

---

## Phase 2：Runtime Source

**`backend/app/graph/nodes/run_reasoning_units.py`**

### 2.1 扩展 LLM 输出要求（`_assemble_prompt`）
- `reasoning`：含结构化标记（结论/人话解释/判定依据/病历具体情况）
- `recommendation`：处理建议
- `kb_query_hints`：检索关键词（fail 场景鼓励产出）
- 移除旧 50 字限制

### 2.2 修复 `_parse_review_response`
- 增加 checkpoints 参数，构建 lookup
- trigger_conditions 填充 check + severity
- reasoning_path ← LLM reasoning
- evidence_queries ← kb_query_hints
- dedupe_key ← `{unit_name}::{checkpoint_id}`

---

## Phase 3：PlatformContext 丰富

### 3.1 `_build_platform_context()` 函数
**`backend/app/graph/nodes/finalize_run.py`** — 仅改此函数

**字段来源（遍历 doc_sections_bundle 和 extension_facts 的每个 review_type）**：

文书分段（per review_type）：
```python
for review_type, bundle in doc_sections_bundle.items():
    scan = bundle.get("scan_summary") or {}
    section_names = [{"section_type": str(s.get("section_type","")), "instance_name": str(s.get("instance_name",""))} for s in (scan.get("sections") or []) if isinstance(s, dict)][:30]
    not_identified = [str(s) for s in (scan.get("not_identified_in_file") or [])][:20]
    context["document_sections"][review_type]["section_names"] = section_names
    context["document_sections"][review_type]["not_identified"] = not_identified
```

患者事实（全局，复用现有 fallback 链）：
```python
meds_raw = patient_facts.get("medications") or patient_facts.get("document_profile", {}).get("medication_names") or []
medications = [str(m.get("drug_name","") if isinstance(m, dict) else m)[:60] for m in meds_raw][:20]
diagnoses = [str(d.get("name","") if isinstance(d, dict) else d)[:60] for d in (patient_facts.get("diagnoses") or [])][:10]
allergy_raw = patient_facts.get("known_allergies") or patient_facts.get("allergies") or []
allergies = [str(a)[:40] for a in (allergy_raw if isinstance(allergy_raw, list) else [])][:10]
```

扩展事实（per review_type per ext_id）：
```python
for review_type, facts in extension_facts.items():
    for ext_id, ext_fields in facts.items():
        fields = {k: str(v)[:100] for k, v in (list(ext_fields.items())[:10] if isinstance(ext_fields, dict) else []) if not str(k).startswith("_")}
        ext_summary[review_type][ext_id]["fields"] = fields
```

### 3.2 前端类型 + 组件
**`frontend/src/lib/api.ts`** — PlatformContext 类型新增字段
**`frontend/src/components/review-detail/PlatformContextSection.tsx`**：
- 按 review_type 分组（单 review_type 时不显示分组标题）
- 文书分段：已识别文书名 + 缺失文书标记
- 患者事实：药物、诊断、过敏
- 扩展事实：字段名+值

---

## Phase 4：Frontend Consumer 修复

**`frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`**

- 证据分离：case inline + kb 在证据表格
- 证据表格去截断
- 标签：needs_plan → "待核验"，insufficient tooltip

---

## 实施顺序

1. Phase 1 → 2. Phase 2 → 3. Phase 3 → 4. Phase 4

## 验证矩阵

| 场景 | 验证方式 |
|------|----------|
| 历史 review（dict/string[]/list[dict]） | **单测 fixture** — _finding_problem_title, _split_trigger_items, _extract_medication_name |
| aggregate_findings dedupe | **单测** — dedupe_key 优先级 |
| retrieve_evidence 提词（真实+mock） | **单测** — list[dict] → check 文本 |
| **export markdown** | **单测** — 消费 doctor_items，标题/触发条件/reasoning 正确 |
| **doctor_report 主路径+fallback** | **单测 fixture** — problem/reason/dedupe |
| **历史 review e2e** | **集成测试 fixture** — API detail → 三格式渲染 + 导出 |
| **PlatformContextSection** | **前端组件 fixture 测试** — 渲染 snapshot 覆盖空/单/多 review_type |
| 新跑脑卒中 skill | 手工 |
| 前端 trigger_conditions | 页面检查三格式 |

## 最小上线观测

- 日志：trigger_conditions 格式分布统计（per run，INFO 级别）
- 日志：aggregated_findings_json 缺失率（_build_doctor_report fallback 命中时 WARNING）
- 日志：export_review_markdown 异常计数

## 回滚方案

同一 PR。Phase 1 additive 分支，Phase 2 只影响新 review，Phase 3/4 前端展示。最坏 revert 整个 PR。

## 后续任务
- summary/education 型结果（platform_document_outputs）的 review detail 展示 → 后续单独立项
