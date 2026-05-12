# Clinical Method Package V2 + PPI Table-Batch Roadmap

Status: review draft v2 for Claude
Date: 2026-05-10
Scope: PR29+ reset plan after codebase reality check

## 0. Codebase Reality Check

This document supersedes the earlier draft that framed PR29 as "define Clinical Method Package V0".

That framing was wrong.

The repository already has a portable Method Package V1 foundation. PR29 must extend it; it must not recreate it.

### 0.1 Existing Portable Package Contract

Current file:

- `backend/app/services/portable_method_package_contract.py`

Current V1 constants:

- `PORTABLE_PACKAGE_SCHEMA_VERSION = "portable-skill-package/v1"`
- `PORTABLE_PACKAGE_EXPORT_KIND = "portable_method_package"`
- `PORTABLE_PACKAGE_EXPORT_MODES = {"portable", "airgap"}`

Current required files:

| Current V1 file | Exists in current contract |
| --- | --- |
| `SKILL.md` | yes |
| `skill.pkg.json` | yes |
| `checksums.json` | yes |
| `compiled/runtime_bundle.json` | yes |
| `compiled/authoring_bundle.json` | yes |
| `source/facts_contract.json` | yes |
| `source/report_template.json` | yes |
| `source/reasoning_schema.json` | yes |
| `source/skill_config.json` | yes |
| `dependencies/capabilities.json` | yes |
| `dependencies/kb_dependencies.json` | yes |
| `dependencies/runtime_dependencies.json` | yes |
| `dependencies/package_dependency_report.json` | yes |

Current V1 validation already includes:

- manifest object validation
- schema version validation
- export kind validation
- export mode validation
- `pack_format == "clinical_method_bundle"` validation
- required dependency path validation
- required file validation
- package path normalization
- path traversal rejection
- checksum validation
- package hash computation
- package hash mismatch detection

Therefore PR29 is not "create package contract". It is "extend portable package contract from V1 to V2".

### 0.2 Existing DB and Materialization Infrastructure

Current DB schema already includes:

- `skill_packages`
- `skill_versions.package_id`
- `skill_versions.method_version`
- `skill_versions.method_compile_hash`
- `skill_versions.runtime_bundle_json`
- `skill_versions.authoring_bundle_json`
- `skill_versions.launch_contract_json`
- `skill_versions.compiled_dsl_json`

Current DB schema does not include `skill_versions.package_hash`.

Package hash currently belongs to package metadata:

- `skill.pkg.json#/package_hash`
- `skill_packages.manifest_json`

This roadmap should not duplicate package hash into `skill_versions` unless a later PR proves an operational query need for a denormalized/indexed column.

Current services already include:

- `backend/app/services/local_skill_package_service.py`
- `backend/app/services/skill_package_service.py`
- `backend/app/services/portable_method_package_export_service.py`

Package import/materialization is real infrastructure, not future work.

### 0.3 Existing Method Compiler-Like Service

Current file:

- `backend/app/services/clinical_method_bundle_service.py`

Current function:

- `build_clinical_method_bundle(...)`

This is already a Method Bundle compiler substrate. It builds a `clinical_method_bundle` with runtime adapter, facts contract, report template, reasoning schema, authoring metadata, and runtime fields.

This roadmap must align with it. PR29-PR33 must not bypass it or pretend Method Compiler does not exist.

### 0.4 Existing PPI Demo Skill Asset

Current file:

- `backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json`

Current tests lock its existence:

- `backend/tests/unit/test_product_registry_v1.py::test_ppi_table_batch_demo_skill_asset_is_registered`

This JSON is currently one source of truth for the PPI table-batch demo skill. The package roadmap must decide its future explicitly.

Decision for this roadmap:

> The PPI Method Package will become the canonical source of truth. `ppi_table_batch_v1.json` must be retired as canonical or converted into a generated compatibility shim. It must not remain an independent second source of truth.

Concrete decision:

> PR30 removes `backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json` as a canonical asset. No compatibility shim in the first pass. The current registration test is renamed and rewritten to validate/materialize the canonical V2 package instead.

### 0.5 Existing PPI Runtime Gap

Current engine file:

- `backend/app/skills_runtime/prescription_review_engine/engine.py`

