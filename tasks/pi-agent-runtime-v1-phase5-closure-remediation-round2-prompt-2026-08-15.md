# Fresh closure-only review: three remaining Phase 5 findings

You are a fresh reviewer with no trusted conversation context. Work read-only in:

`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase5`

This is a strict closure-only re-review. Read `AGENTS.md` and independently inspect the current uncommitted diff from base `ff6136e3f67927a7c8fb9f2dcd6146dbf49b978d`, but re-check only the following three previously established Phase 5 findings. Do not reopen the architecture, Phase 6, retention, production deployment, product cutover, or unrelated Phase 5 areas. Do not trust validation documents or implementation comments as proof.

1. The canonical local-stack used `npx --offline --package node@22.19.0 --package npm@10.9.3`, which failed with `ENOTCACHED` even though an exact installed `_npx` bundle existed. Verify that build and runtime no longer ask `npx` or a registry to resolve packages, that they discover an explicit/repository/local installed offline bundle, execute and verify exact Node `22.19.0` plus npm `10.9.3`, use those exact binaries for build and runtime, fail closed when no exact bundle exists, and remain safe under shell quoting. Run a non-mutating build/start reproduction if possible.

2. Node's second fail-closed environment boundary rejected only a partial hand-written list and accepted real Python/provider configuration such as MinerU/VLM/Langfuse/Qdrant/embedding/web-search settings. Verify that the current boundary rejects real and future Python/provider namespaces, credentials, endpoints, models and DSNs even when the values are empty, while retaining only the explicitly required Agent Runtime keys. Separately verify the canonical final `env -i` process environment still contains required runtime values and excludes Python/provider values.

3. The public `message_timestamp_ms` field used a coercing Pydantic integer and accepted a numeric string or integral float. Verify that the public request requires an explicitly supplied strict JSON integer within the JavaScript-safe range, rejects omitted/string/float/boolean values, and still places the accepted integer unchanged into the canonical prepare body.

Run proportionate read-only tests or non-mutating reproductions. Report only unresolved actionable findings for these three closures, with exact `file:line` evidence. End with exactly one verdict: `APPROVE` or `CHANGES REQUIRED`.
