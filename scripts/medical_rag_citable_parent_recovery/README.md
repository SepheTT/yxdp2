# Citable Parent/Child Recovery Audit

This package is an offline, read-only audit boundary. It does not modify `backend/app`, call a model, create embeddings, invoke a reranker, run RAG, or write PostgreSQL/Redis/Qdrant.

The 2026-08-26 authority audit stopped with `CITABLE_PARENT_MEMBERSHIP_CONFLICT`: the selected ordered Parent membership is reproducible from current-main Document IR and Projection construction, but the active local projection hash was minted by a non-main Semantic Search Unit extension. Current `origin/main` rejects that active artifact with `projection_hash_mismatch`. No recovered candidate or recovered snapshot is created while that lifecycle/hash conflict exists.

After the lifecycle contract is repaired through a separately authorized operation, the smallest future production integration point is inside `document_retrieval_gateway.py` before receipt minting. Parent Context must remain context-only.
