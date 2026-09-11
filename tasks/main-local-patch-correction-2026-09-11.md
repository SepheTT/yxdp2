# Local main uncommitted patch correction — 2026-09-11

## Scope and baseline

- Worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-main-local-20260911`.
- HEAD/main unchanged: `3d44959475a072f2f94db0829511b75e62741de0`.
- `git ls-remote origin refs/heads/main` returned `8e5b5952cdbbd14f1ee8cf30cc6eba17f078c8f1`.
- Starting batch: 12 tracked dirty files, +233/-11; existing `output/` and `tasks/middle-machine-deployment-20260911/` preserved. No reset, clean, checkout, commit, merge, push, deployment or application restart.
- This closes the named review findings. It is not a full repository, model quality, medical support or middle-machine deployment acceptance.

## Decisions and changes

1. **Replace single-page waiver.** A single page must retain all compared non-whitespace text; being one page never bypasses a failed coverage check. This also catches a short lost condition even if the legacy 95% threshold would be met.
2. **Fix the demonstrated representation mismatch without broad text stripping.** A narrow comparison view accepts simple pipe-table / HTML-table representations only when every cell, empty cell, row and column matches in order and the resulting full comparison text matches the actual page text. Original Markdown, HTML and the raw ordered coverage metric are unchanged. `table_equivalence_verified` is separately reported; raw 0% is not rewritten as 100%.
3. Unknown/nested/styled HTML, real row/column spans, unrepresented sidecar captions/footnotes, unmatched values or surrounding text retain the existing full-Markdown fallback and untrusted pagination status. This is not a replacement document parser or support for every table serialization. Existing multipage raw-text coverage policy is unchanged; the new table-equivalence path requires full equality, not 95%.
4. **Remove the batch's 120-second tool-wide extension.** `agent_default_tool_spec_service.py` now has no difference from HEAD. The QFO catalog regression asserts the existing 30-second timeout. Latest remote main already passes the invocation deadline into retrieval, requests a preloaded reranker on relevant routes, and bounds optional reranking; no evidence justifies a blanket 120 seconds here. No runtime configuration changed.
5. Preserve the batch's canonical-source null omission, frozen Registry identity, pre-call `unit_id` propagation, JSON envelope instruction, attribute representation adapter, deterministic artifact/hash ordering and truthful failure state mapping.
6. **Add actual persistence-boundary verification.** A dedicated opt-in test starts a fresh socket-only PostgreSQL cluster and uses the application's table definitions, Registry transport/audit writer, LangExtract adapter, generated artifacts and real `_verify_audit` / `validate_scope_run`. Only Registry resolution and provider transport are controlled fixtures. It never uses the normal database pool/DSN. A separate old-scope path checks compatibility and original raw-file hash enforcement.

## Executed checks

| Check | Result | What it proves |
| --- | --- | --- |
| OCR selfhost suite | 24 passed | Existing default-off/multipage behavior plus normal table and omission/replacement/changed-value/order/unknown-HTML/context negatives |
| Adapter → backend ParseResult | 2 passed | Actual parsed text preserves the full source on mismatch; legitimate simple table remains readable; raw Markdown/HTML preserved |
| Grounded/composable tests + 5 selected pipeline regressions | 43 passed | Adapter/interface/hash/retry-status and old-scope regressions; most use fixed fixtures |
| Isolated PG controlled integration | 2 passed | Actual audit insert/read and review gate, identity/status/hash rejection controls; legacy raw-file integrity remains enforced |
| DocumentSourceWorkspace DOM | passed | Canonical preview sends no null legacy `source_run_id` |
| TypeScript, dirty old-HEAD tree | failed, existing baseline issue | `assistantTurnView.test.ts:241` lacks `runId`; identical code exists in HEAD, untouched by this batch |
| TypeScript, remote main + exact frontend diff | passed | Temporary `/tmp/yxdp2-main-patch-validation.WNB9ZM` used `git archive 8e5b5952 frontend` plus the actual three-file frontend diff; remote already contains the missing `runId` fix |
| `git diff --check` | passed | No patch whitespace errors |

The PG integration does not stub `_verify_audit` or `fetch_all`, and writes audit records through `record_chat_completion_attempt` / `record_llm_call_with_policy`. It rejects wrong logical/audit/task/provider/model/request identity, wrong run/unit, failed status, changed reviewed artifact, missing audit and altered legacy raw output. Reviewer decisions are constructed test inputs, not a domain expert signature.

Example successful isolated record (2026-09-11 local execution):

```json
{"audit_call_id":"llma_1fa7bcf895eb48baa87a0b3b79172109","external_requests":0,"go_qualified":true,"level":"local-controlled-transport-real-PG","request_hash":"6f9aa2d548d5f4c1b3d6a36ea9cf0d9782707c249c7cd70da9e907c696a9b4b5","run_id":"tmpvj4_cuhp","transport_requests":1,"unit_id":"sblock_2a6f64534fb5a6f0bcb1ce54"}
```

The temporary cluster is stopped and only its constructed test data is removed by test cleanup. No external model, real OCR service, production DB write, genuine PDF ingestion or new browser end-to-end run was performed.

## Failure history retained

1. Initial integration harness used `Settings.model_copy`; failed with `AttributeError: 'Settings' object has no attribute 'model_copy'`. Corrected the test to `dataclasses.replace`, matching the actual Settings type. No business behavior changed to pass.
2. `initdb --no-locale` created SQL_ASCII; the real PG read returned `request_hash` as bytes, causing a bytes/string assertion failure. Set the test cluster explicitly to UTF8; did not normalize production receipt values or bypass identity checks.
3. Old-tree TypeScript failure remains recorded above. The remote-main temporary validation passed without modifying the old local test file.

## Reproduce

From the reviewed worktree (existing dependencies; no installs):

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=ocr-adapter backend/.venv/bin/python -m unittest discover -s ocr-adapter/tests -p test_mineru_selfhost.py -q
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m unittest backend.tests.unit.test_mineru_response_fidelity -v
RUN_ISOLATED_GROUNDED_AUDIT=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m unittest backend.tests.integration.test_targeted_grounded_audit_isolated -v
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=backend backend/.venv/bin/python -m unittest backend.tests.unit.test_grounded_extraction_contract backend.tests.unit.test_agent_composable_qfo_integration backend.tests.unit.test_document_distillation_pipeline.ScopeDrivenDocumentDistillationPipelineTests.test_targeted_grounded_engine_enters_existing_review_gate backend.tests.unit.test_document_distillation_pipeline.ScopeDrivenDocumentDistillationPipelineTests.test_targeted_grounded_engine_checks_registry_snapshot_before_extraction backend.tests.unit.test_document_distillation_pipeline.ScopeDrivenDocumentDistillationPipelineTests.test_targeted_internal_error_exposes_retryable_manifest_state backend.tests.unit.test_document_distillation_pipeline.ScopeDrivenDocumentDistillationPipelineTests.test_scope_run_uses_exact_span_and_opens_review_only_after_complete_coverage backend.tests.unit.test_document_distillation_pipeline.ScopeDrivenDocumentDistillationPipelineTests.test_scope_validation_ignores_bad_quote_hash_on_rejected_item -q
```

