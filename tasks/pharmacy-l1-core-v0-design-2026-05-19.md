# Pharmacy L1 Core v0 Design - 2026-05-19

This is a design plan, not an implementation plan. No runtime code, prompt, schema, or database change should start from this file without explicit user confirmation.

Related planning map:
- `tasks/pharmacy-agent-fact-matrix-and-l1-field-backlog-2026-05-19.md`
- `tasks/pharmacy-l1-v0-implementation-gate-2026-05-19.md`

## Purpose

The next product direction is a broad set of pharmacy-related agents. That makes L1 patient facts important enough to design now, but not broad enough to justify a full clinical data platform rewrite.

The goal is a shared Pharmacy L1 Core v0 fact layer that supports medication review agents across common axes:
- indication and treatment necessity
- medication selection
- duplicate therapy
- dose, frequency, route, duration, and timing
- renal/hepatic/lab-dependent dosing checks
- contraindication, allergy, adverse reaction, and high-risk medication context
- drug interaction and monitoring context
- admission, inpatient, discharge, and home-medication comparison

These axes are the long-term map, not all launch targets. First-class launch targets must be selected through the implementation gate before code starts.

## Current Code Baseline

Current extraction output is `patient_facts` in `backend/app/graph/nodes/extract_patient_facts.py`.

The current segment extraction template includes:
- `diagnoses`
- `medications`
- `medication_changes`
- `adverse_events`
- `lab_results`
- `vitals`
- `procedures`
- `course_events`
- `allergies`
- `comorbidities`
- `chief_complaint`
- `discharge_medications`
- `followup_plan`

The final runtime payload currently writes `schema_version: patient_facts_v2` and includes:
- `chief_complaint`
- `known_allergies`, `allergies`, `comorbidities`
- `diagnoses`
- `medications`
- `medication_timeline`
- `medication_changes`
- `adverse_events`
- `discharge_medications`
- `followup_plan`
- `lab_results`, `vitals`, `procedures`, `course_events`
- `document_profile`, `clinical_flags`, `document_signals`, `missing_fields`, `source_refs`

Persistence is currently JSON-based:
- `case_structured_facts.patient_facts_json`
- `case_structured_facts.clinical_facts_json`

So the first implementation, if approved later, should be additive JSON inside `patient_facts_json`, not new database columns.

## Decision

Move L1 from generic deferred cleanup to active Pharmacy L1 Core v0 design.

This is not a decision to build:
- canonical facts shadow
- HIS/LIS/PACS producers
- MPI or raw external payload storage
- a long-term `clinical_fact` table
- a broad all-specialty clinical schema

## Storage Model

Recommended first implementation shape, pending approval:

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

Rules:
- Keep existing top-level `patient_facts_v2` fields compatible.
- Add `pharmacy_core` as an additive nested object.
- Do not rename existing fields in the first pass.
- Do not add DB columns for each field.
- Treat persistence in `patient_facts_json` as durable case-level structured facts.
- Keep field-level evidence/provenance where possible.

## Compatibility Decision

Use controlled dual-write for v0.

Existing top-level fields remain available for current generic readers and contracts:
- `patient_facts.medications`
- `patient_facts.medication_timeline`
- `patient_facts.medication_changes`
- `patient_facts.discharge_medications`
- `patient_facts.lab_results`
- `patient_facts.allergies`
- `patient_facts.comorbidities`
- `patient_facts.missing_fields`

Pharmacy-specific agents should prefer `patient_facts.pharmacy_core.*` only after the pharmacy contract exists and the agent explicitly declares that contract.

Reader priority:
- Generic-only or legacy skills continue to read existing top-level fields.
- Pharmacy-contract skills read `pharmacy_core` for medication orders and pharmacy key labs.
- If a skill declares both the generic contract and the pharmacy contract, required facts are the union; pharmacy-specific checks use `pharmacy_core`, while generic sections may still use the top-level fields.
- A skill with no pharmacy contract must not silently switch to `pharmacy_core`.

