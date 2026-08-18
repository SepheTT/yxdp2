```text
Perform one narrow, read-only closure review. Do not edit. Do not reopen architecture. Use at most 20 file/tool reads, then give the verdict.

Scope A only: Pi critical hooks and immutable yxdp.5 artifact consistency.

Pi fork: /Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2-phase3
Product: /Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan
Authorized Pi commit: a45490c8cf425d3af1ef1435dd3a5907f1dc92c2

Inspect only these sources/evidence:
- Pi packages/agent/src/harness/agent-harness.ts
- Pi packages/agent/src/harness/hooks.ts
- Pi packages/agent/test/harness/execution-primitives.test.ts
- Pi package-lock.json and package manifests/locks only as needed to verify yxdp.5 lockstep
- product third_party/pi/0.84.1-yxdp.5/manifest.json
- product agent-runtime/package.json and package-lock.json
- product contracts/agent-runtime/v1/offline-dependencies.json
- product contracts/agent-runtime/v1/pi-package-dry-run-files.json
- product contracts/agent-runtime/v1/pi-packages.cdx.json
- product contracts/agent-runtime/v1/verify_pi_artifacts.py

Questions:
1. Is failureMode="report" still default, with "propagate" opt-in only, and do before_request/after_response report then rethrow?
2. Does the focused test cover both hooks and preserve reporting?
3. Are the three product-consumed tarballs, manifest hashes, package lock integrity, dry-run identities/fileCount, and SBOM SHA-512 values internally consistent at 0.84.1-yxdp.5 and source commit a45490c8c?
4. Is public publishing still forbidden and are internal Pi versions exact rather than ranged?

Reported tests (do not treat names alone as proof): Pi focused 19/19; Pi npm run check passed; verify_pi_artifacts.py passed for 222/724/26 files.

Report only actionable P0/P1 blockers within Scope A, with file:line and causal chain. Otherwise state the named findings are closed. End exactly with APPROVE or CHANGES REQUIRED.
```