From `frontend/`:

```sh
./node_modules/.bin/tsx src/components/document-distillation/DocumentSourceWorkspace.dom.test.tsx
./node_modules/.bin/tsc --noEmit --incremental false
```

The latter command has the documented baseline error on 3d449594; it passed in the temporary latest-main frontend with the exact frontend patch applied.

## Code identity and handoff

SHA-256:

```text
e597a146bca182d2374e30ba6382230da3cbb6629936b60fb5deac70556a2dce  ocr-adapter/app/backends/mineru_selfhost.py
d97ed9065ba3a45cb4acd2d5d0d9f752aaae740cfe6bfa17d20c16f56687a9c8  backend/app/services/document_distillation_pipeline.py
8dd40d5f183b5d6169f002ca33f47932cd72469856d70274f156b5c98e81ab64  backend/app/services/grounded_extraction/engine.py
02433967c8249e1cd702483c9237d81315b83e50c6dbf14159804ce71e32eaec  backend/app/services/grounded_extraction/langextract_adapter.py
ad11436a28ac87e020304ae45e9f7271fc5537a88850c6e1e934d1c384f9855d  backend/tests/integration/test_targeted_grounded_audit_isolated.py
86e78e872d859990de76cc60bf072196aa6e4ba341a718f7605078f247900df8  backend/tests/unit/test_mineru_response_fidelity.py
```

Now: named correctness corrections and proportionate local verification complete; suitable to prepare a scoped source/test commit against latest main, excluding deployment bundles and fixture output. Git commit/merge/push have not been executed.

Later: separately authorized release/integration and verification of any middle-machine documents already parsed with the old waiver. No claim that this local fix repaired historical parsed data or reached that server.

Not needed: new retrieval/Agent/parser system, external model benchmark, whole-history rerun, changing global running flags, or a blanket timeout increase.

Live local frontend 3000 and backend 8000 health returned HTTP 200. Listener PIDs 34097 / 30863 / 30872 retain the medical-kb-main-integration worktree; none was restarted. This patch is not loaded into those processes.
