# Pharmacy L1 v0 Implementation Gate - 2026-05-19

This is an implementation gate, not an implementation plan.

No runtime code, prompt, schema, validator, database, or contract change is approved by this document alone.

## Purpose

Decide whether Pharmacy L1 v0 is ready to move from design into implementation.

This gate exists to prevent two opposite failures:
- v0 is too small and becomes throwaway work for the next pharmacy skill.
- v0 is too large and becomes a hidden clinical data platform rewrite.

## Related Documents

- `tasks/clinical-data-architecture-execution-checkpoint-2026-05-19.md`
- `tasks/clinical-data-architecture-decision-ledger-2026-05-19.md`
- `tasks/pharmacy-l1-core-v0-design-2026-05-19.md`
- `tasks/pharmacy-agent-fact-matrix-and-l1-field-backlog-2026-05-19.md`

## Gate Status

Status: Passed for narrow implementation start on 2026-05-19; not a clinical validation.

Reason:
- Existing structured-data proxy measurement is accepted as the implementation field-extractability basis because representative deidentified PDFs are not currently available.
- True PDF extractability is not claimed by this gate; re-run with representative deidentified PDFs before clinical rollout or whenever such samples become available.
- Current `patient_facts_json` size distribution, broad proxy growth, and actual implementation projection growth have been measured.
- Clinical/pharmacist signoff is no longer an implementation or merge hard gate by user decision on 2026-05-19; this does not certify clinical correctness.
- The contract-aware validator policy and final projection point are approved for the narrow v0 implementation.

## V0 Launch Scope

Status: confirmed for gate measurement.

Pharmacy L1 v0 should launch as a shared fact substrate, not as a finished pharmacy-review skill.

The launch scope is:

1. Medication Order Core
   - Medication name, dose, unit, dose text, frequency, route, timing/phase/status where source-supported, and source references.

2. Patient + Key Lab Core
   - Age, sex, weight, encounter context where source-supported, and flat key lab facts with source references.
   - Renal-function labs are first-class because they affect many medication judgments.

3. PPI Five-Dimension Readiness Mapping
   - Do not implement PPI five-dimensional judgment in L1.
   - Map how L1 v0 supports or does not support PPI dimensions so later PPI work knows what belongs to L1, agent reasoning, KB/rules, or backlog.

This scope deliberately avoids treating all pharmacy-review axes as v0 launch targets.

Non-launch axes remain outside v0 implementation unless a later gate reopens them:
- indication structured facts
- drug-selection conclusions
- DDI pair facts
- PPI five-dimensional judgment
- discharge-medication reconciliation aggregates
- renal/hepatic/bleeding/infection risk signals

## PPI Five-Dimension Readiness Mapping

| PPI dimension | L1 v0 support | Outside L1 v0 |
| --- | --- | --- |
| Indication | Existing top-level diagnoses/comorbidities plus medication orders may provide evidence context. L1 v0 does not guarantee structured indication. | Indication sufficiency judgment belongs to agent/KB/rules. Return `insufficient_info` when evidence is absent. |
| Drug selection | Medication orders, patient basics, and key labs can provide raw context. | Selection appropriateness belongs to agent/KB/rules. Any future clinical acceptance gate belongs to product rollout or clinical-rule validation, not L1 v0 persistence. Do not persist drug-selection conclusions in L1. |
| Duplicate medication | Medication order list supports duplicate candidate detection. | Class/ingredient grouping and duplicate-therapy judgment belong to deterministic dictionaries/rules or agent reasoning. |
| Dose / route / frequency | Directly supported by Medication Order Core when source evidence exists. | Rule thresholds and appropriateness conclusions are not L1 facts. |
| DDI | Medication order list gives the patient-specific drug set. | DDI catalog, interacting-pair facts, mechanism, severity, and management belong to KB/rules/agent reasoning, not L1. |

## Proposed V0 Fact Shape

The durable storage target remains:

```text
case_structured_facts.patient_facts_json.pharmacy_core
```

No individual database columns are approved.

### Top-Level Shape