Current engine loads all `backend/app/skills_runtime/prescription_review_engine/data/ppi_*.yaml`, but only hard-coded dispatch currently executes:

- duplicate PPI or PPI plus P-CAB
- omeprazole or esomeprazole with clopidogrel
- PPI with warfarin/digoxin watchlist

Currently loaded but not truly dispatched:

- `ppi_indication_required_v1`
- `ppi_selection_special_population_v1`
- `ppi_dose_route_frequency_required_v1`

PR32 must not pretend all five dimensions are already active.

### 0.6 Existing Report Gap

Current file:

- `backend/app/graph/nodes/generate_table_batch_report.py`

Current `_RULE_GROUPS` only covers:

- `duplicate_medication`
- `dose_out_of_range`
- `ddi_pair_hit`

PPI five-dimension runtime requires report support for:

- indication
- drug selection
- duplicate medication
- dose / route / frequency
- DDI

PR32 must include report counter and grouping changes.

### 0.7 Existing Publish Gate

Current file:

- `backend/app/services/skill_normalizer/publish_gate.py`

It already contains `validate_clinical_table_batch_publish(...)`, but the current gate is mostly structural:

- runtime adapter
- review type
- product id
- facts contract
- report template
- parser preset required columns
- launch contract

It does not yet enforce full package V2 signoff, golden fixtures, KB source mapping, or PPI five-dimension evidence readiness.

PR33 must extend this real gate, not just add metadata.

## 1. Corrected Executive Summary

The correct roadmap is:

> Extend existing portable Method Package V1 to V2, migrate PPI table-batch from demo JSON/ProductRegistry stub toward a package-backed canonical asset, then complete five-dimension runtime and supported-release gates.

This is not a greenfield package plan.

This is a compatibility-preserving extension of existing package, bundle, ProductRegistry, and publish-gate infrastructure.

## 2. Product Principle

Clinical skills should be durable Method Packages.

ProductRegistry should index and instantiate packages.

Creator should collect local configuration only, such as sheet name and column mapping.

Runtime should execute package-backed method assets with evidence constraints.

The doctor/pharmacist experience should be:

1. Describe the clinical method.
2. Provide guideline/label/source documents.
3. Provide sample input files.
4. Let the system draft a Method Package.
5. Human reviews and corrects.
6. Run fixtures.
7. Publish only after evidence and signoff gates pass.

The doctor/pharmacist should not assemble a low-code runtime manually.

## 3. V2 Package Delta Over Current V1

### 3.1 Current V1 vs Proposed V2 File Matrix

| File or directory | V1 status | V2 action |
| --- | --- | --- |
| `SKILL.md` | required | keep |
| `skill.pkg.json` | required | keep, schema bump support |
| `checksums.json` | required | keep |
| `compiled/runtime_bundle.json` | required | keep |
| `compiled/authoring_bundle.json` | required | keep |
| `compiled/launch_contract.json` | not required by V1 contract, but consumed by `local_skill_package_service._apply_portable_method_payload_to_version` | make V2 required |
| `compiled/compiled_dsl.json` | not required by V1 contract, but consumed by `local_skill_package_service._apply_portable_method_payload_to_version` | make V2 required |
| `source/facts_contract.json` | required | keep |
| `source/report_template.json` | required | keep |
| `source/reasoning_schema.json` | required | keep |
| `source/skill_config.json` | required | keep |
| `source/input_contract.json` | missing | add V2 required |
| `source/parser_preset.json` | missing | add V2 required for table/file products |
| `source/rule_pack.json` | missing | add V2 required for rule-backed products |
| `source/authoring_meta.json` | optional in runtime bundle today | add V2 required |
| `source/known_limits.md` | missing | add V2 required |
| `prompts/` | not in V1 contract | add V2 optional with `prompts/manifest.json` index |
| `examples/` | missing | add V2 required for supported candidates |
| `expected_outputs/` | missing | add V2 required for supported candidates |
| `dependencies/capabilities.json` | required | keep |
| `dependencies/kb_dependencies.json` | required | keep, add rule source mapping requirements |
| `dependencies/runtime_dependencies.json` | required | keep |
| `dependencies/package_dependency_report.json` | required | keep |
| `signoff/clinical_signoff.json` | missing | add V2 required for supported candidates |

