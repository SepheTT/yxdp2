# Medication Order Safety v0 Implementation Plan - 2026-05-20

This is the revised implementation plan for the first real Pharmacy L1 consumer.

The key revision is architectural: do not add a one-off `reasoning_mode`, graph branch, or temporary evaluator hook for this agent.

## Purpose

Build the first narrow case-PDF pharmacy agent without creating mode sprawl or disposable runtime code.

Product wording:
- 用药医嘱安全检查 V0
- 用法用量 / 频次 / 给药途径检查
- 肾功能相关剂量调整检查, only when source-backed facts and bounded rules exist

This plan is not approval to implement:
- PPI five-dimensional review;
- indication / drug selection / DDI / duplicate therapy judgment;
- new Pharmacy L1 fields;
- canonical facts, HIS/LIS/PACS, MPI, raw payload storage, or a long-term `clinical_fact` table.

Related files:
- `tasks/pharmacy-first-agent-intake-2026-05-20.md`
- `tasks/pharmacy-agent-fact-matrix-and-l1-field-backlog-2026-05-19.md`
- `tasks/pharmacy-l1-core-v0-design-2026-05-19.md`
- `tasks/pharmacy-l1-v0-readiness-followup-2026-05-20.md`
- `backend/app/services/skill_normalizer/product_registry_v1.py`
- `backend/app/services/skill_normalizer/registry.py`
- `backend/app/services/skill_normalizer/capability_catalog.py`
- `backend/app/chart_platform/presets/facts_contracts/pharmacy_l1_core_v0_contract/manifest.json`
- `backend/app/graph/nodes/load_skill_version.py`
- `backend/app/graph/workflow.py`

## Architectural Correction

Do not introduce `reasoning_mode == pharmacy_order_safety_v0`.

Current code facts:
- `reasoning_mode` is internal, currently inferred in `load_skill_version`.
- The active values are the small execution-shape set: `rule_based`, `platform_prompt`, and `artifact_only`.
- Table batch is not a `reasoning_mode`; it is routed earlier by `runtime_adapter == clinical_table_batch`.
- Product creation already has a user-facing registry layer: `product_id`, `method_type`, `domain_variant`, `runtime_adapter`, `facts_contract_preset`, and `capability_type`.

Design rule:
- Users, product owners, and LLM skill creators should choose product capability, not low-level execution modes.
- `reasoning_mode` must remain a closed internal set unless there is a separate runtime-architecture decision.
- New pharmacy agents should be registered as product/method capabilities, not as ad hoc mode strings.

## Stable Product Shape

Represent this first agent as a product/method capability, not as a new execution mode.

Proposed product registry entry, if implementation is approved:
- `product_id`: `medication_order_safety_case_review`
- `title`: `用药医嘱安全检查`
- `description`: `基于病例 PDF 和药学 L1 事实，对剂量、频次、给药途径和肾功能相关剂量调整做试点筛查；不等同于完整用药点评或 PPI 五维点评。`
- `review_type`: `medication_order_safety_review`
- `method_type`: `medication_analysis_case_review`
- `domain_variant`: `medication_order_safety_review`
- `runtime_adapter`: `clinical_case`
- `skill_scope`: `case`
- `execution_profile`: `medical_strict`
- `facts_contract_preset`: `pharmacy_l1_core_v0_contract`
- `report_template_preset`: reuse existing `medication_analysis_case_review_v1` if compatible; otherwise define a minimal report preset in the product slice
- `accepts_file_types`: `pdf`
- `needs_kb_docs`: true
- `needs_rule_assets`: true
- `method_run_assertion_required`: true, through the method registry entry
- `knowledge_evidence_required`: true, through the method registry entry
- `support_status`: `pilot`
- `canonical_package_id`: `canonical-medication-order-safety-v0-package`
- `canonical_package_path`: `chart_platform/method_packages/medication_order_safety_v0`

