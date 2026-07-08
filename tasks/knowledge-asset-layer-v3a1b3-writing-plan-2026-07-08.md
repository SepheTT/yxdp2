# Knowledge Asset v3a-1b3 Writing Plan

Date: 2026-07-08

## 0. Starting Point

v3a-1b1 imported the structured PPI `clinical_dictionaries/*.json` source into a DB staging collection:

- collection_id: `knowledge-v3a1b1-53e20ab65ca289df5d16349b`
- source_manifest_id: `sha256:53e20ab65ca289df5d16349b51aec5bb94c4e81f3e251a584aedc5d759d58bc2`
- canonical records: `186`
- imported items: `95`
- evidence capsules: `269`
- skipped records: `91`, all `missing_source_refs`
- rule_assets/rule_collections written by import: `0`

v3a-1b2 added reviewer/apply/repair workflow and ran a 20-item content pilot:

- applied review decisions: `20`
- approved: `14`
- needs_revision: `6`
- rejected: `0`
- post-pilot item status: `{'approved': 14, 'needs_revision': 6, 'pending': 75}`
- post-pilot capsule status: `{'approved': 46, 'pending': 223}`
- all items remain `max_execution_class='support_only'`
- rule_assets/rule_collections remain unchanged

The high-value repair workup found 11 priority skipped records:

- 7 `dose`
- 4 `conditional_indication`
- candidate refs found: `10`
- manual source required: `1`
- source JSON modified: `False`
- DB writes: `False`

## 1. Goal

v3a-1b3 is a decision-pack-only slice.

It decides whether the known repair candidates are safe enough to become source repairs. It does not mutate the authoritative source, does not re-import, and does not carry review status across collections.

Deliverables:

1. A reviewed decision pack for the 11 high-value missing-source repair candidates.
2. A reviewed decision pack for the 6 pilot `needs_revision` items.
3. A v3a-1b4 source patch/import handoff spec, containing only decisions that passed review.
4. A v3a-1b5 carryover handoff spec, explicitly marking cross-collection carryover as a new capability, not something already provided by the current importer.

Why this slice exists:

- v3a-1b2 repair candidates are not source truth; they are evidence candidates.
- Source JSON is the authoritative input to the staging importer, so patching it before human/expert review would violate the evidence discipline.
- Cross-collection review carryover is high-risk and not implemented today; it deserves its own small plan and tests.

## 2. Non-Goals

- No source JSON patching.
- No DB writes.
- No re-import into a new staging collection.
- No cross-collection carryover implementation or apply.
- No frontend UI.
- No rule_assets/rule_collections writes.
- No deterministic engine or skill runtime integration.
- No `max_execution_class='executable'`.
- No 491/497 text全集 import.
- No ICD/LOINC/general normalization platform.
- No broad repair of all 91 skipped records. v3a-1b3 only decides the 11 high-value records plus the 6 pilot `needs_revision` items.

## 3. Inputs And Code Anchors

Primary inputs:

- `tasks/knowledge-asset-v3a1b2-review-pilot-summary-2026-07-08.md`
- `tasks/knowledge-asset-v3a1b2-review-pilot-decisions-2026-07-08.json`
- `tasks/knowledge-asset-v3a1b2-reviewer-pack-post-pilot-2026-07-08.json`
- `tasks/knowledge-asset-v3a1b2-evidence-repair-pack-post-pilot-2026-07-08.json`
- `tasks/knowledge-asset-v3a1b2-high-value-repair-candidates-2026-07-08.json`

Relevant code paths to read, not modify in this slice:

- `backend/app/services/knowledge_item_service.py::source_refs_provenance_complete`
- `backend/app/services/knowledge_item_service.py::import_clinical_dictionary_source_to_knowledge_staging`
- `backend/app/services/knowledge_item_service.py::apply_knowledge_item_review_decisions`
- `backend/app/services/knowledge_item_service.py::build_evidence_repair_pack`
- `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/*.json`

Important live-code constraint:

- The existing importer does not provide cross-collection review carryover. Any future carryover from v3a-1b1 to a new collection must be a new function keyed by `stable_item_key`, with explicit old/new collection IDs and drift guards.

## 4. Decisions

### D1. v3a-1b3 Stops Before Source Mutation

This round ends after producing decision packs and handoff specs. A later v3a-1b4 may patch source JSON, but only from reviewed `decision='patch_candidate'` records.

Hard rule: no v3a-1b3 script may write `backend/app/chart_platform/method_packages/ppi_table_batch_v1/source/clinical_dictionaries/*.json`.

### D2. Repair Candidate Decisions Are Not Source Truth

Each of the 11 high-value repair records must receive one decision:

```json
{
  "source_record_id": "...",
  "source_file": "...",
  "item_type_hint": "...",
  "decision": "patch_candidate|manual_source_required|defer|reject",
  "accepted_source_refs": [],
  "claim_rewrite_required": false,
  "owner_ref_rewrite_required": false,
  "review_note": "..."
}
```