### 3.2 V2 Schema Compatibility

PR29 must support both:

- `portable-skill-package/v1`
- `portable-skill-package/v2`

Rules:

- Existing V1 packages must continue to validate.
- V2 packages must validate the expanded contract.
- V2-only files must not be required for V1 packages.
- Export service may continue to export V1 until V2 export support is explicitly implemented.
- Import/materialization must detect V1 vs V2 and keep behavior stable.

### 3.3 Minimal New Schemas

#### `source/input_contract.json`

Required minimal fields:

```json
{
  "schema_version": "clinical-input-contract/v1",
  "input_kind": "table_file",
  "accepted_file_types": ["xlsx", "xls", "csv"],
  "max_files_per_run": 1,
  "requires_upload": true,
  "grouping": {
    "group_key": "serial_no",
    "source_column": "序号",
    "semantic": "prescription_group"
  }
}
```

#### `source/parser_preset.json`

Required minimal fields:

```json
{
  "schema_version": "table-parser-preset/v1",
  "parser_id": "ppi_table_parser_v1",
  "sheet_strategy": "first_non_empty",
  "sheet_name": null,
  "prescription_group_key": "序号",
  "column_mapping": {},
  "required_columns": ["patient_id", "medications.raw_name"]
}
```

Allowed `sheet_strategy` values in V2:

- `first_non_empty`
- `user_select`

Runtime currently consumes `sheet_name` directly. `user_select` is reserved for later UI semantics and must not be relied on until runtime support is added.

Note: for the user's Excel, `序号` is the requested grouping key. It may also populate current `patient_id` for compatibility, but V2 must introduce `prescription_group_key` so group semantics are explicit.

#### `source/rule_pack.json`

Required minimal fields:

```json
{
  "schema_version": "clinical-rule-pack/v1",
  "rule_pack_id": "ppi_table_batch_v1",
  "review_type": "ppi_medication_review",
  "dimensions": ["indication", "drug_selection", "duplicate_medication", "dose_route_frequency", "ddi"],
  "rules": []
}
```

#### `source/authoring_meta.json`

Required minimal fields:

```json
{
  "schema_version": "clinical-authoring-meta/v1",
  "authoring_source": "method_package",
  "method_owner": "clinical-platform",
  "clinical_owner": null,
  "pilot_status": "pilot",
  "source_prompt_summary": ""
}
```

#### `prompts/manifest.json`

Required if package includes `prompts/`.

Minimal fields:

```json
{
  "schema_version": "clinical-prompts-manifest/v1",
  "prompts": {
    "explanation": {
      "path": "prompts/explanation_prompt.md",
      "purpose": "rule_explanation",
      "required_feature_flag": "FEATURE_TABLE_BATCH_LLM_EXPLANATION"
    },
    "evidence_binding": {
      "path": "prompts/evidence_binding_prompt.md",
      "purpose": "evidence_binding",
      "required_feature_flag": "FEATURE_TABLE_BATCH_LLM_EXPLANATION"
    }
  }
}
```

The prompt manifest must not enable LLM explanations by itself. Runtime feature flags still gate execution.

#### `examples/*.input.json`

Required minimal fields:

```json
{
  "schema_version": "clinical-example-input/v1",
  "example_id": "ppi_sample_001",
  "input_kind": "table_file",
  "source_file_ref": "",
  "deidentified": true,
  "expected_group_count": null
}
```

#### `expected_outputs/*.expected.json`

Required minimal fields:

```json
{
  "schema_version": "clinical-expected-output/v1",
  "example_id": "ppi_sample_001",
  "assertions": [
    {
      "assertion_id": "report_section_present_overview",
      "kind": "report_section_present",
      "args": {"section": "overview"},
      "expected": true
    }
  ]
}
```

The example `assertion_id` should be implementation-specific; use singular names such as `report_section_present_overview` in actual fixtures.

Allowed assertion kinds for V2:

- `finding_count_at_least`
- `finding_present`
- `finding_absent`
- `report_section_present`
- `group_count_equals`
- `dimension_counter_equals`

Unsupported assertion kinds fail closed.

#### `signoff/clinical_signoff.json`

Required minimal fields:

