# Document Distillation Hybrid Semantic Retrieval Spike Plan

Status: draft for adversarial review  
Baseline: `origin/main@3b51616f`  
Scope: one architecture spike before constrained Phase B  
Primary source: existing non-PPI anti-seizure guideline run  

## 0. Decision

The deterministic Retrieval Gate Cycle closed honestly as No-Go before formula freeze:

- clean baseline: original `30/30`, cycle-2 `8/8`, Phase A `5/6`;
- generic deterministic candidate: original `23/30`, cycle-2 `7/8`, Phase A `5/6`;
- the candidate code was not committed;
- the independently authored 24-case holdout remains sealed and unmeasured;
- `retrieval_context_ready=false` and `constrained_phase_b_ready=false`.

The next question is architectural, not another alias-tuning cycle:

> Can real semantic candidate generation recover paraphrases while the existing deterministic and governance gates continue to reject cross-context false positives?

This spike compares the clean lexical baseline with one bounded hybrid architecture:

```text
lexical candidates
UNION real-embedding semantic candidates
-> deterministic medical-context rejection
-> approved/raw channel safety gates
-> answer status
```

It does not start Phase B. It produces the evidence that decides whether constrained Phase B may start.

## 1. Mainline value

The project mainline is:

```text
document -> distillation -> review/repair -> grounded Chat/Skill use
```

Doctors will paraphrase source material. Exact lexical matching alone cannot be assumed to recover clinically equivalent wording. Semantic similarity alone is also unsafe because it can match the same action/organ across different diseases or drugs. The smallest useful architecture is therefore semantic recall followed by deterministic rejection and existing evidence governance.

This spike directly tests the consumption boundary. It is not a general RAG platform project.

## 2. Reuse before invention

Reuse existing repository capabilities:

- `backend/app/llm/embedding.py::embed_texts_with_status` for explicit real-vs-placeholder embedding status;
- `backend/app/retrieval/bm25_pg.py` or its in-memory keyword scoring contract for lexical candidates;
- existing RRF/hybrid score semantics in `backend/app/retrieval/hybrid_search.py`;
- `backend/app/retrieval/linearrag/medical_ner.py::extract_entities` for the pre-existing general medical entity layer;
- current `build_approved_source_grounding_candidates` consumption gates;
- current structural-block selection, bibliography exclusion, margin masking, and direct-locator logic;
- the already sealed Checkpoint A commitment and external plaintext holdout.

Do not create a second embedding client, vector database, medical dictionary, query agent, or retrieval framework.

## 3. Non-goals

This spike does not:

- add or tune another alias/facet list;
- commit document- or fixture-specific medical terms;
- add runtime LLM calls, HyDE, query rewriting, self-consistency, or answer generation;
- add GraphRAG, LlamaIndex, LlamaParse, LiteParse, Haystack, or another vector database;
- write production Qdrant points, PG retrieval chunks, knowledge items, capsules, review status, rules, or skill bindings;
- change PDF/OCR/table parsing;
- build Phase B document/version lifecycle, UI, API, or bulk ingestion;
- use PPI as proof of non-PPI generality;
- reveal, replace, edit, or relabel the sealed holdout before formula freeze;
- call placeholder/hash vectors “semantic retrieval”.

## 4. Preflight: prove the semantic backend is real

Before changing retrieval behavior, run an embedding preflight through `embed_texts_with_status` using source-safe synthetic probe strings.

The preflight must record locally:

- embedding status;
- configured model name;
- vector dimension;
- endpoint class (`local_openai_compatible` or explicitly approved equivalent), without committing URL or credentials;
- deterministic model/config fingerprint that excludes secrets;
- cosine self-similarity and unrelated-pair sanity checks;
- latency summary.

Only `remote_ok` from the configured real embedding model qualifies. In a hospital/offline deployment, `remote_ok` may come from a local OpenAI-compatible embedding service. `placeholder`, `timeout`, `error`, unexpected dimension, or missing model identity blocks the spike. Do not fall back to `_hash_embed`.

No provider URL, API key, local path, or probe text is committed.

