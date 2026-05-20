# Pharmacy Agent Fact Matrix and L1 Field Backlog - 2026-05-19

This is a long-term planning map, not an implementation plan.

Purpose:
- Keep future pharmacy-agent fact needs visible so they are not rediscovered one skill at a time.
- Separate "known future need" from "approved for L1 v0 implementation".
- Prevent Pharmacy L1 Core v0 from expanding into a broad clinical data platform.
- Provide the intake checklist for future pharmacy skills before code or prompt work starts.

Related files:
- `tasks/pharmacy-l1-core-v0-design-2026-05-19.md`
- `tasks/clinical-data-architecture-decision-ledger-2026-05-19.md`
- `tasks/pharmacy-first-agent-intake-2026-05-20.md`
- `backend/app/skills_runtime/prescription_review_engine/dimensions.py`

## How This File Relates to L1 Core v0

This file is the upper-bound map.

`pharmacy-l1-core-v0-design-2026-05-19.md` is the current small implementation boundary.

`clinical-data-architecture-decision-ledger-2026-05-19.md` records which decisions are active, deferred, or explicitly not now.

Rules:
- A row in this matrix is not a launch commitment.
- A field in this backlog is not automatically approved for L1.
- A field moves into L1 only through the promotion rules below.
- Derived clinical judgments should stay in agent reasoning or L2 unless there is a separate decision to persist them.

## Status Values

- `v0_core`: belongs in the current Pharmacy L1 Core v0 if implementation is approved and gates pass.
- `v0_optional_shape`: may exist in v0 shape when present, but must not be required by v0 launch targets.
- `v0x_candidate`: plausible next minor expansion after a real agent need, sample extractability, evidence anchors, and clinical signoff.
- `v1_candidate`: important but too semantically broad or unstable for v0/v0.x.
- `existing_top_level`: already present in current `patient_facts_v2`; do not duplicate into `pharmacy_core` without a new reason.
- `agent_or_L2`: should be derived by an agent, rule layer, KB reasoning, or future L2; do not persist as L1 v0.
- `external_integration`: belongs with structured input, HIS/LIS/PACS, MPI, or canonical facts; not in current L1 work.
- `do_not_add_to_L1`: explicitly not an L1 fact.

## Existing Anchors

Current first-agent intake:
- `tasks/pharmacy-first-agent-intake-2026-05-20.md` recommends `Medication Order Safety v0` as the first launch-target candidate: dose/frequency/route checks plus renal-function dose-adjustment checks when source-backed facts and bounded rules exist.
- This intake does not approve new L1 fields and does not turn PPI five-dimensional review into the first L1 consumer.

Current table-batch PPI work already names five review dimensions in code:
- indication
- drug_selection
- duplicate_medication
- dose_route_frequency
- ddi

Those dimensions are useful as planning vocabulary, but they are not all L1 v0 launch targets.

Current case-PDF `patient_facts_v2` already contains broad top-level facts such as diagnoses, medications, medication changes, lab results, allergies, comorbidities, adverse events, discharge medications, and missing fields. Pharmacy L1 v0 should not duplicate all of that. It should add a medication-review-friendly shape only where current fields are too coarse.

## Candidate Pharmacy Capabilities

