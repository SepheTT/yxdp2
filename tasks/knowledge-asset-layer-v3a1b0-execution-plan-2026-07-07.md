# 知识资产层 v3a-1b0 execution-plan：Source Audit + Adapter Probe

- 日期：2026-07-07
- 状态：draft for review
- 基线提交：`77462e49 feat: add knowledge asset v3a1 db staging`
- 设计输入：`tasks/knowledge-asset-layer-v3a1b-writing-plan-2026-07-07.md`

## 1. 本轮目标

用最小代码和报告回答三个问题：

1. PPI 蒸馏素材的权威源到底是哪一个。
2. 这个源能否稳定转换成 canonical source records。
3. 下一轮 v3a-1b1 真导入需要怎样的 DB mapping、identity、normalization 和 rollback 规则。

本轮 **零 DB 写**。如果某一步需要写 PostgreSQL，停止并修 plan。

## 2. 交付物

新增或修改：

```text
backend/app/services/knowledge_item_source_adapters.py
backend/tests/unit/test_knowledge_item_source_adapters.py
scripts/knowledge_asset_v3a1b_source_audit.py
scripts/knowledge_asset_v3a1b_source_probe.py

tasks/knowledge-asset-v3a1b-source-audit-2026-07-07.json
tasks/knowledge-asset-v3a1b-source-audit-2026-07-07.md
tasks/knowledge-asset-v3a1b-adapter-probe-2026-07-07.json
tasks/knowledge-asset-v3a1b-adapter-probe-2026-07-07.md
tasks/knowledge-asset-v3a1b-normalization-map-2026-07-07.json
tasks/knowledge-asset-v3a1b-unresolved-terms-2026-07-07.json
tasks/knowledge-asset-layer-v3a1b1-execution-spec-2026-07-07.md
```

不新增：

```text
knowledge_item_bulk_import_service.py
knowledge_items/evidence_capsules DB rows
rule_assets/rule_collections rows
UI / runtime binding / projection index
```

## 3. T0：Source Audit

### 3.1 实现

新增：

```text
scripts/knowledge_asset_v3a1b_source_audit.py
```

脚本只读扫描：

- `tasks/distilled-content-usage-and-issues-2026-07-06.md`
- `storage/skill-templates/ppi-single-agentic/references/ppi_distilled_kb.sqlite`
- `storage/skill-templates/ppi-single-agentic/scripts/build_ppi_distilled_kb.py`
- `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/*.json`
- 本地 DB collection `39b67e70-...` 是否存在
- 本机 `scratchpad/distilled_491_dump.txt` 是否存在

T0 允许只读 DB 查询，例如 `SELECT` 检查本地 collection 是否存在；禁止任何 INSERT/UPDATE/DELETE/DDL。

### 3.2 输出字段

每个 candidate 输出：

```json
{
  "candidate_id": "clinical_dictionaries_json",
  "source_authority": "version-independent logical source id assigned by T0",
  "source_manifest_id": "sha256:...",
  "path": "...",
  "exists": true,
  "source_kind": "json_dir|sqlite|markdown|db_collection|missing",
  "source_sha256": "sha256:...",
  "raw_record_count": 0,
  "raw_record_count_unit": "json_top_level_entry|sqlite_table_row|markdown_detected_record|db_collection_row|unknown",
  "raw_per_file_counts": {},
  "schema_fingerprint": "sha256:...",
  "stable_identity_scheme_version": "stable_item_key_v1_source_authority_record_type_nfkc",
  "has_stable_record_id": true,
  "source_ref_coverage": 0.0,
  "quote_text_coverage": 0.0,
  "target_kind": "structured_dictionary|text_record全集|derived_reference|not_authoritative|missing",
  "is_authoritative_candidate": true,
  "notes": []
}
```

`raw_record_count` 是 T0 审计期读到的原始记录数，不是 adapter 产出的 canonical source record 数。不同源类型必须写清单位：

- `json_dir`：所有纳入审计 JSON 文件的顶层候选 entry 数，并列出 `raw_per_file_counts`。
- `sqlite`：相关候选表 row count 之和，并在 notes 明细里列 per-table row count。
- `markdown`：稳定 record/section 边界可识别时记录检测数量；否则单位写 `unknown`。
- `db_collection`：只读 `SELECT` 读到的 collection row count。

`json_dir` 必须使用固定目录 hash 算法：