Implementation rule for later:
- Do not run separate extractors that independently fill old fields and `pharmacy_core`.
- Generate old fields and `pharmacy_core` from the same extraction/normalization result.
- Add consistency tests so the same medication or lab evidence does not drift between old fields and `pharmacy_core`.
- Do not freeze or remove old fields in v0.
- Define one final projection point before `case_structured_facts.patient_facts_json` persistence. After that projection, no mutator may change only one side of the dual-write pair.

Post-extraction mutator inventory:
- `backend/app/nlp/medical_ner.py::enrich_patient_facts_with_ner` mutates `patient_facts["medications"]`.
- Current code search on 2026-05-19 did not find a direct main-workflow call to that function, but any future activation would threaten dual-write consistency.
- Implementation must either run such mutators before the final projection, update both top-level fields and `pharmacy_core`, or prohibit them after final projection.
- Add a regression check that fails if a later step changes `patient_facts.medications` without rebuilding or validating `patient_facts.pharmacy_core.medication_orders`.

## Contract Layer Decision

Do not mutate `generic_clinical_facts_contract_v1` into a pharmacy contract.

Create a dedicated `pharmacy_l1_core_v0_contract` when implementation is approved. That contract may declare paths such as:
- `patient_facts.pharmacy_core.patient_basics`
- `patient_facts.pharmacy_core.encounter_context`
- `patient_facts.pharmacy_core.medication_orders`
- `patient_facts.pharmacy_core.key_labs`
- `patient_facts.pharmacy_core.missingness`

Validator decision:
- Use contract-aware validation.
- Do not broadly add `pharmacy_core` to a global generic whitelist in a way that lets generic contracts declare pharmacy paths.
- `patient_facts.pharmacy_core.*` is valid only when the active facts contract set includes `pharmacy_l1_core_v0_contract`.
- Generic contract paths and pharmacy contract paths may be combined by union when a skill explicitly declares both contracts.
- Implementation impact must include `facts_contract_validator`, blueprint fact-path validation/compilation if pharmacy paths are used by reasoning schemas, and focused tests for generic-only, pharmacy-only, and mixed-contract skills.
- Do not migrate existing generic-contract skills unless they explicitly become pharmacy-core consumers.

## Axis Mapping

| Pharmacy agent axis | Current field to preserve | Pharmacy L1 Core v0 field |
| --- | --- | --- |
| indication and treatment necessity | `diagnoses`, `comorbidities`, `medications` | v0 does not guarantee an indication field; agents must derive from evidence or return `insufficient_info` |
| medication selection | `diagnoses`, `medications`, `lab_results` | `medication_orders`, `key_labs` |
| duplicate therapy | `medications`, `medication_timeline` | `medication_orders` |
| dose/frequency/route checks | `medications` | `medication_orders[].dose_*`, `frequency`, `route` |
| renal/hepatic/lab-dependent dosing | `lab_results` | `key_labs` flat list |
| allergy and adverse reaction context | `allergies`, `adverse_events` | use existing top-level fields in v0 |
| home/inpatient/discharge comparison | `medication_changes`, `discharge_medications`, `medication_timeline` | `medication_orders[].phase` and `status`; no persisted reconciliation aggregate |

## Data Source

Initial source:
- parsed/OCR text from uploaded case PDF
- existing extracted sections/pages/chunks already used by the case workflow
- manual case context only where it is already explicitly supplied

Not initial source:
- HIS/LIS/PACS interfaces
- external raw payloads
- assumed coded medication/lab feeds

Future structured inputs can map into the same Pharmacy L1 Core shape later, but that should be a separate integration decision.

## Proposed Field Groups

### 1. Patient Basics for Pharmacy

Minimal fields that commonly affect medication judgment:
- age or birth-date-derived age, if present
- sex, if present
- weight_kg, if present
- height_cm or body surface area, only if present
- pregnancy or lactation status, if present

Do not infer missing basics from weak clues. Represent missing values explicitly.

### 2. Encounter Context