```json
{
  "schema_version": "patient_facts_v2",
  "pharmacy_core": {
    "schema_version": "pharmacy_l1_core_v0",
    "patient_basics": {},
    "encounter_context": {},
    "medication_orders": [],
    "key_labs": [],
    "missingness": []
  }
}
```

### Source Reference Shape

Use the existing project source-reference style where possible. Minimum accepted anchor:

```json
{
  "source_kind": "pdf_extracted",
  "page_no": null,
  "section_id": null,
  "chunk_id": null,
  "quote": ""
}
```

Rules:
- Values used by a non-`insufficient_info` finding must be traceable to source evidence.
- Absence of `source_refs` does not prove the fact is false; it means the fact is unsupported for evidence-bound conclusions.
- A pharmacy consumer must not use an item or value with empty `source_refs` to support a non-`insufficient_info` finding. It must return `insufficient_info` or retrieve/cite raw evidence first.
- `source_refs` is the v0 evidence-support signal; it is not an `evidence_status` enum and does not certify value-level correctness by itself.
- Do not introduce `evidence_status` in v0.

## Field Contract Candidate

Status: user-confirmed as the L1 v0 field contract candidate on 2026-05-19.

This field list is approved as the v0 contract boundary for the current narrow implementation. It remains an engineering substrate, not a claim of clinical completeness.

### patient_basics

| Field | Type | Required key | Missing value | Source refs |
| --- | --- | --- | --- | --- |
| `age_years` | number or null | yes | null | yes when present |
| `age_text` | string | yes | empty string | yes when present |
| `sex` | `male` / `female` / `unknown` / source text | yes | `unknown` | yes when present |
| `weight_kg` | number or null | yes | null | yes when present |
| `weight_text` | string | yes | empty string | yes when present |
| `source_refs_by_field` | object | yes | empty object | n/a |

Notes:
- Do not infer age, sex, or weight from weak clues.
- Height, body surface area, pregnancy, and lactation remain optional/backlog unless a launch target requires them.

### encounter_context

| Field | Type | Required key | Missing value | Source refs |
| --- | --- | --- | --- | --- |
| `admission_time` | string | yes | empty string | yes when present |
| `discharge_time` | string | yes | empty string | yes when present |
| `encounter_phase` | `admission` / `inpatient` / `discharge` / `outpatient` / `unknown` | yes | `unknown` | yes when present |
| `source_refs_by_field` | object | yes | empty object | n/a |

Notes:
- The value may preserve source text when normalization is unsafe.
- Do not infer discharge status from absence of discharge records.

### medication_orders

Each item:

| Field | Type | Required key | Missing value | Source refs |
| --- | --- | --- | --- | --- |
| `order_id` | string | yes | generated local id | no |
| `raw_name` | string | yes | skip item if absent | yes |
| `normalized_name` | string | yes | empty string | no, unless separately sourced |
| `dose_value` | number or null | yes | null | yes when present |
| `dose_unit` | string | yes | empty string | yes when present |
| `dose_text` | string | yes | empty string | yes when present |
| `frequency` | string | yes | empty string | yes when present |
| `route` | string | yes | empty string | yes when present |
| `start_time` | string | yes | empty string | yes when present |
| `stop_time` | string | yes | empty string | yes when present |
| `phase` | `home` / `admission` / `inpatient_active` / `temporary` / `discharge` / `unknown` | yes | `unknown` | yes when present |
| `status` | `active` / `stopped` / `changed` / `unknown` | yes | `unknown` | yes when present |
| `source_refs` | list | yes | empty list | n/a |

Notes:
- `raw_name` is the source-preserving field. `normalized_name` must not replace it.
- Do not include duration, PRN, explicit indication, or reason-for-change fields in the v0 contract.
- Empty optional values are allowed; fake precision is not allowed.
- `phase` may legitimately remain `unknown` when the only source marker is a generic extraction source such as `segment_llm` or `merged`.
- `phase="discharge"` is supported when the item comes from `discharge_medications` or an explicit discharge source marker.

### key_labs

Each item:

| Field | Type | Required key | Missing value | Source refs |
| --- | --- | --- | --- | --- |
| `lab_id` | string | yes | generated local id | no |
| `name` | string | yes | skip item if absent | yes |
| `value_text` | string | yes | empty string | yes when present |
| `value_num` | number or null | yes | null | yes when present |
| `unit` | string | yes | empty string | yes when present |
| `time_text` | string | yes | empty string | yes when present |
| `reference_range` | string | yes | empty string | yes when present |
| `abnormal_flag` | `high` / `low` / `normal` / `abnormal` / `unknown` | yes | `unknown` | yes when present |
| `source_refs` | list | yes | empty list | n/a |

Notes:
- Keep labs as a flat list.
- Do not persist renal/hepatic/coagulation/infection/electrolyte buckets in v0.
- Renal-function support is recognized by the presence of Scr/Cr, eGFR, or CrCl in the flat list.

### missingness

Each item:

| Field | Type | Required key |
| --- | --- | --- |
| `key` | enum | yes |
| `status` | `unknown` / `not_applicable` / `conflicting` | yes |
| `related_path` | string | yes |
| `detail` | string | yes |
| `source_refs` | list | yes |

V0 keys:
- `missing_age`
- `missing_sex`
- `missing_weight`
- `missing_renal_function_lab`
- `missing_medication_order_core_fields`

Minimal rules:
- `missing_age`: no explicit age and no birth-date-derived age can be found.
- `missing_sex`: no explicit sex/gender field can be found.
- `missing_weight`: no explicit body weight value can be found.
- `missing_renal_function_lab`: no Scr/Cr, eGFR, or CrCl value can be found in `key_labs`.
- `missing_medication_order_core_fields`: one or more medication orders are missing dose, frequency, or route; include the order id/name and missing parts.

## Contract Gate

Do not mutate `generic_clinical_facts_contract_v1`.

If implementation is approved, add a dedicated `pharmacy_l1_core_v0_contract`.

Proposed contract rules:
- The pharmacy contract required paths are limited to `patient_facts.pharmacy_core.*`.
- The pharmacy contract does not introduce non-`patient_facts.pharmacy_core.*` required paths in v0.
- Validator-level APIs may accept multiple active contract ids and treat required facts as the union.
- Current v0 authoring/persistence paths that carry only a single `facts_contract_id` must not claim full mixed-contract skill authoring until a follow-up broadens the draft/version schema.
- Generic-only skills must not gain access to pharmacy-only fact paths by accident.

Proposed manifest envelope:
- `contract_id`
- `contract_name`
- `source_schema_id`
- `required_facts`
- `fact_groups`
- `section_result_contract`
- `checklist_files`

Do not add a new long-term clinical facts schema as part of this contract.

## Validator Gate

Status: user-approved policy on 2026-05-19; implemented in the current branch.

Use contract-aware path policy, not a global `pharmacy_core` whitelist.

Decisions:
- Keep the current generic runtime fact whitelist unchanged.
- Add a scoped allow policy: `pharmacy_l1_core_v0_contract` allows `patient_facts.pharmacy_core.*`.
- Generic-only skills must not gain access to `patient_facts.pharmacy_core.*`.
- Validator/compiler entrypoints that receive multiple active contract ids treat required facts as the union.
- v0 validates the legal prefix only. It does not micromanage nested schema paths such as individual `medication_orders[].dose_value` fields.

Minimum behavior:
- Generic-only validation rejects `patient_facts.pharmacy_core.*`.
- Pharmacy-contract validation accepts only approved `patient_facts.pharmacy_core.*` paths.
- Multi-contract validator/compiler calls treat required facts as the union.
- Tests cover generic-only, pharmacy-only, validator/compiler mixed-contract calls, and invalid pharmacy path cases.

This likely affects:
- `backend/app/services/facts_contract_validator.py`
- `backend/app/blueprint/validator.py`
- readiness / publish / compile call sites that need to pass active contract ids into fact-path validation

## Final Projection Gate

Status: user-approved policy on 2026-05-19; implemented in the current branch.

