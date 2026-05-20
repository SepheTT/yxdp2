# Pharmacy First Agent Intake - 2026-05-20

This is an intake document, not an implementation plan.

Purpose:
- Choose a narrow first real pharmacy-agent target after Pharmacy L1 Core v0 landed.
- Check whether the merged `pharmacy_core` substrate is enough for that target.
- Record gaps as agent reasoning, KB/rule assets, future L1 promotion candidates, or out of scope.
- Prevent the first pharmacy agent from silently expanding L1 into a broad clinical data model.

Related files:
- `tasks/pharmacy-agent-fact-matrix-and-l1-field-backlog-2026-05-19.md`
- `tasks/pharmacy-l1-core-v0-design-2026-05-19.md`
- `tasks/pharmacy-l1-v0-readiness-followup-2026-05-20.md`
- `tasks/medication-order-safety-v0-implementation-plan-2026-05-20.md`
- `backend/app/chart_platform/presets/facts_contracts/pharmacy_l1_core_v0_contract/manifest.json`
- `backend/app/skills_runtime/prescription_review_engine/dimensions.py`

## Intake Result

Recommended first launch-target candidate:
- Medication Order Safety v0

Chinese product wording:
- 用法用量 / 频次 / 给药途径检查
- 肾功能相关剂量调整检查

This is intentionally narrower than a full PPI five-dimensional review.

Why this candidate:
- It uses the current Pharmacy L1 v0 core directly: `patient_basics`, `medication_orders`, `key_labs`, and `missingness`.
- It does not require persisted indication structure, DDI pair facts, medication reconciliation aggregates, L2 risk signals, canonical facts, or HIS/LIS/PACS inputs.
- It gives a realistic first consumer for `pharmacy_core` without pretending that L1 v0 is clinically complete.

Status:
- Suitable as the first intake candidate.
- Not approved for code implementation by this document alone.
- User confirmation is still required before writing agent code, prompts, rules, or UI changes.

## Launch Scope

The first agent should answer only these bounded questions:
- Is the medication order missing dose, frequency, or route?
- If a rule/KB asset defines allowed or concerning dose/frequency/route patterns for a drug, does the source-backed order match or violate that rule?
- If renal-function dosing rules exist for a drug and required patient/lab facts are present, is dose adjustment potentially needed?

The first agent must return `insufficient_info` when:
- medication order facts lack usable `source_refs`;
- dose, frequency, or route is missing for the order under review;
- renal dosing is requested but age, sex, weight, Scr/Cr/eGFR/CrCl, or the rule's required renal input is missing;
- the rule/KB asset does not define a bounded check for the medication.

## Explicit Non-Scope

Do not include these in the first agent:
- Full PPI five-dimensional judgment.
- Indication or treatment-necessity review.
- Drug-selection appropriateness.
- Drug-drug interaction pair judgment.
- Duplicate therapy judgment beyond raw order visibility.
- Hepatic-dose or hepatic-contraindication review.
- Antimicrobial stewardship.
- Discharge medication reconciliation.
- Pregnancy/lactation special-population review.
- Persisted renal/hepatic/bleeding/infection risk signals.
- New Pharmacy L1 fields.
- New database columns.
- Canonical facts shadow.
- HIS/LIS/PACS, MPI, raw payload storage, or a long-term `clinical_fact` table.

## Fact Intake Matrix

| Fact need | Current source | Current status | Intake decision |
| --- | --- | --- | --- |
| Medication raw name | `patient_facts.pharmacy_core.medication_orders[].raw_name` | Supported by L1 v0 | Use as primary medication identifier. |
| Medication normalized name | `patient_facts.pharmacy_core.medication_orders[].normalized_name` | Supported when available, sparse by nature | Use as helper only; never replace raw name silently. |
| Dose value/unit/text | `medication_orders[].dose_value`, `dose_unit`, `dose_text` | Supported, may be missing | Required for dose checks; missing value yields `insufficient_info`. |
| Frequency | `medication_orders[].frequency` | Supported, may be missing | Required for frequency checks; missing value yields `insufficient_info`. |
| Route | `medication_orders[].route` | Supported, may be missing | Required for route checks; missing value yields `insufficient_info`. |
| Order phase/status | `medication_orders[].phase`, `status` | Shape exists, often `unknown` | Not a launch dependency. Use only when explicitly source-backed. |
| Start/stop time | `medication_orders[].start_time`, `stop_time` | Shape exists, optional | Not a launch dependency for v0. |
| Patient age | `pharmacy_core.patient_basics.age_years` | Supported, may be absent | Required only for renal formulas/rules that need age. Missing yields `insufficient_info`. |
| Patient sex | `pharmacy_core.patient_basics.sex` | Supported, may be absent | Required only for renal formulas/rules that need sex. Missing yields `insufficient_info`. |
| Patient weight | `pharmacy_core.patient_basics.weight_kg` | Supported, often absent in proxy measurement | Required for weight-based dose or Cockcroft-Gault style rules. Missing yields `insufficient_info`. |
| Renal lab value | `pharmacy_core.key_labs[]` matching Scr/Cr/eGFR/CrCl/BUN-style names | Supported as flat labs, coverage is incomplete | Use when present and source-backed. Do not persist renal impairment signal. |
| Hepatic labs | `pharmacy_core.key_labs[]` may include hepatic names | Available as primitive labs when selected | Do not use as launch dependency. Hepatic review is future v0.x or separate agent. |
| Diagnoses/comorbidities | Current top-level `patient_facts.diagnoses`, `comorbidities` | Existing top-level facts | Context only. Do not create indication judgments in this first agent. |
| Allergies/ADR | Current top-level `allergies`, `adverse_events` | Existing top-level facts | Out of first-agent scope unless used only as displayed context. |
| Medication class | Deterministic dictionary, KB, or rule asset | Not an L1 v0 fact | Agent/rule-side asset. Do not persist broad class tags in L1. |
| DDI pair | DDI KB/rule asset | Not an L1 fact | Out of first-agent scope. |
| Indication relation | Source evidence plus reasoning | Not guaranteed by L1 v0 | Out of first-agent scope. Return `insufficient_info` if requested. |

