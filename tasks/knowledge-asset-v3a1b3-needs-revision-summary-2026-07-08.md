# Knowledge Asset v3a-1b3 Needs-Revision Decisions

- record_count: `6`
- decision_counts: `{"fix_candidate":3,"manual_source_required":2,"merge_candidate":1}`
- writes_db: `False`
- source_json_modified: `False`
- note: decisions are machine evidence-chain candidates, not clinical sign-off.

## `administration_constraints.json:entries:lansoprazole_iv_drip_admin_v2`

- old_item_id: `sha256:0022d8a5b6606362217bf6ca5a7c72a868051c021366910cfdcfb07f84ee0eab`
- stable_item_key: `sha256:817f1dbce3fbe183ab57454d3703680cf8f3779ba16078657e0390bd2c1bebd1`
- decision: `fix_candidate`
- survivor_stable_item_key: `None`
- claim_rewrite_required: `True`
- source_ref_replacement_required: `False`
- pilot_review_note: needs_revision pilot: evidence exists, but claim_text is raw drug dict rather than an auditable administration claim; rewrite claim/projection before approval.
- review_note: Source refs directly support the administration constraints, but the imported claim_text is a raw drug dict. v3a-1b4 should fix adapter/item claim generation from source_note or structured admin fields, not replace the evidence.

## `dose_regimens.json:entries:esomeprazole_oral_erosive_reflux_adult_v1`

- old_item_id: `sha256:0d05513b756f06a98b2bba3bf267c4efa28e6d28614c1ed54bd695e23db13538`
- stable_item_key: `sha256:6e6a635c5e74f4acf00319749021071fe19cfcc68c7b3bcfb5d080f645df7877`
- decision: `fix_candidate`
- survivor_stable_item_key: `None`
- claim_rewrite_required: `True`
- source_ref_replacement_required: `False`
- pilot_review_note: needs_revision pilot: dose item claim_text is raw drug dict and does not state the dose/range being approved; rewrite claim before approval.
- review_note: The label quote supports the 40mg qd erosive reflux regimen, but the imported claim_text is a raw drug dict. Fix claim generation from single_dose/frequency/indication_text before review.

## `dose_regimens.json:entries:esomeprazole_oral_reflux_maintenance_adult_v1`

- old_item_id: `sha256:0f667f02f4c8dda77b34158098628e25f1307f3f3faf238041cd4a49e9c746ba`
- stable_item_key: `sha256:e97c7ce64ad2ed8c26286e57f7e5b674e8cf763d9cd427edce88b9023d52ecd4`
- decision: `fix_candidate`
- survivor_stable_item_key: `None`
- claim_rewrite_required: `True`
- source_ref_replacement_required: `False`
- pilot_review_note: needs_revision pilot: appears duplicate/adjacent esomeprazole dose material with raw claim_text; needs consolidation and explicit dose claim.
- review_note: This is adjacent esomeprazole maintenance-dose material, not a DB merge in this round. The source quote supports 20mg qd maintenance therapy, but claim generation must become explicit before approval.

## `gastroprotection_risk_model.json:entries:antithrombotic_or_nsaid_gastroprotection_v0`

- old_item_id: `sha256:54a88cef7622d01142fd14faa6f7d9aea66dcfef036c8f7a613c8a9fc54877d2`
- stable_item_key: `sha256:cdb5c7922b0e47d1c9d19e95ddf1b0b7455ad6446fd7c1d5873460d8c2756155`
- decision: `manual_source_required`
- survivor_stable_item_key: `None`
- claim_rewrite_required: `False`
- source_ref_replacement_required: `True`
- pilot_review_note: needs_revision pilot: model-level source_refs point mostly to bibliography chunks, not the actual model rule text; needs better direct evidence anchors.
- review_note: Current refs are bibliography chunks, not direct rule text. Find direct guideline text for the screening model before any source patch.

## `gastroprotection_risk_model.json:risk_factors:gi_ulcer_or_bleeding_history`

- old_item_id: `sha256:004e1b5672a7c4e0b75d013740a35526ffe209ff05b627d00d1211d70d9d8f1a`
- stable_item_key: `sha256:04ae5a96fb449ef3ad3672a6f25217d198644cca40fad27534446fe3867e71fc`
- decision: `merge_candidate`
- survivor_stable_item_key: `sha256:3c9265444b27d45b3c53e08c175081e7682b857b4d457df50fc05f69f7cb738a`
- claim_rewrite_required: `False`
- source_ref_replacement_required: `True`
- pilot_review_note: needs_revision pilot: duplicate/overlapping GI ulcer or bleeding history concept; current quote is injection indication text rather than direct history/risk-factor anchor.
- review_note: Duplicate/overlapping concept with approved sup_risk_factors ulcer/GI bleeding history item. v3a-1b4/v3a-1b5 must define merge/orphan semantics before deleting or deactivating anything.

## `sup_risk_factors.json:entries:acute_renal_failure_or_rrt`

- old_item_id: `sha256:6cd23459a2b0a7c65cf715471db810b38dad9e329db25d8f943a7bde67a50594`
- stable_item_key: `sha256:2e0e58534cf479e63acc9a7249a2f0a52ea2f6d7446361bb06addb68a6f757cb`
- decision: `manual_source_required`
- survivor_stable_item_key: `None`
- claim_rewrite_required: `False`
- source_ref_replacement_required: `True`
- pilot_review_note: needs_revision pilot: claim is acute renal failure/RRT, but current quote shown in reviewer pack is broad upper GI bleeding text and does not directly anchor the risk factor.
- review_note: Current quote discusses acute non-variceal upper GI bleeding treatment and does not anchor acute renal failure/RRT as an SUP risk factor.