```json
{
  "schema_version": "clinical-signoff/v1",
  "product_validation_status": "pending",
  "clinical_decision_status": "pending",
  "signed_by": null,
  "signed_at": null,
  "notes": ""
}
```

Signoff has two layers:

- product validation: parser/package/runtime mechanics
- clinical decision validation: pharmacist approval of clinical method and sample outputs

Allowed status values:

- `pending`
- `approved`
- `rejected`
- `expired`

Supported release requires both statuses to be `approved`.

## 4. PPI Package and Existing Demo Skill Decision

PR30 must not create a second independent truth.

Decision:

- The canonical PPI table-batch asset becomes a V2 Method Package.
- `backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json` is physically removed in PR30.
- No generated compatibility shim in PR30.
- If a future release needs a JSON shim for older bootstrap paths, it must be generated from the package and protected by a test that compares shim output to package source.
- Tests must move from "demo JSON exists" to "canonical package exists and can materialize".

Concrete PR30 outcomes:

- Add canonical package under a dedicated package asset directory.
- Rename `test_ppi_table_batch_demo_skill_asset_is_registered` to `test_ppi_table_batch_canonical_package_materializes`.
- Assert the V2 package validates and materializes.
- Remove `ppi_table_batch_v1.json` from `PLATFORM_DEMO_SKILL_FILES` expectations.
- Ensure the existing published/demo bootstrap path does not silently keep an old JSON truth.
- Ensure `skill.pkg.json#/source_version.method_version` and `skill.pkg.json#/source_version.method_compile_hash` are both non-empty strings.

## 5. Compiler Alignment

The Method Compiler is not a later invention.

Current substrate:

- `backend/app/services/clinical_method_bundle_service.py`
- `build_clinical_method_bundle(...)`

PR29-PR33 must align with it:

- PR29 documents current compiler outputs versus V2 package required files.
- PR30 uses compiler-compatible payloads to build the PPI package.
- PR31 ensures Creator materialization uses package/compiler-compatible bundles.
- PR32 must not bypass the compiler by adding more untracked runtime-only facts.
- PR33 checks method version and compile hash through existing publish/audit fields.

## 6. Revised Implementation Plan

This plan keeps PR29-PR33 as the high-level milestone labels, but PR32 must be split into sub-PRs. A single PR32 would be too large and too vague.

## PR29: Portable Method Package V1 to V2 Contract Extension

Type: platform foundation

Goal:

Extend the existing portable package contract instead of recreating it.

Scope:

- Add `portable-skill-package/v2` support.
- Keep V1 validation compatible.
- Add V2 required files listed in section 3.
- Add minimal schema validation for:
  - `source/input_contract.json`
  - `source/parser_preset.json`
  - `source/rule_pack.json`
  - `source/authoring_meta.json`
  - `source/known_limits.md`
  - `examples/*.input.json`
  - `expected_outputs/*.expected.json`
  - `signoff/clinical_signoff.json`
- Add script policy check:
  - unapproved scripts cannot be materialized for production
  - scripts require explicit sandbox policy
- Add compiler gap report:
  - current `build_clinical_method_bundle(...)` outputs
  - V2 package required files
  - fields still missing

Expected files:

- `backend/app/services/portable_method_package_contract.py`
- `backend/tests/unit/test_portable_method_package_contract.py`
- maybe new fixtures under `backend/tests/fixtures/portable_method_package_v2/`

Acceptance criteria:

- V1 fixture remains valid.
- V2 fixture with all required files validates.
- V2 missing `source/input_contract.json` fails.
- V2 missing `signoff/clinical_signoff.json` fails if product is a supported candidate.
- V2 with scripts and no sandbox policy fails or remains staged-only.
- Package path traversal tests still pass.

Non-goals:

- No PPI runtime implementation.
- No ProductRegistry creator rewrite.
- No supported status.

## PR30: Canonical PPI Table-Batch V2 Package

Type: PPI package asset

Goal:

Replace the current PPI demo JSON as canonical truth with a V2 Method Package.

Scope:

- Add canonical PPI V2 package.
- Encode the user's Coze-style workflow as structured package assets, not one giant prompt.
- Include parser/input contract for the user's Excel structure.
- Include explicit `prescription_group_key`.
- Include initial rule pack skeleton for five dimensions.
- Include known limits.
- Include sample fixture metadata.
- Include expected output skeleton.
- Include KB dependency requirements.
- Include signoff file with pending statuses.
- Update tests that currently assert `ppi_table_batch_v1.json` as the registered asset.