- 对纳入审计的文件逐个按原始 bytes 计算 `file_sha256`。
- 生成按 `relative_path` 排序的 `[{relative_path, file_sha256, size_bytes}]`。
- 使用 `json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")` 作为 canonical JSON bytes，再对该 bytes 计算 `source_sha256`。

`schema_fingerprint` 必须是结构 hash，不是内容 hash：

- `source_sha256` 捕捉内容变化。
- `schema_fingerprint` 捕捉结构变化。
- `json/json_dir` 至少包含 record path、字段路径、字段类型集合；`sqlite` 至少包含 table/column/type/primary key；无法稳定推断时必须写 `unknown` 或阻塞原因。
- schema 结构集合也必须用同一 `canonical_json` 规则序列化后 hash，不能让不同实现自由拼字符串。

`source_authority` / `source_manifest_id`：

- T0 为每个逻辑源分配 `source_authority` 并写入 manifest。它必须跨版本复用，不能包含 source sha、timestamp、version 或本机路径 hash。
- `stable_identity_scheme_version` 是 stable key 计算方案版本；方案变化必须进入 manifest，避免 review carryover 静默失配。
- `source_manifest_id = sha256(canonical_json({source_authority, source_sha256, schema_fingerprint, normalization_map_sha256, stable_identity_scheme_version}))`。
- `canonical_json` 与目录 hash 使用同一 `json.dumps(..., ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")` 规则。
- T0 可把 `normalization_map_sha256` 写为 `null`；T2 产出 map 后更新 manifest/probe report。

### 3.3 红灯

- `raw_record_count` 写死 497。
- T0 把 raw record count 误标为 canonical record count。
- 未扫描 `clinical_dictionaries/*.json`。
- 把派生 SQLite 直接标成 497 全集。
- 未区分 text record 全集与 structured dictionary。

## 4. T1：Source Adapter + Probe

### 4.1 实现

新增：

```text
backend/app/services/knowledge_item_source_adapters.py
scripts/knowledge_asset_v3a1b_source_probe.py
```

先支持 `clinical_dictionaries/*.json` adapter。若 T0 找到 DB/text dump 权威源，再补对应 adapter。

### 4.2 CanonicalSourceRecord

服务层定义 dataclass 或 TypedDict：

```python
class CanonicalSourceRecord(TypedDict):
    source_authority: str
    source_record_id: str
    stable_item_key: str
    versioned_item_id_candidate: str
    item_type_hint: str
    claim_text: str
    source_doc_id: str
    source_doc_type: str
    source_title: str
    source_refs: list[CanonicalSourceRef]
    normalization: dict[str, Any]
    raw_payload: dict[str, Any]
```

`CanonicalSourceRef` 必须包含：

```text
owner_type
owner_id
doc_id
doc_title
page_no
paragraph_id
section
quote_text
quote_hash
source_chunk_id
source_type
retrieval_score
```

### 4.3 Identity 规则

默认：

```text
stable_item_key = sha256(source_authority + source_record_id + item_type_hint)
versioned_item_id_candidate = sha256(source_manifest_id + stable_item_key)
```

禁止把 `normalized_subject_key` 放进 `stable_item_key`。

`source_authority` 是版本无关的逻辑源命名空间，例如 `ppi_table_batch_v1_clinical_dictionaries` 或 `ppi_consensus_text_distillation`；由 T0 分配并持久化进 manifest，后续 re-audit 必须复用，不得逐次手填新值，也不得包含 source sha、timestamp、version 或本机路径 hash。它必须进入 stable key，防止 text record 全集与 structured dictionary 等多源并存时跨源碰撞。

如果源没有稳定 record id：

```text
stable_item_key = sha256(source_authority + item_type_hint + normalized_claim_text + sorted quote_hashes)
identity_quality = degraded_identity
```

`normalized_claim_text` 必须先做 Unicode NFKC、折叠连续空白、strip，再进入 hash。

probe report 必须列出 degraded identity 数量和原因。

### 4.4 Probe report

输出：

- actual `canonical_record_count`
- `canonical_record_count_unit = canonical_source_record`
- per-file canonical record counts
- schema_fingerprint
- field coverage
- source_ref coverage
- quote_text coverage
- adapter-computed quote_hash coverage
- item_type_hint distribution
- target_kind distribution
- skipped/unimportable reason distribution
- stable_item_key collision count
- degraded_identity count
- db_mapping_recommendation

## 5. T2：Normalization Map Draft

新增：

