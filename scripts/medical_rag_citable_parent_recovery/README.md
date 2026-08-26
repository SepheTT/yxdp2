# Citable Parent/Child Recovery Audit

This package is an offline audit boundary. It does not modify `backend/app`, call a model, call an embedding service, invoke a reranker, run Answerability, or run a real RAG E2E.

The 2026-08-26 authority audit stopped with `CITABLE_PARENT_MEMBERSHIP_CONFLICT`: the selected ordered Parent membership is reproducible from current-main Document IR and Projection construction, but the active local projection hash was minted by a non-main Semantic Search Unit extension. Current `origin/main` rejects that active artifact with `projection_hash_mismatch`. No recovered candidate or recovered snapshot is created while that lifecycle/hash conflict exists.

After the lifecycle contract is repaired through a separately authorized operation, the smallest future production integration point is inside `document_retrieval_gateway.py` before receipt minting. Parent Context must remain context-only.

`run_main_owned_rebuild.py` performs the separately authorized isolation check. It reads the frozen source identity from the development PostgreSQL database in an explicit read-only transaction, then uses current-main upload, ingest-request, canonical-ingest, projection-validation, Gateway v3/receipt v1, and Phase-1 snapshot code against a dedicated PostgreSQL database, Qdrant collection, and storage root. Sandbox writes are expected and are deleted in `finally`; the development PostgreSQL, Redis, Qdrant collection, and original active artifact are never written. Qdrant staging uses the current no-credential deterministic placeholder-vector path, so no embedding model or embedding service is called.

Cross-environment Parent identity is not asserted from text containment. The current projection's authoritative `semantic_parents[].child_chunk_ids` is the membership source. Old-to-new mapping is accepted only when source PDF SHA, ordered stable `source_unit_id` values, child order, and exact evidence hashes all agree; new doc/parse/projection lifecycle scope is then revalidated independently.