Column mapping decision for the user's Excel:

- `序号` is the prescription group key.
- `序号` may temporarily fill current `patient_id` for compatibility.
- `patient_id` should not be described as a real patient identifier unless the actual column exists.
- `处方号` maps to prescription id.
- `科室`, `诊断`, `通用名称`, `规格`, `剂量`, `给药频次`, `给药途径` map to table facts.

Acceptance criteria:

- PPI V2 package validates under PR29.
- PPI package can be imported or materialized as staged/draft.
- The old demo JSON is no longer an independent source of truth.
- Known limits explicitly say Pilot.

Non-goals:

- No five-dimension runtime completion.
- No supported release.

## PR31: Package-Backed ProductRegistry Creator

Type: platform bridge

Goal:

Make ProductRegistry instantiate canonical packages where a package exists.

Scope:

- Add package reference metadata to `clinical_table_batch_review`.
- Update draft creation:
  - resolve product
  - resolve canonical package if configured
  - apply confirmation answers
  - materialize package-backed draft
  - write `skill_versions.package_id`
  - write non-empty `skill_versions.method_version` from `skill.pkg.json#/source_version.method_version`
  - write non-empty `skill_versions.method_compile_hash` from `skill.pkg.json#/source_version.method_compile_hash`
  - preserve package hash in `skill_packages.manifest_json.package_hash`
- Keep existing server-side replay and product availability re-check.
- Keep products without packages on legacy creator path.

Explicit split:

- PR31a: optional `package_id` write path for creator-created versions.
- PR31b: ProductRegistry canonical package resolution for PPI.
- Historical backfill is not part of PR31 unless explicitly activated.

Acceptance criteria:

- PPI creator draft gets a non-null `skill_versions.package_id`.
- PPI creator draft gets non-empty `skill_versions.method_version`.
- PPI creator draft gets non-empty `skill_versions.method_compile_hash`.
- The linked `skill_packages.manifest_json` contains a non-empty `package_hash`.
- Non-package products still create drafts.
- Client-supplied plan is still ignored.
- Confirmation answers are applied server-side.
- Tests cover package present, package missing, and package unavailable cases.
- Tests distinguish:
  - product has no canonical package reference: legacy creator path remains allowed
  - product has canonical package reference but package cannot be loaded or validated: fail closed

Non-goals:

- No full package backfill for old drafts.
- No generic Method Compiler UI.

## PR32: PPI Five-Dimension Runtime Milestone

Type: PPI runtime, split into sub-PRs

This milestone must not remain one vague PR.

Sub-PRs must merge in order:

1. PR32a
2. PR32b
3. PR32c
4. PR32d

Concurrent review is acceptable, but merging out of order is forbidden because later PRs depend on earlier schema decisions.

### PR32a: PPI Package Dictionary Layout

Goal:

Implement package-owned dictionary layout for PPI facts and concept sets.

Scope:

- Add package dictionary files:
  - `source/clinical_dictionaries/drug_classes.json`
  - `source/clinical_dictionaries/indication_concepts.json`
  - `source/clinical_dictionaries/dose_table.json`
  - `source/clinical_dictionaries/ddi_catalog.json`
  - `source/clinical_dictionaries/special_population_flags.json`
- Mark these files as V2 required for `ppi_medication_review` table-batch packages.
- Move current module-level dictionaries from `facts.py` into package dictionary fixtures:
  - `PPI_NAMES`
  - `PCAB_NAMES`
  - `H2RA_NAMES`
  - `ANTIPLATELET_NAMES`
  - `WATCHLIST_NAMES`
  - `INDICATION_KEYWORDS`
- Refactor `facts.py` to load dictionaries from:
  1. package-provided runtime bundle, when available
  2. built-in fallback JSON, for legacy compatibility
- Add tests that prove package dictionary overrides are used.

Acceptance criteria:

- Package facts/dictionary paths are explicit.
- No runtime glob of PPI YAML is the only source of truth for package-backed PPI.
- Removing the old module-level dictionary constants does not break existing tests because JSON-backed loading replaces them.
- Built-in fallback JSON and package dictionary fixtures are generated from the same source-of-truth file or validated equal by tests.
- `source/clinical_dictionaries/ddi_catalog.json` includes `coverage_status`, with allowed values:
  - `demo`
  - `curated`
  - `complete`
