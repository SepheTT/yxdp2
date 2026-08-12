# Final narrow closure: two round-2 residues only

Work strictly read-only in `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-capability-workflow`. Do not edit files, DB, processes, Git index, branch, plan, or reports.

This is a deliberately narrow closure after two full strict review rounds. Re-check only these two fixes and direct regressions caused by them:

1. Explicit admin `pin_ref` values such as GitHub tags preserve the established first-import behavior instead of being forced through `/git/ref/heads/{ref}`. Ordinary configured branches must still resolve to a commit SHA. Personal-import SSRF/size/redirect limits and refresh behavior must remain unchanged. Confirm regression tests cover both fetch-boundary semantics and admin caller wiring.
2. In DB-backed general and review progress, `next_after_seq` never advances beyond the highest event actually returned by the incremental read, even when a later summary sees a concurrent insert. Newer summary `event_count/current_step` may remain visible; the unseen row must remain retrievable on the next poll. Snapshot-backed case progress must not regress.

Read the current production paths yourself. Run only directly relevant test modules or individual tests; do not run the full backend suite or compare the entire branch with the base. Existing task reports are context, not proof.

Report only actionable P0/P1/P2 findings in this scope. For each finding give file/line, trigger, causal chain, impact, and smallest fix. If none remain, say so explicitly. Keep the entire report under 1,200 words. End with exactly one verdict on the final line:

`APPROVE`

or

`CHANGES REQUIRED`
