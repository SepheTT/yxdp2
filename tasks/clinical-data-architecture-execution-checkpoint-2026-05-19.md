# Clinical Data Architecture Execution Checkpoint - 2026-05-19

This is a checkpoint, not a new roadmap.

Purpose:
- Freeze what changed after reviewing the three architecture evolution docs.
- Separate completed narrow fixes from deferred architecture work.
- Explain why Pharmacy L1 design was activated without approving L1 implementation.
- Prevent future sessions from restarting the same debate or accidentally expanding scope.

Post-merge update on 2026-05-20:
- The narrow Pharmacy L1 v0 implementation was later approved and merged in PR #332.
- Pre-implementation gate language below is historical context; the current posture is "v0 substrate merged, field expansion still deferred."
- The immediate follow-up is readiness only: observability, non-blocking consistency warning, and first-agent intake. It is not a new field expansion.

## Original Review Inputs

The checkpoint starts from three documents:
- `tasks/need-to-do-kb-files-20260518.md`
- `tasks/need-to-do-patients-facts-20260518.md`
- `tasks/need-to-do-canonical-facts-20260518.md`

Those documents covered three related but different areas:
- storage and retrieval chunk lifecycle
- patient facts completeness and persistence
- canonical facts, producers, and HIS/LIS/PACS integration

## Current Overall Conclusion

The current direction is not a clinical data platform rewrite.

The work has been split into:
- narrow reliability fixes that were already justified by current code facts
- measurement-only items where deletion or migration would be risky
- explicit deferred architecture decisions
- Pharmacy L1 design, activated only because a broad pharmacy-agent roadmap is now a real product premise

Pharmacy L1 is still design and gate work. It is not approved implementation.

## Completed Narrow Fixes

### Facts Contract Drift

Status: completed.

What was fixed:
- `generic_clinical_facts_contract_v1` was aligned to current runtime fact paths.
- Runtime fact-path validation now blocks declared `patient_facts.*` / `clinical_facts.*` paths that current runtime does not support.
- A focused backfill script was added and applied to local persisted `skill_versions` contract copies.

Why this was done:
- This was a real contract/runtime drift risk.
- The fix did not require adding L1 fields, canonical facts, or HIS/LIS/PACS placeholders.

Scope boundary:
- Do not use this completed fix as a reason to redesign patient facts extraction.

### KB Index Reliability

Status: completed.

What was fixed:
- PostgreSQL FTS indexing failures can now fail visibly for KB writes.
- Qdrant upsert count is visible and fail-closed for configured KB indexing.
- KB worker parse/reindex routes through checked indexing.
- A read-only KB index health script was added.

Why this was done:
- `kb_chunks` is the KB business table.
- `retrieval_chunks` and Qdrant are retrieval indexes.
- Hidden partial indexing failure was a current reliability risk.

Scope boundary:
- No outbox was introduced.
- `kb_chunks` and `retrieval_chunks` were not merged.
- Case file reading semantics were not changed.

## Measured But Deferred

### Case Retrieval Chunk Lifecycle

Status: deferred after measurement.

Measurement artifact:
- `tasks/case-retrieval-chunks-lifecycle-measurement-2026-05-19.md`

Measured local state:
- PostgreSQL `retrieval_chunks` case volume: 9,991 rows.
- Qdrant case points: 10,422.
- Some orphan-like references exist, including rows referencing missing `review_runs` / `review_cases`.

Decision:
- Do not write destructive GC now.

Why:
- Current volume does not justify deletion risk.
- Retention semantics for reports, evidence traces, inspector tabs, and Qdrant deletion are not ready.

Scope boundary:
- Do not delete by simple `case_version < max-N`.
- Do not delete PostgreSQL rows without Qdrant handling.
- Do not assume evidence references are already fully modeled.

### Case File Reading for General Skills

Status: deferred.

Decision:
- Do not build a case-to-general full-text bridge yet.

