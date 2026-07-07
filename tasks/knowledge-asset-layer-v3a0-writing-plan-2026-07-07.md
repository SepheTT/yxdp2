# 知识资产层 v3a-0 writing-plan：文档资产薄链路 + 规则/RAG 分流承重针

- 日期：2026-07-07
- 状态：draft for review
- 上游方案：`tasks/knowledge-asset-layer-post-v1a-literature-usage-plan-v3-2026-07-06.md` v3.3
- 代码基线：`main`，v1a asset-mode 已合并，核心提交 `b8549160 fix(asset-v1a): close review gaps`

## 1. 目标

v3a-0 只验证一件事：

```text
少量指南/说明书/本院规则样本
  -> fixture 级 knowledge item
  -> 按用途分流
  -> PPI skill 能实际消费
```

必须同时打通三条薄链路：

1. DDI hard-rule：知识 item -> `ddi_catalog.interacting_drugs` -> PPI engine 命中 -> finding + evidence。
2. Conditional routing：条件知识 -> `required_facts` 检查 -> hard-rule 或 checklist/RAG/insufficient_info/fact_gap。
3. Source/RAG：非规则知识 -> 复用现有检索栈 -> skill/chat 可检索 -> 回到原文 `source_ref`。

v3a-0 不是完整知识资产平台；它是进入 v3a-1 前的工程证明。

## 2. 非目标

v3a-0 明确不做：

- 不新增永久 DDL。
- 不建 `knowledge_items / evidence_capsules` 正式表。
- 不导入 Claude 497 项全量。
- 不建 capability registry 产品化版本。
- 不建审核 UI。
- 不新增病历/诊断/检验抽取器。
- 不建设通用 ICD-10/LOINC 映射库。
- 不建设新的 projection 索引面；source/RAG 针复用现有 pg/qdrant 检索链路。

任何实现任务如果需要跨过这些边界，必须停下报告，而不是顺手扩大范围。

## 3. 当前代码事实

v3a-0 要复用现有代码路径，不重新发明 runtime。

已存在的 hard-rule 接线：

- `load_skill_version` 已把 `asset_source_mode` 写入 `skill_meta_bundle`：`backend/app/graph/nodes/load_skill_version.py:814-823`。
- `run_prescription_review_engine` 在 asset mode 下加载发布资产：`backend/app/graph/nodes/run_prescription_review_engine.py:46-81`。
- `asset_loader` 通过 `skill_kb_bindings.binding_role='asset'` 找绑定的 `rule_collections`：`backend/app/skills_runtime/prescription_review_engine/asset_loader.py:64-78`。
- `asset_loader` 要求 collection published、signed、content_hash 匹配、字典完整：`backend/app/skills_runtime/prescription_review_engine/asset_loader.py:115-157`。
- `run_ppi_rule_engine` 在存在 `state.asset_rule_source` 时优先使用资产中的 rules/dictionaries：`backend/app/skills_runtime/prescription_review_engine/engine.py:1894-1907`。

已存在的 reference/RAG 隔离：

- 普通 reference 检索只看 `binding_role IS NULL OR binding_role='reference'`：`backend/app/services/library_access_service.py:141-178`。
- asset 身份文档通过 `binding_role='asset'` 单独解析，不进入普通 reference：`backend/app/services/library_access_service.py:181-220`。
- tool runtime 的 `search_skill_kb` 也只暴露 reference 绑定：`backend/app/services/tool_runtime/search_skill_kb_tool.py:90-130`。

结果形态已有部分基础，但 v3a-0 必须盘点确认：

- PPI prescription engine 当前 hard finding 路径只产 `finding_type="issue"`；`needs_plan / insufficient / insufficient_info / to_verify / ok` 等形态分散在 review/aggregate/export 或其它 skill 路径。
- checklist 在 facts contract / document runtime / chart QC 路径中已有概念，但 PPI deterministic engine 目前不能预设能落 checklist/candidate/fact_gap，必须由 v3a-0 盘点并把缺口列为 v3a-1 前置接线。

