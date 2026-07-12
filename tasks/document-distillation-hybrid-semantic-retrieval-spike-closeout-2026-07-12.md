# Hybrid Semantic Retrieval Spike Closeout

## Verdict

`no_go_preflight_semantic_backend_unavailable`

The spike stopped at T1 before retrieval implementation. The configured embedding path returned `placeholder`, not a real model vector. The plan explicitly forbids placeholder/hash vectors from participating in semantic evaluation.

## Verified environment

- PostgreSQL: ready.
- Redis: ready.
- Qdrant: ready.
- Backend health: ready.
- Embedding model name: configured as `qwen3-embedding`.
- Real embedding endpoint/key available to `embed_texts_with_status`: no.
- Embedding status: `placeholder`.

Qdrant stores and searches vectors but does not generate a query embedding. Its availability does not satisfy the semantic-backend gate.

## Side effects

- Retrieval code changes: none.
- Semantic index writes: none.
- Production Qdrant/PG writes: none.
- Knowledge/rule writes: none.
- Sealed holdout revealed or measured: no.

## Next action

Provision or configure an approved local or hospital-network OpenAI-compatible embedding service that returns real `qwen3-embedding` vectors. Then rerun the unchanged T1 preflight. Only `remote_ok` with a stable model/config fingerprint may resume implementation.

This is an infrastructure prerequisite, not permission to use placeholder vectors, change holdout labels, or tune retrieval logic.