`patch_candidate` does not patch anything in v3a-1b3. It only means the record may be handed to v3a-1b4.

Any `accepted_source_refs` must pass `source_refs_provenance_complete`. If a source_ref is borrowed from another record, v3a-1b3 must mark `owner_ref_rewrite_required=true`; v3a-1b4 must rewrite `owner_type/owner_id` to the target record before patching.

### D3. Broad Dose Fallbacks Need Direct Evidence Or Claim Rewrite

The 6 drug-specific `dose_table` candidates borrow refs from same-drug `dose_regimens`.

That is not automatically valid. A same-drug source_ref can become a `patch_candidate` only when either:

- the quote directly supports the broad single-dose screening claim; or
- the decision explicitly requires rewriting the broad claim to match the narrower quote.

The class-level fallback record `ppi_class_single_dose_pilot_v1` must remain `manual_source_required` unless a true class-level source is found. It must not inherit all PPI drug-specific refs.

### D4. Gastroprotection Trigger Evidence Must Name The Trigger

The 4 `gastroprotection_risk_model.medication_triggers` candidates may use a broad risk-factor quote only if the quote explicitly names the trigger class:

- NSAID
- anticoagulant
- antiplatelet
- glucocorticoid/corticosteroid

If the quote supports only a broader antithrombotic or gastroprotection concept, mark the record `manual_source_required` or `claim_rewrite_required=true`.

### D5. Needs-Revision Decisions Are Separate From Missing-Source Repair

The 6 pilot `needs_revision` items are source quality decisions, not automatic source patches.

Known categories:

- raw drug dict claim for lansoprazole admin item
- raw/duplicate esomeprazole dose material
- bibliography anchors for gastroprotection screening model
- quote mismatch for acute renal failure/RRT risk factor
- duplicate/weak anchor for GI ulcer or bleeding history

Each item must receive one decision:

```json
{
  "old_item_id": "...",
  "stable_item_key": "...",
  "decision": "fix_candidate|merge_candidate|manual_source_required|reject_candidate|defer",
  "source_file": "...",
  "source_record_id": "...",
  "survivor_stable_item_key": null,
  "claim_rewrite_required": false,
  "source_ref_replacement_required": false,
  "review_note": "..."
}
```

`merge_candidate` is only a handoff label in v3a-1b3. It does not delete, deactivate, or merge source records. v3a-1b4 must define the actual source and DB semantics before any merge-like mutation happens.

### D6. Future Carryover Is A New Capability

v3a-1b3 must not claim that current importer or apply code already performs cross-collection carryover.

The v3a-1b5 handoff spec must state:

- carryover reads from an explicit old collection and writes to an explicit new collection;
- match key is `stable_item_key`;
- item_id is not stable across source_manifest changes and must not be used for carryover;
- old collection must not be modified;
- new collection must not be modified in dry-run mode.

Approved status carryover must be strict:

- `approved -> approved` only if both `item_hash` and `source_refs_hash` are unchanged.
- If source_refs changed, even from an approved repair, the new item returns to `pending` for evidence review.
- If claim_text, normalized_payload, condition_expression, or required_facts changed, the new item returns to `pending` or `needs_revision`.

No source_ref-repair exception is allowed for automatic approved carryover.

### D7. Machine Approval Is Not Clinical Sign-Off

The v3a-1b2 `approved` rows mean content/evidence-chain approval only. They are not clinical expert sign-off and not runtime eligibility. v3a-1b3 outputs must preserve that wording.

## 5. Implementation Tasks

### T0. Baseline And Read-Only Invariant Check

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
  backend.tests.unit.test_knowledge_item_review_service \
  -v
