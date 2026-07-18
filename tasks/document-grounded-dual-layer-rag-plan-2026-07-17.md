# Unified Dual-Layer RAG Plan for Document Chat and Default Agent

**Date:** 2026-07-17
**Status:** implemented and locally verified
**Baseline:** `origin/main@af337731`
**Target:** one focused implementation goal for shared document retrieval, Document Chat, and Default Agent

## 0. Decision

The current system must stop treating an approved lexical hit as an answer and stop making distillation a prerequisite for Default Agent document retrieval. Document Chat and Default Agent will share two evidence layers in parallel:

```text
question
├── readable ordinary source documents
├── current version's approved distilled knowledge
└── exact current parsed source runs
        ↓
hybrid candidate recall (PG FTS + Qdrant)
        ↓
one shared rerank
        ↓
structured answerability decision
        ↓
answer with explicit evidence tier, or decline/clarify
```

This is not a choice between distillation and RAG:

- source-document RAG provides coverage for ad hoc reading questions;
- approved distillation provides reviewed, versioned knowledge for stable reuse;
- relevance is decided before evidence tier;
- among directly answerable evidence, approved knowledge is preferred;
- a weak approved hit must never suppress a directly relevant source hit.

The same retrieval core serves two consumers:

- Document Chat searches the selected document's current approved projection and exact source run;
- Default Agent searches all readable ordinary documents, current approved projections, and exact source runs associated with readable current distilled documents;
- ordinary Skills and hard-finding/rule execution keep their current approved/bound-KB policy in this slice.

Distillation decides evidence tier and reuse priority. It does not decide whether Default Agent may retrieve the source document.

## 1. Verified Current Facts

### 1.1 The visible failure is deterministic

For the question `抗癫痫药物的使用年龄范畴`, the current analyzer produces:

```text
ASM(3) + 使用(1) + 年龄(2) + 范畴(2)
```

The cardiovascular claim matches `ASM + 使用 + 年龄`, receives `coverage=0.75`, and is admitted even though it does not provide an age range. The missing relation/answer type is not checked.

### 1.2 Candidate existence currently becomes answerability

`backend/app/services/document_grounded_chat_service.py::build_document_grounded_answer` currently:

1. obtains approved candidates;
2. obtains raw structural matches;
3. immediately returns approved claims whenever `approved` is non-empty;
4. shows raw matches only when no approved candidate exists;
5. performs no LLM answer synthesis or semantic answerability decision.

The frontend then labels this result `已审核结论`, conflating source review state with answer correctness.

### 1.3 The two reusable retrieval capabilities already exist

The repository already has:

- PostgreSQL FTS in `backend/app/retrieval/pg_fts.py`;
- Qdrant semantic retrieval and real embedding status in `backend/app/retrieval/vector_qdrant.py`;
- hybrid merge in `backend/app/retrieval/pg_qdrant_stack.py`;
- BGE cross-encoder code in `backend/app/retrieval/reranker.py`;
- current-version distilled KB projections, including table-aware projected chunks;
- Document IR with paragraph blocks, table rows, cell header paths, captions, footnotes, locators, and page numbers.

Do not add RAGFlow, another vector database, another embedding client, or another parser.

### 1.4 The missing capability is a source-document retrieval projection

Document IR is persisted for new runs, but its source blocks are not projected into a run-scoped PG/Qdrant index. The live historical anti-seizure document has only three distilled KB chunks and no mapped raw KB document.

The source projection must use a separate retrieval scope, not `source_scope='kb'`. Default Agent may search it only through the new shared resolver that derives exact readable run IDs; ordinary Skill KB resolution must not accidentally inherit it.

### 1.5 Reranker readiness was a required preflight

At planning time, `FlagEmbedding==1.4.0` was declared in `backend/pyproject.toml` and the BGE reranker model was cached locally, but the active local venv reported `package_available=false`. T0 therefore required a real load check rather than treating configuration as runtime readiness. The implementation closeout in section 10 records the verified result.

## 2. Product Contract

### 2.1 Evidence tiers

| Tier | Meaning | May answer in Document Chat | May answer in Default Agent |
|---|---|---:|---:|
| `approved_knowledge` | current-version, approved distilled item with valid evidence | yes, preferred | yes, preferred |
| `source_document` | readable ordinary KB document or current parse-run paragraph/table evidence | yes, visibly labelled | yes, visibly labelled |

