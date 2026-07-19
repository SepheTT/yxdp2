# v2 Product Pilot Deferral and Historical Compatibility Samples

Status: **Phase 0 PASS; product pilot deferred until a real business requirement exists**
Live snapshot: 2026-07-19

```text
product_pilot_status = deferred_until_real_business_requirement
```

No current historical Skill is approved or required as an Agent product pilot. Phase 0 uses the rows below only to prove that the architecture and Runtime Matrix were checked against real persisted shapes.

## 1. Historical compatibility samples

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

## 2. Phase 1 boundary

Phase 1 may implement:

- nullable Product Profile persistence and validation;
- Admin Exposure Diagnostics;
- fixture-backed eligible/excluded tests;
- the non-Agent product shell behind its server flag.

Phase 1 must leave all existing Skill Profile values `NULL`/disabled and must not create runs merely for acceptance. Existing Chat, Case, Workflow, Prompt, raw configuration, publish and Expert paths receive compatibility regression only.

## 3. Future real-demand gate

When a normal Agent surface is actually scheduled for release, select only the Skill(s) required by that business flow. There is no fixed pilot count or mandatory Runtime mix.

Before enabling that surface, each selected real-demand Agent must have:

- explicitly authored and enabled Product Profile;
- legal visibility and a runnable version from `resolve_runtime_policy`;
- valid resolved Launch/Entry/Output contracts;
- a representative success and honest failure/blocked/insufficient semantic sample;
- applicable Artifact/Evidence behavior verified;
- list/detail/launch version parity.

Catalog stays off if no real-demand Agent exists. A Chat, Case or Workflow Workspace stays off if no real-demand Agent for that Runtime exists.

## 4. Gate verdict

Epic 000E pilot decision: **PASS**. Deferral is explicit and historical samples are clearly non-product.

Phase 0 total gate: **PASS FOR EPIC 001**. Product Profile/Admin Diagnostics and non-Agent UI/UX work may proceed without modifying historical Skills. Ordinary Agent Catalog/Workspace remains deferred.