Decision:
- Build `pharmacy_core` at the end of `extract_patient_facts`, after medication/lab normalization and before assigning `state["patient_facts"]`.
- Build `patient_facts.pharmacy_core` from the same normalized medications, lab results, source references, and patient context used to build the current top-level `patient_facts_v2` fields.
- Persisting `case_structured_facts.patient_facts_json` must remain a save operation, not a hidden business transformation step.

Rules:
- Do not run independent extractors that separately fill old fields and `pharmacy_core`.
- Do not add a separate graph node or independent LLM extractor for `pharmacy_core` in v0.
- Do not allow post-projection mutators to change only `patient_facts.medications` or only `patient_facts.pharmacy_core.medication_orders`.
- Any future use of `backend/app/nlp/medical_ner.py::enrich_patient_facts_with_ner` must happen before final projection, update both sides, or trigger projection rebuild.

Required regression tests:
- `pharmacy_core.medication_orders` and top-level `medications` share name-level mapping where both emit the same medication.
- `pharmacy_core.key_labs` and top-level `lab_results` share name-level mapping where both emit the same lab.
- A post-projection single-sided medication mutation fails validation.

## Measurement Gate

Status: complete for the current local implementation proxy; true PDF extractability remains deferred.

Measurement outputs should be recorded in:
- `tasks/pharmacy-l1-v0-gate-measurement-2026-05-19.md`

### JSON Size Measurement

Before implementation, run a read-only measurement of current `case_structured_facts.patient_facts_json` sizes.

Required report:
- row count
- mean bytes
- p50 bytes
- p95 bytes
- max bytes
- estimated p95 growth after `pharmacy_core`

Pass condition:
- Size growth is understood and does not create unacceptable read/write overhead.

Current local result on 2026-05-19:
- row_count: 250
- p50: 4,552 bytes
- p95: 91,051 bytes
- max: 141,475 bytes
- rows > 8KB: 52
- proxy added p95 after `pharmacy_core`: 33,439-45,542 bytes, depending on compact evidence-anchor scenario
- proxy projected total p95 after `pharmacy_core`: 118,110-129,309 bytes
- actual implementation projection rerun after P0 fixes: 252 current local ready rows
- actual implementation projection added p95: 29,587 bytes
- actual implementation projection total p95: 110,349 bytes
- actual implementation selected `key_labs`: 875 items across 252 cases; p95 27 per case; max 99 per case
- actual implementation projected medication orders: 2,283 items across 252 cases; p95 55 per case; max 62 per case
- actual implementation consistency error cases: 0

Conclusion:
- Current JSON size is already non-trivial.
- Do not duplicate long evidence quotes in `pharmacy_core`.
- Do not let `key_labs` become an unbounded copy of every `lab_results` row.
- The actual selected-`key_labs` implementation is smaller than the broad all-labs proxy, but still volume-sensitive.

### Field Extractability Measurement

Before implementation, sample representative deidentified case PDFs or existing structured cases.

Minimum sample:
- 10-20 cases if available.

Measure:
- age
- sex
- weight
- medication raw name
- dose
- dose unit/text
- frequency
- route
- start/stop time
- phase/status
- renal labs: Scr/Cr, eGFR, CrCl
- lab value/unit/time/source refs

Suggested interpretation:
- Below 30% extractability: do not make the field a v0 launch dependency.
- 30%-50%: allow optional shape only if missingness is explicit.
- Above 50%: eligible for v0 if evidence discipline and implementation approval pass.

Existing structured-data proxy result on 2026-05-19:
- age/sex/weight structured key coverage: 0/250 cases.
- medication name case coverage: 169/250 cases, 67.6%.
- medication dose case coverage: 97/250 cases, 38.8%.
- medication frequency case coverage: 100/250 cases, 40.0%.
- medication route case coverage: 97/250 cases, 38.8%.
- lab_results case coverage: 69/250 cases, 27.6%.
- renal-lab candidate case coverage: 54/250 cases, 21.6%.
- top-level `source_refs` coverage: 247/250 cases, 98.8%.

