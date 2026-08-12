# Closure-only review of round-4 P2 findings

Work strictly read-only in `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-capability-workflow`. Do not edit files, DB, processes, Git index, branch, plan, or reports.

Re-check only the three P2 findings from `tasks/claude-review-round-4.md` and direct regressions caused by their fixes:

1. `summarize_general_run_events` and `summarize_review_run_events` must no longer expose an unsafe or misleading cursor derived from table-wide `MAX(seq)`. Cursor ownership remains in the incremental read caller.
2. Both general and review DB-backed progress branches must have regression tests where a later summary observes seq 9 while the incremental read returned only seq 8, and the response cursor remains 8. Snapshot-backed case progress must remain covered and unchanged.
3. Personal remote imports using branch or tag refs must resolve to an immutable commit SHA through an endpoint that accepts both. Explicitly pinned admin tags, ordinary admin branch resolution, personal SSRF/redirect/size limits, canonical owner dedupe, and refresh behavior must not regress.

Read the production paths independently. Run only directly relevant test modules or individual tests; do not run the full backend suite. Existing reports are context, not proof.

Report only actionable P0/P1/P2 findings in this closure scope, with file/line, trigger, causal chain, impact, and smallest fix. If none remain, say so explicitly. Keep the report under 1,200 words. End with exactly one verdict on the final line:

`APPROVE`

or

`CHANGES REQUIRED`
