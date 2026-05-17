# PPI Table-Batch Five-Dimension Productization Plan

Date: 2026-05-10
Target repo: `yxdp2`
Status: Review-ready plan

## 1. Problem Statement

The current ProductRegistry and `clinical_table_batch` work has made the PPI table-batch product usable as a Pilot creation/runtime path:

- `clinical_table_batch_review` exists as a ProductRegistry entry.
- Excel/CSV input can be parsed with parser presets and table-cell provenance.
- table-batch runs are routed through `runtime_adapter="clinical_table_batch"`.
- PPI rule asset YAML files exist under `backend/app/skills_runtime/prescription_review_engine/data/`.
- ProductRegistry draft creation can persist `confirmation_answers`, `parser_preset`, facts contract, report template, and launch contract.

However, the currently executed runtime behavior is narrower than the clinical pharmacist expectation. The existing engine executes duplicate acid suppression and a small DDI subset, while the clinical requirement expects five review dimensions:

1. Indication
2. Drug selection
3. Duplicate medication
4. Dose / route / frequency
5. DDI

The correct next step is not to hard-code a PPI-specific pile of Python `if/else` rules. The next step is to productize a reusable table-batch clinical review substrate so future requests can be handled mostly by rule assets, normalized facts, curated dictionaries, fixtures, and signoff metadata.

## 2. Current Code Facts

### 2.1 Product Entry

`backend/app/services/skill_normalizer/product_registry_v1.py` defines:

- `product_id="clinical_table_batch_review"`
- `title="PPI 表格批量点评"`
- `review_type="ppi_medication_review"`
- `domain_variant="ppi_medication_review"`
- `runtime_adapter="clinical_table_batch"`
- `facts_contract_preset="ppi_prescription_facts_v1"`
- `report_template_preset="table_batch_report_v1"`
- `support_status="pilot"`
- `pilot_signoff_required=True`

### 2.2 Draft Creation

`backend/app/services/skill_normalizer/create_skill_from_plan.py` persists ProductRegistry-created table-batch drafts with:

- `authoring_bundle.product_id`
- `authoring_bundle.runtime_adapter`
- `authoring_bundle.confirmation_answers`
- `authoring_bundle.parser_preset`
- facts contract preset
- report template preset
- launch contract

The current table-batch parser preset requires:

- `patient_id`
- `medications.raw_name`

### 2.3 Parser and Facts

`backend/app/skills_runtime/prescription_review_engine/table_parser.py` supports:

- XLSX/XLS/CSV parsing
- sheet selection for workbook formats
- synthetic `Sheet1` for CSV
- column alias mapping
- merged-cell restoration
- table-cell evidence and provenance

`backend/app/skills_runtime/prescription_review_engine/facts.py` supports:

- grouping rows by `patient_id`
- PPI / P-CAB / H2RA / antiplatelet / watchlist classification
- dose parsing
- frequency normalization
- route normalization
- duration parsing
- indication keyword tags
- special population heuristic

### 2.4 Runtime Engine

`backend/app/skills_runtime/prescription_review_engine/engine.py` currently loads all `ppi_*.yaml` assets, but only executes hard-coded checks for:

- duplicate PPI or PPI + P-CAB
- clopidogrel + omeprazole or esomeprazole
- PPI + warfarin/digoxin watchlist

The YAML rule assets include five dimensions, but there is no general evaluator that executes the YAML trigger language.

### 2.5 Report

`backend/app/graph/nodes/generate_table_batch_report.py` produces a table-batch report and already has counters for:

- `duplicate_medication`
- `dose_out_of_range`
- `ddi_pair_hit`
- `indication_extracted`
- `drug_class_categorized`

The report path is ready for richer finding groups, but its counters and patient details need to be aligned with the five-dimension rule output.

## 3. Design Goals