```text
tasks/knowledge-asset-v3a1b-normalization-map-2026-07-07.json
tasks/knowledge-asset-v3a1b-unresolved-terms-2026-07-07.json
tasks/knowledge-asset-v3a1b-source-manifest-with-normalization-2026-07-07.json
```

规则：

- 只覆盖 adapter probe 实际读到的术语。
- 药品/PPI 优先复用现有 clinical dictionaries。
- 未命中项进入 unresolved。
- `normalization_map_sha256` 写入 source/probe report，并按 §3.2 规则重算 `source_manifest_id`。
- fake `*_ids` 不得被判 complete。
- normalization map 变化不得改变 `stable_item_key`。

## 6. T3：v3a-1b1 Execution Spec

新增：

```text
tasks/knowledge-asset-layer-v3a1b1-execution-spec-2026-07-07.md
```

必须写清：

- 选定权威源或阻塞原因。
- canonical record schema。
- DB mapping decision：
  - 是否扩 `evidence_capsules`；
  - 若不扩，provenance 字段落哪个 JSON，读取路径是什么。
- stable_item_key 与 versioned item 的 review 状态迁移策略。
- importer 必须要求 source manifest，并校验 source_sha256。
- `source_manifest_id`、`source_authority`、`source_sha256`、`schema_fingerprint`、`normalization_map_sha256` 的计算和持久化规则。
- importer 必须复用 `validate_knowledge_item_row` 或等价校验。
- importer 默认产出 0 executable。
- re-import upsert 不覆盖人工 `review_status`。
- partial failure rollback，无残留 capsule/item。
- source manifest / normalization map fingerprint 进入 future collection `source_summary_json`。

## 7. 测试

新增：

```text
backend/tests/unit/test_knowledge_item_source_adapters.py
```

至少覆盖：

- manifest checksum 来自实际文件内容。
- T0 `raw_record_count` 来自读取，不写死 497。
- T1 `canonical_record_count` 来自 adapter 输出，不复用 T0 raw count。
- canonical directory hash 在不同文件遍历顺序下保持一致。
- `schema_fingerprint` 在字段结构变化时变化、仅内容值变化时不变化。
- `source_manifest_id` 对同一 manifest 输入稳定；`source_sha256`、`schema_fingerprint`、`normalization_map_sha256` 或 `stable_identity_scheme_version` 变化时必须变化。
- adapter 对 quote_text 计算 quote_hash。
- canonical source record 保留 owner_type/owner_id/doc_title/paragraph_id/source_type/retrieval_score。
- stable_item_key 跨 source_manifest 变化保持稳定。
- `source_manifest_id` 变化时 `versioned_item_id_candidate` 变化，但 `stable_item_key` 不变。
- normalization map 变化不改变 stable_item_key。
- 不同 source_authority 下相同 source_record_id/item_type_hint 不得产生相同 stable_item_key。
- 无稳定 source_record_id 的内容派生 key 标记 `degraded_identity`。
- fake `*_ids` 不会被 normalization map 判 complete。
- probe 不写 PostgreSQL。

保留 v3a-1 回归：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_item_ddl \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_routing_service \
  backend.tests.unit.test_knowledge_item_ddi_projection_from_db \
  backend.tests.unit.test_knowledge_item_stale_propagation -v
```

## 8. 执行顺序

1. T0 source audit 脚本 + report。
2. 根据 T0 结果决定首个 adapter：
   - 若 `clinical_dictionaries/*.json` 是最强候选，先做 JSON-dir adapter；
   - 若找到真正 text record 全集，再做 text-record adapter；
   - 若只有派生 SQLite，不得声称完成 497 全集。
3. T1 adapter probe + report。
4. T2 normalization map draft + unresolved report。
5. T3 v3a-1b1 execution spec。
6. 跑新增 adapter 测试 + v3a-1 回归。

## 9. Exit Criteria

完成后必须能回答：

- 权威源是谁；如果没有，缺什么。
- T0 raw record count 和 T1 canonical record count 实际各是多少。
- 它是 text record 全集还是 structured dictionary。
- 每条 canonical record 能否保留完整 provenance。
- 有多少记录可入未来 staging，有多少必须 skip/unimportable。
- stable_item_key 是否可跨版本追踪。
- 归一映射变化是否会触发新 version，但不改变 stable identity。
- v3a-1b1 真导入是否有足够具体的执行规格。

本轮结束时仍然不应有任何新增 DB 行。