## 4. v3a-0 产物

实现后应新增或更新以下 reviewable artifacts：

```text
tasks/knowledge-asset-v3a0-fixtures/
  source_docs.json
  knowledge_items.json
  ppi_consumer_facts_inventory.json
  ppi_result_inventory.json
  expected_outputs.json

tasks/knowledge-asset-v3a0-pilot-report-2026-07-07.md
```

实现代码建议集中在 pilot/fixture 层：

```text
backend/app/services/knowledge_asset_v3a0.py
scripts/knowledge_asset_v3a0_pilot.py
backend/tests/unit/test_knowledge_asset_v3a0_schema.py
backend/tests/unit/test_knowledge_asset_v3a0_routing.py
backend/tests/unit/test_knowledge_asset_v3a0_ddi_projection.py
backend/tests/unit/test_knowledge_asset_v3a0_source_rag.py
```

如果 review 后认为不应放入 `backend/app/services/`，可以改成 `scripts/` 内部模块；但测试必须能覆盖核心逻辑。

## 5. Fixture Schema

### 5.1 source_docs.json

至少 3 类文档样本：

```json
[
  {
    "source_doc_id": "ppi_consensus_fixture",
    "source_doc_type": "review_consensus",
    "title": "质子泵抑制剂审方规则专家共识",
    "source_kind": "fixture",
    "notes": "只用于 v3a-0 少量样本，不代表全量导入"
  },
  {
    "source_doc_id": "ppi_label_fixture",
    "source_doc_type": "drug_label",
    "title": "PPI/相关药品说明书样本",
    "source_kind": "fixture"
  },
  {
    "source_doc_id": "hospital_policy_fixture",
    "source_doc_type": "local_policy",
    "title": "本院/医保规则样本",
    "source_kind": "fixture"
  }
]
```

### 5.2 knowledge_items.json

至少包含：

1. `ddi` hard-rule item：PPI + 氯吡格雷。
2. `conditional_indication` item：需要诊断/出血/高危因素等当前 PPI 表格 facts 不一定具备的条件。
3. `recommendation` 或 `evidence_summary` item：长期 PPI 风险/必要性评估。
4. `definition` item：例如高危因素或证据等级定义。

`condition_expression.signals[]` 最小结构：

```json
{
  "fact_ref": "prescriptions.normalized_drug_names",
  "op": "exists|contains|equals|in|unsupported",
  "value": "string|number|boolean|array|null",
  "normalized_ref": "drug_id|condition_id|lab_id|population_id|null",
  "negate": false
}
```

v3a-0 只实现 `exists / contains / equals / in / unsupported`。`gt/gte/lt/lte/between/regex` 只允许作为 schema 值出现，遇到时必须路由到 `unsupported` 或 gap，不得 hard-rule。

因此，数值/阈值型条件在 v3a-0 结构性走 gap，例如 `eGFR < 30`、`疗程 > 14 天`、`血镁低于阈值`。这些不是 v3a-0 漏做，而是后续 dose/lab/condition evaluator 的专项能力。

### 5.3 source_ref 约束

每条 fixture item 必须有退化 Evidence Capsule：

```json
{
  "doc_id": "ppi_label_fixture",
  "source_chunk_id": "fixture_chunk_001",
  "page_no": 1,
  "section": "药物相互作用",
  "quote_text": "原文短摘录",
  "quote_hash": "sha256..."
}
```

缺 `quote_text` 或 `quote_hash` 的 item 可以进入 fixture，但必须被标记为不能 hard-rule。

## 6. 实现任务

### Task 0：baseline 与范围保护

动作：

- 确认当前分支、工作区状态。
- 记录现有未跟踪文件，不清理、不改动无关文件。
- 跑最小相关现有测试或至少记录不能跑的原因。

建议命令：

```bash
git status --short --branch
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest backend.tests.unit.test_asset_v1a_engine_mode -v
```

如果测试名不存在，先用 `rg "asset.*v1a|asset_source_mode|load_published_asset"` 在 `backend/tests` 中找现有 asset-mode 测试，不猜。