Minimal encounter timing fields, only if present:
- admission_time
- discharge_time
- encounter_phase

Do not mix these into patient basics. These describe the encounter, not the patient.

### 3. Medication Orders

A medication order record should preserve both raw text and normalized structure.

Core fields:
- raw_name
- normalized_name, if available
- dose_value
- dose_unit
- dose_text
- frequency
- route
- start_time
- stop_time
- phase: `home`, `admission`, `inpatient_active`, `temporary`, `discharge`, `unknown`
- status: `active`, `stopped`, `changed`, `unknown`
- source_refs

Important boundary:
- Normalized names can be useful, but they must not silently replace raw medication names.
- Dose/kg or renal-adjusted interpretations belong to downstream agent reasoning unless explicitly stated in source facts.
- `source_refs` lives on each medication order item.
- `start_time` and `stop_time` may be empty when not present in the source. The v0 contract requires the shape, not complete values.
- `status` is a coarse source-backed state. It must be `unknown` unless the source explicitly supports active/stopped/changed.
- Do not include sparse best-effort fields such as duration, PRN, indication, or reason for change in the v0 contract. Agents can derive those from source evidence when needed.

### 4. Medication Reconciliation

Do not persist a separate `medication_reconciliation` aggregate in v0.

Reason:
- `medication_orders[].phase` and `medication_orders[].status` already carry the primitive information.
- Persisted aggregate buckets such as home/admission/inpatient/discharge/new/stopped can drift from the order list.
- Many PDF cases will not support reliable classification beyond `unknown`.

Consumers may derive reconciliation views from `medication_orders` later.

### 5. Key Labs for Pharmacy

This is not a full LIS schema. It is a flat pharmacy-relevant lab list extracted from PDF evidence.

Per item:
- name
- value
- unit
- time
- reference_range, if present
- abnormal_flag, if present
- source_refs

Rules:
- Do not persist renal/hepatic/coagulation/infection/electrolyte buckets in v0.
- `time` may be source text when the PDF only provides relative timing such as "this morning".
- Consumers may derive renal, hepatic, coagulation, infection, electrolyte, glucose, or lipid views later.

### 6. Risk Context

Do not persist `risk_context` signals in v0.

Reason:
- Signals such as renal impairment, hepatic impairment, bleeding risk, infection, cardiovascular risk, and diabetes are derived judgments.
- Derived signals belong in downstream agent reasoning or a future L2 decision, not in Pharmacy L1 Core v0.
- Existing top-level `diagnoses`, `comorbidities`, `allergies`, and `adverse_events` remain available to consumers.

### 7. Missingness

Pharmacy agents should know when the source is incomplete.

Represent only the v0 core missingness set:
- missing_age
- missing_sex
- missing_weight
- missing_renal_function_lab
- missing_medication_order_core_fields

Use distinct meanings:
- `unknown`: not found in source
- `not_applicable`: clinically not applicable or explicitly absent
- `conflicting`: source contains inconsistent values

Minimal判定规则:
- `missing_age`: no explicit age and no birth-date-derived age can be found.
- `missing_sex`: no explicit sex/gender field can be found.
- `missing_weight`: no explicit body weight value can be found.
- `missing_renal_function_lab`: no Scr/Cr, eGFR, or CrCl value can be found in `key_labs`.
- `missing_medication_order_core_fields`: one or more medication orders are missing dose, frequency, or route; include the order index/name and missing parts.

Do not use `not_extracted` in v0. In practice it is too hard to distinguish from `unknown` without a separate extraction-coverage model.

`pharmacy_core.missingness` is pharmacy-specific and does not replace:
- `patient_facts.missing_fields`
- `clinical_facts.missing_critical_info`

Do not include missing indication, missing discharge medication list, missing allergy history, missing hepatic function, or missing medication phase in the v0 core set. Agents may derive or request those as case-specific insufficiency reasons.

## Evidence and Provenance

Every medication order and lab item should carry evidence where possible.