`approved_knowledge` is not a relevance boost. A candidate must first be directly answerable. Tier priority applies only after that gate.

Default Agent's default readable corpus is therefore:

```text
all readable ordinary kb_documents
+ all readable current distilled projections
+ exact current document_source runs linked to those readable distilled documents
```

No manual KB binding is required for the platform Default Agent. Existing user/file/document readability remains the scope boundary. A non-default Skill continues to use its explicit bound/readable KB scope and does not automatically inherit `document_source` runs.

### 2.2 Decision matrix

| Approved evidence | Source evidence | Result |
|---|---|---|
| direct | direct or absent | answer from approved knowledge; source may corroborate |
| weak/unrelated | direct | answer from source and label it as source-only; do not display the weak approved item |
| absent | direct | answer from source; mark a possible distillation gap |
| partial only | partial only | answer only the supported part and state what remains unanswered |
| neither direct nor partial | either absent or weak | do not answer; ask a useful clarification when possible |
| directly conflicting | directly conflicting | do not merge into one conclusion; show that the evidence needs review |

For the reported age-range question, the cardiovascular approved claim must be rejected. If the source has an age-range passage/table row, answer from that source. Otherwise say that the current evidence cannot answer a universal age range and ask for the specific drug or population.

The matrix applies equally to Document Chat and Default Agent. The only difference is corpus scope: one selected document versus all readable documents.

### 2.3 User-facing wording

Use source state, not authority theatre:

- approved answer heading: `基于已审核知识`;
- source-only answer heading: `基于文献原文`;
- source-only badge: `尚未整理为已审核知识`;
- partial result: `文档只能回答部分内容`;
- no answer: `当前文档未检索到足够依据`;
- never use `已审核结论` as the whole-answer heading.

Show the concise answer first. Put source excerpts below it and keep long evidence collapsed by default. Do not repeat the same claim once as the answer and again as a full-size evidence card.

Default Agent citations must carry the same evidence-tier distinction. It may answer from source text, but it must not label source-only evidence as reviewed knowledge.

## 3. Scope

### 3.1 In scope

1. A run-scoped source-document index derived from current Document IR.
2. One shared candidate layer for ordinary KB documents, approved projections, and source projections.
3. PG FTS + Qdrant recall for both approved and source evidence tiers.
4. A Default Agent readable-scope resolver that returns both KB doc IDs and exact source run IDs.
5. Default Agent tool wiring that consumes both tiers without changing non-default Skill scope.
6. One shared BGE rerank over the union of candidates.
7. One bounded structured strong-model call for answerability and evidence-constrained synthesis/selection.
8. Updated document-answer response contract, Default Agent tool result, and existing Chat presentation.
9. Focused regressions for same-entity/wrong-relation failures, tables, source fallback, and no-answer behavior.
10. A real local acceptance run against a newly parsed version of the target document or another run with equivalent source artifacts.

### 3.2 Explicit non-goals

- no RAGFlow/LlamaIndex/GraphRAG dependency;
- no new vector database or new database tables;
- no new document-management or Chat page;
- no new manual binding page for Default Agent;
- no automatic `document_source` expansion for non-default Skills or hard-finding/rule runtimes;
- no automatic approval, automatic knowledge mutation, or automatic repair;
- no rework of MinerU, OCR, table IR, coverage review, publishing, or distillation prompts;
- no broad evaluation program, sealed holdout process, governance platform, audit dashboard, or security project;
- no claim that a missing retrieval result proves the source document lacks the information;
- no title-only matching from a distilled document to an arbitrary library document.

## 4. Technical Design

### 4.1 Source-document projection

Add a small service close to the existing retrieval stack, for example:

```text
backend/app/services/document_source_retrieval_service.py
```

It converts `document_ir.json` into retrieval chunks:

- paragraph/definition/recommendation blocks retain page, locator, block ID, and source hash;
- oversized text blocks are split into bounded sentence windows without crossing page or structural-block boundaries;
- each structured table row is rendered with table caption, applicable column/row header paths, row values, page, table ID, row ID, and relevant footnote text;
- placeholder or `parse_failed` table text remains source-only and is labelled as such; it must not be represented as proven structured data;
- chunk IDs are deterministic from parse run, source block/table row identity, and content hash.

