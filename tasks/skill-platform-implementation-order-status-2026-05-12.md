# Skill Platform Implementation-Order Status Verification（2026-05-12）

> Phase -1 output for `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md` v15.  
> Scope: verify whether `tasks/contracts/Implementation-Order.md` Step 0' / 0.5 and downstream contract assumptions are stable enough to allow Foundation V0 planning (`PR42a`, `PR42b'`, `PR45a`, `PR46a`, `PR48a`).  
> Verdict: **Foundation V0 may proceed after Phase -1 closes.** Step 0' and Step 0.5 are no longer in a double-write-unstable state for the fields consumed by Foundation V0. Step 5 remains incomplete by design and does not block Foundation V0.

## Verification Inputs

| Input | Role |
|---|---|
| `tasks/contracts/Implementation-Order.md` | 9-step contract implementation order |
| `tasks/contracts/_TermsLock-v1.md` | locked field names and forbidden legacy terms |
| `tasks/contracts/ClinicalRuleAsset.md` | `rule_asset` / KB boundary |
| `backend/app/core/config.py` | feature flag declarations and defaults |
| `backend/app/api/v1/features.py` | feature flag API payload |
| `frontend/src/lib/api.ts` | frontend `FeatureFlags` type/defaults |
| `backend/app/services/skill_normalizer/product_registry_v1.py` | 9 ProductRegistry entries |
| `backend/app/services/launch_input_validator.py` | Step 0.5 service-layer input validation |
| `backend/app/services/launch_contract_service.py` | LaunchContract v2 inference |
| `backend/app/services/review_service.py` | SelectedSkillSnapshot v1 freeze/retry paths |
| `backend/app/core/database_pg.py` | rule assets, evidence, dryrun/cache, NL authoring tables |

## Step Status Matrix

| Step | Contract expectation | Current status | Evidence anchors | Double-write status | Foundation V0 impact |
|---|---|---|---|---|---|
| Step 0' | ProductRegistry V1 + Creator skeleton + `clinical_table_batch` runtime adapter | done for Foundation V0 | `product_registry_v1.py` has 9 entries; `schemas/skills.py` and `skill_service.py` accept `clinical_table_batch`; ProductRegistry payload derives `available` from status + missing capabilities | stable | PR42a/42b'/45a can depend on ProductRegistry fields and runtime adapter names |
| Step 0.5 | LaunchInputValidator + ClinicalRuleAsset boundary + PPI yaml bootstrap | done for Foundation V0 | `launch_input_validator.py` gates `clinical_table_batch`; `database_pg.py` has `rule_assets` / `rule_asset_sources`; `ppi_rule_asset_bootstrap.py` loads PPI yaml rule assets | stable | PR45a must use the existing term `rule_asset`; do not introduce `rule_asset_source` as a resource kind |
| Step 1 | LaunchContract v2 inference + router SSOT | done for Foundation V0 fields | `launch_contract_service.py` enriches `clinical_table_batch` to `table_batch_report`, `needs_kb_docs=true`, `needs_rule_assets=true`; feature flag is present in backend/frontend flag payloads | compatibility dual-read remains, not unstable | PR42a may ledger launch-contract consumers; PR45a/46a must not rename locked fields |
| Step 2 | SelectedSkillSnapshot v1 freeze + retry inheritance | done for Foundation V0 fields | `review_service.py` can emit v1 snapshots, validates `launch_contract`, and retry paths require `FEATURE_RETRY_INHERIT_SNAPSHOT` | stable when flags enabled; legacy v0 path remains compatibility fallback | PR42a/47a later must treat frozen snapshots as audit source, not mutable live state |
| Step 2.5 | ClinicalTableBatchWorkflow topology | done for Foundation V0 | `workflow.py` routes `clinical_table_batch` through `parse_table`, table facts, prescription engine, evidence, and table-batch report path | dormant infra, no separate flag | PR45a can classify dryrun/run artifacts separately from resources |
| Step 2.7 | TableBatchReportSchema | done for Foundation V0 | `generate_table_batch_report.py`, `report_export_service.py`, `report_service.py`, and `api.ts` contain table-batch report surface fields | dormant infra, no separate flag | PR47 later owns final run/report shell; not a blocker for PR42a/45a/46a |
| Step 3 | EvidenceItem v2 / `table_cell` flow | done for Foundation V0 fields | `evidence_links.provenance_json`; `source_kind='table_cell'`; preview endpoints in `skill_runs.py`/`reviews.py`; shared-safe paths already account for table-cell evidence | stable for V0; do not change schema in Foundation V0 | PR45a resources API must avoid exposing table-cell evidence as durable skill resource |
| Step 4 | PPI parser/engine/preset implementation | done for current PPI Pilot baseline | `skills_runtime/prescription_review_engine`, `ppi_*yaml`, `ppi_table_batch_v1` package, `create_skill_from_plan.py`, `publish_gate.py` | stable enough for quick win; productization stream remains parallel | Phase 0c must not disable `clinical_table_batch_review` solely for pilot signoff |
| Step 5 | Acceptance + clinical-reasonableness placeholder | in progress / intentionally incomplete | `FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS` appears only in contracts; V0 copy says pharmacist review required | not applicable | Does not block Foundation V0; do not imply full clinical signoff automation |

## Feature Flag Status

Local settings on this workspace resolve to:

| Flag | Local value | Default/source notes | Contract step |
|---|---:|---|---|
| `FEATURE_PRODUCT_REGISTRY_V1` | true | `config.py` default true; exposed as `product_registry_v1` | Step 0' |
| `FEATURE_CLINICAL_TABLE_BATCH` | true | `config.py` default true; only ProductRegistry entry with `enabled_feature_flag` is `clinical_table_batch_review` | Step 4 |
| `FEATURE_LAUNCH_INPUT_VALIDATOR` | true | `.env` enables it locally; code default false | Step 0.5 |
| `FEATURE_LAUNCH_CONTRACT_V2_INFER` | true | `.env` enables it locally; code default false | Step 1 |
| `FEATURE_SELECTED_SKILL_SNAPSHOT_V1` | true | `.env` enables it locally; code default false | Step 2 |
| `FEATURE_RETRY_INHERIT_SNAPSHOT` | true | `.env` enables it locally; code default false | Step 2 |
| `FEATURE_EVIDENCE_ITEM_V2_TABLE_CELL` | not implemented as runtime flag | present in contracts, but current table-cell code is already landed as infra | Step 3 |
| `FEATURE_CLINICAL_TABLE_BATCH_LLM_DIMS` | not implemented as runtime flag | contract says permanently false for V0; no Foundation V0 dependency | Step 5 |

## ProductRegistry Snapshot

Checked with `ProductEntry.payload(feature_flags={"FEATURE_CLINICAL_TABLE_BATCH": True})`:

| product_id | status | available | missing_capabilities | pilot_signoff_required |
|---|---|---:|---|---:|
| `chart_qc_case_review` | supported | true | [] | false |
| `medication_analysis_case_review` | supported | true | [] | false |
| `clinical_table_batch_review` | pilot | true | [] | true |
| `insurance_appeal` | pilot | true | [] | true |
| `followup_plan` | planned | false | [`runtime_not_productized`] | false |
| `insurance_audit` | planned | false | [`runtime_not_productized`] | false |
| `clinical_pathway_review` | planned | false | [`runtime_not_productized`] | false |
| `custom_clinical_method` | planned | false | [`creator_template_missing`] | false |
| `personalized_medication_plan` | planned | false | [`runtime_not_productized`] | false |

Foundation V0 implication: `clinical_table_batch_review` is backend-allowed when the flag is on; Phase 0c must keep its creation action enabled with Pilot/governance copy.

## `rule_asset` Terminology Verification

Verdict: **use `rule_asset`, not `rule_asset_source`, as the PR45a resource kind.**

Evidence:

- `database_pg.py` defines physical tables `rule_assets` and `rule_asset_sources`.
- `_TermsLock-v1.md` locks the model: skill-to-rule binding lives in `skill_versions.compiled_dsl_json.{review_type}.rules[].rule_id`; KB binding lives in `rule_asset_sources.kb_doc_id`; `rule_assets.scope` remains `case|general`.
- `ClinicalRuleAsset.md` uses `rule_asset_sources` only for KB/source linkage, not as the asset itself.
- `publish_gate.py` validates rule refs and KB source mappings through `rule_asset_sources`.

Foundation V0 impact: PR45a may expose `rule_asset` only after confirming the current ClinicalRuleAsset contract remains stable. It must not invent `rule_asset_source` as a user-visible resource kind.

## TermsLock Intersections

| Future PR | TermsLock intersection | Required discipline |
|---|---|---|
| PR42a | feature flag names, ProductRegistry read-only view, endpoint ledger scope | do not rename locked flags or ProductRegistry fields |
| PR45a | `needs_kb_docs`, `needs_rule_assets`, `rule_assets`, `rule_asset_sources`, `table_cell` preview-only semantics | use existing names; no schema migration; keep table-cell as run evidence/artifact, not durable skill resource |
| PR46a | publish gate errors and auditability | typed errors must preserve existing error-code compatibility and not weaken publish-gate semantics |
| PR48a | `method_compile_hash`, `method_source_doc_id`, audit tuple, overlay/hash discussion | ADR only unless PR46a is complete; do not change production hash calculation in V0 |

## Hard Gate Result

Phase -1 status verification result:

- Step 0' and Step 0.5 are sufficiently stable for Foundation V0.
- No active double-write instability was found that blocks PR42a/42b'/45a/46a/48a.
- Step 5 remains incomplete by design and must be represented as a V0 gap, not a blocker.
- PR48a must still obey the v15 plan: no production hash calculation change in V0, and no `publish_gate.py` typed-error references before PR46a unless PR48a is pure ADR/read-only script.
