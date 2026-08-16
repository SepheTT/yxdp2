# Phase 6 Claude Plan Review — Round 6 Final Closure

Reviewer: Claude Code Opus 5, xhigh, fresh read-only context

Session: `b2ff7c65-c8aa-4b1c-856a-6a1aaa592f5e`

Scope: Round 5 remaining `run_skill` success Receipt write-side crash rule only

## 1. Overall assessment

The Round 5 write-side crash boundary is now closed by a coherent and implementable fail-closed rule. `run_skill_sync` gives the async job executor an in-process observer of the complete child result, while current child durable rows do not persist `grounded_fact_sets`. Therefore the direct observer can sign a truthful success Receipt, but crash re-entry cannot reconstruct one and must suspend.

## 2. Final P1: CLOSED

All four Round 5 requirements are frozen:

- `grounded_fact_sets_complete` is a required boolean; only true may be projected, while false or missing blocks finalization.
- Only the executor directly observing the complete child terminal result may sign a success Receipt.
- Re-entry that sees a terminal child and no success Receipt may query identity/status and suspend only; it may neither restart the child nor synthesize a Receipt from `general_runs`.
- The 6B matrix includes the exact child-terminal-commit / pre-Receipt crash / worker-restart boundary and asserts `suspended_manual` with no false empty `document_grounded_answer`.

Source checks confirm the direct observer exists, child terminal rows omit grounded fact sets, `suspended_manual` is already wired in the Agent Runtime state machine, and the one-invocation/one-receipt relationship makes the missing Receipt detectable.

Valid `complete=true` empty arrays remain distinct from incomplete data and correctly mean that the child produced no grounded facts.

The existing read-side rules remain intact: DB-enumerated Receipt authority, canonical hash and identity validation, merge/deduplicate followed by one Python projector call, restart/reconnect reconstruction, and missing/hash/false negative fixtures.

Generic ToolReceipt compatibility, authoring/effect behavior, and the closed wire identity batch were not regressed.

## 3. Directly introduced P0/P1

None.

## 4. Non-blocking P2

- Make the generic timeout sentence explicitly defer to the stricter `run_skill` child-terminal check.
- Add non-observer Receipt signing / false empty arrays to the Tool Gate blocker text.
- Assert the crash fixture does not create a second child run.
- When calling `grounded_fact_sets_from_run_result`, wrap the merged array in a run-result object as expected by its signature.
- Decide during 6B whether model-facing `run_skill` output receives Receipt result content.
- Clarify that a known terminal child with unrecoverable facts blocks completion but does not permanently prevent a reset after the audit incident is durably retained.
- Correct the stale Round 5 next-action text at the plan top.

## 5. Phase readiness

- 6A: READY
- 6B: READY
- 6C: READY

## 6. Exact next action

Codex may implement Phase 6A → 6B → 6C with selector defaulting to `legacy`. No further plan-review round is required. Authorization still excludes commit, push, PR, merge, production deployment, canary activation, Phase 6D, legacy read-only conversion, and old-loop deletion.

VERDICT: READY