Index these chunks through existing `upsert_retrieval_chunks` and `upsert_semantic_chunks` using:

```text
source_scope = document_source
run_id       = the bound distillation run
doc_id       = the distilled document_id
file_id      = the source file_id when available
```

Extend the existing PG and Qdrant search filters to accept `document_source` and require an exact `run_id`. Do not create a duplicate `kb_documents` row for this source projection. Document Chat supplies its pinned run ID; Default Agent receives eligible run IDs only from the readable-scope resolver in section 4.3.

Write one small run artifact such as `document_source_index_receipt.json` containing only index mode, chunk count, content hash, and embedding status. It is functional state for retry/diagnosis, not a new audit subsystem.

### 4.2 Index lifecycle

After a new parse has persisted Document IR successfully:

1. build the source projection;
2. upsert PG FTS chunks;
3. attempt Qdrant vectors with the configured real embedding path;
4. record `hybrid`, `lexical_only`, or `failed` in the receipt;
5. make the operation idempotent for retries.

An unavailable vector service must not corrupt or discard the parsed document. PG lexical retrieval remains usable, but the UI/result diagnostics must not call the mode `hybrid` unless vectors are actually available.

Version pinning stays simple: document Chat searches only the `run_id` already pinned in `document_context_json`. Superseded runs may remain indexed because no current session is allowed to silently change its pinned version.

Historical versions without `parse_run_id`, Document IR, or source index remain distilled-only. If their source artifact can be resolved by the exact run binding, a one-time idempotent backfill is allowed. Otherwise the user must create a new parse run; title matching is forbidden.

### 4.3 Shared readable scope and candidate adapters

Use one internal scope contract:

```json
{
  "ordinary_kb_doc_ids": [],
  "distilled_kb_doc_ids": [],
  "document_source_run_ids": []
}
```

For Document Chat, construct it from the pinned document/version/run only. For platform Default Agent, extend the existing all-readable-KB resolver rather than creating a second permission system:

1. classify readable `kb_documents` by `source_channel='distillation'` versus ordinary source documents;
2. for each readable current distilled projection, resolve its exact `distilled_document_versions.run_id/parse_run_id`;
3. include a `document_source` run only when it belongs to that readable current document/version;
4. if the ordinary KB document and the source projection represent the same exact source file/hash, keep one source candidate identity rather than showing duplicate raw evidence;
5. never use title equality to establish identity.

This resolver is called automatically for platform Default Agent. Non-default Skills continue to receive only their existing bound/readable `doc_ids` unless a later product decision explicitly expands them.

The shared retrieval service then uses three adapters:

#### Adapter A: ordinary source documents

Reuse the existing `search_kb_hybrid` ordinary-document path for readable, non-distillation `kb_documents`. Label returned candidates `source_document`.

#### Adapter B: approved distilled knowledge

Reuse the current-version projected KB document and existing approved-consumption gates:

1. resolve `projected_kb_doc_id(version_id)` from the pinned current version;
2. use existing strict distilled hybrid retrieval for candidate generation;
3. hydrate projection metadata to recover item IDs and exact source refs;
4. intersect candidates with the collection's consumable approved items before they can become formal citations;
5. preserve table projection metadata and page locators.

Do not embed a second copy of approved items and do not weaken approval, stale, lifecycle, quote-hash, or projection-asset checks.

Legacy versions without formal projection assets may continue through the current approved-item loader, but they do not gain fabricated semantic/source identities.

#### Adapter C: distillation source runs

Search `source_scope='document_source'` by the exact eligible run IDs from the scope contract. Label returned candidates `source_document`. These candidates are original source evidence, not approved knowledge.

### 4.4 Dual recall and rerank

Replace the current `if approved: return ...` policy with a unified candidate contract:

```json
{
  "candidate_id": "stable-id",
  "evidence_tier": "approved_knowledge | source_document",
  "text": "bounded retrieval text",
  "page_no": 4,
  "source_identity": {},
  "retrieval_scores": {
    "lexical": 0.0,
    "semantic": 0.0,
    "rrf": 0.0,
    "reranker": 0.0
  }
}
```

