# Offline content release V1 acceptance results

Status: **FUNCTIONALLY READY in the isolated validation scope**

## Baseline

- Exact application baseline: `main` / `66c1c3e58182209582072f8a0cbf0e6c3df0e7c5`.
- Fresh target database: `pharmacy_review_content_v4` on isolated PostgreSQL port `55432`.
- Four required families installed: clinical Skill, Workflow V2, uploaded knowledge, distilled knowledge.
- Clinical full Sandbox proof: `d1bff829-43c9-4e4f-85fc-1c30865efd42`, non-fake provenance.
- Workflow V2 full `studio_eval` proof: `8acf9f8c-7ba7-4700-bdfe-8009ac50ef2`, exact target owner/version.
- Both knowledge documents reached searchable state and passed deterministic retrieval probes.
- Activated receipt: `940875bc-ad34-4db9-b2d7-9c1bb073277e`.

## Increment and idempotency

- Source accepted the activated receipt and generated a complete, self-contained next package.
- Duplicate upload with the same idempotency key returned the same deployment.
- All four content hashes were unchanged; target refs and row counts stayed unchanged while all four assets were revalidated.
- Activated increment receipt: `1ce9fd77-afd3-419d-ba21-67e27d604e7d`.
- Receipt chain points to baseline receipt `940875bc-ad34-4db9-b2d7-9c1bb073277e`.
- Exactly one target deployment remained current.

## Negative and crash cases

- Archive contract tests reject tamper, inventory mismatch, unknown roots, path traversal, backslashes/absolute paths, duplicate names, symlinks, encryption, zip bombs, and unsupported families.
- Target gates reject fake clinical Sandbox proofs, stale generation, stale worker owner, target/build/base/receipt drift, missing OCR policy, and invalid restore evidence.
- The existing worker's 15-second lease sweep recovered an expired indexing reconciliation in the real isolated worker; no new daemon was added.
- Unit coverage additionally proves the sweep reuses the persisted generation and owner token.

## Restore and re-anchor

- A third release was created from the latest receipt, installed, validated, activated, and deliberately failed at post-activation smoke.
- Target persisted `restore_required` and emitted a hash-bound host handoff.
- Both isolated workers were stopped and `pharmacy_review_content_v4` was replaced from a real custom-format PostgreSQL dump.
- After restore, the degraded deployment was absent and the prior increment was the sole current state.
- Backend verified handoff, backup receipt schema/hash, restore result bindings, live state, and four-asset smoke.
- Restored receipt: `38a248f4-3121-4d36-9013-dba5f4c77a3d`.
- Source accepted that restored receipt and exported the next complete package with `based_on.receipt_id=38a248f4-3121-4d36-9013-dba5f4c77a3d`.
- Machine-readable evidence: `content-release-v1-recovery-drill-result.json`.

## Application and outer offline delivery

- Exact-main application archive: `/Volumes/KIOXIA1T/yxdp2-content-release-validation-main/releases/medai-release-66c1c3e5.tar.gz`.
- Application SHA256: `0e00558e65e5b2bc522a568dc0e22139b5b48dc766a3a4d4f2d166d162b61733`.
- App+content delivery directory validation passed at `/Volumes/KIOXIA1T/yxdp2-offline-content-validation.gfp7zz`.
- Validation report: `/Volumes/KIOXIA1T/yxdp2-offline-content-validation.gfp7zz/reports/offline-delivery-dir-validate-report-20260809-233321.json`.
- Boundary: the rehearsal used an empty runtime seed placeholder because no real seed path was supplied. It proves the application/content package binding and validators, not that the directory is ready to hand to a hospital.

## Automated and visual checks

- Backend targeted unit tests, Python compilation, shell syntax, `git diff --check`, frontend TypeScript, and Next.js production build passed.
- In-app browser rendering passed at 1440×900 and 1280×800 with no horizontal overflow or console errors.
- Strict design-source comparison remains blocked only because the previously approved mockup is not available as an openable source artifact; see `/design-qa.md`.
