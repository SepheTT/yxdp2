# Distilled Skill Hybrid Retrieval Closeout

## Verdict

- `hybrid_skill_retrieval_ready`: true
- `hospital_embedding_ready`: false
- `production_accuracy_proven`: false

The existing approved anti-seizure document version now has one rebuildable Qdrant point for each of its three PostgreSQL Skill chunks. PostgreSQL remains the evidence authority; Qdrant contributes recall and ranking only.

## Proven

- Strict indexing and query paths accept only real `remote_ok`, finite, 1024-dimensional embeddings.
- Current model identity is part of point payloads, health counts, idempotency, and query filters.
- The acceptance identity uses the frozen weights SHA-256 declaration, not the model repository revision string.
- The real projection moved from `3 PG / 0 current-identity vectors` to `3 PG / 3 current-identity vectors` without changing rule counts.
- A real test Skill binding returned the expected evidence chunk for both an exact-term question and a source-safe paraphrase.
- The paraphrase result carried a non-zero semantic score, version-bound page locator, quote hash, and evidence token.
- A cross-disease negative returned zero hits.
- Stopping the embedding endpoint preserved lexical results and produced zero semantic scores.
- Changing only the declared same-dimension model revision immediately changed health to `lexical_only` until reindexing.
- A post-review read-only count using the frozen weights declaration reproduced all 3 current-identity Qdrant points.
- Superseded IDs are rechecked against PostgreSQL inside the strict semantic helper, and Qdrant text is never accepted as evidence truth.

## Verification

- Targeted backend suite: 187 passed.
- Broader backend suite: 135 passed. One unrelated PPI rule-engine assertion also fails on a clean `origin/main` baseline and is not counted as a regression.
- Frontend harness tests: 12 passed.
- TypeScript and production build: passed.
- Diff check: passed.

## Not Proven

- Formal retrieval accuracy or a blind holdout result.
- Precision for every same-entity but weakly related semantic candidate.
- Hospital embedding service operations, uptime, throughput, or SLA.
- Production semantic retrieval readiness.

No accuracy-evaluation cycle was started. Any such evaluation still requires explicit user approval.
