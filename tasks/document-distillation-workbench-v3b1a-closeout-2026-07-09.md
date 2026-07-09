# Document Distillation Workbench v3b-1a Closeout

- Date: 2026-07-09
- Branch: `codex/distillation-workbench-v3b1a-plan`
- Baseline: `235e3433 test: expose distillation0 provenance attestations`
- Result: implemented

## What Was Built

v3b-1a turns the distillation-0 real-run scaffold into a reusable build-phase workbench:

- reusable service module: `backend/app/services/document_distillation_workbench.py`
- generic CLI: `scripts/document_distillation_workbench.py`
- compatibility wrapper for the prior real-run script: `scripts/document_distillation_distillation0_real_run.py`
- model profile example: `tasks/document-distillation-workbench-model-profile-example.json`
- committed redacted summaries for two smoke runs:
  - `tasks/document-distillation-workbench-ppi-expert-consensus-redacted-summary-2026-07-09.json`
  - `tasks/document-distillation-workbench-anti-seizure-adr-redacted-summary-2026-07-09.json`

The CLI supports:

```text
prepare
seal
parse
review-pack
validate
summary
run
```

`seal` computes `prompt_hash`, `source_packet_hash`, `raw_output_hash`, and `captured_at` from actual files. Operators do not hand-compute hashes.

## What Was Proven

- The same generic CLI validates both a PPI expert-consensus run and a non-PPI guideline run.
- Raw-output receipts and independent reviewer decisions are mandatory.
- Redacted summaries expose non-sensitive provenance attestation.
- Local-only full artifacts remain uncommitted.
- `support_only` items cannot become hard findings without causing the run to lose go-qualified status.
- The previous distillation-0 script remains usable as a thin compatibility wrapper.

## Smoke Results

| Run | Source Type | Items | Accepted | Revise | Reject | Go Qualified |
|---|---:|---:|---:|---:|---:|---:|
| PPI expert consensus | `expert_consensus` | 10 | 9 | 1 | 0 | true |
| Anti-seizure ADR guideline | `guideline` | 10 | 6 | 4 | 0 | true |

At least one smoke source is non-PPI.

## What Remains Unproven

- raw PDF/OCR/table ingestion quality
- broad cross-document clinical generality
- clinical expert sign-off
- DB staging import into `knowledge_items` / `evidence_capsules`
- runtime skill consumption
- rule asset publication
- bulk throughput
- true cryptographic proof of reviewer independence

Review independence is operator-attested and mechanically guarded by distinct session IDs plus hash provenance. It is not cryptographically proven.

## Local-Only Boundary

Full source packets, raw model outputs, parsed items, and reviewer decisions remain in ignored local-only directories.

Confirmed:

```bash
git ls-files \
  'tasks/document-distillation-distillation0-real-run-local-only/*' \
  'tasks/document-distillation-distillation0-anti-seizure-adr-real-run-local-only/*'
```

Output was empty.

Committed summaries contain no `quote_text`, `raw_model_output_text`, or `raw_output_file_contents`.

## Verification

Workbench and distillation artifact tests:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_document_distillation_workbench \
  backend.tests.unit.test_document_distillation_distillation0_real_run \
  backend.tests.unit.test_document_distillation_distillation0_artifacts \
  backend.tests.unit.test_document_distillation_v3b0_artifacts -v
```

Result:

```text
Ran 17 tests
OK
```

Knowledge-asset regression tests:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache python3 -m unittest \
  backend.tests.unit.test_knowledge_asset_v3a0_schema \
  backend.tests.unit.test_knowledge_asset_v3a0_routing \
  backend.tests.unit.test_knowledge_asset_v3a0_source_rag \
  backend.tests.unit.test_knowledge_asset_v3a0_ddi_projection \
  backend.tests.unit.test_knowledge_item_ddl \
  backend.tests.unit.test_knowledge_item_import_service \
  backend.tests.unit.test_knowledge_item_review_service -v
```

Result:

```text
Ran 39 tests
OK
```

The knowledge-asset regression run emitted existing psycopg deprecation/resource warnings, but all tests passed.

## Recommended Next Phase

The next mainline step should be `v3b-1b DB Staging Import` if the question is:

```text
Can reviewed workbench output become platform knowledge assets?
```

Run a separate `ingestion-0` spike before bulk processing if the question is:

```text
Can raw PDFs/tables reliably become source packets?
```

Do not start bulk document ingestion until both the workbench path and ingestion-quality path have honest measured passes.