Required registry work:
- add a matching method registry entry in `backend/app/services/skill_normalizer/registry.py`;
- add a product entry in `backend/app/services/skill_normalizer/product_registry_v1.py`;
- make the product visible through the existing product selector, not through a free-form mode field;
- keep `runtime_adapter` as `clinical_case`;
- verify review-type lookups return `pharmacy_l1_core_v0_contract` while method-type fallback lookups for `medication_analysis_case_review` remain generic.

Do not expose `reasoning_mode` in the UI for this product.

## Method Registry Field Strategy

The new `MethodTypeRegistryEntry` must not inherit the generic medication-analysis facts contract by accident.

Use these explicit values:
- `review_type`: `medication_order_safety_review`
- `label`: `用药医嘱安全检查`
- `method_type`: `medication_analysis_case_review`
- `method_type_label`: `用药点评`
- `domain_variant`: `medication_order_safety_review`
- `domain_variant_label`: `用药医嘱安全检查`
- `support_status`: `v2_mvp_supported`
- `publish_gate`: `after_dryrun`
- `publish_blocked_reason`: `awaiting_dryrun`
- `facts_contract_id`: `pharmacy_l1_core_v0_contract`
- `facts_contract_label`: `药学 L1 核心事实契约 V0`
- `next_action_code`: `run_dryrun`
- `next_action_label`: `完成预览后进入试跑检查`
- `capability_type`: `medication_analysis`
- `authoring_hint_allowed`: true
- `nl_authoring_persist_supported`: false for Slice 1; only upgrade after the NL creator path is verified to persist the pharmacy contract end to end
- `method_run_assertion_required`: true
- `knowledge_evidence_required`: true
- `phase`: `Pharmacy L1 v0`

Do not copy the existing generic `medication_analysis_case_review` registry entry unchanged.

Reason:
- current medication-analysis variants mostly point to `generic_clinical_facts_contract_v1`;
- this product must explicitly point to `pharmacy_l1_core_v0_contract`;
- otherwise product registry and method registry will disagree, and preview/publish readiness can drift.

## Current Gap To Close

The product-registry direction is correct, but product registration alone is not enough.

Current code fact:
- `backend/app/services/skill_normalizer/create_skill_from_plan.py` materializes `facts_contract`, `report_template`, parser preset, launch contract, and package metadata only for `runtime_adapter == clinical_table_batch`.
- For ordinary `clinical_case` products, `product.facts_contract_preset` is present in the capability bundle, but the creator path does not currently load that preset into `skill_versions.facts_contract_json`.

Implication:
- adding `medication_order_safety_case_review` to the product registry without extending the clinical-case creator/package path would create a product that claims `pharmacy_l1_core_v0_contract` but may not actually persist that contract into the runnable skill version.
- that would recreate the kind of contract/runtime drift this project just fixed.

Therefore Slice 1 must close the creator-to-version contract path, not only add registry rows.

Chosen implementation:
- Use a canonical method package.
- Do not generalize the preset-only `clinical_case` creator path in this PR.

Do not ship a product entry that only advertises `facts_contract_preset` in `authoring_bundle.capability_bundle` while leaving `skill_versions.facts_contract_json` empty.

Why canonical package:
- it keeps `facts_contract`, `report_template`, `reasoning_schema`, `launch_contract`, runtime bundle, authoring bundle, compiled DSL, checksums, and package metadata in one source tree;
- it avoids broadening `create_skill_from_plan` fallback behavior for all non-table clinical-case products;
- it protects the current production-ready PPI table-batch creator path from accidental refactor fallout.

## Canonical Package Creator Refactor Inventory

The code change is not "just load a facts contract".

Current code fact:
- `_ensure_canonical_product_package(conn, product)` is called only inside the `clinical_table_batch` branch.
- `version_payload["facts_contract"]`, `version_payload["report_template"]`, and `version_payload["launch_contract"]` are also assigned only inside the table-batch branch.