Corpus vectors are precomputed, but every new Chat question still requires a query embedding at request time. This spike measures retrieval quality and records latency; it does not prove production embedding-service availability, concurrency, restart behavior, or hospital SLOs. A retrieval-quality Go may authorize Phase B lifecycle development, but Phase B consumption activation must separately define and pass a runtime embedding availability, timeout, and degradation contract. Until then, `semantic_runtime_operability_ready=false` and `constrained_phase_b_consumption_ready=false`.

## 5. Candidate architecture

### 5.1 Two separate retrieval channels

#### Channel A: approved knowledge

Candidate corpus contains only rows already passing the existing approved-consumption gate:

- collection active/not archived/not stale;
- item `review_status=approved`;
- `max_execution_class=support_only`;
- item non-stale;
- source refs complete and hash-valid;
- all referenced capsules present, approved, and hash-valid;
- no runtime hard-finding projection.

Semantic text is derived only from:

- `claim_text`;
- normalized, bounded `subject_json` fields;
- `item_type` as a short metadata label.

Do not embed source quotes, free-form `normalized_payload_json`, reviewer notes, section text, or raw source blocks into the approved claim representation. They must not rescue an irrelevant approved claim.

#### Channel B: raw structural gaps

Candidate corpus contains only selected, role-homogeneous structural blocks after:

- scope-node filtering;
- bibliography/author/metadata/reference exclusion;
- repeated header/footer masking;
- stable best-window construction;
- source locator preservation.

Raw semantic hits can produce only `possible_distillation_gap`. They never become formal citations, approved knowledge, clinical findings, or runtime rules.

### 5.2 Local-only precomputed index

For the spike:

- compute approved-item and structural-window embeddings in batches before query evaluation;
- store vectors only in a local-only, Git-ignored spike cache or memory;
- bind every vector to content hash, channel, item/block ID, source-manifest ID, model fingerprint, and embedding dimension;
- invalidate cache entries when any bound hash/fingerprint changes;
- never write the shared production Qdrant collection or PG retrieval tables;
- verify cache/index counts exactly equal eligible corpus counts.

The committed report contains counts and hashes only, never vectors or source text.

### 5.3 Candidate union and ranking

For each channel independently:

1. generate lexical candidates using the clean baseline behavior;
2. generate semantic candidates using cosine similarity over real vectors;
3. union candidates by stable item/block ID;
4. rank with a predeclared RRF/score formula;
5. pass candidates through deterministic context and channel safety gates;
6. select approved answers before considering raw-gap results.

Semantic score is candidate generation/ranking evidence, not authorization. A high semantic score cannot override a failed context or governance gate.

### 5.4 Deterministic medical-context rejection

Reuse the pre-existing general medical NER resources. Do not add source-specific dictionary entries during this spike.

At minimum, derive hard query entities for:

- drug;
- disease/condition;
- procedure/intervention;
- population when deterministically recognized.

Rules:

- aliases already present before this spike may normalize within an entity;
- distinct hard query entities use AND semantics;
- if a hard entity is absent from the selected document, return `not_found_in_document`;
- if present in the document but absent from a candidate, reject that candidate;
- symptom/organ/outcome similarity cannot substitute for a missing disease/drug/procedure context;
- action-only overlap cannot admit a candidate;
- deterministic rejection runs after lexical/semantic candidate union and before answer construction.

Entity extraction failures must be visible in diagnostics. Do not silently treat an unrecognized high-specificity noun as a successful context match.

Implement this as a fail-closed mechanism:

1. record all query spans covered by `extract_entities`;
2. use only the pre-existing general NER dictionaries and regex families to identify uncovered entity-like drug, disease, or procedure spans;
3. exclude spans classified as action, low-value wording, units, or generic clinical targets;
4. emit `unresolved_hard_entity_spans` as hashed/redacted diagnostics;
5. if any unresolved hard span remains, do not admit approved or raw semantic candidates; return `not_found_in_document` with internal reason `context_entity_unresolved`;
6. never add a document-specific alias merely to clear this state.

This intentionally favors false negatives over cross-context false positives. Development and holdout reports must count unresolved-entity outcomes separately from semantic misses.

## 6. Evaluation discipline

### 6.1 Development only before freeze

Use only previously viewed development/regression evidence:

- original 30 questions;
- cycle-2 8 questions;
- Phase A 6 questions;
- rejected fake-green experiment questions, if available as source-safe development cases;
- case `25` and case `101` as explicit regressions.

All development evaluation must run through the real local-only non-PPI structural packet and real approved staging collection. Synthetic blocks may test mechanics but cannot supply retrieval readiness metrics. A test that copies a query into its candidate block is explicitly invalid as quality evidence.

### 6.2 Freeze before holdout

Once development gates pass, commit a formula-freeze manifest containing:

- embedding model/config fingerprint and real-status evidence;
- corpus/index counts and content hashes;
- source and evaluator file hashes;
- BM25/semantic/RRF constants;
- candidate limits and semantic floors;
- entity/context rejection rules and resource hashes;
- channel ordering and safety rules;
- development fixture hashes and real-run metrics;
- Checkpoint A sealed fixture hash;
- `formula_frozen=true` and `holdout_measured=false`.

After freeze, no model, representation, threshold, rank formula, entity resource, fixture, label, or gate may change.

### 6.3 One sealed measurement

The same independent custodian supplies the existing sealed 24-case fixture directly to the evaluator after formula freeze. The implementation agent must not inspect plaintext before freeze. The evaluator verifies the canonical fixture hash against the committed Checkpoint A commitment before running.

No new/replacement holdout is created. No label is changed after output. Existing blind-third-review and repeated-invalidation rules remain in force.

## 7. Go/No-Go gates

### Development gates

- original regression: `30/30` strict;
- cycle-2 regression: `8/8` strict;
- Phase A regression: `6/6` strict;
- case `25` and `101`: `not_found_in_document`;
- mandatory approved item IDs: `100%`;
- expected gap first locator direct: `100%`;
- development negatives: `100%`;
- database writes: `0`;
- persistent structural-artifact changes: `0`.

### Sealed holdout gates

- overall strict: `100%`;
- novel paraphrase subset: `100%`;
- covered status and mandatory item ID: `100%`;
- gap status and direct first locator: `100%`;
- negative and paired-contrast precision: `100%`;
- raw-to-formal-citation violations: `0`;
- hard-finding violations: `0`.

### Capability attribution

Receipt must report independently:

- `semantic_backend_ready`;
- `semantic_runtime_operability_ready` (expected `false/not_proven` unless a separately approved runtime test is supplied);
- `cross_context_precision_ready`;
- `novel_paraphrase_recall_ready`;
- `approved_retrieval_ready`;
- `raw_gap_retrieval_ready`;
- `failed_capability_gates`;
- overall `retrieval_context_ready`;
- `constrained_phase_b_build_ready`;
- `constrained_phase_b_consumption_ready`.

Overall Go is the conjunction of all gates; attribution cannot average or soften failures.

## 8. Tasks

### T0. Preserve No-Go baseline

- Base on `origin/main@3b51616f` or a clean descendant.
- Do not copy candidate code from the dirty deterministic implementation worktree.
- Reproduce clean real-run metrics `30/30`, `8/8`, `5/6` before changes.

### T1. Semantic preflight

- Verify `embed_texts_with_status(...)=remote_ok` with the intended model.
- Record source-safe model/config fingerprint and sanity metrics locally.
- Run `extract_entities` over real development queries and representative real-document candidate text; record per-type extraction counts and required development-entity coverage without committing query/source text.
- Inject at least one unresolved high-specificity entity-like span and prove it returns `context_entity_unresolved` rather than admitting a semantic candidate.
- Stop if real embeddings are unavailable.

### T2. Build local-only channel indexes

- Add one status-aware adapter around the existing embedding client.
- Precompute/cache approved and raw vectors with strict hash binding.
- Add cache invalidation, count, dimension, and no-production-write tests.

### T3. Hybrid candidate generation

- Union lexical and semantic candidates per channel.
- Freeze a small RRF/score formula using development only.
- Keep approved-first result ordering and raw-gap-only semantics.

### T4. Deterministic rejection

- Reuse existing medical NER/resources without modifying dictionaries.
- Apply document-absence and candidate-mismatch hard-entity gates.
- Apply unresolved-high-specificity-entity fail-closed handling.
- Add cross-disease, drug, procedure, population, and action-only tests.