Minimum provenance fields:
- source_kind: `pdf_extracted`, `manual_context`, `rule_derived`, or future `structured_input`
- source_refs: page, section, chunk, quote, or existing source reference shape

Guardrail:
- A pharmacy agent may reason over a missing fact, but it must not present a non-`insufficient_info` conclusion as supported unless the conclusion has evidence.
- Do not add an `evidence_status` enum in v0. Evidence is determined by whether usable `source_refs` exist.
- Conflicting facts should be represented through `missingness` or explicit duplicate source_refs, not through a weak-evidence third state.

## Non-Goals

Do not do in Pharmacy L1 Core v0:
- do not add database columns for each L1 field
- do not introduce canonical facts shadow
- do not build HIS/LIS/PACS placeholders
- do not add MPI or change `patient_id_masked`
- do not create a long-term `clinical_fact` table
- do not build a full imaging, physical exam, history, or procedure schema
- do not rewrite L2 clinical typing
- do not persist `risk_context` signals in L1
- do not persist `medication_reconciliation` aggregate buckets
- do not bucket `key_labs` by clinical interpretation
- do not introduce `evidence_status`
- do not claim full clinical completeness

## Implementation Gate

Before any code change, require explicit confirmation on:
- first-class launch-target pharmacy agents that this L1 v0 must support, selected against the matrix/backlog file
- exact field groups
- compatibility rule for existing `patient_facts_v2`
- contract-layer plan: dedicated pharmacy contract plus validator behavior
- extraction source and minimum evidence anchor format for medication orders and lab values
- minimal sample set for regression
- current `case_structured_facts.patient_facts_json` size distribution and estimated p95 growth after `pharmacy_core`
- post-extraction mutator inventory and the final projection point
- missingness判定规则

No implementation is approved by this design file alone.

Clinical signoff policy:
- Clinical/pharmacist signoff is not an implementation or merge hard gate for Pharmacy L1 v0 by user decision on 2026-05-19.
- This applies to the L1 v0 engineering substrate only and does not certify clinical correctness.
- Do not claim full clinical validation from this design or implementation.
- Future production rollout, externally facing clinical claims, or clinically prescriptive rules may define a separate clinical acceptance gate.

Consistency Test Contract:
- Do not require equal list length between old top-level medication/lab fields and `pharmacy_core`; old fields may be coarser.
- Every `pharmacy_core.medication_orders[].raw_name` must be traceable to source evidence and should map to a top-level medication item when that item is emitted.
- Every `pharmacy_core.key_labs[]` item must be traceable to source evidence and should map to a top-level `lab_results` item when that item is emitted.
- A test must catch one-sided mutation of `patient_facts.medications` after `pharmacy_core.medication_orders` is built.
- Generic-only contract validation must reject pharmacy-only paths; pharmacy-contract validation must accept approved pharmacy paths.

## Suggested Development Slices After Approval

1. Compatibility decision slice:
   Finalize controlled dual-write behavior, post-extraction mutator handling, reader priority, and consistency tests.

2. Contract layer slice:
   Define `pharmacy_l1_core_v0_contract` and validator behavior without changing the generic contract.

3. Clinical review feedback slice:
   Optional, non-blocking collection of pharmacist/clinician feedback on field semantics when available.

4. Sample and size measurement slice:
   Re-run aggregate field extractability / size checks before merge. Use representative PDFs if available; otherwise use replay/projection without committing raw patient text.

5. Schema/spec slice:
   Define the `pharmacy_core` JSON shape, examples, and compatibility tests.

6. Extraction slice:
   Update extraction prompts and merge logic to populate only approved fields.

7. Evidence slice:
   Ensure medication orders and key labs retain source references.

8. Consumer slice:
   Wire one or two pharmacy agents to consume `pharmacy_core` and report missingness.

9. Inspector slice:
   Add or update debugging/inspection output so users can see what facts were extracted and what was missing.

## Open Questions

These should be answered before implementation, but not all at once:
- What sample cases are representative enough for regression?
- Should normalized medication names use the existing dictionary resources, or remain raw-only in v0?
