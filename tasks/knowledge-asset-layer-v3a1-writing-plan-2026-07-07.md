# 知识资产层 v3a-1 writing-plan：Evidence Capsule + Knowledge Item MVP

- 日期：2026-07-07
- 状态：draft for review
- 前置提交：`31a43371 feat: add knowledge asset v3a0 pilot`
- 上游方案：`tasks/knowledge-asset-layer-post-v1a-literature-usage-plan-v3-2026-07-06.md`
- 前置证明：`tasks/knowledge-asset-v3a0-pilot-report-2026-07-07.md`

## 1. 目标

v3a-1 只把 v3a-0 已验证的最小知识模型落成正式 DB staging 层：

```text
source_ref / quote_hash
  -> evidence_capsules
  -> knowledge_items
  -> routing / capability_match / report
  -> DDI executable subset 从 DB item 再投影到现有 PPI engine smoke
```

它不是完整知识资产平台，也不是开始让院内 runtime 直接消费所有知识条目。

## 2. 非目标

v3a-1 明确不做：

- 不建审核工作台 UI；先用 DB 行 + JSON/Markdown reviewer report。
- 不建 `knowledge_projections` 或新的检索索引面。
- 不建正式 `knowledge_consumption_bindings`。
- 不把 Claude 497 项真导入 DB；v3a-1 只做结构 dry-run 探测报告，真导入拆到 v3a-1b。
- 不建设通用 ICD-10/LOINC 词典或病历事实抽取器。
- 不把 Claude 497 项导入 `rule_assets`。
- 不把所有指南/共识内容强行转成 executable rule。
- 不把 source/RAG projection 当真相源。
- 不改变 v1a `rule_collections / rule_assets / asset_loader` 的 runtime 语义。

任何任务需要越过这些边界，先停下报告。

## 3. 当前代码事实

必须复用的事实：

- v3a-0 已验证 `max_execution_class` 四值：`executable / support_only / conflict_pending / archival_only`，见 `backend/app/services/knowledge_asset_v3a0.py`。
- v3a-0 的 source/RAG 候选已用同一 `quote_hash()` 复验 `quote_text`，不能降级成前缀检查。
- v1a 可执行资产仍由 `rule_collections / rule_assets` 承载；`asset_loader` 会检查 signed/published、完整 clinical dictionaries、content hash。
- 现有 `database_pg.py` 表定义使用 SQLAlchemy `Table(...)` + `init_pg_tables()` expand-only `ALTER TABLE / CREATE TABLE IF NOT EXISTS` 风格；v3a-1 必须沿用。
- `rule_collections` 已有 `status/version/content_hash/signed_by/signed_at/stale/clinical_dictionaries_json`；knowledge collection 的治理字段要与它兼容，但不能引入第二次人工签核。

## 4. 产物

建议新增：

```text
backend/app/services/knowledge_item_service.py
backend/app/services/knowledge_item_import_service.py
backend/app/services/knowledge_item_routing_service.py
backend/app/services/knowledge_item_report_service.py

scripts/knowledge_asset_v3a1_import.py

backend/tests/unit/test_knowledge_item_ddl.py
backend/tests/unit/test_knowledge_item_import_service.py
backend/tests/unit/test_knowledge_item_routing_service.py
backend/tests/unit/test_knowledge_item_ddi_projection_from_db.py
backend/tests/unit/test_knowledge_item_stale_propagation.py

tasks/knowledge-asset-v3a1-import-report-2026-07-07.{json,md}
```

v3a-0 的 `backend/app/services/knowledge_asset_v3a0.py` 暂时保留为 pilot 证据，不在 v3a-1 继续扩写。v3a-1 可以复用其中的常量/fixture 逻辑，但正式服务必须有自己的命名边界。

## 5. 最小 DDL

只新增 3 张表，不新增 projection/binding/link 表。

### 5.1 knowledge_item_collections

