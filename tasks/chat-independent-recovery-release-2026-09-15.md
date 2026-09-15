# Independent document navigation and failure display fixes

## Scope and acceptance

Preserve independently useful changes without enabling a new review policy:

- Find tolerates layout whitespace only and maps matches back to unchanged original text. Punctuation, case, numbers, units and evidence identities are not rewritten. Find results remain navigation, not citable evidence.
- A repeated identical read request receives actionable no-retry feedback; repeating that same failure immediately again closes the local evidence subtask. Different requests remain possible. This is not a new global call budget.
- Current/history error displays distinguish incomplete or truncated review from an absence of document evidence. Backend V23-specific failure production stays in the separate V23 change.

No model route, default contract, source data or running service is changed by this release operation.

## Fresh offline validation

Validated from an archive of `0e0378209dc808bfe0da5d2efee7515cce5fc179` with only this group's proposed tracked/new files applied. Only installed dependency directories were linked; no local `.env`, storage, experiment scripts or unpublished fixtures were copied.

- Backend: 198 tests discovered, **197 passed / 1 skipped / 0 failed**. The skipped PostgreSQL timeout integration test could not connect in the sandbox and is not counted as passed.
- Frontend: **24 Node-runner tests passed**, including current/history failure rendering and Chat DOM tests; some test files contain additional internal assertions, not added to this count.
- Frontend TypeScript: `tsc --noEmit --incremental false` passed.
- No LLM calls, application/database writes, service restart, OCR, CI or remote deployment.

Backend command (from repository root, with installed virtualenv):

```sh
PYTHONPATH=backend:scripts LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false \
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_find_navigation \
  backend.tests.unit.test_document_source_reading_service \
  backend.tests.unit.test_document_retrieval_gateway \
  backend.tests.unit.test_composable_candidate_reference_protocol \
  backend.tests.unit.test_composable_review_citation_recovery \
  backend.tests.unit.test_chat_answer_support_boundary \
  backend.tests.unit.test_document_source_limited_explanation_service \
  backend.tests.unit.test_agent_composable_completion_loop \
  backend.tests.unit.test_limited_explanation_review_pair_contract -v
```

Frontend commands (from `frontend`):

```sh
node --import tsx --test src/lib/assistantTurnView.parent-status.test.ts \
  src/lib/assistantTurnView.test.ts src/lib/chat-pi-runtime.test.ts \
  src/lib/document-grounded-chat.test.ts \
  src/components/chat/ChatView.pi-runtime.dom.test.tsx \
  src/components/chat/DefaultAgentResultCard.test.tsx
node node_modules/typescript/bin/tsc --noEmit --incremental false
```

The separate V23 merge validation repeats these backend cases on updated main `d5b800cd3d4f8ce49648bc827f7c1319c7e4e2d2`. Existing historical live Find evidence was inspected during inventory but **not rerun** here. This release does not certify clinical answer accuracy or solve all output truncation.

**Decision: READY for the scoped code merge; no application deployment performed.**
