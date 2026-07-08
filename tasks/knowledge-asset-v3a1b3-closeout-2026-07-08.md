# Knowledge Asset v3a-1b3 Closeout

Date: 2026-07-08

## Scope

v3a-1b3 is decision-pack-only. This round did not patch source JSON, did not write DB rows, did not re-import, and did not implement carryover.

## Artifacts

- `tasks/knowledge-asset-v3a1b3-repair-review-decisions-2026-07-08.json`
- `tasks/knowledge-asset-v3a1b3-repair-review-summary-2026-07-08.md`
- `tasks/knowledge-asset-v3a1b3-needs-revision-decisions-2026-07-08.json`
- `tasks/knowledge-asset-v3a1b3-needs-revision-summary-2026-07-08.md`
- `tasks/knowledge-asset-v3a1b4-source-patch-import-handoff-2026-07-08.md`
- `tasks/knowledge-asset-v3a1b5-carryover-handoff-2026-07-08.md`

## Decisions

Repair candidates:

- total: `11`
- patch_candidate: `4`
- manual_source_required: `7`

The 4 patch candidates are gastroprotection medication triggers. Their accepted source_refs are owner-remapped in the decision pack and still marked `owner_ref_rewrite_required=true` for v3a-1b4.

All 7 dose_table records remain excluded from source patching in this round. The class-level fallback remains manual-source-required, and drug-specific dose_table fallbacks need direct dose_table-level evidence or claim/range rewrite before patching.

Needs-revision items:

- total: `6`
- fix_candidate: `3`
- manual_source_required: `2`
- merge_candidate: `1`

The merge candidate is only a label. v3a-1b3 does not delete, deactivate, or merge source records.

## Read-Only DB Check

Collection: `knowledge-v3a1b1-53e20ab65ca289df5d16349b`

Items:

- approved/support_only: `14`
- needs_revision/support_only: `6`
- pending/support_only: `75`

Capsules:

- approved: `46`
- pending: `223`

Rule tables:

- rule_assets: `100`
- rule_collections: `4`

## Verification

Ran:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_asset_ddl \
  backend.tests.unit.test_knowledge_item_ddl \
  backend.tests.unit.test_knowledge_item_source_adapters \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_routing_service \
  backend.tests.unit.test_knowledge_item_ddi_projection_from_db \
  backend.tests.unit.test_knowledge_item_stale_propagation \
  backend.tests.unit.test_knowledge_item_review_service \
  backend.tests.unit.test_knowledge_item_v3a1b3_decision_packs \
  -v
```

Result: `57 tests OK`.

The run emitted existing psycopg ResourceWarning messages in older DB tests but no failures.

## Next Gate

Do not patch source JSON until v3a-1b4 reviews the handoff and implements a source patch script with owner remapping, target-record-only diff checks, adapter probe, and rule table count assertions.

Do not carry review status across collections until v3a-1b5 implements a new cross-collection carryover function. Automatic `approved -> approved` carryover requires unchanged `item_hash` and unchanged `source_refs_hash`.