```text
collection_id                 pk
collection_name               not null
domain                        not null default 'pharmacy'
knowledge_scope               not null default 'ppi_medication_review'
source_batch_id
source_summary_json
status                        draft|in_review|signed|archived
version
content_hash                  canonical hash of capsules + items
signed_by
signed_at
stale                         bool default false
owner_user_id                 not null default system
created_at
updated_at
```

原则：

- v3a-1 最高只到 `signed`。不引入 `published`，避免和 `rule_collections.published` 的 runtime 可消费语义混淆；等真有知识 collection 消费者时再扩状态。
- `content_hash` 不包含 `signed_by/signed_at/created_at/updated_at/review_note` 等审核元数据。
- 如果 capsule quote、item claim、normalized payload、required facts、routing 或 source refs 改变，collection 必须 stale 或重算签核 hash。

### 5.2 evidence_capsules

```text
capsule_id                    pk
collection_id                 fk knowledge_item_collections
source_doc_id                 not null
source_doc_type               review_consensus|drug_label|local_policy|guideline|study|other
source_title
page_no
section
source_chunk_id
quote_text                    not null
quote_hash                    not null, must equal quote_hash(quote_text)
evidence_grade
detected_topics_json
extraction_status             ok|needs_review|rejected
review_status                 pending|approved|rejected|needs_revision
quality_flags_json
created_at
updated_at
```

v3a-1 允许退化 capsule，但不允许无 `quote_text/quote_hash` 的 capsule 伪装为可发布证据。

### 5.3 knowledge_items

```text
item_id                       pk
collection_id                 fk knowledge_item_collections
source_doc_id
domain                        not null default 'pharmacy'
knowledge_scope               not null default 'ppi_medication_review'
source_doc_type
evidence_capsule_ids_json     ordered capsule refs
item_type                     ddi|dose|admin|conditional_indication|recommendation|evidence_summary|definition|policy_constraint|other
subject_json                  normalized ids + unresolved terms
claim_text                    not null
normalized_payload_json
applicability_json
condition_expression_json
required_facts_json
evidence_grade
alert_level
source_refs_json              derived snapshot from capsules
source_refs_hash
item_hash                     canonical hash of behavior/evidence fields
max_execution_class           executable|support_only|conflict_pending|archival_only
usage_tags_json
runtime_projection_json
capability_match_json
intended_consumers_json
review_status                 pending|approved|rejected|needs_revision
quality_flags_json
normalization_status          complete|partial|unresolved
stale                         bool default false
created_at
updated_at
```

硬约束：

- `max_execution_class='executable'` 必须有完整 source refs、引用 capsules 全部 `review_status='approved'`、非 stale、无 unresolved required subject、无 conflict_pending。
- item 不能 `review_status='approved'` 或 `max_execution_class='executable'`，如果任一引用 capsule 不是 `approved`；pending/rejected/needs_revision capsule 都不能支撑 approved/executable item。
- `usage_tags` 可以包含 `validator / structured_rag / checklist / definition / human_review / capability_gap`。
- `source_refs_json` 是 capsule 派生快照；source of truth 是 `evidence_capsules`。

## 6. Canonical Hash 与 Stale 规则

统一三层知识 hash：

```text
quote_hash = quote_hash(quote_text)
item_hash = canonical_json(behavior fields + source_refs snapshot)
knowledge_collection.content_hash = canonical_json(sorted capsules + sorted items)
```

DDI smoke 会临时生成 v1a `rule_collections` asset。它的 hash 与知识层 hash 是两个不同概念：

```text
knowledge_collection.content_hash = capsules/items 的知识层签核 hash
rule_collections.content_hash = compute_asset_content_hash(rules, dictionaries)
```

v3a-1 的 DDI smoke 必须复用 v1a `compute_asset_content_hash(rules, dictionaries)`，并使用完整 14-key builtin clinical dictionaries 补齐非 DDI 字典；不得把 knowledge collection hash 写入 `rule_collections.content_hash`，也不得为了过测放松 `asset_loader`。

v3a-1 必须实现：

