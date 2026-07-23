# Default Agent capability decision evidence

- Verdict: **PASS**
- Enabled exact Versions: 2
- PPTX: parent `5619ee4e-5cc4-4649-a56e-ed732ef21eea`, child `8bf1c961-6bf1-4254-ad93-c220b53f8026`, Version `6f90020a-68a1-48cc-8f86-a8a00d56aa3d`
- Architecture: parent `0116218d-e18e-4c03-baff-04f7c80f0836`, child `51cf87d0-c1ba-4b98-b999-557519c94aa8`, Version `c46cd539-0fdb-426f-a16b-0eb19a23510b`
- Selection CTA parent: `3116aba1-a9c8-4c87-b726-6921e600f748`
- Entry Shell CTA parent: `850dc4d7-e7d8-4d4b-a72d-2b969ec38f6e`
- Requested-target parent: `c1fe12a9-014d-4c4a-961e-7370249d729c`
- Native-after-discovery parent: `e64af21f-4c87-4101-bb48-922a6a6cf821`
- Entry Shell: `531f9af5-610a-4ad3-8660-a85b4f4aaa89` → `case_workspace`

The JSON sibling contains exact tool order, model audit, Artifact validation, SHA-256, Version facts, and enabled-state evidence.

## Promotion receipt

- Before: no Version opted in; PPTX Versions `6f90020a-...` and `57f66adf-...` were both published; Listing `b404fb06-...` pointed to `6f90020a-...`; Architecture Version `c46cd539-...` was the sole published Version.
- After: only PPTX `6f90020a-...` and Architecture `c46cd539-...` are opted in; each is now the sole published Version for its Skill. No Version was deleted.

## Verification

- PR1: [#426](https://github.com/SepheTT/yxdp2/pull/426), merge `8fd1c92487692862502cdb06e683e4b2e67ddc11`.
- PR2: [#427](https://github.com/SepheTT/yxdp2/pull/427), merge `aa608599a811ce23334a09b385d2c65333ee71b7`.
- PR3 evidence: [#428](https://github.com/SepheTT/yxdp2/pull/428), branch `codex/skill-first-runtime-evidence`.
- Backend focused: 288 passed; frozen General Engine + Tool Protocol: 51 passed.
- Frontend: TypeScript, artifact/chat tests, and production build passed.
- Full backend suite: 6311 run; 78 failures, 190 errors, 45 skipped. The repository-wide baseline is not green; this result is recorded rather than misreported as a pass.
- Browser: desktop PPTX and Architecture artifacts visible/downloadable; 390×844 selection CTA and Entry Shell CTA visible; both download actions clicked successfully.
- Browser diagnostics: no page error. Opening the session-files dialog emitted two duplicate pre-existing Radix `DialogTitle` accessibility errors; artifact download remained functional.