Required refactor:
- call `_ensure_canonical_product_package(conn, product)` for any product with `canonical_package_id` and `canonical_package_path`, regardless of `runtime_adapter`;
- keep table-batch-only parser confirmation and parser preset handling inside the table-batch branch;
- load canonical package files before the table-batch-specific parser section so both table and case products can use package metadata.

For a canonical package product, populate `version_payload` from package files:
- `package_id`
- `method_version`
- `method_compile_hash`
- `runtime_bundle`
- `reasoning_schema`
- `authoring_meta`
- `compiled_dsl`
- `facts_contract`
- `report_template`
- `launch_contract`
- `skill_config`

Also update `authoring_bundle` with:
- `package_id`
- `package_hash`
- `package_schema_version`
- `method_version`
- `method_compile_hash`
- `package_source_path`

Do not move these table-batch-specific behaviors into the generic package path:
- parser-preset confirmation answers;
- required table column mapping checks;
- table parser preset mutation;
- package clinical dictionary injection unless the package actually contains those dictionaries and the consumer needs them.

## First Runtime Strategy

Use the existing case-PDF skill runtime.

Preferred first implementation:
- create a product/preset skill that declares `pharmacy_l1_core_v0_contract`;
- provide `reasoning_schema` / rules in the existing platform path so `load_skill_version` naturally chooses `platform_prompt` or `rule_based`;
- consume `patient_facts.pharmacy_core.*` through the facts contract;
- let the existing workflow continue through retrieval, evidence binding, postprocess, report generation, and finalize.

No first-pass graph changes:
- do not add `run_medication_order_safety`;
- do not add a branch in `_select_skill_path`;
- do not add a dispatch hook inside `run_skill_reasoning`;
- do not fork `run_prescription_review_engine`.

Why:
- the first agent should validate whether the existing Pharmacy L1 substrate and product registry are enough;
- runtime branching should be reserved for reusable engine needs, not one agent;
- avoiding graph changes reduces long-lived complexity and prevents forgotten mode branches.

Important limitation:
- the existing platform path is not a deterministic medication-order engine.
- It can host a narrow pilot skill, but it must not be described as a fully deterministic dose checker unless rule evaluation is made deterministic in a later reusable runtime capability.

## What Can Be Reused

Existing PPI table-batch runtime is not directly reusable:
- `run_prescription_review_engine` expects `table_patient_facts`;
- it is routed by `runtime_adapter == clinical_table_batch`;
- it should remain table-batch only.

Reusable ideas and assets:
- dose/frequency/route operator vocabulary;
- normalization helpers from `prescription_review_engine/facts.py`, if imported deliberately and tested;
- PPI pilot dose/frequency/route rule as a content seed only, clearly labeled as pilot obvious-outlier/completeness screening.

Do not copy table-batch runtime assumptions into case-PDF code.

## Product Discovery And Disambiguation

This product must be easy to choose without knowing internal modes.

UI/product copy should distinguish it from generic `用药点评`:
- `用药医嘱安全检查`: choose this for dose, frequency, route, and renal-dose screening from case PDFs.
- `用药点评`: choose this for broader, less structured medication-analysis drafts that do not specifically require Pharmacy L1 v0.
- `PPI 表格批量点评`: choose this for Excel/CSV PPI table-batch review, not case PDFs.

The product description must say:
- this is a pilot screening tool;
- it is not full PPI five-dimensional review;
- it does not cover indication, drug selection, DDI, duplicate therapy, or reconciliation in V0.

If LLM intent resolution is enabled later, its prompt/catalog examples must map:
- "剂量/频次/给药途径检查"
- "肾功能剂量调整"
- "医嘱剂量明显异常"

to `medication_order_safety_case_review`, while mapping:
- "PPI 五维点评"
- "适应证/选药/DDI"
- "表格批量处方点评"

away from this product unless the user explicitly accepts the narrower pilot scope.

## Initial Capability Boundary

