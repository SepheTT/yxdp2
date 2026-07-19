# v2 Product Pilot Selection and Historical Compatibility Samples

Status: **Phase 2 real-demand pilot selected; activation remains gated**
Live snapshot: 2026-07-19

```text
product_pilot_status = ppi_table_batch_selected_activation_blocked
```

## 1. Selected real-demand pilot

The confirmed business flow is pharmacist-uploaded Excel/XLS/CSV prescription-table batch PPI review.

| Field | Decision |
|---|---|
| Canonical Skill | `567b9478-8b4c-493d-80ed-5158c38cfa38` — PPI 表格批量筛查（平台版 V1） |
| Skill code | `platform-ppi-table-batch-v1` |
| Runtime / output | `clinical_table_batch` / `table_batch_report` |
| Product Profile | human-approved disabled draft; no generated or migrated marketplace copy |
| Representative run | completed against a local hospital-shaped workbook with Published Version `a2595f80-6e1a-4b66-8da3-6113fb1dbe42`; the sensitive source file was not copied into the repository |
| Observed result | execution `success`, business outcome `insufficient_info`; 83 candidate findings (23 dual-evidence, 60 table-only), all requiring evidence review |
| Activation blockers | result/evidence semantics need a separate clinical-report correction and acceptance; product and designated-pharmacist sign-off are pending; actor-effective pilot controls and rollout telemetry do not yet exist |

Phase 2 Catalog/Detail implementation is authorized behind `FEATURE_AGENT_CATALOG_V1=false`. Profile enablement and pilot-user exposure are not authorized until the blockers above close.

The legacy `PPI专项处方点评0508` is not the pilot and receives no Product Profile mutation.

## 2. Historical compatibility samples

The rows below only prove that the architecture and Runtime Matrix were checked against real persisted shapes. They are not product pilots.

### Chat-shaped sample

| Field | Read-only evidence |
|---|---|
| Skill | `bf1badb5-706f-4d74-b419-8dac408c7f3c` — 通讯录查询（样板） |
| Published Version | `e615a6cd-8b30-479e-a2c5-88cd91f5cce3` |
| Resolver | representative Member resolves `system_distribution` |
| Contract | inferred `mode=chat`, `result_surface=chat_session`, `runner_scope=general` |
| Historical Run | `860cec9b-c5eb-41a9-b8db-735667a73a0f`, status `success`, output persisted |

### Case-shaped sample

| Field | Read-only evidence |
|---|---|
| Skill | `0b87c2d0-8688-428b-9754-72faddb2ae45` — PPI专项处方点评0508 |
| Published Version | `6cba6a99-4dab-47cd-9c3f-68fe66b87771` |
| Resolver | representative Member resolves the same version with `require_general=false` |
| Contract | `mode=job`, `result_surface=review_detail`, `runner_scope=case` |
| Historical Run | `0006e804-bd18-4ab4-b7e9-dda252f2dff2`, status `success`, outcome `insufficient_info` |

### Workflow-shaped technical sample

| Field | Read-only evidence |
|---|---|
| Skill | `7f9aef1d-8dfb-49c8-89e0-2b0c74b9ca32` — workflowtest |
| Published Version | `a9bceabf-df14-43c8-8ed9-aa329a9a7e88` |
| Resolver | representative Member receives `install_required` |
| Runtime | `runtime_mode=workflow`; historical Run has a 3-step Workflow trace |
| Product decision | rejected as a product candidate; remains a technical asset only |

These IDs are not `pilot_*` IDs, must not receive Phase 1 Product Profiles, and must not be exposed or mutated by this plan.

## 3. Phase 1 boundary

Phase 1 may implement:

- nullable Product Profile persistence and validation;
- Admin Exposure Diagnostics;
- fixture-backed eligible/excluded tests;
- the non-Agent product shell behind its server flag.

Phase 1 must leave all existing Skill Profile values `NULL`/disabled and must not create runs merely for acceptance. Existing Chat, Case, Workflow, Prompt, raw configuration, publish and Expert paths receive compatibility regression only.

## 4. Selected pilot activation gate

The real-demand Skill is selected and one exact-runtime hospital-shaped run now exists. That run proves the file/runtime path, but it does not by itself approve clinical product semantics or production activation. There is still no fixed pilot count or mandatory Runtime mix.

Before enabling that surface, each selected real-demand Agent must have:

- explicitly authored and enabled Product Profile;
- legal visibility and a runnable version from `resolve_runtime_policy`;
- valid resolved Launch/Entry/Output contracts;
- a representative success and honest failure/blocked/insufficient semantic sample;
- applicable Artifact/Evidence behavior verified;
- list/detail/launch version parity.

Catalog stays off if no real-demand Agent exists. A Chat, Case or Workflow Workspace stays off if no real-demand Agent for that Runtime exists.

## 5. Gate verdict

Epic 000E pilot decision: **PASS**. The real-demand selection is explicit and historical samples remain clearly non-product.

Phase 0 total gate remains **PASS FOR EPIC 001**. Phase 2 Catalog/Detail code may proceed behind its default-off flag. PPI activation remains blocked by clinical/product acceptance plus missing actor rollout controls and telemetry; Agent Workspace remains outside this slice.