- capsule quote 订正：重算 `quote_hash`，引用它的 `knowledge_items.stale=true`，collection `stale=true`。
- item 行为字段变化：重算 `item_hash`，collection `stale=true`。
- capsule `review_status != 'approved'`：引用它的 item 不能 approved/executable，routing 必须 fail-closed。
- DDI validator projection 只允许使用未 stale、approved、hash 匹配的 executable item，且引用 capsules 全部 approved。
- hash mismatch 不得降级成 warning 后继续 publish。

## 7. 最小归一契约

v3a-1 只定义知识侧 subject 的容器和状态，不建设通用词典。

```json
{
  "drug_ids": [],
  "drug_class_ids": [],
  "condition_ids": [],
  "lab_ids": [],
  "population_ids": [],
  "policy_ids": [],
  "unresolved_terms": []
}
```

边界：

- 药品/PPI 优先复用现有 `drug_master / drug_classes` 别名。
- 诊断/检验/人群只覆盖 v3a-0 fixtures 和 PPI 497 中实际出现的少量术语。
- v3a-1 的 `normalization_status='complete'` 只对 trusted fixtures 成立；v3a-1b 真导入前必须接真实词表核验，不能把任意填入的 `*_ids` 当作已归一。
- unresolved 不阻塞 staging 入库、source/RAG、human review；但阻止 executable validator 和自动冲突裁决。

## 8. Importer

### Task 0：核验 497 输入源

先确认 Claude 497 的权威来源文件和字段结构。v3a-1 只输出 dry-run 探测报告，不落库、不猜字段、不生成 rule asset。真导入拆到 v3a-1b，门控条件是权威结构被核准。

### Task 1：导入 v3a-0 fixtures 到正式表

把 `tasks/knowledge-asset-v3a0-fixtures/*.json` 导入一套 staging collection：

- 4 条 item 全部入 `knowledge_items`。
- 每条 source_ref 生成 1 个 capsule。
- `source_refs_json` 必须由 capsule 派生。
- `quote_hash` 不匹配时导入失败。
- DDI item 维持 `executable + validator`；条件 item 在 PPI facts 不足时仍记录 `fact_gap`，不生成 hard rule。

### Task 2：Claude 497 dry-run 探测报告

只有 Task 0 找到权威结构后才做 dry-run：

- 读取但不写 DB。
- 输出字段覆盖率、可生成 capsule 比例、quote_hash 可计算比例、item_type 初判分布、疑似 executable 候选数。
- 明确哪些字段缺失会阻止 v3a-1b 真导入。
- 如果输入不是权威 497 JSON/schema，报告状态必须是 `source_schema_not_confirmed`，不得写成已完成结构探测。
- 禁止把 497 项写入 `knowledge_items` 或 `rule_assets`。

## 9. Routing v0

复用 v3a-0 的分流原则，但改成 DB item 输入：

```text
missing source_ref/capsule -> rejected or support_only/human_review
pending/rejected/needs_revision capsule -> fail_closed_no_executable
conflict_pending -> no validator projection
executable + validator + required_facts covered + capability match -> hard_rule_candidate
executable but facts missing -> fact_gap + checklist_or_insufficient_info
support_only + structured_rag/definition -> source_rag_candidate
unsupported condition op -> fact_gap/capability_gap
```

v3a-1 不要求 PPI engine 已能输出 checklist/fact_gap；report 必须继续把它列为 v3a-2 或 skill result schema 接线前置。

## 10. Capability v0

不建 registry 表。先用代码内只读 spec：

```text
ddi_pair:
  item_type=ddi
  required_payload.engine_projection fields = drug, aliases, severity, mechanism, ppi_management, monitoring, anchor_ppis, applies_class_wide
  target = PPI ddi_catalog.interacting_drugs

conditional_routing:
  condition_expression signals ops = exists, contains, equals, in
  target = routing decision only
```

输出写进 `knowledge_items.capability_match_json`：

```json
{
  "capability_id": "ddi_pair",
  "status": "matched|missing_fields|unsupported_op|missing_runtime_input|source_ref_incomplete|normalization_unresolved|conflict_pending",
  "failure_reasons": []
}
```

