# Local Embedding Execution Checklist

## Objective

Resume the existing hybrid semantic retrieval spike at T1 with a real local embedding backend. Prove retrieval quality only; do not claim hospital deployment or production runtime readiness.

## Fixed Boundary

- [ ] Use a temporary local OpenAI-compatible embedding endpoint; do not send document or query text to a remote provider.
- [ ] Use `bge-m3`, dimension `1024`, low concurrency, and an external-disk model cache.
- [ ] Record the endpoint implementation, model revision, dimension, normalization behavior, and config fingerprint before any holdout reveal.
- [ ] Do not change approved-consumption gates, entity/context gates, retrieval thresholds, rank formula, aliases, or labels.
- [ ] Do not write production Qdrant/PG retrieval indexes, knowledge rows, rules, or skills.
- [ ] Keep lexical retrieval as the fail-closed fallback; semantic service failure must never become a placeholder-vector success.

## T1 Preflight

- [ ] Call `embed_texts_with_status` with source-safe synthetic probes.
- [ ] Require `status=remote_ok`; `placeholder`, `timeout`, or `error` is No-Go.
- [ ] Require exactly one vector per input, all finite values, dimension `1024`, stable repeated output, and non-identical vectors for semantically different probes.
- [ ] Record cold/warm latency, peak memory, model/config fingerprint, and local-only data handling.
- [ ] Verify service stop/restart behavior and confirm unavailable service falls back to lexical with the existing recall-limitation notice.

## Retrieval Measurement

- [ ] Continue the unchanged semantic spike development gates; use semantic vectors only for candidate recall/ranking.
- [ ] Preserve deterministic disease/entity/context rejection and approved evidence gates.
- [ ] Freeze model, representations, thresholds, formula, resources, evaluator, and hashes before holdout access.
- [ ] Custodian verifies the existing sealed holdout hash and supplies it directly to the evaluator once.
- [ ] Run one measurement only. Do not inspect, relabel, tune, replace, or rerun failed cases into Go.
- [ ] Report semantic-backend, cross-context precision, novel-paraphrase recall, locator quality, and overall Go/No-Go separately.

## Exit

- **Go:** all frozen development and sealed-holdout gates pass. Semantic retrieval may proceed to a separately defined runtime availability/timeout/degradation gate.
- **No-Go:** preserve the result, stop, and identify whether the blocker is model quality, entity/context compatibility, latency, or local runtime capacity.
- In both outcomes, keep `hospital_embedding_ready=false`, `production_semantic_chat_ready=false`, and native-table readiness unchanged.
