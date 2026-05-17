# Skill Platform PR42b' Delta Audit（2026-05-12）

> Foundation V0 delta scan after PR42a capability ledger.  
> Baseline: `tasks/skill-platform-capability-matrix-as-of-2026-05-08.md` frozen by content sha256.  
> Scope: ProductRegistry status, relevant feature flags, `production_skill_runs_view` consumers, `method_compile_hash` use sites, and PPI table-batch package/workbench/report facts.

## Executive Summary

PR42b' is a delta audit, not a second full capability matrix.

- ProductRegistry V1 currently has 9 products: 2 supported, 2 pilot, 5 planned.
- `pilot_signoff_required=True` appears only on `clinical_table_batch_review` and `insurance_appeal`.
- `enabled_feature_flag` appears only on `clinical_table_batch_review`, using `FEATURE_CLINICAL_TABLE_BATCH`.
- `production_skill_runs_view` has 9 direct code consumers; PR42a ledger records all 9 and separately includes `general_tasks.py` endpoints because that API exposes data through `general_task_service.py`.
- `method_compile_hash` remains a canonical method/version hash, not an overlay/effective hash. `rg -n "method_compile_hash" backend/app` currently returns 84 lines, including dryrun approval, publish gate, package export/import, runtime load, readiness, and chart QC cache paths.
- PPI table-batch now has a canonical portable package, ProductRegistry card, report renderer, and Phase 0c guarded UI behavior; it is not just a planned product.

## ProductRegistry V1

Source: `backend/app/services/skill_normalizer/product_registry_v1.py`.

| product_id | status | signoff | feature flag | runtime_adapter | current conclusion |
|---|---:|---:|---|---|---|
| `chart_qc_case_review` | supported | no | none | `clinical_case` | supported clinical product |
| `medication_analysis_case_review` | supported | no | none | `clinical_case` | supported clinical product |
| `clinical_table_batch_review` | pilot | yes | `FEATURE_CLINICAL_TABLE_BATCH` | `clinical_table_batch` | available when flag is on; do not disable solely for missing signoff route |
| `insurance_appeal` | pilot | yes | none | `clinical_case` | pilot product; signoff is informational in current backend |
| `followup_plan` | planned | no | none | `clinical_case` | planned; `runtime_not_productized` |
| `insurance_audit` | planned | no | none | `clinical_case` | planned; `runtime_not_productized` |
| `clinical_pathway_review` | planned | no | none | `clinical_case` | planned; `runtime_not_productized` |
| `custom_clinical_method` | planned | no | none | `clinical_case` | planned; `creator_template_missing`; do not promote as a free-text governance escape hatch |
| `personalized_medication_plan` | planned | no | none | `clinical_case` | planned; `runtime_not_productized` |

Evidence anchors:

- Products and statuses: `backend/app/services/skill_normalizer/product_registry_v1.py:11`, `backend/app/services/skill_normalizer/product_registry_v1.py:31`, `backend/app/services/skill_normalizer/product_registry_v1.py:50`, `backend/app/services/skill_normalizer/product_registry_v1.py:76`, `backend/app/services/skill_normalizer/product_registry_v1.py:93`, `backend/app/services/skill_normalizer/product_registry_v1.py:107`, `backend/app/services/skill_normalizer/product_registry_v1.py:121`, `backend/app/services/skill_normalizer/product_registry_v1.py:135`, `backend/app/services/skill_normalizer/product_registry_v1.py:149`
- Signoff/flag fields: `backend/app/services/skill_normalizer/product_registry_v1.py:68`, `backend/app/services/skill_normalizer/product_registry_v1.py:69`, `backend/app/services/skill_normalizer/product_registry_v1.py:70`, `backend/app/services/skill_normalizer/product_registry_v1.py:88`, `backend/app/services/skill_normalizer/product_registry_v1.py:89`

## Relevant Feature Flags

The current flag set relevant to Skill Platform / Chart Studio / PPI table-batch is:

| flag | default | source | reason it matters |
|---|---:|---|---|
| `FEATURE_PRODUCT_REGISTRY_V1` | true | `backend/app/core/config.py:472` | gates `/skill-platform/products` and draft creation surface |
| `FEATURE_PRODUCT_REGISTRY_LLM_INTENT` | false | `backend/app/core/config.py:473` | controls LLM intent resolver use |
| `FEATURE_CLINICAL_TABLE_BATCH` | true | `backend/app/core/config.py:474` | ProductRegistry runtime injection for PPI table-batch availability |
| `FEATURE_LAUNCH_INPUT_VALIDATOR` | false | `backend/app/core/config.py:475` | contract/order dependency for launch validation |
| `FEATURE_LAUNCH_CONTRACT_V2_INFER` | false | `backend/app/core/config.py:476` | launch contract v2 derivation |
| `FEATURE_SELECTED_SKILL_SNAPSHOT_V1` | false | `backend/app/core/config.py:477` | selected skill snapshot rollout |
| `FEATURE_RETRY_INHERIT_SNAPSHOT` | false | `backend/app/core/config.py:478` | retry snapshot inheritance |
| `FEATURE_KB_FLEX_BINDING` | true | `backend/app/core/config.py:468` | `/skills/{skill_id}/kb-*` binding endpoints; off disables binding action, not necessarily KB document read |
| `FEATURE_SKILL_STUDIO` | false | `backend/app/core/config.py:482` | mounts Skill Studio routers |
| `CHART_QC_RULE_GATE_V2` | false | `backend/app/core/config.py:508` | chart QC rule gate |
| `CHART_QC_NEW_CATALOG` | false | `backend/app/core/config.py:509` | chart QC catalog |
| `CHART_QC_COMPILER` | `legacy` | `backend/app/core/config.py:515` | chart QC v2 compiler mode |
| `CHART_QC_PROJECT_TO_REVIEW_RUNS` | true | `backend/app/core/config.py:520` | chart QC projection behavior |
| `CHART_QC_READ_SOURCE` | `hybrid_w1` | `backend/app/core/config.py:523` | chart QC read source |