Do implement:
- order completeness checks for dose, frequency, and route;
- bounded dose/frequency/route checks when a pilot rule exists;
- renal-dose insufficiency checks when required patient/lab facts are missing;
- renal-dose issue checks only when a bounded renal rule exists and required facts have evidence;
- evidence-bound `insufficient` behavior.

Do not implement:
- full PPI five-dimensional review;
- persisted medication class tags;
- DDI pair facts;
- indication structure;
- duplicate-therapy conclusions;
- renal/hepatic/bleeding/infection risk signals;
- hepatic-dose review;
- antimicrobial stewardship;
- medication reconciliation;
- any new L1 fields.

## Fact Use

Primary facts:
- `patient_facts.pharmacy_core.patient_basics`
- `patient_facts.pharmacy_core.medication_orders`
- `patient_facts.pharmacy_core.key_labs`
- `patient_facts.pharmacy_core.missingness`

Context-only facts:
- top-level `diagnoses`
- top-level `comorbidities`
- top-level `allergies`
- top-level `adverse_events`

Rules:
- Do not infer missing age, sex, weight, dose, frequency, route, or renal labs.
- Empty item-level `source_refs` means unsupported for non-`insufficient` conclusions.
- `phase == unknown` and `status == unknown` must not block dose/frequency/route checks unless a rule explicitly depends on phase/status.

## Rule / KB Source

The first agent needs bounded rule content. L1 facts alone do not know whether a dose is right.

Acceptable first rule source:
- a tiny pilot rule set for PPI dose/frequency/route completeness and obvious outliers;
- or a tiny curated non-PPI medication set if provided before implementation.

Rule assets must declare:
- target drug or drug class;
- required order fields;
- required patient facts;
- required lab facts;
- allowed route/frequency values when applicable;
- numeric dose range only when explicitly curated;
- source text or KB citation handle;
- recommendation text.

Do not solve missing rules by adding more L1 fields.

## Authoring And Validation Path

The first implementation must prove the authoring path can see pharmacy facts.

Required behavior:
- the skill version stores `facts_contract_json.contract_id == pharmacy_l1_core_v0_contract`;
- compile/preview validation treats `patient_facts.pharmacy_core.*` as valid because the active contract set includes `pharmacy_l1_core_v0_contract`;
- generic-only contracts still reject pharmacy paths;
- no UI or prompt asks a user to choose `reasoning_mode`.

Test the actual path that creates or publishes this skill.

Do not rely only on direct unit calls such as `validate_compiled_schema(..., active_contract_ids=[...])` if the UI/product creator path does not pass the same contract context.

## Canonical Method Package Required Files

Create the package under:
- `backend/app/chart_platform/method_packages/medication_order_safety_v0/`

Required files:
- `skill.pkg.json`
- `checksums.json`
- `source/facts_contract.json`
- `source/report_template.json`
- `source/reasoning_schema.json`
- `source/skill_config.json`
- `source/authoring_meta.json`
- `compiled/launch_contract.json`
- `compiled/runtime_bundle.json`
- `compiled/authoring_bundle.json`
- `compiled/compiled_dsl.json`

File-specific requirements:
- `source/facts_contract.json` must have `contract_id == pharmacy_l1_core_v0_contract`.
- `source/reasoning_schema.json` must contain non-empty `reasoning_units` if the intended runtime mode is `platform_prompt`.
- `compiled/runtime_bundle.json` must carry enough runtime context for `resolve_clinical_runtime_context` to load the reasoning schema and product metadata.
- `compiled/launch_contract.json` must be present for the skill-run launch path and input validation.
- `compiled/compiled_dsl.json` may be minimal if the first implementation uses reasoning units rather than DSL rules, but it must be structurally valid for existing loaders.
- package metadata must not claim full clinical validation or complete PPI review.

## Finding Behavior

Emit `insufficient` when:
- medication order evidence is absent;
- dose, frequency, or route is missing for a check that requires it;
- renal facts are missing for a renal-dose check;
- rule evidence is absent;
- no bounded rule exists for the medication.