For each question, regardless of whether the caller is Document Chat or Default Agent:

1. retrieve up to a bounded candidate count from each eligible adapter in parallel;
2. union and deduplicate by stable candidate ID;
3. run the existing BGE cross-encoder once over the union;
4. retain a small top set for answerability assessment;
5. never add an authority/tier bonus to the reranker score.

Reranker failure must be explicit in internal result metadata. The implementation may continue with hybrid ordering plus the answerability gate, but must not silently report that reranking ran.

### 4.5 Structured answerability and synthesis

Reranking is not sufficient because semantic similarity can still confuse `年龄是风险因素` with `适用年龄范围`. Add one bounded structured model task using the existing model resolver/client.

Input:

- the question;
- no more than the top reranked candidates;
- stable candidate IDs, evidence tier, and exact bounded evidence text;
- no unrelated conversation history or full PDF.

Output contract:

```json
{
  "answerability": "direct | partial | none | needs_clarification | conflict",
  "answer_text": "",
  "selected_candidate_ids": [],
  "missing_information": "",
  "clarifying_question": ""
}
```

Rules:

- `direct` and `partial` require at least one selected candidate;
- selected IDs must be a subset of this call's candidates;
- every displayed citation is derived by the server from the selected IDs, never invented by the model;
- the model may synthesize only what the selected evidence states;
- `none`, `needs_clarification`, and `conflict` cannot emit a clinical conclusion;
- model failure returns a restrained evidence-insufficient result rather than falling back to the old list-copy behavior.

This one call is intentionally narrow. Do not add an agent loop, query-planning loop, self-consistency pass, or multiple judge roles.

For Document Chat, the task returns the synthesized `answer_text`. For Default Agent tool use, the same task returns answerability plus the selected evidence set; the Default Agent produces the conversational wording from those selected results. This avoids a second independent relevance policy while preserving the existing Agent response flow.

### 4.6 Response and frontend contract

Extend the existing `document_grounded_answer` envelope instead of adding an API:

```json
{
  "answer_status": "answered | partial | possible_distillation_gap | needs_clarification | not_found_in_document | evidence_conflict",
  "answer_text": "",
  "evidence_tier": "approved_knowledge | source_document | mixed | none",
  "knowledge_citations": [],
  "raw_block_matches": [],
  "clarifying_question": "",
  "retrieval_mode": "hybrid | lexical_only",
  "reranker_applied": true
}
```

The existing SSE data part and message artifact remain the transport and persistence mechanism. Preserve source-key/hash-based full-source lookup.

Update `DocumentGroundedAnswer.tsx` to:

- render `answer_text` as the primary answer;
- show evidence tier with the wording in section 2.3;
- display only selected evidence;
- collapse long source excerpts by default;
- show a useful clarification action/text when needed;
- keep `possible_distillation_gap` feedback entry for source-only hits;
- continue rendering legacy stored answer envelopes without migration.

### 4.7 Default Agent tool contract

Keep the existing `search_skill_kb` tool name and Default Agent prompt/tool loop. In the Default Agent branch only:

1. resolve the full shared readable scope from section 4.3;
2. call the shared dual-layer retrieval/rerank/answerability service;
3. return only selected direct/partial candidates, plus answerability and tier metadata;
4. allow the existing focused retry when the result is `none` or `needs_clarification`;
5. tell the model to prefer direct approved evidence but to answer from direct source evidence when no approved item covers the question;
6. require citations to state `已审核知识` or `文献原文` accurately.

Minimum tool result addition:

```json
{
  "answerability": "direct | partial | none | needs_clarification | conflict",
  "results": [
    {
      "evidence_tier": "approved_knowledge | source_document",
      "review_status": "approved | source_only",
      "doc_title": "",
      "version_id": "",
      "page_no": 1,
      "content": ""
    }
  ]
}
```

The non-default Skill builder remains on the current bound-doc behavior in this slice. Do not make source runs globally visible merely because the tool function is shared.

## 5. Implementation Tasks

### T0. Functional preflight

