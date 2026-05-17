# Chart QC S2 Cancel And Timeout Design

Date: 2026-05-14
Scope: PR S2 for `chart-qc-v2-stabilization-plan-2026-05-14.md`.

## Decision

Cancellation is cooperative plus timeout-bounded:

- The UI/API records intent by setting `review_runs.cancel_requested_at`.
- ARQ `Job.abort(timeout=0)` remains best-effort only. It is not treated as an
  interruption mechanism for the already-running sync worker thread.
- V2 chart-QC execution observes cancellation by polling the DB flag at concrete
  boundaries: before each compiled pipeline step, after each step, before each
  reasoning unit, and before each reasoning batch LLM call.
- Once cancellation is observed, no new pipeline step, reasoning unit, or LLM
  batch is scheduled.
- If an external HTTP call is already active, Python does not try to kill the
  thread. The call exits through its configured HTTP timeout. Cleanup then runs
  from a fresh DB connection.

## Code Sketch

```python
def cancel_check():
    row = fetch_one(conn, "SELECT cancel_requested_at FROM review_runs WHERE run_id = %s", (run_id,))
    if row and row["cancel_requested_at"]:
        raise ReviewRunCancelled(run_id)

context = PipelineExecutionContext(cancel_check=cancel_check)

for step in pipeline_steps:
    context.cancel_check()
    run_step(step)
    context.cancel_check()
```

`run_reasoning_units` receives the same callable through temporary runtime
state and calls it before each unit and before each LLM batch.

## Timeout Budget

The S2 budget uses existing `LLM_TIMEOUT_SECONDS` as the bounded HTTP/read
timeout for chart-QC segment extraction and reasoning-unit calls. Default local
budget is 90 seconds unless overridden by environment.

User-visible behavior:

- Patient-fact fallback timeout propagates as a run failure.
- Segment extraction timeout records a failed segment and lets fallback facts
  extraction decide the final run status.
- Reasoning-unit timeout records `llm_call_timeout` as a runtime diagnostic and
  produces error/insufficient outcomes through the existing unit aggregation
  path; the run may continue according to existing aggregation semantics.
- Cancelled runs converge to `review_runs.status='cancelled'`, active
  `case_skill_runs.status='cancelled'`, and a terminal progress event.

## Rollout Gate

This PR affects only newly claimed runs after deploy. Active runs should be
drained or explicitly interrupted by the operator before rollout.

Cross-skill overhead is controlled by limiting DB cancel checks to V2 pipeline
and chart-QC reasoning boundaries. Non-chart-QC V1 LangGraph already had
node-boundary cancel checks; this PR does not add per-token or tight-loop
polling to shared short-node skills.