1. Make the PPI table-batch product clinically useful for Pilot validation across the five requested dimensions.
2. Avoid a PPI-only hard-coded engine that forces future clinical requests to keep changing Python.
3. Preserve the core invariant: every non-`insufficient_info` finding must be backed by source evidence.
4. Preserve deterministic, testable, replayable screening as the primary judgment layer.
5. Use LLMs only as bounded explainers or grey-zone reviewers, not as the sole source of final “unreasonable prescription” counts.
6. Keep `supported` status gated by clinical signoff, curated rule assets, fixtures, and known-limit documentation.

## 4. Non-Goals

This plan does not attempt to:

- Claim full clinical signoff in the first implementation pass.
- Claim full DDI coverage without a curated or third-party DDI knowledge base.
- Let LLM output directly determine the final unreasonable prescription count.
- Replace ProductRegistry, launch contracts, parser presets, or table-cell provenance.
- Create a generic no-code clinical authoring studio in one step.
- Move Pilot assets directly to `support_status="supported"` without signoff metadata and validation evidence.

## 5. Key Product Principle

The future request path should be:

```text
ProductRegistry entry
→ input contract / parser preset
→ normalized facts
→ declarative rule assets
→ evidence-bound findings
→ optional bounded LLM explanation
→ report
→ clinical signoff / version governance
```

The future request path should not be:

```text
new clinical request
→ engineer edits core engine.py with another special-case branch
```

## 6. Target Architecture

### 6.1 Layer 1: Input and Parser Preset

Continue using ProductRegistry creator confirmation answers to bind:

- sheet name
- patient grouping key
- medication name column
- dose column
- frequency column
- route column
- diagnosis column
- department and metadata columns where available

For the uploaded sample `2026第一季度PPI处方点评表-上传.xlsx`, the correct mapping is:

```text
patient_id -> 序号
prescription_id -> 处方号
prescription_date -> 处方日期
gender -> 性别
age -> 年龄
department -> 科室
doctor_id -> 医生工号
diagnoses -> 诊断
medications.raw_name -> 通用名称
medications.specification -> 规格
medications.quantity -> 数量
medications.dose -> 剂量
medications.frequency -> 给药频次
medications.route -> 给药途径
```

The sample parses into:

- 1 sheet: `处方点评工作表`
- 122 medication rows
- 60 grouped prescriptions by `序号`
- required column hit count: 2/2

### 6.2 Layer 2: Normalized Clinical Facts

Extend the current facts layer from simple keyword matching into versioned dictionaries and normalized patient/prescription facts.

Required V0 enhancements:

- ingredient dictionary for PPI and P-CAB
- antiplatelet/anticoagulant/watchlist dictionary
- acid-dependent absorption DDI dictionary
- diagnosis concept groups for PPI indications
- high GI-risk factors
- special population flags
- dose units and daily-dose normalization

The output of this layer should remain deterministic and attach source rows / cell evidence to every derived fact.

### 6.3 Layer 3: Declarative Rule Evaluator

Introduce a bounded evaluator for table-batch rule assets. It should support a small, explicit trigger DSL rather than arbitrary Python or LLM text.

Minimum trigger operators:

- `drug_class_present`
- `drug_class_count_at_least`
- `drug_class_combination`
- `drug_name_any`
- `diagnosis_concept_any`
- `diagnosis_concept_none`
- `special_population_present`
- `field_missing`
- `dose_outside_range`
- `frequency_not_in`
- `route_not_in`
- `all`
- `any`
- `not`

Minimum rule output fields:

- `rule_id`
- `dimension`
- `rule_group`
- `severity`
- `finding_type`
- `finding_status`
- `review_type`
- `evidence_fields`
- `focus_terms`
- `recommendation`
- `known_limits`

Allowed finding statuses:

- `review_required`
- `insufficient_info`
- `reasonable_evidence_present` for internal accounting only, not normally surfaced

The evaluator must refuse unsupported operators at load time.

### 6.4 Layer 4: PPI Five-Dimension Rule Pack V0

Build the PPI V0 rule pack on top of the declarative evaluator.

