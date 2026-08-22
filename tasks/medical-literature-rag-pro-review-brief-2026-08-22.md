# Medical Literature RAG Pro Review Snapshot

Date: 2026-08-22

Status: `NOT READY — REVIEW ONLY — DO NOT MERGE`

Base: `main @ 9420f2b5f278f2f33a2fd40c8ee85ebe76c8cc26`

## Review objective

Determine whether the current medical-literature RAG direction is sound before
more implementation work is performed. Review the causal architecture, not the
seven current smoke-test questions in isolation. Do not recommend adding
disease, drug, unit, document-title, or Chinese-question-pattern exceptions.

The target product boundary is evidence-grounded question answering over
uploaded medical guidelines and consensus documents. Patient-specific clinical
decision support is a separate, higher-risk boundary and must not be inferred
from this snapshot.

## Intended pipeline

```text
PDF page/layout routing
  -> OCR for prose
  -> multimodal structure extraction for tables and flowcharts
  -> canonical Document IR atomic evidence
  -> non-citable semantic search units and NL linearization
  -> lexical/vector hybrid retrieval and rerank
  -> hydrate exact citable evidence atoms and parent context
  -> question planning, evidence validation, answerability folding
  -> direct / partial / conflict / none with source receipts
```

The intended representation separates:

1. canonical structure and exact evidence for display, traceability, and
   downstream reasoning;
2. natural-language linearization for embedding and retrieval;
3. broader parent context that is never promoted to exact evidence.

## Direction currently considered sound

- Page-layout routing instead of trusting MinerU block labels alone.
- Cropping tables/flowcharts together with captions, notes, and required
  explanatory text.
- Canonical table/graph structures plus deterministic HTML/Mermaid views.
- Natural-language table-row and flow-edge/path search units; raw HTML and
  Mermaid are not embedded as the primary representation.
- Atomic citable evidence, non-citable semantic search units, and parent context
  as distinct layers.
- Hybrid retrieval, source constraints, group-preserving hydration, exact quote
  receipts, and fail-closed untrusted structures.
- Explicit `direct`, `partial`, `conflict`, and `none` outcomes.

## Verified direction risk

The question-planning and answerability implementation has begun to accumulate
Chinese lexical and grammatical heuristics. Passing all seven smoke questions
as `direct` is not a valid safety or quality target.

Two real-path examples expose the common failure:

1. A diagnostic-threshold question was once returned as `direct` using treatment
   response thresholds (RSI decrease >= 6 and RFS decrease >= 3). A later run
   returned the correct diagnostic thresholds. Target and number co-occurrence
   did not prove the requested clinical predicate.
2. A pediatric-influenza high-risk enumeration contained the substantive answer
   but was marked incomplete after a neighboring severe-manifestation list was
   treated as part of the same enumeration boundary.

The core question is whether coverage should be based on a minimally verifiable
proposition such as:

```text
subject + predicate + value + applicability/context + source + exact_quote
```

rather than target/dimension lexical coverage, without expanding the project
into a full medical knowledge graph.

## Requested review decisions

1. Give `Continue / Change / Stop` decisions for ingestion, representation,
   chunking, retrieval, question planning, evidence verification,
   answerability, medical safety, evaluation, and UI.
2. Separate deterministic host invariants from semantic judgments that should
   not be encoded as an ever-growing regex system.
3. Define the smallest sufficient contracts for atomic evidence, semantic search
   units, structured tables/graphs, question plans, propositions/claims,
   coverage, and citation receipts.
4. Define safe completeness semantics for enumerations and two-source
   comparisons.
5. Compare a Dify-like generic parent-child RAG baseline, this three-layer
   evidence architecture, and full ingestion-time structured medical knowledge.
6. Identify which current code should be retained, reduced, rewritten, deleted,
   or deferred.
7. Propose a 35-45 case real-path evaluation with development/held-out
   separation, hard negatives, paraphrases, and repeated-run stability.

The primary acceptance constraint is not the number of direct answers. It is:

- wrong predicate/source/applicability `direct = 0`;
- untrusted table/graph `direct = 0`;
- correct evidence recall and citation binding;
- calibrated `direct / partial / conflict / none` outcomes on held-out cases.

## Primary code entry points

- `backend/app/services/document_semantic_search_unit_service.py`
- `backend/app/services/document_retrieval_projection_service.py`
- `backend/app/services/document_retrieval_gateway.py`
- `backend/app/services/document_structural_qa_adapter.py`
- `backend/app/services/document_structure_repair_service.py`
- `backend/app/services/document_rag_question_plan_service.py`
- `backend/app/services/document_dual_layer_rag_service.py`
- `backend/app/services/tool_runtime/answer_from_kb_tool.py`
- `backend/app/llm/prompts/tasks/document_rag_question_plan.md`
- `backend/app/llm/prompts/tasks/document_rag_answerability.md`
- `frontend/src/components/library/document-workspace/DocumentWorkspace.tsx`
- `frontend/src/components/chat/DocumentGroundedAnswer.tsx`

## Supporting plans and prior reviews

- `tasks/document-semantic-search-workspace-master-plan-2026-08-21.md`
- `tasks/default-agent-kb-chat-reliability-plan-2026-08-22.md`
- `tasks/document-visual-structure-dual-representation-plan-2026-08-21.md`
- `tasks/document-visual-structure-dual-representation-claude-opus-review-2026-08-21.md`

Prior plan/review claims are evidence inputs only. Independently inspect the
current diff and do not treat those documents as proof that the implementation
is correct or complete.

## Snapshot verification at commit preparation

The snapshot intentionally records the current imperfect state instead of
patching tests merely to make the review branch green:

- Backend focused medical-document RAG suites: 149 tests, 148 passed, 1 failed.
  The failure expected `none` but received `partial` when a contextual subject
  lacked the required target on the same document page.
- Agent Runtime suite: 94 tests, 91 passed, 3 reported failures. The reported
  failures include a crash-prefix terminal-state mismatch and a local capacity
  test path resolved as a directory (`EISDIR`).
- Frontend document-grounded Chat suites: 35 passed, 0 failed.
- Frontend TypeScript `tsc --noEmit`: passed.

These results are not release evidence. They are additional review inputs for
the answerability-state and runtime-boundary analysis.
