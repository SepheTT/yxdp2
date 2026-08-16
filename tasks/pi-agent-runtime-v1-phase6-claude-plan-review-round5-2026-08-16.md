# Phase 6 Claude Plan Review — Round 5 Final Closure

Reviewer: Claude Code Opus 5, xhigh, fresh read-only context

Session: `b58bc0b8-8c72-43ea-97ae-7e3530590c7a`

Scope: Round 4 remaining `run_skill` ToolReceipt → `document_grounded_answer` blocker only

## 1. Overall assessment

Receipt-as-truth is the correct durable source. Source inspection confirms child `general_runs` rows do not persist `grounded_fact_sets`, while the plan forbids synthetic parent `general_runs` rows. The receipt read path is closed: contract, identity validation, existing projector reuse, valid-empty semantics, missing/hash mismatch fail-closed, and reconnect reconstruction are all specified.

The remaining blocker is the receipt write-side crash boundary. `run_skill` observes grounded facts only in the executing process. If the child terminal state commits and the process dies before the terminal ToolReceipt commits, the child row cannot reconstruct those facts. A re-entry path must not sign a schema-valid empty list as complete.

## 2. Final P1: PARTIAL

Closed:

- Current parent Run/attempt immutable successful `run_skill` terminal Receipt is the truth source.
- `domain_tool_receipts.result_json` can durably carry the untruncated result and terminal receipts are insert-only.
- Generic ToolReceipt remains backward compatible.
- Existing Python grounded-fact projector is the reconstruction path.
- Valid complete empty arrays produce no `document_grounded_answer`.
- Node/backend restart and reconnect reconstruction is covered.
- Wire identity work remains closed and authoring/effect behavior is unchanged.

Open:

- The plan does not freeze what happens when the child terminal state commits but the terminal ToolReceipt has not yet committed and the worker process dies.
- Child durable rows do not contain `grounded_fact_sets`; therefore re-entry cannot truthfully create a success Receipt with `grounded_fact_sets_complete=true`.
- A synthesized empty array plus `complete=true` would pass schema, hash, child/run/attempt checks and silently erase a document-grounded answer.

Source evidence:

- `orchestration_tools.py:1390-1440`: child execution result is observed in-process.
- `general_task_service.py:1786-1800,1930-1960`: child terminal writes do not persist grounded fact sets.
- `trace_view_service.py:11-44`: general run trace payload has no grounded-fact field.
- `general_workflow_v2_runtime.py:1400-1420`: fact sets come from resolver outputs; trace metadata does not persist them.

## 3. Required P1 closure

1. Make `grounded_fact_sets_complete` a required boolean rather than schema `const true`. The finalizer must fail closed when it is not true.
2. Allow a successful terminal `run_skill` Receipt to be signed only by the executor that directly observed the child terminal result in-process. Re-entry that finds a terminal child without a Receipt must transition to `suspended_manual`; it must never synthesize a success Receipt from `general_runs`.
3. Clarify that crash re-entry may query and suspend the original run, but may not use that query to backfill a success Receipt.
4. Add a crash-boundary fixture: child terminal commit / Receipt absent / worker restart must yield `suspended_manual`, and finalization must not emit an empty `document_grounded_answer`.

Persisting grounded facts in the child terminal transaction would be a possible Later alternative, but is not required for this Phase.

## 4. Non-blocking P2

- Merge all Receipt grounded-fact arrays, deduplicate once, then invoke the projector once so coverage counts are not inflated across calls.
- Receipt builders must explicitly include an empty `grounded_fact_sets` array; do not reuse helpers that omit the key when empty.
- Treat DB enumeration of Receipt refs as authoritative; mismatch with Node-supplied refs must fail closed.
- Freeze whether model-facing `run_skill` output receives receipt result content during 6B parity work.

## 5. Phase readiness

- 6A: conditionally ready once the schema semantics are corrected in its contract batch.
- 6B: not ready until the write-side rule and crash-boundary test are frozen.
- 6C: not ready because it depends on 6B.

## 6. Exact next action

Codex makes the four scoped plan/evidence changes above, then fresh Claude performs Round 6 closure-only review of this write-side rule. Do not reopen closed findings.

VERDICT: CHANGES_REQUIRED