Delta note: the ProductRegistry matrix should not treat `available` as an independent DB fact. It is derived from support status plus the runtime-composed missing-capabilities list, including `feature_flag_disabled:{flag}` injection through the ProductRegistry payload path.

## production_skill_runs_view Consumers

PR42a ledger now records 137 scoped endpoints and the following 9 direct `production_skill_runs_view` consumers.

| consumer | anchors |
|---|---|
| `backend/app/api/v1/chat.py` | `:333`, `:484`, `:1674`, `:2596` |
| `backend/app/services/audit_service.py` | `:157`, `:186` |
| `backend/app/services/general_task_service.py` | `:1415` |
| `backend/app/services/run_artifact_service.py` | `:97` |
| `backend/app/services/scheduled_task_service.py` | `:232` |
| `backend/app/services/session_artifact_service.py` | `:633` |
| `backend/app/services/skill_lifecycle_service.py` | `:50` |
| `backend/app/services/skill_normalizer/ops_scan.py` | `:72` |
| `backend/app/services/skill_run_router_service.py` | `:923`, `:1041`, `:1578`, `:1659` |

`backend/app/api/v1/general_tasks.py` is included in endpoint ledger scope because it exposes `general_task_service.py` outputs to users, even though it does not query the view directly.

Ledger anchor: `tasks/skill-platform-capability-ledger-v1.yml`.

## method_compile_hash Delta

Current code still uses existing canonical `method_compile_hash` semantics:

- Hash calculators live in `backend/app/services/skill_normalizer/hash.py:24` and `backend/app/services/skill_normalizer/hash.py:46`.
- Publish gate compares approved dryrun hash with version hash at `backend/app/services/skill_normalizer/publish_gate.py:274` and rejects mismatch at `backend/app/services/skill_normalizer/publish_gate.py:286`.
- Publish gate also requires the field for supported table-batch publish at `backend/app/services/skill_normalizer/publish_gate.py:297` through `backend/app/services/skill_normalizer/publish_gate.py:300`.
- Legacy audit field enforcement still raises `audit_field_missing: method_compile_hash` at `backend/app/services/skill_normalizer/publish_gate.py:400`.
- Chart QC finding cache material and writes include the hash at `backend/app/services/chart_qc_cache_service.py:43` through `backend/app/services/chart_qc_cache_service.py:56` and `backend/app/services/chart_qc_cache_service.py:60` through `backend/app/services/chart_qc_cache_service.py:87`.

PR48a implication: do not redefine the existing column in place. Any overlay/effective-hash design must keep `skill_versions.method_compile_hash` stable until a separate effective-hash field or migration path exists.

## PPI Table-Batch Delta

PPI table-batch is now an actual pilot product line with these tracked anchors:

- ProductRegistry card and package pointer: `backend/app/services/skill_normalizer/product_registry_v1.py:50` through `backend/app/services/skill_normalizer/product_registry_v1.py:74`.
- Canonical package manifest: `backend/app/chart_platform/method_packages/ppi_table_batch_v1/skill.pkg.json:1` through `backend/app/chart_platform/method_packages/ppi_table_batch_v1/skill.pkg.json:149`.
- Manifest records `portable-skill-package/v2`, product id, runtime adapter, package hash, and `source_version.method_compile_hash`: `backend/app/chart_platform/method_packages/ppi_table_batch_v1/skill.pkg.json:121` through `backend/app/chart_platform/method_packages/ppi_table_batch_v1/skill.pkg.json:148`.
- Review detail renders a human-facing PPI table-batch business report at `frontend/src/components/review-detail/ReviewDetailPageView.tsx:720` through `frontend/src/components/review-detail/ReviewDetailPageView.tsx:730`, gated by table-batch report presence at `frontend/src/components/review-detail/ReviewDetailPageView.tsx:1871` through `frontend/src/components/review-detail/ReviewDetailPageView.tsx:1879`.
- Capability matrix Phase 0c keeps backend-allowed pilot products clickable and maps raw missing-capability codes to Chinese doctor-facing reasons at `frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx:57` through `frontend/src/app/(admin)/skill-platform/capabilities/CapabilityMatrixClient.tsx:145`.

## Impact On Next PRs

- PR45a Resources API should start with `kb_document` and `package_file`. `rule_asset` may be included only if the ClinicalRuleAsset status verification remains stable; do not introduce `rule_asset_source`.
- PR46a typed publish errors must cover dynamic/parameterized `ValueError` cases, especially hash and audit-field failures.
- PR48a hash/overlay ADR must not modify `method_compile_hash` calculation or publish-gate comparisons in Foundation V0.
- PR47 run/report work must treat `production_skill_runs_view` consumers as a shared contract because the view feeds chat, audit, scheduler, lifecycle, artifacts, and general-tasks paths.

## Open Follow-Ups

- This audit does not replace PR47a run/report diagnostics.
- This audit does not perform another 90-day NL-authoring equivalence review; see `tasks/skill-platform-nl-authoring-usage-audit-2026-05-12.md` for the available-window audit.
- This audit does not assert all chart QC flags are user-visible capability states; it only records current code facts needed by Foundation V0.
