# Knowledge Asset v3a-1b5 Carryover Handoff

Cross-collection review carryover is a net-new capability. The current importer does not do it.

## Required Inputs

- old_collection_id
- new_collection_id
- source_manifest_id for the new collection
- dry_run flag, default true

## Matching Rule

- Match old and new items by `stable_item_key`.
- Do not match by `item_id`; item_id/versioned identity may change when source_manifest_id changes.
- Old collection must never be modified.
- New collection must not be modified in dry-run mode.

## Approved Carryover Rule

- `approved -> approved` only when both `item_hash` and `source_refs_hash` are unchanged.
- If source_refs changed, even because of an approved source_ref repair, the new item returns to `pending`.
- If claim_text, normalized_payload, condition_expression, or required_facts changed, the new item returns to `pending` or `needs_revision`.
- No source_ref-repair exception is allowed for automatic approved carryover.

## Merge/Orphan Rule

- `merge_candidate` records from v3a-1b3 are labels only.
- Before any merge-like apply, v3a-1b5 must define old orphan handling and survivor mapping.

## Mandatory Tests

- carryover dry-run writes nothing.
- approved unchanged item carries over.
- approved item with changed source_refs_hash does not carry over as approved.
- changed claim/item_hash does not carry over as approved.
- old collection row counts and statuses remain unchanged.
- new collection receives only allowed status updates.