停机条件：

- 当前 PPI asset-mode 已有测试红且不是已知 pre-existing。
- 找不到任何可验证 asset-mode 路径。

### Task 1：PPI facts/result inventory

目标：

生成 `ppi_consumer_facts_inventory.json` 和 `ppi_result_inventory.json`。

要盘点：

- PPI deterministic engine 当前实际消费哪些输入字段。
- DDI/dose/admin 当前分别需要哪些 prescription fields。
- 当前结果 schema 是否能表达：
  - `hard_finding`
  - `candidate_finding`
  - `checklist`
  - `insufficient_info`
  - `fact_gap`

实现建议：

- 静态读取 engine/table parser 关键字段，人工整理成 fixture JSON。
- 不把 inventory 自动扫描做复杂；v3a-0 只要求可审计、可复核。

验收：

- inventory 明确列出“可用于 hard-rule 的 facts”和“缺失 facts”。
- 如果结果侧不能表达 checklist/candidate/fact_gap，报告中必须写成 v3a-1 前置接线任务，不能假绿。

### Task 2：fixture schema validator

目标：

实现纯函数校验 fixture：

```python
validate_knowledge_item_fixture(item) -> ValidationResult
```

至少校验：

- `item_type` 在允许枚举中。
- `usage_tags` 非空。
- hard-rule item 必须有完整 `source_refs`。
- DDI hard-rule 必须能生成 engine `drug` 字段。
- `condition_expression.signals[].fact_ref` 必须非空。
- 未支持 `op` 只能进入 `unsupported/gap`，不能 validator。

验收：

- 单测覆盖合法 DDI、缺 `drug` DDI、缺 source_ref、unsupported signal op。

### Task 3：DDI hard-rule needle

目标：

把 1 条 DDI item 投影成现有 PPI engine 可读的资产输入。

实现路径：

1. 从 fixture item 生成：
   - rule card
   - `clinical_dictionaries_json.ddi_catalog.interacting_drugs[]`
2. 用 `state["asset_rule_source"]` 直接调用 `run_ppi_rule_engine` 做纯 engine 测试。
3. 必须做 DB-backed smoke：临时创建 signed/published test collection + asset binding，走 `run_prescription_review_engine` 的 asset loader 路径。

DB-backed smoke 的硬约束：

- 使用全新/隔离 `skill_id`，确保该 skill 只有一个 `binding_role='asset'` 绑定；`asset_loader` 要求 exactly one asset binding，复用已有 PPI skill 会因已有资产绑定导致失败。
- 测试 collection 的 `clinical_dictionaries_json` 必须包含 engine 要求的全部 clinical dictionary keys；DDI-only 样本也要用 builtin 字典补齐其余键。
- collection 的 `content_hash` 必须用 `compute_asset_content_hash(rules, dictionaries)` 对最终 rules/dictionaries 重算并写回。
- collection 必须是 `published`、有 `signed_by/signed_at`，且 `stale` 不阻断加载但应作为 warning 被记录。

必须验证：

- DDI entry 包含 engine 实读字段 `drug / aliases / anchor_ppis / applies_class_wide / severity / mechanism / ppi_management / monitoring`。
- 处方含 PPI + 氯吡格雷时命中 `ddi_pair_in_catalog`。
- finding evidence 能回到 fixture `source_ref`。
- 缺 `drug` 时测试失败。
- DB-backed smoke 必须穿过 `asset_loader` 并命中 engine。

停机条件：

- DDI 无法被现有 engine 命中。
- 命中但 evidence/source_ref 丢失。
- DB-backed asset loader 路径未跑通。

### Task 4：conditional routing needle

目标：

验证条件知识不会因为缺运行事实而误 hard-rule。

实现：

```python
route_item_for_consumer(item, consumer_facts_inventory) -> RouteDecision
```

示例输出：