```

Also query real dev DB in read-only mode:

- item status counts for `knowledge-v3a1b1-53e20ab65ca289df5d16349b`
- capsule status counts
- rule_assets/rule_collections counts

Hard stop if baseline is red or DB counts differ from the v3a-1b2 pilot summary without a known reason.

### T1. Generate Repair Review Decision Pack

Create:

- `tasks/knowledge-asset-v3a1b3-repair-review-decisions-2026-07-08.json`
- `tasks/knowledge-asset-v3a1b3-repair-review-summary-2026-07-08.md`

Input:

- `tasks/knowledge-asset-v3a1b2-high-value-repair-candidates-2026-07-08.json`

For each of the 11 records:

- inspect the candidate quote against the claim;
- decide `patch_candidate|manual_source_required|defer|reject`;
- list only source_refs that pass provenance validation;
- mark `claim_rewrite_required` when the quote supports a narrower or broader claim than the current record;
- mark `owner_ref_rewrite_required` when copied refs must point to the target record in a future source patch.

Hard red flags:

- accepted quote does not directly support the claim;
- class-level fallback inherits drug-specific source_refs;
- broad risk quote does not name the trigger class;
- any accepted source_ref fails `source_refs_provenance_complete`.

### T2. Generate Needs-Revision Decision Pack

Create:

- `tasks/knowledge-asset-v3a1b3-needs-revision-decisions-2026-07-08.json`
- `tasks/knowledge-asset-v3a1b3-needs-revision-summary-2026-07-08.md`

Input:

- 6 `needs_revision` decisions from `tasks/knowledge-asset-v3a1b2-review-pilot-decisions-2026-07-08.json`
- matching items from `tasks/knowledge-asset-v3a1b2-reviewer-pack-post-pilot-2026-07-08.json`

For each item:

- decide `fix_candidate|merge_candidate|manual_source_required|reject_candidate|defer`;
- identify the source JSON path and record key if known;
- describe required claim rewrite;
- describe required source_ref replacement;
- if duplicate/merge is suspected, identify the survivor candidate but do not delete or deactivate anything.

### T3. Validate Decision Packs

Add a small validation script or test helper for the two decision packs.

Required checks:

- every one of the 11 high-value records has exactly one repair decision;
- every one of the 6 needs_revision items has exactly one decision;
- no decision implies a source JSON write in v3a-1b3;
- every accepted source_ref passes `source_refs_provenance_complete`;
- no class-level fallback has accepted drug-specific source_refs;
- borrowed refs have `owner_ref_rewrite_required=true`;
- every `merge_candidate` has a survivor candidate and an explicit note that no merge is applied in this round.

### T4. Write v3a-1b4 Source Patch/Import Handoff

Create:

- `tasks/knowledge-asset-v3a1b4-source-patch-import-handoff-2026-07-08.md`

It must include:

- exact records eligible for source patching;
- records excluded and why;
- required owner_type/owner_id rewrite rules for borrowed refs;
- expected source files to touch;
- mandatory tests for patch-only-target-records;
- requirement to re-run adapter probe before DB import;
- requirement that rule_assets/rule_collections counts stay unchanged.

This is a handoff spec only. It must not patch files.

### T5. Write v3a-1b5 Carryover Handoff

Create:

- `tasks/knowledge-asset-v3a1b5-carryover-handoff-2026-07-08.md`

It must include:

- statement that cross-collection carryover is a new function;
- old_collection_id and new_collection_id inputs;
- match by `stable_item_key`;
- approved carryover only when `item_hash` and `source_refs_hash` are unchanged;
- any source_ref repair returns item to `pending`;
- merge_candidate/orphan semantics must be defined before apply;
- required DB tests proving old collection is not modified.

This is a handoff spec only. It must not implement carryover.

## 6. Tests And Verification

v3a-1b3 is mostly artifact generation, but it still needs checks:

- decision pack schema validation;
- all 11 repair records covered exactly once;
- all 6 needs_revision items covered exactly once;
- all accepted source_refs pass `source_refs_provenance_complete`;
- no source JSON changed;
- no DB rows changed;
- no rule_assets/rule_collections changed;
- branch diff contains only `tasks/` artifacts and optional validation tests/scripts.

If a validation helper/script is added, run it plus the v3a baseline test gate from T0.

## 7. Exit Criteria

v3a-1b3 is complete only if all are true:

- repair decisions exist for all 11 high-value records;
- needs-revision decisions exist for all 6 pilot needs_revision items;
- no source JSON changed;
- no DB rows changed;
- no rule_assets/rule_collections changed;
- source_ref provenance was validated for all accepted refs;
- class-level fallback remains manual-source unless a true class-level source is found;
- merge candidates are labeled only, not applied;
- v3a-1b4 handoff is specific enough to patch source JSON safely;
- v3a-1b5 handoff states carryover is net-new and forbids approved carryover after source_ref drift.

## 8. Red Lines

Stop immediately if any of these happen:

- source JSON is patched in v3a-1b3;
- DB rows are inserted/updated/deleted in v3a-1b3;
- source_refs are accepted from bibliography-only chunks for a claim;
- source_refs are copied without all provenance fields;
- borrowed source_refs omit owner remapping requirements;
- class-level fallback inherits drug-specific refs;
- `merge_candidate` deletes or deactivates a source record;
- old approved status is allowed to carry over after source_refs_hash changed;
- rule_assets or rule_collections change;
- any item is promoted to executable.

## 9. Review Questions For This Plan

1. Is decision-pack-only now the right v3a-1b3 boundary?
2. Are the 11 repair candidates and 6 needs_revision items still okay to review together, now that neither causes source mutation this round?
3. Does the decision schema capture enough information for v3a-1b4 to patch source JSON without re-litigating every item?
4. Is the v3a-1b5 carryover handoff strict enough, especially the rule that approved carryover requires unchanged `item_hash` and `source_refs_hash`?
5. Are there any live-code constraints in `source_refs_provenance_complete`, importer identity, or review apply semantics that still make the future handoffs unsafe?
