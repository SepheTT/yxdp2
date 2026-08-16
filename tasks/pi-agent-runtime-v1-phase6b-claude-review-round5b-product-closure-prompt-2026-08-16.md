```text
Perform one narrow, read-only closure review. Do not edit. Do not reopen architecture. Use at most 20 file/tool reads, then give the verdict.

Scope B only: product critical-finalizer fail-closed semantics, yxdp.5 offline delivery evidence, and selector scope.

Product worktree: /Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan

Inspect only these files/paths:
- agent-runtime/src/runtime/manual-drive-adapter.ts
- agent-runtime/src/test/manual-drive-adapter.test.ts
- installed declaration/implementation under agent-runtime/node_modules/@earendil-works/pi-agent-core/dist/harness only if needed
- agent-runtime/package.json and package-lock.json
- agent-runtime/Dockerfile
- scripts/validate_agent_runtime_offline_delivery.sh
- tasks/validation-artifacts/agent-runtime-phase6/agent-runtime-phase6-npm-cache-manifest.json
- tasks/validation-artifacts/agent-runtime-phase6/agent-runtime-phase6-integrity.json
- tasks/validation-artifacts/agent-runtime-phase6/agent-runtime-phase6.cdx.json
- tasks/validation-artifacts/agent-runtime-phase6/agent-runtime-phase6-image-digest.txt
- relevant selector/config sources found by an exact grep for legacy/pi_v1; do not survey unrelated architecture

Questions:
1. Are both before_request and after_response registered with the real typed {failureMode:"propagate"} option and no unknown/type escape?
2. Trace the actual Pi drive/after_response commit order: when finalizeAssistant throws, can the raw candidate be appended anywhere before the exception? Does the negative test prove zero committed assistant messages and absence of the raw text after the real drive rejects?
3. Are Docker COPY paths, validator hash/forbidden-provider checks, delivery integrity, container SBOM, cache manifest, and package lock all consistently yxdp.5? Does the validator actually run docker build with --network=none and then verify runtime user/env/contracts/audit evidence?
4. Does product routing/selector remain default legacy, with no canary activation implied by this Phase 6B work?

Reported evidence to independently assess, not trust by name:
- product agent-runtime check 86/86
- Phase 6 Python tests 28/28
- offline validator passed after a cache-prime phase; its Docker build log showed build --network=none and npm ci --offline
- no product commit/push/deploy is authorized

Report only actionable P0/P1 blockers within Scope B with exact file:line and causal chain. Otherwise close the findings. End exactly with APPROVE or CHANGES REQUIRED.
```
