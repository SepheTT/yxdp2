```text
You are the independent closure-only reviewer for yxdp2 Phase 6B. Work read-only. Do not edit files, run state-changing commands, or reopen already-closed architecture decisions.

Repositories:
- Product worktree: /Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan
- Pi fork worktree: /Users/ryan/Documents/dev/vscodeprjs/pi-yxdp2-phase3

Frozen boundary:
- Review only the named Phase 6B closure findings below.
- The product selector must remain default legacy.
- Product commit/push/PR/deploy/canary activation are not authorized and must not be inferred.
- MiniMax-M2.7 and all MiniMax provider endpoints are permanently banned.

Named closure findings:
1. Pi critical-hook semantics: verify commit a45490c8cf425d3af1ef1435dd3a5907f1dc92c2 adds an opt-in failureMode=propagate path for before_request and after_response, preserves report as the default, reports then propagates, and has a focused regression test.
2. Immutable yxdp.5 package closure: verify all public Pi packages and internal dependency pins/locks are consistently 0.84.1-yxdp.5, the fork worktree is clean at that commit, and the product consumes exactly the three local tarballs whose manifest, lock integrity, dry-run file lists, and CycloneDX SHA-512 entries agree.
3. Product finalizer fail-closed semantics: verify the product registers both critical hooks without a type escape and that a finalizer failure cannot commit the raw model candidate. Trace the actual Pi commit path; do not accept the test name as proof.
4. Offline delivery closure: verify Dockerfile, validator, package paths, cache manifest, delivery integrity and generated container SBOM consistently use yxdp.5; the validator must still perform a network-none build and forbidden-provider scan.
5. Scope closure: verify the selector remains legacy and neither repository has an unauthorized product commit or source-publish action. The Pi local fork commit is authorized; public publishing is forbidden.

Evidence already reported by Codex, to be independently checked rather than trusted:
- Pi focused test 19/19 and Pi npm run check passed under Node 22.19.0/npm 10.9.3.
- Product agent-runtime check passed 86/86.
- Python Phase 6 suites passed 28/28.
- Python contract verifier passed schema_cases=47 canonical_cases=3 hash_cases=5.
- verify_pi_artifacts.py passed for all three yxdp.5 tarballs.
- validate_agent_runtime_offline_delivery.sh --prime-cache passed and performed Docker build --network=none.

Review the current files, git topology/status, package metadata, generated evidence, and relevant production call paths yourself. Treat uncommitted Phase 6 product changes as expected, but flag unrelated scope or inconsistent evidence. If a named finding is closed, say so briefly with file:line or commit evidence. If not, provide only actionable P0/P1 blockers with exact file:line and causal chain.

End with exactly one of:
APPROVE
CHANGES REQUIRED
```