| Capability / future agent | Needed facts | L1 placement | Notes |
| --- | --- | --- | --- |
| Dose / frequency / route review | medication name, dose, dose unit/text, frequency, route, source_refs | `v0_core` via `medication_orders` | Strong first-launch candidate. Does not require L2 if rules and evidence are bounded. |
| Renal-function dose adjustment | medication order facts, age, sex, weight, Scr/Cr/eGFR/CrCl labs, source_refs | `v0_core` plus `key_labs`; renal interpretation stays agent/rule-side | Strong first-launch candidate. Renal impairment signal should not be persisted in L1. |
| Hepatic-function dose or contraindication review | medication order facts, hepatic labs, diagnoses, source_refs | `v0x_candidate` for hepatic lab coverage; interpretation stays agent/rule-side | Do not add hepatic risk signal to L1. Need sample evidence and pharmacist signoff. |
| Duplicate therapy review | medication name, normalized name/class, phase/status, source_refs | `v0_core` for order facts; medication class is `agent_or_L2` unless deterministic dictionary is approved | Avoid persisting duplicate-therapy conclusion in L1. |
| Drug-drug interaction review | medication list, normalized names/classes, timing/phase, DDI knowledge base, source_refs | order facts in `v0_core`; interaction pairs are `agent_or_L2` | DDI catalog belongs in KB/rule assets, not patient L1 facts. |
| Allergy / ADR / contraindication review | allergies, adverse events, medication orders, diagnoses, source_refs | current top-level fields now; structured allergy/ADR is `v0x_candidate` | Do not duplicate top-level allergy/adverse_event until a consumer needs structure. |
| Indication / necessity review | diagnosis/problem context, explicit source indication if present, medication orders, KB/rules | `existing_top_level` plus `agent_or_L2`; structured indication is `v1_candidate` | L1 v0 does not guarantee indication. Agent should derive from evidence or return `insufficient_info`. |
| Medication selection / special population review | diagnoses, patient basics, pregnancy/lactation, age/weight, renal/hepatic labs, medication orders | basics/order/labs in L1; selection judgment is `agent_or_L2` | Pregnancy/lactation can be v0 optional shape but should not drive v0 launch unless sample support exists. |
| Antimicrobial stewardship | antimicrobial orders, diagnosis/infection context, temperature/WBC/CRP/PCT, cultures/pathogens, renal function, duration | labs/order primitives are reusable; pathogen/culture/duration are `v0x_candidate` or `v1_candidate` | High clinical-signoff burden. Do not force into v0. |
| PPI/SUP review | PPI/P-CAB/H2RA orders, diagnoses, GI bleeding/ulcer/Hp/SUP context, dose/frequency/route, DDI pairs | PPI five dimensions are planning axes; L1 v0 only provides order/lab primitives | Existing table-batch PPI path has its own facts contract and deterministic dictionaries. Do not merge that into case-PDF L1 by default. |
| Anticoagulant / antiplatelet safety | medication orders, diagnosis/indication, renal function, INR/PT/APTT/PLT/Hb, bleeding/procedure context | order/lab primitives reusable; bleeding/procedure context is `v0x_candidate` or agent-derived | Avoid persisting bleeding-risk signal in L1. |
| Discharge medication reconciliation | home/inpatient/discharge medication orders, phase/status, medication_changes, discharge list | `medication_orders[].phase/status` can support later derivation; persisted reconciliation is not v0 | Do not persist aggregate reconciliation buckets. |
| Therapeutic monitoring / follow-up | medication orders, relevant labs, monitoring plan, follow-up plan, timing | order/lab primitives reusable; monitoring plan is `v1_candidate` | Often requires guideline-specific reasoning and follow-up text interpretation. |
| High-alert medication safety | medication orders, patient basics, renal/hepatic/electrolyte/glucose/coag labs, diagnosis context | primitives reusable; drug-specific risk judgment is `agent_or_L2` | Could become multiple dedicated agents rather than one giant L1 expansion. |

## L1 Field Backlog