Why:
- No concrete blocked product flow has been identified.
- `retrieval_chunks` is not a valid full-file read source because it is a retrieval index, not faithful document storage.

Scope boundary:
- Do not use `retrieval_chunks` for full-file reads.
- Do not build this for architectural symmetry alone.
- If activated later, start from product flow and access boundary, not storage implementation.

## Explicitly Not Started

The following are not started:
- canonical facts shadow
- HIS/LIS/PACS producers
- MPI
- raw external payload storage
- long-term `clinical_fact` table
- broad new clinical facts schema
- L2 clinical typing rewrite
- L3/L4 persistence or caching

These remain governed by:
- `tasks/clinical-data-architecture-decision-ledger-2026-05-19.md`

## Why Pharmacy L1 Became Active

Pharmacy L1 was not activated because of facts contract drift.

It became active because the product premise changed during discussion:
- many pharmacy-related agents are expected, not just one isolated skill
- those agents need shared medication-review facts
- relying on per-skill rediscovery would create repeated rework and memory loss

This activated design work only.

It did not approve:
- runtime extraction changes
- prompt changes
- database schema changes
- `pharmacy_core` runtime writes
- pharmacy facts contract implementation
- validator changes

## Pharmacy L1 Design Artifacts

Current design artifacts:
- `tasks/pharmacy-l1-core-v0-design-2026-05-19.md`
- `tasks/pharmacy-agent-fact-matrix-and-l1-field-backlog-2026-05-19.md`
- `tasks/pharmacy-l1-v0-implementation-gate-2026-05-19.md`
- `tasks/pharmacy-l1-v0-gate-measurement-2026-05-19.md`

The L1 v0 design currently says:
- add `pharmacy_core` only as additive JSON under `patient_facts_json`, if implementation is later approved
- do not add database columns for individual L1 fields
- do not mutate `generic_clinical_facts_contract_v1` into a pharmacy contract
- use a dedicated `pharmacy_l1_core_v0_contract` if implementation is approved
- use contract-aware validation
- keep labs as a flat list, not clinical buckets
- do not persist `risk_context` signals
- do not persist medication reconciliation aggregates
- do not add `evidence_status`
- keep v0 missingness small and rule-defined

The matrix/backlog currently says:
- the matrix is an upper-bound map, not a launch commitment
- backlog fields are not automatically approved for L1
- fields move into L1 only through promotion rules
- derived clinical judgments stay in agent reasoning or L2 unless separately approved

## Current Next Step

The next step is Implementation Gate walk-through, not code.

Gate artifact:
- `tasks/pharmacy-l1-v0-implementation-gate-2026-05-19.md`

Before any L1 implementation starts:
- name first-class launch-target pharmacy agents from the matrix/backlog
- explicitly leave non-launch axes out of v0
- confirm field groups and enum semantics
- confirm contract-aware validator landing path
- confirm final projection point and post-extraction mutator policy
- measure `patient_facts_json` size distribution and expected growth
- measure field extractability on representative deidentified cases
- obtain pharmacist/clinician signoff on field semantics, missingness rules, and representative examples
- ask the user for explicit implementation approval

Current measurement note:
- Local `patient_facts_json` size distribution has been measured.
- p95 is 91,051 bytes across 250 ready rows.
- Estimated growth after `pharmacy_core` is still pending a projection dry-run or representative manual samples.
- Existing structured-data proxy measurement has been completed.
- Proxy result: medication structure exists but is incomplete; age/sex/weight are not currently structured; renal-lab candidate coverage is 54/250 cases.
- True PDF extractability remains pending.

## Guardrail Summary

Do not infer from this checkpoint that:
- all architecture docs are approved for implementation
- Pharmacy L1 implementation has started
- future HIS/LIS/PACS or canonical facts work is now in scope
- every pharmacy-agent matrix row belongs in v0
- every backlog field should be implemented

The current posture is:
- completed narrow fixes stay closed
- deferred architecture work stays visible but inactive
- Pharmacy L1 proceeds only through gate-controlled design and later explicit user approval