### T5. Real development evaluation

- Run every development fixture against the real local-only run and real approved collection.
- Verify mandatory IDs, locator quality, side effects, and persistent hashes.
- Synthetic mechanics tests are reported separately and cannot satisfy T5.

### T6. Freeze

- Write and commit the formula-freeze manifest only if all T5 gates pass.
- Add drift guards for source, model fingerprint, index corpus, NER resources, evaluator, constants, and commitment hash.

### T7. Measure once

- Custodian reveals the existing sealed fixture directly to the evaluator.
- Verify hash, run once, produce source-safe receipt/closeout, and retain every failure.
- Do not tune after measurement.

### T8. Decide Phase B

If all gates pass:

- set `retrieval_context_ready=true`;
- set `constrained_phase_b_build_ready=true` for lifecycle/version development;
- keep `constrained_phase_b_consumption_ready=false` until Phase B passes a separately specified query-embedding availability/timeout/degradation contract;
- keep `semantic_runtime_operability_ready=false/not_proven` unless that independent runtime gate was actually executed;
- keep native-table evidence `deferred_not_proven`;
- begin Phase B document/version lifecycle without activating production semantic Chat consumption or cross-document auto-search.

If any gate fails:

- keep retrieval and both Phase B readiness flags false;
- preserve honest capability attribution;
- stop. Do not automatically add rerankers, GraphRAG, query rewriting, or another holdout cycle.

## 9. Required tests

Tests must cover:

- real embedding status required; placeholder/error/timeout rejected;
- model/config fingerprint drift;
- real development-query/document entity extraction coverage;
- unresolved hard-entity fail-closed behavior;
- corpus content/hash/count/dimension drift;
- no Qdrant/PG/knowledge/rule writes;
- approved corpus excludes non-consumable items;
- approved representation excludes quotes/payload/reviewer text;
- raw corpus excludes bibliography/metadata and cannot emit citations/findings;
- lexical-only, semantic-only, and duplicate candidates union deterministically;
- hard disease/drug/procedure/population mismatch rejection;
- action/organ similarity cannot bypass hard context;
- real-run development metrics, mandatory IDs, and direct locators;
- persistent artifact and DB fingerprint equality;
- sealed fixture hash mismatch;
- post-freeze source/model/resource/constant/evaluator drift;
- repeated measurement after drift;
- source-safe committed reports.

Run at minimum:

```bash
PYTHONPATH=backend backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_grounded_chat_service \
  backend.tests.unit.test_document_semantic_retrieval_spike \
  -v

PYTHONPATH=backend backend/.venv/bin/python -m unittest discover \
  -s backend/tests/unit -p 'test_document_distillation*.py' -v

git diff --check
```

The spike's real-run evaluator command and exact local-only input are recorded in an uncommitted/local-only run receipt; committed closeout retains only source-safe hashes and counts.

## 10. Hard stops

Stop and report No-Go if:

- embedding status is not `remote_ok`;
- unresolved high-specificity entity-like query spans are silently ignored or allowed to pass;
- placeholder/hash vectors participate in evaluation;
- implementation adds document/development-specific aliases or dictionaries;
- synthetic query-copied blocks are counted as retrieval evidence;
- semantic score bypasses deterministic context or approved-consumption gates;
- raw blocks enter formal answers/citations/findings;
- production Qdrant/PG/knowledge/rule data changes;
- holdout is read before formula freeze;
- model, representation, threshold, rank, NER resource, fixture, label, or evaluator changes after freeze;
- a failed result is retuned, relabeled, averaged, or replaced into Go;
- Phase B/table/UI/bulk work enters this branch.

## 11. Exit

This spike has only two valid exits:

1. **Go:** real semantic backend, all real-run development gates, and all sealed holdout gates pass. Start constrained Phase B lifecycle development; semantic Chat consumption remains disabled until its runtime availability/timeout/degradation contract passes.
2. **No-Go:** preserve capability-level evidence and stop before Phase B.

The spike proves or rejects one architecture. It does not guarantee that adding semantic similarity will work, and it does not keep iterating until a green result appears.