Interpretation:
- Existing structured facts support Medication Order Core direction.
- Existing structured facts do not already provide patient basics.
- Key labs need explicit missingness and careful source anchoring.
- Actual implementation projection has been completed against existing structured facts; true PDF extractability remains unclaimed until representative samples exist.
- `phase` is not a launch dependency in this proxy. It is expected to remain `unknown` unless the normalized source supports admission/home/inpatient/temporary/discharge context.

Gate decision on 2026-05-19:
- Accept the existing structured-data proxy measurement as the pre-implementation field-extractability basis for starting a narrow v0.
- Do not treat this as proof of true PDF extractability.
- Keep age, sex, weight, renal labs, and medication core-field gaps explicit through `missingness`.
- Accept the post-implementation structured projection as the current local measurement substitute while deidentified PDFs are unavailable.
- Require true PDF or replay-based extractability measurement before merge, once implementation can project `pharmacy_core` without emitting raw patient text into committed artifacts.

## Clinical Signoff Gate

Status: removed as implementation/merge hard gate by user decision on 2026-05-19.

Decision:
- Do not require hospital pharmacist, clinical pharmacist, or prescribing clinician signoff before implementation or merge of Pharmacy L1 v0.
- This removal applies to the L1 v0 engineering substrate only.
- The project must not claim the L1 v0 field semantics are clinically validated solely because the engineering gate passed.
- Future production rollout, externally facing clinical claims, or clinically prescriptive rules may define a separate clinical acceptance gate.

Non-blocking recommendation:
- Keep field examples reviewable for future clinical/pharmacist feedback when such review becomes available.

## Consistency Test Gate

Implementation must include tests for:
- top-level `patient_facts.medications` and `pharmacy_core.medication_orders` are generated from the same normalized source.
- every `pharmacy_core.medication_orders[].raw_name` maps to at least one top-level medication item when top-level medications are emitted.
- many-to-one refinement is allowed, such as several pharmacy orders mapping to one coarse top-level medication.
- one-to-zero drift is not allowed.
- every `pharmacy_core.key_labs[]` item maps, when emitted, to a top-level `lab_results` item; source support is enforced by the consumer-side `source_refs` rule above.
- one-sided mutation after final projection fails a regression test.

## Implementation Slices After Gate Pass

These are the implemented slice boundaries for the current branch.

Current implementation is split conceptually as:

1. Contract and validator slice
   - Add `pharmacy_l1_core_v0_contract`.
   - Implement contract-aware path validation.
   - Add generic/pharmacy/mixed validation tests.

2. Schema/projector slice
   - Add `pharmacy_core` construction in the final projection point.
   - Keep old top-level fields compatible.
   - Add consistency tests.

3. Extraction and normalization slice
   - Populate patient basics, encounter context, medication orders, key labs, and missingness.
   - Preserve source refs.

4. Readiness and inspector slice
   - Make extracted `pharmacy_core` visible in debugging/inspection.
   - Add readiness signals for missingness and evidence anchors.

5. Smoke consumer slice
   - Add a tiny non-production smoke consumer or fixture for dose/frequency/route and renal-lab availability only if needed for verification.

## Explicit Non-Goals

Do not do in L1 v0:
- PPI five-dimensional judgment
- indication structured facts
- DDI pair facts
- drug-selection conclusions
- renal/hepatic/bleeding/infection risk signals
- medication reconciliation aggregate buckets
- clinical lab buckets
- canonical facts shadow
- HIS/LIS/PACS placeholders
- MPI or raw external payload storage
- new long-term `clinical_fact` table
- broad L2 typing rewrite

## Gate Pass Checklist

The gate passes only when all are true:
- [x] User confirms launch scope.
- [x] User confirms field contract candidate.
- [x] JSON size measurement is completed, and projected growth is understood.
- [x] Field extractability measurement is completed via local structured-data proxy; true PDF extractability is deferred and not claimed.
- [x] Contract-aware validator landing path is approved.
- [x] Final projection point is approved.
- [x] Consistency regression tests exist for name-level medication mapping, discharge medication projection, lab mapping, and post-projection single-sided mutation.
- [x] Clinical/pharmacist signoff hard gate is waived by user decision; no clinical-validation claim is implied.
- [x] User explicitly approves starting implementation.
