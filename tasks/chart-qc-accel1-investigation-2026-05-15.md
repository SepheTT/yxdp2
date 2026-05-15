# Chart-QC Accel-1 Investigation

Date: 2026-05-15
Original branch: `codex/chart-qc-accel1-investigation`
Scope: investigation plus default-off smoke gate; no published skill enables
production concurrency yet.

## Summary

Accel-1 production rollout is still not implemented. Current `main` keeps
chart-QC reasoning unit execution serial unless a chart-QC reasoning schema
explicitly opts in with `max_parallel > 1`.

The stabilization and hotfix work through PR #280 removed the main blockers
for a measured Accel-1 experiment:

- V2 cancellation now propagates as `cancelled`, not `failed`.
- Cancel polling no longer uses the primary V2 savepoint transaction connection.
- Segment extraction checks cancellation at segment boundaries.
- Segment JSON parsing now uses the shared chart-QC parser and diagnostics.
- Cancellation progress is emitted as `cancelled`, not `error`.

This is enough to start Accel-1 smoke measurement. It is not enough to enable
parallel reasoning on a published skill without the stochastic baseline and
real-provider concurrency smoke described below.

## Current Code Facts

`backend/app/graph/nodes/run_reasoning_units.py` resolves concurrency through
`_resolve_reasoning_max_parallel(...)`.

Current guardrails:

- Default remains `1`.
- Only chart-QC contexts can honor `reasoning_schema.max_parallel`.
- Non-chart-QC skill contexts ignore `max_parallel` and remain serial.
- Values below `1` or invalid values fall back to `1`.
- Values above the current safety cap are clamped to `4`.
- No checked-in chart-QC package has been modified to opt in.

The parallel branch uses `ThreadPoolExecutor`, but it remains dormant for all
existing published skills unless their chart-QC reasoning schema is explicitly
changed.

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

## Required Accel-1 Smoke Before Production Rollout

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

Smoke-gate foundation has chosen the bundle/schema-level path:
`reasoning_schema.max_parallel`. Only after smoke passes:

1. Keep default `max_parallel = 1`.
2. Apply opt-in only to the chart-QC pilot skill/run.
3. Preserve the cancellation checks added in PR #277-#280.
4. Keep all existing parser/audit diagnostics.
5. Add cross-skill smoke for medication review and chat/general skill paths.

## Current Recommendation

Proceed to Accel-1 smoke measurement.

Do not enable Accel-1 production parallelism on a published skill in this PR.