Emit `issue` only when:
- the medication order has usable evidence;
- the rule/KB source is explicit;
- required patient/lab facts have usable evidence;
- the rule is violated by source-backed values.

Do not emit `ok` by default in V0.

Reason:
- no issue found is not proof that medication use is rational.

## Evidence Contract

Every non-`insufficient` finding must cite:
- medication order evidence;
- rule or KB evidence;
- renal lab evidence when renal-dose reasoning is involved;
- patient age/sex/weight evidence when a formula or rule depends on them.

Do not add `evidence_status` to L1.

Consumers must treat empty `source_refs` as unsupported and fail closed.

## Development Slices

### Slice 0.5: Extractability And Product Copy Gate

This is a gate before making the product broadly selectable or claiming launch readiness.

Required:
- representative deidentified PDFs if available;
- otherwise a documented proxy/replay limitation and a pilot-only label in product copy;
- aggregate measurement for dose, frequency, route, age, sex, weight, and renal lab availability;
- below 30% extractability for a required launch fact means the product cannot advertise that check as launch-ready.

This gate does not require committing raw patient text, PHI-bearing filenames, or raw quotes.

It may run after registry/package scaffolding, but before product availability is marked beyond internal pilot.

Execution mechanism:
- `support_status` remains `pilot` until measured extractability is at least 30% for each required launch fact: dose, frequency, route, age, sex, weight, and renal lab.
- product description and report copy must keep `试点筛查` wording until that gate passes.

### Slice 1: Registry and Product Contract

Files likely affected:
- `backend/app/services/skill_normalizer/registry.py`
- `backend/app/services/skill_normalizer/product_registry_v1.py`
- `backend/app/services/skill_normalizer/create_skill_from_plan.py` or a canonical package under `backend/app/chart_platform/method_packages/`
- product-registry tests

Goal:
- make `用药医嘱安全检查` a first-class product option;
- bind it to `clinical_case` and `pharmacy_l1_core_v0_contract`;
- keep `reasoning_mode` hidden and auto-derived.
- verify the created skill version actually persists `facts_contract_json`, not only a registry hint.
- use the canonical-package path as the only implementation route.
- verify clinical-case products without `canonical_package_id`, such as `chart_qc_case_review`, are not routed through `_ensure_canonical_product_package` and do not receive package-derived structured fields.

### Slice 2: Skill Preset / Package

Files likely affected:
- a minimal chart platform demo/preset or method package for `Medication Order Safety v0`;
- facts contract reference to `pharmacy_l1_core_v0_contract`;
- minimal reasoning schema or rule bundle using existing platform runtime.

Goal:
- make one runnable pilot skill without graph changes.
- include a minimal reasoning schema or rules that explicitly reference `patient_facts.pharmacy_core.*` through the stored pharmacy contract.
- include product copy that labels PPI-derived seed rules as pilot screening, not PPI full review.
- keep package-local pilot rules under `source/rule_pack.json`; do not use `source/clinical_dictionaries/` unless a later deterministic engine or loader actually consumes those dictionaries.

### Slice 3: Rule Asset Seed

Files likely affected:
- small pilot rule asset or package-local rule file;
- tests for rule loading / publication gate if needed.

Goal:
- provide bounded, honest checks.
- mark pilot PPI ranges as obvious-outlier/completeness screening, not full drug-label dosing.

### Slice 4: Run and Evidence Tests

Goal:
- verify the skill can consume `pharmacy_core`;
- verify missing facts become `insufficient`;
- verify unsupported source refs do not produce `issue`;
- verify existing table-batch PPI path is unchanged.

Repeatable closure smoke:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_run_closure.py \
  --output-prefix tasks/medication-order-safety-run-closure-smoke-$(date +%F)
```

This default smoke is read-only/no-DB. It validates product registration, canonical package shape, contract-aware compile behavior, and the synthetic fail-closed runtime scenarios.

To intentionally test the real local draft-creation path:

```bash
PYTHONPATH=backend backend/.venv/bin/python scripts/medication_order_safety_pilot_run_closure.py \
  --execute-db \
  --output-prefix tasks/medication-order-safety-run-closure-smoke-db-$(date +%F)