#### Indication

V0 behavior:

- If PPI/P-CAB is present and no accepted indication concept is detected, emit `review_required`.
- Do not emit final “unreasonable” language from this rule alone.
- Evidence fields: diagnosis, medication name.

Accepted indication concepts should include at least:

- GERD / reflux esophagitis
- peptic ulcer
- Hp eradication context
- upper GI bleeding
- stress-ulcer prophylaxis
- NSAID/antiplatelet gastroprotection with risk factors

#### Drug Selection

V0 behavior:

- If PPI is present and special population or organ dysfunction signals are present, emit `review_required`.
- If a PPI + clopidogrel interaction suggests a different PPI choice may be safer, emit through the DDI dimension, not duplicate drug-selection findings.

This dimension should start conservative. It should not claim a specific PPI is inappropriate without a curated drug-selection table.

#### Duplicate Medication

V0 behavior:

- If PPI count >= 2, emit `review_required`.
- If PPI and P-CAB are both present, emit `review_required`.

This is already implemented in hard-coded form and should be migrated into declarative rules.

#### Dose / Route / Frequency

V0 behavior:

- If PPI dose/frequency/route is missing, emit `insufficient_info`.
- If dose/frequency/route is outside the curated V0 dosing table, emit `review_required`.
- Do not judge duration unless duration is present or derivable.

Required dosing table V0 should include:

- omeprazole
- esomeprazole
- pantoprazole
- rabeprazole
- lansoprazole
- ilaprazole if local use requires it

#### DDI

V0 behavior:

- Preserve clopidogrel + omeprazole/esomeprazole.
- Expand PPI watchlist to curated high-value items only.
- Label output as “needs review” unless the interaction is explicitly contraindicated in the curated source.

DDI V0 must not be called “full DDI”. Suggested name:

```text
PPI priority DDI screening V0
```

## 7. LLM Role

LLM should be optional and bounded.

Allowed LLM tasks:

- summarize rule-hit reasons in pharmacist-friendly Chinese
- group findings by reason
- produce management suggestions from structured findings
- explain grey-zone cases as `llm_candidate_review_required`

Forbidden LLM tasks:

- directly decide final unreasonable prescription count
- invent DDI facts not present in rule assets or knowledge sources
- silently override deterministic findings
- output clinical conclusions without source evidence

If LLM output is introduced, it must carry:

- `source="llm_explanation"` or `source="llm_candidate"`
- referenced rule IDs and finding IDs
- no mutation of rule finding status
- fallback to deterministic report when LLM fails

## 8. Evidence and Knowledge-Base Policy

Every surfaced finding must carry at least one case evidence source:

- table cell evidence for diagnosis, medication name, dose, frequency, route, or related row field

For rule-source evidence:

- YAML rule assets should keep `kb_doc_keys`.
- `ppi_rule_asset_bootstrap.py` should keep strict source mode for signoff runs.
- A supported release must map rule assets to actual uploaded guideline/label KB docs.

Pilot can run with built-in rule source text, but supported status requires explicit source mapping.

## 9. Clinical Output Semantics

Avoid binary overclaiming.

The table-batch report should distinguish:

- `review_required`: possible issue or policy mismatch requiring pharmacist review
- `insufficient_info`: missing fields prevent judgment
- `reasonable_screened`: no rule hit under current V0 rule pack

For Pilot, report wording should say:

```text
规则筛查结果，需药师复核。
```

It should not say:

```text
系统已完成最终临床合理性判定。
```

## 10. Proposed PR Breakdown

### PR29: Table-Batch Clinical Facts V1

Goal: make normalized facts strong enough for reusable rules.

Scope:

- Introduce versioned dictionary assets for drug classes and diagnosis concepts.
- Expand `facts.py` without changing report semantics.
- Normalize ingredients, classes, indication concepts, risk factors, dose/frequency/route.
- Keep all outputs deterministic.
- Add tests using synthetic rows and the uploaded PPI Excel shape.