| Field group | Fields / examples | Status | Primary consumers | Promotion trigger |
| --- | --- | --- | --- | --- |
| Patient basics hard core | age, sex, weight_kg | `v0_core` | renal dosing, dose/kg review, special population review | Must pass sample extractability and clinical signoff. |
| Patient basics optional | height_cm, body surface area, pregnancy/lactation status | `v0_optional_shape` | BSA dosing, pregnancy/lactation contraindication review | Promote only if a launch target depends on it and source extractability is acceptable. |
| Encounter context | admission_time, discharge_time, encounter_phase | `v0_optional_shape` | phase-aware medication review, discharge reconciliation | Keep values optional; define enums before implementation. |
| Medication order core | raw_name, normalized_name, dose_value, dose_unit, dose_text, frequency, route, source_refs | `v0_core` | dose/frequency/route, duplicate therapy, DDI, renal dosing | Must retain raw text and evidence. Normalization must not replace raw name. |
| Medication order phase/status | start_time, stop_time, phase, status | `v0_optional_shape` | reconciliation, duplicate therapy, inpatient/discharge comparison | Values may be empty/unknown. Do not infer without evidence. |
| Medication order sparse details | duration, PRN, explicit indication text, reason for change | `v0x_candidate` | duration checks, PRN appropriateness, indication review | Only promote after sample extractability and evidence anchor review. |
| Key labs flat list | name, value, unit, time, reference_range, abnormal_flag, source_refs | `v0_core` | renal dosing, hepatic review, anticoag safety, monitoring | Keep flat. Do not persist clinical buckets. |
| Renal labs | Scr/Cr, eGFR, CrCl, BUN | `v0_core` inside flat key_labs | renal dosing | Missingness in v0 only checks Scr/Cr/eGFR/CrCl availability. |
| Hepatic labs | ALT, AST, ALP, GGT, TBil/DBil, albumin | `v0x_candidate` inside flat key_labs | hepatic dose/contraindication review | Promote when hepatic-focused agent is selected. Do not persist hepatic impairment signal. |
| Coagulation / hematology labs | INR, PT, APTT, PLT, Hb | `v0x_candidate` inside flat key_labs | anticoag/antiplatelet safety, bleeding review | Promote with anticoag or bleeding-safety agent. |
| Electrolyte / glucose / lipid labs | K, Na, Mg, Ca, glucose, HbA1c, LDL-C, TG | `v0x_candidate` or `v1_candidate` inside flat key_labs | high-alert meds, diabetes/lipid review | Promote per specific agent, not as generic lab expansion. |
| Diagnoses / comorbidities | current top-level diagnoses and comorbidities | `existing_top_level` | indication, selection, contraindication, special population review | Do not duplicate into `pharmacy_core` v0. |
| Allergies / ADR | current top-level allergies and adverse_events; future structured allergy/ADR records | current data is `existing_top_level`; structured form is `v0x_candidate` | allergy/contraindication review | Promote only when structure is required and evidence anchors are defined. |
| Medication class / ingredient | PPI, P-CAB, antibiotic, anticoagulant, antiplatelet, etc. | `agent_or_L2` initially | duplicate therapy, DDI, class-specific review | Use deterministic dictionaries/rules first; do not persist broad class tags in L1 v0. |
| Indication structure | drug-to-indication relation, reason for use | `v1_candidate` | indication/necessity review | Needs stronger semantic model and clinical signoff. Do not make v0 depend on it. |
| DDI pair facts | interacting pair, mechanism, severity, management | `agent_or_L2` | DDI agent | Belongs in DDI KB/rules and evidence-bound reasoning, not patient L1 facts. |
| Risk signals | renal impairment, hepatic impairment, bleeding risk, infection risk, cardiovascular risk, diabetes signal | `do_not_add_to_L1` | multiple agents | Derived judgments. Keep in agent reasoning or future L2. |
| Procedure / surgery context | procedure date/type, perioperative medication relevance | `v1_candidate` | anticoag, antiplatelet, perioperative medication review | Needs stronger section semantics and samples. |
| Culture / pathogen / antimicrobial context | cultures, pathogen, susceptibility, infection site | `v1_candidate` | antimicrobial stewardship | High semantic and evidence burden; not part of general L1 v0. |
| Monitoring plan | required follow-up labs, monitoring interval, therapeutic drug monitoring | `v1_candidate` | monitoring/follow-up agent | Often guideline-specific; do not persist as generic L1 until consumers exist. |
| External identifiers / raw structured payload | internal patient_id, MPI, raw HIS/LIS/PACS payload | `external_integration` | future structured ingest | Explicitly outside current L1. |

## Promotion Rules

A field can move from backlog into L1 only when all of these are true:
- A named pharmacy capability or skill needs it.
- Existing L1 fields cannot reliably derive it.
- It is an original or near-original fact, not a clinical judgment signal.
- It can carry `source_refs` or an equivalent evidence anchor.
- It has acceptable sample extractability on representative deidentified cases.
- It has a compatibility plan for existing `patient_facts_v2` readers and contracts.
- It has pharmacist/clinician signoff if the semantics are clinical.
- Its JSON-size impact is acceptable.

Suggested extractability gates:
- Below 30% on representative cases: do not promote.
- 30%-50%: promote only as optional shape and only if the agent handles missingness explicitly.
- Above 50%: eligible for v0/v0.x if evidence and signoff pass.

## Skill Intake Checklist

Before starting a new pharmacy skill or agent:
- Name the capability and intended launch scope.
- List every fact the skill needs.
- Mark each fact as already available, in `pharmacy_core`, backlog candidate, agent-derived, or out of scope.
- If a new L1 field is requested, fill a field proposal with consumer, evidence source, sample extractability, signoff owner, and compatibility impact.
- Decide whether missing data should produce `insufficient_info` instead of adding a new L1 field.
- Update this matrix before implementation work starts.

## Current V0 Boundary Reminder

The current L1 v0 design should stay focused on:
- patient basics needed by medication review
- encounter context when present
- medication order primitives
- flat key lab items
- small pharmacy-specific missingness
- field-level source evidence

The current L1 v0 design should not include:
- persisted `risk_context` signals
- persisted medication reconciliation aggregates
- clinical lab buckets
- DDI pair facts
- indication structure
- HIS/LIS/PACS placeholders
- canonical facts shadow
- long-term `clinical_fact` tables

## Review Cadence

Use this file at three moments:
- Before a new pharmacy skill is planned.
- Before a Pharmacy L1 v0.x/v1 field is promoted.
- After a clinical review or sample extractability study changes the assumptions.

This file should be updated by deliberate field-status changes, not by opportunistic implementation work.