## 11. DDI DB Projection Smoke

v3a-1 必须证明不是只把 JSON 存进 DB：

1. 从 `knowledge_items` 查询 approved + executable + validator + matched DDI item。
2. 由 DB row 生成 `ddi_catalog.interacting_drugs[]` 和 rule card。
3. 生成隔离 `rule_collections` test asset，走现有 `load_skill_version -> asset_loader -> run_prescription_review_engine`。
4. `rule_collections.content_hash` 必须用 v1a `compute_asset_content_hash(rules, dictionaries)` 计算，dictionaries 必须包含完整 14-key builtin clinical dictionaries。
5. 测试必须使用临时 PostgreSQL schema，禁止在 public schema 只靠隔离 skill_id 跑 smoke。
6. 断言 finding 命中、evidence 回 capsule/source_ref、knowledge hash 与 v1a asset hash 各自匹配。

这仍是测试/烟测，不是生产 publish。

## 12. Reviewer Report

输出 JSON + Markdown：

```text
collection_id
capsule_count
item_count
by_item_type
by_max_execution_class
by_usage_tag
by_review_status
by_normalization_status
source_ref_complete_rate
quote_hash_mismatch_count
executable_candidate_count
ddi_projection_candidate_count
fact_gap_count
capability_gap_count
unresolved_terms_top
not_rule_assets_count
dry_run_497_field_coverage
```

report 要明确：

- 哪些条目可以进入 DDI validator projection smoke。
- 哪些只能 source/RAG。
- 哪些缺事实、缺归一、缺证据。
- PPI result schema 仍不能承载 checklist/fact_gap 的 runtime 输出。

## 13. 任务链

### T0：baseline + v3a-0 / v1a DDL 回归

- 确认当前分支和无关脏文件范围。
- 跑 v3a-0 16 测试。
- 跑现存 `backend.tests.unit.test_knowledge_asset_ddl`，守住 v1a `init_pg_tables()`、`rule_collections` 和 `rule_assets` DDL 回归。
- 跑旧 PPI DDI compatibility 单测。

红灯即停：v3a-0 DB smoke 红、旧 DDI 红、或 v1a asset loader 语义冲突。

### T1：DDL

- 在 `database_pg.py` 新增 3 张表定义。
- 在 `init_pg_tables()` 加 expand-only create/index/check constraint。
- 新增 `test_knowledge_item_ddl.py` 覆盖列、constraint、idempotent rerun；同时保留现存 `test_knowledge_asset_ddl.py` 为硬回归门，避免新 DDL 破坏 v1a asset DDL。

红灯即停：DDL 需要 destructive migration，或与现有 `rule_collections` 约束冲突。

### T2：正式 schema validator

- 从 v3a-0 validator 抽出正式 `knowledge_item_service`。
- 校验 max_execution_class、usage_tags、source_ref/hash、DDI engine_projection、condition ops。
- 增加 canonical hash helper。

红灯即停：validator 允许 bad quote_hash、bad max_execution_class 或 DDI 缺 `drug` 进入 executable。

### T3：v3a-0 fixture importer

- 导入 v3a-0 fixtures 到 DB staging collection。
- 生成 capsules/items/source_refs_hash/item_hash/collection_hash。
- 输出 import report。

红灯即停：source_refs_json 不是从 capsule 派生，或 hash 不一致仍入库。

### T4：routing/capability v0

- 对 DB item 执行 routing。
- 写回 `runtime_projection_json/capability_match_json/quality_flags_json`。
- 保留 PPI facts gap，不新增事实抽取。

红灯即停：条件 item 缺 facts 时产生 hard_rule_candidate。

### T5：DDI DB projection smoke

- 从 DB item 生成 DDI asset source。
- 强制用临时 PG schema 跑 DB-backed smoke。
- 生成的隔离 `rule_collections` asset 必须复用 v1a `compute_asset_content_hash(rules, dictionaries)`，并带完整 14-key clinical dictionaries；不得使用 knowledge collection hash。
- finding evidence 必须能回 capsule/source_ref。