Expected files:

- `backend/app/skills_runtime/prescription_review_engine/facts.py`
- `backend/app/skills_runtime/prescription_review_engine/data/*.yaml` or `*.json`
- `backend/tests/unit/test_prescription_review_engine_v0.py`
- possibly new focused tests for facts normalization

Non-goals:

- No LLM.
- No supported status.
- No full DDI claim.

### PR30: Declarative Table-Batch Rule Evaluator V0

Goal: execute bounded rule assets instead of adding more hard-coded PPI branches.

Scope:

- Add evaluator module.
- Validate supported operators.
- Convert existing duplicate/DDI checks into declarative rules.
- Preserve current finding shape and evidence requirements.
- Fail closed on invalid rule specs.

Expected files:

- `backend/app/skills_runtime/prescription_review_engine/rule_evaluator.py`
- `backend/app/skills_runtime/prescription_review_engine/engine.py`
- `backend/app/skills_runtime/prescription_review_engine/data/ppi_*.yaml`
- tests for operator evaluation, invalid specs, evidence presence

Non-goals:

- No authoring UI.
- No arbitrary expression language.
- No dynamic Python execution.

### PR31: PPI Five-Dimension Rule Pack V0

Goal: implement five requested PPI dimensions as rule assets.

Scope:

- Indication rules.
- Drug-selection review-required rules.
- Duplicate-medication rules.
- Dose/route/frequency completeness and range rules.
- PPI priority DDI watchlist rules.
- Report counters aligned with five dimensions.

Expected files:

- `backend/app/skills_runtime/prescription_review_engine/data/ppi_indication.yaml`
- `backend/app/skills_runtime/prescription_review_engine/data/ppi_drug_selection.yaml`
- `backend/app/skills_runtime/prescription_review_engine/data/ppi_duplicate_medication.yaml`
- `backend/app/skills_runtime/prescription_review_engine/data/ppi_dosage.yaml`
- `backend/app/skills_runtime/prescription_review_engine/data/ppi_ddi_core.yaml`
- `backend/app/graph/nodes/generate_table_batch_report.py`
- tests and fixtures

Non-goals:

- Do not label as full clinical signoff.
- Do not call DDI coverage “full”.

### PR32: Bounded LLM Explanation Layer

Goal: use LLM where it helps without making it the clinical judgment authority.

Scope:

- Add optional explanation step for table-batch findings.
- Generate reason summaries and management suggestions from structured findings.
- Fail open to deterministic report if LLM errors, unless configured otherwise for audit.
- Mark all generated text as explanation/candidate, not source-of-truth judgment.

Expected files:

- new prompt under `backend/app/llm/prompts/tasks/`
- graph node or report helper
- client token cap
- mock response
- tests for fallback, no mutation, source marking

Non-goals:

- No LLM-only final count.
- No automatic clinical signoff.

### PR33: Pilot-to-Supported Governance

Goal: make `supported` mean something operationally.

Scope:

- Add rule-pack signoff metadata.
- Require mapped KB sources for supported release.
- Add validation checklist for sample fixtures and regression fixtures.
- Record known limitations.
- Keep ProductRegistry `support_status="pilot"` until signoff is complete.

Expected files:

- ProductRegistry metadata or associated governance manifest.
- Tests that `supported` requires signoff/source mapping.
- Runbook for clinical pharmacist signoff.

Non-goals:

- No broad governance UI unless required.

## 11. Minimal Acceptance Criteria

The plan is successful when:

1. The uploaded Excel shape can be parsed and grouped into 60 prescription groups by `序号`.
2. PPI rule findings cover the five requested dimensions in structured form.
3. Every surfaced finding has table-cell evidence.
4. The report separates `review_required` from `insufficient_info`.
5. LLM text cannot change the structured finding count.
6. New PPI rules can be added without editing `engine.py`.
7. ProductRegistry remains Pilot until clinical source/signoff requirements are met.