```

The DB mode creates a draft skill version through `create_skill_from_plan`, verifies the persisted package/contract/runtime fields, and deletes the created draft by default unless `--keep-created` is set.

No Slice 0 graph branch.
No Slice 0 deterministic engine.
No Slice 0 custom `reasoning_mode`.

## Deferred Runtime Engine Promotion

A dedicated deterministic pharmacy order-safety engine is deferred.

Activation triggers:
- at least two real pharmacy agents need the same deterministic order evaluator;
- platform prompt/rule-based path is too expensive, too slow, or too unreliable;
- rule asset schema is stable enough to reuse across products;
- product registry and capability catalog can expose the engine as a durable runtime capability.

If activated later:
- design it as a reusable runtime capability block;
- register it in the capability catalog;
- route by product/runtime handler registry, not by user-selected free-form mode;
- include migration and cleanup rules.

Do not create it as a quick hook for the first agent.

## Tests

Registry tests:
- product registry entry is three-axis consistent;
- product selector payload exposes the new product as pilot;
- `facts_contract_preset` is `pharmacy_l1_core_v0_contract`;
- `runtime_adapter` is `clinical_case`.
- product creation persists `facts_contract_json.contract_id == pharmacy_l1_core_v0_contract` on the created version.
- method registry entry explicitly sets `facts_contract_id == pharmacy_l1_core_v0_contract`.
- `method_run_assertion_required` and `knowledge_evidence_required` are true for the new method registry entry.

Skill/package tests:
- skill declares pharmacy facts contract;
- skill can be loaded by existing `load_skill_version`;
- `reasoning_mode` is one of the existing internal values, derived by existing rules;
- no new `reasoning_mode` string appears.
- reasoning schema or compiled rules using `patient_facts.pharmacy_core.*` pass through the same preview/compile path used by the product creator.
- created clinical-case canonical package versions carry `facts_contract`, `report_template`, `launch_contract`, `reasoning_schema`, `runtime_bundle`, `authoring_meta`, and `compiled_dsl`.

Runtime behavior tests:
- missing dose/frequency/route yields `insufficient`;
- empty medication order `source_refs` cannot yield `issue`;
- missing renal lab yields `insufficient` for renal-dose checks;
- no bounded rule yields `insufficient` or no finding, not a clinical issue.

Regression tests:
- `pharmacy_core` shape unchanged;
- no database migration;
- `clinical_table_batch` still routes to `run_prescription_review_engine`;
- existing medication analysis case-review flow still runs.
- non-package `clinical_case` products do not call `_ensure_canonical_product_package` and do not persist package-derived structured fields.

## Data / Fixture Policy

Use synthetic fixtures first.

Do not commit:
- raw patient text;
- PHI-bearing filenames;
- raw PDF quotes;
- real case IDs.

Representative deidentified PDFs can be used later for extractability and clinical rollout checks.

## Open Decisions Before Code

Only these decisions remain:

1. Product registration:
   - Decision: add a dedicated `medication_order_safety_case_review` product now.
   - Implementation route: canonical method package only.

2. First rule source:
   - use PPI pilot dose/frequency/route obvious-outlier rules, or provide another small curated medication set.
   - Recommendation: use PPI pilot only if the UI/product copy clearly says pilot screening, not full PPI review.

No open decision should activate new L1 fields, new runtime modes, or a graph branch.

## Recommended Next Step

Ask for review of this revised plan.

If approved, implement Slice 1 first: product/method registry plus canonical-package materialization path.

Slice 1 is not just two registry rows. It must prove that a created skill version stores the pharmacy facts contract, report template, launch contract, reasoning schema, runtime bundle, authoring metadata, and compiled DSL from the canonical package.

Do not start with graph changes, UI-only shortcuts, custom runtime hooks, or field expansion.