- Synchronize the backend venv with the already-declared `FlagEmbedding` dependency.
- Run `python -m app.cli.reranker_check --load-model` against the cached/configured model.
- Probe one real embedding call and confirm non-placeholder vector status.
- Record only the functional result in the closeout; do not turn this into deployment work.

### T1. Build source retrieval chunks

- Implement paragraph/window and table-aware row rendering from Document IR.
- Preserve exact source identity, page, locator, table/row/cell/header relationships.
- Add deterministic chunk/hash tests, including a table whose value is meaningless without its headers.

### T2. Add run-scoped source indexing/search

- Add `document_source` support to existing PG/Qdrant filters.
- Add idempotent source index creation after successful parse persistence.
- Add source hybrid search by exact run ID.
- Add receipt and lexical-only behavior.
- Do not create a duplicate global KB document; expose source runs to platform Default Agent only through the exact readable-scope resolver.

### T3. Build the shared readable scope and candidate adapters

- Extend the Default Agent all-readable resolver to return ordinary KB IDs, distilled projection IDs, and exact eligible source run IDs.
- Reuse ordinary KB hybrid retrieval for raw library/source documents.
- Retrieve the current version's projected KB candidates semantically and lexically.
- Hydrate item/source identities and reapply approved-consumption checks.
- Retrieve exact current source runs through `document_source` scope.
- Deduplicate ordinary/source-run evidence by exact file/hash/version identity, never title.
- Preserve legacy approved-item fallback without inventing mappings.

### T4. Add the unified rerank pipeline

- Normalize both tiers into one candidate type.
- Rerank the union once.
- Keep relevance independent from evidence tier.
- Expose whether reranking actually ran.

### T5. Add structured answerability and synthesis

- Add the Pydantic output model and one focused prompt/task.
- Validate candidate-ID membership and status invariants server-side.
- Implement the decision matrix from section 2.2.
- Return selected evidence for Default Agent as well as synthesized text for Document Chat.
- Remove the `approved exists -> answer` early return.

### T6. Wire both consumers and update presentation

- Replace `已审核结论` with tier-accurate headings.
- Render concise synthesized answer before evidence.
- Distinguish approved evidence from source-only evidence.
- Keep legacy message rendering.
- Wire platform Default Agent to the shared scope and retrieval service.
- Extend the tool result/prompt so source-only evidence may answer but cannot be called reviewed knowledge.
- Keep non-default Skill tool scope unchanged.

### T7. Focused regression coverage

Backend tests must include:

1. `使用年龄范围` rejects the cardiovascular age-risk claim;
2. the same question selects a source paragraph/table row that actually gives an age range;
3. a weak approved hit does not suppress a direct source hit;
4. a direct approved hit is preferred over corroborating source text;
5. partial evidence produces a partial answer, not an invented complete answer;
6. no direct evidence produces no answer;
7. an underspecified all-class question can ask for a specific drug;
8. selected candidate IDs outside the input are rejected;
9. model/reranker failure does not restore list-copy behavior;
10. a table row retains caption/header/footnote context;
11. exact run/version scoping prevents cross-version source retrieval;
12. Default Agent retrieves a direct ordinary/raw document result when no distilled item covers the question;
13. Default Agent prefers a direct approved result over duplicate/direct raw evidence from the same source;
14. a weak approved result does not suppress a direct raw result in Default Agent;
15. unreadable source runs never enter the Default Agent scope;
16. non-default Skills do not automatically receive `document_source` runs;
17. existing approved, gap, no-hit, multi-document, source-detail, feedback, and Default Agent scope tests remain green.

Frontend tests must include:

1. approved answer heading and evidence badge;
2. source-only answer heading and gap wording;
3. no-answer and clarification states;
4. no duplicate answer/evidence presentation;
5. legacy envelope rendering;
6. Default Agent source citations distinguish `文献原文` from `已审核知识`.

### T8. Real local acceptance

Use a newly parsed `mineru_table_first` run whose Document IR and source file are available. If the historical anti-seizure pilot cannot be exactly source-bound, create a new version from the original PDF rather than title-match it.

Verify in the real UI:

1. `抗癫痫药物的使用年龄范畴` never returns the cardiovascular recommendation as the answer;
2. if the source contains a direct age-range passage/table row, the answer is labelled `基于文献原文` unless an approved item directly covers it;
3. if the source does not directly answer it, the UI says evidence is insufficient and asks for a specific drug/population;
4. an existing approved positive question still answers from approved knowledge;
5. an original-text-only positive question returns a source-grounded answer with page and full-source navigation;
6. Default Agent answers an original-document-only question from readable source evidence;
7. Default Agent prefers a directly relevant approved item when both tiers directly answer;
8. the same source document is not displayed twice merely because raw and distilled projections both exist;
9. a non-default Skill keeps its previous bound-KB behavior.

## 6. Verification Commands

Exact new test module names may follow repository convention, but implementation must provide one explicit command covering the new source index and dual-layer answer service, plus the existing suites:

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_source_retrieval_service \
  backend.tests.unit.test_document_grounded_dual_layer_rag \
  backend.tests.unit.test_document_grounded_chat_service \
  backend.tests.unit.test_default_agent_kb_scope_integration \
  backend.tests.unit.test_search_skill_kb_tool_builder \
  backend.tests.unit.test_document_distillation_phase_b_publish \
  backend.tests.unit.test_tool_runtime_default_agent_kb_scope -v