## 12. Test Strategy

### Unit Tests

- Facts normalization:
  - PPI/P-CAB classification.
  - indication concept extraction.
  - special population extraction.
  - dose/frequency/route normalization.
  - DDI watchlist classification.

- Rule evaluator:
  - all/any/not.
  - drug class count.
  - drug combination.
  - diagnosis concept presence/absence.
  - field missing.
  - dose range.
  - unsupported operator fail-closed.

- Engine:
  - one test per dimension.
  - evidence candidate presence.
  - no evidence means no surfaced finding or blocked status according to existing guardrails.

### Fixture Tests

- Synthetic small fixture for each dimension.
- Uploaded-style two-row-header XLSX fixture.
- CSV fixture with sheet-name ignored.
- Multi-row prescription grouped by `序号`.

### Regression Tests

- `test_product_registry_v1`
- `test_product_registry_real_demand_validation`
- `test_prescription_review_engine_v0`
- `test_table_batch_pilot_acceptance`
- `test_table_batch_workflow_topology`
- `test_table_batch_report_schema`
- `test_skill_normalizer_publish_gate`

Known baseline caveat: PDF export tests may fail if `fitz` / PyMuPDF is absent; that should not block this plan unless the PR touches report export.

## 13. Rollout Plan

1. Keep all new behavior behind the existing table-batch product and runtime adapter.
2. Keep ProductRegistry `clinical_table_batch_review.support_status="pilot"`.
3. Run local fixture tests.
4. Create one draft skill with the uploaded Excel mapping.
5. Run a dry Pilot review and inspect structured findings.
6. Have a pharmacist review false positives/false negatives.
7. Iterate rule assets.
8. Only after signoff, consider `support_status="supported"`.

## 14. Risks and Mitigations

### Risk: The declarative evaluator becomes too broad.

Mitigation:

- Only support a small operator allowlist.
- Reject unsupported operators at load time.
- No eval, no embedded Python, no arbitrary expressions.

### Risk: YAML rules become hidden code.

Mitigation:

- Require tests for every rule dimension.
- Require source mapping and signoff metadata for supported release.
- Keep rule IDs stable and report-visible.

### Risk: LLM output is mistaken for final judgment.

Mitigation:

- Mark LLM output as explanation/candidate.
- Keep deterministic findings as the only source for counts.
- Add tests that LLM cannot mutate finding status/count.

### Risk: “Full DDI” is overclaimed.

Mitigation:

- Name V0 as “PPI priority DDI screening”.
- Require curated/third-party DDI source before any “full DDI” language.

### Risk: Future products still require code changes.

Mitigation:

- PR30 must prove existing hard-coded duplicate/DDI checks can move into declarative assets.
- Future product additions should require ProductRegistry entry + facts dictionary + rule pack + fixtures, not core engine changes.

## 15. Open Questions for Review

1. Should PR29 and PR30 be combined, or kept separate to reduce review risk?
2. Where should versioned facts dictionaries live: runtime data directory, ProductRegistry bundle, or rule collection metadata?
3. Should `patient_id -> 序号` be represented as a first-class `prescription_group_key` instead of overloading `patient_id`?
4. What is the minimum source mapping needed before Pilot reports can show stronger language than `review_required`?
5. Should LLM explanations be a separate feature flag from table-batch runtime?
6. What exact clinical source is authoritative for PPI dose ranges and DDI watchlist in this deployment?
7. Do we need a pharmacist-facing rule asset editor now, or is YAML + review workflow acceptable for the next few PRs?

## 16. Recommended Immediate Next Step

Do not start with PPI-only hard-coded rules.

Start with:

```text
PR29: Table-Batch Clinical Facts V1
PR30: Declarative Table-Batch Rule Evaluator V0
```

Then implement:

```text
PR31: PPI Five-Dimension Rule Pack V0
```

This keeps the platform extensible while still moving the PPI use case toward real pharmacist value.