## Evidence Contract

For every non-`insufficient_info` finding, the agent must cite:
- the medication order source evidence;
- the rule or KB evidence used for the judgment;
- the renal lab evidence when renal-dose reasoning is involved;
- patient age/sex/weight evidence when a formula or rule depends on them.

Important boundary:
- Empty `source_refs` means unsupported for evidence-bound conclusions.
- `source_refs` in v0 are support signals, not proof of value-level correctness by themselves.
- If an item has no usable `source_refs`, the agent must retrieve/cite raw evidence first or return `insufficient_info`.

## Rule and KB Dependency

Pharmacy L1 v0 only provides patient facts. It does not know whether a dose is correct.

Before implementation, this first agent still needs one of these rule sources:
- a small explicit medication rule set for the launch medication set;
- a curated KB document set with bounded dose/frequency/route and renal-adjustment criteria;
- an existing prescription-review rule engine asset if it can consume case-PDF facts.

Do not solve missing rule content by adding more L1 fields.

## Missingness Behavior

Use current `pharmacy_core.missingness` for user-visible insufficiency reasons:
- `missing_age`
- `missing_sex`
- `missing_weight`
- `missing_renal_function_lab`
- `missing_medication_order_core_fields`

The first agent may add run-local insufficiency explanations, but it should not request new persisted missingness keys for:
- missing indication;
- missing discharge medication list;
- missing hepatic function;
- missing allergy history;
- missing medication phase.

Those are either out of first-agent scope or future promotion candidates.

## What This Intake Does Not Prove

This intake does not prove:
- true PDF extractability across representative cases;
- clinical correctness of dose rules;
- clinical safety of renal-dose conclusions;
- readiness for PPI indication/drug-selection/DDI review;
- readiness for broad production rollout.

The current local measurements remain proxy measurements from existing structured facts and projection checks. Representative deidentified PDFs should still be used when available.

## Implementation Gate For This Agent

Before code starts, confirm:
- This is the intended first pharmacy-agent launch target.
- The first launch medication/rule set is known.
- The agent will use `pharmacy_l1_core_v0_contract`.
- Missing facts return `insufficient_info` rather than triggering L1 expansion.
- No new L1 fields are required for the first implementation.
- Empty item-level `source_refs` fail closed for supported findings.
- The initial validation set can be built without committing raw patient text, PHI-bearing filenames, or raw quotes.

## Future Promotion Notes

If a later pharmacy agent needs more fields, use the matrix promotion rules.

Likely future candidates:
- hepatic labs as launch dependency for hepatic-dose review;
- coagulation/hematology labs for anticoagulant or antiplatelet safety;
- structured allergy/ADR records for contraindication review;
- duration/PRN/reason-for-change if sample extractability supports them;
- deterministic item ids if cross-run diff becomes a product need.

Likely non-L1 items:
- DDI pair facts;
- duplicate therapy conclusion;
- indication necessity conclusion;
- renal impairment or hepatic impairment signal;
- bleeding risk or infection risk signal.

## Recommended Next Step

Ask the user to confirm whether `Medication Order Safety v0` is the first real agent.

If confirmed, the next artifact should be an implementation plan for that one agent, including:
- rule/KB source inventory;
- exact facts contract;
- fail-closed behavior;
- minimal test fixtures;
- inspector/debug output;
- no new L1 fields unless a separate field promotion proposal is approved.

Implementation plan:
- `tasks/medication-order-safety-v0-implementation-plan-2026-05-20.md`
- Revised direction: do not introduce a one-off `reasoning_mode` or graph branch for this agent. Product capability selection should happen through the product/method registry, while `reasoning_mode` remains an internal closed set.
