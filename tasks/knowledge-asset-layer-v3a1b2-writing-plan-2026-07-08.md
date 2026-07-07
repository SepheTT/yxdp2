# Knowledge Asset v3a-1b2 Writing Plan

Date: 2026-07-08

## 0. Starting Point

v3a-1b1 已在真实 dev DB 完成正式 import：

- collection_id: `knowledge-v3a1b1-53e20ab65ca289df5d16349b`
- source_manifest_id: `sha256:53e20ab65ca289df5d16349b51aec5bb94c4e81f3e251a584aedc5d759d58bc2`
- canonical records: `186`
- imported knowledge_items: `95`
- evidence_capsules: `269`
- skipped unimportable records: `91`
- imported items: `{'support_only': 95}`, review_status `{'pending': 95}`
- imported capsules: review_status `{'pending': 269}`, extraction_status `{'ok': 269}`
- rule_assets/rule_collections written by import: `0`

Imported item_type distribution:

- `admin`: 6
- `conditional_indication`: 17
- `ddi`: 36
- `dose`: 29
- `policy_constraint`: 2
- `recommendation`: 5

Skipped records are all `missing_source_refs`:

- `definition`: 80
- `dose`: 7
- `conditional_indication`: 4

## 1. Goal

v3a-1b2 的目标是把 v3a-1b1 的 pending staging rows 变成“可人工审核、可分流、可追踪”的知识资产候选。

本轮交付：

- 导出 reviewer pack，给人看 95 条 pending items 及其 269 条 evidence capsules。
- 支持用 decisions JSON 对 item/capsule 做最小审核状态更新。
- 审核更新必须保留 audit 字段，并防止 stale/hash drift 后继续批准。
- 对 91 条 unimportable records 输出 evidence repair pack，不强行入库。
- 仍然不发布 runtime asset，不写 rule_assets/rule_collections。

## 2. Non-Goals

- 不做前端 UI。
- 不把任何 item 转成 `max_execution_class='executable'`。
- 不写 `rule_assets` / `rule_collections`。
- 不接 deterministic engine，不改 PPI skill。
- 不导入 491/497 文本全集。
- 不补真实 ICD/LOINC/药品标准词表。
- 不做完整审核历史表；v3a-1b2 只做当前审核结果字段，历史审计后续再加。

## 3. Decisions

### D1. Minimal Audit Fields, No History Table

本轮给 `knowledge_items` 和 `evidence_capsules` 增加 nullable 当前审核字段：

- `reviewed_by TEXT`
- `reviewed_at TIMESTAMPTZ`
- `review_note TEXT`
- `review_decision_json TEXT`

不新建 history 表。原因：当前只有 95 条 staging items，第一目标是让审核动作可追踪；完整多轮审计日志等有真实审核流后再做。

### D2. Approving Item Requires Approving Capsules

现有 `validate_knowledge_item_row` 对 `review_status='approved'` 的 item 要求 capsules 全部 `approved`。

所以 v3a-1b2 的 apply 脚本必须：

- approve item 时，同事务先把该 item 的所有 capsules 置为 `approved`，再置 item 为 `approved`。
- reject / needs_revision item 时，可以不要求 capsules approved。
- 若任一 capsule 已 `rejected` 或 `needs_revision`，不得 approve item。

### D3. Support-Only Approval

`approved` 只表示“这条知识内容已通过人工审核”，不表示 runtime 可执行。

v3a-1b2 中：

- item 仍保持 `max_execution_class='support_only'`。
- DDI/dose/admin/policy 的 `candidate_executable_pending_review` flag 可以保留。
- 可执行资产投影、rule_assets 发布、engine 接线属于后续 v3a-1b3+。

### D4. Drift Guard

Reviewer pack 和 decisions JSON 必须携带：

- `collection_id`
- `source_manifest_id`
- `item_id`
- `stable_item_key`
- `item_hash`
- `source_refs_hash`
- `stale`

apply decisions 时必须重新读 DB 校验：

- collection/source_manifest 匹配。
- item 存在且未 stale。
- `item_hash` 和 `source_refs_hash` 与 decision pack 一致。

不一致则拒绝更新并写入 report；不能在内容漂移后继续 approve。

### D5. Reviewer Pack Is The UI For v3a-1b2

本轮不做前端。Reviewer pack 是最小 UI：

- JSON：机器可读，给 Codex/Claude/脚本处理。
- Markdown：人可读，按 item_type/source_doc_type/source_type 分组。
- CSV 可选：方便人工表格筛选，但不是硬需求。

### D6. Unimportable Evidence Repair Pack

91 条 skipped records 不在 DB 里。v3a-1b2 不强行补证据或写入 DB，只生成 repair pack：

