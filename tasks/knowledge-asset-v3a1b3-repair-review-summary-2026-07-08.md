# Knowledge Asset v3a-1b3 Repair Review Decisions

- record_count: `11`
- decision_counts: `{"manual_source_required":7,"patch_candidate":4}`
- writes_db: `False`
- source_json_modified: `False`
- note: decisions are machine evidence-chain candidates, not clinical sign-off.

## `dose_table.json:entries:ppi_class_single_dose_pilot_v1`

- source_file: `dose_table.json`
- item_type_hint: `dose`
- decision: `manual_source_required`
- accepted_source_ref_count: `0`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `False`
- review_note: Class-level fallback must not inherit drug-specific PPI source_refs. Find a true class-level source before patching.

## `dose_table.json:entries:ppi_esomeprazole_single_dose_kb_v0`

- source_file: `dose_table.json`
- item_type_hint: `dose`
- decision: `manual_source_required`
- accepted_source_ref_count: `0`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `False`
- review_note: Same-drug dose_regimens refs are not enough to support this broad dose_table fallback range. Find direct dose_table-level evidence or rewrite the claim/range before patching.

## `dose_table.json:entries:ppi_ilaprazole_single_dose_kb_v0`

- source_file: `dose_table.json`
- item_type_hint: `dose`
- decision: `manual_source_required`
- accepted_source_ref_count: `0`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `False`
- review_note: Same-drug dose_regimens refs are not enough to support this broad dose_table fallback range. Find direct dose_table-level evidence or rewrite the claim/range before patching.

## `dose_table.json:entries:ppi_lansoprazole_single_dose_kb_v0`

- source_file: `dose_table.json`
- item_type_hint: `dose`
- decision: `manual_source_required`
- accepted_source_ref_count: `0`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `False`
- review_note: Same-drug dose_regimens refs are not enough to support this broad dose_table fallback range. Find direct dose_table-level evidence or rewrite the claim/range before patching.

## `dose_table.json:entries:ppi_omeprazole_single_dose_kb_v0`

- source_file: `dose_table.json`
- item_type_hint: `dose`
- decision: `manual_source_required`
- accepted_source_ref_count: `0`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `False`
- review_note: Same-drug dose_regimens refs are not enough to support this broad dose_table fallback range. Find direct dose_table-level evidence or rewrite the claim/range before patching.

## `dose_table.json:entries:ppi_pantoprazole_single_dose_kb_v0`

- source_file: `dose_table.json`
- item_type_hint: `dose`
- decision: `manual_source_required`
- accepted_source_ref_count: `0`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `False`
- review_note: Same-drug dose_regimens refs are not enough to support this broad dose_table fallback range. Find direct dose_table-level evidence or rewrite the claim/range before patching.

## `dose_table.json:entries:ppi_rabeprazole_single_dose_kb_v0`

- source_file: `dose_table.json`
- item_type_hint: `dose`
- decision: `manual_source_required`
- accepted_source_ref_count: `0`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `False`
- review_note: Same-drug dose_regimens refs are not enough to support this broad dose_table fallback range. Find direct dose_table-level evidence or rewrite the claim/range before patching.

## `gastroprotection_risk_model.json:medication_triggers:NSAID`

- source_file: `gastroprotection_risk_model.json`
- item_type_hint: `conditional_indication`
- decision: `patch_candidate`
- accepted_source_ref_count: `1`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `True`
- review_note: Broad gastroprotection risk-factor quote explicitly names the trigger class `NSAID` or its clinical class. v3a-1b4 must remap owner_type/owner_id to this medication_trigger record before patching.

## `gastroprotection_risk_model.json:medication_triggers:anticoagulant`

- source_file: `gastroprotection_risk_model.json`
- item_type_hint: `conditional_indication`
- decision: `patch_candidate`
- accepted_source_ref_count: `1`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `True`
- review_note: Broad gastroprotection risk-factor quote explicitly names the trigger class `anticoagulant` or its clinical class. v3a-1b4 must remap owner_type/owner_id to this medication_trigger record before patching.

## `gastroprotection_risk_model.json:medication_triggers:antiplatelet`

- source_file: `gastroprotection_risk_model.json`
- item_type_hint: `conditional_indication`
- decision: `patch_candidate`
- accepted_source_ref_count: `1`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `True`
- review_note: Broad gastroprotection risk-factor quote explicitly names the trigger class `antiplatelet` or its clinical class. v3a-1b4 must remap owner_type/owner_id to this medication_trigger record before patching.

## `gastroprotection_risk_model.json:medication_triggers:glucocorticoid`

- source_file: `gastroprotection_risk_model.json`
- item_type_hint: `conditional_indication`
- decision: `patch_candidate`
- accepted_source_ref_count: `1`
- claim_rewrite_required: `False`
- owner_ref_rewrite_required: `True`
- review_note: Broad gastroprotection risk-factor quote explicitly names the trigger class `glucocorticoid` or its clinical class. v3a-1b4 must remap owner_type/owner_id to this medication_trigger record before patching.