cd frontend
npm run test:document-distillation-phase-c
npx tsc --noEmit --pretty false
npm run build
```

The implementation closeout must also include the reranker readiness command and the real UI/Default Agent checks from T8. Synthetic fixtures may prove mechanics but may not be presented as the real acceptance result.

## 7. Hard Stops

Stop and return to review if implementation would require any of the following:

1. raw source chunks must be inserted as globally readable `kb_documents`;
2. approved status or evidence completeness must be weakened to improve recall;
3. relevance priority is implemented as a fixed approved-tier score bonus;
4. Default Agent source evidence is displayed as reviewed/approved knowledge;
5. non-default Skills or hard-finding runtimes silently inherit all raw source runs;
6. a title match is used to bind historical source content;
7. the model may cite or select evidence IDs not supplied in its candidate set;
8. reranker/model failure silently falls back to the old approved-list answer;
9. a raw table row is indexed without its header context;
10. a new vector database, retrieval framework, schema migration, agent loop, or governance subsystem is introduced.

## 8. Minimum Completion Definition

The slice is complete only when:

- source Document IR has a run-scoped PG/Qdrant retrieval projection;
- ordinary source documents, approved projections, and source-run candidates share one retrieval contract;
- approved and source candidates are both retrieved for Document Chat and Default Agent when readable/available;
- both tiers pass one shared rerank and one structured answerability decision;
- a weak approved hit cannot suppress direct source evidence;
- approved knowledge remains preferred among directly answerable candidates;
- source-only answers are visibly distinguished from approved knowledge;
- no-answer and clarification are first-class outcomes;
- the reported age-range/cardiovascular mismatch is closed by regression and real UI verification;
- Default Agent automatically searches all readable source and distilled evidence without a manual binding page;
- non-default Skill and hard-finding retrieval boundaries remain intact;
- existing document review/publish and multi-document Chat behavior remains intact;
- no non-goal from section 3.2 was added.

## 9. Recommended Execution Order

Implement as one goal, in this order:

```text
T0 runtime readiness
→ T1 source chunks
→ T2 source index/search
→ T3 shared scope + three candidate adapters
→ T4 unified rerank
→ T5 answerability
→ T6 Document Chat + Default Agent wiring/UI
→ T7 automated regression
→ T8 real acceptance
```

Do not start UI work before the backend answer/evidence contract is fixed. Do not call the goal complete before T8; code-only and fixture-only success is insufficient for the reported product failure.

## 10. Implementation Closeout

### 10.1 Delivered behavior

- Added exact-run Document IR source projection into the existing PostgreSQL FTS and Qdrant retrieval stack, including bounded paragraph windows, table-aware row chunks, deterministic identities, atomic replacement, and exact historical artifact backfill.
- Added one shared dual-layer service that retrieves ordinary readable KB documents, current approved distilled projections, and exact readable source runs; reranks their union once with BGE; and makes one structured answerability/synthesis decision.
- Wired Document Chat and platform Default Agent to the shared service while preserving the explicit bound-KB behavior of non-default Skills.
- Separated retrieval-query rewriting from the user's original answerability question. A direct Default Agent document answer now stops further KB searches and is finalized with server-derived, evidence-tier-accurate citations.
- Upgraded exactly pinned legacy document sessions before streaming. Known document-context drift now returns a normal pre-stream error instead of surfacing as a browser network failure.
- Updated the existing Chat presentation to distinguish `基于已审核知识` from `基于文献原文`, show concise answers before evidence, use human-readable page/section locations, and hide internal locator IDs.

No database table, retrieval framework, vector database, manual binding page, parser rework, or governance surface was added.

### 10.2 Runtime and index verification

- Reranker: `FlagEmbedding==1.4.0`; `BAAI/bge-reranker-v2-m3` loaded successfully with `reranker_ready=true`, `enabled=true`, `loaded=true`, and `llm_fallback=false`.
- Embedding: one real remote embedding call succeeded with a 1024-dimensional vector.
- Historical target source: exact artifact backfill for run `scope-full-anti-seizure-adr-20260711-r7` produced 38 `document_source` retrieval chunks. This reused the same run's bound artifacts; it was not represented as a new MinerU parse.
- Local full stack remained healthy with backend, workers, OCR adapter, frontend, PostgreSQL, Redis, and Qdrant running from the feature worktree.

### 10.3 Real product acceptance

Document Chat session: `7219e71f-e20a-4879-a4b6-e6efe9af19a7`.

- `抗癫痫药物的使用年龄范畴` returned a clarification asking for the drug and population. It did not return the cardiovascular recommendation and showed no unrelated evidence.
- `60岁以上患者口服苯妥英钠前应做哪些检查？` returned `推荐进行心电图和心脏超声等检查。`, labelled `基于文献原文` and `尚未整理为已审核知识`, with page 5 source evidence and full-source expansion.
- The refreshed UI showed `仅查询本会话选择的文档与其已审核知识`; expanded evidence contained no internal `block:*`, paragraph ID, or window locator.
- A legacy pinned session was upgraded in place and streamed normally rather than failing as `network error`.

Default Agent session: `25367693-6841-4567-a53b-e72f3494a352`; accepted run: `7453c98b-8a27-4ce9-b2cb-659798e00769`.

- The same source-only positive question completed with one retrieval call, used exact readable source scope, and answered from page 5.
- The final answer explicitly used `基于文献原文` and `依据（文献原文）`; it did not claim reviewed knowledge and did not append a global `知识库未检索到` statement.
- Trace contained the deterministic `default_agent_document_rag_finalize` step after the direct shared-RAG result.

### 10.4 Regression verdict

- Backend: 458 relevant unit/integration tests passed, including source indexing, dual-layer answerability, lifecycle compatibility, Default Agent scope/tool runtime, deep-agent runtime, Phase B/C publish/review regressions, the existing tool-display golden, ordinary KB retrieval gates, case retrieval, and distilled hybrid retrieval.
- Frontend: 17 Document Chat adapter/component/copy tests and 4 Phase C DOM tests passed.
- `npx tsc --noEmit --pretty false`: passed.
- `npm run build`: passed.
- Real browser verification: passed for clarification, source-only answer, evidence expansion, user-facing wording, and hidden internal locators.

The reported wrong-relation failure is closed without making distillation a prerequisite for retrieval. Approved knowledge remains the preferred reusable tier when it directly answers; exact source evidence covers questions that have not yet been distilled.

### 10.5 Adversarial review follow-up

- Restored the existing `检索知识库 / 查找可引用的知识库线索` progress projection for every ordinary Skill. Tier-aware `检索文献依据` wording is selected only when the builder has a Default Agent dual-layer scope. The pre-existing `test_tool_hook_golden` now passes without changing its golden expectation.
- Restricted the Chinese substring `LIKE` recall expansion to `source_scope='document_source'`. Ordinary KB and case-review FTS retain their baseline tsquery behavior; a regression test inspects all three generated SQL paths.
- Investigated the reported possible duplicate display for a document independently ingested as both ordinary KB and a source run. Live current versions have no ordinary KB row sharing their exact `source_file_id`. The implementation retains exact file-plus-text deduplication; it does not add fuzzy-text or whole-file suppression that could discard distinct supporting passages. This remains a data-dependent edge case to address only with an exact lineage reproduction.