- source_file
- item_type_hint
- source_record_id
- claim_text
- reason
- raw_payload summary
- suggested evidence repair action

后续可以人工补 source_refs 后再走 v3a-1b1 importer，不能绕过 D4 gate。

## 4. Implementation Tasks

### T0. Baseline

Run:

```bash
git status --short --branch
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_asset_ddl \
  backend.tests.unit.test_knowledge_item_ddl \
  backend.tests.unit.test_knowledge_item_source_adapters \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_routing_service \
  backend.tests.unit.test_knowledge_item_ddi_projection_from_db \
  backend.tests.unit.test_knowledge_item_stale_propagation \
  -v
```

Hard stop if the baseline is red.

### T1. Expand-Only Review Audit Columns

Modify `backend/app/core/database_pg.py`:

- Add nullable audit columns to `knowledge_items`.
- Add nullable audit columns to `evidence_capsules`.
- Add `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` migrations.
- Add indexes:
  - `idx_knowledge_items_reviewed_at(review_status, reviewed_at)`
  - `idx_evidence_capsules_reviewed_at(review_status, reviewed_at)`

Update DDL tests.

### T2. Export Reviewer Pack

Add script:

`scripts/knowledge_asset_v3a1b2_export_reviewer_pack.py`

Inputs:

- `--collection-id`
- `--out-json`
- `--out-md`
- `--unimportable-json`
- `--repair-pack-out`

Output JSON must include:

- collection summary
- grouped item counts
- each item with full source_refs and capsule ids/statuses
- drift guard fields: `item_hash/source_refs_hash/stale/source_manifest_id/stable_item_key`
- suggested review lane:
  - `candidate_rule_review`: ddi/dose/admin/policy_constraint
  - `conditional_or_recommendation_review`: conditional_indication/recommendation
  - `support_material_review`: definition/evidence_summary/other

Output Markdown must be scan-friendly:

- grouped by lane then item_type
- show claim_text, source_doc_type, source_type counts, evidence quote snippets
- mark candidate executable items clearly, but do not call them executable

### T3. Apply Review Decisions

Add service function and script:

`scripts/knowledge_asset_v3a1b2_apply_review_decisions.py`

Decision JSON shape:

```json
{
  "collection_id": "...",
  "source_manifest_id": "...",
  "reviewer_user_id": "system",
  "decisions": [
    {
      "item_id": "...",
      "expected_item_hash": "...",
      "expected_source_refs_hash": "...",
      "decision": "approved|rejected|needs_revision",
      "review_note": "..."
    }
  ]
}
```

Required behavior:

- `--dry-run` default true or explicit `--apply` required for writes.
- All decisions in one transaction.
- Drift mismatch blocks that decision.
- Approving item approves its capsules first.
- Reject/needs_revision updates item status and note; capsule status remains pending unless explicitly specified later.
- No writes to rule_assets/rule_collections.
- Report applied/skipped/blocked counts.

### T4. Evidence Repair Pack

Use the v3a-1b1 unimportable JSON to create:

`tasks/knowledge-asset-v3a1b2-evidence-repair-pack-2026-07-08.{json,md}`

Rules:

- Do not write DB rows.
- Group by source_file and item_type_hint.
- For `definition` records, mark as likely support material needing source refs before import.
- For 7 `dose` and 4 `conditional_indication` records, mark as higher-priority evidence repair candidates.

### T5. Tests

Add/extend tests:

- DDL audit columns and indexes exist; rerun idempotent.
- reviewer pack export returns 95 items and 269 capsules for the imported collection fixture/test setup.
- reviewer pack contains drift guard fields.
- apply approved decision sets all related capsules approved before item approved.
- apply rejected/needs_revision does not require capsules approved.
- stale item cannot be approved.
- item_hash/source_refs_hash mismatch blocks update.
- dry-run writes nothing.
- no rule_assets/rule_collections writes.
- evidence repair pack groups 91 skipped records and does not write DB.

## 5. Red Lines

Stop if any of these become necessary:

- approving an item without approving its capsules.
- changing `max_execution_class` to `executable`.
- writing rule_assets/rule_collections.
- bypassing item_hash/source_refs_hash drift checks.
- inserting the 91 unimportable records without complete source_refs.
- introducing UI or runtime skill wiring in this slice.

## 6. Exit Criteria

v3a-1b2 is complete when:

- reviewer pack JSON/MD exists and reflects 95 pending staging items.
- evidence repair pack JSON/MD exists and reflects 91 skipped records.
- decisions dry-run is safe and default.
- decisions apply can approve/reject/needs_revision a small sample in test DB with audit fields.
- approved items have approved capsules and still remain support_only.
- no rule_assets/rule_collections are written.
- targeted tests are green.
