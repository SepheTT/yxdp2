# Medical Method Creator Post-Roadmap Backlog

Created: 2026-05-03

Status: backlog only; no active phase.

This document records small hardening items discovered after the Phase 0-9 roadmap was closed. It is intentionally not Phase 10 and does not authorize new product scope by itself. Any writable registry editor, new domain variant, runtime behavior, database schema, publish-gate change, sandbox execution, Portable Package behavior change, or new phase must first update the authoritative roadmap and roadmap ledger.

## Guardrails

- Keep changes small and reviewable.
- Prefer code-health, wording, and regression-hardening fixes over new behavior.
- Do not open more clinical types or capability definitions under this backlog.
- Do not change ordinary NL Authoring author workflows unless the item explicitly fixes a regression.
- Each implementation PR must reference this backlog item and keep the ledger status as `post_roadmap_hardening_backlog` unless a new roadmap phase is activated.

## Candidate Items

### B1. Structure capability catalog validation issues

Current issue:

- `catalog_manifest_errors()` emits strings shaped like `capability_id: detail`.
- `/skill-normalize/capabilities` parses those strings with `partition(": ")`.

Target:

- Return structured issues such as `{"capability_id": "...", "detail": "..."}` from the catalog validator.
- Keep the API payload shape unchanged for clients: `validation_status` and `validation_issues`.
- Add/adjust unit coverage so future catalog validation errors cannot drift from the API grouping logic.

Scope out:

- No capability definition changes.
- No runtime pipeline changes.

### B2. Add mobile horizontal-scroll hints to governance tables

Current issue:

- Type Registry and Capability Catalog governance tables intentionally use horizontal scrolling on mobile.
- The UI lacks an explicit small-screen hint that more columns are available offscreen.

Target:

- Add a small `xl:hidden` user-facing hint above each governance table, for example `横向滑动可查看更多列`.
- Keep the existing table structure and responsive smoke coverage.

Scope out:

- No redesign of governance pages.
- No changes to registry/capability payloads.

### B3. Normalize remaining raw-status fallbacks

Current issue:

- Some administrative fallback labels can expose raw enum-like values if a future status is added without a label mapping.

Target:

- Prefer user-facing fallback text such as `待确认（status）` over raw enum-only labels where appropriate.
- Add focused tests only where the fallback is part of a stable helper contract.

Scope out:

- No new statuses.
- No runtime behavior changes.

### B4. Optional review detail artifact status labels

Current issue:

- Review detail artifact status badges may render raw status values such as `completed`.

Target:

- Add a small status-to-label helper for existing artifact statuses.
- Keep unknown statuses visible but wrapped in a user-facing fallback.

Scope out:

- No artifact lifecycle changes.
- No changes to `review_artifact` persistence.