- Supported release requires DDI `coverage_status` to be at least `curated`.

### PR32b: Rule Pack Schema and Evaluator Op Set

Goal:

Define a bounded deterministic evaluator that can execute package rule assets.

Scope:

- Define `source/rule_pack.json` schema with `op + args`, not free-form trigger strings.
- Define first op set:
  - `has_drug_class`
  - `count_drug_class_at_least`
  - `has_drug_pair`
  - `missing_indication_tag`
  - `dose_outside_range`
  - `route_not_allowed`
  - `frequency_not_allowed`
  - `special_population_flag`
  - `ddi_pair_in_catalog`
- Unsupported ops fail closed at load time.

Acceptance criteria:

- Current duplicate/DDI logic can be expressed by rule assets.
- Unsupported operator test fails closed.
- No arbitrary Python/code execution.

### PR32c: Activate Five PPI Dimensions

Goal:

Make all five requested PPI dimensions produce structured findings when fixture data supports them.

Scope:

- Migrate current active hard-coded rules into rule pack/evaluator where feasible.
- Activate currently dead rules:
  - indication
  - drug selection
  - dose / route / frequency
- Keep DDI as known catalog, not "full DDI".
- Add positive and negative fixtures for each dimension.

Acceptance criteria:

- At least one positive and one negative unit test for each dimension.
- Findings include:
  - dimension
  - rule id
  - trigger condition
  - table-cell evidence
  - evidence status

### PR32d: Report Five-Dimension Output

Goal:

Make table-batch report understand all five dimensions.

Scope:

- Update `backend/app/graph/nodes/generate_table_batch_report.py`.
- Expand `_RULE_GROUPS`.
- Map indication and drug selection groups.
- Add report counters for all five dimensions.
- Add human-facing report filter for "issue-only table" without deleting machine-readable per-prescription results.

Acceptance criteria:

- Report counters include all five dimensions.
- Full machine-readable results are preserved.
- Human-facing table can show issue-only view.

## PR33: Supported Gate and Clinical Signoff Enforcement

Type: governance and release control

Goal:

Make supported status a real enforced state, not a label.

Scope:

- Extend `backend/app/services/skill_normalizer/publish_gate.py`.
- Extend `validate_clinical_table_batch_publish(...)`.
- Require for supported candidate:
  - V2 package validation
  - package id present
  - method version present
  - method compile hash present
  - linked `skill_packages.manifest_json.package_hash` present
  - KB source mapping complete for rule refs
  - golden fixture run approved
  - `signoff/clinical_signoff.json.product_validation_status` approved
  - `signoff/clinical_signoff.json.clinical_decision_status` approved
  - known limits present
  - no unapproved scripts
- Keep Pilot publish gate narrower if needed, but do not allow `support_status="supported"` without the above.

Data location:

- Use package signoff file for portable artifact.
- Consider DB-side signoff mirror if operational filtering is needed.
- Existing `rule_collections` and `rule_asset_sources` should be evaluated before adding a new signoff table.

Required tests:

- `test_clinical_table_batch_supported_requires_package_id`
- `test_clinical_table_batch_supported_requires_method_version_and_compile_hash`
- `test_clinical_table_batch_supported_requires_package_manifest_hash`
- `test_clinical_table_batch_supported_requires_kb_source_mapping`
- `test_clinical_table_batch_supported_requires_clinical_signoff`
- `test_clinical_table_batch_supported_rejects_unapproved_scripts`
- V1 package publish behavior remains unchanged for non-table-batch paths.

Non-goals:

- No automatic clinical approval.
- No production support claim for PPI until fixtures and signoff are present.

## 7. Method Compiler Is Aligned, Not Deferred

The earlier draft incorrectly pushed "Method Compiler" to a later roadmap.

Correction:

- Compiler-like code already exists.
- PR29-PR33 do not build a full natural-language-to-package compiler.
- But every PR must align with `build_clinical_method_bundle(...)`.

Open compiler gap to track in PR29:

| V2 artifact | Current compiler status |
| --- | --- |
| runtime bundle | exists |
| authoring bundle | exists |
| facts contract | exists |
| report template | exists |
| reasoning schema | exists |
| input contract | gap |
| parser preset | partial, ProductRegistry path only |
| rule pack | gap |
| examples | gap |
| expected outputs | gap |
| signoff | gap |
| known limits | gap |

This table is the PR29 compiler gap report. PR29 does not need to add a runtime check that `build_clinical_method_bundle(...)` outputs every V2 artifact; it should add tests only where the V2 package validator depends on concrete files.

Doc-first ingestion/compiler note:

The management-side PDF/DOCX/MD -> method distillation path remains a required future path from the priority docs. This roadmap does not complete that full authoring UI, but it makes the package target concrete. A follow-up PR34+ should connect document-first method distillation to this V2 package contract rather than inventing another output format.

## 8. Testing Strategy

### PR29 Contract Regression

- V1 package remains valid.
- V2 package validates.
- V2 missing each new required file fails.
- V2 with checksum mismatch fails.
- V2 with path traversal fails.
- V2 scripts without sandbox policy cannot be materialized for production.

### PR30 Package Tests

- canonical PPI package exists
- old demo JSON is retired or shimmed
- PPI package validates
- PPI package imports/materializes staged draft
- parser preset maps the user's Excel structure

### PR31 Creator Tests

- PPI ProductRegistry draft writes `package_id`
- confirmation answers are applied to package-backed draft
- package unavailable fails closed
- products without package remain on existing path

### PR32 Runtime Tests

- one positive and one negative per dimension
- dead YAML rules become active or are retired
- report counters cover all five dimensions
- finding evidence includes table cell provenance

### PR33 Publish Gate Tests

- supported requires package id
- supported requires signoff
- supported requires KB source mapping
- supported requires fixture approval
- pilot remains possible with explicit known limits

## 9. Risk Register

### Risk: PR29 becomes a no-op.

Mitigation:

- PR29 is explicitly V1 to V2 extension.
- It must add new files/schemas/tests.
- It must keep V1 compatibility.

### Risk: Two PPI truths remain.

Mitigation:

- PR30 selects package as canonical.
- Demo JSON cannot remain independently edited truth.

### Risk: Runtime keeps growing hard-coded Python.

Mitigation:

- PR32b requires bounded op set and rule-pack evaluator.
- New dimensions must be asset-backed where feasible.

### Risk: "Full DDI" is overclaimed.

Mitigation:

- Use "known DDI catalog" until source catalog coverage is explicit.
- Supported gate requires DDI coverage metadata.

### Risk: LLM becomes hidden decision-maker.

Mitigation:

- LLM explanations require explicit feature flag.
- Findings require deterministic trigger and evidence.
- Suggested feature flag: `FEATURE_TABLE_BATCH_LLM_EXPLANATION=false` by default.
- Finding payload should include `description_source: "rule" | "llm_explanation"`.

### Risk: Signoff is ceremonial.

Mitigation:

- PR33 enforces signoff in publish gate.
- Signoff has product validation and clinical decision layers.

## 10. Claude Review Checklist

Claude should review this plan adversarially and not assume the plan is correct.

Required checks:

1. Verify every PR29 claim against `portable_method_package_contract.py`.
2. Verify V1 compatibility is preserved.
3. Verify the PPI demo JSON migration decision is explicit enough.
4. Verify `clinical_method_bundle_service.py` alignment is real, not decorative.
5. Verify PR31 uses `skill_versions.package_id` correctly.
6. Verify PR32 is no longer hiding evaluator/schema decisions behind "where feasible".
7. Verify dead PPI YAML rules are explicitly handled.
8. Verify report counters cover all five dimensions.
9. Verify supported gate touches `publish_gate.py`, not only docs/metadata.
10. Verify no path allows model-generated scripts into production without sandbox policy.
11. Verify the future doc-first compiler path will target this V2 package contract.

## 11. Recommended Immediate Next Step

Start with PR29 only, after this v2 plan is accepted.

PR29 should be:

> `portable-skill-package/v1` to `portable-skill-package/v2` extension, with V1 compatibility.

Do not implement PPI clinical runtime in PR29.

Do not rewrite package import from scratch.

Do not create a second package contract.
