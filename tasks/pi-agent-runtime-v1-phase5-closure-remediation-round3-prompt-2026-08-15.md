# Fresh closure-only review: final two Phase 5 findings

You are a fresh reviewer with no trusted conversation context. Work read-only in:

`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase5`

This is a strict closure-only re-review. Read `AGENTS.md` and independently inspect the current uncommitted diff from base `ff6136e3f67927a7c8fb9f2dcd6146dbf49b978d`, but re-check only the following two previously established findings. Do not reopen architecture, Phase 6, retention, deployment, product cutover, the already-closed strict timestamp contract, or unrelated Phase 5 areas. Do not trust validation documents or comments as proof.

1. Although the canonical stack invoked the verified npm `10.9.3` CLI, `agent-runtime/package.json` previously used nested bare `npm run ...` scripts that resolved to Homebrew npm `11.8.0`. Verify that the current build/check/test chain has no nested npm invocation, uses exact verified Node `22.19.0` and npm `10.9.3` only at the outer boundary, performs no `npx`/registry resolution, builds successfully, runs `dist/server.js` with the exact verified Node binary, and still fails closed if no exact offline bundle exists.

2. Node's second environment boundary previously used a denylist and accepted real Python configuration plus future cloud/provider credential names. Verify that it is now a complete environment-key allowlist containing only the minimal OS keys needed by the canonical clean process and the exact Agent Runtime configuration keys. Confirm that provider/model identity environment keys and arbitrary current/future Python/provider/cloud keys are rejected for both empty and non-empty values, while the canonical `env -i` process still starts with its required values.

Run proportionate read-only tests and non-mutating reproductions. Report only unresolved actionable findings for these two closures, with exact `file:line` evidence. End with exactly one verdict: `APPROVE` or `CHANGES REQUIRED`.
