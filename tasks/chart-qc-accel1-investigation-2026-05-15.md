# Chart-QC Accel-1 Investigation

Date: 2026-05-15
Branch: `codex/chart-qc-accel1-investigation`
Scope: investigation only; no production concurrency change.

## Summary

Accel-1 is still not implemented. Current `main` keeps chart-QC reasoning unit
execution serial with `max_parallel = 1`.

The stabilization and hotfix work through PR #280 removed the main blockers
for a measured Accel-1 experiment:

- V2 cancellation now propagates as `cancelled`, not `failed`.
- Cancel polling no longer uses the primary V2 savepoint transaction connection.
- Segment extraction checks cancellation at segment boundaries.
- Segment JSON parsing now uses the shared chart-QC parser and diagnostics.
- Cancellation progress is emitted as `cancelled`, not `error`.

This is enough to start Accel-1 smoke measurement. It is not enough to ship
parallel reasoning by simply changing the hard-coded constant.

## Current Code Facts

`backend/app/graph/nodes/run_reasoning_units.py` still contains a local
constant:

```python
max_parallel = 1
```

The parallel branch already exists below it and uses `ThreadPoolExecutor`.
Because the constant is local and hard-coded, any implementation that changes
it directly would affect all skills using this node and would bypass the
skill/run isolation required by the acceleration plan.

Implementation must therefore introduce a skill-scoped or run-scoped setting
before enabling non-1 concurrency. Acceptable shapes:

- `reasoning_schema.max_parallel`
- equivalent runtime option injected for the pilot run

Default must remain `1`.

## Historical Rollback Evidence

Reviewed commits:

- `d6c58c9b` — `perf: parallel unit execution + merged judge calls`
  - introduced max 4 parallel unit execution
  - commit message expected 6 units serial ~220s -> parallel ~60s
- `df4111ca` — `fix: reduce parallel to 2, add judge retry, increase judge timeout to 90s`
  - reduced max parallel from 4 to 2
  - reason in commit message: reduce API pressure from concurrent calls
  - added judge retry and longer judge timeout
- `5d4a9b23` — `fix: preserve plan-gap findings in stroke review runtime`
  - later set `max_parallel = 1`
  - current nearby code comment says concurrent unit execution caused more
    backend/provider instability than useful wall-clock savings

Interpretation:

The prior rollback was not a vague style preference. It was a real provider or
backend-pressure concern that appeared within days of enabling concurrency.
Accel-1 must start with a provider smoke, not production code.

## Baseline Signals

Frozen baseline source:

- `tasks/chart-qc-v2-stabilization-baseline-2026-05-14.md`
- `tasks/chart-qc-v2-stabilization-baseline-2026-05-14.json`

Relevant signals:

- Unit-level trace is available.
- Top 20 profiled units account for about `1,020,400 ms` of observed unit
  latency across the selected runs.
- Top 20 profiled units include `78` observed LLM calls and `53` parse failures
  in the frozen sample.
- Current source PDF mix is OCR-heavy: `5/5` cache-backed runs are
  `scanned_or_ocr_heavy`, with `0` born-digital/text-layer runs.
- `llm_call_audit` was empty for the selected frozen runs, and prompt/response
  text columns are not present. Prompt text cannot be reconstructed from audit
  alone.

Implications:

- Accel-2 adaptive PDF routing is unlikely to help this sample because the
  observed PDFs are scanned/OCR-heavy.
- Accel-1 is still the highest-likelihood wall-clock lever if provider
  concurrency is clean.
- The frozen baseline is adequate for unit-latency direction, but not enough
  for prompt-content analysis or full provider audit analysis.

## Required Accel-1 Smoke Before Implementation

Do not enable production parallelism yet.

Run a smoke with real provider behavior, not mock mode:

- concurrency = 2
- at least 50 reasoning-unit calls, or the largest safe pilot sample if fewer
  calls are available
- record:
  - 429 count
  - 5xx count
  - timeout count
  - JSON parse failure count
  - unit latency distribution
  - finding drift

Run stochastic baseline before or alongside the concurrency smoke:

- serial mode
- 3 real chart-QC cases
- 5 serial repeats each, if budget allows
- measure model self-drift so concurrency drift is not misclassified

Decision rule:

- Do not use finding drift from the concurrency smoke for go/no-go until the
  stochastic baseline is complete.
- If 429 + 5xx exceeds 1 percent of attempts, abort Accel-1 implementation.
- If concurrency=2 does not improve P50 reasoning-stage latency by at least
  40 percent, do not keep raising concurrency without a new investigation.

## Implementation Preconditions

Only after smoke passes:

1. Choose bundle-level vs runtime-option config in a short design note.
2. Keep default `max_parallel = 1`.
3. Apply opt-in only to the chart-QC pilot skill/run.
4. Preserve the cancellation checks added in PR #277-#280.
5. Keep all existing parser/audit diagnostics.
6. Add cross-skill smoke for medication review and chat/general skill paths.

## Current Recommendation

Proceed to Accel-1 smoke measurement.

Do not ship Accel-1 production parallelism in this PR.