红灯即停：projection 从内存 fixture 绕过 DB row，或 evidence 不回 capsule/source_ref。

### T6：497 dry-run 探测

- 先做输入结构核验。
- 只做 dry-run report，不写 DB。
- 输出字段覆盖率、source_ref/hash 可形成比例、保守 item_type 分布、v3a-1b 真导入 blocker。
- 明确 497 不入 `knowledge_items`，更不入 `rule_assets`。

红灯即停：代码把 497 写入 DB、当 497 条规则发布，或无 source_ref 项被标 executable。

### T7：stale propagation

- 实现 capsule quote 订正 helper。
- 订正后 item/collection stale。
- stale item 不可 DDI projection。
- pending/rejected/needs_revision capsule 使引用 item 不可 approved/executable。

红灯即停：quote 改了但 item/projection 仍 fresh，或 pending/rejected/needs_revision capsule 仍可支撑 approved/executable item。

### T8：report + review pack

- 输出 `tasks/knowledge-asset-v3a1-import-report-2026-07-07.{json,md}`。
- 报告包含统计、gap、DDI projection smoke receipt。

### T9：targeted regression

至少跑：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_asset_v3a0_schema \
  backend.tests.unit.test_knowledge_asset_v3a0_routing \
  backend.tests.unit.test_knowledge_asset_v3a0_source_rag \
  backend.tests.unit.test_knowledge_asset_v3a0_ddi_projection -v

PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_asset_ddl -v

PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_item_ddl \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_routing_service \
  backend.tests.unit.test_knowledge_item_ddi_projection_from_db \
  backend.tests.unit.test_knowledge_item_stale_propagation -v

PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_ppi_ddi_compatibility_distillation.PpiDdiCompatibilityDistillationTests.test_omeprazole_with_clopidogrel_triggers_high_dedicated_rule -v
```

## 14. Exit Criteria

v3a-1 只有同时满足以下条件才算完成：

- 3 张表存在且 `init_pg_tables()` 幂等；现存 `test_knowledge_asset_ddl.py` 仍绿。
- v3a-0 fixtures 成功导入正式 DB staging collection。
- `quote_hash` 真值校验、item hash、collection hash 均有测试。
- DDI item 可从 DB row 投影并通过 PPI engine DB-backed smoke；smoke 使用临时 PG schema、v1a asset hash、完整 14-key dictionaries。
- 497 只输出 dry-run 探测报告，不写 DB，不进入 `knowledge_items` 或 `rule_assets`。
- 缺 source_ref/hash/归一 id 的 item 不可 executable。
- 引用 pending/rejected/needs_revision capsule 的 item 不可 approved/executable。
- 条件 item 缺 PPI facts 时仍 fact_gap，不 hard finding。
- capsule quote 订正会 stale 下游 item/collection/projection。
- report 能说明 executable/support_only/conflict_pending/archival_only 分布和不可执行原因。

## 15. 需要 review 的问题

1. DDL 是否仍然太大？当前已把 `knowledge_item_links` 推迟到 v3b，v3a-1 只建 3 表。
2. knowledge collection 状态是否应在 v3a-1 最高只到 `signed`？当前 plan 已砍掉 `published/deprecated`。
3. `item_type` 是否应该先限制为 v3a-0 五类 + `policy_constraint`，其它先 `other`？
4. 497 importer 是否应先只做 dry-run report，不落库，直到 source schema 被核准？当前 plan 已按 dry-run 处理，真导入拆到 v3a-1b。
5. 是否需要把 `knowledge_asset_v3a0.py` 的公共函数迁移为正式 service，还是保留复制一份以免 pilot 与平台耦合？

## 16. 总判断

v3a-1 可以开工，但必须先过本 plan 的 review。最短可执行切片是：

```text
3 表 DDL -> v3a-0 fixtures DB import -> DB item routing -> DDI DB projection smoke -> report -> 497 dry-run
```

497 真导入不属于 v3a-1；若权威输入结构不清，不能阻塞最小 DB MVP，也不能靠猜字段硬导。
