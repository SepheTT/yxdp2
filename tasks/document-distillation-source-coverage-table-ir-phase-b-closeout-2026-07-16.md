# Document Distillation Table IR Phase B Closeout

## Build Identity

- base_sha: `daa82d97cb4312bc67985b34f30e6afa9ef2f0e2`
- branch: `codex/document-distillation-table-ir-phase-b`
- plan: `tasks/document-distillation-source-coverage-table-ir-phase-b-publish-retrieval-plan-2026-07-16.md`
- schema_changes: `0`

## Contract Counts

- deterministic KB document identity: `projected_kb_doc_id(version_id)`
- deterministic chunk identity: `projected_chunk_id(version_id, item_id, source_ref)`
- deterministic asset identity: `projection_asset_id(kb_chunk_id)`
- synthetic V2 PostgreSQL publish fixture: `1` current system KB document
- synthetic V2 PostgreSQL publish fixture: `2` searchable chunks
- synthetic V2 PostgreSQL publish fixture: `1` table-row chunk + `1` table-index chunk
- synthetic V2 PostgreSQL publish fixture: `2` projection assets
- publish-bound hashes: `parse_run_id`, `coverage_hash`, `table_asset_hash`
- coverage regression dimensions: `4`
- explicitly tested non-publishable coverage states: `4`
- full T8 workbench delivered: `0`
- real MinerU/T11 clinical acceptance runs: `0`

## Verification

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_phase_b_publish \
  backend.tests.unit.test_document_distillation_lifecycle_service \
  backend.tests.unit.test_document_distillation_skill_projection_service \
  backend.tests.unit.test_distilled_skill_hybrid_retrieval \
  backend.tests.unit.test_default_agent_kb_scope_service \
  backend.tests.unit.test_tool_runtime_default_agent_kb_scope \
  backend.tests.unit.test_search_skill_kb_tool_builder -v
```

- result: `78 passed`

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_distillation_api \
  backend.tests.unit.test_document_distillation_ir_service \
  backend.tests.unit.test_document_parse_orchestrator_service -v
```

- result: `87 passed`

```bash
cd frontend
npx tsx src/lib/document-distillation-workbench.test.ts
npx tsx src/components/document-distillation/DocumentDistillationCoverageFlow.dom.test.tsx
npx tsc --noEmit --pretty false
npm run build
```

- workbench result: `5 passed`
- DOM result: `passed`
- TypeScript result: `passed`
- production build result: `passed`, `51` static-page generation slots completed

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v
```

- repository-wide result: `6117 run`, `80 failures`, `186 errors`, `42 skipped`
- Phase B focused/API/Phase A guard failures in the dedicated commands above: `0`
- repository-wide failures include missing local-only fixtures and unrelated legacy integration/configuration suites; the repository-wide merge gate is therefore not green in this worktree.

## Boundary

- Phase B publish, projection, exact context, strict retrieval, evidence `ref_id`, and minimal existing-page coverage handling are implemented.
- Full T8 table-image/spot-check workbench remains Phase C.
- Real MinerU deployment and T11 clinical acceptance remain separate operational validation.
- No raw MinerU artifact, document source text, claim text, or quote text is recorded in this closeout.