```json
{
  "item_id": "ppi_conditional_gastritis_fixture",
  "route": "checklist",
  "missing_required_facts": ["patient.diagnoses", "gi_bleeding_history"],
  "hard_rule_allowed": false,
  "fact_gap": true
}
```

验收：

- required_facts 被 inventory 覆盖时，可路由到 candidate/validator draft。
- required_facts 未覆盖时，只能路由到 `checklist / structured_rag / insufficient_info / fact_gap`。
- unsupported signal op 进入 gap。
- 不新增任何病例事实抽取逻辑。

### Task 5：source/RAG needle

目标：

验证非规则知识能作为 RAG 使用，并回到原文证据。

实现边界：

- 复用现有 pg/qdrant 检索或 `search_skill_kb` 能力。
- v3a-0 不新建 `knowledge_projections` 表，不新建索引面。
- 可以生成临时 searchable fixture doc 或 fixture search payload。

验收：

- 3-5 条 definition/recommendation/evidence_summary 可被检索。
- 每个 hit 包含 `doc_id/source_chunk_id/page_no/quote_text/quote_hash` 中足够的 source_ref 信息。
- 如果本地检索栈不可用，必须输出“未跑 DB/RAG smoke”的明确原因，并保留纯 fixture 单测；不能声称已完成 RAG 针。

### Task 6：pilot report

生成：

```text
tasks/knowledge-asset-v3a0-pilot-report-2026-07-07.md
```

报告必须包含：

- 3 类样本文档清单。
- fixture item 清单与分类。
- PPI consumer facts inventory。
- PPI result inventory。
- DDI hard-rule 运行结果。
- conditional routing 运行结果。
- source/RAG 运行结果。
- hard-rule / RAG / checklist / fact_gap 数量。
- v3a-1 是否允许开始的结论。

## 7. 测试门

最低测试集合：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_asset_v3a0_schema \
  backend.tests.unit.test_knowledge_asset_v3a0_routing \
  backend.tests.unit.test_knowledge_asset_v3a0_ddi_projection \
  -v
```

DB-backed DDI smoke 是必跑测试；source/RAG DB smoke 如本地检索栈可用也应运行：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.integration.test_knowledge_asset_v3a0_ddi_db_smoke \
  backend.tests.integration.test_knowledge_asset_v3a0_source_rag \
  -v
```

硬门：

- DDI hard-rule 测试必须真命中 engine。
- DDI DB-backed smoke 必须穿过 asset_loader；未跑通不得 Go。
- 缺 source_ref 不得 hard-rule。
- 缺 required_facts 不得 hard-rule。
- source/RAG hit 不得丢 source_ref。
- v1a asset-mode golden 不得回归。

## 8. Review Checklist

review 时请重点看：

- 是否仍保持无 DDL、无 UI、无全量 497 导入。
- 是否真的复用现有 asset-mode engine 和 reference 检索，而不是另起 runtime。
- DDI projection 字段是否与 engine 实读字段一致。
- `condition_expression.signals[]` 是否足以支撑 v3a-0，不会假装支持复杂条件。
- checklist/candidate/insufficient/fact_gap 是否先盘点结果 schema，而不是假设 UI/runtime 已支持。
- source/RAG 针是否只复用现有检索栈，没有提前做 v3c projection 工程。
- pilot report 是否能作为 v3a-1 go/no-go 依据。

## 9. Go / No-Go

v3a-0 通过后，才允许写 v3a-1 plan。

Go 条件：

- 三条薄链路均有证据。
- pilot report 明确列出可 hard-rule、可 RAG、可 checklist、fact_gap 的样本。
- 没有破坏 v1a asset-mode。
- 没有新增病历事实抽取或通用归一工程。

No-Go 条件：

- DDI 不能进 engine 或 evidence 丢失。
- 条件知识缺事实时仍可能 hard-rule。
- RAG hit 不能回到原文。
- DB 资产加载路径未被 fixture 跑通。
- 结果 schema 无法承载 checklist/fact_gap 且 plan 未把它列为 v3a-1 前置接线。
- 任何任务需要新增正式 DDL/UI/registry 才能继续。
